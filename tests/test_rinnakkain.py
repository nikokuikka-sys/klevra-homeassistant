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


def test_muuttavat_jarjestyksessa_ja_tulos_heti():
    t = [{"id": "a", "toiminto": "hacs_tila"}, {"id": "b", "toiminto": "paivita"}]
    valmis, lahetykset, maks = _aja({"a": 0.02, "b": 0.0}, t)
    assert valmis == ["a", "b"] and maks == 1                 # yleinen kaista: yksi kerrallaan, järjestys säilyy
    assert lahetykset == [["a"], ["a", "b"]]                  # ⏱ 1.91.2: kunkin tulos lähtee heti


def test_kaistat():
    K = R.Tehtavajako.kaista
    assert K({"toiminto": "puhallin_historia"}) == "luku"
    for t in ("palo_tila", "palo_kuittaa", "halytin", "halytin_viritys", "halytin_pura_faceid", "kotipoissa", "kotipoissa_aseta"):
        assert K({"toiminto": t}) == "turva", t
    for t in ("etayhteys_kaynnista", "zwave_tila", "hacs_tila", "kaynnista_uudelleen", "itsepaivita", "paivita"):
        assert K({"toiminto": t}) == "yleinen", t
    for t in ("nimea_laite", "alue_tallenna", "alue_poista", "kerros_tallenna", "alueet", "tila", "laitteet"):
        assert K({"toiminto": t}) == "nopea", t
    assert K(None) == "yleinen"


def _paasilmukka(saapuvat):
    """Pääsilmukan malli: `saapuvat` = [(aika_s, [tehtävät])]; jaa() kutsutaan kunkin erän saapuessa. Palauttaa
    (valmistumisajat id → s alusta, jaa():n kesto per erä)."""
    viiveet = {"hidas_etayhteys": 0.5, "hidas_zwave": 0.4}
    valmis, kestot = {}, []

    async def aja(t):
        await asyncio.sleep(viiveet.get(t["id"], 0.0))
        valmis[t["id"]] = asyncio.get_running_loop().time() - alku

    async def laheta():
        pass

    async def k():
        nonlocal alku
        alku = asyncio.get_running_loop().time()
        jako = R.Tehtavajako(aja, laheta, asyncio.ensure_future)
        for hetki, era in saapuvat:
            await asyncio.sleep(max(0.0, hetki - (asyncio.get_running_loop().time() - alku)))
            a = asyncio.get_running_loop().time()
            await jako.jaa(era)
            kestot.append(asyncio.get_running_loop().time() - a)
        while jako.kesken:
            await asyncio.sleep(0.001)

    alku = 0.0
    asyncio.run(k())
    return valmis, kestot


def test_palo_tila_ei_jaa_hitaan_etayhteyden_taakse():
    """🔴 Home 1 18.12.2026: palo_tila tulee jonoon hitaan etayhteys_kaynnista-tehtävän aikana ja vastaa alle sekunnissa."""
    valmis, kestot = _paasilmukka([(0.0, [{"id": "hidas_etayhteys", "toiminto": "etayhteys_kaynnista"}]),
                                   (0.1, [{"id": "palo", "toiminto": "palo_tila"}, {"id": "halytin", "toiminto": "halytin"},
                                          {"id": "kp", "toiminto": "kotipoissa"}])])
    assert all(x < 0.05 for x in kestot)                     # jaa() ei odota yhtäkään tehtävää: pääsilmukka palaa heti
    for t in ("palo", "halytin", "kp"):
        assert valmis[t] - 0.1 < 0.1, (t, valmis)           # turvakaista ei odota hidasta (< 1 s, tässä < 0,1 s)
    assert valmis["hidas_etayhteys"] >= 0.5


def test_yleinen_kaista_jarjestyksessa_ja_seuraava_nouto_ei_odota():
    valmis, kestot = _paasilmukka([(0.0, [{"id": "hidas_zwave", "toiminto": "zwave_tila"}]),
                                   (0.05, [{"id": "nimea", "toiminto": "nimea_laite"}]),
                                   (0.06, [{"id": "luku", "toiminto": "laite_historia"}])])
    assert all(x < 0.05 for x in kestot)
    assert valmis["nimea"] < valmis["hidas_zwave"]            # ⚡ 20.12.: nimeäminen on nopealla kaistalla, ei hitaan tehtävän perässä
    assert valmis["luku"] < 0.1                               # luku ei odota


def test_kaista_selviaa_poikkeuksesta():
    valmis = []

    async def aja(t):
        if t["id"] == "kaatuu":
            raise RuntimeError("x")
        valmis.append(t["id"])

    async def laheta():
        pass

    async def k():
        jako = R.Tehtavajako(aja, laheta, asyncio.ensure_future)
        await jako.jaa([{"id": "kaatuu", "toiminto": "paivita"}, {"id": "seuraava", "toiminto": "paivita"}])
        while jako.kesken:
            await asyncio.sleep(0.001)
    asyncio.run(k())
    assert valmis == ["seuraava"]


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
    assert koodi.count("await self._jako.jaa(data.get(\"hallinta\"))") == 1   # _kasittele, jonka kautta jokainen vastaus kulkee
    for nimi in ("laheta_heti", "_laheta_kuva", "laheta_tulokset_heti", "laheta_ilmoitukset_heti", "_kyselysilmukka"):
        assert "await self._kasittele(" in koodi.split(f"async def {nimi}(")[1].split("async def ")[0], nimi
    assert "await self._aja_hallinta(tehtava)" not in koodi
    assert "del self._tulokset[: len(lahtevat)]" not in koodi and koodi.count("self._tulokset.ota()") == 2
    assert "\"hallinta_tulokset\": lahtevat" in koodi.split("async def laheta_tulokset_heti")[1].split("async def ")[0]


def test_nimeaminen_ja_alueet_nopealla_kaistalla_jarjestyksessa():
    """⚡ Home 1 20.12.2026: nimeäminen/huoneen vaihto kestivät ~minuutin hitaan etayhteys_kaynnista-tehtävän (58 s) perässä."""
    valmis, kestot = _paasilmukka([(0.0, [{"id": "hidas_etayhteys", "toiminto": "etayhteys_kaynnista"}]),
                                   (0.05, [{"id": "nimea", "toiminto": "nimea_laite"}, {"id": "alue", "toiminto": "alue_tallenna"}])])
    assert valmis["nimea"] < valmis["hidas_etayhteys"] and valmis["alue"] < valmis["hidas_etayhteys"]
    assert valmis["nimea"] <= valmis["alue"]                  # nopealla kaistalla järjestys säilyy


def test_rekisterimuutokset_lahettavat_tilan_heti():
    """⚡ Rekisterimuutos ei ole state_changed: nimeäminen, alueen muutos ja poisto kutsuvat laheta_heti-apua."""
    h = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "hallinta.py").read_text()
    def runko(nimi):
        a = h.index("async def " + nimi)
        return h[a:h.index("\n    async def ", a + 10)]
    assert "self._laheta_heti_laitteista([laite.id])" in runko("_nimea_laite")
    assert "self._laheta_heti_laitteista(" in runko("_alue_tallenna") and "self._laheta_heti_laitteista(" in runko("_alue_poista")
    apu = h[h.index("def _laheta_heti_laitteista"):h.index("def _alueen_laitteet")]
    assert "silta.laheta_heti(eidit)" in apu and "[:20]" in apu and "except Exception" in apu


def test_alueiden_takaisinluku_nopealla_kaistalla_tallennuksen_jalkeen():
    """⚡ Niko 21.12.2026 (build 1201): `alueet`-luku tallennuksen jälkeen ei jonota hitaan yleisen tehtävän perään."""
    valmis, _ = _paasilmukka([(0.0, [{"id": "hidas_etayhteys", "toiminto": "etayhteys_kaynnista"}]),
                              (0.05, [{"id": "alue", "toiminto": "alue_tallenna"}, {"id": "luku", "toiminto": "alueet"}])])
    assert valmis["luku"] < valmis["hidas_etayhteys"] and valmis["alue"] <= valmis["luku"]


def test_alue_tallenna_palauttaa_kerroksen():
    h = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "hallinta.py").read_text()
    a = h.index("async def _alue_tallenna")
    runko = h[a:h.index("\n    async def ", a + 10)]
    assert '"kerros": kerros_nimi' in runko and "async_get_floor(alue.floor_id)" in runko


def test_tulos_kertoo_kesto_ms_ja_jonotus_ms():
    """⏱ Home 1 21.12.2026: suoritus-mittaus – tulokseen kesto_ms ja jonotus_ms (vain luvut), jaa() leimaa tehtävän."""
    k = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text()
    r = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "rinnakkain.py").read_text()
    a = k.index("async def _aja_hallinta")
    runko = k[a:k.index("\n    # ── Pääsilmukka", a)]
    assert 'mitat = {"kesto_ms": int((time.monotonic() - alku) * 1000)}' in runko
    assert 'mitat["jonotus_ms"] = max(0, int((alku - jaettu) * 1000))' in runko
    assert '{"id": tid, "ok": ok, "tulos": tulos, **mitat}' in runko
    assert "tehtava[JAETTU_AVAIN] = time.monotonic()" in r and 'JAETTU_AVAIN = "_jaettu"' in r


def test_lk_diagnoosi_ei_jonota_hitaan_yleisen_tehtavan_perassa():
    """Niko 21.12.2026, build 1213: edellinen diagnoosi (≈ 2–3 min) varasi yleisen kaistan, uusi diagnoosi ja tila jäivät «Jonossa» /
    «Kodissa suoritettavana». Diagnoosi on pelkkä luku: se ajetaan rinnakkain eikä jonota eikä jonota muita."""
    valmis, kestot = _paasilmukka([(0.0, [{"id": "hidas_zwave", "toiminto": "zwave_tila"}]),
                                   (0.05, [{"id": "diagnoosi", "toiminto": "lk_diagnoosi"}])])
    assert R.Tehtavajako.kaista({"toiminto": "lk_diagnoosi"}) == "luku"
    assert valmis["diagnoosi"] < valmis["hidas_zwave"]


def test_lk_diagnoosin_aikabudjetit_kayttoon():
    """Diagnoosin kokonaiskesto rajattu: nova-kokeet ja kulutuskokeet keskeytetään budjetin ylittyessä (tulos kertoo sen)."""
    import inspect
    L = _lataa("lkdiagnoosi")
    h = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "hallinta.py").read_text()
    assert 0 < L.NOVA_BUDJETTI_S <= 45 and 0 < L.KULUTUS_BUDJETTI_S <= 35
    assert 'kokeet["nova_keskeytetty"] = 1' in h and "asyncio.wait_for(" in h and '{"keskeytetty": True}' in h
