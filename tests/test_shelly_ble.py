"""📌 Shelly BLU (HALLINTA 94): skanneri päälle yksi laite kerrallaan ja vain kodin Shelly-laitteiden bthome-löytöjen hyväksyntä."""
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
    assert r == {"lisatty": 1, "salattu": 0, "epaonnistui": 0} and k["conf"] == [("a", {})] and h.omat_flowt == set()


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
