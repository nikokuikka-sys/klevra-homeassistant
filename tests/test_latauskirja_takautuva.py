"""🗓️ Takautuva vuosi (Niko 1.1.2027): HA:n tuntitilastot mille tahansa kuukaudelle, sopimusjaksot, kattavuus ilman arvauksia, Shellyn tuntien tuonti,
hintalähteen korjaus näkyväksi eroksi ja samanaikaiset haut ilman tuplia."""
import asyncio

from test_latauskirja_ha import SOPIMUS, VAIHDE, VARASTOT, Hass, H, K, _kirja, aja

HUHTI, TOUKO = K.kuun_rajat("2026-04")
KESA, HEINA = K.kuun_rajat("2026-06")
JAKSO = {"alku": K.kuun_rajat("2026-01")[0], "loppu": K.kuun_rajat("2026-06")[1], "moodi": "spot", "marg": 0.3, "siirto": 3.0, "vero": 2.8, "alv": 25.5}
MITTARI = {"mittarit": [{"tunnus": "koti", "entiteetti": "sensor.laturi_energia", "nimi": "Laturi"}]}


async def _vanha(hass, kello, monkeypatch, tilasto, sopimus=None):
    VARASTOT.clear()
    k = await _kirja(hass, kello, monkeypatch)
    await k.aseta({**MITTARI, "sopimus": sopimus or {**SOPIMUS, "alkaen": VAIHDE, "jaksot": [JAKSO]}})
    haut = []

    async def _tilasto(eid, alku, loppu):
        haut.append(alku)
        await asyncio.sleep(0)   # kuten oikea haku: toinen pyyntö ehtii väliin
        return [p for p in tilasto if alku <= p["t"] < loppu]

    k._tuntitilasto = _tilasto
    return k, haut


def test_vanha_sopimus_vain_jaksosta():
    s = H.kelpo_sopimus({**SOPIMUS, "alkaen": VAIHDE, "jaksot": [JAKSO]})
    hinnat = {HUHTI + i * 900: 5.0 for i in range(4)}
    assert K.hinta_vartille(HUHTI, hinnat, s, 0)["marg"] == 0.3
    assert K.hinta_vartille(HEINA, {HEINA: 5.0}, s, 0) is None                      # heinäkuulla ei ole jaksoa: nykyistä hintaa ei käytetä
    assert K.hinta_vartille(VAIHDE, {VAIHDE: 5.0}, s, 0)["marg"] == 0.45
    for huono in ({"alkaen": "x"}, {"alkaen": VAIHDE, "jaksot": [{**JAKSO, "loppu": JAKSO["alku"]}]}, {"alkaen": VAIHDE, "jaksot": [JAKSO, {**JAKSO, "alku": HUHTI}]}):
        try:
            H.kelpo_sopimus({**SOPIMUS, **huono})
            raise AssertionError(huono)
        except H.KirjaVirhe as e:
            assert str(e) == "sopimus_ei_kelpaa"


def test_mika_tahansa_kuukausi_tilastoista_ja_vanhat_hinnat_perille(tmp_path, monkeypatch):
    hass, kello = Hass(tmp_path), [VAIHDE + 5 * 3600]
    tilasto = [{"t": t, "muutos": 7.2 if t in (HUHTI + 7200, HUHTI + 10800) else 0.0} for t in range(HUHTI - 86400, TOUKO, 3600)]

    async def kulku():
        k, haut = await _vanha(hass, kello, monkeypatch, tilasto)
        v1, v2 = await asyncio.gather(*(k.kuu({"kuukausi": "2026-04", "palauta": True}) for _ in range(2)))   # kaksi hakua yhtä aikaa
        t = HUHTI + 7200
        r = await hass.data["klevra_hinnat"].aseta({"hinnat": [[t + i * 900, 4.0 + i] for i in range(8)]})       # yli 100 vrk vanhat: eivät jää varastoon
        v3 = await k.kuu({"kuukausi": "2026-04"})
        await hass.data["klevra_hinnat"].aseta({"hinnat": [[t + i * 900, 9.0] for i in range(4)]})              # Aula korjasi hintaa myöhemmin
        v4 = await k.kuu({"kuukausi": "2026-04"})
        await k.aseta({"sopimus": {**SOPIMUS, "alkaen": VAIHDE, "jaksot": [{**JAKSO, "siirto": 4.0}]}})
        v5 = await k.kuu({"kuukausi": "2026-04"})
        v6 = await k.kuu({"kuukausi": "2026-04", "uudelleen": True})
        return haut, v1, v2, r, v3, v4, v5, v6, await k.kuu({"kuukausi": "2026-04", "uudelleen": True})

    haut, v1, v2, r, v3, v4, v5, v6, v7 = aja(kulku())
    assert len(haut) == 1 and v1["kwh"] == v2["kwh"] == 14.4 and len(v2["vartit"]) == 2                          # ei tuplia
    assert v1["kattavuus"] == {"tila": "mitattu", "tunteja": 720, "mitattu_tunteja": 720, "alkaa": HUHTI} and v1["tila"] == "alustava"
    assert r["hintoja"] == 0 and v3["tila"] == "valmis" and [x["h"]["porssi"] for x in v3["vartit"]] == [5.5, 9.5]   # tunnin hinta = varttien keskiarvo
    assert v3["hintaerot"] == [] and v3["vartit"][0]["h"]["marg"] == 0.3
    assert v4["hintaerot"] == [{"t": HUHTI + 7200, "m": "koti", "kirjattu": 5.5, "korjattu": 9.0}] and v4["vartit"][0]["h"]["porssi"] == 5.5
    assert v4["tarkiste"] != v3["tarkiste"]
    assert v5["vartit"][0]["h"]["siirto"] == 3.0                                                                 # sopimuksen muutos ei muuta kirjattua itsestään
    assert v6["vartit"][0]["h"]["siirto"] == 4.0 and v6["vartit"][0]["h"]["porssi"] == 5.5
    assert [c["kentta"] for c in v6["korjaukset"]] == ["hinta"] and len(v7["korjaukset"]) == 1                     # korjaus näkyy, toinen ajo ei lisää


def test_kattavuus_osittain_ja_ei_mittausta(tmp_path, monkeypatch):
    hass, kello = Hass(tmp_path), [VAIHDE + 5 * 3600]
    alkoi = KESA + 10 * 86400
    tilasto = [{"t": t, "muutos": 0.0} for t in range(alkoi, HEINA, 3600)]

    async def kulku():
        k, _ = await _vanha(hass, kello, monkeypatch, tilasto)
        return [await k.kuu({"kuukausi": kk, "palauta": True}) for kk in ("2026-05", "2026-06", "2027-01")]

    touko, kesa, tammi = aja(kulku())
    assert touko["kattavuus"]["tila"] == "ei_mittausta" and touko["kattavuus"]["mitattu_tunteja"] == 0 and touko["kattavuus"]["alkaa"] is None
    assert kesa["kattavuus"] == {"tila": "osittain", "tunteja": 720, "mitattu_tunteja": 480, "alkaa": alkoi}
    assert tammi["kattavuus"]["tila"] == "ei_mittausta" and tammi["tila"] == "kesken"                             # mittari liitettiin vasta tällä tunnilla


def test_katko_tilastossa_on_aukko_eika_yhden_tunnin_lataus():
    p = [{"t": HUHTI, "muutos": 1.0}, {"t": HUHTI + 5 * 3600, "muutos": 30.0}, {"t": HUHTI + 6 * 3600, "muutos": 2.0}, {"t": HUHTI + 9 * 3600, "muutos": 0.0}]
    r = K.tunneista(p, "koti", "2026-04")
    assert [(x["laji"], x["t"], x.get("kwh")) for x in r] == [("vartti", HUHTI, 1.0), ("aukko", HUHTI + 3600, 30.0), ("vartti", HUHTI + 6 * 3600, 2.0)]
    vaihde = K.tunneista([{"t": HUHTI - 5 * 3600, "muutos": 0.0}, {"t": HUHTI + 3600, "muutos": 20.0}], "koti", "2026-04")
    assert [(x["laji"], x["t"], x["t2"]) for x in vaihde] == [("aukko", HUHTI, HUHTI + 7200)]


def test_shellyn_tunnit_vain_mittaamattomalle_ajalle(tmp_path, monkeypatch):
    hass, kello = Hass(tmp_path), [VAIHDE + 5 * 3600]
    alkoi = KESA + 10 * 86400
    tilasto = [{"t": t, "muutos": 3.0 if t == alkoi + 3600 else 0.0} for t in range(alkoi, HEINA, 3600)]
    tunnit = [[t, 5.0 if t in (KESA, alkoi + 3600) else 0.0] for t in range(KESA, HEINA, 3600)]

    async def kulku():
        k, _ = await _vanha(hass, kello, monkeypatch, tilasto)
        pyynto = {"kuukausi": "2026-06", "mittari": "koti", "lahde": "shelly_csv", "tunnit": tunnit}
        r1, r2 = await k.tuonti(pyynto), await k.tuonti(pyynto)
        for huono in ({**pyynto, "mittari": "muu"}, {**pyynto, "lahde": "oma"}, {**pyynto, "tunnit": [[KESA + 900, 1]]}, {**pyynto, "tunnit": [[KESA, 99]]}, {**pyynto, "tunnit": [[KESA, 1], [KESA, 1]]}):
            try:
                await k.tuonti(huono)
                raise AssertionError(huono)
            except H.KirjaVirhe:
                pass
        return r1, r2, await k.kuu({"kuukausi": "2026-06", "palauta": True})

    r1, r2, v = aja(kulku())
    assert r1 == {"tuotu": 240, "ohitettu": 480, "kwh": 5.0} and r2 == {"tuotu": 0, "ohitettu": 720, "kwh": 0}
    assert v["kwh"] == 8.0 and [(x["t"], x["kwh"], x["lahde"]) for x in v["vartit"]] == [(KESA, 5.0, "tuotu"), (alkoi + 3600, 3.0, "palautettu")]   # HA:n lukema voittaa
    assert v["kattavuus"]["tila"] == "mitattu" and v["lahde"] == "tuotu" and hass.kutsut == []


def test_korjaus_monelle_lataukselle_kaikki_tai_ei_mitaan(tmp_path, monkeypatch):
    hass, kello = Hass(tmp_path), [VAIHDE + 5 * 3600]
    tilasto = [{"t": t, "muutos": 7.0 if t in (HUHTI, HUHTI + 86400) else 0.0} for t in range(HUHTI, TOUKO, 3600)]

    async def kulku():
        k, _ = await _vanha(hass, kello, monkeypatch, tilasto)
        await k.kuu({"kuukausi": "2026-04", "palauta": True})
        kohde = [{"t": HUHTI, "mittari": "koti"}, {"t": HUHTI + 86400, "mittari": "koti"}]
        try:
            await k.korjaus({"kentta": "ajoneuvo", "arvo": "12", "kohteet": [*kohde, {"t": HUHTI + 3600, "mittari": "koti"}]})
            raise AssertionError("puuttuva kohde kelpasi")
        except H.KirjaVirhe as e:
            assert str(e) == "varttia_ei_loydy"
        ennen = await k.kuu({"kuukausi": "2026-04"})
        r = await k.korjaus({"kentta": "ajoneuvo", "arvo": "12", "kohteet": kohde})
        return ennen, r, await k.kuu({"kuukausi": "2026-04"})

    ennen, r, v = aja(kulku())
    assert not any("ajoneuvo" in x for x in ennen["vartit"]) and r["korjauksia"] == 2 and [x["ajoneuvo"] for x in v["vartit"]] == ["12", "12"]


def test_pilvimittari_ilman_home_assistantia(tmp_path, monkeypatch):
    """Mökin mittari on poissa verkosta eikä ole Home Assistantissa: sen tunnit ja oma sopimus kirjaan, ei saman paikan jo mitatun päälle."""
    hass, kello = Hass(tmp_path), [VAIHDE + 5 * 3600]
    alkoi = KESA + 20 * 86400
    tilasto = [{"t": t, "muutos": 4.0 if t == alkoi + 3600 else 0.0} for t in range(alkoi, HEINA, 3600)]
    tunnit = [[t, 6.0 if t in (KESA, alkoi + 3600) else 0.0] for t in range(KESA, HEINA, 3600)]
    oma = {**SOPIMUS, "siirto": 9.0, "siirto_yo": None, "alkaen": VAIHDE, "jaksot": [{**JAKSO, "siirto": 8.0}]}

    async def kulku():
        k, _ = await _vanha(hass, kello, monkeypatch, tilasto)
        pyynto = {"kuukausi": "2026-06", "mittari": "p_mokki", "lahde": "shelly_pilvi", "tunnit": tunnit, "muut": ["koti"]}
        try:
            await k.tuonti(pyynto)
            raise AssertionError("tuntematon mittari kelpasi")
        except H.KirjaVirhe as e:
            assert str(e) == "mittaria_ei_loydy"
        await hass.data["klevra_hinnat"].aseta({"hinnat": [[t + i * 900, 5.0] for t in (KESA, alkoi + 3600) for i in range(4)]})
        await k.aseta({"historia": [{"tunnus": "p_mokki", "nimi": "Mökin mittari", "sopimus": oma}]})
        r = await k.tuonti(pyynto)
        await hass.data["klevra_hinnat"].aseta({"hinnat": [[t + i * 900, 5.0] for t in (KESA, alkoi + 3600) for i in range(4)]})
        k2 = await _kirja(hass, kello, monkeypatch)                                   # uudelleenkäynnistys säilyttää mittarin
        return r, await k2.kuu({"kuukausi": "2026-06"}), await k2.kuu({"kuukausi": "2026-06", "mittarit": ["koti"]}), await k2.kuu({"kuukausi": "2026-06", "mittarit": ["p_mokki"]})

    r, v, koti, mokki = aja(kulku())
    assert r == {"tuotu": 480, "ohitettu": 240, "kwh": 6.0}
    assert [(x["m"], x["t"], x["kwh"]) for x in v["vartit"]] == [("p_mokki", KESA, 6.0), ("koti", alkoi + 3600, 4.0)]
    assert [x["h"]["siirto"] for x in v["vartit"]] == [8.0, 3.0]                        # kummallakin oma sopimus
    assert v["kattavuus"]["tila"] == "mitattu" and koti["kattavuus"]["tila"] == "osittain" and mokki["kattavuus"]["mitattu_tunteja"] == 480
    assert "p_mokki" not in str(koti) and "Mökin" not in str(koti)
