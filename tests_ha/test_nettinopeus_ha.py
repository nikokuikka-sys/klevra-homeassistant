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
    await asyncio.sleep(0.01)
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
    hass.states.async_set("alarm_control_panel.koti", "triggered")
    await n.kierros()
    assert m.n == 0 and not n.tehty
    with pytest.raises(N.NettinopeusVirhe, match="mittaus_ei_nyt"):
        await n.pyyda()
    hass.states.async_set("alarm_control_panel.koti", "disarmed")
    kello[0] += 600
    await n.kierros()
    await asyncio.sleep(0.01)
    assert m.n == 1


@pytest.mark.parametrize("eid,tila,attr,koodi", [
    ("binary_sensor.vuoto", "on", {"device_class": "moisture"}, "vuoto_tai_palo"), ("binary_sensor.savu", "on", {"device_class": "smoke"}, "vuoto_tai_palo"),
    ("update.jokin", "on", {"in_progress": True}, "paivitys_kesken"),
    ("alarm_control_panel.koti", "triggered", {}, "halytys"),
    ("alarm_control_panel.koti", "pending", {}, "halytys"), ("sensor.backup_backup_manager_state", "create_backup", {}, "varmuuskopiointi")])
async def test_jokainen_este(koti, hass, eid, tila, attr, koodi):
    n, m, _ = koti
    n.asetukset = N.asetukset(AS)
    hass.states.async_set(eid, tila, attr)
    await n.kierros()
    ok, t = await hallinta.Hallinta(hass).suorita("nettinopeus_mittaa", {})
    assert ok is False and t == {"syy": "mittaus_ei_nyt", "este": [koodi]}
    assert m.n == 0


class _Oma:
    def __init__(self, **k):
        self.__dict__.update(k)


def _klevran_halytin(tila, vaihe=None):
    return {"klevra_halytin": _Oma(h=_Oma(tila=tila, vaihe=vaihe))}


@pytest.mark.parametrize("nyt", [True, False])
@pytest.mark.parametrize("oma,paneeli", [({}, "armed_away"), ({}, "armed_home"), ({}, "armed_night"), ({}, "arming"), (_klevran_halytin("poissa"), None),
                                         (_klevran_halytin("kuorisuoja", "poistuminen"), None)])
async def test_viritetty_halytin_ei_esta_mittausta_mutta_estaa_paivityksen(koti, hass, monkeypatch, oma, paneeli, nyt):
    n, m, _ = koti
    n.asetukset = N.asetukset(AS)
    for k, x in oma.items():
        monkeypatch.setitem(hass.data, k, x)
    if paneeli:
        hass.states.async_set("alarm_control_panel.koti", paneeli)
    await (n.pyyda() if nyt else n.kierros())
    await asyncio.sleep(0.01)
    assert m.n == 1 and "halytin_viritetty" in autopaivitys.esteet(hass) and "halytin_viritetty" in autopaivitys.heti_esteet(hass)


@pytest.mark.parametrize("nyt", [True, False])
@pytest.mark.parametrize("eid,tila,koodi", [("switch.sauna_valo", "on", "sauna"), ("switch.kiuas", "on", "sauna"), ("climate.sauna_lattia", "heat", "sauna"),
                                            ("sensor.klevra_puhallin_1_tila", "sauna", "saunatila")])
async def test_sauna_ei_esta_mittausta_mutta_estaa_paivityksen(koti, hass, eid, tila, koodi, nyt):
    n, m, _ = koti
    n.asetukset = N.asetukset(AS)
    hass.states.async_set(eid, tila)
    await (n.pyyda() if nyt else n.kierros())
    await asyncio.sleep(0.01)
    assert m.n == 1 and koodi in autopaivitys.esteet(hass) and koodi in autopaivitys.heti_esteet(hass)


async def test_hallintatehtava_estaa(koti, monkeypatch):
    n, m, _ = koti
    monkeypatch.setattr(N, "ODOTA_TEHTAVAA_S", 1)
    monkeypatch.setitem(hallinta.KESKEN, "n", 1)
    with pytest.raises(N.NettinopeusVirhe) as e:
        await n.pyyda()
    assert e.value.tiedot == {"este": ["hallintatehtava"]} and m.n == 0


OMAT_HALYTYKSET = [(_klevran_halytin("poissa", "sisaantulo"), "halytys"), (_klevran_halytin("poissa", "halytys"), "halytys"),
                   ({"klevra_paloturva": _Oma(p=_Oma(aktiivinen=True, vuodot={}))}, "palohalytys"),
                   ({"klevra_paloturva": _Oma(p=_Oma(aktiivinen=False, vuodot={"binary_sensor.v": {}}))}, "vuoto_tai_palo")]


@pytest.mark.parametrize("oma,koodi", OMAT_HALYTYKSET)
async def test_klevran_oma_halytys_estaa_ja_lopettaa(koti, hass, monkeypatch, oma, koodi):
    n, m, _ = koti
    monkeypatch.setattr(N, "HALYTYS_VALI_S", 0.01)
    await n.pyyda()
    await asyncio.sleep(0.02)
    assert m.yhta_aikaa == 1
    for k, x in oma.items():
        monkeypatch.setitem(hass.data, k, x)
    await asyncio.wait_for(valmis(n), 1)                    # mittarin lupaa ei ole annettu: vain hälytys lopettaa sen
    assert m.yhta_aikaa == 0 and n.kesken is False and n.jono == [] and n.virhe["syy"] == "halytys"
    with pytest.raises(N.NettinopeusVirhe) as e:
        await n.pyyda()
    assert e.value.tiedot == {"este": [koodi]}


@pytest.mark.parametrize("eid,tila,attr", [("binary_sensor.savu", "on", {"device_class": "smoke"}), ("binary_sensor.vuoto", "on", {"device_class": "moisture"}),
                                           ("alarm_control_panel.koti", "triggered", {}), ("alarm_control_panel.koti", "pending", {})])
async def test_halytys_lopettaa_mittauksen_heti(koti, hass, monkeypatch, eid, tila, attr):
    """🔴 Hälytyksen ilmoitus kulkee samaa nettiyhteyttä: tilan muutos riittää, ajastettua tarkistusta ei odoteta."""
    n, m, _ = koti
    monkeypatch.setattr(N, "HALYTYS_VALI_S", 60)
    hass.states.async_set("alarm_control_panel.koti", "armed_away")
    await n.pyyda()
    await asyncio.sleep(0.01)
    hass.states.async_set("sensor.lampo", "21")
    hass.states.async_set("binary_sensor.ovi", "on", {"device_class": "door"})
    await asyncio.sleep(0.01)
    assert m.yhta_aikaa == 1                                # muu muutos ei lopeta
    hass.states.async_set(eid, tila, attr)
    await asyncio.wait_for(valmis(n), 0.5)
    assert m.yhta_aikaa == 0 and n.virhe["syy"] == "halytys"
    assert hass.bus.async_listeners().get("state_changed", 0) == 0


@pytest.mark.parametrize("kuitattu", [False, True])
@pytest.mark.parametrize("luokka", ["moisture", "smoke"])
async def test_paloturvan_ohittama_tai_kuittaama_anturi_ei_esta(koti, hass, monkeypatch, luokka, kuitattu):
    """🔴 Sadeanturi ei estä mittausta eikä katkaise sitä. Toinen anturi katkaisee yhä."""
    from custom_components.klevra.paloturvasaannot import Paloturva

    n, m, _ = koti
    n.asetukset, eid = N.asetukset(AS), "binary_sensor.sade"
    p = Paloturva({} if kuitattu else {"asetukset": {"ohitetut": [eid]}})
    monkeypatch.setitem(hass.data, "klevra_paloturva", _Oma(p=p))
    if kuitattu:
        p.kuitatut.add(eid) if luokka == "smoke" else p.vuoto_kuitatut.update({eid: {}})
    hass.states.async_set(eid, "on", {"device_class": luokka})
    await n.pyyda()
    await asyncio.sleep(0.01)
    hass.states.async_set(eid, "on", {"device_class": luokka, "x": 1})
    await asyncio.sleep(0.01)
    assert m.yhta_aikaa == 1
    hass.states.async_set("binary_sensor.toinen", "on", {"device_class": luokka})
    await asyncio.wait_for(valmis(n), 1)
    assert m.yhta_aikaa == 0 and n.virhe["syy"] == "halytys"


async def test_halytys_lopettaa_oikean_prosessin(koti, hass, tmp_path):
    n, _, _ = koti
    merkki = tmp_path / "pid"

    async def mittaa(kevyt):
        import sys
        return await N.aja(komento=[sys.executable, "-c", f"import os,time;open({str(merkki)!r},'w').write(str(os.getpid()));time.sleep(30)"])

    n._mittaa = mittaa
    await n.pyyda()
    for _ in range(300):
        if merkki.exists() and merkki.read_text():
            break
        await asyncio.sleep(0.01)
    hass.states.async_set("binary_sensor.savu", "on", {"device_class": "smoke"})
    await asyncio.wait_for(valmis(n), 1)
    import os
    with pytest.raises(ProcessLookupError):
        os.kill(int(merkki.read_text()), 0)


async def test_vanhentunut_in_progress_ei_esta(koti, hass, monkeypatch):
    """🔴 Niko 28.12.2026 klo 23.22: päivityksen jälkeen «Mittaa nyt» vastasi aina mittaus_ei_nyt."""
    from custom_components.klevra import paivitysjono as J

    n, m, _ = koti
    n.asetukset = N.asetukset(AS)
    tyot = [("core", None)]

    async def supervisorin_tyot(_hass):
        return list(tyot)

    monkeypatch.setattr(J, "supervisorin_tyot", supervisorin_tyot)
    hass.states.async_set("update.home_assistant_core_update", "on", {"in_progress": True})
    await n.kierros()
    with pytest.raises(N.NettinopeusVirhe) as e:
        await n.pyyda()
    assert m.n == 0 and e.value.tiedot == {"este": ["paivitys_kesken"]}
    tyot.clear()
    await n.kierros()
    await asyncio.sleep(0.01)
    assert m.n == 1
    m.lupa.set()
    await valmis(n)
    assert await n.pyyda() == {"aloitettu": True}


async def test_tarkein_este_ensin_ja_hidas_supervisor_ei_pida_vastausta(koti, hass, monkeypatch):
    n, _, _ = koti
    monkeypatch.setattr(N, "ASENNUKSET_RAJA_S", 0.02)

    async def hidas(*_):
        await asyncio.sleep(30)

    monkeypatch.setattr(autopaivitys, "esteet_ja_asennukset", hidas)
    for eid, tila, a in (("switch.sauna", "on", {}), ("update.jokin", "on", {"in_progress": True}), ("binary_sensor.savu", "on", {"device_class": "smoke"})):
        hass.states.async_set(eid, tila, a)
    with pytest.raises(N.NettinopeusVirhe) as e:
        await asyncio.wait_for(n.pyyda(), 1)
    assert e.value.tiedot == {"este": ["vuoto_tai_palo", "paivitys_kesken"]}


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
    await asyncio.sleep(0.01)
    assert m.n == 1 and m.enintaan == 1


async def test_kaksi_pyyntoa_samassa_kierroksessa(koti):
    n, m, _ = koti
    tulokset = await asyncio.gather(n.pyyda(), n.pyyda(), return_exceptions=True)
    await asyncio.sleep(0.01)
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
    await asyncio.sleep(0.01)
    await asyncio.sleep(0.01)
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
    await asyncio.sleep(0.01)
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
    await asyncio.sleep(0.01)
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
