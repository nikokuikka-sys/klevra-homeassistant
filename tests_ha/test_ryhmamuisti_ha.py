"""🔗 Kaiutinryhmä kootaan uudelleen katkon jälkeen (lisäosa 1.181.0). Tilojen järjestys on oikean Music Assistant 2.11.2:n kokeesta. Keksityt kaiuttimet."""
import types

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import ryhmamuisti as M

A, B, C, TV = "media_player.a", "media_player.b", "media_player.c", "media_player.tv"
YKSIN = "media_player.erillinen"


@pytest.fixture
async def koti(hass, monkeypatch):
    monkeypatch.setattr(M, "ASETTUU_S", 0)
    monkeypatch.setattr(M, "ESTE_S", 0.05)
    monkeypatch.setattr(M, "YRITYKSET_S", (0.02, 0.02, 0.02))
    ma = MockConfigEntry(domain="music_assistant")
    ma.add_to_hass(hass)
    k = types.SimpleNamespace(hass=hass, liitokset=[], ma=True, hylkaa=0, aika=1e9, haussa=None)

    async def send_command(komento, **t):
        if not k.ma:
            raise ConnectionError
        assert komento == "players/all", komento
        if k.haussa:
            await k.haussa()
        return [{"player_id": e, "type": "player", "output_protocols": [{"output_protocol_id": e + "x", "protocol_domain": "chromecast" if e == TV else "sendspin", "derived_from": None}]} for e in (A, B, C, TV, YKSIN)]
    ma.runtime_data = types.SimpleNamespace(mass=types.SimpleNamespace(send_command=send_command))
    for e in (A, B, C, TV, YKSIN):
        er.async_get(hass).async_get_or_create("media_player", "music_assistant", e, suggested_object_id=e.split(".")[1], config_entry=ma)

    async def liita(c):
        k.liitokset.append((c.data["entity_id"], list(c.data["group_members"])))
        if k.hylkaa:
            k.hylkaa -= 1
            raise RuntimeError("ei onnistu")
        nyt = hass.states.get(c.data["entity_id"]).attributes["group_members"] or [c.data["entity_id"]]
        ryhma(k, [*nyt, *c.data["group_members"]])

    async def irrota(c):
        hass.states.async_set(c.data["entity_id"], "idle", {"group_members": []})
    hass.services.async_register("media_player", "join", liita)
    hass.services.async_register("media_player", "unjoin", irrota)
    k.m = hass.data[M.AVAIN] = M.Ryhmamuisti(hass, kello=lambda: k.aika)
    for e in (A, B, C, TV, YKSIN):
        yksin(k, e)
    await k.m.kaynnista()
    await valmis(k)
    yield k
    k.m.lopeta()


async def valmis(k):
    import asyncio

    for _ in range(4):
        await asyncio.sleep(0.005)
        await k.hass.async_block_till_done(wait_background_tasks=True)


def ryhma(k, l, tila="idle"):
    for e in l:
        k.hass.states.async_set(e, tila, {"group_members": list(l)})


def yksin(k, *l, tila="idle"):
    for e in l:
        k.hass.states.async_set(e, tila, {"group_members": []})


def poissa(k, *l):
    for e in l:
        k.hass.states.async_set(e, "unavailable", {})


async def test_music_assistant_kaynnistyi_uudelleen(koti):
    ryhma(koti, [A, B, C])
    await valmis(koti)
    poissa(koti, A, B, C, TV, YKSIN)
    await valmis(koti)
    yksin(koti, B, YKSIN, TV)                              # palaavat yksitellen
    await valmis(koti)
    assert koti.liitokset == []
    yksin(koti, A)
    await valmis(koti)
    yksin(koti, C)
    await valmis(koti)
    assert koti.liitokset == [(A, [B]), (A, [C])] and koti.hass.states.get(YKSIN).attributes["group_members"] == [] and koti.m._katkolla == {}
    await valmis(koti)
    assert len(koti.liitokset) == 2, "ei toistoa"


async def test_koko_laite_kaynnistyi_uudelleen(koti):
    """Klevra lukee ryhmän levyltä. Kaiuttimet ovat jo yksin, kun se käynnistyy."""
    ryhma(koti, [A, B])
    await valmis(koti)
    koti.m.lopeta()
    yksin(koti, A, B)
    koti.m = koti.hass.data[M.AVAIN] = M.Ryhmamuisti(koti.hass, kello=lambda: koti.aika)
    await koti.m.kaynnista()
    await valmis(koti)
    assert koti.liitokset == [(A, [B])]


async def test_kaiuttimen_katko(koti):
    """Johtaja katosi: loput jäävät omaksi ryhmäkseen, ja johtaja palaa jäseneksi."""
    ryhma(koti, [A, B, C])
    await valmis(koti)
    poissa(koti, A)
    ryhma(koti, [B, C])
    await valmis(koti)
    yksin(koti, A)
    await valmis(koti)
    assert koti.liitokset == [(B, [A])]


@pytest.mark.parametrize("tila", ["playing", "paused"])
async def test_soitto_ei_ala_huoneessa_itsestaan(koti, tila):
    ryhma(koti, [A, B, C], tila)
    await valmis(koti)
    poissa(koti, C)
    ryhma(koti, [A, B], tila)
    await valmis(koti)
    yksin(koti, C)
    await valmis(koti)
    assert koti.liitokset == []
    ryhma(koti, [A, B])                                      # musiikki loppui: nyt liitos on hiljainen
    await valmis(koti)
    assert koti.liitokset == [(A, [C])]


async def test_asukas_purki_ryhman(koti):
    ryhma(koti, [A, B])
    await valmis(koti)
    yksin(koti, A, B)                                        # Music Assistantin omasta sovelluksesta, ei komentoa Home Assistantissa
    await valmis(koti)
    assert koti.m.ryhmat == []
    poissa(koti, A, B)
    await valmis(koti)
    yksin(koti, A, B)
    await valmis(koti)
    assert koti.liitokset == []


async def test_irrotettu_jaa_pois_vaikka_toinen_on_poissa(koti):
    ryhma(koti, [A, B, C])
    await valmis(koti)
    poissa(koti, A)
    ryhma(koti, [B, C])
    await valmis(koti)
    await koti.hass.services.async_call("media_player", "unjoin", {"entity_id": C}, blocking=True)
    yksin(koti, B)
    await valmis(koti)
    yksin(koti, A)
    await valmis(koti)
    assert koti.liitokset == [(A, [B])]


async def test_uusi_ryhma_korvaa_vanhan(koti):
    ryhma(koti, [A, B])
    await valmis(koti)
    yksin(koti, A)
    ryhma(koti, [B, C])
    await valmis(koti)
    assert koti.m.ryhmat == [[B, C]]
    poissa(koti, A, B, C)
    await valmis(koti)
    yksin(koti, A, B, C)
    await valmis(koti)
    assert koti.liitokset == [(B, [C])]


async def test_televisioon_ei_kosketa(koti):
    ryhma(koti, [TV, A, B])
    await valmis(koti)
    poissa(koti, TV, A, B)
    await valmis(koti)
    yksin(koti, TV, A, B)
    await valmis(koti)
    assert koti.liitokset == [(A, [B])]


async def test_halytyksen_aikana_ei_liiteta(koti):
    ryhma(koti, [A, B])
    await valmis(koti)
    koti.hass.data["klevra_halytin"] = types.SimpleNamespace(h=types.SimpleNamespace(vaihe="halytys"))
    poissa(koti, A, B)
    yksin(koti, A, B)
    await valmis(koti)
    assert koti.liitokset == []
    koti.hass.data["klevra_halytin"].h.vaihe = None
    import asyncio

    await asyncio.sleep(0.08)
    await valmis(koti)
    assert koti.liitokset == [(A, [B])]


async def test_epaonnistunut_liitos_yritetaan_uudelleen(koti):
    import asyncio

    ryhma(koti, [A, B])
    await valmis(koti)
    koti.hylkaa = 9
    poissa(koti, A, B)
    await valmis(koti)
    yksin(koti, A, B)
    for _ in range(12):
        await asyncio.sleep(0.02)
        await valmis(koti)
    assert len(koti.liitokset) == 4, "kolme uusintaa, sitten luovutaan"


async def test_kauan_poissa_ollut_ei_palaa(koti):
    ryhma(koti, [A, B, C])
    await valmis(koti)
    poissa(koti, C)
    ryhma(koti, [A, B])
    await valmis(koti)
    koti.aika += M.KATKO_ENINTAAN_S + 1
    ryhma(koti, [A, B], "playing")
    await valmis(koti)
    ryhma(koti, [A, B])
    yksin(koti, C)
    await valmis(koti)
    assert koti.liitokset == [] and koti.m.ryhmat == [[A, B]]


async def test_jasenen_vajaa_luettelo_ei_ole_toinen_ryhma(koti):
    """Mitattu: Home Assistantin käynnistyessä jäsen voi näyttää vain osan ryhmästä, itsensä ensimmäisenä. Paluu liitetään oikealle johtajalle."""
    ryhma(koti, [B, A, C, YKSIN])
    await valmis(koti)
    poissa(koti, YKSIN)
    koti.hass.states.async_set(A, "idle", {"group_members": [A, C]})
    koti.hass.states.async_set(C, "idle", {"group_members": [C]})
    koti.hass.states.async_set(B, "idle", {"group_members": [B, A, C]})
    await valmis(koti)
    yksin(koti, YKSIN)
    await valmis(koti)
    assert koti.liitokset == [(B, [YKSIN])]


async def _katko(koti, *l):
    poissa(koti, *l)
    await valmis(koti)
    yksin(koti, *l)
    await valmis(koti)


@pytest.mark.parametrize("tila", ["playing", "paused"])
async def test_soitto_alkoi_haun_aikana(koti, tila):
    """🔴 a1260 30.12.2026: liitos vanhentuneesta tilasta olisi levittänyt soiton toiseen huoneeseen."""
    ryhma(koti, [A, B])
    await valmis(koti)

    async def alkaa():
        yksin(koti, A, tila=tila)
    koti.haussa = alkaa
    await _katko(koti, A, B)
    assert koti.liitokset == []


async def test_irrotus_haun_aikana(koti):
    ryhma(koti, [A, B, C])
    await valmis(koti)

    async def irti():
        koti.haussa = None
        await koti.hass.services.async_call("media_player", "unjoin", {"entity_id": C}, blocking=True)
    koti.haussa = irti
    await _katko(koti, A, B, C)
    assert koti.liitokset == [(A, [B])] and koti.m.ryhmat == [[A, B]]


async def test_toinen_ryhma_alkoi_soida_ensimmaisen_liitoksen_aikana(koti):
    ryhma(koti, [A, B]), ryhma(koti, [C, YKSIN])
    await valmis(koti)

    async def toisella():
        if koti.liitokset:
            yksin(koti, C, tila="playing")
    koti.haussa = toisella
    await _katko(koti, A, B, C, YKSIN)
    assert koti.liitokset == [(A, [B])]


async def test_palannut_mutta_kauan_erillaan(koti):
    ryhma(koti, [A, B, C])
    await valmis(koti)
    ryhma(koti, [A, B], "paused")
    await _katko(koti, C)
    koti.aika += M.KATKO_ENINTAAN_S + 1
    ryhma(koti, [A, B])
    await valmis(koti)
    assert koti.liitokset == [] and koti.m.ryhmat == [[A, B]]


async def test_tv_boksin_johtamaan_ryhmaan_ei_liiteta(koti):
    ryhma(koti, [TV, A, B])
    await valmis(koti)
    poissa(koti, B)
    ryhma(koti, [TV, A])
    await valmis(koti)
    yksin(koti, B)
    await valmis(koti)
    assert koti.liitokset == []


@pytest.mark.parametrize("palvelu", [False, True])
async def test_purku_kun_yksi_on_poissa(koti, palvelu):
    ryhma(koti, [A, B, C])
    await valmis(koti)
    poissa(koti, A)
    ryhma(koti, [B, C])
    await valmis(koti)
    if palvelu:                                              # alueelle annettu irrotus ei kerro kaiutinta
        koti.hass.bus.async_fire("call_service", {"domain": "media_player", "service": "unjoin", "service_data": {"area_id": "x"}})
    yksin(koti, B, C)
    await valmis(koti)
    yksin(koti, A)
    await valmis(koti)
    assert koti.liitokset == [] and koti.m.ryhmat == []


async def test_alueen_irrotus_kesken_katkon(koti):
    ryhma(koti, [A, B])
    await valmis(koti)
    poissa(koti, A, B)
    await valmis(koti)
    koti.hass.bus.async_fire("call_service", {"domain": "media_player", "service": "unjoin", "service_data": {"area_id": "x"}})
    yksin(koti, A, B)
    await valmis(koti)
    assert koti.liitokset == []


async def test_yhdistyneet_ryhmat_vain_kerran(koti):
    ryhma(koti, [A, B]), ryhma(koti, [C, YKSIN])
    await valmis(koti)
    ryhma(koti, [A, B, C, YKSIN])
    await valmis(koti)
    assert koti.m.ryhmat == [[A, B, C, YKSIN]]


async def test_katkon_alku_sailyy_kaynnistyksessa(koti):
    ryhma(koti, [A, B, C])
    await valmis(koti)
    poissa(koti, C)
    ryhma(koti, [A, B])
    await valmis(koti)
    koti.aika += M.KATKO_ENINTAAN_S - 60
    koti.m.lopeta()
    koti.m = koti.hass.data[M.AVAIN] = M.Ryhmamuisti(koti.hass, kello=lambda: koti.aika)
    await koti.m.kaynnista()
    await valmis(koti)
    koti.aika += 120
    yksin(koti, C)
    await valmis(koti)
    assert koti.liitokset == [] and koti.m.ryhmat == [[A, B]]


async def test_heratys_valitsee_huoneensa_itse(koti):
    ryhma(koti, [A, B])
    await valmis(koti)
    o = koti.hass.data["klevra_musiikkiajastus"] = types.SimpleNamespace(_soitot={"1": {"a": {"kohteet": [{"id": A}]}}})
    await _katko(koti, A, B)
    assert koti.liitokset == []
    o._soitot.clear()
    import asyncio

    await asyncio.sleep(0.08)
    await valmis(koti)
    assert koti.liitokset == [(A, [B])]


async def test_oma_liitos_ei_ole_kayttajan_komento(koti):
    """Muuten ryhmävahti luulisi liitosta 8 sekunnin ajan asukkaan teoksi eikä jatkaisi soittoa katkossa."""
    from custom_components.klevra import ryhmavahti

    omat = []
    koti.hass.data[ryhmavahti.AVAIN] = types.SimpleNamespace(_oma=omat.append)
    ryhma(koti, [A, B])
    await valmis(koti)
    await _katko(koti, A, B)
    assert koti.liitokset == [(A, [B])] and omat == [[A, B]]


async def test_halytys_alkoi_haun_aikana(koti):
    ryhma(koti, [A, B])
    await valmis(koti)

    async def alkaa():
        koti.hass.data["klevra_halytin"] = types.SimpleNamespace(h=types.SimpleNamespace(vaihe="halytys"))
    koti.haussa = alkaa
    await _katko(koti, A, B)
    assert koti.liitokset == []
