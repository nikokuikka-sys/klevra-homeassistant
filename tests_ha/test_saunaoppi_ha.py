"""🧖 Milloin sauna on lämmin (saunaoppi_ha.py) oikealla Home Assistantilla. Keksityt lukemat."""
import asyncio
from datetime import datetime, timezone
import types

import pytest

from homeassistant.core import Context
from homeassistant.setup import async_setup_component

from custom_components.klevra import hallinta, kaiuttimet as K, rinnakkain, saunaoppi as O, saunaoppi_ha as H

ANT = "sensor.loyly_lampo"
A = {"device_class": "temperature", "unit_of_measurement": "°C", "friendly_name": "Löylyhuoneen lämpötila"}


class Kaiutin:
    """Kaiutinlisäosan tilalla: muistaa, mitä soitettiin. Sama rajapinta kuin Kaiuttimet.ilmoita."""

    def __init__(self):
        self.puheet, self.hiljaa, self.kuulutuskieli, self.kielet = [], False, "fi", []

    async def ilmoita(self, laji, teksti, avaimet=(), tapahtuma=None, kieli="fi"):
        assert laji == "sauna" and tapahtuma is None
        if self.hiljaa:
            return False
        self.puheet.append((teksti, list(avaimet)))
        self.kielet.append(kieli)
        return True


def kerta(alku, min_=30):
    """Opittu lämmitys 20 → 80 °C tasaisesti."""
    return {"alku": int(alku), "huippu": 80.0, "kayra": [[c, int((c - 20) / 60 * min_ * 60)] for c in range(20, 81)], "ulko": None, "ehja": True}


@pytest.fixture
async def s(hass, monkeypatch, hass_storage):
    kello = [1_800_000_000.0]
    hass.states.async_set(ANT, "20", A)
    kaiutin = Kaiutin()
    hass.data[K.AVAIN] = kaiutin
    o = H.SaunaOppi(hass, kello=lambda: kello[0])
    await o.lataa()

    async def raaka(a, b):
        return [x for x in t.historia if a < x[0] <= b]

    async def vuorot(*_a):
        return []
    monkeypatch.setattr(o, "_raaka", raaka)
    monkeypatch.setattr(o, "_tuntivuorot", vuorot)
    hass.data[H.AVAIN] = o
    kutsut = []
    hass.bus.async_listen("call_service", lambda e: kutsut.append(f'{e.data["domain"]}.{e.data["service"]}'))
    o.kaynnista()

    async def odota():
        for _ in range(4):
            await asyncio.sleep(0)
            await hass.async_block_till_done(wait_background_tasks=True)

    async def lampo(c, s_=60):
        kello[0] += s_
        # HA leimaa lukeman oikealla kellolla: testin kello annetaan suoraan
        o._lukema(types.SimpleNamespace(state=str(c), attributes=A, last_updated=datetime.fromtimestamp(kello[0], timezone.utc)))
        await odota()

    async def aja(toiminto, **tiedot):
        r = await t.h.suorita(toiminto, tiedot)
        await odota()
        return r
    t = types.SimpleNamespace(o=o, k=kaiutin, kello=kello, h=hallinta.Hallinta(hass), aja=aja, lampo=lampo, odota=odota, historia=[], kutsut=kutsut)
    await odota()
    yield t
    o.lopeta()


async def paalle(s, **lisa):
    ok, r = await s.aja("sauna_aseta", paalla=True, anturi=ANT, **lisa)
    assert ok, r
    return r["sauna"]


async def nousu(s, alku=20, loppu=80, min_=30):
    for i in range(1, int((loppu - alku) / 60 * min_) + 1):
        await s.lampo(min(loppu, alku + i * 60 / min_))


async def test_oletuksena_pois_ja_asetusten_vaatimukset(hass, s):
    ok, r = await s.aja("sauna_tila")
    x = r["sauna"]
    assert ok and x["asetukset"]["paalla"] is False and x["asetukset"]["tavoite"] == 70 and x["mittarit"][0] | {"huone": None} == {
        "entiteetti": ANT, "nimi": "Löylyhuoneen lämpötila", "huone": None, "lampo": 20.0, "sopii": True}
    assert (await s.aja("sauna_aseta", paalla=True))[1]["syy"] == "sauna_anturi_puuttuu"
    assert (await s.aja("sauna_aseta", anturi="sensor.ei_ole"))[1]["syy"] == "sauna_anturi_ei_kelpaa"
    for huono in ({}, {"tavoite": 200}, {"muu": 1}, {"puhuja": "klevra"}, {"kuulutukset": {"x": True}}):
        assert (await s.aja("sauna_aseta", **huono))[1]["syy"] == "vaara_pyynto", huono
    await nousu(s)
    assert s.k.puheet == []


async def test_koko_lammitys_opitulla_ajalla(hass, s):
    await paalle(s, kuulutukset={"viisi": True, "yksi": True})
    s.o.sauna.kerrat = [kerta(s.kello[0] - i * 86400) for i in (6, 4, 2)]
    await nousu(s)
    tekstit = [t for t, _ in s.k.puheet]
    assert tekstit[0].startswith("Sauna lämpenee.") and "kahdessakymmenessäviidessä minuutissa" in tekstit[0] and tekstit[-1] == "Sauna on lämmin."
    assert len(tekstit) == len(set(tekstit)) >= 3 and s.k.puheet[-1][1] == ["sauna_lammin"]
    n = s.o.nyt()
    assert n["tila"] == "lammin" and n["opittu"] >= 3 and {x.split(":")[0] for x in n["kerrottu"]} >= {"alku", "lammin"}
    assert not any(k.startswith(("climate.", "switch.", "water_heater.", "homeassistant.", "input_boolean.")) for k in s.kutsut)


async def test_ensimmainen_kerta_ei_lupaa_aikaa(hass, s):
    await paalle(s)
    await nousu(s)
    assert [t for t, _ in s.k.puheet] == ["Sauna lämpenee.", "Sauna on lämmin."]


async def test_hiljaisena_ei_kuulu_jalkikateen(hass, s):
    await paalle(s)
    s.k.hiljaa = True
    await nousu(s, loppu=60)
    s.k.hiljaa = False
    await s.lampo(62)
    assert s.k.puheet == [] and s.o.nyt()["kerrottu"] == []            # hiljaista ei merkitä kerrotuksi
    await nousu(s, 62, 80)
    assert [t for t, _ in s.k.puheet] == ["Sauna on lämmin."]


def automaatio(teksti="Sauna on lämmin", lisa=()):
    return {"id": "a1", "alias": "Saunan ilmoitus", "triggers": [{"trigger": "event", "event_type": "sauna_testi"}],
            "actions": [{"action": "tts.speak", "data": {"message": teksti, "media_player_entity_id": "media_player.keittio"}}, *lisa]}


async def lisaa_automaatio(hass, *a, **k):
    async def tts(_k):
        pass
    hass.services.async_register("tts", "speak", tts)
    hass.services.async_register("switch", "turn_on", tts)
    assert await async_setup_component(hass, "automation", {"automation": [automaatio(*a, **k)]})
    await hass.async_block_till_done()


async def test_kodin_automaatio_kysytaan_ja_vaihdetaan(hass, s):
    await lisaa_automaatio(hass)
    eid = "automation.saunan_ilmoitus"
    ok, r = await s.aja("sauna_aseta", paalla=True, anturi=ANT)
    assert not ok and r["syy"] == "sauna_valitse_puhuja" and s.o.asetukset["paalla"] is False
    assert (await s.aja("sauna_tila"))[1]["sauna"]["automaatiot"] == [{"entiteetti": eid, "nimi": "Saunan ilmoitus", "vain_puhuu": True}]
    assert (await s.aja("sauna_puhuja", puhuja="klevra"))[1]["syy"] == "vahvista" and hass.states.get(eid).state == "on"
    ok, r = await s.aja("sauna_puhuja", puhuja="klevra", vahvistettu=True)
    assert ok and hass.states.get(eid).state == "off" and r["sauna"]["pois_kytketyt"] == [eid]
    await paalle(s)
    ok, r = await s.aja("sauna_puhuja", puhuja="koti")
    assert ok and hass.states.get(eid).state == "on" and r["sauna"]["pois_kytketyt"] == []


async def test_muutakin_tekevaa_ei_kytketa_pois(hass, s):
    await lisaa_automaatio(hass, lisa=({"action": "switch.turn_on", "target": {"entity_id": "switch.valo"}},))
    assert (await s.aja("sauna_puhuja", puhuja="klevra", vahvistettu=True))[1]["syy"] == "sauna_automaatio_tekee_muuta"
    assert hass.states.get("automation.saunan_ilmoitus").state == "on" and s.o.asetukset["puhuja"] is None


async def test_koti_puhuu_klevra_kertoo_vain_ajan(hass, s):
    await lisaa_automaatio(hass)
    assert (await s.aja("sauna_puhuja", puhuja="koti"))[0]
    await paalle(s)
    s.o.sauna.kerrat = [kerta(s.kello[0] - i * 86400) for i in (6, 4, 2)]
    await nousu(s)
    assert s.k.puheet and not any(t.startswith("Sauna lämpenee.") or "on lämmin" in t and "kuluttua" not in t for t, _ in s.k.puheet), s.k.puheet


async def test_sama_lause_ei_kuulu_kahdesti(hass, s):
    """Tuntematon automaatio: kumpi ehtii ensin, sanoo. Toinen vaikenee."""
    await paalle(s)
    assert s.o.koti_sanoo("Sauna lämpenee", Context()) is False          # koti ehti ensin (kiuas päälle)
    await nousu(s, loppu=60)
    assert s.k.puheet == []
    await nousu(s, 60, 80)
    assert [t for t, _ in s.k.puheet] == ["Sauna on lämmin."]
    s.kello[0] += 60
    assert s.o.koti_sanoo("Sauna on lämmin", Context()) is True          # Klevra ehti ensin
    assert s.o.koti_sanoo("Sauna on kohta lämmin", Context()) is False   # aika-arvio ei ole sama asia


async def test_automaatio_tunnistetaan_puheesta(hass, s):
    await paalle(s)
    c = Context()
    hass.states.async_set("automation.kylpyla", "on", {"friendly_name": "Kylpylä"}, context=c)
    s.o.koti_sanoo("Sauna on lämmin", Context(parent_id=c.id))
    assert s.o.automaatiot() == [{"entiteetti": "automation.kylpyla", "nimi": "Kylpylä", "vain_puhuu": False}] and s.o.koti_puhuu()


async def test_oma_puhe_ei_ole_kodin_automaatio(hass, s):
    """Klevran kuulutus näkyy Home Assistantissa palvelukutsuna: se ei saa hiljentää Klevraa itseään."""
    async def tts(_k):
        pass
    hass.services.async_register("tts", "speak", tts)
    s.o._oma = s.kello[0]
    await paalle(s)
    await hass.services.async_call("tts", "speak", {"message": "Sauna on lämmin"}, blocking=True)
    assert s.o.koti_sanoi == {}
    s.kello[0] += 100
    await hass.services.async_call("tts", "speak", {"message": "Sauna on lämmin"}, blocking=True)
    assert list(s.o.koti_sanoi) == ["lammin"]


async def test_kaynnistys_kesken_ei_toista_eika_huuda_vanhoja(hass, s):
    await paalle(s)
    await nousu(s, loppu=50)
    assert [t for t, _ in s.k.puheet] == ["Sauna lämpenee."]
    alku = s.o.sauna.alku
    s.o.lopeta()
    s.k.puheet.clear()
    o2 = H.SaunaOppi(hass, kello=lambda: s.kello[0])
    await o2.lataa()
    # Tavoite ylittyi 20 min ennen paluuta: siitä ei enää kuuluteta
    t0 = s.kello[0]
    s.kello[0] = t0 + 32 * 60

    async def raaka(a, _b):
        return [(t0 + i * 60, min(80, 50 + i * 2)) for i in range(1, 32) if t0 + i * 60 > a]
    o2._raaka = raaka
    await o2._jatka_keskelta()
    await s.odota()
    assert o2.sauna.alku == alku and o2.sauna.tila == "lammin" and s.k.puheet == []
    assert o2.sauna.ehja and o2.sauna.kayra[-1][0] == 80
    o2.lopeta()


async def test_historia_opettaa_kerran_ja_mittarin_vaihto_unohtaa(hass, s):
    r = []
    for p in range(4, 0, -1):
        a = s.kello[0] - p * 86400
        r += [(a - 3600 + i * 300, 20.0) for i in range(12)] + [(a + i * 60, 20 + i * 2) for i in range(31)] + [(a + 1800 + i * 600, max(20, 80 - i * 4)) for i in range(1, 20)]
    s.historia = r
    x = await paalle(s)
    x = (await s.aja("sauna_tila"))[1]["sauna"]
    assert len(x["kerrat"]) == 4 and x["nyt"]["opittu"] == 4 and s.o.haettu == ANT and s.k.puheet == []
    assert (await s.aja("sauna_unohda"))[1]["syy"] == "vahvista"
    assert (await s.aja("sauna_unohda", vahvistettu=True))[1]["sauna"]["kerrat"] == []
    await s.aja("sauna_aseta", paalla=False)
    await paalle(s)
    assert s.o.sauna.kerrat == []                           # unohdettuja ei haeta takaisin
    hass.states.async_set("sensor.toinen", "20", A)
    s.o.sauna.kerrat = [kerta(1)]
    await s.aja("sauna_aseta", anturi="sensor.toinen")
    assert not any(k["alku"] == 1 for k in s.o.sauna.kerrat)


async def test_anturi_sovellukselle(hass, s):
    from custom_components.klevra import attribuutit
    from custom_components.klevra.const import ATTR_MAARA_KATTO, ATTR_MERKKI_KATTO

    luodut = []
    H.luo_anturi(hass, types.SimpleNamespace(async_on_unload=lambda f: None), luodut.extend)
    assert luodut == []                                      # pois päältä: ei turhaa anturia
    await paalle(s)
    assert len(luodut) == 1 and luodut[0].available and luodut[0].native_value == "lepo"
    s.o.sauna.kerrat = [kerta(s.kello[0] - i * 86400) for i in (6, 4, 2)]
    await nousu(s, loppu=60)
    a = luodut[0].extra_state_attributes
    assert luodut[0].native_value == "lampenee" and a["klevra_sauna"] is True and 0 < a["jaljella_min"] <= 10 and a["yleensa_min"] == 25
    assert len(a) <= ATTR_MAARA_KATTO - 4 and 2 < len(a["kayra"]) <= 24 and len(a["aiemmat"]) <= 24
    for k, v in a.items():                                  # siirtomuoto säilyttää jokaisen arvon sellaisenaan
        u = attribuutit.arvo(v, ATTR_MERKKI_KATTO)
        assert u is not attribuutit.PUUTTUU or v == [], k
        assert u == v or v == [], k
    await s.aja("sauna_aseta", paalla=False)
    assert not luodut[0].available


async def test_kaiuttimien_toisto_estyy(hass, s, monkeypatch):
    """Lisäosan kaiuttimet eivät toista automaation lausetta, jonka Klevra jo sanoi."""
    k = K.Kaiuttimet(hass)
    await paalle(s)
    await nousu(s)
    s.kello[0] += 40
    e = lambda t: types.SimpleNamespace(data={"domain": "tts", "service": "speak", "service_data": {"message": t}}, context=Context())
    assert k._klevra_sanoi("Sauna on lämmin", e("")) is True
    toistot = []

    async def sauna(t):
        toistot.append(t)
    monkeypatch.setattr(k, "_sauna", sauna)
    monkeypatch.setattr(K.Kaiuttimet, "kaytossa", True)
    k.asetukset["hiljaiset"] = None
    k._palvelukutsu(e("Sauna on lämmin"))
    await s.odota()
    assert toistot == []
    k._palvelukutsu(e("Sauna on kohta lämmin"))              # muu lause toistetaan kuten ennen
    await s.odota()
    assert toistot == ["Sauna on kohta lämmin"]
    hass.data.pop(H.AVAIN)
    assert k._klevra_sanoi("Sauna on lämmin", e("")) is False


async def test_kokeilu_ja_kaistat(hass, s):
    assert (await s.aja("sauna_kokeile"))[1] == {"kuului": True} and s.k.puheet[0][1][0] == "sauna_lampenee"
    assert rinnakkain.Tehtavajako.kaista({"toiminto": "sauna_tila"}) == "luku"
    for t in ("sauna_aseta", "sauna_puhuja", "sauna_unohda", "sauna_kokeile"):
        assert rinnakkain.Tehtavajako.kaista({"toiminto": t}) == "kaiuttimet"
    hass.data.pop(H.AVAIN)
    assert (await s.aja("sauna_tila"))[1]["syy"] == "sauna_ei_kaynnissa"


async def test_kuulutus_kodin_kielella(s):
    """🔴 Teksti, leikkeet ja kieli kulkevat yhdessä. Tuntematon kieli → suomi."""
    for kieli, odotus in (("sv", "sv"), ("en", "en"), ("de", "fi")):
        s.k.puheet, s.k.kielet, s.k.kuulutuskieli = [], [], kieli
        assert await s.o.kokeile() == {"kuului": True}
        avaimet = ["sauna_lampenee", "sauna_arvio_30", "sauna_yleensa_30"]
        assert s.k.puheet == [(O.lauseet(avaimet, odotus), avaimet)] and s.k.kielet == [odotus]
    s.k.puheet, s.k.kielet, s.k.kuulutuskieli = [], [], "nb"
    s.o.asetukset["paalla"], s.o.asetukset["anturi"] = True, ANT
    s.o._kuuluta("viisi")
    await s.odota()
    assert s.k.puheet == [("Badstua er varm om cirka fem minutter.", ["sauna_viisi"])] and s.k.kielet == ["nb"] and s.o.viesti["teksti"].startswith("Badstua")
