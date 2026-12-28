"""Kodin yhteinen «Pidä kaiuttimet päällä laturissa» (Niko 28.12.2026) ja monta valmista kuulutusta yhdellä merkkiäänellä."""

import asyncio
import io
import json
import time
import wave

import pytest
from conftest import odota
from kaiuttimet import kuulutusaanet
from kaiuttimet.kuulutus import Aani
from kaiuttimet.pito import Akkuvahti
from test_kuulutus import puhe
from test_soitin import A, koti, liitetty  # noqa: F401
from tynka_bluez import Kaiutin

B = "AA:BB:CC:00:00:0B"
WAV = {"Content-Type": "audio/wav"}


@pytest.mark.parametrize("lukemat,tauko,laturissa", [
    ([100, 100], False, True), ([60, 61, 62, 63], False, None), ([60, 62, 65], False, True), ([80, 76], False, None), ([80, 75], True, False),
    ([100, 95], True, False), ([80, 75, 79], True, False), ([80, 75, 80], False, True), ([98, 90, 100], False, True), ([20], True, False),
    ([15, 20], False, True), ([None], False, None), ([60, 65, 63], False, True), ([60, 65, 60], True, False)])
def test_laturin_paattely(lukemat, tauko, laturissa):
    a = Akkuvahti(True)
    for x in lukemat:
        a.lue(x)
    assert (a.tauko, a.laturissa) == (tauko, laturissa)


def test_oma_asetus_sallii_edelleen_suuremman_laskun():
    a = Akkuvahti()
    for x in (80, 70):
        a.lue(x)
    assert not a.tauko and a.laturissa is False


async def _h(talo, t):
    return (await talo.kaiutin(t))["hereilla"]


async def test_koskee_kaikkia_myos_uusia_ja_sailyy(talo, bluez):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    assert (await _h(talo, x["tunnus"]))["tila"] == "pois" and (await talo("GET", "tila"))[1]["asetukset"] == {"pida_laturissa": False}
    assert (await talo("POST", "asetukset", {"pida_laturissa": True}))[1] == {"asetukset": {"pida_laturissa": True}}
    await odota(lambda: talo.p.kaiuttimet[x["tunnus"]].pito.soi, 5)
    y = await talo.lisaa(bluez.lisaa(Kaiutin(B, "F")), "Keittiö", ylita_suositus=True)
    await odota(lambda: talo.p.kaiuttimet[y["tunnus"]].pito.soi, 5, "uusi kaiutin mukana")
    h = await _h(talo, x["tunnus"])
    assert h["kodin_valinta"] is True and h["laturissa"] is None and "yhtä muuta" in h["huomautus"]
    assert (await talo.kaiutin(x["tunnus"]))["pida_hereilla"] is False
    assert json.loads(talo.p.varasto.polku.read_text())["pida_laturissa"] is True
    talo.p.varasto.lataa()
    assert talo.p.varasto.pida_laturissa is True
    talo.p.kaiuttimet[x["tunnus"]].akkuvahti.lue(80)
    talo.p.kaiuttimet[x["tunnus"]].akkuvahti.lue(75)
    await odota(lambda: not talo.p.kaiuttimet[x["tunnus"]].pito.soi, 3, "irti laturista lopettaa")
    h = await _h(talo, x["tunnus"])
    assert (h["tila"], h["laturissa"], h["varoitus"]) == ("tauko", False, None) and "laturiin" in h["selite"]
    for n in (80, 75):
        talo.p.kaiuttimet[y["tunnus"]].akkuvahti.lue(n)
    assert talo.p.kaiuttimet[y["tunnus"]].akkuvahti.tauko, "sama laturisääntö uudelle kaiuttimelle"
    await talo("POST", "asetukset", {"pida_laturissa": False})
    await odota(lambda: not any(k.pito.soi for k in talo.p.kaiuttimet.values()), 3)


@pytest.mark.parametrize("runko", [{}, {"pida_laturissa": "true"}, {"pida_laturissa": True, "muu": 1}])
async def test_kelvoton_yhteinen_asetus(talo, runko):
    assert (await talo("POST", "asetukset", runko))[0] == 400 and talo.p.varasto.pida_laturissa is False


async def test_patkiva_musiikki_menee_pitoaanen_edelle(talo, bluez):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    y = await talo.lisaa(bluez.lisaa(Kaiutin(B, "F")), "Keittiö", ylita_suositus=True)
    a, b = (talo.p.kaiuttimet[i["tunnus"]] for i in (x, y))
    await talo("POST", "asetukset", {"pida_laturissa": True})
    await odota(lambda: a.pito.soi and b.pito.soi, 5)

    class Patkii:
        @staticmethod
        def patkii():
            return True
    b.soitin.soi, b.soitin.toistin, oma = True, Patkii(), b.soitin.toistin
    try:
        assert a._vaistaa() and not b._vaistaa(), "soivaa kaiutinta ei hiljennetä itsensä takia"
        a.pida()
        await odota(lambda: not a.pito.soi, 3)
        assert a.hereilla()["tila"] == "tauko" and "pätki" in a.hereilla()["selite"]
        a.tieto.pida_hereilla, a.kuorma_asti = True, 0.0
        assert not a._vaistaa(), "kaiuttimen oma asetus on käyttäjän valinta"
    finally:
        b.soitin.soi, b.soitin.toistin = False, oma


@pytest.fixture
def leikkeet(monkeypatch):
    on = {"sauna_lammin", "pesukone_valmis"}
    monkeypatch.setattr(kuulutusaanet, "aani", lambda avain, kieli, huoneet=(), kansio=None: Aani(48000, 1, b"\x10\x10" * 4800) if avain in on else None)
    return on


async def test_monta_kuulutusta_yhdella_merkkiaanella(talo, bluez, leikkeet, monkeypatch):
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    soi, oma = [], talo.p._soita

    async def soita(ks, kuulutus, *a, **k):
        soi.append([round(x.kesto_s, 2) for x in kuulutus.aanet[1:]])
        return await oma(ks, kuulutus, *a, **k)
    monkeypatch.setattr(talo.p, "_soita", soita)
    koodi, d = await talo("POST", "kuulutus", {"laji": "sauna", "avaimet": ["sauna_lammin", "pesukone_valmis"]})
    assert koodi == 200 and d["valmis"] is True and soi == [[0.1, 0.1]]
    koodi, d = await talo("POST", "kuulutus", {"laji": "sauna", "avaimet": ["sauna_lammin", "sauna_sammui"]})
    assert (koodi, d["virhe"]["koodi"]) == (409, "aani_puuttuu") and len(soi) == 1, "osittainen kuulutus soi"
    koodi, d = await talo("POST", "kuulutus", data=puhe(0.3), params={"laji": "sauna", "avaimet": "sauna_lammin,sauna_sammui"}, headers=WAV)
    assert koodi == 200 and d["valmis"] is False and soi[1] == [0.3]
    assert (await talo("POST", "kuulutus", {"laji": "muu", "avaimet": ["palo_savu"]}))[0] == 400
    assert (await talo("POST", "kuulutus", {"laji": "muu", "avaimet": ["../x"]}))[0] == 400


async def test_puuttuva_aanite_ei_pysayta_muita(talo, bluez, leikkeet, monkeypatch):
    """Luettelossa oleva kuulutus ilman tiedostoa: heti 409, eikä muu kuulutus tai hälytys odota."""
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    alku = time.monotonic()
    puuttuva, _toinen, hyva = await asyncio.gather(talo("POST", "kuulutus", {"laji": "sauna", "avain": "sauna_arvio_10"}),
                                                   talo("POST", "kuulutus", {"laji": "muu", "avaimet": ["sahko_halpa_nyt", "sahko_siirra"]}),
                                                   talo("POST", "kuulutus", {"laji": "muu", "avain": "pesukone_valmis"}))
    assert [(x[0], x[1]["virhe"]["koodi"]) for x in (puuttuva, _toinen)] == [(409, "aani_puuttuu")] * 2
    assert hyva[0] == 200 and hyva[1]["valmis"] is True and time.monotonic() - alku < 4
    assert (await talo("POST", "kuulutus", {"laji": "palo", "halytys": "h1", "avain": "palo_savu"}))[0] == 200


async def test_lisaosa_ilman_yhtaan_aanitetta(talo, bluez, monkeypatch, tmp_path):
    """Pelkkä luettelo: lisäosa vastaa, hälytysääni soi ja puhe kelpaa. Tavallinen kuulutus pyytää puheen."""
    (tmp_path / "kuulutukset.json").write_bytes((kuulutusaanet.KANSIO / "kuulutukset.json").read_bytes())
    monkeypatch.setattr(kuulutusaanet, "KANSIO", tmp_path)
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    koodi, d = await talo("GET", "aanet")
    assert koodi == 200 and len(d["aanet"]) == 33 and not any(r["valmis"] for r in (*d["aanet"], *d["piilossa"]))
    assert (await talo("GET", "tila"))[0] == 200
    koodi, d = await talo("POST", "kuulutus", {"laji": "sauna", "avaimet": ["sauna_lampenee", "sauna_arvio_10"]})
    assert (koodi, d["virhe"]["koodi"]) == (409, "aani_puuttuu")
    assert (await talo("POST", "kuulutus", data=puhe(0.3), params={"laji": "sauna", "avaimet": "sauna_lampenee,sauna_arvio_10"}, headers=WAV))[0] == 200
    koodi, d = await talo("POST", "kuulutus", {"laji": "palo", "halytys": "h1", "avain": "palo_savu"})
    assert koodi == 200 and d["valmis"] is False and d["kaiuttimet"], "hälytysääni soi ilman äänitettä"


async def test_aani_muille_soittimille(talo, leikkeet):
    v = await talo.http.get(talo.osoite + "/api/v1/aanet/aani?avaimet=sauna_lammin,pesukone_valmis")
    raaka = kuulutusaanet.wav(["sauna_lammin", "pesukone_valmis"], "fi")
    with wave.open(io.BytesIO(raaka)) as w:
        assert w.getnframes() == 2 * 4800 + 12000
    assert v.status == 200 and v.content_type == "audio/wav" and await v.read() == raaka
    leikkeet.add("palo_savu")
    assert kuulutusaanet.wav(["palo_savu"], "fi") is None and kuulutusaanet.wav(["sauna_lammin", "sauna_sammui"], "fi") is None and kuulutusaanet.wav([], "fi") is None
