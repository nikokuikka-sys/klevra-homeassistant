"""🎯 Kaiuttimien tahdistus aidolla Home Assistantilla. Music Assistantin kalibrointi on jäljitelty sen 2.11:n lähdekoodin mukaan: viiveet nollaan
mittauksen ajaksi, kaikki mykäksi, yksi kuuluviin, ja lopuksi kaikki takaisin."""
import asyncio
import json
import types

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import hallinta, kaiuttimet as K, ryhmavahti as R, soittovuoro as SV, tahdistus as T, yhdessa as Y

UUID, SPB = "3fa1c2d4-2222-4333-8444-5555aaaa0002", "spb_020000000002"
TV, SAUNA, KEITTIO = "pltv", "klevra1", "klevra2"
EID = {TV: "media_player.boksi", SAUNA: "media_player.sauna", KEITTIO: "media_player.keittio"}
TVK = f"{SPB}||protocol||sendspin_static_delay"


class MaVirhe(Exception):
    error_code = 999


class Mass:
    def __init__(self):
        self.viive = {TV: 130, SAUNA: 150, KEITTIO: 0}
        self.mykka, self.taso = dict.fromkeys(self.viive, False), {TV: 30, SAUNA: 60, KEITTIO: 25}
        self.avoin, self.yhdessa = {SAUNA, KEITTIO}, True      # `avoin`: Sendspin-yhteys on auki, viivettä voi säätää
        self.istunto = self.nollatut = None
        self.kutsut, self.hylkaa, self.poikki, self.aloitus, self.kesken, self.vaiti = [], None, False, None, asyncio.Event(), False
        self.kasin = set()
        self.ryhma, self.soi, self.ryhmasoitin = {}, {}, None     # {johtaja: [jäsenet]}, {soitin: tila}
        self.server_info = types.SimpleNamespace(server_version="2.11.2")

    def soittimet(self):
        def p(pid, nimi, u, **l):
            return {"player_id": pid, "type": "player", "name": nimi, "available": True, "output_protocols": u, "group_members": [], "synced_to": None,
                    "device_info": {"identifiers": {}}, "playback_state": self.tila(pid), "volume_muted": self.mykka[pid], "volume_level": self.taso[pid], **l,
                    **({"group_members": [pid, *self.ryhma[pid]]} if self.ryhma.get(pid) else {}), **({"active_group": "ryhma1"} if self.ryhmasoitin else {})}
        u = [{"output_protocol_id": UUID, "protocol_domain": "chromecast", "derived_from": None, "available": True}]
        if self.yhdessa:
            u.append({"output_protocol_id": SPB, "protocol_domain": "sendspin", "derived_from": UUID, "available": True})
        return [p(TV, "Boksi", u), *(p(i, n, [{"output_protocol_id": i, "protocol_domain": "sendspin", "derived_from": None, "available": True}]) for i, n in ((SAUNA, "Sauna"), (KEITTIO, "Keittiö")))]

    def tila(self, pid):
        return self.soi.get(next((j for j, js in self.ryhma.items() if pid in js), pid), "idle")

    def liita(self, pid):
        """Music Assistant 2.11.2: models/player_state.py `_can_group_with` ja helpers/shared_playback.py `add_guest_listener`."""
        if self.ryhma.get(pid) and self.tila(pid) in ("playing", "paused"):
            raise MaVirhe(f"Player {pid} can not listen in on this session")
        for js in self.ryhma.values():
            if pid in js:
                js.remove(pid)

    def lopeta(self):
        if self.istunto:
            self.ryhma = {j: list(js) for j, js in self.ennen.items()}
            for p in self.istunto:
                self.viive[p], self.mykka[p] = self.nollatut[p], False
        self.istunto = self.nollatut = None

    async def send_command(self, komento, **t):
        self.kutsut.append((komento, t))
        if self.poikki:
            raise ConnectionError
        if self.hylkaa and self.hylkaa(komento, t):
            raise MaVirhe("Sauna")
        pid = t.get("player_id")
        if komento == "players/all":
            return self.soittimet()
        if komento == "players/cmd/volume_mute":
            self.mykka[pid] = t["muted"]
        elif komento == "players/cmd/volume_set":
            self.taso[pid] = t["volume_level"]
        elif komento == "players/cmd/stop":
            self.soi[pid] = "idle"
        elif komento == "players/cmd/resume":
            self.soi[pid] = "playing"
        elif komento == "config/players/get":
            arvot = {TVK: {"value": self.viive[TV], "default_value": 130}} if pid == TV else {"sendspin_static_delay": {"value": self.viive[pid] or None, "default_value": 0}}
            return {"values": arvot if pid in self.avoin else {}}
        elif komento == "config/players/save":
            for k, v in t["values"].items():
                assert k == (TVK if pid == TV else "sendspin_static_delay")
                self.viive[pid] = v
        elif komento == "sendspin/calibration/eligible_players":
            return [{"player_id": p, "adjustable": p in self.avoin and p not in self.kasin, "silent": self.mykka[p] or self.taso[p] == 0} for p in self.viive if p != TV or self.yhdessa]
        elif komento == "sendspin/calibration/start_session":
            assert t["force"] is True and self.istunto is None
            self.ennen = {j: list(js) for j, js in self.ryhma.items()}
            try:
                for p in t["player_ids"]:
                    self.liita(p)
            except MaVirhe:
                self.ryhma = self.ennen
                raise
            self.istunto, self.nollatut = list(t["player_ids"]), dict(self.viive)
            self.kesken.set()
            for p in self.istunto:
                self.mykka[p] = True
                if p not in self.kasin:
                    self.viive[p] = 0
            if self.aloitus:
                await self.aloitus.wait()
                for p in self.istunto or t["player_ids"]:
                    self.mykka[p] = True
            self.avoin |= set(t["player_ids"])
        elif komento == "sendspin/calibration/stop_session":
            self.lopeta()
        elif self.istunto is None:
            raise MaVirhe("ei istuntoa")
        elif komento == "sendspin/calibration/solo_player":
            self.mykka.update({p: p != pid for p in self.istunto})
        elif komento == "sendspin/calibration/keep_alive":
            return {"streaming": not self.vaiti}
        else:
            raise AssertionError(komento)
        return None

    def nimet(self):
        return [k for k, _ in self.kutsut]


@pytest.fixture
async def talo(hass, monkeypatch):
    for n, v in (("VAHTI_VALI_S", 0.01), ("SYKE_VALI_S", 0.02), ("PALAUTUS_VALI_S", 0.02), ("PALAUTUS_VALI_MAX_S", 0.05)):
        monkeypatch.setattr(T, n, v)
    ma = MockConfigEntry(domain="music_assistant")
    ma.add_to_hass(hass)
    m = Mass()
    ma.runtime_data = types.SimpleNamespace(mass=m)
    r = er.async_get(hass)
    for pid, eid in EID.items():
        r.async_get_or_create("media_player", "music_assistant", pid, suggested_object_id=eid.split(".")[1], config_entry=ma)
    h = hallinta.Hallinta.__new__(hallinta.Hallinta)
    h.hass, h.rajattu, h.jaettu = hass, None, None
    t = types.SimpleNamespace(hass=hass, h=h, m=m, t=T.hae(hass), pois=T.hae(hass).kuuntele())
    yield t
    t.pois()
    m.poikki = m.hylkaa = None
    if m.aloitus:
        m.aloitus.set()
    if t.t.istunto:
        t.t._pyynto = "lopetettu"
        await t.t._ajo


async def aja(t, toiminto, **tiedot):
    try:
        v = await getattr(t.h, "_kaiutin_tahdistus_" + toiminto)(tiedot)
    except hallinta.Hylatty as e:
        return False, {"syy": str(e), **e.tiedot}
    s = json.dumps(v)
    assert UUID not in s and SPB not in s and not any(p in s for p in EID), "laitteen osoite tai soittimen tunnus ei kuulu vastaukseen"
    return True, v


async def tila(t, **tiedot):
    ok, v = await aja(t, "tila", **tiedot)
    assert ok, v
    return v["tahdistus"]


async def kunnes(ehto):
    for _ in range(400):
        if ehto():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("ei toteutunut")


async def aloita(t, *pidt, **lisa):
    ok, v = await aja(t, "aloita", media_playerit=[EID[p] for p in pidt or EID], vahvistettu=True, **lisa)
    assert ok, v
    await kunnes(lambda: t.t.istunto is None or t.t.istunto["tila"] == "valmis")
    return v["istunto"]


async def mittaa(t, erot, hajonta=3, **lisa):
    i = await aloita(t, *erot, **lisa)
    for p in erot:
        assert (await aja(t, "vuoro", istunto=i, media_player=EID[p]))[0]
    ok, v = await aja(t, "tulos", istunto=i, mittaukset=[{"media_player": EID[p], "ero_ms": e, "hajonta_ms": hajonta} for p, e in erot.items()])
    assert ok, v
    await t.t._ajo
    return i


ALKU = {"viive": {TV: 130, SAUNA: 150, KEITTIO: 0}, "taso": {TV: 30, SAUNA: 60, KEITTIO: 25}, "mykka": dict.fromkeys(EID, False)}


def ennallaan(m):
    return m.istunto is None and m.viive == ALKU["viive"] and m.taso == ALKU["taso"] and m.mykka == ALKU["mykka"]


async def test_luku_ei_muuta_mitaan(talo):
    v = await tila(talo)
    assert [(r["media_player"], r["tila"], r["cast"]) for r in v["soittimet"]] == [(EID[TV], "valmis", True), (EID[KEITTIO], "valmis", False), (EID[SAUNA], "valmis", False)]
    assert {k: v[k] for k in v if k != "soittimet"} == dict.fromkeys(("istunto", "loppu", "muutos", "tulos", "entiset", "vaihtelu"))
    assert set(talo.m.nimet()) == {"players/all", "sendspin/calibration/eligible_players"}


async def test_vain_yksi_kuuluu_ja_mittausaani_on_hiljainen(talo):
    i = await aloita(talo)
    assert talo.m.taso == {TV: 30, SAUNA: 40, KEITTIO: 25} and all(talo.m.mykka.values())
    for n, p in enumerate((TV, SAUNA, KEITTIO, TV), 1):
        assert (await aja(talo, "vuoro", istunto=i, media_player=EID[p])) == (True, {"vuoro": n, "kuuluu": EID[p]})
        assert [x for x, v in talo.m.mykka.items() if not v] == [p]
        assert (await tila(talo, istunto=i))["istunto"]["kuuluu"] == EID[p]
    assert (await aja(talo, "lopeta", istunto=i))[0]
    await talo.t._ajo
    assert ennallaan(talo.m) and (await tila(talo))["loppu"] == {"istunto": i, "syy": "lopetettu", "virhe": None}


async def test_ehdotus_ei_muuta_viiveita_ennen_hyvaksyntaa_ja_entiset_palaavat(talo):
    # Viive nollassa: tv 200 ms, sauna 170 ms ja keittiö 20 ms muita kelloa jäljessä. Eniten edellä oleva saa nollan.
    i = await mittaa(talo, {TV: 200.0, SAUNA: 170.4, KEITTIO: 20.0})
    assert ennallaan(talo.m)
    t = (await tila(talo))["tulos"]
    assert t["istunto"] == i and not t["tahdissa"] and not t["kaytossa"]
    assert {r["media_player"]: (r["vanha_ms"], r["uusi_ms"], r["myohassa_ms"], r["hajonta_ms"], r["tapa"]) for r in t["rivit"]} == {
        EID[TV]: (130, 180, 50, 3, "itse"), EID[SAUNA]: (150, 150, 0, 3, "itse"), EID[KEITTIO]: (0, 0, 0, 3, "itse")}
    assert (await aja(talo, "kayta", istunto="vanha"))[1]["syy"] == "ei_tulosta"
    assert (await aja(talo, "kayta", istunto=i)) == (True, {"aloitettu": True})
    await talo.t._muutosajo
    v = await tila(talo)
    assert talo.m.viive == {TV: 180, SAUNA: 150, KEITTIO: 0} and v["tulos"]["kaytossa"] and v["muutos"] == {"laji": "kayta", "tila": "valmis", "virhe": None}
    assert {r["media_player"]: r["viive_ms"] for r in v["entiset"]["rivit"]} == {EID[TV]: 130, EID[SAUNA]: 150, EID[KEITTIO]: 0}
    assert (await aja(talo, "kayta", istunto=i))[1]["syy"] == "ei_tulosta"        # kahdesti painettu ei hävitä entisiä
    assert (await aja(talo, "palauta"))[0]
    await talo.t._muutosajo
    assert ennallaan(talo.m) and (await tila(talo))["entiset"] is None
    assert (await aja(talo, "palauta"))[1]["syy"] == "ei_entisia"


async def test_alle_kymmenen_millisekunnin_ero_on_jo_tahdissa(talo):
    await mittaa(talo, {TV: 139.0, SAUNA: 150.0, KEITTIO: 0.0})
    assert (await tila(talo))["tulos"]["tahdissa"] is True
    await mittaa(talo, {TV: 141.0, SAUNA: 150.0, KEITTIO: 0.0})
    assert (await tila(talo))["tulos"]["tahdissa"] is False


async def test_epavarma_tai_puolikas_tulos_ei_kelpaa(talo):
    i = await aloita(talo)
    rivit = [{"media_player": e, "ero_ms": 1.0, "hajonta_ms": 21 if e == EID[SAUNA] else 1} for e in EID.values()]
    assert (await aja(talo, "tulos", istunto=i, mittaukset=rivit))[1]["syy"] == "epavarma"
    for huono in (rivit[:2], [*rivit, rivit[0]], [{**rivit[0], "ero_ms": 501}, *rivit[1:]], [{**rivit[0], "ero_ms": float("nan")}, *rivit[1:]], None):
        assert (await aja(talo, "tulos", istunto=i, mittaukset=huono))[1]["syy"] == "vaara_pyynto"
    assert talo.t.istunto["tila"] == "valmis"          # samaa istuntoa voi jatkaa


async def test_laite_jota_ei_voi_saataa_saa_luvun_kasin(talo):
    talo.m.kasin = {KEITTIO}
    i = await mittaa(talo, {SAUNA: 100.0, KEITTIO: 160.0})
    r = {x["media_player"]: x for x in (await tila(talo))["tulos"]["rivit"]}
    assert (r[EID[KEITTIO]]["tapa"], r[EID[KEITTIO]]["vanha_ms"], r[EID[KEITTIO]]["uusi_ms"], r[EID[SAUNA]]["uusi_ms"]) == ("kasin", None, 210, 150)
    assert (await aja(talo, "kayta", istunto=i))[0]
    await talo.t._muutosajo
    assert talo.m.viive == ALKU["viive"]


@pytest.mark.parametrize("tapahtuma", ["klevra_palohalytys", "klevra_vesivuoto", "klevra_halytys"])
async def test_halytys_keskeyttaa_heti(talo, tapahtuma):
    i = await aloita(talo)
    await aja(talo, "vuoro", istunto=i, media_player=EID[SAUNA])
    talo.m.kutsut.clear()
    talo.hass.bus.async_fire(tapahtuma, {})
    await talo.t._ajo
    n = talo.m.nimet()
    assert "players/cmd/volume_mute" in n and n.index("players/cmd/volume_mute") < n.index("sendspin/calibration/stop_session")
    assert ennallaan(talo.m)
    v = await tila(talo, istunto=i)
    assert v["istunto"] is None and v["loppu"]["syy"] == ("palohalytys" if "palo" in tapahtuma else "halytys") and v["loppu"]["virhe"]["ohje"]
    assert (await aja(talo, "vuoro", istunto=i, media_player=EID[SAUNA]))[1]["syy"] == "ei_istuntoa"


async def test_kuulutus_klevran_kaiuttimiin_keskeyttaa_ennen_aanta(talo, monkeypatch):
    await aloita(talo)
    k, jarjestys = K.Kaiuttimet.__new__(K.Kaiuttimet), []

    async def http(*_a, **_k):
        jarjestys.append(talo.t._pyynto)
        return 200, {"kaiuttimet": []}
    k.hass, k._http = talo.hass, http
    await k.laheta("muu", avain="sauna_lammin")
    await talo.t._ajo
    assert jarjestys == ["kuulutus"] and ennallaan(talo.m)


async def test_muu_kuulutus_keskeyttaa_mutta_tavallinen_komento_ei(talo):
    SV.hae(talo.hass)
    await aloita(talo)
    talo.hass.bus.async_fire("call_service", {"domain": "light", "service": "turn_on", "service_data": {}})
    await asyncio.sleep(0.05)
    assert talo.t.istunto["tila"] == "valmis"
    talo.hass.bus.async_fire("call_service", {"domain": "music_assistant", "service": "play_announcement", "service_data": {"entity_id": EID[SAUNA]}})
    await talo.t._ajo
    assert ennallaan(talo.m) and talo.t.loppu["syy"] == "kuulutus"
    ok, v = await aja(talo, "aloita", media_playerit=list(EID.values()), vahvistettu=True)
    assert not ok and v["syy"] == "kuulutus"           # kuulutus voi soida vielä


async def test_halytys_kesken_aloituksen_ei_jata_ketaan_mykaksi(talo, monkeypatch):
    monkeypatch.setattr(T, "VAHTI_VALI_S", 0.5)
    talo.m.aloitus = asyncio.Event()
    await aja(talo, "aloita", media_playerit=list(EID.values()), vahvistettu=True)
    await talo.m.kesken.wait()
    talo.hass.bus.async_fire("klevra_palohalytys", {})
    await asyncio.sleep(0.1)
    assert not any(talo.m.mykka.values())                      # heti, ei vasta vahdin kierroksella, vaikka aloitus on yhä kesken
    assert talo.m.istunto is not None
    talo.m.aloitus.set()                                       # aloitus mykistää ne vielä kerran
    await talo.t._ajo
    assert ennallaan(talo.m)


async def test_puhelimen_katoaminen_palauttaa_kaiken(talo, monkeypatch):
    monkeypatch.setattr(T, "PUHELIN_RAJA_S", 0.3)
    i = await aloita(talo)
    for _ in range(8):                                         # luku pitää istunnon auki
        await tila(talo, istunto=i)
        await asyncio.sleep(0.05)
    assert talo.t.istunto["tila"] == "valmis"
    for _ in range(20):                                        # toinen puhelin ei pidä sitä auki
        await tila(talo, istunto="toinen puhelin")
        await asyncio.sleep(0.05)
    assert ennallaan(talo.m) and talo.t.loppu["syy"] == "puhelin_katosi"


def test_viiveen_laskenta():
    a, b, c = "abc"
    # Mallikuva: keittiö 0, eteinen +4 (alle mittaustarkkuuden), olohuone +95
    assert T.laske({a: 0, b: 4, c: 225}, {a: 0, b: 0, c: 130}, {a, b, c}) == ({a: 0, b: 0, c: 225}, {a: 0, b: 4, c: 95})
    # Uuden viiveen jälkeen sama mittaus ei ehdota enää mitään
    assert T.laske({a: 0, b: 4, c: 225}, {a: 0, b: 0, c: 225}, {a, b, c}) == ({a: 0, b: 0, c: 225}, {a: 0, b: 4, c: 0})
    # Lähtöarvoa ei tiedetä tai arvot ovat nousseet liikaa: aikaisin saa nollan
    assert T.laske({a: 20, b: 60}, {a: None, b: 5}, {a, b})[0] == {a: 0, b: 40}
    assert T.laske({a: 20, b: 60}, {a: 990, b: 900}, {a, b})[0] == {a: 0, b: 40}


def test_puhelimen_raja_on_kolmekymmenta_sekuntia():
    assert T.PUHELIN_RAJA_S == 30 and T.TASO_MAX == 40


async def test_mittausaanen_katkeaminen_huomataan(talo):
    await aloita(talo)
    talo.m.vaiti = True
    await talo.t._ajo
    assert ennallaan(talo.m) and talo.t.loppu["syy"] == "katkesi"


async def test_vastaamaton_boksi_perutaan_ennen_pysyvaa_estoa(talo, monkeypatch):
    monkeypatch.setattr(T, "KOE_RAJA_S", 0.05)
    vahdittu = []

    async def vahdi(saa, kesken):
        vahdittu.append(saa(EID[TV]) and kesken(EID[TV]) and not saa("media_player.muu"))
        talo.m.aloitus.set()
    monkeypatch.setattr(Y.hae(talo.hass), "vahdi", vahdi)
    talo.m.aloitus = asyncio.Event()
    await aja(talo, "aloita", media_playerit=list(EID.values()), vahvistettu=True)
    await talo.t._ajo
    assert vahdittu == [True] and talo.t.loppu["syy"] == "ei_vastannut" and ennallaan(talo.m)
    assert next(t for k, t in talo.m.kutsut if k.endswith("start_session"))["player_ids"][-1] == TV


async def test_viiveet_kaikki_tai_ei_mitaan(talo):
    i = await mittaa(talo, {SAUNA: 100.0, KEITTIO: 160.0, TV: 300.0})
    talo.m.hylkaa = lambda k, t: k == "config/players/save" and t["player_id"] == TV
    assert (await aja(talo, "kayta", istunto=i))[0]
    await talo.t._muutosajo
    v = await tila(talo)
    assert ennallaan(talo.m) and v["muutos"]["virhe"]["koodi"] == "ei_muuttunut" and v["entiset"] is None and not v["tulos"]["kaytossa"]


async def test_palautus_jatkuu_taustalla_jos_se_ei_onnistu_heti(talo):
    i = await mittaa(talo, {SAUNA: 100.0, KEITTIO: 160.0, TV: 300.0})
    n = []
    talo.m.hylkaa = lambda k, t: k == "config/players/save" and (n.append(1) or len(n) > 1)     # ensimmäinen onnistuu, loput eivät
    await aja(talo, "kayta", istunto=i)
    await talo.t._muutosajo
    assert talo.t.muutos["virhe"]["koodi"] == "palautus_kesken" and talo.m.viive != ALKU["viive"]
    talo.m.hylkaa = None
    await kunnes(lambda: ennallaan(talo.m) and not talo.t._palautettavaa())


async def test_suljettu_boksi_avataan_viiveen_saatoa_varten(talo):
    i = await mittaa(talo, {SAUNA: 100.0, TV: 300.0})
    talo.m.avoin.discard(TV)                                   # boksin sovellus sulkeutui, kun Niko mietti
    await aja(talo, "kayta", istunto=i)
    await talo.t._muutosajo
    assert talo.t.muutos["tila"] == "valmis" and talo.m.viive == {TV: 350, SAUNA: 150, KEITTIO: 0} and talo.m.istunto is None and talo.m.mykka == ALKU["mykka"]
    assert [t["player_ids"] for k, t in talo.m.kutsut if k.endswith("start_session")][-1] == [TV]


async def test_kesken_jaanyt_mittaus_palautetaan_kaynnistyksessa(talo):
    await aloita(talo)
    talo.t._ajo.cancel()                                       # Home Assistant sammui
    await asyncio.gather(talo.t._ajo, return_exceptions=True)
    assert talo.m.istunto and talo.m.taso[SAUNA] == 40
    uusi = T.Tahdistus(talo.hass)
    uusi._varasto = talo.t._varasto
    talo.hass.data[T.AVAIN] = talo.t = uusi
    await uusi.kaynnistys()
    assert ennallaan(talo.m) and not uusi._palautettavaa()
    talo.m.kutsut.clear()
    await uusi.kaynnistys()
    assert talo.m.kutsut == []


async def test_voimakkuuteen_ei_kosketa_palohalytyksen_aikana_eika_jos_kayttaja_saati_sen(talo, monkeypatch):
    await aloita(talo)
    palo = [True]
    monkeypatch.setattr(Y.hae(talo.hass), "_palo", lambda: palo[0])
    await talo.t._ajo
    assert talo.m.istunto is None and talo.m.taso[SAUNA] == 40 and not any(talo.m.mykka.values())
    talo.m.taso[SAUNA] = 90                                    # hälytys nosti tason
    palo[0] = False
    await kunnes(lambda: not talo.t._palautettavaa())
    assert talo.m.taso[SAUNA] == 90


async def test_voimakkuus_palautuu_vasta_vesivuodon_kuittauksen_jalkeen(talo, monkeypatch):
    await aloita(talo)
    p = types.SimpleNamespace(aktiivinen=False, vuodot={"binary_sensor.vuoto": {}})
    monkeypatch.setitem(talo.hass.data, "klevra_paloturva", types.SimpleNamespace(p=p))
    talo.t.keskeyta("halytys")
    await talo.t._ajo
    talo.m.taso[SAUNA] = 75                                    # vesikuulutuksen voimakkuus
    await asyncio.sleep(0.15)
    assert talo.t._muisti["tasot"] == {SAUNA: 60}, "merkintä jää vuodon ajaksi"
    talo.m.taso[SAUNA] = 40                                    # paloturva palautti tason, jonka se näki mittauksen aikana
    p.vuodot = {}
    await kunnes(lambda: not talo.t._palautettavaa())
    assert talo.m.taso[SAUNA] == 60


async def test_taso_ennen_mittausta(talo):
    e, k = EID[SAUNA], EID[KEITTIO]
    assert talo.t.taso_ennen(e, 0) == 0, "ei mittausta"
    await aloita(talo)
    assert [talo.t.taso_ennen(e, x) for x in (0, 0.4, 0.75)] == [0.6, 0.6, 0.75] and talo.t.taso_ennen(k, 0) == 0.25
    assert talo.t.taso_ennen("media_player.muu", 0) == 0
    talo.t._pyynto = "lopetettu"
    await talo.t._ajo
    assert talo.t.taso_ennen(e, 0) == 0


async def test_esteet_ennen_aloitusta(talo, monkeypatch):
    async def syy(**l):
        return (await aja(talo, "aloita", **{"media_playerit": list(EID.values()), "vahvistettu": True, **l}))[1].get("syy")
    assert await syy(vahvistettu=False) == "vahvista"
    for huono in ([EID[TV]], [EID[TV]] * 2, "x", ["media_player.x", EID[TV]], [None, 1]):
        assert await syy(media_playerit=huono) in ("vaara_pyynto", "ei_loydy")
    monkeypatch.setitem(talo.hass.data, K.AVAIN, types.SimpleNamespace(_hiljaista=lambda: True))
    assert await syy() == "hiljaista"
    talo.m.taso[SAUNA] = 0
    assert await syy(hiljainen_ok=True) == "mykistetty"
    talo.m.taso[SAUNA], talo.m.yhdessa = 60, False
    assert await syy(hiljainen_ok=True) == "ei_yhdessa"
    monkeypatch.setattr(Y.hae(talo.hass), "_palo", lambda: True)
    assert await syy(hiljainen_ok=True) == "palohalytys"
    assert talo.t.istunto is None and "sendspin/calibration/start_session" not in talo.m.nimet() and ennallaan(talo.m)
    talo.h.rajattu = True
    monkeypatch.setattr(type(talo.h), "_koko_koti_estetty", lambda _s: True)
    assert await syy() == "vain_omistaja" and (await aja(talo, "tila"))[1]["syy"] == "vain_omistaja"


async def test_muu_klevra_ei_koske_kaiuttimiin_mittauksen_aikana(talo):
    r = R.Ryhmavahti(talo.hass)
    assert not r._pyydetty([EID[TV]])
    await aloita(talo)
    assert r._pyydetty([EID[TV]])
    with pytest.raises(hallinta.Hylatty, match="kaynnissa"):
        await talo.h._kaiutin_yhdessa_aseta({"media_player": EID[TV], "paalla": False})
    assert (await aja(talo, "aloita", media_playerit=list(EID.values()), vahvistettu=True))[1]["syy"] == "kaynnissa"
    assert (await aja(talo, "palauta"))[1]["syy"] in ("kaynnissa", "ei_entisia")


async def test_koe_yksi_kertoo_muuttuuko_ero_uuden_yhteyden_jalkeen(talo):
    for ero in (100.0, 104.0, 131.0):
        await mittaa(talo, {SAUNA: 20.0, TV: 20.0 + ero})
    v = (await tila(talo))["vaihtelu"]
    assert v == {"maara": 3, "vertailu": EID[SAUNA], "rivit": [{"media_player": EID[TV], "erot": [100, 104, 131], "vaihtelu_ms": 31}]}
    await mittaa(talo, {SAUNA: 0.0, KEITTIO: 5.0})             # toinen pari ei sekoitu
    assert (await tila(talo))["vaihtelu"]["maara"] == 1
    await mittaa(talo, {SAUNA: 20.0, TV: 125.0}, uusi_vertailu=True)
    assert (await tila(talo))["vaihtelu"]["maara"] == 1


async def test_vanha_music_assistant_kerrotaan(talo):
    class InvalidCommand(Exception):
        error_code = 12

    async def vanha(komento, **_t):
        raise InvalidCommand(komento)
    talo.m.send_command = vanha
    assert (await aja(talo, "tila"))[1]["syy"] == "ma_vanha"


async def test_nollattua_viivetta_ei_opita_boksin_omaksi(talo):
    y = Y.hae(talo.hass)
    alku = talo.m.soittimet
    talo.m.soittimet = lambda: [{**p, "active_output_protocol": SPB if p["player_id"] == TV else None} for p in alku()]
    talo.m.avoin.add(TV)
    await y.vahdi(lambda _e: True)
    assert y._muisti["viive"] == {TV: 130}
    await aloita(talo)
    await y.vahdi(lambda _e: True)
    assert talo.m.viive[TV] == 0 and y._muisti["viive"] == {TV: 130}


async def test_viiveita_ei_muuteta_kun_istunto_on_yha_auki(talo):
    i = await aloita(talo)
    talo.m.hylkaa = lambda k, _t: k.endswith("stop_session")
    await aja(talo, "tulos", istunto=i, mittaukset=[{"media_player": e, "ero_ms": 50.0 * n, "hajonta_ms": 1} for n, e in enumerate(EID.values())])
    await talo.t._ajo
    assert all(r["vanha_ms"] is None for r in (await tila(talo))["tulos"]["rivit"])
    await aja(talo, "kayta", istunto=i)
    await talo.t._muutosajo
    assert talo.t.muutos["virhe"]["koodi"] == "palautus_kesken" and "config/players/save" not in talo.m.nimet() and talo.t._muisti["entiset"] is None
    talo.m.hylkaa = None
    await kunnes(lambda: ennallaan(talo.m) and not talo.t._palautettavaa())


# ── Soiva ryhmä (Niko 29.12.2026 klo 18.09: tahdistus kaatui aina, kun Klevran kaiutin johti soivaa ryhmää) ──

def ryhmassa(t, *jasenet, tila="playing"):
    t.m.ryhma, t.m.soi = {SAUNA: list(jasenet)}, {SAUNA: tila}


@pytest.mark.parametrize("tila_", ["playing", "paused"])
async def test_soivan_ryhman_johtaja_otetaan_jasentensa_jalkeen(talo, tila_):
    ryhmassa(talo, KEITTIO, TV, tila=tila_)
    i = await aloita(talo, SAUNA, KEITTIO, TV)
    assert talo.t.istunto and talo.t.istunto["tila"] == "valmis", talo.t.loppu
    assert next(t for k, t in talo.m.kutsut if k.endswith("start_session"))["player_ids"] == [KEITTIO, TV, SAUNA]
    assert (await aja(talo, "lopeta", istunto=i))[0]
    await talo.t._ajo
    assert ennallaan(talo.m) and talo.m.ryhma == {SAUNA: [KEITTIO, TV]} and talo.m.soi == {SAUNA: tila_}
    assert not {"players/cmd/stop", "players/cmd/resume"} & set(talo.m.nimet()), "Music Assistant jatkaa musiikin itse"


@pytest.mark.parametrize("tila_", ["playing", "paused"])
async def test_ryhmassa_joku_mittauksen_ulkopuolelta(talo, tila_):
    ryhmassa(talo, KEITTIO, TV, tila=tila_)
    i = await aloita(talo, SAUNA, KEITTIO)
    assert talo.t.istunto and talo.t.istunto["tila"] == "valmis", talo.t.loppu
    assert (await aja(talo, "lopeta", istunto=i))[0]
    await talo.t._ajo
    assert ennallaan(talo.m) and talo.m.ryhma == {SAUNA: [KEITTIO, TV]} and not talo.t._palautettavaa()
    assert talo.m.soi == {SAUNA: "playing" if tila_ == "playing" else "idle"}, "tauolla ollut ei ala soida itsestään"


async def test_pysaytetty_musiikki_jatkuu_virheen_ja_uudelleenkaynnistyksen_jalkeen(talo):
    ryhmassa(talo, KEITTIO, TV)
    talo.m.hylkaa = lambda k, t: k.endswith("start_session")
    await aloita(talo, SAUNA, KEITTIO)
    await talo.t._ajo
    assert talo.t.loppu["virhe"] and talo.m.soi == {SAUNA: "playing"}
    talo.m.hylkaa = None
    await aloita(talo, SAUNA, KEITTIO)
    assert talo.m.soi == {SAUNA: "idle"}
    talo.t._ajo.cancel()                                       # Home Assistant sammui
    await asyncio.gather(talo.t._ajo, return_exceptions=True)
    uusi = T.Tahdistus(talo.hass)
    uusi._varasto = talo.t._varasto
    talo.hass.data[T.AVAIN] = talo.t = uusi
    await uusi.kaynnistys()
    assert ennallaan(talo.m) and talo.m.soi == {SAUNA: "playing"} and not uusi._palautettavaa()


async def test_musiikki_jatkuu_vaikka_yhteys_katkeaa_hetkeksi(talo):
    ryhmassa(talo, TV)
    i, n = await aloita(talo, SAUNA, KEITTIO), []

    def hylkaa(k, _t):
        if k == "players/cmd/resume" and len(n) < 4:
            n.append(1)
            raise ConnectionError
    talo.m.hylkaa = hylkaa
    assert (await aja(talo, "lopeta", istunto=i))[0]
    await talo.t._ajo
    assert talo.m.soi == {SAUNA: "idle"}
    await kunnes(lambda: talo.m.soi == {SAUNA: "playing"} and not talo.t._palautettavaa())


@pytest.mark.parametrize("koodi,hylkayksia,jatkuu", [(10, 1, True), (10, 99, False), (8, 1, False)])
async def test_hetkellinen_hylkays_ei_jata_musiikkia_pois(talo, koodi, hylkayksia, jatkuu):
    """Poissa oleva tai varattu soitin yritetään uudelleen, tyhjä jono (8) ei."""
    ryhmassa(talo, TV)
    i, n = await aloita(talo, SAUNA, KEITTIO), []

    def hylkaa(k, _t):
        if k == "players/cmd/resume" and len(n) < hylkayksia:
            n.append(1)
            e = MaVirhe("x")
            e.error_code = koodi
            raise e
    talo.m.hylkaa = hylkaa
    assert (await aja(talo, "lopeta", istunto=i))[0]
    await talo.t._ajo
    await kunnes(lambda: not talo.t._palautettavaa())
    assert talo.m.soi == {SAUNA: "playing" if jatkuu else "idle"} and len(n) == min(hylkayksia, T.MUSIIKKI_YRITYKSIA)


async def test_halytys_kesken_palautuksen_ei_kaynnista_musiikkia(talo, monkeypatch):
    ryhmassa(talo, TV)
    i, palo = await aloita(talo, SAUNA, KEITTIO), [False]
    monkeypatch.setattr(Y.hae(talo.hass), "_palo", lambda: palo[0])
    oma = talo.t._tasot_takaisin

    async def tasot():
        await oma()
        palo[0] = True
    monkeypatch.setattr(talo.t, "_tasot_takaisin", tasot)
    assert (await aja(talo, "lopeta", istunto=i))[0]
    await talo.t._ajo
    assert talo.m.soi == {SAUNA: "idle"} and talo.t._muisti["musiikki"]
    monkeypatch.setattr(talo.t, "_tasot_takaisin", oma)
    palo[0] = False
    await kunnes(lambda: talo.m.soi == {SAUNA: "playing"})


async def test_kayttajan_tauko_mittauksen_aikana_pitaa(talo):
    ryhmassa(talo, TV)
    i = await aloita(talo, SAUNA, KEITTIO)
    talo.m.soi[SAUNA] = "paused"
    assert (await aja(talo, "lopeta", istunto=i))[0]
    await talo.t._ajo
    assert talo.m.soi == {SAUNA: "paused"} and not talo.t._palautettavaa()


async def test_poissa_oleva_johtaja_ei_esta_uutta_mittausta_ja_jasenta_odotetaan(talo, monkeypatch):
    ryhmassa(talo, TV)
    i, oma, poissa = await aloita(talo, SAUNA, KEITTIO), talo.m.soittimet, {SAUNA}
    monkeypatch.setattr(talo.m, "soittimet", lambda: [{**p, "available": p["player_id"] not in poissa} for p in oma()])
    talo.t._muisti["tasot"] = {}
    assert (await aja(talo, "lopeta", istunto=i))[0]
    await talo.t._ajo
    assert talo.t._muisti["musiikki"] and talo.m.soi == {SAUNA: "idle"}
    i = await aloita(talo, KEITTIO, TV)
    assert talo.t.istunto["tila"] == "valmis"
    poissa.clear()
    poissa.add(TV)                                             # ryhmän jäsen hetken poissa
    asyncio.get_running_loop().call_later(0.015, poissa.clear)
    paikalla, laheta = [], talo.m.send_command

    async def kuuntele(k, **t):
        if k == "players/cmd/resume":
            paikalla.append(TV not in poissa)
        return await laheta(k, **t)
    monkeypatch.setattr(talo.m, "send_command", kuuntele)
    assert (await aja(talo, "lopeta", istunto=i))[0]
    await talo.t._ajo
    await kunnes(lambda: talo.m.soi == {SAUNA: "playing"})
    assert paikalla == [True]


async def test_odottava_musiikki_ei_muuta_kayttajan_voimakkuutta(talo, monkeypatch):
    """Palohälytys kysyy tason ennen mittausta. Mittaus on ohi, vaikka johtaja on yhä poissa verkosta: 40 % on käyttäjän oma."""
    ryhmassa(talo, TV)
    i = await aloita(talo, SAUNA, KEITTIO)
    assert talo.t.taso_ennen(EID[SAUNA], 0.4) == 0.6
    assert (await aja(talo, "lopeta", istunto=i))[0]
    monkeypatch.setattr(talo.t, "_musiikki_takaisin", lambda: asyncio.sleep(0))
    await talo.t._ajo
    assert talo.t._palautettavaa() and talo.t.taso_ennen(EID[SAUNA], 0.4) == 0.4
    monkeypatch.undo()


async def test_vanha_merkinta_ei_kaynnista_musiikkia(talo):
    ryhmassa(talo, TV)
    await aloita(talo, SAUNA, KEITTIO)
    talo.t._muisti["musiikki"][SAUNA]["aika"] -= T.MUSIIKKI_IKA_S + 1
    talo.t._pyynto = "lopetettu"
    await talo.t._ajo
    assert talo.m.soi == {SAUNA: "idle"} and not talo.t._palautettavaa()


async def test_ryhmasoitin_jatkaa_vaikka_se_nayttaa_viela_soivan(talo, monkeypatch):
    ryhmassa(talo, KEITTIO)
    talo.m.ryhmasoitin, oma, lukuja = True, talo.m.soittimet, []

    def soittimet():
        lukuja.append(1)
        return [*oma(), {"player_id": "ryhma1", "type": "group", "name": "Alakerta", "available": True, "group_members": [], "playback_state": talo.m.soi.get("ryhma1", "playing")}]
    monkeypatch.setattr(talo.m, "soittimet", soittimet)
    i = await aloita(talo, SAUNA, KEITTIO)
    assert (await aja(talo, "lopeta", istunto=i))[0]
    lukuja.clear()
    asyncio.get_running_loop().call_later(0.012, talo.m.soi.update, {"ryhma1": "idle"})      # tila tulee perässä
    await talo.t._ajo
    assert talo.m.soi["ryhma1"] == "playing" and ("players/cmd/resume", {"player_id": "ryhma1"}) in talo.m.kutsut


@pytest.mark.parametrize("teksti,tunnus,ohje", [
    ("Player Keittiö could not be silenced for calibration", "ei_vaimennu", "mittaa muut"),
    ("Player klevra2 can not listen in on this session", "ryhman_johtaja", "Pysäytä musiikki"),
])
async def test_virhe_nimeaa_kaiuttimen_naytolle_mutta_ei_lokiin(talo, caplog, teksti, tunnus, ohje):
    def hylkaa(k, _t):
        if k.endswith("start_session"):
            raise MaVirhe(teksti)
    talo.m.hylkaa = hylkaa
    caplog.set_level("DEBUG")
    await aloita(talo)
    await talo.t._ajo
    v = (await tila(talo))["loppu"]["virhe"]
    assert v["koodi"] == "kaiutin_esti" and v["viesti"] == "Keittiö ei päässyt mukaan mittaukseen." and ohje in v["ohje"] and v["estaneet"] == [EID[KEITTIO]]
    assert v["tekninen"] == {"komento": "sendspin/calibration/start_session", "tyyppi": "MaVirhe", "error_code": 999, "tunnus": tunnus}
    omat = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.klevra")]
    assert any("999" in x and tunnus in x for x in omat) and not any("Keittiö" in x or "klevra2" in x for x in omat)
    assert ennallaan(talo.m)


async def test_voimakkuuden_hylkays_nimeaa_kaiuttimen(talo):
    talo.m.hylkaa = lambda k, t: k == "players/cmd/volume_set" and t["volume_level"] == T.TASO_MAX
    await aloita(talo)
    await talo.t._ajo
    assert talo.t.loppu["virhe"]["viesti"] == "Sauna ei päässyt mukaan mittaukseen." and ennallaan(talo.m)


def test_estajat_pisin_nimi_ensin():
    s = {"a1": {"name": "Sauna"}, "b2": {"name": "Sauna 2"}, "c3": {"name": "Kylpyhuone"}}

    def e(t):
        v = Y.YhdessaVirhe("epaonnistui")
        v.ma_teksti = t
        return T.estajat(v, s)
    assert e("Player Sauna 2 could not be silenced") == ["b2"] and e("Player Sauna could not be silenced") == ["a1"]
    assert sorted(e("Sauna, Kylpyhuone is muted or turned all the way down")) == ["a1", "c3"] and e("Saunatupa") == [] and e("") == []


async def test_suihkun_ajaksi_nostettu_aani_ei_ole_tavallinen(talo):
    """🚿 Mittaus palauttaa tavallisen tason (45), ei suihkun nostamaa (60), ja suihkuääni luovuttaa kaiuttimen mittaukselle."""
    from custom_components.klevra.suihkuaani_ha import AVAIN, SuihkuaaniHa
    from custom_components.klevra.suihkuaani import Ohjain
    s = talo.hass.data[AVAIN] = SuihkuaaniHa(talo.hass)
    s.ohjaimet = {EID[SAUNA]: Ohjain({"ennen": 45, "tavoite": 60}), EID[TV]: Ohjain()}
    i = await aloita(talo)
    assert not s.ohjaimet[EID[SAUNA]].nostettu and s.ohjaimet[EID[SAUNA]].lukko
    assert (await aja(talo, "lopeta", istunto=i))[0]
    await talo.t._ajo
    assert talo.m.taso == {TV: 30, SAUNA: 45, KEITTIO: 25}
