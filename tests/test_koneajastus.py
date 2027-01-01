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
    """🔴 Joka päivä halvempi huominen: käynnistys ei lykkäänny yli määräajan."""
    k, a = K.Koneajastukset(), T // H * H
    hinnat = th(a, [20] * 10)
    s = k.uusi({**PYYNTO, "maaraaika": T + 26 * H, "siirto_maaraaikaan": True}, hinnat, T)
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
    k.a["kpesukone"] = k.uusi({**PYYNTO, "maaraaika": T + 5 * H, "siirto_maaraaikaan": True}, th(a, [20] * 6), T)
    assert k.siirrot(th(a, [20] * 6 + [1] * 6), T) == []


def test_ilman_lupaa_hetki_ei_siirry_ja_enimmaissiirto_rajaa():
    """Katselmus 1.1.2027 (K2): ilman määräaikaa käynnistys siirtyi tunnista 17 tuntiin."""
    a = T // H * H
    alku, uudet = th(a, [20, 5, 5, 20, 20]), {**th(a, [20, 5, 5, 20, 20]), **th(a + 5 * H, [3] * 3), **th(a + 17 * H, [0] * 4)}
    def siirto(**x):
        k = K.Koneajastukset()
        k.a["kpesukone"] = k.uusi({**PYYNTO, **x}, alku, T)
        k = K.Koneajastukset(json.loads(json.dumps(k.talteen())))      # säilyy uudelleenkäynnistyksen yli
        return [(u["alku"] - a) // H for u in k.siirrot(uudet, T)]
    assert siirto() == [] and siirto(siirto_max_min=0) == []            # luvattu kellonaika pitää
    assert siirto(siirto_max_min=300) == [5] and siirto(siirto_max_min=300, maaraaika=T + 5 * H) == []
    # 🔴 pelkkä määräaika ei ole lupa; «saa, kunhan valmis klo X» on oma kenttänsä, ja se vaatii määräajan ja täsmälleen arvon True
    assert siirto(maaraaika=T + 20 * H) == [] and siirto(maaraaika=T + 20 * H, siirto_max_min=0) == []
    assert siirto(maaraaika=T + 20 * H, siirto_maaraaikaan=True) == [17] and siirto(maaraaika=T + 20 * H, siirto_max_min=300) == [5]
    assert siirto(siirto_maaraaikaan=True) == [] and siirto(maaraaika=T + 20 * H, siirto_maaraaikaan="true") == [] and siirto(maaraaika=T + 20 * H, siirto_maaraaikaan=False) == []
    assert siirto(maaraaika=T + 20 * H, siirto_maaraaikaan=True, siirto_max_min=300) == [5] and siirto(maaraaika=T + 20 * H, siirto_maaraaikaan=True, siirto_max_min=0) == []
    k = K.Koneajastukset()                                              # raja on ensimmäisestä hetkestä, ei edellisestä siirrosta
    k.a["kpesukone"] = k.uusi({**PYYNTO, "siirto_max_min": 300}, alku, T)
    k.a["kpesukone"] = k.siirrot(uudet, T)[0]
    assert k.siirrot({**uudet, **th(a + 8 * H, [-5] * 4)}, T) == []
    vanha = {"saannot": [{"tunnus": "kx", "entiteetti": "button.x", "alku": a + H, "takaraja": a + 30 * H, "kesto_min": 60, "snt": 9}]}
    assert K.Koneajastukset(vanha).siirrot(uudet, T) == []               # tallenne ilman lupaa: ei siirretä
    for huono in (-1, 1441, True, "60"):
        with pytest.raises(K.KoneVirhe, match="siirto_ei_kelpaa"):
            K.Koneajastukset().uusi({**PYYNTO, "siirto_max_min": huono}, alku, T)


def test_kymmenen_minuuttia_ennen_ei_enaa_siirreta():
    k, a = K.Koneajastukset(), T // H * H
    k.a["kpesukone"] = {**k.uusi({**PYYNTO, "maaraaika": T + 20 * H, "siirto_maaraaikaan": True}, th(a, [20, 1, 1, 20]), T)}
    halvemmat = {**th(a, [20, 1, 1, 20]), **th(a + 4 * H, [0.1] * 4)}
    assert k.siirrot(halvemmat, a + H - 599) == [] and len(k.siirrot(halvemmat, a + H - 601)) == 1
    assert k.siirrot(halvemmat, a + H) == [] and not k.a


def test_pieni_ero_ei_siirra():
    k, a = K.Koneajastukset(), T // H * H
    k.a["kpesukone"] = k.uusi({**PYYNTO, "maaraaika": T + 20 * H, "siirto_maaraaikaan": True}, th(a, [20, 1, 1, 20]), T)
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

        async def siirra(vanha, uusi):
            if self.kaatuu:
                raise RuntimeError("liikaa_automaatioita")
            if self.tulos == "siirretty":
                self.kirjoitetut.append(uusi)
            return self.tulos
        self.tulos, self.siirra, self.lahetykset = "siirretty", siirra, 0

        async def heti():
            self.lahetykset += 1
        self.hass.async_create_task = lambda c: asyncio.ensure_future(c)
        self.hass.data["klevra"] = {"m": types.SimpleNamespace(laheta_ilmoitukset_heti=heti)}
        self.o = self.M.KoneajastusKoti(self.hass, kirjoita, siirra)


def aja(x):
    return asyncio.new_event_loop().run_until_complete(x)


def test_kerros_kirjoittaa_siirtaa_ja_raukeaa(monkeypatch):
    a = T // H * H
    k = Kerros(monkeypatch, th(a, [20, 5, 5, 20, 20]))
    aja(k.o.lataa())
    r = aja(k.o.aseta({**PYYNTO, "maaraaika": T + 20 * H, "siirto_maaraaikaan": True}))
    assert r["alku"] == a + H and r["loppu"] == a + 3 * H and len(k.kirjoitetut) == 1
    k.h.update(th(a + 5 * H, [1] * 4))
    aja(k.kuuntelijat[0]())
    assert len(k.kirjoitetut) == 2 and k.kirjoitetut[1]["tunnus"] == "kpesukone" and k.kirjoitetut[1]["kello"] != k.kirjoitetut[0]["kello"]
    # Siirrosta kerrotaan: vanha ja uusi kellonaika, yksi rivi konetta kohden, rivi poistuu vasta lähetyksen jälkeen
    i = k.o.ilmoitukset
    assert len(i) == 1 and i[0]["laji"] == "kone_siirto" and i[0]["vanha"]["kello"] == k.kirjoitetut[0]["kello"] and i[0]["uusi"]["kello"] == k.kirjoitetut[1]["kello"] and k.o.ilmoitukset[0] is i[0]
    k.nyt += 3601
    assert k.o.ilmoitukset == []
    k.nyt -= 3601
    # Uudelleenkäynnistys: sääntö levyltä
    o2 = k.M.KoneajastusKoti(k.hass, k.o._kirjoita, k.siirra)
    aja(o2.lataa())
    assert o2.k.a == k.o.k.a
    # 🔴 Palvelin tai käyttäjä kirjoitti saman tunnuksen: koti ei enää siirrä
    aja(k.o.unohda("kpesukone"))
    k.h.update(th(a + 9 * H, [-5] * 4))
    aja(k.kuuntelijat[0]())
    assert len(k.kirjoitetut) == 2
    k.o.lopeta()


@pytest.mark.parametrize("tulos, jaa", [("muuttunut", False), ("ei_tiedossa", True)])
def test_kerros_kayttajan_muutos_raukaisee_saannon(monkeypatch, tulos, jaa):
    a = T // H * H
    k = Kerros(monkeypatch, th(a, [20, 5, 5, 20, 20]))
    aja(k.o.lataa())
    aja(k.o.aseta({**PYYNTO, "maaraaika": T + 20 * H, "siirto_maaraaikaan": True}))
    k.tulos = tulos
    k.h.update(th(a + 5 * H, [1] * 4))
    aja(k.kuuntelijat[0]())
    assert len(k.kirjoitetut) == 1 and ("kpesukone" in k.o.k.a) is jaa and k.o.ilmoitukset == []
    assert not jaa or k.o.k.a["kpesukone"]["alku"] == a + H


def test_hallinta_siirto_vain_ennallaan_olevaan_automaatioon(tmp_path):
    """🔴 K1: käyttäjä poisti, sammutti tai muokkasi automaation Home Assistantissa → sitä ei kirjoiteta takaisin. Oikea hallinta ja oikea tiedosto."""
    import yaml
    tila = {"s": "on"}
    st = lambda: [] if tila["s"] is None else [types.SimpleNamespace(entity_id="automation.pesu", state=tila["s"], attributes={"id": "klevra_kx"})]
    hass = types.SimpleNamespace(data={}, states=types.SimpleNamespace(async_all=lambda d=None: st(), get=lambda e: None), async_add_executor_job=lambda f, *a: _heti(f(*a)))
    h = hallinta.Hallinta(hass)
    tiedosto = tmp_path / "automations.yaml"
    h._automaatiotiedosto = lambda: str(tiedosto)
    h._tarkista_suojatut = lambda u: None
    h._siivoa_vanhentuneet = lambda r: (r, [])

    async def lataa():
        pass
    h._lataa_automaatiot = lataa
    p = lambda alku: K.paketti({"tunnus": "kx", "nimi": "Pesu", "entiteetti": "button.x", "alku": alku})
    v, u = p(T + H), p(T + 9 * H)
    lue = lambda: yaml.safe_load(tiedosto.read_text()) or []
    oma = {"id": "oma", "alias": "Käyttäjän oma"}

    def alkuun():
        tiedosto.write_text(yaml.safe_dump([oma]))
        tila["s"] = "on"
        aja(h._kone_kirjoita(v))
        return lue()
    alku = alkuun()
    assert len(alku) == 2 and aja(h._kone_siirra(v, u)) == "siirretty" and lue() != alku and lue()[0] == oma
    alkuun()
    tiedosto.write_text(yaml.safe_dump([oma]))                          # poistettu
    assert aja(h._kone_siirra(v, u)) == "muuttunut" and lue() == [oma]
    muokattu = alkuun()
    muokattu[1]["alias"] = "Pesu, oma nimi"
    tiedosto.write_text(yaml.safe_dump(muokattu))                       # muokattu
    assert aja(h._kone_siirra(v, u)) == "muuttunut" and lue() == muokattu
    alku = alkuun()
    for s, odotus in (("off", "muuttunut"), ("unavailable", "ei_tiedossa"), (None, "ei_tiedossa")):   # sammutettu; käynnistyy
        tila["s"] = s
        assert aja(h._kone_siirra(v, u)) == odotus and lue() == alku


def test_kerros_epaonnistunut_siirto_jattaa_vanhan(monkeypatch):
    a = T // H * H
    k = Kerros(monkeypatch, th(a, [20, 5, 5, 20, 20]))
    aja(k.o.lataa())
    aja(k.o.aseta({**PYYNTO, "maaraaika": T + 20 * H, "siirto_maaraaikaan": True}))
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


def test_ajastuksen_tila_on_vain_lukua(tmp_path, monkeypatch):
    """`kone_ajastus_tila`: sovittu muoto; käyttäjän poistama, sammuttama tai muokkaama ja jo käynnistynyt → None; tuntematon → virhe. Sääntö ei raukea."""
    import yaml
    tila, tiedosto = {"s": "on"}, tmp_path / "automations.yaml"
    st = lambda d=None: [] if tila["s"] is None else [types.SimpleNamespace(entity_id="automation.pesu", state=tila["s"], attributes={"id": "klevra_kx"})]
    k = K.Koneajastukset()
    hass = types.SimpleNamespace(data={"klevra_koneajastus": types.SimpleNamespace(k=k)}, states=types.SimpleNamespace(async_all=st, get=lambda e: None), async_add_executor_job=lambda f, *a: _heti(f(*a)))
    h = hallinta.Hallinta(hass)
    monkeypatch.setattr(hallinta, "time", types.SimpleNamespace(time=lambda: T))
    h._automaatiotiedosto = lambda: str(tiedosto)
    a = T // H * H
    s = k.uusi({"tunnus": "kx", "entiteetti": "button.x", "kesto_min": 60, "maaraaika": T + 20 * H, "siirto_maaraaikaan": True, "nimi": "Pesu"}, th(a, [9, 5]), T)
    k.a["kx"] = s
    kirjoita = lambda x: tiedosto.write_text(yaml.safe_dump([h._automaatio_yaml(K.paketti(x))]))
    kysy = lambda: aja(h._kone_ajastus_tila({"tunnus": "kx"}))["kone_ajastus"]
    kirjoita(s)
    hetki = {n: K.paketti(s)[n] for n in ("kello", "paiva")}
    assert kysy() == {"tunnus": "kx", **hetki, "voi_siirtya": True, "siirto_max_min": None, "maaraaika": T + 20 * H, "siirto": None}
    for teko, arvo in (("off", None), ("on", hetki["kello"])):
        tila["s"] = teko
        assert (kysy() or {}).get("kello") == arvo
    for s2 in (None, "unavailable"):
        tila["s"] = s2
        with pytest.raises(hallinta.Hylatty, match="ajastuksen_tila_ei_tiedossa"):
            kysy()
    tila["s"] = "on"
    kirjoita({**s, "nimi": "Muokattu"})
    assert kysy() is None and "kx" in k.a                                # vain luku: sääntö jää siirron tarkistettavaksi
    tiedosto.write_text("[]")
    assert kysy() is None and tiedosto.read_text() == "[]"
    # Palvelimen tai käyttäjän kiinteä hetki ilman kodin sääntöä
    k.a.clear()
    kirjoita(s)
    assert kysy() == {"tunnus": "kx", **hetki, "voi_siirtya": False, "siirto_max_min": 0.0, "maaraaika": None, "siirto": None}
    monkeypatch.setattr(hallinta, "time", types.SimpleNamespace(time=lambda: s["alku"]))
    assert kysy() is None                                                # käynnistyi
    h.jaettu = lambda e: False
    monkeypatch.setattr(hallinta, "time", types.SimpleNamespace(time=lambda: T))
    with pytest.raises(hallinta.Hylatty, match="laite_ei_jaettu"):
        kysy()
    with pytest.raises(hallinta.Hylatty, match="tunnus_ei_kelpaa"):
        aja(h._kone_ajastus_tila({"tunnus": "../x"}))
