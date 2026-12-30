"""🌬 Ilmanvaihtokoneen tiedot Valloxin mittarilistasta (Niko 30.12.2026): tiukka lista, ei tunnisteita, ei kutsua koneelle.

Kone on keksitty. Mittarien nimet ovat vallox_websocket_api 6.1.0:n datamallista; aidolla integraatiolla sama on testattu kansiossa tests_ha."""
import json
import pathlib
from types import SimpleNamespace as N

from test_silta import _lataa, const, hallinta

I = _lataa("ilmanvaihtotiedot")
H = _lataa("ilmanvaihtotiedot_ha")
SARJA, UUID, IP = 987654321, "3f2a9c41-77de-4b10-9a55-0c1d2e3f4a5b", "192.0.2.77"


def _mittarit(**muutos):
    """Keksityn koneen mittarilista sellaisena kuin kirjasto sen antaa: lämpötilat °C, muut kokonaislukuja. Mukana tunnisteet, joita ei saa lukea."""
    m = {
        "A_CYC_HOME_AIR_TEMP_TARGET": 17.0, "A_CYC_AWAY_AIR_TEMP_TARGET": 15.0, "A_CYC_BOOST_AIR_TEMP_TARGET": 17.5,
        "A_CYC_HOME_SPEED_SETTING": 55, "A_CYC_AWAY_SPEED_SETTING": 30, "A_CYC_BOOST_SPEED_SETTING": 90,
        "A_CYC_FILTER_CHANGED_YEAR": 26, "A_CYC_FILTER_CHANGED_MONTH": 9, "A_CYC_FILTER_CHANGED_DAY": 14, "A_CYC_FILTER_CHANGE_INTERVAL": 120,
        "A_CYC_BYPASS_LOCKED": 1, "A_CYC_STATE": 0, "A_CYC_BOOST_TIMER": 0, "A_CYC_FIREPLACE_TIMER": 0, "A_CYC_EXTRA_TIMER": 0, "A_CYC_CELL_STATE": 0,
        "A_CYC_SUPP_FAN_SPEED": 1810, "A_CYC_EXTR_FAN_SPEED": 1925, "A_CYC_CO2_VALUE": 640, "A_CYC_EXTRACT_EFFICIENCY": 78,
        "A_CYC_TOTAL_FAULT_COUNT": 3,
        "A_CYC_FAULT_CODE": 9, "A_CYC_FAULT_SEVERITY": 0, "A_CYC_FAULT_FIRST_DATE": 13400, "A_CYC_FAULT_LAST_DATE": 13410, "A_CYC_FAULT_COUNT": 2, "A_CYC_FAULT_ACTIVITY": 1,
        "A_CYC_FAULT_CODE_2": 0, "A_CYC_FAULT_SEVERITY_2": 0, "A_CYC_FAULT_FIRST_DATE_2": 0, "A_CYC_FAULT_LAST_DATE_2": 0, "A_CYC_FAULT_COUNT_2": 0, "A_CYC_FAULT_ACTIVITY_2": 0,
        "A_CYC_FAULT_CODE_3": 11, "A_CYC_FAULT_SEVERITY_3": 1, "A_CYC_FAULT_FIRST_DATE_3": 13000, "A_CYC_FAULT_LAST_DATE_3": 13000, "A_CYC_FAULT_COUNT_3": 1, "A_CYC_FAULT_ACTIVITY_3": 2,
        # 🔴 Nämä ovat koneen mittarilistassa, mutta eivät saa näkyä vastauksessa.
        "A_CYC_SERIAL_NUMBER_MSW": SARJA >> 16, "A_CYC_SERIAL_NUMBER_LSW": SARJA & 0xFFFF, "A_CYC_IP_ADDRESS_1": 0xC000, "A_CYC_IP_ADDRESS_2": 0x024D,
        **{f"A_CYC_UUID{i}": int(UUID.replace("-", "")[4 * i:4 * i + 4], 16) for i in range(8)},
        "A_CYC_TEMP_SUPPLY_AIR": 17.2, "A_CYC_MACHINE_MODEL": 3,
    }
    m.update(muutos)
    return m


ODOTETTU = {
    "tavoite_koti_c": 17.0, "tavoite_poissa_c": 15.0, "tavoite_tehostus_c": 17.5, "nopeus_koti": 55, "nopeus_poissa": 30, "nopeus_tehostus": 90,
    "suodatin_vaihdettu": "2026-09-14", "suodatin_vaihto": "2027-01-12", "ohitus_lukittu": True, "profiili": "home", "kennon_tila": "lammon_talteenotto",
    "viat": [{"koodi": 9, "laji": "filter", "vakavuus": "lieva", "tila": "aktiivinen", "ensin": "2026-12-15", "viimeksi": "2026-12-25", "kerrat": 2},
             {"koodi": 11, "laji": "postheater", "vakavuus": "vakava", "tila": "kuitattu", "ensin": "2025-11-10", "viimeksi": "2025-11-10", "kerrat": 1}],
    "puhaltimet_rpm": {"tulo": 1810, "poisto": 1925}, "co2": 640, "hyotysuhde": 78,
}


def test_kone_poimii_nimetyt_kentat():
    assert I.kone(_mittarit()) == ODOTETTU


def test_ulos_vain_sallitut_kentat_eika_tunnisteita():
    r = I.kone(_mittarit())
    assert set(r) <= I.KENTAT and all(set(v) <= I.VIAN_KENTAT for v in r["viat"])
    teksti = json.dumps(r)
    for kielletty in (str(SARJA), str(SARJA >> 16), UUID, UUID.replace("-", "")[:8], IP, "49152"):
        assert kielletty not in teksti, kielletty
    for avain in I.AVAIMET:                                  # luettavien mittarien lista ei sisällä tunnisteita
        assert not any(x in avain for x in ("SERIAL", "UUID", "IP_ADDRESS", "MAC", "SSID", "CLOUD", "PASSWORD")), avain
    assert I.KENTAT == {"laite", "vastaa", "tavoite_koti_c", "tavoite_poissa_c", "tavoite_tehostus_c", "nopeus_koti", "nopeus_poissa", "nopeus_tehostus",
                        "suodatin_vaihdettu", "suodatin_vaihto", "ohitus_lukittu", "profiili", "kennon_tila", "viat", "puhaltimet_rpm", "co2", "hyotysuhde"}


def test_kone_lukee_vain_nimetyt_mittarit():
    class Vahti(dict):
        luetut = set()

        def get(self, avain, oletus=None):
            self.luetut.add(avain)
            return super().get(avain, oletus)

    v = Vahti(_mittarit())
    I.kone(v)
    assert v.luetut == set(I.AVAIMET) and not any("UUID" in x or "SERIAL" in x for x in v.luetut)


def test_puuttuva_arvo_jaa_pois_ei_nollaa():
    assert I.kone({}) == {}
    assert I.kone(None) == {}
    for kentta, avain in I.LUVUT.items():
        assert kentta not in I.kone(_mittarit(**{avain: None})), kentta
    r = I.kone(_mittarit(A_CYC_SUPP_FAN_SPEED=None))
    assert r["puhaltimet_rpm"] == {"poisto": 1925}
    assert "puhaltimet_rpm" not in I.kone(_mittarit(A_CYC_SUPP_FAN_SPEED=None, A_CYC_EXTR_FAN_SPEED=None))
    assert "ohitus_lukittu" not in I.kone(_mittarit(A_CYC_BYPASS_LOCKED=None)) and I.kone(_mittarit(A_CYC_BYPASS_LOCKED=0))["ohitus_lukittu"] is False
    assert "kennon_tila" not in I.kone(_mittarit(A_CYC_CELL_STATE=7)) and "profiili" not in I.kone(_mittarit(A_CYC_STATE=None))
    assert I.kone(_mittarit(A_CYC_SUPP_FAN_SPEED=0))["puhaltimet_rpm"]["tulo"] == 0          # pysähtynyt puhallin on tieto, ei puuttuva arvo
    assert I.kone(_mittarit(A_CYC_EXTRACT_EFFICIENCY=0))["hyotysuhde"] == 0


def test_mahdoton_arvo_jaa_pois():
    assert "co2" not in I.kone(_mittarit(A_CYC_CO2_VALUE=0))                                 # 0 ppm = anturia ei ole
    assert "tavoite_koti_c" not in I.kone(_mittarit(A_CYC_HOME_AIR_TEMP_TARGET=382.2))       # 65535 → °C: ei asetus
    assert "nopeus_koti" not in I.kone(_mittarit(A_CYC_HOME_SPEED_SETTING=255))
    assert "hyotysuhde" not in I.kone(_mittarit(A_CYC_EXTRACT_EFFICIENCY=True)) and "co2" not in I.kone(_mittarit(A_CYC_CO2_VALUE="640"))
    assert "puhaltimet_rpm" not in I.kone(_mittarit(A_CYC_SUPP_FAN_SPEED=float("nan"), A_CYC_EXTR_FAN_SPEED=-5))


def test_suodattimen_paivat():
    r = I.kone(_mittarit(A_CYC_FILTER_CHANGE_INTERVAL=None))
    assert r["suodatin_vaihdettu"] == "2026-09-14" and "suodatin_vaihto" not in r            # ilman väliä ei arvata seuraavaa vaihtoa
    for muutos in ({"A_CYC_FILTER_CHANGED_MONTH": 13}, {"A_CYC_FILTER_CHANGED_DAY": 0}, {"A_CYC_FILTER_CHANGED_YEAR": None}, {"A_CYC_FILTER_CHANGED_YEAR": 0}):
        r = I.kone(_mittarit(**muutos))
        assert "suodatin_vaihdettu" not in r and "suodatin_vaihto" not in r, muutos


def test_profiili_ajastin_voittaa_perustilan():
    assert I.kone(_mittarit(A_CYC_STATE=1))["profiili"] == "away" and I.kone(_mittarit(A_CYC_STATE=2))["profiili"] == "auto"
    assert I.kone(_mittarit(A_CYC_STATE=1, A_CYC_BOOST_TIMER=20))["profiili"] == "boost"
    assert I.kone(_mittarit(A_CYC_FIREPLACE_TIMER=5))["profiili"] == "fireplace" and I.kone(_mittarit(A_CYC_EXTRA_TIMER=65535))["profiili"] == "extra"
    assert set(I.PROFIILIT.values()) | {n for n, _ in I.AJASTIMET} == set(hallinta.Hallinta.VALLOX_PROFIILIT)   # samat nimet kuin ilmanvaihto_profiili


def test_vikalista():
    assert "viat" not in I.kone(_mittarit(A_CYC_TOTAL_FAULT_COUNT=None))                     # ei vikalistaa: eri asia kuin tyhjä lista
    assert I.kone(_mittarit(A_CYC_TOTAL_FAULT_COUNT=0))["viat"] == []
    assert [v["koodi"] for v in I.kone(_mittarit(A_CYC_TOTAL_FAULT_COUNT=1))["viat"]] == [9]
    r = I.kone(_mittarit(A_CYC_FAULT_CODE=77, A_CYC_FAULT_SEVERITY=5, A_CYC_FAULT_FIRST_DATE=0, A_CYC_FAULT_COUNT=0))["viat"][0]
    assert r == {"koodi": 77, "tila": "aktiivinen", "viimeksi": "2026-12-25"}                 # tuntematon koodi: ei lajia, ei arvattua vakavuutta
    assert len(I.kone(_mittarit(A_CYC_TOTAL_FAULT_COUNT=500, **{f"A_CYC_FAULT_CODE_{n}": 1 for n in range(2, 60)}))["viat"]) == I.VIKOJA
    assert len(I.VIKALAJIT) == 25 and I.VIKALAJIT[9] == "filter"


class _Asiakas:
    def __getattr__(self, nimi):
        raise AssertionError(f"kutsu koneelle: {nimi}")


class _Data:
    """Kuten kirjaston MetricData: get + ominaisuuksia, joita ei saa lukea."""

    def __init__(self, m):
        self._m, self.luetut = m, []

    def get(self, avain, oletus=None):
        self.luetut.append(avain)
        x = self._m.get(avain)
        return x if x is not None else oletus

    def __getattr__(self, nimi):
        raise AssertionError(f"luettu muuta kuin nimetty mittari: {nimi}")


class _Koordinaattori:
    def __init__(self, m, onnistui=True):
        self.data, self.last_update_success, self.client = (None if m is None else _Data(m)), onnistui, _Asiakas()

    def __getattr__(self, nimi):
        raise AssertionError(f"koordinaattorin kutsu: {nimi}")


def _hass(*koordinaattorit, **lisa):
    merkinnat = [N(entry_id=f"m{i}", runtime_data=k, disabled_by=None, **lisa) for i, k in enumerate(koordinaattorit)]
    return N(config_entries=N(async_entries=lambda d: merkinnat if d == "vallox" else []))


def test_ha_lukee_muistista_eika_kutsu_konetta():
    k = _Koordinaattori(_mittarit())
    r = H.hae(_hass(k))
    assert r == {"muoto": 1, "koneet": [{**ODOTETTU, "vastaa": True}]}
    assert set(k.data.luetut) == set(I.AVAIMET)
    assert UUID not in json.dumps(r) and str(SARJA) not in json.dumps(r) and set(r["koneet"][0]) <= I.KENTAT


def test_ha_ei_valloxia_tyhja_lista():
    assert H.hae(N(config_entries=N(async_entries=lambda d: []))) == {"muoto": 1, "koneet": []}
    assert H.hae(N()) == {"muoto": 1, "koneet": []}
    assert H.hae(N(config_entries=N(async_entries=lambda d: [N(entry_id="x", runtime_data=_Koordinaattori(_mittarit()), disabled_by="user")]))) == {"muoto": 1, "koneet": []}


def test_ha_kone_ei_vastaa_ei_vanhoja_lukuja():
    assert H.hae(_hass(_Koordinaattori(_mittarit(), onnistui=False))) == {"muoto": 1, "koneet": [{"vastaa": False}]}   # muistissa on vanha vastaus: sitä ei lähetetä
    assert H.hae(_hass(_Koordinaattori(None)))["koneet"] == [{"vastaa": False}]
    assert H.hae(_hass(None))["koneet"] == [{"vastaa": False}]                                # integraatio ei ole käynnissä
    assert H.hae(_hass(N(data={"A_CYC_CO2_VALUE": 640})))["koneet"] == [{"vastaa": False}]     # rakenne muuttui: ei virhettä, ei arvausta
    assert H.hae(_hass(_Koordinaattori(_mittarit()), state=N(value="setup_retry")))["koneet"] == [{"vastaa": False}]
    assert H.hae(_hass(_Koordinaattori(_mittarit()), state=N(value="loaded")))["koneet"][0]["vastaa"] is True
    kaksi = H.hae(_hass(_Koordinaattori(_mittarit(), onnistui=False), _Koordinaattori(_mittarit(A_CYC_CO2_VALUE=500))))["koneet"]
    assert kaksi[0] == {"vastaa": False} and kaksi[1]["co2"] == 500


def test_hallintatoiminto_vain_luku_ja_vain_omistaja():
    import asyncio
    import pytest

    h = hallinta.Hallinta(_hass(_Koordinaattori(_mittarit())))
    h.jaettu = None
    r = asyncio.run(h._ilmanvaihto_tiedot({}))["ilmanvaihto_tiedot"]
    assert r["muoto"] == 1 and r["koneet"][0]["nopeus_koti"] == 55
    h.jaettu = lambda _e: True
    with pytest.raises(hallinta.Hylatty, match="vain_omistaja"):
        asyncio.run(h._ilmanvaihto_tiedot({}))
    assert "ilmanvaihto_tiedot" in const.HALLINTA_TOIMINNOT and "ilmanvaihto_tiedot" in _lataa("rinnakkain").LUKUTOIMINNOT
    assert const.HALLINTA_VERSIO == 138          # 🔴 numero ei nouse: 139 ja 141 ovat varattuja
    ha = pathlib.Path(H.__file__).read_text(encoding="utf-8")
    lahde = ha + pathlib.Path(I.__file__).read_text(encoding="utf-8")
    for kielletty in ("async_refresh", "async_request_refresh", "fetch_metric", "fetch_raw", "set_values", "set_profile", "set_fan_speed", "set_temperature",
                      "resolve_alarm", "async_call", "async_update_entry", "aiohttp", "websockets"):
        assert kielletty not in lahde, kielletty
    for kielletty in ("client", ".uuid", ".info", ".items", ".model", ".sw_version", "identifiers", "CONF_HOST", "host"):   # HA-kerros: vain data.get(nimetty mittari)
        assert kielletty not in ha.replace("asiakasolion", ""), kielletty
