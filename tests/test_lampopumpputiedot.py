"""♨️ Lämpöpumpun tiedot ViCaren ominaisuuslistasta (Niko 30.12.2026, koti B hätäkäytössä): tiukka lista, ei tunnisteita, ei pilvikutsua.

Aineisto: PyViCaren Vitocal 222-S -vastausnäytteen ote (tests/aineisto/vicare_222s_ote.json), johon testi lisää keksityt sarjanumerot, viat ja hätäkäytön."""
import copy
import json
import pathlib
from datetime import datetime, timedelta
from types import SimpleNamespace as N

from test_silta import _lataa, const, hallinta

L = _lataa("lampopumpputiedot")
H = _lataa("lampopumpputiedot_ha")
OTE = json.loads((pathlib.Path(__file__).parent / "aineisto" / "vicare_222s_ote.json").read_text(encoding="utf-8"))["data"]
SARJA, ASENNUS, YHDYS = "7571381573112225", "2468135", "7637415022052208"


def _aineisto():
    """Näyte oikean näköisillä tunnisteilla ja kodin B kaltaisella vikatilalla."""
    d = copy.deepcopy(OTE)
    for x in d:
        x["uri"] = x["uri"].replace("#######", ASENNUS).replace("################", YHDYS)
        x["gatewayId"], x["deviceId"] = YHDYS, "0"
        if x["feature"] in ("device.serial", "heating.boiler.serial"):
            x["properties"]["value"]["value"] = SARJA
    def lisaa(f, p):
        d.append({"feature": f, "properties": p, "timestamp": "2026-12-30T13:49:00.000Z", "uri": f"https://api.example/iot/v2/features/installations/{ASENNUS}/gateways/{YHDYS}/devices/0/features/{f}", "gatewayId": YHDYS, "deviceId": "0", "commands": {}})
    lisaa("device.messages.errors.raw", {"entries": {"type": "array", "value": [
        {"errorCode": "F.788", "timestamp": "2026-12-18T14:06:00.000Z", "priority": "error", "active": True, "audiences": ["IS-SUPPLIER"], "sarja": SARJA},
        {"errorCode": "F.788", "timestamp": "2026-12-08T10:45:00.000Z", "priority": "error", "active": False},
        {"errorCode": "<script>", "timestamp": "2026-12-08T10:45:00.000Z"}, "roskaa", {"errorCode": SARJA}]}})
    lisaa("heating.operating.modes.manual", {"active": {"type": "boolean", "value": True}, "tunniste": {"type": "string", "value": SARJA}})
    lisaa("heating.keksitty.salaisuus", {"value": {"type": "string", "value": "token-abc"}})
    return d


def test_yhteenveto_poimii_viat_kulutuksen_ja_asetukset():
    y = L.yhteenveto(_aineisto(), "E3_Vitocal_222S")
    assert y["malli"] == "E3_Vitocal_222S" and y["muoto"] == 1
    assert y["viestit"]["viat"] == [{"koodi": "F.788", "aika": "2026-12-18T14:06:00Z", "tarkeys": "error", "paalla": True},
                                    {"koodi": "F.788", "aika": "2026-12-08T10:45:00Z", "tarkeys": "error", "paalla": False}]
    assert [r["koodi"] for r in y["viestit"]["tila"]][:2] == ["S.125", "S.116"] and y["viestit"]["huolto"] == []
    assert y["summat_kwh"]["vastus_kayttovesi"]["lastYear"] == 291.7 and y["summat_kwh"]["sahko_lammitys"]["currentYear"] == 1015.5
    assert y["summat_kwh"]["lampo_lammitys"]["currentDay"] == 13.1
    assert len(y["sarjat_kwh"]["sahko_yhteensa"]["month"]) == 13 and y["sarjat_kwh"]["sahko_yhteensa"]["month_luettu"] == "2025-09-28T17:45:39Z"
    assert y["mittarit"]["kompressori_h"] == 96 and y["mittarit"]["vastus_h"] == 154 and y["mittarit"]["hyotysuhde_kayttovesi"] == 2.6
    assert y["asetukset"]["kayttovesi_tavoite_c"] == 52 and y["asetukset"]["kayttovesi_hystereesi_k"] == 10 and y["asetukset"]["vastus_sallittu_lammitykselle"] is True
    assert y["piirit"]["0"]["kayra_kaltevuus"] == 0.3 and y["piirit"]["0"]["kayra_siirtyma"] == -1 and y["piirit"]["0"]["normaali_c"] == 22
    assert y["tilat"]["kompressori_kay"] is True and y["tilat"]["vastus_paalla"] is True and y["tilat"]["lukko_hairio"] is False
    assert y["kasikaytto"] == {"heating.operating.modes.manual": {"active": True}}


def test_ulos_ei_mene_tunnisteita_eika_listan_ulkopuolisia():
    ulos = json.dumps(L.yhteenveto(_aineisto(), "E3_Vitocal_222S"))
    for kielletty in (SARJA, ASENNUS, YHDYS, "token-abc", "uri", "gatewayId", "deviceId", "serial", "audiences", "IS-SUPPLIER", "<script>", "keksitty"):
        assert kielletty not in ulos, kielletty
    assert "malli" not in L.yhteenveto(_aineisto(), "x" * 60) and "malli" not in L.yhteenveto(_aineisto(), "a/b")


def test_puuttuva_tieto_ei_ole_nolla_eika_tyhja_vikalista():
    y = L.yhteenveto(copy.deepcopy(OTE))                     # näytteessä ei ole vikalistaa lainkaan
    assert "viat" not in y["viestit"] and "tila" in y["viestit"]          # puuttuva lista ≠ «ei vikoja»
    assert y["kasikaytto"] == {} and "vastus_taso1" not in y["mittarit"] and "vastus_yhteensa" not in y["sarjat_kwh"]
    tyhja = L.yhteenveto([])
    assert tyhja["viestit"] == {} and tyhja["summat_kwh"] == {} and tyhja["luettu"] is None and L.sahko(tyhja) == {} and L.vika(tyhja)["tila"] is None
    assert L.yhteenveto(None)["mittarit"] == {} and L.yhteenveto([1, "x", {"feature": 5}, {"feature": "heating.spf.total", "properties": "x"}])["mittarit"] == {}


def test_sahko_pumpun_laskuri_sisaltaa_vastuksen_ja_kuukaudet():
    y = L.yhteenveto(copy.deepcopy(OTE))
    v = L.sahko(y)
    # 🔴 Vastusta ei lisätä pumpun lukuun: kompressori = pumppu − vastus, hyötysuhde = lämpö / pumppu.
    assert v["lastYear"] == {"pumppu_kwh": 2152.0, "vastus_kwh": 315.3, "vastus_lammitys_kwh": 23.6, "vastus_kayttovesi_kwh": 291.7, "lampo_kwh": 9825.4,
                             "kompressori_kwh": 1836.7, "vastuksen_osuus_pros": 14.7, "hyotysuhde": 4.57}
    assert "hyotysuhde" not in v["currentDay"] and "vastuksen_osuus_pros" not in v["currentDay"]              # pumppu 0 kWh: ei jakoa nollalla
    assert L.vastuksen_osuus(y)["lastYear"]["osuus_pros"] == 14.7 and "currentDay" not in L.vastuksen_osuus(y)
    t = L.kuukausitaulukko(y)
    assert [r["kk"] for r in t[:4]] == ["2025-09", "2025-08", "2025-07", "2025-06"] and t[9]["kk"] == "2024-12" and len(t) == 13
    assert t[0]["sahko_yhteensa"] == 61.2 and t[0]["sahko_lammitys"] == 12.6
    # Koti B 30.12.2026: vastus 1 416,9 > pumpun laskuri 1 322,5 → pumpun laskuri on jäljessä, osuutta ja hyötysuhdetta ei lasketa
    y["summat_kwh"]["vastus_lammitys"]["currentMonth"], y["summat_kwh"]["vastus_kayttovesi"]["currentMonth"] = 1250.9, 166.0
    y["summat_kwh"]["sahko_lammitys"]["currentMonth"], y["summat_kwh"]["sahko_kayttovesi"]["currentMonth"] = 1187.5, 135.0
    kk = L.sahko(y)["currentMonth"]
    assert kk["ristiriita"] is True and "vastuksen_osuus_pros" not in kk and "hyotysuhde" not in kk and "kompressori_kwh" not in kk
    del y["summat_kwh"]["vastus_lammitys"]
    assert "vastus_kwh" not in L.sahko(y)["lastYear"] and L.vastuksen_osuus(y) == {}        # toinen osa puuttuu: ei puolikasta lukua


def _kotib(y):
    """Kodin B tila 30.12.2026 klo 17.38 (hätäkäyttö): luvut diagnostiikasta, ei tunnisteita."""
    y = copy.deepcopy(y)
    y["tilat"].update(lukko_hairio=True, kompressori_kay=False, piirin_tila_nyt="off")
    y["mittarit"].update(kompressori_nopeus=0, puhallin_pros=0, lampoteho_nyt_kw=2.664, hoyrystin_c=89.7, ulko_c=0)
    for n, v in (("vastus_lammitys", 314.4), ("vastus_kayttovesi", 59.5), ("lampo_lammitys", 314.4), ("lampo_kayttovesi", 59.5)):
        y["summat_kwh"][n]["lastSevenDays"] = v
    return y


def test_vika_paatellaan_usean_merkin_perusteella():
    terve = L.yhteenveto(copy.deepcopy(OTE))
    assert L.vika(terve)["tila"] is None and L.vika(terve)["paatelty"] is True
    v = L.vika(_kotib(terve))
    assert v["tila"] == "vastuksella" and v["merkit"] == ["hairiolukko", "ulkoyksikko_ei_kay", "lampoa_ilman_kylmapiiria", "hoyrystimen_anturi_epauskottava", "kaikki_lampo_vastuksesta_7vrk"]
    # 🔴 Yksi merkki ei riitä: kompressorin tavallinen tauko (ei käy, puhallin 0) ilman lämpöä vastuksesta ei ole vika
    tauko = copy.deepcopy(terve)
    tauko["tilat"]["kompressori_kay"] = False
    tauko["mittarit"].update(kompressori_nopeus=0, puhallin_pros=0, lampoteho_nyt_kw=0)
    assert L.vika(tauko)["tila"] is None and L.vika(tauko)["merkit"] == ["ulkoyksikko_ei_kay"]
    # Pelkkä häiriölukko tai epäuskottava anturi = häiriö, ei «vastuksella»
    lukko = copy.deepcopy(terve)
    lukko["tilat"]["lukko_hairio"] = True
    assert L.vika(lukko)["tila"] == "hairio"
    anturi = copy.deepcopy(terve)
    anturi["mittarit"].update(hoyrystin_c=89.7, ulko_c=0)
    assert L.vika(anturi)["tila"] == "hairio"
    kesa = copy.deepcopy(terve)
    kesa["mittarit"].update(hoyrystin_c=38.0, ulko_c=27.0)
    assert "hoyrystimen_anturi_epauskottava" not in L.vika(kesa)["merkit"]                 # lämmin kesäpäivä ei ole vika
    # Taulukot eivät päivity: näytteen kuukausitaulukko on luettu viikkoa ennen muuta tietoa
    assert L.vika(terve)["laskurit_vanhat"] is True and L.vika(terve)["laskurit_ika_h"] > 150
    tuore = copy.deepcopy(terve)
    for s in tuore["sarjat_kwh"].values():
        s["month_luettu"] = s["day_luettu"] = tuore["luettu"]
    assert L.vika(tuore)["laskurit_vanhat"] is False


def test_vertaa_asetuserot_ja_samat_kuukaudet():
    a, b = L.yhteenveto(_aineisto()), L.yhteenveto(copy.deepcopy(OTE))
    b["asetukset"]["kayttovesi_tavoite_c"] = 57
    b["piirit"]["0"]["kayra_kaltevuus"] = 0.5
    v = L.vertaa(a, b)
    erot = {e["asetus"]: (e["a"], e["b"]) for e in v["asetuserot"]}
    assert erot["kayttovesi_tavoite_c"] == (52, 57) and erot["piiri 0: kayra_kaltevuus"] == (0.3, 0.5)
    assert erot["käsikäyttö: heating.operating.modes.manual"] == ({"active": True}, None)
    assert "kayttovesi_tila" not in erot                      # sama arvo ei ole ero
    assert len(v["kuukaudet"]) == 13 and v["kuukaudet"][0]["kk"] == "2025-09"
    assert v["mittarit"]["vastus_h_osuus_pros"] == {"a": 61.6, "b": 61.6} and v["viestit"]["a"]["viat"][0]["koodi"] == "F.788"
    assert v["sahko"]["a"]["lastYear"]["hyotysuhde"] == 4.57 and v["vika"]["a"]["merkit"] == ["vikalistalla_vikoja"] and v["vika"]["b"]["merkit"] == []
    b["sarjat_kwh"]["sahko_yhteensa"]["month_luettu"] = "2026-12-30T10:00:00Z"
    for s in b["sarjat_kwh"].values():
        s["month_luettu"] = "2026-12-30T10:00:00Z"
    assert L.vertaa(a, b)["kuukaudet"] == []                  # eri lukuhetket, ei yhteisiä kuukausia: ei kohdisteta väkisin


# ── Home Assistant -kerros: vain muistista, ei koskaan pilvestä ──

class _Palvelu:
    """PyViCaren välimuistipalvelun näköinen: jokainen metodi, joka voisi hakea pilvestä, kaataa testin."""

    def __init__(self, data, ika_s=20):
        self._cache = None if data is None else {"data": data}
        self._cacheTime = None if data is None else datetime.now() - timedelta(seconds=ika_s)

    def __getattr__(self, nimi):
        raise AssertionError(f"pilveen menevä kutsu: {nimi}")


def _hass(palvelut, numero="0"):
    laitteet = [N(api=N(service=p, accessor=N(device_id=numero, serial=YHDYS, id=ASENNUS)), config=N(getModel=lambda: "E3_Vitocal_222S"), serial=SARJA) for p in palvelut]
    return N(config_entries=N(async_entries=lambda d: [N(runtime_data=N(devices=laitteet))] if d == "vicare" else []))


def test_ha_lukee_muistista_eika_tee_pilvikutsua():
    r = H.hae(_hass([_Palvelu(_aineisto())]))
    assert len(r["pumput"]) == 1 and r["pumput"][0]["viestit"]["viat"][0]["koodi"] == "F.788" and r["pumput"][0]["malli"] == "E3_Vitocal_222S"
    assert 15 <= r["pumput"][0]["ika_s"] <= 60 and r["pumput"][0]["vanha"] is False
    assert SARJA not in json.dumps(r) and YHDYS not in json.dumps(r) and ASENNUS not in json.dumps(r)
    assert H.hae(_hass([_Palvelu(_aineisto(), ika_s=3600)]))["pumput"][0]["vanha"] is True


def test_ha_ilman_muistia_ei_hae_vaan_kertoo_syyn():
    assert H.hae(_hass([_Palvelu(None)])) == {"pumput": [], "syy": "ei_tuoretta_tietoa"}
    assert H.hae(N(config_entries=N(async_entries=lambda d: []))) == {"pumput": [], "syy": "ei_vicarea"}
    assert H.hae(N(config_entries=N(async_entries=lambda d: [N(runtime_data=None)])))["syy"] == "ei_tuettu"        # rakenne muuttui: ei virhettä, ei arvausta
    assert H.hae(N(config_entries=N(async_entries=lambda d: [N(runtime_data=N(devices=[N(api=N())]))])))["syy"] == "ei_tuettu"


def test_ha_vain_oman_laitteen_ominaisuudet_ja_vain_pumppu():
    muu = copy.deepcopy(_aineisto())
    for x in muu:
        x["uri"] = x["uri"].replace("/devices/0/", "/devices/1/")
    assert H.hae(_hass([_Palvelu(muu)]))["syy"] == "ei_tuoretta_tietoa"          # yhdyskäytävän vastauksessa vain toisen laitteen tiedot
    ilman = [x for x in _aineisto() if x["feature"] != "heating.compressors.0"]
    assert H.hae(_hass([_Palvelu(ilman)]))["pumput"] == []                        # ei kompressoria: ei ole pumppu


def test_hallintatoiminto_vain_luku_ja_vain_omistaja():
    import asyncio
    import pytest

    h = hallinta.Hallinta(_hass([_Palvelu(_aineisto())]))
    h.jaettu = None
    r = asyncio.run(h._lampopumppu_tiedot({}))["lampopumppu_tiedot"]
    assert r["pumput"][0]["mittarit"]["vastus_h"] == 154
    h.jaettu = lambda _e: True
    with pytest.raises(hallinta.Hylatty, match="vain_omistaja"):
        asyncio.run(h._lampopumppu_tiedot({}))
    assert "lampopumppu_tiedot" in const.HALLINTA_TOIMINNOT and "lampopumppu_tiedot" in _lataa("rinnakkain").LUKUTOIMINNOT
    assert const.HALLINTA_VERSIO == 138          # 🔴 numero ei nouse: 139 ja 141 ovat julkaisematta ja avautuisivat
    lahde = (pathlib.Path(H.__file__).read_text(encoding="utf-8") + pathlib.Path(L.__file__).read_text(encoding="utf-8"))
    for kielletty in ("fetch_all_features", "getProperty", "get_raw_json", "dump_secure", "setProperty", "clear_cache", "async_call", "requests", "aiohttp"):
        assert kielletty + "(" not in lahde and "import " + kielletty not in lahde, kielletty
