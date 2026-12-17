"""⚡ klevra-home #569/#570 (Niko 17.12.2026 «Lataa hitaasti»): lukutoiminnot rinnakkain, tulos heti; muuttavat järjestyksessä."""
import ast
import asyncio
import pathlib

from test_silta import _lataa

R = _lataa("rinnakkain")
INIT = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py"


def _aja(viiveet, tehtavat, raja=3):
    """Palauttaa (ajojärjestys valmistumisjärjestyksessä, lähetykset, suurin samanaikaisuus)."""
    valmis, lahetykset, tila = [], [], {"nyt": 0, "max": 0}

    async def aja(t):
        tila["nyt"] += 1
        tila["max"] = max(tila["max"], tila["nyt"])
        await asyncio.sleep(viiveet.get(t["id"], 0))
        tila["nyt"] -= 1
        valmis.append(t["id"])

    async def laheta():
        lahetykset.append(list(valmis))

    async def k():
        jako = R.Tehtavajako(aja, laheta, asyncio.ensure_future, raja=raja)
        await jako.jaa(tehtavat)
        while jako.kesken:
            await asyncio.sleep(0.001)
        return jako

    asyncio.run(k())
    return valmis, lahetykset, tila["max"]


def test_luvut_rinnakkain_ja_tulos_heti():
    t = [{"id": "hidas", "toiminto": "puhallin_historia"}, {"id": "nopea", "toiminto": "laite_historia"}]
    valmis, lahetykset, maks = _aja({"hidas": 0.05, "nopea": 0.0}, t)
    assert valmis == ["nopea", "hidas"]          # nopea ei odota hidasta
    assert lahetykset[0] == ["nopea"]            # nopean tulos lähtee heti, ei erän lopussa
    assert len(lahetykset) == 2 and maks == 2


def test_muuttavat_jarjestyksessa_ja_odottaen():
    t = [{"id": "a", "toiminto": "nimea_laite"}, {"id": "b", "toiminto": "paivita"}]
    valmis, lahetykset, maks = _aja({"a": 0.02, "b": 0.0}, t)
    assert valmis == ["a", "b"] and lahetykset == [] and maks == 1


def test_raja_ja_enintaan_kymmenen():
    t = [{"id": str(i), "toiminto": "energia_tunnit"} for i in range(14)]
    valmis, _l, maks = _aja({str(i): 0.005 for i in range(14)}, t, raja=3)
    assert maks == 3 and len(valmis) == 10


def test_lukutoiminnot_eivat_muuta():
    kielletyt = {"paivita", "nimea_laite", "sovellus_asenna", "musiikki_liita", "ha_automaatio_poista", "kaynnista_uudelleen"}
    assert not (R.LUKUTOIMINNOT & kielletyt)
    assert "puhallin_historia" in R.LUKUTOIMINNOT and not R.Tehtavajako.onluku({"toiminto": "paivita"})
    assert not R.Tehtavajako.onluku(None) and not R.Tehtavajako.onluku("puhallin_historia")


def test_silta_kayttaa_jakoa_ja_poistaa_tunnisteella():
    lahde = INIT.read_text()
    puu = ast.parse(lahde)
    luokka = next(n for n in puu.body if isinstance(n, ast.ClassDef) and n.name == "Klevrasilta")
    koodi = ast.get_source_segment(lahde, luokka)
    assert koodi.count("await self._jako.jaa(data.get(\"hallinta\"))") == 3   # pääsilmukka, laheta_heti, laheta_tulokset_heti
    assert "await self._aja_hallinta(tehtava)" not in koodi
    assert "del self._tulokset[: len(lahtevat)]" not in koodi and koodi.count("self._poista_lahteneet(lahtevat)") == 2
    assert "\"hallinta_tulokset\": lahtevat" in koodi.split("async def laheta_tulokset_heti")[1].split("async def ")[0]
