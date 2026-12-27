"""🔊 «Soi yhdessä muiden kanssa» aidolla Home Assistantilla. Music Assistantin vastaukset ovat samaa muotoa kuin oikean 2.11.2:n (koe 27.12.2026)."""
import asyncio
import json
import types

import pytest
from conftest import UUSI
from homeassistant.core import ServiceCall
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import hallinta, yhdessa as Y

UUID, MAC = "3fa1c2d4-2222-4333-8444-5555aaaa0002", "02:00:00:00:00:02"
KOE_RAJA_S = Y.KOE_RAJA_S
PID, SPB = "plkoe1", "spb_020000000002"
KYTKIN, VIIVE = f"{SPB}||protocol||enabled", f"{SPB}||protocol||sendspin_static_delay"


class InvalidCommand(Exception):
    error_code = 12


class MaVirhe(Exception):
    error_code = 999


class Mass:
    """Music Assistant 2.11: laite vastaa kokeessa `laite`-tavalla (ok, ei_tue, vaiti)."""

    def __init__(self):
        self.laite, self.paalla, self.ulostulo, self.kutsut, self.istunto = "ok", None, True, [], False
        self.viive, self.vanha, self.poikki, self.hylkaa, self.tila = 130, False, False, 0, {"playback_state": "idle", "volume_muted": False, "volume_level": 40}
        self.kaynnissa, self.hidas = asyncio.Event(), None

    def soittimet(self):
        u = [{"output_protocol_id": UUID, "protocol_domain": "chromecast", "derived_from": None, "available": True}]
        if self.ulostulo:
            u.append({"output_protocol_id": SPB, "protocol_domain": "sendspin", "derived_from": UUID, "available": self.paalla is True})
        return [{"player_id": PID, "type": "player", "name": "Boksi", "available": True, "output_protocols": u, "group_members": [], "synced_to": None,
                 "device_info": {"identifiers": {"mac_address": MAC, "cast_uuid": UUID}}, **self.tila},
                {"player_id": "klevra1", "type": "player", "name": "Sauna", "available": True, "device_info": {"identifiers": {}}, "playback_state": "idle",
                 "output_protocols": [{"output_protocol_id": "klevra1", "protocol_domain": "sendspin", "derived_from": None}]}]

    def yhteydessa(self):
        return self.istunto and self.paalla is True and self.laite == "ok"

    async def send_command(self, komento, **t):
        self.kutsut.append((komento, t))
        if self.poikki:
            raise ConnectionError("Boksi")
        if komento == "players/all":
            return self.soittimet()
        if komento == "players/cmd/volume_mute":
            return None
        if komento == "config/players/get":
            r = [{"key": "flow_mode", "value": None, "default_value": False}]
            if t["player_id"] == PID and self.ulostulo:
                r += [{"key": KYTKIN, "value": self.paalla, "default_value": False}, {"key": f"{SPB}||protocol||sendspin_cast_experimental", "value": None, "default_value": None}]
                if self.yhteydessa():
                    r.append({"key": VIIVE, "value": self.viive, "default_value": 130})
            return {"values": {x["key"]: x for x in r}}
        if komento == "config/players/save":
            if self.hylkaa:
                self.hylkaa -= 1
                raise MaVirhe("Boksi")
            v = t["values"]
            self.paalla, self.viive = v.get(KYTKIN, self.paalla), v.get(VIIVE, self.viive)
            return {}
        if self.vanha:
            raise InvalidCommand(komento)
        if komento == "sendspin/calibration/eligible_players":
            return [{"player_id": PID, "adjustable": self.yhteydessa()}] if self.ulostulo and self.paalla else []
        if komento == "sendspin/calibration/start_session":
            self.istunto = True
            self.kaynnissa.set()
            if self.laite == "ei_tue":
                self.ulostulo = False
            if self.hidas:
                await self.hidas.wait()
                self.istunto = True
            return {}
        if komento == "sendspin/calibration/stop_session":
            self.istunto = False
            return None
        raise AssertionError(komento)

    def nimet(self):
        return [k for k, _ in self.kutsut]

    def tallennukset(self):
        return [t["values"] for k, t in self.kutsut if k == "config/players/save"]


@pytest.fixture
async def talo(hass, monkeypatch):
    monkeypatch.setattr(Y, "VALI_S", 0.01)
    monkeypatch.setattr(Y, "KOE_RAJA_S", 0.15)
    ma, cast = MockConfigEntry(domain="music_assistant"), MockConfigEntry(domain="cast")
    for e in (ma, cast):
        e.add_to_hass(hass)
    m = Mass()
    ma.runtime_data = types.SimpleNamespace(mass=m)
    r = er.async_get(hass)
    r.async_get_or_create("media_player", "music_assistant", PID, suggested_object_id="boksi", config_entry=ma)
    r.async_get_or_create("media_player", "music_assistant", "klevra1", suggested_object_id="sauna", config_entry=ma)
    r.async_get_or_create("media_player", "cast", UUID, suggested_object_id="tv", config_entry=cast)
    pois = []

    async def sammuta(c: ServiceCall):
        pois.append(c.data["entity_id"])
    hass.services.async_register("media_player", "turn_off", sammuta)
    h = hallinta.Hallinta.__new__(hallinta.Hallinta)
    h.hass, h.rajattu, h.jaettu = hass, None, None
    return types.SimpleNamespace(hass=hass, h=h, m=m, r=r, pois=pois, y=Y.hae(hass), ma=ma)


async def aja(t, toiminto, **tiedot):
    try:
        v = await getattr(t.h, "_" + toiminto)(tiedot)
    except hallinta.Hylatty as e:
        return False, {"syy": str(e), **e.tiedot}
    s = json.dumps(v)
    assert MAC not in s and UUID not in s and SPB not in s, "laitteen osoite ei kuulu vastaukseen"
    return True, v


async def kokeile(t, **lisa):
    ok, v = await aja(t, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=True, vahvistettu=True, **lisa)
    assert ok and v == {"aloitettu": True}, v
    await t.y._ajo
    return (await rivi(t))


async def rivi(t):
    v = (await aja(t, "kaiutin_yhdessa_tila"))[1]["yhdessa"]
    return v["soittimet"][0], v["tyo"]


async def test_vain_cast_soitin_nakyy_ja_luku_ei_muuta_mitaan(talo):
    ok, v = await aja(talo, "kaiutin_yhdessa_tila")
    assert ok and v["yhdessa"] == {"tyo": None, "soittimet": [{"media_player": "media_player.boksi", "nimi": "Boksi", "tila": "pois", "soi": False, "ryhmassa": False,
                                                              "viive_ms": None, "kaytossa": None, "sama_laite": ["media_player.tv"]}]}
    assert set(talo.m.nimet()) == {"players/all", "config/players/get"}


async def test_ei_ilman_vahvistusta_eika_muille_soittimille(talo):
    for tiedot, syy in (({"media_player": "media_player.boksi", "paalla": True}, "vahvista"), ({"media_player": "media_player.boksi", "vahvistettu": True}, "vaara_pyynto"),
                        ({"media_player": "media_player.tv", "paalla": True, "vahvistettu": True}, "ei_loydy"), ({"paalla": True, "vahvistettu": True}, "ei_loydy")):
        assert (await aja(talo, "kaiutin_yhdessa_aseta", **tiedot))[1]["syy"] == syy
    assert talo.m.kutsut == []
    ok, _ = await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.sauna", paalla=True, vahvistettu=True)
    await talo.y._ajo
    assert ok and talo.y.tyo["virhe"]["koodi"] == "ei_loydy" and talo.m.tallennukset() == [], "Klevran oma kaiutin ei ole Cast-soitin"


async def test_onnistunut_koe_jaa_paalle(talo):
    r, tyo = await kokeile(talo)
    assert r["tila"] == "paalla" and tyo == {"media_player": "media_player.boksi", "paalla": True, "tila": "valmis", "virhe": None}
    assert talo.m.tallennukset() == [{KYTKIN: True}] and not talo.m.istunto and talo.m.nimet().count("sendspin/calibration/stop_session") == 1
    assert dict(talo.m.kutsut)["sendspin/calibration/start_session"] == {"player_ids": [PID]}, "ei force-kenttää: soiva laite jää rauhaan"
    assert talo.y._muisti == {"kesken": {}, "ei_tue": []}
    # pois ilman vahvistusta ja koetta
    assert (await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=False))[0]
    await talo.y._ajo
    assert (await rivi(talo))[0]["tila"] == "pois" and talo.m.nimet().count("sendspin/calibration/start_session") == 1


async def test_vaiti_oleva_laite_palautetaan(talo):
    """MA:n istunto vastaa hyväksyvästi, vaikka laite ei koskaan yhdistänyt."""
    talo.m.laite = "vaiti"
    r, tyo = await kokeile(talo)
    assert tyo["tila"] == "virhe" and tyo["virhe"]["koodi"] == "ei_vastannut" and tyo["virhe"]["viesti"]
    assert r["tila"] == "pois" and talo.m.tallennukset() == [{KYTKIN: True}, {KYTKIN: False}] and not talo.m.istunto and talo.y._muisti["kesken"] == {}


async def test_jo_paalla_ollutta_ei_kokeilla(talo):
    """Ilman asetuksen palautusta MA:n oma 30 s odotus jatkuisi ja voisi merkitä laitteen pysyvästi sopimattomaksi."""
    talo.m.paalla, talo.m.laite = True, "vaiti"
    r, tyo = await kokeile(talo)
    assert tyo["tila"] == "valmis" and r["tila"] == "paalla" and talo.m.tallennukset() == [] and "sendspin/calibration/start_session" not in talo.m.nimet()


async def test_palautus_ennen_hitaan_aloituksen_odotusta(talo):
    """Hidas MA: aloitus ei ole vielä vastannut, kun Klevra luopuu. Asetus palautuu heti, ja istunto lopetetaan uudelleen aloituksen jälkeen."""
    talo.m.laite, talo.m.hidas = "vaiti", asyncio.Event()
    await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=True, vahvistettu=True)
    await talo.m.kaynnissa.wait()
    await asyncio.sleep(0.4)
    assert talo.m.paalla is False and not talo.y._ajo.done(), "palautus ei odota aloitusta"
    talo.m.hidas.set()
    await talo.y._ajo
    n = talo.m.nimet()
    assert not talo.m.istunto and n.count("sendspin/calibration/stop_session") == 2 and talo.y.tyo["virhe"]["koodi"] == "ei_vastannut"


async def test_ma_ehti_merkita_pysyvasti_ennen_palautusta(talo, monkeypatch):
    """Ei luvata uuden yrityksen onnistuvan, jos MA on jo poistanut vaihtoehdon."""
    talo.m.laite, oma = "vaiti", talo.m.send_command

    async def komento(k, **t):
        if k == "sendspin/calibration/stop_session":
            talo.m.ulostulo = False
        return await oma(k, **t)
    monkeypatch.setattr(talo.m, "send_command", komento)
    r, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == "ei_tue" and r["tila"] == "ei_tue" and talo.y._muisti["ei_tue"] == [PID]


async def test_laite_joka_ei_tue(talo):
    talo.m.laite = "ei_tue"
    r, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == "ei_tue" and r["tila"] == "ei_tue" and talo.y._muisti["kesken"] == {} and talo.y._muisti["ei_tue"] == [PID]
    assert "config/players/remove" not in talo.m.nimet(), "🔴 soitinta ei poisteta: entiteetti vaihtuisi"
    _, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == "ei_tue"
    talo.y._muisti["ei_tue"] = []
    assert (await rivi(talo))[0]["tila"] == "ei_tarjolla", "syy ei ole tiedossa, kun koetta ei ole tehty"


@pytest.mark.parametrize("tila,syy", [({"playback_state": "playing"}, "soi"), ({"playback_state": "paused"}, "soi"), ({"volume_muted": True}, "mykistetty"), ({"volume_level": 0}, "mykistetty")])
async def test_kayttoa_ei_keskeyteta(talo, tila, syy):
    talo.m.tila.update(tila)
    _, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == syy and talo.m.tallennukset() == [] and "sendspin/calibration/start_session" not in talo.m.nimet()


async def test_palohalytys_estaa_ja_keskeyttaa(talo):
    p = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen={"x": 1}))
    talo.hass.data["klevra_paloturva"] = p
    _, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == "palohalytys" and talo.m.tallennukset() == []
    p.p.aktiivinen, talo.m.laite, Y.KOE_RAJA_S = {}, "vaiti", 5
    await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=True, vahvistettu=True)
    await talo.m.kaynnissa.wait()
    p.p.aktiivinen = {"x": 1}
    await asyncio.wait_for(talo.y._ajo, 1)
    assert talo.y.tyo["virhe"]["koodi"] == "palohalytys" and not talo.m.istunto and talo.m.paalla is False, "mykistys pois heti"
    n = talo.m.nimet()
    assert n.index("players/cmd/volume_mute") < n.index("sendspin/calibration/stop_session"), "istunnon lopetus voi jonottaa 10 s"


async def test_yksi_koe_kerrallaan(talo):
    talo.m.laite = "vaiti"
    await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=True, vahvistettu=True)
    assert (await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=False))[1]["syy"] == "kaynnissa"
    await talo.m.kaynnissa.wait()
    r, tyo = await rivi(talo)
    assert tyo["tila"] == "kaynnissa" and r["tila"] == "paalla", "luku ei palauta asetusta kesken kokeen"
    await talo.y._ajo


async def test_kesken_jaanyt_koe_palautetaan_kaynnistyksen_jalkeen(talo):
    talo.m.laite = "vaiti"
    talo.m.hylkaa = 0
    await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=True, vahvistettu=True)
    await talo.m.kaynnissa.wait()
    talo.m.poikki = True                     # yhteys MA:han poikki: palautus ei onnistu
    await talo.y._ajo
    assert talo.y.tyo["virhe"]["koodi"] == "palautus_kesken" and talo.m.paalla is True
    talo.m.poikki = False
    uusi = Y.Yhdessa(talo.hass)              # Home Assistant käynnistyi uudelleen
    talo.hass.data[Y.AVAIN] = talo.y = uusi
    assert (await rivi(talo))[0]["tila"] == "pois" and talo.m.paalla is False and uusi._muisti["kesken"] == {}
    talo.m.paalla = True                     # käyttäjän oma kytkentä MA:ssa ei muutu
    assert (await rivi(talo))[0]["tila"] == "paalla"


async def test_vanha_ja_puuttuva_ma(talo):
    talo.m.vanha = True
    _, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == "ma_vanha" and talo.m.tallennukset() == []
    talo.m.poikki = True
    assert (await aja(talo, "kaiutin_yhdessa_tila"))[1]["syy"] == "ma_ei_vastaa"
    talo.ma.runtime_data = None
    assert (await aja(talo, "kaiutin_yhdessa_tila"))[1]["syy"] == "ma_puuttuu"


async def test_viive_vain_yhteydessa_ja_luettuna_takaisin(talo):
    v = {"media_player": "media_player.boksi", "viive_ms": 200}
    assert (await aja(talo, "kaiutin_yhdessa_viive", **v))[1]["syy"] == "ei_saadettavissa"
    talo.m.paalla = True
    assert (await aja(talo, "kaiutin_yhdessa_viive", **v))[1]["syy"] == "ei_saadettavissa", "vastaanotin ei ole yhteydessä"
    talo.m.paalla = talo.m.istunto = True
    assert (await rivi(talo))[0]["viive_ms"] == 130
    assert await aja(talo, "kaiutin_yhdessa_viive", **v) == (True, {"viive_ms": 200}) and talo.m.tallennukset() == [{VIIVE: 200}]
    for ms in (-1, 5001, True, "200", None):
        assert (await aja(talo, "kaiutin_yhdessa_viive", **{**v, "viive_ms": ms}))[1]["syy"] == "vaara_pyynto"


async def test_sovellus_suljetaan_vain_jos_se_on_kokeen_oma(talo):
    talo.hass.states.async_set("media_player.tv", "playing", {"app_id": "CA5E0001"})
    await kokeile(talo)
    assert talo.pois == [], "katsojan sovellusta ei suljeta"
    talo.hass.states.async_set("media_player.tv", "idle", {"app_id": Y.SENDSPIN_SOVELLUS})
    talo.m.paalla = False
    await kokeile(talo)
    assert talo.pois == ["media_player.tv"]


@pytest.mark.parametrize("tila,odotus", [("playing", True), ("on", True), ("off", False), ("idle", False), ("unavailable", None)])
async def test_television_katselu_nakyy_varoitusta_varten(talo, tila, odotus):
    talo.hass.states.async_set("media_player.tv", tila)
    assert (await rivi(talo))[0]["kaytossa"] is odotus


async def test_sama_laite_vain_tunnisteesta(talo):
    muu = MockConfigEntry(domain="androidtv_remote")
    muu.add_to_hass(talo.hass)
    d = dr.async_get(talo.hass)
    for nimi, mac in (("kauko", MAC), ("naapuri", "02:00:00:00:00:09")):
        l = d.async_get_or_create(config_entry_id=muu.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, mac)})
        talo.r.async_get_or_create("media_player", "androidtv_remote", nimi, suggested_object_id=nimi, original_name="Boksi", device_id=l.id, config_entry=muu)
    talo.r.async_get_or_create("media_player", "cast", "3fa1c2d4-9999-4333-8444-5555aaaa0002", suggested_object_id="toinen_tv")
    assert (await rivi(talo))[0]["sama_laite"] == ["media_player.kauko", "media_player.tv"]


async def test_lokiin_ei_laitteen_nimea(talo, caplog):
    talo.m.poikki = True
    await aja(talo, "kaiutin_yhdessa_tila")
    assert "ConnectionError" in caplog.text or caplog.text == ""
    assert "Boksi" not in caplog.text


def halyta(t, paalla=True):
    t.hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen={"x": 1} if paalla else {}))


async def test_palohalytyksessa_ei_kytketa_pois_eika_suljeta_sovellusta(talo):
    """Laitteessa voi soida hälytyksen kuulutus: asetus ja sovellus jätetään rauhaan."""
    talo.m.paalla = True
    talo.hass.states.async_set("media_player.tv", "idle", {"app_id": Y.SENDSPIN_SOVELLUS})
    halyta(talo)
    await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=False)
    await talo.y._ajo
    await talo.y._sulje_sovellus(talo.m.soittimet()[0])
    assert talo.y.tyo["virhe"]["koodi"] == "palohalytys" and talo.m.tallennukset() == [] and talo.pois == []
    halyta(talo, False)
    await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=False)
    await talo.y._ajo
    await talo.y._sulje_sovellus(talo.m.soittimet()[0])
    assert talo.y.tyo["tila"] == "valmis" and talo.m.paalla is False and talo.pois == ["media_player.tv"]


async def test_palautus_odottaa_kunnes_ma_loytaa_laitteen(talo, monkeypatch):
    """Sähkökatko kesken kokeen: MA käynnistyy hitaammin kuin Klevra eikä tunne laitetta vielä. Merkintä ei saa kadota."""
    await talo.y._lue()
    await talo.y._kirjaa(kesken={PID: KYTKIN})
    talo.m.paalla = True
    soittimet = talo.m.soittimet
    monkeypatch.setattr(talo.m, "soittimet", lambda: [])
    uusi = Y.Yhdessa(talo.hass)
    await uusi._lue()
    assert await uusi._palauta(PID, KYTKIN) is False and uusi._muisti["kesken"] == {PID: KYTKIN} and talo.m.paalla is True
    monkeypatch.setattr(talo.m, "soittimet", soittimet)
    assert await uusi._palauta(PID, KYTKIN) is True and uusi._muisti["kesken"] == {} and talo.m.paalla is False


async def test_kuulutus_kesken_koe_ei_ala(talo):
    from custom_components.klevra import soittovuoro
    soittovuoro.hae(talo.hass)
    talo.hass.services.async_register("tts", "speak", lambda _c: None)
    await talo.hass.services.async_call("tts", "speak", {"message": "Koe"}, blocking=True)
    _, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == "soi" and talo.m.tallennukset() == []


@pytest.mark.parametrize("rajattu", [True, False])
async def test_osin_jaettu_koti_ei_paase(talo, rajattu):
    talo.h.rajattu = lambda: rajattu
    for t in ("tila", "aseta", "viive"):
        ok, v = await aja(talo, "kaiutin_yhdessa_" + t)
        assert (v.get("syy") == "vain_omistaja") is rajattu
    assert bool(talo.m.kutsut) is not rajattu


async def test_kesken_jaanyt_palautuu_ilman_sivun_avaamista(talo, monkeypatch):
    await asyncio.wait_for(talo.y.kaynnistys(), 0.5)
    monkeypatch.setattr(Y, "KAYNNISTYS_VALI_S", 0.01)
    assert talo.m.kutsut == [], "ilman keskeneräistä Music Assistantia ei kysytä"
    await talo.y._kirjaa(kesken={PID: KYTKIN})
    talo.m.paalla, talo.m.poikki = True, True
    uusi = Y.Yhdessa(talo.hass)
    tyo = asyncio.ensure_future(uusi.kaynnistys())
    await asyncio.sleep(0.03)
    assert talo.m.paalla is True and not tyo.done(), "Music Assistant ei ole vielä käynnissä"
    halyta(talo)
    talo.m.poikki = False
    await asyncio.sleep(0.03)
    assert talo.m.paalla is True, "ei muutosta palohälytyksen aikana"
    halyta(talo, False)
    await asyncio.wait_for(tyo, 1)
    assert talo.m.paalla is False and uusi._muisti["kesken"] == {}


async def test_klevra_luopuu_selvasti_ennen_ma_n_rajaa():
    """MA:n rajalla laite merkitään pysyvästi sopimattomaksi. Lopetukselle ja palautukselle jää 10 s."""
    assert KOE_RAJA_S + 10 <= Y.MA_KAYNNISTYS_S == 30


async def test_palautus_kaynnistyy_klevran_mukana(hass, palvelin, monkeypatch):
    kutsuttu = []

    async def kaynnistys(self):
        kutsuttu.append(self is Y.hae(hass))
    monkeypatch.setattr(Y.Yhdessa, "kaynnistys", kaynnistys)
    e = MockConfigEntry(domain="klevra", unique_id=UUSI[:16], data={"tunnus": UUSI, "palvelin": "https://x.invalid"})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done(wait_background_tasks=False)
    assert kutsuttu == [True]
