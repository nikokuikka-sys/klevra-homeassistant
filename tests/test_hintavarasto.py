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
