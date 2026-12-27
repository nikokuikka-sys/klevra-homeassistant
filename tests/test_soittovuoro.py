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
               states=N(get=lambda e: N(attributes={"group_members": k.ryhmat.get(e, [e])})),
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
    assert koti.siirra()["syy"] == "palohalytys" and len(koti.kutsut) == 1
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
