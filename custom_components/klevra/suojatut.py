"""🧊 LAITTEET, JOIDEN VIRTAA KLEVRA EI KATKAISE (HALLINTA 127, Niko 23.12.2026 klo 13.04: jääkaappi-pakastin ei saa sammua vahingossa).

Palvelin lähettää asukkaan merkitsemät laitteet (`suojatut_aseta`, koko luettelo kerralla). Luettelo säilyy levyllä, joten esto toimii
myös nettikatkon ja uudelleenkäynnistyksen jälkeen. Sama sääntö kuin palvelimella (klevra-home `src/services/suojattuLaite.js`):
  · `kodinkone`: vain päälle kytkentä (`turn_on`) menee läpi. Sammunut jääkaappi on saatava heti takaisin.
  · `energiamittari`: ei ohjata lainkaan.
  · Ryhmä, jonka jäsen on suojattu, on itsekin suojattu.

🔴 KOSKEE VAIN KLEVRAN OMIA KUTSUJA. Home Assistantin omaa automaatiota, skriptiä tai tilannetta ei voi estää täältä, joten `viittaukset`
kertoo ne asukkaalle. Kaukosäädin, seinäkytkin ja laitteen oma sovellus toimivat kuten ennen.
🔴 PALOTURVA EI KULJE TÄMÄN LÄPI (paloturva.py): palohälytyksen ja vuodon toimet ovat tärkeämpiä kuin tämä esto."""
from __future__ import annotations

import hashlib
import json
import re

SUOJATUT_AVAIN = "klevra_suojatut"
KODINKONE, MITTARI = "kodinkone", "energiamittari"
ENTITEETTI = re.compile(r"[a-z0-9_]{1,40}\.[a-z0-9_]{1,214}")
LAITTEITA_MAX = 200
KERROKSIA = 4
SYY = "laite_suojattu"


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


def laji(laitteet, eid, laite_id=lambda _e: None):
    """🔴 Nimi ei yhdistä kahta eri laitetta: `switch.vallox_pistoke` (mittari) ei estä laitetta `fan.vallox`, kun laiterekisteri tietää ne eri laitteiksi."""
    if eid in laitteet:
        return laitteet[eid]
    oma = laite_id(eid)
    for k, v in laitteet.items():
        if sama_nimella(k, eid):
            toinen = laite_id(k)
            if not (oma and toinen and oma != toinen):
                return v
    return None


def estetty(laitteet, eid, palvelu, jasenet=lambda _e: (), laite_id=lambda _e: None):
    """Estetäänkö palvelu tältä laitteelta? `jasenet(eid)` = ryhmän jäsenet, `laite_id(eid)` = laiterekisterin tunnus. Puhdas."""
    if not laitteet:
        return False
    paalle = palvelu == "turn_on"
    nahty, taso = {eid}, [eid]
    for _ in range(KERROKSIA + 1):
        seuraava = []
        for e in taso:
            v = laji(laitteet, e, laite_id)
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


def suodata(laitteet, palvelu, data, jasenet=lambda _e: (), laite_id=lambda _e: None):
    """(data, estetyt): suojatut pois kohteista. data None = kaikki kohteet estetty. Puhdas."""
    kohteet = _lista((data or {}).get("entity_id"))
    pois = [e for e in kohteet if estetty(laitteet, e, palvelu, jasenet, laite_id)]
    if not pois:
        return data, []
    jaa = [e for e in kohteet if e not in pois]
    return ({**data, "entity_id": jaa} if jaa else None), pois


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
        p = x.get("action") if isinstance(x.get("action"), str) else x.get("service")
        if isinstance(p, str) and "." in p:
            dom, nimi = p.split(".", 1)
            idt = []
            for k in (x.get("target"), x.get("data"), x):
                if isinstance(k, dict):
                    idt += _lista(k.get("entity_id")) + tarkenna(k, dom)
            ulos.extend((nimi, e) for e in dict.fromkeys(idt))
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
        self.laitteet = {}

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
        return tunniste(self.laitteet)

    def jasenet(self, eid):
        s = self.hass.states.get(eid)
        a = s.attributes if s is not None else {}
        return _lista(a.get("entity_id")) + (_lista(a.get("jasenet")) if a.get("klevra_ryhma") else [])

    def estetty(self, eid, palvelu):
        return estetty(self.laitteet, eid, palvelu, self.jasenet, self.laite_id)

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
            if dom in ("automation", "script"):
                continue
            osuma = next((x for x in self.jasenet(s.entity_id) if self.estetty(x, "turn_off")), None)
            if osuma:
                lisaa("tilanne" if dom == "scene" else "ryhma", s, osuma, varma=dom != "scene")      # tilanteen kohdetila ei näy attribuuteissa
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
    o = olio(hass)
    if o is not None and o.laitteet and not virta_luvattu(o.laitteet, palvelu, data, virta_asetuksista):
        uusi, pois = suodata(o.laitteet, palvelu, data, o.jasenet, o.laite_id)
        if uusi is None:
            raise SuojattuVirhe(pois)
        data = uusi
    return await hass.services.async_call(domain, palvelu, data, **kw)
