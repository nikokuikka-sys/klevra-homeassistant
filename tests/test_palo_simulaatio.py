"""🔥 PALOTURVAN JA VESIVUODON SIMULAATIO (1.59.0).

Niko 16.12.2026: «palovaroittimen kuittaaminen ainakin Homey ei toiminut ollenkaan kunnolla … sitä ei saanut nollattua
muuta kun resetoilla koko laitteen … voisiko nämä varoittimet saada puhumaan että asunnossa on palohälytys huoneessa se
ja se.»

Ajetaan lisäosan OIKEA HA-kerros (`paloturva.py`) ja säännöt (`paloturvasaannot.py`) Home Assistantin mallissa:
tilat, palvelukutsut (jotka muuttavat tilaa kuten HA), tapahtumaväylä, tehtävät ja kello. Skenaariot:
  savu → kuulutus ja valot · kuittaus → hiljaisuus · toinen huone → uusi hälytys · savu pois → palautus ·
  nettikatko · ei kaiuttimia · ei venttiiliä · vuoto → sulku → avaa (+ uudelleenkäynnistys kesken hälytyksen).
"""
import asyncio
import collections
import sys
import types

import pytest

from test_silta import _lataa


# ── Home Assistantin malli ──────────────────────────────────────────────────

def _moduuli(nimi, **attr):
    m = sys.modules.get(nimi) or types.ModuleType(nimi)
    for k, v in attr.items():
        setattr(m, k, v)
    sys.modules[nimi] = m
    return m


class Varasto:
    levy = {}

    def __init__(self, _hass, _versio, avain):
        self.avain = avain

    async def async_load(self):
        return Varasto.levy.get(self.avain)

    async def async_save(self, data):
        import json

        Varasto.levy[self.avain] = json.loads(json.dumps(data))


_moduuli("homeassistant")
_moduuli("homeassistant.core", callback=lambda f: f)
_moduuli("homeassistant.helpers")
_moduuli("homeassistant.helpers.event", async_track_time_interval=lambda hass, f, vali: (lambda: None),
         async_track_state_change_event=lambda hass, e, f: (lambda: None))
_moduuli("homeassistant.helpers.storage", Store=Varasto)

const = _lataa("const")
S = _lataa("paloturvasaannot")
P = _lataa("paloturva")


class Kello:
    t = 1_765_900_000.0


P.time = types.SimpleNamespace(time=lambda: Kello.t)
P._tunti = lambda: 12


class Tila:
    def __init__(self, entity_id, state, attributes=None):
        self.entity_id, self.state, self.attributes = entity_id, state, dict(attributes or {})


class Tilat:
    def __init__(self, hass):
        self.hass, self.t = hass, {}

    def get(self, eid):
        return self.t.get(eid)

    def async_all(self, domain=None):
        return [x for e, x in self.t.items() if domain is None or e.split(".", 1)[0] == domain]


class Palvelut:
    def __init__(self, hass):
        self.hass, self.kutsut, self.rikki = hass, [], set()
        self.saatavilla = {"light": {"turn_on": 1}, "tts": {"speak": 1}, "notify": {"mobile_app_niko": 1, "persistent_notification": 1}}

    def async_services(self):
        return self.saatavilla

    def has_service(self, d, p):
        return p in self.saatavilla.get(d, {})

    async def async_call(self, domain, palvelu, data, blocking=False, context=None):
        self.kutsut.append((domain, palvelu, data))
        if (domain, palvelu) in self.rikki:
            raise RuntimeError("laite ei vastaa")
        eidit = data.get("entity_id")
        eidit = [eidit] if isinstance(eidit, str) else list(eidit or [])
        uusi = {("light", "turn_on"): "on", ("fan", "turn_off"): "off", ("fan", "turn_on"): "on",
                ("valve", "close_valve"): "closed", ("valve", "open_valve"): "open",
                ("switch", "turn_off"): "off", ("switch", "turn_on"): "on", ("siren", "turn_off"): "off"}.get((domain, palvelu))
        for e in eidit:
            t = self.hass.states.get(e)
            if t is None:
                continue
            if uusi:
                self.hass.aseta(e, uusi, t.attributes)
            if (domain, palvelu) == ("media_player", "volume_set"):
                t.attributes["volume_level"] = data["volume_level"]


class Vayla:
    def __init__(self):
        self.kuuntelijat, self.tapahtumat = {}, []

    def async_listen(self, laji, f):
        self.kuuntelijat.setdefault(laji, []).append(f)
        return lambda: self.kuuntelijat[laji].remove(f)

    def async_fire(self, laji, data=None):
        self.tapahtumat.append((laji, data or {}))
        for f in list(self.kuuntelijat.get(laji, [])):
            f(types.SimpleNamespace(data=data or {}))


class Hass:
    def __init__(self):
        self.states, self.services, self.bus = Tilat(self), Palvelut(self), Vayla()
        self.data, self.tehtavat = {}, []

    def async_create_task(self, coro):
        self.tehtavat.append(coro)

    async def valmis(self):
        while self.tehtavat:
            c = self.tehtavat.pop(0)
            await c

    def aseta(self, eid, tila, attr=None):
        vanha = self.states.get(eid)
        uusi = Tila(eid, tila, attr if attr is not None else (vanha.attributes if vanha else {}))
        self.states.t[eid] = uusi
        self.bus.async_fire("state_changed", {"entity_id": eid, "old_state": vanha, "new_state": uusi})


class Puhaltimet:
    def __init__(self):
        self.tauko = []

    async def aseta_palotauko(self, paalla):
        self.tauko.append(paalla)


class Silta:
    def __init__(self, hass, verkko=True):
        self.hass, self.verkko, self.lahetetyt = hass, verkko, []

    async def laheta_ilmoitukset_heti(self):
        pt = self.hass.data["klevra_paloturva"]
        if not self.verkko:
            return            # nettikatko: rivit jäävät jonoon (oikea silta: _ilmoitukset_valmis(ok=False))
        self.lahetetyt += pt.ilmoitukset
        pt.ilmoitukset = []


HUONEET = {"binary_sensor.keittio_savu": "Keittiö", "binary_sensor.olohuone_savu": "Olohuone",
           "binary_sensor.makuuhuone_savu": "Makuuhuone", "binary_sensor.kph_vuoto": "Kylpyhuone",
           "binary_sensor.keittio_vuoto": "Keittiö", "binary_sensor.eteinen_hakavaroitin": "Eteinen"}
LAITTEET = {
    # Keittiön varoittimessa on hiljennysnappi ja testinappi (testiä ei koskaan paineta).
    "binary_sensor.keittio_savu": [
        {"entity_id": "binary_sensor.keittio_savu", "nimi": "Keittiön palovaroitin"},
        {"entity_id": "button.keittio_savu_silence", "nimi": "Silence"},
        {"entity_id": "button.keittio_savu_test", "nimi": "Test alarm"},
        {"entity_id": "sensor.keittio_savu_battery", "nimi": "Paristo", "device_class": "battery"}],
    # Olohuoneen varoitin (ZHA IAS WD): siren-entiteetti.
    "binary_sensor.olohuone_savu": [
        {"entity_id": "binary_sensor.olohuone_savu", "nimi": "Olohuoneen palovaroitin"},
        {"entity_id": "siren.olohuone_savu", "nimi": "Siren"}],
    # Makuuhuoneen varoittimessa ei ole etähiljennystä → sovellus neuvoo painamaan varoittimen nappia.
}


def koti(kaiuttimet=True, venttiili=True, verkko=True, halytin_vuoto=False):
    Varasto.levy = {}
    hass = Hass()
    a = hass.aseta
    for eid in ("binary_sensor.keittio_savu", "binary_sensor.olohuone_savu", "binary_sensor.makuuhuone_savu"):
        a(eid, "off", {"device_class": "smoke", "friendly_name": eid.split(".")[1].replace("_", " ").capitalize()})
    a("binary_sensor.eteinen_hakavaroitin", "off", {"device_class": "carbon_monoxide", "friendly_name": "Häkävaroitin"})
    a("binary_sensor.kph_vuoto", "off", {"device_class": "moisture", "friendly_name": "Suihkun vuotoanturi"})
    a("binary_sensor.keittio_vuoto", "off", {"device_class": "moisture", "friendly_name": "Tiskikoneen vuotoanturi"})
    a("binary_sensor.etuovi", "off", {"device_class": "door", "friendly_name": "Etuovi"})
    a("sensor.keittio_savu_battery", "87", {"device_class": "battery"})
    a("light.keittio", "off", {}); a("light.olohuone", "on", {}); a("light.kaikki", "on", {"entity_id": ["light.keittio", "light.olohuone"]})
    a("fan.ilmanvaihto", "on", {"friendly_name": "Vallox"}); a("fan.makuuhuone", "off", {})
    a("siren.olohuone_savu", "on", {})
    a("lock.etuovi", "locked", {"friendly_name": "Etuovi"})
    a("valve.gas_main", "open", {"device_class": "gas"})
    if venttiili:
        a("valve.vesi_paaventtiili", "open", {"device_class": "water", "friendly_name": "Vesiventtiili"})
    if kaiuttimet:
        a("media_player.olohuone", "idle", {"volume_level": 0.3, "friendly_name": "Olohuoneen kaiutin"})
        a("media_player.keittio", "playing", {"volume_level": 0.5, "friendly_name": "Keittiön kaiutin"})
        a("media_player.vanha_tv", "unavailable", {})
        a("tts.google_translate_fi_fi", "unknown", {})
    hass.data["klevra_puhaltimet"] = Puhaltimet()
    hass.data[const.DOMAIN] = {"entry": Silta(hass, verkko)}
    if halytin_vuoto:
        hass.data["klevra_halytin"] = types.SimpleNamespace(h=types.SimpleNamespace(
            anturit=[{"entity": "binary_sensor.kph_vuoto", "laji": "vuoto"}], sireeni=None))
    pt = P.PaloturvaHallinta(hass)
    pt.huone = lambda eid: HUONEET.get(eid)
    pt._laitteen_entiteetit = lambda eid: LAITTEET.get(eid, [])
    asyncio.run(pt.lataa())
    hass.data["klevra_paloturva"] = pt
    pt.aloita()
    hass.services.kutsut.clear()
    return hass, pt


def aja(hass, f=None):
    async def _a():
        tulos = await f if f is not None else None
        await hass.valmis()
        return tulos
    return asyncio.run(_a())


def kutsut(hass, domain=None, palvelu=None):
    return [k for k in hass.services.kutsut if (domain is None or k[0] == domain) and (palvelu is None or k[1] == palvelu)]


def kuulutukset(hass):
    return [k[2]["message"] for k in kutsut(hass, "tts")]


def sekunnit(hass, pt, n):
    for _ in range(n):
        Kello.t += 1
        pt._sekunti(None)
    aja(hass)


# ── 1. Savu → kuulutus, valot, ilmanvaihto, ilmoitus ────────────────────────

def test_savu_kuuluttaa_huoneen_sytyttaa_valot_ja_sammuttaa_ilmanvaihdon():
    hass, pt = koti()
    hass.aseta("binary_sensor.keittio_savu", "on")
    aja(hass)
    assert kuulutukset(hass) == ["Palohälytys! Keittiö: savua havaittu. Poistu asunnosta."]
    speak = kutsut(hass, "tts", "speak")[0][2]
    assert speak["language"] == "fi" and speak["entity_id"] == "tts.google_translate_fi_fi"
    assert sorted(speak["media_player_entity_id"]) == ["media_player.keittio", "media_player.olohuone"]   # ei tavoittamatonta TV:tä
    assert kutsut(hass, "media_player", "volume_set")[0][2]["volume_level"] == 1.0
    valot = kutsut(hass, "light", "turn_on")[0][2]
    assert valot == {"entity_id": ["light.keittio", "light.olohuone"], "brightness_pct": 100}     # ei valoryhmää
    assert kutsut(hass, "fan", "turn_off") == [("fan", "turn_off", {"entity_id": "fan.ilmanvaihto"})]
    assert hass.data["klevra_puhaltimet"].tauko == [True]
    # 🔴 Etuovea ei avata automaattisesti.
    assert not kutsut(hass, "lock")
    lahti = hass.data[const.DOMAIN]["entry"].lahetetyt
    assert len(lahti) == 1 and lahti[0]["laji"] == "halytin" and lahti[0]["aihe"] == "palo" and lahti[0]["kriittinen"]
    assert lahti[0]["otsikko"] == "🔥 Palohälytys: Keittiö" and lahti[0]["huoneet"] == ["Keittiö"]
    comp = kutsut(hass, "notify", "mobile_app_niko")[0][2]
    assert comp["data"]["push"]["sound"]["critical"] == 1
    assert ("klevra_palohalytys", {"huoneet": ["Keittiö"], "laji": "savu", "anturit": ["binary_sensor.keittio_savu"]}) in hass.bus.tapahtumat


def test_kuulutus_toistuu_30_s_valein_kunnes_kuitataan():
    hass, pt = koti()
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    sekunnit(hass, pt, 29)
    assert len(kuulutukset(hass)) == 1
    sekunnit(hass, pt, 1)
    assert len(kuulutukset(hass)) == 2
    sekunnit(hass, pt, 60)
    assert len(kuulutukset(hass)) == 4


# ── 2. Kuittaus → hiljaisuus ────────────────────────────────────────────────

def test_kuittaus_hiljentaa_heti_vaikka_varoitin_soi_yha():
    hass, pt = koti()
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    hass.services.kutsut.clear()
    tulos = aja(hass, pt.kuittaa(kuka="Niko"))
    # Varoittimen oma hiljennysnappi painettiin, testinappia ei koskaan.
    assert ("button", "press", {"entity_id": "button.keittio_savu_silence"}) in hass.services.kutsut
    assert not any("test" in str(k[2]) for k in kutsut(hass, "button"))
    assert tulos == {"hiljennetyt": [{"entity": "binary_sensor.keittio_savu", "nimi": "Keittio savu", "etana": True}], "kuitattu": True}
    # Kuulutus seis ja äänenvoimakkuudet takaisin.
    assert kutsut(hass, "media_player", "media_stop")
    palautetut = {k[2]["entity_id"]: k[2]["volume_level"] for k in kutsut(hass, "media_player", "volume_set")}
    assert palautetut == {"media_player.olohuone": 0.3, "media_player.keittio": 0.5}
    assert kuulutukset(hass) == [P.KERRAN["halytys_kuitattu"]] and "ohi" not in P.KERRAN["halytys_kuitattu"] and "päättynyt" not in P.KERRAN["halytys_kuitattu"]
    hass.services.kutsut.clear()
    sekunnit(hass, pt, 120)
    assert kuulutukset(hass) == []
    k = pt.kuvaus()
    assert not k["aktiivinen"] and k["kuittaaja"] == "Niko" and k["kuitatut"] == ["binary_sensor.keittio_savu"]
    # Ilmanvaihto pysyy pois, kunnes savu on poistunut (kuittaus vain hiljentää).
    assert k["toimet_paalla"] and not kutsut(hass, "fan", "turn_on")
    # Ilmoitus kuittauksesta (ei kriittinen).
    viimeinen = hass.data[const.DOMAIN]["entry"].lahetetyt[-1]
    assert viimeinen["aihe"] == "palo_kuitattu" and not viimeinen["kriittinen"]


def test_varoitin_ilman_etahiljennysta_kerrotaan_sovellukselle():
    hass, pt = koti()
    hass.aseta("binary_sensor.makuuhuone_savu", "on"); aja(hass)
    tulos = aja(hass, pt.kuittaa())
    assert tulos["hiljennetyt"] == [{"entity": "binary_sensor.makuuhuone_savu", "nimi": "Makuuhuone savu", "etana": False}]
    v = {x["entity"]: x for x in pt.kuvaus()["varoittimet"]}
    assert v["binary_sensor.keittio_savu"]["hiljennys"] and v["binary_sensor.olohuone_savu"]["hiljennys"]
    assert not v["binary_sensor.makuuhuone_savu"]["hiljennys"] and not pt.kuvaus()["hiljennys_kaikki"]
    assert v["binary_sensor.keittio_savu"]["paristo"] == 87 and v["binary_sensor.keittio_savu"]["huone"] == "Keittiö"


def test_zha_sireeni_hiljennetaan():
    hass, pt = koti()
    hass.aseta("binary_sensor.olohuone_savu", "on"); aja(hass)
    aja(hass, pt.kuittaa())
    assert ("siren", "turn_off", {"entity_id": "siren.olohuone_savu"}) in hass.services.kutsut


def test_kuittaus_kotiverkosta_tapahtumalla_toimii_ilman_pilvea():
    hass, pt = koti(verkko=False)
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    hass.bus.async_fire("klevra_palo_kuittaa", {"kuka": "Paneeli"}); aja(hass)
    assert not pt.p.aktiivinen and pt.p.kuittaaja == "Paneeli"


# ── 3. Toinen huone → uusi hälytys ──────────────────────────────────────────

def test_kuitattu_ei_laukea_uudelleen_mutta_toinen_huone_laukaisee():
    hass, pt = koti()
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    aja(hass, pt.kuittaa())
    hass.services.kutsut.clear()
    # Sama varoitin värähtää (tavoittamaton → on): ei uutta hälytystä saman tapahtuman aikana.
    hass.aseta("binary_sensor.keittio_savu", "unavailable"); hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    sekunnit(hass, pt, 60)
    assert kuulutukset(hass) == [] and not pt.p.aktiivinen
    # Olohuoneessa uusi savuhavainto → uusi hälytys, kuulutus vain uudesta huoneesta.
    hass.aseta("binary_sensor.olohuone_savu", "on"); aja(hass)
    assert pt.p.aktiivinen and kuulutukset(hass) == ["Palohälytys! Olohuone: savua havaittu. Poistu asunnosta."]
    assert kutsut(hass, "light", "turn_on")


def test_kaksi_huonetta_samassa_halytyksessa_kuulutetaan_molemmat():
    hass, pt = koti()
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    Kello.t += 5
    hass.aseta("binary_sensor.olohuone_savu", "on"); aja(hass)
    assert kuulutukset(hass)[-1] == "Palohälytys! Keittiö ja Olohuone: savua havaittu. Poistu asunnosta."
    assert len(kutsut(hass, "light", "turn_on")) == 1          # alkutoimet vain kerran
    assert hass.data[const.DOMAIN]["entry"].lahetetyt[-1]["otsikko"] == "🔥 Palohälytys: Olohuone"


def test_hakavaroitin_kuuluttaa_hakahalytyksen():
    hass, pt = koti()
    hass.aseta("binary_sensor.eteinen_hakavaroitin", "on"); aja(hass)
    assert kuulutukset(hass) == ["Häkähälytys! Eteinen: häkää havaittu. Poistu asunnosta."]


# ── 4. Savu pois → palautus ─────────────────────────────────────────────────

def test_savu_pois_ei_lopeta_halytysta_ennen_kuittausta():
    """Niko 18.12.2026: hälytys toistuu, kunnes se kuitataan. Ennen versiota 1.167.0 varoittimen palautuminen lopetti sen."""
    hass, pt = koti()
    lahti = hass.data[const.DOMAIN]["entry"].lahetetyt
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    hass.services.kutsut.clear()
    hass.aseta("binary_sensor.keittio_savu", "off"); aja(hass)
    k = pt.kuvaus()
    assert k["aktiivinen"] is True and k["normaalit"] is True and k["huoneet"] == ["Keittiö"]
    assert not hass.services.kutsut and [i["aihe"] for i in lahti] == ["palo"]            # ilmanvaihtokin pysyy pois
    sekunnit(hass, pt, 60)
    assert kuulutukset(hass) == ["Palohälytys! Keittiö: savua havaittu. Poistu asunnosta."] * 2
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    assert pt.kuvaus()["normaalit"] is False and [i["aihe"] for i in lahti] == ["palo"]    # sama hälytys jatkuu
    hass.aseta("binary_sensor.keittio_savu", "off"); aja(hass)
    hass.services.kutsut.clear()
    t = aja(hass, pt.kuittaa(kuka="Niko", halytys=k["alkoi"]))
    assert t == {"hiljennetyt": [], "kuitattu": True} and not pt.p.aktiivinen and not pt.p.kuitatut and kutsut(hass, "media_player", "media_stop")
    assert kutsut(hass, "fan", "turn_on") == [("fan", "turn_on", {"entity_id": "fan.ilmanvaihto"})]  # vain ennen päällä ollut
    assert hass.data["klevra_puhaltimet"].tauko == [True, False]
    assert [i["aihe"] for i in lahti] == ["palo", "palo_kuitattu"] and "eivät enää hälytä" in lahti[-1]["teksti"]
    sekunnit(hass, pt, 60)
    assert kuulutukset(hass) == [P.KERRAN["halytys_ohi"]], "varoittimet normaalit: vain ohi, kerran"
    # Valot jäävät päälle.
    assert not kutsut(hass, "light", "turn_off")


def test_kuitattu_tapahtuma_paattyy_kun_savu_poistuu_ja_seuraava_savu_laukaisee_taas():
    hass, pt = koti()
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    aja(hass, pt.kuittaa())
    hass.services.kutsut.clear()
    hass.aseta("binary_sensor.keittio_savu", "off"); aja(hass)
    assert kuulutukset(hass) == [P.KERRAN["halytys_ohi"]] and hass.data[const.DOMAIN]["entry"].lahetetyt[-1]["aihe"] == "palo_ohi"
    assert not pt.p.kuitatut and not pt.p.toimet_paalla and hass.data["klevra_puhaltimet"].tauko == [True, False]
    hass.services.kutsut.clear()
    Kello.t += 600
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    assert pt.p.aktiivinen and len(kuulutukset(hass)) == 1


def test_uudelleenkaynnistys_kesken_halytyksen_jatkaa_kuulutusta():
    hass, pt = koti()
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    aja(hass, pt.tallenna())
    uusi = P.PaloturvaHallinta(hass)
    uusi.huone = pt.huone
    uusi._laitteen_entiteetit = pt._laitteen_entiteetit
    aja(hass, uusi.lataa())
    uusi.aloita(); aja(hass)
    hass.services.kutsut.clear()
    sekunnit(hass, uusi, 1)
    assert uusi.p.aktiivinen and kuulutukset(hass) == ["Palohälytys! Keittiö: savua havaittu. Poistu asunnosta."]
    # Savu poistui katkon aikana → hälytys odottaa yhä kuittausta.
    pt.lopeta(); uusi.lopeta()
    hass.states.t["binary_sensor.keittio_savu"].state = "off"
    kolmas = P.PaloturvaHallinta(hass)
    kolmas.huone = pt.huone
    aja(hass, uusi.tallenna()); aja(hass, kolmas.lataa()); kolmas.aloita(); aja(hass)
    assert kolmas.p.aktiivinen and kolmas.p.normaalit()
    aja(hass, kolmas.kuittaa())
    assert not kolmas.p.aktiivinen and not kolmas.p.tapahtuma


# ── 5. Nettikatko ──────────────────────────────────────────────────────────

def test_nettikatko_kaikki_paikalliset_toimet_ja_ilmoitus_jaa_jonoon():
    hass, pt = koti(verkko=False)
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    assert kuulutukset(hass) and kutsut(hass, "light", "turn_on") and kutsut(hass, "fan", "turn_off")
    assert [i["aihe"] for i in pt.ilmoitukset] == ["palo"]        # lähtee, kun yhteys palaa
    sekunnit(hass, pt, 30)
    assert len(kuulutukset(hass)) == 2


def test_rikkinainen_laite_ei_esta_muita_toimia():
    hass, pt = koti()
    hass.services.rikki.add(("light", "turn_on"))
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    assert kuulutukset(hass) and kutsut(hass, "fan", "turn_off")
    assert pt.kuvaus()["viimeisin_virhe"]["palvelu"] == "light.turn_on"


# ── 6. Ei kaiuttimia ────────────────────────────────────────────────────────

def test_ei_kaiuttimia_muut_toimet_toimivat_ja_sovellus_tietaa():
    hass, pt = koti(kaiuttimet=False)
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    assert not kutsut(hass, "tts") and kutsut(hass, "light", "turn_on") and kutsut(hass, "notify", "mobile_app_niko")
    k = pt.kuvaus()
    assert k["kuulutus_mahdollinen"] is False and k["kuulutus_syy"] == "ei_kaiuttimia"
    aja(hass, pt.kuittaa())
    with pytest.raises(S.PaloVirhe, match="ei_kaiuttimia"):
        aja(hass, pt.testaa())


def test_kuulutustesti_ei_hallyta():
    hass, pt = koti()
    tulos = aja(hass, pt.testaa(huone="Keittiö"))
    assert sorted(tulos["kaiuttimet"]) == ["media_player.keittio", "media_player.olohuone"]
    assert kuulutukset(hass)[0].startswith("Tämä on Klevran palohälytyksen testi.") and "Keittiö" in kuulutukset(hass)[0]
    assert not pt.p.aktiivinen and not kutsut(hass, "light") and not pt.ilmoitukset
    assert not kutsut(hass, "media_player", "volume_set")      # testi ei nosta äänenvoimakkuutta täysille


def test_valitut_kaiuttimet_ja_asetukset_pois():
    hass, pt = koti()
    aja(hass, pt.aseta({"kaiuttimet": ["media_player.olohuone"], "valot": False, "ilmanvaihto": False}))
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    assert kutsut(hass, "tts", "speak")[0][2]["media_player_entity_id"] == ["media_player.olohuone"]
    assert not kutsut(hass, "light") and not kutsut(hass, "fan") and hass.data["klevra_puhaltimet"].tauko == []
    with pytest.raises(S.PaloVirhe, match="kaiutin_ei_kelpaa"):
        aja(hass, pt.aseta({"kaiuttimet": ["media_player.ei_ole"]}))


def test_paloturva_pois_kaytosta_ei_halyta():
    hass, pt = koti()
    aja(hass, pt.aseta({"kaytossa": False}))
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    assert not pt.p.aktiivinen and not hass.services.kutsut


# ── 7. Ei venttiiliä ────────────────────────────────────────────────────────

def test_vuoto_ilman_venttiilia_ilmoittaa_eika_koske_kaasuventtiiliin():
    hass, pt = koti(venttiili=False)
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    assert not kutsut(hass, "valve")                            # kaasuventtiiliä ei koskaan suljeta vuodosta
    i = hass.data[const.DOMAIN]["entry"].lahetetyt[-1]
    assert i["otsikko"] == "💧 Vesivuoto: Kylpyhuone: Suihkun vuotoanturi" and "suljettiin" not in i["teksti"]
    assert pt.kuvaus()["venttiili"] is None
    with pytest.raises(S.PaloVirhe, match="ei_venttiilia"):
        aja(hass, pt.vesi(True))


# ── 8. Vuoto → sulku → avaa ─────────────────────────────────────────────────

def test_vuoto_sulkee_veden_ja_avaa_vasta_kayttajan_luvalla():
    hass, pt = koti()
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    assert kutsut(hass, "valve", "close_valve") == [("valve", "close_valve", {"entity_id": "valve.vesi_paaventtiili"})]
    assert pt.kuvaus()["venttiili"] == {"entity": "valve.vesi_paaventtiili", "nimi": "Vesiventtiili", "tila": "kiinni"}
    # 🚰 Ensin «Klevra sulkee veden», «Vesi suljettu» vasta kun venttiili kertoo olevansa kiinni (Home 1 19.12.2026).
    lahti = hass.data[const.DOMAIN]["entry"].lahetetyt
    assert [i["otsikko"] for i in lahti] == ["💧 Vesivuoto: Kylpyhuone: Suihkun vuotoanturi", "🚰 Vesi suljettu"]
    assert "Klevra sulkee veden automaattisesti" in lahti[0]["teksti"] and all(i["kriittinen"] for i in lahti)
    assert "Venttiili on kiinni" in lahti[1]["teksti"]
    assert ("klevra_vesi_suljettu", {"venttiili": "valve.vesi_paaventtiili", "anturi": "binary_sensor.kph_vuoto"}) in hass.bus.tapahtumat
    # Anturi kuivuu: vesi pysyy kiinni. Toinen anturi kastuu: ei toista sulkua.
    hass.aseta("binary_sensor.kph_vuoto", "off"); hass.aseta("binary_sensor.keittio_vuoto", "on"); aja(hass)
    assert len(kutsut(hass, "valve", "close_valve")) == 1 and pt.kuvaus()["venttiili"]["tila"] == "kiinni"
    # 🔴 Vuotolukko: märän anturin aikana vettä ei avata (pääkoodarin ehto 16.12.2026).
    with pytest.raises(S.PaloVirhe, match="vuoto_aktiivinen"):
        aja(hass, pt.vesi(True, kuka="Niko"))
    assert not kutsut(hass, "valve", "open_valve") and pt.kuvaus()["venttiili"]["tila"] == "kiinni" and pt.p.vesi.get("suljettu")
    hass.aseta("binary_sensor.keittio_vuoto", "off"); aja(hass)
    tulos = aja(hass, pt.vesi(True, kuka="Niko"))
    assert kutsut(hass, "valve", "open_valve") and pt.kuvaus()["venttiili"]["tila"] == "auki"
    assert tulos["vuoto_yha"] == [] and pt.p.vesi == {}
    # Seuraava vuoto sulkee taas.
    hass.aseta("binary_sensor.keittio_vuoto", "off"); hass.aseta("binary_sensor.keittio_vuoto", "on"); aja(hass)
    assert len(kutsut(hass, "valve", "close_valve")) == 2


def test_tuntematon_venttiili_ei_nay_auki_eika_kiinni():
    """🔴 Fail-closed (Home 1 19.12.2026): LK 1.2.1 antaa kuittaamattomalle venttiilille tilan unknown."""
    hass, pt = koti()
    for tila in ("unknown", "unavailable", "error"):
        hass.aseta("valve.vesi_paaventtiili", tila, hass.states.get("valve.vesi_paaventtiili").attributes); aja(hass)
        assert pt.kuvaus()["venttiili"]["tila"] == "tuntematon"
    hass, pt = koti(venttiili=False)
    hass.aseta("switch.vesi_sulkuventtiili", "unavailable", {"friendly_name": "Vesisulku"}); aja(hass)
    assert pt.kuvaus()["venttiili"]["tila"] == "tuntematon"


def test_epaonnistunut_sulku_ei_merkitse_vetta_suljetuksi():
    """🔴 LK 401 (koti 10, 19.12.2026): sulkukutsu kaatuu → ei «vesi suljettu» -tapahtumaa, vesi ei ole suljettu
    Klevran tilassa, asukas saa kriittisen ilmoituksen ja seuraava vuoto yrittää sulkua uudelleen."""
    hass, pt = koti()
    hass.services.rikki.add(("valve", "close_valve"))
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    assert len(kutsut(hass, "valve", "close_valve")) == 1
    assert not any(t[0] == "klevra_vesi_suljettu" for t in hass.bus.tapahtumat)
    assert pt.p.vesi == {} and pt.kuvaus()["venttiili"]["tila"] == "auki"
    assert pt.viimeisin_virhe and pt.viimeisin_virhe["palvelu"] == "valve.close_valve"
    lahti = hass.data[const.DOMAIN]["entry"].lahetetyt
    assert any(i["otsikko"] == "🚰 Veden sulku epäonnistui" and i["kriittinen"] for i in lahti)
    assert any(r.get("teko") == "vesi_sulku_epaonnistui" for r in pt.p.loki)
    hass.services.rikki.clear()
    hass.aseta("binary_sensor.keittio_vuoto", "on"); aja(hass)
    assert len(kutsut(hass, "valve", "close_valve")) == 2 and pt.kuvaus()["venttiili"]["tila"] == "kiinni"
    assert ("klevra_vesi_suljettu", {"venttiili": "valve.vesi_paaventtiili", "anturi": "binary_sensor.keittio_vuoto"}) in hass.bus.tapahtumat


def test_kuittaamaton_sulku_ei_ilmoita_vesi_suljettu(monkeypatch):
    """🔴 Venttiili otti komennon vastaan, mutta ei kerro olevansa kiinni (LK 1.2.1: unknown) → ei «Vesi suljettu»,
    vaan kriittinen «Veden sulkua ei kuitattu» odotusajan jälkeen."""
    PT = P
    monkeypatch.setattr(PT, "SULKU_KUITTAUS_S", 0.02)
    monkeypatch.setattr(PT, "SULKU_KUITTAUS_VALI_S", 0.01)
    hass, pt = koti()
    alkuperainen = hass.services.async_call

    async def jaa_tuntemattomaksi(domain, palvelu, data, blocking=False, context=None):
        await alkuperainen(domain, palvelu, data, blocking, context)
        if (domain, palvelu) == ("valve", "close_valve"):
            hass.aseta("valve.vesi_paaventtiili", "unknown", hass.states.get("valve.vesi_paaventtiili").attributes)
    hass.services.async_call = jaa_tuntemattomaksi
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    aja(hass, asyncio.sleep(0.1))
    otsikot = [i["otsikko"] for i in hass.data[const.DOMAIN]["entry"].lahetetyt]
    assert "🚰 Vesi suljettu" not in otsikot and "🚰 Veden sulkua ei kuitattu" in otsikot
    assert pt.kuvaus()["venttiili"]["tila"] == "tuntematon"
    assert any(r.get("teko") == "vesi_sulku_kuittaamatta" for r in pt.p.loki)


def test_vuotolukko_ohitettu_anturi_ei_esta_ja_palo_ei_esta():
    hass, pt = koti()
    aja(hass, pt.vesi(False))
    aja(hass, pt.aseta({"ohitetut": ["binary_sensor.kph_vuoto"]}))
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)          # rikki oleva, ohitettu anturi
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)       # palohälytys päällä: vettä voi tarvita sammutukseen
    aja(hass, pt.vesi(True))
    assert ("valve", "open_valve", {"entity_id": "valve.vesi_paaventtiili"}) in hass.services.kutsut


def test_halyttimen_vuotoanturista_ei_tule_kahta_ilmoitusta():
    hass, pt = koti(halytin_vuoto=True)
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    lahti = hass.data[const.DOMAIN]["entry"].lahetetyt
    assert [i["otsikko"] for i in lahti] == ["🚰 Klevra sulkee veden", "🚰 Vesi suljettu"]   # hälytin (1.56.0) lähettää oman «💧 Vesivuoto» -ilmoituksensa
    # Ilman venttiiliä paloturva ei lähetä mitään: hälyttimen ilmoitus riittää.
    hass, pt = koti(halytin_vuoto=True, venttiili=False)
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    assert hass.data[const.DOMAIN]["entry"].lahetetyt == [] and pt.ilmoitukset == []


def test_venttiilikytkin_ja_asetus_vesisulku_pois():
    hass, pt = koti(venttiili=False)
    hass.aseta("switch.vesi_sulkuventtiili", "on", {"friendly_name": "Vesisulku"})
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    assert ("switch", "turn_off", {"entity_id": "switch.vesi_sulkuventtiili"}) in hass.services.kutsut
    hass.aseta("binary_sensor.kph_vuoto", "off"); aja(hass)
    aja(hass, pt.vesi(True))
    aja(hass, pt.aseta({"vesi_sulku": False}))
    hass.services.kutsut.clear()
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    assert not kutsut(hass, "switch")


# ── Säännöt ilman HA:ta ─────────────────────────────────────────────────────

def test_asetukset_tarkistetaan():
    with pytest.raises(S.PaloVirhe):
        S.tarkista_asetukset({"tuntematon": True})
    with pytest.raises(S.PaloVirhe):
        S.tarkista_asetukset({"kuulutus_vali_s": 5})
    with pytest.raises(S.PaloVirhe):
        S.tarkista_asetukset({"valot": "kylla"})
    with pytest.raises(S.PaloVirhe):
        S.tarkista_asetukset({"venttiili": "light.keittio"})
    assert S.tarkista_asetukset({"aanenvoimakkuus": 70})["aanenvoimakkuus"] == 70


def test_hiljennys_ei_koskaan_paina_testinappia():
    ent = [{"entity_id": "button.varoitin_test"}, {"entity_id": "button.varoitin_test_and_silence"},
           {"entity_id": "button.varoitin_hush"},
           {"entity_id": "switch.varoitin_alarm"}, {"entity_id": "switch.varoitin_mute"},
           {"entity_id": "select.varoitin_alarm_mode", "options": ["Fire", "Stop"]}, {"entity_id": "button.varoitin_identify"}]
    assert S.hiljennys(ent) == [("button", "press", {"entity_id": "button.varoitin_hush"}),
                                ("switch", "turn_off", {"entity_id": "switch.varoitin_alarm"}),
                                ("switch", "turn_on", {"entity_id": "switch.varoitin_mute"}),
                                ("select", "select_option", {"entity_id": "select.varoitin_alarm_mode", "option": "Stop"})]


def test_puhepalvelun_valinta():
    assert S.valitse_puhe(["tts.piper", "tts.home_assistant_cloud"], {}) == ("speak", "tts.home_assistant_cloud")
    assert S.valitse_puhe([], {"cloud_say": 1}) == ("legacy", "cloud_say")
    assert S.valitse_puhe([], {"google_translate_say": 1}) == ("legacy", "google_translate_say")
    assert S.valitse_puhe([], {}) is None


def test_toiminnot_ja_versio():
    assert {"palo_tila", "palo_kuittaa", "palo_asetukset", "palo_testaa", "vesi_avaa", "vesi_sulje"} <= set(const.HALLINTA_TOIMINNOT)
    assert const.HALLINTA_VERSIO >= 37  # paloturva tuli versiossa 37 (1.59.0); myöhemmät nostot eivät kaada
    hallinta = _lataa("hallinta")
    for t in ("palo_tila", "palo_kuittaa", "palo_asetukset", "palo_testaa", "vesi_avaa", "vesi_sulje"):
        assert hasattr(hallinta.Hallinta, "_" + t)


# ── Varoittimen testi (Niko 16.12.2026: Fibaro FGSD-002 hälytti testinapista, sovelluksessa ei näkynyt mitään) ──

def _fibaro(hass, pt):
    """Z-Wave JS: Fibaro-varoitin = smoke-anturi + diagnostiikan «Smoke alarm test» + «Alarm status» -sensori samassa laitteessa."""
    hass.aseta("binary_sensor.fibaro_smoke_detected", "off", {"device_class": "smoke", "friendly_name": "Fibaro palovaroitin"})
    hass.aseta("binary_sensor.fibaro_smoke_alarm_test", "off", {"friendly_name": "Fibaro palovaroitin Smoke alarm test"})
    hass.aseta("sensor.fibaro_alarm_status", "idle", {"friendly_name": "Fibaro palovaroitin Alarm status"})
    laite = [{"entity_id": "binary_sensor.fibaro_smoke_detected"}, {"entity_id": "binary_sensor.fibaro_smoke_alarm_test"},
             {"entity_id": "sensor.fibaro_alarm_status"}]
    vanha = pt._laitteen_entiteetit
    pt._laitteen_entiteetit = lambda eid: laite if eid.startswith(("binary_sensor.fibaro", "sensor.fibaro")) else vanha(eid)
    pt._laite_entiteetit = lambda dev: laite if dev == "fibaro-dev" else []
    pt._laite_kuvaus = lambda dev: ("Fibaro palovaroitin", "Eteinen") if dev == "fibaro-dev" else (None, None)
    HUONEET["binary_sensor.fibaro_smoke_detected"] = "Eteinen"
    hass.services.kutsut.clear()


def _ei_halytysta(hass, pt):
    assert not pt.p.aktiivinen and not kuulutukset(hass) and not kutsut(hass, "light") and not kutsut(hass, "fan")


def test_zwave_testi_binaarianturista_kirjataan_ilman_halytysketjua():
    hass, pt = koti()
    _fibaro(hass, pt)
    Kello.t += 1
    hass.aseta("binary_sensor.fibaro_smoke_alarm_test", "on")
    aja(hass)
    _ei_halytysta(hass, pt)
    assert pt.p.testit["binary_sensor.fibaro_smoke_detected"] == int(Kello.t)
    assert pt.p.viimeksi["binary_sensor.fibaro_smoke_detected"] == int(Kello.t)
    lahti = hass.data[const.DOMAIN]["entry"].lahetetyt
    assert len(lahti) == 1 and lahti[0]["aihe"] == "palo_testi" and not lahti[0]["kriittinen"]
    assert lahti[0]["otsikko"] == "✅ Testihälytys vastaanotettu" and "Eteinen" in lahti[0]["teksti"]
    k = pt.kuvaus()
    assert k["viimeisin_testi"]["entity"] == "binary_sensor.fibaro_smoke_detected" and k["viimeisin_testi"]["nimi"]
    assert next(v for v in k["varoittimet"] if v["entity"] == "binary_sensor.fibaro_smoke_detected")["testattu"] == int(Kello.t)
    assert k["loki"][0]["teko"] == "testi_vastaanotettu"


def test_sama_testi_kolmea_reittia_kirjataan_kerran():
    hass, pt = koti()
    _fibaro(hass, pt)
    Kello.t += 1
    hass.aseta("binary_sensor.fibaro_smoke_alarm_test", "on")
    hass.aseta("sensor.fibaro_alarm_status", "Smoke alarm test")
    hass.bus.async_fire("zwave_js_notification", {"command_class": 113, "type": 1, "event": 3, "event_label": "Smoke alarm test",
                                                  "device_id": "fibaro-dev", "node_id": 7})
    aja(hass)
    _ei_halytysta(hass, pt)
    assert len(hass.data[const.DOMAIN]["entry"].lahetetyt) == 1
    assert [x["teko"] for x in pt.p.loki].count("testi_vastaanotettu") == 1


def test_zwave_tapahtuma_testi_ja_savu_ilman_smoke_anturia():
    hass, pt = koti()
    laite = [{"entity_id": "sensor.zw_alarm_status"}]
    pt._laite_entiteetit = lambda dev: laite if dev == "zw-dev" else []
    pt._laite_kuvaus = lambda dev: ("Makuuhuoneen Z-Wave-varoitin", "Makuuhuone")
    Kello.t += 1
    hass.bus.async_fire("zwave_js_notification", {"command_class": 113, "type": 1, "event": 3, "device_id": "zw-dev"})
    aja(hass)
    _ei_halytysta(hass, pt)
    assert "zwave_js.zw-dev" in pt.p.testit and "Makuuhuoneen Z-Wave-varoitin (Makuuhuone)" in hass.data[const.DOMAIN]["entry"].lahetetyt[0]["teksti"]
    # 🔴 Savu Notification CC:llä (laitteella ei smoke-anturia) → oikea hälytys; idle → ohi.
    Kello.t += 120
    hass.bus.async_fire("zwave_js_notification", {"command_class": 113, "type": 1, "event": 2, "event_label": "Smoke detected", "device_id": "zw-dev"})
    aja(hass)
    assert pt.p.aktiivinen and kuulutukset(hass) == ["Palohälytys! Makuuhuone: savua havaittu. Poistu asunnosta."]
    hass.bus.async_fire("zwave_js_notification", {"command_class": 113, "type": 1, "event": 0, "device_id": "zw-dev"})
    aja(hass)
    assert pt.p.aktiivinen and pt.p.normaalit()


def test_zwave_savu_ei_tuplaa_kun_smoke_anturi_on():
    hass, pt = koti()
    _fibaro(hass, pt)
    hass.bus.async_fire("zwave_js_notification", {"command_class": 113, "type": 1, "event": 2, "device_id": "fibaro-dev"})
    aja(hass)
    assert not pt.p.aktiivinen          # anturin «on» hoitaa hälytyksen
    hass.aseta("binary_sensor.fibaro_smoke_detected", "on")
    aja(hass)
    assert pt.p.aktiivinen and len(kuulutukset(hass)) == 1


def test_zigbee2mqtt_testi_ja_muut_testi_nimet():
    hass, pt = koti()
    hass.aseta("binary_sensor.keittio_savu_test", "off", {"friendly_name": "Keittiön palovaroitin test"})
    LAITTEET["binary_sensor.keittio_savu_test"] = LAITTEET["binary_sensor.keittio_savu"]
    hass.services.kutsut.clear()
    Kello.t += 1
    hass.aseta("binary_sensor.keittio_savu_test", "on")
    aja(hass)
    _ei_halytysta(hass, pt)
    assert "binary_sensor.keittio_savu" in pt.p.testit
    # «test» muussa kuin varoitinlaitteessa ei ole testi, eikä vuotoanturi «… testi» lakkaa toimimasta.
    hass.aseta("binary_sensor.contest", "on", {"friendly_name": "Contest"})
    hass.aseta("binary_sensor.vuoto_testi", "off", {"device_class": "moisture", "friendly_name": "Vuoto testi"})
    hass.aseta("binary_sensor.vuoto_testi", "on")
    aja(hass)
    assert len(pt.p.testit) == 1
    assert any(x.get("anturi") == "binary_sensor.vuoto_testi" for x in pt.p.loki)      # vuoto käsiteltiin (venttiili kiinni)


def test_testin_tunnistus_ja_zwave_luokitus():
    assert S.onko_testi("binary_sensor.fibaro_smoke_alarm_test", "Smoke alarm test", "on")
    assert not S.onko_testi("binary_sensor.fibaro_smoke_alarm_test", "Smoke alarm test", "off")
    assert S.onko_testi("sensor.fibaro_alarm_status", "Alarm status", "Smoke alarm test")
    assert not S.onko_testi("sensor.fibaro_alarm_status", "Alarm status", "idle")
    assert not S.onko_testi("binary_sensor.contest", "Contest", "on")
    assert S.zwave_luokitus({"command_class": 113, "type": 1, "event": 3}) == ("testi", "savu")
    assert S.zwave_luokitus({"command_class": 113, "type": 2, "event": 2}) == ("savu", "haka")
    assert S.zwave_luokitus({"command_class": 113, "type": 1, "event": 0}) == ("ohi", "savu")
    assert S.zwave_luokitus({"command_class": 113, "type": 6, "event": 22}) is None      # kulunvalvonta ei ole palo
    assert S.zwave_luokitus({"command_class": 38, "type": 1, "event": 3}) is None


def test_testi_sailyy_uudelleenkaynnistyksessa():
    hass, pt = koti()
    _fibaro(hass, pt)
    hass.aseta("binary_sensor.fibaro_smoke_alarm_test", "on")
    aja(hass)
    uusi = S.Paloturva(pt.p.talteen())
    assert uusi.testit == pt.p.testit and uusi.viimeisin_testi()["entity"] == "binary_sensor.fibaro_smoke_detected"


# ── HALLINTA 131: kuittaus koskee vain nähtyä hälytystä, ja vuodon kuittaus (Home 1 23.12.2026) ──

def _savu(hass, eid, tila="on"):
    hass.aseta(eid, tila); aja(hass)


def test_kuittaus_vain_samalle_halytykselle():
    Kello.t = 1_765_900_000.0
    hass, pt = koti()
    _savu(hass, "binary_sensor.keittio_savu")
    eka = pt.kuvaus()["alkoi"]
    _savu(hass, "binary_sensor.keittio_savu", "off")
    aja(hass, pt.kuittaa())
    Kello.t += 60
    _savu(hass, "binary_sensor.makuuhuone_savu")
    # 🔴 Vanha tunniste ei hiljennä uutta hälytystä, ei myöskään kelvoton tunniste.
    for vanha in (eka, "roska", True, float(eka) + 1, 0):
        t = aja(hass, pt.kuittaa(halytys=vanha))
        assert t["kuitattu"] is False and t["syy"] == "eri_halytys" and pt.p.aktiivinen, vanha
    # Sekunnin tarkkuus: liukuluku samalta sekunnilta kelpaa.
    uusi = pt.kuvaus()["alkoi"]
    assert aja(hass, pt.kuittaa(kuka="Niko", halytys=uusi + 0.4))["kuitattu"] is True and not pt.p.aktiivinen


def test_toistettu_kuittaus_on_kuitattu_eika_tee_mitaan():
    hass, pt = koti()
    _savu(hass, "binary_sensor.keittio_savu")
    h = pt.kuvaus()["alkoi"]
    aja(hass, pt.kuittaa(kuka="A", halytys=h))
    hass.services.kutsut.clear(); ilm = len(hass.data[const.DOMAIN]["entry"].lahetetyt)
    assert aja(hass, pt.kuittaa(kuka="B", halytys=h)) == {"hiljennetyt": [], "kuitattu": True, "syy": "jo_kuitattu"}
    assert not hass.services.kutsut and len(hass.data[const.DOMAIN]["entry"].lahetetyt) == ilm and pt.p.kuittaaja == "A"


def test_tunnisteeton_kuittaus_vanhalta_sovellukselta_toimii():
    hass, pt = koti()
    _savu(hass, "binary_sensor.keittio_savu")
    assert aja(hass, pt.kuittaa(kuka="Vanha"))["kuitattu"] is True
    assert aja(hass, pt.kuittaa(kuka="Vanha")) == {"hiljennetyt": [], "kuitattu": False}


def test_palon_ilmoituksessa_on_tunniste():
    hass, pt = koti()
    _savu(hass, "binary_sensor.keittio_savu")
    i = [x for x in hass.data[const.DOMAIN]["entry"].lahetetyt if x["aihe"] == "palo"][0]
    assert i["alkoi"] == pt.kuvaus()["alkoi"]


def _vuoto_laite(pt):
    vanha = pt._laitteen_entiteetit
    laite = [{"entity_id": "binary_sensor.kph_vuoto"}, {"entity_id": "button.kph_vuoto_silence", "nimi": "Silence"}, {"entity_id": "siren.kph_vuoto", "nimi": "Siren"},
             {"entity_id": "switch.kph_vuoto_alarm_valve", "nimi": "Alarm valve"}, {"entity_id": "select.kph_alarm", "nimi": "Alarm", "options": ["off", "on"]}]
    pt._laitteen_entiteetit = lambda eid: laite if eid == "binary_sensor.kph_vuoto" else vanha(eid)


def test_vuodon_kuittaus_hiljentaa_mutta_ei_koske_veteen():
    hass, pt = koti(); _vuoto_laite(pt)
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    hass.services.kutsut.clear(); lahti = hass.data[const.DOMAIN]["entry"].lahetetyt; lahti.clear()
    t = aja(hass, pt.kuittaa_vuoto(["binary_sensor.kph_vuoto"], kuka="Niko"))
    assert t["kuitattu"] is True and t["anturit"] == ["binary_sensor.kph_vuoto"] and t["hiljennetyt"][0]["etana"] is True
    # 🔴 Vain nappi ja sireeni: ei venttiiliä, kytkintä eikä valintaa.
    assert {(d, p) for d, p, _x in hass.services.kutsut} == {("button", "press"), ("siren", "turn_off"), ("media_player", "media_stop"), ("media_player", "volume_set"), ("tts", "speak")}
    assert kuulutukset(hass) == [P.KERRAN["halytys_kuitattu"]]
    k = pt.kuvaus()
    a = next(x for x in k["vuotoanturit"] if x["entity"] == "binary_sensor.kph_vuoto")
    assert a["tila"] == "marka" and a["kuitattu"] is True and k["venttiili"]["tila"] == "kiinni" and k["vesi"]["suljettu"] is True
    assert [i["aihe"] for i in lahti] == ["vuoto_kuitattu"] and lahti[0]["kriittinen"] is False
    # 🔴 Vuotolukko pysyy.
    with pytest.raises(S.PaloVirhe, match="vuoto_aktiivinen"):
        aja(hass, pt.vesi(True))


def test_kuitattu_vuoto_ei_toistu_mutta_uusi_vuoto_ilmoittaa():
    hass, pt = koti(venttiili=False)
    lahti = hass.data[const.DOMAIN]["entry"].lahetetyt
    e = "binary_sensor.kph_vuoto"
    hass.aseta(e, "on"); aja(hass); aja(hass, pt.kuittaa_vuoto([e])); lahti.clear()
    hass.aseta(e, "unavailable"); hass.aseta(e, "on"); aja(hass)
    assert not lahti                                     # sama vuoto, yhteys katkesi hetkeksi
    hass.aseta("binary_sensor.keittio_vuoto", "on"); aja(hass)
    assert [i["aihe"] for i in lahti] == ["vuoto"]       # 🔴 toinen anturi on uusi vuoto
    lahti.clear()
    hass.aseta(e, "off"); hass.aseta(e, "on"); aja(hass)
    assert [i["aihe"] for i in lahti] == ["vuoto"] and not pt.p.vuoto_kuitatut   # 🔴 kuivui välissä → uusi vuoto


def test_vuodon_kuittaus_vain_nahdyille_ja_marille():
    hass, pt = koti(venttiili=False)
    hass.aseta("binary_sensor.kph_vuoto", "on"); hass.aseta("binary_sensor.keittio_vuoto", "on"); aja(hass)
    assert aja(hass, pt.kuittaa_vuoto(["binary_sensor.kph_vuoto", "binary_sensor.keittio_savu", 5]))["anturit"] == ["binary_sensor.kph_vuoto"]
    assert "binary_sensor.keittio_vuoto" not in pt.p.vuoto_kuitatut
    for roska in (None, "binary_sensor.keittio_vuoto", []):
        assert aja(hass, pt.kuittaa_vuoto(roska))["kuitattu"] is False
    # Kuivunut mutta kuittaamaton vuoto kuitataan kerran. Kuivaa ei voi kuitata ennalta.
    hass.aseta("binary_sensor.keittio_vuoto", "off"); aja(hass)
    assert aja(hass, pt.kuittaa_vuoto(["binary_sensor.keittio_vuoto"]))["anturit"] == ["binary_sensor.keittio_vuoto"]
    assert not pt.p.vuodot and "binary_sensor.keittio_vuoto" not in pt.p.vuoto_kuitatut
    assert aja(hass, pt.kuittaa_vuoto(["binary_sensor.keittio_vuoto"]))["kuitattu"] is False


def test_kuitattu_vuoto_sulkee_silti_uudelleen_avatun_veden():
    hass, pt = koti(); e = "binary_sensor.kph_vuoto"
    hass.aseta(e, "on"); aja(hass); aja(hass, pt.kuittaa_vuoto([e]))
    pt.p.vesi = {}; hass.services.kutsut.clear(); hass.data[const.DOMAIN]["entry"].lahetetyt.clear()   # vesi avattu muualta
    hass.aseta(e, "unavailable"); hass.aseta(e, "on"); aja(hass)
    assert kutsut(hass, "valve", "close_valve") and any(i["aihe"] == "vuoto" for i in hass.data[const.DOMAIN]["entry"].lahetetyt)


def test_vuodon_kuittaus_ei_kuittaa_paloa_eika_sailyy_kaynnistyksen_yli():
    hass, pt = koti()
    _savu(hass, "binary_sensor.keittio_savu"); hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    aja(hass, pt.kuittaa_vuoto(["binary_sensor.kph_vuoto"]))
    assert pt.p.aktiivinen
    assert "vuoto_kuitatut" not in pt.p.talteen()


def _vesi(hass):
    return [m for m in kuulutukset(hass) if "vesivuoto" in m]


def test_vesivuoto_kuulutetaan_kunnes_kuitataan_vaikka_anturi_kuivuu():
    hass, pt = koti(venttiili=False); e = "binary_sensor.kph_vuoto"
    hass.aseta(e, "on"); aja(hass)
    assert len(_vesi(hass)) == 1 and "Kylpyhuone" in _vesi(hass)[0] and kutsut(hass, "media_player", "volume_set")[0][2]["volume_level"] == 0.8
    hass.aseta(e, "off"); aja(hass); sekunnit(hass, pt, 90)
    assert len(_vesi(hass)) == 4
    a = next(x for x in pt.kuvaus()["vuotoanturit"] if x["entity"] == e)
    assert (a["tila"], a["kuivunut"], a["odottaa_kuittausta"]) == ("marka", True, True) and pt.kuvaus()["vuoto_odottaa_kuittausta"] is True
    hass.services.kutsut.clear()
    t = aja(hass, pt.kuittaa_vuoto([e], kuka="Niko"))
    assert t["kuitattu"] is True and t["anturit"] == [e] and kutsut(hass, "media_player", "media_stop")
    assert {k[2]["entity_id"]: k[2]["volume_level"] for k in kutsut(hass, "media_player", "volume_set")} == {"media_player.olohuone": 0.3, "media_player.keittio": 0.5}
    assert "Kuittasi: Niko" in hass.data[const.DOMAIN]["entry"].lahetetyt[-1]["teksti"] and "kuiva" in hass.data[const.DOMAIN]["entry"].lahetetyt[-1]["teksti"]
    sekunnit(hass, pt, 90)
    assert kuulutukset(hass) == [P.KERRAN["halytys_ohi"]]
    assert next(x for x in pt.kuvaus()["vuotoanturit"] if x["entity"] == e)["tila"] == "kuiva"


def test_marka_kuitattu_ja_kuivunut_kuulutetaan_vuorollaan():
    hass, pt = koti(venttiili=False); e, f = "binary_sensor.kph_vuoto", "binary_sensor.keittio_vuoto"
    hass.aseta(e, "on"); hass.aseta(f, "on"); aja(hass)
    aja(hass, pt.kuittaa_vuoto([e]))
    assert P.KERRAN["halytys_kuitattu"] not in kuulutukset(hass) and pt.p.vuodot, "toinen vuoto on yhä kuittaamatta"
    hass.services.kutsut.clear(); sekunnit(hass, pt, 30)
    assert len(_vesi(hass)) == 1 and "Keittiö" in _vesi(hass)[0] and "Kylpyhuone" not in _vesi(hass)[0]
    aja(hass, pt.kuittaa_vuoto([f]))
    assert kuulutukset(hass)[-1] == P.KERRAN["halytys_kuitattu"]
    hass.services.kutsut.clear()
    hass.aseta(e, "off"); aja(hass)
    assert kuulutukset(hass) == []                       # toinen on yhä märkä
    hass.aseta(f, "off"); aja(hass)
    assert kuulutukset(hass) == [P.KERRAN["halytys_ohi"]]


def test_kuittaamattomat_palvelimelle():
    """Palvelin toistaa puhelinilmoitusta tämän tiedon mukaan: rivi katoaa vasta kuittauksesta."""
    hass, pt = koti(venttiili=False); e = "binary_sensor.kph_vuoto"
    assert pt.kuittaamatta() == {"palo": None, "vuodot": []}
    hass.aseta(e, "on"); aja(hass); hass.aseta(e, "off"); aja(hass)
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass); hass.aseta("binary_sensor.keittio_savu", "off"); aja(hass)
    k = pt.kuittaamatta()
    assert k["palo"] == {"alkoi": int(pt.p.alkoi), "laji": "savu", "huoneet": ["Keittiö"], "normaalit": True, "ilmoita": True}
    assert [(x["entity"], x["huone"], x["kuivunut"]) for x in k["vuodot"]] == [(e, "Kylpyhuone", True)]
    aja(hass, pt.aseta({"ilmoitus": False}))
    assert pt.kuittaamatta()["palo"] == {**k["palo"], "ilmoita": False} and pt.kuittaamatta()["vuodot"], "puhelinilmoitukset pois: paneeli näyttää hälytyksen silti"
    aja(hass, pt.aseta({"ilmoitus": True}))
    aja(hass, pt.kuittaa()); assert pt.kuittaamatta()["palo"] is None and pt.kuittaamatta()["vuodot"]
    aja(hass, pt.kuittaa_vuoto([e])); assert pt.kuittaamatta() == {"palo": None, "vuodot": []}


def test_palo_ohittaa_vesivuodon():
    hass, pt = koti(venttiili=False)
    hass.aseta("binary_sensor.kph_vuoto", "on"); aja(hass)
    hass.aseta("binary_sensor.keittio_savu", "on"); aja(hass)
    toimet = [x[0] for i in range(1, 91) for x in pt.p.aika(Kello.t + i)]
    assert toimet == ["kuulutus"] * 3, "palon aikana säännöt eivät pyydä vesikuulutusta"
    pt.p.seuraava = 0
    hass.services.kutsut.clear(); sekunnit(hass, pt, 60)
    assert len(kuulutukset(hass)) == 2 and not _vesi(hass)
    aja(hass, pt.kuittaa()); assert pt.p.vuodot, "palon kuittaus ei kuittaa vuotoa"
    hass.services.kutsut.clear(); sekunnit(hass, pt, 1)
    assert len(_vesi(hass)) == 1 and P.KERRAN["halytys_kuitattu"] not in kuulutukset(hass)


def test_vuotokuulutus_kertoo_alun_ennen_kuulutusta_ja_lopun():
    """Boksin vaimennus ja sointi otetaan pois näistä tapahtumista (yhdessa.py)."""
    hass, pt = koti(venttiili=False); e = "binary_sensor.kph_vuoto"
    hetket = []
    hass.bus.async_listen("klevra_vuotokuulutus", lambda _t: hetket.append(len(_vesi(hass))))
    ohi = lambda: [t[0] for t in hass.bus.tapahtumat].count("klevra_vuotokuulutus_ohi")
    hass.aseta(e, "on"); aja(hass); hass.aseta(e, "off"); aja(hass)
    assert hetket == [0] and len(_vesi(hass)) == 1 and ohi() == 0, "ennen kuulutusta, ja kuivunut vuoto jatkuu kuittaukseen"
    aja(hass, pt.kuittaa_vuoto([e]))
    assert ohi() == 1


def test_vuotokuulutus_asetukset_ja_kaynnistys():
    hass, pt = koti(venttiili=False); e = "binary_sensor.kph_vuoto"
    aja(hass, pt.aseta({"kuulutus": False}))
    hass.aseta(e, "on"); aja(hass); sekunnit(hass, pt, 60); aja(hass, pt.kuittaa_vuoto([e])); hass.aseta(e, "off"); aja(hass)
    assert kuulutukset(hass) == []
    aja(hass, pt.aseta({"kuulutus": True}))
    hass.aseta(e, "on"); aja(hass); aja(hass, pt.tallenna()); pt.lopeta()
    hass.states.t[e].state = "off"
    uusi = P.PaloturvaHallinta(hass); uusi.huone = pt.huone
    aja(hass, uusi.lataa()); uusi.aloita(); hass.services.kutsut.clear()
    sekunnit(hass, uusi, 1)
    assert len(_vesi(hass)) == 1 and uusi.p.vuodot[e]["ohi"] is True


def test_poistettu_vuotoanturi_nakyy_ja_kuitataan():
    """Anturi poistettiin Home Assistantista, ennen kuin vuoto kuitattiin: sovelluksen on yhä voitava lopettaa hälytys."""
    hass, pt = koti(venttiili=False); e = "binary_sensor.kph_vuoto"
    hass.aseta(e, "on"); aja(hass)
    del hass.states.t[e]
    for h in (pt, None):
        if h is None:                                    # sama käynnistyksen jälkeen
            aja(hass, pt.tallenna()); pt.lopeta()
            h = P.PaloturvaHallinta(hass); h.huone = pt.huone; aja(hass, h.lataa()); h.aloita()
        rivi, = [x for x in h.kuvaus()["vuotoanturit"] if x["entity"] == e]
        assert (rivi["nimi"], rivi["huone"], rivi["tila"], rivi["kuivunut"], rivi["odottaa_kuittausta"], rivi["kuitattu"]) == ("Suihkun vuotoanturi", "Kylpyhuone", "marka", True, True, False)
        assert [(x["nimi"], x["kuivunut"]) for x in h.kuittaamatta()["vuodot"]] == [("Suihkun vuotoanturi", True)]
    assert set(rivi) == set(h.kuvaus()["vuotoanturit"][0]), "samat kentät kuin muilla antureilla"
    assert aja(hass, h.kuittaa_vuoto([rivi["entity"]]))["kuitattu"] is True
    assert e not in [x["entity"] for x in h.kuvaus()["vuotoanturit"]] and h.kuittaamatta()["vuodot"] == []


def _uudelleen(hass, pt):
    aja(hass, pt.tallenna()); pt.lopeta(); hass.services.kutsut.clear()
    uusi = P.PaloturvaHallinta(hass); uusi.huone = pt.huone; uusi._rek = pt._rek
    aja(hass, uusi.lataa()); uusi.aloita(); aja(hass)
    return uusi


def _tuuletus(hass):
    return [k[2] for k in kutsut(hass, "fan", "turn_on")]


def test_poistettu_varoitin_ei_jata_ilmanvaihtoa_pois():
    hass, pt = koti(); e, f = "binary_sensor.keittio_savu", "binary_sensor.olohuone_savu"
    hass.aseta(e, "on"); hass.aseta(f, "on"); aja(hass); aja(hass, pt.kuittaa())
    hass.states.t[e].state = "unavailable"                # tavoittamaton ei ole poistettu
    hass.states.t[f].state = "off"
    uusi = _uudelleen(hass, pt)
    assert uusi.p.kuitatut == {e} and uusi.p.toimet_paalla and not _tuuletus(hass)
    del hass.states.t[e]
    rek = types.SimpleNamespace(async_get=lambda eid: eid == e or None)
    uusi._rek = lambda: (rek, rek, None)                  # yhä rekisterissä: integraatio ei ole vielä latautunut
    uusi = _uudelleen(hass, uusi)
    assert uusi.p.kuitatut == {e} and not _tuuletus(hass)
    uusi._rek = lambda: (None, None, None)
    uusi = _uudelleen(hass, uusi)
    assert not uusi.p.kuitatut and not uusi.p.tapahtuma and _tuuletus(hass) == [{"entity_id": "fan.ilmanvaihto"}]


def test_poistettu_varoitin_kuitataan_kerralla():
    hass, pt = koti(); e = "binary_sensor.keittio_savu"
    hass.aseta(e, "on"); aja(hass)
    del hass.states.t[e]
    uusi = _uudelleen(hass, pt)
    assert uusi.p.aktiivinen, "poistaminen ei ole kuittaus"
    aja(hass, uusi.kuittaa())
    assert not uusi.p.kuitatut and _tuuletus(hass)


def test_zwave_varoitin_ilman_anturia_ei_ole_poistettu():
    hass, pt = koti()
    dr = types.SimpleNamespace(async_get=lambda i: i == "laite1" or None)
    pt._rek = lambda: (types.SimpleNamespace(async_get=lambda e: None), dr, None)
    assert [pt._poistettu("zwave_js." + x) for x in ("laite1", "laite2", "14")] == [False, True, False]


_Rivi = collections.namedtuple("Rivi", "disabled_by")


def _rekisteri(rivit, laitteet=None):
    er = types.SimpleNamespace(async_get=lambda e: rivit.get(e))
    return lambda: (er, types.SimpleNamespace(async_get=lambda i: (laitteet or {}).get(i)), None)


def test_pois_kaytosta_otettu_varoitin_on_poistettu():
    """Home Assistant poistaa käytöstä otetun entiteetin tilan, mutta rekisteririvi jää (`disabled_by`)."""
    e, rivi = "binary_sensor.keittio_savu", types.SimpleNamespace(disabled_by=None)
    hass, pt = koti(); pt._rek = _rekisteri({e: rivi}, {"a": rivi}); pt.aloita()
    hass.aseta(e, "on"); aja(hass)
    rivi.disabled_by = "user"
    assert not pt._poistettu(e), "tila on yhä voimassa: savu on totta, kunnes Home Assistant poistaa sen"
    aja(hass, pt.kuittaa()); hass.services.kutsut.clear(); pt.ilmoitukset.clear()
    rivi.disabled_by = None; hass.states.t[e].state = "unavailable"
    sekunnit(hass, pt, 130)
    assert pt.p.kuitatut == {e} and not _tuuletus(hass) and not pt._poistettu("zwave_js.a"), "tavoittamaton, mutta käytössä: odotetaan"
    del hass.states.t[e]; sekunnit(hass, pt, 130)
    assert pt.p.kuitatut == {e} and not _tuuletus(hass)
    rivi.disabled_by = "user"; sekunnit(hass, pt, 70)
    assert pt._poistettu("zwave_js.a") and not pt.p.kuitatut and _tuuletus(hass) == [{"entity_id": "fan.ilmanvaihto"}], "palautuu ilman uudelleenkäynnistystä"
    assert not kuulutukset(hass) and not pt.ilmoitukset, "ei väitettä, että savu on poissa"


def test_poistettu_paatellaan_tilasta_ja_rekisterista():
    e = "binary_sensor.keittio_savu"; hass, pt = koti()
    kaytossa, pois = (_Rivi(None), _Rivi("device"))
    odotus = {("on", None): False, ("on", pois): False, ("unavailable", kaytossa): False, ("unavailable", pois): True,
              ("unavailable", None): False,             # YAML-anturilla ei ole rekisteririviä
              (None, kaytossa): False, (None, pois): True, (None, None): True}
    for (tila, rivi), tulos in odotus.items():
        hass.states.t.pop(e, None)
        if tila:
            hass.states.t[e] = Tila(e, tila, {"device_class": "smoke"})
        pt._rek = _rekisteri({e: rivi})
        assert pt._poistettu(e) is tulos, (tila, rivi)


def test_ennen_kaynnistysta_ei_siivota():
    hass, pt = koti(); e = "binary_sensor.keittio_savu"
    hass.aseta(e, "on"); aja(hass); aja(hass, pt.kuittaa()); aja(hass, pt.tallenna()); pt.lopeta()
    del hass.states.t[e]; hass.services.kutsut.clear()
    uusi = P.PaloturvaHallinta(hass); aja(hass, uusi.lataa()); sekunnit(hass, uusi, 130)
    assert uusi.p.kuitatut == {e} and not _tuuletus(hass)


@pytest.mark.parametrize("ensin_kuitattu", [False, True])
def test_paloturva_pois_ja_varoitin_tavoittamaton_palauttaa_ilmanvaihdon(ensin_kuitattu):
    e, f = "binary_sensor.keittio_savu", "binary_sensor.olohuone_savu"
    hass, pt = koti(); rivi = types.SimpleNamespace(disabled_by=None)
    pt._rek = _rekisteri({e: rivi, f: rivi}); pt.aloita()
    hass.aseta(e, "on"); hass.aseta(f, "on"); aja(hass)
    if ensin_kuitattu:
        aja(hass, pt.kuittaa())
    hass.states.t[e].state = "unavailable"; hass.services.kutsut.clear(); pt.ilmoitukset.clear()
    if not ensin_kuitattu:
        with pytest.raises(S.PaloVirhe, match="palo_kuittaamatta"):          # toinen varoitin on tavoitettavissa
            aja(hass, pt.aseta({"kaytossa": False}, vahvistettu=True))
        assert pt.p.aktiivinen and pt.p.asetukset["kaytossa"]
        aja(hass, pt.kuittaa()); hass.services.kutsut.clear(); pt.ilmoitukset.clear()
    aja(hass, pt.aseta({"kaytossa": False}))
    assert pt.p.kuitatut == {f} and not _tuuletus(hass), "toinen varoitin havaitsee yhä savua"
    hass.states.t[f].state = "unavailable"; sekunnit(hass, pt, 70)
    assert not pt.p.kuitatut and not pt.p.toimet_paalla and _tuuletus(hass) == [{"entity_id": "fan.ilmanvaihto"}]
    assert not [i for i in pt.ilmoitukset if i["aihe"] == "palo_ohi"]


def test_paloturva_pois_palauttaa_heti_kun_ainoa_varoitin_on_tavoittamaton():
    hass, pt = koti(); e = "binary_sensor.keittio_savu"
    pt._rek = _rekisteri({e: types.SimpleNamespace(disabled_by=None)}); pt.aloita()
    hass.aseta(e, "on"); aja(hass); hass.states.t[e].state = "unavailable"
    aja(hass, pt.aseta({"kuulutus": False}))
    assert pt.p.aktiivinen and not _tuuletus(hass), "muu asetus ei kuittaa eikä palauta"
    aja(hass, pt.aseta({"kaytossa": False}, vahvistettu=True))
    assert not pt.p.aktiivinen and _tuuletus(hass) and P.Store.levy["klevra.paloturva"]["kuitatut"] == []


def test_paloturva_pois_vaatii_vahvistuksen_halytyksen_aikana():
    hass, pt = koti(venttiili=False); s, e = "binary_sensor.keittio_savu", "binary_sensor.kph_vuoto"
    hass.aseta(e, "on"); aja(hass)
    for vaihe in ("vuoto", "palo"):
        if vaihe == "palo":
            hass.aseta(s, "on"); aja(hass)
        with pytest.raises(S.PaloVirhe, match="palo_kuittaamatta"):
            aja(hass, pt.aseta({"kaytossa": False}))
        assert pt.p.asetukset["kaytossa"] is True and pt.p.vuodot
    aja(hass, pt.aseta({"valot": False}))                 # muut asetukset saa vaihtaa
    hass.services.kutsut.clear(); sekunnit(hass, pt, 31)
    assert kuulutukset(hass), "kuulutus jatkuu ilman vahvistusta"
    for tilat in ({}, {e: "unavailable"}, {e: "off", s: "unavailable"}, {e: "unavailable", s: "off"}):
        for x, tila in tilat.items():
            hass.aseta(x, tila)
        aja(hass)
        with pytest.raises(S.PaloVirhe, match="palo_kuittaamatta"):
            aja(hass, pt.aseta({"kaytossa": False}, vahvistettu=True))
        assert pt.p.aktiivinen and pt.p.vuodot, "vahvistus ei riitä, kun yksikin hälyttäjä on tavoitettavissa"
    hass.aseta(s, "unavailable"); aja(hass)
    with pytest.raises(S.PaloVirhe, match="palo_kuittaamatta"):          # tavoittamattomuus ei korvaa vahvistusta
        aja(hass, pt.aseta({"kaytossa": False}))
    aja(hass, pt.aseta({"kaytossa": False}, vahvistettu=True, kuka="Niko"))
    assert not pt.p.aktiivinen and not pt.p.vuodot and pt.kuittaamatta() == {"palo": None, "vuodot": []} and pt.p.kuittaaja == "Niko"
    hass.services.kutsut.clear(); sekunnit(hass, pt, 90)
    assert not kuulutukset(hass)
    assert hass.states.get("fan.ilmanvaihto").state == "on", "ilmanvaihto palautui"


def test_zwave_laukaisija_ei_ole_tavoittamaton_luettelosta_puuttumisen_takia():
    hass, pt = koti(venttiili=False); l = "zwave_js.a"
    laitteet = {"a": _Rivi(None)}
    pt._rek = _rekisteri({}, laitteet)
    omat = []
    pt._laite_entiteetit = lambda laite: [{"entity_id": x} for x in omat] if laite == "a" else []
    pt._toimi(pt.p.savu(l, True, Kello.t, "Eteinen", "savu")); aja(hass)

    def yritys():
        try:
            aja(hass, pt.aseta({"kaytossa": False}, vahvistettu=True))
        except S.PaloVirhe:
            return False
        aja(hass, pt.aseta({"kaytossa": True})); pt._toimi(pt.p.savu(l, True, Kello.t, "Eteinen", "savu")); aja(hass)
        return True
    assert yritys() is False, "laitteen tilaa ei tiedetä"
    hass.aseta("sensor.akku", "80"); hass.aseta("sensor.solmu", "alive"); hass.aseta("button.ping", "unknown")
    omat += ["sensor.akku", "sensor.solmu", "button.ping", "sensor.ilman_tilaa"]
    assert yritys() is False
    hass.aseta("sensor.akku", "unavailable")
    assert yritys() is False, "yksi entiteetti vastaa"
    hass.aseta("sensor.solmu", "dead")
    assert yritys() is True
    hass.aseta("sensor.solmu", "unavailable")
    assert yritys() is True, "painikkeen tila ei kerro yhteydestä"
    hass.aseta("sensor.solmu", "alive")
    assert yritys() is False
    laitteet["a"] = _Rivi("user")
    assert yritys() is True


def test_vuodon_kuittaus_koskee_vain_nahtya_vuotoa():
    hass, pt = koti(venttiili=False); e, f = "binary_sensor.kph_vuoto", "binary_sensor.keittio_vuoto"
    rivi = lambda x: next(r for r in pt.kuvaus()["vuotoanturit"] if r["entity"] == x)  # noqa: E731
    hass.aseta(e, "on"); aja(hass)
    eka = rivi(e)["aika"]
    assert eka == int(Kello.t) and isinstance(eka, int) and rivi(f)["aika"] is None
    r = aja(hass, pt.kuittaa_vuoto([e], aika=eka))
    assert r["kuitattu"] is True and r["anturit"] == [e] and rivi(e)["aika"] is None
    r = aja(hass, pt.kuittaa_vuoto([e], aika=eka))
    assert (r["kuitattu"], r["syy"], r["anturit"]) == (True, "jo_kuitattu", []) and "ajat" not in r, "toistettu kuittaus"
    pt.p.vuoto_kuitatut.clear()                          # käynnistyksen jälkeen: märkä, mutta kukaan ei ole kuitannut
    r = aja(hass, pt.kuittaa_vuoto([e], aika=eka))
    assert r["syy"] == "eri_halytys" and r["ajat"] == {}, "ei kuittaamatonta vuotoa: ei aikaa"
    hass.aseta(e, "off"); Kello.t += 100; hass.aseta(e, "on"); hass.aseta(f, "on"); aja(hass)
    for aika in (eka, eka + 1, "x", True, 0, [eka]):
        r = aja(hass, pt.kuittaa_vuoto([e, f], aika=aika))
        assert (r["kuitattu"], r["syy"]) == (False, "eri_halytys") and sorted(r["marat"]) == sorted([e, f]) and set(pt.p.vuodot) == {e, f}, aika
    r = aja(hass, pt.kuittaa_vuoto([e, "binary_sensor.etuovi"], aika=eka))
    assert r["ajat"] == {e: int(Kello.t)}, "vain pyydetyt, joilla on vuoto"
    assert aja(hass, pt.kuittaa_vuoto([f], aika=aja(hass, pt.kuittaa_vuoto([f], aika=eka))["ajat"][f]))["kuitattu"] is True, "uusi yritys kerrotulla ajalla"
    hass.aseta(f, "off"); hass.aseta(f, "on"); aja(hass)
    Kello.t += 50; hass.aseta(f, "off"); aja(hass, pt.kuittaa_vuoto([f])); hass.aseta(f, "on"); aja(hass)
    r = aja(hass, pt.kuittaa_vuoto([e, f], aika=rivi(e)["aika"]))
    assert r["anturit"] == [e] and set(pt.p.vuodot) == {f}, "samassa pyynnössä vain ajan mukainen vuoto"
    del hass.states.t[f]
    assert rivi(f)["aika"] == int(Kello.t), "myös poistetulla anturilla"
    assert aja(hass, pt.kuittaa_vuoto([f]))["kuitattu"] is True, "ilman aikaa kuten ennen"


def test_vuodon_aika_kulkee_molempia_reitteja():
    H, saatu = _lataa("hallinta"), []

    async def kuittaa_vuoto(anturit, **k):
        saatu.append((anturit, k))
    h = H.Hallinta.__new__(H.Hallinta)
    h.hass = types.SimpleNamespace(data={"klevra_paloturva": types.SimpleNamespace(kuittaa_vuoto=kuittaa_vuoto, kuvaus=dict)})
    for lisa in ({"aika": 5}, {}):
        asyncio.run(h._vuoto_kuittaa({"anturit": ["a"], **lisa}))
    assert [k["aika"] for _a, k in saatu] == [5, None]


def test_hallinta_valittaa_vahvistuksen():
    H, saatu = _lataa("hallinta"), []

    async def aseta(a, **k):
        saatu.append((a, k))
    h = H.Hallinta.__new__(H.Hallinta)
    h.hass = types.SimpleNamespace(data={"klevra_paloturva": types.SimpleNamespace(aseta=aseta, kuvaus=dict)})
    for lisa in ({}, {"vahvistettu": "true"}, {"vahvistettu": True, "kuka": "Niko"}):
        asyncio.run(h._palo_asetukset({"asetukset": {"kaytossa": False}, **lisa}))
    assert [k for _a, k in saatu] == [{"vahvistettu": False, "kuka": None}] * 2 + [{"vahvistettu": True, "kuka": "Niko"}]


def test_vuoto_kuittaa_on_hallinnassa_ja_turvakaistalla():
    assert "vuoto_kuittaa" in const.HALLINTA_TOIMINNOT and hasattr(_lataa("hallinta").Hallinta, "_vuoto_kuittaa")
    R = _lataa("rinnakkain")
    assert R.Tehtavajako.kaista({"toiminto": "vuoto_kuittaa"}) == "turva"


def test_kaynnissa_oleva_halytys_ei_toista_ilmoitusta():
    """Palvelin vanhentaa jonossa olevan kuittauksen, kun palo-ilmoitus on sitä uudempi: muistutuskuulutus ei saa tehdä ilmoitusta."""
    hass, pt = koti()
    _savu(hass, "binary_sensor.keittio_savu")
    for _ in range(600):
        Kello.t += 1
        pt._sekunti(None)
    aja(hass)
    assert len(kuulutukset(hass)) > 5
    assert [i["aihe"] for i in hass.data[const.DOMAIN]["entry"].lahetetyt] == ["palo"]
