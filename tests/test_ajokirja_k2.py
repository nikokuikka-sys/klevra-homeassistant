"""🚗📒 Katselmus 1.189.0: ajokirjan asetus Polestarin peitetyllä matkamittarilla (K2b) ja katkennut viimeinen rivi (K3)."""
import asyncio
import json
from types import SimpleNamespace as N

import pytest

from test_silta import hallinta

A = hallinta.autotiedot
OIKEA, VARAUS, SEURAIN = "sensor.polestar_abc123_odometer", "sensor.polestar_abc123_battery_level", "device_tracker.polestar_abc123"
RIVIT = [N(entity_id=OIKEA, unique_id="LPSVSEDEEML000001_odometer", platform="polestar", device_id="dev00000000aaaa1111", id="r1"),
         N(entity_id=VARAUS, unique_id="LPSVSEDEEML000001_battery_level", platform="polestar", device_id="dev00000000aaaa1111", id="r2"),
         N(entity_id=SEURAIN, unique_id="LPSVSEDEEML000001_location", platform="polestar", device_id="dev00000000aaaa1111", id="r3")]


@pytest.fixture
def auto(monkeypatch):
    monkeypatch.setattr(A, "_merkinnat", lambda hass: [N(domain="polestar")])
    monkeypatch.setattr(A, "_auton_rivit", lambda hass: RIVIT)
    monkeypatch.setattr(A, "_rivi", lambda hass, eid: next((r for r in RIVIT if r.entity_id == str(eid).strip().lower()), None))
    monkeypatch.setattr(A, "_laite", lambda hass, rivi: None)
    return A.lahteva(None, OIKEA)[0], A.lahteva(None, VARAUS)[0]


def test_peitetty_matkamittari_muuttuu_kodin_tunnukseksi_vain_ajokirjan_asetuksessa(auto):
    peitetty, peitetty_varaus = auto
    assert peitetty != OIKEA and "abc123" not in peitetty
    pyynto = {"autot": [{"tunnus": "auto1", "mittari": peitetty, "keruu": True}]}
    tiedot, tarkistettava = A.ajokirjan_mittari(None, "ajokirja_aseta", pyynto)
    assert tiedot["autot"][0]["mittari"] == OIKEA and not A.koskee(None, "ajokirja_aseta", tarkistettava)
    assert pyynto["autot"][0]["mittari"] == peitetty                                       # pyyntöä ei muuteta paikallaan
    for muu in ("ajokirja_kuu", "ohjaa", "automaatio_tallenna", "ha_palvelu"):             # muu toiminto: ei muunnosta
        assert A.ajokirjan_mittari(None, muu, pyynto) == (pyynto, pyynto)
    # muu auton rajaus säilyy: kodin oma tunnus suoraan, auton muu tieto mittarina tai auton entiteetti sijaintina hylätään
    for huono in ({"tunnus": "auto1", "mittari": OIKEA}, {"tunnus": "auto1", "mittari": peitetty_varaus}, {"tunnus": "auto1", "mittari": VARAUS},
                  {"tunnus": "auto1", "mittari": peitetty, "sijainti": SEURAIN}, {"tunnus": "auto1", "mittari": peitetty, "nimi": OIKEA}):
        t, tark = A.ajokirjan_mittari(None, "ajokirja_aseta", {"autot": [huono]})
        assert A.koskee(None, "ajokirja_aseta", tark) or t["autot"][0]["mittari"] not in (OIKEA,), huono
        if huono["mittari"] == peitetty_varaus:
            assert t["autot"][0]["mittari"] == peitetty_varaus                             # varaus ei muutu: ajokirja vastaa mittaria_ei_loydy
        else:
            assert A.koskee(None, "ajokirja_aseta", tark), huono


def test_hallinta_vie_ajokirjalle_kodin_tunnuksen_eika_palauta_sita_palvelimelle(auto, monkeypatch):
    peitetty, _ = auto
    saatu = []

    class Kirja:
        async def aseta(self, tiedot):
            saatu.append(tiedot)
            return {"autot": [{"tunnus": "auto1", "mittari": tiedot["autot"][0]["mittari"], "keruu": True}]}

    import sys
    monkeypatch.setitem(sys.modules, hallinta.__package__ + ".ajokirja_ha", N(KirjaVirhe=type("KirjaVirhe", (Exception,), {})))   # kerros tarvitsee Home Assistantin
    hass = N(data={"klevra_ajokirja": Kirja()}, config_entries=N(async_entries=lambda *_: []), states=N(get=lambda e: None))
    x = hallinta.Hallinta(hass)
    x.jaettu = lambda eid: True
    monkeypatch.setattr(x, "_koko_koti_estetty", lambda: False)
    monkeypatch.setattr(A, "peitto", lambda h: [(__import__("re").compile(__import__("re").escape(OIKEA)), peitetty)])

    async def aja():
        ok, tulos = await x._suorita("ajokirja_aseta", {"autot": [{"tunnus": "auto1", "mittari": peitetty}]})
        ok, tulos = x._ilman_autoa(ok, tulos)
        suora = await x._suorita("ajokirja_aseta", {"autot": [{"tunnus": "auto1", "mittari": OIKEA}]})
        return ok, tulos, suora

    ok, tulos, suora = asyncio.run(aja())
    assert ok, tulos
    assert saatu[0]["autot"][0]["mittari"] == OIKEA                                 # ajokirja saa kodin oman tunnuksen
    assert OIKEA not in json.dumps(tulos) and tulos["ajokirja"]["autot"][0]["mittari"] == peitetty   # palvelimelle palaa vain peitetty
    assert suora == (False, {"syy": "auto_vain_nahtavilla"}) and len(saatu) == 1           # kodin oma tunnus pyynnössä hylätään edelleen


def test_katkennut_viimeinen_rivi_ei_vie_seuraavaa_tietuetta(tmp_path):
    from test_ajokirja_ha import H, Hass

    k = H.AjoKirja(Hass(tmp_path))
    k._lisaa_sync("auto1", "kirja", [{"laji": "kaytto", "alkaen": "2026-12", "aika": 1}])
    polku = k._polku("auto1", "kirja")
    with open(polku, "a", encoding="utf-8") as f:
        f.write('{"laji":"merkinta","ajo":"a1","tyy')                                    # sähkökatko kesken kirjoituksen: ei rivinvaihtoa
    k._lisaa_sync("auto1", "kirja", [{"laji": "merkinta", "ajo": "a2", "kk": "2026-12", "tyyppi": "oma", "aika": 2}])
    k._lisaa_sync("auto1", "kirja", [{"laji": "merkinta", "ajo": "a3", "kk": "2026-12", "tyyppi": "oma", "aika": 3}])
    assert [r.get("ajo") for r in k._lue_sync("auto1", "kirja")] == [None, "a2", "a3"]     # vain katkennut rivi putoaa
    assert open(polku, encoding="utf-8").read().count("\n\n") == 0                       # ehjään tiedostoon ei tule tyhjiä rivejä
