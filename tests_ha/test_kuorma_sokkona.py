"""Kuormanhallinnan poisto ja vanheneminen oikealla HA-ytimellä (Home 8, 24.12.2026): laturin virta ei nouse ilman tuoretta mittausta.
Laturi, kytkin ja mittarit ovat tynkiä, mutta tilat, last_reported, tallennus, rekisteri ja palvelukutsut ovat HA:n omia."""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.klevra import Klevrasilta
from custom_components.klevra.kuormanhallinta_ha import KuormaHa
from custom_components.klevra.lataus_aikataulu_ha import LATAUS_AVAIN, LatausHallinta

V, S, L = "number.laturi_raja", "switch.laturi", "sensor.laturi_teho"
M = ["sensor.talo_l1", "sensor.talo_l2", "sensor.talo_l3"]


class Koti:
    def __init__(self, hass, freezer):
        self.hass, self.freezer, self.muu, self.raportoi = hass, freezer, 16.0, True
        self.palvelin = False                     # True = silta saa palvelimelta vastauksen joka kierroksella
        e = MockConfigEntry(domain="tynka")
        e.add_to_hass(hass)
        d = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("tynka", "laturi")})
        for alue, nimi in (("number", "laturi_raja"), ("switch", "laturi")):
            er.async_get(hass).async_get_or_create(alue, "tynka", nimi, suggested_object_id=nimi, device_id=d.id)

        async def aseta(k):
            self.raja(k.data["value"])

        async def kytke(k):
            hass.states.async_set(S, "on" if k.service == "turn_on" else "off")

        hass.services.async_register("number", "set_value", aseta)
        for s in ("turn_on", "turn_off"):
            hass.services.async_register("switch", s, kytke)
        self.raja(16)
        hass.states.async_set(S, "on")
        self.mittaa()

    def raja(self, a):
        self.hass.states.async_set(V, str(float(a)), {"min": 6, "max": 16, "unit_of_measurement": "A"})

    @property
    def a(self):
        return float(self.hass.states.get(V).state) if self.hass.states.get(S).state == "on" else 0.0

    def mittaa(self):
        for e in M:
            self.hass.states.async_set(e, str(self.muu + self.a), {"unit_of_measurement": "A", "device_class": "current"})
        self.hass.states.async_set(L, str(self.a * 690), {"unit_of_measurement": "W", "device_class": "power"})

    async def kulje(self, kierroksia=1, s=15):
        for _ in range(kierroksia):
            self.freezer.tick(timedelta(seconds=s))
            if self.raportoi:
                self.mittaa()                     # sama arvo uudelleen: HA päivittää vain last_reported-ajan
            if self.palvelin:
                self.k.palvelin_kuultu()
            async_fire_time_changed(self.hass, dt_util.utcnow())
            await self.hass.async_block_till_done()

    async def aseta(self, tunteja=20):
        await self.k.aseta({"virta_entity": V, "kytkin_entity": S, "kh": "home_kuorma_1", "versio": 1,
                            "voimassa_asti": (dt_util.utcnow() + timedelta(hours=tunteja)).isoformat(),
                            "asetukset": {"mittari_vaiheet": M, "laturi_teho": L, "laturin_vaiheet": [1, 2, 3], "paasulake_a": 25, "marginaali_a": 2, "min_a": 6, "max_a": 16}})
        await self.kulje(2)


@pytest.fixture
async def koti(hass, hass_storage, freezer):
    k = Koti(hass, freezer)
    hass.data[LATAUS_AVAIN] = LatausHallinta(hass)
    k.k = KuormaHa(hass)
    await k.k.lataa()
    yield k
    k.k.lopeta()


async def test_tasainen_mittari_ei_vanhene_ja_vaiennut_laskee_minimiin(koti):
    await koti.aseta()
    assert koti.a == 7
    ennen = koti.hass.states.get(M[0]).last_updated
    await koti.kulje(20)                              # 5 min samaa lukemaa
    assert koti.hass.states.get(M[0]).last_updated == ennen and koti.a == 7 and koti.k.sydan()["tilat"][0]["tila"] == "tasapaino"
    koti.raportoi = False
    await koti.kulje(5)
    assert koti.a == 6 and koti.k.sydan()["tilat"][0]["tila"] == "mittari_ei_vastaa"


@pytest.mark.parametrize("raportoi", [True, False])
async def test_poisto_ei_nosta(koti, raportoi):
    await koti.aseta()
    koti.raportoi = raportoi
    await koti.kulje(5)
    ennen = koti.a
    await koti.k.poista(V)
    await koti.hass.async_block_till_done()
    assert koti.a <= max(ennen, 7) and koti.a + 16 <= 25
    await koti.kulje(4)
    assert koti.a + 16 <= 25


async def test_poisto_palauttaa_kun_tilaa_on(koti):
    await koti.aseta()
    koti.muu = 3.0
    koti.mittaa()
    await koti.k.poista(V)
    assert koti.a == 16


async def test_vanheneminen_ei_nosta(koti):
    await koti.aseta(tunteja=1)
    koti.muu = 0.0
    koti.raportoi = False
    await koti.kulje(5)
    assert koti.a == 6
    koti.palvelin = True                              # palvelin kuuluu eikä uusi asetuksia: vanhenee kuten ennen,
    await koti.kulje(2, s=1900)                       # kun voimassaolon lopusta on kulunut paluun odotus
    assert len(koti.k.kuvaus()["hallinnat"]) == 1 and koti.a == 6
    await koti.kulje(1, s=310)
    assert koti.k.kuvaus()["hallinnat"] == [] and koti.a == 6


async def test_ilman_palvelinta_asetukset_eivat_vanhene_ja_sailyvat_uudelleenkaynnistyksen_yli(koti):
    """HALLINTA 141: palvelimesta ei kuulu 48 tuntiin, ja Home Assistant käynnistyy välillä uudelleen."""
    await koti.aseta(tunteja=1)
    await koti.kulje(2, s=1900)
    assert koti.a == 7 and koti.k.kuvaus()["hallinnat"][0]["palvelin_poissa"] is True
    await koti.k.tallenna()
    koti.k.lopeta()
    koti.k = KuormaHa(koti.hass)                      # uudelleenkäynnistys: asetukset levyltä, palvelinta ei ole
    await koti.k.lataa()
    await koti.kulje(96, s=1800)
    assert koti.k.kuvaus()["hallinnat"][0]["paasulake_a"] == 25 and koti.a == 7
    koti.muu = 3.0
    await koti.kulje(20)
    assert koti.a == 16                               # säätö toimii kumpaankin suuntaan
    koti.raportoi = False
    await koti.kulje(5)
    assert koti.a == 6                                # mittari vaikeni: pienin virta


async def test_palvelu_kuorma_pois_poistaa_asetukset_kotona(koti):
    await koti.aseta()
    assert koti.hass.services.has_service("klevra", "kuorma_pois")
    koti.muu = 12.0
    koti.mittaa()
    await koti.hass.services.async_call("klevra", "kuorma_pois", {"entity_id": V}, blocking=True)
    assert koti.k.kuvaus()["hallinnat"] == [] and koti.a == 11     # enintään mitattuun tilaan, ei alkuperäiseen 16 A:iin


async def test_sillan_hyvaksytty_vastaus_kirjataan(koti):
    from custom_components.klevra.kuormanhallinta_ha import KUORMA_AVAIN

    koti.hass.data[KUORMA_AVAIN] = koti.k
    assert koti.k.k.kuultu is None
    silta = Klevrasilta(koti.hass, "a" * 64, "https://x.invalid", [])
    await silta._kasittele({})
    assert koti.k.k.kuultu == pytest.approx(dt_util.utcnow().timestamp())


async def test_havainto_kertoo_mittarin_todellisen_ian(koti):
    ennen = koti.hass.states.get(M[0]).last_updated
    await koti.kulje(4)
    assert koti.hass.states.get(M[0]).last_updated == ennen                             # sama arvo: vain last_reported muuttui
    assert Klevrasilta._raportoitu(koti.hass.states.get(M[0])) == {"raportoitu_ika_s": 0.0}
    koti.raportoi = False
    await koti.kulje(6)
    assert Klevrasilta._raportoitu(koti.hass.states.get(M[0])) == {"raportoitu_ika_s": 90.0}
    assert Klevrasilta._raportoitu(koti.hass.states.get(V)) == {}                       # vain teho ja virta
    vanha = SimpleNamespace(attributes={"device_class": "power"}, last_updated=dt_util.utcnow() - timedelta(seconds=30))   # HA ilman last_reported-kenttää
    assert Klevrasilta._raportoitu(vanha) == {"raportoitu_ika_s": 30.0}


async def test_sillan_hylatty_tunnus_kirjataan_ja_tunnin_jalkeen_asetukset_vanhenevat(koti):
    """Paikka poistettu: palvelin vastaa 401. Se ei ole katko, joten säätö ei jatku ikuisesti."""
    from custom_components.klevra.kuormanhallinta_ha import KUORMA_AVAIN

    koti.hass.data[KUORMA_AVAIN] = koti.k
    silta = Klevrasilta(koti.hass, "a" * 64, "https://x.invalid", [])
    await koti.aseta(tunteja=1)
    await koti.kulje(2, s=1900)                       # voimassaolo ohi, palvelimesta ei kuulu: säätö jatkuu
    assert len(koti.k.kuvaus()["hallinnat"]) == 1
    for _ in range(14):                               # 70 min hylkäyksiä viiden minuutin välein
        silta._kuorma_hylatty()
        await koti.kulje(1, s=300)
    assert koti.k.kuvaus()["hallinnat"] == [] and koti.a <= 7


async def test_lisaosa_kertoo_ominaisuudet_nimilla_eika_nosta_numeroa(hass):
    """1.187.0: HALLINTA pysyy 138:ssa, koska 139:n toimintoja ei ole julkaistu. Palvelin tunnistaa uudet toiminnot nimistä."""
    from custom_components.klevra import _lisaosa_tiedot
    from custom_components.klevra.const import HALLINTA_TOIMINNOT as TOIMINNOT, HALLINTA_VERSIO, LISAOSA_VERSIO, OMINAISUUDET

    t = _lisaosa_tiedot(hass)
    assert t["hallinta"] == HALLINTA_VERSIO == 138 and t["versio"] == LISAOSA_VERSIO
    assert t["ominaisuudet"] == list(OMINAISUUDET) and {"huonelammitys", "kuorma_katko", "kuorma_kello", "vahti_viat"} <= set(OMINAISUUDET)
    assert {"huonelammitys_tila", "huonelammitys_rele", "huonelammitys_huone", "huonelammitys_palaute"} <= set(TOIMINNOT)   # nimi ei valehtele
    assert "kaynnistystila" not in TOIMINNOT and "shelly_verkkokartta" not in TOIMINNOT                                      # 139 ja 141: ei tässä julkaisussa
