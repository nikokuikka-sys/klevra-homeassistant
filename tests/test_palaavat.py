"""Palaamattomat Zigbee-laitteet radion vaihdon jälkeen (Niko 16.12.2026, Home 1:n kautta). Ilman Home Assistantia."""
import asyncio
import importlib.util
import pathlib
import sys
import types

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
paketti = sys.modules.setdefault("klevra", types.ModuleType("klevra"))
paketti.__path__ = [str(POLKU)]
spec = importlib.util.spec_from_file_location("klevra.palaavat", POLKU / "palaavat.py")
P = importlib.util.module_from_spec(spec)
sys.modules["klevra.palaavat"] = P
spec.loader.exec_module(P)

VALMIS = 1_800_000_000.0
IEEE = "00:11:22:33:44:55:66:77"


def _l(ieee, **k):
    return {"ieee": ieee, "nimi": ieee, "saatavilla": True, "viimeksi_s": VALMIS + 60, "verkkovirta": True,
            "valo": False, "koordinaattori": False, **k}


def test_nikon_tapaus_kaksi_valoa_ja_paristokytkin():
    laitteet = [
        _l("a", nimi="Kattovalo 1", saatavilla=False, viimeksi_s=VALMIS - 300, valo=True, valmistaja="IKEA of Sweden",
           malli="TRADFRI bulb E27"),
        _l("b", nimi="Kattovalo 2", saatavilla=False, viimeksi_s=VALMIS - 200, valo=True),
        _l("c", nimi="Kytkin", saatavilla=True, viimeksi_s=VALMIS - 100, verkkovirta=False),
        _l("d", nimi="Pistorasia"),
        _l("k", nimi="Koordinaattori", saatavilla=True, viimeksi_s=None, koordinaattori=True),
    ]
    r = P.palaamattomat(laitteet, VALMIS)
    assert [x["nimi"] for x in r] == ["Kattovalo 1", "Kattovalo 2", "Kytkin"]
    assert [x["laji"] for x in r] == ["valo", "valo", "paristo"]
    assert (r[0]["valmistaja"], r[0]["malli"]) == ("IKEA of Sweden", "TRADFRI bulb E27") and r[1]["malli"] is None


def test_ilman_alkua_vain_ei_saatavilla_ja_ei_koskaan_kuultu_ensin():
    laitteet = [_l("a", saatavilla=False, viimeksi_s=None), _l("b", saatavilla=False, viimeksi_s=VALMIS),
                _l("c", viimeksi_s=VALMIS - 9999)]
    r = P.palaamattomat(laitteet)
    assert [x["ieee"] for x in r] == ["a", "b"]
    # Ei kuultu koskaan → mukaan, kun alku annetaan.
    assert [x["ieee"] for x in P.palaamattomat([_l("e", viimeksi_s=None)], VALMIS)] == ["e"]


def test_laji_ja_ieee():
    assert P.laji(True, True) == "valo" and P.laji(True, False) == "verkkovirta"
    assert P.laji(False, False) == "paristo" and P.laji(None, False) == "tuntematon"
    assert P.kelpo_ieee(" 00:11:22:33:44:55:66:AA ") == "00:11:22:33:44:55:66:aa"
    for huono in ("00:11:22", "zz:11:22:33:44:55:66:77", "", None, "00:11:22:33:44:55:66:77:88"):
        assert P.kelpo_ieee(huono) is None


class _EUI64:
    @staticmethod
    def convert(s):
        return s


class _Laite:
    def __init__(self, vastaa=True, saatavilla_jalkeen=True):
        self.available, self.vastaa, self.jalkeen = False, vastaa, saatavilla_jalkeen


class _Gw:
    def __init__(self, laite, hidas=False, virhe=False):
        self.laite, self.hidas, self.virhe, self.haastattelut = laite, hidas, virhe, []

    def get_device(self, eui):
        return self.laite if eui == IEEE else None

    async def async_reinterview_device(self, eui):
        self.haastattelut.append(eui)
        if self.virhe:
            raise RuntimeError("delivery failed")
        if self.hidas:
            await asyncio.sleep(1)
        self.laite.available = self.laite.jalkeen


def _maarita(gw, ieee=IEEE, monkeypatch=None):
    sys.modules.setdefault("zigpy", types.ModuleType("zigpy"))
    t = types.ModuleType("zigpy.types")
    t.EUI64 = _EUI64
    sys.modules["zigpy.types"] = t
    return asyncio.run(P.maarita_uudelleen(gw, ieee))


def test_maaritys_onnistuu_ja_kayttaa_zha_n_uudelleenhaastattelua():
    gw = _Gw(_Laite())
    assert _maarita(gw) == {"onnistui": True, "saatavilla": True}
    assert gw.haastattelut == [IEEE]


def test_maaritys_ei_vastaa_kerrotaan(monkeypatch):
    monkeypatch.setattr(P, "MAARITYS_AIKA_S", 0.05)
    assert _maarita(_Gw(_Laite(), hidas=True))["syy"] == "ei_vastannut"
    r = _maarita(_Gw(_Laite(), virhe=True))
    assert r["onnistui"] is False and r["syy"] == "ei_vastannut" and "delivery failed" in r["viesti"]
    r = _maarita(_Gw(_Laite(saatavilla_jalkeen=False)))
    assert r == {"onnistui": False, "saatavilla": False, "syy": "ei_vastannut"}
    assert _maarita(_Gw(_Laite()), "ff:ff:ff:ff:ff:ff:ff:ff") == {"onnistui": False, "syy": "laitetta_ei_loydy"}


def test_toiminnot_listalla():
    from test_silta import const
    assert {"zigbee_palaamattomat", "zigbee_maarita_uudelleen"} <= set(const.HALLINTA_TOIMINNOT) and const.HALLINTA_VERSIO >= 40


def test_kasittelija_alkaen_ja_ieee(monkeypatch):
    import pytest
    from test_silta import hallinta

    h = hallinta.Hallinta(types.SimpleNamespace())
    h._zha = lambda: object()
    monkeypatch.setattr(P, "keraa", lambda hass, gw: [_l("a", saatavilla=False, valo=True),
                                                      _l("k", koordinaattori=True), _l("b")])
    r = asyncio.run(h._zigbee_palaamattomat({"alkaen": VALMIS}))
    assert [x["ieee"] for x in r["palaamattomat"]] == ["a"] and r["yhteensa"] == 2
    with pytest.raises(hallinta.Hylatty, match="tiedot_ei_kelpaa"):
        asyncio.run(h._zigbee_palaamattomat({"alkaen": "eilen"}))
    with pytest.raises(hallinta.Hylatty, match="ieee_ei_kelpaa"):
        asyncio.run(h._zigbee_maarita_uudelleen({"ieee": "00:11"}))
