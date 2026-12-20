"""🔌 shelly_yhdista ja shelly_paivita_osoite (HALLINTA 100, Home 5 20.12.2026; docs/suunnitelmat/shelly-yhdista-1220.md).
Oire: Shelly Cloud näyttää laitteen onlinena, mutta HA «Ei yhteyttä», eikä se palaa. Entry pysyy `loaded`, joten `ipvahti` ei herää.
Vartijat: entry ladataan uudelleen vain kun laite vastaa; osoitetta EI vaihdeta ilman kertakäyttöistä vahvistusta; ei osoitteita eikä MAC:ia vastauksessa."""
import asyncio
import json
import types
from types import SimpleNamespace as N

from test_silta import _lataa, const, hallinta

SY = _lataa("shellyyhdista")
LH = _lataa("laitehaku")
IV = _lataa("ipvahti")
MAC = "e4b3233f8960"
VANHA, UUSI = "192.168.1.50", "192.168.1.77"


def _tuore():
    """Muut testit lataavat moduulit uudelleen (sys.modules vaihtuu): käytetään tässä testissä juuri ladattuja, joita hallinta tuo kutsuhetkellä."""
    global SY, LH, IV
    SY, LH, IV = _lataa("shellyyhdista"), _lataa("laitehaku"), _lataa("ipvahti")


class _T:
    def __init__(self, v):
        self.value = v


def _laite(vastaa_osoitteessa=None, loytyy=None, tila="loaded", mykka=(3, 0), uusi_tila="loaded", unique_id="E4B3233F8960"):
    """vastaa_osoitteessa: osoite, jossa laite vastaa; loytyy: {osoite: mac} aliverkon haussa."""
    e = N(entry_id="e1", domain="shelly", title="Shelly", unique_id=unique_id, data={"host": VANHA}, state=_T(tila), disabled_by=None)
    ladatut, paivitykset = [], []

    async def reload(entry_id):
        ladatut.append(entry_id)
        e.state = _T(uusi_tila)
        return uusi_tila == "loaded"

    def paivita(entry, data):
        paivitykset.append(data)
        entry.data = data

    ce = N(async_entries=lambda d=None: [e], async_reload=reload, async_update_entry=paivita, async_get_entry=lambda i: e)
    hass = N(data={}, config_entries=ce)

    async def info(host, *a, **k):
        return MAC if host == vastaa_osoitteessa else None

    async def hae(osoitteet, *a, **k):
        return dict(loytyy or {})

    async def aliverkot(_hass):
        return [("192.168.1.2", 24)]

    _tuore()
    LH.shelly_info, LH.hae_shelly_macit = info, hae
    IV.aliverkot = aliverkot
    IV.entry_mykka = lambda h, i: mykka
    return hallinta.Hallinta(hass), e, ladatut, paivitykset


def aja(h, toiminto, tiedot):
    return asyncio.run(h.suorita(toiminto, tiedot))


def test_laite_vastaa_entry_ladataan_uudelleen():
    h, e, ladatut, _ = _laite(vastaa_osoitteessa=VANHA)
    ok, t = aja(h, "shelly_yhdista", {"mac": MAC})
    assert ok and t["tulos"] == "ladattu_uudelleen" and ladatut == ["e1"] and t["vastaa_osoitteessa"] is True
    assert (t["entiteetteja"], t["saatavilla_ennen"], t["entry_tila_ennen"]) == (3, 0, "loaded")   # H1: loaded mutta mykkä


def test_laite_vastaa_mutta_entry_ei_latautunut():
    h, *_ = _laite(vastaa_osoitteessa=VANHA, uusi_tila="setup_retry")
    ok, t = aja(h, "shelly_yhdista", {"mac": MAC})
    assert ok and t["tulos"] == "ei_palannut" and t["entry_tila_jalkeen"] == "setup_retry"


def test_osoite_vaihtunut_ei_muuta_mitaan_ja_antaa_varmistuksen():
    h, e, ladatut, paiv = _laite(vastaa_osoitteessa=None, loytyy={UUSI: MAC, "192.168.1.9": "aabbccddeeff"})
    ok, t = aja(h, "shelly_yhdista", {"mac": MAC})
    assert ok and t["tulos"] == "osoite_muuttunut" and t["loytyi_toisesta_osoitteesta"] is True and t["varmistus"]
    assert ladatut == [] and paiv == [] and e.data["host"] == VANHA   # ei reloadia, ei osoitteen muutosta
    kokonaan = json.dumps(t)
    assert UUSI not in kokonaan and VANHA not in kokonaan and MAC not in kokonaan and "e4:b3" not in kokonaan   # ei osoitteita, ei MAC:ia


def test_ei_vastaa_ei_loydy_mistaan():
    h, _, ladatut, paiv = _laite(vastaa_osoitteessa=None, loytyy={})
    ok, t = aja(h, "shelly_yhdista", {"mac": MAC})
    assert ok and t["tulos"] == "ei_vastaa" and "varmistus" not in t and ladatut == [] and paiv == []


def test_kaksi_osumaa_samalla_macilla_ei_arvata():
    h, *_ = _laite(vastaa_osoitteessa=None, loytyy={UUSI: MAC, "192.168.1.99": MAC})
    ok, t = aja(h, "shelly_yhdista", {"mac": MAC})
    assert ok and t["tulos"] == "ei_vastaa"


def test_tuntematon_mac_ja_virheellinen_mac():
    h, *_ = _laite(vastaa_osoitteessa=VANHA)
    ok, t = aja(h, "shelly_yhdista", {"mac": "aabbccddeeff"})
    assert ok and t["tulos"] == "ei_shelly"
    ok, t = aja(h, "shelly_yhdista", {"mac": "ei-mac"})
    assert not ok


def test_paivita_osoite_vain_vahvistuksella():
    h, e, ladatut, paiv = _laite(vastaa_osoitteessa=None, loytyy={UUSI: MAC})
    _, t = aja(h, "shelly_yhdista", {"mac": MAC})
    # ilman tunnistetta ja väärällä tunnisteella ei muutu mikään
    for huono in ({"mac": MAC}, {"mac": MAC, "varmistus": "arvaus"}, {"mac": MAC, "varmistus": ""}):
        ok, v = aja(h, "shelly_paivita_osoite", huono)
        assert not ok and e.data["host"] == VANHA and paiv == []
    # uusi osoite vastaa nyt
    async def info(host, *a, **k):
        return MAC if host == UUSI else None
    LH.shelly_info = info
    ok, v = aja(h, "shelly_paivita_osoite", {"mac": MAC, "varmistus": t["varmistus"]})
    assert ok and v["tulos"] == "osoite_paivitetty" and e.data["host"] == UUSI and ladatut == ["e1"]
    assert UUSI not in json.dumps(v)
    ok, _ = aja(h, "shelly_paivita_osoite", {"mac": MAC, "varmistus": t["varmistus"]})   # kertakäyttöinen
    assert not ok


def test_paivita_osoite_varmistaa_laitteen_ennen_vaihtoa():
    h, e, ladatut, paiv = _laite(vastaa_osoitteessa=None, loytyy={UUSI: MAC})
    _, t = aja(h, "shelly_yhdista", {"mac": MAC})
    ok, v = aja(h, "shelly_paivita_osoite", {"mac": MAC, "varmistus": t["varmistus"]})   # laite ei vastaa uudessa osoitteessa (info palauttaa None)
    assert not ok and e.data["host"] == VANHA and paiv == [] and ladatut == []


def test_varmistukset_ajoitus_sidonta_ja_yksiloivyys():
    v = SY.Varmistukset()
    a, b = v.luo("e1", UUSI, 1000), v.luo("e1", UUSI, 1000)
    assert a != b and UUSI not in a
    assert v.kayta(a, "e2", 1001) is None          # väärä entry, ei kulu
    assert v.kayta(a, "e1", 1001) == UUSI
    assert v.kayta(a, "e1", 1001) is None          # kertakäyttöinen
    assert v.kayta(b, "e1", 1000 + SY.VARMISTUS_ELINAIKA_S) is None   # vanhentunut
    assert v.kayta(None, "e1", 1) is None


def test_mykka_ja_tulosvalinta():
    assert SY.mykka(3, 0) and not SY.mykka(3, 1) and not SY.mykka(0, 0)
    assert SY.entiteettiyhteenveto(["unavailable", None, "on", "off"]) == (4, 2)
    assert SY.valitse_tulos(True, True, False) == "ladattu_uudelleen" and SY.valitse_tulos(True, False, False) == "ei_palannut"
    assert SY.valitse_tulos(False, False, True) == "osoite_muuttunut" and SY.valitse_tulos(False, False, False) == "ei_vastaa"
    assert SY.mac12("E4:B3:23:3F:89:60") == MAC and SY.mac12("E4B3233F8960") == MAC and SY.mac12("e4b3") is None and SY.mac12(None) is None


def test_komennot_rekisteroity_ja_muuttavat():
    assert "shelly_yhdista" in const.HALLINTA_TOIMINNOT and "shelly_paivita_osoite" in const.HALLINTA_TOIMINNOT


# ── ipvahti: «loaded mutta mykkä» (H1) ja kirjaus unique_id:stä (H2) ──
def _vahti(entry, mykka_arvo=(3, 0), vastaa=None, loytyy=None):
    tapahtumat, taskit = [], []
    async def info(host, *a, **k):
        return MAC if host == vastaa else None
    async def hae(osoitteet, *a, **k):
        return dict(loytyy or {})
    async def aliverkot(_h):
        return [("192.168.1.2", 24)]
    async def suorita(f, *a):
        return {}
    _tuore()
    LH.shelly_info, LH.hae_shelly_macit = info, hae
    IV.aliverkot, IV.entry_mykka = aliverkot, (lambda h, i: mykka_arvo)
    ladatut = []
    async def reload(i):
        ladatut.append(i)
    hass = N(data={}, config_entries=N(async_entries=lambda d=None: [entry], async_reload=reload),
             bus=N(async_fire=lambda n, d: tapahtumat.append((n, d))), async_create_task=lambda c: taskit.append(asyncio.ensure_future(c)),
             async_add_executor_job=suorita)
    v = IV.IpVahti.__new__(IV.IpVahti)
    v.hass, v.kirjaukset, v.loki, v._ei_kaynnissa, v._haku, v._purut, v._mykka = hass, {}, [], {}, {}, [], {}
    async def tallenna():
        pass
    v.tallenna = tallenna
    return v, ladatut, tapahtumat, taskit


def _entry(tila="loaded"):
    return N(entry_id="e1", domain="shelly", title="Shelly", unique_id="E4B3233F8960", data={"host": VANHA}, state=_T(tila))


async def _tarkista_ajat(v, taskit, ajat):
    import time as _t
    nyt = _t.time()
    for dt in ajat:
        _t.time = lambda dt=dt, nyt=nyt: nyt + dt   # ajan siirto
        await v.tarkista()
    await asyncio.gather(*taskit)


def test_mykka_alle_kymmenen_minuuttia_ei_tee_mitaan_ja_sen_jalkeen_lataa_uudelleen():
    import time as _t
    alku = _t.time
    try:
        e = _entry()
        v, ladatut, ev, taskit = _vahti(e, vastaa=VANHA)
        asyncio.run(_tarkista_ajat(v, taskit, [0, 5 * 60]))
        assert ladatut == [] and v.loki == []
        v2, ladatut2, ev2, taskit2 = _vahti(e, vastaa=VANHA)
        asyncio.run(_tarkista_ajat(v2, taskit2, [0, 11 * 60]))
        assert ladatut2 == ["e1"] and v2.loki[-1]["tapahtuma"] == "ladattu_uudelleen" and ev2[-1][0] == "klevra_shelly_mykka"
        assert e.data["host"] == VANHA
    finally:
        _t.time = alku


def test_mykka_osoite_muuttunut_vain_merkitaan_ei_vaihdeta_eika_osoitetta_lokiin():
    import time as _t
    alku = _t.time
    try:
        e = _entry()
        v, ladatut, ev, taskit = _vahti(e, vastaa=None, loytyy={UUSI: MAC})
        asyncio.run(_tarkista_ajat(v, taskit, [0, 11 * 60]))
        assert e.data["host"] == VANHA and ladatut == []
        assert v.loki[-1]["tapahtuma"] == "osoite_muuttunut"
        assert UUSI not in json.dumps(v.loki) and VANHA not in json.dumps(v.loki) and UUSI not in json.dumps([x[1] for x in ev]) and MAC not in json.dumps(v.loki)
    finally:
        _t.time = alku


def test_laite_palaa_ajastin_nollautuu():
    import time as _t
    alku = _t.time
    try:
        e = _entry()
        v, ladatut, ev, taskit = _vahti(e, mykka_arvo=(3, 0), vastaa=VANHA)
        asyncio.run(_tarkista_ajat(v, taskit, [0, 6 * 60]))
        assert "e1" in v._mykka
        IV.entry_mykka = lambda h, i: (3, 2)   # laite palasi
        asyncio.run(_tarkista_ajat(v, taskit, [7 * 60]))
        assert "e1" not in v._mykka and ladatut == []
    finally:
        _t.time = alku


def test_kirjaus_unique_idsta_kun_shelly_on_jo_poissa_lisaosan_kaynnistyessa():
    import time as _t
    alku = _t.time
    try:
        e = _entry(tila="setup_retry")
        v, *_ = _vahti(e)
        asyncio.run(v.tarkista())
        assert v.kirjaukset["e1"] == {"host": VANHA, "mac": MAC}
    finally:
        _t.time = alku
