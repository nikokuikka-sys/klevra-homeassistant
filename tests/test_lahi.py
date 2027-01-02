"""1.50.0: lähiverkko-ohjaus — sallitut palvelut ja avaimen tarkistus (lukko väärille avaimille)."""
import importlib.util
import json
import pathlib

import pytest

_p = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "lahi.py"
_s = importlib.util.spec_from_file_location("lahi", _p)
lahi = importlib.util.module_from_spec(_s)
_s.loader.exec_module(lahi)


def test_sallitut_palvelut():
    assert lahi.palvelu("light.olohuone", "onoff", True) == ("light", "turn_on", {"entity_id": "light.olohuone"})
    assert lahi.palvelu("switch.joulukuusi", "onoff", "pois")[1] == "turn_off"
    assert lahi.palvelu("light.x", "onoff", "vaihda")[1] == "toggle"
    assert lahi.palvelu("light.x", "kirkkaus", 40)[2]["brightness_pct"] == 40
    assert lahi.palvelu("light.x", "varilampo", 2700)[2]["color_temp_kelvin"] == 2700
    assert lahi.palvelu("remote.elisa", "kaukokomento", "volume_up") == ("remote", "send_command", {"entity_id": "remote.elisa", "command": "VOLUME_UP"})


@pytest.mark.parametrize("eid,kyky,arvo", [
    ("lock.etuovi", "onoff", True),                 # lukko ei koskaan lähiverkosta
    ("alarm_control_panel.koti", "onoff", True),
    ("climate.olohuone", "tavoite", 21),            # lämmitys palvelimen turvarajojen kautta
    ("switch.x", "kirkkaus", 50),                   # kytkimellä ei kirkkautta
    ("light.x", "kirkkaus", 0), ("light.x", "kirkkaus", "x"),
    ("remote.x", "kaukokomento", "rm -rf"), ("remote.x", "kaukokomento", ""),
    ("eikelpaa", "onoff", True),
])
def test_kielletyt(eid, kyky, arvo):
    with pytest.raises(lahi.LahiVirhe):
        lahi.palvelu(eid, kyky, arvo)


def _avain(a="oikea"):
    o = lahi.LahiAvain.__new__(lahi.LahiAvain)
    o.avain, o._lahteet = a, {}
    return o


def test_avain_ja_lukko():
    o = _avain()
    assert o.tarkista("oikea", 100.0) is True
    assert o.tarkista("vaara", 100.0) is False and o.tarkista(None, 100.0) is False
    for _ in range(lahi.VIRHEITA_KATTO):
        o.tarkista("vaara", 200.0)
    assert o.tarkista("oikea", 201.0) is False        # lukossa minuutin
    assert o.tarkista("oikea", 200.0 + lahi.LUKKO_S + 1) is True
    assert _avain(None).tarkista("", 1.0) is False


def test_lukko_on_lahettajakohtainen():
    o = _avain()
    for _ in range(lahi.VIRHEITA_KATTO):
        assert o.tarkista("vaara", 10.0, lahde="192.168.1.50") is False
    assert o.tarkista("oikea", 11.0, lahde="192.168.1.50") is False     # virheiden lähettäjä on lukossa
    assert o.tarkista("oikea", 11.0, lahde="192.168.1.20") is True      # muut ohjaavat kuten ennen
    assert o.tarkista("oikea", 11.0) is True                            # myös lähettäjä ilman osoitetta
    assert o.tarkista("oikea", 10.0 + lahi.LUKKO_S + 1, lahde="192.168.1.50") is True
    # Onnistunut tarkistus nollaa vain oman laskurinsa.
    for _ in range(lahi.VIRHEITA_KATTO - 1):
        o.tarkista("vaara", 100.0, lahde="a")
        o.tarkista("vaara", 100.0, lahde="b")
    assert o.tarkista("oikea", 100.0, lahde="a") is True
    assert o.tarkista("vaara", 100.0, lahde="a") is False and o.tarkista("oikea", 100.0, lahde="a") is True   # a alkoi alusta
    assert o.tarkista("vaara", 100.0, lahde="b") is False and o.tarkista("oikea", 100.0, lahde="b") is False  # b:n kymmenes virhe lukitsi


def test_lahettajien_muisti_on_rajattu():
    o = _avain()
    for _ in range(lahi.VIRHEITA_KATTO):
        o.tarkista("vaara", 1.0, lahde="lukittu")
    for i in range(lahi.LAHTEITA_MAX * 3):
        o.tarkista("vaara", 2.0 + i / 1000, lahde=f"l{i}")
    assert len(o._lahteet) <= lahi.LAHTEITA_MAX
    assert o.tarkista("oikea", 5.0, lahde="lukittu") is False           # lukko ei purkaudu siitä, että muisti täyttyy
    assert o.tarkista("oikea", 5.0, lahde="uusi") is True
    assert len("x" * 500) > 64 and o.tarkista("vaara", 6.0, lahde="x" * 500) is False and max(len(k) for k in o._lahteet) <= 64


@pytest.mark.parametrize("vertainen,otsakkeet,odotus", [
    ("172.30.33.4", {"CF-Ray": "x"}, True),
    ("172.30.33.4", {"cf-connecting-ip": "203.0.113.9"}, True),
    ("172.30.32.1", {"Cf-Ray": "x"}, True),
    ("172.30.33.4", {}, False),                                  # muu lisäosa (esim. oma välityspalvelin kotiverkolle)
    ("172.30.33.4", {"X-Forwarded-For": "203.0.113.9"}, False),
    ("192.168.1.20", {"CF-Ray": "x"}, False),                    # kotiverkon laite ei voi esiintyä etäpyyntönä
    ("127.0.0.1", {"CF-Ray": "x"}, False),
    ("172.30.34.4", {"CF-Ray": "x"}, False),
    (None, {"CF-Ray": "x"}, False),
    ("ei-osoite", {"CF-Ray": "x"}, False),
    ("172.30.33.4", None, False),
])
def test_etapyynto(vertainen, otsakkeet, odotus):
    assert lahi.etapyynto(vertainen, otsakkeet) is odotus


# ── 🎵 HALLINTA 115: median toisto ja ääni kotiverkossa (Home 3, Niko 20.12.2026) ─────────────────────────────────────────────

def test_media_toisto_sallitut():
    for arvo, pal in (("toista", "media_play"), ("tauko", "media_pause"), ("edellinen", "media_previous_track"), ("seuraava", "media_next_track")):
        assert lahi.palvelu("media_player.olohuone", "media_toisto", arvo) == ("media_player", pal, {"entity_id": "media_player.olohuone"})


def test_media_aani_sallitut():
    assert lahi.palvelu("media_player.x", "media_aani", 0) == ("media_player", "volume_set", {"entity_id": "media_player.x", "volume_level": 0.0})
    assert lahi.palvelu("media_player.x", "media_aani", 35)[2]["volume_level"] == 0.35
    assert lahi.palvelu("media_player.x", "media_aani", 100.0)[2]["volume_level"] == 1.0
    assert lahi.palvelu("media_player.x", "media_aani", "mykista") == ("media_player", "volume_mute", {"entity_id": "media_player.x", "is_volume_muted": True})
    assert lahi.palvelu("media_player.x", "media_aani", "aanet")[2]["is_volume_muted"] is False


@pytest.mark.parametrize("kyky,arvo", [
    ("media_toisto", "turn_on"), ("media_toisto", "turn_off"), ("media_toisto", "play_media"), ("media_toisto", "join"),
    ("media_toisto", "TOISTA"), ("media_toisto", ""), ("media_toisto", None), ("media_toisto", True), ("media_toisto", ["tauko"]),
    ("media_aani", -1), ("media_aani", 101), ("media_aani", 35.5), ("media_aani", True), ("media_aani", "50"), ("media_aani", None),
    ("media_aani", float("nan")), ("media_aani", "mykistä"), ("media_aani", "on"),
])
def test_media_kielletyt_arvot(kyky, arvo):
    with pytest.raises(lahi.LahiVirhe) as e:
        lahi.palvelu("media_player.x", kyky, arvo)
    assert str(e.value) == "arvo_rajojen_ulkopuolella"


@pytest.mark.parametrize("eid", ["light.x", "switch.x", "remote.x", "lock.x", "climate.x", "media_player", "eikelpaa"])
def test_media_vain_media_player(eid):
    for kyky, arvo in (("media_toisto", "toista"), ("media_aani", 20)):
        with pytest.raises(lahi.LahiVirhe) as e:
            lahi.palvelu(eid, kyky, arvo)
        assert str(e.value) in ("ei_lahiverkossa", "laite_ei_kelpaa")


def test_media_player_ei_vanhoilla_lajeilla_eika_virtaa():
    """media_player ei pääse onoff/kirkkaus-lajeilla (turn_on herättäisi television), eikä uusilla lajeilla mene muuta palvelua kuin sallitut."""
    for kyky, arvo in (("onoff", True), ("onoff", "vaihda"), ("kirkkaus", 50), ("kaukokomento", "VOLUME_UP")):
        with pytest.raises(lahi.LahiVirhe):
            lahi.palvelu("media_player.tv", kyky, arvo)
    sallitut = {"media_play", "media_pause", "media_previous_track", "media_next_track", "volume_set", "volume_mute"}
    for arvo in ("toista", "tauko", "edellinen", "seuraava"):
        assert lahi.palvelu("media_player.tv", "media_toisto", arvo)[1] in sallitut
    for arvo in (0, 50, 100, "mykista", "aanet"):
        assert lahi.palvelu("media_player.tv", "media_aani", arvo)[1] in sallitut
    assert not any("turn_o" in p or "play_media" in p or "join" in p for p in lahi.MEDIA_TOISTO.values())


def test_lajit_sisaltavat_media_ja_versio():
    from test_silta import const
    assert {"media_toisto", "media_aani"} <= set(lahi.SALLITUT) and const.HALLINTA_VERSIO >= 115
    assert lahi.SALLITUT["media_toisto"] == ("media_player",) and lahi.SALLITUT["media_aani"] == ("media_player",)


# ── 📡 HALLINTA 116: GET /api/klevra/lahi/tilat (Home 2, Niko 20.12.2026) ─────────────────────────────────────────────────────
import asyncio
import datetime as _dt
import sys
import types

MUUTETTU = _dt.datetime(2026, 12, 20, 18, 4, 50, tzinfo=_dt.timezone.utc)


def _t(eid, tila="on", **attr):
    return types.SimpleNamespace(entity_id=eid, state=tila, attributes=attr, last_changed=MUUTETTU)


def test_tila_rivi_kirkkaus_ja_valon_kentat():
    r = lahi.tila_rivi(_t("light.x", brightness=255, color_temp_kelvin=2700, rgb_color=[255, 180, 90], friendly_name="Salainen nimi", ip_address="10.0.0.5"))
    assert r == {"tila": "on", "kirkkaus": 100, "lampo_k": 2700, "rgb": [255, 180, 90], "muutettu": "2026-12-20T18:04:50+00:00"}
    assert lahi.tila_rivi(_t("light.x", brightness=128))["kirkkaus"] == 50
    assert lahi.tila_rivi(_t("light.x", brightness=0))["kirkkaus"] == 0
    assert "Salainen" not in str(r) and "10.0.0.5" not in str(r)


def test_tila_rivi_pois_paalta_ei_kirkkautta_ja_kelvottomat_pois():
    r = lahi.tila_rivi(_t("light.x", tila="off", brightness=200, color_temp_kelvin=2700, rgb_color=[1, 2, 3]))
    assert r["tila"] == "off" and set(r) == {"tila", "muutettu"}
    r = lahi.tila_rivi(_t("light.x", brightness=999, color_temp_kelvin=True, rgb_color=[1, 2]))
    assert set(r) == {"tila", "muutettu"}
    assert "kirkkaus" not in lahi.tila_rivi(_t("switch.x", brightness=200))        # vain valolle
    assert "kirkkaus" not in lahi.tila_rivi(_t("light.x", brightness=True))
    assert "kirkkaus" not in lahi.tila_rivi(_t("light.x", brightness=float("nan")))


def test_unavailable_ja_unknown_sellaisenaan_ja_media():
    for s in ("unavailable", "unknown", "playing", "paused", "idle", "standby", "buffering"):
        assert lahi.tila_rivi(_t("media_player.x", tila=s))["tila"] == s
    assert lahi.tila_rivi(_t("light.x", tila="unavailable", brightness=100))["tila"] == "unavailable"


@pytest.mark.parametrize("eid", ["lock.etuovi", "alarm_control_panel.koti", "climate.x", "cover.autotalli", "water_heater.x",
                                 "binary_sensor.ovi", "sensor.x", "valve.x", "camera.x", "vacuum.x"])
def test_kielletyt_domainit_ei_koskaan(eid):
    assert lahi.tila_rivi(_t(eid)) is None
    assert lahi.tilat([_t(eid)]) == ({}, False)


def test_sallitut_domainit_tasmalleen():
    assert lahi.TILA_DOMAINIT == ("light", "switch", "fan", "input_boolean", "remote", "media_player")
    for dom in lahi.TILA_DOMAINIT:
        assert lahi.tila_rivi(_t(dom + ".x")) is not None


def test_tilat_katkaisu_koon_ja_maaran_mukaan():
    kaikki = [_t(f"switch.s{i}") for i in range(50)]
    t, k = lahi.tilat(kaikki)
    assert len(t) == 50 and k is False
    t, k = lahi.tilat(kaikki, koko_max=1500)
    assert 0 < len(t) < 50 and k is True
    assert len(json.dumps(t)) < 1500
    t, k = lahi.tilat(kaikki, maara_max=7)
    assert len(t) == 7 and k is True
    assert lahi.TILAT_KOKO_MAX == 256 * 1024 and lahi.TILAT_MAARA_MAX == 1500


def test_id_rajaus_ja_virheet():
    assert lahi.tilat_id(None) is None
    assert lahi.tilat_id("light.a, switch.b") == ["light.a", "switch.b"]
    assert lahi.tilat_id("lock.x") == ["lock.x"]                # sallimaton domain ei kaada pyyntöä; se ei vain tule vastaukseen
    for huono in ("", "  ", "a", "light.", ".x", "light.A", "light.a,", "light.a b", "light.a;b", "x" * 300 + ".y", ",".join(f"light.l{i}" for i in range(101))):
        with pytest.raises(lahi.LahiVirhe) as e:
            lahi.tilat_id(huono)
        assert str(e.value) == "id", huono
    assert len(lahi.tilat_id(",".join(f"light.l{i}" for i in range(100)))) == 100


def test_tahti_10_sekunnissa():
    a = _avain()
    for i in range(10):
        assert lahi._tahti_ok(a, 100.0 + i * 0.01) is True
    assert lahi._tahti_ok(a, 100.5) is False
    assert lahi._tahti_ok(a, 101.2) is True                    # ikkuna liukuu


# ── HTTP-näkymä: HomeAssistantView korvattu, jotta reitti voidaan ajaa ilman HA:ta ───────────────────────────────────────────

class _Vastaus(tuple):
    pass


def _nakymat(monkeypatch, tilat_lista):
    class View:
        def json(self, data, status_code=200):
            return data, status_code

    http = types.ModuleType("homeassistant.components.http")
    http.HomeAssistantView = View
    core = types.ModuleType("homeassistant.core")
    core.Context = object
    for n, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.components", types.ModuleType("homeassistant.components")),
                 ("homeassistant.components.http", http), ("homeassistant.core", core)):
        monkeypatch.setitem(sys.modules, n, m)
    # lahi.py ladataan irrallaan: `from .const import LISAOSA_VERSIO` tarvitsee paketin
    paketti = types.ModuleType("klevrafake")
    paketti.__path__ = []
    c = types.ModuleType("klevrafake.const")
    c.LISAOSA_VERSIO, c.DOMAIN = "9.9.9", "klevra"
    monkeypatch.setitem(sys.modules, "klevrafake", paketti)
    monkeypatch.setitem(sys.modules, "klevrafake.const", c)
    paketti.autotiedot = types.SimpleNamespace(on_auton=lambda _h, e: "_auto_" in e, SYY="auto_vain_nahtavilla")
    paketti.starlink = types.SimpleNamespace(on_ohjaus=lambda _h, e: "starlink_stowed" in e, piilossa=lambda _h, e: "starlink_device_location" in e, SYY="starlink_suojattu")
    monkeypatch.setattr(lahi, "__package__", "klevrafake", raising=False)
    monkeypatch.setitem(lahi.__dict__, "__package__", "klevrafake")
    nakymat = []
    by_id = {t.entity_id: t for t in tilat_lista}
    states = types.SimpleNamespace(
        get=lambda e: by_id.get(e),
        async_all=lambda doms=None: [t for t in tilat_lista if doms is None or t.entity_id.split(".")[0] in doms])
    hass = types.SimpleNamespace(data={}, http=types.SimpleNamespace(register_view=nakymat.append), states=states)
    lahi.rekisteroi(hass, _avain("oikea"))
    return hass, {type(n).url: n for n in nakymat}


class _Pyynto:
    def __init__(self, hass, avain="oikea", query=None):
        self.app = {"hass": hass}
        self.headers = {lahi.OTSAKE: avain} if avain is not None else {}
        self.query = query or {}


def _get(n, hass, **kw):
    return asyncio.run(n.get(_Pyynto(hass, **kw)))


def test_nakyma_tilat_avain_lukko_ja_vastaus(monkeypatch):
    kaikki = [_t("light.a", brightness=128), _t("switch.b", tila="unavailable"), _t("lock.c", tila="locked"), _t("climate.d", tila="heat"),
              _t("media_player.e", tila="playing")]
    hass, n = _nakymat(monkeypatch, kaikki)
    assert lahi.POLKU + "/tilat" in n and lahi.POLKU in n
    v = n[lahi.POLKU + "/tilat"]
    vast, koodi = _get(v, hass)
    assert koodi == 200 and vast["ok"] is True and vast["katkaistu"] is False and vast["aika"].endswith("+00:00")
    assert sorted(vast["tilat"]) == ["light.a", "media_player.e", "switch.b"]                  # ei lukkoa eikä lämmitystä
    assert vast["tilat"]["light.a"]["kirkkaus"] == 50 and vast["tilat"]["switch.b"]["tila"] == "unavailable"
    assert "oikea" not in str(vast)                                                              # avain ei vastaukseen
    # ?id= ei tuo sallimatonta domainia vastaukseen, vaikka sitä pyydetään
    vast, koodi = _get(v, hass, query={"id": "lock.c,light.a,climate.d"})
    assert koodi == 200 and list(vast["tilat"]) == ["light.a"]
    vast, koodi = _get(v, hass, query={"id": "light.a;x"})
    assert (vast["syy"], koodi) == ("id", 400)
    # väärä avain → 401, lukko 10 virheen jälkeen
    assert _get(v, hass, avain="vaara") == ({"ok": False, "syy": "avain"}, 401)
    assert _get(v, hass, avain=None)[1] == 401


def test_nakyma_tilat_lukitus_ja_tahti(monkeypatch):
    hass, n = _nakymat(monkeypatch, [_t("light.a")])
    v = n[lahi.POLKU + "/tilat"]
    for _ in range(lahi.VIRHEITA_KATTO):
        _get(v, hass, avain="vaara")
    assert _get(v, hass)[1] == 401                                       # lukossa, vaikka avain on oikea
    hass2, n2 = _nakymat(monkeypatch, [_t("light.a")])
    v2 = n2[lahi.POLKU + "/tilat"]
    koodit = [_get(v2, hass2)[1] for _ in range(12)]
    assert koodit[:10] == [200] * 10 and koodit[10:] == [429, 429]
    assert _get(v2, hass2)[0] == {"ok": False, "syy": "liikaa"}


def test_versiovastaus_kertoo_tilat_1(monkeypatch):
    hass, n = _nakymat(monkeypatch, [])
    vast, koodi = _get(n[lahi.POLKU], hass)
    assert koodi == 200 and vast["tilat"] == 1 and vast["historia"] == 1 and vast["ok"] is True and "versio" in vast
    assert lahi.TILAT_TUKI == 1
    assert _get(n[lahi.POLKU], hass, avain="vaara")[1] == 401


def test_versio_116_ja_lukutoiminto_ei_kutsu_palveluita(monkeypatch):
    from test_silta import const
    assert const.HALLINTA_VERSIO >= 116
    kutsut = []
    hass, n = _nakymat(monkeypatch, [_t("light.a")])
    hass.services = types.SimpleNamespace(async_call=lambda *a, **k: kutsut.append(a))
    _get(n[lahi.POLKU + "/tilat"], hass)
    assert kutsut == []


@pytest.mark.parametrize("vertainen,odotus", [
    ("::ffff:172.30.32.5", True),       # kaksoispino: lisäosaverkon IPv4 IPv6-muodossa
    ("::ffff:172.30.33.250", True),
    ("::ffff:192.168.1.20", False),     # kotiverkon laite ei ole etäpyyntö, vaikka otsake olisi
    ("::ffff:172.31.0.1", False),
    ("fd00::1", False),
    ("::1", False),
])
def test_etapyynto_ipv4_mapped(vertainen, odotus):
    assert lahi.etapyynto(vertainen, {"CF-Ray": "x"}) is odotus
    assert lahi.etapyynto(vertainen, {}) is False


def test_lahde_sama_laite_kahdella_kirjoitusasulla():
    class P:
        transport = None

        def __init__(self, remote):
            self.remote = remote

    assert lahi._lahde(P("::ffff:192.168.1.5")) == lahi._lahde(P("192.168.1.5")) == "192.168.1.5"
    assert lahi._lahde(P("fd00::1")) == "fd00::1" and lahi._lahde(P("outo")) == "outo" and lahi._lahde(P(None)) == ""


def test_auton_kytkin_ei_nay_eika_ohjaudu_kotiverkossa(monkeypatch):
    kutsut = []
    hass, n = _nakymat(monkeypatch, [_t("light.a"), _t("switch.x_auto_ilmastointi")])
    hass.services = types.SimpleNamespace(async_call=lambda *a, **k: kutsut.append(a))
    for q in ({}, {"id": "switch.x_auto_ilmastointi,light.a"}):
        assert list(_get(n[lahi.POLKU + "/tilat"], hass, query=q)[0]["tilat"]) == ["light.a"]
    p = _Pyynto(hass)

    async def runko():
        return {"entity_id": "switch.x_auto_ilmastointi", "kyky": "onoff", "arvo": True}
    p.json = runko
    sys.modules["klevrafake"].komentokonteksti = sys.modules["klevrafake"].suojatut = types.SimpleNamespace()
    assert asyncio.run(n[lahi.POLKU].post(p)) == ({"ok": False, "syy": "auto_vain_nahtavilla"}, 409) and kutsut == []


def test_antennin_sijainti_ei_nay_eika_kytkin_ohjaudu_kotiverkossa(monkeypatch):
    """🛰 Starlink: pysäköinnin kytkin näkyy mutta ei ohjaudu. Sijainti ei näy, koska device_tracker ei ole kotiverkon näkymän laji (TILA_DOMAINIT)."""
    kutsut = []
    hass, n = _nakymat(monkeypatch, [_t("light.a"), _t("switch.starlink_stowed"), _t("device_tracker.starlink_device_location")])
    hass.services = types.SimpleNamespace(async_call=lambda *a, **k: kutsut.append(a))
    assert list(_get(n[lahi.POLKU + "/tilat"], hass, query={"id": "light.a,switch.starlink_stowed,device_tracker.starlink_device_location"})[0]["tilat"]) == ["light.a", "switch.starlink_stowed"]
    p = _Pyynto(hass)

    async def runko():
        return {"entity_id": "switch.starlink_stowed", "kyky": "onoff", "arvo": True}
    p.json = runko
    sys.modules["klevrafake"].komentokonteksti = sys.modules["klevrafake"].suojatut = types.SimpleNamespace()
    assert asyncio.run(n[lahi.POLKU].post(p)) == ({"ok": False, "syy": "starlink_suojattu"}, 409) and kutsut == []


def test_kotiverkon_kohde_on_yksi_tunnus():
    import pytest

    for huono in ("switch.a,switch.b", "Switch.a", "switch.A", "switch.a b"):
        with pytest.raises(lahi.LahiVirhe):
            lahi.palvelu(huono, "onoff", True)
    assert lahi.palvelu("switch.a", "onoff", True)[2] == {"entity_id": "switch.a"}
