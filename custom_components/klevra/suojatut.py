"""🧊 LAITTEET, JOIDEN VIRTAA KLEVRA EI KATKAISE (HALLINTA 127, Niko 23.12.2026 klo 13.04: jääkaappi-pakastin ei saa sammua vahingossa).

Palvelin lähettää asukkaan merkitsemät laitteet (`suojatut_aseta`, koko luettelo kerralla). Luettelo säilyy levyllä, joten esto toimii
myös nettikatkon ja uudelleenkäynnistyksen jälkeen. Sama sääntö kuin palvelimella (klevra-home `src/services/suojattuLaite.js`):
  · `kodinkone`: vain päälle kytkentä (`turn_on`) menee läpi. Sammunut jääkaappi on saatava heti takaisin.
  · `energiamittari`: ei ohjata lainkaan.
  · Ryhmä, jonka jäsen on suojattu, on itsekin suojattu.

  · Skriptin, automaation ja tilanteen sisältö luetaan ennen ajoa. Jos sitä ei voi lukea, ajo estetään.

🔴 KOSKEE VAIN KLEVRAN OMIA KUTSUJA. Home Assistantin omaa automaatiota, skriptiä tai tilannetta ei voi estää täältä, joten `viittaukset`
kertoo ne asukkaalle. Kaukosäädin, seinäkytkin ja laitteen oma sovellus toimivat kuten ennen.
🔴 LÄMMITYKSEN JA LATAUKSEN KATKAISU EI JÄÄ KIINNI (`katkaise`): lämpöpiirin, kuormanhallinnan ja latauksen rele saa aina sammuttaa kuorman, vaikka se
olisi merkitty suojatuksi. Muuten lämmitys jäisi päälle tai pääsulake laukeaisi. Päälle kytkentä kulkee eston läpi.
🔴 PALOTURVA EI KULJE TÄMÄN LÄPI (paloturva.py): palohälytyksen ja vuodon toimet ovat tärkeämpiä kuin tämä esto."""
from __future__ import annotations

import hashlib
import json
import logging
import re

_LOGGER = logging.getLogger(__name__)

SUOJATUT_AVAIN = "klevra_suojatut"
KODINKONE, MITTARI = "kodinkone", "energiamittari"
ENTITEETTI = re.compile(r"[a-z0-9_]{1,40}\.[a-z0-9_]{1,214}")
LAITTEITA_MAX = 200
KERROKSIA = 4
SYY = "laite_suojattu"
KAIKKI = "*"
SISALTO = ("script", "automation", "scene")


# Laitteen asetuskytkin, joka ei katkaise virtaa (lapsilukko, merkkivalo). Vain nimetyt ja vain, kun rekisteri sanoo sen asetukseksi: virran kytkin ei koskaan
# ole asetus. Tuntematon kytkin estetään yhä. Sama lista palvelimella (suojattuLaite.js ASETUSKYTKIN).
ASETUSKYTKIN = re.compile(r"switch\.[a-z0-9_]*(child_?lock|lapsilukko|led_indicat(ion|or)|status_indicat(ion|or)|led_disabled?_night|indicator_light|merkkivalo)(_\d+)?")


class SuojattuVirhe(Exception):
    def __init__(self, estetyt=()):
        super().__init__(SYY)
        self.estetyt = list(estetyt)


def sama_nimella(a, b):
    """Saman laitteen osa nimen perusteella: `switch.pistoke_a` ja `switch.pistoke_a_led`. Ei yleistä etuliitettä."""
    x, y = a.split(".", 1)[-1], b.split(".", 1)[-1]
    return bool(x and y) and (x == y or x.startswith(y + "_") or y.startswith(x + "_"))


def puhdista(laitteet):
    """Palvelimen luettelo → {entiteetti: laji}. Kelvoton rivi hylkää koko luettelon: vajaa esto näyttäisi toimivalta."""
    if not isinstance(laitteet, list) or len(laitteet) > LAITTEITA_MAX:
        raise ValueError("suojatut_ei_kelpaa")
    ulos = {}
    for x in laitteet:
        eid, laji = (x.get("id"), x.get("laji")) if isinstance(x, dict) else (None, None)
        if not isinstance(eid, str) or not ENTITEETTI.fullmatch(eid) or laji not in (KODINKONE, MITTARI):
            raise ValueError("suojatut_ei_kelpaa")
        ulos[eid] = laji
    return ulos


def tunniste(laitteet):
    """Luettelon tiiviste: palvelin vertaa sitä omaansa ja lähettää luettelon uudelleen, jos ne eroavat."""
    return hashlib.sha256(json.dumps(sorted(laitteet.items()), separators=(",", ":")).encode()).hexdigest()[:16]


def laji(laitteet, eid, laite_id=lambda _e: None, sama_integraatio=lambda _a, _b: True):
    """🔴 Nimi ei yhdistä kahta eri laitetta: `switch.vallox_pistoke` (mittari) ei estä laitetta `fan.vallox`, kun laiterekisteri tietää ne eri laitteiksi."""
    if eid in laitteet:
        return laitteet[eid]
    oma = laite_id(eid)
    for k, v in laitteet.items():
        toinen = laite_id(k)
        if sama_nimella(k, eid) and not (oma and toinen and oma != toinen):
            return v
        # 🔴 Saman laitteen toisenniminen osa on sama virta (kytkin näytettynä valona). Toinen kytkin samalla laitteella voi olla oma kanavansa.
        if oma and oma == toinen and not (eid.startswith("switch.") and k.startswith("switch.") and sama_integraatio(eid, k)):
            return v
    return None


def estetty(laitteet, eid, palvelu, jasenet=lambda _e: (), laite_id=lambda _e: None, sama_integraatio=lambda _a, _b: True):
    """Estetäänkö palvelu tältä laitteelta? `jasenet(eid)` = ryhmän jäsenet, `laite_id(eid)` = laiterekisterin tunnus. Puhdas."""
    if not laitteet:
        return False
    paalle = palvelu == "turn_on"
    nahty, taso = {eid}, [eid]
    for _ in range(KERROKSIA + 1):
        seuraava = []
        for e in taso:
            v = laji(laitteet, e, laite_id, sama_integraatio)
            if v == MITTARI or (v == KODINKONE and not paalle):
                return True
            for j in jasenet(e) or ():
                if j not in nahty:
                    nahty.add(j)
                    seuraava.append(j)
        taso = seuraava
    return False


def _lista(x):
    return [x] if isinstance(x, str) else [e for e in x if isinstance(e, str)] if isinstance(x, (list, tuple, set)) else []


def suodata(estyyko, data):
    """(data, estetyt): kohteet, joille `estyyko(entiteetti)` on tosi, pois. data None = kaikki kohteet estetty. Puhdas."""
    kohteet = _lista((data or {}).get("entity_id"))
    pois = [e for e in kohteet if estyyko(e)]
    if not pois:
        return data, []
    jaa = [e for e in kohteet if e not in pois]
    return ({**data, "entity_id": jaa} if jaa else None), pois


def _malli(x):
    return isinstance(x, str) and ("{{" in x or "{%" in x)


def _kohdelista(x):
    """Askeleen `entity_id`: Home Assistant hyväksyy myös pilkuin erotetun luettelon, isot kirjaimet ja sanan `all`. Malli jää kokonaiseksi."""
    ulos = []
    for e in _lista(x):
        ulos += [e] if _malli(e) else [KAIKKI if y == "all" else y for y in (z.strip().lower() for z in e.split(",")) if y and y != "none"]
    return ulos


def askelten_kohteet(askeleet, tarkenna=lambda _k, _d: []):
    """Automaation, skriptin tai haaran ohjausaskeleet: [(palvelu, entiteetti)]. `tarkenna(kohde, domain)` avaa laitteen, alueen ja rekisteritunnuksen.
    Ehtoja ja laukaisimia ei lueta. Puhdas."""
    ulos = []

    def kay(x, syvyys=0):
        if syvyys > 14:
            return
        if isinstance(x, list):
            for y in x:
                kay(y, syvyys + 1)
            return
        if not isinstance(x, dict):
            return
        p = x.get("action") if isinstance(x.get("action"), str) else x.get("service") or x.get("service_template")
        if _malli(p):
            ulos.append(("turn_off", f"homeassistant.{KAIKKI}"))      # palvelua ei tiedetä ennen ajoa
            return
        if isinstance(p, str) and "." in p:
            dom, nimi = p.split(".", 1)
            idt = []
            if dom == "script" and nimi not in ("turn_on", "turn_off", "toggle", "reload"):
                ulos.append(("turn_on", p))      # skripti omana palvelunaan: `action: script.siivous`
            for k in (x.get("target"), x.get("data"), x.get("data_template"), x):
                if _malli(k):
                    idt.append(KAIKKI)      # koko kohde on malli
                if isinstance(k, dict):
                    idt += _kohdelista(k.get("entity_id")) + tarkenna(k, dom)
                    if k.get("floor_id") or k.get("label_id"):
                        idt.append(KAIKKI)      # kerroksen tai tunnisteen laitteita ei avata: kaikki palvelun lajin laitteet
            ulos.extend((nimi, f"{dom}.{e}" if e == KAIKKI or "{{" in e or "{%" in e else e) for e in dict.fromkeys(idt))
        elif isinstance(x.get("type"), str) and x.get("device_id") and x.get("domain"):
            # Home Assistantin laitetoiminto: {device_id, domain: switch, type: turn_off, entity_id: <rekisteritunnus>}
            ulos.extend((x["type"], e) for e in dict.fromkeys(tarkenna({"entity_id": x.get("entity_id"), "laitetoiminto": True}, str(x["domain"]))))
        for k, v in x.items():
            if k in ("sequence", "then", "else", "default", "choose", "parallel", "repeat", "actions") or (k == "action" and not isinstance(v, str)):
                kay(v, syvyys + 1)

    kay(askeleet)
    return ulos


class Suojatut:
    """Luettelo muistissa ja levyllä."""

    def __init__(self, hass, varasto=None):
        self.hass = hass
        if varasto is None:
            from homeassistant.helpers.storage import Store

            varasto = Store(hass, 1, "klevra.suojatut")
        self._varasto = varasto
        self._palvelimen = {}

    @property
    def laitteet(self):
        """Palvelimen luettelo ja antennin ohjaukset. 🛰 Starlink-antennin kytkimet ja nappi ovat suojattuja aina, myös ennen kuin palvelin on lähettänyt
        luettelonsa ja silloinkin, kun se on tyhjä (starlink.py): muuten ryhmän sammutus tai automaatio pysäköisi antennin ja katkaisisi kodin netin."""
        from . import starlink

        antennin = starlink.ohjaukset(self.hass)
        return {**self._palvelimen, **{e: MITTARI for e in antennin}} if antennin else self._palvelimen

    @laitteet.setter
    def laitteet(self, arvo):
        self._palvelimen = arvo

    async def lataa(self):
        d = await self._varasto.async_load()
        try:
            self.laitteet = puhdista((d or {}).get("laitteet") or [])
        except ValueError:
            self.laitteet = {}      # tiiviste eroaa palvelimen omasta, joten palvelin lähettää luettelon uudelleen

    async def aseta(self, laitteet):
        uusi = puhdista(laitteet)
        await self._varasto.async_save({"laitteet": [{"id": k, "laji": v} for k, v in uusi.items()]})
        self.laitteet = uusi
        return {"suojattuja": len(uusi), "tunniste": self.tunniste(), "viittaukset": self.viittaukset()}

    def tunniste(self):
        return tunniste(self._palvelimen)      # vain palvelimen luettelo: antennin oma suojaus ei saa muuttaa tiivistettä

    def jasenet(self, eid):
        s = self.hass.states.get(eid)
        a = s.attributes if s is not None else {}
        return _lista(a.get("entity_id")) + (_lista(a.get("jasenet")) if a.get("klevra_ryhma") else [])

    def estetty(self, eid, palvelu, _nahty=()):
        """Suora kohde, ryhmä, malli tai sisältö. 🔴 Skriptin, automaation ja tilanteen sisältö luetaan ajon hetkellä: `script.turn_on` voi sammuttaa jääkaapin."""
        if not self.laitteet or self._asetuskytkin(eid):
            return False
        dom, loppu = eid.split(".", 1) if "." in eid else (eid, "")
        if loppu == KAIKKI or "{{" in loppu or "{%" in loppu:
            # Kohdetta ei tiedetä ennen ajoa: estetään, jos tämän lajin suojattua laitetta ei ole nimeltä suljettu pois mallissa (huoneen valot, `reject`).
            return any(e not in loppu for e in self._lajin_suojatut(dom, palvelu))
        if dom in SISALTO and palvelu not in ("turn_off", "reload"):
            return eid not in _nahty and self._sisalto_estaa(dom, eid, (*_nahty, eid))
        if palvelu != "turn_on" and any(self._oma_ryhma(e) for e in self._perhe(eid)):
            return True
        return estetty(self.laitteet, eid, palvelu, self.jasenet, self.laite_id, self.sama_integraatio) or any(
            j.split(".", 1)[0] in SISALTO and j not in _nahty and self.estetty(j, "turn_on", (*_nahty, eid, j)) for j in self.jasenet(eid))

    def _asetuskytkin(self, eid):
        if eid in self.laitteet or not ASETUSKYTKIN.fullmatch(eid):
            return False
        from homeassistant.helpers import entity_registry as er

        r = er.async_get(self.hass).async_get(eid)
        return r is not None and r.entity_category == "config"

    def _perhe(self, eid):
        """Entiteetti ja sen jäsenet, enintään KERROKSIA tasoa."""
        nahty, taso = {eid}, [eid]
        for _ in range(KERROKSIA):
            taso = [j for e in taso for j in self.jasenet(e) if j not in nahty]
            nahty.update(taso)
        return nahty

    def _suojattu_samassa_integraatiossa(self, eid):
        """Onko suojattu laite samassa integraatiossa? Kodissa oleva suojattu, jota rekisteri ei tunne, lasketaan mukaan varmuuden vuoksi."""
        from homeassistant.helpers import entity_registry as er

        r = er.async_get(self.hass)
        rivi = r.async_get(eid)
        if rivi is None:
            return False
        return any(x.platform == rivi.platform if (x := r.async_get(k)) is not None else self.hass.states.get(k) is not None for k in self.laitteet)

    def _oma_ryhma(self, eid):
        """Integraation oma ryhmä (Zigbee2MQTT, Hue-huone, ZHA) näyttää yhdeltä laitteelta eikä kerro jäseniään: estetään, jos samassa integraatiossa on suojattu laite."""
        from homeassistant.helpers import device_registry as dr, entity_registry as er

        r = er.async_get(self.hass)
        rivi, s = r.async_get(eid), self.hass.states.get(eid)
        if rivi is None or not self._suojattu_samassa_integraatiossa(eid):
            return False
        a = s.attributes if s is not None else {}
        laite = dr.async_get(self.hass).async_get(rivi.device_id) if rivi.device_id else None
        return (a.get("is_hue_group") is True or str(a.get("hue_type") or "").lower() in ("room", "zone", "bridge_home")
                or bool(re.fullmatch(r"(zigbee )?group", str((None if getattr(laite, "parent_device_id", None) else getattr(laite, "model", None)) or "").strip(), re.I))
                or (rivi.platform == "zha" and rivi.device_id is None))

    def _lajin_suojatut(self, dom, palvelu):
        idt = set(self.laitteet) | {s.entity_id for s in self.hass.states.async_all()}
        return [e for e in idt if (dom == "homeassistant" or e.split(".", 1)[0] == dom) and estetty(self.laitteet, e, palvelu, laite_id=self.laite_id, sama_integraatio=self.sama_integraatio)]

    def _sisalto_estaa(self, dom, eid, nahty):
        if dom == "scene":
            return self._tilanne_estaa(eid)
        askeleet = self._askeleet(dom, eid)
        if askeleet is None:
            return len(nahty) <= 1 or self.hass.states.get(eid) is not None      # sisältöä ei voi lukea: estetään
        return len(nahty) > 6 or any(self.estetty(x, p, nahty) for p, x in askelten_kohteet(askeleet, self._tarkenna))

    def _askeleet(self, dom, eid):
        for e in list(getattr(self.hass.data.get(dom), "entities", None) or []):
            if getattr(e, "entity_id", None) == eid:
                raaka = getattr(e, "raw_config", None)
                raaka = raaka if isinstance(raaka, dict) else {}
                return raaka.get("actions") or raaka.get("action") or raaka.get("sequence")
        return None

    def _tilanne_estaa(self, eid):
        """Home Assistantin tilanne kertoo jokaisen jäsenen kohdetilan. Muun tilanteen (esim. Hue) jäsenen kohdetilaa ei tiedetä: jäsenyys riittää estoon."""
        tilat = {}
        for a in getattr(self.hass.data.get("scene"), "entities", None) or []:
            if getattr(a, "entity_id", None) == eid:
                tilat = getattr(getattr(a, "scene_config", None), "states", None) or {}
        jasenet = self.jasenet(eid)
        if not jasenet and not tilat and self._suojattu_samassa_integraatiossa(eid):
            return True      # integraation oma tilanne (Hue, Zigbee2MQTT) ei kerro jäseniään
        for j in jasenet:
            t = tilat.get(j)
            if self.estetty(j, "turn_on" if getattr(t, "state", None) == "on" else "turn_off", (eid,)):
                return True
        return False

    def sama_integraatio(self, a, b):
        """Kaksi kytkintä samalla laitteella: eri integraatiosta tuleva on sama rele, saman integraation toinen voi olla oma kanavansa."""
        from homeassistant.helpers import entity_registry as er

        r = er.async_get(self.hass)
        x, y = r.async_get(a), r.async_get(b)
        return x is None or y is None or x.platform == y.platform

    def laite_id(self, eid):
        from homeassistant.helpers import entity_registry as er

        r = er.async_get(self.hass).async_get(eid)
        return r.device_id if r is not None else None

    # ── Home Assistantin omat säännöt, jotka yhä ohjaavat suojattua laitetta ──

    def _tarkenna(self, k, domain):
        """Laite, alue ja rekisteritunnus → entiteetit. Alue ja laite koskevat vain palvelun omaa domainia (homeassistant.* = kaikki)."""
        from homeassistant.helpers import device_registry as dr, entity_registry as er

        r, ulos = er.async_get(self.hass), []
        for e in _lista(k.get("entity_id")):
            rivi = r.entities.get_entry(e)
            if rivi is not None:
                ulos.append(rivi.entity_id)
            elif k.get("laitetoiminto") and "." in e:
                ulos.append(e)
        osuu = lambda e: domain in ("homeassistant", e.domain)  # noqa: E731
        for d in _lista(k.get("device_id")):
            ulos += [e.entity_id for e in er.async_entries_for_device(r, d) if osuu(e)]
        for a in _lista(k.get("area_id")):
            ulos += [e.entity_id for e in er.async_entries_for_area(r, a) if osuu(e)]
            for d in dr.async_entries_for_area(dr.async_get(self.hass), a):
                ulos += [e.entity_id for e in er.async_entries_for_device(r, d.id) if osuu(e) and e.area_id is None]
        return ulos

    def viittaukset(self):
        """[{laji: automaatio|skripti|tilanne|ryhma, id, nimi, laite, varma}] – mitkä HA:n säännöt voivat yhä katkaista virran.
        `varma: False` = laite mainitaan, mutta toimintoa ei voitu lukea (esim. valmis malli)."""
        if not self.laitteet:
            return []
        ulos = []

        def lisaa(laji_, s, laite, varma=True):
            rivi = {"laji": laji_, "id": s.entity_id, "nimi": str(s.attributes.get("friendly_name") or s.entity_id)[:80], "laite": laite, "varma": varma}
            if laji_ == "automaatio" and s.attributes.get("id"):
                rivi["tunnus"] = str(s.attributes["id"])[:80]      # automations.yaml:n id: tällä Klevra osoittaa automaation, kun asukas irrottaa laitteen siitä
            ulos.append(rivi)

        for dom, laji_ in (("automation", "automaatio"), ("script", "skripti")):
            komponentti = self.hass.data.get(dom)
            for e in list(getattr(komponentti, "entities", None) or []):
                s = self.hass.states.get(getattr(e, "entity_id", "") or "")
                if s is None:
                    continue
                raaka = getattr(e, "raw_config", None)
                raaka = raaka if isinstance(raaka, dict) else {}
                askeleet = raaka.get("actions") or raaka.get("action") or raaka.get("sequence")
                if askeleet:
                    osuma = next((x for p, x in askelten_kohteet(askeleet, self._tarkenna) if self.estetty(x, p)), None)
                    if osuma:
                        lisaa(laji_, s, osuma)
                    continue
                osuma = next((x for x in (getattr(e, "referenced_entities", None) or ()) if laji(self.laitteet, x, self.laite_id)), None)
                if osuma:
                    lisaa(laji_, s, osuma, varma=False)
        for s in self.hass.states.async_all():
            dom = s.entity_id.split(".", 1)[0]
            if dom in ("automation", "script") or (dom == "scene" and not self._tilanne_estaa(s.entity_id)):
                continue
            osuma = next((x for x in self.jasenet(s.entity_id) if self.estetty(x, "turn_off")), None)
            if osuma:
                lisaa("tilanne" if dom == "scene" else "ryhma", s, osuma)
        return ulos[:100]


def olio(hass):
    return (getattr(hass, "data", None) or {}).get(SUOJATUT_AVAIN)


def estaa(hass, eid, palvelu):
    """Tarkistus ennen kutsua. Ilman luetteloa ei estetä mitään."""
    o = olio(hass)
    return bool(o is not None and o.estetty(eid, palvelu))


# 🔌 Omistaja sammuttaa kodinkoneen virran laitteen asetuksista (Niko 23.12.2026: «sen saa asetuksista sammutettua»). Merkki tulee vain palvelimen komennossa,
# ei koskaan kotiverkosta (lahi.py), automaatiosta eikä ajastuksesta. Kylmälaitteen palvelin hylkää jo itse.
VIRTA_KENTTA = "klevra_virta_asetuksista"


def virta_luvattu(laitteet, palvelu, data, luvattu):
    """Vain yhden, juuri kodinkoneeksi merkityn laitteen `turn_off`. Ei energiamittaria, ryhmää eikä laitteen muuta osaa. Puhdas."""
    kohteet = _lista((data or {}).get("entity_id"))
    return luvattu is True and palvelu == "turn_off" and len(kohteet) == 1 and laitteet.get(kohteet[0]) == KODINKONE


async def kutsu(hass, domain, palvelu, data, virta_asetuksista=False, **kw):
    """`hass.services.async_call` suojattujen ohi: ryhmästä jää suojattu pois, yksittäinen suojattu → SuojattuVirhe."""
    from . import starlink

    data, antennin = starlink.ilman_ohjausta(hass, data, domain)      # 🛰 antennin pysäköintiä ja uudelleenkäynnistystä Klevra ei tee (starlink.py)
    if data is None:
        raise SuojattuVirhe(antennin)
    o = olio(hass)
    if o is not None and o.laitteet and not virta_luvattu(o.laitteet, palvelu, data, virta_asetuksista):
        uusi, pois = suodata(lambda e: any(o.estetty(f"{domain}.{KAIKKI}" if x == KAIKKI else x, palvelu) for x in _kohdelista(e)), data)
        if uusi is None:
            raise SuojattuVirhe(pois)
        data = uusi
    return await hass.services.async_call(domain, palvelu, data, **kw)


async def katkaise(hass, domain, palvelu, data, **kw):
    """Lämmitys tai lataus POIS: menee aina läpi. `palvelu` on releen komento, joten NO-toimilajilla se on `turn_on`. Suojatusta releestä varoitus lokiin kerran.
    🛰 Antennin kytkin ei ole lämmityksen eikä latauksen rele, joten sitä ei ohjata tätäkään kautta."""
    from . import starlink

    if starlink.on_ohjaus(hass, (data or {}).get("entity_id")):
        raise SuojattuVirhe([str((data or {}).get("entity_id"))])
    try:
        o, eid = olio(hass), str((data or {}).get("entity_id"))
        if o is not None and o.laitteet and any(o.estetty(eid, p) for p in ("turn_on", "turn_off")):
            kerrottu = hass.data.setdefault(SUOJATUT_AVAIN + "_releet", set())
            if eid not in kerrottu:
                kerrottu.add(eid)
                _LOGGER.warning("suojattu laite %s on lämmityksen tai latauksen releenä: katkaisu menee silti läpi. Poista merkintä tai vaihda rele", eid)
    except Exception:  # noqa: BLE001 – varoitus ei saa estää katkaisua
        _LOGGER.exception("suojatun releen tarkistus epäonnistui")
    return await hass.services.async_call(domain, palvelu, data, **kw)
