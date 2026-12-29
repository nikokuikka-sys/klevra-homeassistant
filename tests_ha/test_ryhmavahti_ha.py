"""🔊 Yhteissoitto jatkuu, kun tv-boksi lähtee (Niko 28.12.2026). Tilojen järjestys on sama kuin oikean Music Assistant 2.11:n kokeessa."""
import asyncio
import types

import pytest
from homeassistant.core import ServiceCall
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import ryhmavahti as R

TV, MAKKARI, SAUNA = "media_player.olohuone", "media_player.makuuhuone", "media_player.sauna"
CAST = {TV: "pl_tv", MAKKARI: "pl_mh"}


def ulostulot(pid, cast):
    return [{"output_protocol_id": pid + "c", "protocol_domain": "chromecast" if cast else "sendspin", "derived_from": None}]


@pytest.fixture
async def koti(hass, monkeypatch):
    monkeypatch.setattr(R, "ODOTUS_S", 0)
    monkeypatch.setattr(R, "VAHTAA_S", 0)
    monkeypatch.setattr("custom_components.klevra.yhdessa.VAHTI_S", 0)
    ma = MockConfigEntry(domain="music_assistant")
    ma.add_to_hass(hass)
    k = types.SimpleNamespace(hass=hass, kutsut=[], jonokysely=[], cast={"pl_tv", "pl_mh"}, aika=1000.0, valmiit={"pl_tv", "pl_mh"}, jono={"state": "idle", "items": 3, "current_item": {"x": 1}})

    async def send_command(komento, **t):
        if komento == "players/all":
            return [{"player_id": p, "type": "player", "output_protocols": ulostulot(p, p in k.cast)} for p in ("pl_tv", "pl_mh", "pl_sauna")]
        if komento == "sendspin/calibration/eligible_players":
            return [{"player_id": p, "adjustable": True} for p in k.valmiit]
        assert komento == "player_queues/get", komento
        k.jonokysely.append(t["queue_id"])
        return k.jono
    ma.runtime_data = types.SimpleNamespace(mass=types.SimpleNamespace(send_command=send_command))
    r = er.async_get(hass)
    for eid, pid in ((TV, "pl_tv"), (MAKKARI, "pl_mh"), (SAUNA, "pl_sauna")):
        r.async_get_or_create("media_player", "music_assistant", pid, suggested_object_id=eid.split(".")[1], config_entry=ma)

    async def kirjaa(c: ServiceCall):
        k.kutsut.append((c.service, dict(c.data)))
    for d, p in (("music_assistant", "transfer_queue"), ("media_player", "join"), ("media_player", "unjoin"), ("media_player", "media_pause"), ("media_player", "media_next_track"), ("media_player", "volume_set")):
        hass.services.async_register(d, p, kirjaa)
    k.v = R.Ryhmavahti(hass, kello=lambda: k.aika)
    hass.data[R.AVAIN] = k.v
    k.v.kaynnista()
    yield k
    k.v.lopeta()


async def tilat(k, soi, ryhma, **lisa):
    """Ryhmän kaikki jäsenet samaan tilaan. Tyhjä ryhmä: jokainen yksin."""
    for e in (TV, MAKKARI, SAUNA):
        mukana = e in ryhma
        k.hass.states.async_set(e, lisa.get(e.split(".")[1]) or (soi if mukana else "idle"), {"group_members": list(ryhma) if mukana else [], "app_id": lisa.get("app", "music_assistant")})
    await k.hass.async_block_till_done(wait_background_tasks=True)


async def test_johtaja_lahti_ja_musiikki_jatkuu_jasenella(koti):
    await tilat(koti, "playing", [TV, MAKKARI])
    koti.aika += 600
    await tilat(koti, "idle", [])
    assert koti.kutsut == [("transfer_queue", {"entity_id": [MAKKARI], "source_player": TV, "auto_play": True})] \
        or koti.kutsut == [("transfer_queue", {"entity_id": MAKKARI, "source_player": TV, "auto_play": True})], koti.kutsut
    assert set(koti.v.pudonneet) == {TV}
    # 🔴 Televisioon ei lähde mitään, vaikka tilat muuttuvat sen jälkeen
    await tilat(koti, "playing", [MAKKARI, SAUNA])
    assert len(koti.kutsut) == 1 and TV in koti.v.pudonneet


async def test_oma_kaiutin_johtajaksi_ja_muut_mukaan(koti):
    await tilat(koti, "playing", [TV, MAKKARI, SAUNA])
    koti.aika += 60
    await tilat(koti, "idle", [TV, MAKKARI, SAUNA])      # toisto loppuu ensin, ryhmä tyhjenee heti perään
    await tilat(koti, "idle", [])
    assert [(p, d["entity_id"]) for p, d in koti.kutsut] == [("transfer_queue", SAUNA), ("join", SAUNA)] and koti.kutsut[1][1]["group_members"] == [MAKKARI]


async def test_kayttajan_pysaytys_ei_kaynnista_mitaan(koti):
    await tilat(koti, "playing", [TV, MAKKARI])
    await koti.hass.services.async_call("media_player", "unjoin", {"entity_id": TV}, blocking=True)
    koti.kutsut.clear()
    await tilat(koti, "idle", [])
    assert koti.kutsut == [] and koti.v.pudonneet == {}


async def test_tauko_ja_myohempi_purku_eivat_siirra(koti):
    await tilat(koti, "playing", [TV, MAKKARI])
    await tilat(koti, "paused", [TV, MAKKARI])
    koti.aika += R.LAHTO_S + 1
    await tilat(koti, "idle", [])
    assert koti.kutsut == []


# ── Boksi sammutetaan kaukosäätimestä (Niko 29.12.2026). Tilojen järjestys on oikean Music Assistant 2.11.2:n ja koeboksin mittauksesta ──

async def boksi_sammui(k, ensin=None, vali=0, ryhma=(TV, MAKKARI, SAUNA)):
    """Boksin sovellus sulkeutuu. `ensin`: boksi pysäytti koko ehjän ryhmän ennen sitä. Loput jäävät ryhmäksi, jolla on uusi johtaja."""
    if ensin:
        await tilat(k, ensin, list(ryhma))
        k.aika += vali
    k.valmiit.discard("pl_tv")                # sovellus sulkeutui: Sendspin ei ole enää yhteydessä
    loput = [e for e in ryhma if e != ryhma[0]]
    k.hass.states.async_set(ryhma[0], ensin or "idle", {"group_members": [], "app_id": "music_assistant"})
    for e in loput:
        k.hass.states.async_set(e, "idle", {"group_members": loput if len(loput) > 1 else [], "app_id": "music_assistant"})
    await k.hass.async_block_till_done(wait_background_tasks=True)
    return [(p, d["entity_id"], d.get("source_player")) for p, d in k.kutsut]


SIIRTO = [("transfer_queue", MAKKARI, TV)]


async def test_boksi_sammutettiin_ja_loput_jaivat_ryhmaksi(koti):
    """🔴 Oma koti 29.12.2026 klo 11.10: kolmen laitteen ryhmä vaikeni kokonaan."""
    await tilat(koti, "playing", [TV, MAKKARI, SAUNA])
    koti.aika += 600
    assert await boksi_sammui(koti) == SIIRTO and set(koti.v.pudonneet) == {TV}
    # 🔴 sammutettu boksi ei palaa itsestään, vaikka se tulee takaisin verkkoon
    await tilat(koti, "playing", [MAKKARI, SAUNA], olohuone="unavailable")
    koti.aika += 60
    koti.kutsut.clear()
    await tilat(koti, "playing", [MAKKARI, SAUNA])
    assert koti.kutsut == []


@pytest.mark.parametrize("ensin", ["paused", "idle"])
@pytest.mark.parametrize("vali,jatkuu", [(1, True), (R.LAHTO_S - 1, True), (R.LAHTO_S + 1, False)])
async def test_boksi_pysaytti_ryhman_ennen_sammumista(koti, ensin, vali, jatkuu):
    await tilat(koti, "playing", [TV, MAKKARI, SAUNA])
    koti.aika += 600
    assert await boksi_sammui(koti, ensin, vali) == (SIIRTO if jatkuu else [])


@pytest.mark.parametrize("vali,jatkuu", [(1, True), (6, False)])
@pytest.mark.parametrize("yhteydessa", [True, False])
async def test_boksi_poistettiin_ryhmasta_tauon_jalkeen(koti, vali, jatkuu, yhteydessa):
    """🔴 Tauko, ja 6 s myöhemmin boksi poistetaan ryhmästä Music Assistantissa: boksi ei sammunut, joten musiikki ei ala. Myös silloin, kun boksi ei ollut Sendspinissä alun perinkään."""
    if not yhteydessa:
        koti.valmiit.discard("pl_tv")
    await tilat(koti, "playing", [TV, MAKKARI, SAUNA])
    koti.aika += 600
    await tilat(koti, "paused", [TV, MAKKARI, SAUNA])
    koti.aika += vali
    await tilat(koti, "idle", [])
    assert bool(koti.kutsut) is jatkuu


@pytest.mark.parametrize("palvelu,vali,jatkuu", [("media_next_track", 0, True), ("media_next_track", 1, True), ("media_pause", 0, False), ("media_pause", 1, False)])
async def test_komento_juuri_ennen_boksin_sammutusta(koti, palvelu, vali, jatkuu):
    """Kappaleen vaihto Klevrassa ei ole pysäytys. Tauko on."""
    await tilat(koti, "playing", [TV, MAKKARI, SAUNA])
    koti.aika += 600
    await koti.hass.services.async_call("media_player", palvelu, {"entity_id": TV}, blocking=True)
    koti.kutsut.clear()
    koti.aika += 3
    assert await boksi_sammui(koti, "idle" if vali else None, vali) == (SIIRTO if jatkuu else [])


async def test_vesivuoto_estaa_jatkamisen(koti):
    """🔴 Kuittaamaton vesivuoto: kuulutus toistuu, joten musiikki ei ala itsestään."""
    koti.hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=False, vuodot={"binary_sensor.vuoto": {}}))
    await tilat(koti, "playing", [TV, MAKKARI, SAUNA])
    koti.aika += 600
    assert await boksi_sammui(koti) == []


@pytest.mark.parametrize("syy", ["klevran_tauko", "palo", "kaiutin"])
async def test_tauko_ja_boksin_sammutus_heti_peraan(koti, syy):
    """🔴 Käyttäjän tauko Klevrassa ja television sammutus 9 s myöhemmin: musiikki ei ala. Ei myöskään hälytyksessä eikä tavallisen kaiuttimen perässä."""
    ryhma = (SAUNA, MAKKARI, TV) if syy == "kaiutin" else (TV, MAKKARI, SAUNA)
    await tilat(koti, "playing", list(ryhma))
    koti.aika += 600
    if syy == "klevran_tauko":
        await koti.hass.services.async_call("media_player", "media_pause", {"entity_id": TV}, blocking=True)
        koti.kutsut.clear()
    if syy == "palo":
        koti.hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True))
    assert await boksi_sammui(koti, "paused", 9, ryhma) == []


@pytest.fixture
async def boksin_yhteys(koti, monkeypatch):
    """Boksin oma Android TV -yhteys kertoo sammutuksen, mutta Music Assistantissa ryhmä jää ehjäksi ja pysähtyneeksi."""
    from custom_components.klevra import yhdessa

    koti.sammui, koti.kierros = 3, 0

    def sammui(self, p, aika_s):
        assert p["player_id"] == "pl_tv" and aika_s == R.SAMALLA_S + koti.kierros      # pysähtymisestä kulunut aika + SAMALLA_S
        koti.kierros += 1
        koti.aika += 1
        return koti.sammui is not None and koti.kierros >= koti.sammui
    monkeypatch.setattr(yhdessa.Yhdessa, "sammui", sammui)

    async def unjoin(c):
        koti.kutsut.append((c.service, dict(c.data)))

        def irti():                         # tila tulee Music Assistantista vasta komennon jälkeen
            for e in (TV, MAKKARI, SAUNA):
                koti.hass.states.async_set(e, "idle", {"group_members": [], "app_id": "music_assistant"})
        koti.hass.loop.call_soon(irti)
    koti.hass.services.async_register("media_player", "unjoin", unjoin)
    await tilat(koti, "playing", [TV, MAKKARI, SAUNA])
    koti.aika += 600
    return koti


async def test_boksin_yhteys_kertoo_sammutuksen(boksin_yhteys):
    k = boksin_yhteys
    await tilat(k, "paused", [TV, MAKKARI, SAUNA])
    assert [(p, d["entity_id"]) for p, d in k.kutsut] == [("unjoin", TV), ("transfer_queue", SAUNA), ("join", SAUNA)] and TV in k.v.pudonneet


@pytest.mark.parametrize("syy", ["tv_paalla", "tauko", "palo", "soi_taas"])
async def test_kayttajan_tauko_pysayttaa_kaikki(boksin_yhteys, syy):
    """🔴 Tauko Klevrassa, Spotifyssa tai Music Assistantissa: kaikki pysyvät hiljaa, ja seuranta loppuu."""
    k = boksin_yhteys
    if syy == "tv_paalla":
        k.sammui = None
    elif syy == "tauko":
        await k.hass.services.async_call("media_player", "media_pause", {"entity_id": TV}, blocking=True)
    elif syy == "palo":
        k.hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True))
    k.kutsut.clear()
    if syy == "soi_taas":
        for tila in ("paused", "playing"):
            for e in (TV, MAKKARI, SAUNA):
                k.hass.states.async_set(e, tila, {"group_members": [TV, MAKKARI, SAUNA], "app_id": "music_assistant"})
        await k.hass.async_block_till_done(wait_background_tasks=True)
    else:
        await tilat(k, "paused", [TV, MAKKARI, SAUNA])
    assert k.kutsut == [] and k.kierros <= R.KIERROKSIA


@pytest.mark.parametrize("johtaja,jasenet,tila,odotus", [
    (TV, [MAKKARI, SAUNA], {}, (SAUNA, [TV, MAKKARI])),                      # oma kaiutin johtaa, boksit jäseninä
    (TV, [MAKKARI], {}, (TV, [MAKKARI])),                                    # vain bokseja
    (SAUNA, [TV], {}, (SAUNA, [TV])),
    (TV, [SAUNA], {TV: "playing"}, (TV, [SAUNA])), (TV, [SAUNA], {TV: "paused"}, (TV, [SAUNA])),       # soiva tai tauolla oleva jono on boksin
    (TV, [SAUNA], {SAUNA: "unavailable"}, (TV, [SAUNA])), (TV, [SAUNA], {SAUNA: "playing"}, (TV, [SAUNA])), (TV, [SAUNA], {SAUNA: "paused"}, (TV, [SAUNA]))])
async def test_boksi_ei_johda_uutta_ryhmaa(koti, monkeypatch, johtaja, jasenet, tila, odotus):
    from custom_components.klevra import Klevrasilta, yhdessa

    async def nukkuvat(self, _e):
        return set()
    monkeypatch.setattr(yhdessa.Yhdessa, "nukkuvat", nukkuvat)
    await tilat(koti, "idle", [])
    for e, x in tila.items():
        koti.hass.states.async_set(e, x, {"group_members": [], "app_id": "music_assistant"})
    s = types.SimpleNamespace(hass=koti.hass, suodatin=False)
    await Klevrasilta._aja_komento(s, {"id": 7, "palvelu": "media_player.join", "entiteetti": johtaja, "tiedot": {"group_members": jasenet}})
    await koti.hass.async_block_till_done()
    assert [(d["entity_id"], d["group_members"]) for p, d in koti.kutsut if p == "join"] == [odotus]


async def test_aanenvoimakkuus_ei_ole_pysaytys(koti):
    await tilat(koti, "playing", [TV, MAKKARI])
    await koti.hass.services.async_call("media_player", "volume_set", {"entity_id": TV, "volume_level": 0.2}, blocking=True)
    koti.kutsut.clear()
    await tilat(koti, "idle", [])
    assert [p for p, _ in koti.kutsut] == ["transfer_queue"]


@pytest.mark.parametrize("syy", ["palo", "tyhja", "soi", "spotify", "poissa", "omakaiutin"])
async def test_esteet(koti, syy):
    app, ryhma = "music_assistant", [TV, MAKKARI]
    if syy == "palo":
        koti.hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True))
    elif syy == "tyhja":
        koti.jono = {"state": "idle", "items": 0, "current_item": None}
    elif syy == "soi":
        koti.jono = {**koti.jono, "state": "playing"}
    elif syy == "spotify":
        app = "spotify_connect--x"
    elif syy == "omakaiutin":
        ryhma = [SAUNA, MAKKARI]
    await tilat(koti, "playing", ryhma, app=app)
    koti.aika += 60
    await tilat(koti, "idle", [], **({"makuuhuone": "unavailable"} if syy == "poissa" else {}))
    assert koti.kutsut == [], syy


async def johtaja_katosi(koti, jaa_ryhma=False, palaa=False):
    """Tilojen järjestys on oikean Music Assistant 2.11:n kokeesta 29.12.2026: johtajakaiutin sammutetaan, kaikki hiljenevät, ja loput jäävät joskus ryhmäksi."""
    await tilat(koti, "playing", [SAUNA, MAKKARI, TV])
    koti.aika += 600
    koti.hass.states.async_set(SAUNA, "unavailable", {})
    for e in (MAKKARI, TV):
        koti.hass.states.async_set(e, "idle", {"group_members": [MAKKARI, TV] if jaa_ryhma else [], "app_id": "music_assistant"})
    if palaa:
        koti.hass.states.async_set(SAUNA, "idle", {"group_members": []})
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    return [(p, d["entity_id"], d.get("source_player") or d.get("group_members")) for p, d in koti.kutsut]


@pytest.mark.parametrize("jaa_ryhma", [False, True])
async def test_johtajakaiuttimesta_havisi_virta(koti, jaa_ryhma):
    """🔴 Niko 29.12.2026: yhden kaiuttimen sammuminen ei saa pysäyttää muita."""
    assert await johtaja_katosi(koti, jaa_ryhma) == [("transfer_queue", MAKKARI, SAUNA)] + ([] if jaa_ryhma else [("join", MAKKARI, [TV])])
    assert koti.v.pudonneet == {}
    # virta palaa: kaiutin liittyy takaisin kerran
    await tilat(koti, "playing", [MAKKARI, TV], sauna="unavailable")
    koti.aika += 60
    koti.kutsut.clear()
    koti.hass.states.async_set(SAUNA, "idle", {"group_members": []})
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert [(p, d["entity_id"], d["group_members"]) for p, d in koti.kutsut] == [("join", MAKKARI, [SAUNA])]


async def test_johtaja_kavi_poissa_hetken(koti):
    assert (await johtaja_katosi(koti, palaa=True))[0] == ("transfer_queue", MAKKARI, SAUNA)


@pytest.mark.parametrize("syy", ["pysaytys", "palo", "spotify", "tauolla", "juuri_tauolla"])
async def test_johtajakaiutin_katosi_mutta_musiikki_ei_jatku(koti, syy):
    """🔴 Käyttäjän pysäytys, hälytys, puhelimen Spotify ja ennestään tauolla ollut musiikki: mitään ei käynnistetä."""
    await tilat(koti, "playing", [SAUNA, MAKKARI], app="spotify_connect--x" if syy == "spotify" else "music_assistant")
    koti.aika += 600
    if syy == "pysaytys":
        await koti.hass.services.async_call("media_player", "media_pause", {"entity_id": SAUNA}, blocking=True)
    elif syy == "palo":
        koti.hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True))
    elif syy in ("tauolla", "juuri_tauolla"):
        await tilat(koti, "paused", [SAUNA, MAKKARI])
        koti.aika += 60 if syy == "tauolla" else R.PURKU_S + 1
    koti.kutsut.clear()
    koti.hass.states.async_set(SAUNA, "unavailable", {})
    koti.hass.states.async_set(MAKKARI, "idle", {"group_members": [], "app_id": "music_assistant"})
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert koti.kutsut == [], syy


async def test_jasen_lahti_johtaja_jatkaa(koti):
    await tilat(koti, "playing", [SAUNA, MAKKARI, TV])
    koti.aika += 60
    await tilat(koti, "playing", [SAUNA, MAKKARI])
    assert koti.kutsut == [] and set(koti.v.pudonneet) == {TV}
    await tilat(koti, "playing", [SAUNA])
    assert koti.kutsut == [] and set(koti.v.pudonneet) == {TV, MAKKARI}
    # käyttäjä ottaa sen takaisin
    await koti.hass.services.async_call("media_player", "join", {"entity_id": SAUNA, "group_members": [TV]}, blocking=True)
    assert set(koti.v.pudonneet) == {MAKKARI}


async def test_music_assistant_siirsi_johtajuuden_itse(koti):
    await tilat(koti, "playing", [TV, MAKKARI, SAUNA])
    koti.aika += 60
    koti.hass.states.async_set(MAKKARI, "playing", {"group_members": [MAKKARI, SAUNA], "app_id": "music_assistant"})
    koti.hass.states.async_set(SAUNA, "playing", {"group_members": [MAKKARI, SAUNA], "app_id": "music_assistant"})
    koti.hass.states.async_set(TV, "idle", {"group_members": []})
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert koti.kutsut == [] and set(koti.v.pudonneet) == {TV}


async def test_pysaytys_ehtii_odotuksen_aikana(koti):
    """🔴 Komento, joka tulee juuri ennen siirtoa, estää sen: molemmat tarkistukset mitataan erikseen."""
    await tilat(koti, "playing", [TV, MAKKARI])
    koti.v._komento("media_player", "media_pause", {"entity_id": MAKKARI})
    ajetut = []
    koti.v._aja = lambda tyo: (ajetut.append(tyo), tyo.close())
    await tilat(koti, "idle", [])
    assert not ajetut


# ── Tavallinen kaiutin katkeaa ja palaa (Niko 28.12.2026: Kylpyhuone jäi pois, vaikka se oli valittuna) ──

async def katkos(koti, kesto=60, valissa=None, palaa="idle", kuka="sauna", ryhma=(TV, MAKKARI, SAUNA)):
    eid = "media_player." + kuka
    await tilat(koti, "playing", list(ryhma))
    koti.aika += 60
    koti.hass.states.async_set(eid, "unavailable", {})
    loput = [e for e in ryhma if e != eid]
    await tilat(koti, "playing", loput, **{kuka: "unavailable"})
    assert koti.kutsut == []
    koti.aika += kesto
    if valissa:
        await valissa()
    koti.kutsut.clear()
    koti.hass.states.async_set(eid, palaa, {"group_members": [], "app_id": "music_assistant"})
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    return [(p, d["entity_id"], d.get("group_members")) for p, d in koti.kutsut]


async def test_kaiutin_palaa_ryhmaan_katkon_jalkeen_kerran(koti):
    assert await katkos(koti) == [("join", TV, [SAUNA])]
    koti.hass.states.async_set(SAUNA, "unavailable", {})
    koti.hass.states.async_set(SAUNA, "idle", {"group_members": []})
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert len(koti.kutsut) == 1


async def test_lyhyt_katko_ja_kahden_ryhma(koti):
    await tilat(koti, "playing", [TV, SAUNA])
    koti.hass.states.async_set(SAUNA, "unavailable", {})
    koti.hass.states.async_set(SAUNA, "idle", {"group_members": []})
    koti.hass.states.async_set(TV, "playing", {"group_members": [], "app_id": "music_assistant"})
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert [(p, d["entity_id"], d["group_members"]) for p, d in koti.kutsut] == [("join", TV, [SAUNA])]


async def test_tv_boksi_ei_palaa_itsestaan(koti):
    assert await katkos(koti, kuka="makuuhuone") == []


async def test_tv_boksi_ei_palaa_vaikka_cast_tieto_puuttuu(koti):
    """🔴 Kerran nähty boksi on aina boksi, myös kun Music Assistant ei juuri nyt kerro sen Cast-ulostuloa."""
    await koti.v._cast_soittimet()
    koti.cast = {"pl_tv"}
    assert await katkos(koti, kuka="makuuhuone") == []
    assert MAKKARI not in koti.v._katko


@pytest.mark.parametrize("syy", ["poisti", "kauan", "soi_itse", "tauko", "palo", "airplay", "muu_lahde"])
async def test_kaiutin_ei_palaa(koti, monkeypatch, syy):
    async def valissa():
        if syy == "poisti":
            await koti.hass.services.async_call("media_player", "unjoin", {"entity_id": SAUNA}, blocking=True)
            koti.aika += 60
        elif syy == "tauko":
            await tilat(koti, "paused", [TV, MAKKARI], sauna="unavailable")
        elif syy == "palo":
            koti.hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True))
        elif syy == "muu_lahde":
            await tilat(koti, "playing", [TV, MAKKARI], sauna="unavailable", app="spotify_connect--x")
        elif syy == "airplay":
            monkeypatch.setattr(R, "oma_kaiutin", lambda p, vanha=R.oma_kaiutin: vanha({**p, "output_protocols": [*p["output_protocols"], {"protocol_domain": "airplay"}]}))
    assert await katkos(koti, kesto=R.PALUU_S + 1 if syy == "kauan" else 60, valissa=valissa, palaa="playing" if syy == "soi_itse" else "idle") == [], syy


def test_oma_kaiutin():
    s = {"output_protocols": [{"protocol_domain": "sendspin"}], "type": "player"}
    assert R.oma_kaiutin(s) and R.oma_kaiutin({"type": "player", "provider": "sendspin--x"})
    assert not R.oma_kaiutin({"type": "player", "provider": "airplay"}) and not R.oma_kaiutin({**s, "available": False}) and not R.oma_kaiutin({**s, "type": "group"})
    assert not R.oma_kaiutin({**s, "output_protocols": [*s["output_protocols"], {"protocol_domain": "chromecast"}]})


async def test_johtajuus_siirtyi_itse_eika_vapaata_oteta(koti):
    """🔴 Musiikki jatkui jo yhdellä jäsenellä: jonoa ei siirretä toiselle sen päälle."""
    await tilat(koti, "playing", [TV, MAKKARI, SAUNA])
    koti.aika += 60
    koti.hass.states.async_set(MAKKARI, "playing", {"group_members": [], "app_id": "music_assistant"})
    koti.hass.states.async_set(SAUNA, "idle", {"group_members": []})
    koti.hass.states.async_set(TV, "idle", {"group_members": []})
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert koti.kutsut == []


# ── Boksin yhteissoiton pysyvän eston ehkäisy (yhdessa.vahdi) ──
async def kutsu(koti, palvelu, eid, *mukaan, s=0):
    koti.aika += s
    await koti.hass.services.async_call("music_assistant" if palvelu == "transfer_queue" else "media_player", palvelu, {"entity_id": eid, **({"group_members": list(mukaan)} if mukaan else {})}, blocking=True)


@pytest.fixture
async def vahti(koti, monkeypatch):
    """Vahdin kierrokset ajetaan käsin: `koti.peruttavat()` kertoo, mitkä laitteet kierros perusi juuri nyt."""
    from custom_components.klevra import yhdessa
    monkeypatch.setattr(yhdessa, "VAHTI_S", 24)
    monkeypatch.setattr(koti.v, "_aja", lambda tyo: tyo.close())
    koti.odotukset = []
    monkeypatch.setattr(koti.v, "_vahdi_kaynnistys", lambda s: koti.odotukset.append(s) or asyncio.sleep(0))
    monkeypatch.setattr(koti.v, "_seuraa", lambda: asyncio.sleep(0))

    def havainto(eid, yhdistyi=False, muualla=False):
        if muualla:
            koti.v._muualla[eid] = koti.aika
            return
        koti.v._sendspin[eid] = koti.aika
        if yhdistyi:
            koti.v._yhdistyi[eid] = koti.aika
    koti.havainto = havainto
    koti.peruttavat = lambda: {e for e in (TV, MAKKARI, SAUNA) if koti.v._kaynnistys_vanha(e)}
    return koti


async def test_vanhan_komennon_vahti_ei_peru_juuri_alkanutta_liitosta(vahti):
    await kutsu(vahti, "join", SAUNA, TV)
    vahti.havainto(TV)
    vahti.havainto(SAUNA)
    await kutsu(vahti, "join", SAUNA, MAKKARI, s=20)
    vahti.aika += 4
    assert vahti.peruttavat() == {TV, SAUNA}, "🔴 makuuhuoneen käynnistys on vasta 4 s vanha"
    vahti.aika += 20
    assert MAKKARI in vahti.peruttavat()


async def test_uusi_kappale_ei_siirra_kesken_olevan_kaynnistyksen_rajaa(vahti):
    vahti.hass.services.async_register("media_player", "play_media", lambda _c: None)
    vahti.hass.states.async_set(SAUNA, "playing", {"group_members": [SAUNA, TV]})
    await kutsu(vahti, "join", SAUNA, TV)
    vahti.aika += 2
    vahti.havainto(TV)
    await kutsu(vahti, "play_media", SAUNA, s=8)
    assert vahti.odotukset[-1] == 24 or 14 in vahti.odotukset
    vahti.aika += 14
    assert TV in vahti.peruttavat(), "Music Assistant laskee 30 s ensimmäisestä käynnistyksestä"


async def test_soitto_johtajalle_koskee_koko_ryhmaa(vahti):
    vahti.hass.services.async_register("media_player", "play_media", lambda _c: None)
    vahti.hass.states.async_set(SAUNA, "idle", {"group_members": [SAUNA, TV]})
    await kutsu(vahti, "play_media", SAUNA)
    vahti.aika += 24
    assert vahti.peruttavat() == {SAUNA, TV}


async def lopeta(k, syy):
    if syy == "putosi":
        k.v.pudonneet[TV] = k.aika
    elif syy == "hiljeni":
        for tila in ("playing", "idle"):
            k.hass.states.async_set(TV, tila, {"group_members": []})
        await k.hass.async_block_till_done()
    elif syy == "kappale":
        k.hass.states.async_set(TV, "playing", {"group_members": []})
    else:
        await kutsu(k, syy, TV)


@pytest.mark.parametrize("syy", ["unjoin", "media_pause", "putosi", "hiljeni"])
async def test_yhdistyneen_pysaytyksen_jalkeen_kaynnistys_alkaa_alusta(vahti, syy):
    await kutsu(vahti, "join", SAUNA, TV)
    vahti.aika += 4
    vahti.havainto(TV, yhdistyi=True)
    vahti.aika += 6
    await lopeta(vahti, syy)
    await kutsu(vahti, "join", SAUNA, TV, s=2)
    vahti.aika += 23
    assert TV not in vahti.peruttavat()
    vahti.aika += 1
    assert TV in vahti.peruttavat()


@pytest.mark.parametrize("syy", ["unjoin", "media_stop", "media_pause", "putosi", "hiljeni", "kappale"])
async def test_vastaamattoman_pysaytys_ei_siirra_rajaa(vahti, syy):
    """🔴 Soita 0 s, pysäytä 12 s, soita 14 s ilman yhteyttä: Music Assistant 2.11.2 ei peru käynnistystä, ja sen raja täyttyy 30 s:ssa."""
    vahti.hass.services.async_register("media_player", "media_stop", lambda _c: None)
    vahti.hass.services.async_register("media_player", "play_media", lambda _c: None)
    await kutsu(vahti, "play_media", TV)
    vahti.aika += 2
    vahti.havainto(TV)
    vahti.aika += 10
    await lopeta(vahti, syy)
    vahti.odotukset.clear()
    await kutsu(vahti, "play_media", TV, s=2)
    assert vahti.odotukset == [10], "vahti ensimmäisestä käynnistyksestä"
    vahti.aika += 10
    assert TV in vahti.peruttavat() and vahti.v._kesken(TV)


async def test_uusi_soitto_juuri_ennen_rajaa_ja_sen_jalkeen(vahti):
    from custom_components.klevra import yhdessa
    await kutsu(vahti, "join", SAUNA, TV)
    vahti.aika += 2
    vahti.havainto(TV)
    vahti.havainto(SAUNA)
    vahti.odotukset.clear()
    await kutsu(vahti, "join", SAUNA, TV, s=24)
    assert vahti.odotukset == [R.UUSI_S] and vahti.v._kaynnistys[TV] == 1000.0
    await kutsu(vahti, "join", SAUNA, TV, s=yhdessa.MA_KAYNNISTYS_S - 26)
    assert vahti.v._kaynnistys[TV] == 1000.0 + yhdessa.MA_KAYNNISTYS_S


async def test_castilla_soineen_liitos_on_uusi_kaynnistys(vahti):
    vahti.hass.services.async_register("media_player", "play_media", lambda _c: None)
    await kutsu(vahti, "play_media", TV)
    vahti.aika += 12
    vahti.havainto(TV, muualla=True)
    await kutsu(vahti, "join", SAUNA, TV, s=2)
    vahti.aika += 23
    assert TV not in vahti.peruttavat(), "Sendspin ei ollut käynnistymässä ennen liitosta"


@pytest.mark.parametrize("kysely", [None, 2])
async def test_pysaytys_ennen_ensimmaista_kyselya_pitaa_ajan(vahti, kysely):
    """🔴 Soita 0 s, pysäytä 1 s, soita 10 s: Sendspiniä ei ehditty nähdä. Myös liian varhainen «ei Sendspiniä» jätetään uskomatta."""
    vahti.hass.services.async_register("media_player", "play_media", lambda _c: None)
    await kutsu(vahti, "play_media", TV)
    if kysely:
        vahti.aika += kysely
        vahti.havainto(TV, muualla=True)
    await kutsu(vahti, "media_pause", TV, s=1)
    vahti.odotukset.clear()
    await kutsu(vahti, "play_media", TV, s=7)
    assert vahti.v._kaynnistys[TV] == 1000.0 and vahti.odotukset == [24 - (8 + (kysely or 0))]


async def test_pysaytetyn_tila_ei_kerro_kaynnistyksesta(koti, monkeypatch):
    from custom_components.klevra import yhdessa
    monkeypatch.setattr(R, "SEURANTA_S", 0)
    monkeypatch.setattr(yhdessa, "VAHTI_S", 24)

    async def tila(self):
        koti.aika += 12
        return set(), set()
    monkeypatch.setattr(yhdessa.Yhdessa, "sendspin_tila", tila)
    monkeypatch.setattr(koti.v, "_vahdi_kaynnistys", lambda _s: asyncio.sleep(0))
    koti.v._komento("media_player", "join", {"entity_id": SAUNA, "group_members": [TV, MAKKARI]})
    koti.v._uusiksi.add(TV)
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert TV not in koti.v._muualla and MAKKARI in koti.v._muualla


async def test_huone_kohteena_koskee_kaikkia(vahti):
    for e in (TV, MAKKARI, SAUNA):
        vahti.hass.states.async_set(e, "idle", {})
    vahti.v._komento("media_player", "play_media", {"area_id": "olohuone"})
    assert set(vahti.v._kaynnistys) == {TV, MAKKARI, SAUNA}


async def test_sendspinin_tilan_seuranta(koti, monkeypatch):
    from custom_components.klevra import yhdessa
    monkeypatch.setattr(R, "SEURANTA_S", 0)
    monkeypatch.setattr(yhdessa, "VAHTI_S", 24)
    vastaukset = [({TV, MAKKARI}, set()), ({TV, MAKKARI}, {MAKKARI}), yhdessa.YhdessaVirhe("ma_ei_vastaa")]

    async def tila(self):
        koti.aika += 8
        v = vastaukset.pop(0)
        if isinstance(v, Exception):
            raise v
        return v
    monkeypatch.setattr(yhdessa.Yhdessa, "sendspin_tila", tila)
    monkeypatch.setattr(koti.v, "_vahdi_kaynnistys", lambda _s: asyncio.sleep(0))
    await kutsu(koti, "join", SAUNA, TV, MAKKARI)
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert vastaukset == [] and koti.v._seuranta is False
    assert koti.v._kesken(TV) and not koti.v._kesken(MAKKARI)


async def test_vain_kaynnistava_komento_vahditaan(vahti):
    await kutsu(vahti, "media_pause", TV)
    await vahti.hass.services.async_call("media_player", "volume_set", {"entity_id": TV, "volume_level": 0.3}, blocking=True)
    vahti.aika += 24
    assert vahti.odotukset == [] and vahti.peruttavat() == set(), "tuntematonta käynnistystä ei peruta"
    await kutsu(vahti, "join", SAUNA, TV)
    vahti.v.pudonneet[TV] = vahti.aika
    vahti.aika += 24
    assert vahti.peruttavat() == {SAUNA}, "itse lähtenyt televisio jätetään rauhaan"


async def test_vastaamaton_liitos_perutaan(koti, monkeypatch):
    from custom_components.klevra import yhdessa

    async def vahdi(self, saa, _kesken):
        return [e for e in (TV, MAKKARI) if saa(e)]
    monkeypatch.setattr(yhdessa.Yhdessa, "vahdi", vahdi)
    await kutsu(koti, "join", SAUNA, TV)
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert TV not in koti.v._kaynnistys, "peruttu käynnistys on ohi"
    assert TV in koti.v.pudonneet and MAKKARI not in koti.v.pudonneet


@pytest.mark.parametrize("kiinni,liitetaan", [(set(), [TV, MAKKARI]), ({TV}, [MAKKARI]), ({TV, MAKKARI}, None), ({SAUNA}, None)])
async def test_kiinni_olevaa_televisiota_ei_liiteta(koti, monkeypatch, kiinni, liitetaan):
    from custom_components.klevra import Klevrasilta, soittovuoro, yhdessa

    async def nukkuvat(self, eidt):
        assert set(eidt) == {SAUNA, TV, MAKKARI}
        return kiinni
    monkeypatch.setattr(yhdessa.Yhdessa, "nukkuvat", nukkuvat)
    heti = []

    async def laheta(eidt):
        heti.append(eidt)
    s = types.SimpleNamespace(hass=koti.hass, suodatin=False, laheta_heti=laheta)
    await Klevrasilta._aja_komento(s, {"id": 7, "palvelu": "media_player.join", "entiteetti": SAUNA, "tiedot": {"group_members": [TV, MAKKARI]}})
    await koti.hass.async_block_till_done()
    if liitetaan:
        assert [(p, d["group_members"]) for p, d in koti.kutsut] == [("join", liitetaan)]
    else:
        t = soittovuoro.hae(koti.hass).tulokset[-1]
        assert koti.kutsut == [] and (t["komento"], t["tila"], t["syy"]) == (7, "virhe", "tv_kiinni")
