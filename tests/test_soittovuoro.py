"""🎵 Spotify soi vain yhdessä huoneessa kerrallaan (soittovuoro.py). Virheen lause, jonot ja soittimet ovat samaa muotoa kuin
Home Assistant 2026.12.3 + Music Assistant 2.11.2 antoivat 27.12.2026."""
import asyncio
import sys
import types

import pytest

from test_silta import _lataa

SV = _lataa("soittovuoro")

N = types.SimpleNamespace
OLO, KEI, MAK = "media_player.olohuone", "media_player.keittio", "media_player.makuuhuone"
LISTA = {"media_content_id": "spotify://playlist/listaB0000000001", "media_content_type": "playlist", "enqueue": "replace"}
LAUSE = "Spotify is already playing on {}"
OSAT = {"entity_id": KEI, "source_player": OLO, "auto_play": True}


class MaVirhe(Exception):
    def __init__(self, koodi):
        super().__init__("x")
        self.error_code = koodi


def ha_virhe(koodi=29, nimi="Olohuone", teksti=None):
    e = Exception(teksti or LAUSE.format(nimi))
    e.__cause__ = MaVirhe(koodi)
    return e


def jono(tunnus, nimi, lahde="spotify--abc"):
    return N(queue_id=tunnus, display_name=nimi, current_item=N(streamdetails=N(provider=lahde)) if lahde else None)


def soitin(tunnus, nimi, lahde=None, tila="playing", synced=None):
    return N(player_id=tunnus, name=nimi, active_source=lahde or tunnus, synced_to=synced, active_group=None, playback_state=tila)


@pytest.fixture
def koti(monkeypatch):
    for nimi, sisus in {"homeassistant": {}, "homeassistant.core": {"callback": lambda f: f}, "homeassistant.helpers": {}}.items():
        m = types.ModuleType(nimi)
        m.__dict__.update(sisus)
        monkeypatch.setitem(sys.modules, nimi, m)
    rek = {e: N(entity_id=e, unique_id=t, platform="music_assistant", domain="media_player", config_entry_id="ma") for e, t in ((OLO, "olo"), (KEI, "kei"), (MAK, "mak"))}
    sys.modules["homeassistant.helpers"].entity_registry = N(async_get=lambda _h: N(entities=rek))
    k = N(rek=rek, komennot=[], kuuntelijat=[], ryhmat={}, kutsut=[], virheet=[], ilmoitukset=0, jaettu=lambda _e: True)
    k.mass = N(player_queues=[jono("olo", "Olohuone"), jono("kei", "Keittiö", None), jono("mak", "Makuuhuone", None)],
               players=[soitin("olo", "Olohuone"), soitin("kei", "Keittiö", tila="idle"), soitin("mak", "Makuuhuone", tila="idle")],
               providers=[N(instance_id="spotify--abc", domain="spotify", name="Spotify"), N(instance_id="spotify--toinen", domain="spotify", name="Spotify 2"),
                          N(instance_id="filesystem", domain="filesystem", name="Levy")])

    async def komento(nimi, **t):
        k.komennot.append((nimi, t))
    k.mass.send_command = komento
    k.hass = N(data={}, bus=N(async_listen=lambda _n, f: k.kuuntelijat.append(f) or (lambda: None)),
               states=N(get=lambda e: N(state="playing", attributes={"group_members": k.ryhmat.get(e, [e])})),
               config_entries=N(async_get_entry=lambda _i: N(runtime_data=N(mass=k.mass))))
    k.s = SV.hae(k.hass)
    k.tapahtuma = lambda domain, palvelu, **t: [f(N(data={"domain": domain, "service": palvelu, "service_data": t})) for f in k.kuuntelijat]

    async def laheta(d):
        k.kutsut.append(d)
        k.tapahtuma("media_player" if "media_content_id" in d else "music_assistant", "play_media" if "media_content_id" in d else "transfer_queue", **d)
        v = k.virheet.pop(0) if k.virheet else None
        if callable(v):
            v = v()
        if v is not None:
            raise v

    def ilmoita():
        k.ilmoitukset += 1

    def soita(eid=KEI, tiedot=None, ika_s=0, **m):
        async def aja():
            try:
                return await k.s.soita(eid, {**LISTA, "entity_id": eid, **(tiedot or {})}, laheta, k.jaettu, ika_s=ika_s, tunnus="7", ilmoita=ilmoita, **m)
            except Exception as e:  # noqa: BLE001
                return e
        return asyncio.run(aja())
    k.soita = soita
    k.siirra = lambda eid=KEI, tiedot=OSAT: asyncio.run(k.s.siirra(eid, tiedot, laheta, k.jaettu, tunnus="8", ilmoita=ilmoita))
    k.tulos = lambda: k.s.kuvaus()[0]
    return k


PYSAYTYS = [("player_queues/stop", {"queue_id": "olo"})]


def test_onnistunut_soitto_ei_pysayta_mitaan(koti):
    koti.soita()
    assert koti.tulos() == {"komento": "7", "entiteetti": KEI, "kohde": KEI, "tila": "ok", "koodi": None, "syy": None, "siirretty_pois": None, "ika_s": 0}
    assert koti.komennot == [] and len(koti.kutsut) == 1 and koti.ilmoitukset == 1


def test_virhe_29_siirtaa_musiikin(koti):
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert koti.komennot == PYSAYTYS and len(koti.kutsut) == 2
    assert (koti.tulos()["tila"], koti.tulos()["siirretty_pois"]) == ("ok", OLO)


def test_vain_yksi_uusinta(koti):
    koti.virheet = [ha_virhe(), ha_virhe(), ha_virhe()]
    assert isinstance(koti.soita(), Exception)
    assert len(koti.kutsut) == 2 and len(koti.komennot) == 1
    # Musiikki pysähtyi jo olohuoneesta: se kerrotaan, vaikka uusi ei alkanut
    assert (koti.tulos()["tila"], koti.tulos()["koodi"], koti.tulos()["siirretty_pois"]) == ("virhe", 29, OLO)


@pytest.mark.parametrize("koodi", [2, 7, 8, 10, None])
def test_muu_virhe_ei_pysayta(koti, koodi):
    koti.virheet = [ha_virhe(koodi)]
    koti.soita()
    assert koti.komennot == [] and len(koti.kutsut) == 1
    assert (koti.tulos()["tila"], koti.tulos()["koodi"], koti.tulos()["siirretty_pois"]) == ("virhe", koodi, None)


@pytest.mark.parametrize("ika", [16, -1, None, True, "0"])
def test_vain_tuore_kayttajan_pyynto(koti, ika):
    koti.virheet = [ha_virhe()]
    koti.soita(ika_s=ika)
    assert koti.komennot == [] and koti.tulos()["koodi"] == 29


@pytest.mark.parametrize("enqueue", ["next", "add"])
def test_jonoon_lisays_ei_pysayta(koti, enqueue):
    koti.virheet = [ha_virhe()]
    koti.soita(tiedot={"enqueue": enqueue})
    assert koti.komennot == []


@pytest.mark.parametrize("tapahtuma, pysayttaa", [
    (("media_player", "media_pause", {"entity_id": KEI}), False), (("media_player", "play_media", {"entity_id": MAK, "media_content_id": "x"}), False),
    (("media_player", "volume_set", {"entity_id": KEI}), True), (("light", "turn_on", {"entity_id": "light.x"}), True), (("music_assistant", "get_queue", {"entity_id": KEI}), True)])
def test_uudempi_komento_voittaa(koti, tapahtuma, pysayttaa):
    def virhe():
        koti.tapahtuma(tapahtuma[0], tapahtuma[1], **tapahtuma[2])
        return ha_virhe()
    koti.virheet = [virhe]
    koti.soita()
    assert bool(koti.komennot) is pysayttaa


def test_komento_pysaytyksen_aikana_estaa_uusinnan(koti):
    async def komento(nimi, **t):
        koti.komennot.append((nimi, t))
        koti.tapahtuma("media_player", "media_stop", entity_id=KEI)
    koti.mass.send_command = komento
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert len(koti.kutsut) == 1 and koti.tulos()["tila"] == "virhe" and koti.tulos()["siirretty_pois"] == OLO


def test_ei_palohalytyksen_aikana(koti):
    koti.hass.data["klevra_paloturva"] = N(p=N(aktiivinen=True))
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert koti.komennot == []
    assert koti.siirra()["syy"] == "palohalytys" and koti.kutsut == []      # tavallinenkaan soitto ei lähde
    koti.hass.data["klevra_paloturva"] = N()          # tila epäselvä
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert koti.komennot == []
    koti.hass.data["klevra_paloturva"] = N(p=N(aktiivinen=False))
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert koti.komennot == PYSAYTYS


@pytest.mark.parametrize("domain, palvelu, tiedot, on", [
    ("tts", "speak", {"message": "x"}, True), ("tts", "cloud_say", {}, True), ("music_assistant", "play_announcement", {"url": "x"}, True),
    ("media_player", "play_media", {"announce": True, "media_content_id": "http://x/a.mp3"}, True), ("media_player", "play_media", {"media": {"media_content_id": "media-source://tts/x"}}, True),
    ("media_player", "play_media", {"media_content_id": "spotify://x"}, False), ("tts", "clear_cache", {}, False), ("light", "turn_on", {}, False)])
def test_ei_kuulutuksen_aikana(koti, domain, palvelu, tiedot, on):
    assert SV.on_kuulutus(domain, palvelu, tiedot) is on
    koti.tapahtuma(domain, palvelu, **tiedot)
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert bool(koti.komennot) is not on
    koti.s._kuulutus -= SV.KUULUTUS_S + 1
    koti.komennot.clear()
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert koti.komennot == PYSAYTYS


def test_pitavan_jono_vain_yksiselitteinen(koti):
    m = koti.mass
    j = lambda teksti=LAUSE.format("Olohuone"), kohde="kei": SV.pitavan_jono(m, teksti, kohde)  # noqa: E731
    assert j() == "olo" and j(LAUSE.format("Olohuone") + ". Stop playback there first.") == "olo"
    assert j(kohde="olo") is None                                    # oma jono
    assert j(LAUSE.format("Niko iPhone")) is None and j("muu lause") is None and j(None) is None
    assert j("Spotify 2 is already playing on Olohuone") is None     # toinen tili
    m.player_queues[0].current_item.streamdetails.provider = "filesystem"
    assert j() is None and j("Levy is already playing on Olohuone") is None   # soi muusta lähteestä kuin Spotifysta
    m.player_queues[0].current_item = None
    assert j() is None
    m.player_queues[0] = jono("olo", "Olohuone")
    m.players[0].active_source = "tv"
    assert j() is None                                               # soittimessa on televisio
    m.players[0].synced_to = "kei"
    assert j() == "olo"                                              # jäsenenä toisen ryhmässä: jono pitää yhä virtaa
    m.players[0] = soitin("olo", "Toinen nimi")
    assert j() is None                                               # jonon ja soittimen tunnus ei täsmää
    m.players[0] = soitin("olo", "Olohuone")
    m.player_queues.append(jono("olo2", "Olohuone"))
    assert j() is None                                               # kaksi samannimistä


def test_jakamatonta_tai_suojattua_ei_pysayteta(koti):
    koti.jaettu = lambda e: e != OLO
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert koti.komennot == [] and koti.tulos()["siirretty_pois"] is None
    koti.jaettu = lambda _e: True
    SUOJATUT_AVAIN = _lataa("suojatut").SUOJATUT_AVAIN
    koti.hass.data[SUOJATUT_AVAIN] = N(estetty=lambda e, p: (e, p) == (OLO, "media_stop"))
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert koti.komennot == [] and koti.siirra()["syy"] == "laite_suojattu"


def test_jasenen_soitto_johtajalle(koti):
    koti.ryhmat = {OLO: [OLO, KEI], KEI: [OLO, KEI]}
    koti.soita()
    assert koti.kutsut[0]["entity_id"] == OLO and (koti.tulos()["entiteetti"], koti.tulos()["kohde"]) == (KEI, OLO)
    koti.jaettu = lambda e: e != OLO
    koti.soita()
    assert koti.kutsut[1]["entity_id"] == KEI
    koti.jaettu = lambda _e: True
    koti.rek[OLO].platform = "sonos"
    koti.soita()
    assert koti.kutsut[2]["entity_id"] == KEI


def test_sama_ryhma_ei_ole_siirto(koti):
    """Olohuone pitää virtaa, mutta soi jo keittiön ryhmässä: musiikki ei siirtynyt sieltä pois."""
    koti.ryhmat = {KEI: [KEI, OLO], OLO: [KEI, OLO]}
    koti.mass.players[0].synced_to = "kei"
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert koti.komennot == PYSAYTYS and (koti.tulos()["tila"], koti.tulos()["siirretty_pois"]) == ("ok", None)


def test_vastaamaton_ei_jumita(koti, monkeypatch):
    monkeypatch.setattr(SV, "ODOTUS_S", .02)
    monkeypatch.setattr(SV, "KATTO_S", .06)
    tilat = []

    async def ikuinen(_d):
        await asyncio.sleep(60)

    async def aja():
        with pytest.raises(TimeoutError):
            await koti.s.soita(KEI, dict(LISTA), ikuinen, koti.jaettu, ika_s=0, ilmoita=lambda: tilat.append(koti.tulos()["tila"]))
    asyncio.run(aja())
    assert tilat == ["kesken", "virhe"] and koti.tulos()["koodi"] is None and koti.komennot == []


def test_siirto(koti):
    r = koti.siirra()
    assert koti.kutsut == [{"entity_id": KEI, "source_player": OLO, "auto_play": True}] and koti.komennot == []
    assert (r["tila"], r["siirretty_pois"], r["komento"]) == ("ok", OLO, "8") and "_aika" not in koti.tulos()
    koti.ryhmat = {MAK: [KEI, MAK], KEI: [KEI, MAK]}
    koti.siirra(MAK)
    assert koti.kutsut[1]["entity_id"] == KEI                         # jäsenelle siirretty menee johtajalle


@pytest.mark.parametrize("tiedot", [{}, {"source_player": OLO}, {**OSAT, "auto_play": False}, {**OSAT, "username": "x"}, {**OSAT, "source_player": "media_player.muu"}, {**OSAT, "source_player": None}])
def test_siirron_kentat(koti, tiedot):
    assert koti.siirra(tiedot=tiedot)["syy"] == "siirto_ei_kelpaa" and koti.kutsut == []


def test_siirto_vain_jaettujen_ja_saman_music_assistantin_valilla(koti):
    assert koti.siirra(OLO)["syy"] == "sama_ryhma"
    koti.jaettu = lambda e: e != OLO
    assert koti.siirra()["syy"] == "siirto_ei_kelpaa"
    koti.jaettu = lambda _e: True
    koti.rek[OLO].config_entry_id = "toinen"
    assert koti.siirra()["syy"] == "siirto_ei_kelpaa" and koti.kutsut == [] and koti.ilmoitukset == 3


@pytest.mark.parametrize("mika", ["palo", "kuulutus"])
def test_halytys_tai_kuulutus_pysaytyksen_aikana_estaa_uusinnan(koti, mika):
    """Pysäytys voi kestää, ja sinä aikana alkanut palohälytys tai kuulutus ei saa jäädä musiikin alle."""
    async def komento(nimi, **t):
        koti.komennot.append(nimi)
        if mika == "palo":
            koti.hass.data["klevra_paloturva"] = N(p=N(aktiivinen=True))
        else:
            koti.tapahtuma("tts", "speak")
    koti.mass.send_command = komento
    koti.virheet = [ha_virhe()]
    koti.soita()
    assert koti.komennot == ["player_queues/stop"] and len(koti.kutsut) == 1


def test_siirto_ei_katkaise_kuulutusta(koti):
    koti.tapahtuma("tts", "speak")
    assert koti.siirra()["syy"] == "kuulutus_kesken" and koti.kutsut == []
    koti.s._kuulutus -= SV.KUULUTUS_S + 1
    assert koti.siirra()["tila"] == "ok"


def test_vanhentunut_siirto_ei_vaihda_huonetta(koti):
    async def aja(ika):
        async def laheta(d):
            koti.kutsut.append(d)
        return await koti.s.siirra(KEI, OSAT, laheta, koti.jaettu, ika_s=ika)
    assert asyncio.run(aja(SV.JUURI_S + 1))["syy"] == "pyynto_vanhentunut" and koti.kutsut == []
    assert asyncio.run(aja(2))["tila"] == "ok"


def test_tulos_vanhenee(koti):
    koti.soita()
    koti.s.tulokset[0]["_aika"] -= SV.MUISTI_S + 1
    assert koti.s.kuvaus() == []


# ── Kappaleen valinta listalta ja jonosta (Niko 27.12.2026 klo 15.25) ──
@pytest.mark.parametrize("lisa, ulos", [
    ({"aloita": "spotify://track/listaBkpl00003xx"}, {"start_item": "listaBkpl00003xx"}), ({"aloita": "spotify:track:listaBkpl00003xx", "sekoita": False}, {"start_item": "listaBkpl00003xx", "shuffle": False}),
    ({"aloita": "library://track/12", "sekoita": True}, {"start_item": "library://track/12", "shuffle": True}), ({"sekoita": True}, {"shuffle": True}),
    ({"aloita": "library://track/12", "media_content_id": "library://album/3", "media_content_type": "album", "enqueue": "play"}, {"start_item": "library://track/12", "media_id": "library://album/3", "enqueue": "play"}),
    ({}, None), ({"aloita": "spotify://album/listaBkpl00003xx"}, None), ({"aloita": "http://x/a.mp3"}, None), ({"aloita": 5}, None), ({"sekoita": "joo"}, None), ({"sekoita": 1}, None),
    ({"aloita": "library://track/12", "enqueue": "add"}, None), ({"aloita": "library://track/12", "media_content_id": "spotify://track/listaBkpl00003xx", "media_content_type": "track"}, None),
    ({"sekoita": True, "media_content_id": "http://x/a.mp3"}, None), ({"sekoita": True, "username": "x"}, None)])
def test_valinta_listalta(lisa, ulos):
    assert SV.valinta(SV.LISTASTA, {"entity_id": KEI, **LISTA, **lisa}) == (ulos and {"media_id": LISTA["media_content_id"], "enqueue": "replace", **ulos})


@pytest.mark.parametrize("tiedot, ok", [({"tunnus": "66e8c210b041431a9dd6104ced500775"}, True), ({"tunnus": "x", "entity_id": KEI}, True), ({}, False), ({"tunnus": 5}, False), ({"tunnus": "a b"}, False),
                                        ({"tunnus": ""}, False), ({"tunnus": "x", "queue_id": "olo"}, False)])
def test_valinta_jonosta(tiedot, ok):
    assert (SV.valinta(SV.JONOSTA, tiedot) == {"tunnus": tiedot.get("tunnus")}) is ok


def test_jonosta_johtajan_jonoon(koti):
    kysytyt = []

    async def palvelu(domain, nimi, d, blocking, return_response):
        kysytyt.append((domain, nimi, d["entity_id"], blocking, return_response))
        return {OLO: {"queue_id": "olo", "items": 7}}
    koti.hass.services = N(async_call=palvelu)
    koti.ryhmat = {KEI: [OLO, KEI], OLO: [OLO, KEI]}
    asyncio.run(koti.s.soita(KEI, {"tunnus": "abc"}, koti.s.jonosta, koti.jaettu, ika_s=0, tunnus="9", valittu=True))
    assert kysytyt == [("music_assistant", "get_queue", OLO, True, True)] and koti.komennot == [("player_queues/play_index", {"queue_id": "olo", "index": "abc"})]
    assert (koti.tulos()["tila"], koti.tulos()["kohde"], koti.tulos()["komento"]) == ("ok", OLO, "9")


VALITTU = {"valittu": True}


def test_valinta_siirtaa_spotifyn_kuten_soitto(koti):
    koti.virheet = [ha_virhe()]
    koti.soita(**VALITTU)
    assert koti.komennot == PYSAYTYS and len(koti.kutsut) == 2 and koti.tulos()["siirretty_pois"] == OLO


def test_valinta_ei_palohalytyksen_aikana_eika_vanhentuneena(koti):
    koti.soita(ika_s=16, **VALITTU)
    assert koti.tulos()["syy"] == "pyynto_vanhentunut" and koti.kutsut == [] and koti.ilmoitukset == 1
    koti.hass.data["klevra_paloturva"] = N(p=N(aktiivinen=["x"]))
    koti.soita(**VALITTU)
    assert (koti.tulos()["tila"], koti.tulos()["syy"]) == ("virhe", "palohalytys") and koti.kutsut == []
    del koti.hass.data["klevra_paloturva"]
    koti.s._suojattu = lambda eid: "laite_suojattu" if eid == KEI else None
    koti.soita(**VALITTU)
    assert koti.tulos()["syy"] == "laite_suojattu" and koti.kutsut == []


def test_valinta_ei_katkaise_kuulutusta(koti):
    koti.tapahtuma("tts", "speak")
    koti.soita(**VALITTU)
    assert (koti.tulos()["tila"], koti.tulos()["syy"]) == ("virhe", "kuulutus_kesken") and koti.kutsut == [] and koti.komennot == []
    koti.s._kuulutus -= SV.KUULUTUS_S + 1
    koti.soita(**VALITTU)
    assert koti.tulos()["tila"] == "ok" and len(koti.kutsut) == 1


@pytest.mark.parametrize("palvelu, eid, uusii", [("media_next_track", KEI, True), ("media_previous_track", [KEI], True), ("media_next_track", OLO, False), ("media_next_track", [KEI, OLO], False), ("media_pause", KEI, False)])
def test_seuraava_ei_peru_alkavaa_soittoa(koti, palvelu, eid, uusii):
    def virhe():
        koti.tapahtuma("media_player", palvelu, entity_id=eid)
        return ha_virhe()
    koti.virheet = [virhe]
    koti.soita()
    assert (len(koti.kutsut), koti.komennot) == ((2, PYSAYTYS) if uusii else (1, []))


def test_seuraava_jasenesta_ei_peru_johtajan_soittoa(koti):
    koti.ryhmat = {KEI: [MAK, KEI], MAK: [MAK, KEI]}

    def virhe():
        koti.tapahtuma("media_player", "media_next_track", entity_id=KEI)
        return ha_virhe()
    koti.virheet = [virhe]
    koti.soita()
    assert len(koti.kutsut) == 2 and koti.kutsut[1]["entity_id"] == MAK


@pytest.mark.parametrize("tauko, komentoja", [(False, 2), (True, 1)])
def test_tauko_jonosta_valinnan_aikana_voittaa(koti, tauko, komentoja):
    lahetetty = []

    async def laheta(d):
        lahetetty.append(d)
        if len(lahetetty) == 1:
            if tauko:
                koti.tapahtuma("media_player", "media_pause", entity_id=KEI)
            raise ha_virhe()

    async def aja():
        try:
            await koti.s.soita(KEI, {"tunnus": "abc"}, laheta, koti.jaettu, ika_s=0, valittu=True)
        except Exception:  # noqa: BLE001
            pass
    asyncio.run(aja())
    assert len(lahetetty) == komentoja and bool(koti.komennot) is not tauko


# ── Home Assistant, joka ei tunne kenttiä start_item ja shuffle ──
@pytest.mark.parametrize("tuntee, lisa, ulos", [
    ({"start_item", "shuffle"}, {"start_item": "x", "shuffle": False}, ({"start_item": "x", "shuffle": False}, False)), (set(), {"shuffle": False}, ({}, True)),
    (set(), {"start_item": "x"}, None), (set(), {"start_item": "x", "shuffle": False}, None), (set(), {"shuffle": True}, None),
    ({"start_item"}, {"start_item": "x", "shuffle": False}, ({"start_item": "x"}, True)), ({"start_item"}, {"start_item": "x", "shuffle": True}, None),
    ({"shuffle"}, {"start_item": "x", "shuffle": False}, None), (None, {"start_item": "x"}, ({"start_item": "x"}, False))])
def test_vanhan_home_assistantin_kentat(koti, tuntee, lisa, ulos):
    d = {"entity_id": KEI, "media_id": "spotify://playlist/x", "enqueue": "replace"}

    def kaava(x):
        if set(x) - set(d) - tuntee:
            raise ValueError("extra keys not allowed")
    koti.hass.services = N(async_services_for_domain=lambda _d: {} if tuntee is None else {"play_media": N(schema=kaava)})
    assert koti.s.sovita({**d, **lisa}) == (ulos and ({**d, **ulos[0]}, ulos[1]))


def test_muu_tarkistuksen_virhe_ei_ole_vanha_home_assistant(koti):
    def kaava(_x):
        raise ValueError("not a valid value for dictionary value @ data['enqueue']")
    koti.hass.services = N(async_services_for_domain=lambda _d: {"play_media": N(schema=kaava)})
    d = {"entity_id": KEI, "media_id": "x", "start_item": "y"}
    assert koti.s.sovita(d) == (d, False)
