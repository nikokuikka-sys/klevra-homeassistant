"""🚗📒 Ajokirjan Home Assistant -kerros (HALLINTA 144): kerrytys tiedostoon, vain tila seuraimesta, käyttöönotto, merkintä, lukitus ja poisto.
Home Assistant korvataan pienellä tyngällä: testi ajaa oikean kerroksen oikeaa tiedostoa vasten."""
import asyncio
import importlib.util
import json
import pathlib
import sys
import types

import pytest

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
T = 1_796_076_000   # 1.12.2026 klo 00.00 Suomen aikaa
MIN = 60
VARASTOT = {}
M, S = "sensor.auto_odometer", "device_tracker.auto_parked_location"


def _lataa():
    for nimi in ("homeassistant", "homeassistant.helpers", "homeassistant.helpers.event", "homeassistant.helpers.storage"):
        sys.modules.setdefault(nimi, types.ModuleType(nimi))
    ev, st = sys.modules["homeassistant.helpers.event"], sys.modules["homeassistant.helpers.storage"]
    ev.async_track_state_change_event = lambda hass, idt, fn: (hass.kuuntelut.append((list(idt), fn)) or (lambda: None))
    ev.async_track_time_interval = lambda hass, fn, vali: (lambda: None)

    class Store:
        def __init__(self, hass, versio, avain):
            self.avain = avain

        async def async_load(self):
            return json.loads(json.dumps(VARASTOT.get(self.avain))) if self.avain in VARASTOT else None

        async def async_save(self, d):
            VARASTOT[self.avain] = json.loads(json.dumps(d))

    st.Store = Store
    paketti = sys.modules.setdefault("klevra_ak", types.ModuleType("klevra_ak"))
    paketti.__path__ = [str(JUURI)]
    ulos = {}
    for nimi in ("ajokirja", "ajokirja_ha"):
        spec = importlib.util.spec_from_file_location(f"klevra_ak.{nimi}", JUURI / f"{nimi}.py")
        m = importlib.util.module_from_spec(spec)
        sys.modules[f"klevra_ak.{nimi}"] = m
        spec.loader.exec_module(m)
        ulos[nimi] = m
    return ulos["ajokirja"], ulos["ajokirja_ha"]


K, H = _lataa()


class Attribuutit(dict):
    """Seuraimen attribuutit: jokainen luku kirjataan, jotta testi näkee, ettei koordinaatteja lueta."""
    luetut = []

    def get(self, avain, oletus=None):
        Attribuutit.luetut.append(avain)
        return super().get(avain, oletus)

    def __getitem__(self, avain):
        Attribuutit.luetut.append(avain)
        return super().__getitem__(avain)


class Tila:
    def __init__(self, eid, arvo, yksikko=None):
        self.entity_id, self.state = eid, str(arvo)
        self.attributes = Attribuutit({"unit_of_measurement": yksikko, "latitude": 60.1, "longitude": 24.9, "speed": 80, "heading": 10})


class Hass:
    def __init__(self, kansio):
        self.kansio, self.kuuntelut, self.kutsut, self.data = kansio, [], [], {}
        self.config = types.SimpleNamespace(path=lambda *osat: str(pathlib.Path(kansio, *osat)))
        self.states = types.SimpleNamespace(get=lambda eid: self.tilat.get(eid))
        self.tilat = {M: Tila(M, 48210.0, "km"), S: Tila(S, "home"), "sensor.teho": Tila("sensor.teho", 5, "W")}
        self.services = types.SimpleNamespace(async_call=lambda *a, **k: self.kutsut.append(a))

    async def async_add_executor_job(self, fn, *a):
        return fn(*a)


def aja(coro):
    return asyncio.run(coro)


AUTO = {"tunnus": "auto1", "mittari": M, "sijainti": S, "nimi": "Pikkuauto"}


async def _kirja(hass, kello, monkeypatch):
    monkeypatch.setattr(H.time, "time", lambda: kello[0])
    k = H.AjoKirja(hass)
    await k.lataa()
    return k


async def _hav(k, kello, min_, km=None, paikka="__ennallaan__"):
    """Yksi havainto: tila muuttuu ja Home Assistant lähettää tapahtuman; ilman muutosta ajetaan viiden minuutin kierros."""
    kello[0] = T + min_ * MIN
    muuttui = None
    if km is not None and str(km) != k.hass.tilat[M].state:
        k.hass.tilat[M] = muuttui = Tila(M, km, "km")
    if paikka != "__ennallaan__" and str(paikka) != k.hass.tilat[S].state:
        k.hass.tilat[S] = muuttui = Tila(S, paikka)
    if muuttui is not None:
        await k._tila(types.SimpleNamespace(data={"new_state": muuttui}))
    else:
        await k._tick()


async def _paiva(k, kello):
    """Koti → Honkala 24,0 km, tunnin seisonta, Honkala → koti 24,0 km."""
    for m in range(0, 500, 5):
        await _hav(k, kello, m)
    await _hav(k, kello, 500, paikka="not_home")
    await _hav(k, kello, 505, 48215.2); await _hav(k, kello, 515, 48228.0); await _hav(k, kello, 525, 48234.0)
    await _hav(k, kello, 530, paikka="Honkala")
    for m in range(535, 600, 5):
        await _hav(k, kello, m)
    await _hav(k, kello, 600, 48240.0, "not_home"); await _hav(k, kello, 610, 48258.0, "home")
    for m in range(615, 660, 5):
        await _hav(k, kello, m)


def _rivit(tmp_path, nimi="2026-12"):
    return [json.loads(r) for r in (tmp_path / "klevra_ajokirja" / "auto1" / f"{nimi}.jsonl").read_text().splitlines()]


def test_kerrytys_vain_valttamaton_ei_attribuutteja_ei_palvelukutsuja(tmp_path, monkeypatch):
    VARASTOT.clear()
    Attribuutit.luetut = []
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        assert hass.kuuntelut[-1][0] == sorted([M, S])
        await _paiva(k, kello)
        return await k.tila({})

    tila = aja(kulku())
    rivit = _rivit(tmp_path)
    assert all(set(r) == {"laji", "t", "km", "p", "e"} for r in rivit)                   # lukema, aika ja paikan tunnus: ei muuta
    assert [r["km"] for r in rivit if r["km"] != 48210.0][-1] == 48258.0 and len(rivit) < 12   # seisonta ei tee rivejä
    assert set(Attribuutit.luetut) == {"unit_of_measurement"}                            # koordinaatteja, nopeutta tai suuntaa ei lueta
    assert "60.1" not in json.dumps(rivit) and "24.9" not in json.dumps(rivit) and "60.1" not in json.dumps(VARASTOT)
    assert hass.kutsut == []                                                             # ei yhtään palvelukutsua, ei komentoa autolle
    a = tila["autot"][0]
    assert a["keruu"] is True and a["kertynyt_alkaen"] == "2026-12" and a["kirja_alkaen"] is None and a["lukema_km"] == 48258.0 and a["sailytys_kk"] == 24
    assert "ajot" not in json.dumps(tila)                                                # tila ei kerro ajoja


def test_ilman_kirjaa_ei_ajoja_ja_takautuva_kayttoonotto_tuo_ne_merkitsemattomina(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        ennen = await k.kuu({"auto": "auto1", "kuukausi": "2026-12"})
        with pytest.raises(H.KirjaVirhe, match="kirja_ei_kaytossa"):
            await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": "a482100", "tyyppi": "oma"})
        kello[0] = T + 40 * 86400                                                        # tammikuussa: kirja otetaan käyttöön joulukuusta alkaen
        with pytest.raises(H.KirjaVirhe, match="kuukausi_ei_kelpaa"):
            await k.kayttoon({"auto": "auto1", "alkaen": "2027-03"})                     # tulevaa kuukautta ei voi valita
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        return ennen, await k.kuu({"auto": "auto1", "kuukausi": "2026-12"}), await k.tila({})

    ennen, jalkeen, tila = aja(kulku())
    assert ennen == {"kaytossa": False, "kuukausi": "2026-12", "auto": "auto1"}
    assert jalkeen["km"] == {"tyo": 0.0, "oma": 0.0, "merkitsematta": 48.0, "aukko": 0.0, "yhteensa": 48.0}
    assert [(a["lahto"], a["maaranpaa"], a["tyyppi"]) for a in jalkeen["ajot"]] == [("home", "Honkala", None), ("Honkala", "home", None)]
    assert tila["autot"][0]["kirja_alkaen"] == "2026-12"


def test_merkinta_oma_ajo_riisuu_paikat_levylta_ja_lukitus(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        kello[0] = T + 40 * 86400
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        with pytest.raises(H.KirjaVirhe, match="tarkoitus_puuttuu"):
            await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": "a482100", "tyyppi": "tyo"})
        with pytest.raises(H.KirjaVirhe, match="ajoa_ei_loydy"):
            await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": "a1", "tyyppi": "oma"})
        with pytest.raises(H.KirjaVirhe, match="merkitsematta"):
            await k.lukitse({"auto": "auto1", "kuukausi": "2026-12"})
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": "a482100", "tyyppi": "tyo", "tarkoitus": "Toimitus asiakkaalle", "maaranpaa": "Honkalan paja"})
        v = await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": "a482340", "tyyppi": "oma"})
        lukittu = await k.lukitse({"auto": "auto1", "kuukausi": "2026-12"})
        with pytest.raises(H.KirjaVirhe, match="kuukausi_lukittu"):
            await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": "a482340", "tyyppi": "tyo", "tarkoitus": "x"})
        auki = await k.lukitse({"auto": "auto1", "kuukausi": "2026-12", "avaa": True})
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": "a482340", "tyyppi": "tyo", "tarkoitus": "Paluu asiakkaalta"})
        return v, lukittu, auki, await k.lukitse({"auto": "auto1", "kuukausi": "2026-12"})

    v, lukittu, auki, uusi = aja(kulku())
    assert v["km"] == {"tyo": 24.0, "oma": 24.0, "merkitsematta": 0.0, "aukko": 0.0, "yhteensa": 48.0}
    assert "maaranpaa" not in v["ajot"][1] and v["ajot"][0]["maaranpaa"] == "Honkalan paja"
    assert lukittu["lukittu"] and lukittu["versio"] == 1 and not auki["lukittu"] and uusi["lukittu"] and uusi["versio"] == 2 and uusi["tarkiste"] != lukittu["tarkiste"]
    rivit = _rivit(tmp_path)
    paluu = [r for r in rivit if r["km"] in (48240.0, 48258.0)]
    assert paluu and all(r["p"] is None for r in paluu)                                  # oman ajon määränpää ei ole enää levyllä
    assert any(r["p"] == "Honkala" for r in rivit)                                       # työajon määränpää säilyy
    kirja = _rivit(tmp_path, "kirja")
    assert [r["laji"] for r in kirja] == ["kaytto", "merkinta", "merkinta", "lukko", "avaus", "merkinta", "lukko"]   # mitään ei ylikirjoiteta
    assert "kuljettaja" not in json.dumps(kirja).replace("muu_kuljettaja", "")           # nimeä ei tallenneta kotiin


def test_uudelleenkaynnistys_ei_tee_seisonnasta_aukkoa_ja_katko_on_aukko(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        for m in range(0, 300, 5):
            await _hav(k, kello, m)
        k.pura()
        k2 = await _kirja(hass, kello, monkeypatch)                                      # 🔄 uusi olio lukee muistin varastosta
        await _hav(k2, kello, 300)
        await _hav(k2, kello, 305, 48220.0, "not_home")                                  # 10 km heti käynnistyksen jälkeen: ajo, ei aukko
        hass.tilat[M] = Tila(M, "unavailable", "km")                                     # anturi poissa kolme tuntia
        await k2._tila(types.SimpleNamespace(data={"new_state": hass.tilat[M]}))          # tapahtuma ilman lukemaa: ei riviä, ei virhettä
        for m in range(310, 490, 5):
            await _hav(k2, kello, m)
        await _hav(k2, kello, 490, 48260.0)                                              # palaa: mittari kasvoi 40 km katkon aikana
        await k2.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        return await k2.kuu({"auto": "auto1", "kuukausi": "2026-12"})

    v = aja(kulku())
    assert [a["km"] for a in v["ajot"]] == [10.0] and [u["km"] for u in v["aukot"]] == [40.0]
    assert v["km"]["yhteensa"] == 50.0 == round(v["lukema_loppu"] - v["lukema_alku"], 1)
    assert len([r for r in _rivit(tmp_path) if r["e"] is None]) == 1                     # yksi pohjalukema: käynnistys ei aloita alusta


def test_keruu_pois_paikat_pois_ja_poista_kertyneet(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [{**AUTO, "paikat": False}]})
        await _hav(k, kello, 5); await _hav(k, kello, 10, 48220.0, "Honkala")
        ilman_paikkoja = _rivit(tmp_path)
        await k.aseta({"autot": [{**AUTO, "keruu": False}]})                             # kytkin pois: mitään ei enää kirjata
        assert hass.kuuntelut[-1][0] == sorted([M, S]) and k._kuuntelu is None
        await _hav(k, kello, 20, 48300.0)
        await _hav(k, kello, 25)                                                         # myöskään viiden minuutin kierros ei kirjaa
        pois = _rivit(tmp_path)
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        with pytest.raises(H.KirjaVirhe, match="kirja_kaytossa"):
            await k.poista({"auto": "auto1"})                                            # käytössä oleva kirja ei katoa vahingossa
        await k.kayttoon({"auto": "auto1", "pois": True})
        tulos = await k.poista({"auto": "auto1"})
        return ilman_paikkoja, pois, tulos, await k.tila({})

    ilman_paikkoja, pois, tulos, tila = aja(kulku())
    assert all(r["p"] is None for r in ilman_paikkoja) and len(ilman_paikkoja) == 2
    assert pois == ilman_paikkoja                                                        # keruu pois: ei uusia rivejä
    assert tulos == {"auto": "auto1", "poistettu": True} and not (tmp_path / "klevra_ajokirja" / "auto1").exists()
    assert tila["autot"][0]["kertynyt_alkaen"] is None and tila["autot"][0]["lukema_km"] is None and tila["autot"][0]["keruu"] is False


def test_asetuksen_tarkistus_ja_sailytyksen_katto(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        for huono, syy in (({"tunnus": "Auto 1", "mittari": M}, "auto_ei_kelpaa"), ({"tunnus": "a", "mittari": "switch.x"}, "auto_ei_kelpaa"),
                           ({"tunnus": "a", "mittari": "sensor.puuttuu"}, "mittaria_ei_loydy"), ({"tunnus": "a", "mittari": "sensor.teho"}, "mittari_ei_matkaa"),
                           ({"tunnus": "a", "mittari": M, "sijainti": "sensor.teho"}, "auto_ei_kelpaa"), ({"tunnus": "a", "mittari": M, "sijainti": "device_tracker.puuttuu"}, "sijaintia_ei_loydy")):
            with pytest.raises(H.KirjaVirhe, match=syy):
                await k.aseta({"autot": [huono]})
        with pytest.raises(H.KirjaVirhe, match="autoa_ei_loydy"):
            await k.kuu({"auto": "../x", "kuukausi": "2026-12"})
        with pytest.raises(H.KirjaVirhe, match="autoa_ei_loydy"):
            await k.poista({"auto": "../../etc"})
        await k.aseta({"autot": [AUTO]})
        kansio = tmp_path / "klevra_ajokirja" / "auto1"
        for kk in ("2024-10", "2024-11", "2024-12"):
            (kansio / f"{kk}.jsonl").write_text('{"laji":"lukema","t":1,"km":1.0,"p":null,"e":null}\n')
        await k._siivoa(T)                                                               # joulukuu 2026: raja on joulukuu 2024
        return sorted(p.name for p in kansio.iterdir())

    assert aja(kulku()) == ["2024-12.jsonl", "2026-12.jsonl"]


def test_hallinnan_toiminnot_omistajan_rajaus_ja_vain_lukevat_rinnakkain():
    const = (JUURI / "const.py").read_text()
    hallinta = (JUURI / "hallinta.py").read_text()
    rinnakkain = (JUURI / "rinnakkain.py").read_text()
    toiminnot = ("ajokirja_aseta", "ajokirja_tila", "ajokirja_kayttoon", "ajokirja_kuu", "ajokirja_merkitse", "ajokirja_lukitse", "ajokirja_poista", "ajokirja_paikat_kielto", "ajokirja_paivarahat", "ajokirja_paivaraha_vastaa")
    for t in toiminnot:
        assert f'    "{t}",' in const and f"    async def _{t}(self, " in hallinta

    def runko(t):
        alku = hallinta.index(f"    async def _{t}(self, ")
        return hallinta[alku:hallinta.index("\n    async def ", alku + 10)] if "\n    async def " in hallinta[alku + 10:alku + 3000] else hallinta[alku:alku + 1500]

    for t in ("ajokirja_aseta", "ajokirja_kayttoon", "ajokirja_poista", "ajokirja_paivaraha_vastaa"):                 # ajohistorian asetus, käyttöönotto ja poisto: vain omistaja
        assert 'if self._koko_koti_estetty():\n            raise Hylatty("vain_omistaja")' in runko(t), t
    assert "_koko_koti_estetty" not in runko("ajokirja_paikat_kielto")                   # jäsenen oma oikeus: ei omistajan rajausta
    assert '"ajokirja",' in const[const.index("OMINAISUUDET = ("):const.index("\n)\n", const.index("OMINAISUUDET = ("))]   # palvelimen portti on nimetty ominaisuus, ei numero
    assert "self.jaettu(eid)" in runko("ajokirja_aseta")                                 # anturien pitää olla jaettu Klevraan
    luku = rinnakkain[rinnakkain.index("LUKUTOIMINNOT = frozenset({"):rinnakkain.index("})", rinnakkain.index("LUKUTOIMINNOT = frozenset({"))]
    assert '"ajokirja_kuu"' in luku and '"ajokirja_tila"' in luku and '"ajokirja_paivarahat"' in luku and '"ajokirja_paivaraha_vastaa"' not in luku
    assert '"ajokirja_paivaraha",' in const[const.index("OMINAISUUDET = ("):const.index("\n)\n", const.index("OMINAISUUDET = ("))]
    for t in ("ajokirja_aseta", "ajokirja_kayttoon", "ajokirja_merkitse", "ajokirja_lukitse", "ajokirja_poista", "ajokirja_paikat_kielto"):
        assert f'"{t}"' not in luku                                                      # muuttavat eivät kuulu rinnakkain ajettaviin
    kerros = (JUURI / "ajokirja_ha.py").read_text()
    assert "async_call" not in kerros and "services" not in kerros                       # kerros ei voi kutsua yhtään palvelua
    assert ".attributes.get(" in kerros and kerros.count(".attributes") == 2 and kerros.count('attributes.get("unit_of_measurement")') == 2   # vain yksikkö luetaan attribuuteista


def test_jasenen_kielto_paikoille_vaikuttaa_heti_eika_omistaja_kumoa(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]
    A, B = "a" * 32, "b" * 32

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _hav(k, kello, 5)
        for huono in ({"auto": "auto1", "antaja": "Matti", "kielto": True}, {"auto": "auto1", "antaja": A, "kielto": "kylla"}, {"auto": "auto1", "kielto": True}):
            with pytest.raises(H.KirjaVirhe, match="kielto_ei_kelpaa"):
                await k.paikat_kielto(huono)
        eka = await k.paikat_kielto({"auto": "auto1", "antaja": A, "kielto": True})
        await _hav(k, kello, 10, 48220.0, "Honkala")
        await k.aseta({"autot": [{**AUTO, "paikat": True}]})                             # omistaja tallentaa asetukset uudelleen: kielto pysyy
        await _hav(k, kello, 20, 48230.0, "home")
        toisen = await k.paikat_kielto({"auto": "auto1", "antaja": B, "kielto": False})  # toinen jäsen ei voi purkaa A:n kieltoa
        tila = await k.tila({})
        ennen = json.dumps(VARASTOT, sort_keys=True)
        kysy_a = await k.paikat_kielto({"auto": "auto1", "antaja": A, "kysy": True})        # kysely ei muuta mitään ja kertoo vain oman kiellon
        kysy_b = await k.paikat_kielto({"auto": "auto1", "antaja": B, "kysy": True})
        assert kysy_a["oma_kielto"] is True and kysy_b["oma_kielto"] is False and json.dumps(VARASTOT, sort_keys=True) == ennen
        oma = await k.paikat_kielto({"auto": "auto1", "antaja": A, "kielto": False})     # A purkaa omansa
        await _hav(k, kello, 30, 48240.0, "Honkala")
        return eka, toisen, tila, oma

    eka, toisen, tila, oma = aja(kulku())
    assert eka == {"auto": "auto1", "paikat": False, "oma_kielto": True}
    assert toisen == {"auto": "auto1", "paikat": False, "oma_kielto": False}
    assert tila["autot"][0]["paikat"] is False and tila["autot"][0]["paikat_kielletty"] is True
    assert oma == {"auto": "auto1", "paikat": True, "oma_kielto": False}
    rivit = _rivit(tmp_path)
    assert [r["p"] for r in rivit] == ["home", None, None, None, "home", "Honkala"]      # kiellon aikana ei yhtään paikkaa levylle
    assert A not in json.dumps(rivit) and "kiellot" in json.dumps(VARASTOT)               # tiiviste vain asetuksissa, ei kirjan riveillä


def test_paivarahat_vain_kaytossa_olevasta_kirjasta_ja_vastaus_tallentuu_kirjaan(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        with pytest.raises(H.KirjaVirhe, match="kirja_ei_kaytossa"):
            await k.paivarahat({"auto": "auto1", "kuukausi": "2026-12"})                 # ilman käyttöönottoa ei matkoja kenellekään
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        eka = await k.paivarahat({"auto": "auto1", "kuukausi": "2026-12"})
        with pytest.raises(H.KirjaVirhe, match="matkaa_ei_loydy"):
            await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "matka": "eiole", "tyomatka": True})
        with pytest.raises(H.KirjaVirhe, match="vastaus_ei_kelpaa"):
            await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "matka": eka["matkat"][0]["id"], "tyomatka": True, "ateriat": [5]})
        with pytest.raises(H.KirjaVirhe, match="tyopaikka_ei_kelpaa"):
            await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "tyopaikka": "home"})
        ensin = await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "matka": eka["matkat"][0]["id"], "tyomatka": True, "kohde": "Asiakas"})
        assert ensin["matkat"][0]["vastaus"]["kohde"] == "Asiakas"
        toka = await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "matka": eka["matkat"][0]["id"], "tyomatka": False, "kohde": "Ei tallennu"})
        kolmas = await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "tyopaikka": "Honkala"})
        return eka, toka, kolmas

    eka, toka, kolmas = aja(kulku())
    assert len(eka["matkat"]) == 1 and eka["matkat"][0]["ajoja"] == 2 and eka["matkat"][0]["km"] == 48.0 and eka["matkat"][0]["ylaraja_km"] == 24.0
    assert eka["matkat"][0]["ehdotus"]["syy"] == "alle_6_h" and eka["matkat"][0]["vastaus"] is None and eka["paikat"] == ["Honkala"] and eka["tyopaikka"] is None
    assert toka["matkat"][0]["vastaus"]["tyomatka"] is False and toka["matkat"][0]["vastaus"]["kohde"] is None and toka["matkat"][0]["ehdotus"]["syy"] == "ei_tyomatka"
    assert kolmas["tyopaikka"] == "Honkala" and kolmas["matkat"] == []                   # kodin ja varsinaisen työpaikan väliset ajot eivät ole työmatka
    kirja = [json.loads(r) for r in (tmp_path / "klevra_ajokirja" / "auto1" / "kirja.jsonl").read_text().splitlines()]
    assert [r["laji"] for r in kirja] == ["kaytto", "paivaraha", "paivaraha", "tyopaikka"] and "Ei tallennu" not in json.dumps(kirja)


def test_tyoajo_omaksi_poistaa_vanhan_merkinnan_sisallon_kodin_tiedostosta(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        kuu = await k.kuu({"auto": "auto1", "kuukausi": "2026-12"})
        a, b = kuu["ajot"][0]["id"], kuu["ajot"][1]["id"]
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": a, "tyyppi": "tyo", "tarkoitus": "Salainen asiakas", "maaranpaa": "Salapaja", "reitti": "Salatie"})
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": b, "tyyppi": "tyo", "tarkoitus": "Paluu toimistolta"})
        await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "matka": a, "tyomatka": True, "kohde": "Salakohde"})
        return a, await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": a, "tyyppi": "oma"})

    a, kuu = aja(kulku())
    teksti = (tmp_path / "klevra_ajokirja" / "auto1" / "kirja.jsonl").read_text()
    assert "Salainen" not in teksti and "Salapaja" not in teksti and "Salatie" not in teksti and "Salakohde" not in teksti
    assert "Paluu toimistolta" in teksti                                                 # toisen ajon merkintään ei kosketa
    kirja = [json.loads(r) for r in teksti.splitlines()]
    vanha = [r for r in kirja if r["laji"] == "merkinta" and r["ajo"] == a]
    assert [(r["tyyppi"], r.get("riisuttu")) for r in vanha] == [("tyo", True), ("oma", None)] and set(vanha[0]) == {"laji", "ajo", "kk", "tyyppi", "aika", "riisuttu"}
    oma = next(x for x in kuu["ajot"] if x["id"] == a)
    assert oma["tyyppi"] == "oma" and oma["korjauksia"] == 1 and "maaranpaa" not in oma  # korjaus näkyy korjauksena, sisältö ei


def test_tyoajo_omaksi_ei_koske_toisen_matkan_paivarahavastaukseen(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        # Toinen matka seuraavana päivänä: koti → Paja 32,0 km, tunnin seisonta, Paja → koti 32,0 km.
        P = 1440
        for m in range(660, P + 500, 5):
            await _hav(k, kello, m)
        await _hav(k, kello, P + 500, paikka="not_home")
        await _hav(k, kello, P + 505, 48270.0); await _hav(k, kello, P + 525, 48290.0)
        await _hav(k, kello, P + 530, paikka="Paja")
        for m in range(P + 535, P + 600, 5):
            await _hav(k, kello, m)
        await _hav(k, kello, P + 600, 48300.0, "not_home"); await _hav(k, kello, P + 620, 48322.0, "home")
        for m in range(P + 625, P + 660, 5):
            await _hav(k, kello, m)
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        pv = await k.paivarahat({"auto": "auto1", "kuukausi": "2026-12"})
        eka, toka = [m["id"] for m in pv["matkat"]]
        await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "matka": eka, "tyomatka": True, "kohde": "Ensimmainen kohde"})
        await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "matka": toka, "tyomatka": True, "kohde": "Toinen kohde"})
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": eka, "tyyppi": "oma"})
        return toka, await k.paivarahat({"auto": "auto1", "kuukausi": "2026-12"})

    toka, pv = aja(kulku())
    teksti = (tmp_path / "klevra_ajokirja" / "auto1" / "kirja.jsonl").read_text()
    assert "Ensimmainen kohde" not in teksti and "Toinen kohde" in teksti               # vain omaksi merkityn ajon matkan kohde poistuu
    jaljella = next(m for m in pv["matkat"] if m["id"] == toka)
    assert jaljella["vastaus"]["kohde"] == "Toinen kohde"


def test_tyoajoksi_merkitty_matka_sailyy_paivarahaehdotuksena_vaikka_paikan_teksti_vaihtuu(tmp_path, monkeypatch):
    """Koko ketju: sovellus lähettää näyttönimen «Koti», mutta matka lasketaan auton havaitsemista paikoista."""
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        ennen = await k.paivarahat({"auto": "auto1", "kuukausi": "2026-12"})
        kuu = await k.kuu({"auto": "auto1", "kuukausi": "2026-12"})
        a, b = kuu["ajot"][0]["id"], kuu["ajot"][1]["id"]
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": a, "tyyppi": "tyo", "tarkoitus": "Asennus", "lahto": "Koti", "maaranpaa": "Asiakkaan halli"})
        kuu2 = await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": b, "tyyppi": "tyo", "tarkoitus": "Paluu", "lahto": "Asiakkaan halli", "maaranpaa": "Koti"})
        return a, ennen, kuu2, await k.paivarahat({"auto": "auto1", "kuukausi": "2026-12"})

    a, ennen, kuu, jalkeen = aja(kulku())
    assert [m["id"] for m in ennen["matkat"]] == [a] == [m["id"] for m in jalkeen["matkat"]]     # merkintä ei hävitä matkaa
    eka = kuu["ajot"][0]
    assert (eka["lahto"], eka["maaranpaa"], eka["hl"], eka["hm"]) == ("Koti", "Asiakkaan halli", "home", "Honkala")   # teksti näytölle, havainto laskentaan
    assert jalkeen["matkat"][0]["lahto"] == "home" and jalkeen["matkat"][0]["paluu"] == "home" and jalkeen["matkat"][0]["km"] == 48.0


def test_oman_ajon_matkan_paivarahavastaus_poistuu_kokonaan(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        kuu = await k.kuu({"auto": "auto1", "kuukausi": "2026-12"})
        a, b = kuu["ajot"][0]["id"], kuu["ajot"][1]["id"]
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": a, "tyyppi": "tyo", "tarkoitus": "Asennus", "lahto": "Koti"})
        await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "matka": a, "tyomatka": True, "kohde": "Salakohde", "ateriat": [1]})
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": b, "tyyppi": "oma"})     # matkan toinen ajo omaksi: kohde pois
        keski = (tmp_path / "klevra_ajokirja" / "auto1" / "kirja.jsonl").read_text()
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": a, "tyyppi": "oma"})     # matkan ensimmäinen ajo omaksi: vastaus pois kokonaan
        return keski

    keski = aja(kulku())
    loppu = [json.loads(r) for r in (tmp_path / "klevra_ajokirja" / "auto1" / "kirja.jsonl").read_text().splitlines()]
    assert "Salakohde" not in keski and '"laji":"paivaraha"' in keski
    assert not [r for r in loppu if r["laji"] == "paivaraha"] and "Salakohde" not in json.dumps(loppu)


def test_jasenen_kielto_sailyy_kun_auto_poistuu_luettelosta_ja_palaa(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]
    A = "a" * 32

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await k.paikat_kielto({"auto": "auto1", "antaja": A, "kielto": True})
        await k.aseta({"autot": []})                                                     # omistaja poistaa auton luettelosta
        takaisin = await k.aseta({"autot": [AUTO]})                                      # ja lisää sen uudelleen
        k2 = await _kirja(hass, kello, monkeypatch)                                      # uudelleenkäynnistys
        return takaisin, await k2.paikat_kielto({"auto": "auto1", "antaja": A, "kysy": True})

    takaisin, kysy = aja(kulku())
    assert takaisin["autot"][0]["paikat"] is False and takaisin["autot"][0]["paikat_kielletty"] is True
    assert kysy["oma_kielto"] is True and "kielto" not in VARASTOT["klevra.ajokirja"]["autot"]["auto1"]


def test_kirjoittavat_toiminnot_pitavat_auton_lukkoa(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]
    ilman = []

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        aito = k._ajo

        async def vahti(fn, *a):
            if fn in (k._lisaa_sync, k._korvaa_sync, k._poista_sync) and a and a[0] == "auto1" and not k._lukko("auto1").locked():
                ilman.append(fn.__name__)
            return await aito(fn, *a)

        k._ajo = vahti
        await _paiva(k, kello)
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        kuu = await k.kuu({"auto": "auto1", "kuukausi": "2026-12"})
        a, b = kuu["ajot"][0]["id"], kuu["ajot"][1]["id"]
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": a, "tyyppi": "tyo", "tarkoitus": "Asennus"})
        await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "matka": a, "tyomatka": True})
        await asyncio.gather(k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": a, "tyyppi": "oma"}), k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": b, "tyyppi": "oma"}))
        kello[0] = T + 40 * 86400
        await k.lukitse({"auto": "auto1", "kuukausi": "2026-12"})
        await k.poista({"auto": "auto1", "kirja": True})

    aja(kulku())
    assert ilman == []


def test_poistetun_auton_historia_vanhenee(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        await k.aseta({"autot": []})                                                     # auto pois luettelosta: tiedostot jäävät levylle
        kello[0] = T + 23 * 31 * 86400
        await k._siivoa(kello[0])
        viela = (tmp_path / "klevra_ajokirja" / "auto1" / "2026-12.jsonl").exists()
        kello[0] = T + 26 * 31 * 86400
        await k._siivoa(kello[0])
        return viela

    assert aja(kulku()) is True
    assert not (tmp_path / "klevra_ajokirja" / "auto1" / "2026-12.jsonl").exists()


def test_siivous_vanhentaa_myos_kirjan_merkinnat(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        kuu = await k.kuu({"auto": "auto1", "kuukausi": "2026-12"})
        a = kuu["ajot"][0]["id"]
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": a, "tyyppi": "tyo", "tarkoitus": "Vanha salaisuus"})
        await k.paivaraha_vastaa({"auto": "auto1", "kuukausi": "2026-12", "matka": a, "tyomatka": True, "kohde": "Vanha kohde"})
        kello[0] = T + 365 * 86400
        await k._siivoa(kello[0])
        keski = (tmp_path / "klevra_ajokirja" / "auto1" / "kirja.jsonl").read_text()
        kello[0] = T + 9 * 366 * 86400
        await k._siivoa(kello[0])
        return keski

    keski = aja(kulku())
    loppu = (tmp_path / "klevra_ajokirja" / "auto1" / "kirja.jsonl").read_text()
    assert "Vanha salaisuus" in keski and "Vanha kohde" in keski
    assert [json.loads(r)["kk"] for r in keski.splitlines() if '"laji":"paivaraha"' in r] == ["2026-12"]   # vastaus kantaa matkan kuukauden, ei vastaushetken
    assert "Vanha salaisuus" not in loppu and "Vanha kohde" not in loppu and '"laji":"kaytto"' in loppu


def test_lopetetun_kirjan_lukittu_kuukausi_sailyy_84_kk_ja_lukitsematon_24_kk(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]
    luettu = []

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        kuu = await k.kuu({"auto": "auto1", "kuukausi": "2026-12"})
        for a in kuu["ajot"]:
            await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": a["id"], "tyyppi": "tyo", "tarkoitus": "Lukittu tarkoitus"})
        kello[0] = T + 40 * 86400
        await k.lukitse({"auto": "auto1", "kuukausi": "2026-12"})
        await k.kayttoon({"auto": "auto1", "pois": True})                                 # kirja lopetetaan
        aito = k._ajo

        async def vahti(fn, *a):                                                           # käyttöönotto (kirja.jsonl) luetaan siivouksessa vain lukon sisällä
            if fn == k._lue_sync and a[:2] == ("auto1", "kirja"):
                luettu.append(k._lukko("auto1").locked())
            return await aito(fn, *a)

        k._ajo = vahti
        kello[0] = T + 3 * 366 * 86400                                                     # kolme vuotta: yli 24 kk, alle 84 kk
        await k._siivoa(kello[0])
        k._ajo = aito
        keski = ((tmp_path / "klevra_ajokirja" / "auto1" / "2026-12.jsonl").exists(), (tmp_path / "klevra_ajokirja" / "auto1" / "kirja.jsonl").read_text())
        kello[0] = T + 8 * 366 * 86400
        await k._siivoa(kello[0])
        return keski

    (lukemat, kirja) = aja(kulku())
    assert lukemat is True and "Lukittu tarkoitus" in kirja and '"laji":"lukko"' in kirja     # lopetus ei lyhennä lukitun kuun säilytystä
    assert luettu and all(luettu)
    assert not (tmp_path / "klevra_ajokirja" / "auto1" / "2026-12.jsonl").exists()
    assert "Lukittu tarkoitus" not in (tmp_path / "klevra_ajokirja" / "auto1" / "kirja.jsonl").read_text()


def test_lopetetun_kirjan_lukitsematon_kuukausi_vanhenee_24_kk(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        kuu = await k.kuu({"auto": "auto1", "kuukausi": "2026-12"})
        await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": kuu["ajot"][0]["id"], "tyyppi": "tyo", "tarkoitus": "Lukitsematon tarkoitus"})
        await k.kayttoon({"auto": "auto1", "pois": True})
        kello[0] = T + 3 * 366 * 86400
        await k._siivoa(kello[0])

    aja(kulku())
    assert not (tmp_path / "klevra_ajokirja" / "auto1" / "2026-12.jsonl").exists()
    assert "Lukitsematon tarkoitus" not in (tmp_path / "klevra_ajokirja" / "auto1" / "kirja.jsonl").read_text()


# ── keruu pois ja takaisin: tauon kilometrit näkyvät aukkona, eikä tauolta kerätä muuta kuin lukemien ero ──

POIS = {**AUTO, "keruu": False}


def test_keruun_tauon_kilometrit_nakyvat_aukkona_ilman_paikkoja_ja_aikoja(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)                                                           # 48 210 → 48 258
        kello[0] = T + 700 * MIN
        await k.aseta({"autot": [POIS]})                                                 # käyttäjä kytkee keruun pois
        await _hav(k, kello, 800, 48270.0, "Salapaikka"); await _hav(k, kello, 900, 48288.0, "home")   # tauolla ajettu 30 km
        kello[0] = T + 2000 * MIN
        await k.aseta({"autot": [AUTO]})                                                 # keruu takaisin
        k2 = await _kirja(hass, kello, monkeypatch)                                      # uudelleenkäynnistys ei hukkaa mitään
        await k2.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        return await k2.kuu({"auto": "auto1", "kuukausi": "2026-12"})

    kuu = aja(kulku())
    rivit = _rivit(tmp_path)
    assert "Salapaikka" not in json.dumps(rivit) and not [r for r in rivit if T + 700 * MIN < r["t"] < T + 2000 * MIN]   # tauolta ei paikkoja eikä hetkiä
    assert [(a["km"], a["syy"], a["la"], a["ll"]) for a in kuu["aukot"]] == [(30.0, "keruu_pois", 48258.0, 48288.0)]
    assert len(kuu["ajot"]) == 2 and kuu["km"]["aukko"] == 30.0 and kuu["km"]["yhteensa"] == 78.0
    assert kuu["lukema_alku"] == 48210.0 and kuu["lukema_loppu"] == 48288.0               # summa = ajot + aukot = lukemien ero
    assert round(kuu["lukema_loppu"] - kuu["lukema_alku"], 1) == kuu["km"]["yhteensa"]


def test_tauko_kuun_vaihteen_yli_ei_muuta_lukittua_kuuta(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        await k.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        for a in (await k.kuu({"auto": "auto1", "kuukausi": "2026-12"}))["ajot"]:
            await k.merkitse({"auto": "auto1", "kuukausi": "2026-12", "ajo": a["id"], "tyyppi": "oma"})
        kello[0] = T + 700 * MIN
        await k.aseta({"autot": [POIS]})
        await _hav(k, kello, 20 * 1440, 48288.0)                                         # tauolla ajettu 30 km
        kello[0] = T + 33 * 86400
        lukittu = await k.lukitse({"auto": "auto1", "kuukausi": "2026-12"})              # joulukuu lukitaan tammikuussa, keruu yhä pois
        kello[0] = T + 35 * 86400
        k = await _kirja(hass, kello, monkeypatch)                                       # uudelleenkäynnistys tauon aikana: pohjalukema säilyy
        await k.aseta({"autot": [AUTO]})                                                 # keruu takaisin tammikuussa
        return lukittu, await k.kuu({"auto": "auto1", "kuukausi": "2026-12"}), await k.kuu({"auto": "auto1", "kuukausi": "2027-01"})

    lukittu, joulu, tammi = aja(kulku())
    assert joulu["lukittu"] and not joulu["lukko_vanhentunut"] and joulu["tarkiste"] == lukittu["tarkiste"] and joulu["aukot"] == []
    assert joulu["lukema_loppu"] == 48258.0 and joulu["km"]["yhteensa"] == 48.0           # lukittu kuu ei muutu jälkikäteen
    assert [(a["km"], a["syy"]) for a in tammi["aukot"]] == [(30.0, "keruu_pois")] and tammi["km"]["yhteensa"] == 30.0
    assert tammi["lukema_alku"] == 48258.0 and tammi["lukema_loppu"] == 48288.0           # ketju jatkuu: joulukuun loppu = tammikuun alku
    assert round(joulu["km"]["yhteensa"] + tammi["km"]["yhteensa"], 1) == round(48288.0 - 48210.0, 1)


def test_tauon_pohjalukema_ei_kelpaa_vaihtuneelle_mittarille_eika_poiston_jalkeen(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]
    M2 = "sensor.toinen_odometer"

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        kello[0] = T + 700 * MIN
        await k.aseta({"autot": [POIS]})
        hass.tilat[M2] = Tila(M2, 90000.0, "km")
        kello[0] = T + 800 * MIN
        await k.aseta({"autot": [{**AUTO, "mittari": M2}]})                              # toinen mittari: ero ei ole ajettuja kilometrejä
        eka = (await k.tila({}))["autot"][0]["lukema_km"]
        rivit = _rivit(tmp_path)
        kello[0] = T + 900 * MIN
        await k.aseta({"autot": [{**AUTO, "mittari": M2, "keruu": False}]})               # tauko uudella mittarilla: pohjalukema talteen
        talteen = dict(k.tauolla)
        await k.poista({"auto": "auto1"})                                                # «Poista kertyneet» poistaa myös pohjalukeman
        return eka, rivit, talteen, dict(k.tauolla)

    eka, rivit, talteen, lopuksi = aja(kulku())
    assert eka == 90000.0 and not [r for r in rivit if r.get("tauko") or r.get("laji") == "hyppy"]   # mittarin vaihto ei tee aukkoa eikä hyppyä
    assert talteen == {"auto1": {"km": 90000.0, "t": T + 800 * MIN, "mittari": M2}} and lopuksi == {}


def test_sahkokatko_tauon_kirjauksen_jalkeen_ei_kirjaa_aukkoa_kahdesti(tmp_path, monkeypatch):
    import copy

    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO]})
        await _paiva(k, kello)
        kello[0] = T + 700 * MIN
        await k.aseta({"autot": [POIS]})
        await _hav(k, kello, 900, 48288.0)
        ennen_paluuta = copy.deepcopy(VARASTOT)
        kello[0] = T + 2000 * MIN
        await k.aseta({"autot": [AUTO]})                                                 # tauon rivi levylle …
        VARASTOT.clear(); VARASTOT.update(ennen_paluuta)                                 # … ja sähkökatko ennen kuin muisti ehti tallentua
        k2 = await _kirja(hass, kello, monkeypatch)
        kello[0] = T + 2010 * MIN
        await k2.aseta({"autot": [AUTO]})                                                # käynnistyksen jälkeen sama tauko kirjautuu uudelleen
        await k2.kayttoon({"auto": "auto1", "alkaen": "2026-12"})
        return await k2.kuu({"auto": "auto1", "kuukausi": "2026-12"})

    kuu = aja(kulku())
    assert len([r for r in _rivit(tmp_path) if r.get("tauko")]) == 2                     # levyllä rivi on kahdesti
    assert [(a["km"], a.get("syy")) for a in kuu["aukot"]] == [(30.0, "keruu_pois")]     # mutta aukko lasketaan kerran
    assert kuu["km"]["yhteensa"] == 78.0 and kuu["lukema_loppu"] == 48288.0


def test_poistetun_auton_pohjalukema_vanhenee_kuten_muu_historia(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [T]

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"autot": [AUTO, {"tunnus": "auto2", "mittari": M, "nimi": "Toinen"}]})
        await _paiva(k, kello)
        kello[0] = T + 700 * MIN
        await k.aseta({"autot": [{"tunnus": "auto2", "mittari": M, "nimi": "Toinen", "keruu": False}]})   # auto1 pois luettelosta, auto2 tauolle
        alussa = sorted(k.tauolla)
        kello[0] = T + 23 * 31 * 86400
        await k._siivoa(kello[0])
        keski = sorted(k.tauolla)
        kello[0] = T + 26 * 31 * 86400
        await k._siivoa(kello[0])
        return alussa, keski, sorted(k.tauolla)

    alussa, keski, lopussa = aja(kulku())
    assert alussa == ["auto1", "auto2"] and keski == ["auto1", "auto2"]                  # säilytysajan sisällä pohjalukema säilyy
    assert lopussa == ["auto2"] and sorted(VARASTOT["klevra.ajokirja"]["tauolla"]) == ["auto2"]   # poistetun auton pohja pois, luettelossa olevan jää
