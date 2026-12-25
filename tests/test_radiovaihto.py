"""Zigbee-radion vaihto (1.53.0, hallinta 31) ilman Home Assistantia: ZHA:n options flow korvataan testikappaleella,
joka käy läpi samat vaiheet kuin HA:n oma «Migrate to a new adapter» (homeassistant/components/zha/config_flow.py)."""
import asyncio
import importlib.util
import pathlib
import sys
import types

import pytest

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
paketti = sys.modules.setdefault("klevra", types.ModuleType("klevra"))
paketti.__path__ = [str(POLKU)]
spec = importlib.util.spec_from_file_location("klevra.radiovaihto", POLKU / "radiovaihto.py")
R = importlib.util.module_from_spec(spec)
sys.modules["klevra.radiovaihto"] = R
spec.loader.exec_module(R)
R.ODOTUS_S = 0

VANHA = "socket://192.168.1.20:6638"
UUSI = "socket://192.168.1.31:6638"


class _Merkinta:
    entry_id, source = "zha1", "user"


class _Flow:
    """HA:n ZHA-siirron vaiheet. `vanha_vastaa=False` → nollaus epäonnistuu (plug_in_old_radio), `ezsp` → IEEE-vahvistus."""

    def __init__(self, vanha_vastaa=True, ezsp=False, tunnistus=True, uusi_vastaa=True):
        self.vanha_vastaa, self.ezsp, self.tunnistus, self.uusi_vastaa = vanha_vastaa, ezsp, tunnistus, uusi_vastaa
        self.syotteet = []
        self.keskeytetty = False
        self.tila = "init"
        self.ieee = False

    def _form(self, step, errors=None):
        return {"type": "form", "step_id": step, "flow_id": "f1", "errors": errors}

    def _menu(self, step, opts):
        return {"type": "menu", "step_id": step, "flow_id": "f1", "menu_options": opts}

    async def async_init(self, entry_id):
        assert entry_id == "zha1"
        return self._form("init")

    async def async_configure(self, fid, syote=None):
        self.syotteet.append((self.tila, syote))
        t = self.tila
        if t == "init":
            self.tila = "prompt"
            return self._menu("prompt_migrate_or_reconfigure", ["intent_reconfigure", "intent_migrate"])
        if t == "prompt":
            assert syote == {"next_step_id": "intent_migrate"}
            self.tila = "portti"
            return self._form("choose_serial_port")
        if t == "portti":
            assert syote == {"path": UUSI}
            if not self.tunnistus:
                self.tila = "tyyppi"
                return self._form("manual_pick_radio_type")
            self.tila = "strategia"
            return self._menu("choose_migration_strategy", ["migration_strategy_recommended", "migration_strategy_advanced"])
        if t == "tyyppi":
            self.tila = "asetukset"
            return self._form("manual_port_config")
        if t == "asetukset":
            assert syote["path"] == UUSI and syote["flow_control"] == "none"
            self.tila = "strategia"
            return self._menu("choose_migration_strategy", ["migration_strategy_recommended", "migration_strategy_advanced"])
        if t == "strategia":
            assert syote == {"next_step_id": "migration_strategy_recommended"}
            self.tila = "nollaus"
            return {"type": "progress", "step_id": "maybe_reset_old_radio", "flow_id": "f1"}
        if t == "nollaus":
            if not self.vanha_vastaa:
                self.tila = "vanha_irti"
                return self._menu("plug_in_old_radio", ["retry_old_radio", "skip_reset_old_radio"])
            self.tila = "palautus"
            return {"type": "progress_done", "step_id": "maybe_reset_old_radio", "flow_id": "f1"}
        if t == "vanha_irti":
            assert syote == {"next_step_id": "skip_reset_old_radio"}
            self.tila = "palautus"
            return {"type": "progress", "step_id": "restore_backup", "flow_id": "f1"}
        if t == "palautus":
            if not self.uusi_vastaa:
                self.tila = "uusi_irti"
                return self._form("plug_in_new_radio")
            if self.ezsp and not self.ieee:
                self.tila = "ieee"
                return self._form("confirm_ezsp_ieee_overwrite")
            self.tila = "valmis"
            return {"type": "abort", "reason": "reconfigure_successful", "flow_id": "f1"}
        if t == "ieee":
            assert syote == {"overwrite_coordinator_ieee": True}
            self.ieee = True
            self.tila = "palautus"
            return {"type": "progress", "step_id": "restore_backup", "flow_id": "f1"}
        raise AssertionError(t)

    def async_abort(self, fid):
        self.keskeytetty = True


class _Hass:
    def __init__(self, flow, merkinnat=1):
        self.config_entries = types.SimpleNamespace(
            options=flow, async_entries=lambda d: [_Merkinta()] * merkinnat if d == "zha" else [])

    def async_create_task(self, koro):
        return asyncio.get_event_loop().create_task(koro)


async def _odota():
    for _ in range(200):
        if R.tila().get("vaihe") in ("valmis", "virhe"):
            return R.tila()
        await asyncio.sleep(0)
    raise AssertionError(R.tila())


@pytest.fixture(autouse=True)
def _kopio(monkeypatch):
    """Varmuuskopio testataan aidolla ZHA:lla: tests_ha/test_radiovaihto_aito.py."""
    async def kopio(_hass, _polut):
        return True
    monkeypatch.setattr(R, "varmuuskopioi", kopio)


def _aja(flow, polku=UUSI, polut=(VANHA,), merkinnat=1, kokeet=()):
    kokeet = list(kokeet)

    async def koe():
        return kokeet.pop(0) if kokeet else True

    async def k():
        R._tehtava = None
        alku = await R.aloita(_Hass(flow, merkinnat), polku, "EZSP = Silicon Labs EmberZNet protocol", 115200, list(polut), koe)
        if alku.get("tila") != "aloitettu":
            return alku, None
        return alku, await _odota()
    return asyncio.run(k())


def test_suositeltu_siirto_vanha_nollataan():
    f = _Flow()
    alku, t = _aja(f)
    assert alku == {"tila": "aloitettu", "polku": UUSI, "vanha": VANHA}
    assert t["valmis"] is True and t["vanha_nollaamatta"] is False
    assert ("init", {}) in f.syotteet and not f.keskeytetty


def test_ezsp_ieee_hyvaksytaan_kerran():
    f = _Flow(ezsp=True)
    _, t = _aja(f)
    assert t["valmis"] and f.ieee and ("ieee", {"overwrite_coordinator_ieee": True}) in f.syotteet


def test_vanha_ei_vastaa_jatketaan_ja_kerrotaan():
    _, t = _aja(_Flow(vanha_vastaa=False))
    assert t["valmis"] and t["vanha_nollaamatta"] is True


def test_tunnistus_epaonnistuu_kasin_tyyppi():
    f = _Flow(tunnistus=False)
    _, t = _aja(f)
    assert t["valmis"] and ("tyyppi", {"radio_type": "EZSP = Silicon Labs EmberZNet protocol"}) in f.syotteet


def test_uusi_ei_vastaa_keskeytetaan():
    f = _Flow(uusi_vastaa=False)
    _, t = _aja(f)
    assert t["vaihe"] == "virhe" and t["virhe"] == "radio_uusi_ei_vastaa" and f.keskeytetty


def test_uusi_ei_ole_zigbee_vanhaa_ei_nollata():
    for kokeet, aloitettiin in (([False], False), ([True, False], True)):          # ennen siirtoa ja juuri ennen nollausta
        f = _Flow()
        _alku, t = _aja(f, kokeet=kokeet)
        assert t["virhe"] == "radio_uusi_ei_zigbee" and f.keskeytetty is aloitettiin
        assert not any(v == {"next_step_id": "migration_strategy_recommended"} for _t, v in f.syotteet)


def test_sama_laite_ja_ei_verkkoa_hylataan():
    with pytest.raises(R.RadioVirhe, match="radio_sama_laite"):
        _aja(_Flow(), polku="socket://192.168.1.20:7638")
    with pytest.raises(R.RadioVirhe, match="zha_ei_verkkoa"):
        _aja(_Flow(), polut=())
    alku, _ = _aja(_Flow(), polku=VANHA)
    assert alku["tila"] == "valmiina"


def test_ehdotus_vain_toisen_laitteen_yksi_vapaa_zigbee():
    radiot = [{"host": "192.168.1.20", "portti": 6638, "tila": "zha_kayttaa"},
              {"host": "192.168.1.20", "portti": 7638, "tila": "zigbee"},
              {"host": "192.168.1.31", "portti": 6638, "tila": "zigbee"},
              {"host": "192.168.1.31", "portti": 7638, "tila": "ei_zigbee"}]
    assert R.ehdotus(radiot, [VANHA])["host"] == "192.168.1.31"
    assert R.ehdotus(radiot, []) is None
    kaksi = radiot + [{"host": "192.168.1.40", "portti": 6638, "tila": "zigbee"}]
    assert R.ehdotus(kaksi, [VANHA]) is None


def test_usb_tikut_slzb07_mukaan_zwave_pois():
    portit = {"/dev/serial/by-id/usb-SMLIGHT_SLZB-07Mg24_ab12-if00-port0": "SMLIGHT SLZB-07Mg24",
              "/dev/serial/by-id/usb-Zooz_800_Z-Wave_Stick-if00": "800 Z-Wave Stick - Zooz",
              "/dev/serial/by-id/usb-Silicon_Labs_CP2102N_x-if00-port0": "Silicon Labs CP2102N USB to UART",
              "/dev/serial/by-id/usb-Logitech_Receiver-if00": "Logitech USB Receiver",
              "/dev/ttyUSB9": "Sonoff Zigbee 3.0",
              "/dev/serial/by-id/usb-Silicon_Labs_CP210x_ZST10-if00-port0": "Zooz ZST10 700 Z-Wave Stick (CP210x)"}
    z = R.zigbee_usb(portit, {"/dev/ttyUSB9"})
    assert "/dev/serial/by-id/usb-SMLIGHT_SLZB-07Mg24_ab12-if00-port0" in z
    assert "/dev/serial/by-id/usb-Silicon_Labs_CP2102N_x-if00-port0" in z
    assert not any("Zooz" in p or "Logitech" in p or "ZST10" in p for p in z) and "/dev/ttyUSB9" not in z


def test_usb_tikulle_siirto_verkkoradiosta():
    global UUSI
    vanha_uusi = UUSI
    UUSI = "/dev/serial/by-id/usb-SMLIGHT_SLZB-07Mg24_ab12-if00-port0"
    try:
        f = _Flow()
        alku, t = _aja(f, polku=UUSI)
        assert alku["tila"] == "aloitettu" and t["valmis"]
    finally:
        UUSI = vanha_uusi
    radiot = [{"host": "192.168.1.20", "portti": 6638, "tila": "zha_kayttaa"},
              {"host": None, "polku": "/dev/serial/by-id/usb-SMLIGHT", "usb": True, "tila": "zigbee"}]
    assert R.ehdotus(radiot, [VANHA])["usb"] is True


def test_usb_tikusta_toiseen_ei_ole_sama_laite():
    async def koe():
        return True

    async def k():
        R._tehtava = None
        return await R.aloita(_Hass(_Flow()), "/dev/serial/by-id/usb-SMLIGHT_uusi", "x", 115200, ["/dev/serial/by-id/usb-Sonoff_vanha"], koe)
    assert asyncio.run(k())["tila"] == "aloitettu"
    R._tehtava = None
