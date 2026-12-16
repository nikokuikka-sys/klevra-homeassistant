"""🧺 #475 (Niko 16.12.2026): kodinkoneen kulutusarvio käynnin perusteella, kun kone ei raportoi energiaa.
Nikon ConnectLife-pesukone ja -kuivausrumpu: «Device status: Running» / «Appliance status: Running», «Daily energy 0,00 kWh»."""
import asyncio
import importlib.util
import pathlib
import types

from test_silta import hallinta

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("laskenta_kone", JUURI / "laskenta.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

PESUKONE = "sensor.pyykinpesukone_device_status"
KUIVAIN = "sensor.kuivausrumpu_appliance_status"
TEHO = "sensor.pyykinpesukone_daily_energy"


def test_kaynnissa_tilat_kirjainkoosta_riippumatta():
    for t in ("Running", "running", "RUN", "Washing", "Drying", "Rinse", "Spin", "In_progress", "käynnissä"):
        assert L.arvioi_teho(t, 500, domain="sensor") == 500.0, t


def test_muut_tilat_ovat_nolla_eika_keksita_kulutusta():
    for t in ("Idle", "Off", "Standby", "Finished", "End", "Pause", "Paused", "Delay", "Not active", "unavailable", "unknown", "", None):
        assert L.arvioi_teho(t, 500, domain="sensor") == 0.0, t


def test_sensor_ei_kayta_valojen_paalla_tiloja():
    """🔴 «on», «heat», «auto» ovat päällä muille, mutta tila-anturin tekstinä niitä ei tulkita koneen käynniksi."""
    for t in ("on", "heat", "auto", "eco"):
        assert L.arvioi_teho(t, 500, domain="sensor") == 0.0, t
    assert L.arvioi_teho("on", 500, domain="switch") == 500.0


def test_simulaatio_pesu_2_h_500_w_on_1_kwh():
    """Pesukone: 5 min odotus, 2 h käynnissä, 10 min tauko, valmis. Arvio kertyy vain käynnistä: 500 W × 2 h = 1,0 kWh."""
    jakso = [("Idle", 300), ("Running", 3600), ("Pause", 600), ("Running", 3600), ("Finished", 1800)]
    kwh = sum(L.kertyma_kwh(L.arvioi_teho(t, 500, domain="sensor"), s) for t, s in jakso)
    assert abs(kwh - 1.0) < 1e-9


def test_onko_konetila_erottaa_mittarin():
    assert L.onko_konetila("Running", {"friendly_name": "Device status"})
    assert not L.onko_konetila("0.00", {"unit_of_measurement": "kWh", "device_class": "energy"})
    assert not L.onko_konetila("111", {"unit_of_measurement": "min"})
    assert not L.onko_konetila("90", {})                       # numeroarvo ilman yksikköä
    assert not L.onko_konetila("Running", {"device_class": "timestamp"})


def _h():
    tilat = {PESUKONE: types.SimpleNamespace(state="Running", attributes={"friendly_name": "Pyykinpesukone Device status"}),
             TEHO: types.SimpleNamespace(state="0.00", attributes={"unit_of_measurement": "kWh", "device_class": "energy"}),
             KUIVAIN: types.SimpleNamespace(state="Running", attributes={})}
    hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_update_entry=lambda e, options: None),
        loop=types.SimpleNamespace(call_later=lambda s, f: None),
        states=types.SimpleNamespace(get=lambda e: tilat.get(e)),
    )
    h = hallinta.Hallinta(hass)
    h.entry = types.SimpleNamespace(options={})
    h.jaettu = None
    return h


def test_teho_aseta_hyvaksyy_kodinkoneen_tila_anturin():
    h = _h()
    r = asyncio.run(h._teho_aseta({"entity_id": PESUKONE, "teho_w": 500}))
    assert r["entity_id"] == PESUKONE and r["teho_w"] == 500.0
    assert asyncio.run(h._teho_aseta({"entity_id": KUIVAIN, "teho_w": 600}))["teho_w"] == 600.0


def test_teho_aseta_hylkaa_mittarianturin():
    h = _h()
    try:
        asyncio.run(h._teho_aseta({"entity_id": TEHO, "teho_w": 500}))
        assert False
    except hallinta.Hylatty as e:
        assert str(e) == "teho_laji_ei_kelpaa"
