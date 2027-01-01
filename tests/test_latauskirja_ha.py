"""📒 Latauskirjan Home Assistant -kerros (HALLINTA 142): lisäävä tiedosto, hinnan jäädytys, uudelleenkäynnistys, kuun haku ja rajaus.
Home Assistant korvataan pienellä tyngällä: testi ajaa oikean kerroksen oikeaa tiedostoa vasten."""
import asyncio
import importlib.util
import json
import pathlib
import re
import sys
import types

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
VAIHDE = 1_798_754_400   # 1.1.2027 klo 00.00 Suomen aikaa
SOPIMUS = {"moodi": "spot", "marg": 0.45, "siirto": 4.20, "siirto_yo": 2.60, "vero": 2.83}
VARASTOT = {}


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
    paketti = sys.modules.setdefault("klevra_lk", types.ModuleType("klevra_lk"))
    paketti.__path__ = [str(JUURI)]
    ulos = {}
    for nimi in ("latauskirja", "hintavarasto", "hintavarasto_ha", "latauskirja_ha"):
        spec = importlib.util.spec_from_file_location(f"klevra_lk.{nimi}", JUURI / f"{nimi}.py")
        m = importlib.util.module_from_spec(spec)
        sys.modules[f"klevra_lk.{nimi}"] = m
        spec.loader.exec_module(m)
        ulos[nimi] = m
    return ulos["latauskirja"], ulos["latauskirja_ha"], ulos["hintavarasto_ha"]


K, H, HV = _lataa()


class Tila:
    def __init__(self, eid, arvo, t=None, yksikko="kWh"):
        self.entity_id, self.state, self.attributes = eid, str(arvo), {"unit_of_measurement": yksikko}
        self.last_updated = types.SimpleNamespace(timestamp=lambda: t) if t is not None else None


class Hass:
    def __init__(self, kansio):
        self.kansio, self.kuuntelut, self.kutsut, self.data = kansio, [], [], {}
        self.config = types.SimpleNamespace(path=lambda *osat: str(pathlib.Path(kansio, *osat)))
        self.states = types.SimpleNamespace(get=lambda eid: self.tilat.get(eid))
        self.tilat = {"sensor.laturi_energia": Tila("sensor.laturi_energia", 100), "sensor.mokki_energia": Tila("sensor.mokki_energia", 500), "sensor.teho": Tila("sensor.teho", 5, yksikko="W")}
        self.services = types.SimpleNamespace(async_call=lambda *a, **k: self.kutsut.append(a))

    async def async_add_executor_job(self, fn, *a):
        return fn(*a)


def aja(coro):
    return asyncio.run(coro)


async def _kirja(hass, kello, monkeypatch):
    monkeypatch.setattr(H.time, "time", lambda: kello[0])
    monkeypatch.setattr(HV.time, "time", lambda: kello[0])
    if "klevra_hinnat" not in hass.data:   # yhteinen hintavarasto ennen kirjaa, kuten __init__.py:ssä
        hv = HV.HintaHallinta(hass)
        await hv.lataa()
        hass.data["klevra_hinnat"] = hv
    k = H.LatausKirja(hass)
    await k.lataa()
    return k


async def _syota(k, eid, lukemat):
    for t, arvo in lukemat:
        k.hass.tilat[eid] = Tila(eid, arvo, t)   # kuten Home Assistantissa: tila on voimassa seuraavaan muutokseen asti
        await k._tila(types.SimpleNamespace(data={"new_state": k.hass.tilat[eid]}))


def test_kirjaus_tiedostoon_hinta_jaadytetaan_ja_uudelleenkaynnistys(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [VAIHDE - 4 * 3600]
    t0 = VAIHDE - 4 * 3600

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"mittarit": [{"tunnus": "koti", "entiteetti": "sensor.laturi_energia", "nimi": "Sähköauton energia"}], "sopimus": SOPIMUS})
        assert hass.kuuntelut[-1][0] == ["sensor.laturi_energia"]
        await hass.data["klevra_hinnat"].aseta({"hinnat": [[t0 + i * 900, 5.0 + i] for i in range(4)]})
        await _syota(k, "sensor.laturi_energia", [(t0 + i * 300, 100 + i * 0.3) for i in range(5)])   # 20 min: ensimmäinen vartti valmistuu
        # 🔄 uudelleenkäynnistys kesken vartin: uusi olio lukee tilan varastosta
        k.pura()
        k2 = await _kirja(hass, kello, monkeypatch)
        await _syota(k2, "sensor.laturi_energia", [(t0 + i * 300, 100 + i * 0.3) for i in range(5, 13)])
        kello[0] = t0 + 3700
        await k2._tick()
        # hinnat ja sopimus muuttuvat jälkikäteen: jo kirjattu vartti ei muutu
        await hass.data["klevra_hinnat"].aseta({"hinnat": [[t0, 99.0]]})
        await k2.aseta({"sopimus": {**SOPIMUS, "marg": 9.0}})
        return await k2.kuu({"kuukausi": "2026-12"})

    v = aja(kulku())
    assert v["kwh"] == 3.6 and len(v["vartit"]) == 4 and v["tila"] == "kesken" and v["lahde"] == "kirja"
    assert [x["h"]["porssi"] for x in v["vartit"]] == [5.0, 6.0, 7.0, 8.0] and all(x["h"]["marg"] == 0.45 for x in v["vartit"])
    assert v["nimet"] == {"koti": "Sähköauton energia"}
    rivit = (tmp_path / "klevra_latauskirja" / "2026-12.jsonl").read_text().splitlines()
    assert sum(1 for r in rivit if json.loads(r)["laji"] == "vartti") == 4   # ei tuplia uudelleenkäynnistyksen yli
    assert hass.kutsut == []                                                   # ei yhtään palvelukutsua


def test_hinta_taydentyy_myohemmin_ja_kuukausi_lukittuu_itsestaan(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [VAIHDE - 3 * 3600]
    t0 = VAIHDE - 3 * 3600

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"mittarit": [{"tunnus": "koti", "entiteetti": "sensor.laturi_energia"}], "sopimus": SOPIMUS})
        await _syota(k, "sensor.laturi_energia", [(t0 + i * 300, 100 + i * 0.3) for i in range(7)])   # hintoja ei ole vielä kodissa
        kello[0] = VAIHDE + 6 * 3600                                                                    # 1.1. klo 6
        await k._tick()
        alustava = await k.kuu({"kuukausi": "2026-12"})
        await hass.data["klevra_hinnat"].aseta({"hinnat": [[t0 + i * 900, 4.0] for i in range(4)]})                      # hinnat tulevat: täydennys ja lukitus
        valmis = await k.kuu({"kuukausi": "2026-12"})
        ennen = (tmp_path / "klevra_latauskirja" / "2026-12.jsonl").read_text()
        await k._tick()                                                                                 # toinen kierros ei tee uutta versiota
        return alustava, valmis, ennen, (tmp_path / "klevra_latauskirja" / "2026-12.jsonl").read_text()

    alustava, valmis, ennen, jalkeen = aja(kulku())
    assert alustava["tila"] == "alustava" and alustava["puuttuu_tunteja"] == 1 and alustava["lukittu"] is False and alustava["kwh"] == 1.8
    assert all(x["h"] is None and x["eur"] is None for x in alustava["vartit"])          # hinnaton ei ole nolla euroa
    assert valmis["tila"] == "valmis" and valmis["lukittu"] is True and valmis["versio"] == 1 and valmis["puuttuu_tunteja"] == 0
    assert ennen == jalkeen and ennen.count('"laji":"lukko"') == 1


def test_kaksi_mittaria_rajaus_ja_kelvoton_pyynto(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [VAIHDE + 3600]
    t0 = VAIHDE + 3600

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"mittarit": [{"tunnus": "koti", "entiteetti": "sensor.laturi_energia", "nimi": "Koti"}, {"tunnus": "mokki", "entiteetti": "sensor.mokki_energia", "nimi": "Mökin laturi"}], "sopimus": SOPIMUS})
        await _syota(k, "sensor.laturi_energia", [(t0 + i * 300, 100 + i * 0.3) for i in range(4)])
        await _syota(k, "sensor.mokki_energia", [(t0 + i * 300, 500 + i * 0.2) for i in range(4)])
        await _syota(k, "sensor.laturi_energia", [(t0 + 1000, "unavailable")])   # ei lukemaa: muisti ennallaan
        kello[0] = t0 + 2000
        await k._tick()
        virheet = []
        for pyynto in ({"mittarit": [{"tunnus": "x", "entiteetti": "sensor.teho"}]}, {"mittarit": [{"tunnus": "x", "entiteetti": "switch.laturi"}]},
                       {"mittarit": [{"tunnus": "x", "entiteetti": "sensor.ei_ole"}]}, {"mittarit": [{"tunnus": "ISO!", "entiteetti": "sensor.laturi_energia"}]},
                       {"sopimus": {"marg": "abc"}}):
            try:
                await k.aseta(pyynto)
            except H.KirjaVirhe as e:
                virheet.append(str(e))
        for kutsu in (k.kuu({"kuukausi": "2027-13"}), k.kuu({"kuukausi": "../x"}), k.korjaus({"t": t0, "mittari": "koti", "kentta": "kwh", "arvo": "5"})):
            try:
                await kutsu
            except H.KirjaVirhe as e:
                virheet.append(str(e))
        try:
            await hass.data["klevra_hinnat"].aseta({"hinnat": [[t0 + 7, 5]]})
        except HV.HintaVirhe as e:
            virheet.append(str(e))
        await k.korjaus({"t": t0, "mittari": "koti", "kentta": "ajoneuvo", "arvo": "auto:12", "syy": "käyttäjä valitsi auton"})
        return await k.kuu({"kuukausi": "2027-01"}), await k.kuu({"kuukausi": "2027-01", "mittarit": ["koti"]}), virheet

    kaikki, koti, virheet = aja(kulku())
    assert kaikki["mittarit"] == ["koti", "mokki"] and kaikki["kwh"] == 1.5
    assert koti["mittarit"] == ["koti"] and koti["kwh"] == 0.9 and "mokki" not in repr(koti) and "Mökin" not in repr(koti)
    assert koti["vartit"][0]["ajoneuvo"] == "auto:12" and len(koti["korjaukset"]) == 1
    assert virheet == ["mittari_ei_energiaa", "mittari_ei_kelpaa", "mittaria_ei_loydy", "mittari_ei_kelpaa", "sopimus_ei_kelpaa",
                       "kuukausi_ei_kelpaa", "kuukausi_ei_kelpaa", "korjaus_ei_kelpaa", "hinnat_ei_kelpaa"]


def test_palautus_tuntitilastoista_kerran(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [VAIHDE + 12 * 3600]
    a, _ = K.kuun_rajat("2026-12")
    haut = []

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"mittarit": [{"tunnus": "koti", "entiteetti": "sensor.laturi_energia"}], "sopimus": SOPIMUS})

        async def tilasto(eid, alku, loppu):
            haut.append((eid, alku, loppu))
            return [{"t": a + 3600 * i, "muutos": m} for i, m in enumerate((3.7, 3.6, 0.0, None, 2.2))]

        k._tuntitilasto = tilasto
        ilman = await k.kuu({"kuukausi": "2026-12"})                       # ilman lupaa palautusta ei tehdä
        eka = await k.kuu({"kuukausi": "2026-12", "palauta": True})
        toka = await k.kuu({"kuukausi": "2026-12", "palauta": True})       # jo kirjassa: ei uutta hakua, ei tuplia
        return ilman, eka, toka

    ilman, eka, toka = aja(kulku())
    assert ilman["vartit"] == [] and len(haut) == 1 and haut[0][1] == a - 2 * 86400   # katko kuun vaihteen yli näkyy katkona
    assert eka["lahde"] == "palautettu" and eka["kwh"] == 9.5 and [v["tark"] for v in eka["vartit"]] == ["tunti"] * 3
    assert toka["kwh"] == 9.5 and toka["lahde"] == "palautettu" and eka["tarkiste"] == toka["tarkiste"]
    assert eka["tila"] == "alustava" and all(v["h"] is None for v in eka["vartit"])   # hinnat eivät ole vielä kodissa


def test_kerros_ei_kutsu_palveluja_eika_kirjoita_tiedostoa_uudelleen():
    src = (JUURI / "latauskirja_ha.py").read_text()
    assert "async_call" not in src and "services" not in src
    assert re.findall(r'open\(self\._polku\(kk\)([^)]*)\)', src) == [', "a", encoding="utf-8"', ', encoding="utf-8"'] and src.count("open(") == 2   # vain lisäys ja luku
    assert "os.remove" not in src and "unlink" not in src and "truncate" not in src


def test_rekisteroity_hallintaan_ja_luku_on_lukutoiminto():
    const, rinn, hall = (JUURI / "const.py").read_text(), (JUURI / "rinnakkain.py").read_text(), (JUURI / "hallinta.py").read_text()
    for op in ("latauskirja_aseta", "latauskirja_kuu", "latauskirja_korjaus", "latauskirja_tuonti", "hinnat_aseta"):
        assert f'"{op}",' in const and f"async def _{op}(self, tiedot)" in hall
    assert '"hinnat_tila",' in const and '"hinnat_tila"' in rinn and '"hinnat_aseta"' not in rinn and "latauskirja_hinnat" not in const + hall
    assert '"latauskirja_kuu"' in rinn and '"latauskirja_aseta"' not in rinn and '"latauskirja_korjaus"' not in rinn


# ── Syöte niin kuin Home Assistant sen lähettää: vain muutokset, ja viiden minuutin kierros niiden välissä ─────────────────────────────

async def _ha_ajo(k, kello, eid, muutokset, loppu, poissa=()):
    """Muutokset [(t, lukema)] ja 5 min kierrokset aikajärjestyksessä hetkeen `loppu`. `poissa` = [(a, b)]: mittari unavailable sillä välillä."""
    tapahtumat = [(t, "m", arvo) for t, arvo in muutokset]
    x = (muutokset[0][0] // 300 + 1) * 300 + 17   # kierros ei osu tasavarttiin
    while x <= loppu:
        tapahtumat.append((x, "k", None))
        x += 300
    for a, b in poissa:
        tapahtumat += [(a, "p", "unavailable"), (b, "p", None)]
    viime_arvo = None
    for t, laji, arvo in sorted(tapahtumat, key=lambda e: (e[0], e[1] != "p")):
        kello[0] = t
        if laji == "k":
            await k._tick()
        elif laji == "p":
            k.hass.tilat[eid] = Tila(eid, arvo if arvo else viime_arvo, t)
        else:
            viime_arvo = arvo
            if k.hass.tilat[eid].state != "unavailable":
                await _syota(k, eid, [(t, arvo)])


def _lataus(t0, alku_lukema, kw, kesto_s, askeleet=(37, 61, 113, 240, 19, 421, 88)):
    """Mittarin muutokset latauksen ajalta epätasaisin välein (mittari raportoi, kun lukema muuttuu)."""
    ulos, t, i = [], t0, 0
    while t < t0 + kesto_s:
        t = min(t + askeleet[i % len(askeleet)], t0 + kesto_s)
        ulos.append((t, round(alku_lukema + kw * (t - t0) / 3600, 4)))
        i += 1
    return ulos


def test_seisova_mittari_ei_tee_aukkoa_ja_kuukausi_lukittuu(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [VAIHDE - 30 * 3600]
    t0 = VAIHDE - 30 * 3600
    ilta, aamu = _lataus(t0 + 600, 100.0, 3.6, 3600), _lataus(t0 + 11 * 3600, 103.6, 3.6, 5400)   # 10 h lepo välissä: HA ei lähetä mitään

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"mittarit": [{"tunnus": "koti", "entiteetti": "sensor.laturi_energia"}], "sopimus": SOPIMUS})
        await hass.data["klevra_hinnat"].aseta({"hinnat": [[t0 - t0 % 900 + i * 900, 5.0] for i in range(140)]})
        await _syota(k, "sensor.laturi_energia", [(t0, 100.0)])
        await _ha_ajo(k, kello, "sensor.laturi_energia", ilta + aamu, VAIHDE + 7200)
        return await k.kuu({"kuukausi": "2026-12"})

    v = aja(kulku())
    assert v["aukot"] == [] and v["puuttuu_tunteja"] == 0 and v["nollaukset"] == []
    assert abs(v["kwh"] - 9.0) < 1e-3                                   # 3,6 + 5,4 kWh = mittarin erotus
    assert v["tila"] == "valmis" and v["lukittu"] is True and v["versio"] == 1
    ajat = sorted(x["t"] for x in v["vartit"])
    assert max(b - a for a, b in zip(ajat, ajat[1:])) > 8 * 3600         # lepo näkyy taukona varttien välissä, ei aukkona


def test_kuukauden_summa_on_mittarin_erotus_vartin_vaihteissa(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [VAIHDE + 3600]
    t0 = VAIHDE + 3600
    muutokset = _lataus(t0 + 311, 500.0, 11.0, 6 * 3600) + _lataus(t0 + 9 * 3600 + 777, 566.0, 3.7, 2 * 3600, askeleet=(240, 299, 301, 598, 61))

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"mittarit": [{"tunnus": "koti", "entiteetti": "sensor.laturi_energia"}], "sopimus": SOPIMUS})
        await _syota(k, "sensor.laturi_energia", [(t0, 500.0)])
        await _ha_ajo(k, kello, "sensor.laturi_energia", muutokset, t0 + 14 * 3600)
        return await k.kuu({"kuukausi": "2027-01"})

    v = aja(kulku())
    assert abs(v["kwh"] - (66.0 + 7.4)) < 2e-3 and v["aukot"] == []      # 🔴 ei hävikkiä vartin vaihteessa (ennen 3,5–27 %)
    rivit = [json.loads(r) for r in (tmp_path / "klevra_latauskirja" / "2027-01.jsonl").read_text().splitlines()]
    avaimet = [(r["m"], r["t"]) for r in rivit if r["laji"] == "vartti"]
    assert len(avaimet) == len(set(avaimet))                             # sama vartti ei kirjaudu kahdesti
    assert abs(sum(r["kwh"] for r in rivit if r["laji"] == "vartti") - 73.4) < 2e-3


def test_mittari_poissa_on_aukko_ja_pieni_heilahdus_ei_ole_nollaus(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [VAIHDE + 3600]
    t0 = VAIHDE + 3600
    muutokset = _lataus(t0 + 60, 10.0, 7.2, 3 * 3600)                    # mittari poissa tunnin keskeltä: lukemat eivät tule perille

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"mittarit": [{"tunnus": "koti", "entiteetti": "sensor.laturi_energia"}], "sopimus": SOPIMUS})
        await _syota(k, "sensor.laturi_energia", [(t0, 10.0)])
        await _ha_ajo(k, kello, "sensor.laturi_energia", muutokset, t0 + 4 * 3600, poissa=[(t0 + 3700, t0 + 7300)])
        hass.tilat["sensor.laturi_energia"] = Tila("sensor.laturi_energia", 31.6, t0 + 4 * 3600)
        await _syota(k, "sensor.laturi_energia", [(t0 + 4 * 3600 + 30, 31.58), (t0 + 4 * 3600 + 60, 31.6)])   # pyöristys alas ja takaisin
        kello[0] = t0 + 5 * 3600
        await k._tick()
        return await k.kuu({"kuukausi": "2027-01"})

    v = aja(kulku())
    assert len(v["aukot"]) == 1 and 6.5 < v["aukot"][0]["kwh"] < 7.9 and v["puuttuu_tunteja"] >= 1     # poissaolon energia on mitattu, mutta ei jaettu
    assert abs(v["kwh"] + v["puuttuu_kwh"] - 21.6) < 2e-3                                               # yhteensä silti mittarin erotus
    assert v["nollaukset"] == []                                                                        # 0,02 kWh:n lasku ei ole nollaus eikä tuo energiaa


def test_palautus_taydentaa_kuun_alun_ennen_kirjan_ensimmaista_rivia(tmp_path, monkeypatch):
    VARASTOT.clear()
    hass, kello = Hass(tmp_path), [VAIHDE + 50 * 3600]
    eka = VAIHDE + 50 * 3600                                             # lisäosa päivittyi 3.1. klo 02: kirja alkaa siitä
    haut = []

    async def kulku():
        k = await _kirja(hass, kello, monkeypatch)
        await k.aseta({"mittarit": [{"tunnus": "koti", "entiteetti": "sensor.laturi_energia"}], "sopimus": SOPIMUS})
        await _syota(k, "sensor.laturi_energia", [(eka, 200.0)])
        await _ha_ajo(k, kello, "sensor.laturi_energia", _lataus(eka + 120, 200.0, 3.6, 3600), eka + 2 * 3600)

        async def tilasto(eid, alku, loppu):
            haut.append((alku, loppu))
            return [{"t": VAIHDE + 3600 * i, "muutos": m} for i, m in ((4, 25.6 / 4), (5, 25.6 / 4), (6, 25.6 / 4), (7, 25.6 / 4), (50, 3.0), (51, 0.6))]

        k._tuntitilasto = tilasto
        a = await k.kuu({"kuukausi": "2027-01", "palauta": True})
        b = await k.kuu({"kuukausi": "2027-01", "palauta": True})
        return a, b

    a, b = aja(kulku())
    assert abs(a["kwh"] - (25.6 + 3.6)) < 2e-3 and a["lahde"] == "palautettu"      # 1.1. aamun 25,6 kWh tilastoista + kirjan 3,6 kWh
    assert [v["tark"] for v in a["vartit"]].count("tunti") == 4                     # kirjan kattamia tunteja (50, 51) ei palauteta: ei tuplia
    assert len(haut) == 1 and haut[0][1] <= eka and b["kwh"] == a["kwh"] and b["tarkiste"] == a["tarkiste"]
