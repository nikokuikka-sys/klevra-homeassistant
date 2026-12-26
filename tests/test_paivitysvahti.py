"""⬆️ 1.71.0: laitteiden päivitykset (Niko 16.12.2026 klo 22.35, kuvassa Shelly «Sauna lämpötila» 1.8.99-pillprod0 → 2.0.3)."""
import asyncio
import types

from test_silta import _lataa, hallinta

P = _lataa("paivitysvahti")
SHELLY = "update.sauna_lampotila_firmware"


class Tila:
    def __init__(self, eid, state, **a):
        self.entity_id, self.state, self.attributes = eid, state, a


def shelly(tila="on", **lisa):
    return Tila(SHELLY, tila, title="Shelly Plus 1PM", installed_version="1.8.99-pillprod0", latest_version="2.0.3",
                release_url="https://shelly-api-docs.shelly.cloud/gen2/changelog", supported_features=1 | 4 | 16, **lisa)


def test_kuvan_rivi():
    r = P.rivi(SHELLY, "on", shelly(in_progress=True, update_percentage=17, release_summary="x" * 900).attributes,
               "shelly", "Sauna lämpötila", "Kylpyhuone", ["sensor.sauna_lampotila", SHELLY, "switch.sauna"])
    assert r["saatavilla"] and r["versio"] == "1.8.99-pillprod0" and r["uusin"] == "2.0.3"
    assert r["kaynnissa"] is True and r["prosentti"] == 17
    assert r["ryhma"] == "laite" and r["laite"] == "Sauna lämpötila" and r["huone"] == "Kylpyhuone"
    assert r["laitteen_entiteetit"] == ["sensor.sauna_lampotila", "switch.sauna"]      # oma update.* pois
    assert len(r["tiivistelma"]) == P.TIIVISTELMA_MAX and r["ohitettavissa"] is True
    assert r["varmuuskopio"] is False                                                   # features & 8 = 0


def test_ryhmat_ja_vanha_prosentti():
    assert P.ryhma("hassio") == "ha" and P.ryhma("hacs") == "hacs" and P.ryhma("shelly") == "laite" and P.ryhma(None) == "laite"
    vanha = P.rivi(SHELLY, "on", {"in_progress": 42, "latest_version": "2"})
    assert vanha["prosentti"] == 42 and vanha["kaynnissa"] is True
    ei = P.rivi(SHELLY, "off", {"in_progress": False, "latest_version": "2", "installed_version": "2"})
    assert ei["prosentti"] is None and ei["saatavilla"] is False and ei["ohitettavissa"] is False


def test_ilmoitus_kerran_per_versio():
    r = P.rivi(SHELLY, "on", shelly().attributes, laite="Sauna lämpötila")
    muisti = {}
    lista = P.uudet(muisti, [r])
    i = P.ilmoitus(lista, nyt=1)
    assert i["laji"] == "paivitys" and i["otsikko"] == "Päivitys saatavilla: Sauna lämpötila"
    assert i["teksti"] == "1.8.99-pillprod0 → 2.0.3" and i["paivitykset"] == [{"entiteetti": SHELLY, "versio": "2.0.3"}]
    muisti = P.merkitse(muisti, lista)
    assert P.uudet(muisti, [r]) == []                                  # sama versio: ei uudelleen
    uudempi = P.rivi(SHELLY, "on", {**shelly().attributes, "latest_version": "2.0.4"})
    assert [x["uusin"] for x in P.uudet(muisti, [uudempi])] == ["2.0.4"]
    ajan_tasalla = P.rivi(SHELLY, "off", shelly().attributes)
    assert P.uudet({}, [ajan_tasalla]) == []


def test_monta_yhdeksi_ilmoitukseksi():
    rivit = [P.rivi("update.l%d" % n, "on", {"latest_version": "1", "installed_version": "0"}, laite="Laite %d" % n) for n in range(6)]
    i = P.ilmoitus(P.uudet({}, rivit))
    assert i["otsikko"] == "6 päivitystä saatavilla" and i["teksti"].endswith("ja 2 muuta") and len(i["paivitykset"]) == 6


def _vahti(tilat):
    v = P.PaivitysVahti.__new__(P.PaivitysVahti)
    v.hass = types.SimpleNamespace(states=types.SimpleNamespace(async_all=lambda d=None: tilat))
    v.ilmoitetut, v.ilmoitukset, v._purut = {}, [], []
    tallennettu = []

    async def tallenna():
        tallennettu.append(dict(v.ilmoitetut))
    v.tallenna = tallenna
    return v, tallennettu


def test_vahti_ei_toista_ja_karsii_poistuneet():
    v, tallennettu = _vahti([shelly()])
    assert asyncio.run(v.tarkista())["laji"] == "paivitys" and len(v.ilmoitukset) == 1
    assert asyncio.run(v.tarkista()) is None and len(v.ilmoitukset) == 1 and len(tallennettu) == 1   # toinen kierros: hiljaa
    v.hass.states.async_all = lambda d=None: []                                                       # laite poistettu
    asyncio.run(v.tarkista())
    assert v.ilmoitetut == {} and len(v.ilmoitukset) == 1


class Palvelut:
    def __init__(self):
        self.kutsut = []

    async def async_call(self, d, p, data, blocking=False):
        self.kutsut.append((d, p, data))


def _hallinta(tilat):
    s = {t.entity_id: t for t in tilat}
    hass = types.SimpleNamespace(states=types.SimpleNamespace(get=s.get, async_all=lambda d=None: tilat), services=Palvelut())
    return hallinta.Hallinta(hass), hass


def test_ohita_vain_saatavilla_olevalle_update_entiteetille():
    h, hass = _hallinta([shelly(), Tila("update.ajan_tasalla", "off"), Tila("switch.sauna", "on")])
    ok, t = asyncio.run(h.suorita("paivita_ohita", {"entiteetti": SHELLY}))
    assert ok and t["versio"] == "2.0.3" and hass.services.kutsut == [("update", "skip", {"entity_id": SHELLY})]
    for eid, syy in (("update.ajan_tasalla", "ei_paivitettavaa"), ("switch.sauna", "paivitysta_ei_loydy"), ("update.X", "paivitysta_ei_loydy")):
        ok, t = asyncio.run(h.suorita("paivita_ohita", {"entiteetti": eid}))
        assert not ok and t["syy"] == syy
    assert len(hass.services.kutsut) == 1


def test_palauta_vain_ohitetulle_eika_asenna():
    ohitettu = Tila("update.ohitettu", "off", latest_version="2.1.1", skipped_version="2.1.1")
    h, hass = _hallinta([ohitettu, Tila("update.ajan_tasalla", "off"), Tila("switch.sauna", "on")])
    ok, t = asyncio.run(h.suorita("paivita_palauta", {"entiteetti": "update.ohitettu"}))
    assert ok and t["palautettu"] == "update.ohitettu" and hass.services.kutsut == [("update", "clear_skipped", {"entity_id": "update.ohitettu"})]
    for eid, syy in (("update.ajan_tasalla", "ei_ohitettua"), ("switch.sauna", "paivitysta_ei_loydy")):
        ok, t = asyncio.run(h.suorita("paivita_palauta", {"entiteetti": eid}))
        assert not ok and t["syy"] == syy
    assert len(hass.services.kutsut) == 1


def test_paivita_varmuuskopio_valinnainen():
    ha = Tila("update.home_assistant_core_update", "on", latest_version="2026.12.2", supported_features=1 | 8)
    h, hass = _hallinta([ha])
    asyncio.run(h.suorita("paivita", {"entiteetti": ha.entity_id}))
    asyncio.run(h.suorita("paivita", {"entiteetti": ha.entity_id, "varmuuskopio": False}))
    assert [k[2].get("backup") for k in hass.services.kutsut] == [True, None]


def test_paivitykset_tulos_ja_toiminto_sallittu():
    from test_silta import const

    assert "paivita_ohita" in const.HALLINTA_TOIMINNOT and const.HALLINTA_VERSIO >= 48
    h, _ = _hallinta([shelly(), Tila("sensor.backup_last_successful_automatic_backup", "2026-12-16")])
    ok, t = asyncio.run(h.suorita("paivitykset", {}))
    assert ok and t["paivitykset"][0]["entiteetti"] == SHELLY and t["paivitykset"][0]["ryhma"] == "laite"
    assert t["varmuuskopiot"] == {"last_successful_automatic_backup": "2026-12-16"}
