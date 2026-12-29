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
TASAINEN = {"basso": 0, "keski": 0, "diskantti": 0, "valinta": None, "tila": "pois", "selite": None, "raja": 6}
PID, SPB = "plkoe1", "spb_020000000002"
CAST_KYTKIN, ESTO = f"{UUID}||protocol||enabled", f"{UUID}||protocol||sendspin_unsupported"
KYTKIN, VIIVE = f"{SPB}||protocol||enabled", f"{SPB}||protocol||sendspin_static_delay"


DSP = {"enabled": False, "filters": [{"type": "tone_control", "enabled": True}], "input_gain": 3.0, "output_gain": 0.0, "preset_id": None}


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
        self.dsp, self.katoaa = dict(DSP), 0            # katoaa: tallennus onnistuu, mutta vastaus ei tule perille
        self.cast_paalla, self.esto, self.verkossa, self.server_info, self.poikki_kun = True, False, True, types.SimpleNamespace(server_version="2.11.2"), None

    def soittimet(self):
        yhteys = self.cast_paalla and self.verkossa
        u = [{"output_protocol_id": UUID, "protocol_domain": "chromecast", "derived_from": None, "available": yhteys}]
        if self.tarjolla():
            u.append({"output_protocol_id": SPB, "protocol_domain": "sendspin", "derived_from": UUID, "available": self.paalla is True})
        return [{"player_id": PID, "type": "player", "name": "Boksi", "available": yhteys, "output_protocols": u, "group_members": [], "synced_to": None,
                 "device_info": {"identifiers": {"mac_address": MAC, "cast_uuid": UUID}}, **self.tila},
                {"player_id": "klevra1", "type": "player", "name": "Sauna", "available": True, "device_info": {"identifiers": {}}, "playback_state": "idle",
                 "output_protocols": [{"output_protocol_id": "klevra1", "protocol_domain": "sendspin", "derived_from": None}]}]

    def db(self):
        """Äänen todellinen vahvistus. Music Assistant 2.12 ei enää käytä lähtötasoa (2.12.0b2, controllers/streams/audio.py)."""
        d, vanha = self.dsp, self.server_info.server_version.startswith("2.11.")
        return round(sum([f["gain"] for f in d["filters"] if f["type"] == "gain" and f["enabled"]] + [d["output_gain"] if vanha else 0]), 1) + 0.0 if d["enabled"] else 0.0

    def paivita(self):
        """Music Assistant 2.12 siirtää tasot suotimiksi (2.12.0b3, controllers/config/migrations.py: _move_dsp_gains_to_filters)."""
        self.server_info.server_version, d = "2.12.0", dict(self.dsp)
        f = [{"type": "gain", "enabled": True, "gain": float(d["input_gain"])}, *d["filters"]]
        if d["output_gain"]:
            f.insert(len(f) - (f[-1]["type"] == "safety_limiter"), {"type": "gain", "enabled": True, "gain": float(d["output_gain"])})
        self.dsp = {**d, "filters": f, "input_gain": 0.0, "output_gain": 0.0}

    def tarjolla(self):
        return self.ulostulo and self.cast_paalla and not self.esto

    def yhteydessa(self):
        return self.istunto and self.paalla is True and self.laite == "ok"

    async def send_command(self, komento, **t):
        self.kutsut.append((komento, t))
        if self.poikki_kun and self.poikki_kun(komento, t):
            self.poikki = True
        if self.poikki:
            raise ConnectionError("Boksi")
        if komento == "players/all":
            return self.soittimet()
        if komento == "players/cmd/volume_mute":
            return None
        if komento == "config/players/dsp/get":
            return dict(self.dsp)
        if komento == "config/players/dsp/save":
            if self.hylkaa:
                self.hylkaa -= 1
                raise MaVirhe("Boksi")
            self.dsp = {**t["config"], "preset_id": None}
            if self.katoaa:
                self.katoaa -= 1
                raise ConnectionError("Boksi")
            return dict(self.dsp)
        if komento == "config/players/get":
            r = [{"key": "flow_mode", "value": None, "default_value": False}, {"key": CAST_KYTKIN, "value": self.cast_paalla, "default_value": True}]
            if t["player_id"] == PID and self.tarjolla():
                r += [{"key": KYTKIN, "value": self.paalla, "default_value": False}, {"key": f"{SPB}||protocol||sendspin_cast_experimental", "value": None, "default_value": None}]
                if self.yhteydessa():
                    r.append({"key": VIIVE, "value": self.viive, "default_value": 130})
            return {"values": {x["key"]: x for x in r}}
        if komento == "config/players/save":
            if self.hylkaa:
                self.hylkaa -= 1
                raise MaVirhe("Boksi")
            v = t["values"]
            if ESTO in v and not self.cast_paalla:          # Cast-yhteyden ollessa päällä MA ohittaa tämän hiljaa
                self.esto = False
            if self.cast_paalla and v.get(CAST_KYTKIN) is False:
                self.paalla, self.viive = False, 130        # Sendspin-ulostulo asetuksineen poistuu
            self.cast_paalla = v.get(CAST_KYTKIN, self.cast_paalla)
            self.paalla, self.viive = v.get(KYTKIN, self.paalla), v.get(VIIVE, self.viive)
            return {}
        if self.vanha:
            raise InvalidCommand(komento)
        if komento == "sendspin/calibration/eligible_players":
            return [{"player_id": PID, "adjustable": self.yhteydessa()}] if self.tarjolla() and self.paalla else []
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
    monkeypatch.setattr(Y, "ULOSTULO_RAJA_S", 0.1)
    monkeypatch.setattr(Y, "KOE_RAJA_S", 0.15)
    monkeypatch.setattr(Y, "VARMISTUS_S", 0.02)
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
                                                              "viive_ms": None, "kaytossa": None, "sama_laite": ["media_player.tv"],
                                                              "aani": {"paalla": False, "taso": None}, "sointi": TASAINEN, "aani_lukittu": None, "pudonnut": False,
                                                              "tv_kiinni": False, "katkennut": False, "uudelleen": False}]}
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
    assert talo.y._muisti == {"kesken": {}, "takaisin": {}, "ei_tue": [], "viive": {}, "aani": {}, "sointi": {}}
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
    talo.m.server_info.server_version = "2.12.0"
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
    assert (await rivi(talo))[0]["tila"] == "paalla" and talo.m.paalla is True, "🔴 sivun avaaminen ei kirjoita mitään"
    await uusi.kaynnistys()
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


def halyta(t, paalla=True, vuoto=False):
    t.hass.data["klevra_paloturva"] = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen={"x": 1} if paalla else {}, vuodot={"x": 1} if vuoto else {}))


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


# ── Klevran oma äänenvoimakkuus (Niko 28.12.2026: olohuoneen säädin ei muuttanut ääntä) ──
AANI = "kaiutin_yhdessa_aani"
BOKSI = {"media_player": "media_player.boksi"}


async def aani(t, **x):
    return await aja(t, AANI, **BOKSI, **x)


async def test_aani_paalle_ei_muuta_tasoa_ja_pois_palauttaa_entisen(talo):
    assert (await rivi(talo))[0]["aani"] == {"paalla": False, "taso": None} and "config/players/dsp/get" not in talo.m.nimet()
    assert (await aani(talo, taso=50))[1]["syy"] == "ei_paalla" and talo.m.dsp == DSP, "säätö vain omistajan valinnan jälkeen"
    assert await aani(talo, paalla=True) == (True, {"aani": {"paalla": True, "taso": 100}})
    assert talo.m.dsp["enabled"] and talo.m.db() == 0.0
    assert lajit(talo) == ["gain"] and talo.m.dsp["input_gain"] == 0.0, "pois päältä olleet suotimet eivät ala vaikuttaa"
    assert await aani(talo, taso=50) == (True, {"aani": {"paalla": True, "taso": 50}}) and talo.m.db() == -12.0
    assert (await rivi(talo))[0]["aani"] == {"paalla": True, "taso": 50}
    assert (await aani(talo, taso=0))[1]["aani"]["taso"] == 0 and talo.m.db() == -60.0
    assert await aani(talo, paalla=False) == (True, {"aani": {"paalla": False, "taso": None}}) and talo.m.dsp == DSP


async def test_aani_sailyttaa_kayttajan_oman_saadon(talo):
    talo.m.dsp = {**DSP, "enabled": True, "output_gain": -4.0}
    await aani(talo, paalla=True)
    await aani(talo, taso=50)
    assert talo.m.db() == -16.0 and talo.m.dsp["filters"][:-1] == DSP["filters"]
    talo.m.dsp = {**talo.m.dsp, "input_gain": 1.0}
    await aani(talo, paalla=False)
    assert talo.m.db() == -4.0 and talo.m.dsp["input_gain"] == 1.0 and talo.m.dsp["enabled"]
    # Music Assistantissa muutettu taso on käyttäjän: Klevra ei kirjoita sen päälle
    await aani(talo, paalla=True)
    talo.m.dsp = {**talo.m.dsp, "filters": [*DSP["filters"], {"type": "gain", "enabled": True, "gain": -9.0}]}
    assert (await rivi(talo))[0]["aani"]["paalla"] is False and (await aani(talo, taso=30))[1]["syy"] == "ei_paalla"
    await aani(talo, paalla=False)
    assert talo.m.db() == -9.0


async def test_aani_hylatty_pyynto_ei_jaa_muistiin(talo):
    await aani(talo, paalla=True)
    talo.m.hylkaa = 1
    assert (await aani(talo, taso=20))[0] is False
    assert (await rivi(talo))[0]["aani"] == {"paalla": True, "taso": 100}
    for x in ({}, {"taso": -1}, {"taso": 101}, {"taso": True}, {"taso": 5.5}, {"paalla": "on"}, {"paalla": True, "taso": 5}):
        assert (await aani(talo, **x))[1]["syy"] == "vaara_pyynto"
    assert (await aja(talo, AANI, media_player="media_player.sauna", paalla=True))[1]["syy"] == "ei_loydy", "Klevran kaiutin säätää itse"


async def test_palohalytys_poistaa_vaimennuksen_ja_palauttaa_sen(talo):
    pois = talo.y.kuuntele()
    talo.m.paalla, talo.m.tila = True, {**talo.m.tila, "playback_state": "playing", "active_output_protocol": SPB}
    await aani(talo, paalla=True)
    await aani(talo, taso=10)
    assert talo.m.db() == -40.0
    pt = types.SimpleNamespace(p=types.SimpleNamespace(aktiivinen=True))
    talo.hass.data["klevra_paloturva"] = pt
    talo.hass.bus.async_fire("klevra_palohalytys", {})
    await talo.hass.async_block_till_done(wait_background_tasks=True)
    assert talo.m.db() == 0.0, "kuulutus kuuluu täydellä tasolla"
    assert (await aani(talo, taso=5))[1]["syy"] == "palohalytys" and talo.m.db() == 0.0
    pt.p.aktiivinen = False
    talo.hass.bus.async_fire("klevra_palohalytys_ohi", {})
    await talo.hass.async_block_till_done(wait_background_tasks=True)
    assert talo.m.db() == -40.0 and (await rivi(talo))[0]["aani"] == {"paalla": True, "taso": 10}
    # Home Assistant käynnistyi uudelleen kesken hälytyksen
    await talo.y.palo(True)
    monet, Y.KAYNNISTYS_VALI_S = Y.KAYNNISTYS_VALI_S, 0.01
    try:
        await Y.Yhdessa(talo.hass, talo.y._varasto).kaynnistys()
    finally:
        Y.KAYNNISTYS_VALI_S = monet
    assert talo.m.db() == -40.0
    pois()


async def test_lukittu_aani_vain_laitteen_omasta_tiedosta(talo):
    assert (await rivi(talo))[0]["aani_lukittu"] is None, "ei tiedetä ilman Google Cast -integraatiota"
    talo.hass.states.async_set("media_player.tv", "idle", {"supported_features": 4 | 1})
    assert (await rivi(talo))[0]["aani_lukittu"] is False
    talo.hass.states.async_set("media_player.tv", "idle", {"supported_features": 1})
    assert (await rivi(talo))[0]["aani_lukittu"] is True
    talo.hass.states.async_set("media_player.tv", "unavailable", {})
    assert (await rivi(talo))[0]["aani_lukittu"] is None
    # 🔴 Muun integraation soitin (kaukosäädin, DLNA) ei todista, että Cast-ääni on lukittu
    er.async_get(talo.hass).async_get_or_create("media_player", "dlna_dmr", "muu", suggested_object_id="muu")
    talo.hass.states.async_set("media_player.muu", "on", {"supported_features": 0})
    assert Y.hae(talo.hass)._lukittu(["media_player.muu"]) is None


async def test_ryhmaan_kertoo_vain_varman_tiedon(talo, monkeypatch):
    """🔴 Seuraavan ja poissa olevan soittimen lista on Music Assistantissa tyhjä: sitä ei kerrota, tai paneeli kieltäisi turhaan."""
    r, ma = er.async_get(talo.hass), talo.hass.config_entries.async_entries("music_assistant")[0]
    eid = {p: r.async_get_or_create("media_player", "music_assistant", p, suggested_object_id="x_" + p, config_entry=ma).entity_id for p in ("a", "b", "c", "tv", "pois")}
    s = lambda p, voi, **x: {"player_id": p, "type": "player", "available": True, "synced_to": None, "can_group_with": voi, **x}
    lista = [s("a", ["b", "c", "a", "tuntematon"]), s("b", ["a"]), s("c", [], synced_to="a"), s("tv", []), s("pois", [], available=False), {"player_id": "vanha"}]

    async def soittimet(self):
        return lista
    monkeypatch.setattr(Y.Yhdessa, "_soittimet", soittimet)
    assert await Y.hae(talo.hass).ryhmaan() == {eid["a"]: sorted([eid["b"], eid["c"]]), eid["b"]: [eid["a"]], eid["tv"]: []}

    async def virhe(self):
        raise Y.YhdessaVirhe("epaonnistui")
    monkeypatch.setattr(Y.Yhdessa, "_soittimet", virhe)
    assert await Y.hae(talo.hass).ryhmaan() == {}


# ── Pysyvä esto (Niko 28.12.2026 klo 14.38: «ei voi enää koskaan käyttää miten tämän voisi korjata») ──
def esta(t):
    t.m.esto, t.m.paalla = True, False


async def test_estetty_laite_nayttaa_kytkimen_ja_kytkin_poistaa_eston(talo):
    """Sovellus 1.50.14 näyttää kytkimen tiloissa pois ja paalla, joten korjaus toimii siinä sellaisenaan."""
    esta(talo)
    r = (await rivi(talo))[0]
    assert r["tila"] == "pois" and r["katkennut"] is True and talo.m.tallennukset() == []
    r, tyo = await kokeile(talo)
    assert tyo["tila"] == "valmis" and r["tila"] == "paalla" and r["katkennut"] is False, tyo
    assert talo.m.tallennukset() == [{CAST_KYTKIN: False}, {ESTO: None}, {CAST_KYTKIN: True}, {KYTKIN: True}]
    await asyncio.sleep(0.06)
    assert talo.y._muisti["takaisin"] == {} and "config/players/remove" not in talo.m.nimet()


async def test_viive_palaa_eston_poiston_jalkeen(talo):
    talo.m.paalla = talo.m.istunto = True
    assert (await aja(talo, "kaiutin_yhdessa_viive", media_player="media_player.boksi", viive_ms=250))[0]
    talo.m.istunto = False
    esta(talo)
    pysyy = talo.m.yhteydessa
    talo.m.yhteydessa = lambda: talo.m.paalla is True or pysyy()          # sovellus jää laitteeseen auki kokeen jälkeen
    await kokeile(talo)
    assert talo.m.viive == 250 and talo.m.tallennukset()[-1] == {VIIVE: 250}


@pytest.mark.parametrize("versio", ["2.12.0", "2.10.4", "0.0.0", ""])
async def test_vieras_versio_ei_kirjoita_mitaan(talo, versio):
    esta(talo)
    talo.m.server_info.server_version = versio
    assert (await rivi(talo))[0]["tila"] == "ei_tarjolla"
    _, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == "ma_versio" and "tässä Music Assistantin versiossa" in tyo["virhe"]["viesti"] and talo.m.tallennukset() == []


async def test_vieras_avain_ei_kirjoita_mitaan(talo, monkeypatch):
    esta(talo)
    oma = talo.m.send_command

    async def komento(k, **t):
        v = await oma(k, **t)
        return {"values": {}} if k == "config/players/get" else v
    monkeypatch.setattr(talo.m, "send_command", komento)
    _, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == "ma_versio" and talo.m.tallennukset() == []


async def test_poissa_oleva_laite_ei_ole_estetty(talo):
    esta(talo)
    talo.m.verkossa = False
    r, tyo = await kokeile(talo)
    assert r["tila"] == "ei_vastaa" and r["katkennut"] is False and tyo["virhe"]["koodi"] == "ei_vastaa" and "Avaa televisio" in tyo["virhe"]["ohje"]
    assert talo.m.tallennukset() == [], "🔴 poissa olevalle laitteelle ei tehdä mitään"


def televisio(t, tila):
    muu = MockConfigEntry(domain="androidtv_remote")
    muu.add_to_hass(t.hass)
    l = dr.async_get(t.hass).async_get_or_create(config_entry_id=muu.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, MAC)})
    t.r.async_get_or_create("media_player", "androidtv_remote", "kauko", suggested_object_id="kauko", device_id=l.id, config_entry=muu)
    t.hass.states.async_set("media_player.kauko", tila)


async def test_kiinni_oleva_televisio(talo):
    televisio(talo, "off")
    r, tyo = await kokeile(talo)
    assert r["tv_kiinni"] is True and tyo["virhe"]["viesti"] == "Televisio on kiinni." and tyo["virhe"]["ohje"] == "Avaa se ensin tai soita muualla."
    assert talo.m.tallennukset() == [] and await talo.y.nukkuvat(["media_player.boksi", "media_player.sauna"]) == {"media_player.boksi"}
    assert await talo.y.nukkuvat(["media_player.sauna"]) == set()
    talo.hass.states.async_set("media_player.kauko", "on")
    n = len(talo.m.kutsut)
    assert await talo.y.nukkuvat(["media_player.boksi"]) == set() and len(talo.m.kutsut) == n, "ei turhaa kyselyä"
    talo.hass.states.async_set("media_player.kauko", "unavailable")
    talo.hass.states.async_set("media_player.tv", "off")
    assert (await rivi(talo))[0]["tv_kiinni"] is False, "Google Castin off ei kerro televisiosta"
    assert (await kokeile(talo))[1]["tila"] == "valmis"


@pytest.mark.parametrize("kohta", [1, 2, 3, 4])
async def test_cast_yhteys_ei_jaa_pois_paalta(talo, monkeypatch, kohta):
    """Yhteys Music Assistantiin katkeaa eston poiston jokaisessa vaiheessa vuorollaan: Cast-yhteys palautuu silti."""
    monkeypatch.setattr(Y, "TAKAISIN_VALI_S", 0.01)
    monkeypatch.setattr(Y, "KAYNNISTYS_VALI_S", 0.02)
    esta(talo)
    n = []

    def poikki(komento, t):
        if komento == "config/players/save" and any(k.startswith(UUID) for k in t["values"]) or n and komento == "config/players/get":
            n.append(1)
        return len(n) == kohta
    talo.m.poikki_kun = poikki
    _ = await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=True, vahvistettu=True)
    await talo.y._ajo
    assert talo.y.tyo["tila"] == "virhe"
    if kohta > 1:
        assert talo.y._muisti["takaisin"] == {PID: [CAST_KYTKIN]}
    talo.m.poikki_kun, talo.m.poikki = None, False
    await asyncio.sleep(0.25)
    assert talo.m.cast_paalla is True and talo.y._muisti["takaisin"] == {}, "🔴 Cast-yhteys ei saa jäädä pois päältä"


async def test_cast_yhteys_palaa_home_assistantin_kaynnistyksessa(talo, monkeypatch):
    await talo.y._lue()
    await talo.y._kirjaa(takaisin={PID: [CAST_KYTKIN]})
    talo.m.cast_paalla = False
    halyta(talo)
    monkeypatch.setattr(Y, "KAYNNISTYS_VALI_S", 0.05)
    uusi = Y.Yhdessa(talo.hass)
    await asyncio.wait_for(uusi.kaynnistys(), 1)
    assert talo.m.cast_paalla is True and uusi._muisti["takaisin"] == {}, "palautuu myös palohälytyksessä: kuulutus kulkee samaa yhteyttä"


async def test_peruttu_tyo_palauttaa_cast_yhteyden(talo, monkeypatch):
    esta(talo)
    oma, odota = talo.m.send_command, asyncio.Event()

    async def komento(k, **t):
        if k == "config/players/save" and ESTO in t["values"]:
            odota.set()
            await asyncio.sleep(5)
        return await oma(k, **t)
    monkeypatch.setattr(talo.m, "send_command", komento)
    await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=True, vahvistettu=True)
    await odota.wait()
    assert talo.m.cast_paalla is False
    talo.y._ajo.cancel()
    await asyncio.gather(talo.y._ajo, return_exceptions=True)
    assert talo.m.cast_paalla is True


async def test_soivan_laitteen_estoa_ei_poisteta(talo):
    esta(talo)
    talo.m.tila["playback_state"] = "playing"
    _, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == "soi" and talo.m.tallennukset() == []


async def test_laite_jolle_ma_ei_tarjoa_yhteissoittoa_lainkaan(talo, monkeypatch):
    monkeypatch.setattr(Y, "ULOSTULO_RAJA_S", 0.03)
    talo.m.ulostulo = False
    r, tyo = await kokeile(talo)
    assert tyo["virhe"]["koodi"] == "ei_tue" and r["tila"] == "ei_tue" and r["uudelleen"] is True and talo.m.cast_paalla is True


# ── Vastaamaton liitos perutaan ennen Music Assistantin 30 s:n rajaa ──
async def test_vahti_peruu_vastaamattoman_kaynnistyksen(talo):
    assert Y.VAHTI_S + 5 <= Y.MA_KAYNNISTYS_S
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    assert await talo.y.vahdi(lambda e: e != "media_player.boksi") == [] and talo.m.tallennukset() == [], "oma käynnistys on tuore"
    assert await talo.y.vahdi(lambda _e: True) == ["media_player.boksi"]
    assert talo.m.tallennukset() == [{KYTKIN: False}, {KYTKIN: True}] and talo.m.paalla is True
    await asyncio.sleep(0.06)
    assert talo.y._muisti["takaisin"] == {}


async def test_vahti_ei_koske_toimivaan_eika_yksin_soivaan(talo):
    talo.m.paalla, talo.m.tila["active_output_protocol"], talo.m.viive = True, UUID, 170
    assert await talo.y.vahdi(lambda _e: True) == [], "soi tavallisella Castilla"
    talo.m.tila["active_output_protocol"], talo.m.istunto = SPB, True
    assert await talo.y.vahdi(lambda _e: True) == [] and talo.m.tallennukset() == [], "on yhteydessä"
    assert talo.y._muisti["viive"] == {PID: 170}, "toimivan laitteen viive talteen"
    talo.m.istunto, talo.m.poikki = False, True
    assert await talo.y.vahdi(lambda _e: True) == []


# ── Merkintä levyllä, kunnes MA on tallentanut asetuksen (katselmus 28.12.2026) ──
def levylla(hass_storage):
    return ((hass_storage.get("klevra.yhdessa") or {}).get("data") or {}).get("takaisin")


@pytest.mark.parametrize("tapa", ["esto", "vahti"])
async def test_merkinta_on_levylla_ennen_katkaisua_ja_kunnes_ma_on_tallentanut(talo, hass_storage, monkeypatch, tapa):
    monkeypatch.setattr(Y, "VARMISTUS_S", 0.2)
    avain, hetkella = CAST_KYTKIN if tapa == "esto" else KYTKIN, []
    alkup = talo.m.send_command

    async def komento(k, **t):
        if k == "config/players/save" and t["values"].get(avain) is False:
            hetkella.append(levylla(hass_storage))
        return await alkup(k, **t)
    monkeypatch.setattr(talo.m, "send_command", komento)
    if tapa == "esto":
        esta(talo)
        assert (await kokeile(talo))[1]["tila"] == "valmis"
    else:
        talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
        assert await talo.y.vahdi(lambda _e: True) == ["media_player.boksi"]
    assert hetkella == [{PID: [avain]}], "🔴 levyllä jo katkaisun hetkellä"
    assert levylla(hass_storage) == {PID: [avain]}, "🔴 MA ei ole vielä tallentanut paluuta"
    await asyncio.sleep(0.4)
    assert levylla(hass_storage) == {}


async def test_ma_kaatui_ennen_tallennusta(talo, hass_storage, monkeypatch):
    monkeypatch.setattr(Y, "VARMISTUS_S", 0.05)
    esta(talo)
    await kokeile(talo)
    talo.m.cast_paalla = False                        # MA käynnistyi ja luki levyltä katkaisun
    await asyncio.sleep(0.07)
    assert talo.m.cast_paalla is True and levylla(hass_storage) == {PID: [CAST_KYTKIN]}
    await asyncio.sleep(0.12)
    assert levylla(hass_storage) == {} and talo.m.cast_paalla is True


async def test_vanha_varmistus_ei_poista_uutta_merkintaa(talo, monkeypatch):
    monkeypatch.setattr(Y, "VARMISTUS_S", 0.05)
    await talo.y._lue()
    await talo.y._merkitse_katkaisu(PID, CAST_KYTKIN)
    assert await talo.y._takaisin(PID) is True
    await talo.y._merkitse_katkaisu(PID, CAST_KYTKIN)
    await asyncio.sleep(0.1)
    assert talo.y._muisti["takaisin"] == {PID: [CAST_KYTKIN]}


async def test_pois_kytkettya_ei_kytketa_takaisin(talo, monkeypatch):
    monkeypatch.setattr(Y, "VARMISTUS_S", 0.03)
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    await talo.y.vahdi(lambda _e: True)
    await aja(talo, "kaiutin_yhdessa_aseta", media_player="media_player.boksi", paalla=False)
    await talo.y._ajo
    await asyncio.sleep(0.1)
    assert talo.m.paalla is False and talo.y._muisti["takaisin"] == {}


def test_palautusta_yritetaan_vahintaan_viiden_minuutin_valein():
    assert Y.KAYNNISTYS_VALI_MAX_S == 300


async def test_palautuksen_vali_kasvaa_vain_kattoon(talo, monkeypatch):
    valit, aito = [], asyncio.sleep

    async def nuku(s):
        valit.append(s)
        await aito(0)
        if len(valit) == 6:
            raise asyncio.CancelledError
    await talo.y._lue()
    await talo.y._kirjaa(takaisin={PID: [CAST_KYTKIN]})
    talo.m.poikki = True
    monkeypatch.setattr(Y.asyncio, "sleep", nuku)
    with pytest.raises(asyncio.CancelledError):
        await talo.y.kaynnistys()
    assert valit == [60, 120, 240, 300, 300, 300]


# ── Säätöä ei tallenneta kuulutuksen aikana: MA käynnistäisi musiikin uudelleen (kokeiltu 2.11.2:lla) ──
async def kuuluta(t):
    from custom_components.klevra import soittovuoro
    soittovuoro.hae(t.hass)
    t.hass.services.async_register("tts", "speak", lambda _c: None)
    await t.hass.services.async_call("tts", "speak", {"message": "Koe"}, blocking=True)


def dsp_tallennuksia(t):
    return t.m.nimet().count("config/players/dsp/save")


@pytest.mark.parametrize("pyynto", [{"taso": 30}, {"paalla": False}, {"paalla": True}])
async def test_kuulutuksen_aikana_ei_saadeta(talo, pyynto):
    if "paalla" not in pyynto or not pyynto["paalla"]:
        await aani(talo, paalla=True)
    n = dsp_tallennuksia(talo)
    await kuuluta(talo)
    ok, v = await aani(talo, **pyynto)
    assert not ok and v["syy"] == "soi" and "Kuulutus" in v["viesti"] and dsp_tallennuksia(talo) == n


async def test_kuulutus_alkaa_saadon_lukemisen_aikana(talo, monkeypatch):
    await aani(talo, paalla=True)
    n, alkup = dsp_tallennuksia(talo), talo.m.send_command

    async def komento(k, **t):
        v = await alkup(k, **t)
        if k == "config/players/dsp/get":
            await kuuluta(talo)
        return v
    monkeypatch.setattr(talo.m, "send_command", komento)
    assert (await aani(talo, taso=30))[1]["syy"] == "soi" and dsp_tallennuksia(talo) == n
    assert talo.y._muisti["aani"][PID]["taso"] == 100


@pytest.mark.parametrize("tila", [{"playback_state": "idle"}, {"playback_state": "playing", "active_output_protocol": UUID}, {"active_output_protocol": SPB, "group_members": [PID, "klevra1"]}, {"active_output_protocol": SPB, "synced_to": "klevra1"}])
async def test_palohalytys_ei_koske_saatoon_kun_kuulutus_ei_kulje_sen_kautta(talo, tila):
    talo.m.paalla = True
    await aani(talo, paalla=True)
    await aani(talo, taso=10)
    n = dsp_tallennuksia(talo)
    talo.m.tila.update(tila)
    halyta(talo)
    await talo.y.palo(True)
    halyta(talo, False)
    await talo.y.palo(False)
    assert dsp_tallennuksia(talo) == n and talo.m.db() == -40.0


async def test_vaimennus_palaa_vasta_kun_ohi_kuulutus_on_loppunut(talo, monkeypatch):
    from custom_components.klevra import soittovuoro
    monkeypatch.setattr(Y, "KAYNNISTYS_VALI_S", 0.02)
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    await aani(talo, paalla=True)
    await aani(talo, taso=10)
    await kuuluta(talo)
    halyta(talo)
    await talo.y.palo(True)
    assert talo.m.db() == 0.0, "vaimennettu kuulutus ei kuuluisi"
    halyta(talo, False)
    await talo.y.palo(False)
    await asyncio.sleep(0.05)
    assert talo.m.db() == 0.0
    soittovuoro.hae(talo.hass)._kuulutus = -1e9
    await asyncio.sleep(0.15)
    assert talo.m.db() == -40.0 and not talo.y._palautettavaa()


async def test_vahti_peruu_myos_pysaytetyn_jonka_kaynnistys_jatkuu(talo):
    """Pysäytetty laite palaa Castille, mutta Music Assistantin 30 s juoksee yhä."""
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, UUID
    assert await talo.y.vahdi(lambda _e: True) == []
    talo.m.tila["playback_state"] = "playing"
    assert await talo.y.vahdi(lambda _e: True, lambda _e: True) == [], "soi Castilla"
    talo.m.tila["playback_state"] = "idle"
    assert await talo.y.vahdi(lambda _e: True, lambda e: e == "media_player.boksi") == ["media_player.boksi"]


async def test_sendspin_tila(talo):
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    assert await talo.y.sendspin_tila() == ({"media_player.boksi"}, set())
    talo.m.istunto = True
    assert await talo.y.sendspin_tila() == ({"media_player.boksi"}, {"media_player.boksi"})
    talo.m.tila["active_output_protocol"] = UUID
    assert (await talo.y.sendspin_tila())[0] == set()


# ── Sointi Google Cast -laitteelle (Niko 29.12.2026) ──
OMAT = [{"type": "tone_control", "enabled": True, "bass_level": 2.0}, {"type": "safety_limiter", "enabled": True, "ceiling": -3.0}]


async def sointi(t, basso=0, keski=0, diskantti=0, **x):
    return await aja(t, "kaiutin_yhdessa_sointi", **{**BOKSI, "basso": basso, "keski": keski, "diskantti": diskantti, **x})


def lajit(t):
    return [f["type"] for f in t.m.dsp["filters"]]


async def test_sointi_paalle_ja_tasainen_palauttaa_entisen(talo):
    ok, v = await sointi(talo, 4, 0, -1, valinta="bassoa")
    assert ok and v == {"sointi": {**TASAINEN, "basso": 4, "diskantti": -1, "valinta": "bassoa", "tila": "paalla"}}
    d = talo.m.dsp
    assert d["enabled"] and lajit(talo) == ["parametric_eq", "safety_limiter"] and [b["gain"] for b in d["filters"][0]["bands"]] == [4.0, 0.0, -1.0]
    assert d["input_gain"] == 0.0, "pois päältä ollut säätö ei ala vaikuttaa"
    assert (await rivi(talo))[0]["sointi"] == v["sointi"]
    n = dsp_tallennuksia(talo)
    assert (await sointi(talo, 4, 0, -1))[1]["sointi"]["valinta"] is None and dsp_tallennuksia(talo) == n, "sama sointi ei aloita toistoa uudelleen"
    assert (await sointi(talo, 0, 3, 0))[1]["sointi"]["keski"] == 3 and lajit(talo) == ["parametric_eq", "safety_limiter"], "vanha sointi ei jää alle"
    assert await sointi(talo) == (True, {"sointi": TASAINEN}) and talo.m.dsp == DSP


async def test_sointi_sailyttaa_kayttajan_suotimet(talo):
    talo.m.dsp = {**DSP, "enabled": True, "filters": OMAT, "output_gain": -4.0}
    await sointi(talo, 6)
    assert talo.m.dsp["filters"][2:] == OMAT and talo.m.db() == -4.0 and talo.m.dsp["input_gain"] == 3.0
    talo.m.dsp = {**talo.m.dsp, "filters": [*talo.m.dsp["filters"], {"type": "gain", "enabled": True, "gain": 1.0}]}
    assert (await rivi(talo))[0]["sointi"]["tila"] == "paalla"
    await sointi(talo)
    assert talo.m.dsp["filters"] == [*OMAT, {"type": "gain", "enabled": True, "gain": 1.0}] and talo.m.dsp["enabled"]
    # Music Assistantissa muutettu suodin on käyttäjän: se jää, eikä sointi väitä olevansa päällä
    await sointi(talo, 6)
    eq = {**talo.m.dsp["filters"][0], "preamp": -9.0}
    talo.m.dsp = {**talo.m.dsp, "filters": [eq, *talo.m.dsp["filters"][1:]]}
    assert (await rivi(talo))[0]["sointi"] == TASAINEN
    await sointi(talo)
    assert eq in talo.m.dsp["filters"]


@pytest.mark.parametrize("ensin", ["aani", "sointi"])
@pytest.mark.parametrize("pois", ["aani", "sointi"])
@pytest.mark.parametrize("oma", [False, True])
async def test_sointi_ja_aanenvoimakkuus_yhdessa(talo, ensin, pois, oma):
    talo.m.dsp = alku = {**DSP, "enabled": True, "filters": OMAT, "output_gain": -4.0} if oma else dict(DSP)

    async def taso():
        await aani(talo, paalla=True)
        await aani(talo, taso=50)
    for f in (taso, lambda: sointi(talo, 6)) if ensin == "aani" else (lambda: sointi(talo, 6), taso):
        await f()
    r = (await rivi(talo))[0]
    assert r["aani"] == {"paalla": True, "taso": 50} and r["sointi"]["basso"] == 6
    assert talo.m.db() == (-16.0 if oma else -12.0) and lajit(talo) == ["parametric_eq", "safety_limiter"] + ([f["type"] for f in OMAT] if oma else []) + ["gain"]
    ne = [("aani", lambda: aani(talo, paalla=False)), ("sointi", lambda: sointi(talo))]
    for nimi, f in sorted(ne, key=lambda x: x[0] != pois):
        await f()
        r = (await rivi(talo))[0]
        if nimi == pois:
            assert (r["aani"]["taso"], r["sointi"]["basso"]) == ((None, 6) if pois == "aani" else (50, 0)), "toinen säätö jää"
    assert talo.m.dsp == alku


async def test_sointi_hylatty_ja_vaara(talo):
    await sointi(talo, 2)
    talo.m.hylkaa = 1
    assert (await sointi(talo, 5))[0] is False and (await rivi(talo))[0]["sointi"]["basso"] == 2
    for x in ({"basso": 7}, {"basso": -7}, {"keski": 1.5}, {"keski": True}, {"diskantti": None}, {"vertaa": "ennen"}, {"valinta": "ISO"}, {"valinta": 5}):
        assert (await sointi(talo, **x))[1]["syy"] == "vaara_pyynto", x
    assert (await sointi(talo, 2, media_player="media_player.sauna"))[1]["syy"] == "ei_sointia", "Klevran kaiuttimella on oma sointinsa"
    assert (await sointi(talo, 2, media_player="media_player.tv"))[1]["syy"] == "ei_loydy"
    n = dsp_tallennuksia(talo)
    await kuuluta(talo)
    assert (await sointi(talo, 5))[1]["syy"] == "soi" and dsp_tallennuksia(talo) == n
    halyta(talo)
    assert (await sointi(talo, 5))[1]["syy"] == "palohalytys" and dsp_tallennuksia(talo) == n
    halyta(talo, False)
    talo.m.verkossa = False
    assert "sointi" not in (await rivi(talo))[0], "poissa olevan laitteen sointia ei voi säätää"


@pytest.mark.parametrize("oma", [False, True])
@pytest.mark.parametrize("taso", [None, 10])
async def test_palohalytys_ottaa_soinnin_pois_ja_palauttaa_sen(talo, oma, taso):
    talo.m.dsp = {**DSP, "enabled": True, "filters": OMAT, "output_gain": 0.0} if oma else dict(DSP)
    alku = dict(talo.m.dsp)
    talo.m.paalla, talo.m.tila = True, {**talo.m.tila, "playback_state": "playing", "active_output_protocol": SPB}
    await sointi(talo, -6, -6, 6)
    if taso:
        await aani(talo, paalla=True)
        await aani(talo, taso=taso)
    ennen, n = dict(talo.m.dsp), dsp_tallennuksia(talo)
    halyta(talo)
    await talo.y.palo(True)
    assert talo.m.dsp["filters"] == (OMAT if oma else []) and talo.m.db() == 0.0 and dsp_tallennuksia(talo) == n + 1, "yksi tallennus"
    v = (await rivi(talo))[0]["sointi"]
    assert v["tila"] == "halytys" and v["basso"] == -6 and v["selite"]
    halyta(talo, False)
    await talo.y.palo(False)
    assert talo.m.dsp == ennen and (await rivi(talo))[0]["sointi"]["tila"] == "paalla" and not talo.y._palautettavaa()
    # Käyttäjä muuttaa sointia ennen kuin se on palautettu: alkuperäinen asetus ei katoa
    halyta(talo)
    await talo.y.palo(True)
    halyta(talo, False)
    await sointi(talo, 3)
    await sointi(talo)
    if taso:
        await talo.y.palo(False)
        await aani(talo, paalla=False)
    assert talo.m.dsp == alku


async def test_palohalytys_jattaa_soinnin_kun_kuulutus_ei_kulje_sen_kautta(talo):
    await sointi(talo, 6)
    ennen, n = dict(talo.m.dsp), dsp_tallennuksia(talo)
    halyta(talo)
    await talo.y.palo(True)
    assert talo.m.dsp == ennen and dsp_tallennuksia(talo) == n


async def test_soinnin_palautus_uudelleenkaynnistyksen_jalkeen(talo, monkeypatch):
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    await sointi(talo, 6)
    ennen = dict(talo.m.dsp)
    await talo.y.palo(True)
    assert talo.m.dsp["filters"] == [] and talo.y._palautettavaa()
    monkeypatch.setattr(Y, "KAYNNISTYS_VALI_S", 0.01)
    uusi = Y.Yhdessa(talo.hass, talo.y._varasto)
    await uusi.kaynnistys()
    assert talo.m.dsp == ennen and not uusi._palautettavaa()


# ── Vaimennus lähtötasosta suotimeksi (Music Assistant 2.12 ei enää käytä lähtötasoa) ──

async def vanha_vaimennus(talo, taso=10, oma=0.0, sointi_db=None):
    """Tila, jonka Klevra 1.169–1.172 jätti: taso lähtötasossa, muistissa ei suodinta."""
    talo.m.dsp = alku = {**DSP, "enabled": True, "filters": OMAT, "input_gain": 0.0, "output_gain": oma} if oma else dict(DSP)
    if sointi_db:
        await sointi(talo, sointi_db)
    db = Y.vaimennus(taso, oma)
    talo.m.dsp = {**talo.m.dsp, "enabled": True, "output_gain": db, **({} if oma or sointi_db else {"filters": [], "input_gain": 0.0})}
    await talo.y._lue()
    await talo.y._kirjaa(aani={PID: {"taso": taso, "db": db, "alku": alku}})
    return alku, db


@pytest.mark.parametrize("paivitys", ["ei", "ennen", "jalkeen"])
@pytest.mark.parametrize("taso", [100, 75, 10, 0])
@pytest.mark.parametrize("oma", [0.0, -4.0, 5.0])
async def test_vanha_vaimennus_siirtyy_kerran_eika_taso_muutu(talo, paivitys, taso, oma):
    alku, db = await vanha_vaimennus(talo, taso, oma)
    if paivitys == "ennen":
        talo.m.paivita()
    assert talo.m.db() == db and (await rivi(talo))[0]["aani"] == {"paalla": True, "taso": taso}, "vanhakin merkintä tunnistetaan"
    n, tasot, alkup = dsp_tallennuksia(talo), [], talo.m.send_command

    async def komento(k, **t):
        v = await alkup(k, **t)
        tasot.append(talo.m.db())
        return v
    talo.m.send_command = komento
    await talo.y.kaynnistys()
    await talo.y.kaynnistys()
    assert dsp_tallennuksia(talo) == n + 1 and set(tasot) == {db}, "yksi tallennus, eikä taso muutu missään vaiheessa"
    assert talo.m.dsp["output_gain"] == 0.0 and not talo.y._palautettavaa()
    if paivitys == "jalkeen":
        talo.m.paivita()
        assert talo.m.db() == db, "päivitys ei muuta tasoa"
    assert (await Y.Yhdessa(talo.hass, talo.y._varasto).tila())["soittimet"][0]["aani"] == {"paalla": True, "taso": taso}
    # Säädin toimii ja käyttäjän oma taso palaa kummassakin versiossa
    await aani(talo, taso=50)
    assert talo.m.db() == round(oma - 12, 1)
    await aani(talo, paalla=False)
    assert talo.m.db() == oma and (oma or talo.m.dsp == alku)


@pytest.mark.parametrize("uusi_ma", [False, True])
@pytest.mark.parametrize("siirretty", [False, True])
@pytest.mark.parametrize("sointi_db", [None, 4])
async def test_halytys_ottaa_vaimennuksen_pois_ennen_siirtoa_ja_sen_jalkeen(talo, uusi_ma, siirretty, sointi_db):
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    _, db = await vanha_vaimennus(talo, 10, -4.0, sointi_db)
    if uusi_ma:
        talo.m.paivita()
    if siirretty:
        await talo.y.kaynnistys()
    ennen = await rivi(talo)
    halyta(talo)
    await talo.y.palo(True)
    assert talo.m.db() == 0.0 and "parametric_eq" not in lajit(talo), "hälytys kuuluu täydellä tasolla"
    await talo.y._siirra()
    assert talo.m.db() == 0.0, "siirto ei vaimenna hälytystä"
    halyta(talo, False)
    await talo.y.palo(False)
    assert talo.m.db() == db and (await rivi(talo))[0] == ennen[0] and not talo.y._palautettavaa()


async def test_siirto_odottaa_toiston_loppua_ja_yhteytta(talo):
    _, db = await vanha_vaimennus(talo)
    n, talo.m.tila["playback_state"] = dsp_tallennuksia(talo), "playing"
    await talo.y._siirra()
    assert dsp_tallennuksia(talo) == n and talo.y._palautettavaa(), "tallennus aloittaisi toiston uudelleen"
    talo.m.tila["playback_state"] = "idle"
    await kuuluta(talo)
    await talo.y._siirra()
    assert dsp_tallennuksia(talo) == n and talo.y._palautettavaa()
    from custom_components.klevra import soittovuoro
    soittovuoro.hae(talo.hass)._kuulutus = -1e9
    talo.m.hylkaa = 1
    await talo.y._siirra()
    assert talo.m.db() == db and talo.y._palautettavaa(), "hylätty tallennus yritetään uudelleen"
    await talo.y._siirra()
    assert talo.m.db() == db and lajit(talo) == ["gain"] and not talo.y._palautettavaa()


async def test_kesken_jaanyt_siirto_ei_vaimenna_kahdesti(talo):
    """Music Assistant tallensi suotimen, mutta Home Assistant sammui ennen muistin kirjausta."""
    _, db = await vanha_vaimennus(talo)
    vanha = dict(talo.y._muisti["aani"])
    await talo.y._siirra()
    await talo.y._kirjaa(aani=vanha)
    await talo.y._siirra()
    assert talo.m.db() == db and lajit(talo) == ["gain"]


async def test_kayttajan_muuttama_taso_ei_siirry(talo):
    await vanha_vaimennus(talo)
    talo.m.dsp = oma = {**talo.m.dsp, "output_gain": -9.0}
    await talo.y._siirra()
    assert talo.m.dsp == oma and not talo.y._palautettavaa() and (await rivi(talo))[0]["aani"]["paalla"] is False


async def test_soinnin_muutos_siirtaa_vanhan_vaimennuksen_samalla(talo):
    alku, db = await vanha_vaimennus(talo)
    n = dsp_tallennuksia(talo)
    await sointi(talo, 4)
    assert dsp_tallennuksia(talo) == n + 1 and talo.m.db() == db and lajit(talo) == ["parametric_eq", "safety_limiter", "gain"]
    assert not talo.y._siirrettavat() and (await rivi(talo))[0]["aani"]["taso"] == 10
    await sointi(talo)
    await aani(talo, paalla=False)
    assert talo.m.dsp == alku


async def test_musiikin_oma_vahvistus_ei_mene_sekaisin(talo):
    """Music Assistant 2.12 lisää jokaiseen asetukseen oman 0 dB:n suotimen: se ei ole Klevran."""
    nolla = {"type": "gain", "enabled": True, "gain": 0.0}
    talo.m.server_info.server_version, talo.m.dsp = "2.12.0", {**DSP, "enabled": True, "filters": [nolla], "input_gain": 0.0}
    await aani(talo, paalla=True)
    talo.m.dsp = {**talo.m.dsp, "filters": [nolla]}
    assert (await rivi(talo))[0]["aani"]["paalla"] is False


@pytest.mark.parametrize("palo_kuitataan", [False, True])
async def test_vesivuoto_ottaa_soinnin_ja_vaimennuksen_pois(talo, monkeypatch, palo_kuitataan):
    monkeypatch.setattr(Y, "KAYNNISTYS_VALI_S", 0.02)
    lopeta = talo.y.kuuntele()
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    await sointi(talo, 6)
    await aani(talo, paalla=True)
    await aani(talo, taso=10)
    ennen = dict(talo.m.dsp)

    async def tapahtuma(nimi):
        talo.hass.bus.async_fire(nimi, {})
        await talo.hass.async_block_till_done(wait_background_tasks=True)
    halyta(talo, False, vuoto=True)
    await tapahtuma("klevra_vuotokuulutus")
    assert talo.m.db() == 0.0 and lajit(talo) == [] and (await rivi(talo))[0]["sointi"]["tila"] == "halytys"
    n = dsp_tallennuksia(talo)
    await tapahtuma("klevra_vuotokuulutus")
    assert dsp_tallennuksia(talo) == n, "toistuva kuulutus ei aloita toistoa uudelleen"
    assert (await sointi(talo, 2))[1]["syy"] == "palohalytys" and (await aani(talo, taso=5))[1]["syy"] == "palohalytys"
    if palo_kuitataan:         # vuodon kuulutus jatkuu, joten säätö ei palaa
        talo.hass.bus.async_fire("klevra_palohalytys_kuitattu", {})
        await asyncio.sleep(0.05)
        assert talo.m.db() == 0.0 and dsp_tallennuksia(talo) == n
    halyta(talo, False)
    await tapahtuma("klevra_vuotokuulutus_ohi")
    assert talo.m.dsp == ennen and not talo.y._palautettavaa()
    lopeta()


@pytest.mark.parametrize("oma", [0.0, -4.0, 5.0])
@pytest.mark.parametrize("uusi_ma", [False, True])
async def test_oma_taso_sailyy_kun_vaimennusta_muutetaan_ennen_palautusta(talo, oma, uusi_ma):
    """Katselmus 29.12.2026: hälytys on ohi, mutta «hälytys on ohi» soi vielä. Käyttäjän oma taso ei saa jäädä nollaan."""
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    talo.m.dsp = {**DSP, "enabled": True, "filters": OMAT, "input_gain": 0.0, "output_gain": oma}
    await aani(talo, paalla=True)
    if uusi_ma:
        talo.m.paivita()

    async def halytys():
        halyta(talo)
        await talo.y.palo(True)
        halyta(talo, False)
    await halytys()
    assert (await aani(talo, taso=50))[0] and talo.m.db() == round(oma - 12, 1) and not talo.y._palautettavaa()
    await halytys()
    assert talo.m.db() == max(0.0, oma)
    await aani(talo, paalla=False)
    assert talo.m.db() == oma and not talo.y._palautettavaa()


# ── Katselmus 29.12.2026, A: edellinen Klevra voi vielä palata ──

async def test_siirto_odottaa_yhteysvahtia(talo, monkeypatch):
    """Uusi versio ei ole vielä saanut yhteyttä palvelimeen: vanha Klevra ei tunnistaisi suodinta, ja hälytys jäisi vaimeaksi."""
    monkeypatch.setattr(Y, "KAYNNISTYS_VALI_S", 0.01)
    _, db = await vanha_vaimennus(talo)
    n, talo.hass.data["klevra_yhteysvahti"] = dsp_tallennuksia(talo), object()
    ajo = asyncio.create_task(talo.y.kaynnistys())
    await asyncio.sleep(0.1)
    assert dsp_tallennuksia(talo) == n and talo.m.dsp["output_gain"] == db and "suodin" not in talo.y._muisti["aani"][PID]
    talo.hass.data.pop("klevra_yhteysvahti")          # yhteys toimii: versio jää
    await asyncio.wait_for(ajo, 2)
    assert talo.m.db() == db and lajit(talo) == ["gain"] and not talo.y._palautettavaa()


async def test_halytys_ennen_version_hyvaksymista(talo, monkeypatch):
    monkeypatch.setattr(Y, "KAYNNISTYS_VALI_S", 0.01)
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    _, db = await vanha_vaimennus(talo)
    talo.hass.data["klevra_yhteysvahti"] = object()
    halyta(talo)
    await talo.y.palo(True)
    assert talo.m.db() == 0.0
    halyta(talo, False)
    await talo.y.palo(False)
    r = talo.y._muisti["aani"][PID]
    assert talo.m.db() == 0.0 and r["palo"] is True and "suodin" not in r, "vanha Klevra palauttaa tästä merkinnästä"
    talo.hass.data.pop("klevra_yhteysvahti")
    await talo.hass.async_block_till_done(wait_background_tasks=True)
    assert talo.m.db() == db and lajit(talo) == ["gain"] and not talo.y._palautettavaa()


# ── Katselmus 29.12.2026, B: tallennus onnistui, mutta vastaus katosi tai Home Assistant sammui ennen kirjausta ──

@pytest.mark.parametrize("ensimmainen", [False, True])
@pytest.mark.parametrize("oma", [0.0, -4.0])
@pytest.mark.parametrize("vika", ["vastaus", "sammui", "hylatty", "vastaus2"])
async def test_halytys_kuuluu_vaikka_vastaus_katosi(talo, monkeypatch, vika, oma, ensimmainen):
    """Vaimennus ja sointi tunnistetaan luetusta asetuksesta, ei siitä, mitä viimeksi kirjattiin."""
    talo.m.dsp = alku = {**DSP, "enabled": True, "filters": OMAT, "input_gain": 0.0, "output_gain": oma} if oma else dict(DSP)
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    if not ensimmainen:
        await sointi(talo, 2)
        await aani(talo, paalla=True)
        await aani(talo, taso=75)
    kirjaa, y = talo.y._kirjaa_varmat, talo.y
    ennen = await rivi(talo)

    async def sammui(*_a, **_k):
        raise asyncio.CancelledError
    askeleet = [("sointi", 6), ("aani", None)] if ensimmainen else [("aani", 20), ("aani", 10), ("sointi", 5), ("sointi", 6)][:: 1 if vika == "vastaus2" else 2]
    for laji, arvo in askeleet:
        if vika == "hylatty":
            talo.m.hylkaa = 1
        elif vika == "sammui":
            monkeypatch.setattr(y, "_kirjaa_varmat", sammui)
        else:
            talo.m.katoaa = 1
        try:
            assert (await (sointi(talo, arvo) if laji == "sointi" else aani(talo, **({"taso": arvo} if arvo else {"paalla": True}))))[0] is False
        except asyncio.CancelledError:
            pass
        monkeypatch.setattr(y, "_kirjaa_varmat", kirjaa)
    # Levyltä luettu muisti riittää
    talo.y._varasto = levy = Levy(talo.y._muisti)
    talo.y._muisti = None
    r = await rivi(talo)
    if vika == "hylatty":
        assert r[0]["aani"] == ennen[0]["aani"] and r[0]["sointi"] == ennen[0]["sointi"]
    else:
        assert r[0]["aani"]["paalla"] and r[0]["sointi"]["basso"] in (5, 6) and (ensimmainen or r[0]["aani"]["taso"] in (10, 20))
    halyta(talo)
    await talo.y.palo(True)
    assert talo.m.db() == 0.0 if not (vika == "hylatty" and ensimmainen) else talo.m.dsp == alku
    assert "parametric_eq" not in lajit(talo)
    halyta(talo, False)
    await talo.y.palo(False)
    nyt = await rivi(talo)
    assert nyt[0]["aani"] == r[0]["aani"] and nyt[0]["sointi"] == r[0]["sointi"] and not talo.y._palautettavaa()
    # Säädöt pois: käyttäjän oma asetus palaa kokonaan, eikä Klevran suotimia jää
    await aani(talo, paalla=False)
    await sointi(talo)
    assert talo.m.db() == (oma or 0.0) and [f for f in talo.m.dsp["filters"] if f["type"] != "gain"] == alku["filters"] and levy.n


class Levy:
    def __init__(self, d):
        self.d, self.n = json.loads(json.dumps(d)), 0

    async def async_load(self):
        return self.d

    async def async_save(self, d):
        self.d, self.n = json.loads(json.dumps(d)), self.n + 1


async def test_uusi_halytys_kun_muutos_halytyksen_jalkeen_jai_epavarmaksi(talo):
    """Hälytys on ohi, käyttäjä säätää ennen palautusta, vastaus katoaa ja uusi hälytys alkaa."""
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    await aani(talo, paalla=True)
    halyta(talo)
    await talo.y.palo(True)
    halyta(talo, False)
    talo.m.katoaa = 1
    assert (await aani(talo, taso=10))[0] is False and talo.m.db() == -40.0
    halyta(talo)
    await talo.y.palo(True)
    assert talo.m.db() == 0.0
    halyta(talo, False)
    await talo.y.palo(False)
    assert talo.m.db() == -40.0 and not talo.y._palautettavaa()


async def test_myohassa_tallentunut_vaimennus_tunnistetaan(talo):
    """Kahden pyynnön vastaus katosi, ja Music Assistant tallensi niistä ensimmäisen vasta jälkikäteen."""
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    await aani(talo, paalla=True)
    entinen = talo.m.dsp
    talo.m.katoaa = 1
    await aani(talo, taso=10)
    myohassa, talo.m.dsp, talo.m.hylkaa = talo.m.dsp, entinen, 1
    await aani(talo, taso=50)
    talo.m.dsp = myohassa
    halyta(talo)
    await talo.y.palo(True)
    assert talo.m.db() == 0.0


async def test_kayttajan_muuttama_sointi_ei_palaa_halytyksen_jalkeen(talo):
    talo.m.paalla, talo.m.tila["active_output_protocol"] = True, SPB
    await sointi(talo, 6)
    talo.m.dsp = oma = {**talo.m.dsp, "filters": OMAT}
    await talo.y.palo(True)
    await talo.y.palo(False)
    assert talo.m.dsp == oma


async def test_hylatty_saato_ei_nay_paalla_kun_asetusta_ei_saada(talo, monkeypatch):
    talo.m.hylkaa = 1
    await aani(talo, paalla=True)

    async def ei(_pid):
        raise Y.YhdessaVirhe("ei_vastaa")
    monkeypatch.setattr(talo.y, "_dsp", ei)
    assert (await talo.y._saatotila(PID))[0]["paalla"] is False


async def test_halytys_ei_kytke_paalle_hylattya_saatoa(talo):
    talo.m.paalla, talo.m.tila["active_output_protocol"], talo.m.dsp = True, SPB, {**DSP, "enabled": True, "filters": OMAT}
    talo.m.hylkaa = 1
    assert (await sointi(talo, 6))[0] is False
    ennen = dict(talo.m.dsp)
    halyta(talo)
    await talo.y.palo(True)
    halyta(talo, False)
    await talo.y.palo(False)
    assert talo.m.dsp == ennen and (await rivi(talo))[0]["sointi"] == TASAINEN and not talo.y._palautettavaa()


# ── Ohjauspaneelin viive ──

async def test_paneelin_viive(talo, monkeypatch):
    m, avain = talo.m, "klevra1||protocol||sendspin_static_delay"
    arvo, alkup, on = {"value": None, "default_value": 0}, m.send_command, {"media_player.sauna"}

    async def komento(k, **t):
        if t.get("player_id") != "klevra1" or not k.startswith("config/players/"):
            return await alkup(k, **t)
        if k == "config/players/save":
            arvo["value"] = t["values"][avain]
            return {}
        return {"values": {avain: arvo} if arvo else {}}
    monkeypatch.setattr(m, "send_command", komento)
    pyynto = {"media_player": "media_player.sauna", "viive_ms": 120}
    assert (await aja(talo, "kaiutin_yhdessa_viive", **pyynto))[1]["syy"] == "ei_loydy" and arvo["value"] is None
    talo.hass.data["klevra_kaiuttimet"] = types.SimpleNamespace(on_paneeli=lambda e: e in on)
    try:
        assert await talo.y.paneelin_viive("media_player.sauna") == 0
        assert await aja(talo, "kaiutin_yhdessa_viive", **pyynto) == (True, {"viive_ms": 120}) and await talo.y.paneelin_viive("media_player.sauna") == 120
        on.clear()
        assert (await aja(talo, "kaiutin_yhdessa_viive", **pyynto))[1]["syy"] == "ei_loydy", "Klevran kaiuttimen viive on kaiutinlisäosassa"
        on.add("media_player.sauna")
        arvo.clear()
        assert (await aja(talo, "kaiutin_yhdessa_viive", **pyynto))[1]["syy"] == "ei_saadettavissa" and await talo.y.paneelin_viive("media_player.sauna") is None
    finally:
        del talo.hass.data["klevra_kaiuttimet"]


async def test_televisio_sammui_juuri(talo, freezer):
    """Ryhmävahti: vain juuri tapahtunut sammutus kertoo, että boksi pysäytti musiikin itse. Kauan kiinni ollut tai katkennut yhteys ei kerro."""
    televisio(talo, "on")
    p = next(x for x in await talo.y.soittimet() if talo.y.entiteetti(x["player_id"]) == "media_player.boksi")
    assert talo.y.sammui(p, 15) is False
    talo.hass.states.async_set("media_player.kauko", "off")
    assert talo.y.sammui(p, 15) is True
    freezer.tick(16)
    assert talo.y.sammui(p, 15) is False
    talo.hass.states.async_set("media_player.kauko", "unavailable")
    assert talo.y.sammui(p, 15) is False
