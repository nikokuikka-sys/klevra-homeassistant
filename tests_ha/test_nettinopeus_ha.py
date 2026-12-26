"""🌐 Nopeusmittaus aidolla Home Assistantilla: esteet, yksi kerrallaan, asetukset ja kuittaukset palvelimelta, tulos lisäosan tiedoissa."""
import asyncio

import pytest

import custom_components.klevra as K
from custom_components.klevra import autopaivitys, hallinta, nettinopeus as N

AS = {"yo": True, "kevyt": False, "lisaajat": [{"kello": "12:00", "paivat": [1, 2, 3, 4, 5, 6, 7], "paalla": True}]}
T1, T2 = "a" * 16, "b" * 16
HYVA = {"lataus": 920.0, "lahetys": 108.0, "viive": 9.0, "tavut": 5, "syy": None}
YO = 1_798_249_320          # 26.12.2026 klo 3.42 Suomen aikaa


class Mittari:
    def __init__(self):
        self.n, self.yhta_aikaa, self.enintaan, self.kevyet, self.tulos, self.lupa = 0, 0, 0, [], HYVA, asyncio.Event()

    async def __call__(self, kevyt):
        self.n += 1
        self.yhta_aikaa += 1
        self.enintaan = max(self.enintaan, self.yhta_aikaa)
        self.kevyet.append(kevyt)
        try:
            await self.lupa.wait()
        finally:
            self.yhta_aikaa -= 1
        return self.tulos


@pytest.fixture
async def koti(hass, monkeypatch):
    await hass.config.async_set_time_zone("Europe/Helsinki")
    monkeypatch.setitem(hallinta.KESKEN, "n", 0)
    monkeypatch.setitem(hallinta.KESKEN, "valmis", 0.0)
    m, kello = Mittari(), [YO]
    n = N.Nettinopeus(hass, mittaa=m, kello=lambda: kello[0], arvo=lambda _: 42)
    await n.lataa()
    monkeypatch.setitem(hass.data, N.AVAIN, n)
    yield n, m, kello
    m.lupa.set()
    n.lopeta()


async def valmis(n):
    if n._tyo is not None:
        await n._tyo


async def test_ei_mittaa_ennen_asetuksia(koti):
    n, m, _ = koti
    await n.kierros()
    assert m.n == 0 and n.tiedot() == {"tunniste": None, "kesken": False}


async def test_yomittaus_kerran_ja_kuittaus(koti):
    n, m, kello = koti
    kello[0] -= 3600
    await n.vastaus({"nettinopeus": {"tunniste": T1, "asetukset": AS}})
    kello[0] += 3600
    await n.kierros()
    assert m.n == 1 and n.tiedot()["kesken"] is True
    m.lupa.set()
    await valmis(n)
    t = n.tiedot()
    assert t["kesken"] is False and t["tunniste"] == T1
    assert t["tulokset"] == [{"aika": YO, "laji": "yo", "kevyt": False, "lataus": 920.0, "lahetys": 108.0, "viive": 9.0, "tavut": 5}]
    await n.kierros()
    assert m.n == 1
    await n.vastaus({"nettinopeus": {"saatu": [YO - 1]}})
    assert n.jono                     # vieras kuittaus ei poista
    await n.vastaus({"nettinopeus": {"saatu": [YO]}})
    assert not n.jono and "tulokset" not in n.tiedot()


async def test_este_lykkaa_eika_peru(koti, hass):
    n, m, kello = koti
    n.asetukset, n.tunniste = N.asetukset(AS), T1
    hass.states.async_set("alarm_control_panel.koti", "armed_away")
    await n.kierros()
    assert m.n == 0 and not n.tehty
    with pytest.raises(N.NettinopeusVirhe, match="mittaus_ei_nyt"):
        await n.pyyda()
    hass.states.async_set("alarm_control_panel.koti", "disarmed")
    kello[0] += 600
    await n.kierros()
    assert m.n == 1


@pytest.mark.parametrize("eid,tila,attr", [
    ("binary_sensor.vuoto", "on", {"device_class": "moisture"}), ("switch.sauna", "on", {}), ("update.jokin", "on", {"in_progress": True}),
    ("sensor.backup_backup_manager_state", "create_backup", {})])
async def test_jokainen_este(koti, hass, eid, tila, attr):
    n, m, _ = koti
    n.asetukset = N.asetukset(AS)
    hass.states.async_set(eid, tila, attr)
    await n.kierros()
    with pytest.raises(N.NettinopeusVirhe):
        await n.pyyda()
    assert m.n == 0


async def test_jalkirauha_koskee_vain_ajastettua(koti, hass, monkeypatch):
    """Juuri annettu komento lykkää yömittausta, mutta ei estä nappia. Käynnissä oleva tehtävä estää molemmat."""
    n, m, _ = koti
    n.asetukset = N.asetukset(AS)
    monkeypatch.setattr(N, "ODOTA_TEHTAVAA_S", 1)
    hass.data["klevra_viime_komento"] = autopaivitys._nyt()
    await n.kierros()
    assert m.n == 0
    monkeypatch.setitem(hallinta.KESKEN, "n", 1)
    with pytest.raises(N.NettinopeusVirhe, match="mittaus_ei_nyt"):
        await n.pyyda()
    monkeypatch.setitem(hallinta.KESKEN, "n", 0)
    monkeypatch.setitem(hallinta.KESKEN, "valmis", autopaivitys._nyt())
    assert await n.pyyda() == {"aloitettu": True}


async def test_yksi_kerrallaan(koti, hass):
    n, m, _ = koti
    n.asetukset = N.asetukset(AS)
    h = hallinta.Hallinta(hass)
    assert await h.suorita("nettinopeus_mittaa", {}) == (True, {"aloitettu": True})
    ok, t = await h.suorita("nettinopeus_mittaa", {})
    assert ok is False and t["syy"] == "mittaus_kesken"
    await n.kierros()
    await asyncio.sleep(0)
    assert m.n == 1 and m.enintaan == 1


async def test_kaksi_pyyntoa_samassa_kierroksessa(koti):
    n, m, _ = koti
    tulokset = await asyncio.gather(n.pyyda(), n.pyyda(), return_exceptions=True)
    await asyncio.sleep(0)
    assert sum(isinstance(x, dict) for x in tulokset) == 1 and m.n == 1


async def test_epaonnistunut_on_aukko(koti):
    n, m, _ = koti
    m.tulos = {"lataus": None, "lahetys": None, "viive": None, "tavut": 0, "syy": "ei_yhteytta"}
    m.lupa.set()
    await n.pyyda()
    await valmis(n)
    assert n.jono == [] and n.tiedot() == {"tunniste": None, "kesken": False, "virhe": {"aika": YO, "syy": "ei_yhteytta"}}
    m.tulos = HYVA
    await n.pyyda()
    await valmis(n)
    assert "virhe" not in n.tiedot()


async def test_kaatunut_mittaus_vapauttaa_vuoron(koti):
    n, _, _ = koti

    async def kaatuu(_):
        raise RuntimeError("testi")

    n._mittaa = kaatuu
    await n.pyyda()
    await valmis(n)
    assert n.kesken is False and n.virhe["syy"] == "virhe" and n.jono == []


async def test_peruttu_mittaus_vapauttaa_vuoron(koti):
    n, m, _ = koti
    await n.pyyda()
    n.lopeta()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert n.kesken is False and m.yhta_aikaa == 0


async def test_vanha_tehtava_ei_vapauta_uuden_vuoroa(koti):
    n, m, _ = koti
    m.lupa.set()
    lahetys = asyncio.Event()
    n._laheta = lahetys.wait          # tulos on yhä matkalla, kun seuraava alkaa
    await n.pyyda()
    vanha = n._tyo
    await asyncio.sleep(0.05)
    m.lupa.clear()
    await n.pyyda()
    lahetys.set()
    await vanha
    await asyncio.sleep(0)
    assert n.kesken is True


async def test_asetusten_vaihto(koti):
    n, m, kello = koti
    kello[0] = YO + 8 * 3600 + 25 * 60        # klo 12.07
    await n.vastaus({"nettinopeus": {"tunniste": T1, "asetukset": AS}})
    await n.kierros()
    assert m.n == 0                           # jo mennyt aika ei käynnistä mittausta heti
    await n.vastaus({"nettinopeus": {"tunniste": T2, "asetukset": {"lisaajat": [{"kello": "99:00"}]}}})
    assert n.tunniste == T1                   # kelvoton ei korvaa
    await n.vastaus({"nettinopeus": {"tunniste": T2, "asetukset": {**AS, "kevyt": True}}})
    kello[0] += 24 * 3600
    await n.kierros()
    await asyncio.sleep(0)
    assert m.kevyet == [True]


async def test_pois_lopettaa(koti):
    n, m, _ = koti
    n.asetukset, n.tunniste, n.jono = N.asetukset(AS), T1, [{"aika": 1}]
    for ei_mitaan in ({}, {"nettinopeus": None}, {"nettinopeus": {}}, None):
        await n.vastaus(ei_mitaan)
        assert n.asetukset and n.jono
    await n.vastaus({"nettinopeus": {"pois": True}})
    await n.kierros()
    assert m.n == 0 and n.tiedot() == {"tunniste": None, "kesken": False}


async def test_sailyy_uudelleenkaynnistyksen(koti, hass):
    n, _, _ = koti
    await n.vastaus({"nettinopeus": {"tunniste": T1, "asetukset": AS}})
    n.jono = [{"aika": 7}]
    await n.tallenna()
    u = N.Nettinopeus(hass, arvo=lambda _: 1)
    await u.lataa()
    assert (u.asetukset, u.tunniste, u.yo_min, u.jono) == (n.asetukset, T1, 222, [{"aika": 7}])


async def test_lisaosan_tiedoissa(koti, hass):
    n, _, _ = koti
    assert K._lisaosa_tiedot(hass)["nettinopeus"] == n.tiedot()
    del hass.data[N.AVAIN]
    assert "nettinopeus" not in K._lisaosa_tiedot(hass)


async def test_tulos_lahtee_heti_ilman_kodin_tiloja(koti, hass, monkeypatch):
    """Tyhjä entiteettilista ei saa tarkoittaa koko kotia."""
    n, m, _ = koti
    hass.states.async_set("light.koe", "on")
    kutsut = []

    class Silta:
        def __init__(self):
            self.hass = hass

        async def laheta_heti(self, eidit):
            kutsut.append(K.Klevrasilta._kerää(self, vain=list(eidit)))

    monkeypatch.setattr("custom_components.klevra.yksimerkinta.aktiiviset_sillat", lambda _h: [Silta()])
    m.lupa.set()
    await n.pyyda()
    await valmis(n)
    assert kutsut == [[]]
