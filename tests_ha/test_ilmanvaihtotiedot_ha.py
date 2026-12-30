"""🌬 ilmanvaihto_tiedot oikealla HA-ytimellä ja AIDOLLA vallox-integraatiolla (Niko 30.12.2026). Kone on keksitty: vain verkkohaku on korvattu.

Kirjaston oma MetricData ja integraation oma koordinaattori ovat aitoja, joten testi huomaa, jos jompikumpi muuttuu.
Vaatii kirjaston vallox-websocket-api (tests_ha/vaatimukset.txt); ilman sitä testi ohitetaan."""
import json
from importlib.resources import files
from unittest.mock import patch

import pytest

vx = pytest.importorskip("vallox_websocket_api")

from homeassistant.helpers import device_registry as dr  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from custom_components.klevra import ilmanvaihtotiedot as I, ilmanvaihtotiedot_ha as H  # noqa: E402
from custom_components.klevra.hallinta import Hallinta, Hylatty  # noqa: E402

OSOITE, UUID, SARJA = "192.0.2.77", "3f2a9c41-77de-4b10-9a55-0c1d2e3f4a5b", 987654321
MALLI = json.loads(files("vallox_websocket_api.data").joinpath("2.0.22.json").read_text())["VlxDevConstants"]


def _mittarit():
    """Koneen koko mittarilista kirjaston datamallin nimillä (kaikki nollia) + keksityn koneen arvot ja tunnisteet."""
    m = {k: 0 for k in MALLI if k.startswith("A_")}
    m.update({k: 20.0 for k in m if k.startswith("A_CYC_TEMP_")})
    m.update({
        "A_CYC_HOME_AIR_TEMP_TARGET": 17.0, "A_CYC_AWAY_AIR_TEMP_TARGET": 15.0, "A_CYC_BOOST_AIR_TEMP_TARGET": 17.5,
        "A_CYC_HOME_SPEED_SETTING": 55, "A_CYC_AWAY_SPEED_SETTING": 30, "A_CYC_BOOST_SPEED_SETTING": 90,
        "A_CYC_FILTER_CHANGED_YEAR": 26, "A_CYC_FILTER_CHANGED_MONTH": 9, "A_CYC_FILTER_CHANGED_DAY": 14, "A_CYC_FILTER_CHANGE_INTERVAL": 120,
        "A_CYC_BYPASS_LOCKED": 1, "A_CYC_STATE": 0, "A_CYC_CELL_STATE": 3, "A_CYC_SUPP_FAN_SPEED": 1810, "A_CYC_EXTR_FAN_SPEED": 1925,
        "A_CYC_CO2_VALUE": 640, "A_CYC_EXTRACT_EFFICIENCY": 78, "A_CYC_MACHINE_MODEL": 3,
        "A_CYC_TOTAL_FAULT_COUNT": 2,
        "A_CYC_FAULT_CODE": 9, "A_CYC_FAULT_SEVERITY": 0, "A_CYC_FAULT_FIRST_DATE": 13400, "A_CYC_FAULT_LAST_DATE": 13410, "A_CYC_FAULT_COUNT": 2, "A_CYC_FAULT_ACTIVITY": 1,
        "A_CYC_FAULT_CODE_2": 11, "A_CYC_FAULT_SEVERITY_2": 1, "A_CYC_FAULT_FIRST_DATE_2": 13000, "A_CYC_FAULT_LAST_DATE_2": 13000, "A_CYC_FAULT_COUNT_2": 1, "A_CYC_FAULT_ACTIVITY_2": 0,
        "A_CYC_SERIAL_NUMBER_MSW": SARJA >> 16, "A_CYC_SERIAL_NUMBER_LSW": SARJA & 0xFFFF, "A_CYC_IP_ADDRESS_1": 0xC000, "A_CYC_IP_ADDRESS_2": 0x024D,
        **{f"A_CYC_UUID{i}": int(UUID.replace("-", "")[4 * i:4 * i + 4], 16) for i in range(8)},
    })
    return m


class Kone:
    """Keksitty kone verkkohaun tilalla. `haut` = montako kertaa konetta on kysytty, `kirjoitukset` = mitä siihen on yritetty kirjoittaa."""

    def __init__(self):
        self.mittarit, self.haut, self.kirjoitukset, self.vastaa = _mittarit(), 0, [], True

    async def fetch_metrics(self, *_a, **_k):
        self.haut += 1
        if not self.vastaa:
            raise vx.ValloxApiException("kone ei vastaa")
        return dict(self.mittarit)

    async def set_values(self, arvot):
        self.kirjoitukset.append(arvot)


@pytest.fixture
async def vallox(hass):
    kone = Kone()
    with patch("vallox_websocket_api.client.Client.fetch_metrics", lambda _s, *a, **k: kone.fetch_metrics()), \
            patch("vallox_websocket_api.client.Client.set_values", lambda _s, arvot: kone.set_values(arvot)):
        e = MockConfigEntry(domain="vallox", data={"host": OSOITE, "name": "Vallox"}, title="Keksitty koti")
        e.add_to_hass(hass)
        assert await hass.config_entries.async_setup(e.entry_id)
        await hass.async_block_till_done()
        kone.merkinta = e
        yield kone
        if hass.config_entries.async_get_entry(e.entry_id) is not None:
            await hass.config_entries.async_unload(e.entry_id)
            await hass.async_block_till_done()


def _laite(hass, kone):
    """Integraation itse luoma laite: tunnisteena koneen UUID, jota vastaus ei saa sisältää."""
    (laite,) = dr.async_entries_for_config_entry(dr.async_get(hass), kone.merkinta.entry_id)
    assert laite.identifiers == {("vallox", UUID)}
    return laite


ODOTETTU = {
    "vastaa": True, "tavoite_koti_c": 17.0, "tavoite_poissa_c": 15.0, "tavoite_tehostus_c": 17.5, "nopeus_koti": 55, "nopeus_poissa": 30, "nopeus_tehostus": 90,
    "suodatin_vaihdettu": "2026-09-14", "suodatin_vaihto": "2027-01-12", "ohitus_lukittu": True, "profiili": "home", "kennon_tila": "sulatus",
    "viat": [{"koodi": 9, "laji": "filter", "vakavuus": "lieva", "tila": "aktiivinen", "ensin": "2026-12-15", "viimeksi": "2026-12-25", "kerrat": 2},
             {"koodi": 11, "laji": "postheater", "vakavuus": "vakava", "tila": "passiivinen", "ensin": "2025-11-10", "viimeksi": "2025-11-10", "kerrat": 1}],
    "puhaltimet_rpm": {"tulo": 1810, "poisto": 1925}, "co2": 640, "hyotysuhde": 78,
}


async def test_tiedot_integraation_muistista_ilman_kutsua_koneelle(hass, vallox):
    laite = _laite(hass, vallox)
    haut = vallox.haut
    assert haut >= 1
    ok, r = await Hallinta(hass).suorita("ilmanvaihto_tiedot", {})
    assert ok and r == {"ilmanvaihto_tiedot": {"muoto": 1, "koneet": [{"laite": laite.id, **ODOTETTU}]}}
    assert vallox.haut == haut and vallox.kirjoitukset == []            # 🔴 ei yhtään hakua eikä kirjoitusta koneelle
    teksti = json.dumps(r)
    for kielletty in (UUID, UUID.replace("-", ""), OSOITE, str(SARJA), str(SARJA >> 16), "Keksitty koti", vallox.merkinta.entry_id):
        assert kielletty not in teksti, kielletty
    assert set(r["ilmanvaihto_tiedot"]["koneet"][0]) <= I.KENTAT


async def test_samat_arvot_kuin_kirjasto_ja_integraatio_antavat(hass, vallox):
    data = vallox.merkinta.runtime_data.data
    r = H.hae(hass)["koneet"][0]
    assert r["suodatin_vaihdettu"] == data.filter_change_date.isoformat() and r["suodatin_vaihto"] == data.next_filter_change_date.isoformat()
    assert r["profiili"] == {v: k for k, v in __import__("homeassistant.components.vallox.const", fromlist=["x"]).I18N_KEY_TO_VALLOX_PROFILE.items()}[data.profile]
    viat = data.get_alarms(skip_solved=False)
    assert [(v["koodi"], v["ensin"], v["viimeksi"], v["kerrat"]) for v in r["viat"]] == [(a.code, a.first_date.isoformat(), a.last_date.isoformat(), a.count) for a in viat]
    assert [v["vakavuus"] for v in r["viat"]] == [{"MILD": "lieva", "SEVERE": "vakava"}[a.severity.name] for a in viat]
    assert [v["tila"] for v in r["viat"]] == [{"PASSIVE": "passiivinen", "ACTIVE": "aktiivinen", "SOLVED": "kuitattu"}[a.activity.name] for a in viat]
    # Sama luku kuin integraation omissa entiteeteissä (ne, jotka ovat oletuksena käytössä).
    assert float(hass.states.get("number.vallox_supply_air_temperature_home").state) == r["tavoite_koti_c"]
    assert hass.states.get("switch.vallox_bypass_locked").state == "on"
    assert hass.states.get("sensor.vallox_cell_state").state == "Defrosting"


def test_mittarien_nimet_ja_vikalajit_ovat_kirjaston():
    from vallox_websocket_api.data.constants import ALARM_MESSAGES

    assert [(x["key"] or "alarm_")[len("alarm_"):] or None for x in ALARM_MESSAGES] == list(I.VIKALAJIT)
    for versio in ("2.0.16.json", "2.0.22.json"):
        malli = json.loads(files("vallox_websocket_api.data").joinpath(versio).read_text())["VlxDevConstants"]
        assert not [a for a in I.AVAIMET if a not in malli], versio
    assert I.VIAN_PAIVA_0 == vx.vallox._get_alarm_date(0)


async def test_kone_ei_vastaa_ei_vanhoja_lukuja(hass, vallox):
    laite = _laite(hass, vallox)
    vallox.vastaa = False
    await vallox.merkinta.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert vallox.merkinta.runtime_data.data is not None                # integraation muistissa on yhä vanha vastaus
    haut = vallox.haut
    assert H.hae(hass) == {"muoto": 1, "koneet": [{"laite": laite.id, "vastaa": False}]}
    assert vallox.haut == haut                                          # ei uutta yritystä koneelle
    vallox.vastaa = True
    await vallox.merkinta.runtime_data.async_refresh()
    assert H.hae(hass)["koneet"][0]["co2"] == 640


async def test_purettu_integraatio_ja_ei_valloxia(hass, vallox):
    assert await hass.config_entries.async_unload(vallox.merkinta.entry_id)
    await hass.async_block_till_done()
    r = H.hae(hass)["koneet"]
    assert len(r) == 1 and r[0]["vastaa"] is False and set(r[0]) == {"laite", "vastaa"}
    assert await hass.config_entries.async_remove(vallox.merkinta.entry_id)
    await hass.async_block_till_done()
    assert H.hae(hass) == {"muoto": 1, "koneet": []}


async def test_vain_omistajan_koko_koti(hass, vallox):
    h = Hallinta(hass)
    h.jaettu = lambda _e: True
    with pytest.raises(Hylatty, match="vain_omistaja"):
        await h._ilmanvaihto_tiedot({})
    ok, r = await h.suorita("ilmanvaihto_tiedot", {})
    assert not ok and "640" not in json.dumps(r)
