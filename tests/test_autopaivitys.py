"""🌙 1.71.0: automaattiset päivitykset (Niko 16.12.2026 klo 22.40). Simulaatio: yö kerrallaan 5 min kierroksin."""
import asyncio
import sys
import time
import types

from test_silta import _lataa, hallinta

A = _lataa("autopaivitys")
D = 86400
SAUNA = "update.sauna_lampotila_firmware"
CORE = "update.home_assistant_core_update"
ADDON = "update.mosquitto_broker_update"


def rivi(eid, ryhma, versio="1", uusin="2", saatavilla=True, kaynnissa=False, nimi=None, varmuuskopio=False):
    return {"entiteetti": eid, "ryhma": ryhma, "versio": versio, "uusin": uusin, "saatavilla": saatavilla,
            "kaynnissa": kaynnissa, "nimi": nimi or eid, "laite": nimi, "varmuuskopio": varmuuskopio}


def test_oletukset_ja_asetusten_tarkistus():
    a = A.asetukset()
    assert a == {"ryhmat": {"klevra": True, "laite": True, "sovellus": False, "ha": False}, "alku": "03:00", "loppu": "05:00", "odota_paivaa": 7}
    b = A.asetukset({"ryhmat": {"ha": True, "outo": True}, "alku": "2:30", "odota_paivaa": 0}, a)
    assert b["ryhmat"]["ha"] is True and "outo" not in b["ryhmat"] and b["alku"] == "02:30" and b["odota_paivaa"] == 0
    for huono in ({"odota_paivaa": 31}, {"odota_paivaa": True}, {"alku": "25:00"}, {"alku": "03:00", "loppu": "03:00"}):
        try:
            A.asetukset(huono, a)
            assert False, huono
        except A.AsetusVirhe:
            pass


def test_luokat_ja_ikkuna():
    assert A.luokka(rivi(A.KLEVRA_ENTITEETTI, "hacs")) == "klevra" and A.luokka(rivi("update.muu_hacs", "hacs")) is None
    assert A.luokka(rivi(CORE, "ha")) == "ha" and A.luokka(rivi(ADDON, "ha")) == "sovellus" and A.luokka(rivi(SAUNA, "laite")) == "laite"
    assert A.ikkunassa(3 * 60, "03:00", "05:00") and not A.ikkunassa(5 * 60, "03:00", "05:00")
    assert A.ikkunassa(23 * 60 + 30, "23:00", "01:00") and A.ikkunassa(30, "23:00", "01:00") and not A.ikkunassa(120, "23:00", "01:00")


def test_odotus_ryhmat_ja_epaonnistunut():
    a, nyt = A.asetukset(), 100 * D
    rivit = [rivi(SAUNA, "laite"), rivi(CORE, "ha"), rivi(ADDON, "ha")]
    tila = {"nahty": A.paivita_nahty({}, rivit, nyt - 6 * D), "epaonnistuneet": {}}
    assert A.seuraava(rivit, a, tila, nyt) is None                          # 6 pv < 7 pv
    tila["nahty"] = A.paivita_nahty({}, rivit, nyt - 7 * D)
    r, lk = A.seuraava(rivit, a, tila, nyt)
    assert r["entiteetti"] == SAUNA and lk == "laite"                     # HA ja sovellus pois oletuksena
    tila["epaonnistuneet"] = {SAUNA: "2"}
    assert A.seuraava(rivit, a, tila, nyt) is None                          # sama versio ei uudelleen
    uusi = [rivi(SAUNA, "laite", uusin="3")]
    tila["nahty"] = A.paivita_nahty(tila["nahty"], uusi, nyt)              # uusi versio: odotus alkaa alusta
    assert A.seuraava(uusi, a, tila, nyt + 6 * D) is None and A.seuraava(uusi, a, tila, nyt + 7 * D)[0]["uusin"] == "3"
    b = A.asetukset({"ryhmat": {"ha": True, "sovellus": True, "laite": False}}, a)
    tila = {"nahty": A.paivita_nahty({}, rivit, nyt - 8 * D), "epaonnistuneet": {}}
    assert A.seuraava(rivit, b, tila, nyt)[1] == "sovellus"                 # HA viimeisenä (uudelleenkäynnistys)


def test_tulos():
    k = {"entiteetti": SAUNA, "uusi": "2", "aika": 0}
    assert A.tulos(k, rivi(SAUNA, "laite", versio="2", saatavilla=False), 60) == "ok"
    assert A.tulos(k, rivi(SAUNA, "laite", kaynnissa=True), 60) is None
    assert A.tulos(k, rivi(SAUNA, "laite", kaynnissa=True), A.AIKARAJA_S + 1) == "virhe"
    assert A.tulos(k, rivi(SAUNA, "laite"), A.PALUU_S - 1) is None and A.tulos(k, rivi(SAUNA, "laite"), A.PALUU_S + 1) == "virhe"
    assert A.tulos(k, None, 60) is None                                     # HA käynnistyy, rivi puuttuu hetken


class Koti:
    """HA:n malli: update.install asentaa (laite 10 min, HA-core käynnistää uudelleen), esteet tiloista."""

    def __init__(self, rivit, kaatuvat=()):
        self.rivit = {r["entiteetti"]: dict(r) for r in rivit}
        self.kaatuvat, self.asennukset, self.tilat, self.data = set(kaatuvat), [], [], {}
        self.kutsut = []
        self.varatut = {}          # entiteetti → syykoodi tai kutsuttava: mitä varaustarkistus vastaa (oikeat rekisterit: tests_ha/test_paivitysvaraus_ha.py)
        self.kysytyt = []

    def asenna(self, eid, nyt):
        r = self.rivit[eid]
        r["kaynnissa"] = True
        self.asennukset.append((eid, nyt))

    def aika(self, nyt):
        for eid, alku in self.asennukset:
            r = self.rivit[eid]
            if r["kaynnissa"] and nyt - alku >= 600:
                r["kaynnissa"] = False
                if eid not in self.kaatuvat:
                    r["versio"], r["saatavilla"] = r["uusin"], False


def aja_yo(auto, koti, alku, loppu="06:00", paiva=100):
    """5 min kierrokset paivan klo alku..loppu (paikallista aikaa)."""
    pohja = time.mktime(time.strptime("2026-12-%02d 00:00" % (paiva % 28 + 1), "%Y-%m-%d %H:%M"))
    h, m = (int(x) for x in alku.split(":"))
    nyt = pohja + h * 3600 + m * 60
    lh, lm = (int(x) for x in loppu.split(":"))
    loppu_s = pohja + lh * 3600 + lm * 60
    while nyt <= loppu_s:
        koti.aika(nyt)
        A._nyt = lambda n=nyt: n
        asyncio.run(auto.kierros())
        nyt += 300


def _auto(koti, asetukset=None, nahty_ennen=8 * D):
    a = A.AutoPaivitys.__new__(A.AutoPaivitys)
    a.asetukset = A.asetukset(asetukset)
    a.tila = {"nahty": {}, "epaonnistuneet": {}, "kesken": None, "yo": [], "loki": []}
    a.ilmoitukset, a.viimeisin_este, a._purut = [], [], []

    async def tallenna():
        pass
    a.tallenna = tallenna
    a._kaynnistyy = lambda k: a.ilmoitukset.append({"laji": "paivitys_kaynnistys", "nimi": k["nimi"]})

    def varaus(r):
        """Tässä mallissa ei ole laiterekisteriä, joten oikea tarkistus ohittaisi jokaisen laitteen (fail-closed). Vastaus tulee kodin mallista."""
        koti.kysytyt.append(r["entiteetti"])
        v = koti.varatut.get(r["entiteetti"])
        return v() if callable(v) else v
    a._varaus = varaus

    async def call(d, p, data, blocking=False):
        koti.kutsut.append((d, p, data))
        if (d, p) == ("update", "install"):
            koti.asenna(data["entity_id"], A._nyt())
    a.hass = types.SimpleNamespace(data=koti.data, services=types.SimpleNamespace(async_call=call),
                                   states=types.SimpleNamespace(async_all=lambda d=None: koti.tilat),
                                   loop=types.SimpleNamespace(call_later=lambda *x: None), async_create_task=lambda c: c.close())
    return a


def _kytke(monkeypatch, koti):
    """Päivitysrivit kodin mallista (`from .paivitysvahti import lue_rivit` lukee klevra.paivitysvahti-moduulin)."""
    pv = _lataa("paivitysvahti")
    monkeypatch.setattr(pv, "lue_rivit", lambda hass: [dict(r) for r in koti.rivit.values()])
    monkeypatch.setattr(A, "_nyt", A._nyt)
    return pv


def test_yo_kaksi_laitetta_yksi_kerrallaan_ja_yhteenveto(monkeypatch):
    koti = Koti([rivi(SAUNA, "laite", "1.8.99-pillprod0", "2.0.3", nimi="Sauna lämpötila"),
                 rivi("update.eteinen_valo_firmware", "laite", "1.0", "1.1", nimi="Eteisen valo"), rivi(CORE, "ha", "2026.12.1", "2026.12.2")])
    _kytke(monkeypatch, koti)
    auto = _auto(koti)
    aja_yo(auto, koti, "02:30", "02:55", paiva=1)                            # ennen ikkunaa: näkee versiot, ei asenna
    assert koti.asennukset == []
    auto.tila["nahty"] = {e: {**n, "aika": n["aika"] - 8 * D} for e, n in auto.tila["nahty"].items()}
    aja_yo(auto, koti, "03:00", "05:30", paiva=1)
    assert [e for e, _ in koti.asennukset] == ["update.eteinen_valo_firmware", SAUNA]   # aakkosjärjestys, ei HA:ta
    assert koti.asennukset[1][1] - koti.asennukset[0][1] >= 600                       # vasta kun edellinen valmis
    i = [x for x in auto.ilmoitukset if x.get("aihe") == "paivitys_tehty"]
    assert len(i) == 1 and i[0]["otsikko"] == "Päivitetty yöllä" and "Sauna lämpötila 1.8.99-pillprod0 → 2.0.3" in i[0]["teksti"]
    assert all(l["tulos"] == "ok" for l in auto.tila["loki"]) and len(auto.tila["loki"]) == 2


def test_esteet_estavat(monkeypatch):
    koti = Koti([rivi(SAUNA, "laite")])
    _kytke(monkeypatch, koti)
    for tilat, syy in (([types.SimpleNamespace(entity_id="alarm_control_panel.koti", state="armed_away", attributes={})], "halytin_viritetty"),
                       ([types.SimpleNamespace(entity_id="sensor.klevra_puhallin_kph_tila", state="sauna", attributes={})], "saunatila"),
                       ([types.SimpleNamespace(entity_id="binary_sensor.vuoto", state="on", attributes={"device_class": "moisture"})], "vuoto_tai_palo"),
                       ([types.SimpleNamespace(entity_id="climate.sauna", state="heat", attributes={})], "sauna")):
        koti.tilat = tilat
        auto = _auto(koti)
        auto.tila["nahty"] = {SAUNA: {"versio": "2", "aika": 0}}
        aja_yo(auto, koti, "03:00", "04:00")
        assert koti.asennukset == [] and syy in auto.viimeisin_este
    koti.tilat = []
    koti.data["klevra_halytin"] = types.SimpleNamespace(h=types.SimpleNamespace(tila="poissa"))
    assert A.esteet(types.SimpleNamespace(data=koti.data, states=types.SimpleNamespace(async_all=lambda d=None: []))) == ["halytin_viritetty"]


def test_epaonnistunut_ilmoitetaan_eika_yriteta_uudelleen(monkeypatch):
    koti = Koti([rivi(SAUNA, "laite", nimi="Sauna lämpötila")], kaatuvat=[SAUNA])
    _kytke(monkeypatch, koti)
    auto = _auto(koti)
    auto.tila["nahty"] = {SAUNA: {"versio": "2", "aika": 0}}
    aja_yo(auto, koti, "03:00", "05:00", paiva=1)
    aja_yo(auto, koti, "03:00", "05:00", paiva=2)
    assert len(koti.asennukset) == 1 and auto.tila["epaonnistuneet"] == {SAUNA: "2"}
    v = [x for x in auto.ilmoitukset if x.get("aihe") == "paivitys_virhe"]
    assert len(v) == 1 and "Sauna lämpötila" in v[0]["otsikko"] and "ei yritetä uudelleen" in v[0]["teksti"]


def test_ha_varmuuskopio_ja_kaynnistysilmoitus(monkeypatch):
    koti = Koti([rivi(CORE, "ha", "2026.12.1", "2026.12.2", varmuuskopio=True), rivi(ADDON, "ha", varmuuskopio=True)])
    _kytke(monkeypatch, koti)
    auto = _auto(koti, {"ryhmat": {"ha": True, "sovellus": True}})
    auto.tila["nahty"] = {CORE: {"versio": "2026.12.2", "aika": 0}, ADDON: {"versio": "2", "aika": 0}}
    aja_yo(auto, koti, "03:00", "05:00")
    asennukset = [c for c in koti.kutsut if c[:2] == ("update", "install")]
    assert [c[2]["entity_id"] for c in asennukset] == [ADDON, CORE] and all(c[2].get("backup") is True for c in asennukset)
    assert [x["nimi"] for x in auto.ilmoitukset if x.get("laji") == "paivitys_kaynnistys"] == [CORE]


def test_hallinta_toiminnot():
    from test_silta import const

    assert {"autopaivitys", "autopaivitys_aseta"} <= set(const.HALLINTA_TOIMINNOT) and const.HALLINTA_VERSIO >= 49
    olio = types.SimpleNamespace(kuvaus=lambda: {"asetukset": A.asetukset()})

    async def aseta(d):
        return {"asetukset": A.asetukset(d)}
    olio.aseta = aseta
    h = hallinta.Hallinta(types.SimpleNamespace(data={"klevra_autopaivitys": olio}))
    ok, t = asyncio.run(h.suorita("autopaivitys_aseta", {"odota_paivaa": 3}))
    assert ok and t["autopaivitys"]["asetukset"]["odota_paivaa"] == 3
    ok, t = asyncio.run(h.suorita("autopaivitys_aseta", {"odota_paivaa": 99}))
    assert not ok and t["syy"] == "odotus_ei_kelpaa"
    ok, t = asyncio.run(hallinta.Hallinta(types.SimpleNamespace(data={})).suorita("autopaivitys", {}))
    assert not ok and t["syy"] == "autopaivitys_ei_kaytossa"


# ── 🌙 Oma itsepäivitys ilman update.klevra_home -entiteettiä (levykuvakodit, Home 1 17.12.2026) ─────────────────────

SHA = "ab" * 32


def test_itse_tieto_tarkistetaan_ja_rivi_vain_ilman_entiteettia():
    assert A.itse_tieto({"versio": "9.0.0", "sha256": SHA.upper(), "url": "https://paha.example"}, "1.88.1") == {"versio": "9.0.0", "sha256": SHA, "heti": False}
    for huono in (None, "x", {"versio": "1.88.1", "sha256": SHA}, {"versio": "1.88.0", "sha256": SHA},       # ei uudempi
                  {"versio": "9.0", "sha256": SHA}, {"versio": "9.0.0", "sha256": "z" * 64}, {"versio": "9.0.0"}):
        assert A.itse_tieto(huono, "1.88.1") is None, huono
    t = A.itse_tieto({"versio": "9.0.0", "sha256": SHA}, "1.88.1")
    r = A.itse_rivi([rivi(SAUNA, "laite")], t, "1.88.1")
    assert r["entiteetti"] == A.ITSE_ENTITEETTI and r["uusin"] == "9.0.0" and r["versio"] == "1.88.1" and A.luokka(r) == "klevra"
    assert A.itse_rivi([rivi(A.KLEVRA_ENTITEETTI, "hacs")], t, "1.88.1") is None                  # 🔴 HACS-reitti ennallaan
    assert A.itse_rivi([], None, "1.88.1") is None


def _itse(monkeypatch, koti, hylkaa=None):
    kutsut = []

    async def itsepaivita(self, tiedot, kaynnista=None, esteet=None):
        kutsut.append(dict(tiedot))
        if kaynnista:
            kaynnista()
        if hylkaa:
            raise sys.modules["klevra.hallinta"].Hylatty(hylkaa)
        return {"paivitetty": tiedot["versio"]}
    # Se moduuli, jonka `from .hallinta import Hallinta` saa (toinen testi voi ladata klevra.hallinta uudelleen).
    monkeypatch.setattr(sys.modules["klevra.hallinta"].Hallinta, "_itsepaivita", itsepaivita)
    koti.data["klevra_itsepaivitys"] = {"versio": "9.0.0", "sha256": SHA}
    auto = _auto(koti)
    auto.tila["nahty"] = {A.ITSE_ENTITEETTI: {"versio": "9.0.0", "aika": 0}}
    return auto, kutsut


def test_yo_itsepaivitys_ilman_entiteettia_ja_tulos_uudelleenkaynnistyksen_jalkeen(monkeypatch):
    koti = Koti([rivi(SAUNA, "laite", saatavilla=False)])
    _kytke(monkeypatch, koti)
    auto, kutsut = _itse(monkeypatch, koti)
    aja_yo(auto, koti, "02:00", "02:55", paiva=3)
    assert kutsut == []                                                     # ikkunan ulkopuolella ei ajeta
    aja_yo(auto, koti, "03:00", "03:20", paiva=3)
    assert kutsut == [{"versio": "9.0.0", "sha256": SHA}]                  # 🔴 kerran, palvelimen versio ja tiiviste
    assert not [c for c in koti.kutsut if c[:2] == ("update", "install")]  # ei HACSin entiteettiä
    assert auto.tila["kesken"]["entiteetti"] == A.ITSE_ENTITEETTI
    assert [x["nimi"] for x in auto.ilmoitukset if x.get("laji") == "paivitys_kaynnistys"] == ["Klevra Home"]
    # HA käynnistyi uudelleen uudella versiolla: palvelin ei enää anna tietoa, tulos omasta versiosta.
    koti.data["klevra_itsepaivitys"] = None
    monkeypatch.setattr(sys.modules["klevra.const"], "LISAOSA_VERSIO", "9.0.0")   # `from .const import` lukee tämän
    aja_yo(auto, koti, "03:25", "05:30", paiva=3)
    assert auto.tila["kesken"] is None and auto.tila["loki"][-1]["tulos"] == "ok" and len(kutsut) == 1
    i = [x for x in auto.ilmoitukset if x.get("aihe") == "paivitys_tehty"]
    assert len(i) == 1 and "Klevra Home" in i[0]["teksti"] and "9.0.0" in i[0]["teksti"]


def test_yo_itsepaivitys_hylatty_ilmoitetaan_eika_yriteta_uudelleen(monkeypatch):
    koti = Koti([])
    _kytke(monkeypatch, koti)
    auto, kutsut = _itse(monkeypatch, koti, hylkaa="tiiviste_ei_tasmaa")
    aja_yo(auto, koti, "03:00", "05:00", paiva=4)
    aja_yo(auto, koti, "03:00", "05:00", paiva=5)
    assert len(kutsut) == 1 and auto.tila["epaonnistuneet"] == {A.ITSE_ENTITEETTI: "9.0.0"} and auto.tila["kesken"] is None
    assert auto.tila["loki"][-1]["tulos"] == "virhe" and auto.tila["loki"][-1]["syy"] == "tiiviste_ei_tasmaa"
    v = [x for x in auto.ilmoitukset if x.get("aihe") == "paivitys_virhe"]
    assert len(v) == 1 and "Klevra Home" in v[0]["otsikko"]
    assert v[0]["syy"] == "tiiviste_ei_tasmaa"                                        # palvelin kertoo syyn selkokielellä
    assert "syy" not in A.virheilmoitus({"nimi": "x", "uusi": "1"}, 0, "Failed: http://10.0.0.1/x")      # vapaa teksti ei lähde kodista


def test_yo_itsepaivitys_esteet_ja_entiteetti_olemassa(monkeypatch):
    koti = Koti([])
    _kytke(monkeypatch, koti)
    auto, kutsut = _itse(monkeypatch, koti)
    koti.tilat = [types.SimpleNamespace(entity_id="alarm_control_panel.koti", state="armed_away", attributes={})]
    aja_yo(auto, koti, "03:00", "04:00", paiva=6)
    assert kutsut == [] and "halytin_viritetty" in auto.viimeisin_este
    koti.tilat = []
    koti.rivit[A.KLEVRA_ENTITEETTI] = rivi(A.KLEVRA_ENTITEETTI, "hacs", "1.88.1", "9.0.0")
    auto.tila["nahty"][A.KLEVRA_ENTITEETTI] = {"versio": "9.0.0", "aika": 0}
    aja_yo(auto, koti, "03:00", "03:10", paiva=6)
    assert kutsut == [] and [c[2]["entity_id"] for c in koti.kutsut if c[:2] == ("update", "install")] == [A.KLEVRA_ENTITEETTI]


def test_yo_itsepaivitys_ei_palannut_uudella_versiolla_on_virhe_45_min_jalkeen(monkeypatch):
    koti = Koti([])
    _kytke(monkeypatch, koti)
    auto, kutsut = _itse(monkeypatch, koti)
    aja_yo(auto, koti, "03:00", "03:40", paiva=7)                         # käynnistys kesken: ei vielä virhettä
    assert len(kutsut) == 1 and auto.tila["kesken"] is not None
    aja_yo(auto, koti, "03:45", "04:00", paiva=7)                         # palautus tai ei uutta versiota 45 min jälkeen
    assert auto.tila["kesken"] is None and auto.tila["epaonnistuneet"] == {A.ITSE_ENTITEETTI: "9.0.0", A.PALAUTETTU: "9.0.0"} and len(kutsut) == 1
    assert auto.kuvaus()["epaonnistuneet"] == {A.ITSE_ENTITEETTI: "9.0.0"}


def test_yo_itsepaivitys_noudattaa_kayttajan_asetusta(monkeypatch):
    """🔴 Pääkoodari 17.12.: palvelimen tieto ei saa käynnistää asennusta, jos käyttäjä on kytkenyt Klevran autopäivityksen pois."""
    koti = Koti([])
    _kytke(monkeypatch, koti)
    auto, kutsut = _itse(monkeypatch, koti)
    auto.asetukset = A.asetukset({"ryhmat": {"klevra": False}})
    aja_yo(auto, koti, "03:00", "05:00", paiva=8)
    assert kutsut == [] and auto.tila["kesken"] is None
    auto.asetukset = A.asetukset({"ryhmat": {"klevra": True}})
    aja_yo(auto, koti, "03:00", "03:05", paiva=9)
    assert len(kutsut) == 1                                                # sama koti asetus päällä: ajetaan


def test_hacs_restart_tarkistaa_esteet_uudelleen(monkeypatch):
    """🔴 Home 1 19.12.2026: restart 90 s asennuksesta ei saa ajaa esteen (hälytin, sauna…) aikana; este lykkää, ja max 2 h jälkeen ei käynnistetä."""
    koti = Koti([])
    auto = _auto(koti)
    ajat = []
    auto.hass.loop = types.SimpleNamespace(call_later=lambda t, f: ajat.append(t))
    auto.hass.async_create_task = lambda c: asyncio.run(c)
    A._nyt = lambda: 1000.0
    koti.tilat = [types.SimpleNamespace(entity_id="alarm_control_panel.koti", state="armed_away", attributes={})]
    asyncio.run(auto._restart_jos_saa(1000.0))
    assert [c for c in koti.kutsut if c[1] == "restart"] == [] and ajat == [A.RESTART_LYKKAYS_S] and "halytin_viritetty" in auto.viimeisin_este
    A._nyt = lambda: 1000.0 + A.RESTART_LYKKAYS_MAX_S + 1
    asyncio.run(auto._restart_jos_saa(1000.0))
    assert [c for c in koti.kutsut if c[1] == "restart"] == [] and len(ajat) == 1          # liian pitkä lykkäys: ei käynnistetä, ei uutta yritystä
    A._nyt = lambda: 1000.0
    koti.tilat = []
    asyncio.run(auto._restart_jos_saa(1000.0))
    assert [c for c in koti.kutsut if c[:2] == ("homeassistant", "restart")] and len(ajat) == 1


# ── ⚡ Heti-päivitys (Home 1 19.12.2026, Niko: «päivittyy heti, kun uusi versio on tarjolla») ───────────────────────────────

def _heti(monkeypatch, koti, heti=True, ryhmat=None):
    auto, kutsut = _itse(monkeypatch, koti)
    koti.data["klevra_itsepaivitys"] = {"versio": "9.0.0", "sha256": SHA, **({"heti": True} if heti else {})}
    auto.tila["nahty"] = {}                                                  # ei odotusta: ensinäkemä on nyt
    if ryhmat is not None:
        auto.asetukset = A.asetukset({"ryhmat": ryhmat})
    return auto, kutsut


def _kierros_klo(auto, koti, kello="12:00", paiva=5):
    pohja = time.mktime(time.strptime("2026-12-%02d %s" % (paiva, kello), "%Y-%m-%d %H:%M"))
    A._nyt = lambda: pohja
    asyncio.run(auto.kierros())
    return pohja


def test_heti_paivittaa_klevran_ikkunan_ulkopuolella_ilman_odotusta(monkeypatch):
    koti = Koti([rivi(SAUNA, "laite")])
    _kytke(monkeypatch, koti)
    auto, kutsut = _heti(monkeypatch, koti)
    _kierros_klo(auto, koti, "12:00")
    assert kutsut == [{"versio": "9.0.0", "sha256": SHA}]                   # puolen päivän aikaan, ensinäkemällä
    assert auto.tila["kesken"]["tapa"] == "heti"
    assert koti.asennukset == []                                             # laitepäivitys (muu ryhmä) ei lähde ikkunan ulkopuolella


def test_ilman_heti_lippua_ei_ikkunan_ulkopuolella(monkeypatch):
    koti = Koti([])
    _kytke(monkeypatch, koti)
    auto, kutsut = _heti(monkeypatch, koti, heti=False)
    _kierros_klo(auto, koti, "12:00")
    assert kutsut == [] and auto.tila["kesken"] is None


def test_heti_noudattaa_klevra_ryhman_kytkinta(monkeypatch):
    koti = Koti([])
    _kytke(monkeypatch, koti)
    auto, kutsut = _heti(monkeypatch, koti, ryhmat={"klevra": False})
    _kierros_klo(auto, koti, "12:00")
    assert kutsut == []


def test_heti_esteet_estavat(monkeypatch):
    hallinta_mod = sys.modules["klevra.hallinta"]
    for nimi in ("hallintatehtava_kesken", "hallintatehtava_juuri_valmis", "komento", "varmuuskopio", "halytin", "hallintatehtava_vanha_ok"):
        koti = Koti([])
        _kytke(monkeypatch, koti)
        auto, kutsut = _heti(monkeypatch, koti)
        pohja = time.mktime(time.strptime("2026-12-05 12:00", "%Y-%m-%d %H:%M"))
        monkeypatch.setitem(hallinta_mod.KESKEN, "n", 1 if nimi == "hallintatehtava_kesken" else 0)
        monkeypatch.setitem(hallinta_mod.KESKEN, "valmis", pohja - 30 if nimi == "hallintatehtava_juuri_valmis"
                            else pohja - 600 if nimi == "hallintatehtava_vanha_ok" else 0.0)
        if nimi == "komento":
            koti.data["klevra_viime_komento"] = pohja - 30
        if nimi == "varmuuskopio":
            koti.tilat = [types.SimpleNamespace(entity_id="sensor.backup_backup_manager_state", state="create_backup", attributes={})]
        if nimi == "halytin":
            koti.tilat = [types.SimpleNamespace(entity_id="alarm_control_panel.koti", state="armed_away", attributes={})]
        _kierros_klo(auto, koti, "12:00", 5)
        if nimi == "hallintatehtava_vanha_ok":
            assert kutsut == [{"versio": "9.0.0", "sha256": SHA}], nimi      # 10 min vanha valmistuminen ei estä
        else:
            assert kutsut == [] and auto.tila["kesken"] is None and auto.viimeisin_este, nimi


def test_heti_kirjaa_tavan_ja_ilmoittaa_heti(monkeypatch):
    koti = Koti([])
    _kytke(monkeypatch, koti)
    auto, kutsut = _heti(monkeypatch, koti)
    alku = _kierros_klo(auto, koti, "12:00")
    koti.data["klevra_itsepaivitys"] = None
    monkeypatch.setattr(sys.modules["klevra.const"], "LISAOSA_VERSIO", "9.0.0")
    A._nyt = lambda: alku + 300
    asyncio.run(auto.kierros())
    assert auto.tila["loki"][-1]["tulos"] == "ok" and auto.tila["loki"][-1]["tapa"] == "heti"
    i = [x for x in auto.ilmoitukset if x.get("aihe") == "paivitys_tehty"]
    assert len(i) == 1 and i[0]["otsikko"] == "Päivitetty automaattisesti" and auto.tila["yo"] == []


def test_heti_kaynnistys_tarkistaa_esteet_uudelleen(monkeypatch):
    koti = Koti([])
    _kytke(monkeypatch, koti)
    auto, kutsut = _heti(monkeypatch, koti)
    ajat = []
    auto.hass.loop = types.SimpleNamespace(call_later=lambda t, f: ajat.append(t))
    _kierros_klo(auto, koti, "12:00")
    assert ajat == [5]                                                       # itsepäivityksen restart kulkee tarkistuksen kautta
    auto.hass.async_create_task = lambda c: asyncio.run(c)
    koti.data["klevra_viime_komento"] = A._nyt() - 10
    asyncio.run(auto._restart_jos_saa(A._nyt(), True))
    assert not [c for c in koti.kutsut if c[:2] == ("homeassistant", "restart")] and ajat == [5, A.RESTART_LYKKAYS_S]


def test_heti_hacs_koti_pyytaa_tarkistuksen_kerran_per_versio(monkeypatch):
    koti = Koti([rivi(A.KLEVRA_ENTITEETTI, "hacs", versio="1", uusin="1", saatavilla=False)])
    _kytke(monkeypatch, koti)
    auto, _ = _heti(monkeypatch, koti)
    auto.hass.states = types.SimpleNamespace(async_all=lambda d=None: [], get=lambda e: object() if e == A.KLEVRA_ENTITEETTI else None)
    _kierros_klo(auto, koti, "12:00")
    _kierros_klo(auto, koti, "12:05")
    haut = [c for c in koti.kutsut if c[:2] == ("homeassistant", "update_entity")]
    assert haut == [("homeassistant", "update_entity", {"entity_id": A.KLEVRA_ENTITEETTI})]


def test_hallinta_kesken_laskee_tehtavat_mutta_ei_paivityksia():
    hm = sys.modules["klevra.hallinta"]
    nahty = []

    async def hidas(self, tiedot):
        nahty.append(hm.KESKEN["n"])
        return {}
    h = hm.Hallinta(types.SimpleNamespace(data={}))
    h._tila_kesken_testi = lambda t: hidas(h, t)
    hm.HALLINTA_TOIMINNOT = set(hm.HALLINTA_TOIMINNOT) | {"tila_kesken_testi", "itsepaivita_testi"}
    h._itsepaivita_testi = lambda t: hidas(h, t)
    asyncio.run(h.suorita("tila_kesken_testi", {}))
    asyncio.run(h.suorita("itsepaivita_testi", {}))
    assert nahty == [1, 0] and hm.KESKEN["n"] == 0 and hm.hallinta_kesken(hm.KESKEN["valmis"] + 1) is True
    assert hm.hallinta_kesken(hm.KESKEN["valmis"] + 121) is False


def test_paluuaika_alkaa_vasta_kun_asennus_lakkasi(monkeypatch):
    """Laitteessa rakennettava sovellus on kesken yli 10 min: versio saa vaihtua vielä asennuksen päätyttyä, eikä sitä kirjata virheeksi."""
    koti = Koti([rivi(SAUNA, "laite", kaynnissa=True)])
    _kytke(monkeypatch, koti)
    auto = _auto(koti)
    auto.tila["kesken"] = {"entiteetti": SAUNA, "nimi": "x", "uusi": "2", "vanha": "1", "aika": 1000}
    A._nyt = lambda: 1000 + 20 * 60
    asyncio.run(auto.kierros())
    koti.rivit[SAUNA]["kaynnissa"] = False
    A._nyt = lambda: 1000 + 25 * 60
    asyncio.run(auto.kierros())
    assert auto.tila["kesken"] is not None and auto.tila["epaonnistuneet"] == {}
    A._nyt = lambda: 1000 + 31 * 60
    asyncio.run(auto.kierros())
    assert auto.tila["kesken"] is None and auto.tila["epaonnistuneet"] == {SAUNA: "2"}


# ── 🔒 Varaus (30.12.2026): laite, jota Home tai Varttivahti ohjaa, ei päivity yöllä. Oikeat rekisterit: tests_ha/test_paivitysvaraus_ha.py ──

def test_yo_varattu_laite_ohitetaan_syineen_ja_seuraava_saa_vuoron(monkeypatch):
    valo = "update.eteinen_valo_firmware"
    koti = Koti([rivi(SAUNA, "laite", "1.8.99", "2.0.3", nimi="Sauna lämpötila"), rivi(valo, "laite", "1.0", "1.1", nimi="Eteisen valo"),
                 rivi(CORE, "ha", "2026.12.1", "2026.12.2")])
    koti.varatut = {valo: "varttivahti"}                       # aakkosissa ensimmäinen: ei saa jäädä jonon tulpaksi
    _kytke(monkeypatch, koti)
    auto = _auto(koti, {"ryhmat": {"ha": True}})
    auto.tila["nahty"] = {SAUNA: {"versio": "2.0.3", "aika": 0}, valo: {"versio": "1.1", "aika": 0}, CORE: {"versio": "2026.12.2", "aika": 0}}
    aja_yo(auto, koti, "02:50", "03:25")
    assert [e for e, _ in koti.asennukset] == [SAUNA, CORE]    # varattu ohi, muut ryhmät ennallaan
    assert CORE not in koti.kysytyt and valo in koti.kysytyt   # varaus koskee vain laiteohjelmistoja
    assert auto.kuvaus()["ohitetut"] == [{"entiteetti": valo, "nimi": "Eteisen valo", "versio": "1.1", "syy": "varttivahti", "aika": auto.kuvaus()["ohitetut"][0]["aika"]}]
    assert auto.tila["epaonnistuneet"] == {} and not [i for i in auto.ilmoitukset if i.get("aihe") == "paivitys_virhe"]
    koti.varatut = {}                                          # varaus päättyy: seuraava yö päivittää laitteen ja lista tyhjenee
    aja_yo(auto, koti, "03:00", "03:10", paiva=101)
    assert [e for e, _ in koti.asennukset] == [SAUNA, CORE, valo] and auto.kuvaus()["ohitetut"] == []


def test_yo_varaus_kysytaan_uudelleen_juuri_ennen_komentoa(monkeypatch):
    koti = Koti([rivi(SAUNA, "laite", "1", "2", nimi="Sauna lämpötila")])
    vastaukset = iter([None, "kaytossa", None, None])          # valinta: vapaa; juuri ennen komentoa: käytössä; seuraava kierros: vapaa
    koti.varatut = {SAUNA: lambda: next(vastaukset)}
    _kytke(monkeypatch, koti)
    auto = _auto(koti)
    auto.tila["nahty"] = {SAUNA: {"versio": "2", "aika": 0}}
    aja_yo(auto, koti, "03:00", "03:00")
    assert koti.asennukset == [] and koti.kysytyt == [SAUNA, SAUNA] and auto.tila["kesken"] is None
    assert [x["syy"] for x in auto.kuvaus()["ohitetut"]] == ["kaytossa"] and auto.tila["epaonnistuneet"] == {}
    aja_yo(auto, koti, "03:05", "03:05")
    assert [e for e, _ in koti.asennukset] == [SAUNA] and koti.kysytyt == [SAUNA] * 4 and auto.kuvaus()["ohitetut"] == []


def test_varauksen_alilaitetestit_ajetaan_uudella_home_assistantilla():
    """Vanha HA ohittaa alilaitetestit (kanava on alilaite vasta HA 2026.9+): CI:ssä on oltava ajo uudella versiolla, jossa ne eivät voi ohittua."""
    import pathlib

    juuri = pathlib.Path(__file__).resolve().parents[1]
    ci = (juuri / ".github/workflows/testit.yml").read_text(encoding="utf-8")
    assert "homeassistant==2026.12." in ci and "pytest tests_ha/test_paivitysvaraus_ha.py -p tests_ha.ha_uusi" in ci
    assert "def test_uusi_home_assistant_ajaa_alilaitetestit" in (juuri / "tests_ha/test_paivitysvaraus_ha.py").read_text(encoding="utf-8")


def test_hacs_tarjoaa_vanhaa_versiota_klevra_paivittyy_itse(monkeypatch):
    """Niko 31.12.2026: HACS tarjosi yhä versiota 1.181.0, vaikka se oli jo käytössä ja 1.183.0 julkaistu. Koti ei päivittynyt lainkaan."""
    monkeypatch.setitem(sys.modules["klevra.hallinta"].KESKEN, "valmis", 0)          # aiempi testi jätti oikean kellonajan
    koti = Koti([rivi(A.KLEVRA_ENTITEETTI, "hacs", "1.0.0", "1.1.0")])
    _kytke(monkeypatch, koti)
    auto, kutsut = _heti(monkeypatch, koti)
    auto.hass.states = types.SimpleNamespace(async_all=lambda d=None: [], get=lambda e: object() if e == A.KLEVRA_ENTITEETTI else None)
    _kierros_klo(auto, koti, "12:00")
    _kierros_klo(auto, koti, "12:05")
    assert kutsut == []                                                      # HACSille annetaan ensin aikaa
    assert [c for c in koti.kutsut if c[:2] == ("homeassistant", "update_entity")] == [("homeassistant", "update_entity", {"entity_id": A.KLEVRA_ENTITEETTI})]
    _kierros_klo(auto, koti, "12:11")
    assert [k["versio"] for k in kutsut] == ["9.0.0"]
    assert not [c for c in koti.kutsut if c[:2] == ("update", "install")]    # 🔴 vanhaa versiota ei asenneta


def test_klevra_reitti():
    t, k = {"versio": "9.0.0", "sha256": SHA}, A.KLEVRA_ENTITEETTI
    uusi, vanha, muu = rivi(k, "hacs", "8.0.0", "9.0.0"), rivi(k, "hacs", "7.0.0", "8.0.0"), rivi(SAUNA, "laite")
    nimet = lambda rivit: [(r["entiteetti"], r["saatavilla"]) for r in rivit]  # noqa: E731
    assert A.klevra_reitti([uusi, muu], t, "8.0.0", {}, None) == [uusi, muu]                                    # HACS-reitti ennallaan
    assert A.klevra_reitti([{**uusi, "uusin": "v9.0.0"}], t, "8.0.0", {}, None)[0]["saatavilla"] is True
    assert A.klevra_reitti([uusi, muu], t, "8.0.0", {k: "9.0.0"}, None) == [muu]                                # HACS epäonnistui → oma reitti
    assert nimet(A.klevra_reitti([vanha], t, "8.0.0", {}, None)) == [(k, False)]
    assert nimet(A.klevra_reitti([vanha], t, "8.0.0", {}, A.HACS_ODOTUS_S - 1)) == [(k, False)]
    assert A.klevra_reitti([vanha], t, "8.0.0", {}, A.HACS_ODOTUS_S) == []
    # 🔴 oma asennus palautettiin: sama versio ei tule HACSin kautta, uudempi tulee
    for x in (t, None):
        assert nimet(A.klevra_reitti([uusi], x, "8.0.0", {A.ITSE_ENTITEETTI: "9.0.0", A.PALAUTETTU: "9.0.0"}, 9999)) == [(k, False)]
    assert A.klevra_reitti([uusi], t, "8.0.0", {A.ITSE_ENTITEETTI: "9.0.0"}, None) == [uusi]                    # latausvirhe: HACS on varareitti
    assert A.klevra_reitti([uusi], t, "8.0.0", {A.PALAUTETTU: "8.5.0"}, None) == [uusi]
    kaynnissa = {**vanha, "kaynnissa": True}
    assert A.klevra_reitti([kaynnissa], t, "8.0.0", {}, 9999) == [kaynnissa]                                     # HACS-asennus kesken: ei toista rinnalle
    assert nimet(A.klevra_reitti([vanha], None, "8.0.0", {}, None)) == [(k, False)]                             # 🔴 jo käytössä oleva versio ei asennu
    assert nimet(A.klevra_reitti([vanha], None, "7.0.0", {}, None)) == [(k, True)]
    assert A.uudempi("1.183.0", "1.99.0") and not A.uudempi("1.9.0", "1.10.0") and not A.uudempi("x", "1.0.0") and A.uudempi("1.0.0", "")
