"""💶 Kodin yhteinen hintavarasto (HALLINTA 142): varttihinnat, puuttuva on None, jäädytys, säilyy uudelleenkäynnistyksen yli, kuuntelijat."""
import asyncio
import types

from test_latauskirja_ha import HV, VARASTOT, Hass

V = HV.Hintavarasto
T0 = 1_798_754_400   # 1.1.2027 klo 00.00 Suomen aikaa (tasatunti UTC)


def test_hinta_vali_kattaa_ja_puuttuva_on_none():
    v = V()
    assert v.aseta([[T0, 5.0], [T0 + 900, -1.25], [T0 + 2700, 9.0]], T0) == {"uusia": 3, "ristiriitoja": 0}
    assert v.hinta(T0) == 5.0 and v.hinta(T0 + 899) == 5.0 and v.hinta(T0 + 900) == -1.25      # negatiivinen hinta on oikea hinta
    assert v.hinta(T0 + 1800) is None and v.hinta(T0 - 1) is None                                # ei edellisen vartin hintaa, ei arvausta
    assert v.vali(T0, T0 + 3600) == [(T0, 5.0), (T0 + 900, -1.25), (T0 + 1800, None), (T0 + 2700, 9.0)]
    assert v.vali(T0 + 100, T0 + 1000) == [(T0, 5.0), (T0 + 900, -1.25)] and v.vali(T0, T0) == []
    assert v.kattaa(T0, T0 + 1800) is True and v.kattaa(T0, T0 + 3600) is False and v.kattaa(T0, T0) is False
    assert v.kattaa(T0 - 86400, T0 - 86400 + 900) is False                                        # mennyt aika käy, mutta puuttuva puuttuu


def test_tunti_on_keskiarvo_tai_none_ja_asti():
    v = V()
    v.aseta([[T0 + i * 900, float(i)] for i in range(4)], T0)
    assert v.tunti(T0 + 1234) == 1.5 and v.tunti(T0 + 3600) is None
    assert v.asti(T0 + 10) == T0 + 3600 and v.asti(T0 + 3600) is None
    v.aseta([[T0 + 5 * 900, 7.0]], T0)                                                            # aukko: asti ei hyppää sen yli
    assert v.asti(T0) == T0 + 3600 and v.tila(T0)["hintoja"] == 5 and v.tila(T0)["viimeinen"] == T0 + 5 * 900


def test_jaadytys_ristiriita_ja_kelvoton_toimitus_hylataan_kokonaan():
    v = V()
    v.aseta([[T0, 5.0]], T0, haettu=T0 - 60, lahde="aula")
    assert v.aseta([[T0, 50.0], [T0 + 900, 6.0]], T0) == {"uusia": 1, "ristiriitoja": 1}
    assert v.hinta(T0) == 5.0 and v.ristiriitoja == 1 and v.aseta([[T0, 5.0]], T0) == {"uusia": 0, "ristiriitoja": 0}
    for huono in ([[T0 + 7, 5]], [[T0 + 1800, "x"]], [[T0 + 1800, 99999]], [[T0 + 1800.0, 5]], [[True, 5]], "ei lista", [[T0 + 1800]], [[T0 + 1800, float("nan")]]):
        try:
            v.aseta([[T0 + 2700, 1.0]] + huono if isinstance(huono, list) else huono, T0)
            raise AssertionError(huono)
        except HV.HintaVirhe as e:
            assert str(e) == "hinnat_ei_kelpaa"
    assert v.hinta(T0 + 2700) is None and len(v.hinnat) == 2                                      # kelvoton toimitus ei jättänyt puolikasta tilaa
    v.aseta([[T0 + 101 * 86400, 3.0]], T0 + 101 * 86400)                                          # vanhat siivotaan 100 vrk:n jälkeen
    assert v.hinta(T0) is None and len(v.hinnat) == 1


def test_ha_kerros_sailyy_uudelleenkaynnistyksen_yli_ja_kuuntelijat(tmp_path, monkeypatch):
    VARASTOT.clear()
    monkeypatch.setattr(HV.time, "time", lambda: T0 + 5)
    hass, kutsut = Hass(tmp_path), []

    async def kulku():
        h = HV.HintaHallinta(hass)
        await h.lataa()

        async def kuulija():
            kutsut.append("a")

        async def kaatuva():
            raise RuntimeError("lukija rikki")

        peru = h.lisaa_kuuntelija(kuulija)
        h.lisaa_kuuntelija(kaatuva)
        r = await h.aseta({"hinnat": [[T0, 5.0], [T0 + 900, 6.0]], "haettu": T0 - 30, "lahde": "aula"})
        await h.aseta({"hinnat": [[T0, 5.0]]})                       # ei uusia: kuuntelijaa ei kutsuta
        peru()
        await h.aseta({"hinnat": [[T0 + 1800, 7.0]]})                # peruttu kuuntelija ei saa kutsua
        h2 = HV.HintaHallinta(hass)                                  # uudelleenkäynnistys
        await h2.lataa()
        return r, h2

    r, h2 = asyncio.run(kulku())
    assert r["uusia"] == 2 and r["asti"] == T0 + 1800 and r["haettu"] == T0 - 30 and kutsut == ["a"]
    assert h2.hinta(T0 + 950) == 6.0 and h2.kattaa(T0, T0 + 2700) and h2.asti() == T0 + 2700 and h2.tila()["hintoja"] == 3 and h2.tunti(T0) is None
    assert hass.kutsut == []


def test_kerros_ei_hae_hintoja_itse_eika_kutsu_palveluja():
    import pathlib
    src = (pathlib.Path(HV.__file__).parent / "hintavarasto_ha.py").read_text() + (pathlib.Path(HV.__file__).parent / "hintavarasto.py").read_text()
    for kielletty in ("aiohttp", "requests", "async_call", "urlopen", "async_get_clientsession"):
        assert kielletty not in src


# ── 🔮 Ennuste: erillään julkaistuista hinnoista (Niko 1.1.2027 klo 12.14) ──
import pytest  # noqa: E402

TT = 1_797_285_600   # tasatunti
ENN = lambda n, alku=TT: [[alku + i * 3600, float(i % 9)] for i in range(n)]  # noqa: E731


def test_ennuste_ei_koskaan_nay_julkaistuna_hintana():
    v = V()
    v.aseta_ennuste(ENN(150), TT, haettu=TT, versio=5)
    assert v.hinta(TT + 7200) is None and v.tunti(TT + 7200) is None and not v.kattaa(TT, TT + 3600) and v.asti(TT) is None
    assert all(h is None for _t, h in v.vali(TT, TT + 86400)) and v.tila(TT)["hintoja"] == 0     # latauskirja ja raportit eivät näe arviota
    assert len(v.ennuste(TT, TT + 150 * 3600, TT)) == 150 and v.ennuste_tila(TT) == {"tunteja": 150, "asti": TT + 150 * 3600, "haettu": TT, "ika_s": 0, "versio": 5, "vanhentunut": False}


def test_julkaistu_hinta_voittaa_ennusteen_ja_vajaa_tunti_jaa_arvioksi():
    v = V()
    v.aseta_ennuste(ENN(48), TT, haettu=TT, versio=1)
    v.aseta([[TT + 3600 + k * 900, 50.0] for k in range(4)] + [[TT + 7200, 50.0]], TT)            # tunti 1 kokonaan, tunnista 2 yksi vartti
    e = v.ennuste(TT, TT + 4 * 3600, TT)
    assert sorted(e) == [TT, TT + 7200, TT + 3 * 3600] and v.tunti(TT + 3600) == 50.0             # julkaistu tunti ei ole ennusteessa


def test_ennuste_korvautuu_kokonaan_vanhenee_ja_vanha_versio_hylataan():
    v = V()
    v.aseta_ennuste(ENN(100), TT, haettu=TT, versio=3)
    v.aseta_ennuste(ENN(10, TT + 3600), TT + 60, haettu=TT + 60, versio=4)
    assert len(v.ennusteet) == 10                                                                 # ei jäädy: uusi arvio korvaa koko vanhan
    with pytest.raises(HV.HintaVirhe, match="ennuste_vanhentunut"):
        v.aseta_ennuste(ENN(5), TT + 120, versio=3)
    for huono in ([[TT + 900, 1.0]], [[TT, float("nan")]], [[TT, 99999.0]], "x", [[TT]], ENN(200)):
        with pytest.raises(HV.HintaVirhe, match="ennuste_ei_kelpaa"):
            v.aseta_ennuste(huono, TT + 120, versio=9)
    assert len(v.ennusteet) == 10 and v.ennuste_versio == 4                                       # kelvoton toimitus ei muuttanut mitään
    assert v.ennuste(TT, TT + 86400, TT + 37 * 3600) == {} and v.ennuste_tila(TT + 37 * 3600)["vanhentunut"] is True   # yli 36 h vanha: ei käytetä
    v2 = V(v.tallennettava())
    assert v2.ennusteet == v.ennusteet and v2.ennuste_versio == 4 and V({"ennuste": "rikki"}).ennusteet == {}
    v3 = V()
    v3.aseta_ennuste([[TT - 7200, 1.0], [TT + 9 * 86400, 1.0], [TT + 3600, 2.0]], TT, versio=1)
    assert list(v3.ennusteet) == [TT + 3600]                                                       # mennyt ja liian kaukainen tunti pois


def test_sabotaasi_ennuste_sekoitettuna_hintoihin_huomataan(monkeypatch):
    oikea = V.hinta
    monkeypatch.setattr(V, "hinta", lambda self, t: oikea(self, t) if oikea(self, t) is not None else self.ennusteet.get(int(t) // 3600 * 3600))
    v = V()
    v.aseta_ennuste(ENN(10), TT, haettu=TT, versio=1)
    assert v.hinta(TT + 3600) is not None      # rikottuna arvio vuotaa hinnaksi: oikea koodi palauttaa None (testi yllä)


def test_jumissa_oleva_kuuntelija_ei_esta_muita(monkeypatch, tmp_path):
    """🔴 Katselmus 1.1.2027: kodinkoneen siirto, joka ei palaa, ei saa viedä hintoja latauskirjalta eikä pörssiohjaukselta."""
    monkeypatch.setattr(HV, "KUUNTELIJA_S", 0.02)

    async def kulku():
        h, saadut, portti = HV.HintaHallinta(Hass(tmp_path)), [], asyncio.Event()

        async def jumi():
            await portti.wait()
            saadut.append("jumi")

        async def porssi():
            saadut.append("porssi")

        async def kirja(x):
            saadut.append(("kirja", len(x)))

        async def kaatuu(_x):
            raise RuntimeError("x")
        h.lisaa_kuuntelija(jumi), h.lisaa_kuuntelija(porssi), h.lisaa_toimituskuuntelija(kaatuu), h.lisaa_toimituskuuntelija(kirja)
        import time
        t = int(time.time()) // 900 * 900
        r = await asyncio.wait_for(h.aseta({"hinnat": [[t, 5.0]], "haettu": t}), 2)
        assert r["uusia"] == 1 and sorted(map(str, saadut)) == ["('kirja', 1)", "porssi"] and len(h._tyot) == 1
        portti.set()
        for _ in range(5):
            await asyncio.sleep(0)
        assert "jumi" in saadut and not h._tyot                           # hidas tehtiin loppuun, ei peruttu
    asyncio.new_event_loop().run_until_complete(kulku())
