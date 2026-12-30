"""🔘 Kytkinten painallukset (1.168.0): tulkinta, oppiminen ja automaation laukaisimet ilman Home Assistantia. Keksityt laitteet."""
import random
import types

from test_silta import _lataa

KK = _lataa("kytkinkuuntelu")
T0, VRK = 1_800_000_000.0, 86400


def loki(alku=T0):
    x = KK.Loki()
    x.alkoi = alku
    return x


def rivi(tulos, laite, kanava, tapa):
    return next((r for r in tulos if (r["laite"], r["kanava"], r["tapa"]) == (laite, kanava, tapa)), None)


def vaste(tulos, laite, kanava, tapa, eid):
    r = rivi(tulos, laite, kanava, tapa)
    return next((v for v in r["vasteet"] if v["entiteetti"] == eid), None) if r else None


def test_eleet_erikseen_eika_toista_arvata():
    z = lambda c, kl=6: KK.zha_painallus({"command": c, "cluster_id": kl, "endpoint_id": 2})
    assert z("on") == {"kanava": 2, "tapa": "paalle"} and z("off")["tapa"] == "pois" and z("toggle")["tapa"] == "vaihto"
    assert z("move_with_on_off", 8)["tapa"] == "himmennys" and z("stop_with_on_off", 8)["tapa"] == "vapautus" and z("step", 8)["tapa"] == "himmennys"
    assert [z(f"remote_button_{x}_press")["tapa"] for x in ("short", "double", "triple", "long")] == ["lyhyt", "tupla", "tripla", "pitka"]
    assert z("remote_button_long_release")["tapa"] == "vapautus" and z("remote_button_short_release") is None
    assert all(z(x) is None for x in ("attribute_updated", "checkin", "status_change_notification", "jokin_uusi", "", None))
    assert KK.zha_painallus({"command": "on", "cluster_id": 768}) is None and KK.zha_painallus(None) is None


def test_z2m_zwave_ja_tapahtumat():
    assert KK.z2m_painallus("on_l2") == {"kanava": 2, "tapa": "paalle"} and KK.z2m_painallus("3_double") == {"kanava": 3, "tapa": "tupla"}
    assert KK.z2m_painallus("brightness_move_up") == {"kanava": None, "tapa": "himmennys"} and KK.z2m_painallus("") is None and KK.z2m_painallus("hold_release")["tapa"] == "vapautus"
    assert KK.zwave_painallus({"command_class": 91, "property_key": "002", "value": "KeyPressed3x"}) == {"kanava": 2, "tapa": "tripla"}
    assert KK.zwave_painallus({"command_class": 37, "value": "KeyPressed"}) is None
    shelly = ["btn_down", "btn_up", "single_push", "double_push", "triple_push", "long_push"]
    assert [KK.tapahtuma_painallus(x, shelly) for x in shelly] == [None, None, "lyhyt", "tupla", "tripla", "pitka"]
    assert KK.tapahtuma_painallus("initial_press", ["initial_press"]) == "lyhyt" and KK.tapahtuma_painallus("initial_press", ["initial_press", "multi_press_1"]) is None


def test_ha_2026_12_painiketyypit():
    """ButtonEventType (zha 2.5.2): lyhyt lasketaan kerran, irrotuksesta tai alusta."""
    hue = ["press_start", "press_end", "long_press_start", "long_press_end"]
    assert [KK.tapahtuma_painallus(x, hue) for x in hue] == [None, "lyhyt", "pitka", "vapautus"]
    assert KK.tapahtuma_painallus("press_start", ["press_start", "long_press_start"]) == "lyhyt" and KK.tapahtuma_painallus("press_start", ["single_press", "press_start"]) is None
    assert [KK.tapahtuma_painallus(x, ["single_press", "multi_press"]) for x in ("single_press", "multi_press")] == ["lyhyt", "tupla"]


def test_sama_ele_kerran_ja_seitsemän_vuorokautta():
    x = loki()
    assert x.painallus(T0, "a", 1, "paalle") and not x.painallus(T0 + .1, "a", 1, "paalle") and x.painallus(T0 + 1, "a", 1, "paalle")
    assert x.painallus(T0 + 2, "a", 1, "himmennys") and not any(x.painallus(T0 + 2 + i / 2, "a", 1, "himmennys") for i in range(1, 9))
    x.vaihto(T0, "light.a", True, "suora")
    x.painallus(T0 + 8 * VRK, "b", 1, "pois")
    assert [p[1] for p in x.painallukset] == ["b"] and x.vaihdot == [] and x.alkoi == T0 + VRK
    for i in range(KK.PAINALLUKSIA + 50):
        x.painallus(T0 + 8 * VRK + i, "c", 1, "pois")
    assert len(x.painallukset) == KK.PAINALLUKSIA and x.alkoi >= T0 + 8 * VRK
    for i in range(KK.VAIHTOJA_LAITE * 2):
        x.vaihto(T0 + 8 * VRK + i, "light.vilkkuva", i % 2 == 0, "suora")
    assert sum(v[1] == "light.vilkkuva" for v in x.vaihdot) <= KK.VAIHTOJA_LAITE


def test_kaksi_samanlaista_kytkinta_ja_taustan_valot():
    """Kaksi samanmallista kytkintä eri valoissa; käytävän liikevalo vaihtuu usein. Viikko käyttöä."""
    r, x, t = random.Random(3), loki(), T0 + 100
    tila = {"light.a": False, "light.b": False}
    for i in range(60):
        t += r.uniform(3000, 9000)
        k = r.choice("ab")
        v = f"light.{k}"
        ele = "pois" if tila[v] else "paalle"
        x.painallus(t, f"kytkin_{k}", 1, ele)
        tila[v] = not tila[v]
        x.vaihto(t + r.uniform(.2, 1.4), v, tila[v], "suora")
        if i % 9 == 0:
            x.painallus(t + 40, f"kytkin_{k}", 1, ele)      # jo oikeassa tilassa: ei ole huti
    for i in range(300):
        x.vaihto(T0 + 100 + i * (t - T0) / 300, "light.kaytava", i % 2 == 0, "suora")
    o = KK.opi(x, t + 60)
    for k, muu in ("ab", "ba"):
        for ele in ("paalle", "pois"):
            v = vaste(o, f"kytkin_{k}", 1, ele, f"light.{k}")
            assert v["opittu"] and v["osumia"] == v["mahdollisia"] and v["huteja"] == 0 and 200 <= v["viive_ms"] <= 1400
            m, c = vaste(o, f"kytkin_{k}", 1, ele, f"light.{muu}"), vaste(o, f"kytkin_{k}", 1, ele, "light.kaytava")
            assert not (m and m["opittu"]) and not (c and c["opittu"])


def test_kaksi_osumaa_ei_riita_eika_usein_vaihtuva():
    x = loki()
    for i in range(2):
        x.painallus(T0 + 1000 * i, "a", None, "lyhyt")
        x.vaihto(T0 + 1000 * i + 1, "light.a", i == 0, "suora")
    assert not vaste(KK.opi(x, T0 + 5000), "a", None, "lyhyt", "light.a")["opittu"]
    x.painallus(T0 + 3000, "a", None, "lyhyt")
    x.vaihto(T0 + 3001, "light.a", True, "suora")
    assert vaste(KK.opi(x, T0 + 5000), "a", None, "lyhyt", "light.a")["opittu"]
    # Vilkkuva valo osuu aina painallukselle, mutta vaihtuu yhtä usein muulloin.
    for i in range(300):
        x.vaihto(T0 + 9 + i * 12, "light.vilkku", i % 2 == 0, "suora")
    v = vaste(KK.opi(x, T0 + 5000), "a", None, "lyhyt", "light.vilkku")
    assert v is None or not v["opittu"]


def test_sovellus_ja_automaatio_eivat_opeta():
    x = loki()
    for i in range(5):
        t = T0 + 1000 * i
        x.painallus(t, "a", 1, "vaihto")
        x.vaihto(t + 1, "light.sovellus", i % 2 == 0, "muu")
        x.vaihto(t + 1, "light.auto", i % 2 == 0, "automaatio", "automation.x", ("a", 1, "vaihto"))
    o = KK.opi(x, T0 + 9000)
    assert vaste(o, "a", 1, "vaihto", "light.sovellus") is None
    v = vaste(o, "a", 1, "vaihto", "light.auto")
    assert v["reitti"] == "automaatio" and v["automaatio"] == "automation.x" and v["osumia"] == 5 and not v["opittu"]


def test_lahekkaiset_painallukset_eivat_opeta_vaaraa():
    x = loki()
    for i in range(6):
        t = T0 + 1000 * i
        x.painallus(t, "a", 1, "vaihto")
        x.painallus(t + .8, "b", 1, "vaihto")
        x.vaihto(t + 1.2, "light.a", i % 2 == 0, "suora")
    assert not any(v["opittu"] for r in KK.opi(x, T0 + 9000) for v in r["vasteet"])


def test_vastaamaton_kohde_ja_hudit():
    x = loki()
    for i in range(4):
        x.painallus(T0 + 1000 * i, "a", 1, "vaihto")
    o = KK.opi(x, T0 + 9000, {("a", 1): {"light.a"}})
    v = vaste(o, "a", 1, "vaihto", "light.a")
    assert (v["osumia"], v["mahdollisia"], v["huteja"], v["hudit_alkaen"], v["viive_ms"]) == (0, 4, 4, T0, None)


def test_epaselva_painallus_ei_ole_todiste_viasta():
    """🔴 Niko 28.12.2026: valo syttyi joka kerta, mutta nopeasti vuorotellen painettu painike sai tekstin «kohde ei vaihdu»."""
    def aja(vali):
        x = loki()
        for i in range(4):
            t = T0 + 100 + i * 100
            x.painallus(t, "k1", 1, "paalle"); x.vaihto(t + .8, "light.a", True, "suora")
            x.painallus(t + vali, "k1", 2, "paalle"); x.vaihto(t + vali + .8, "light.b", True, "suora")
            x.vaihto(t + 50, "light.a", False, "muu"); x.vaihto(t + 50, "light.b", False, "muu")
        return vaste(KK.opi(x, T0 + 1000, {("k1", 1): {"light.a"}}), "k1", 1, "paalle", "light.a")
    v = aja(1.5)
    assert v["mahdollisia"] == 0 and v["osumia"] == 0 and v["huteja"] == 0
    v = aja(4)
    assert v["mahdollisia"] == v["osumia"] == 4


def test_kontekstiketju():
    kutsut, pain, au = {"auto": "paino", "skripti": "auto", "sovellus": None}, {"paino": ("a", 1, "paalle")}, {"auto": "automation.x"}
    R = lambda *a: KK.reitti(*a, kutsut, pain, au)
    assert R("auto", "paino", None) == ("automaatio", "automation.x", ("a", 1, "paalle")) and R("skripti", "auto", None)[0] == "automaatio"
    assert R("sovellus", None, None)[0] == "muu" and R("x", None, "kayttaja")[0] == "muu" and R("x", "toinen", None)[0] == "muu"
    assert R("raportti", None, None) == ("suora", None, None)


def test_automaation_laukaisimet_ja_kohteet():
    trig = {"d1": {("remote_button_short_press", "turn_on"): {"command": "on", "endpoint_id": 3}}}
    a = {"triggers": [{"trigger": "device", "domain": "zha", "device_id": "d1", "type": "remote_button_short_press", "subtype": "turn_on"},
                      {"platform": "event", "event_type": "zha_event", "event_data": {"device_ieee": "AA:BB", "command": "off", "endpoint_id": 1}},
                      {"trigger": "mqtt", "topic": "zigbee2mqtt/Eteinen/action", "payload": "2_single"},
                      {"trigger": "state", "entity_id": "event.x"}, {"trigger": "device", "domain": "zha", "device_id": "d9", "enabled": False}],
         "conditions": [], "actions": [{"action": "light.turn_on", "target": {"entity_id": ["light.a", "light.b"], "area_id": "aula"}},
                                       {"if": [{"condition": "state", "entity_id": "sun.sun"}], "then": [{"device_id": "v1", "domain": "light", "type": "toggle"}]}]}
    assert KK.laukaisimet(a, trig, {"aa:bb": "d2"}, {"Eteinen": "d3"}) == [
        {"laite": "d1", "kanava": 3, "tapa": "paalle"}, {"laite": "d2", "kanava": 1, "tapa": "pois"}, {"laite": "d3", "kanava": 2, "tapa": "lyhyt"}]
    k = KK.kohteet(a)
    assert k == {"entiteetit": ["light.a", "light.b"], "laitteet": ["v1"], "alueet": ["aula"], "ehdollinen": True}
    assert KK.laukaisimet({}) == [] and KK.kohteet(None)["entiteetit"] == []


def test_yhteystaulukko():
    r = lambda kl, ep, **d: types.SimpleNamespace(ClusterId=kl, SrcEndpoint=ep, DstAddress=types.SimpleNamespace(**d))
    t = KK.taulukko([r(6, 1, addrmode=3, ieee="AA", endpoint=1), r(8, 1, addrmode=3, ieee="AA", endpoint=1), r(6, 2, addrmode=1, nwk=5), r(6, 1, addrmode=3, ieee="KO", endpoint=1), r(1, 1, addrmode=3, ieee="AA", endpoint=1), object()], "ko")
    assert t == [{"kanava": 1, "kohde": "aa", "kohde_ep": 1}, {"kanava": 2, "ryhma": 5}, {"kanava": 1, "koti": True}]


def test_vienti_ja_rikkinainen_lataus():
    x = loki()
    x.painallus(T0, "a", 1, "paalle")
    x.vaihto(T0 + 1, "light.a", True, "suora")
    y = KK.Loki()
    y.lataa(x.vie(), T0 + 5)
    assert y.vie() == x.vie()
    y.lataa({"painallukset": ["x", [None, 1, 2, 3]], "vaihdot": 5 and [], "alkoi": "x"}, T0)
    assert y.painallukset == [] and y.alkoi is None
    y.lataa(None, T0)


def test_tallentimen_rivit_vain_ajalta_ennen_omaa_seurantaa():
    x = loki(T0 + 100)
    x.painallus(T0 + 200, "a", 1, "paalle")
    x.yhdista([[T0 + 50, "a", 1, "pois"], [T0 + 200.1, "a", 1, "paalle"]], [[T0 + 51, "light.a", False, "suora", None, None, None, None], [T0 + 201, "light.a", True, "suora", None, None, None, None]], T0 + 50, T0 + 300)
    assert [p[0] for p in x.painallukset] == [T0 + 50, T0 + 200] and len(x.vaihdot) == 1 and x.alkoi == T0 + 50


def _pv(l, nyt, opitut=None, n=1):
    return KK.paivat(l, [(f"pv{i}", T0 + i * VRK, T0 + (i + 1) * VRK) for i in range(n)], opitut or {("a", 1, "paalle"): {"light.a"}, ("a", 1, "lyhyt"): {"light.a"}}, nyt)


def test_tallentimen_raja_on_tarkka_eika_pyoristetty():
    """Pyöristys ylöspäin ei pudota rajan alla olevaa painallusta, eikä pyöristys alaspäin laske oman seurannan painallusta kahdesti."""
    x = KK.Loki()
    x.alkoi = T0 + 100.0065
    x.yhdista([[T0 + 100.006, "a", 1, "paalle"], [T0 + 100.0075, "b", 1, "paalle"]], [[T0 + 100.006, "light.a", True, "suora", None, None, None, None], [T0 + 100.0075, "light.b", True, "suora", None, None, None, None]], T0 + 50, T0 + 300)
    assert [(r[0], r[1]) for r in x.painallukset] == [(round(T0 + 100.01, 2), "a")] and [r[1] for r in x.vaihdot] == ["light.a"]
    y = KK.Loki()
    y.alkoi = T0 + 100.003
    y.yhdista([[T0 + 100.004, "a", 1, "paalle"]], [], T0 + 50, T0 + 300)        # oma seuranta kuuli tämän jo
    assert y.painallukset == []
    z = KK.Loki(tarkka=True)
    z.painallus(T0 + .0061234, "a", 1, "paalle")
    assert z.painallukset[0][0] == T0 + .0061234


def test_paivasummat():
    x, t = loki(), T0 + 1000
    x.vaihto(T0 + 1, "light.a", False, "muu")
    for i, viive in enumerate((0.2, 0.7, 1.5, 4)):          # neljä onnistunutta, eri viiveet
        x.painallus(t + i * 100, "a", 1, "paalle")
        x.vaihto(t + i * 100 + viive, "light.a", True, "suora")
        x.vaihto(t + i * 100 + 50, "light.a", False, "muu")
    x.painallus(t + 1000, "a", 1, "paalle")                  # ei vastannut
    x.painallus(t + 2000, "a", 1, "paalle")                  # vasta toinen painallus vaihtoi
    x.painallus(t + 2004, "a", 1, "paalle")
    x.vaihto(t + 2005, "light.a", True, "suora")
    x.painallus(t + 3000, "a", 1, "paalle")                  # jo päällä: ei arvioida
    for i in range(3):
        x.vaihto(t + 4000 + i, "light.a", i % 2 == 1, "suora")
    x.painallus(t + 4000, "a", 1, "paalle")                  # vilkkui; oli päällä
    x.katko(t + 5000, "light.a", True)
    x.painallus(t + 5001, "a", 1, "paalle")
    x.katko(t + 5100, "light.a", False)
    x.painallus(t + 6000, "a", 1, "himmennys")
    r = _pv(x, T0 + 2 * VRK)
    k = next(y for y in r if y["kohde"] == "light.a")
    assert {y["tapa"]: y["painalluksia"] for y in r if y["kohde"] is None} == {"paalle": 10, "himmennys": 1}
    assert (k["arvioituja"], k["onnistui"], k["uudelleen"], k["ei_vastannut"], k["vilkkui"], k["katkolla"]) == (6, 4, 1, 1, 1, 1) and k["viive"] == [1, 1, 1, 2]
    assert [y["kohde"] for y in _pv(x, T0 + 2 * VRK, {("a", 1, "himmennys"): {"light.a"}}) if y["tapa"] == "himmennys"] == [None]
    assert not any(isinstance(v, float) or isinstance(v, int) and v > 1e6 for y in r for v in y.values())


def test_paivasummat_vain_kokonaisilta_paivilta_eika_sotketuista():
    x = loki(T0 + 10)
    x.vaihto(T0 + 20, "light.a", False, "muu")
    for i in range(3):
        x.painallus(T0 + i * VRK + 5000, "a", 1, "lyhyt")
        x.painallus(T0 + i * VRK + 5003, "b", 1, "lyhyt")
    r = _pv(x, T0 + 2 * VRK + 5, n=3)          # päivä 0 alkoi kesken, päivä 1 päättyi juuri, päivä 2 kesken
    assert r == []
    r = _pv(x, T0 + 2 * VRK + 60, n=3)
    assert {y["paiva"] for y in r} == {"pv1"} and next(y for y in r if y["kohde"])["arvioituja"] == 0
    y = KK.Loki()
    y.lataa({**x.vie(), "katkot": [[T0, "light.a", None], ["x"]]}, T0 + 3 * VRK)
    assert y.katkot == [[T0, "light.a", T0 + 3 * VRK]]          # uudelleenkäynnistys: paluuta ei nähty, joten katko ei jää auki


def test_liiketunnistimen_valo_ei_opi_kytkimesta():
    """Kytkimen luo kävellään, jolloin liiketunnistimen valo syttyy joka kerta. Se syttyy myös muulloin."""
    def koe(muulloin):
        x = loki()
        for i in range(10):
            t = T0 + 5000 + i * 40000
            x.painallus(t, "a", 1, "paalle")
            x.vaihto(t + .3, "light.oma", True, "suora")
            x.vaihto(t + 1, "light.liike", True, "suora")
            x.vaihto(t + 120, "light.oma", False, "muu")
            x.vaihto(t + 120, "light.liike", False, "muu")
            for j in range(muulloin):
                x.vaihto(t + 3000 * (j + 1), "light.liike", True, "suora")
                x.vaihto(t + 3000 * (j + 1) + 60, "light.liike", False, "muu")
        o = KK.opi(x, T0 + 6 * VRK)
        return vaste(o, "a", 1, "paalle", "light.oma")["opittu"], vaste(o, "a", 1, "paalle", "light.liike")["opittu"]
    assert koe(3) == (True, False) and koe(0) == (True, True)


def test_muu_painettu_vain_samassa_ikkunassa():
    x = loki()
    x.painallus(T0, "a", 1, "paalle")
    x.painallus(T0 + 20, "b", 1, "himmennys")
    x.painallus(T0 + 21, "a", 1, "pois")
    assert x.muu_painettu("b", 1, T0 - 5, T0 + 5) and not x.muu_painettu("a", 1, T0 - 5, T0 + 30) and not x.muu_painettu("b", 1, T0 + 5, T0 + 20) and x.muu_painettu("a", 2, T0 + 5, T0 + 30)
    assert not x.muu_painettu("b", 1, T0 + .5, T0 + 5)          # juuri ennen ikkunaa


def test_kaksi_painiketta_samaan_valoon_ja_sovellus_eivat_esta_oppimista():
    x = loki()
    for i in range(12):
        t = T0 + 5000 + i * 20000
        x.painallus(t, "ab"[i % 2], 1, "vaihto")
        x.vaihto(t + .3, "light.oma", i % 2 == 0, "suora")
        for j in range(3):                                        # sovelluksesta: selitetty, ei liiketunnistin
            x.vaihto(t + 3000 * (j + 1), "light.oma", j % 2 == 0, "muu")
    o = KK.opi(x, T0 + 6 * VRK)
    assert vaste(o, "a", 1, "vaihto", "light.oma")["opittu"] and vaste(o, "b", 1, "vaihto", "light.oma")["opittu"]


def test_vastakkainen_suunta_ei_ole_osuma():
    """«Päälle» ei sammuta valoa: samaan aikaan sammunut valo ei ole sen kohde."""
    x = loki()
    for i in range(5):
        x.painallus(T0 + 1000 * i, "a", 1, "paalle")
        x.vaihto(T0 + 1000 * i + 1, "light.a", False, "suora")
        x.vaihto(T0 + 1000 * i + 500, "light.a", True, "muu")
    v = vaste(KK.opi(x, T0 + 9000, {("a", 1): {"light.a"}}), "a", 1, "paalle", "light.a")
    assert v["osumia"] == 0 and not v["opittu"]


# ── 🎛️ IKEAn viisipainikkeinen ──

def test_viisinappisen_painikkeet_erottuvat():
    V = _lataa("viisinappi")
    e = lambda komento, kl, **p: {"endpoint_id": 1, "cluster_id": kl, "command": komento, "args": list(p.values()), "params": p}
    nahty = [KK.zha_painallus(e(*x[:2], **x[2]), True) for x in (("press", 5, {"param1": 257, "param2": 13, "param3": 0}), ("press", 5, {"param1": 256, "param2": 13, "param3": 0}), ("toggle", 6, {}),
             ("step_with_on_off", 8, {"step_mode": 0, "step_size": 43, "transition_time": 5}), ("step", 8, {"step_mode": 1, "step_size": 43}), ("release", 5, {"param1": 0}), ("stop", 8, {}))]
    assert nahty == [{"kanava": V.NUMERO[p], "tapa": t} for p, t in (("vasen", "lyhyt"), ("oikea", "lyhyt"), ("keski", "lyhyt"), ("ylos", "lyhyt"), ("alas", "lyhyt"), ("keski", "pitka"), ("alas", "vapautus"))]
    assert min(V.NIMI) > 240                    # ei osu oikeaan Zigbee-kanavaan
    for x in (e("press", 5, param1=99), e("press", 5), e("release", 5, param1=812), e("move_to_level_with_on_off", 8, level=1), e("toggle", 5), None, {}):
        assert KK.zha_painallus(x, True) is None
    assert KK.zha_painallus(e("press", 5, param1=257)) == {"kanava": 1, "tapa": "lyhyt"}       # muiden laitteiden tulkinta ennallaan


def test_viisinappinen_automaatiossa():
    V = _lataa("viisinappi")
    a = {"triggers": [{"trigger": "device", "domain": "zha", "device_id": "k", "type": "remote_button_short_press", "subtype": "left"},
                      {"trigger": "event", "event_type": "zha_event", "event_data": V.tapahtuma("a:b", "oikea", "pitka")},
                      {"trigger": "event", "event_type": "zha_event", "event_data": {"device_ieee": "a:b", "command": "press"}}]}
    assert KK.laukaisimet(a, {"k": {("remote_button_short_press", "left"): {"command": "press", "endpoint_id": 1}}}, {"a:b": "k"}, viidet={"k"}) == [
        {"laite": "k", "kanava": V.NUMERO["vasen"], "tapa": "lyhyt"}, {"laite": "k", "kanava": V.NUMERO["oikea"], "tapa": "pitka"}, {"laite": "k", "kanava": None, "tapa": None}]
