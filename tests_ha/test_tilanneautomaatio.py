"""🎬 HALLINTA 125 oikealla HA-ytimellä ja OIKEALLA automaatiokomponentilla: automaatio kirjoitetaan, ladataan, luetaan takaisin, laukeaa ja ohjaa laitteen."""
import asyncio
from datetime import datetime, timedelta

import pytest
import yaml
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.klevra.hallinta import Hallinta, Hylatty
from custom_components.klevra.skeneajastus_ha import SKENE_AVAIN, SkeneHa

KAIKKI = [0, 1, 2, 3, 4, 5, 6]
OMA = {"id": "1700000000000", "alias": "Käyttäjän oma", "trigger": [{"platform": "state", "entity_id": "input_boolean.x"}], "condition": [], "action": []}


def k(s):
    return {"laji": "kello", "kello": s}


def t(kello="06:45", i=41, **kw):
    return {"id": i, "nimi": "Aamu kahvi", "paivat": KAIKKI, "alku": k(kello), "loppu": None, "toiminnot": [{"entity_id": "switch.keitin", "kyky": "onoff", "arvo": True}],
            "lopeta_toiminnot": [{"entity_id": "switch.keitin", "kyky": "onoff", "arvo": False}], "ohita": [], **kw}


class Koti:
    def __init__(self, hass, tmp_path):
        self.hass, self.polku, self.ajot = hass, tmp_path / "automations.yaml", []

    def tiedosto(self):
        return yaml.safe_load(self.polku.read_text()) or []

    async def ha_muokkaa(self, muutos):
        """Käyttäjä tallentaa automaation Home Assistantin editorissa."""
        rivit = self.tiedosto()
        muutos(rivit)
        self.polku.write_text(yaml.safe_dump(rivit))
        await self.hass.services.async_call("automation", "reload", blocking=True)
        await self.hass.async_block_till_done()

    async def tee(self, nimi, tiedot=None):
        r = await getattr(self.h, "_" + nimi)(tiedot or {})
        await self.hass.async_block_till_done()
        return r

    async def rivi(self, i="41"):
        return next((x for x in (await self.tee("tilanne_ajastukset"))["tilanteet"] if x["id"] == i), None)


@pytest.fixture
async def koti(hass, tmp_path, freezer):
    await hass.config.async_set_time_zone("Europe/Helsinki")
    freezer.move_to("2026-12-23T03:00:00+00:00")
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text("automation: !include automations.yaml\n")
    o = Koti(hass, tmp_path)
    o.polku.write_text(yaml.safe_dump([OMA], allow_unicode=True))
    o.freezer = freezer
    assert await async_setup_component(hass, "automation", {"automation": [OMA]})
    for p in ("turn_on", "turn_off"):
        hass.services.async_register("switch", p, lambda c, p=p: o.ajot.append((p, c.data["entity_id"])))
    o.skene = hass.data[SKENE_AVAIN] = SkeneHa(hass)
    await o.skene.lataa()
    o.h = Hallinta(hass)
    await hass.async_block_till_done()
    yield o
    o.skene.lopeta()
    await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)     # ajastimet pois
    await hass.async_block_till_done()


async def aika(koti, paiva, kello):
    d = datetime.fromisoformat(f"2026-12-{paiva}T{kello}+02:00")
    koti.freezer.move_to(d)
    async_fire_time_changed(koti.hass, d + timedelta(milliseconds=500))
    await koti.hass.async_block_till_done()
    await asyncio.sleep(0)


async def test_kirjoitus_latautuu_laukeaa_ja_ohjaa(koti):
    r = await koti.tee("tilanne_ajastus_kirjoita", t())
    x = r["tilanne"]
    assert x["entity_id"] == "automation.aamu_kahvi" and x["nimi"] == "Aamu kahvi"
    assert x["alku"] == k("06:45") and x["paalla"] is True and x["teksti"] == "klo 6.45" and x["seuraava"].startswith("2026-12-23T06:45") and x["laitteet"]
    assert koti.tiedosto()[0]["alias"] == "Käyttäjän oma" and len(koti.tiedosto()) == 2
    await aika(koti, 23, "06:45:00")
    assert koti.ajot == [("turn_on", "switch.keitin")]
    x = await koti.rivi()
    assert x["viimeksi_tulos"] == "ajettu" and x["viimeksi"].startswith("2026-12-23T06:45") and x["seuraava"].startswith("2026-12-24T06:45")


async def test_muokkaus_vaihtaa_ajan_ja_vain_uusi_ajetaan(koti):
    x = (await koti.tee("tilanne_ajastus_kirjoita", t()))["tilanne"]
    x2 = (await koti.tee("tilanne_ajastus_kirjoita", t("07:30", odotettu=x["tunniste"])))["tilanne"]
    assert x2["alku"] == k("07:30") and x2["tunniste"] != x["tunniste"] and len(koti.tiedosto()) == 2
    await aika(koti, 23, "06:45:00")
    assert koti.ajot == []
    await aika(koti, 23, "07:30:00")
    assert koti.ajot == [("turn_on", "switch.keitin")]


async def test_home_assistantissa_muutettu_aika_nakyy_ja_vanha_muokkaus_hylataan(koti):
    x = (await koti.tee("tilanne_ajastus_kirjoita", t()))["tilanne"]
    await koti.ha_muokkaa(lambda r: r[1]["trigger"][0].update(at="08:15:00"))
    y = await koti.rivi()
    assert y["alku"] == k("08:15") and not y["muokattu"] and koti.skene.automaatiot.havaintoon()["tilanteet"][0]["alku"] == k("08:15")
    with pytest.raises(Hylatty, match="muuttunut_home_assistantissa"):
        await koti.tee("tilanne_ajastus_kirjoita", t("07:30", odotettu=x["tunniste"]))
    assert (await koti.rivi())["alku"] == k("08:15")


async def test_kytkin_home_assistantissa_ja_sovelluksesta(koti):
    x = (await koti.tee("tilanne_ajastus_kirjoita", t()))["tilanne"]
    eid = next(s.entity_id for s in koti.hass.states.async_all("automation") if s.attributes["id"] == "klevra_tilanne_41")
    await koti.hass.services.async_call("automation", "turn_off", {"entity_id": eid}, blocking=True)
    await koti.hass.async_block_till_done()
    y = await koti.rivi()
    assert y["paalla"] is False and y["seuraava"] is None and y["tunniste"] != x["tunniste"]
    await aika(koti, 23, "06:45:00")
    assert koti.ajot == []
    assert (await koti.tee("tilanne_ajastus_kirjoita", t()))["tilanne"]["paalla"] is True
    assert (await koti.tee("tilanne_ajastus_kirjoita", t(paalla=False)))["tilanne"]["paalla"] is False


async def test_oma_ehto_on_muokattu_eika_sita_ylikirjoiteta(koti):
    await koti.tee("tilanne_ajastus_kirjoita", t())
    await koti.ha_muokkaa(lambda r: r[1].update(condition=[{"condition": "state", "entity_id": "person.a", "state": "home"}]))
    assert (await koti.rivi())["muokattu"] is True
    with pytest.raises(Hylatty, match="muokattu_home_assistantissa"):
        await koti.tee("tilanne_ajastus_kirjoita", t("07:30"))
    assert koti.tiedosto()[1]["condition"][0]["entity_id"] == "person.a"
    koti.hass.states.async_set("person.a", "home")
    await aika(koti, 23, "06:45:00")
    assert koti.ajot == [("turn_on", "switch.keitin")]                       # käyttäjän ehto ratkaisee, laitteet ohjataan
    assert (await koti.tee("tilanne_ajastus_kirjoita", t("07:30", korvaa_muokattu=True)))["tilanne"]["muokattu"] is False


async def test_lopetus_yon_yli(koti):
    await koti.tee("tilanne_ajastus_kirjoita", t("22:00", paivat=[3], loppu=k("06:00")))
    await aika(koti, 23, "06:00:00")
    assert koti.ajot == []                                                   # ke aamun loppu kuuluisi tiistaille
    await aika(koti, 23, "22:00:00")
    await aika(koti, 24, "06:00:00")
    assert [x[0] for x in koti.ajot] == ["turn_on", "turn_off"]


async def test_siirtyma_vanha_pois_vasta_takaisinluvun_jalkeen(koti, monkeypatch):
    await koti.skene.aseta({"versio": 1, "tilanteet": [t(), t(i=42)]})
    lataa = koti.h._lataa_automaatiot

    async def ei_lataa():
        return None

    monkeypatch.setattr("custom_components.klevra.tilanneautomaatio_ha.LATAUS_ODOTUS_S", 0)
    monkeypatch.setattr(koti.h, "_lataa_automaatiot", ei_lataa)
    with pytest.raises(Hylatty, match="automaatio_ei_latautunut"):
        await koti.tee("tilanne_ajastus_kirjoita", t())
    assert [x["id"] for x in koti.skene.a.tilanteet] == [41, 42] and len(koti.tiedosto()) == 1 and "41" not in koti.skene.a.sisallot
    monkeypatch.setattr(koti.h, "_lataa_automaatiot", lataa)
    monkeypatch.setattr("custom_components.klevra.tilanneautomaatio_ha.LATAUS_ODOTUS_S", 10)
    assert (await koti.tee("tilanne_ajastus_kirjoita", t()))["siirretty"] is True
    assert [x["id"] for x in koti.skene.a.tilanteet] == [42]
    await koti.skene.aseta({"versio": 2, "tilanteet": [t(), t(i=42)]})      # vanha palvelin lähettää yhä koko joukon
    assert [x["id"] for x in koti.skene.a.tilanteet] == [42]
    await aika(koti, 23, "06:45:00")
    assert koti.ajot.count(("turn_on", "switch.keitin")) == 2                # 41 automaatiosta ja 42 omasta ajastimesta, kumpikin kerran


@pytest.mark.parametrize("loppu", [False, True])
async def test_siirto_ajohetken_yli_ei_jata_ajoa_valiin(koti, monkeypatch, loppu):
    """Automaatio latautuu vasta ajohetken jälkeen: vanha ajastin ajaa hetken ennen kuin siitä luovutaan (simulaatio 23.12.2026, lisäosan vaihto 30 s ennen ajoa)."""
    x = t(kello="05:30", loppu=k("06:45")) if loppu else t()
    await koti.tee("skene_ajastus_aseta", {"versio": 5, "tilanteet": [x]})
    await koti.skene._aja()
    koti.freezer.move_to(datetime.fromisoformat("2026-12-23T06:44:55+02:00"))
    await koti.skene._aja()
    koti.ajot.clear()
    lataa = koti.h._lataa_automaatiot

    async def hidas():
        koti.freezer.move_to(datetime.fromisoformat("2026-12-23T06:45:08+02:00"))      # hetki menee latauksen aikana
        await lataa()

    monkeypatch.setattr(koti.h, "_lataa_automaatiot", hidas)
    vastaus = await koti.tee("tilanne_ajastus_kirjoita", x)
    assert vastaus["tilanne"]["ajot"]["loppu" if loppu else "alku"]       # palvelin näkee heti, että koti hoitaa hetken
    await koti.hass.async_block_till_done()
    odotettu = [("turn_off" if loppu else "turn_on", "switch.keitin")]
    assert koti.ajot == odotettu
    await koti.skene._aja()
    assert koti.ajot == odotettu and koti.skene.a.tilanteet == []
    r = await koti.rivi()
    assert r["ajot"]["loppu" if loppu else "alku"]["tulos"] in ("ajettu", "myohassa")


async def test_siirto_ei_aja_jo_ajettua_hetkea(koti):
    """Oma ajastin ehti ajaa hetken ennen siirtoa: siirto ei aja sitä toiseen kertaan."""
    await koti.tee("skene_ajastus_aseta", {"versio": 5, "tilanteet": [t()]})
    koti.freezer.move_to(datetime.fromisoformat("2026-12-23T06:45:05+02:00"))
    await koti.skene._aja()
    assert len(koti.ajot) == 1
    koti.freezer.move_to(datetime.fromisoformat("2026-12-23T06:45:15+02:00"))
    await koti.tee("tilanne_ajastus_kirjoita", t())
    await koti.hass.async_block_till_done()
    assert len(koti.ajot) == 1


async def test_epaonnistunut_muokkaus_jattaa_vanhan_ajan(koti, monkeypatch):
    await koti.tee("tilanne_ajastus_kirjoita", t())

    def vika(_rivit):
        raise OSError("levy täynnä")

    alkup = koti.h._kirjoita_automaatiot
    kerta = []
    monkeypatch.setattr(koti.h, "_kirjoita_automaatiot", lambda r: vika(r) if not kerta and not kerta.append(1) else alkup(r))
    with pytest.raises(Hylatty, match="automaation_kirjoitus_epaonnistui"):
        await koti.tee("tilanne_ajastus_kirjoita", t("07:30"))
    assert (await koti.rivi())["alku"] == k("06:45")
    await aika(koti, 23, "06:45:00")
    assert len(koti.ajot) == 1


async def test_poisto_ei_koske_kayttajan_omaan(koti):
    await koti.tee("tilanne_ajastus_kirjoita", t(loppu=k("08:00")))
    assert len(koti.tiedosto()) == 3
    assert (await koti.tee("tilanne_ajastus_poista", {"id": 41}))["poistettu"] is True
    assert [r["alias"] for r in koti.tiedosto()] == ["Käyttäjän oma"] and await koti.rivi() is None
    assert [s.attributes.get("id") for s in koti.hass.states.async_all("automation")] == [OMA["id"]]
    assert (await koti.tee("tilanne_ajastus_poista", {"id": 41}))["poistettu"] is True      # toisto kelpaa
    await aika(koti, 23, "06:45:00")
    assert koti.ajot == []


async def test_home_assistantissa_poistettu_katoaa_listalta(koti):
    await koti.tee("tilanne_ajastus_kirjoita", t())
    await koti.ha_muokkaa(lambda r: r.pop(1))
    assert koti.skene.automaatiot.havaintoon()["tilanteet"] == []


async def test_laitteet_ja_ohita_paivittyvat_ilman_aikaa(koti):
    x = (await koti.tee("tilanne_ajastus_kirjoita", t()))["tilanne"]
    r = await koti.tee("tilanne_ajastus_sisalto", {"tilanteet": [{**t(), "ohita": ["switch.keitin"]}, t(i=99)]})
    assert r == {"paivitetty": [41], "tuntemattomat": [99]} and (await koti.rivi())["tunniste"] == x["tunniste"]
    await aika(koti, 23, "06:45:00")
    assert koti.ajot == [] and (await koti.rivi())["viimeksi_tulos"] == "ohitettu"


async def test_rinnakkaiset_kirjoitukset_eivat_havita_toisiaan(koti):
    await asyncio.gather(*(koti.h._tilanne_ajastus_kirjoita(t(i=i)) for i in range(1, 7)))
    assert len(koti.tiedosto()) == 7


async def test_katkon_aikana_ohi_mennyt_ajetaan_kerran(koti, monkeypatch):
    from custom_components.klevra.tilanneautomaatio_ha import TilanneAutomaatiot

    async def ei_lauennut(*_a):
        return None

    monkeypatch.setattr(TilanneAutomaatiot, "aja", ei_lauennut)               # HA oli pois: automaatio ei laukea jälkikäteen
    await koti.tee("tilanne_ajastus_kirjoita", t())
    await aika(koti, 23, "06:44:40")
    koti.skene.lopeta()                                                      # Home Assistant käynnistyy uudelleen klo 6.44–6.48
    koti.freezer.move_to(datetime.fromisoformat("2026-12-23T06:48:00+02:00"))
    uusi = koti.hass.data[SKENE_AVAIN] = SkeneHa(koti.hass)
    await uusi.lataa()
    await koti.hass.async_block_till_done()
    koti.skene = uusi
    assert koti.ajot == [("turn_on", "switch.keitin")]


@pytest.mark.parametrize("oma", [False, True])
async def test_hidas_laitekasky_alku_kerrotaan_ennen_kaskyja(koti, oma):
    """Palvelin ajaa epävarman hetken itse, jos koti ei ole aloittanut sitä: siksi alku näkyy heti eikä vasta käskyjen jälkeen."""
    from custom_components.klevra.skeneajastus import SkeneAjastus

    portti = asyncio.Event()

    async def hidas(c):
        koti.ajot.append(("turn_on", c.data["entity_id"]))
        await portti.wait()

    koti.hass.services.async_register("switch", "turn_on", hidas)
    if oma:                                                                  # vanha tapa: kaksi samalla kierroksella, jälkimmäinen vielä jonossa
        x = {**t(), "alku": k("06:45")}
        await koti.tee("skene_ajastus_aseta", {"versio": 5, "tilanteet": [x, {**x, "id": 42}]})
    else:
        await koti.tee("tilanne_ajastus_kirjoita", t())
    ajo = None
    try:
        d = datetime.fromisoformat("2026-12-23T06:45:00+02:00")
        koti.freezer.move_to(d)
        if oma:
            ajo = koti.hass.async_create_task(koti.skene._aja())
        else:
            async_fire_time_changed(koti.hass, d + timedelta(milliseconds=500))
        for _ in range(200):
            await asyncio.sleep(0)
            if koti.ajot:
                break
        assert len(koti.ajot) == 1
        kesken = [(str(x["id"]), x["hetki"], x["paiva"], x["tulos"]) for x in koti.skene.a.kuittaukset]
        assert kesken == [(i, "alku", "2026-12-23", "alkoi") for i in (["41", "42"] if oma else ["41"])]
        if not oma:
            r = next(x for x in (await koti.h._tilanne_ajastukset({}))["tilanteet"] if x["id"] == "41")
            assert r["viimeksi_tulos"] == "alkoi" and r["viimeksi"].startswith("2026-12-23T06:45")
            assert r["ajot"]["alku"]["tulos"] == "alkoi" and set(r["ajot"]) == {"alku"}
        assert koti.skene.a.viimeisin("41") is None                              # näyttö kertoo vasta tuloksen
        assert SkeneAjastus(koti.skene.a.talteen()).kuittaukset == []             # sammuminen kesken ajon ei jätä «alkoi»-merkintää
    finally:
        portti.set()
    if ajo:
        await ajo
    await koti.hass.async_block_till_done()
    assert [x["tulos"] for x in koti.skene.a.kuittaukset] == ["ajettu"] * (2 if oma else 1) and len(koti.ajot) == (2 if oma else 1)


async def test_lyhyen_ajastuksen_molemmat_ajot_ja_kodin_kello(koti):
    """Loppu ei peitä alun ajoa, ja lista kertoo kodin oman kellon."""
    await koti.tee("tilanne_ajastus_kirjoita", t(loppu=k("06:50")))
    await aika(koti, 23, "06:45:00")
    await aika(koti, 23, "06:50:00")
    l = await koti.tee("tilanne_ajastukset")
    r = l["tilanteet"][0]
    assert r["viimeksi_hetki"] == "loppu"
    assert r["ajot"]["alku"]["aika"].startswith("2026-12-23T06:45") and r["ajot"]["loppu"]["aika"].startswith("2026-12-23T06:50")
    assert l["kello"] == int(datetime.fromisoformat("2026-12-23T06:50:00+02:00").timestamp())


async def test_suorita_painike_ajaa_heti(koti):
    await koti.tee("tilanne_ajastus_kirjoita", t())
    eid = next(s.entity_id for s in koti.hass.states.async_all("automation") if s.attributes["id"] == "klevra_tilanne_41")
    await aika(koti, 23, "06:43:00")
    await koti.hass.services.async_call("automation", "trigger", {"entity_id": eid}, blocking=True)
    await koti.hass.async_block_till_done()
    assert len(koti.ajot) == 1
    await aika(koti, 23, "06:45:00")                                        # käsin ajo ei syö ajastettua ajoa
    assert len(koti.ajot) == 2


async def test_ei_nay_toiseen_kertaan_automaatiolistalla(koti):
    await koti.tee("tilanne_ajastus_kirjoita", t())
    r = await koti.tee("automaatiot")
    assert r["klevran"] == [] and dt_util.now()


@pytest.mark.parametrize("alku", [{"laji": "aurinko", "aurinko": "lasku", "siirto_min": -30}, {"laji": "aurinko", "aurinko": "nousu", "siirto_min": 45}])
async def test_aurinko_ha_laukeaa_samalla_hetkella_jonka_anturi_lupaa(koti, alku):
    koti.hass.config.latitude, koti.hass.config.longitude = 60.17, 24.94
    x = (await koti.tee("tilanne_ajastus_kirjoita", t(alku=alku)))["tilanne"]
    assert x["alku"] == alku and x["teksti"] in ("auringonlasku −30 min", "auringonnousu +45 min")
    hetki = datetime.fromisoformat(x["seuraava"])
    for ennen, montako in ((60, 0), (-60, 1)):
        d = hetki - timedelta(seconds=ennen)
        koti.freezer.move_to(d)
        async_fire_time_changed(koti.hass, d)
        await koti.hass.async_block_till_done()
        assert len(koti.ajot) == montako


# ── Ajon tulos tarkistetaan laitteesta (Niko 30.12.2026: «makuuhuoneen valot eivät ole menneet tilanteen takia päälle») ──

VALO, TOINEN = "light.makuu", "light.olo"


@pytest.fixture
async def valot(koti, monkeypatch):
    """Kaksi valoa, jotka kertovat tilansa. `koti.kuuro` = valot, jotka kuittaavat käskyn tekemättä mitään; `koti.jalkeen` = mitä valolle tapahtuu heti syttymisen jälkeen."""
    from custom_components.klevra import skeneajastus_ha as SH

    async def nuku(s):                                  # kello on pysäytetty: uni siirtää sitä itse
        if s >= 1:
            koti.odottaa += 1
            await koti.lupa.acquire()                   # palaavan laitteen odotus etenee vain testin luvalla
        koti.freezer.tick(s)
        koti.unia += 1
        for _ in range(3):
            await asyncio.sleep(0)

    koti.unia, koti.odottaa, koti.lupa = 0, 0, asyncio.Semaphore(0)
    monkeypatch.setattr(SH, "VASTAUS_S", 0.3)
    monkeypatch.setattr(SH, "POISSA_S", 20.0)
    monkeypatch.setattr(SH, "_nuku", nuku)
    koti.kuuro, koti.jalkeen, koti.kaskyt = set(), {}, []

    def kasky(c, tila):
        idt = c.data["entity_id"]
        for e in [idt] if isinstance(idt, str) else idt:
            koti.kaskyt.append((e, tila))
            if e in koti.kuuro or koti.hass.states.get(e).state == "unavailable":
                continue
            koti.hass.states.async_set(e, tila, context=c.context)
            if e in koti.jalkeen:
                koti.hass.states.async_set(e, koti.jalkeen[e])

    koti.hass.services.async_register("light", "turn_on", lambda c: kasky(c, "on"))
    koti.hass.services.async_register("light", "turn_off", lambda c: kasky(c, "off"))
    for e in (VALO, TOINEN):
        koti.hass.states.async_set(e, "off")
    await koti.tee("tilanne_ajastus_kirjoita", t(toiminnot=[{"entity_id": e, "kyky": "onoff", "arvo": True} for e in (VALO, TOINEN)], lopeta_toiminnot=[]))
    koti.tila = lambda e: koti.hass.states.get(e).state
    return koti


async def kierrokset(koti, n=3):
    """Palaavan laitteen odotus saa edetä n kierrosta."""
    for _ in range(n):
        ennen = koti.odottaa
        koti.lupa.release()
        for _ in range(2000):                           # kierros on valmis, kun odotus on palannut unelle tai päättynyt
            await asyncio.sleep(0)
            if koti.odottaa > ennen or not koti.skene._taustat:
                break


async def test_vaiti_jaanyt_valo_saa_kaskyn_uudelleen(valot):
    k_ = valot
    k_.kuuro.add(VALO)
    ajo = k_.hass.async_create_task(aika(k_, 23, "06:45:00"))
    for _ in range(2000):
        await asyncio.sleep(0)
        if k_.unia:
            break
    k_.kuuro.clear()                                   # ensimmäinen käsky hukkui, toinen menee perille
    await ajo
    x = await k_.rivi()
    assert k_.kaskyt.count((VALO, "on")) == 2 and k_.kaskyt.count((TOINEN, "on")) == 1 and k_.tila(VALO) == "on"
    assert x["viimeksi_tulos"] == "ajettu" and x["viimeksi_syy"] is None


async def test_valo_joka_ei_vastaa_kerrotaan(valot):
    k_ = valot
    k_.kuuro.add(VALO)
    await aika(k_, 23, "06:45:00")
    x = await k_.rivi()
    assert k_.kaskyt.count((VALO, "on")) == 2, "yksi uusi yritys, ei enempää"
    assert x["viimeksi_tulos"] == "ajettu" and x["viimeksi_syy"] == "laite_ei_vastaa" and k_.tila(TOINEN) == "on"
    k_.kuuro.add(TOINEN)
    k_.hass.states.async_set(TOINEN, "off")
    await aika(k_, 24, "06:45:00")
    x = await k_.rivi()
    assert x["viimeksi_tulos"] == "ohitettu" and x["viimeksi_syy"] == "laite_ei_vastaa", "mikään ei syttynyt: ajoa ei kerrota onnistuneeksi"


async def test_ajon_jalkeen_sammutettua_valoa_ei_sytyteta_uudelleen(valot):
    """🔴 Valo syttyi, ja asukas tai liikeohjaus sammutti sen heti: se on vastannut, eikä sitä sytytetä toista kertaa."""
    k_ = valot
    k_.jalkeen[VALO] = "off"
    await aika(k_, 23, "06:45:00")
    x = await k_.rivi()
    assert k_.kaskyt.count((VALO, "on")) == 1 and k_.tila(VALO) == "off"
    assert x["viimeksi_tulos"] == "ajettu" and x["viimeksi_syy"] is None


async def test_poissa_ollut_valo_syttyy_kun_se_palaa(valot):
    """Home Assistant käynnistyi juuri tai valo oli hetken poissa: käsky ei tee mitään, joten se annetaan, kun valo palaa."""
    k_ = valot
    k_.hass.states.async_set(VALO, "unavailable")
    await aika(k_, 23, "06:45:00")
    x = await k_.rivi()
    assert x["viimeksi_syy"] == "laite_ei_vastaa" and k_.kaskyt.count((VALO, "on")) == 1, "poissa olevalle ei turhaa toista käskyä"
    k_.hass.states.async_set(VALO, "off")              # valo palasi
    await kierrokset(k_)
    assert k_.tila(VALO) == "on" and k_.kaskyt.count((VALO, "on")) == 2
    await kierrokset(k_)
    assert k_.kaskyt.count((VALO, "on")) == 2 and not k_.skene._taustat


async def test_poissa_ollut_valo_ei_syty_uuden_ajon_jalkeen(valot):
    """🔴 Tilanne ehti loppua ennen kuin valo palasi: vanha sytytys ei saa tulla lopetuksen jälkeen."""
    k_ = valot
    k_.hass.states.async_set(VALO, "unavailable")
    await aika(k_, 23, "06:45:00")
    await k_.hass.services.async_call("klevra", "aja_tilanne", {"tilanne": "41", "hetki": "alku", "laukaisin": "kasin"}, blocking=True)       # uusi ajo samalle tilanteelle
    n = k_.kaskyt.count((VALO, "on"))
    k_.skene._vuoro["41"] = object()                   # kuten lopetus: uusi ajo, jolla ei ole tätä valoa odottamassa
    k_.hass.states.async_set(VALO, "off")
    await kierrokset(k_)
    assert k_.tila(VALO) == "off" and k_.kaskyt.count((VALO, "on")) == n


async def test_lopeta_peruu_odottavan_kaskyn(valot):
    k_ = valot
    k_.hass.states.async_set(VALO, "unavailable")
    await aika(k_, 23, "06:45:00")
    assert k_.skene._taustat
    odottava, n = next(iter(k_.skene._taustat)), len(k_.kaskyt)
    k_.skene.lopeta()
    k_.hass.states.async_set(VALO, "off")
    for _ in range(3):                                  # vaikka odotus pääsisi jatkamaan, käskyä ei tule
        k_.lupa.release()
        for _ in range(200):
            await asyncio.sleep(0)
    assert odottava.cancelled() and k_.tila(VALO) == "off" and len(k_.kaskyt) == n and not k_.skene._taustat


# ── Mikä sammutti voimassa olevan tilanteen valon (Niko 30.12.2026: «valot sammui vaikka en painanut mitään») ──

LIIKE = "binary_sensor.makuu_liike"
SAMMUTUS = {"id": "klevra_pliikevalo1_pois", "alias": "Makuuhuone (sammutus)", "trigger": [{"platform": "state", "entity_id": LIIKE, "to": "off"}], "condition": [], "action": [{"service": "light.turn_off", "target": {"entity_id": VALO}}]}
MUU = {"id": "oma_yo", "alias": "Yövalot pois", "trigger": [{"platform": "state", "entity_id": "input_boolean.yo", "to": "on"}], "condition": [], "action": [{"service": "light.turn_off", "target": {"entity_id": TOINEN}}]}


@pytest.fixture
async def ilta(valot):
    """Tilanne on ajettu ja voimassa, ja kodissa on liikevalon sammutusautomaatio."""
    k_ = valot
    k_.hass.states.async_set(LIIKE, "on", {"device_class": "occupancy"})
    k_.hass.states.async_set("input_boolean.yo", "off")
    await k_.ha_muokkaa(lambda rivit: rivit.extend([SAMMUTUS, MUU]))
    await aika(k_, 23, "06:45:00")
    assert k_.tila(VALO) == "on" and (await k_.rivi())["poikkeamat"] == []
    return k_


async def test_liiketunnistimen_sammuttama_valo_kerrotaan_syineen(ilta):
    k_ = ilta
    k_.hass.states.async_set(LIIKE, "off", {"device_class": "occupancy"})        # huone tyhjeni: liikevalon sammutus laukeaa
    await k_.hass.async_block_till_done()
    p = (await k_.rivi())["poikkeamat"]
    assert k_.tila(VALO) == "off" and len(p) == 1
    assert p[0]["entity_id"] == VALO and p[0]["tila"] == "off" and p[0]["syy"] == "liike" and p[0]["automaatio"] == "Makuuhuone (sammutus)" and p[0]["aika"].startswith("2026-12-23T06:45")
    k_.hass.states.async_set(LIIKE, "on", {"device_class": "occupancy"})
    k_.hass.states.async_set(LIIKE, "off", {"device_class": "occupancy"})        # automaatio laukeaa uudelleen: syy säilyy
    await k_.hass.async_block_till_done()
    assert (await k_.rivi())["poikkeamat"][0]["syy"] == "liike"
    k_.hass.states.async_set(VALO, "on")
    await k_.hass.async_block_till_done()
    assert (await k_.rivi())["poikkeamat"] == [], "valo on taas tilanteen tilassa"


async def test_muu_automaatio_kayttaja_ja_tuntematon_eivat_ole_liiketta(ilta):
    """🔴 Ei arvata: vain liiketunnistimeen viittaava automaatio on «liike»."""
    from homeassistant.core import Context

    k_ = ilta
    k_.hass.states.async_set("input_boolean.yo", "on")
    await k_.hass.async_block_till_done()
    k_.hass.states.async_set(VALO, "off", context=Context(user_id="abc"))
    await k_.hass.async_block_till_done()
    p = {x["entity_id"]: x for x in (await k_.rivi())["poikkeamat"]}
    assert p[TOINEN]["syy"] == "automaatio" and p[TOINEN]["automaatio"] == "Yövalot pois" and p[VALO]["syy"] == "kayttaja" and p[VALO]["automaatio"] is None
    k_.hass.states.async_set(VALO, "on"), k_.hass.states.async_set(VALO, "off")   # seinäkytkin: ei käyttäjää eikä automaatiota
    await k_.hass.async_block_till_done()
    p = {x["entity_id"]: x for x in (await k_.rivi())["poikkeamat"]}
    assert p[VALO]["syy"] is None and p[VALO]["aika"]


async def test_poikkeamia_vain_voimassa_olevalle_tilanteelle(ilta):
    k_ = ilta
    k_.hass.states.async_set(VALO, "unavailable")
    await k_.hass.async_block_till_done()
    assert (await k_.rivi())["poikkeamat"] == [], "poissa oleva valo ei ole poikkeama"
    k_.hass.states.async_set(VALO, "off")
    await k_.hass.async_block_till_done()
    assert len((await k_.rivi())["poikkeamat"]) == 1
    await k_.hass.services.async_call("klevra", "aja_tilanne", {"tilanne": "41", "hetki": "loppu", "laukaisin": "kasin"}, blocking=True)      # tilanne päättyi
    await k_.hass.async_block_till_done()
    assert (await k_.rivi())["poikkeamat"] == [] and not k_.skene._seuratut and not k_.skene._syyt
    k_.hass.states.async_set(LIIKE, "off", {"device_class": "occupancy"})
    await k_.hass.async_block_till_done()
    assert not k_.skene._syyt


async def test_uudelleenkaynnistyksen_jalkeen_poikkeama_nakyy_ilman_syyta(ilta):
    k_ = ilta
    k_.hass.states.async_set(LIIKE, "off", {"device_class": "occupancy"})
    await k_.hass.async_block_till_done()
    k_.skene.lopeta()
    uusi = k_.hass.data[SKENE_AVAIN] = SkeneHa(k_.hass)
    await uusi.lataa()
    await k_.hass.async_block_till_done()
    k_.skene = uusi
    p = (await k_.rivi())["poikkeamat"]
    assert len(p) == 1 and p[0]["entity_id"] == VALO and p[0]["syy"] is None and VALO in uusi._seuratut
