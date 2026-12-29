"""🔊 Kaiutinlisäosa aidolla Home Assistantilla ja oikean HTTP:n yli: asennus ja avain, tilat, haku ja liittäminen ilman osoitteita,
kuulutus puheella ja ilman, saunan kuulutus kodin omasta automaatiosta. Lisäosa on sopimuksen (RAJAPINTA.md v1) mukainen tynkä."""
import asyncio
import io
import json
import logging
import time
import types
import uuid
import wave

import pytest
from aiohttp import web
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import etayhteys, hallinta, kaiuttimet as K

OSOITE_1, OSOITE_2 = "AA:BB:CC:00:00:01", "AA:BB:CC:00:00:02"
AVAIN = "k" * 43


def kaiutin(tunnus, osoite, soitin, nimi="Koe", kuuluu=True):
    return {"tunnus": tunnus, "nimi": nimi, "huone": "Sauna", "malli": "Esimerkki", "osoite": osoite, "osoite_lyhyt": osoite[-5:], "sovitin": "hci0",
            "tila": "yhdistetty", "tila_selite": "Yhdistetty", "soi": False, "voimakkuus": 35, "mykistetty": False, "viive_ms": 0, "akku": None,
            "soitin": {"yhdistetty": True, "tunnus": soitin, "valmistaja": "Klevra Home", "malli": f"Esimerkki ({tunnus})"}, "halytys": {"kuuluu": kuuluu, "syy": None, "selite": "x"}, "virhe": None, "uusi_yritys_s": None}


AANET = [("sauna_lammin", "sauna", "Sauna", "Sauna on lämmin", "sauna"), ("sauna_lampenee", "sauna", "Sauna", "Sauna lämpenee", "sauna"),
         ("pesukone_valmis", "kodinkoneet", "Kodinkoneet", "Pesukone on valmis", "muu"), ("palo_savu", "halytykset", "Hälytykset", "Palohälytys! Savua havaittu", "palo"),
         ("vesivuoto", "halytykset", "Hälytykset", "Vesivuoto", "vesi")]


class Lisaosa:
    def __init__(self):
        self.avain, self.rajapinta, self.pyynnot, self.viive, self.wav_koodi = AVAIN, 1, [], 0, 200
        self.bt, self.varoitus, self.torjuu, self.kunto = None, None, False, None
        self.versio, self.siirto, self.laji = "0.3.1", None, "haku"         # siirto None = vanha lisäosa: osoitetta ei ole
        self.on_jo, self.piilossa = False, []
        self.sointi = False                       # False = vanhempi kuin 0.4.0
        self.sovittimet = [{"tunnus": "hci0", "paalla": True, "huomautus": None}]
        self.aanet, self.valmiit, self.kokeiluvirhe, self.puhuttava = True, set(), None, True        # aanet False = vanha lisäosa: 404 ei_loydy
        self.kaiuttimet = [kaiutin("k_1", OSOITE_1, "soitin-1"), kaiutin("k_2", OSOITE_2, "soitin-2")]
        self.loydetyt = [{"osoite": OSOITE_1, "osoite_lyhyt": OSOITE_1[-5:], "nimi": "Koe", "kuuluvuus": "hyva", "lisatty": False},
                         {"osoite": OSOITE_2, "osoite_lyhyt": OSOITE_2[-5:], "nimi": "Koe", "kuuluvuus": "heikko", "lisatty": True}]

    async def kasittele(self, p):
        polku = p.path.removeprefix("/api/v1")
        if p.headers.get("Authorization") != f"Bearer {self.avain}":
            return web.json_response({"virhe": {"koodi": "ei_lupaa", "viesti": "Ei lupaa.", "ohje": None}}, status=401)
        if self.torjuu:                               # lisäosa 0.1.1: väärältä näyttävä lähettäjä
            return web.json_response({"virhe": {"koodi": "ei_lupaa", "viesti": "Ei lupaa.", "ohje": None}}, status=403)
        runko = await p.read()
        aani = p.content_type == "audio/wav"
        self.pyynnot.append((p.method, polku, dict(p.query) if aani else json.loads(runko) if runko else None, runko if aani else None))
        await asyncio.sleep(self.viive)
        if polku == "/tila":
            return web.json_response({"versio": self.versio, "rajapinta": self.rajapinta, "bluetooth_virhe": self.bt, "sovittimet": self.sovittimet, "kaiuttimet": self.kaiuttimet, "haku": None,
                                      "musiikki": {"tila": "yhdistetty", "selite": "ok"}, "halytys": {"kaikki_kuuluvat": True, "ei_kuulu": [], "palo_kaynnissa": False}})
        if polku == "/aanet" and self.aanet:
            return web.json_response({"kieli": p.query["kieli"], "kielet": ["fi", "sv"], "aanet": [
                {"avain": a, "ryhma": r, "ryhman_nimi": n, "nimi": t, "laji": laji, "teksti": t + ".", **({"puhuttava": f"Tämä on palohälytyksen testi. {t}." if laji == "palo" else t + "."} if self.puhuttava else {}),
                 "valmis": a in self.valmiit} for a, r, n, t, laji in AANET],
                "piilossa": [{"avain": a, "laji": "muu", "teksti": t, "valmis": a in self.valmiit} for a, t in self.piilossa]})
        if self.aanet and polku.endswith("/kokeile") and (p.query.get("aani") or not aani and runko and json.loads(runko).get("aani")):
            if self.kokeiluvirhe:
                return web.json_response({"virhe": {"koodi": self.kokeiluvirhe, "viesti": "Kaiuttimessa on kuulutus käynnissä.", "ohje": None}}, status=409)
            avain = p.query.get("aani") or json.loads(runko)["aani"]
            return web.json_response({"kokeilu": {"aani": avain, "kieli": "fi", "soi": "valmis" if avain in self.valmiit else "puhe", "kesto_s": 3.4,
                                                  "kaiuttimet": [{"tunnus": "k_1", "nimi": "Koe", "kuuluu": True, "syy": None, "selite": None}]}})
        if polku == "/kuulutus":
            avain = not aani and self.aanet and json.loads(runko).get("avain")
            monta = [] if aani else json.loads(runko).get("avaimet") or []
            if (avain and avain not in self.valmiit or set(monta) - set(self.valmiit)) and json.loads(runko)["laji"] != "palo":
                return web.json_response({"virhe": {"koodi": "aani_puuttuu", "viesti": "Ääntä ei ole.", "ohje": None}}, status=409)
            if aani and self.wav_koodi != 200:
                return web.json_response({"virhe": {"koodi": "vaara_pyynto", "viesti": "Ei käy.", "ohje": None}}, status=self.wav_koodi)
            return web.json_response({"kaiuttimet": [{"tunnus": "k_1", "kuuluu": True}, {"tunnus": "k_2", "kuuluu": False, "syy": "varattu"}], "varoitus": self.varoitus,
                                      **({"valmis": bool(avain) and avain in self.valmiit} if self.aanet else {})})
        if polku == "/palo/ohi":
            return web.json_response({"palo_kaynnissa": False})
        if polku == "/haku" or polku.startswith("/tehtavat/"):
            return web.json_response({"tehtava": {"id": "t_1", "laji": self.laji, "tila": "kaynnissa" if self.laji == "haku" else "valmis", "vaihe": "haetaan", "selite": "Etsitään", "jaljella_s": 9,
                                                  "tulos": {"loydetyt": self.loydetyt}, "virhe": None}}, status=202 if polku == "/haku" else 200)
        if polku == "/kaiuttimet" and self.on_jo:
            return web.json_response({"virhe": {"koodi": "on_jo", "viesti": "Kaiutin on jo lisätty.", "ohje": None}}, status=409)
        if polku == "/kaiuttimet":
            return web.json_response({"virhe": {"koodi": "varattu_toisella", "viesti": f"Kaiutin {OSOITE_1} on varattu.", "ohje": "Katkaise yhteys."}}, status=409)
        if polku == "/kaiuttimet/k_1" and p.method == "DELETE":
            return web.json_response({"poistettu": "k_1"})
        if polku == "/kaiuttimet/k_1/siirra" and self.siirto is not None:
            return web.json_response(self.siirto, status=409 if "virhe" in self.siirto else 202)
        if self.sointi and polku == "/syke":
            return web.json_response({"ok": True})
        if self.sointi and polku == "/kaiuttimet/k_1/sointi":
            r = json.loads(runko)
            s = {"basso": 0, "keski": 0, "diskantti": 0, "valinta": None, "tila": "paalla", "selite": f"Käytössä {OSOITE_1}", "raja": 6, "uusi": 1}
            self.kaiuttimet[0]["sointi"] = {**s, **(self.kaiuttimet[0].get("sointi") or {}), **{k: v for k, v in r.items() if k != "vertaa"}}
            return web.json_response({"kaiutin": self.kaiuttimet[0]})
        if polku == "/kaiuttimet/k_1/kunto/alusta" and "mittaus" in (self.kunto or {}):
            return web.json_response(self.kunto)
        if polku == "/kaiuttimet/k_1/kunto" and self.kunto is not None:       # None = 0.1.4: osoitetta ei ole, koodi ei_loydy
            return web.json_response(self.kunto, status=502 if "virhe" in self.kunto else 200)
        if polku == "/kaiuttimet/k_1":
            return web.json_response({"kaiutin": self.kaiuttimet[0]})
        return web.json_response({"virhe": {"koodi": "ei_loydy", "viesti": "Kaiutinta ei löydy.", "ohje": None}}, status=404)

    def kuulutukset(self):
        return [x for x in self.pyynnot if x[1] == "/kuulutus"]


class Supervisor:
    """AddonManagerin tilalla: muistaa tilan, asetukset ja kutsut."""

    def __init__(self, lisaosa, tila="not_installed"):
        self.tila, self.lisaosa, self.kutsut = tila, lisaosa, []
        self.kaupassa_uusi = self.uusi_nakyy = False          # uusi versio näkyy vasta, kun kauppa on haettu
        self.options = {"music_assistant_osoite": "ws://oma:8927/sendspin", "rajapinta_avain": ""}

    async def async_get_addon_info(self):
        return types.SimpleNamespace(state=self.tila, options=dict(self.options), update_available=self.uusi_nakyy)

    async def async_install_addon(self):
        self.kutsut.append("asenna")
        self.tila = "not_running"

    async def async_update_addon(self):
        self.kutsut.append("paivita")
        self.lisaosa.rajapinta, self.lisaosa.torjuu = 1, False
        self.kaupassa_uusi = self.uusi_nakyy = False

    async def async_set_addon_options(self, o):
        self.kutsut.append("asetukset")
        self.options = o

    async def async_start_addon(self):
        self.kutsut.append("kaynnista")
        self.tila, self.lisaosa.avain = "running", self.options["rajapinta_avain"]

    async def async_restart_addon(self):
        self.kutsut.append("uudelleen")
        self.lisaosa.avain = self.options["rajapinta_avain"]


@pytest.fixture
async def talo(hass, monkeypatch, socket_enabled):
    lisaosa = Lisaosa()
    app = web.Application()
    app.router.add_route("*", "/{x:.*}", lisaosa.kasittele)
    ajaja = web.AppRunner(app)
    await ajaja.setup()
    paikka = web.TCPSite(ajaja, "127.0.0.1", 0)
    await paikka.start()
    monkeypatch.setattr(K, "OSOITE", f"http://127.0.0.1:{paikka._server.sockets[0].getsockname()[1]}/api/v1")
    monkeypatch.setattr(K, "SAUNA_KERAYS_S", 0.05)
    monkeypatch.setitem(hallinta.KESKEN, "n", 0)
    sv = Supervisor(lisaosa)
    sv.slug = "x_klevra_kaiuttimet"

    async def slug(_h, lisaa_varasto, lisaosa="?"):
        assert lisaosa == "klevra_kaiuttimet"
        return sv.slug
    monkeypatch.setattr(etayhteys, "lisaosan_slug", slug)

    sv.varastot, sv.kauppaan = ["https://github.com/R7media/klevra-homeassistant/"], "x_klevra_kaiuttimet"

    async def post(polku, json=None, timeout=None):
        assert timeout.total >= 120                  # oletus 10 s ei riitä Raspberryllä
        sv.kutsut.append("kauppa" if polku == "store/reload" else json["repository"])
        sv.uusi_nakyy = sv.kaupassa_uusi
        sv.slug = sv.kauppaan

    async def varastot():
        return [types.SimpleNamespace(source=v) for v in sv.varastot]
    monkeypatch.setattr(etayhteys, "_supervisor", lambda _h: types.SimpleNamespace(store=types.SimpleNamespace(repositories_list=varastot), _client=types.SimpleNamespace(post=post)))
    monkeypatch.setattr(etayhteys, "_hallinta", lambda _h, _s, _n=None: sv)
    hass.config.components.add("hassio")
    kello = [1_800_000_000.0]
    k = K.Kaiuttimet(hass, kello=lambda: kello[0])
    await k.lataa()
    monkeypatch.setitem(hass.data, K.AVAIN, k)
    yield types.SimpleNamespace(k=k, l=lisaosa, sv=sv, kello=kello, h=hallinta.Hallinta(hass))
    k.lopeta()
    await ajaja.cleanup()


@pytest.fixture
async def yhdistetty(talo):
    talo.k._avain, talo.sv.tila = AVAIN, "running"
    assert await talo.k.paivita()
    talo.l.pyynnot.clear()
    return talo


async def aja(t, toiminto, **tiedot):
    """Sama polku kuin palvelimen tehtävällä. Tarkistaa, ettei vastauksessa ole osoitetta eikä avainta."""
    ok, tulos = await t.h.suorita(toiminto, tiedot)
    s = json.dumps(tulos)
    for x in (OSOITE_1, OSOITE_2, OSOITE_1[-5:], OSOITE_2[-5:], "hci0", t.k._avain or AVAIN):
        assert x not in s, (toiminto, x)
    return ok, tulos


# ── Asennus ──────────────────────────────────────────────────────────────

async def test_asennus_omistajan_painalluksesta(hass, talo, hass_storage, caplog):
    caplog.set_level(logging.DEBUG)
    assert (await aja(talo, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == "lisaosa_puuttuu"
    ok, v = await aja(talo, "kaiuttimet_asenna")
    assert not ok and v["syy"] == "vahvista" and talo.sv.kutsut == []
    assert (await aja(talo, "kaiuttimet_asenna", vahvistettu=True)) == (True, {"aloitettu": True})
    assert (await aja(talo, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == "asennus_kaynnissa"
    await talo.k._tyo
    assert talo.sv.kutsut == ["kauppa", "asenna", "asetukset", "kaynnista"]
    avain = talo.sv.options["rajapinta_avain"]
    assert len(avain) >= 32 and avain == hass_storage["klevra.kaiuttimet"]["data"]["avain"]
    assert talo.sv.options["music_assistant_osoite"] == "ws://oma:8927/sendspin"
    s = (await aja(talo, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]
    assert s["tila"] == "kunnossa" and [k["erottelu"] for k in s["kaiuttimet"]] == ["1", "2"]
    for x in (avain, OSOITE_1, OSOITE_1[-5:]):
        assert all(x not in r.getMessage() for r in caplog.records if r.name.startswith("custom_components"))
    assert hallinta.KESKEN["n"] == 0
    # Uusi painallus ei vaihda avainta eikä käynnistä toimivaa uudelleen.
    talo.sv.kutsut.clear()
    await talo.k.asenna()
    await talo.k._tyo
    assert talo.sv.kutsut == [] and talo.k._avain == avain


async def test_avain_vaihtui_ja_vanha_lisaosa(yhdistetty):
    yhdistetty.l.avain = "toinen"
    assert (await aja(yhdistetty, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == "yhdistettava"
    await yhdistetty.k.asenna()
    await yhdistetty.k._tyo
    assert yhdistetty.sv.kutsut == ["kauppa", "asetukset", "uudelleen"]          # ajan tasalla: lisäosaa ei päivitetä
    yhdistetty.sv.kutsut.clear()
    yhdistetty.l.rajapinta, yhdistetty.sv.kaupassa_uusi = 0, True
    assert (await aja(yhdistetty, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == "lisaosa_vanha"
    await yhdistetty.k.asenna()
    await yhdistetty.k._tyo
    assert yhdistetty.sv.kutsut == ["kauppa", "paivita"]


async def test_yhdista_paivittaa_lisaosan_joka_torjuu_klevran(yhdistetty):
    """Nikon koti 27.12.2026: 0.1.1 vastasi oikeallakin avaimella 403, ja 0.1.2 oli jo kaupassa."""
    yhdistetty.sv.options["rajapinta_avain"] = AVAIN
    yhdistetty.l.torjuu, yhdistetty.sv.kaupassa_uusi = True, True
    assert (await aja(yhdistetty, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == "yhdistettava"
    await yhdistetty.k.asenna()
    await yhdistetty.k._tyo
    assert yhdistetty.sv.kutsut == ["kauppa", "paivita"]
    s = (await aja(yhdistetty, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]
    assert s["tila"] not in ("yhdistettava", "lisaosa_vanha") and not s.get("asennusvirhe")


async def test_epaonnistunut_paivitys_ei_jata_lisaosaa_pysahdyksiin(yhdistetty):
    async def rikki():
        raise RuntimeError("levy täynnä")
    sv = yhdistetty.sv
    sv.options["rajapinta_avain"], sv.tila, sv.kaupassa_uusi, sv.async_update_addon = AVAIN, "not_running", True, rikki
    yhdistetty.l.rajapinta = 0
    kaynnista = sv.async_start_addon

    async def ja_vastaa():
        await kaynnista()
        yhdistetty.l.rajapinta = 1
    sv.async_start_addon = ja_vastaa
    await yhdistetty.k.asenna()
    await yhdistetty.k._tyo
    assert sv.kutsut == ["kauppa", "kaynnista"]


async def test_toimivaan_lisaosaan_ei_kosketa(yhdistetty):
    yhdistetty.sv.options["rajapinta_avain"] = AVAIN
    yhdistetty.sv.kaupassa_uusi = yhdistetty.sv.uusi_nakyy = True
    await yhdistetty.k.asenna()
    await yhdistetty.k._tyo
    assert yhdistetty.sv.kutsut == []


async def test_paivitykset_hakee_uudet_versiot_kaupasta(talo, monkeypatch):
    monkeypatch.setattr(hallinta, "KAUPPA_LUKU_S", 0)
    for _ in range(2):
        ok, v = await aja(talo, "paivitykset")
        assert ok and "paivitykset" in v
    assert talo.sv.kutsut == ["kauppa"]                       # toinen avaus heti perään ei hae uudelleen


async def test_paivitykset_ei_kaadu_eika_jaa_odottamaan_kauppaa(talo, monkeypatch):
    async def rikki(_h):
        raise RuntimeError("ei nettiä")

    async def ikuinen(_h):
        await asyncio.Event().wait()
    monkeypatch.setattr(K, "hae_kauppa", rikki)
    assert (await aja(talo, "paivitykset"))[0]
    monkeypatch.setattr(K, "hae_kauppa", ikuinen)
    monkeypatch.setattr(hallinta, "KAUPPA_ODOTUS_S", 0.05)
    talo.h._kauppa_seuraava = 0
    assert (await aja(talo, "paivitykset"))[0]


async def test_asennuksen_virhe_kerrotaan(talo, caplog):
    async def rikki():
        raise RuntimeError("salainen osoite")
    talo.sv.async_install_addon = rikki
    await talo.k.asenna()
    await talo.k._tyo
    s = (await aja(talo, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]
    assert s["tila"] == "lisaosa_puuttuu" and s["asennusvirhe"]["viesti"] == "Asennetaan Klevra Kaiuttimia: ei onnistunut."
    assert "salainen" not in caplog.text


@pytest.mark.parametrize("sv_tila,avain,odotus", [("not_running", None, "lisaosa_pois"), ("running", None, "yhdistettava"), ("installing", None, "asennus_kaynnissa"),
                                                   ("not_running", AVAIN, "lisaosa_pois"), ("running", AVAIN, "lisaosa_ei_vastaa")])
async def test_tila_kun_rajapinta_ei_vastaa(talo, monkeypatch, sv_tila, avain, odotus):
    monkeypatch.setattr(K, "OSOITE", "http://127.0.0.1:9/api/v1")
    talo.sv.tila, talo.k._avain = sv_tila, avain
    assert (await aja(talo, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == odotus
    ok, v = await aja(talo, "kaiutin_kokeile", tunnus="k_1")
    assert not ok and v["syy"] == odotus and v["viesti"]


async def test_sovitin(yhdistetty):
    yhdistetty.l.sovittimet = []
    assert (await aja(yhdistetty, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == "ei_sovitinta"
    yhdistetty.l.sovittimet = [{"tunnus": "hci0", "paalla": False}]
    assert (await aja(yhdistetty, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == "sovitin_pois"
    yhdistetty.l.sovittimet, yhdistetty.l.bt = [], {"koodi": "bluetooth_ei_vastaa", "viesti": f"Bluetooth {OSOITE_1} ei vastaa.", "ohje": "Odota."}
    s = (await aja(yhdistetty, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]
    assert s["tila"] == "bluetooth_ei_vastaa" and s["bluetooth_virhe"]["ohje"] == "Odota."


# ── Haku ja hallinta ─────────────────────────────────────────────────────

async def test_haku_ja_liittaminen_ilman_osoitetta(yhdistetty):
    t = yhdistetty
    ok, v = await aja(t, "kaiutin_haku", kesto_s=20)
    l = v["tehtava"]["loydetyt"]
    assert ok and t.l.pyynnot[-1][:3] == ("POST", "/haku", {"kesto_s": 20}) and [x["erottelu"] for x in l] == ["1", "2"]
    t.l.loydetyt.reverse()                 # järjestys vaihtui kesken haun: numero ja tunnus pysyvät
    assert (await aja(t, "kaiutin_tehtava", id="t_1"))[1]["tehtava"]["loydetyt"] == l
    ok, v = await aja(t, "kaiutin_liita", loyto=l[0]["loyto"], nimi="Koe", huone="Sauna")
    assert t.l.pyynnot[-1][:3] == ("POST", "/kaiuttimet", {"osoite": OSOITE_1, "nimi": "Koe", "huone": "Sauna"})
    assert not ok and v["syy"] == "varattu_toisella" and v["ohje"] == "Katkaise yhteys."
    await aja(t, "kaiutin_liita", loyto=l[0]["loyto"], nimi="Koe", huone="", ylita_suositus=True)
    assert t.l.pyynnot[-1][2]["ylita_suositus"] is True
    t.kello[0] += K.LOYTO_IKA_S
    n = len(t.l.pyynnot)
    ok, v = await aja(t, "kaiutin_liita", loyto=l[0]["loyto"], nimi="Koe", huone="")
    assert not ok and v["syy"] == "loyto_vanhentunut" and len(t.l.pyynnot) == n


async def test_saato_ja_unohtaminen(yhdistetty):
    t = yhdistetty
    assert (await aja(t, "kaiutin_ohjaa", tunnus="k_1", voimakkuus=0, nimi="Ei"))[0]
    assert t.l.pyynnot[-1][:3] == ("PATCH", "/kaiuttimet/k_1", {"voimakkuus": 0})
    assert (await aja(t, "kaiutin_aseta", tunnus="k_1", huone="", voimakkuus=99))[0]
    assert t.l.pyynnot[-1][2] == {"huone": ""}
    n = len(t.l.pyynnot)
    assert (await aja(t, "kaiutin_unohda", tunnus="k_1"))[1]["syy"] == "vahvista"
    assert (await aja(t, "kaiutin_kokeile", tunnus="../kuulutus"))[1]["syy"] == "vaara_pyynto"
    assert len(t.l.pyynnot) == n
    assert await aja(t, "kaiutin_unohda", tunnus="k_1", vahvistus=True) == (True, {"poistettu": "k_1"})
    assert (await aja(t, "kaiutin_yhdista", tunnus="k_9"))[1]["syy"] == "ei_loydy"


async def test_sovittimen_valinta_lisattaessa(yhdistetty):
    t = yhdistetty
    for i, k in enumerate(t.l.kaiuttimet):
        k.update(sovitin="hci0", malli=f"Malli {i}")
    uusi = "00:00:5E:00:53:C3"
    t.l.loydetyt = [{"osoite": uusi, "nimi": "Uusi", "sovitin": "hci1", "kuuluvuus": "hyva", "lisatty": False},
                    {"osoite": OSOITE_1.lower(), "nimi": "Malli 0", "sovitin": "hci1", "kuuluvuus": "hyva", "lisatty": True},
                    {"osoite": "00:00:5E:00:53:D4", "nimi": "MALLI 1", "sovitin": "hci1", "kuuluvuus": "hyva", "lisatty": False}]
    s = (await aja(t, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]
    assert s["lisays_sovitin"] is True
    ok, v = await aja(t, "kaiutin_haku", kesto_s=20, sovitin=1)
    assert ok and t.l.pyynnot[-1][:3] == ("POST", "/haku", {"kesto_s": 20, "sovitin": "hci1"})
    a, b, c = v["tehtava"]["loydetyt"]
    nimi = s["kaiuttimet"][0]["nimi"]
    assert (a["lisatty"], a["kaiutin"], a["samanniminen"], a["siirrettavissa"], a["sovitin"]) == (False, None, None, False, 1)
    assert (b["lisatty"], b["kaiutin"], b["siirrettavissa"]) == (True, {"tunnus": "k_1", "nimi": nimi, "sovitin": 0}, True)
    assert (c["lisatty"], c["kaiutin"], c["samanniminen"]["tunnus"], c["siirrettavissa"]) == (False, None, "k_2", False), "eri osoite voi olla toinen samanlainen kaiutin"
    assert uusi not in str(v) and OSOITE_1 not in str(v).upper()

    n = len(t.l.pyynnot)
    await aja(t, "kaiutin_liita", loyto=a["loyto"], nimi="Koe", huone="")
    assert t.l.pyynnot[-1][2] == {"osoite": uusi, "nimi": "Koe", "huone": "", "sovitin": "hci1"}, "sama sovitin kuin haussa"
    await aja(t, "kaiutin_liita", loyto=a["loyto"], nimi="Koe", huone="", sovitin=1)
    assert t.l.pyynnot[-1][2]["sovitin"] == "hci1" and len(t.l.pyynnot) == n + 2
    assert (await aja(t, "kaiutin_liita", loyto=a["loyto"], nimi="Koe", huone="", sovitin=0))[1]["syy"] == "loyto_vanhentunut"
    t.l.on_jo = True
    ok, v = await aja(t, "kaiutin_liita", loyto=b["loyto"], nimi="Koe", huone="", sovitin=1)
    n += 1
    assert not ok and v["syy"] == "on_jo" and nimi in v["viesti"] and "siirtää" in v["ohje"], "samasta kaiuttimesta ei tule toista"
    for vaara in ("1", True, -1, 1.0, "hci1", 1000):
        assert (await aja(t, "kaiutin_haku", sovitin=vaara))[1]["syy"] == "vaara_pyynto"
        assert (await aja(t, "kaiutin_liita", loyto=a["loyto"], nimi="Koe", huone="", sovitin=vaara))[1]["syy"] == "vaara_pyynto"
    assert len(t.l.pyynnot) == n + 2
    await aja(t, "kaiutin_haku")
    assert t.l.pyynnot[-1][2] == {}, "ilman valintaa kaiutinlisäosa valitsee"
    t.l.loydetyt[1]["sovitin"] = "hci0"
    assert (await aja(t, "kaiutin_haku", sovitin=0))[1]["tehtava"]["loydetyt"][1]["siirrettavissa"] is False, "jo samalla sovittimella"


async def test_siirto_toiselle_sovittimelle(yhdistetty):
    t = yhdistetty
    t.l.sovittimet = [{"tunnus": "hci0", "osoite": OSOITE_1, "nimi": "x", "vayla": "uart", "paalla": True, "yhdistetty": 2, "lisatty": 2, "suositus": 1, "huomautus": None},
                      {"tunnus": "hci1", "osoite": OSOITE_2, "nimi": "x", "vayla": "usb", "paalla": True, "yhdistetty": 0, "lisatty": 0, "suositus": 3, "huomautus": None}]
    s = (await aja(t, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]
    assert s["siirto"] is True and [(x["nro"], x["laji"], x["lisatty"], x["suositus"]) for x in s["sovittimet"]] == [(0, "oma", 2, 1), (1, "usb", 0, 3)]
    assert s["kaiuttimet"][0]["sovitin"] == 0
    t.l.versio = "0.2.1"
    assert (await aja(t, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["siirto"] is False

    t.l.pyynnot.clear()                    # vanha lisäosa: osoitetta ei ole, mutta kaiutin on
    ok, v = await aja(t, "kaiutin_siirra", tunnus="k_1", sovitin=1)
    assert not ok and v["syy"] == "lisaosa_vanha" and "uudemman" in v["viesti"] and "Tila ja päivitys" in v["ohje"]
    assert [p[:2] for p in t.l.pyynnot] == [("POST", "/kaiuttimet/k_1/siirra"), ("GET", "/kaiuttimet/k_1")]
    assert (await aja(t, "kaiutin_siirra", tunnus="k_9", sovitin=1))[1]["syy"] == "ei_loydy", "poistettu kaiutin ei ole vanha lisäosa"

    t.l.siirto = {"virhe": {"koodi": "sovitin_taynna", "viesti": "Täynnä.", "ohje": "Voit silti."}}
    ok, v = await aja(t, "kaiutin_siirra", tunnus="k_1", sovitin=1)
    assert not ok and (v["syy"], v["ohje"]) == ("sovitin_taynna", "Voit silti.") and t.l.pyynnot[-1][2] == {"sovitin": "hci1"}
    t.l.siirto = {"tehtava": {"id": "t_2", "laji": "siirra", "tila": "kaynnissa", "vaihe": "haku", "selite": f"Etsitään {OSOITE_1}", "jaljella_s": 60, "tulos": None, "virhe": None}}
    ok, v = await aja(t, "kaiutin_siirra", tunnus="k_1", sovitin=1, ylita_suositus=True)
    assert ok and v["tehtava"] == {"id": "t_2", "laji": "siirra", "tila": "kaynnissa", "vaihe": "haku", "selite": "Etsitään", "jaljella_s": 60, "loydetyt": [], "kaiutin": None, "virhe": None}
    assert t.l.pyynnot[-1][:3] == ("POST", "/kaiuttimet/k_1/siirra", {"sovitin": "hci1", "ylita_suositus": True})
    n = len(t.l.pyynnot)
    for vaara in ({"tunnus": "k_1"}, {"tunnus": "k_1", "sovitin": OSOITE_2}, {"tunnus": "k_1", "sovitin": "1"}, {"tunnus": "k_1", "sovitin": True}, {"tunnus": "k_1", "sovitin": -1}, {"tunnus": "../tila", "sovitin": 1}):
        assert (await aja(t, "kaiutin_siirra", **vaara))[1]["syy"] == "vaara_pyynto"
    assert len(t.l.pyynnot) == n
    t.l.laji = "siirra"                    # valmis siirto: kaiutinlista luetaan heti uudelleen
    await aja(t, "kaiutin_tehtava", id="t_2")
    assert [p[1] for p in t.l.pyynnot[n:]] == ["/tehtavat/t_2", "/tila"]


async def test_aanen_kunto(yhdistetty):
    t = yhdistetty
    t.l.pyynnot.clear()
    ok, v = await aja(t, "kaiutin_kunto", tunnus="k_1")
    assert not ok and (v["syy"], v["viesti"]) == ("lisaosa_vanha", "Klevra Kaiuttimet pitää päivittää.")
    assert [p[:2] for p in t.l.pyynnot] == [("GET", "/kaiuttimet/k_1/kunto"), ("GET", "/kaiuttimet/k_1")]
    ok, v = await aja(t, "kaiutin_kunto", tunnus="k_9")
    assert not ok and v["syy"] == "ei_loydy", "poistettu kaiutin ei ole vanha lisäosa"

    # Muoto kuten kaiuttimet/kunto.py ja palvelu.py (0.1.5)
    t.l.kunto = {"havainnot": [{"taso": "ei", "teksti": "x" * 1300}, {"taso": "od", "teksti": f"Suoritin on kuormittunut {OSOITE_1}"}, {"taso": "ok", "teksti": "Ehjä."}, {"taso": "uusi", "teksti": "?"}, {"taso": "ok"}],
                 "luvut": {"rssi": -60}, "teksti": f"Klevra Kaiuttimet 0.1.5, äänen kunto\n- Ehjä. {OSOITE_1}\n\nMitattu soittoa: 60 s"}
    t.l.pyynnot.clear()
    ok, v = await aja(t, "kaiutin_kunto", tunnus="k_1")
    assert ok and v == {"kunto": {"havainnot": [{"taso": "ei", "teksti": "x" * 1300}, {"taso": "od", "teksti": "Suoritin on kuormittunut"}, {"taso": "ok", "teksti": "Ehjä."}],
                                  "teksti": "Klevra Kaiuttimet 0.1.5, äänen kunto\n- Ehjä. \n\nMitattu soittoa: 60 s"}}
    assert [p[:2] for p in t.l.pyynnot] == [("GET", "/kaiuttimet/k_1/kunto")]
    ok, v = await aja(t, "kaiutin_kunto_alusta", tunnus="k_1")
    assert not ok and v["syy"] == "lisaosa_vanha" and "Mittauksen aloitus" in v["viesti"]
    assert (await aja(t, "kaiutin_kunto_alusta", tunnus="k_9"))[1]["syy"] == "ei_loydy"
    t.l.kunto = {"virhe": {"koodi": "sisainen", "viesti": "Toiminto ei onnistunut.", "ohje": None}}
    assert (await aja(t, "kaiutin_kunto", tunnus="k_1"))[1]["syy"] == "sisainen", "muu virhe ei ole vanha lisäosa"
    t.l.kunto = {}
    assert (await aja(t, "kaiutin_kunto", tunnus="k_1"))[1]["syy"] == "lisaosa_ei_vastaa"
    n = len(t.l.pyynnot)
    assert (await aja(t, "kaiutin_kunto", tunnus="../tila"))[1]["syy"] == "vaara_pyynto" and len(t.l.pyynnot) == n


async def test_mittaus_alusta_ja_vertailu(yhdistetty):
    """Lisäosa 0.4.1: mittauksen alku, edellinen tulos, neuvo ja lisätiedot nimettyinä kenttinä."""
    t = yhdistetty
    nyt = {"alkoi": 1798463220, "loppui": 1798463760, "soitto_s": 540, "hairio_s": 27, "hairio_pros": 5.0, "sovitin": f"USB-sovitin {OSOITE_1}", "syy": "sovitin"}
    t.l.kunto = {"havainnot": [{"taso": "ok", "teksti": "Ehjä."}], "teksti": "x", "neuvo": f"Siirrä kaiutin. {OSOITE_1}", "mittaus": {**nyt, "osoite": OSOITE_1},
                 "lisatiedot": [{"otsikko": "Signaali", "teksti": "Riittää.", "osoite": OSOITE_1}, {"otsikko": "", "teksti": "x"}, "x"],
                 "edellinen": {**nyt, "hairio_pros": True, "osoite": OSOITE_1}, "luvut": {}}
    siisti = {**nyt, "sovitin": "USB-sovitin"}
    odotus = {"havainnot": [{"taso": "ok", "teksti": "Ehjä."}], "teksti": "x", "neuvo": "Siirrä kaiutin.", "mittaus": siisti,
              "lisatiedot": [{"otsikko": "Signaali", "teksti": "Riittää."}], "edellinen": {k: v for k, v in siisti.items() if k != "syy"} | {"hairio_pros": None}}
    assert await aja(t, "kaiutin_kunto", tunnus="k_1") == (True, {"kunto": odotus})
    assert await aja(t, "kaiutin_kunto_alusta", tunnus="k_1") == (True, {"kunto": odotus})
    assert t.l.pyynnot[-1][:2] == ("POST", "/kaiuttimet/k_1/kunto/alusta")
    t.l.kunto["edellinen"], t.l.kunto["mittaus"]["syy"] = None, "outo"
    v = (await aja(t, "kaiutin_kunto", tunnus="k_1"))[1]["kunto"]
    assert v["edellinen"] is None and v["mittaus"]["syy"] is None
    n = len(t.l.pyynnot)
    assert (await aja(t, "kaiutin_kunto_alusta", tunnus="../tila"))[1]["syy"] == "vaara_pyynto" and len(t.l.pyynnot) == n


async def test_pida_hereilla(yhdistetty):
    """Asetus sovelluksesta lisäosaan ja tieto takaisin. Vanha lisäosa ohittaisi kentän hiljaa, joten se kerrotaan ennen muutosta."""
    t = yhdistetty
    t.l.pyynnot.clear()
    ok, v = await aja(t, "kaiutin_aseta", tunnus="k_1", nimi="Uusi", pida_hereilla=True)
    assert not ok and v["syy"] == "lisaosa_vanha" and v["viesti"] == "Klevra Kaiuttimet pitää päivittää."
    assert [p[0] for p in t.l.pyynnot] == ["GET"], "nimi vaihtui, vaikka asetus ei mennyt läpi"
    assert "pida_hereilla" not in (await aja(t, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["kaiuttimet"][0]

    t.l.kaiuttimet[0].update(pida_hereilla=True, hereilla={"tila": "paalla", "selite": "Pitoääni on päällä.", "huomautus": None, "varoitus": None})
    for arvo in (True, False):
        ok, v = await aja(t, "kaiutin_aseta", tunnus="k_1", pida_hereilla=arvo)
        assert ok and v["kaiutin"]["hereilla"]["tila"] == "paalla"
        assert t.l.pyynnot[-1][:3] == ("PATCH", "/kaiuttimet/k_1", {"pida_hereilla": arvo})
    assert (await aja(t, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["kaiuttimet"][0]["pida_hereilla"] is True
    n = len(t.l.pyynnot)
    for arvo in ("true", 1, 0, []):
        assert not (await aja(t, "kaiutin_aseta", tunnus="k_1", pida_hereilla=arvo))[0]
    assert not (await aja(t, "kaiutin_ohjaa", tunnus="k_1", pida_hereilla=True))[0], "ohjausoikeus ei riitä asetukseen"
    assert len(t.l.pyynnot) == n
    assert (await aja(t, "kaiutin_aseta", tunnus="k_1", viive_ms=50))[0] and t.l.pyynnot[-1][2] == {"viive_ms": 50}
    assert len(t.l.pyynnot) == n + 1, "tavallinen asetus ei kysy ensin"


async def test_sointi(yhdistetty):
    """Sointi sovelluksesta lisäosaan. Vanha lisäosa: kenttää ei ole, ja säätö kertoo päivityksestä."""
    t = yhdistetty
    arvot = {"basso": 4, "keski": 0, "diskantti": -1}
    assert "sointi" not in (await aja(t, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["kaiuttimet"][0]
    ok, v = await aja(t, "kaiutin_sointi", tunnus="k_1", **arvot)
    assert not ok and v["syy"] == "lisaosa_vanha" and "Sointi vaatii" in v["viesti"]
    t.l.pyynnot.clear()
    await t.k._syke()
    assert not t.l.pyynnot, "vanhaan lisäosaan ei ilmoittauduta"

    t.l.sointi = True
    ok, v = await aja(t, "kaiutin_sointi", tunnus="k_1", valinta="bassoa", **arvot)
    assert ok and v["kaiutin"]["sointi"] == {**arvot, "valinta": "bassoa", "tila": "paalla", "selite": "Käytössä", "raja": 6}
    assert t.l.pyynnot[-1][:3] == ("POST", "/kaiuttimet/k_1/sointi", {**arvot, "valinta": "bassoa"})
    await t.k._syke()
    assert t.l.pyynnot[-1][:2] == ("GET", "/syke")
    assert (await aja(t, "kaiutin_sointi", tunnus="k_1", vertaa="ennen"))[0] and t.l.pyynnot[-1][2] == {"vertaa": "ennen"}
    # Home Assistantin käynnistyksen jälkeen lista kertoo soinnista.
    t.k._soinnit = set()
    assert await t.k.paivita() and t.k._soinnit == {"k_1"}
    n = len(t.l.pyynnot)
    for vaara in ({}, {"basso": 1}, {**arvot, "basso": 7}, {**arvot, "basso": 1.0}, {**arvot, "keski": True}, {**arvot, "valinta": "../x"}, {"vertaa": "muu"},
                  {"vertaa": "ennen", "basso": 1}):
        assert (await aja(t, "kaiutin_sointi", tunnus="k_1", **vaara))[1]["syy"] == "vaara_pyynto", vaara
    assert len(t.l.pyynnot) == n
    assert (await aja(t, "kaiutin_sointi", tunnus="k_1", basso=0, keski=0, diskantti=0))[0] and not t.k._soinnit
    n = len(t.l.pyynnot)
    await t.k._syke()
    assert len(t.l.pyynnot) == n, "tasaisesta ei synny liikennettä"
    # Rikkinäinen sointi ei vie kaiutinta hälytyslistalta.
    t.l.kaiuttimet[0]["sointi"] = "rikki"
    assert await t.k.paivita() and [x["kuuluu"] for x in t.k.suorat()] == [True, True]


def test_syke_ehtii_ennen_lisaosan_rajaa():
    """Lisäosa ohittaa soinnin 45 s hiljaisuudesta: yksi menetetty ilmoitus ja seuraavan pisin vastausaika mahtuvat väliin."""
    from pathlib import Path
    lahde = (Path(__file__).parents[1] / "klevra_kaiuttimet/kaiuttimet/sointi.py").read_text()
    assert "\nYHTEYS_S = 45 " in lahde and K.SYKE_VALI.total_seconds() * 2 + K.PYYNTO_RAJA_S < 45


def ma_soitin(hass, uid, valmistaja=None, malli=None, alusta="music_assistant", merkinta=None):
    """Music Assistantin soitin sen omalla tunnuksella (pl…) ja laiterekisterin valmistajalla ja mallilla."""
    m = merkinta or MockConfigEntry(domain=alusta)
    if merkinta is None:
        m.add_to_hass(hass)
    d = dr.async_get(hass).async_get_or_create(config_entry_id=m.entry_id, identifiers={(alusta, uid)}, manufacturer=valmistaja, model=malli, name="Koe")
    return er.async_get(hass).async_get_or_create("media_player", alusta, uid, config_entry=m, device_id=d.id)


async def test_kaiuttimen_soitin_valmistajasta_ja_mallista(hass, yhdistetty):
    async def soittimet():
        return {k["tunnus"]: k["media_player"] for k in (await aja(yhdistetty, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["kaiuttimet"]}
    ma_soitin(hass, "x1", "Klevra Home", "Esimerkki (k_2)", alusta="cast")        # toinen integraatio
    ma_soitin(hass, "pl0", "Muu", "Esimerkki (k_2)")                              # toinen valmistaja
    ma_soitin(hass, "soitin-2", "Muu", "Muu")                                     # sama unique_id ei todista mitään
    assert await soittimet() == {"k_1": None, "k_2": None} and yhdistetty.k.omat() == {}
    vanha = ma_soitin(hass, "pl111111111111", "Klevra Home", "Esimerkki (k_1)")
    uusi = ma_soitin(hass, "pl222222222222", "Klevra Home", "Esimerkki (k_1)")
    hass.states.async_set(vanha.entity_id, "unavailable")
    hass.states.async_set(uusi.entity_id, "idle")
    outo = ma_soitin(hass, "pl333333333333", "Klevra Home", "Toinen")
    assert await soittimet() == {"k_1": uusi.entity_id, "k_2": None}
    assert yhdistetty.k.omat() == {vanha.entity_id: "k_1", uusi.entity_id: "k_1", outo.entity_id: None}
    assert (await aja(yhdistetty, "kaiutin_ohjaa", tunnus="k_1", voimakkuus=5))[1]["kaiutin"]["media_player"] == uusi.entity_id
    for e in (vanha, uusi):
        er.async_get(hass).async_update_entity(e.entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    assert (await soittimet())["k_1"] is None


async def test_kaiuttimen_soitin_protokollan_tunnuksesta(hass, yhdistetty):
    m = MockConfigEntry(domain="music_assistant")
    m.add_to_hass(hass)
    a, b = (ma_soitin(hass, u, "Muu", "Muu", merkinta=m) for u in ("pl1", "pl2"))
    P = types.SimpleNamespace
    m.runtime_data = P(mass=P(players={"pl1": P(protocols=[P(protocol_id="muu"), P(protocol_id="soitin-2")]), "pl2": P()}))
    assert yhdistetty.k.omat() == {a.entity_id: "k_2"} and b.entity_id not in yhdistetty.k.omat()


async def test_ohjauspaneelit(hass, talo, monkeypatch):
    """Näkyvät myös ilman lisäosaa. Vain paneelin oma nimi Music Assistantissa kelpaa, eikä kuulumista väitetä."""
    async def paneelit():
        return (await aja(talo, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["paneelit"]
    assert await paneelit() == []
    m = MockConfigEntry(domain="music_assistant")
    m.add_to_hass(hass)

    def soitin(uid, nimi, alusta="music_assistant"):
        d = dr.async_get(hass).async_get_or_create(config_entry_id=m.entry_id, identifiers={(alusta, uid)}, name=nimi)
        return er.async_get(hass).async_get_or_create("media_player", alusta, uid, suggested_object_id=uid, config_entry=m, device_id=d.id), d
    p, laite = soitin("a", "Ohjauspaneeli")
    soitin("b", "Ohjauspaneelin takana")
    soitin("c", "Ohjauspaneeli", "cast")
    soitin("d", "Keittiö")
    dr.async_get(hass).async_update_device(laite.id, name_by_user="Eteisen paneeli")        # oma nimi Home Assistantissa ei hävitä tunnistusta
    (x,) = await paneelit()
    assert (x["tunnus"], x["nimi"], x["media_player"]) == ("p_" + p.id, "Eteisen paneeli", p.entity_id)
    assert x["halytys"]["kuuluu"] is False and "ei vastaa" in x["halytys"]["selite"]
    hass.states.async_set(p.entity_id, "idle")
    assert (await paneelit())[0]["halytys"] == {"kuuluu": None, "selite": "Ei tiedetä, kuuluuko palohälytys paneelista."}
    pt = types.SimpleNamespace(kaiuttimet=lambda: ([], []), puhe=lambda: ("speak", "tts.x"))
    monkeypatch.setitem(hass.data, "klevra_paloturva", pt)
    assert (await paneelit())[0]["halytys"]["kuuluu"] is False
    pt.kaiuttimet = lambda: ([], [p.entity_id])
    h = (await paneelit())[0]["halytys"]
    assert h["kuuluu"] is None and "ei vahvista" in h["selite"]
    pt.puhe = lambda: None
    assert (await paneelit())[0]["halytys"]["kuuluu"] is False
    pt.puhe = lambda: 1 / 0
    assert await paneelit() is None


PANEELI_ID, PANEELI_TIIVISTE = "A" * 43, "08678901e2da5366a8b9080daaea7dd4"        # sama pari kuin test_soitin_tunnus.py


async def test_uudelleen_nimetty_ohjauspaneeli_tunnistetaan_soittimen_tunnuksesta(hass, talo, monkeypatch):
    """Niko 29.12.2026: paneelin nimi vaihdettiin, ja varoitus palohälytyksestä katosi."""
    P = types.SimpleNamespace
    m = MockConfigEntry(domain="music_assistant")
    m.add_to_hass(hass)
    dr_, er_ = dr.async_get(hass), er.async_get(hass)

    def soitin(uid, nimi, **x):
        d = dr_.async_get_or_create(config_entry_id=m.entry_id, identifiers={("music_assistant", uid)}, name=nimi, **x)
        e = er_.async_get_or_create("media_player", "music_assistant", uid, suggested_object_id=uid, config_entry=m, device_id=d.id)
        hass.states.async_set(e.entity_id, "idle")
        return e.entity_id, d
    eteinen, laite = soitin("up_a", "Eteinen")
    soitin("up_b", "Keittiö")
    m.runtime_data = P(mass=P(players={"up_a": P(protocols=[P(protocol_id=PANEELI_ID)]), "up_b": P(protocols=[P(protocol_id="B" * 43)])}))

    async def tila(**x):
        t = (await aja(talo, "kaiuttimet_tila", **x))[1]["kaiuttimet_tila"]
        return [p["media_player"] for p in t["paneelit"]], [r["media_player"] for r in t["kuulutussoittimet"] if r["paneeli"]], t
    assert (await tila())[0] == [], "nimestä ei arvata"
    assert (await tila(paneelit=["f" * 32, "x", 5, None]))[0] == [] and (await tila(paneelit="roska"))[0] == []
    ma, kuulutus, t = await tila(paneelit=[PANEELI_TIIVISTE])
    assert ma == kuulutus == [eteinen] and t["paneelit"][0]["halytys"]["kuuluu"] is None and t["paneelit"][0]["nimi"] == "Eteinen"
    assert (await tila())[0] == [eteinen], "opittu paneeli muistetaan"
    # Home Assistant käynnistyi uudelleen, eikä Music Assistant ole vielä yhteydessä
    m.runtime_data = None
    uusi = K.Kaiuttimet(hass)
    await uusi.lataa()
    assert [p["media_player"] for p in uusi.paneelit()] == [eteinen] and uusi.on_paneeli(eteinen) and not uusi.on_paneeli("media_player.up_b")


async def test_oletusniminen_paneeli_opitaan_ennen_nimen_vaihtoa(hass, talo):
    P = types.SimpleNamespace
    m = MockConfigEntry(domain="music_assistant")
    m.add_to_hass(hass)
    dr_ = dr.async_get(hass)

    def soitin(uid, nimi, **x):
        d = dr_.async_get_or_create(config_entry_id=m.entry_id, identifiers={("music_assistant", uid)}, name=nimi, **x)
        return er.async_get(hass).async_get_or_create("media_player", "music_assistant", uid, suggested_object_id=uid, config_entry=m, device_id=d.id).entity_id
    paneeli, muu = soitin("up_a", "Ohjauspaneeli"), soitin("up_c", "Ohjauspaneeli 2")
    kaiutin = soitin("up_k", "Ohjauspaneeli kaiutin", manufacturer=K.VALMISTAJA)
    m.runtime_data = P(mass=P(players={"up_a": P(protocols=[P(protocol_id=PANEELI_ID)]), "up_c": P(protocols=None), "up_k": P(protocols=[P(protocol_id="C" * 43)])}))
    await talo.k._paivita_ajastettu()
    assert {p["media_player"] for p in talo.k.paneelit()} == {paneeli, muu} and kaiutin in talo.k.omat(), "Klevran kaiutin ei ole paneeli, vaikka nimi täsmää"
    for uid in ("up_a", "up_c"):
        dr_.async_get_or_create(config_entry_id=m.entry_id, identifiers={("music_assistant", uid)}, name="Eteinen")
    uusi = K.Kaiuttimet(hass)
    await uusi.lataa()
    assert [p["media_player"] for p in uusi.paneelit()] == [paneeli], "vain paneelisovelluksen soitin opitaan nimestä"


async def test_paneelin_viive_tilassa(hass, talo, monkeypatch):
    from custom_components.klevra import yhdessa
    monkeypatch.setattr(K.Kaiuttimet, "paneelit", lambda self: [{"media_player": "media_player.a"}, {"media_player": "media_player.b"}, {"media_player": "media_player.c"}])
    monkeypatch.setattr(K, "VIIVE_RAJA_S", 0.05)

    async def viive(self, eid):
        if eid.endswith("b"):
            raise yhdessa.YhdessaVirhe("ma_ei_vastaa")
        if eid.endswith("c"):
            await asyncio.sleep(5)
        return 80
    monkeypatch.setattr(yhdessa.Yhdessa, "paneelin_viive", viive)
    alku = time.monotonic()
    assert [p["viive_ms"] for p in (await aja(talo, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["paneelit"]] == [80, None, None]
    assert time.monotonic() - alku < 1, "hidas Music Assistant ei jumita sivua"


# ── Kuulutus ─────────────────────────────────────────────────────────────

def _wav():
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"\1\0" * 1600)
    return b.getvalue()


async def test_kuulutus_puheella_ja_ilman(yhdistetty, monkeypatch):
    t = yhdistetty

    async def puhe(*_a):
        return _wav()
    monkeypatch.setattr(K, "puhe_wav", puhe)
    assert await t.k.kuuluta("palo", "Palo", puhe=("speak", "tts.x"), voimakkuus=90) == {"k_1": None, "k_2": "varattu"}
    (_m, _p, kysely, aani), = t.l.kuulutukset()
    assert kysely == {"laji": "palo", "voimakkuus": "90"} and aani == _wav()
    t.l.pyynnot.clear()
    t.l.wav_koodi = 400                       # ääni ei kelvannut → lisäosan oma ääni
    assert (await t.k.kuuluta("palo", "Palo", puhe=("speak", "tts.x")))["k_1"] is None
    assert [x[2] for x in t.l.kuulutukset()] == [{"laji": "palo"}, {"laji": "palo"}] and t.l.kuulutukset()[1][3] is None
    t.l.pyynnot.clear()
    assert await t.k.kuuluta("palo", "Palo", puhe=("speak", "tts.x"), jatkuu=lambda: False) == {} and t.l.pyynnot == []
    # Tyhjä lista ei ole «kaikki».
    assert await t.k.kuuluta("sauna", "Sauna", vain=[]) == {} and t.l.pyynnot == []
    t.l.varoitus = "Ääni ei kelpaa."
    await t.k.kuuluta("palo", "Palo")
    assert t.k.varoitus == "Ääni ei kelpaa."


async def test_hidas_puhe_ei_viivastyta_halytysta(yhdistetty, monkeypatch):
    async def puhe(*_a):
        await asyncio.sleep(30)
    monkeypatch.setattr(K, "puhe_wav", puhe)
    monkeypatch.setattr(K, "PUHE_RAJA_S", 0.05)
    async with asyncio.timeout(3):
        assert await yhdistetty.k.kuuluta("palo", "Palo", puhe=("speak", "tts.x")) == {"k_1": None, "k_2": "varattu"}
    assert yhdistetty.l.kuulutukset()[0][2] == {"laji": "palo"}


async def test_halytyksen_tunnus_ja_toistovali_lahtevat(yhdistetty):
    t = yhdistetty
    await t.k.laheta("palo", _wav(), voimakkuus=90, halytys="123", vali_s=30)
    await t.k.laheta("palo", halytys="123", vali_s=30)
    assert [x[2] for x in t.l.kuulutukset()] == [{"laji": "palo", "voimakkuus": "90", "halytys": "123", "vali_s": "30"}, {"laji": "palo", "halytys": "123", "vali_s": 30}]
    assert await t.k.palo_ohi("123") is True and t.l.pyynnot[-1][1:3] == ("/palo/ohi", {"halytys": "123"})
    assert await t.k.palo_ohi("123", lambda: False) is False


async def test_kuuluu_vain_tuoreesta_tiedosta(hass, yhdistetty, monkeypatch):
    t = yhdistetty
    def kuuluu():
        return [x["kuuluu"] for x in t.k.suorat()]
    assert kuuluu() == [True, True]
    t.kello[0] += K.TUORE_S - 1
    assert kuuluu() == [True, True]
    t.kello[0] += 1
    assert kuuluu() == [False, False] and "ei vastaa" in t.k.suorat()[0]["selite"]
    from custom_components.klevra.paloturva import PaloturvaHallinta
    monkeypatch.setitem(hass.data, "klevra_paloturva", PaloturvaHallinta(hass))
    t.l.kaiuttimet[1]["halytys"]["kuuluu"] = False
    assert await t.k.paivita()
    # Paloturvan tila ei kysy lisäosalta mitään: hidas lisäosa ei saa viivyttää kuittausta.
    t.l.pyynnot.clear()
    t.l.viive = 5
    async with asyncio.timeout(1):
        assert (await aja(t, "palo_tila"))[0] and t.l.pyynnot == []
    tila = (await aja(t, "palo_tila"))[1]["palo"]
    assert [x["kuuluu"] for x in tila["suorat_kaiuttimet"]] == [True, False] and tila["kuulutus_mahdollinen"] is True
    # Epäonnistunut luku: mitään ei väitetä kuuluvaksi, mutta kaiuttimet tunnetaan yhä.
    monkeypatch.setattr(K, "OSOITE", "http://127.0.0.1:9/api/v1")
    assert not await t.k.paivita()
    tila = (await aja(t, "palo_tila"))[1]["palo"]
    assert [x["kuuluu"] for x in tila["suorat_kaiuttimet"]] == [False, False] and tila["kuulutus_mahdollinen"] is False
    # Uudelleenkäynnistyksen jälkeen tallennettu lista ei todista mitään.
    uusi = K.Kaiuttimet(hass, kello=lambda: t.kello[0])
    await uusi.lataa()
    assert [x["kuuluu"] for x in uusi.suorat()] == [False, False]


@pytest.mark.parametrize("rikki", [{"halytys": "kuuluu"}, {"halytys": ["x"]}])
async def test_vaaran_muotoinen_vastaus_on_epaonnistunut_luku(hass, yhdistetty, monkeypatch, rikki):
    from custom_components.klevra.paloturva import PaloturvaHallinta
    t = yhdistetty
    monkeypatch.setitem(hass.data, "klevra_paloturva", PaloturvaHallinta(hass))
    t.l.kaiuttimet[1].update(rikki)
    assert await t.k.paivita() is False
    assert [(x["tunnus"], x["kuuluu"]) for x in t.k.suorat()] == [("k_1", False), ("k_2", False)]
    assert (await aja(t, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == "lisaosa_ei_vastaa"
    ok, r = await aja(t, "palo_tila")
    assert ok and r["palo"]["kuulutus_mahdollinen"] is False
    assert (await aja(t, "palo_testaa"))[1]["syy"] == "ei_kaiuttimia"
    # Lista, joka ei ole lista, samoin.
    t.l.kaiuttimet = 5
    assert await t.k.paivita() is False


async def test_hidas_supervisor_nayttaa_silti_asennuksen(talo, monkeypatch):
    assert K.ESTE_ILMAN_AVAINTA_S <= 6                 # palvelin odottaa 8 s
    monkeypatch.setattr(K, "ESTE_RAJA_S", 0.05)

    async def hidas():
        await asyncio.sleep(0.3)
        return types.SimpleNamespace(state="not_installed", options={})
    monkeypatch.setattr(talo.sv, "async_get_addon_info", hidas)
    t = (await aja(talo, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]
    assert t["tila"] == "lisaosa_puuttuu" and t["seuraava"] == "asenna"
    # Avaimen kanssa aika on jo kulunut lisäosan kysymiseen: lyhyt raja.
    talo.k._avain = AVAIN
    monkeypatch.setattr(K, "OSOITE", "http://127.0.0.1:9/api/v1")
    assert (await aja(talo, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == "lisaosa_ei_vastaa"


async def test_merkinnan_purku_lopettaa_kuuntelun(hass, sauna):
    from custom_components.klevra import yksimerkinta
    await yksimerkinta.pura_hallinnat(hass)
    assert K.AVAIN not in hass.data and sauna.t.k._purut == []
    await sauna.kuuluta("Sauna on lämmin", "media_player.keittio")
    assert await sauna.odota() == []


async def test_hidas_lisaosa_katkaistaan(yhdistetty, monkeypatch):
    monkeypatch.setattr(K, "KUULUTUS_RAJA_S", 0.05)
    yhdistetty.l.viive = 5
    async with asyncio.timeout(3):
        with pytest.raises(K.EiVastaa):
            await yhdistetty.k.kuuluta("palo", "Palo")


@pytest.mark.parametrize("kieli", ["fi", "fi-FI"])
async def test_puhe_home_assistantin_puhepalvelusta(hass, kieli):
    from homeassistant.components import tts
    from homeassistant.config_entries import ConfigFlow
    from homeassistant.setup import async_setup_component
    from pytest_homeassistant_custom_component.common import MockModule, MockPlatform, mock_integration, mock_platform, mock_config_flow

    puhuttu, teksti = [], f"Sauna on lämmin {uuid.uuid4()}"        # HA tallentaa puheen levylle: sama teksti ei menisi moottorille asti

    class Moottori(tts.TextToSpeechEntity):
        _attr_name, _attr_unique_id, _attr_default_language, _attr_supported_languages = "Koe", "koe", kieli, [kieli]

        async def async_get_tts_audio(self, message, language, options):
            puhuttu.append((message, language))
            return "wav", _wav()

    async def merkinta(h, e):
        await h.config_entries.async_forward_entry_setups(e, ["tts"])
        return True

    async def alusta(_h, _e, lisaa):
        lisaa([Moottori()])
    assert await async_setup_component(hass, "tts", {})
    mock_integration(hass, MockModule("koe", async_setup_entry=merkinta))
    mock_platform(hass, "koe.tts", MockPlatform(async_setup_entry=alusta))
    mock_platform(hass, "koe.config_flow")
    e = MockConfigEntry(domain="koe")
    e.add_to_hass(hass)
    with mock_config_flow("koe", ConfigFlow):
        assert await hass.config_entries.async_setup(e.entry_id)
        await hass.async_block_till_done()
    data = await K.puhe_wav(hass, ("speak", "tts.koe"), teksti)
    with wave.open(io.BytesIO(data)) as w:
        assert w.getframerate() == 24000 and w.getnchannels() == 1 and 0.08 < w.getnframes() / 24000 < 0.15      # HA:n muunnin ajettiin
    assert puhuttu == [(teksti, kieli)]
    assert await K.puhe_wav(hass, ("speak", "tts.puuttuu"), "Sauna") is None


# ── Valmiit kuulutukset ──────────────────────────────────────────────────

@pytest.fixture
def puhuja(hass, monkeypatch):
    """Kodin puhepalvelu: kirjaa puhutut tekstit."""
    puhutut = []

    async def puhe(_hass, moottori, t, kieli):
        puhutut.append((t, kieli))
        return _wav() if moottori else None
    monkeypatch.setattr(K, "puhe_wav", puhe)
    monkeypatch.setitem(hass.data, "klevra_paloturva", types.SimpleNamespace(puhe=lambda: ("speak", "tts.x"), kaiuttimet=lambda: ([], []), p=types.SimpleNamespace(aktiivinen=False)))
    return puhutut


async def test_kuulutusten_luettelo(hass, yhdistetty, puhuja):
    t = yhdistetty
    t.l.valmiit = {"pesukone_valmis"}
    assert (await aja(t, "kaiuttimet_asetukset", tapahtumat=["pesukone_valmis"]))[1]["asetukset"]["tapahtumat"] == ["pesukone_valmis"]
    ok, d = await aja(t, "kaiutin_kokeile", luettelo=True)
    x = d["kuulutukset"]
    assert ok and (x["kieli"], x["kielet"], x["puhepalvelu"]) == ("fi", ["fi", "sv"], True) and [r["ryhma"] for r in x["ryhmat"]] == ["sauna", "kodinkoneet", "halytykset"]
    rivit = {k["avain"]: (k["valmis"], k["valittavissa"], k["kaytossa"]) for r in x["ryhmat"] for k in r["kuulutukset"]}
    assert rivit == {"sauna_lammin": (False, False, None), "sauna_lampenee": (False, False, None), "pesukone_valmis": (True, True, True), "palo_savu": (False, False, None),
                     "vesivuoto": (False, False, None)}        # kriittinen: kuulutetaan aina, ei valita
    hass.data.pop("klevra_paloturva")
    assert (await aja(t, "kaiutin_kokeile", luettelo=True))[1]["kuulutukset"]["puhepalvelu"] is False


async def test_kuuntelu_aanitteella_tai_puheella(yhdistetty, puhuja):
    t = yhdistetty
    t.l.valmiit = {"sauna_lammin"}
    ok, d = await aja(t, "kaiutin_kokeile", tunnus="kaikki", aani="sauna_lammin")
    assert ok and d["kokeilu"] == {"aani": "sauna_lammin", "kieli": "fi", "soi": "valmis", "harjoitus": False, "kesto_s": 3.4,
                                   "kaiuttimet": [{"tunnus": "k_1", "nimi": "Koe", "kuuluu": True, "syy": None, "selite": None}]}
    assert t.l.pyynnot[-1] == ("POST", "/kaiuttimet/kaikki/kokeile", {"aani": "sauna_lammin", "kieli": "fi"}, None) and puhuja == []
    ok, d = await aja(t, "kaiutin_kokeile", tunnus="k_1", aani="palo_savu", kieli="sv")
    assert ok and d["kokeilu"]["soi"] == "puhe" and puhuja == [("Tämä on palohälytyksen testi. Palohälytys! Savua havaittu.", "sv")]
    assert t.l.pyynnot[-1] == ("POST", "/kaiuttimet/k_1/kokeile", {"aani": "palo_savu", "kieli": "sv"}, _wav())
    assert t.l.kuulutukset() == []                    # kuuntelu ei koskaan ole hälytys eikä oikea kuulutus


async def test_kuuntelun_virheet(hass, yhdistetty, puhuja):
    t = yhdistetty
    for tiedot in ({"tunnus": "k_1", "aani": "ei_ole"}, {"tunnus": "k_1", "aani": "../x"}, {"tunnus": "k_1", "aani": "sauna_lammin", "kieli": "suomi"}, {"aani": "sauna_lammin"}):
        ok, d = await aja(t, "kaiutin_kokeile", **tiedot)
        assert not ok and d["syy"] == "vaara_pyynto", tiedot
    t.l.kokeiluvirhe = "kaynnissa"
    ok, d = await aja(t, "kaiutin_kokeile", tunnus="k_1", aani="sauna_lammin")
    assert not ok and d["syy"] == "kaynnissa"
    hass.data["klevra_paloturva"].puhe = lambda: None
    ok, d = await aja(t, "kaiutin_kokeile", tunnus="k_1", aani="sauna_lammin")
    assert not ok and d["syy"] == "aani_puuttuu" and d["viesti"]
    # Palohälytystä ei lueta ilman testin alkua.
    hass.data["klevra_paloturva"].puhe = lambda: ("speak", "tts.x")
    t.l.puhuttava = False
    puhuja.clear()
    ok, d = await aja(t, "kaiutin_kokeile", tunnus="k_1", aani="palo_savu")
    assert not ok and d["syy"] == "aani_puuttuu" and puhuja == []
    # Vanha lisäosa soittaisi pelkän merkkiäänen: sitä ei kutsuta.
    t.l.aanet = False
    t.l.pyynnot.clear()
    ok, d = await aja(t, "kaiutin_kokeile", tunnus="k_1", aani="sauna_lammin")
    assert not ok and d["syy"] == "lisaosa_vanha" and [x[1] for x in t.l.pyynnot] == ["/aanet"]
    ok, d = await aja(t, "kaiutin_kokeile", luettelo=True)
    assert not ok and d["syy"] == "lisaosa_vanha"


async def test_tapahtuma_vain_valittuna_ja_hiljaisten_tuntien_ulkopuolella(yhdistetty, puhuja, monkeypatch):
    t = yhdistetty
    t.l.valmiit = {"pesukone_valmis"}

    async def soi(avain):
        t.l.pyynnot.clear()
        ok, d = await aja(t, "kaiutin_kokeile", aani=avain, tapahtuma=True)
        assert ok
        return d["tapahtuma"]["syy"], [x[2:] for x in t.l.kuulutukset()]
    monkeypatch.setattr(t.k, "_hiljaista", lambda: False)
    assert await soi("pesukone_valmis") == ("pois", [])                                  # oletus
    for vaara in (["palo_savu"], ["sauna_lammin"], ["vesivuoto"], "pesukone_valmis", [1]):
        assert not (await aja(t, "kaiuttimet_asetukset", tapahtumat=vaara))[0], vaara
    assert (await aja(t, "kaiuttimet_asetukset", tapahtumat=["pesukone_valmis"]))[0]
    assert await soi("palo_savu") == ("pois", [])
    assert await soi("pesukone_valmis") == (None, [({"laji": "muu", "avain": "pesukone_valmis", "kieli": "fi"}, None)]) and puhuja == []
    assert await soi("vesivuoto") == ("pois", [])                                         # kriittinen ei kulje valinnaisten kautta
    monkeypatch.setattr(t.k, "_hiljaista", lambda: True)
    assert await soi("pesukone_valmis") == ("hiljaiset_tunnit", [])
    await t.k.lataa()                                                                    # valinta säilyy
    assert t.k.asetukset["tapahtumat"] == ["pesukone_valmis"] and t.k.asetukset["sauna_kaikkiin"] is True


async def test_palon_aanite_ja_vanha_lisaosa(yhdistetty):
    t = yhdistetty
    t.l.valmiit = {"palo_savu"}
    x = await t.k.laheta("palo", avain="palo_savu", huoneet=["Keittiö"], halytys="1")
    assert x.valmis is True and t.l.kuulutukset()[-1][2] == {"laji": "palo", "halytys": "1", "avain": "palo_savu", "kieli": "fi", "huoneet": ["Keittiö"]}
    assert (await t.k.laheta("palo", avain="palo_haka")).valmis is False                 # hälytysääni soi, puhe tulee perään
    await t.k.laheta("palo", _wav(), avain="palo_savu", huoneet=["Keittiö", "Eteinen"], halytys="1")
    assert t.l.kuulutukset()[-1][2:] == ({"laji": "palo", "halytys": "1", "avain": "palo_savu", "kieli": "fi", "huoneet": "Keittiö,Eteinen"}, _wav())      # avain kyselyssä, puhe rungossa
    t.l.aanet = False
    assert (await t.k.laheta("palo", avain="palo_savu")).valmis is False


async def test_palon_testikuulutus_ilman_tiedostoja_puhuu_kerran(yhdistetty, puhuja):
    t = yhdistetty
    for vanha in (False, True):
        t.l.aanet = not vanha
        t.l.pyynnot.clear()
        assert (await t.k.kuuluta("muu", "Testi", puhe=("speak", "tts.x"), avain="palo_testi", huoneet=["Eteinen"]))["k_1"] is None
        assert [x[3] for x in t.l.kuulutukset()][-1] == _wav() and len(t.l.kuulutukset()) == (1 if vanha else 2)     # uusi vastasi ensin 409: mitään ei soinut


async def test_sauna_aanitteella(sauna):
    sauna.t.l.valmiit = {"sauna_lammin"}
    await sauna.kuuluta("Sauna on lämmin!", "media_player.keittio")
    assert await sauna.odota() == [{"laji": "sauna", "kaiuttimet": "k_1,k_2", "avain": "sauna_lammin", "kieli": "fi"}]
    # Oma teksti, jolla ei ole äänitettä, luetaan puhepalvelulla sellaisenaan.
    await sauna.kuuluta("Sauna on nyt lämmin, tule saunaan", "media_player.keittio")
    assert (await sauna.odota())[-1] == {"laji": "sauna", "kaiuttimet": "k_1,k_2"}


# ── Bluetoothin luvut ────────────────────────────────────────────────────

async def test_bluetoothin_luvut_ilman_osoitteita_ja_nimia(hass, yhdistetty, monkeypatch):
    from homeassistant.components import bluetooth
    from homeassistant.helpers import device_registry

    t = yhdistetty
    t.l.sovittimet = [{"tunnus": "hci0", "osoite": "00:00:5E:00:53:01", "nimi": "Koti", "vayla": "uart", "paalla": True, "yhdistetty": 1, "lisatty": 2, "suositus": 1}]
    t.l.kaiuttimet[0]["sovitin"], t.l.kaiuttimet[0]["akku"], t.l.kaiuttimet[0]["nimi"], t.l.kaiuttimet[1]["nimi"] = "hci0", 80, "Nikon sauna", "Bluetooth kaiutin"
    t.l.kaiuttimet[1] |= {"yhteys": {"taso": "heikko", "selite": "x", "neuvo": "lahemmas", "signaali_db": -8, "linkin_laatu": 200, "katkoja_min": 3},
                          "bluetooth": {"profiili": "a2dp_sink", "puhelutila": False, "koodekki": "sbc", "bitpool": 53, "bitpool_nyt_enintaan": 38, "lahetys_kbit": 400, "signaali_db": None}}
    t.l.kunto = {"havainnot": [{"taso": "ok", "teksti": "Kunnossa."}, {"taso": "od", "teksti": "Kaiutin Nikon sauna on kaukana."}], "teksti": "x", "luvut": {
        "profiili": "a2dp-sink", "koodekki": "sbc", "bitpool": 35, "rssi": None, "vayla": "uart", "wifi": True, "soitto_s": 600, "radio": "outo", "osoite": OSOITE_1,
        "tilanteet": {"haku": {"s": 1}}, "vuorokausi": {"katkoja": 2, "soitto_s": 3600, "hairioita_s": 5, "seurattu_h": 24}}}

    def skanneri(source, adapter, nimi, haku):
        return types.SimpleNamespace(source=source, adapter=adapter, name=nimi, current_mode=types.SimpleNamespace(value=haku), requested_mode=None, scanning=True, discovered_devices=[1, 2])
    oma, slzb = skanneri("00:00:5E:00:53:01", "hci0", "hci0 (00:00:5E:00:53:01)", "active"), skanneri("00:00:5E:00:53:09", "00:00:5E:00:53:09", "SLZB-06 Nikon koti", "passive")
    anturi = "00:00:5E:00:53:77"
    monkeypatch.setattr(bluetooth, "async_current_scanners", lambda _h: [slzb, oma])
    monkeypatch.setattr(bluetooth, "async_scanner_devices_by_address", lambda _h, a, c: [
        types.SimpleNamespace(scanner=s, advertisement=types.SimpleNamespace(rssi=r)) for s, r in ((oma, -90), (slzb, -61))] if (a, c) == (anturi, False) else [])
    e = MockConfigEntry(domain="koe")
    e.add_to_hass(hass)
    dr = device_registry.async_get(hass)
    d = dr.async_get_or_create(config_entry_id=e.entry_id, connections={("bluetooth", anturi)}, name="Nikon anturi")
    dr.async_get_or_create(config_entry_id=e.entry_id, connections={("bluetooth", "00:00:5E:00:53:78")}, name="Ei kuulu")
    ok, x = await aja_bt(t)
    assert ok and "00:5" not in json.dumps(x).upper() and "Nikon" not in json.dumps(x)
    assert x["sovittimet"] == [{"nro": 1, "vayla": "uart", "paalla": True, "yhdistetty": 1, "lisatty": 2, "suositus": 1}]
    a, b = x["kaiuttimet"]
    assert (a["tunnus"], a["akku"], a["sovitin"], a["tila"], a["koodekki"], a["luvut"]["bitpool"], a["luvut"]["rssi"], a["luvut"]["radio"], a["luvut"]["signaali_db"]) \
        == ("k_1", 80, 1, "musiikki", "sbc", 35, None, None, None)
    assert a["vuorokausi"] == {"katkoja": 2, "soitto_s": 3600, "hairioita_s": 5, "seurattu_h": 24} and a["havainnot"] == [{"taso": "ok", "teksti": "Kunnossa."}]
    from custom_components.klevra.bluetoothkunto import nimeton
    assert nimeton("Kaiutin on kaukana.", ["Kaiutin", "Bluetooth kaiutin", "", None]) and not nimeton("nikon SAUNA katkesi", ["Nikon sauna"])
    assert (a["yhteys"], a["neuvo"]) == (None, None) and (b["yhteys"], b["neuvo"], b["tila"], b["koodekki"]) == ("heikko", "lahemmas", "musiikki", "sbc")       # lisäosa 0.2.1
    assert [b["luvut"][n] for n in ("bitpool", "bitpool_nyt_enintaan", "lahetys_kbit", "signaali_db", "katkoja_min", "laadun_pudotuksia")] == [53, 38, 400, -8, 3, None]
    assert b["havainnot"] is None and set(b["vuorokausi"].values()) == {None}          # mittausta ei saatu: ei tiedossa
    assert x["kuuntelijat"] == [
        {"nro": 1, "laji": "oma", "sovitin": "hci0", "merkki": None, "haku": "active", "kuuntelee": True, "kaiuttimien_sovitin": 1, "laitteita": 2},
        {"nro": 2, "laji": "verkossa", "sovitin": None, "merkki": "slzb", "haku": "passive", "kuuntelee": True, "kaiuttimien_sovitin": None, "laitteita": 2}]
    assert x["anturit"] == [{"laite_id": d.id, "rssi": {"1": -90, "2": -61}}]
    # Lisäosa ei vastaa: kuuntelijat tulevat silti, kaiuttimista ei väitetä mitään.
    t.k._avain = None
    ok, x = await aja_bt(t)
    assert ok and x["kaiuttimet"] is None and x["sovittimet"] is None and len(x["kuuntelijat"]) == 2

    def rikki(_h):
        raise RuntimeError
    monkeypatch.setattr(bluetooth, "async_current_scanners", rikki)
    assert (await aja_bt(t))[1]["kuuntelijat"] is None


async def aja_bt(t):
    ok, d = await t.h.suorita("kaiutin_kunto", {"kaikki": True})
    return ok, d["bluetooth"]


# ── Sauna ────────────────────────────────────────────────────────────────

@pytest.fixture
async def sauna(hass, yhdistetty):
    """k_1 on myös Music Assistantin soitin, k_2 ei. Kodin automaation puhepalvelu on tynkä."""
    e = ma_soitin(hass, "pl111111111111", "Klevra Home", "Esimerkki (k_1)")
    hass.states.async_set(e.entity_id, "idle")
    hass.states.async_set("media_player.ryhma", "idle", {"entity_id": [e.entity_id]})
    kutsut = []

    async def puhu(kutsu):
        kutsut.append(kutsu)
    hass.services.async_register("tts", "speak", puhu)
    hass.services.async_register("media_player", "play_media", puhu)
    yhdistetty.k.asetukset["hiljaiset"] = None
    yhdistetty.k.kaynnista()
    await asyncio.sleep(0.05)
    yhdistetty.l.pyynnot.clear()

    async def kuuluta(teksti, *kohteet):
        await hass.services.async_call("tts", "speak", {"entity_id": "tts.x", "media_player_entity_id": list(kohteet), "message": teksti}, blocking=True)

    async def odota():
        await asyncio.sleep(0.3)
        return [x[2] for x in yhdistetty.l.kuulutukset()]
    return types.SimpleNamespace(kuuluta=kuuluta, odota=odota, kutsut=kutsut, t=yhdistetty, soitin=e.entity_id)


@pytest.mark.parametrize("teksti", ["Sauna lämpenee", "Sauna on lämmin"])
async def test_sauna_kuuluu_puuttuvista_kerran(sauna, teksti):
    # Automaatio kutsuu jokaista kaiutinta erikseen: yksi kuulutus, ja vain kaiuttimeen, johon automaatio ei kuuluta.
    await sauna.kuuluta(teksti, "media_player.keittio")
    await sauna.kuuluta(teksti, sauna.soitin)
    assert await sauna.odota() == [{"laji": "sauna", "kaiuttimet": "k_2"}]
    assert len(sauna.kutsut) == 2
    await sauna.kuuluta(teksti, "media_player.keittio")          # toisto hetken päästä ei soi uudelleen
    assert len(await sauna.odota()) == 1
    sauna.t.kello[0] += 3600
    await sauna.kuuluta(teksti, "media_player.keittio")
    assert len(await sauna.odota()) == 2


async def test_sauna_ryhman_kautta_ja_tavoittamaton(hass, sauna):
    await sauna.kuuluta("Sauna on lämmin", "media_player.ryhma")
    assert (await sauna.odota())[-1]["kaiuttimet"] == "k_2"
    hass.states.async_set(sauna.soitin, "unavailable")
    await sauna.kuuluta("Sauna lämpenee", "media_player.ryhma")
    assert (await sauna.odota())[-1]["kaiuttimet"] == "k_1,k_2"


async def test_sauna_tunnistamaton_klevran_kaiutin_ei_kuuluta_kahdesti(hass, sauna):
    outo = ma_soitin(hass, "pl999999999999", "Klevra Home", "Toinen")          # voi olla k_2
    hass.states.async_set(outo.entity_id, "idle")
    await sauna.kuuluta("Sauna on lämmin", outo.entity_id)
    assert [x["kaiuttimet"] for x in await sauna.odota()] == ["k_1"]


async def test_sauna_kohteena_laite_alue_tai_tunniste(hass, sauna):
    from homeassistant.helpers import area_registry as ar, label_registry as lr
    e = er.async_get(hass).async_get(sauna.soitin)
    alue, tunniste = ar.async_get(hass).async_create("Kylpyhuone"), lr.async_get(hass).async_create("Kaiutin")
    dr.async_get(hass).async_update_device(e.device_id, area_id=alue.id, labels={tunniste.label_id})
    media = {"media_content_id": "media-source://tts/tts.x?message=Sauna+on+l%C3%A4mmin", "media_content_type": "music"}
    for n, kohde in enumerate(({"device_id": e.device_id}, {"area_id": [alue.id]}, {"label_id": tunniste.label_id}, {"entity_id": "all"}), 1):
        sauna.t.kello[0] += 3600
        await hass.services.async_call("media_player", "play_media", {**media, **kohde}, blocking=True)
        kuulutukset = await sauna.odota()
        assert len(kuulutukset) == n and kuulutukset[-1]["kaiuttimet"] == "k_2", kohde
    sauna.t.kello[0] += 3600
    await hass.services.async_call("media_player", "play_media", {**media, "area_id": "muu"}, blocking=True)
    assert (await sauna.odota())[-1]["kaiuttimet"] == "k_1,k_2"


async def test_sauna_asetus_ja_hiljaiset_tunnit(hass, sauna, monkeypatch):
    from homeassistant.util import dt
    t = sauna.t
    async def soi():
        t.kello[0] += 3600
        t.l.pyynnot.clear()
        await sauna.kuuluta("Sauna on lämmin", "media_player.keittio")
        return len(await sauna.odota())
    nyt = dt.now()
    monkeypatch.setattr(dt, "now", lambda *_a: nyt.replace(hour=23, minute=30))
    ok, r = await aja(t, "kaiuttimet_asetukset", hiljaiset={"alku": "23:00", "loppu": "07:00"})
    assert ok and r["asetukset"] == {"sauna_kaikkiin": True, "hiljaiset": {"alku": "23:00", "loppu": "07:00"}, "tapahtumat": [],
                                         "kuulutustaso": None, "soittimet": {}, "katselun_aikana": False, "kuulutuskieli": "fi"} and await soi() == 0
    monkeypatch.setattr(dt, "now", lambda *_a: nyt.replace(hour=12, minute=0))
    assert await soi() == 1
    assert (await aja(t, "kaiuttimet_asetukset", sauna_kaikkiin=False))[0] and await soi() == 0
    # Tallentuu, ja näkyy tilassa.
    uusi = K.Kaiuttimet(hass)
    await uusi.lataa()
    assert uusi.asetukset == {**K.OLETUKSET, "sauna_kaikkiin": False}
    assert (await aja(t, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["asetukset"]["sauna_kaikkiin"] is False
    for huono in ({}, {"sauna_kaikkiin": "ei"}, {"hiljaiset": {"alku": "25:00", "loppu": "07:00"}}, {"sauna_kaikkiin": True, "muu": 1}):
        assert (await aja(t, "kaiuttimet_asetukset", **huono))[1]["syy"] == "vaara_pyynto"
    assert (await aja(t, "kaiuttimet_asetukset", sauna_kaikkiin=True, hiljaiset=None))[0] and await soi() == 1


async def asennettuna(talo):
    await aja(talo, "kaiuttimet_asenna", vahvistettu=True)
    await talo.k._tyo
    return (await aja(talo, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]


async def test_asennus_kun_kauppa_ei_viela_tunne_lisaosaa(talo):
    talo.sv.slug = None                                  # varasto on lisätty etäyhteyttä varten, luettelo on vanha
    assert (await asennettuna(talo))["tila"] == "kunnossa"
    assert talo.sv.kutsut == ["kauppa", "asenna", "asetukset", "kaynnista"]      # kauppa haetaan kerran


async def test_asennus_kun_varastoa_ei_ole(talo):
    talo.sv.slug, talo.sv.varastot = None, ["https://github.com/muu/varasto"]
    assert (await asennettuna(talo))["tila"] == "kunnossa"
    assert talo.sv.kutsut[:2] == [etayhteys.VARASTO, "asenna"]


async def test_asennus_kun_lisaosaa_ei_ole_kaupassa(talo):
    talo.sv.slug = talo.sv.kauppaan = None
    t = await asennettuna(talo)
    assert t["tila"] == "lisaosa_puuttuu" and "ei löytynyt" in t["asennusvirhe"]["viesti"] and t["seuraava"] == "asenna"


async def test_hidas_kaynnistys_ei_ole_virhe_mutta_muu_on(talo, monkeypatch):
    oikea, syy = talo.sv.async_start_addon, [TimeoutError()]

    async def hidas():
        await oikea()
        raise RuntimeError("käynnistys") from syy[0]
    monkeypatch.setattr(talo.sv, "async_start_addon", hidas)
    assert (await asennettuna(talo))["tila"] == "kunnossa" and talo.k._asennusvirhe is None
    talo.sv.tila, talo.k._avain, syy[0] = "not_running", None, ValueError()
    await asennettuna(talo)
    assert talo.k._asennusvirhe["viesti"].startswith("Käynnistetään")


async def test_ohjattu_kayttoonotto_kertoo_seuraavan_vaiheen(yhdistetty, monkeypatch):
    from custom_components.klevra import musiikki
    luvut, m = [], {"vaihe": "asentamatta", "tyo": False}

    async def tila(_h):
        luvut.append(1)
        return {"musiikki": dict(m)}
    monkeypatch.setattr(musiikki, "tila", tila)

    async def seuraava(s=60):
        yhdistetty.kello[0] += s
        return (await aja(yhdistetty, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["seuraava"]
    assert await seuraava() == "musiikki_liita"
    m.update(vaihe="spotify", odottaa_syy="spotify")
    assert await seuraava(1) == "musiikki_liita" and len(luvut) == 1      # sivua kysytään 5 s välein, Supervisoria harvemmin
    assert await seuraava() == "spotify"

    # Hidas vastaus ei viivytä sivua, ja seuraava kysely saa sen.
    async def hidas(_h):
        await asyncio.sleep(0.3)
        return {"musiikki": {"vaihe": "valmis"}}
    monkeypatch.setattr(musiikki, "tila", hidas)
    monkeypatch.setattr(K, "MUSIIKKI_RAJA_S", 0.05)
    assert await seuraava() is None
    await asyncio.sleep(0.4)
    assert await seuraava(1) == "valmis"

    async def rikki(_h):
        raise RuntimeError
    monkeypatch.setattr(musiikki, "tila", rikki)
    assert await seuraava() is None
    yhdistetty.l.kaiuttimet.clear()
    assert await seuraava() == "liita_kaiutin"


async def test_hitaan_lisaosan_syy_ehtii_palvelimen_aikarajaan(yhdistetty, monkeypatch):
    assert K.PYYNTO_RAJA_S + K.ESTE_RAJA_S <= 6
    async def jumissa():
        await asyncio.sleep(30)
    monkeypatch.setattr(yhdistetty.sv, "async_get_addon_info", jumissa)
    monkeypatch.setattr(K, "PYYNTO_RAJA_S", 0.05)
    monkeypatch.setattr(K, "ESTE_RAJA_S", 0.05)
    yhdistetty.l.viive = 5
    async with asyncio.timeout(3):
        assert (await aja(yhdistetty, "kaiuttimet_tila"))[1]["kaiuttimet_tila"]["tila"] == "lisaosa_ei_vastaa"
        assert (await aja(yhdistetty, "kaiutin_kokeile", tunnus="k_1"))[1]["syy"] == "lisaosa_ei_vastaa"


async def test_sauna_kaikki_jo_kohteena(sauna):
    sauna.t.l.kaiuttimet.pop()
    await sauna.kuuluta("Sauna on lämmin", sauna.soitin)
    assert await sauna.odota() == []


async def test_muu_kuulutus_ja_virhe_eivat_hairitse(sauna, monkeypatch, caplog):
    await sauna.kuuluta("Joku on ovella", "media_player.keittio")
    await sauna.kuuluta("Palohälytys! Sauna: savua havaittu. Valmistaudu poistumaan.", "media_player.keittio")
    assert await sauna.odota() == []
    monkeypatch.setattr(K, "OSOITE", "http://127.0.0.1:9/api/v1")
    await sauna.kuuluta("Sauna on lämmin", "media_player.keittio")
    await sauna.odota()
    assert len(sauna.kutsut) == 3 and "Traceback" not in caplog.text


async def test_ilman_lisaosaa_mikaan_ei_muutu(hass, talo):
    talo.k.kaynnista()
    hass.bus.async_fire("call_service", {"domain": "tts", "service": "speak", "service_data": {"message": "Sauna on lämmin", "media_player_entity_id": "media_player.a"}})
    await asyncio.sleep(0.2)
    assert talo.l.pyynnot == []
