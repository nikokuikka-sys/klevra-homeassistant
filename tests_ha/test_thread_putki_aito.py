"""🧵 Thread yhdellä napilla oikealla Home Assistantilla: jäljitelty SLZB vastaa valmistajan dokumentoimalla tavalla (threadputki.py).

Laite, jossa toinen radio on kodin Z-Wave tai Zigbee: siihen ei kosketa missään polussa. Osoitteet ovat keksittyjä."""
import asyncio

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import laitehaku, slzb
from custom_components.klevra import radioosoite as RO
from custom_components.klevra import thread as T
from custom_components.klevra import threadputki as P

IP, MAC, MACP = "10.0.0.6", "aabbcc000002", "aa:bb:cc:00:00:02"
ENT = "update.slzb_core"
BA = "0123456789abcdef0123456789abcdef"


class Laite:
    """SLZB-MRW10U: radio 0 = Z-Wave, radio 1 = CC2674P10. Tilan voi vaihtaa vain käyttäjä tai API v3."""

    def __init__(self, os="v3.4.8", tyyppi=2, versio="20260304", malli="SLZB-MRW10U", piiri="CC2674P10", toinen=(5, "EFR32ZG23")):
        self.os, self.tyyppi, self.versio, self.malli, self.piiri, self.toinen = os, tyyppi, versio, malli, piiri, toinen
        self.ip, self.mac, self.asiakas, self.kirjoitukset, self.v3, self.v3_vastaus = IP, MACP, None, [], [], (200, "")
        self.mittarit = True
        self.reititin, self.salasana, self.rooli, self.tunnus = True, False, "leader", BA

    async def info(self, host, aikaraja=5):
        if host != self.ip:
            raise slzb.SlzbVirhe("slzb_ei_vastaa")
        if self.salasana:
            raise slzb.SlzbVirhe("slzb_vaatii_tunnuksen")
        return {"model": self.malli, "MAC": self.mac.upper(), "sw_version": self.os, "radios": [
            {"chip_index": 0, "zb_hw": self.toinen[1], "zb_type": self.toinen[0], "zb_version": "1"},
            {"chip_index": 1, "zb_hw": self.piiri, "zb_type": self.tyyppi, "zb_version": self.versio}]}

    async def sensors(self, host, **_k):
        assert host == self.ip
        if not self.mittarit:
            return None
        return {"socket_uptime": 500, "socket2_uptime": self.asiakas}


@pytest.fixture
def laite(monkeypatch, hass):
    d = Laite()
    d.vapauta = asyncio.Event()
    monkeypatch.setattr(slzb, "lue_info", lambda *a, **k: d.info(*a, **k))
    monkeypatch.setattr(laitehaku, "slzb_ha_sensors", lambda *a, **k: d.sensors(*a, **k))

    async def ha_info(host, *_a, **_k):
        return {"mac": d.mac, "roolit": {0: d.toinen[0], 1: d.tyyppi}} if host == d.ip else None
    monkeypatch.setattr(laitehaku, "slzb_ha_info", ha_info)

    async def katalogi(_h, malli, idx):
        assert idx == 1                                           # toisen radion ohjelmistoa ei edes kysytä
        return [{"type": 2, "rev": "20260304", "baud": 460800, "prod": True, "link": "https://updates.example/th.bin"},
                {"type": 2, "rev": "20260901", "baud": 460800, "prod": False, "link": "https://updates.example/dev.bin"}]
    monkeypatch.setattr(slzb, "lue_katalogi", katalogi)

    async def kirjoita(_h, host, p):
        assert host == d.ip and p["zbChipIdx"] == 1
        d.kirjoitukset.append(p)
        d.tyyppi, d.versio = p["fwType"], p["fwVer"]
        return True
    monkeypatch.setattr(slzb, "kirjoita_firmware", kirjoita)

    async def v3(_h, host, polku, runko):
        d.v3.append((polku, runko))
        if d.v3_vastaus[0] == 200 and polku.endswith("/mode"):
            d.tyyppi = 8
        return d.v3_vastaus
    monkeypatch.setattr(P, "_v3", v3)

    async def lue(_h, url, polku):
        if d.tyyppi != 8 or not d.reititin or url != "http://%s:8080" % d.ip:
            return None
        return d.tunnus if polku.endswith("ba-id") else d.rooli
    monkeypatch.setattr(T, "_otbr_lue", lue)

    async def matter(*_a):
        return None
    monkeypatch.setattr(T, "_matter", matter)
    for m, nimi, arvo in ((P, "ODOTUS_S", 0.01), (P, "KAYTTAJA_AIKA_S", 0.3), (P, "RADIO_AIKA_S", 0.3), (P, "PAIVITYS_AIKA_S", 0.3), (P, "REITITIN_AIKA_S", 0.2),
                          (P, "ENTITEETTI_AIKA_S", 0.1), (T, "ODOTUS_S", 0.01), (T, "INTEGRAATIO_AIKA_S", 0.05)):
        monkeypatch.setattr(m, nimi, arvo)
    hass.config.components.add("hassio")
    d.sovellus = []

    async def sovellus(_h, _c, _a, host, portti, nopeus, _v):
        d.sovellus.append((host, portti, nopeus))
    monkeypatch.setattr(T, "_otbr_sovellus", sovellus)

    async def ei(*_a):
        return False
    monkeypatch.setattr(T, "_sovellus_valmis", ei)
    d.liitokset = []

    async def init(domain, *, context=None, data=None):
        d.liitokset.append((domain, data))
        return {"type": "create_entry"}
    monkeypatch.setattr(hass.config_entries.flow, "async_init", init)
    return d


def _paivitys(hass, laite, uusi="v3.4.8", toimii=True):
    from homeassistant.helpers import entity_registry

    entity_registry.async_get(hass).async_get_or_create("update", "smlight", MACP + "-core_update", suggested_object_id="slzb_core")
    hass.states.async_set(ENT, "on", {"latest_version": uusi, "installed_version": laite.os})
    kutsut = []

    async def asenna(kutsu):
        kutsut.append(kutsu.data["entity_id"])
        if toimii:
            laite.os = uusi
        if not toimii:
            await laite.vapauta.wait()                           # oikea entiteetti voi odottaa laitteen ilmoitusta loputtomiin
    hass.services.async_register("update", "install", asenna)
    return kutsut


async def _aja(hass, laite, etsi=None, varattu=None):
    p = P.Putki(hass, IP, 7638, etsi, varattu)
    await T.asenna(hass, IP, 7638, 460800, True, asiakas=object(), putki=p)
    async with asyncio.timeout(10):
        await T.tila_olio(hass)._tehtava
    return T.tila_olio(hass).asennus


def _kayttaja(monkeypatch, laite, tyyppi=8, toinen=None):
    """Käyttäjä vaihtaa tilan laitteen sivulla, kun Klevra on pyytänyt sitä."""
    pyynnot = []
    alku = P.ohje

    def ohje(*a):
        o = alku(*a)
        pyynnot.append(o)
        asyncio.get_running_loop().call_later(0.03, lambda: (setattr(laite, "tyyppi", tyyppi), toinen and setattr(laite, "toinen", toinen)))
        return o
    return pyynnot, lambda: monkeypatch.setattr(P, "ohje", ohje)


# ── Suunnitelma ─────────────────────────────────────────────────────────────
async def test_suunnitelma_koti_a_lahtotilanne(hass, laite):
    """3.2.6.dev3 ja Zigbee-ohjelmisto: kaikki vaiheet, ohje laitteen sivulle ja varoitus toisen radion Z-Wavesta."""
    laite.os, laite.tyyppi, laite.versio = "v3.2.6.dev3", 0, "20250321"
    _paivitys(hass, laite)
    s = await P.suunnitelma(hass, IP, 7638)
    assert s["tila"] == "tehtavissa" and s["laitteen_oma"] is True and s["toinen_radio"] == "zwave" and s["radio"] == 2, s
    assert [v["avain"] for v in s["vaiheet"]] == ["ohjelmisto", "radio", "tila", "liitos", "matter"]
    os_, radio, tila = s["vaiheet"][:3]
    assert os_ == {"avain": "ohjelmisto", "nyt": "v3.2.6.dev3", "uusi": "v3.4.8", "lisaa_integraatio": False}
    assert radio == {"avain": "radio", "nyt": "zigbee", "uusi": "20260304"}
    assert tila == {"avain": "tila", "tapa": "kayttaja", "sivu": "http://10.0.0.6/mode", "ohje": "mode", "radio": 2, "piiri": "CC2674P10"}
    assert MAC not in str(s).replace(":", "").lower() and laite.kirjoitukset == [] and laite.liitokset == []


@pytest.mark.parametrize("muutos, syy", [
    ({"tyyppi": 4}, "thread_slzb_zigbee_hub"), ({"toinen": (4, "EFR32MG24")}, "thread_slzb_zigbee_hub"),
    ({"toinen": (8, "EFR32MG24")}, "thread_slzb_toinen_radio_thread"), ({"tyyppi": 6}, "thread_radio_ei_sovellu"), ({"tyyppi": None}, "thread_radio_ei_sovellu"),
    ({"tyyppi": 0, "asiakas": 900}, "thread_radio_yhteydessa"), ({"asiakas": 900}, "thread_radio_yhteydessa"), ({"salasana": True}, "slzb_vaatii_tunnuksen")])
async def test_este_kerrotaan_eika_mitaan_tehda(hass, laite, muutos, syy):
    for k, v in muutos.items():
        setattr(laite, k, v)
    s = await P.suunnitelma(hass, IP, 7638)
    assert (s["tila"], s["syy"], s["vaiheet"]) == ("este", syy, [])
    a = await _aja(hass, laite)
    assert a["virhe"] == syy and laite.kirjoitukset == [] and laite.v3 == [] and laite.liitokset == [] and laite.sovellus == []


async def test_zigbeen_tai_zwaven_radio_este_myos_juuri_ennen_kirjoitusta(hass, laite):
    vastaukset = iter([False, True])                              # suunnitelma, juuri ennen kirjoitusta

    async def varattu(ip, portti):
        assert (ip, portti) == (IP, 7638)
        return next(vastaukset)
    laite.tyyppi = 0
    a = await _aja(hass, laite, varattu=varattu)
    assert a["virhe"] == "thread_portti_kaytossa" and laite.kirjoitukset == []


@pytest.mark.parametrize("vaihe", ["paivitys", "radio", "tila"])
@pytest.mark.parametrize("muutos, syy", [({"asiakas": 60}, "thread_radio_yhteydessa"), ({"toinen": (4, "EFR32MG24")}, "thread_slzb_zigbee_hub"),
                                         ({"mittarit": False}, "radio_kaytto_ei_selvilla"), ("otbr", "thread_jo_kaytossa"), ("poissa", "slzb_ei_vastaa")])
async def test_z2m_palaa_kesken_ja_kirjoitus_pysahtyy(hass, laite, monkeypatch, vaihe, muutos, syy):
    """Pääkoodarin löydös 23.12.2026: tilanne muuttuu suunnitelman jälkeen, juuri ennen kirjoitusta. Mitään ei kirjoiteta."""
    laite.os, laite.tyyppi, laite.versio = {"paivitys": ("v3.2.6", 0, "20250321"), "radio": ("v3.4.8", 0, "20250321"), "tila": ("v3.5.0", 2, "20260304")}[vaihe]
    kutsut = _paivitys(hass, laite)
    alku = P.Putki._varmista

    async def varmista(self):
        if muutos == "otbr":
            MockConfigEntry(domain="otbr", data={"url": "http://10.0.0.99:8080"}).add_to_hass(hass)
        elif muutos == "poissa":
            laite.ip = "10.0.0.200"
        else:
            for k, v in muutos.items():
                setattr(laite, k, v)
        await alku(self)
    monkeypatch.setattr(P.Putki, "_varmista", varmista)
    a = await _aja(hass, laite)
    assert a["virhe"] == syy and kutsut == [] and laite.kirjoitukset == [] and laite.v3 == [], (a, laite.v3)


async def test_poisto_kaytosta_peruu_keskeneraisen(hass, laite):
    p = P.Putki(hass, IP, 7638)
    await T.asenna(hass, IP, 7638, 460800, True, asiakas=object(), putki=p)
    ajo = T.tila_olio(hass)._tehtava
    async with asyncio.timeout(5):
        while T.tila_olio(hass).asennus["vaihe"] != "laite_tila":
            await asyncio.sleep(0.005)
    T.peru(hass)
    await asyncio.wait({ajo}, timeout=2)
    a = T.tila_olio(hass).asennus
    assert ajo.cancelled() and a["virhe"] == "thread_virhe" and "kayttaja" not in a and laite.liitokset == []
    T.peru(hass)                                                    # valmiiseen ei kosketa


async def test_kaytossa_olevaan_threadiin_ei_kosketa(hass, laite):
    MockConfigEntry(domain="otbr", data={"url": "http://10.0.0.99:8080"}).add_to_hass(hass)
    assert (await P.suunnitelma(hass, IP, 7638))["tila"] == "valmis"
    laite.tyyppi = 0
    a = await _aja(hass, laite)
    assert a["virhe"] is None and laite.kirjoitukset == [] and laite.liitokset == [] and laite.sovellus == []


# ── Koko putki ──────────────────────────────────────────────────────────────
async def test_koko_putki_vanhasta_ohjelmistosta_valmiiksi(hass, laite, monkeypatch):
    laite.os, laite.tyyppi, laite.versio = "v3.2.6.dev3", 0, "20250321"
    kutsut = _paivitys(hass, laite)
    pyynnot, kayttaja = _kayttaja(monkeypatch, laite)
    await P.suunnitelma(hass, IP, 7638)
    vaiheet = []
    alku = T._merkitse
    monkeypatch.setattr(T, "_merkitse", lambda a, v: (vaiheet.append(v), alku(a, v), kayttaja() if v == "laite_tila" else None))
    a = await _aja(hass, laite)
    assert a["virhe"] is None and a["otbr"] == "laite" and a["vaihe"] == "valmis", a
    assert vaiheet == ["matter", "otbr", "laite_ohjelmisto", "laite_radio", "laite_tila", "laite_reititin", "odotus", "valmis"]
    assert kutsut == [ENT] and [k["fwVer"] for k in laite.kirjoitukset] == ["20260304"]           # vakaa, ei kehitysversiota
    assert pyynnot[-1]["ohje"] == "mode" and "kayttaja" not in a and laite.v3 == []             # dokumentoimatonta kutsua ei ole
    assert laite.liitokset == [("otbr", {"url": "http://10.0.0.6:8080"})]


async def test_valmis_radio_vain_tila_ja_liitos_eika_laitteeseen_kirjoiteta(hass, laite, monkeypatch):
    _p, kayttaja = _kayttaja(monkeypatch, laite)
    kayttaja()
    a = await _aja(hass, laite)
    assert a["virhe"] is None and laite.kirjoitukset == [] and len(laite.liitokset) == 1, a


async def test_kayttaja_ei_ehdi_ja_uusi_painallus_jatkaa(hass, laite, monkeypatch):
    laite.tyyppi = 0
    a = await _aja(hass, laite)
    assert a["virhe"] == "thread_tila_vaihtamatta" and a["virhe_vaihe"] == "laite_tila" and "kayttaja" not in a and laite.liitokset == []
    laite.tyyppi = 8                                                # vaihtoi myöhemmin
    a = await _aja(hass, laite)
    assert a["virhe"] is None and len(laite.kirjoitukset) == 1 and len(laite.liitokset) == 1, a


async def test_vaaran_radion_tila_kerrotaan_heti(hass, laite, monkeypatch):
    _p, kayttaja = _kayttaja(monkeypatch, laite, tyyppi=2, toinen=(8, "EFR32ZG23"))
    kayttaja()
    a = await _aja(hass, laite)
    assert a["virhe"] == "thread_tila_vaaralla_radiolla" and laite.liitokset == []


# ── SLZB-OS:n päivitys ──────────────────────────────────────────────────────
async def test_beetaa_ei_asenneta(hass, laite):
    laite.os = "v3.2.6"
    kutsut = _paivitys(hass, laite, "v3.5.0.dev1")
    s = await P.suunnitelma(hass, IP, 7638)
    a = await _aja(hass, laite)
    assert s["syy"] == a["virhe"] == "thread_slzb_beetakanava" and kutsut == []


async def test_paivitys_jaa_kesken_ei_vaiteta_valmiiksi(hass, laite):
    laite.os = "v3.2.6"
    _paivitys(hass, laite, toimii=False)
    try:
        a = await _aja(hass, laite)
    finally:
        laite.vapauta.set()
    assert a["virhe"] == "thread_slzb_paivitys_ei_valmistunut" and laite.kirjoitukset == [] and laite.liitokset == []


async def test_puuttuva_integraatio_lisataan_ja_salasana_kerrotaan(hass, laite, monkeypatch):
    laite.os = "v3.2.6"
    assert (await P.suunnitelma(hass, IP, 7638))["vaiheet"][0]["lisaa_integraatio"] is True
    a = await _aja(hass, laite)
    assert a["virhe"] == "thread_slzb_paivitys_ei_tarjolla" and laite.liitokset == [("smlight", {"host": IP})]
    keskeytetyt = []

    async def init(*_a, **_k):
        return {"type": "form", "step_id": "auth", "flow_id": "f"}
    monkeypatch.setattr(hass.config_entries.flow, "async_init", init)
    monkeypatch.setattr(hass.config_entries.flow, "async_abort", keskeytetyt.append)
    a = await _aja(hass, laite)
    assert a["virhe"] == "slzb_vaatii_tunnuksen" and keskeytetyt == ["f"]


# ── SLZB-OS 3.5.0: dokumentoitu API v3 ──────────────────────────────────────
async def test_350_vakaa_vaihtaa_tilan_itse(hass, laite):
    laite.os = "v3.5.0"
    assert (await P.suunnitelma(hass, IP, 7638))["vaiheet"][0]["tapa"] == "automaattinen"
    a = await _aja(hass, laite)
    assert a["virhe"] is None and laite.v3 == [("radios/2/mode", {"mode": "thread_br"})] and laite.kirjoitukset == [], a


async def test_350_beta_ohjaa_uuden_kayttoliittyman_sivulle(hass, laite):
    laite.os = "v3.5.0.dev2"
    v = (await P.suunnitelma(hass, IP, 7638))["vaiheet"][0]
    a = await _aja(hass, laite)
    assert v["tapa"] == "kayttaja" and v["ohje"] == "radiot" and laite.v3 == [] and a["virhe"] == "thread_tila_vaihtamatta"


@pytest.mark.parametrize("vastaus, syy", [((409, "firmware_too_old"), "thread_radio_liian_vanha"), ((409, "mode_conflict"), "thread_slzb_tila_ei_vaihdu"),
                                          ((401, "auth_required"), "slzb_vaatii_tunnuksen"), ((404, "not_found"), "thread_tila_vaihtamatta")])
async def test_350_hylkays_on_oma_syy(hass, laite, vastaus, syy):
    laite.os, laite.v3_vastaus = "v3.5.0", vastaus
    a = await _aja(hass, laite)
    assert a["virhe"] == syy and laite.liitokset == []


async def test_350_radion_ohjelmisto_v3lla_ja_vanha_kutsu_varalla(hass, laite):
    f = slzb.tarjolla(await slzb.lue_katalogi(hass, "x", 1))["thread"]
    info = {"sw_version": "v3.5.0"}
    assert await slzb.kirjoita_radio(hass, IP, info, f, 1) is True and laite.kirjoitukset == []
    assert laite.v3 == [("radios/2/flash", {"url": f["_linkki"], "version": 20260304, "mode": "thread_rcp", "channel": "release", "baud": 460800, "eraseNvm": True})]
    laite.v3_vastaus = (409, "update_running")
    assert await slzb.kirjoita_radio(hass, IP, info, f, 1) is False and laite.kirjoitukset == []
    laite.v3_vastaus = (422, "invalid")
    assert await slzb.kirjoita_radio(hass, IP, info, f, 1) is True and len(laite.kirjoitukset) == 1
    laite.v3.clear()
    assert await slzb.kirjoita_radio(hass, IP, {"sw_version": "v3.4.8"}, f, 1) is True and laite.v3 == []


# ── Muut mallit, vanha ohjelmisto ja osoitteen vaihto ───────────────────────
async def test_malli_ilman_omaa_reititinta_kayttaa_sovellusta(hass, laite):
    laite.malli, laite.tyyppi, laite.os = "SLZB-MR2", 0, "v3.2.4"
    s = await P.suunnitelma(hass, IP, 7638)
    assert s["laitteen_oma"] is False and [v["avain"] for v in s["vaiheet"]] == ["radio", "sovellus", "liitos", "matter"]
    a = await _aja(hass, laite)
    assert a["virhe"] is None and laite.sovellus == [(IP, 7638, 460800)] and len(laite.kirjoitukset) == 1


async def test_ti_radion_vanha_thread_ohjelmisto_paivitetaan(hass, laite):
    laite.versio = "20250403"
    assert [v["avain"] for v in (await P.suunnitelma(hass, IP, 7638))["vaiheet"]][0] == "radio"
    laite.piiri = "EFR32MG24"                                       # raja koskee vain Texas Instrumentsia
    assert [v["avain"] for v in (await P.suunnitelma(hass, IP, 7638))["vaiheet"]][0] == "tila"


async def test_ip_vaihtuu_kesken_ja_sama_laite_loytyy_macilla(hass, laite, monkeypatch):
    laite.tyyppi = 0
    alku = slzb.kirjoita_firmware

    async def kirjoita(h, host, p):
        r = await alku(h, host, p)
        laite.ip = "10.0.0.77"                                      # reititin antoi uuden osoitteen uudelleenkäynnistyksessä
        return r
    monkeypatch.setattr(slzb, "kirjoita_firmware", kirjoita)
    _p, kayttaja = _kayttaja(monkeypatch, laite)
    kayttaja()

    async def etsi(mac):
        assert mac == MAC
        return laite.ip
    a = await _aja(hass, laite, etsi=etsi)
    assert a["virhe"] is None and a["radio"] == "10.0.0.77:7638" and laite.liitokset == [("otbr", {"url": "http://10.0.0.77:8080"})], a


async def test_toinen_laite_vanhassa_osoitteessa_ei_kelpaa(hass, laite, monkeypatch):
    laite.tyyppi = 0
    alku = slzb.kirjoita_firmware

    async def kirjoita(h, host, p):
        r = await alku(h, host, p)
        laite.mac = "aa:bb:cc:00:00:99"                              # osoitteen sai toinen SLZB, jolla on jo Thread
        return r
    monkeypatch.setattr(slzb, "kirjoita_firmware", kirjoita)
    a = await _aja(hass, laite)
    assert a["virhe"] == "slzb_rooli_ei_vahvistunut" and laite.liitokset == [], a


async def test_otbr_integraatio_seuraa_laitteen_osoitetta(hass, laite, monkeypatch):
    laite.tyyppi = 8
    e = MockConfigEntry(domain="otbr", data={"url": "http://10.0.0.6:8080"})
    e.add_to_hass(hass)
    ro = RO.RadioOsoite(hass)
    macit = {IP: MAC}

    async def _macit(o):
        return {k: v for k, v in macit.items() if k in o}
    monkeypatch.setattr(ro, "_macit", _macit)
    monkeypatch.setattr(ro, "_laitteet", lambda: [{"unique_id": MACP, "nimi": "x", "host": laite.ip, "mdns": []}])
    ladattu = []

    async def lataa(i):
        ladattu.append(i)
    monkeypatch.setattr(hass.config_entries, "async_reload", lataa)
    assert (await ro.korjaa_oma_otbr())["tila"] == "ok" and ro.oma_otbr == {"ip": IP, "mac": MAC, "tunnus": BA}
    laite.ip = "10.0.0.77"
    macit.clear()
    assert (await ro.korjaa_oma_otbr())["tila"] == "ei_loydy" and e.data["url"] == "http://10.0.0.6:8080"
    macit["10.0.0.77"] = "aabbcc000099"                               # väärä laite samassa nimessä
    assert (await ro.korjaa_oma_otbr())["tila"] == "ei_loydy" and e.data["url"] == "http://10.0.0.6:8080"
    macit["10.0.0.77"] = MAC
    laite.tunnus = "f" * 32                                           # sama laite, mutta border router on nollattu: verkko ei ole sama
    assert (await ro.korjaa_oma_otbr())["tila"] == "ei_loydy" and e.data["url"] == "http://10.0.0.6:8080"
    laite.tunnus = BA
    ro2 = RO.RadioOsoite(hass)
    await ro2.lataa()
    assert ro2.oma_otbr == ro.oma_otbr                                # muisti kestää uudelleenkäynnistyksen
    assert (await ro.korjaa_oma_otbr())["tila"] == "korjattu" and e.data["url"] == "http://10.0.0.77:8080" and ladattu == [e.entry_id]


async def test_v3_kutsun_muoto_ja_virhekoodi(hass, socket_enabled, monkeypatch):
    """Oikea HTTP: JSON-runko (muuten laite vastaa 403 cross_site) ja virheen koodi rungosta."""
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    saadut = []

    async def kasittele(r):
        saadut.append((r.path, r.content_type, await r.json()))
        return web.json_response({"error": {"code": "mode_conflict", "message": "x"}}, status=409)
    app = web.Application()
    app.router.add_post("/api/v3/radios/2/mode", kasittele)
    p = TestServer(app)
    await p.start_server()
    try:
        assert await P._v3(hass, "127.0.0.1:%d" % p.port, "radios/2/mode", {"mode": "thread_br"}) == (409, "mode_conflict")
        assert saadut == [("/api/v3/radios/2/mode", "application/json", {"mode": "thread_br"})]
    finally:
        portti = p.port
        await p.close()
    with pytest.raises(P.PutkiVirhe, match="slzb_ei_vastaa"):
        await P._v3(hass, "127.0.0.1:%d" % portti, "radios/2/mode", {})


async def test_hallinta_suunnitelma_ja_putki(hass, laite, monkeypatch):
    """Sovelluksen kutsut: thread_tila antaa suunnitelman ja thread_asenna {putki} käynnistää sen; ilman vahvistusta ei mitään."""
    from custom_components.klevra import hallinta as H

    h = H.Hallinta(hass)

    async def varattu(ip, portti):
        return False

    async def kaytossa(_h):
        return {}
    monkeypatch.setattr(h, "_radio_varattu", varattu)
    monkeypatch.setattr(T, "kaytossa", kaytossa)
    monkeypatch.setattr(T, "_ip", lambda x: str(x))
    laite.os, laite.tyyppi = "v3.5.0", 0
    perus = {"host": IP, "portti": 7638}
    ok, t = await h.suorita("thread_tila", perus)
    assert ok and t["thread"]["suunnitelma"]["tila"] == "tehtavissa" and "asennus" in t["thread"], t
    ok, t = await h.suorita("thread_tila", {})
    assert ok and "suunnitelma" not in t["thread"]
    ok, t = await h.suorita("thread_asenna", {**perus, "nopeus": 460800, "putki": True})
    assert not ok and t["syy"] == "thread_vahvistus_tarvitaan" and laite.kirjoitukset == [] and laite.v3 == []
    monkeypatch.setattr("custom_components.klevra.kauppa.asiakas", lambda _h: object())
    ok, t = await h.suorita("thread_asenna", {**perus, "nopeus": 460800, "putki": True, "vahvistettu": True})
    assert ok and t["thread"]["tila"] == "aloitettu", t
    async with asyncio.timeout(10):
        await T.tila_olio(hass)._tehtava
    a = T.tila_olio(hass).asennus
    assert [k[0] for k in laite.v3] == ["radios/2/flash"] and a["virhe"] == "slzb_rooli_ei_vahvistunut", (a, laite.v3)     # jäljitelty v3 ei vaihda ohjelmistoa
    laite.tyyppi = 4
    ok, t = await h.suorita("thread_asenna", {**perus, "nopeus": 460800, "putki": True, "vahvistettu": True})
    assert not ok and t["syy"] == "thread_slzb_zigbee_hub"
    MockConfigEntry(domain="otbr", data={"url": "http://10.0.0.99:8080"}).add_to_hass(hass)
    laite.v3.clear()
    ok, t = await h.suorita("thread_asenna", {**perus, "nopeus": 460800, "putki": True, "vahvistettu": True})
    assert ok and t["thread"] == {"tila": "valmis"} and laite.v3 == []


async def test_radion_vaihto_ja_putki_eivat_aja_yhtaaikaa(hass, laite, monkeypatch):
    from custom_components.klevra import hallinta as H

    h = H.Hallinta(hass)

    async def varattu(ip, portti):
        return False

    async def kaytossa(_h):
        return {}
    monkeypatch.setattr(h, "_radio_varattu", varattu)
    monkeypatch.setattr(T, "kaytossa", kaytossa)
    laite.tyyppi = 0
    ajo = asyncio.get_running_loop().create_future()
    slzb.tila_olio(hass)._tehtava = ajo
    ok, t = await h.suorita("thread_asenna", {"host": IP, "portti": 7638, "nopeus": 460800, "putki": True, "vahvistettu": True})
    assert not ok and t["syy"] == "thread_slzb_varattu"
    slzb.tila_olio(hass)._tehtava, T.tila_olio(hass)._tehtava = None, ajo
    ok, t = await h.suorita("slzb_rooli_vaihda", {"host": IP, "radio": 1, "rooli": "thread", "vahvistettu": True})
    assert not ok and t["syy"] == "thread_slzb_varattu" and laite.kirjoitukset == []
    ajo.cancel()
