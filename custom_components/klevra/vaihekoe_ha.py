"""🔌 OHJATTU KOE «TUNNISTA VAIHE»: Home Assistant -osa. Rajat ja kulku ovat `vaihekoe.py`:ssä (puhdas, testattu).

Tämä tiedosto antaa kokeelle kellon, laitteen ohjauksen (`homeassistant.turn_on` / `turn_off`), mittarin lukemat muistista ja levyn, jolle
laitteen alkutila kirjataan ennen ensimmäistä kytkentää. `palauta_kesken` ajetaan käynnistyksessä: jos koe jäi kesken (Home Assistant tai
lisäosa käynnistyi uudelleen), laite palautetaan kirjattuun alkutilaan. Jos laite ei vastaa, yritetään uudelleen taustalla, kunnes merkintä
vanhenee (`vaihekoe.MERKINTA_MAX_S`); sen jälkeen laitteeseen ei kosketa ja käyttäjä saa «Klevra Home» -ilmoituksen. Kaikki tämä tapahtuu kotona:
palvelinta ei tarvita laitteen palauttamiseen.

Koe ajetaan taustalla: `aloita` palaa heti, `tila` kertoo etenemisen ja `keskeyta` lopettaa seuraavalla sekunnilla."""
from __future__ import annotations

import asyncio
import logging
import time

from . import vaihekoe
from .suojatut import kutsu as suojattu_kutsu
from .vaiheanalyysi_ha import vaihesuure

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_vaihekoe"
VARASTO = "klevra.vaihekoe"
PYYNTO_MAX_S = 90      # aloituspyyntö, joka on tätä vanhempi (tai jonka kello on pielessä), hylätään
JULKISET = ("koe_id", "entiteetti", "tila", "kerta", "kertoja", "kesto_s", "portaat", "tulos", "palautettu", "palautus", "syy", "alkoi")


def _varasto(hass):
    from homeassistant.helpers.storage import Store

    return Store(hass, 1, VARASTO)


async def _aseta(hass, eid: str, paalla: bool) -> None:
    # 🧊 Suojattujen laitteiden kautta (suojatut.kutsu): jos laite on merkitty suojatuksi, kytkentä ei lähde vaan nousee SuojattuVirhe.
    await suojattu_kutsu(hass, "homeassistant", "turn_on" if paalla else "turn_off", {"entity_id": eid}, blocking=True)


def palo(hass) -> bool | None:
    """🔥 Onko kodissa palohälytys? Sama ehto kuin `taloasetus_ha._ei_paloa`: paloturva aktiivinen tai puhaltimien palotauko.
    None = paloturvaa ei ole vielä ladattu (käynnistys kesken): silloin ei tiedetä, eikä laitteeseen kosketa."""
    d = getattr(hass, "data", None) or {}
    pt = d.get("klevra_paloturva")
    if getattr(getattr(pt, "p", None), "aktiivinen", False) or getattr(d.get("klevra_puhaltimet"), "palotauko", False):
        return True
    return False if pt is not None else None


def julkinen(t: dict | None) -> dict | None:
    return {k: t.get(k) for k in JULKISET} if t else None


def kaynnissa(hass) -> dict | None:
    t = (hass.data.get(AVAIN) or {}).get("nykyinen")
    return t if t and t.get("tila") not in vaihekoe.LOPULLISET else None


def on_ryhma(s) -> bool:
    """Onko tunnisteen takana monta laitetta (valoryhmä, kytkinryhmä, Hue-huone)? Ryhmälle koetta ei tehdä."""
    a = getattr(s, "attributes", None) or {}
    return isinstance(a.get("entity_id"), (list, tuple)) or a.get("is_hue_group") is True or a.get("is_deconz_group") is True or a.get("is_group") is True


async def _ilmoita(hass, eid: str, haluttu: str) -> None:
    """Laitetta ei palautettu (se ei vastannut ajoissa, tai kodissa oli palohälytys eikä muuta kuin valoa kytketä sen jälkeen): kerrotaan käyttäjälle
    Home Assistantin ilmoituksella. Toimii ilman palvelinta."""
    s = hass.states.get(eid)
    nimi = str((s.attributes.get("friendly_name") if s is not None else None) or eid)
    teksti = (f"Vaiheen tunnistuksen koe ei palauttanut laitetta «{nimi}» alkutilaansa ({'päällä' if haluttu == 'on' else 'pois päältä'}). "
              "Klevra ei enää kytke sitä itse. Tarkista laitteen tila.")
    try:
        await hass.services.async_call("persistent_notification", "create", {"title": "Klevra Home", "message": teksti, "notification_id": "klevra_vaihekoe_palautus"})
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Klevra: vaiheen tunnistuksen kokeen palautus ei onnistunut, eikä ilmoitusta saatu näkyviin")


async def palauta(hass, merkinta: dict, tila: dict | None = None, nuku=asyncio.sleep) -> str:
    """Yrittää palauttaa laitteen levyn merkinnän mukaan, kunnes onnistuu tai merkintä vanhenee. Päivittää kokeen tilan (`palautettu`, `palautus`)."""
    eid, varasto = str(merkinta.get("entiteetti") or ""), _varasto(hass)

    def lue_tila():
        s = hass.states.get(eid)
        return s.state if s is not None else None

    # 🔴 Palautuksen aikana ei aloiteta uutta koetta: levyllä on yksi merkintä, eikä uusi koe saa kirjoittaa sen yli.
    hass.data.setdefault(AVAIN, {})["palautus"] = True
    try:
        tulos = await vaihekoe.yrita_palautusta(merkinta, lue_tila=lue_tila, aseta=lambda p: _aseta(hass, eid, p), nuku=nuku, kello=time.monotonic, seinakello=time.time,
                                                poista=varasto.async_remove, ilmoita=lambda haluttu: _ilmoita(hass, eid, haluttu),
                                                palo=lambda: palo(hass), tallenna=varasto.async_save, valo=eid.startswith("light."))
    finally:
        hass.data[AVAIN]["palautus"] = False
    if tila is not None:
        # «kayttaja»: joku muu kytki laitteen kokeen jälkeen, joten siihen ei koskettu. `palautettu` kertoo silloin vain, onko tila sama kuin alussa.
        sama = lue_tila() == ("on" if merkinta.get("paalla") is True else "off")
        # «palo»: hälytyksen jälkeen laitetta ei sammuteta (paloturva on voinut sytyttää sen), joten se jätettiin siihen tilaan, jossa se on.
        tila.update({"palautettu": tulos == "palautettu" or (tulos in ("kayttaja", "palo") and sama), "palautus": {"palautettu": "tehty", "kayttaja": "kayttaja", "palo": "palo"}.get(tulos, "ei_onnistunut")})
    if tulos == "palautettu":
        _LOGGER.info("Klevra: kesken jäänyt vaiheen tunnistuksen koe palautettiin alkutilaan")
    elif tulos == "kayttaja":
        _LOGGER.info("Klevra: laitetta on käytetty kokeen jälkeen, alkutilaa ei palautettu")
    return tulos


def laitetiedot(hass, eid: str) -> tuple:
    """Laitteen valmistaja ja malli Home Assistantin laiterekisteristä: kieltolista tutkii nekin (lämpöpumpun tai laturin oma kytkin, jonka nimi ei kerro mitään)."""
    try:
        from homeassistant.helpers import device_registry as dr, entity_registry as er

        e = er.async_get(hass).async_get(eid)
        d = dr.async_get(hass).async_get(e.device_id) if e is not None and e.device_id else None
        if d is None:
            return "", ""
        from .laitetunnus import emo_id, laitekentta      # alilaitteella ei ole näitä kenttiä: luetaan emolaitteelta, ettei kieltolista jää sokeaksi

        valmistaja, malli = laitekentta(d, "manufacturer"), laitekentta(d, "model")
        emo = dr.async_get(hass).async_get(emo_id(d)) if (not valmistaja or not malli) and emo_id(d) else None
        if emo is not None:
            valmistaja, malli = valmistaja or laitekentta(emo, "manufacturer"), malli or laitekentta(emo, "model")
        return str(valmistaja or ""), str(malli or "")
    except Exception:  # noqa: BLE001 – rekisteriä ei saatu: nimi ja tunniste tutkitaan silti
        return "", ""


#: Nämä ladataan aina lisäosan käynnistyksessä. Jos jokin puuttuu tai sen tietoa ei voi lukea, koetta ei tehdä.
PAKOLLISET = (("klevra_suojatut", None), ("klevra_kuorma", "k"), ("klevra_lataus", "a"), ("klevra_huonelammitys", "d"))


def _mainitsee(x, eid, syvyys=0) -> bool:
    if syvyys > 6:
        return False
    if isinstance(x, dict):
        return any(_mainitsee(k, eid, syvyys + 1) or _mainitsee(v, eid, syvyys + 1) for k, v in x.items())
    if isinstance(x, (list, tuple, set)):
        return any(_mainitsee(v, eid, syvyys + 1) for v in x)
    return x == eid


def muu_ohjaaja(hass, eid: str) -> str | None:
    """Ohjaako tai suojaako kotona jokin muu tätä laitetta? Koti tarkistaa tämän ITSE, ei luota palvelimeen (katselmus 1.1.2027, K2a):
    käyttäjän suojaama laite (klevra_suojatut), kuormanhallinta (klevra_kuorma), laturin älylataus (klevra_lataus), huonelämmitys
    (klevra_huonelammitys), lisäosan muut ohjaukset (paivitysvaraus.ohjatut: lämpöpiiri, pörssiohjaus, laturivahti, puhaltimet), pakkas- tai
    kosteusvahti sekä Home Assistantin oma termostaatti tai kosteudensäädin (generic_thermostat, generic_hygrostat).
    🔴 Jos jotakin näistä ei voi lukea, vastaus on «tarkistus_epaonnistui»: koetta ei tehdä.
    YAML-tiedostossa määriteltyä termostaattia ei nähdä täältä; sen varalta kieltolista tutkii nimen."""
    try:
        data = hass.data
        for avain, kentta in PAKOLLISET:
            o = data.get(avain)
            if o is None or (kentta is not None and getattr(o, kentta, None) is None):
                return "tarkistus_epaonnistui"
        su = data["klevra_suojatut"]
        if su.estetty(eid, "turn_off") or su.estetty(eid, "turn_on"):
            return "suojattu"
        from .paivitysvaraus import ohjatut

        omat = ohjatut(hass)
        if eid in omat:
            return str(omat[eid])
        if _mainitsee(data["klevra_huonelammitys"].d, eid):
            return "huonelammitys"
        piirit = getattr(getattr(hass.data.get("klevra_lampopiiri"), "j", None), "piirit", None) or {}
        if any(isinstance(p, dict) and p.get("rele") == eid for p in piirit.values()):
            return "lampopiiri"
        vahdit = getattr(hass.data.get("klevra_vahdit"), "aikataulut", None) or {}
        for v in vahdit.values():
            for s in (v.get("saannot") or {}).values():
                if eid in (s.get("laitteet") or []):
                    return "vahti"
        kirjaukset = getattr(hass, "config_entries", None)
        for alue, avaimet in (("generic_thermostat", ("heater",)), ("generic_hygrostat", ("humidifier",))):
            for k in (kirjaukset.async_entries(alue) if kirjaukset is not None else []):
                asetukset = {**(getattr(k, "data", None) or {}), **(getattr(k, "options", None) or {})}
                if any(asetukset.get(a) == eid for a in avaimet):
                    return "termostaatti"
    except Exception:  # noqa: BLE001
        return "tarkistus_epaonnistui"
    return None


def tarkista(hass, tiedot: dict) -> tuple:
    """Kelpaako pyyntö: → (virhe | None, lisätiedot). 🔴 Salliva lista ja kieltolista tarkistetaan täällä itse; lisäosa ei luota pelkkään palvelimeen.
    Kytkin kelpaa vain, kun pyynnössä on käyttäjän merkintä `merkitty_turvalliseksi`; ryhmä ei koskaan."""
    eid = str(tiedot.get("entiteetti") or "").strip()
    s = hass.states.get(eid) if eid and len(eid) <= 255 else None
    if s is None:
        return "laitetta_ei_loydy", {}
    # Vanha tai peruttu pyyntö ei käynnistä koetta: käyttäjä ei enää odota sitä (tehtävä on voinut jäädä jonoon yhteyskatkon ajaksi).
    if tiedot.get("koe_id") is not None and tiedot.get("koe_id") in (hass.data.get(AVAIN) or {}).get("perutut", ()):
        return "koe_peruttu", {}
    try:
        ika = time.time() - float(tiedot.get("aika"))
    except (TypeError, ValueError):
        return "pyynto_vanhentunut", {}
    if not -PYYNTO_MAX_S <= ika <= PYYNTO_MAX_S:
        return "pyynto_vanhentunut", {}
    # 🔥 Palohälytyksen aikana koetta ei aloiteta (sama ehto kuin talon asetuksilla). Jos paloturvan tilaa ei tiedetä, ei aloiteta.
    if palo(hass) is not False:
        return "palohalytys", {}
    valmistaja, malli = laitetiedot(hass, eid)
    kuorma = tiedot.get("kuorma")
    syy = vaihekoe.esto(eid, str(s.attributes.get("friendly_name") or ""), str(s.attributes.get("device_class") or ""),
                        merkitty=tiedot.get("merkitty_turvalliseksi") is True, ryhma=on_ryhma(s), valmistaja=valmistaja, malli=malli,
                        kuorma=kuorma if isinstance(kuorma, str) else None)
    if syy:
        return "laite_kielletty", {"esto": syy}
    ohjaaja = muu_ohjaaja(hass, eid)
    if ohjaaja:
        return "laite_kielletty", {"esto": "ohjauksessa", "ohjaaja": ohjaaja}
    if s.state not in ("on", "off"):
        return "laite_ei_vastannut", {}
    if s.state == "on" and tiedot.get("paalla_vahvistettu") is not True:
        return "laite_paalla", {}
    vaiheet = [str(x or "") for x in (tiedot.get("vaiheet") or [])]
    tilat = [hass.states.get(x) for x in vaiheet] if len(vaiheet) == 3 and len(set(vaiheet)) == 3 and all(x.startswith("sensor.") for x in vaiheet) else []
    if len(tilat) != 3 or any(x is None for x in tilat):
        return "vaiheet_ei_kelpaa", {}
    suure, kerroin = vaihesuure([x.attributes.get("unit_of_measurement") for x in tilat])
    if suure is None:
        return "vaiheet_ei_kelpaa", {}
    if kaynnissa(hass):
        return "koe_kaynnissa", {"koe_id": kaynnissa(hass).get("koe_id")}
    if (hass.data.get(AVAIN) or {}).get("palautus"):
        return "koe_kaynnissa", {"palautus": True}
    return None, {"suure": suure, "kerroin": kerroin, "vaiheet": vaiheet}


async def aloita(hass, tiedot: dict, lisa: dict) -> dict:
    eid, varasto = str(tiedot.get("entiteetti")), _varasto(hass)
    watteina = lisa["kerroin"] * (vaihekoe.V.SAHKO_V if lisa["suure"] == "virta" else 1.0)
    tila = {"koe_id": tiedot.get("koe_id"), "entiteetti": eid, "tila": "kaynnissa", "kerta": 0, "kertoja": vaihekoe.KERTOJA, "kesto_s": vaihekoe.KESTO_S,
            "portaat": [], "tulos": None, "palautettu": None, "palautus": None, "syy": None, "alkoi": time.time()}
    hass.data.setdefault(AVAIN, {})["nykyinen"] = tila

    def lue_tila():
        s = hass.states.get(eid)
        return s.state if s is not None else None

    def lue_vaiheet():
        ulos = []
        for v in lisa["vaiheet"]:
            s = hass.states.get(v)
            try:
                ulos.append(float(s.state) * watteina)
            except (AttributeError, TypeError, ValueError):
                return None
        return ulos

    merkinta = {}

    async def kirjaa(paalla):
        merkinta.update({"entiteetti": eid, "paalla": bool(paalla), "aika": time.time(), "jatetty": ["on" if paalla else "off"]})
        await varasto.async_save(dict(merkinta))

    async def kirjaa_palo():
        # 🔥 Koe loppui palohälytykseen: merkintä levylle, ettei laitetta sammuteta hälytyksen jälkeenkään (myös uudelleenkäynnistyksen yli).
        if merkinta:
            merkinta["palo"] = True
            merkinta["palo_nahty"] = time.time()               # hälytyksen aika ei kuluta merkinnän ikää (vain nähty aika, ei katkoa)
            await varasto.async_save(dict(merkinta))

    async def kirjaa_jatetty(tilat):
        # Mihin tiloihin koe on voinut laitteen jättää: jos laite on myöhemmin muussa tilassa, joku muu on kytkenyt sen, eikä sitä palauteta.
        if merkinta:
            merkinta["jatetty"] = list(tilat)
            await varasto.async_save(dict(merkinta))

    async def poista():
        await varasto.async_remove()

    async def aja():
        try:
            await vaihekoe.aja(tila, lue_tila=lue_tila, aseta=lambda p: _aseta(hass, eid, p), lue_vaiheet=lue_vaiheet, nuku=asyncio.sleep, kello=time.monotonic,
                               kirjaa_alkutila=kirjaa, poista_alkutila=poista, kirjaa_jatetty=kirjaa_jatetty, palo=lambda: palo(hass), kirjaa_palo=kirjaa_palo, suure=lisa["suure"],
                               akku=tiedot.get("akku") if tiedot.get("akku") in ("sym", "L1", "L2", "L3", "tuntematon") else None, tuotanto=tiedot.get("tuotanto") is True)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: vaiheen tunnistuksen koe keskeytyi (%s)", type(e).__name__)
            tila.update({"tila": "epaonnistui", "syy": tila.get("syy") or "virhe"})
        # Palautus ei onnistunut kokeen lopussa (laite ei vastannut): merkintä on levyllä, ja yritystä jatketaan taustalla.
        try:
            d = await varasto.async_load()
            if isinstance(d, dict) and d.get("entiteetti") == eid and (tila.get("palautettu") is not True or tila.get("palautus") == "palo"):
                tila.update({"palautettu": False, "palautus": "palo" if tila.get("palautus") == "palo" else "yritetaan"})
                await palauta(hass, d, tila)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: vaiheen tunnistuksen kokeen palautus keskeytyi (%s)", type(e).__name__)

    hass.async_create_task(aja())
    return julkinen(tila)


def tila(hass, koe_id) -> dict | None:
    t = (hass.data.get(AVAIN) or {}).get("nykyinen")
    return julkinen(t) if t and (koe_id is None or t.get("koe_id") == koe_id) else None


def keskeyta(hass, koe_id) -> dict | None:
    t = (hass.data.get(AVAIN) or {}).get("nykyinen")
    if not t or (koe_id is not None and t.get("koe_id") != koe_id):
        # Keskeytys ehti kotiin ennen aloitusta (tai aloitus on vielä matkalla): muistetaan, ettei tätä koetta enää käynnistetä.
        if koe_id is not None:
            perutut = hass.data.setdefault(AVAIN, {}).setdefault("perutut", [])
            perutut.append(koe_id)
            del perutut[:-50]
        return None
    if t.get("tila") not in vaihekoe.LOPULLISET:
        t["keskeyta"] = True
    return julkinen(t)


async def palauta_kesken(hass, odota: bool = False) -> bool:
    """Käynnistyksessä: jos edellinen koe jäi kesken, laite palautetaan kirjattuun alkutilaan. Palautus ajetaan taustalla ja yrittää uudelleen,
    kunnes laite vastaa tai merkintä vanhenee. Palauttaa True, jos merkintä löytyi ja palautus aloitettiin (`odota` = testi odottaa loppuun)."""
    varasto = _varasto(hass)
    d = await varasto.async_load()
    if not isinstance(d, dict) or not d.get("entiteetti"):
        return False
    eid = str(d["entiteetti"])
    if vaihekoe.esto(eid, merkitty=True, kuorma=vaihekoe.KUORMAT[0]) is not None:   # levyn sisältöön ei luoteta sokeasti: vain koekelpoinen laite
        await varasto.async_remove()
        return False
    if odota:
        return await palauta(hass, d, nuku=odota if callable(odota) else asyncio.sleep) in ("palautettu", "kayttaja", "palo")
    hass.async_create_task(palauta(hass, d))
    return True
