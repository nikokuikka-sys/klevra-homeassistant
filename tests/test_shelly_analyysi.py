"""🔬 Shelly-analyysi: historia, loki ja yhdistävät löydökset; ei osoitteita, fail-closed."""
import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta

SA = _lataa("shellyanalyysi")
SD = _lataa("shellydiagnoosi")
SI = _lataa("shellyip")

LOPPU = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
ALKU = LOPPU - timedelta(days=7)


def t(min_sitten):
    return LOPPU - timedelta(minutes=min_sitten)


def _koodit(**kw):
    a = dict(diagnoosi=[], tilat=[(ALKU, "on")], rssi_tilat=None, rssi_tila="kaytossa", loki=[])
    a.update(kw)
    return {x["koodi"]: x for x in SA.analysoi(a["diagnoosi"], a["tilat"], a["rssi_tilat"], a["rssi_tila"], a["loki"], ALKU, LOPPU)["loydokset"]}


# ── katkot ──
def test_katkojen_maara_pisin_ja_kellonajat():
    k = SA.katkot([(t(500), "on"), (t(400), "unavailable"), (t(390), "on"), (t(100), "unavailable"), (t(40), "on")], ALKU, LOPPU)
    assert k["maara"] == 2 and k["pisin_s"] == 3600 and k["yhteensa_s"] == 600 + 3600
    assert [j["kesto_s"] for j in k["jaksot"]] == [600, 3600] and k["jaksot"][0]["alku"] == t(400).isoformat()


def test_katko_joka_jatkuu_paattyy_loppuun_ja_alun_katko_lasketaan():
    assert SA.katkot([(t(60), "unavailable")], ALKU, LOPPU)["pisin_s"] == 3600
    assert SA.katkot([(ALKU - timedelta(hours=5), "unavailable"), (ALKU + timedelta(hours=1), "on")], ALKU, LOPPU)["pisin_s"] == 3600


def test_katko_unknown_ja_epakelvot_rivit():
    assert SA.katkot([(t(50), "unknown"), (t(10), "on")], ALKU, LOPPU)["maara"] == 1
    assert SA.katkot([(None, "unavailable"), ("x", "unavailable"), (t(5), "on")], ALKU, LOPPU)["maara"] == 0
    assert SA.katkot(None, ALKU, LOPPU)["maara"] == 0


def test_kellonaikoja_enintaan_10_ja_alut_kaikki():
    tilat = [x for i in range(15) for x in ((t(1000 - i * 50), "unavailable"), (t(1000 - i * 50 - 5), "on"))]
    k = SA.katkot(tilat, ALKU, LOPPU)
    assert k["maara"] == 15 and len(k["jaksot"]) == SA.MAKS_KELLONAJAT and len(k["_alut"]) == 15


# ── laitteen yhteinen aikajana ──
def test_laite_poissa_vain_kun_kaikki_entiteetit_poissa():
    r = {"a": [(t(100), "on"), (t(50), "unavailable"), (t(10), "on")], "b": [(t(100), "on"), (t(60), "unavailable"), (t(20), "on")]}
    assert SA.laite_tilat(r) == [(t(100), "ok"), (t(50), "unavailable"), (t(20), "ok")]
    assert SA.laite_tilat({"a": [(t(5), "unavailable")]}) == [(t(5), "unavailable")]
    assert SA.laite_tilat({}) == [] and SA.laite_tilat(None) == [] and SA.laite_tilat({"a": []}) == []


# ── lokiluokat ──
def test_lokiluokat_vain_shelly_varoitukset_ja_virheet():
    rivit = ["2026 WARNING (MainThread) [homeassistant.components.shelly] Timeout connecting to 192.168.7.41",
             "2026 ERROR [aioshelly] RPC call failed", "2026 INFO shelly ok", "2026 ERROR [zha] muu", "2026 WARNING shelly Connection reset by peer",
             "2026 ERROR shelly outo", "2026 WARNING shelly auth failed"]
    assert SA.lokiluokat(rivit) == {"aikakatkaisu": 1, "kutsu_epaonnistui": 1, "yhteys_katkesi": 1, "muu": 1, "tunnistautuminen": 1}
    assert SA.lokiluokat([]) == {} and SA.lokiluokat(None) == {}


def test_lokiluokat_ei_palauta_rivin_tekstia():
    s = json.dumps(SA.lokiluokat(["2026 WARNING shelly Timeout 192.168.7.41 KotiVerkko AA:BB:CC:DD:EE:01"]))
    for kielletty in ("192.168", "KotiVerkko", "AA:BB"):
        assert kielletty not in s


# ── löydökset ──
def test_ei_katkoja_ja_katkoja():
    assert SA.EI_KATKOJA in _koodit()
    k = _koodit(tilat=[(t(100), "unavailable"), (t(90), "on")])
    assert k[SA.KATKOJA]["arvo"] == 1 and SA.EI_KATKOJA not in k


def test_tyhja_tai_puuttuva_historia_ei_ole_ei_katkoja():
    for tilat in (None, []):
        k = _koodit(tilat=tilat)
        assert SA.HISTORIA_EI_LUETTAVISSA in k and SA.EI_KATKOJA not in k


def test_loki_ei_luettavissa_ja_virheita():
    assert SA.LOKI_EI_LUETTAVISSA in _koodit(loki=None)
    k = _koodit(loki=["WARNING shelly timeout"])
    assert k[SA.LOKI_VIRHEITA]["arvo"] == 1 and SA.LOKI_EI_LUETTAVISSA not in k
    assert SA.LOKI_VIRHEITA not in _koodit(loki=[])


def test_rssi_sensori_pois_ja_ei_loydy_ehdottavat_kayttoonottoa():
    assert SA.RSSI_SENSORI_POIS in _koodit(rssi_tila="pois")
    assert SA.RSSI_SENSORIA_EI_LOYDY in _koodit(rssi_tila="ei_loydy")
    assert SA.RSSI_SENSORI_POIS not in _koodit()


def test_rssi_historia_min_ja_taso():
    k = _koodit(rssi_tilat=[(t(60), "-80"), (t(30), "-50")])
    assert k[SA.RSSI_HISTORIA]["arvo"] == -80 and k[SA.RSSI_HISTORIA]["taso"] == SD.HUOM
    assert _koodit(rssi_tilat=[(t(60), "-55")])[SA.RSSI_HISTORIA]["taso"] == SD.OK
    assert SA.RSSI_HISTORIA not in _koodit(rssi_tilat=[(t(60), "unavailable"), (t(30), "0"), (t(20), "7")])


def _katkot_ja_rssi(rssi_arvo, siirto_min=0):
    tilat = [x for i in range(3) for x in ((t(1000 - i * 200), "unavailable"), (t(1000 - i * 200 - 3), "on"))]
    naytteet = [(t(1000 - i * 200 + siirto_min), str(rssi_arvo)) for i in range(3)]
    return tilat, naytteet


def test_katkot_osuvat_heikkoon_signaaliin():
    tilat, n = _katkot_ja_rssi(-80)
    assert SA.KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN in _koodit(tilat=tilat, rssi_tilat=n)
    tilat, n = _katkot_ja_rssi(-50)
    assert SA.KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN not in _koodit(tilat=tilat, rssi_tilat=n)
    tilat, n = _katkot_ja_rssi(-80, siirto_min=30)   # heikko, mutta ei katkon aikaan
    assert SA.KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN not in _koodit(tilat=tilat, rssi_tilat=n)
    assert SA.KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN not in _koodit(tilat=tilat, rssi_tilat=None)


def test_yksi_katko_ei_riita_yhteyteen():
    assert SA.KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN not in _koodit(tilat=[(t(100), "unavailable"), (t(97), "on")], rssi_tilat=[(t(100), "-85")])


def test_laite_kaynnistyy_uudelleen_vaatii_katkot_ja_askettaisen_kaynnistyksen():
    tilat = [x for i in range(3) for x in ((t(900 - i * 200), "unavailable"), (t(900 - i * 200 - 3), "on"))]
    diag = [{"koodi": "kaynnistyi_askettain", "taso": "huom"}]
    assert SA.LAITE_KAYNNISTYY_UUDELLEEN in _koodit(tilat=tilat, diagnoosi=diag)
    assert SA.LAITE_KAYNNISTYY_UUDELLEEN not in _koodit(tilat=tilat, diagnoosi=[])
    assert SA.LAITE_KAYNNISTYY_UUDELLEEN not in _koodit(tilat=tilat[:2], diagnoosi=diag)


def test_pilvi_irtoaa_lahiverkko_toimii():
    assert SA.PILVI_IRTOAA_LAHIVERKKO_TOIMII in _koodit(diagnoosi=[{"koodi": "pilvi_ei_yhteytta"}])
    assert SA.PILVI_IRTOAA_LAHIVERKKO_TOIMII not in _koodit(diagnoosi=[{"koodi": "pilvi_pois"}])
    assert SA.PILVI_IRTOAA_LAHIVERKKO_TOIMII not in _koodit(diagnoosi=None)


def test_epakelvot_syotteet_eivat_kaada():
    for x in (None, [], "x", [None, 1], {}):
        SA.analysoi(x, x if x != {} else None, x, "?", x, ALKU, LOPPU)


def test_tulos_ei_sisalla_osoitteita():
    tilat, n = _katkot_ja_rssi(-80)
    s = json.dumps(SA.analysoi([], tilat, n, "kaytossa", ["WARNING shelly timeout 192.168.7.41 KotiVerkko"], ALKU, LOPPU))
    for kielletty in ("192.168", "KotiVerkko", "AA:BB"):
        assert kielletty not in s


# ── käsittelijä ──
MAC, MAC12, IP = "E4:B3:23:3F:89:60", "e4b3233f8960", "192.168.7.41"


class Rpc:
    initialized = True

    async def call_rpc(self, metodi, runko=None):
        if metodi == "Shelly.GetStatus":
            return {"wifi": {"status": "got ip", "rssi": -75, "sta_ip": IP}, "cloud": {"connected": False}, "sys": {"uptime": 86400}}
        return {"cloud": {"enable": True}}


def _h(monkeypatch, historia, rssi_tila="kaytossa", loki=None, rpc=True):
    entry = N(unique_id=MAC12, data={"host": IP}, entry_id="e1", runtime_data=N(rpc=N(device=Rpc() if rpc else None)))
    ce = N(async_entries=lambda d: [entry], async_update_entry=lambda *a, **k: pytest.fail("ei saa muuttaa"), async_reload=lambda *a: pytest.fail("ei saa ladata"))
    h = hallinta.Hallinta(N(config_entries=ce))

    async def lokirivit(self):
        return loki

    async def hist(self, e, a, l):
        return historia

    monkeypatch.setattr(hallinta.Hallinta, "_shelly_lokirivit", lokirivit)
    monkeypatch.setattr(hallinta.Hallinta, "_shelly_historia", hist)
    monkeypatch.setattr(hallinta.Hallinta, "_shelly_entiteetit", lambda self, entry: (["switch.a"], "sensor.a_rssi" if rssi_tila == "kaytossa" else None, rssi_tila))
    return h


def _aja(h):
    return asyncio.run(h._shelly_analyysi({"laitteet": [{"id": "abc", "mac": MAC}]}))["tulokset"][0]


def test_kasittelija_yhdistaa_paikallisen_ja_ha_puolen(monkeypatch):
    nyt = datetime.now(timezone.utc)
    hist = {"switch.a": [(nyt - timedelta(days=1), "unavailable"), (nyt - timedelta(days=1) + timedelta(minutes=5), "on")], "sensor.a_rssi": [(nyt - timedelta(days=1), "-82")]}
    t_ = _aja(_h(monkeypatch, hist, loki=["WARNING shelly timeout"]))
    k = {x["koodi"] for x in t_["loydokset"]}
    assert t_["tulos"] == "valmis" and {"signaali_heikko", "katkoja_historiassa", "loki_virheita", "rssi_historia", "pilvi_irtoaa_lahiverkko_toimii"} <= k
    assert t_["katkot"]["maara"] == 1 and t_["rssi"]["min"] == -82 and t_["loki"] == {"aikakatkaisu": 1}


def test_kasittelija_ei_vuoda_osoitteita(monkeypatch):
    s = json.dumps(_aja(_h(monkeypatch, {"switch.a": [(datetime.now(timezone.utc), "on")]}, loki=["WARNING shelly timeout 192.168.7.41"])))
    for kielletty in (IP, MAC, MAC12):
        assert kielletty not in s


def test_kasittelija_recorder_ei_luettavissa(monkeypatch):
    k = {x["koodi"] for x in _aja(_h(monkeypatch, None, loki=None))["loydokset"]}
    assert {"historia_ei_luettavissa", "loki_ei_luettavissa"} <= k and "ei_katkoja_historiassa" not in k


def test_kasittelija_ilman_paikallista_yhteytta_ei_analyysia(monkeypatch):
    assert _aja(_h(monkeypatch, {}, rpc=False))["tulos"] == SD.EI_TUETTU


def test_kasittelija_hylkaa_tyhjan(monkeypatch):
    for syote in (None, [], [{"id": "a"}]):
        with pytest.raises(hallinta.Hylatty):
            asyncio.run(_h(monkeypatch, {})._shelly_analyysi({"laitteet": syote}))


def test_toiminto_on_rekisteroity():
    assert "shelly_analyysi" in _lataa("const").HALLINTA_TOIMINNOT and _lataa("const").HALLINTA_VERSIO >= 111


def test_yksi_osuma_kolmesta_katkosta_ei_riita():
    tilat, n = _katkot_ja_rssi(-50)
    n = [(n[0][0], "-85")] + n[1:]   # vain ensimmäinen katko osuu heikkoon
    assert SA.KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN not in _koodit(tilat=tilat, rssi_tilat=n)
    n2 = [(n[0][0], "-85"), (n[1][0], "-85"), n[2]]   # kaksi kolmesta: riittää
    assert SA.KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN in _koodit(tilat=tilat, rssi_tilat=n2)


def test_kasittelija_rajaa_viiteen_laitteeseen(monkeypatch):
    h = _h(monkeypatch, {"switch.a": [(datetime.now(timezone.utc), "on")]})
    r = asyncio.run(h._shelly_analyysi({"laitteet": [{"id": "d%d" % i, "mac": MAC} for i in range(9)]}))
    assert len(r["tulokset"]) == 5


def test_kasittelija_entiteettien_luku_epaonnistuu_ei_vaiteta_etta_sensoria_ei_ole(monkeypatch):
    h = _h(monkeypatch, {})

    def rikki(self, entry):
        raise RuntimeError("192.168.7.41")

    monkeypatch.setattr(hallinta.Hallinta, "_shelly_entiteetit", rikki)
    t_ = _aja(h)
    k = {x["koodi"] for x in t_["loydokset"]}
    assert "historia_ei_luettavissa" in k and "rssi_sensoria_ei_loydy" not in k and "rssi_sensori_pois" not in k
    assert "192.168" not in json.dumps(t_)


def test_kaksi_katkoa_joista_yksi_osuu_ei_riita():
    tilat = [x for i in range(2) for x in ((t(1000 - i * 200), "unavailable"), (t(1000 - i * 200 - 3), "on"))]
    heikko_ensimmaiselle = [(t(1000), "-85"), (t(800), "-50")]
    assert SA.KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN not in _koodit(tilat=tilat, rssi_tilat=heikko_ensimmaiselle)
    molemmille = [(t(1000), "-85"), (t(800), "-85")]
    assert SA.KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN in _koodit(tilat=tilat, rssi_tilat=molemmille)


# ── HALLINTA 136: verkkokirjaimet, osoitealue, vahdin laskuri, vastaamattoman katkot ──
def test_kirjaimet_pysyvat_ajon_ajan_ja_vaihtuvat_ajojen_valilla():
    ajot, ad = {}, [("192.0.2.5", 24)]
    a = SA.verkko(ajot, "0000000a", ("AA:BB:CC:00:00:01", "koti", "192.0.2.7"), ad)
    b = SA.verkko(ajot, "0000000a", ("aa:bb:cc:00:00:02", "koti", "198.51.100.9"), ad)
    c = SA.verkko(ajot, "0000000a", ("aa:bb:cc:00:00:01", "vieras", None), ad)
    sarja = a["sarja"]
    assert a == {"lahetin": "A", "nimi": "A", "alue": "sama", "sarja": sarja} and b == {"lahetin": "B", "nimi": "A", "alue": "eri", "sarja": sarja}
    assert c == {"lahetin": "A", "nimi": "B", "alue": None, "sarja": sarja} and re.fullmatch(r"[0-9a-f]{8}", sarja)
    assert SA.verkko({}, "0000000a", ("aa:bb:cc:00:00:01", "koti", None), ad)["sarja"] != sarja   # uusi muisti (käynnistys) = uusi sarja
    assert SA.verkko(ajot, "0000000b", ("aa:bb:cc:00:00:02", "koti", "192.0.2.7"), ad)["lahetin"] == "A"
    assert SA.verkko(ajot, "ei-heksa", ("aa", "koti", "192.0.2.7"), ad) is None and SA.verkko(ajot, "0000000a", None, ad) is None
    for i in range(10):
        SA.verkko(ajot, "%08x" % (i + 100), ("x", "y", None), ad)
    assert len(ajot) == SA.MAKS_AJOJA
    assert SA.kirjain(25) == "Z" and SA.kirjain(26) == "AA" and SA.alue("192.0.2.7", []) is None
    assert "aa:bb" not in json.dumps([a, b, c]) and "koti" not in json.dumps([a, b, c])


def test_vahdin_laskuri_vain_kelvollisena():
    assert SA.itsekorjaukset({"value": "3"}) == {"maara": 3}
    for v in (None, {}, {"value": "x"}, {"value": -1}, "3"):
        assert SA.itsekorjaukset(v) is None


def test_avoin_katko_merkitaan_auki():
    k = SA.katkot([(t(500), "on"), (t(400), "unavailable"), (t(390), "on"), (t(30), "unavailable")], ALKU, LOPPU)
    assert [j.get("auki", False) for j in k["jaksot"]] == [False, True]
    assert "auki" not in SA.katkot([(t(30), "unavailable"), (t(10), "on")], ALKU, LOPPU)["jaksot"][0]


def test_kasittelija_verkko_vahti_ja_vastaamaton(monkeypatch):
    class Vahti(Rpc):
        async def call_rpc(self, metodi, runko=None):
            if metodi == "KVS.Get":
                assert runko == {"key": "klevra_vahti"}
                return {"value": "2"}
            return await super().call_rpc(metodi, runko)

    async def verkot(self):
        return [("192.168.7.2", 24)]

    nyt = datetime.now(timezone.utc)
    h = _h(monkeypatch, {"switch.a": [(nyt - timedelta(hours=2), "on"), (nyt - timedelta(hours=1), "unavailable")]})
    monkeypatch.setattr(hallinta.Hallinta, "_ha_verkot", verkot)
    rpc = h.hass.config_entries.async_entries("shelly")[0].runtime_data.rpc
    rpc.device = Vahti()
    r = asyncio.run(h._shelly_analyysi({"laitteet": [{"id": "abc", "mac": MAC}], "ajo": "0123abcd"}))["tulokset"][0]
    assert {k: r["verkko"][k] for k in ("lahetin", "nimi", "alue")} == {"lahetin": None, "nimi": None, "alue": "sama"} and r["itsekorjaukset"] == {"maara": 2}
    assert IP not in json.dumps(r)
    rpc.device.initialized = False
    r = asyncio.run(h._shelly_analyysi({"laitteet": [{"id": "abc", "mac": MAC}], "ajo": "0123abcd"}))["tulokset"][0]
    assert r["tulos"] == "ei_vastaa" and r["katkot"]["jaksot"][-1]["auki"] is True and "verkko" not in r and "_alut" not in r["katkot"]


def test_kasittelija_versio_ja_paivitys_kesken(monkeypatch):
    h = _h(monkeypatch, {"switch.a": [(datetime.now(timezone.utc), "on")]})
    rpc = h.hass.config_entries.async_entries("shelly")[0].runtime_data.rpc.device
    monkeypatch.setattr(hallinta.Hallinta, "_shelly_entiteetit", lambda self, entry: (["update.a"], None, "ei_loydy"))
    h.hass.states = N(get=lambda e: N(attributes={"in_progress": True}))
    rpc.shelly = {"ver": "1.7.5"}
    m = _aja(h)["mitattu"]
    assert m["versio"] == "1.7.5" and m["paivitys_kesken"] is True
    rpc.shelly = {"ver": "koti 192.168.7.41"}
    h.hass.states = N(get=lambda e: N(attributes={"in_progress": False}))
    m = _aja(h)["mitattu"]
    assert "versio" not in m and "paivitys_kesken" not in m


def test_historiarivit_tiivis_vastaus_luetaan():
    """Recorderin tiivis vastaus: ensimmäinen rivi olio, seuraavat sanakirjoja. Aiemmin sanakirjat putosivat → «0 katkoa»."""

    a = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rivit = [N(last_changed=a, state="on"),
             {"state": "unavailable", "last_changed": (a + timedelta(minutes=5)).isoformat()},
             {"state": "on", "last_changed": (a + timedelta(minutes=25)).isoformat()},
             {"state": "off", "last_changed": "ei aika"}]
    k = SA.katkot(SA.laite_tilat({"switch.a": SA.historiarivit(rivit)}), a, a + timedelta(hours=1))
    assert (k["maara"], k["yhteensa_s"]) == (1, 1200)
