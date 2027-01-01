"""🧺 Kodinkoneen kertakäynnistys halvimpaan hetkeen, laskenta kotona (Niko 1.1.2027): sama hetki kuin palvelimen laskemana, yksi ohjaaja, ei loputonta lykkäystä."""
import asyncio
import json
import os
import pathlib
import selectors
import types

import pytest

from test_silta import _lataa, hallinta

_lataa("porssiohjaus")
K = _lataa("koneajastus")
MALLIT = json.loads((pathlib.Path(__file__).parent / "kone-mallit.json").read_text())["mallit"]
H = 3600
T = int(os.environ.get("KONE_T", 1_797_330_000)) // H * H + 600   # kymmenen yli; KONE_T = sama sarja toisena hetkenä (ajettu joka tunnille ja kellonsiirtoihin)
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


class _Selain(selectors.SelectSelector):
    """Kun mitään ei ole tehtävänä, kello hyppää seuraavaan ajastukseen: odotus ei vie oikeaa aikaa."""

    aika = 0.0

    def select(self, timeout=None):
        if timeout is None or timeout > 0:
            valmiit = super().select(0)
            if valmiit:
                return valmiit
            assert timeout is not None, "kaikki odottavat toisiaan"
            self.aika += timeout
            return []
        return super().select(timeout)


def aja(x):
    """🔴 Aikarajat mitataan testin omalla kellolla (1.1.2027: 20 ms:n raja oikealla kellolla punertui satunnaisesti, kun kone oli kuormittunut)."""
    selain = _Selain()
    silmukka = asyncio.SelectorEventLoop(selain)
    silmukka.time = lambda: selain.aika
    try:
        return silmukka.run_until_complete(x)
    finally:
        silmukka.close()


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


def test_hallinta_siirto_vain_ennallaan_olevaan_automaatioon(tmp_path, monkeypatch):
    """🔴 K1: käyttäjä poisti, sammutti tai muokkasi automaation Home Assistantissa → sitä ei kirjoiteta takaisin. Oikea hallinta ja oikea tiedosto."""
    monkeypatch.setattr(hallinta, "time", types.SimpleNamespace(time=lambda: T))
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


# ── Sähkökatko kesken kirjoituksen (katselmuksen K3) ──────────────────────

class Katko(BaseException):
    """Sähkö katkeaa: mikään Klevran `except Exception` ei ehdi tehdä mitään."""


class Talo:
    """Oikea hallinta.py, koneajastus_ha.py ja automations.yaml. Levy (Store) ja tiedosto säilyvät katkon yli, muisti ei. `kirjoitukset` = tiedoston kirjoitukset."""

    def __init__(self, monkeypatch, tmp_path):
        self.ker = Kerros(monkeypatch, {})                      # tynkä-Store ja testin kello
        self.M, self.tiedosto, self.kirjoitukset, self.katko, self.lue_kaatuu = self.ker.M, tmp_path / "automations.yaml", 0, None, False
        monkeypatch.setattr(hallinta, "time", types.SimpleNamespace(time=lambda: self.ker.nyt))
        self.a = T // H * H
        self.ker.h.update(th(self.a, [20, 5, 5, 20, 20]))
        self.kaynnista()

    def kaynnista(self):
        import yaml
        self.katko = None
        tilat = lambda d=None: [types.SimpleNamespace(entity_id="automation.x", state="on", attributes={"id": r["id"]}) for r in self.rivit()]
        hass = types.SimpleNamespace(data={"klevra_hinnat": self.ker.hass.data["klevra_hinnat"]}, async_add_executor_job=lambda f, *x: _heti(f(*x)), states=types.SimpleNamespace(async_all=tilat, get=lambda e: None),
                                     async_create_task=lambda c: asyncio.ensure_future(c), services=types.SimpleNamespace(async_call=lambda *x, **y: _heti(None)))
        self.h = hallinta.Hallinta(hass)
        self.h._automaatiotiedosto = lambda: str(self.tiedosto)
        self.h._siivoa_vanhentuneet = lambda r: (r, [])
        self.h._lataa_automaatiot = lambda: _heti(None)
        lue, kirjoita = self.h._lue_automaatiot, self.h._kirjoita_automaatiot

        def lukeminen():
            if self.lue_kaatuu:
                raise OSError("levy")
            return lue()

        def kirjoitus(rivit):
            if self.katko == "ennen_kirjoitusta":
                raise Katko
            kirjoita(rivit)
            self.kirjoitukset += 1
            if self.katko == "kirjoituksen_jalkeen":
                raise Katko
        self.h._lue_automaatiot, self.h._kirjoita_automaatiot = lukeminen, kirjoitus
        self.o = self.M.KoneajastusKoti(hass, self.h._kone_kirjoita, self.h._kone_siirra, self.h._kone_kumpi)
        aja(self.o.lataa())
        hass.data["klevra_koneajastus"] = self.o
        self.yaml = yaml

    def rivit(self):
        import yaml
        return (yaml.safe_load(self.tiedosto.read_text()) or []) if self.tiedosto.exists() else []

    def tila(self):
        return aja(self.h._kone_ajastus_tila({"tunnus": "kpesukone"}))["kone_ajastus"]

    def aseta(self, **x):
        return aja(self.o.aseta({**PYYNTO, "maaraaika": T + 20 * H, "siirto_maaraaikaan": True, **x}))

    def kellot(self):
        return [r["trigger"][0]["at"][:5] for r in self.rivit()]

    def hinnat(self, alku_h, hinta):
        self.ker.h.update(th(self.a + alku_h * H, [hinta] * 3))
        aja(self.o.hinnat_muuttui())

    def sahkokatko(self, kohta, teko):
        self.katko = kohta
        levy = json.dumps(self.levy())
        with pytest.raises(Katko):
            teko()
        return levy

    def levy(self):
        return self.M.Store.levy


def _kello(alku):
    return K.paketti({"tunnus": "kx", "nimi": "x", "entiteetti": "button.x", "alku": alku})["kello"]


@pytest.mark.parametrize("kohta, uusi", [("kirjoituksen_jalkeen", True), ("ennen_kirjoitusta", False)])
def test_sahkokatko_kesken_siirron(monkeypatch, tmp_path, kohta, uusi):
    """🔴 K3: käynnistyksen jälkeen sovellus näyttää sen ajan, jona kone oikeasti käynnistyy, ja käynnistyksiä on yksi."""
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    monkeypatch.setattr(t.o, "tasmaa", lambda: _heti(None))               # virta on poissa: mitään ei enää siivota ennen käynnistystä
    t.sahkokatko(kohta, lambda: t.hinnat(5, 1))
    n = t.kirjoitukset
    t.kaynnista()
    alku = t.a + (5 if uusi else 1) * H
    tila = t.tila()
    assert t.kellot() == [_kello(alku)] and tila["kello"] == _kello(alku) and tila["voi_siirtya"] is True
    assert (tila["siirto"] is not None) is uusi and len(t.o.ilmoitukset) == (1 if uusi else 0)   # käyttäjä saa tiedon siirrosta, jonka katko vei
    assert t.kirjoitukset == n and not t.o.k.aikeet                       # täsmäytys ei kirjoita automaatiota
    t.hinnat(9, -5)
    assert t.kellot() == [_kello(t.a + 9 * H)] and t.tila()["kello"] == _kello(t.a + 9 * H)      # sääntö elää: seuraava siirto toimii


@pytest.mark.parametrize("kohta", ["kirjoituksen_jalkeen", "ennen_kirjoitusta"])
@pytest.mark.parametrize("teko", ["poista", "muokkaa"])
def test_sahkokatkon_jalkeen_poistettu_ei_palaa(monkeypatch, tmp_path, kohta, teko):
    """🔴 Automaatio poistetaan tai muokataan ennen kuin Klevra käynnistyy: se ei palaa, eikä uusi hinta kirjoita sitä takaisin."""
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    monkeypatch.setattr(t.o, "tasmaa", lambda: _heti(None))
    t.sahkokatko(kohta, lambda: t.hinnat(5, 1))
    rivit = [] if teko == "poista" else [{**r, "triggers": r["trigger"], "trigger": None} for r in t.rivit()]
    t.tiedosto.write_text(t.yaml.safe_dump(rivit))
    t.kaynnista()
    assert t.tila() is None and t.o.ilmoitukset == [] and not t.o.k.a and not t.o.k.aikeet
    t.hinnat(9, -5)
    assert t.rivit() == rivit


@pytest.mark.parametrize("kohta, alku_h", [("kirjoituksen_jalkeen", 5), ("ennen_kirjoitusta", 1)])
def test_sahkokatko_kesken_uuden_asetuksen(monkeypatch, tmp_path, kohta, alku_h):
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    t.ker.h.update(th(t.a + 5 * H, [1] * 3))
    monkeypatch.setattr(t.o, "tasmaa", lambda: _heti(None))
    t.sahkokatko(kohta, t.aseta)
    t.kaynnista()
    assert t.kellot() == [_kello(t.a + alku_h * H)] and t.tila()["kello"] == _kello(t.a + alku_h * H) and t.tila()["voi_siirtya"] is True and t.o.ilmoitukset == []


def test_kaynnistynyt_kone_ei_kaynnisty_uudelleen(monkeypatch, tmp_path):
    """🔴 Katko kirjoituksen jälkeen, ja Home Assistant ajoi uuden hetken ennen kuin Klevra latautui: vanha hetki ei palaa voimaan."""
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    monkeypatch.setattr(t.o, "tasmaa", lambda: _heti(None))
    t.sahkokatko("kirjoituksen_jalkeen", lambda: t.hinnat(5, 1))
    t.ker.nyt, n = t.a + 5 * H + 60, t.kirjoitukset
    t.kaynnista()
    assert t.tila() is None and t.o.ilmoitukset == []
    t.hinnat(9, -5)
    assert t.kirjoitukset == n and not t.o.k.a


def test_lukematon_tiedosto_ei_paata_mitaan(monkeypatch, tmp_path):
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    monkeypatch.setattr(t.o, "tasmaa", lambda: _heti(None))
    t.sahkokatko("kirjoituksen_jalkeen", lambda: t.hinnat(5, 1))
    t.lue_kaatuu = True
    t.kaynnista()
    assert t.o.k.aikeet and t.o.k.a                                      # odottaa, ei arvaa
    n = t.kirjoitukset
    t.lue_kaatuu = False
    assert t.tila()["kello"] == _kello(t.a + 5 * H)                       # luku kertoo jo oikean hetken
    aja(t.o.hinnat_muuttui())
    assert not t.o.k.aikeet and t.tila()["kello"] == _kello(t.a + 5 * H) and t.kirjoitukset == n


@pytest.mark.parametrize("poistettu", [False, True])
def test_lukematon_tiedosto_ja_kirjoitus_joka_ei_ehtinyt(monkeypatch, tmp_path, poistettu):
    """Aie on kesken, mutta tiedostossa on yhä vanha hetki (tai ei mitään): aie ei peitä sitä, ja seuraava kierros siivoaa."""
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    monkeypatch.setattr(t.o, "tasmaa", lambda: _heti(None))
    t.sahkokatko("ennen_kirjoitusta", lambda: t.hinnat(5, 1))
    t.lue_kaatuu = True
    t.kaynnista()
    t.lue_kaatuu = False
    if poistettu:
        t.tiedosto.write_text("[]")
    assert (t.tila() or {}).get("kello") == (None if poistettu else _kello(t.a + H))
    t.ker.h.clear()                                                      # ei uutta siirtoa: pelkkä täsmäytys
    aja(t.o.hinnat_muuttui())
    assert not t.o.k.aikeet and bool(t.o.k.a) is not poistettu and len(t.rivit()) == (0 if poistettu else 1)


def test_levyjen_jarjestys_ei_ratkaise(monkeypatch, tmp_path):
    """Automaatio ehti levylle, mutta Klevran oma tallennus (aie mukaan lukien) ei: hetki näkyy silti oikein, kiinteänä."""
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    monkeypatch.setattr(t.o, "tasmaa", lambda: _heti(None))
    t.M.Store.levy = json.loads(t.sahkokatko("kirjoituksen_jalkeen", lambda: t.hinnat(5, 1)))
    t.kaynnista()
    assert t.tila()["kello"] == _kello(t.a + 5 * H) and t.tila()["voi_siirtya"] is False
    t.hinnat(9, -5)
    assert t.kellot() == [_kello(t.a + 5 * H)]


def test_sahkokatko_palvelimen_kirjoituksessa(monkeypatch, tmp_path):
    """Palvelin tai käyttäjä kirjoitti kiinteän hetken kodin säännön päälle, ja virta katkesi heti: kodin vanha sääntö ei peitä sitä."""
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    p = K.paketti({"tunnus": "kpesukone", "nimi": "Pesu", "entiteetti": "button.pesukone_start", "alku": t.a + 7 * H})
    t.sahkokatko("kirjoituksen_jalkeen", lambda: aja(t.h._automaatio_kirjoita(p)))
    t.kaynnista()
    assert t.tila()["kello"] == _kello(t.a + 7 * H) and t.tila()["voi_siirtya"] is False
    with pytest.raises(hallinta.Hylatty):
        aja(t.h._automaatio_kirjoita({**p, "kello": "99:99"}))             # kelvoton pyyntö ei muuta mitään
    assert t.kellot() == [_kello(t.a + 7 * H)]


# ── Kirjoitus tai lataus, joka ei palaa ───────────────────────────────────

ODOTUS_S = 300   # testin kellolla: pidempi kuin Klevran omat rajat (60 s ja 45 s)


def _jumi(t, monkeypatch):
    """Uudelleenlataus, joka odottaa `avaa`-merkkiä. Aikarajat ovat oikeat (RAJA_S, KONE_LATAUS_S). `ladattu` = mitä Home Assistantin muistissa on (tiedosto latauksen päättyessä)."""
    assert t.M.RAJA_S == 60 and hallinta.KONE_LATAUS_S == 45
    t.ladattu, t.latauksia = t.kellot(), 0

    async def lataa():
        t.latauksia += 1
        await t.avaa.wait()
        t.ladattu = t.kellot()
    t.h._lataa_automaatiot = lataa


@pytest.mark.parametrize("uusi_h, tiedostoon_h", [(5, 1), (0, 0)])
def test_lataus_ei_palaa(monkeypatch, tmp_path, uusi_h, tiedostoon_h):
    """🔴 Lukko vapautuu, ja tiedostoon jää AIKAISEMPI hetki: myöhästynyt lataus ei voi käynnistää konetta toista kertaa."""
    t = Talo(monkeypatch, tmp_path)
    t.a += 2 * H                                                         # molemmat hetket yli 10 min päässä
    t.ker.h.clear()
    t.ker.h.update(th(t.a, [20, 5, 5, 20, 20]))
    t.aseta()
    _jumi(t, monkeypatch)

    async def kulku():
        t.avaa = asyncio.Event()
        t.ker.h.update(th(t.a + uusi_h * H, [1] * 3) if uusi_h else {t.a: 1.0, t.a + H: 1.0})
        await asyncio.wait_for(t.o.hinnat_muuttui(), ODOTUS_S)                   # ei odota loputtomiin
        odotettu = _kello(t.a + tiedostoon_h * H)
        assert t.kellot() == [odotettu] and not t.o.k.aikeet and not t.o._lukko.locked() and not t.h.hass.data["klevra_automaatiolukko"].locked()
        assert (await t.h._kone_ajastus_tila({"tunnus": "kpesukone"}))["kone_ajastus"]["kello"] == odotettu
        n = t.kirjoitukset
        t.ker.h.update(th(t.a + 9 * H, [-5] * 3))
        await asyncio.wait_for(t.o.hinnat_muuttui(), ODOTUS_S)
        assert t.kirjoitukset == n and t.kellot() == [odotettu]           # lataus on yhä auki: uutta siirtoa ei aloiteta
        t.avaa.set()
        await t.h.hass.data["klevra_kone_lataus"]
        assert t.ladattu == [odotettu] and t.latauksia == 2               # myöhästynyt lataus sai ehkä vanhan sisällön: ladattiin vielä kerran
        await t.o.hinnat_muuttui()
        assert t.kellot() == t.ladattu == [_kello(t.a + 9 * H)]
    aja(kulku())


def test_lataus_kaatuu(monkeypatch, tmp_path):
    t = Talo(monkeypatch, tmp_path)
    t.aseta()

    async def kaatuu():
        raise RuntimeError("reload")
    t.h._lataa_automaatiot = kaatuu
    t.ker.h.update(th(t.a + 5 * H, [1] * 3))

    async def kulku():
        await t.o.hinnat_muuttui()
        await t.h.hass.data["klevra_kone_lataus"]
    aja(kulku())
    assert t.kellot() == [_kello(t.a + H)] and t.tila()["kello"] == _kello(t.a + H) and t.o.ilmoitukset == [] and not t.o.k.aikeet


def _talo_jumissa(monkeypatch, tmp_path):
    """Hetket vähintään 2 h päässä, hinnat siirtävät käynnistyksen 1 → 5 tunnista, ja lataus odottaa `avaa`-merkkiä."""
    t = Talo(monkeypatch, tmp_path)
    t.a += 2 * H
    t.ker.h.clear()
    t.ker.h.update(th(t.a, [20, 5, 5, 20, 20]))
    t.aseta()
    _jumi(t, monkeypatch)
    t.ker.h.update(th(t.a + 5 * H, [1] * 3))
    return t


@pytest.mark.parametrize("teko", ["poista", "muokkaa"])
def test_kayttaja_poistaa_latauksen_jumittaessa(monkeypatch, tmp_path, teko):
    """🔴 K2-B: Home Assistantin oma näkymä kirjoittaa tiedostoa ilman Klevran lukkoa. Poistettu tai muutettu ajastus ei palaa, eikä siitä ilmoiteta."""
    t = _talo_jumissa(monkeypatch, tmp_path)
    muutettu = []

    async def kulku():
        t.avaa = asyncio.Event()
        kello = t.h._lataa_automaatiot

        async def lataa():
            if not muutettu:                                             # käyttäjä ehtii väliin, kun Klevra odottaa latausta
                muutettu.append([] if teko == "poista" else [{**r, "alias": "Oma"} for r in t.rivit()])
                t.tiedosto.write_text(t.yaml.safe_dump(muutettu[0]))
            await kello()
        t.h._lataa_automaatiot = lataa
        await asyncio.wait_for(t.o.hinnat_muuttui(), ODOTUS_S)
        assert t.rivit() == muutettu[0] and not t.o.k.a and not t.o.k.aikeet
        t.ker.nyt = t.a + 9 * H
        t.avaa.set()
        await t.h.hass.data["klevra_kone_lataus"]
    aja(kulku())
    assert t.rivit() == muutettu[0] and t.ladattu == t.kellot() and t.o.ilmoitukset == [] and t.tila() is None


@pytest.mark.parametrize("nimi, tunti, laukesi, tila, ilmoitus", [
    ("ei käynnistynyt", 2, None, "on", True), ("vanha ajo viikolta", 2, -7 * 24, "on", True), ("käynnistyi", 2, 1, "on", False), ("hetki vielä edessä", 0, None, "on", False),
    ("käyttäjä sammutti", 2, None, "off", False), ("tila tuntematon", 2, None, "unavailable", False), ("automaatio puuttuu", 2, None, None, False)])
def test_myohainen_lataus_kertoo_jos_kone_ei_kaynnistynyt(monkeypatch, tmp_path, nimi, tunti, laukesi, tila, ilmoitus):
    """🔴 Ilmoitus vain, kun varmasti tiedetään: hetki on ohi, automaatio on ennallaan ja päällä eikä se ole lauennut."""
    from datetime import datetime, timezone
    t = _talo_jumissa(monkeypatch, tmp_path)

    async def kulku():
        t.avaa = asyncio.Event()
        await asyncio.wait_for(t.o.hinnat_muuttui(), ODOTUS_S)
        assert t.kellot() == [_kello(t.a + H)]
        a = {"id": "klevra_kpesukone", "last_triggered": None if laukesi is None else datetime.fromtimestamp(t.a + laukesi * H, timezone.utc)}
        if laukesi == 1:
            a["last_triggered"] = a["last_triggered"].isoformat()          # molemmat muodot kelpaavat
        t.h.hass.states.async_all = lambda d=None: [] if tila is None else [types.SimpleNamespace(entity_id="automation.x", state=tila, attributes=a)]
        t.ker.nyt = t.a + tunti * H
        t.avaa.set()
        await t.h.hass.data["klevra_kone_lataus"]
    aja(kulku())
    i = [x for x in t.o.ilmoitukset if x["laji"] == "kone_ei_kaynnistynyt"]
    assert len(i) == (1 if ilmoitus else 0), nimi
    if ilmoitus:
        k = _kello(t.a + H)
        assert i[0]["kello"] == k and i[0]["tunnus"] == "kpesukone" and i[0]["teksti"] == f"Kone ei käynnistynyt klo {int(k[:2])}.{k[3:]}. Käynnistä se itse tai ajasta uudelleen."
        aja(t.o.hinnat_muuttui())
        assert len(t.o.ilmoitukset) == 1                                  # kerran


@pytest.mark.parametrize("nakyy", [lambda n: n < 2, lambda n: n >= 2])
def test_laukesi_viimeisen_latauksen_tienoilla(monkeypatch, tmp_path, nakyy):
    """Kone käynnistyi, mutta viimeinen lataus hukkasi laukaisun ajan, tai kone käynnistyi vasta sen aikana: ei väärää ilmoitusta."""
    t = _talo_jumissa(monkeypatch, tmp_path)

    async def kulku():
        t.avaa = asyncio.Event()
        await asyncio.wait_for(t.o.hinnat_muuttui(), ODOTUS_S)
        from datetime import datetime, timezone
        t.h.hass.states.async_all = lambda d=None: [types.SimpleNamespace(entity_id="automation.x", state="on", attributes={"id": "klevra_kpesukone", "last_triggered": datetime.fromtimestamp(t.a + H, timezone.utc) if nakyy(t.latauksia) else None})]
        t.ker.nyt = t.a + 2 * H
        t.avaa.set()
        await t.h.hass.data["klevra_kone_lataus"]
        assert t.latauksia == 2
    aja(kulku())
    assert t.o.ilmoitukset == []


@pytest.mark.parametrize("myohassa", [False, True])
def test_kirjoitus_ei_palaa(monkeypatch, tmp_path, myohassa):
    """Levy jumissa: odotus päättyy, aie jää, ja tiedosto ratkaisee, kun kirjoitus päättyy. 🔴 Jos vanha hetki ehti mennä, uusi ei jää tiedostoon."""
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    _jumi(t, monkeypatch)
    aito = t.h.hass.async_add_executor_job
    t.ker.h.update(th(t.a + 5 * H, [1] * 3))

    async def kulku():
        levy, t.avaa = asyncio.Event(), asyncio.Event()
        t.avaa.set()

        async def saie(f, *a):
            if f is t.h._kirjoita_automaatiot:
                await levy.wait()
            return await aito(f, *a)
        t.h.hass.async_add_executor_job = saie
        await asyncio.wait_for(t.o.hinnat_muuttui(), ODOTUS_S)
        assert list(t.o.k.aikeet) == ["kpesukone"] and t.M.Store.levy["aikeet"] and not t.o._lukko.locked() and t.kellot() == [_kello(t.a + H)]
        await asyncio.wait_for(t.o.hinnat_muuttui(), ODOTUS_S)                   # seuraava toimitus ei jää jonoon eikä päätä aikeesta
        assert t.o.k.aikeet
        with pytest.raises(K.KoneVirhe, match="kirjoitus_kesken"):
            await asyncio.wait_for(t.o.aseta(PYYNTO), ODOTUS_S)                  # palvelin ajastaa kuten ennen
        if myohassa:
            t.ker.nyt = t.a + H + 5                                       # vanha hetki on jo ajettu
        levy.set()
        for _ in range(50):
            await asyncio.sleep(0)
        await t.o._jalki
    aja(kulku())
    assert not t.o.k.aikeet and not t.o._kesken and t.kellot() == [_kello(t.a + (1 if myohassa else 5) * H)]
    assert (t.tila() or {}).get("kello") == (None if myohassa else _kello(t.a + 5 * H))


def test_vanhentunut_odottaja_ei_kirjoita(monkeypatch, tmp_path):
    """Joku muu piti automaatiolukkoa yli aikarajan: siirto ei enää kirjoita, kun lukko vapautuu."""
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    _jumi(t, monkeypatch)
    n = t.kirjoitukset
    t.ker.h.update(th(t.a + 5 * H, [1] * 3))

    async def kulku():
        t.avaa = asyncio.Event()
        lukko = hallinta._automaatiolukko(t.h)
        async with lukko:
            await asyncio.wait_for(t.o.hinnat_muuttui(), ODOTUS_S)
            assert t.o.k.aikeet
        for _ in range(50):
            await asyncio.sleep(0)
        await t.o._jalki
    aja(kulku())
    assert t.kirjoitukset == n and not t.o.k.aikeet and t.tila()["kello"] == _kello(t.a + H)


def test_kaksi_hintatoimitusta_yhta_aikaa(monkeypatch, tmp_path):
    """Kaksi toimitusta päällekkäin: toinen ei tulkitse ensimmäisen siirtoa käyttäjän muutokseksi."""
    t = Talo(monkeypatch, tmp_path)
    t.aseta()
    t.ker.h.update(th(t.a + 5 * H, [1] * 3))

    async def molemmat():
        alku = t.h._kone_siirra

        async def hidas(v, u):
            await asyncio.sleep(0)
            return await alku(v, u)
        t.o._siirra = hidas
        await asyncio.gather(t.o.hinnat_muuttui(), t.o.hinnat_muuttui())
    aja(molemmat())
    assert t.tila()["kello"] == _kello(t.a + 5 * H) and t.tila()["voi_siirtya"] is True and t.kirjoitukset == 2


# ── Kellonaika, vuorokauden vaihde ja kellonsiirto ────────────────────────

def _hki(teksti):
    from datetime import datetime
    return int(datetime.fromisoformat(teksti).replace(tzinfo=K.HKI).timestamp())


@pytest.mark.parametrize("paiva", ["2027-01-01", "2027-07-01", "2027-03-27", "2027-03-28", "2027-10-30", "2027-10-31", "2026-12-31"])
def test_kaikki_kellonajat_ja_kellonsiirto(paiva):
    """Pyyntö joka 20. minuutti vuorokauden ajan, halvin tunti vuorollaan jokainen seuraavista 23:sta: kotiin kirjoitettu kello ja päivä tarkoittavat täsmälleen laskettua hetkeä."""
    hass = types.SimpleNamespace(config=types.SimpleNamespace(time_zone="Europe/Helsinki"))
    h, alku, jalkimmaisia = hallinta.Hallinta(hass), _hki(paiva), 0
    for nyt in range(alku, alku + 24 * H, 1200):
        a = nyt // H * H
        for halpa in range(1, 24):
            s = K.Koneajastukset().uusi({**PYYNTO, "kesto_min": 60}, th(a, [1 if i == halpa else 20 + i for i in range(30)]), nyt)
            p = K.paketti(s)
            assert nyt < s["alku"] == a + halpa * H and K.paketin_alku(p) == s["alku"], (nyt, halpa, p)
            assert ("kierros" in p) is (s["alku"] == _hki("2027-10-31T03:00") + H)
            jalkimmaisia += "kierros" in p
            r = h._automaatio_yaml(p)
            assert K.rivista("kpesukone", r)["alku"] == s["alku"] and h._kerta_paivasta(r) == p["paiva"]
            assert h._automaatio_yaml(K.paketti(K.rivista("kpesukone", r) | {"nimi": p["nimi"]})) == r
    assert (jalkimmaisia > 0) is (paiva in ("2027-10-30", "2027-10-31"))


@pytest.mark.parametrize("paiva, kello, vyohyke, kahdesti", [("2027-10-31", "03:00", "Europe/Helsinki", True), ("2027-10-31", "03:59", "Europe/Helsinki", True), ("2027-10-31", "02:59", "Europe/Helsinki", False),
                                                            ("2027-10-31", "04:00", "Europe/Helsinki", False), ("2027-10-30", "03:00", "Europe/Helsinki", False), ("2027-03-28", "03:30", "Europe/Helsinki", False),
                                                            ("2027-10-31", "02:30", "Europe/Stockholm", True), ("2027-10-31", "03:00", "Europe/Stockholm", False), ("2027-10-31", "03:00", None, True), ("2027-10-31", "03:00", "UTC", False)])
def test_ehto_muuttuu_vain_kahdesti_tulevalla_tunnilla(paiva, kello, vyohyke, kahdesti):
    """🔴 Muu rivi pysyy täsmälleen ennallaan: päivitys ei saa tehdä kodin ajastuksista «muuttuneita»."""
    h = hallinta.Hallinta(types.SimpleNamespace(config=types.SimpleNamespace(time_zone=vyohyke)))
    p = {"tunnus": "kx", "nimi": "Pesu", "paiva": paiva, "toiminnot": [{"entity_id": "button.x", "palvelu": "button.press", "data": {}}]}
    odotettu = "{{ now().strftime('%Y-%m-%d') == '" + paiva + "'" + (" and now().fold == 0" if kahdesti else "") + " }}"
    for muoto in ({"kello": kello}, {"laukaisimet": [{"laji": "kello", "kello": kello}]}):
        assert h._automaatio_yaml({**p, **muoto})["condition"] == [{"condition": "template", "value_template": odotettu}]


@pytest.mark.parametrize("nyt_h, kierros", [(-5, 0), (-1, 0), (0, 1), (0.5, 1)])
def test_palvelimen_kellonaika_kahdesti_tulevalla_tunnilla(monkeypatch, tmp_path, nyt_h, kierros):
    """Palvelin lähettää vain «03:00». Ennen sitä se on ensimmäinen, ja ensimmäisen mentyä ohi jälkimmäinen: kone käynnistyy kerran, ei jää käynnistymättä."""
    t, eka = Talo(monkeypatch, tmp_path), _hki("2027-10-31T03:00")
    t.ker.nyt = eka + nyt_h * H
    p = {k: v for k, v in K.paketti({"tunnus": "kpesukone", "nimi": "Pesu", "entiteetti": "button.pesukone_start", "alku": eka}).items() if k != "kierros"}
    aja(t.h._automaatio_kirjoita(p))
    assert K.rivista("kpesukone", t.rivit()[0])["alku"] == eka + kierros * H and t.tila()["kello"] == "03:00"


def _kerta(paiva, *kellot, muut=(), **x):
    h = hallinta.Hallinta(types.SimpleNamespace(config=types.SimpleNamespace(time_zone="Europe/Helsinki")))
    return h._automaatio_yaml({"tunnus": "kx", "nimi": "Pesu", "paiva": paiva, "laukaisimet": [{"laji": "kello", "kello": k} for k in kellot] + list(muut),
                               "toiminnot": [{"entity_id": "button.x", "palvelu": "button.press", "data": {}}], **x})


@pytest.mark.parametrize("kellot, nyt, estetyt", [
    (("03:20", "18:00"), None, ["03:20/1"]), (("18:00", "03:20"), 0.5, ["03:20/0"]), (("03:10", "03:50"), 0.5, ["03:10/0", "03:50/1"]), (("03:10", "03:50"), 1, ["03:10/0", "03:50/0"]), (("08:00", "18:00"), None, None)])
def test_ehto_koskee_vain_kahdesti_tulevaa_kellonaikaa(kellot, nyt, estetyt):
    """🔴 03.20 ja 18.00 samassa kerta-ajastuksessa: ehto `fold == 1` olisi estänyt illan laukaisun (katselmus 1.1.2027)."""
    r = _kerta("2027-10-31", *kellot, **({} if nyt is None else {"nyt": _hki("2027-10-31T03:00") + nyt * H}))
    loppu = "" if estetyt is None else " and (now().strftime('%H:%M/') ~ now().fold) not in [" + ", ".join(f"'{x}'" for x in estetyt) + "]"
    assert r["condition"][0]["value_template"] == "{{ now().strftime('%Y-%m-%d') == '2027-10-31'" + loppu + " }}" and [x["at"][:5] for x in r["trigger"]] == list(kellot)


@pytest.mark.parametrize("paiva, kellot, tulos", [("2027-03-28", ["03:00"], ["04:00:00"]), ("2027-03-28", ["03:59"], ["04:00:00"]), ("2027-03-28", ["02:59"], ["02:59:00"]), ("2027-03-28", ["04:00"], ["04:00:00"]),
                                                  ("2027-03-28", ["03:30", "04:00", "18:00"], ["04:00:00", "18:00:00"]), ("2027-03-28", ["18:00", "18:00"], ["18:00:00"] * 2), ("2027-03-29", ["03:30"], ["03:30:00"])])
def test_kevaalla_olematon_tunti_siirtyy_neljaan(paiva, kellot, tulos):
    """🔴 Klo 3.00–3.59 ei ole olemassa 28.3.: ajastus ei laukeaisi lainkaan. Ehto pysyy tavallisena."""
    r = _kerta(paiva, *kellot)
    assert [x["at"] for x in r["trigger"]] == tulos and r["condition"] == [{"condition": "template", "value_template": "{{ now().strftime('%Y-%m-%d') == '" + paiva + "' }}"}]


def test_toistuva_ajastus_ei_muutu():
    for paivat in (None, [0]):
        r = _kerta(None, "03:30", **({} if paivat is None else {"paivat": paivat}))
        assert r["trigger"] == [{"platform": "time", "at": "03:30:00"}] and "fold" not in json.dumps(r)
