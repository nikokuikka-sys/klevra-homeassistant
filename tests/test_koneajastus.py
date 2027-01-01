"""🧺 Kodinkoneen kertakäynnistys halvimpaan hetkeen, laskenta kotona (Niko 1.1.2027): sama hetki kuin palvelimen laskemana, yksi ohjaaja, ei loputonta lykkäystä."""
import asyncio
import json
import pathlib
import types

import pytest

from test_silta import _lataa, hallinta

_lataa("porssiohjaus")
K = _lataa("koneajastus")
MALLIT = json.loads((pathlib.Path(__file__).parent / "kone-mallit.json").read_text())["mallit"]
H = 3600
T = 1_797_330_000 // H * H + 600                     # kymmenen yli
PYYNTO = {"tunnus": "kpesukone", "entiteetti": "button.pesukone_start", "kesto_min": 120}


def th(alku, hinnat):
    return {alku + i * H: float(h) for i, h in enumerate(hinnat)}


def test_sama_hetki_kuin_palvelimella():
    assert len(MALLIT) == 200 and sum(m["tulos"] is not None for m in MALLIT) > 120
    for m in MALLIT:
        i = K.ikkuna({t: h for t, h in m["hinnat"]}, m["kesto"], m["nyt"], m["takaraja"])
        assert (i and [i["alku"], pytest.approx(i["snt"], abs=0.002)]) == m["tulos"], m


def test_hinnaton_tunti_ei_ole_halvin():
    h = th(T // H * H, [9, 9, 9, 5, 0, 1, 9])
    del h[T // H * H + 4 * H]                           # klo + 4 ilman hintaa: 5 + ? ja ? + 1 eivät kelpaa
    assert K.ikkuna(h, 120, T, T + 30 * H) == {"alku": T // H * H + 5 * H, "loppu": T // H * H + 7 * H, "snt": 5.0}


@pytest.mark.parametrize("x, syy", [({"entiteetti": "switch.kiuas"}, "entiteetti_ei_kelpaa"), ({"tunnus": "klevra pesu"}, "tunnus_ei_kelpaa"), ({"kesto_min": 0}, "kesto_ei_kelpaa"), ({"kesto_min": True}, "kesto_ei_kelpaa"),
                                    ({"maaraaika": T - 1}, "maaraaika_ei_kelpaa"), ({"maaraaika": T + H}, "maaraaika_liian_lahella")])
def test_kelvoton_hylataan(x, syy):
    with pytest.raises(K.KoneVirhe, match=syy):
        K.Koneajastukset().uusi({**PYYNTO, **x}, {}, T)


def test_ilman_hintoja_palvelin_ajastaa():
    with pytest.raises(K.KoneVirhe, match="ei_hintoja"):
        K.Koneajastukset().uusi(PYYNTO, {}, T)


def test_siirto_vain_maaraajan_sisalla_eika_loputtomiin():
    """🔴 Joka päivä halvempi huominen: käynnistys ei lykkäänny yli luontihetken vuorokauden."""
    k, a = K.Koneajastukset(), T // H * H
    hinnat = th(a, [20] * 10)
    s = k.uusi(PYYNTO, hinnat, T)
    k.a[s["tunnus"]] = s
    nyt, siirtoja = T, 0
    for pv in range(5):
        hinnat.update(th(a + (10 + 12 * pv) * H, [15 - 3 * pv] * 12))
        for u in k.siirrot(hinnat, nyt):
            k.a[u["tunnus"]] = u
            siirtoja += 1
        if not k.a:
            break
        assert k.a["kpesukone"]["alku"] + 2 * H <= T + 26 * H
        nyt += 12 * H
    assert siirtoja and not k.a                       # käynnistyi


def test_halvempi_hetki_maaraajan_jalkeen_ei_kelpaa():
    k, a = K.Koneajastukset(), T // H * H
    k.a["kpesukone"] = k.uusi({**PYYNTO, "maaraaika": T + 5 * H}, th(a, [20] * 6), T)
    assert k.siirrot(th(a, [20] * 6 + [1] * 6), T) == []


def test_kymmenen_minuuttia_ennen_ei_enaa_siirreta():
    k, a = K.Koneajastukset(), T // H * H
    k.a["kpesukone"] = {**k.uusi({**PYYNTO, "maaraaika": T + 20 * H}, th(a, [20, 1, 1, 20]), T)}
    halvemmat = {**th(a, [20, 1, 1, 20]), **th(a + 4 * H, [0.1] * 4)}
    assert k.siirrot(halvemmat, a + H - 599) == [] and len(k.siirrot(halvemmat, a + H - 601)) == 1
    assert k.siirrot(halvemmat, a + H) == [] and not k.a


def test_pieni_ero_ei_siirra():
    k, a = K.Koneajastukset(), T // H * H
    k.a["kpesukone"] = k.uusi({**PYYNTO, "maaraaika": T + 20 * H}, th(a, [20, 1, 1, 20]), T)
    assert k.siirrot({**th(a, [20, 1, 1, 20]), **th(a + 4 * H, [0.97] * 4)}, T) == []


def test_paketti_on_sama_kerta_automaatio():
    p = K.paketti({"tunnus": "kx", "nimi": "Pesu", "entiteetti": "button.x", "alku": 1_797_289_200})
    assert p == {"tunnus": "kx", "nimi": "Pesu", "kello": "01:00", "paiva": "2026-12-15", "toiminnot": [{"entity_id": "button.x", "palvelu": "button.press", "data": {}}]}


# ── HA-kerros: kirjoitus, raukeaminen, hinnat ──

class Kerros:
    """koneajastus_ha.KoneajastusKoti ilman Home Assistantia: sama luokka, tynkä varasto ja hinnat."""

    def __init__(self, monkeypatch, hinnat):
        import sys
        st = types.ModuleType("homeassistant.helpers.storage")

        class Store:
            levy = None

            def __init__(self, *a):
                pass

            async def async_load(self):
                return json.loads(json.dumps(Store.levy)) if Store.levy else None

            async def async_save(self, d):
                Store.levy = json.loads(json.dumps(d))

        st.Store = Store
        for n in ("homeassistant", "homeassistant.helpers"):
            monkeypatch.setitem(sys.modules, n, sys.modules.get(n) or types.ModuleType(n))
        monkeypatch.setitem(sys.modules, "homeassistant.helpers.storage", st)
        self.M = _lataa("koneajastus_ha")
        self.nyt, self.h, self.kirjoitetut, self.kaatuu = T, dict(hinnat), [], False
        monkeypatch.setattr(self.M, "time", types.SimpleNamespace(time=lambda: self.nyt))
        self.kuuntelijat = []
        varasto = types.SimpleNamespace(vali=lambda a, b: [(t + i * 900, x) for t, x in self.h.items() if a <= t < b for i in range(4)], lisaa_kuuntelija=lambda f: self.kuuntelijat.append(f) or (lambda: self.kuuntelijat.remove(f)))
        self.hass = types.SimpleNamespace(data={"klevra_hinnat": varasto})

        async def kirjoita(p):
            if self.kaatuu:
                raise RuntimeError("liikaa_automaatioita")
            self.kirjoitetut.append(p)
        self.o = self.M.KoneajastusKoti(self.hass, kirjoita)


def aja(x):
    return asyncio.new_event_loop().run_until_complete(x)


def test_kerros_kirjoittaa_siirtaa_ja_raukeaa(monkeypatch):
    a = T // H * H
    k = Kerros(monkeypatch, th(a, [20, 5, 5, 20, 20]))
    aja(k.o.lataa())
    r = aja(k.o.aseta({**PYYNTO, "maaraaika": T + 20 * H}))
    assert r["alku"] == a + H and r["loppu"] == a + 3 * H and len(k.kirjoitetut) == 1
    k.h.update(th(a + 5 * H, [1] * 4))
    aja(k.kuuntelijat[0]())
    assert len(k.kirjoitetut) == 2 and k.kirjoitetut[1]["tunnus"] == "kpesukone" and k.kirjoitetut[1]["kello"] != k.kirjoitetut[0]["kello"]
    # Uudelleenkäynnistys: sääntö levyltä
    o2 = k.M.KoneajastusKoti(k.hass, k.o._kirjoita)
    aja(o2.lataa())
    assert o2.k.a == k.o.k.a
    # 🔴 Palvelin tai käyttäjä kirjoitti saman tunnuksen: koti ei enää siirrä
    aja(k.o.unohda("kpesukone"))
    k.h.update(th(a + 9 * H, [-5] * 4))
    aja(k.kuuntelijat[0]())
    assert len(k.kirjoitetut) == 2
    k.o.lopeta()


def test_kerros_epaonnistunut_siirto_jattaa_vanhan(monkeypatch):
    a = T // H * H
    k = Kerros(monkeypatch, th(a, [20, 5, 5, 20, 20]))
    aja(k.o.lataa())
    aja(k.o.aseta({**PYYNTO, "maaraaika": T + 20 * H}))
    k.h.update(th(a + 5 * H, [1] * 4))
    k.kaatuu = True
    aja(k.kuuntelijat[0]())
    assert k.o.k.a["kpesukone"]["alku"] == a + H
    with pytest.raises(RuntimeError):
        aja(k.o.aseta({**PYYNTO, "tunnus": "kuusi"}))
    assert "kuusi" not in k.o.k.a                     # sääntöä ei jää, jos automaatiota ei kirjoitettu


async def _heti(x):
    return x


def test_hallinta_yksi_ohjaaja_ja_rajaus():
    """🔴 `automaatio_kirjoita` ja `automaatio_poista` raukaisevat kodin säännön; kodin oma kirjoitus ei. Pörssitoiminnot toimivat, vaikka silta antaa aina `jaettu`-funktion."""
    unohdetut, kirjatut = [], []

    async def unohda(t):
        unohdetut.append(t)
    porssi = types.SimpleNamespace(kuvaus=lambda nakyma=True: {"saannot": []})
    hass = types.SimpleNamespace(data={"klevra_koneajastus": types.SimpleNamespace(unohda=unohda), "klevra_porssi": porssi, "klevra_alylataus": types.SimpleNamespace(kuvaus=lambda: [{"tunnus": "a"}])})
    h = hallinta.Hallinta(hass, jaettu=lambda e: True, rajattu=lambda: False)

    async def kirjoita(y, pois=()):
        kirjatut.append(y["id"])
        return {}
    h._kirjoita_klevran = kirjoita
    p = K.paketti({"tunnus": "kx", "nimi": "Pesu", "entiteetti": "button.x", "alku": T + H})
    aja(h._automaatio_kirjoita(p))
    assert unohdetut == ["kx"]
    aja(h._kone_kirjoita(p))
    assert unohdetut == ["kx"] and len(kirjatut) == 2
    h._lue_automaatiot = lambda: []
    h.hass.async_add_executor_job = lambda f, *a: _heti(f(*a))
    with pytest.raises(hallinta.Hylatty, match="automaatiota_ei_loydy"):
        aja(h._automaatio_poista({"tunnus": "ky"}))
    assert unohdetut == ["kx", "ky"]
    assert aja(h._porssi_tila({"nakyma": True})) == {"porssi": {"saannot": [], "lataus": [{"tunnus": "a"}]}}
    assert aja(h._porssi_tila({})) == {"porssi": {"saannot": []}}          # taustakysely: auton varaus ja latausajat eivät lähde kotoa
    h.rajattu = lambda: True
    with pytest.raises(hallinta.Hylatty, match="vain_omistaja"):
        aja(h._porssi_tila({}))
    h2 = hallinta.Hallinta(hass, jaettu=lambda e: False, rajattu=lambda: True)
    with pytest.raises(hallinta.Hylatty, match="laite_ei_jaettu"):
        aja(h2._kone_ajastus(PYYNTO))
