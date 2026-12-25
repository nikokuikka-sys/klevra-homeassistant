"""🔌 Home Assistant -laitteen uudelleenkäynnistys ja sammutus omistajan painalluksesta (HALLINTA 139; palvelimella laitteenVirta.js).

🔴 Mikä tahansa epäselvyys estää: komento ajetaan vain, kun jokainen kohta on varmasti kunnossa.
  · Pyyntö on tuore. Ikä lasketaan palvelimen `jaljella_s`-kentästä, matkan viiveestä ja kodin monotonisesta kellosta, ei kodin kellonajasta.
  · Sama tehtävä ajetaan enintään kerran, myös käynnistyksen jälkeen (`klevra.laitevirta`).
  · Ei kesken varmuuskopion, palautuksen, päivityksen, asennuksen, palo- tai vesihälytyksen eikä saunan.
  · Ei, kun koti ohjaa jotain juuri nyt: laite jäisi siihen tilaan ilman valvojaa (laturi, puhallin, lämpöpiiri, tilanne).
  · Sammutus palauttaa ensin lämmityksen ja latauksen aikataulut omaan asetukseensa ja lukee tuloksen takaisin laitteesta.
Komento lähtee vasta, kun palvelin on ottanut kuittauksen vastaan. Juuri ennen sitä tilat tarkistetaan uudelleen.
"""
from __future__ import annotations

import asyncio
import logging
import time

_LOGGER = logging.getLogger(__name__)
LAJIT = {"kaynnista": "reboot", "sammuta": "shutdown"}
#: Palvelin antaa enintään näin pitkän ajan. Suurempi luku on virhe.
JALJELLA_MAX_S = 120
MUISTI = 50
TAKAISINLUKU_S = 20
_ASENNUS = ("asenna", "vaihda", "paivita", "itsepaivita", "hacs", "thread_", "kaynnista")
#: Kuormanhallinnan tilat, joissa laturia ei juuri nyt ohjata.
_KUORMA_LEPAA = ("pois_paalta", "kasin_tauko", "aikataulu_hoitaa", "ei_laturia")


class EiVoi(Exception):
    """Syykoodi palvelimelle (laitteenVirta.SYYT)."""


def jaljella(tiedot, nyt=None) -> float:
    """Sekunteja pyynnön vanhenemiseen. Puuttuva, kelvoton tai arvioimaton → 0."""
    j, viive, saatu = (tiedot.get(k) for k in ("jaljella_s", "_viive", "_saatu"))
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in (j, viive, saatu)) or not 0 < j <= JALJELLA_MAX_S or viive < 0:
        return 0.0
    return j - viive - ((time.monotonic() if nyt is None else nyt) - saatu)


def ominaisuudet(hass) -> bool:
    """Osaako laite sekä käynnistyä uudelleen että sammua Supervisorin kautta?"""
    if "hassio" not in hass.config.components:
        return False
    from homeassistant.components.hassio import get_host_info

    f = (get_host_info(hass) or {}).get("features") or []
    return all(x in f for x in LAJIT.values())


def _varmuuskopio(hass):
    from homeassistant.components.backup import async_get_manager

    tila = str(getattr(async_get_manager(hass).state, "value", ""))
    return None if tila == "idle" else "palautus_kesken" if tila == "restore_backup" else "varmuuskopio_kesken"


async def _supervisorin_tyot(hass):
    """Myös Home Assistantin ulkopuolelta aloitettu kopio, palautus tai päivitys."""
    from .etayhteys import _supervisor

    def nimet(tyot):
        for t in tyot:
            if t.done is False:
                yield str(t.name or "")
            yield from nimet(t.child_jobs)

    kesken = list(nimet((await asyncio.wait_for(_supervisor(hass).jobs.info(), 10)).jobs))
    for sana, syy in (("restore", "palautus_kesken"), ("backup", "varmuuskopio_kesken"), ("update", "paivitys_kesken"), ("install", "paivitys_kesken")):
        if any(sana in n for n in kesken):
            return syy
    return None


def _tilat(hass):
    """Hälytys, päivitys ja sauna Home Assistantin tiloista."""
    from .autopaivitys import esteet

    e = esteet(hass)
    if "palohalytys" in e or "vuoto_tai_palo" in e or any(s.state in ("triggered", "pending") for s in hass.states.async_all("alarm_control_panel")):
        return "halytys"
    a = hass.data.get("klevra_autopaivitys")
    if "paivitys_kesken" in e or (a is not None and a.tila.get("kesken")):
        return "paivitys_kesken"
    return "sauna_kesken" if "sauna" in e or "saunatila" in e else None


def _tehtavat():
    from .hallinta import KESKEN
    from .rinnakkain import NOPEAT_TOIMINNOT, PELKKA_LUKU

    muut = [t for t in KESKEN["toiminnot"] if t != "laite_virta" and t not in PELKKA_LUKU and t not in NOPEAT_TOIMINNOT]
    if not muut:
        return None
    return "paivitys_kesken" if any(t.startswith(_ASENNUS) or "_asenna" in t or "_vaihda" in t for t in muut) else "ohjaus_kesken"


def _laturi_lepaa(kuorma, r) -> bool:
    """Kuormanhallinnan laturi ei varmasti lataa: tuore oma mittaus näyttää nollaa. Puuttuva tai vanha mittaus → ei tiedetä."""
    from .kuormanhallinta import KUORMA_VANHA_S

    raja = 1.0 if r.get("laturi_laji") == "vaiheet" else 200.0      # ampeeria vaihetta kohti tai wattia
    luvut = [kuorma.lukema(e) for e in r.get("laturi") or []]
    return bool(luvut) and all(a is not None and i is not None and i <= KUORMA_VANHA_S and 0 <= a < raja for a, i in luvut)


def _ohjaus(hass):
    """Ohjaako Klevra kodissa jotain laitetta juuri nyt?"""
    d, nyt = hass.data, time.time()
    x = d.get("klevra_lataus")
    if x is not None and any(r["nyt"]["tila"] == "lataa" and "tauko_asti" not in r for r in x.kuvaus()["aikataulut"]):
        return True
    x = d.get("klevra_kuorma")
    if x is not None and any(r.get("tila") not in _KUORMA_LEPAA and not (r.get("tauko_asti") and nyt < r["tauko_asti"])
                             and not _laturi_lepaa(x, r) for r in x.k.a.values()):
        return True
    x = d.get("klevra_laturivahti")
    if x is not None and any(r["lauennut"] for r in x.v.a.values()):
        return True
    x = d.get("klevra_puhaltimet")
    if x is not None and any(x.omat.get(pid) or x.oppivat[pid].tila in ("kay", "kuivaus") for pid in x.data):
        return True
    x = d.get("klevra_lampopiiri")
    if x is not None and (x.j.lopetukset or any(p["kaytossa"] and x._lammittaa(p["rele"], p["toimilaji"]) is not False for p in x.j.piirit.values())):
        return True
    x = d.get("klevra_skene_ajastus")
    if x is not None and x._ajossa:
        return True
    for s in hass.states.async_all(("automation", "script")):
        if s.attributes.get("current") and (str(s.attributes.get("id") or "").startswith("klevra") or s.entity_id.startswith("script.klevra")):
            return True
    return False


async def esto(hass):
    """Miksi virtaa ei nyt katkaista? None = saa. Tila, jota ei voi lukea, estää."""
    try:
        if not ominaisuudet(hass):
            return "ei_supervisoria"
        return _tilat(hass) or _varmuuskopio(hass) or await _supervisorin_tyot(hass) or _tehtavat() or ("ohjaus_kesken" if _ohjaus(hass) else None)
    except Exception as e:  # noqa: BLE001 — epäselvä tila ei saa päästää komentoa läpi
        _LOGGER.warning("laitteen virta: tilaa ei voitu lukea (%s)", type(e).__name__)
        return "tila_ei_tiedossa"


def _perilla(hass, laji, eid, arvo) -> bool:
    s = hass.states.get(eid)
    if s is None or s.state in ("unavailable", "unknown"):
        return False
    if laji in ("hvac", "wh_tila", "kytkin"):
        return s.state == arvo
    nyt = {"lampo": s.attributes.get("temperature"), "preset": s.attributes.get("preset_mode"), "virta": s.state}.get(laji)
    try:
        return abs(float(nyt) - float(arvo)) < 0.26
    except (TypeError, ValueError):
        return nyt is not None and nyt == arvo


async def palauta_aikataulut(hass) -> int:
    """Lämmityksen ja latauksen aikataulut pois ja laitteet omaan asetukseensa. Vain vahvistettu palautus kelpaa."""
    n, odotetut = 0, []
    for avain in ("klevra_lammitys", "klevra_lataus"):
        o = hass.data.get(avain)
        if o is None or not o.a.a:
            continue
        toimet = o.a.poista()
        n += len({t[1] for t in toimet})
        odotetut += toimet
        await o._tee(toimet)
        await o.tallenna()
    raja = time.monotonic() + TAKAISINLUKU_S
    while not all(_perilla(hass, *t) for t in odotetut):
        if time.monotonic() > raja:
            raise EiVoi("aikataulu_ei_palautunut")
        await asyncio.sleep(0.5)
    return n


def _varasto(hass):
    from homeassistant.helpers.storage import Store

    return Store(hass, 1, "klevra.laitevirta")


async def valmistele(hass, tiedot) -> dict:
    """Kaikki ennen komentoa. Palauttaa kuittauksen; muuten EiVoi(syy)."""
    if tiedot.get("laji") not in LAJIT:
        raise EiVoi("ei_onnistunut")
    tid = tiedot.get("_id")
    if tid is None or jaljella(tiedot) <= 0:
        raise EiVoi("vanhentunut")
    v = _varasto(hass)
    ajetut = (await v.async_load() or {}).get("ajetut") or []
    if str(tid) in ajetut:
        raise EiVoi("vanhentunut")
    await v.async_save({"ajetut": [*ajetut, str(tid)][-MUISTI:]})      # ennen komentoa: keskeytynyt ajo ei johda toiseen
    syy = await esto(hass)
    if syy:
        raise EiVoi(syy)
    palautettu = await palauta_aikataulut(hass) if tiedot["laji"] == "sammuta" else 0
    if jaljella(tiedot) <= 0:
        raise EiVoi("vanhentunut")
    m = hass.data.get("klevra_laitemittari")
    alku = (m.arvot if m is not None else {}).get("kaynnistyi")
    return {"kuitattu": True, "palautettu": palautettu, **({"kaynnistyi": alku} if alku else {})}


async def aja(hass, tiedot, perilla) -> bool:
    """Kuittaus on lähdössä. `perilla()` = palvelin otti sen vastaan. Sen jälkeen viimeinen tarkistus ja komento. → lähtikö komento."""
    while not perilla():
        if jaljella(tiedot) <= 0:
            _LOGGER.warning("laitteen virta: palvelin ei ottanut kuittausta vastaan ajoissa, ei tehdä mitään")
            return False
        await asyncio.sleep(0.2)
    syy = await esto(hass)
    if syy or jaljella(tiedot) <= 0:
        _LOGGER.warning("laitteen virta: peruttu juuri ennen komentoa (%s)", syy or "vanhentunut")
        return False
    from .etayhteys import _supervisor

    _LOGGER.warning("Klevra: laite %s omistajan pyynnöstä", "käynnistetään uudelleen" if tiedot["laji"] == "kaynnista" else "sammutetaan")
    try:
        await getattr(_supervisor(hass).host, LAJIT[tiedot["laji"]])()
        return True
    except Exception as e:  # noqa: BLE001 — palvelin toteaa itse, ettei laite sammunut
        _LOGGER.error("laitteen virta: komento ei onnistunut (%s)", type(e).__name__)
        return False
