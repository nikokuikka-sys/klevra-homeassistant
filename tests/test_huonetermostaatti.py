"""🌡️ Huonetermostaatti (huonelämmityksen vaihe 2, Niko 2.1.2027): säännöt ja Home Assistant -kerros oikealla koodilla, Home Assistant tynkänä.
Jokainen vartija sabotoidaan: `rikottu(tiedosto, a, b)` lataa lähteen kopion, jossa `a` on vaihdettu `b`:ksi, ja sama tarkistus ei saa enää mennä läpi.
Tässä tiedostossa ei ole oikeiden kotien tietoja: huoneet ja laitteet ovat keksittyjä."""
import asyncio
import json
import pathlib
import re
import sys
import types

import pytest

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
LAHTEET = {n: (JUURI / f"{n}.py").read_text(encoding="utf-8") for n in ("huonetermostaatti", "huonetermostaatti_ha")}
T0 = 1_800_000_000.0
MIN = 60
VARASTOT = {}
KELLO = [T0]
NC = {"initial_state": "on", "auto_on": True, "auto_on_delay": 2400, "auto_off": False, "auto_off_delay": 60, "name": "Lattia", "in_mode": "follow"}
NO = {"initial_state": "off", "auto_on": False, "auto_on_delay": 60, "auto_off": True, "auto_off_delay": 2400, "name": "Lattia", "in_mode": "follow"}
TEHDAS = {"initial_state": "restore_last", "auto_on": False, "auto_on_delay": 60, "auto_off": False, "auto_off_delay": 60, "name": "Lattia", "in_mode": "follow"}


_PUUTTUU = object()


class _Tyngat:
    """Home Assistantin tyngät vain tämän tiedoston ajaksi: muiden testien samannimiset tyngät palautetaan, kun lohko päättyy."""

    def __enter__(self):
        self.ennen = []

        def aseta(kohde, nimi, arvo):
            self.ennen.append((kohde, nimi, getattr(kohde, nimi, _PUUTTUU)))
            setattr(kohde, nimi, arvo)

        for nimi in ("homeassistant", "homeassistant.helpers", "homeassistant.helpers.event", "homeassistant.helpers.storage", "homeassistant.helpers.entity_registry"):
            sys.modules.setdefault(nimi, types.ModuleType(nimi))
        ev, st, er = (sys.modules["homeassistant.helpers." + x] for x in ("event", "storage", "entity_registry"))

        class Store:
            def __init__(self, hass, versio, avain):
                self.avain = avain

            async def async_load(self):
                return json.loads(json.dumps(VARASTOT[self.avain])) if self.avain in VARASTOT else None

            async def async_save(self, d):
                VARASTOT[self.avain] = json.loads(json.dumps(d))

        aseta(ev, "async_track_time_interval", lambda hass, fn, vali: (lambda: None))
        aseta(ev, "async_call_later", lambda hass, s, fn: (hass.ajastimet.append((s, fn)) or (lambda: None)))
        aseta(st, "Store", Store)
        aseta(er, "async_get", lambda hass: types.SimpleNamespace(async_get=lambda eid: hass.rekisteri.get(eid)))
        aseta(sys.modules["homeassistant.helpers"], "entity_registry", er)
        return self

    def __exit__(self, *_):
        for kohde, nimi, arvo in reversed(self.ennen):
            if arvo is _PUUTTUU:
                delattr(kohde, nimi)
            else:
                setattr(kohde, nimi, arvo)


@pytest.fixture(autouse=True)
def _tyngat_paalla():
    with _Tyngat():
        yield


def lataa(muutokset=None, paketti="klevra_ht"):
    """Oikea `huonetermostaatti.py`, `huonetermostaatti_ha.py`, `huonelammitys.py` ja `lampopiiri.py`; muu lisäosa tynkinä."""
    with _Tyngat():
        return _lataa(muutokset, paketti)


def _lataa(muutokset, paketti):
    p = sys.modules[paketti] = types.ModuleType(paketti)
    p.__path__ = [str(JUURI)]

    def tynka(nimi, **k):
        m = sys.modules[f"{paketti}.{nimi}"] = types.ModuleType(f"{paketti}.{nimi}")
        m.__dict__.update(k)
        setattr(p, nimi, m)

    async def kutsu(hass, domain, palvelu, data, **kw):
        if data.get("entity_id") in hass.suojatut:
            raise RuntimeError("suojattu")
        return await hass.services.async_call(domain, palvelu, data, **kw)

    async def katkaise(hass, domain, palvelu, data, **kw):
        return await hass.services.async_call(domain, palvelu, data, **kw)

    class Virhe(Exception):
        pass

    async def lue(rpc=None, block=None):
        if rpc.ajastukset is None:
            raise Virhe("ei_yhteytta")
        return rpc.ajastukset

    tynka("suojatut", kutsu=kutsu, katkaise=katkaise, estaa=lambda hass, eid, palvelu: eid in hass.suojatut)
    tynka("shellyajastukset", lue=lue, Virhe=Virhe)
    tynka("huonelammitys_ha", HUONELAMMITYS_AVAIN="klevra_huonelammitys")
    tynka("lampopumpputiedot", vika=lambda y: {"tila": y.get("vika")})
    tynka("lampopumpputiedot_ha", hae=lambda hass: hass.pumput)
    ulos = {}
    for nimi in ("huonelammitys", "lampopiiri", "huonetermostaatti", "huonetermostaatti_ha"):
        lahde = (muutokset or {}).get(nimi) or (JUURI / f"{nimi}.py").read_text(encoding="utf-8")
        m = types.ModuleType(f"{paketti}.{nimi}")
        m.__package__ = paketti
        sys.modules[f"{paketti}.{nimi}"] = m
        setattr(p, nimi, m)
        exec(compile(lahde, str(JUURI / f"{nimi}.py"), "exec"), m.__dict__)
        ulos[nimi] = m
    ha = ulos["huonetermostaatti_ha"]
    ha.time = types.SimpleNamespace(time=lambda: KELLO[0])
    ha.TILAN_ODOTUS_S = 0
    return ulos["huonetermostaatti"], ha


T, H = lataa()


def rikottu(tiedosto, a, b):
    assert LAHTEET[tiedosto].count(a) >= 1, "sabotaasin kohta puuttuu: " + a
    return lataa({tiedosto: LAHTEET[tiedosto].replace(a, b)}, "klevra_ht_rikki")


# ── koti tynkänä ──
class Tila:
    def __init__(self, state, ika_s=0, **attr):
        self.state, self.attributes = str(state), attr
        self.last_reported = self.last_updated = types.SimpleNamespace(timestamp=lambda t=KELLO[0] - ika_s: t)


class Rpc:
    """Shellyn RPC-laite: asetukset integraation muistissa (`config`) ja laitteella (`laite`). Kirjoitukset kirjataan."""

    def __init__(self, asetus, ajastukset):
        self.initialized, self.ajastukset, self.kirjoitukset, self.tapa = True, ajastukset, [], "ok"
        self.laite = dict(asetus) if asetus else None
        self.config = {"switch:0": dict(asetus)} if asetus else {}

    async def call_rpc(self, metodi, parametrit=None):
        if self.tapa == "mykka" or self.laite is None:
            raise RuntimeError("ei vastaa")
        if metodi == "Switch.GetConfig":
            return dict(self.laite)
        assert metodi == "Switch.SetConfig", metodi
        self.kirjoitukset.append(dict(parametrit["config"]))
        if self.tapa == "hylkaa":
            raise RuntimeError("kirjoitus hylätty")
        if self.tapa != "ei_tartu":
            self.laite.update(parametrit["config"])
        return {"restart_required": False}


class Hass:
    def __init__(self):
        self.tilat, self.kutsut, self.ilmoitukset, self.ajastimet, self.rekisteri, self.laitteet = {}, [], [], [], {}, {}
        self.suojatut, self.viive, self.mykka = set(), set(), set()
        self.pumput = {"pumput": [], "syy": "ei_vicarea"}
        self.data = {"klevra_huonelammitys": types.SimpleNamespace(d={"asetukset": {}})}
        self.states = types.SimpleNamespace(get=lambda e: self.tilat.get(e))
        self.services = types.SimpleNamespace(async_call=self.kutsu)
        self.config_entries = types.SimpleNamespace(async_get_entry=lambda i: self.laitteet.get(i))

    async def kutsu(self, domain, palvelu, data, blocking=False, **k):
        if domain == "persistent_notification":
            self.ilmoitukset.append(data.get("message"))
            return
        eid = data["entity_id"]
        self.kutsut.append((palvelu, eid))
        if eid in self.mykka:
            raise RuntimeError("laite ei vastaa")
        if eid not in self.viive:
            self.tilat[eid] = Tila("on" if palvelu == "turn_on" else "off")

    def rele(self, eid, asetus=NC, paalla=True, ajastukset=()):
        rpc = Rpc(asetus, list(ajastukset) if ajastukset is not None else None)
        self.laitteet[eid] = types.SimpleNamespace(domain="shelly", runtime_data=types.SimpleNamespace(rpc=types.SimpleNamespace(device=rpc)))
        self.rekisteri[eid] = types.SimpleNamespace(domain="switch", config_entry_id=eid, unique_id="AABB-switch:0")
        self.tilat[eid] = Tila("on" if paalla else "off")
        return rpc

    def rpc(self, eid):
        return self.laitteet[eid].runtime_data.rpc.device

    def lampo(self, eid, c, ika_s=0):
        self.tilat[eid] = Tila(c, ika_s, unit_of_measurement="°C")

    def huone(self, nimi, **k):
        self.data["klevra_huonelammitys"].d["asetukset"][nimi] = {"lattia": "vinyylikorkki", "kaytto": "makuuhuone", "tavoite_c": 21.0, **k}

    def on(self, eid):
        return self.tilat[eid].state == "on"


def aja(c):
    return asyncio.run(c)


def koti(huoneita=3, piireja=9, asetus=NC, toimilaji="nc", kayttoon=True, moduuli=None, paalla=None):
    """Keksitty koti: makuuhuoneet MH 1…n, jokaisella rele, huoneen anturi ja lattia-anturi. → (hass, hallinta)"""
    VARASTOT.clear()
    KELLO[0] = T0
    hass, M = Hass(), moduuli or H
    o = M.HuonetermostaattiHallinta(hass)
    aja(o.lataa())
    aja(o.aseta({"talo": {"piireja": piireja, "kaytossa": True}}))
    for i in range(1, huoneita + 1):
        nimi = f"MH {i}"
        hass.huone(nimi)
        hass.rele(f"switch.mh{i}", asetus, paalla=(toimilaji != "no") if paalla is None else paalla)
        hass.lampo(f"sensor.mh{i}", 21.0)
        hass.lampo(f"sensor.mh{i}_lattia", 24.0)
        r = aja(o.aseta({"huone": nimi, "rele": f"switch.mh{i}", "anturi": f"sensor.mh{i}", "lattia_anturi": f"sensor.mh{i}_lattia", "toimilaji": toimilaji,
                         "pilvitermostaatti_poistettu": True, **({"kaytossa": True, "hyvaksyn": True} if kayttoon else {})}))
        assert r["ok"], r
    hass.kutsut.clear()
    return hass, o


def kierros(hass, o, minuutteja=1, lammot=None):
    """Aika eteenpäin ja kierros joka minuutti. Anturit raportoivat joka minuutti, ellei `lammot` anna arvoa None (anturi hiljenee)."""
    for _ in range(minuutteja):
        KELLO[0] += MIN
        for eid, s in list(hass.tilat.items()):
            if eid.startswith("sensor.") and (lammot is None or eid not in lammot or lammot[eid] is not None):
                hass.lampo(eid, lammot[eid] if lammot and eid in lammot else s.state)
        aja(o.aja())


def rivi(o, huone):
    return next(r for r in aja(o.tila({}))["huoneet"] if r["huone"] == huone)


# ── säännöt (puhdas) ──
def test_laatta_markatila_olohuone_keittio_ja_kaytava_eivat_sulkeudu_koskaan():
    ok = {"lattia": "vinyylikorkki", "kaytto": "makuuhuone"}
    assert T.aina_auki("MH 1", ok) is None
    assert T.aina_auki("MH 1", {**ok, "lattia": "laatta"}) == "lattia_ei_sallittu"
    assert T.aina_auki("MH 1", {"kaytto": "makuuhuone"}) == "lattia_ei_sallittu"            # pinta ei tiedossa
    for kaytto in ("olohuone", "keittio", "kaytava", "eteinen", "markatila", None, "jotain"):
        assert T.aina_auki("MH 1", {**ok, "kaytto": kaytto}) == "huone_aina_auki", kaytto
    for nimi in ("Olohuone", "Keittiö", "Käytävä", "Eteinen", "KPH", "Kylpyhuone", "Sauna", "WC alakerta", "Kodinhoitohuone"):
        assert T.aina_auki(nimi, ok) == "huone_aina_auki", nimi                                # nimi estää, vaikka käyttö olisi valittu väärin
    assert T.aina_auki("Makuuhuone", {"lattia": "vinyylikorkki", "kaytto": None}) == "huone_aina_auki"      # nimi ei koskaan salli
    assert T.aina_auki("MH 1", {**ok, "lammitystapa": "sahkolattia"}) == "lammitystapa_ei_tuettu"
    tapaukset = (("MH 1", {**ok, "lattia": "laatta"}), ("MH 1", {**ok, "kaytto": "olohuone"}), ("Olohuone", ok))
    for a in ('if a.get("lattia") not in SALLITUT_LATTIAT:', 'if a.get("kaytto") not in RAJOITETTAVAT:', "if isinstance(nimi, str) and AINA_AUKI_NIMI.search(nimi):"):
        R, _ = rikottu("huonetermostaatti", a, "if False:")
        assert any(R.aina_auki(n, x) is None for n, x in tapaukset), a


def test_vikaturva_luetaan_releesta_eika_tuntematon_ole_kunnossa():
    def r(**k):
        a = {**NC, **k}
        return {"luettu": True, "initial_state": a["initial_state"], "auto_on": a["auto_on"], "auto_on_delay_s": a["auto_on_delay"], "auto_off": a["auto_off"],
                "auto_off_delay_s": a["auto_off_delay"], "ajastuksia": 0}
    assert T.vikaturva(r(), "nc") == {"luettu": True, "kunnossa": True, "laji": "nc", "viive_s": 2400, "ohje": None}
    assert T.vikaturva(r(), "no")["kunnossa"] is False and T.vikaturva(r(), "no")["ohje"] == "no_asetukset"        # NC-asetus ei suojaa NO-kytkentää
    assert T.vikaturva(r(**NO), "no")["kunnossa"] is True and T.vikaturva(r(**NO), "no")["laji"] == "no"
    for muutos in ({"initial_state": "off"}, {"initial_state": "restore_last"}, {"auto_on": False}, {"auto_on_delay": 300}, {"auto_on_delay": 7200}, {"auto_off": True}):
        x = T.vikaturva(r(**muutos), "nc")
        assert x["kunnossa"] is False and x["ohje"] == "nc_asetukset" and x["viive_s"] is None, muutos
    for tuntematon in (None, {"luettu": False}, {"luettu": True, "initial_state": None, "auto_on": True, "auto_off": False}, {**r(), "auto_on": None}):
        assert T.vikaturva(tuntematon, "nc")["kunnossa"] is None and T.vikaturva(tuntematon, "nc")["luettu"] is False
    R, _ = rikottu("huonetermostaatti", 'r["initial_state"] == "on" and r["auto_on"] is True and r["auto_off"] is False', 'r["auto_off"] is False')
    assert R.vikaturva(r(auto_on=False), "nc")["kunnossa"] is True


def test_talon_suoja_enintaan_kaksi_kiinni_ja_70_prosenttia_auki():
    assert [T.kiinni_enintaan(n) for n in (None, 1, 2, 3, 4, 5, 6, 7, 9, 12, 40)] == [0, 0, 0, 0, 1, 1, 1, 2, 2, 2, 2]
    assert T.kiinni_enintaan(True) == 0 and T.kiinni_enintaan(9.0) == 0                       # vain kokonaisluku käyttäjältä
    for n in range(1, 41):
        assert n - T.kiinni_enintaan(n) >= 0.7 * n - 1e-9
    toiveet = {h: {"kiinni": True, "syy": "yli_kynnyksen", "jatkuu": False, "yli_c": y} for h, y in (("A", 0.2), ("B", 0.9), ("C", 0.5))}
    p = T.sovita(toiveet, 9)
    assert [h for h in p if p[h]["kiinni"]] == ["B", "C"] and p["A"] == {"kiinni": False, "syy": "talon_suoja", "tila": "odottaa_vuoroa"}        # kuumin ensin
    toiveet["A"]["jatkuu"] = True
    assert sorted(h for h, x in T.sovita(toiveet, 9).items() if x["kiinni"]) == ["A", "B"]      # jo kiinni oleva jatkaa, ei vaihdeta kesken
    assert sum(x["kiinni"] for x in T.sovita(toiveet, 4).values()) == 1 and sum(x["kiinni"] for x in T.sovita(toiveet, None).values()) == 0
    assert all(not x["kiinni"] for x in T.sovita(toiveet, 9, "pumppu_vika").values())
    R, _ = rikottu("huonetermostaatti", "return max(0, min(KIINNI_ENINTAAN, piireja - math.ceil(AUKI_OSUUS * piireja - 1e-9)))", "return piireja")
    assert sum(x["kiinni"] for x in R.sovita(toiveet, 9).values()) == 3


def test_talon_suojan_syyt():
    talo = {"kaytossa": True, "piireja": 9}
    assert T.talon_suoja(talo, "kunnossa", -3.0) is None and T.talon_suoja(talo, "ei_pumppua", None) is None
    assert T.talon_suoja(talo, "vika", 0) == "pumppu_vika" and T.talon_suoja(talo, "ei_tietoa", 0) == "pumppu_ei_tietoa" and T.talon_suoja(talo, "sulatus", 0) == "sulatus"
    assert T.talon_suoja(talo, "kunnossa", -15.1) == "pakkanen" and T.talon_suoja(talo, "kunnossa", -15.0) is None
    assert T.talon_suoja({"kaytossa": False}, "kunnossa", 0) == "pois" and T.talon_suoja(None, "kunnossa", 0) == "pois"
    assert T.talon_suoja(talo, "vika", -30, palo=True) == "palohalytys"
    for a in ("if pumppu in PUMPPU_ESTAA:", "if u is not None and u < ULKO_MIN_C:"):
        R, _ = rikottu("huonetermostaatti", a, "if False:")
        assert R.talon_suoja(talo, "vika", 0) is None or R.talon_suoja(talo, "kunnossa", -20) is None


def test_huoneen_toive_on_aina_jakso():
    def t(lampo, ika=30, tavoite=21.0, **ajo):
        return T.toive(lampo, ika, tavoite, ajo, T0)
    assert t(21.9) == {"kiinni": False, "syy": "alle_kynnyksen"} and t(22.0)["kiinni"] is False           # kynnys on tavoite + 1,0, ei tavoite
    assert t(22.1)["kiinni"] is True and t(22.1)["syy"] == "yli_kynnyksen" and abs(t(22.6)["yli_c"] - 0.6) < 1e-9
    assert t(21.0) == {"kiinni": False, "syy": "alle_tavoitteen"} and t(20.0)["syy"] == "alle_tavoitteen"
    # sulku jatkuu, kunnes huone on 0,5 °C kynnyksen alla tai 40 min on täynnä
    assert t(21.8, kiinni_alku=T0 - 10 * MIN)["kiinni"] is True and t(21.5, kiinni_alku=T0 - 10 * MIN) == {"kiinni": False, "syy": "alle_kynnyksen"}
    assert t(23.0, kiinni_alku=T0 - 39 * MIN)["kiinni"] is True and t(23.0, kiinni_alku=T0 - 40 * MIN) == {"kiinni": False, "syy": "jakso_taynna"}
    assert T.toive(23.0, 30, 21.0, {"kiinni_alku": T0 - 21 * MIN}, T0, 20 * MIN)["syy"] == "jakso_taynna"       # releen oma viive lyhentää jaksoa
    assert T.toive(23.0, 30, 21.0, {"kiinni_alku": T0 - 50 * MIN}, T0, 3600)["syy"] == "jakso_taynna"            # ei koskaan yli 40 min
    assert T.toive(23.0, 30, 21.0, {"kiinni_alku": T0 + 600}, T0)["kiinni"] is False                              # kello siirtyi: ei jäädä kiinni
    # sulun jälkeen vähintään 20 min auki
    assert t(23.0, auki_alku=T0 - 19 * MIN) == {"kiinni": False, "syy": "lepo"} and t(23.0, auki_alku=T0 - 20 * MIN)["kiinni"] is True
    # anturi puuttuu tai on yli 30 min vanha: auki, myös kesken sulun
    for lampo, ika in ((None, 30), (23.0, None), (23.0, 31 * MIN), ("23", 30), (True, 30)):
        assert T.toive(lampo, ika, 21.0, {"kiinni_alku": T0 - 5 * MIN}, T0) == {"kiinni": False, "syy": "anturi_vanha"}, (lampo, ika)
    assert t(23.0, tauko_asti=T0 + 60) == {"kiinni": False, "syy": "kasin"} and t(23.0, tauko_asti=T0 - 1)["kiinni"] is True
    for a, b in (("if not 0 <= nyt - alku < min(SULKU_MAX_S, max(60.0, sulku_max_s)):", "if False:"), ("if auki is not None and 0 <= nyt - auki < AUKI_MIN_S:", "if False:"),
                 ("if lampo is None or ika is None or ika > ANTURI_VANHENEE_S or ika < -300 or tavoite is None:", "if lampo is None or tavoite is None:"),
                 ("if lampo <= kynnys:", "if lampo <= tavoite:")):     # «alle tavoitteen» on toinen varmistus samalle asialle: kynnys − 0,5 on aina tavoitteen yläpuolella
        R, _ = rikottu("huonetermostaatti", a, b)
        assert (R.toive(23.0, 30, 21.0, {"kiinni_alku": T0 - 41 * MIN}, T0)["kiinni"] or R.toive(23.0, 30, 21.0, {"auki_alku": T0 - 5 * MIN}, T0)["kiinni"]
                or R.toive(23.0, 45 * MIN, 21.0, {}, T0)["kiinni"] or R.toive(21.5, 30, 21.0, {}, T0)["kiinni"] or R.toive(20.9, 30, 21.0, {"kiinni_alku": T0 - 60}, T0)["kiinni"]), a


def test_esteet_jarjestyksessa_eika_mitaan_arvata():
    k = {"huone": "MH 1", "rele": "switch.a", "anturi": "sensor.a", "toimilaji": "nc", "pilvitermostaatti_poistettu": True}
    asetus, talo = {"lattia": "puu", "kaytto": "makuuhuone"}, {"piireja": 9, "kaytossa": True}
    rele = {"luettu": True, "initial_state": "on", "auto_on": True, "auto_on_delay_s": 2400, "auto_off": False, "auto_off_delay_s": 0, "ajastuksia": 0}
    assert T.esteet(k, asetus, talo, rele) == []
    assert T.esteet({"huone": "MH 1"}, asetus, talo, None)[:2] == ["rele_puuttuu", "anturi_puuttuu"]
    assert T.esteet({**k, "toimilaji": None}, asetus, talo, rele) == ["toimilaji_puuttuu"]                                     # ei arvata suuntaa releen asetuksista
    assert T.esteet(k, asetus, talo, None) == ["vikaturva_ei_luettavissa"] and T.esteet(k, asetus, talo, {**rele, "ajastuksia": None}) == ["vikaturva_ei_luettavissa"]
    assert T.esteet(k, asetus, talo, {**rele, "auto_on": False}) == ["vikaturva_puuttuu"]
    assert T.esteet(k, asetus, talo, {**rele, "ajastuksia": 1}) == ["toinen_ohjaaja"] and T.esteet(k, asetus, talo, rele, varatut=["switch.a"]) == ["toinen_ohjaaja"]
    assert T.esteet(k, asetus, talo, rele, vieraita=3) == ["toinen_ohjaaja"] and T.esteet(k, asetus, talo, rele, vieraita=2) == [] and T.esteet(k, asetus, talo, rele, suojattu=True) == ["toinen_ohjaaja"]
    assert T.esteet({**k, "pilvitermostaatti_poistettu": False}, asetus, talo, rele) == ["pilvitermostaatti"]
    assert T.esteet(k, asetus, talo, rele, lampopiirin_releet={"switch.a"}) == ["lampopiiri_ohjaa"]
    assert T.esteet(k, asetus, {"piireja": None}, rele) == ["piirit_tuntematon"] and T.esteet(k, asetus, {"piireja": 3}, rele) == ["piireja_liian_vahan"]
    assert T.esteet(k, {"lattia": "laatta", "kaytto": "makuuhuone"}, talo, rele) == ["lattia_ei_sallittu"]
    kaikki = T.esteet({"huone": "Olohuone", "toimilaji": None}, {}, {}, None, vieraita=9)
    assert kaikki == ["rele_puuttuu", "anturi_puuttuu", "lattia_ei_sallittu", "toimilaji_puuttuu", "vikaturva_ei_luettavissa", "toinen_ohjaaja", "pilvitermostaatti", "piirit_tuntematon"]


def test_kytkennan_muutos_vie_hyvaksynnan():
    p = T.puhdista_kytkenta({"huone": " MH 1 ", "rele": "switch.a", "anturi": "sensor.a", "toimilaji": "nc", "kaytossa": True, "hyvaksyn": True})
    assert p["ok"] and p["hyvaksyn"] is True and p["arvot"]["huone"] == "MH 1" and p["arvot"]["kaytossa"] is True
    vanha = {**p["arvot"], "hyvaksytty": "2027-01-02T09:00:00Z"}
    assert T.puhdista_kytkenta({"huone": "MH 1", "pilvitermostaatti_poistettu": True}, vanha)["arvot"]["hyvaksytty"] == vanha["hyvaksytty"]
    for muutos in ({"rele": "switch.b"}, {"anturi": "sensor.b"}, {"toimilaji": "no"}):
        u = T.puhdista_kytkenta({"huone": "MH 1", **muutos}, vanha)["arvot"]
        assert u["hyvaksytty"] is None and u["kaytossa"] is False, muutos
    assert T.puhdista_kytkenta({"huone": "MH 1", "toimilaji": None, "kaytossa": True}, vanha)["arvot"]["kaytossa"] is False
    for huono, syy in (({"huone": ""}, "huone_puuttuu"), ({"huone": "x", "rele": "light.a"}, "rele_virheellinen"), ({"huone": "x", "rele": "shelly.aabb_0"}, "rele_virheellinen"),
                       ({"huone": "x", "anturi": "climate.a"}, "anturi_virheellinen"), ({"huone": "x", "toimilaji": "auki"}, "toimilaji_virheellinen")):
        assert T.puhdista_kytkenta(huono) == {"ok": False, "syy": syy}
    assert T.puhdista_talo({"piireja": 9, "kaytossa": True}) == {"ok": True, "talo": {"piireja": 9, "kaytossa": True}}
    for n in (0, 41, 9.5, "9", True):
        assert T.puhdista_talo({"piireja": n}) == {"ok": False, "syy": "piireja_virheellinen"}


def test_suuntakokeen_paattely_ja_ehdot():
    nc = {"luettu": True, "initial_state": "on", "auto_on": True, "auto_on_delay_s": 2400, "auto_off": False, "auto_off_delay_s": 0}
    no = {"luettu": True, "initial_state": "off", "auto_on": False, "auto_on_delay_s": 0, "auto_off": True, "auto_off_delay_s": 1200}
    assert T.koe_sallittu("on", nc) is None and T.koe_sallittu("off", no) is None
    assert T.koe_sallittu("off", nc) == "vikaturva_puuttuu" and T.koe_sallittu("on", no) == "vikaturva_puuttuu"      # releen oma ajastin ei palauttaisi käännöstä
    assert T.koe_sallittu("on", None) == "vikaturva_puuttuu" and T.koe_sallittu("on", {**nc, "auto_on": False}) == "vikaturva_puuttuu"
    assert T.koe_sallittu(None, nc) == "rele_ei_vastaa"
    assert T.koe_tulos("on", 24.0, 23.5)["ehdotus"] == "nc" and T.koe_tulos("on", 24.0, 24.5)["ehdotus"] == "no"       # rele pois → lattia viileni → päällä = auki = NC
    assert T.koe_tulos("off", 24.0, 23.5)["ehdotus"] == "no" and T.koe_tulos("off", 24.0, 24.5)["ehdotus"] == "nc"
    assert T.koe_tulos("on", 24.0, 23.8) == {"ehdotus": None, "peruste": {"lattia_ennen_c": 24.0, "lattia_jalkeen_c": 23.8, "muutos_c": -0.2}, "syy": "ei_selvinnyt"}
    assert T.koe_tulos("on", 24.0, None)["syy"] == "anturi_hiljaa" and T.koe_tulos("on", 24.0, None)["ehdotus"] is None
    R, _ = rikottu("huonetermostaatti", 'if (v["laji"] == "nc") != (rele_nyt == "on"):', "if False:")
    assert R.koe_sallittu("off", nc) is None


def test_turvan_kentat_ja_suunta_ennen_kuin_toimilaji_tiedetaan():
    assert T.turva_asetus("nc") == {"initial_state": "on", "auto_on": True, "auto_on_delay": 2400, "auto_off": False}
    assert T.turva_asetus("no") == {"initial_state": "off", "auto_off": True, "auto_off_delay": 2400, "auto_on": False}
    assert set(T.turva_asetus("nc")) | set(T.turva_asetus("no")) <= set(T.TURVA_KENTAT) and len(T.TURVA_KENTAT) == 5
    # valittu toimilaji ratkaisee; ilman sitä releen nykyinen tila: rele palaa itse siihen tilaan, jossa se oli ennen koetta
    assert T.turva_laji("nc", "off") == "nc" and T.turva_laji("no", "on") == "no"
    assert T.turva_laji(None, "on") == "nc" and T.turva_laji(None, "off") == "no" and T.turva_laji(None, None) is None
    for tila in ("on", "off"):
        laji = T.turva_laji(None, tila)
        a = T.turva_asetus(laji)
        rele = {"luettu": True, "initial_state": a["initial_state"], "auto_on": a["auto_on"], "auto_off": a["auto_off"], "auto_on_delay_s": a.get("auto_on_delay", 0), "auto_off_delay_s": a.get("auto_off_delay", 0)}
        assert T.koe_sallittu(tila, rele) is None                                                   # turva nykyisen tilan mukaan riittää kokeeseen kummallakin toimilaitteella
    assert T.turva_ennen(TEHDAS) == {k: TEHDAS[k] for k in T.TURVA_KENTAT} and "name" not in T.turva_ennen(TEHDAS)
    for vajaa in (None, {}, {**TEHDAS, "initial_state": "x"}, {**TEHDAS, "auto_on": None}, {k: v for k, v in TEHDAS.items() if k != "auto_off_delay"}):
        assert T.turva_ennen(vajaa) is None
    assert T.turva_sama(NC, T.turva_asetus("nc")) and not T.turva_sama({**NC, "auto_on_delay": 600}, T.turva_asetus("nc")) and not T.turva_sama({**NC, "auto_on": 1}, T.turva_asetus("nc"))
    assert not T.turva_sama(None, T.turva_asetus("nc")) and not T.turva_sama(NC, {})


def test_lahteessa_vain_releen_kytkenta_ja_turvan_viisi_kenttaa():
    for nimi, lahde in LAHTEET.items():
        koodi = re.sub(r'""".*?"""', "", lahde, flags=re.S)
        koodi = "\n".join(r.split("#")[0] for r in koodi.splitlines())
        assert not re.search(r"Switch\.Set\b|Schedule\.(Create|Update|Delete)|toggle_after|Sys\.|Shelly\.(Reboot|FactoryReset|Update)|KVS", koodi), nimi
        assert not re.search(r"climate|water_heater|number\.|set_temperature|set_hvac|set_value|fan\.", koodi), nimi
    ha = LAHTEET["huonetermostaatti_ha"]
    assert "async_call" not in LAHTEET["huonetermostaatti"] and "call_rpc" not in LAHTEET["huonetermostaatti"]
    assert set(re.findall(r'"(turn_\w+|create|dismiss)"', ha)) == {"turn_on", "turn_off", "create"}
    assert set(re.findall(r'(?:kutsu|katkaise)\)?\(self\.hass, "(\w+)"', ha)) == {"switch"} and set(re.findall(r'async_call\("(\w+)"', ha)) == {"persistent_notification"}
    # laitteen RPC-kutsuja on tasan kaksi: asetusten luku ja turvakenttien kirjoitus, ja kirjoitus on vain funktiossa, joka suodattaa kentät
    assert sorted(re.findall(r'call_rpc\("([\w.]+)"', ha)) == ["Switch.GetConfig", "Switch.SetConfig"]
    assert ha.count("_turva_kirjoita(") == 4 and "kentat = {k: v for k, v in kentat.items() if k in T.TURVA_KENTAT}" in ha        # määrittely, aseta, palauta ja purun palautus
    kierros_koodi = ha[ha.index("    async def _aja(self):"):ha.index("    async def _lopetukset(self, nyt):")]
    assert "_turva_kirjoita" not in kierros_koodi and "turva(" not in kierros_koodi and ".koe(" not in kierros_koodi            # kierros ei aseta turvaa eikä käynnistä koetta


# ── Home Assistant -kerros ──
def test_kaikki_on_pois_kunnes_kayttaja_kytkee_ja_hyvaksyy():
    hass, o = koti(huoneita=1, kayttoon=False)
    hass.lampo("sensor.mh1", 24.0)
    kierros(hass, o, 90)
    assert hass.kutsut == [] and rivi(o, "MH 1")["tila"] == "pois"                                   # kytketty, ei hyväksytty: releeseen ei kosketa
    assert aja(o.aseta({"huone": "MH 1", "kaytossa": True})) == {"ok": False, "syy": "hyvaksynta_puuttuu"}
    hass.rpc("switch.mh1").config["switch:0"]["auto_on"] = False
    r = aja(o.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True}))
    assert r == {"ok": False, "syy": "esteita", "esteet": ["vikaturva_puuttuu"]} and rivi(o, "MH 1")["vikaturva"]["ohje"] == "nc_asetukset"
    kierros(hass, o, 5)
    assert hass.kutsut == [] and hass.rpc("switch.mh1").kirjoitukset == []                            # este ei saa Klevraa korjaamaan relettä itse
    hass.rpc("switch.mh1").config["switch:0"]["auto_on"] = True                                      # käyttäjä korjasi releen omasta sovelluksesta
    r = aja(o.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True}))
    assert r["ok"] and r["huone"]["kaytossa"] is True and r["huone"]["hyvaksytty"] and r["huone"]["esteet"] == []
    kierros(hass, o, 2)
    assert hass.kutsut == [("turn_off", "switch.mh1")] and rivi(o, "MH 1")["tila"] == "rajoitettu"
    # talon kytkin pois: mikään huone ei sulkeudu, vaikka huone olisi hyväksytty
    hass, o = koti(huoneita=1)
    aja(o.aseta({"talo": {"kaytossa": False}}))
    hass.lampo("sensor.mh1", 24.0)
    kierros(hass, o, 30)
    assert hass.kutsut == [] and aja(o.tila({}))["talo"]["tila"] == "pois"
    _, RH = rikottu("huonetermostaatti_ha", 'if not p["hyvaksyn"]:', "if False:")
    hass, o = koti(huoneita=1, kayttoon=False, moduuli=RH)
    assert aja(o.aseta({"huone": "MH 1", "kaytossa": True}))["ok"] is True
    _, RH = rikottu("huonetermostaatti_ha", "            if not k.get(\"kaytossa\"):\n                continue", "            if False:\n                continue")
    hass, o = koti(huoneita=1, kayttoon=False, moduuli=RH)
    hass.lampo("sensor.mh1", 24.0)
    kierros(hass, o, 3)
    assert hass.kutsut != []


def test_kuuma_huone_rajoitetaan_jaksoissa_40_kiinni_ja_20_auki():
    hass, o = koti(huoneita=1)
    hass.lampo("sensor.mh1", 22.0)
    kierros(hass, o, 30)
    assert hass.kutsut == [] and rivi(o, "MH 1")["tila"] == "auki"                                  # tavoitteen yli mutta kynnyksen alla: tämä ei ole tavallinen termostaatti
    hass.lampo("sensor.mh1", 22.8)
    kierros(hass, o, 1)
    assert hass.kutsut == [("turn_off", "switch.mh1")] and not hass.on("switch.mh1")               # NC: rele pois = piiri kiinni
    kierros(hass, o, 38)
    assert len(hass.kutsut) == 1 and rivi(o, "MH 1")["kiinni_min"] == 38
    kierros(hass, o, 2)
    assert hass.kutsut[-1] == ("turn_on", "switch.mh1") and len(hass.kutsut) == 2
    kierros(hass, o, 1)
    assert rivi(o, "MH 1")["syy"] == "lepo" and rivi(o, "MH 1")["auki_min"] == 1
    kierros(hass, o, 17)
    assert len(hass.kutsut) == 2                                                                  # 20 min auki, vaikka huone on yhä kuuma
    kierros(hass, o, 3)
    assert hass.kutsut[-1] == ("turn_off", "switch.mh1") and len(hass.kutsut) == 3
    hass.lampo("sensor.mh1", 21.5)                                                                # 0,5 °C kynnyksen alla: sulku loppuu heti
    kierros(hass, o, 1)
    assert hass.kutsut[-1] == ("turn_on", "switch.mh1") and rivi(o, "MH 1")["kytkentoja_vrk"] == 4
    loki = [(x["tapahtuma"], x["syy"]) for x in aja(o.tila({}))["loki"] if x["tapahtuma"] in ("suljettu", "avattu")]
    assert loki == [("suljettu", "yli_kynnyksen"), ("avattu", "jakso_taynna"), ("suljettu", "yli_kynnyksen"), ("avattu", "alle_kynnyksen")]


def test_pumpun_suoja_enintaan_kaksi_piiria_kiinni_ja_kolmas_odottaa():
    hass, o = koti(huoneita=3, piireja=9)
    for i, c in ((1, 22.4), (2, 23.5), (3, 22.9)):
        hass.lampo(f"sensor.mh{i}", c)
    kierros(hass, o, 1)
    assert sorted(hass.kutsut) == [("turn_off", "switch.mh2"), ("turn_off", "switch.mh3")] and rivi(o, "MH 1")["tila"] == "odottaa_vuoroa"
    t = aja(o.tila({}))["talo"]
    assert (t["kiinni_nyt"], t["auki_nyt"], t["kiinni_enintaan"], t["tila"]) == (2, 7, 2, "ohjaa")
    kierros(hass, o, 41)                                                                          # kahden jakso täyttyi: kolmas saa vuoron
    assert not hass.on("switch.mh1") and hass.on("switch.mh2") and hass.on("switch.mh3")
    for _ in range(200):
        kierros(hass, o, 1)
        assert sum(1 for i in (1, 2, 3) if not hass.on(f"switch.mh{i}")) <= 2                       # ei koskaan kolmea yhtä aikaa
    # neljän piirin talo: yksi kerrallaan; kolmen piirin talossa ei yhtään
    hass, o = koti(huoneita=3, piireja=4)
    for i in (1, 2, 3):
        hass.lampo(f"sensor.mh{i}", 23.0)
    kierros(hass, o, 5)
    assert sum(1 for i in (1, 2, 3) if not hass.on(f"switch.mh{i}")) == 1
    aja(o.aseta({"talo": {"piireja": 3}}))
    assert all(hass.on(f"switch.mh{i}") for i in (1, 2, 3)) and rivi(o, "MH 1")["esteet"] == ["piireja_liian_vahan"]
    _, RH = rikottu("huonetermostaatti_ha", 'T.sovita(toiveet, self.d["talo"].get("piireja"), suoja)', "T.sovita(toiveet, 40, suoja)")
    hass, o = koti(huoneita=3, piireja=4, moduuli=RH)
    for i in (1, 2, 3):
        hass.lampo(f"sensor.mh{i}", 23.0)
    kierros(hass, o, 2)
    assert sum(1 for i in (1, 2, 3) if not hass.on(f"switch.mh{i}")) == 2


def test_anturi_vanha_pumpun_vika_sulatus_ja_pakkanen_avaavat():
    hass, o = koti(huoneita=2)
    hass.lampo("sensor.mh1", 23.0)
    hass.lampo("sensor.mh2", 23.0)
    kierros(hass, o, 2)
    assert not hass.on("switch.mh1") and not hass.on("switch.mh2")
    kierros(hass, o, 31, lammot={"sensor.mh1": None})                                             # MH 1:n anturi hiljeni: sen piiri aukeaa, kun lukema on yli 30 min vanha
    assert hass.on("switch.mh1") and rivi(o, "MH 1")["syy"] == "anturi_vanha" and rivi(o, "MH 1")["lampo_c"] is None
    kierros(hass, o, 60, lammot={"sensor.mh1": None})
    assert hass.on("switch.mh1")
    pumppu = {"tilat": {}, "mittarit": {"ulko_c": -3.0}, "ika_s": 60, "vanha": False}
    for muutos, syy in (({"tilat": {"lukko_hairio": True}}, "pumppu_vika"), ({"vika": "vastuksella"}, "pumppu_vika"), ({"tilat": {"sulatus": True}}, "sulatus"),
                        ({"vanha": True}, "pumppu_ei_tietoa"), ({"ika_s": None}, "pumppu_ei_tietoa"), ({"mittarit": {"ulko_c": -18.0}}, "pakkanen")):
        hass, o = koti(huoneita=1)
        hass.pumput = {"pumput": [dict(pumppu)]}
        hass.lampo("sensor.mh1", 23.0)
        kierros(hass, o, 2)
        assert not hass.on("switch.mh1"), "terve pumppu: rajoitus toimii"
        hass.pumput = {"pumput": [{**pumppu, **muutos}]}
        kierros(hass, o, 1)
        t = aja(o.tila({}))["talo"]
        assert hass.on("switch.mh1") and (t["tila"], t["syy"]) == ("suoja", syy), muutos
        kierros(hass, o, 90)
        assert hass.on("switch.mh1") and hass.kutsut.count(("turn_off", "switch.mh1")) == 1, muutos   # ei uutta sulkua niin kauan kuin syy on voimassa
    hass, o = koti(huoneita=1)
    hass.pumput = {"pumput": [], "syy": "ei_tuoretta_tietoa"}                                     # pumppu on tunnistettu, mutta tietoa ei saada
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 5)
    assert hass.kutsut == [] and aja(o.tila({}))["talo"]["pumppu"] == "ei_tietoa"
    _, RH = rikottu("huonetermostaatti_ha", 'suoja = T.talon_suoja(self.d["talo"], pumppu, ulko, palo)', 'suoja = T.talon_suoja(self.d["talo"], "kunnossa", None, palo)')
    hass, o = koti(huoneita=1, moduuli=RH)
    hass.pumput = {"pumput": [{**pumppu, "tilat": {"lukko_hairio": True}}]}
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 2)
    assert not hass.on("switch.mh1")


def test_palohalytyksen_aikana_releisiin_ei_kosketa():
    hass, o = koti(huoneita=1)
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 2)
    hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True))
    n = len(hass.kutsut)
    kierros(hass, o, 90)                                                                          # jakso täyttyisi: ei avausta eikä sulkua hälytyksen aikana
    assert len(hass.kutsut) == n and aja(o.tila({}))["talo"]["syy"] == "palohalytys"
    assert aja(o.koe({"huone": "MH 1", "toiminto": "aloita"})) == {"ok": False, "syy": "palohalytys"}
    assert aja(o.turva({"huone": "MH 1", "toiminto": "aseta"})) == {"ok": False, "syy": "palohalytys"}
    hass.data["klevra_paloturva"].p.aktiivinen = False
    kierros(hass, o, 1)
    assert hass.kutsut[-1] == ("turn_on", "switch.mh1")                                            # hälytyksen jälkeen jakso on täynnä: piiri auki
    _, RH = rikottu("huonetermostaatti_ha", "        if palo:\n            return ", "        if False:\n            return ")
    hass, o = koti(huoneita=1, moduuli=RH)
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 2)
    hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True))
    n = len(hass.kutsut)
    kierros(hass, o, 2)
    assert len(hass.kutsut) > n


def test_kayttajan_oma_kytkenta_tuo_tauon_ja_toistuva_vieras_kytkenta_lopettaa():
    hass, o = koti(huoneita=1)
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 10)
    hass.tilat["switch.mh1"] = Tila("on")                                                          # käyttäjä avasi piirin itse kesken sulun
    n = len(hass.kutsut)
    kierros(hass, o, 119)
    assert len(hass.kutsut) == n and rivi(o, "MH 1")["tila"] == "tauko" and rivi(o, "MH 1")["tauko_asti"]
    kierros(hass, o, 3)
    assert hass.kutsut[-1] == ("turn_off", "switch.mh1")                                           # tauon jälkeen säännöt jatkuvat
    # vieras sulku: rele menee kiinni-tilaan ilman Klevran komentoa. Ei avata väkisin; kolmannella kerralla ohjaus lopetetaan ja kerrotaan.
    hass, o = koti(huoneita=1)
    for kerta in (1, 2, 3):
        hass.tilat["switch.mh1"] = Tila("off")
        kierros(hass, o, 1)
        assert hass.kutsut == [], kerta
        if kerta < 3:
            assert rivi(o, "MH 1")["tila"] == "tauko"
            hass.tilat["switch.mh1"] = Tila("on")
            kierros(hass, o, 121)
    r = rivi(o, "MH 1")
    assert r["kaytossa"] is False and r["esteet"] == ["toinen_ohjaaja"] and len(hass.ilmoitukset) == 1 and "jokin muu kuin Klevra" in hass.ilmoitukset[0]
    kierros(hass, o, 200)
    assert hass.kutsut == [] and len(hass.ilmoitukset) == 1


def test_releen_oma_ajastin_paattaa_jakson_ilman_taukoa_ja_myohassa_paivittyva_tila_on_oma():
    hass, o = koti(huoneita=1, asetus={**NC, "auto_on_delay": 1200})
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 1)
    assert rivi(o, "MH 1")["sulku_max_min"] == 20 and rivi(o, "MH 1")["vikaturva"]["viive_min"] == 20
    kierros(hass, o, 19)
    hass.tilat["switch.mh1"] = Tila("on")                                                          # releen oma auto_on ehti ensin
    kierros(hass, o, 1)
    r = rivi(o, "MH 1")
    assert r["tila"] == "auki" and r["syy"] == "lepo" and r["tauko_asti"] is None and aja(o.tila({}))["loki"][-1]["syy"] == "releen_ajastin"
    # tila päivittyy komennon jälkeen myöhässä: seuraava kierros tunnistaa oman sulun eikä pidä sitä vieraana
    hass, o = koti(huoneita=1)
    hass.viive.add("switch.mh1")
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 1)
    assert hass.kutsut == [("turn_off", "switch.mh1")] and hass.on("switch.mh1")
    hass.tilat["switch.mh1"] = Tila("off")
    hass.viive.clear()
    kierros(hass, o, 1)
    assert rivi(o, "MH 1")["tila"] == "rajoitettu" and rivi(o, "MH 1")["tauko_asti"] is None and len(hass.kutsut) == 1
    kierros(hass, o, 40)
    assert hass.kutsut[-1] == ("turn_on", "switch.mh1")


def test_uudelleenkaynnistys_kesken_sulun_jatkaa_ja_avaa_ajallaan():
    hass, o = koti(huoneita=1)
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 10)
    assert not hass.on("switch.mh1")
    o2 = H.HuonetermostaattiHallinta(hass)                                                         # Home Assistant käynnistyi uudelleen: muisti tyhjä, talle ennallaan
    aja(o2.lataa())
    assert rivi(o2, "MH 1")["tila"] == "rajoitettu" and len(hass.kutsut) == 1
    kierros(hass, o2, 29)
    assert not hass.on("switch.mh1")
    kierros(hass, o2, 3)
    assert hass.on("switch.mh1")
    # katko oli pitkä: käynnistyksen ensimmäinen kierros avaa heti
    hass, o = koti(huoneita=1)
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 5)
    KELLO[0] += 3 * 3600
    hass.lampo("sensor.mh1", 23.0)
    o2 = H.HuonetermostaattiHallinta(hass)
    aja(o2.lataa())
    assert hass.on("switch.mh1")


def test_kaytosta_poisto_ja_talon_kytkin_avaavat_klevran_sulkeman_piirin():
    for pyynto in ({"huone": "MH 1", "kaytossa": False}, {"huone": "MH 1", "poista": True}, {"talo": {"kaytossa": False}}):
        hass, o = koti(huoneita=1)
        hass.lampo("sensor.mh1", 23.0)
        kierros(hass, o, 5)
        assert not hass.on("switch.mh1")
        assert aja(o.aseta(pyynto))["ok"]
        assert hass.on("switch.mh1"), pyynto
        kierros(hass, o, 120)
        assert hass.on("switch.mh1") and hass.kutsut.count(("turn_off", "switch.mh1")) == 1, pyynto
    # rele ei vastaa poiston hetkellä: avaus jää odottamaan ja tehdään, kun rele vastaa
    hass, o = koti(huoneita=1)
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 5)
    hass.tilat["switch.mh1"] = Tila("unavailable")
    aja(o.aseta({"huone": "MH 1", "kaytossa": False}))
    kierros(hass, o, 3)
    hass.tilat["switch.mh1"] = Tila("off")
    kierros(hass, o, 1)
    assert hass.on("switch.mh1")
    # piiri, jota Klevra ei sulkenut, jätetään rauhaan
    hass, o = koti(huoneita=1)
    hass.tilat["switch.mh1"] = Tila("off")
    aja(o.aseta({"huone": "MH 1", "kaytossa": False}))
    kierros(hass, o, 5)
    assert hass.kutsut == []


def test_no_toimilaite_sulkee_releen_paalle_ja_vaatii_oman_vikaturvansa():
    hass, o = koti(huoneita=1, asetus=NO, toimilaji="no")
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 1)
    assert hass.kutsut == [("turn_on", "switch.mh1")] and rivi(o, "MH 1")["vikaturva"]["laji"] == "no"
    kierros(hass, o, 40)
    assert hass.kutsut[-1] == ("turn_off", "switch.mh1")
    hass, o = koti(huoneita=1, asetus=NC, toimilaji="nc", kayttoon=False)
    r = aja(o.aseta({"huone": "MH 1", "toimilaji": "no", "kaytossa": True, "hyvaksyn": True}))
    assert r == {"ok": False, "syy": "esteita", "esteet": ["vikaturva_puuttuu"]}                      # NC-asetuksilla NO-kytkentä jäisi viassa kiinni


def test_lampopiiri_ja_huonetermostaatti_eivat_aja_samaa_relea_ja_palvelimen_varaus_estaa():
    hass, o = koti(huoneita=2, kayttoon=False)
    hass.data["klevra_lampopiiri"] = types.SimpleNamespace(j=types.SimpleNamespace(piirit={1: {"rele": "switch.mh1", "kaytossa": True}, 2: {"rele": "switch.mh2", "kaytossa": False}}, lopetukset={}))
    assert aja(o.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True})) == {"ok": False, "syy": "esteita", "esteet": ["lampopiiri_ohjaa"]}
    assert aja(o.koe({"huone": "MH 1", "toiminto": "aloita"})) == {"ok": False, "syy": "lampopiiri_ohjaa"}
    assert aja(o.turva({"huone": "MH 1", "toiminto": "aseta"})) == {"ok": False, "syy": "lampopiiri_ohjaa"}
    assert aja(o.aseta({"huone": "MH 2", "kaytossa": True, "hyvaksyn": True}))["ok"] and o.varaa("switch.mh2") and not o.varaa("switch.mh1")
    assert aja(o.aseta({"huone": "MH 1", "rele": "switch.mh2"})) == {"ok": False, "syy": "rele_varattu"}           # sama rele vain yhdelle huoneelle
    # lämpöpiiri otetaan käyttöön samalle releelle kesken käytön: huonetermostaatti avaa ja jää esteeseen
    hass.lampo("sensor.mh2", 23.0)
    kierros(hass, o, 2)
    assert not hass.on("switch.mh2")
    hass.data["klevra_lampopiiri"].j.piirit[2]["kaytossa"] = True
    kierros(hass, o, 1)
    assert hass.on("switch.mh2") and rivi(o, "MH 2")["esteet"] == ["lampopiiri_ohjaa"]
    n = len(hass.kutsut)
    kierros(hass, o, 60)
    assert len(hass.kutsut) == n
    # palvelin kertoo, että Varttivahti tai automaatio ohjaa relettä
    hass, o = koti(huoneita=1)
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 2)
    aja(o.tila({"varatut": ["switch.mh1", "light.x", 5]}))
    kierros(hass, o, 1)
    r = rivi(o, "MH 1")
    assert hass.on("switch.mh1") and r["kaytossa"] is False and r["esteet"] == ["toinen_ohjaaja"] and len(hass.ilmoitukset) == 1
    # suojattu laite releenä: ei ohjata
    hass, o = koti(huoneita=1, kayttoon=False)
    hass.suojatut.add("switch.mh1")
    assert aja(o.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True}))["esteet"] == ["toinen_ohjaaja"]


def test_vikaturvan_katoaminen_tai_releen_oma_ajastus_kesken_kayton_avaa_ja_estaa():
    for muutos, este in ((lambda rpc: rpc.config["switch:0"].update(auto_on=False), "vikaturva_puuttuu"), (lambda rpc: rpc.config.clear(), "vikaturva_ei_luettavissa"),
                         (lambda rpc: setattr(rpc, "initialized", False), "vikaturva_ei_luettavissa")):
        hass, o = koti(huoneita=1)
        hass.lampo("sensor.mh1", 23.0)
        kierros(hass, o, 2)
        assert not hass.on("switch.mh1")
        muutos(hass.rpc("switch.mh1"))
        kierros(hass, o, 1)
        assert hass.on("switch.mh1") and rivi(o, "MH 1")["esteet"] == [este] and rivi(o, "MH 1")["tila"] == "este"
        kierros(hass, o, 90)
        assert hass.kutsut.count(("turn_off", "switch.mh1")) == 1 and hass.rpc("switch.mh1").kirjoitukset == []
    hass, o = koti(huoneita=1, kayttoon=False)
    hass.rpc("switch.mh1").ajastukset = [{"paalla": True, "kanava": 0}]
    assert aja(o.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True}))["esteet"] == ["toinen_ohjaaja"]
    hass.rpc("switch.mh1").ajastukset = None                                                       # ajastuksia ei saatu luettua: tuntematon ei ole «ei ajastuksia»
    assert aja(o.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True}))["esteet"] == ["vikaturva_ei_luettavissa"]
    hass.rekisteri["switch.mh1"].domain = "light"
    assert aja(o.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True}))["esteet"] == ["vikaturva_ei_luettavissa"]
    _, RH = rikottu("huonetermostaatti_ha", "            if est:\n                if oma and kiinni:", "            if False:\n                if oma and kiinni:")
    hass, o = koti(huoneita=1, moduuli=RH)
    hass.lampo("sensor.mh1", 23.0)
    hass.rpc("switch.mh1").config["switch:0"].update(auto_on=False)
    kierros(hass, o, 2)
    assert not hass.on("switch.mh1")


def test_laatta_ja_olohuone_eivat_sulkeudu_vaikka_ne_kytkettaisiin():
    hass, o = koti(huoneita=2, kayttoon=False)
    hass.huone("MH 1", lattia="laatta")
    hass.huone("MH 2", kaytto="olohuone")
    for h, este in (("MH 1", "lattia_ei_sallittu"), ("MH 2", "huone_aina_auki")):
        assert aja(o.aseta({"huone": h, "kaytossa": True, "hyvaksyn": True})) == {"ok": False, "syy": "esteita", "esteet": [este]}
        assert rivi(o, h)["tila"] == "aina_auki"
    # lattia vaihdetaan laataksi kesken käytön: piiri aukeaa eikä sulkeudu enää
    hass, o = koti(huoneita=1)
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 2)
    hass.huone("MH 1", lattia="laatta")
    kierros(hass, o, 1)
    assert hass.on("switch.mh1") and rivi(o, "MH 1")["tila"] == "aina_auki"
    kierros(hass, o, 90)
    assert hass.kutsut.count(("turn_off", "switch.mh1")) == 1


def test_rele_joka_ei_vastaa_ei_saa_komentoja_arvauksella():
    hass, o = koti(huoneita=1)
    hass.lampo("sensor.mh1", 23.0)
    hass.tilat["switch.mh1"] = Tila("unavailable")
    kierros(hass, o, 10)
    assert hass.kutsut == [] and rivi(o, "MH 1")["syy"] == "rele_ei_vastaa"
    hass.tilat["switch.mh1"] = Tila("on")
    hass.mykka.add("switch.mh1")                                                                   # komento epäonnistuu: tilaa ei kirjata suljetuksi
    kierros(hass, o, 2)
    assert rivi(o, "MH 1")["kiinni_min"] is None and aja(o.tila({}))["talo"]["kiinni_nyt"] == 0


def test_kokeile_suunta_vain_pyynnosta_ja_vain_lattia_anturilla():
    hass, o = koti(huoneita=1, kayttoon=False)
    kierros(hass, o, 600)
    assert hass.kutsut == [] and aja(o.tila({}))["koe"] is None                                    # mikään kierros ei käynnistä koetta
    aja(o.aseta({"huone": "MH 1", "lattia_anturi": None}))
    assert aja(o.koe({"huone": "MH 1", "toiminto": "aloita"})) == {"ok": False, "syy": "ei_mittaria"} and hass.kutsut == []
    aja(o.aseta({"huone": "MH 1", "lattia_anturi": "sensor.mh1_lattia"}))
    r = aja(o.koe({"huone": "MH 1", "toiminto": "aloita"}))
    assert r["ok"] and r["koe"]["tila"] == "kaynnissa" and r["koe"]["rele_ennen"] == "on" and hass.kutsut == [("turn_off", "switch.mh1")] and hass.ajastimet[-1][0] == 600
    assert aja(o.koe({"huone": "MH 1", "toiminto": "aloita"})) == {"ok": False, "syy": "koe_kaynnissa"} and rivi(o, "MH 1")["tila"] == "koe"
    kierros(hass, o, 9, lammot={"sensor.mh1_lattia": 23.4})
    assert len(hass.kutsut) == 1
    kierros(hass, o, 1, lammot={"sensor.mh1_lattia": 23.4})
    k = aja(o.koe({"toiminto": "tila"}))["koe"]
    assert hass.kutsut == [("turn_off", "switch.mh1"), ("turn_on", "switch.mh1")] and k["tila"] == "valmis" and k["ehdotus"] == "nc" and k["peruste"]["muutos_c"] == -0.6
    # keskeytys palauttaa releen heti
    hass.kutsut.clear()
    aja(o.koe({"huone": "MH 1", "toiminto": "aloita"}))
    assert aja(o.koe({"toiminto": "keskeyta"}))["koe"]["tila"] == "keskeytetty" and hass.kutsut == [("turn_off", "switch.mh1"), ("turn_on", "switch.mh1")]
    # Home Assistant käynnistyy kesken kokeen: rele palautetaan
    aja(o.koe({"huone": "MH 1", "toiminto": "aloita"}))
    o2 = H.HuonetermostaattiHallinta(hass)
    aja(o2.lataa())
    assert hass.on("switch.mh1") and aja(o2.koe({"toiminto": "tila"}))["koe"]["tila"] == "keskeytetty"
    # esteet: rele on jo pois (releen oma ajastin ei palauttaisi käännöstä), vikaturva puuttuu, anturi hiljaa, huone käytössä
    hass.tilat["switch.mh1"] = Tila("off")
    assert aja(o2.koe({"huone": "MH 1", "toiminto": "aloita"})) == {"ok": False, "syy": "vikaturva_puuttuu"}
    hass.tilat["switch.mh1"] = Tila("on")
    hass.rpc("switch.mh1").config["switch:0"]["auto_on"] = False
    assert aja(o2.koe({"huone": "MH 1", "toiminto": "aloita"})) == {"ok": False, "syy": "vikaturva_puuttuu"}
    hass.rpc("switch.mh1").config["switch:0"]["auto_on"] = True
    hass.lampo("sensor.mh1_lattia", 24.0, ika_s=3600)
    assert aja(o2.koe({"huone": "MH 1", "toiminto": "aloita"})) == {"ok": False, "syy": "ei_mittaria"}
    hass.lampo("sensor.mh1_lattia", 24.0)
    assert aja(o2.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True}))["ok"]
    assert aja(o2.koe({"huone": "MH 1", "toiminto": "aloita"})) == {"ok": False, "syy": "huone_kaytossa"}
    _, RH = rikottu("huonetermostaatti_ha", 'if not k.get("lattia_anturi") or lattia is None or ika is None or ika > T.ANTURI_VANHENEE_S:', "if False:")
    hass, o = koti(huoneita=1, kayttoon=False, moduuli=RH)
    aja(o.aseta({"huone": "MH 1", "lattia_anturi": None}))
    assert aja(o.koe({"huone": "MH 1", "toiminto": "aloita"}))["ok"] is True


def test_turva_asetetaan_vain_painalluksesta_entiset_talteen_ja_palautetaan_purussa():
    hass, o = koti(huoneita=1, asetus=TEHDAS, toimilaji=None, kayttoon=False)
    rpc = hass.rpc("switch.mh1")
    kierros(hass, o, 120)
    assert rpc.kirjoitukset == [] and rivi(o, "MH 1")["vikaturva"] == {"luettu": True, "kunnossa": False, "laji": None, "viive_min": None, "ohje": "nc_asetukset",
                                                                       "voi_asettaa": True, "asetti": None, "palautettavissa": False}
    assert aja(o.koe({"huone": "MH 1", "toiminto": "aloita"})) == {"ok": False, "syy": "vikaturva_puuttuu"} and hass.kutsut == []
    # 1) suunta ei ole tiedossa, rele on päällä: turva nykyisen tilan mukaan (rele palaa itse päälle) → koe voi kääntää releen turvallisesti
    r = aja(o.turva({"huone": "MH 1", "toiminto": "aseta"}))
    assert r["ok"] and rpc.kirjoitukset == [{"initial_state": "on", "auto_on": True, "auto_on_delay": 2400, "auto_off": False}]
    assert rpc.laite["name"] == "Lattia" and rpc.laite["in_mode"] == "follow" and rpc.laite["auto_off_delay"] == 60            # muihin asetuksiin ei kosketa
    assert r["huone"]["vikaturva"]["asetti"] == "klevra" and r["huone"]["vikaturva"]["palautettavissa"] is True and r["huone"]["vikaturva"]["laji"] == "nc"
    assert o.d["huoneet"]["MH 1"]["turva_ennen"] == {k: TEHDAS[k] for k in T.TURVA_KENTAT}
    assert aja(o.turva({"huone": "MH 1", "toiminto": "aseta"}))["ok"] and len(rpc.kirjoitukset) == 1                           # jo kunnossa: ei kirjoiteta uudelleen
    assert aja(o.koe({"huone": "MH 1", "toiminto": "aloita"}))["ok"] and hass.kutsut == [("turn_off", "switch.mh1")]
    kierros(hass, o, 10, lammot={"sensor.mh1_lattia": 24.6})                                       # lattia lämpeni, kun rele oli pois: toimilaite on NO
    assert aja(o.koe({"toiminto": "tila"}))["koe"]["ehdotus"] == "no" and hass.on("switch.mh1")
    # 2) käyttäjä vahvistaa NO:n: NC-muotoinen turva ei enää kelpaa, ja käyttöönotto estyy, kunnes turva asetetaan uudelleen oikeaan suuntaan
    aja(o.aseta({"huone": "MH 1", "toimilaji": "no"}))
    assert aja(o.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True})) == {"ok": False, "syy": "esteita", "esteet": ["vikaturva_puuttuu"]}
    assert rivi(o, "MH 1")["vikaturva"]["ohje"] == "no_asetukset"
    assert aja(o.turva({"huone": "MH 1", "toiminto": "aseta"}))["ok"] and rpc.kirjoitukset[-1] == {"initial_state": "off", "auto_off": True, "auto_off_delay": 2400, "auto_on": False}
    assert o.d["huoneet"]["MH 1"]["turva_ennen"]["initial_state"] == "restore_last"               # talteen jäävät releen ALKUPERÄISET arvot, eivät Klevran ensimmäiset
    r = aja(o.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True}))
    assert r["ok"] and hass.kutsut[-1] == ("turn_off", "switch.mh1") and not hass.on("switch.mh1")  # NO: piiri auki = rele pois; käyttöönotto avaa
    # 3) yhdistäminen puretaan: piiri auki ja releen entiset arvot takaisin, ei muuta
    hass.lampo("sensor.mh1", 23.0)
    kierros(hass, o, 19)
    assert not hass.on("switch.mh1")                                                                # käyttöönoton avauksen jälkeen 20 min auki
    kierros(hass, o, 2)
    assert hass.on("switch.mh1")                                                                    # rajoitus käynnissä (NO: rele päällä = kiinni)
    assert aja(o.turva({"huone": "MH 1", "toiminto": "palauta"})) == {"ok": False, "syy": "huone_kaytossa"}
    assert aja(o.aseta({"huone": "MH 1", "poista": True}))["ok"] and not hass.on("switch.mh1")
    assert {k: rpc.laite[k] for k in T.TURVA_KENTAT} == {k: TEHDAS[k] for k in T.TURVA_KENTAT} and rpc.laite["name"] == "Lattia" and o.d["palautukset"] == {}
    n = len(rpc.kirjoitukset)
    kierros(hass, o, 180)
    assert len(rpc.kirjoitukset) == n


def test_turva_ei_vahvistu_tai_rele_ei_tue_kirjoitusta_ei_ohjausta():
    for tapa, syy in (("ei_tartu", "turva_ei_vahvistunut"), ("hylkaa", "turva_ei_vahvistunut"), ("mykka", "rele_ei_vastaa")):
        hass, o = koti(huoneita=1, asetus=TEHDAS, kayttoon=False)
        hass.rpc("switch.mh1").tapa = tapa
        assert aja(o.turva({"huone": "MH 1", "toiminto": "aseta"})) == {"ok": False, "syy": syy}, tapa
        hass.rpc("switch.mh1").tapa = "ok"
        assert aja(o.aseta({"huone": "MH 1", "kaytossa": True, "hyvaksyn": True}))["esteet"] == ["vikaturva_puuttuu"]       # käsiohje jää varatieksi
        assert rivi(o, "MH 1")["vikaturva"]["ohje"] == "nc_asetukset" and rivi(o, "MH 1")["vikaturva"]["asetti"] is None
    # muu kuin paikallinen Shelly Gen2+, tai asetuksista puuttuu kenttä: ei kirjoiteta lainkaan
    hass, o = koti(huoneita=1, asetus=TEHDAS, kayttoon=False)
    hass.laitteet["switch.mh1"].runtime_data.rpc.device = None
    assert aja(o.turva({"huone": "MH 1", "toiminto": "aseta"})) == {"ok": False, "syy": "ei_tuettu"} and rivi(o, "MH 1")["vikaturva"]["voi_asettaa"] is False
    hass, o = koti(huoneita=1, asetus={k: v for k, v in TEHDAS.items() if k != "auto_off_delay"}, kayttoon=False)
    assert aja(o.turva({"huone": "MH 1", "toiminto": "aseta"})) == {"ok": False, "syy": "ei_tuettu"} and hass.rpc("switch.mh1").kirjoitukset == []
    # toisen ohjauksen rele tai suojattu laite: ei kirjoiteta
    hass, o = koti(huoneita=1, asetus=TEHDAS, kayttoon=False)
    aja(o.tila({"varatut": ["switch.mh1"]}))
    assert aja(o.turva({"huone": "MH 1", "toiminto": "aseta"})) == {"ok": False, "syy": "toinen_ohjaaja"} and hass.rpc("switch.mh1").kirjoitukset == []
    assert aja(o.turva({"huone": "Muu", "toiminto": "aseta"})) == {"ok": False, "syy": "huone_puuttuu"}                   # vain yhdistettyyn releeseen
    assert aja(o.turva({"huone": "MH 1", "toiminto": "palauta"})) == {"ok": False, "syy": "toinen_ohjaaja"}
    # sabotaasit: ilman takaisinlukua ja ilman varmuuskopiota
    _, RH = rikottu("huonetermostaatti_ha", "        if not T.turva_sama(luettu, kentat):\n            return False", "")
    hass, o = koti(huoneita=1, asetus=TEHDAS, kayttoon=False, moduuli=RH)
    hass.rpc("switch.mh1").tapa = "ei_tartu"
    assert aja(o.turva({"huone": "MH 1", "toiminto": "aseta"}))["ok"] is True
    _, RH = rikottu("huonetermostaatti_ha", '                    k["turva_ennen"] = ennen\n', "")
    hass, o = koti(huoneita=1, asetus=TEHDAS, kayttoon=False, moduuli=RH)
    aja(o.turva({"huone": "MH 1", "toiminto": "aseta"}))
    assert "turva_ennen" not in o.d["huoneet"]["MH 1"]


def test_turvan_palautus_napista_releen_vaihdossa_ja_kun_rele_ei_vastaa():
    hass, o = koti(huoneita=1, asetus=TEHDAS, kayttoon=False)
    rpc = hass.rpc("switch.mh1")
    aja(o.turva({"huone": "MH 1", "toiminto": "aseta"}))
    r = aja(o.turva({"huone": "MH 1", "toiminto": "palauta"}))
    assert r["ok"] and {k: rpc.laite[k] for k in T.TURVA_KENTAT} == {k: TEHDAS[k] for k in T.TURVA_KENTAT} and r["huone"]["vikaturva"]["asetti"] is None
    assert aja(o.turva({"huone": "MH 1", "toiminto": "palauta"})) == {"ok": False, "syy": "ei_palautettavaa"}
    # rele vaihdetaan toiseen: vanhan releen entiset arvot takaisin
    aja(o.turva({"huone": "MH 1", "toiminto": "aseta"}))
    hass.rele("switch.uusi", TEHDAS)
    assert aja(o.aseta({"huone": "MH 1", "rele": "switch.uusi"}))["ok"] and rpc.laite["initial_state"] == "restore_last" and "turva_ennen" not in o.d["huoneet"]["MH 1"]
    assert hass.rpc("switch.uusi").kirjoitukset == []
    # rele ei vastaa purun hetkellä: palautus jää odottamaan ja tehdään, kun rele vastaa; 24 h jälkeen kerrotaan
    aja(o.turva({"huone": "MH 1", "toiminto": "aseta"}))
    uusi = hass.rpc("switch.uusi")
    uusi.tapa = "mykka"
    assert aja(o.aseta({"huone": "MH 1", "poista": True}))["ok"] and "switch.uusi" in o.d["palautukset"] and uusi.laite["auto_on"] is True
    kierros(hass, o, 30)
    uusi.tapa = "ok"
    kierros(hass, o, 11)
    assert uusi.laite["auto_on"] is False and uusi.laite["initial_state"] == "restore_last" and o.d["palautukset"] == {}
    hass, o = koti(huoneita=1, asetus=TEHDAS, kayttoon=False)
    aja(o.turva({"huone": "MH 1", "toiminto": "aseta"}))
    hass.rpc("switch.mh1").tapa = "mykka"
    aja(o.aseta({"huone": "MH 1", "poista": True}))
    kierros(hass, o, 24 * 60 + 15)
    assert o.d["palautukset"] == {} and len(hass.ilmoitukset) == 1 and "entisiä asetuksia ei saatu palautettua" in hass.ilmoitukset[0]


def test_nakyma_kertoo_kytkemattoman_huoneen_ja_rajat():
    hass, o = koti(huoneita=1)
    hass.huone("Työhuone", kaytto="tyohuone")
    hass.huone("Olohuone", kaytto="olohuone", lattia="laatta")
    hass.lampo("sensor.th", 22.3)
    n = aja(o.tila({"huoneet": [{"huone": "MH 1", "anturi": "sensor.mh1"}, {"huone": "Työhuone", "anturi": "sensor.th"}, {"huone": "Olohuone", "anturi": None}], "varatut": []}))
    assert [(r["huone"], r["tila"], r["kytketty"]) for r in n["huoneet"]] == [("MH 1", "auki", True), ("Työhuone", "ei_kytketty", False), ("Olohuone", "aina_auki", False)]
    assert n["huoneet"][1]["lampo_c"] == 22.3 and n["huoneet"][1]["esteet"] == [] and n["huoneet"][2]["esteet"] == ["lattia_ei_sallittu"]
    assert n["rajat"] == {"sulku_max_min": 40, "auki_min_min": 20, "kynnys_c": 1.0, "paluu_c": 0.5, "anturi_vanhenee_min": 30, "ulko_min_c": -15.0, "piireja_min": 4, "koe_min": 10}
    assert n["talo"]["pumppu"] == "ei_pumppua" and n["huoneet"][0]["kynnys_c"] == 22.0 and n["kaytot"][:3] == ["makuuhuone", "tyohuone", "muu"]
    hass.huone("MH 1", tavoite_c=22.5)                                                             # huoneen tavoite on yksi: vaiheen 1 asetus ohjaa kynnystä
    assert rivi(o, "MH 1")["kynnys_c"] == 23.5
    hass.lampo("sensor.mh1", 23.2)
    kierros(hass, o, 5)
    assert hass.kutsut == []
