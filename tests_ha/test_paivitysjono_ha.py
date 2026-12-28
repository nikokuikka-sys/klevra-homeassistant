"""⏳ Päivitysten jono oikealla Home Assistantilla (Niko 28.12.2026: Klevra ja Klevra Kaiuttimet yhtä aikaa, Home Assistant käynnistyi kesken
asennuksen ja riville jäi «Päivitetään 0 %»). Supervisorin työlista on korvattu, muu on oikeaa: rekisteri, tallennus, palvelut."""
import asyncio
from types import SimpleNamespace as N

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.klevra import autopaivitys as A
from custom_components.klevra import paivitysjono as J
from custom_components.klevra import paivitystulos as PT
from custom_components.klevra import paivitysvahti as PV
from custom_components.klevra.const import ETENEMINEN, LISAOSA_VERSIO
from custom_components.klevra.hallinta import Hallinta

SLUG = "a1b2c3_klevra_kaiuttimet"
KAIUTIN = "update.klevra_kaiuttimet_update"
CORE = "update.home_assistant_core_update"
SHELLY = "update.shelly_firmware"
OMA = "update.klevra_home_update"


def tyo(nimi, kohde=None, valmis=False, lapset=()):
    return N(name=nimi, reference=kohde, done=valmis, child_jobs=list(lapset))


PAIVITYSTYO = tyo("app_manager_update", SLUG)


@pytest.fixture
def koti(hass, monkeypatch):
    k = N(hass=hass, tyot=[], kutsut=[], virhe=None)
    k.asenna = {}

    class Tyot:
        async def info(self):
            if k.tyot is None:
                raise RuntimeError("ei vastaa")
            return N(jobs=list(k.tyot))

    monkeypatch.setattr("custom_components.klevra.etayhteys._supervisor", lambda h: N(jobs=Tyot()))
    monkeypatch.setattr(J, "ODOTUS_VALI_S", 0.01)
    monkeypatch.setattr(J, "PALUU_ODOTUS_S", 0.05)
    monkeypatch.setattr(PT, "VARMISTUS_VALI_S", 0.01)
    monkeypatch.setattr(PT, "VARMISTUS_ODOTUS_S", 0.02)
    hass.config.components.add("hassio")
    r = er.async_get(hass)
    for alusta, tunnus, nimi in (("hassio", SLUG + "_version_latest", "klevra_kaiuttimet_update"), ("hassio", "home_assistant_core_version_latest", "home_assistant_core_update"),
                                 ("shelly", "x-fw", "shelly_firmware"), ("hacs", "123", "klevra_home_update")):
        r.async_get_or_create("update", alusta, tunnus, suggested_object_id=nimi)

    def tila(eid, ennen="1", uusin="2", kaynnissa=False, prosentti=None, ominaisuudet=1):
        hass.states.async_set(eid, "on" if ennen != uusin else "off", {"installed_version": ennen, "latest_version": uusin, "in_progress": kaynnissa,
                                                                       "update_percentage": prosentti, "supported_features": ominaisuudet})
    k.tila = tila

    async def asenna(c):
        eid = c.data["entity_id"]
        eid = eid[0] if isinstance(eid, list) else eid
        k.kutsut.append(("alku", eid))
        if eid in k.asenna:
            await k.asenna[eid].wait()
        tila(eid, "2", "2")
        k.kutsut.append(("loppu", eid))

    async def kaynnista(c):
        k.kutsut.append(("restart", None))

    async def ohita(c):
        k.kutsut.append(("skip", c.data["entity_id"]))

    hass.services.async_register("update", "install", asenna)
    hass.services.async_register("update", "skip", ohita)
    hass.services.async_register("homeassistant", "restart", kaynnista)
    hass.services.async_register("homeassistant", "update_entity", lambda c: k.kutsut.append(("lue", c.data["entity_id"])))
    return k


async def _kunnes(ehto, s=3):
    for _ in range(int(s / 0.01)):
        if ehto():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("ei tapahtunut ajoissa")


def _rivi(vastaus, eid):
    return next(r for r in vastaus["paivitykset"] if r["entiteetti"] == eid)


# ── 1. Jono ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("lahde", ["supervisor", "entiteetti", "klevra", "kaiuttimet", "varmuuskopio"])
async def test_kaynnistys_odottaa_keskeneraista_asennusta(koti, monkeypatch, lahde):
    hass, h = koti.hass, Hallinta(koti.hass)
    monkeypatch.setattr(hass.loop, "call_later", lambda s, f, *a, **k: f() if s == 5 else type(hass.loop).call_later(hass.loop, s, f, *a, **k))
    koti.tila(SHELLY)
    vapauta = {"supervisor": lambda: koti.tyot.clear(), "entiteetti": lambda: koti.tila(SHELLY, "2", "2"),
               "klevra": lambda: h._paivitystulokset().loppu("update.x", True, None, 1),
               "kaiuttimet": lambda: hass.data.pop("klevra_kaiuttimet"),
               "varmuuskopio": lambda: hass.states.async_set("sensor.backup_backup_manager_state", "idle")}[lahde]
    if lahde == "supervisor":
        koti.tyot.append(PAIVITYSTYO)
    elif lahde == "entiteetti":
        koti.tila(SHELLY, kaynnissa=True)
    elif lahde == "klevra":
        h._paivitystulokset().alku("update.x", "1", "2", 1)
    elif lahde == "kaiuttimet":
        hass.data["klevra_kaiuttimet"] = N(_asentaa=lambda: True)
    else:
        hass.states.async_set("sensor.backup_backup_manager_state", "create_backup")
    ok, t = await h.suorita("kaynnista_uudelleen", {})
    assert ok and t["odottaa"] and "kaynnistyy_s" not in t
    await asyncio.sleep(0.1)
    assert ("restart", None) not in koti.kutsut
    vapauta()
    await _kunnes(lambda: ("restart", None) in koti.kutsut)
    assert koti.kutsut.count(("restart", None)) == 1 and J.KAYNNISTYS not in hass.data


async def test_vapaa_koti_kaynnistyy_heti_ja_vanha_kesken_tieto_ei_esta(koti):
    koti.tila(KAIUTIN, kaynnissa=True)                      # Home Assistant jätti tiedon päälle, Supervisorilla ei ole työtä
    assert await J.kesken(koti.hass) == []
    ok, t = await Hallinta(koti.hass).suorita("kaynnista_uudelleen", {})
    assert ok and t == {"kaynnistyy_s": 5}
    koti.tyot = None                                        # Supervisor ei vastaa: entiteettiin luotetaan
    assert await J.kesken(koti.hass) == [KAIUTIN]


async def test_kaynnistys_ei_odota_ikuisesti_ja_kaksi_pyyntoa_on_yksi_kaynnistys(koti, monkeypatch):
    koti.tyot.append(PAIVITYSTYO)
    a = asyncio.create_task(J.kaynnista_vuorollaan(koti.hass))
    await asyncio.sleep(0.03)
    assert await J.kaynnista_vuorollaan(koti.hass) is False and not koti.kutsut
    monkeypatch.setattr(J, "ODOTUS_MAX_S", 0)
    assert await a is True
    await koti.hass.async_block_till_done()
    assert koti.kutsut == [("restart", None)]


async def test_uudelleenkaynnistava_asennus_odottaa_ja_muut_odottavat_sita(koti):
    hass, h = koti.hass, Hallinta(koti.hass)
    for e in (KAIUTIN, CORE, SHELLY):
        koti.tila(e)
    koti.asenna = {KAIUTIN: asyncio.Event(), CORE: asyncio.Event()}
    await h._paivita({"entiteetti": KAIUTIN})
    await _kunnes(lambda: ("alku", KAIUTIN) in koti.kutsut)
    # Toinen Klevra-merkintä: sama jono.
    await Hallinta(hass)._paivita({"entiteetti": CORE})
    await asyncio.sleep(0.05)
    t = h._paivitystulokset()
    assert ("alku", CORE) not in koti.kutsut and t.hae(CORE)["odottaa"] is True
    koti.asenna[KAIUTIN].set()
    await _kunnes(lambda: ("alku", CORE) in koti.kutsut)
    assert "odottaa" not in t.hae(CORE)
    await h._paivita({"entiteetti": SHELLY})
    await asyncio.sleep(0.05)
    assert ("alku", SHELLY) not in koti.kutsut and t.hae(SHELLY)["odottaa"] is True
    koti.asenna[CORE].set()
    await _kunnes(lambda: not any(t.kaynnissa(e) for e in (KAIUTIN, CORE, SHELLY)))
    assert [t.hae(e)["tila"] for e in (KAIUTIN, CORE, SHELLY)] == ["onnistui"] * 3


async def test_kaksi_uudelleenkaynnistavaa_eivat_lukitse_toisiaan(koti):
    h = Hallinta(koti.hass)
    koti.tyot.append(PAIVITYSTYO)                                   # molemmat ehtivät jonoon ennen ensimmäisen vuoroa
    for e in (CORE, OMA):
        koti.tila(e)
        await h._paivita({"entiteetti": e})
    await asyncio.sleep(0.03)
    koti.tyot.clear()
    t = h._paivitystulokset()
    await _kunnes(lambda: not t.kaynnissa(CORE) and not t.kaynnissa(OMA))
    assert koti.kutsut == [("alku", CORE), ("loppu", CORE), ("alku", OMA), ("loppu", OMA)]


async def test_laitteet_eivat_odota_toisiaan(koti):
    h = Hallinta(koti.hass)
    koti.tila(KAIUTIN), koti.tila(SHELLY)
    koti.asenna = {KAIUTIN: asyncio.Event()}
    koti.tyot.append(PAIVITYSTYO)
    await h._paivita({"entiteetti": KAIUTIN})
    await h._paivita({"entiteetti": SHELLY})
    await _kunnes(lambda: ("loppu", SHELLY) in koti.kutsut)
    koti.asenna[KAIUTIN].set()
    await _kunnes(lambda: not h._paivitystulokset().kaynnissa(KAIUTIN))


async def test_supervisorin_tyo_yli_enimmaisajan_ei_aloita_asennusta(koti, monkeypatch):
    monkeypatch.setattr(J, "ODOTUS_MAX_S", 0)
    koti.tyot.append(PAIVITYSTYO)
    koti.tila(CORE)
    h = Hallinta(koti.hass)
    await h._paivita({"entiteetti": CORE})
    await _kunnes(lambda: not h._paivitystulokset().kaynnissa(CORE))
    assert h._paivitystulokset().hae(CORE)["syy"] == "asennus_epaonnistui" and koti.kutsut == []


async def test_autopaivitys_nakee_supervisorin_tyon(koti):
    assert await A.esteet_ja_asennukset(koti.hass, ["sauna"]) == ["sauna"]
    koti.tyot.append(PAIVITYSTYO)
    assert await A.esteet_ja_asennukset(koti.hass, []) == ["paivitys_kesken"]
    koti.tyot[:] = [tyo("backup_manager_partial_backup")]
    assert await A.esteet_ja_asennukset(koti.hass, []) == ["varmuuskopiointi"]
    a = A.AutoPaivitys(koti.hass)
    a._restart_myohemmin = lambda *x: koti.kutsut.append("lykkays")
    await a._restart_jos_saa(A._nyt())
    assert koti.kutsut == ["lykkays"]
    koti.tyot.clear()
    await a._restart_jos_saa(A._nyt())
    await koti.hass.async_block_till_done()
    assert koti.kutsut == ["lykkays", ("restart", None)]


def test_supervisorin_tyot_vanhat_ja_uudet_nimet():
    f = J.poimi_tyot
    assert f([tyo("addon_manager_update", "x"), tyo("app_manager_install", "y"), tyo("home_assistant_core_update"), tyo("os_manager_update")]) == \
        [("sovellus", "x"), ("sovellus", "y"), ("core", None), ("os", None)]
    assert f([tyo("app_manager_update", "x", valmis=True), tyo("app_start", "x"), tyo("home_assistant_core_restart"), tyo("backup_manager_reload"), tyo(None)]) == []
    assert f([tyo("supervisor_auto_update", lapset=[tyo("supervisor_update")])]) == [("supervisor", None)]


# ── 2. Kesken jäänyt asennus ─────────────────────────────────────────────────

async def _uudelleen(koti, hass_storage, eid=KAIUTIN, tavoite="2"):
    """Asennus alkoi, ja Home Assistant käynnistyi uudelleen: muisti tyhjenee, levy jää."""
    hass = koti.hass
    await J.jono(hass).lataa()
    J.jono(hass).tulokset.alku(eid, "1", tavoite, 1)
    J.jono(hass).tulokset.loppu(eid, False, "peruttu", 2)          # sammutus peruu taustatehtävän
    await asyncio.sleep(0.05)
    from pytest_homeassistant_custom_component.common import async_fire_time_changed
    from homeassistant.util import dt as dt_util
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass_storage["klevra.paivitysjono"]["data"]["asennukset"][eid]["tila"] == "kaynnissa"
    hass.data.pop(J.AVAIN)


async def test_kesken_jaanyt_valmistui(koti, hass_storage):
    await _uudelleen(koti, hass_storage)
    koti.tila(KAIUTIN, "2", "2")
    await J.kaynnista(koti.hass)
    t = J.jono(koti.hass).tulokset
    await _kunnes(lambda: not t.kaynnissa(KAIUTIN))
    assert t.hae(KAIUTIN)["tila"] == "onnistui" and t.hae(KAIUTIN)["jalkeen"] == "2"


async def test_kesken_jaanyt_jatkuu_ja_valmistuu(koti, hass_storage):
    await _uudelleen(koti, hass_storage)
    koti.tila(KAIUTIN)                                              # Home Assistant ei itse tiedä, että asennus jatkuu
    koti.tyot.append(PAIVITYSTYO)
    await J.kaynnista(koti.hass)
    t = J.jono(koti.hass).tulokset
    await asyncio.sleep(0.2)                                        # selvästi yli PALUU_ODOTUS_S
    assert t.kaynnissa(KAIUTIN)
    r = _rivi(await Hallinta(koti.hass)._paivitykset({}), KAIUTIN)
    assert r["kaynnissa"] is True and r["eteneminen"] == ETENEMINEN and r["asennus"]["tila"] == "kaynnissa"
    koti.tyot.clear()
    await _kunnes(lambda: ("lue", KAIUTIN) in koti.kutsut or ("lue", [KAIUTIN]) in koti.kutsut)     # uusi versio luetaan heti
    koti.tila(KAIUTIN, "2", "2")
    await _kunnes(lambda: not t.kaynnissa(KAIUTIN))
    assert t.hae(KAIUTIN)["tila"] == "onnistui"


async def test_kesken_jaanyt_keskeytyi_ja_uusi_yritys_onnistuu(koti, hass_storage):
    await _uudelleen(koti, hass_storage)
    koti.tila(KAIUTIN, kaynnissa=True, prosentti=0)                 # ikuinen «Päivitetään 0 %»
    await J.kaynnista(koti.hass)
    h = Hallinta(koti.hass)
    t = h._paivitystulokset()
    await _kunnes(lambda: not t.kaynnissa(KAIUTIN))
    r = _rivi(await h._paivitykset({}), KAIUTIN)
    assert (r["kaynnissa"], r["prosentti"], r["eteneminen"]) == (False, None, None)
    assert (r["asennus"]["tila"], r["asennus"]["syy"]) == ("epaonnistui", "peruttu")
    assert t.levylle()[KAIUTIN]["tila"] == "epaonnistui"            # seuraava käynnistys ei aloita selvitystä alusta
    assert not [k for k in koti.kutsut if k[0] == "alku"]           # Klevra ei asenna itse uudelleen
    await h._paivita({"entiteetti": KAIUTIN})
    await _kunnes(lambda: not t.kaynnissa(KAIUTIN))
    assert t.hae(KAIUTIN)["tila"] == "onnistui"


async def test_hacs_lataus_selvitetaan_repon_versiosta(koti, hass_storage):
    await _uudelleen(koti, hass_storage, "hacs:a/b")
    await J.kaynnista(koti.hass, lambda eid: "2")
    t = J.jono(koti.hass).tulokset
    await _kunnes(lambda: not t.kaynnissa("hacs:a/b"))
    assert t.hae("hacs:a/b")["tila"] == "onnistui"


async def test_lukukelvoton_tallennus_ei_esta_kaynnistysta(koti, hass_storage):
    hass_storage["klevra.paivitysjono"] = {"version": 1, "minor_version": 1, "key": "klevra.paivitysjono", "data": {"asennukset": {KAIUTIN: 3, "x": {"tila": "outo"}}}}
    await J.kaynnista(koti.hass)
    assert J.jono(koti.hass).tulokset.kaikki() == {}


def test_vanha_epaonnistunut_unohtuu():
    t = PT.Tulokset()
    d = {"a": {"tila": "epaonnistui", "paattyi": 0, "syy": "peruttu"}, "b": {"tila": "epaonnistui", "paattyi": 90, "syy": "peruttu"}}
    assert t.palauta(d, 100, 50) == [] and list(t.kaikki()) == ["b"]


# ── 3. Eteneminen ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("prosentti,naytetaan,teksti", [(0, None, ETENEMINEN), (None, None, ETENEMINEN), (17, 17, None)])
async def test_nolla_prosenttia_on_teksti(koti, prosentti, naytetaan, teksti):
    koti.tyot.append(PAIVITYSTYO)
    koti.tila(KAIUTIN, kaynnissa=True, prosentti=prosentti)
    r = _rivi(await Hallinta(koti.hass)._paivitykset({}), KAIUTIN)
    assert (r["kaynnissa"], r["prosentti"], r["eteneminen"]) == (True, naytetaan, teksti)


# ── Klevran oma HACS-rivi ────────────────────────────────────────────────────

async def test_kaytossa_oleva_klevra_ei_ole_paivitys(koti):
    koti.tila(OMA, "v1.0.0", "v" + LISAOSA_VERSIO)
    h = Hallinta(koti.hass)
    r = _rivi(await h._paivitykset({}), OMA)
    assert (r["saatavilla"], r["versio"], r["uusin"]) == (False, "v" + LISAOSA_VERSIO, "v" + LISAOSA_VERSIO)
    ok, t = await h.suorita("paivita", {"entiteetti": OMA})
    assert not ok and t["syy"] == "ei_paivitettavaa"
    v = PV.PaivitysVahti(koti.hass)
    assert await v.tarkista() is None                               # ei ilmoitusta
    await v.tarkista()
    assert [k[0] for k in koti.kutsut] == ["skip"]                  # kerran per versio


async def test_uudempi_klevra_ja_muut_rivit_ennallaan(koti):
    koti.tila(OMA, "v1.0.0", "v99.0.0"), koti.tila(SHELLY, "1.0.0", "1.0.1")
    v = PV.PaivitysVahti(koti.hass)
    assert len((await v.tarkista())["paivitykset"]) == 2 and koti.kutsut == []
    f = PV.oma_ajan_tasalla
    assert f("hacs:R7media/klevra-homeassistant", "1.0.0", "1.2.0", "1.2.0") and f(OMA, "v1.0.0", "v1.1.0", "1.2.0")
    assert not f(OMA, "v1.0.0", "abcdef1", "1.2.0") and not f("update.klevra_kaiuttimet_update", "1.0.0", "1.1.0", "1.2.0")
    assert not f(OMA, "v1.3.0", "v1.3.0", "1.2.0")                  # ladattu, odottaa uudelleenkäynnistystä
