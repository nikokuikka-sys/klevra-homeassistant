"""⏳ Päivitysten jono oikealla Home Assistantilla (Niko 28.12.2026: Klevra ja Klevra Kaiuttimet yhtä aikaa, Home Assistant käynnistyi kesken
asennuksen ja riville jäi «Päivitetään 0 %»). Supervisorin työlista on korvattu, muu on oikeaa: rekisteri, tallennus, palvelut."""
import asyncio
import hashlib
import io
import json
import zipfile
from types import SimpleNamespace as N

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.klevra import autopaivitys as A
from custom_components.klevra import itsepaivitys as I
from custom_components.klevra import paivitysjono as J
from custom_components.klevra import paivitystulos as PT
from custom_components.klevra import paivitysvahti as PV
from custom_components.klevra.const import ETENEMINEN, LISAOSA_VERSIO
from custom_components.klevra.hallinta import KESKEN, Hallinta
from custom_components.klevra.paloturva import PaloturvaHallinta
from custom_components.klevra.paloturvasaannot import Paloturva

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
    monkeypatch.setitem(KESKEN, "n", 0), monkeypatch.setitem(KESKEN, "valmis", 0.0)     # edellisen testin toiminto ei ole este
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

    hass.services.async_register("update", "install", asenna)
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
    # 🔴 Vanha sovellus näyttää jokaisesta onnistuneesta vastauksesta «käynnistyy uudelleen» ja syykoodin sijaan viestin.
    assert not ok and t["odottaa"] and "kaynnistyy_s" not in t and "syy" not in t and "käynnistyy uudelleen itse, kun" in t["viesti"]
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


# ── Klevran oma päivitys ja palautus ─────────────────────────────────────────

def _paketti(versio):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("klevra/manifest.json", json.dumps({"domain": "klevra", "version": versio}))
        z.writestr("klevra/__init__.py", ""), z.writestr("klevra/const.py", "")
    return b.getvalue()


@pytest.fixture
def itse(koti, tmp_path, monkeypatch):
    """Oikea lataus, tarkistus ja vaihto väliaikaisessa kansiossa. Viiden sekunnin viive on lyhennetty."""
    hass, data = koti.hass, _paketti("99.0.0")
    _levylle(koti, tmp_path, monkeypatch, LISAOSA_VERSIO)
    (tmp_path / "custom_components/klevra/__init__.py").write_text("")
    monkeypatch.setattr(I, "tuontitesti", lambda juuri: None)

    class Vastaus:
        status, content_length = 200, len(data)

        def __init__(self):
            self.content = N(iter_chunked=self._palat)

        async def _palat(self, _n):
            yield data

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", lambda _h: N(get=lambda *a, **k: Vastaus()))
    aito = hass.loop.call_later
    monkeypatch.setattr(hass.loop, "call_later", lambda s, f, *a, **k: aito(0.01 if s == 5 else s, f, *a, **k))
    koti.tyo = tmp_path / ".klevra_paivitys"
    koti.levylla = lambda: json.loads((tmp_path / "custom_components/klevra/manifest.json").read_text())["version"]
    koti.pyynto = {"versio": "99.0.0", "sha256": hashlib.sha256(data).hexdigest()}
    return koti


async def test_itsepaivitys_odottaa_ennen_tiedostojen_vaihtoa(itse):
    """🔴 Katselmus 28.12.2026: tiedostot vaihtuivat heti, ja vanha koodi ajoi tunnin uusien tiedostojen päällä."""
    itse.tyot.append(PAIVITYSTYO)
    h = Hallinta(itse.hass)
    ok, t = await h.suorita("itsepaivita", itse.pyynto)
    assert not ok and "syy" not in t and t["viesti"].endswith("Klevra päivittyy, kun se on valmis.") and t["odottaa"] and "paivitetty" not in t and "kaynnistyy_s" not in t
    assert (await h.suorita("itsepaivita", itse.pyynto))[1] == {"syy": "asennus_kaynnissa"}      # jo jonossa
    ok, t = await h.suorita("kaynnista_uudelleen", {})                                           # käynnistys odottaa myös päivitystä
    assert not ok
    await asyncio.sleep(0.1)
    assert itse.levylla() == LISAOSA_VERSIO and I.lue_merkki(itse.tyo) is None and not itse.kutsut
    itse.tyot.clear()
    await _kunnes(lambda: itse.kutsut)
    assert itse.kutsut[0] == ("restart", None) and itse.levylla() == "99.0.0" and I.lue_merkki(itse.tyo)["versio"] == "99.0.0"
    assert J.jono(itse.hass).tulokset.hae(PT.ITSE) is None


ANTURI = "binary_sensor.anturi"


def _paloturva(hass, monkeypatch, **asetukset):
    """Oikea paloturva kuuntelee kodin tiloja. Vain toimet (kuulutus, valot, ilmoitus) on jätetty pois."""
    pt = PaloturvaHallinta(hass)
    pt.p = Paloturva({"asetukset": asetukset})
    monkeypatch.setattr(pt, "_toimi", lambda *_a, **_k: None)

    async def tallenna():
        pass
    monkeypatch.setattr(pt, "tallenna", tallenna)
    hass.data["klevra_paloturva"] = pt
    pt._purut.append(hass.bus.async_listen("state_changed", pt._muuttui))
    return pt


def _anturi(hass, luokka, tila="on"):
    hass.states.async_set(ANTURI, tila, {"device_class": luokka})


def _kuittaa(pt, luokka):
    if luokka == "moisture":
        pt.p.kuittaa_vuoto(1, [ANTURI], [t.entity_id for t in pt.vuotoanturit_tilat() if t.state == "on"])
    else:
        pt.p.kuittaa(1)


def _halytys(hass, laji, paalla):
    if laji == "halytin":
        hass.states.async_set("alarm_control_panel.koti", "triggered" if paalla else "armed_away")
    elif laji in ("palo", "vuoto"):
        luokka = "smoke" if laji == "palo" else "moisture"
        _anturi(hass, luokka, "on" if paalla else "off")
        if not paalla:
            _kuittaa(hass.data["klevra_paloturva"], luokka)
    elif laji == "oma":
        hass.data["klevra_halytin"] = N(h=N(tila="poissa", vaihe="sisaantulo" if paalla else None), pura=lambda: None)
    else:
        hass.data["klevra_paloturva"] = N(p=N(aktiivinen=False, vuodot={"x": {}} if paalla else {}))


LAJIT = ["halytin", "palo", "vuoto", "oma", "kuittaamaton"]


@pytest.mark.parametrize("raja", [3600, 0])
@pytest.mark.parametrize("laji", LAJIT)
async def test_halytys_odotuksen_aikana_lykkaa_kaynnistysta(itse, monkeypatch, laji, raja):
    """🔴 Katselmus 29.12.2026: hälytin laukesi, kun käynnistys odotti vuoroaan. Asennus valmistui, ja koti käynnistyi kesken hälytyksen."""
    hass = itse.hass
    pt = _paloturva(hass, monkeypatch)
    I.kirjoita_merkki(itse.tyo, "99.0.0", LISAOSA_VERSIO, 1000)
    itse.tyot.append(PAIVITYSTYO)
    await Hallinta(hass).suorita("kaynnista_uudelleen", {})
    await asyncio.sleep(0.03)
    _halytys(hass, laji, True)
    if raja:
        itse.tyot.clear()
    monkeypatch.setattr(J, "ODOTUS_MAX_S", raja)            # 0 = enimmäisaika on jo täynnä
    await asyncio.sleep(0.05)
    I.kirjoita_merkki(itse.tyo, "99.0.0", LISAOSA_VERSIO, 1000)
    await _kunnes(lambda: I.tuore_paivitys(itse.tyo, "99.0.0"))
    assert not itse.kutsut
    _halytys(hass, laji, False)
    await _kunnes(lambda: ("restart", None) in itse.kutsut)
    pt.lopeta()


@pytest.mark.parametrize("laji", LAJIT)
async def test_halytys_odotuksen_aikana_lykkaa_tiedostojen_vaihtoa(itse, monkeypatch, laji):
    pt = _paloturva(itse.hass, monkeypatch)
    itse.tyot.append(PAIVITYSTYO)
    await Hallinta(itse.hass).suorita("itsepaivita", itse.pyynto)
    _halytys(itse.hass, laji, True)
    itse.tyot.clear()
    await asyncio.sleep(0.08)
    assert itse.levylla() == LISAOSA_VERSIO and not itse.kutsut
    itse.tyot.append(PAIVITYSTYO)                           # hälytyksen aikana alkoi uusi asennus: vuoro tarkistetaan uudelleen
    _halytys(itse.hass, laji, False)
    await asyncio.sleep(0.05)
    assert itse.levylla() == LISAOSA_VERSIO and not itse.kutsut
    itse.tyot.clear()
    await _kunnes(lambda: itse.kutsut)
    assert itse.levylla() == "99.0.0" and itse.kutsut == [("restart", None)]
    pt.lopeta()


# Sama määritelmä kuin paloturvalla: ohitetut anturit ja kuittaus.
LUOKAT = ["moisture", "smoke", "gas", "carbon_monoxide"]


@pytest.mark.parametrize("luokka", LUOKAT)
async def test_ohitettu_anturi_ei_lykkaa(itse, monkeypatch, luokka):
    """🔴 Sadeanturi on moisture-anturi: sateella käynnistys ja päivitys eivät olisi koskaan alkaneet."""
    hass, pt = itse.hass, _paloturva(itse.hass, monkeypatch, ohitetut=[ANTURI])
    _anturi(hass, luokka)
    await asyncio.sleep(0)
    assert J.halytykset(hass) == [] and A.esteet(hass) == [] and not pt.p.vuodot and not pt.p.aktiivinen
    hass.states.async_set("binary_sensor.toinen", "on", {"device_class": luokka})         # muut anturit estävät yhä
    assert J.halytykset(hass) and "vuoto_tai_palo" in A.esteet(hass)
    hass.states.async_set("binary_sensor.toinen", "off", {"device_class": luokka})
    await asyncio.sleep(0)
    _kuittaa(pt, luokka), pt.p.vuodot.clear()
    ok, t = await Hallinta(hass).suorita("itsepaivita", itse.pyynto)
    assert ok and t["paivitetty"] == "99.0.0"
    pt.lopeta()


@pytest.mark.parametrize("luokka", LUOKAT)
async def test_aito_halytys_lykkaa_kuittaukseen_asti(itse, monkeypatch, luokka):
    """Kuiva tai savuton anturi ei riitä, ja kuitattu riittää, vaikka anturi olisi yhä päällä. Enimmäisaika ei auta."""
    hass, pt = itse.hass, _paloturva(itse.hass, monkeypatch)
    monkeypatch.setattr(J, "ODOTUS_MAX_S", 0)
    _anturi(hass, luokka)
    ok, t = await Hallinta(hass).suorita("kaynnista_uudelleen", {})
    assert not ok and t["odottaa_max_s"] is None and t["viesti"].endswith("kun se on ohi ja kuitattu.")
    await asyncio.sleep(0.05)
    assert not itse.kutsut
    _anturi(hass, luokka, "off")
    await asyncio.sleep(0.05)
    assert not itse.kutsut
    _anturi(hass, luokka)
    monkeypatch.setattr(J, "ODOTUS_MAX_S", 3600)            # vain kuittaus vapauttaa, ei yläraja
    _kuittaa(pt, luokka)
    assert hass.states.get(ANTURI).state == "on"
    await _kunnes(lambda: ("restart", None) in itse.kutsut)
    assert A.esteet(hass) == ["vuoto_tai_palo"]             # automaattinen päivitys odottaa yhä kuivaa anturia
    pt.lopeta()


def _rikki(_hass):
    raise RuntimeError("tilat puuttuvat")


@pytest.mark.parametrize("toiminto", ["kaynnista_uudelleen", "itsepaivita"])
@pytest.mark.parametrize("syy", ["ei_paloturvaa", "kesken", "pois", "ei_nahnyt", "virhe"])
async def test_epaselva_halytys_estaa_vain_ylarajaan_asti(itse, monkeypatch, toiminto, syy):
    """Paloturva ei kerro anturista, joten kuittausta ei tule: varovasti odotetaan, mutta ei loputtomiin."""
    hass, pt = itse.hass, None
    if syy == "kesken":
        hass.data["klevra_paloturva"] = N(p=None)
    elif syy in ("pois", "ei_nahnyt"):
        if syy == "ei_nahnyt":
            _anturi(hass, "moisture")                       # märkä jo ennen kuin paloturva alkoi kuunnella
            await hass.async_block_till_done()
        pt = _paloturva(hass, monkeypatch, kaytossa=syy != "pois")
    if syy == "virhe":
        monkeypatch.setattr(A, "halytykset", lambda h, vain_varmat=False: _rikki(h))
    else:
        _anturi(hass, "moisture")
    ok, t = await Hallinta(hass).suorita(toiminto, itse.pyynto if toiminto == "itsepaivita" else {})
    assert not ok and "syy" not in t and t["odottaa"] and t["odottaa_max_s"] == J.ODOTUS_MAX_S and t["viesti"].endswith("viimeistään tunnin kuluttua.")
    await asyncio.sleep(0.05)
    assert not itse.kutsut and itse.levylla() == LISAOSA_VERSIO
    monkeypatch.setattr(J, "ODOTUS_MAX_S", 0)
    await _kunnes(lambda: ("restart", None) in itse.kutsut)
    assert itse.levylla() == ("99.0.0" if toiminto == "itsepaivita" else LISAOSA_VERSIO)
    if pt:
        pt.lopeta()


async def test_halytyksen_aikana_pyydetty_odottaa_ja_kertoo_syyn(itse, monkeypatch):
    pt = _paloturva(itse.hass, monkeypatch)
    _halytys(itse.hass, "palo", True)
    h = Hallinta(itse.hass)
    for toiminto, tiedot in (("kaynnista_uudelleen", {}), ("itsepaivita", itse.pyynto)):
        ok, t = await h.suorita(toiminto, tiedot)
        assert not ok and "syy" not in t and t["odottaa"][:2] == ["palohalytys", "vuoto_tai_palo"] and t["odottaa_max_s"] is None and t["viesti"].startswith("Hälytys on käynnissä.")
    await asyncio.sleep(0.05)
    assert not itse.kutsut and itse.levylla() == LISAOSA_VERSIO
    _halytys(itse.hass, "palo", False)
    await _kunnes(lambda: itse.kutsut)
    pt.lopeta()


async def test_viritetty_halytin_ei_lykkaa_kayttajan_kaynnistysta(koti):
    koti.hass.states.async_set("alarm_control_panel.koti", "armed_away")
    assert await J.kaynnista_vuorollaan(koti.hass) is True


async def test_vaihdon_jalkeen_kaynnistetaan_heti(itse):
    """Vaihdon jälkeen alkanut asennus ei enää siirrä käynnistystä, eikä Klevra itse aloita uutta."""
    ok, t = await Hallinta(itse.hass).suorita("itsepaivita", itse.pyynto)
    assert ok and t == {"paivitetty": "99.0.0", "edellinen": LISAOSA_VERSIO, "kaynnistyy_s": 5}
    itse.tyot.append(PAIVITYSTYO)
    itse.tila(SHELLY)
    await Hallinta(itse.hass)._paivita({"entiteetti": SHELLY})
    await _kunnes(lambda: ("restart", None) in itse.kutsut)
    assert ("alku", SHELLY) not in itse.kutsut


async def test_epaonnistunut_vaihto_ei_kaynnista_eika_jata_jonoa_kiinni(itse, monkeypatch):
    def rikki(*_a):
        raise OSError("levy täynnä")
    monkeypatch.setattr(I, "vaihda", rikki)
    ok, _ = await Hallinta(itse.hass).suorita("itsepaivita", itse.pyynto)
    assert not ok and not J.kaynnistyy(itse.hass) and J.jono(itse.hass).tulokset.hae(PT.ITSE) is None and not itse.kutsut


async def test_autopaivitys_ei_jaa_jonoon_eika_merkitse_epaonnistuneeksi(itse):
    a = A.AutoPaivitys(itse.hass)
    k = {"entiteetti": A.ITSE_ENTITEETTI, "nimi": "Klevra Home", "uusi": "99.0.0", "tapa": "heti"}
    for este in ("asennus", "sauna"):
        itse.tyot[:] = [PAIVITYSTYO] if este == "asennus" else []
        if este == "sauna":
            itse.hass.states.async_set("switch.sauna", "on")
        a.tila["kesken"] = k
        await a._itsepaivita(k, itse.pyynto, 1)
        assert a.tila["kesken"] is None and a.tila["epaonnistuneet"] == {} and itse.levylla() == LISAOSA_VERSIO
    itse.hass.states.async_set("switch.sauna", "off")
    await a._itsepaivita(k, itse.pyynto, 1)
    await _kunnes(lambda: itse.kutsut)
    assert itse.levylla() == "99.0.0" and itse.kutsut == [("restart", None)]


async def test_palautus_ei_odota_asennuksia(itse):
    vanha = itse.tyo / "vanha/klevra"
    vanha.mkdir(parents=True)
    (vanha / "manifest.json").write_text(json.dumps({"domain": "klevra", "version": "1.0.0"}))
    itse.tyot.append(PAIVITYSTYO)
    itse.tila(SHELLY, kaynnissa=True)                       # vanhentunut in_progress
    _halytys(itse.hass, "halytin", True)                    # hälytyslykkäys ei koske palautuksen reittiä
    ok, t = await Hallinta(itse.hass).suorita("itsepaivita_palauta", {})
    assert ok and t == {"palautettu": "1.0.0", "kaynnistyy_s": 5} and itse.levylla() == "1.0.0"
    await _kunnes(lambda: itse.kutsut)
    assert itse.kutsut == [("restart", None)]


async def test_kaatuva_versio_palautetaan_vaikka_kaynnistys_viipyi_tunteja(itse, monkeypatch):
    """Tiedostot vaihdettiin, mutta Home Assistant käynnistyi vasta paljon myöhemmin muualta: automaattinen palautus on yhä päällä."""
    import custom_components.klevra as K

    vanha = itse.tyo / "vanha/klevra"
    vanha.mkdir(parents=True)
    (vanha / "manifest.json").write_text(json.dumps({"domain": "klevra", "version": "1.0.0"}))
    I.kirjoita_merkki(itse.tyo, LISAOSA_VERSIO, "1.0.0", 1000)

    async def kaatuu(*_a):
        raise RuntimeError("rikki")
    monkeypatch.setattr(K, "_async_setup_entry_sisus", kaatuu)
    with pytest.raises(RuntimeError):
        await K.async_setup_entry(itse.hass, N(entry_id="x"))
    await _kunnes(lambda: itse.kutsut)
    assert itse.levylla() == "1.0.0" and itse.kutsut == [("restart", None)]


async def test_verkon_odotus_aloittaa_palautuksen_ajan_vain_kerran(itse, monkeypatch):
    """«Ei vielä valmis» on ensimmäinen käynnistysyritys: tunteja myöhempi virhe ei enää palauta vanhaa versiota."""
    from homeassistant.exceptions import ConfigEntryNotReady

    import custom_components.klevra as K

    I.kirjoita_merkki(itse.tyo, LISAOSA_VERSIO, "1.0.0", 1000)

    async def ei_valmis(*_a):
        raise ConfigEntryNotReady
    monkeypatch.setattr(K, "_async_setup_entry_sisus", ei_valmis)
    with pytest.raises(ConfigEntryNotReady):
        await K.async_setup_entry(itse.hass, N(entry_id="x"))
    m = I.lue_merkki(itse.tyo)
    assert m["kaynnistyi"] is True and I.tuore_paivitys(itse.tyo, LISAOSA_VERSIO)
    I.merkitse_kaynnistys(itse.tyo, LISAOSA_VERSIO, m["aika"] + 7200)
    assert not I.tuore_paivitys(itse.tyo, LISAOSA_VERSIO, m["aika"] + 7200)


async def test_yhteysvahdin_palautus_ei_odota_asennuksia(itse):
    itse.tyot.append(PAIVITYSTYO)
    itse.tila(SHELLY, kaynnissa=True)
    assert A.palautuksen_esteet(itse.hass) == [] and "paivitys_kesken" in A.heti_esteet(itse.hass)
    a = A.AutoPaivitys(itse.hass)
    a._restart_myohemmin(A._nyt(), 5, heti=True, palautus=True)
    await _kunnes(lambda: itse.kutsut)
    itse.hass.states.async_set("switch.sauna", "on")
    assert A.palautuksen_esteet(itse.hass) == ["sauna"]     # muut esteet ennallaan


@pytest.mark.parametrize("pyytaja", ["sovellus", "etayhteys", "autopaivitys"])
async def test_merkki_pysyy_tuoreena_koko_odotuksen(itse, monkeypatch, pyytaja):
    """🔴 Automaattinen palautus ei saa kytkeytyä pois, vaikka Home Assistant käynnistyisi odotuksen aikana muualta."""
    from custom_components.klevra import etayhteys

    itse.tyot.append(PAIVITYSTYO)
    I.kirjoita_merkki(itse.tyo, "99.0.0", LISAOSA_VERSIO, 1000)
    if pyytaja == "sovellus":
        await Hallinta(itse.hass).suorita("kaynnista_uudelleen", {})
    elif pyytaja == "etayhteys":
        monkeypatch.setattr(etayhteys, "UUDELLEENKAYNNISTYS_VIIVE_S", 0)
        etayhteys.ajastaa_uudelleenkaynnistys(itse.hass)
    else:
        monkeypatch.setattr(A, "RESTART_LYKKAYS_S", 0.02)
        A.AutoPaivitys(itse.hass)._restart_myohemmin(A._nyt(), 0)
    for _ in range(2):                                      # joka kierros, ei vain ensimmäinen
        await _kunnes(lambda: I.tuore_paivitys(itse.tyo, "99.0.0"))
        await asyncio.sleep(0.03)
        I.kirjoita_merkki(itse.tyo, "99.0.0", LISAOSA_VERSIO, 1000)
    if pyytaja != "autopaivitys":
        assert await J.kaynnista_vuorollaan(itse.hass) is False      # toinen pyyntö ehti ensin
    await _kunnes(lambda: I.tuore_paivitys(itse.tyo, "99.0.0"))
    assert not itse.kutsut
    itse.tyot.clear()
    await _kunnes(lambda: ("restart", None) in itse.kutsut)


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


async def test_supervisorin_tila_ei_tiedossa_ei_ole_keskeytynyt(koti, hass_storage):
    """🔴 Supervisor ei vastaa: asennusta ei sanota keskeytyneeksi, ja seuranta jatkuu, kunnes tila selviää."""
    await _uudelleen(koti, hass_storage)
    koti.tila(KAIUTIN)
    koti.tyot = None
    await J.kaynnista(koti.hass)
    t = J.jono(koti.hass).tulokset
    await asyncio.sleep(0.3)                                        # selvästi yli PALUU_ODOTUS_S
    assert t.kaynnissa(KAIUTIN)
    koti.tila(KAIUTIN, "2", "2")
    await _kunnes(lambda: not t.kaynnissa(KAIUTIN))
    assert t.hae(KAIUTIN)["tila"] == "onnistui"


async def test_pysyvasti_tuntematon_unohtuu_ilman_vaitetta(koti, hass_storage, monkeypatch):
    monkeypatch.setattr(PT, "AIKARAJA_S", 0.1)
    await _uudelleen(koti, hass_storage)
    koti.tila(KAIUTIN)
    koti.tyot = None
    await J.kaynnista(koti.hass)
    t = J.jono(koti.hass).tulokset
    await _kunnes(lambda: t.hae(KAIUTIN) is None)
    assert "asennus" not in _rivi(await Hallinta(koti.hass)._paivitykset({}), KAIUTIN) and t.levylle() == {}


async def test_seuranta_jatkuu_niin_kauan_kuin_tyo(koti, hass_storage, monkeypatch):
    monkeypatch.setattr(PT, "AIKARAJA_S", 0.05)
    await _uudelleen(koti, hass_storage)
    koti.tila(KAIUTIN)
    koti.tyot.append(PAIVITYSTYO)
    await J.kaynnista(koti.hass)
    t = J.jono(koti.hass).tulokset
    await asyncio.sleep(0.3)
    assert t.kaynnissa(KAIUTIN)
    koti.tyot = None                                                # Supervisor käynnistyy välissä uudelleen
    await asyncio.sleep(0.02)
    koti.tyot = []
    koti.tila(KAIUTIN, "2", "2")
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
    ohitukset = async_mock_service(koti.hass, "update", "skip")
    v = PV.PaivitysVahti(koti.hass)
    assert await v.tarkista() is None                               # ei ilmoitusta
    await koti.hass.async_block_till_done()
    assert ohitukset == [] and koti.kutsut == []                    # 🔴 kodin pysyvää tilaa ei muuteta ilman lupaa


def _levylle(koti, tmp_path, monkeypatch, versio):
    monkeypatch.setattr(koti.hass.config, "config_dir", str(tmp_path))
    p = tmp_path / "custom_components/klevra/manifest.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"domain": "klevra", "version": versio}))


@pytest.mark.parametrize("hacs,levylla,saatavilla,versio", [
    ("v1.0.0", LISAOSA_VERSIO, True, "v" + LISAOSA_VERSIO),         # itsepäivitys palautettiin: HACS muistaa vielä vanhemman
    ("v99.0.0", LISAOSA_VERSIO, True, "v" + LISAOSA_VERSIO),        # HACSin lataama palautettiin: HACS luulee uusimman olevan käytössä
    ("v99.0.0", "99.0.0", False, "v99.0.0"),                        # ladattu, odottaa uudelleenkäynnistystä
    ("v99.0.0", None, False, "v99.0.0")])                           # levyn versio ei tiedossa: HACSin tieto ennallaan
async def test_palautettu_vanhempi_versio(koti, tmp_path, monkeypatch, hacs, levylla, saatavilla, versio):
    if levylla:
        _levylle(koti, tmp_path, monkeypatch, levylla)
    else:
        monkeypatch.setattr(koti.hass.config, "config_dir", str(tmp_path))
    koti.tila(OMA, hacs, "v99.0.0")
    h = Hallinta(koti.hass)
    monkeypatch.setattr(h, "_hacs_asennetut", lambda: [])
    r = _rivi(await h._paivitykset({}), OMA)
    assert (r["saatavilla"], r["versio"], r["uusin"]) == (saatavilla, versio, "v99.0.0")
    monkeypatch.setattr(h, "_hacs_asennetut", lambda: [("R7media/klevra-homeassistant", N(installed_version=hacs, last_version="v99.0.0"))])
    r = next(x for x in h._hacs_paivitysrivit([], levylla) if x["entiteetti"].startswith("hacs:"))
    assert (r["saatavilla"], r["versio"]) == (saatavilla, versio)
    # Rivin «Päivitä» toimii myös, kun HACSin oma entiteetti ei tarjoa päivitystä.
    monkeypatch.setattr(h, "_hacs_lahde", lambda: ("hacs", N()))
    monkeypatch.setattr(h, "_hacs_repo", lambda _h, _r: N(data=N(installed=True, installed_version=hacs, last_version="v99.0.0")))
    ladatut = []

    async def asenna(*a):
        ladatut.append(a[0])
    monkeypatch.setattr(h, "_asenna_hacs", asenna)
    ok, t = await h.suorita("paivita", {"entiteetti": OMA})
    await asyncio.sleep(0.01)
    assert ok is saatavilla and (bool(ladatut) is (saatavilla and hacs == "v99.0.0"))


async def test_uudempi_klevra_ja_muut_rivit_ennallaan(koti):
    koti.tila(OMA, "v1.0.0", "v99.0.0"), koti.tila(SHELLY, "1.0.0", "1.0.1")
    v = PV.PaivitysVahti(koti.hass)
    assert len((await v.tarkista())["paivitykset"]) == 2 and koti.kutsut == []
    f = PV.oma_ajan_tasalla
    assert f("hacs:R7media/klevra-homeassistant", "1.0.0", "1.2.0", "1.2.0") and f(OMA, "v1.0.0", "v1.1.0", "1.2.0")
    assert not f(OMA, "v1.0.0", "abcdef1", "1.2.0") and not f("update.klevra_kaiuttimet_update", "1.0.0", "1.1.0", "1.2.0")
    assert not f(OMA, "v1.3.0", "v1.3.0", "1.2.0")                  # ladattu, odottaa uudelleenkäynnistystä
