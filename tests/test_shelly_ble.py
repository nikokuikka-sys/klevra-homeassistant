"""📌 Shelly BLU (HALLINTA 95): skanneri päälle yksi laite kerrallaan ja vain kodin Shelly-laitteiden bthome-löytöjen hyväksyntä."""
import asyncio
import sys
import types
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta

const = _lataa("const")
SB = _lataa("shellyble")

MAC = "e4b3233f8960"


def _entry(mac=MAC, options=None, data=None, state="loaded", vaihda_tila=None):
    e = N(unique_id=mac.upper(), options=dict(options or {}), state=state, entry_id="e1", data={"host": "x"})
    e.runtime_data = data if data is not None else N(rpc=N(device=N()), rpc_supports_scripts=True, rpc_zigbee_firmware=False)
    return e


def _h(entryt, flowt=(), konfig=None):
    kutsut = {"update": [], "reload": [], "conf": []}

    def update(entry, options=None, **kw):
        kutsut["update"].append(dict(options))
        entry.options = dict(options)

    async def reload(entry_id):
        kutsut["reload"].append(entry_id)

    async def conf(flow_id, syote):
        kutsut["conf"].append((flow_id, syote))
        return konfig if konfig is not None else {"type": "create_entry"}

    ce = N(async_entries=lambda d=None: [e for e in entryt] if d == "shelly" else [], async_update_entry=update, async_reload=reload,
           flow=N(async_progress=lambda: list(flowt), async_configure=conf))
    return hallinta.Hallinta(N(config_entries=ce)), kutsut


def _aja(h, nimi, tiedot):
    return asyncio.run(getattr(h, nimi)(tiedot))


def _laite(**kw):
    return {"laitteet": [{"id": "abc", "mac": MAC}], **kw}


def test_skanneri_asetetaan_autoon_ja_entry_ladataan():
    e = _entry()
    h, k = _h([e])
    r = _aja(h, "_shelly_ble", _laite())
    assert r["tulokset"] == [{"id": "abc", "tulos": "asetettu"}] and k["update"] == [{"ble_scanner_mode": "auto"}] and k["reload"] == ["e1"]


def test_tila_passive_ja_tuntematon_tila_on_auto():
    h, k = _h([_entry()])
    _aja(h, "_shelly_ble", _laite(tila="passive"))
    h2, k2 = _h([_entry()])
    _aja(h2, "_shelly_ble", _laite(tila="active"))
    assert k["update"][0]["ble_scanner_mode"] == "passive" and k2["update"][0]["ble_scanner_mode"] == "auto"


def test_olemassa_oleva_valinta_ei_ylikirjoiteta():
    h, k = _h([_entry(options={"ble_scanner_mode": "passive"})])
    assert _aja(h, "_shelly_ble", _laite())["tulokset"][0]["tulos"] == "jo_asetettu" and k["update"] == [] and k["reload"] == []


def test_muut_optiot_sailyvat():
    h, k = _h([_entry(options={"muu": 1})])
    _aja(h, "_shelly_ble", _laite())
    assert k["update"] == [{"muu": 1, "ble_scanner_mode": "auto"}]


@pytest.mark.parametrize("data", [N(rpc=None, rpc_supports_scripts=True, rpc_zigbee_firmware=False),
                                   N(rpc=N(device=N()), rpc_supports_scripts=False, rpc_zigbee_firmware=False),
                                   N(rpc=N(device=N()), rpc_supports_scripts=True, rpc_zigbee_firmware=True),
                                   N()])
def test_gen1_ei_skriptitukea_tai_zigbee_firmware_ei_tuettu(data):
    h, k = _h([_entry(data=data)])
    assert _aja(h, "_shelly_ble", _laite())["tulokset"][0]["tulos"] == "ei_tuettu" and k["update"] == []


def test_tuntematon_mac_ei_loydy_ja_yksi_virhe_ei_kaada_muita():
    h, k = _h([_entry()])
    r = _aja(h, "_shelly_ble", {"laitteet": [{"id": "a", "mac": "112233445566"}, {"id": "b", "mac": MAC}]})
    assert [x["tulos"] for x in r["tulokset"]] == ["ei_loydy", "asetettu"]


def test_ei_varmistunut_kun_entry_ei_kaynnisty():
    e = _entry(state="setup_retry")
    h, _k = _h([e])
    assert _aja(h, "_shelly_ble", _laite())["tulokset"][0]["tulos"] == "ei_varmistunut"


def test_syotteen_rajat_ja_mac_ei_vuoda(caplog):
    h, _k = _h([_entry()])
    with pytest.raises(hallinta.Hylatty):
        _aja(h, "_shelly_ble", {"laitteet": []})
    with pytest.raises(hallinta.Hylatty):
        _aja(h, "_shelly_ble", {"laitteet": [{"id": "a", "mac": "xx"}]})
    r = _aja(h, "_shelly_ble", _laite())
    assert MAC not in str(r) and MAC not in caplog.text


def _flow(mac, vaihe="bluetooth_confirm", handler="bthome", fid="f1"):
    ":".join(mac[i:i + 2] for i in range(0, 12, 2))
    return {"flow_id": fid, "handler": handler, "step_id": vaihe, "context": {"unique_id": ":".join(mac[i:i + 2] for i in range(0, 12, 2)).upper(), "source": "bluetooth"}}


def test_vain_listan_macin_loyto_hyvaksytaan():
    h, k = _h([], [_flow(MAC, fid="a"), _flow("aabbccddeeff", fid="b")])
    r = _aja(h, "_bthome_hyvaksy", {"macit": [MAC.upper()]})
    assert r == {"lisatty": 1, "salattu": 0, "epaonnistui": 0, "muita_valmis": 1} and k["conf"] == [("a", {})] and h.omat_flowt == set()


def test_salattu_jaa_kayttajalle_eika_hyvaksyta():
    h, k = _h([], [_flow(MAC, vaihe="get_encryption_key")])
    assert _aja(h, "_bthome_hyvaksy", {"macit": [MAC]}) == {"lisatty": 0, "salattu": 1, "epaonnistui": 0} and k["conf"] == []


def test_muu_integraatio_tai_outo_vaihe_ei_kosketa():
    h, k = _h([], [_flow(MAC, handler="shelly"), _flow(MAC, vaihe="joku_muu", fid="x")])
    assert _aja(h, "_bthome_hyvaksy", {"macit": [MAC]}) == {"lisatty": 0, "salattu": 0, "epaonnistui": 0} and k["conf"] == []


def test_epaonnistunut_vahvistus_lasketaan_eika_kaada():
    h, _k = _h([], [_flow(MAC)], konfig={"type": "abort"})
    assert _aja(h, "_bthome_hyvaksy", {"macit": [MAC]})["epaonnistui"] == 1


def test_tyhja_macit_hylataan_eika_hyvaksy_mitaan():
    h, k = _h([], [_flow(MAC)])
    with pytest.raises(hallinta.Hylatty):
        _aja(h, "_bthome_hyvaksy", {"macit": []})
    with pytest.raises(hallinta.Hylatty):
        _aja(h, "_bthome_hyvaksy", {"macit": ["huono", None]})
    assert k["conf"] == []


def test_rekisterointi():
    assert "shelly_ble" in const.HALLINTA_TOIMINNOT and "bthome_hyvaksy" in const.HALLINTA_TOIMINNOT
    assert SB.siisti_mac("E4:B3:23:3F:89:60") == MAC and SB.siisti_mac("e4b3") == ""


# ── 📌 Huonealue Shelly Cloudin huoneesta (Niko 20.12.2026): vain olemassa oleva samanniminen alue, vain alueettomalle laitteelle ──
def test_siisti_huoneet_pudottaa_epakelvot():
    r = SB.siisti_huoneet({MAC.upper(): " Olohuone ", "ei-mac": "Keittiö", "aabbccddeeff": "", "112233445566": "x" * 61, "665544332211": "Rivi\nvaihto", "aa:bb:cc:dd:ee:00": 5})
    assert r == {MAC: "Olohuone"} and SB.siisti_huoneet(None) == {} and SB.siisti_huoneet([MAC]) == {}


def _alue_ymparisto(monkeypatch, laitteet, alueet):
    """laitteet: {entry_id: [laite]}; alueet: nimi → id (async_get_area_by_name, ei luontia)."""
    paivitykset = []
    drm, arm = types.ModuleType("homeassistant.helpers.device_registry"), types.ModuleType("homeassistant.helpers.area_registry")
    dr = N(async_update_device=lambda did, **kw: paivitykset.append((did, kw)))
    drm.async_get = lambda _h: dr
    drm.async_entries_for_config_entry = lambda _r, eid: list(laitteet.get(eid, []))
    luotu = []
    ar = N(async_get_area_by_name=lambda n: N(id=alueet[n.lower()]) if n.lower() in alueet else None, async_create=lambda n: luotu.append(n))
    arm.async_get = lambda _h: ar
    helpers = types.ModuleType("homeassistant.helpers")
    helpers.device_registry, helpers.area_registry = drm, arm
    for nimi, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", helpers),
                    ("homeassistant.helpers.device_registry", drm), ("homeassistant.helpers.area_registry", arm)):
        monkeypatch.setitem(sys.modules, nimi, m)
    return paivitykset, luotu


def _bthome_h(entryt, flowt=(), uusi_entry=None):
    async def conf(flow_id, syote):
        return {"type": "create_entry", "result": N(entry_id=uusi_entry)} if uusi_entry else {"type": "create_entry"}

    ce = N(async_entries=lambda d=None: list(entryt) if d == "bthome" else [], flow=N(async_progress=lambda: list(flowt), async_configure=conf))
    return hallinta.Hallinta(N(config_entries=ce))


def _bt_entry(mac, eid):
    return N(unique_id=":".join(mac[i:i + 2] for i in range(0, 12, 2)).upper(), entry_id=eid)


def _ei_uni(monkeypatch):
    odotukset = []

    async def uni(s):
        odotukset.append(s)

    monkeypatch.setattr("asyncio.sleep", uni)
    return odotukset


def test_alue_asetetaan_vain_juuri_luodulle_laitteelle_olemassa_olevasta_samannimisesta_alueesta(monkeypatch):
    p, luotu = _alue_ymparisto(monkeypatch, {"e1": [N(id="d1", area_id=None)]}, {"olohuone": "alue_olo"})
    odotukset = _ei_uni(monkeypatch)
    h = _bthome_h([_bt_entry(MAC, "e1")], [_flow(MAC, fid="a")], uusi_entry="e1")
    r = _aja(h, "_bthome_hyvaksy", {"macit": [MAC], "huoneet": {MAC: "Olohuone"}})
    assert r["lisatty"] == 1 and r["alue_asetettu"] == 1 and r["alue_ei_loydy"] == 0 and p == [("d1", {"area_id": "alue_olo"})] and luotu == [] and odotukset == [SB.LAITE_ODOTUS_S]


def test_aiemmin_lisattyjen_laitteiden_huoneeseen_ei_koskaan_kosketa(monkeypatch):
    # 🔴 Niko 20.12.2026: huoneet palasivat Shellyn huoneisiin → olemassa oleva laite ei saa huonetta, vaikka aluetta ei olisi asetettu (käyttäjä voi olla tyhjentänyt sen)
    p, luotu = _alue_ymparisto(monkeypatch, {"e1": [N(id="d1", area_id=None)], "e2": [N(id="d2", area_id="vanha")]}, {"olohuone": "a1"})
    h = _bthome_h([_bt_entry(MAC, "e1"), _bt_entry("aabbccddeeff", "e2")])
    r = _aja(h, "_bthome_hyvaksy", {"macit": [MAC, "aabbccddeeff"], "huoneet": {MAC: "Olohuone", "aabbccddeeff": "Olohuone"}})
    assert p == [] and luotu == [] and r == {"lisatty": 0, "salattu": 0, "epaonnistui": 0, "alue_asetettu": 0, "alue_ei_loydy": 0}


def test_uusi_laite_ilman_entry_tunnistetta_ei_saa_aluetta(monkeypatch):
    p, _l = _alue_ymparisto(monkeypatch, {"e1": [N(id="d1", area_id=None)]}, {"olohuone": "a1"})
    _ei_uni(monkeypatch)
    h = _bthome_h([_bt_entry(MAC, "e1")], [_flow(MAC, fid="a")])
    r = _aja(h, "_bthome_hyvaksy", {"macit": [MAC], "huoneet": {MAC: "Olohuone"}})
    assert r["lisatty"] == 1 and p == [] and r.get("alue_asetettu", 0) == 0


def test_uusi_laite_ei_ylikirjoita_asetettua_eika_luo_aluetta(monkeypatch):
    p, luotu = _alue_ymparisto(monkeypatch, {"e1": [N(id="d1", area_id="vanha")], "e2": [N(id="d2", area_id=None)]}, {"olohuone": "a1"})
    _ei_uni(monkeypatch)
    h = _bthome_h([_bt_entry(MAC, "e1"), _bt_entry("aabbccddeeff", "e2")], [_flow(MAC, fid="a"), _flow("aabbccddeeff", fid="b")], uusi_entry="e1")
    r = _aja(h, "_bthome_hyvaksy", {"macit": [MAC, "aabbccddeeff"], "huoneet": {MAC: "Olohuone", "aabbccddeeff": "Sauna"}})
    assert p == [] and luotu == [] and r["alue_asetettu"] == 0


def test_alue_ei_kosketa_ilman_huoneita_ja_vanha_tulosmuoto_sailyy(monkeypatch):
    p, _l = _alue_ymparisto(monkeypatch, {"e1": [N(id="d1", area_id=None)]}, {"olohuone": "a1"})
    h = _bthome_h([_bt_entry(MAC, "e1")])
    assert _aja(h, "_bthome_hyvaksy", {"macit": [MAC]}) == {"lisatty": 0, "salattu": 0, "epaonnistui": 0} and p == []
    assert _aja(h, "_bthome_hyvaksy", {"macit": [MAC], "huoneet": {"roska": 5}}) == {"lisatty": 0, "salattu": 0, "epaonnistui": 0} and p == []


def test_muut_bthome_loydot_lasketaan_mutta_ei_hyvaksyta_eika_vuoda(caplog):
    h, k = _h([], [_flow("aabbccddeeff", fid="a"), _flow("aabbccddee01", vaihe="get_encryption_key", fid="b"), _flow("aabbccddee02", vaihe="get_encryption_key", fid="c"), _flow("aabbccddee03", vaihe="joku_muu", fid="d")])
    r = _aja(h, "_bthome_hyvaksy", {"macit": [MAC]})
    assert r == {"lisatty": 0, "salattu": 0, "epaonnistui": 0, "muita_valmis": 1, "muita_salattu": 2} and k["conf"] == []
    assert "aabbcc" not in str(r) + caplog.text.lower()


def test_ei_muita_loytoja_ei_lisakenttia():
    h, _k = _h([], [_flow(MAC, fid="a")])
    assert "muita_valmis" not in _aja(h, "_bthome_hyvaksy", {"macit": [MAC]})


def test_uusi_laite_ilman_samannimista_aluetta_ei_luo_aluetta_vaan_jaa_ilman_huonetta(monkeypatch):
    p, luotu = _alue_ymparisto(monkeypatch, {"e1": [N(id="d1", area_id=None)]}, {})
    _ei_uni(monkeypatch)
    h = _bthome_h([_bt_entry(MAC, "e1")], [_flow(MAC, fid="a")], uusi_entry="e1")
    r = _aja(h, "_bthome_hyvaksy", {"macit": [MAC], "huoneet": {MAC: "Olohuone"}})
    assert p == [] and luotu == [] and r["alue_asetettu"] == 0 and r["alue_ei_loydy"] == 1
