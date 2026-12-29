"""🔘 KYTKINTEN YHTEYDET JA PAINALLUKSET, Home Assistant -osa (1.168.0, Niko 27.12.2026 klo 21.40). Laskenta: kytkinkuuntelu.py.

Kaikki kytkimet: ZHA, Zigbee2MQTT, Z-Wave ja tapahtumaentiteetit (Shelly, Matter, Hue …).
🔴 Vain luku ja kuuntelu: ei yhtään ohjausta. Ainoa radioliikenne on yhden kytkimen yhteystaulukon luku, ja sekin vain omistajan aloittamassa
kokeilussa: heti sen kytkimen painalluksen jälkeen, tai jos painallus ei kuulu kotiin, enintään kolme yksittäistä yritystä minuutin aikana.
🔴 Painallukset pysyvät kotona: enintään 7 vuorokautta, vain omistajalle, ei lokiin. Asetus pois poistaa ne heti.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import OrderedDict

from . import kytkinkuuntelu as KK, kytkinoppi as O, laiterekisteri, viisinappi as V
from .laitetunnus import laitekentta

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_kytkinkuuntelu"
VARASTO, TALLENNUS_S = "klevra.kytkinpainallukset", 1800
VALOT = ("light", "switch", "fan")
KONTEKSTEJA, KYTKIMIA, AUTOMAATIOITA = 400, 120, 200
#: Yhteyksien luku, kun kytkimen painallus ei kuulu kotiin (se on sidottu vain valoon): enintään näin monta yksittäistä kyselyä kokeilun aikana.
HILJAA_YRITYKSET_S = (6, 20, 40)
#: Lukuja yhtä kokeilua kohden yhteensä, painalluksesta alkanut mukaan lukien.
LUKUJA = 3
#: Näin monen laitteen välein annetaan Home Assistantille vuoro.
VUORO = 10
LAUKAISIMIA_MAX = 60  # enemmän kuin 12 painiketta ja 5 elettä: ei ole kytkin
KOE_S, KOE_ODOTUS_S, KOE_RIVEJA = 60, 5.0, 50
#: Jatkettu kokeilu («Opeta kytkimet») kestää enintään tämän, ja jokainen jatko antaa korkeintaan KOE_S lisää: ilman palvelimen pyyntöä kuuntelu loppuu.
KOE_ENINTAAN_S = 960
#: Valot, jotka vaihtuivat ilman painallusta, yhdessä kokeilussa kerrallaan.
KOE_IRTO, KOE_IRTO_SAMA = 20, 4
#: Näin tuore rivi voi vielä muuttua (valo vaihtuu enintään REAGOI_S painalluksen jälkeen): sitä ei poisteta, vaikka palvelin on sen nähnyt.
KOE_TUORE_S = 15
#: Muiden kuin valitun kytkimen rivejä yhdessä kokeilussa enintään: valitun painallukset mahtuvat aina.
KOE_MUITA = 20
TAULUKON_SIVUJA, TAULUKON_AIKA_S = 6, 6.0
Z2M = "zigbee2mqtt"
#: Tallentimesta luettavat rivit: Pi 4:n levy ja muisti.
HIST_PAINALLUKSIA, HIST_TILOJA, HIST_KUTSUJA = 3000, 20000, 8000


class KytkinVirhe(Exception):
    """Syykoodi sovellukselle."""


class _Koe:
    def __init__(self, nyt, laite, lue, opeta=False):
        self.opeta = opeta and laite is not None      # opettaminen: valitun kytkimen rivit saavat raakalaukaisimen, myös tuntematon komento
        self.id = f"{int(nyt * 1000):x}"
        self.alku, self.asti, self.laite = nyt, nyt + KOE_S, laite
        self.yhteydet = "odottaa_painallusta" if lue else None
        self.luvut, self.lukee, self.irto_katkaistu = 0, False, False
        self.rivit, self.irto, self.nro, self.versio, self.muuttui = [], [], 0, 0, asyncio.Event()

    def uusi_id(self):
        """Juokseva numero: sama rivi pitää tunnuksensa, vaikka vanhimmat poistuvat."""
        self.nro += 1
        return self.nro

    def kuittaa(self, versio, nyt):
        """Palvelin on saanut kaiken tähän versioon asti. Vanhimmat valmiit rivit pois, jotta katto ei täyty. Vain alusta: järjestys säilyy."""
        for l in (self.rivit, self.irto):
            while l and l[0]["versio"] <= versio and nyt - l[0]["t"] > KOE_TUORE_S:
                del l[0]

    def kerro(self, rivi=None):
        self.versio += 1
        if rivi is not None:
            rivi["versio"] = self.versio
        self.muuttui.set()
        self.muuttui = asyncio.Event()


class Kytkinkuuntelu:
    def __init__(self, hass):
        from homeassistant.helpers.storage import Store

        self.hass, self.loki = hass, KK.Loki()
        self.varasto = Store(hass, 1, VARASTO, private=True)
        self.kaytossa, self.taulut, self.historia = True, {}, None
        self.opit, self.opit_tiiviste = {}, None      # opetetut kytkinmallit (kytkinoppi.py)
        self._irrota, self._kutsut, self._painallukset, self._automaatiot = [], OrderedDict(), OrderedDict(), OrderedDict()
        self._z2m_nimet, self._z2m, self._z2m_koe = {}, None, None
        self._koe, self._ladattu, self._tallennus = None, False, None
        self._lukko, self._lukutehtava = asyncio.Lock(), None
        self._levy = asyncio.Lock()           # sisältö luetaan lukon sisällä: viivästetty tallennus ei kirjoita vanhaa karttaa uuden päälle

    # ── Elinkaari ──────────────────────────────────────────────────────────

    async def kaynnista(self):
        if not self._ladattu:
            try:
                d = await self.varasto.async_load() or {}
            except Exception as e:  # noqa: BLE001  rikkinäinen varasto ei estä kuuntelua
                _LOGGER.warning("Klevra: kytkinten painalluksia ei saatu luettua (%s)", type(e).__name__)
                d = {}
            self.kaytossa = d.get("kaytossa") is not False
            self.taulut = d.get("taulut") if isinstance(d.get("taulut"), dict) else {}
            self.historia = d.get("historia")
            o = d.get("opit") if isinstance(d.get("opit"), dict) else {}
            self.opit = O.tarkista(o.get("mallit")) or {}
            self.opit_tiiviste = o.get("tiiviste") if self.opit or o.get("mallit") == [] else None      # hylätty varasto: palvelin lähettää uudelleen
            if self.kaytossa:
                self.loki.lataa(d.get("loki"), time.time())
            self._ladattu = True
        if self.kaytossa:
            self._kuuntele()

    def lopeta(self):
        for x in self._irrota:
            x()
        self._irrota, self._tallennus = [], None
        if self._lukutehtava is not None:
            self._lukutehtava.cancel()
            self._lukutehtava = None

    async def talleta(self):
        async with self._levy:
            await self.varasto.async_save(self._sisalto())

    async def poista(self):
        self.lopeta()
        self.loki.tyhjenna()
        self.taulut, self.historia, self._koe, self._ladattu = {}, None, None, False
        self.opit, self.opit_tiiviste = {}, None
        await self.varasto.async_remove()

    def _opit_laitteille(self, rek):
        """{laite_id: opetettu kartta}. Rekisteri käydään läpi vain, kun kodissa on opetettuja malleja."""
        return {x.id: o for x in laiterekisteri.kaikki_laitteet(self.hass, rek) if (o := self._oppi(x.id))} if self.opit else {}

    def _sisalto(self, opit=None, tiiviste=None):
        o, t = (self.opit, self.opit_tiiviste) if opit is None else (opit, tiiviste)
        self.loki.rajaa(time.time())
        return {"kaytossa": self.kaytossa, "taulut": self.taulut, "historia": self.historia, "loki": self.loki.vie() if self.kaytossa else None,
                "opit": {"tiiviste": t, "mallit": [{"avain": k, "painikkeet": v} for k, v in o.items()]}}

    @staticmethod
    def tarkista_mallit(mallit, tiiviste):
        uudet = O.tarkista(mallit)
        if uudet is None or not re.fullmatch(r"[0-9a-f]{8,64}", str(tiiviste or "")):
            raise KytkinVirhe("arvo_ei_kelpaa")
        return uudet

    async def aseta_mallit(self, mallit, tiiviste):
        """Kodin opetetut kytkinmallit palvelimelta. Korvaa edelliset. Ei ohjaa eikä lähetä laitteille mitään.

        🔴 Levy ensin, muisti vasta sitten: muuten uudelleenkäynnistys palauttaisi vanhat painikkeet, vaikka palvelin sai uuden tiivisteen.
        Home Assistantin varasto vain kirjaa kirjoitusvirheen lokiin, joten tallennus luetaan takaisin."""
        uudet, tiiviste = self.tarkista_mallit(mallit, tiiviste), str(tiiviste)
        async with self._levy:
            await self.varasto.async_save(self._sisalto(uudet, tiiviste))
            o = (await self.varasto.async_load() or {}).get("opit")
            if not isinstance(o, dict) or o.get("tiiviste") != tiiviste or O.tarkista(o.get("mallit")) != uudet:
                raise KytkinVirhe("tallennus_ei_onnistunut")
            self.opit, self.opit_tiiviste = uudet, tiiviste
        return {"tiiviste": self.opit_tiiviste, "malleja": len(self.opit)}

    def _oppi(self, laite_id, opit=None):
        """Laitteen opetettu kartta tai None. IKEAn viisipainikkeinen tunnetaan ilmankin. `opit` = vielä tallentamaton kartta."""
        opit = self.opit if opit is None else opit
        if not opit:
            return None
        laite = self._rekisteri().async_get(str(laite_id or ""))
        if laite is None or V.onko(laitekentta(laite, "model")):
            return None
        return next((opit[a] for a in O.avaimet(laite.id, laitekentta(laite, "manufacturer"), laitekentta(laite, "model")) if a in opit), None)

    def _myohemmin(self):
        # 🔴 async_delay_save siirtää kirjoitusta joka kutsulla: vain yksi odottava tallennus, jotta ahkera koti tallentuu, mutta levyä säästetään.
        if self._tallennus is None:
            from homeassistant.helpers.event import async_call_later

            async def _nyt(_t):
                self._tallennus = None
                await self.talleta()

            self._tallennus = async_call_later(self.hass, TALLENNUS_S, _nyt)
            self._irrota.append(lambda: self._tallennus and self._tallennus())

    async def aseta(self, kaytossa):
        self.kaytossa = bool(kaytossa)
        if self.kaytossa:
            self._kuuntele()
        else:
            self.lopeta()
            self.loki.tyhjenna()
            self._painallukset.clear()
            # 🔴 Poistettu ei palaa: tallentimen rivejä (myös seurannan poissaolon ajalta) ei lueta, kun seuranta otetaan taas käyttöön.
            self.historia, self._koe = "tyhjennetty", None
        await self.talleta()
        return {"kaytossa": self.kaytossa}

    def _kuuntele(self):
        if self._irrota:
            return
        from homeassistant.const import EVENT_CALL_SERVICE, EVENT_HOMEASSISTANT_STOP, EVENT_STATE_CHANGED
        from homeassistant.core import callback

        bus = self.hass.bus
        if self.loki.alkoi is None:
            self.loki.alkoi = time.time()
        # Merkinnän uudelleenlataus ei lue varastoa: tauon yli auki jääneet katkot suljetaan täällä, ja yhä poissa olevat avataan nykyisestä tilasta.
        self.loki.sulje_katkot(time.time())
        for s in self.hass.states.async_all(VALOT):
            if s.state == "unavailable":
                self.loki.katko(time.time(), s.entity_id, True)

        @callback
        def _suodata(data):
            return data["entity_id"].partition(".")[0] in ("light", "switch", "fan", "event", "binary_sensor")

        self._irrota = [
            bus.async_listen("zha_event", callback(lambda e: self._viesti(e, KK.zha_painallus(e.data, self._viisi(e.data.get("device_id")), self._oppi(e.data.get("device_id"))), O.raaka(e.data)))),
            bus.async_listen("zwave_js_value_notification", callback(lambda e: self._viesti(e, KK.zwave_painallus(e.data)))),
            bus.async_listen(EVENT_CALL_SERVICE, callback(lambda e: self._kutsu(e))),
            bus.async_listen("automation_triggered", callback(lambda e: self._automaatio(e))),
            bus.async_listen(EVENT_STATE_CHANGED, callback(lambda e: self._tila(e)), event_filter=_suodata),
            bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._sammuu),
        ]
        self._lukutehtava = self.hass.async_create_background_task(self._alku(), "klevra_kytkinhistoria")

    async def _sammuu(self, _e):
        await self.talleta()

    async def _alku(self):
        """Zigbee2MQTT:n painallukset ja kerran tallentimen vanhat tapahtumat. Taustalla: ei hidasta käynnistystä."""
        await self._z2m_kuuntele()
        if self.historia is None:
            await self.lue_historia()

    # ── Tapahtumat ─────────────────────────────────────────────────────────

    @staticmethod
    def _muista(kartta, avain, arvo):
        kartta[avain] = arvo
        while len(kartta) > KONTEKSTEJA:
            kartta.popitem(last=False)

    def _kutsu(self, e):
        if e.data.get("domain") in ("light", "switch", "fan", "homeassistant", "scene", "script", "group", "automation"):
            self._muista(self._kutsut, e.context.id, e.context.parent_id)

    def _automaatio(self, e):
        self._muista(self._kutsut, e.context.id, e.context.parent_id)
        self._muista(self._automaatiot, e.context.id, e.data.get("entity_id"))

    def _viisi(self, laite_id):
        """Onko laite IKEAn viisipainikkeinen kaukosäädin (viisinappi.py)?"""
        return V.onko(laitekentta(self._rekisteri().async_get(str(laite_id or "")), "model"))

    def _viesti(self, e, p, raaka=None):
        laite = e.data.get("device_id")
        if p and laite:
            self._painettu(e.time_fired_timestamp, str(laite), p["kanava"], p["tapa"], e.context.id, raaka)
        elif laite:
            self._opetettava(e.time_fired_timestamp, str(laite), raaka)

    def _opetettava(self, t, laite, raaka):
        """Opetettavan kytkimen tuntematon painallus: vain kokeilun riville, ei historiaan eikä oppimiseen."""
        k = self._koe
        if raaka and k and k.opeta and k.laite == laite and k.alku - 1 <= t <= k.asti and len(k.rivit) < KOE_RIVEJA:
            k.rivit.append({"id": k.uusi_id(), "laite": laite, "kanava": raaka.get("kanava"), "tapa": "muu", "t": t, "valot": [], "sekava": False, "lahella": False, "raaka": raaka})
            k.kerro(k.rivit[-1])

    def _painettu(self, t, laite, kanava, tapa, ctx=None, raaka=None):
        if ctx:
            self._muista(self._painallukset, ctx, (laite, kanava, tapa))
        if not self.loki.painallus(t, laite, kanava, tapa):
            return
        self._myohemmin()
        k = self._koe
        if k and k.alku - 1 <= t <= k.asti and len(k.rivit) < KOE_RIVEJA and (k.laite in (None, laite) or sum(r["laite"] != k.laite for r in k.rivit) < KOE_MUITA):
            # Myös muun kuin valitun kytkimen painallus kerrotaan: omistaja painoi toista kytkintä (Niko 28.12.2026, olohuone). Yhteydet luetaan vain valitulta.
            k.rivit.append({"id": k.uusi_id(), "laite": laite, "kanava": kanava, "tapa": tapa, "t": t, "valot": [], "sekava": False, "lahella": False, **({"raaka": raaka} if raaka and k.opeta and k.laite == laite else {})})
            if tapa not in ("himmennys", "vapautus"):
                # Valo ehti kotiin juuri ennen omaa painallustaan: se on tämän painalluksen valo eikä «ilman painallusta».
                # 🔴 Vain ajallisesti lähellä: yhteys ei vahvistu itsestään (lahella), omistaja voi vahvistaa sen.
                oma = k.rivit[-1]
                for x in [x for x in k.irto if 0 <= t - x["t"] <= KK.ETUAIKA_S]:
                    k.irto.remove(x)
                    oma["lahella"] = True
                    if len(oma["valot"]) < 20 and not any(v["entiteetti"] == x["entiteetti"] for v in oma["valot"]):
                        oma["valot"].append({"entiteetti": x["entiteetti"], "paalla": x["paalla"], "viive_ms": 0, "reitti": None})
            if k.yhteydet == "odottaa_painallusta" and k.laite == laite:
                k.yhteydet = "luetaan"
                if not k.lukee:           # hiljainen luku on kesken: sen tulos kelpaa, eikä toista kyselyä lähetetä päälle
                    self.hass.async_create_background_task(self._lue_kokeessa(k), "klevra_kytkimen_yhteydet")
            k.kerro(k.rivit[-1])
        # Valon tila voi ehtiä ennen painalluksen tapahtumaa: juuri vaihtunut valo voi olla tämän painalluksen.
        if k and tapa in KK.OPITTAVAT:
            for r in k.rivit:
                if (r["laite"], r["kanava"]) != (laite, kanava) and not r["sekava"] and any(v["reitti"] is None and 0 <= t - r["t"] - v["viive_ms"] / 1000 <= KK.ETUAIKA_S for v in r["valot"]):
                    r["sekava"] = True
                    k.kerro(r)

    def _tila(self, e):
        eid, uusi, vanha = e.data["entity_id"], e.data.get("new_state"), e.data.get("old_state")
        d = eid.partition(".")[0]
        if uusi is None and vanha is not None and d in VALOT and vanha.state == "unavailable":
            self.loki.katko(time.time(), eid, False)      # poistettu entiteetti ei jää katkolle
        if uusi is None or vanha is None or uusi.state == vanha.state:
            return
        if d == "event":
            return self._tapahtuma(eid, uusi, vanha)
        if d in VALOT and "unavailable" in (uusi.state, vanha.state):
            self.loki.katko(uusi.last_updated_timestamp, eid, uusi.state == "unavailable")
        if uusi.state not in ("on", "off") or vanha.state not in ("on", "off"):
            return None       # katkon jälkeinen tila ei ole vaihto
        if d == "binary_sensor":
            return self._keinu(eid, uusi)
        t, paalla = uusi.last_changed_timestamp, uusi.state == "on"
        r, au, p = KK.reitti(e.context.id, e.context.parent_id, e.context.user_id, self._kutsut, self._painallukset, self._automaatiot)
        self.loki.vaihto(t, eid, paalla, r, au, p)
        k = self._koe
        if not k or r == "muu":
            return None
        rivi = next((x for x in reversed(k.rivit) if (p is None or (x["laite"], x["kanava"], x["tapa"]) == tuple(p)) and (p is not None or x["tapa"] not in ("himmennys", "vapautus"))
                     and -KK.ETUAIKA_S <= t - x["t"] <= KK.REAGOI_S), None)
        if rivi and p is not None:
            # Painalluksen edelle ehtinyt valo oli vain lähellä: automaation vaihto on varma tieto ja korvaa sen.
            rivi["valot"] = [v for v in rivi["valot"] if v["entiteetti"] != eid or v["reitti"] is not None or v["viive_ms"] > 0]
        if rivi and len(rivi["valot"]) < 20 and not any(v["entiteetti"] == eid for v in rivi["valot"]):
            # 🔴 Jos toista painiketta painettiin samassa ajassa, ei tiedetä, kumpi vaihtoi valon.
            if p is None and self.loki.muu_painettu(rivi["laite"], rivi["kanava"], t - KK.KOE_SEKAVA_S, t + KK.ETUAIKA_S):
                rivi["sekava"] = True
            # Hidas valo voi vaihtua vasta 3–10 s painalluksesta: silloin yhteyttä ei saa vahvistaa itsestään, mutta omistaja voi.
            elif p is None and self.loki.muu_painettu(rivi["laite"], rivi["kanava"], t - KK.REAGOI_S, t + KK.ETUAIKA_S):
                rivi["lahella"] = True
            rivi["valot"].append({"entiteetti": eid, "paalla": paalla, "viive_ms": max(0, round(1000 * (t - rivi["t"]))), "reitti": "automaatio" if p else None})
            k.kerro(rivi)
        elif r == "suora" and k.alku <= t <= k.asti and not isinstance(uusi.attributes.get("entity_id"), (list, tuple)) \
                and sum(x["entiteetti"] == eid for x in k.irto) < KOE_IRTO_SAMA:
            # Home Assistantin oma ryhmä (entity_id-lista) vaihtuu jäsentensä mukana: kysytään vain itse valosta, eikä vilkkuva laite täytä listaa.
            # Valo vaihtui, mutta mikään painallus ei selitä sitä: painike voi ohjata valoa suoraan. Vain täällä nähdään, ettei kyse ole sovelluksesta tai automaatiosta.
            # 🔴 Havainto, ei väite: myös valon oma ajastin tai siltaan liitetty liiketunnistin näyttää tältä. Palvelin kysyy omistajalta.
            if len(k.irto) >= KOE_IRTO:
                if not k.irto_katkaistu:       # loput jäävät kertomatta: se sanotaan
                    k.irto_katkaistu = True
                    k.kerro()
                return None
            k.irto.append({"id": k.uusi_id(), "entiteetti": eid, "paalla": paalla, "t": t})
            k.kerro(k.irto[-1])
        return None

    def _laite(self, eid):
        from homeassistant.helpers import entity_registry as er

        r = er.async_get(self.hass).async_get(eid)
        return (r.device_id, r.platform) if r is not None else (None, None)

    def _tapahtuma(self, eid, uusi, vanha):
        # 🔴 Käynnistys ja yhteyden paluu palauttavat vanhan aikaleiman: se ei ole uusi painallus.
        if vanha.state == "unavailable" or uusi.attributes.get("device_class") in ("doorbell", "motion"):
            return
        t = KK_aika(uusi.state)
        p = KK.tapahtuma_painallus(uusi.attributes.get("event_type"), uusi.attributes.get("event_types"))
        if t is None or p is None or time.time() - t > 60:
            return
        laite, alusta = self._laite(eid)
        if laite and alusta not in ("ring", "unifiprotect"):
            self._painettu(t, laite, eid, p, uusi.context.id)

    def _keinu(self, eid, uusi):
        if "input" in eid:
            laite, alusta = self._laite(eid)
            if laite and alusta == "shelly":
                self._painettu(uusi.last_changed_timestamp, laite, eid, "vaihto", uusi.context.id)

    # ── Zigbee2MQTT ────────────────────────────────────────────────────────

    def _mqtt(self):
        from homeassistant.config_entries import ConfigEntryState

        return any(x.state is ConfigEntryState.LOADED for x in self.hass.config_entries.async_entries("mqtt"))

    async def _z2m_kuuntele(self):
        if not self._mqtt():
            return
        try:
            from homeassistant.components import mqtt
            from homeassistant.core import callback

            @callback
            def _paino(v):
                if v.retain:
                    return
                nimi = v.topic[len(Z2M) + 1:-len("/action")]
                laite, toiminto = self._z2m_nimet.get(nimi), str(v.payload or "").strip()
                p = O.painallus(O.tunnista_z2m(self._oppi(laite), toiminto)) or KK.z2m_painallus(toiminto)
                raaka = {"lahde": "z2m", "toiminto": toiminto} if O.KOMENTO.fullmatch(toiminto) else None
                if laite and p:
                    self._painettu(time.time(), laite, p["kanava"], p["tapa"], raaka=raaka)
                elif laite:
                    self._opetettava(time.time(), laite, raaka)

            await self._z2m_lue()
            self._irrota.append(await mqtt.async_subscribe(self.hass, f"{Z2M}/+/action", _paino, 0))
        except Exception as e:  # noqa: BLE001  Zigbee2MQTT on valinnainen
            _LOGGER.debug("Klevra: Zigbee2MQTT:n kuuntelu ei onnistunut (%s)", type(e).__name__)

    async def _z2m_lue(self):
        """Zigbee2MQTT:n pysyvät viestit bridge/devices ja bridge/groups. Pelkkä tilaus: ei pyyntöjä eikä radioliikennettä."""
        self._z2m = None
        if not self._mqtt():
            return "ei_kaytossa"
        from homeassistant.components import mqtt
        from homeassistant.core import callback

        saatu, valmis = {}, asyncio.Event()

        @callback
        def _v(v):
            try:
                x = json.loads(v.payload)
            except ValueError:
                return
            if isinstance(x, list):
                saatu[v.topic.rsplit("/", 1)[1]] = [y for y in x if isinstance(y, dict)][:400]
                if len(saatu) == 2:
                    valmis.set()

        irti = [await mqtt.async_subscribe(self.hass, f"{Z2M}/bridge/{x}", _v, 0) for x in ("devices", "groups")]
        try:
            await asyncio.wait_for(valmis.wait(), 3)
        except asyncio.TimeoutError:
            pass
        finally:
            for x in irti:
                x()
        if "devices" not in saatu:
            return "ei_kaytossa"
        self._z2m = saatu
        rek = self._rekisteri()
        self._z2m_nimet = {}
        for d in saatu["devices"]:
            laite = laiterekisteri.laite_tunnisteella(rek, "mqtt", f"{Z2M}_{d.get('ieee_address')}")
            if laite is not None:
                self._z2m_nimet[str(d.get("friendly_name"))] = laite.id
        return "luettu"

    # ── Tallentimen vanhat tapahtumat ──────────────────────────────────────

    async def lue_historia(self):
        """Painallukset ennen tätä versiota. Vain luku; tallentimen puuttuminen ei ole virhe."""
        from homeassistant.helpers import entity_registry as er

        try:
            from homeassistant.components.recorder import get_instance

            rek = er.async_get(self.hass)
            tapahtumat = {x.entity_id: x.device_id for x in rek.entities.values()
                          if x.domain == "event" and x.device_id and (x.device_class or x.original_device_class) not in ("doorbell", "motion") and x.platform not in ("ring", "unifiprotect")}
            valot = [s.entity_id for s in self.hass.states.async_all(VALOT)][:300]
            viidet = frozenset(x.id for x in self._rekisteri().devices.values() if V.onko(laitekentta(x, "model")))
            opit = self._opit_laitteille(self._rekisteri())
            nyt, alku = time.time(), time.time() - KK.SAILYTYS_S
            p, v = await get_instance(self.hass).async_add_executor_job(_lue_tallennin, self.hass, alku, dict(list(tapahtumat.items())[:80]), valot, viidet, opit)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            _LOGGER.info("Klevra: tallentimen painalluksia ei saatu (%s)", type(e).__name__)
            self.historia = self.historia or "ei_saatu"
            return
        # 🔴 Omistaja tyhjensi tai otti seurannan pois luvun aikana: luettu hylätään.
        if not self.kaytossa or self.historia is not None:
            return
        self.historia = "luettu" if p else "ei_tapahtumia"
        if p:
            self.loki.yhdista(p, v, min(r[0] for r in p), nyt)
        self._myohemmin()

    # ── Yhteydet ───────────────────────────────────────────────────────────

    def _rekisteri(self):
        from homeassistant.helpers import device_registry as dr

        return dr.async_get(self.hass)

    def _laitteen_entiteetit(self, laite_id):
        """Laitteen ohjattavat entiteetit: valo ensin, muuten kytkin tai puhallin. Asetusentiteetit pois."""
        from homeassistant.helpers import entity_registry as er

        l = [x for x in er.async_entries_for_device(er.async_get(self.hass), laite_id) if x.domain in (*VALOT, "cover") and x.entity_category is None]
        valot = [x.entity_id for x in l if x.domain == "light"]
        return valot or [x.entity_id for x in l]

    async def yhteydet(self, klevran, gw=None):
        """Koko kodin kytkimet, yhteydet, automaatiot ja painalluksista opittu. Vain Home Assistantin muistista."""
        from homeassistant.helpers import area_registry as ar, entity_registry as er

        rek, ereg = self._rekisteri(), er.async_get(self.hass)
        alueet = {a.id: a.name for a in ar.async_get(self.hass).async_list_areas()}
        z2m = await self._z2m_lue() if self._mqtt() else "ei_kaytossa"
        kytkimet, ryhmat, ieeet, triggerit = OrderedDict(), [], {}, {}

        def lisaa(laite, tekniikka, **x):
            if laite is None or len(kytkimet) >= KYTKIMIA and laite.id not in kytkimet:
                return None
            return kytkimet.setdefault(laite.id, {
                "laite_id": laite.id, "tekniikka": tekniikka, "nimi": str(laite.name_by_user or laite.name or "")[:80], "huone": alueet.get(laite.area_id),
                "malli": str(laitekentta(laite, "model") or "")[:60] or None, "valmistaja": str(laitekentta(laite, "manufacturer") or "")[:80] or None, "kanavat": [], "ulos": {}, "paristo": self._paristo(ereg, laite.id), "sidonnat": [], **x})

        if gw is not None:
            await self._zha(gw, rek, lisaa, ryhmat, ieeet, triggerit)
        if z2m == "luettu":
            self._z2m_yhteydet(rek, lisaa, ryhmat)
        await self._zwave(rek, lisaa)
        self._matter(rek, lisaa)
        # Tapahtumaentiteeteistä (Shelly, Hue …) painetut kytkimet: vain painallukset, sidontoja ei ole.
        for laite_id in {p[1] for p in self.loki.painallukset}:
            if laite_id not in kytkimet:
                lisaa(rek.async_get(laite_id), "muu")
        # Opetettu kytkin: omat painikkeet, vaikka kanavat eivät erota niitä.
        opit = self._opit_laitteille(rek)
        for laite_id, o in opit.items():
            k = kytkimet.get(laite_id) or lisaa(rek.async_get(laite_id), "zigbee")
            if k is not None:
                k.update(painikkeet=O.painikkeet(o), laitteen_eleet=O.eleet(o))
        for r in klevran or []:
            k = kytkimet.get(r.get("kytkin"))
            if k is not None:
                kohde = rek.async_get(r.get("kohde") or "")
                self._sidonta(k, r.get("kanava"), "klevra", kohde=kohde, puuttuu=kohde is None, nimi=None if kohde else r.get("kohde_nimi"))
        for laite_id, x in self.taulut.items():
            if laite_id in kytkimet:
                kytkimet[laite_id]["taulukko_luettu"] = x.get("luettu")
                # Kanavat, joilla on jo sidonta kotiin (koordinaattoriin). 🔴 Kenttä puuttuu = ei tiedetä: vanha luku ei kerro, tunnettiinko koordinaattori.
                kotiin = sorted({s["kanava"] for s in x.get("rivit") or [] if s.get("koti")})
                if kotiin or x.get("koti_tunnettu") is True:
                    kytkimet[laite_id]["koti_kanavat"] = kotiin
                for s in x.get("rivit") or []:
                    if s.get("koti"):
                        continue
                    if "ryhma" in s:
                        g = next((y for y in ryhmat if y["id"] == s["ryhma"]), None)
                        self._sidonta(kytkimet[laite_id], s["kanava"], "kytkin", ryhma=s["ryhma"], entiteetit=g["kohteet"] if g else [])
                    else:
                        kohde = laiterekisteri.laite_tunnisteella(rek, "zha", s.get("kohde"))
                        self._sidonta(kytkimet[laite_id], s["kanava"], "kytkin", kohde=kohde, puuttuu=kohde is None)
        for k in kytkimet.values():
            r = k.pop("_reititin", None)
            if r:
                k["reititin"] = self._reitittimet.get(r)
        autot = self._automaatiot_lue(ieeet, triggerit, opit)
        return {"muoto": 1, "mallit": self.opit_tiiviste, "kuuntelu": {"kaytossa": self.kaytossa, "alkoi": self.loki.alkoi, "historia": self.historia or "luetaan"}, "zigbee2mqtt": z2m,
                "kytkimet": list(kytkimet.values()), "ryhmat": ryhmat[:60], "automaatiot": autot, **await self._opi(kytkimet, autot)}

    async def tyhjenna(self):
        """«Tyhjennä historia»: oma kopio pois, seuranta jatkuu. Tallentimen vanhoja rivejä ei lueta takaisin."""
        self.loki.tyhjenna()
        self.loki.alkoi, self.historia, self._koe = time.time(), "tyhjennetty", None
        await self.talleta()
        return {"kaytossa": self.kaytossa, "tyhjennetty": True}

    async def _paivat(self, rivit, tunnetut):
        """Kokonaisten vuorokausien summat palvelimen historiaan. Ei kellonaikoja."""
        if not self.kaytossa:
            return []
        from datetime import timedelta

        from homeassistant.util import dt as dt_util

        nyt, alku = time.time(), dt_util.start_of_local_day()
        vrk = [(d.date().isoformat(), d.timestamp(), dt_util.start_of_local_day(d.date() + timedelta(days=1)).timestamp())
               for d in (dt_util.start_of_local_day(alku.date() - timedelta(days=i)) for i in range(1, 8))]
        opitut = {(r["laite"], r["kanava"], r["tapa"]): {v["entiteetti"] for v in r["vasteet"] if v["opittu"] or v["entiteetti"] in tunnetut.get((r["laite"], r["kanava"]), ())} for r in rivit}
        loki = self._kopio()
        return (await self.hass.async_add_executor_job(KK.paivat, loki, vrk, opitut, nyt))[:1500]

    def _kopio(self):
        kopio = KK.Loki()
        kopio.painallukset, kopio.vaihdot, kopio.alkoi, kopio.katkot = [list(r) for r in self.loki.painallukset], list(self.loki.vaihdot), self.loki.alkoi, [list(r) for r in self.loki.katkot]
        return kopio

    async def _opi(self, kytkimet, autot):
        if not self.kaytossa:
            return {"painallukset": [], "paivat": []}
        tunnetut = {}
        for k in kytkimet.values():
            for s in k["sidonnat"]:
                tunnetut.setdefault((k["laite_id"], s["kanava"]), set()).update(s["kohteet"])
                omat = k.get("painikkeet") or []
                for n in [p["kanava"] for p in omat if p.get("sidottava") and p["oikea"] == s["kanava"]] if omat and "oikea" in omat[0] else V.SIDOTTAVAT if omat else ():
                    tunnetut.setdefault((k["laite_id"], n), set()).update(s["kohteet"])
        for a in autot:
            for l in a["laukaisimet"]:
                tunnetut.setdefault((l["laite"], l["kanava"]), set()).update(e for e in a["kohteet"] if e.partition(".")[0] in VALOT)
        ryhmat = {s.entity_id: set(s.attributes["entity_id"]) for s in self.hass.states.async_all(VALOT) if isinstance(s.attributes.get("entity_id"), (list, tuple))}
        # 🔴 Ryhmään kohdistuva ohjaus näkyy ryhmässä: jäsenetkin kerrotaan, jos ne vaihtuivat.
        rivit = (await self.hass.async_add_executor_job(KK.opi, self._kopio(), time.time(), tunnetut, ryhmat))[:600]
        return {"painallukset": rivit, "paivat": await self._paivat(rivit, tunnetut)}

    def _sidonta(self, k, kanava, lahde, kohde=None, ryhma=None, entiteetit=None, puuttuu=False, nimi=None):
        e = entiteetit if entiteetit is not None else self._laitteen_entiteetit(kohde.id) if kohde is not None else []
        r = {"kanava": kanava if isinstance(kanava, int) else None, "lahde": lahde, "kohde_laite": kohde.id if kohde is not None else None, "ryhma": ryhma,
             "kohteet": e[:20], "poistettu": bool(puuttuu), "nimi": (str(nimi)[:80] if nimi else None)}
        # Sama yhteys kahdesta lähteestä: kerran. Klevran oma merkintä ja kytkimeltä luettu kertovat samasta.
        if not any((x["kanava"], x["kohde_laite"], x["ryhma"], x["poistettu"]) == (r["kanava"], r["kohde_laite"], r["ryhma"], r["poistettu"]) for x in k["sidonnat"]) and len(k["sidonnat"]) < 60:
            k["sidonnat"].append(r)

    def _paristo(self, ereg, laite_id):
        from homeassistant.helpers import entity_registry as er

        for x in er.async_entries_for_device(ereg, laite_id):
            if x.domain == "sensor" and (x.device_class or x.original_device_class) == "battery":
                s = self.hass.states.get(x.entity_id)
                try:
                    v = float(s.state)
                except (AttributeError, ValueError):
                    continue
                if 0 <= v <= 100:
                    return round(v)
        return None

    async def _zha(self, gw, rek, lisaa, ryhmat, ieeet, triggerit):
        from .sidonta import kanavat

        laitteet, naapurit = {}, {}
        try:
            naapurit = dict(gw.application_controller.topology.neighbors)
        except Exception:  # noqa: BLE001  verkkokarttaa ei ole vielä luettu
            pass
        emo = {}                      # lapsi → reititin, kerran: sisäkkäinen haku kävisi koko verkkokartan jokaiselle laitteelle
        for r_ieee, lista in naapurit.items():
            for n in lista or []:
                if getattr(getattr(n, "relationship", None), "name", "") == "Child":
                    emo[str(getattr(n, "ieee", "")).lower()] = str(r_ieee).lower()
        for nro, (ieee, z) in enumerate(list(gw.devices.items())):
            if nro % VUORO == VUORO - 1:
                await asyncio.sleep(0)
            i = str(ieee).lower()
            laite = laiterekisteri.laite_tunnisteella(rek, "zha", str(ieee)) or laiterekisteri.laite_tunnisteella(rek, "zha", i)
            if laite is None:
                continue
            ieeet[i], laitteet[i] = laite.id, laite
            if getattr(z, "is_coordinator", False):
                continue
            try:
                trig = dict(getattr(z, "device_automation_triggers", None) or {})
                triggerit[laite.id] = {k: v for k, v in trig.items() if isinstance(v, dict)}
                kl = {int(ep): {"in": list(k["in"].keys()), "out": list(k["out"].keys())} for ep, k in z.async_get_std_clusters().items()}
                kan = kanavat(kl)
            except Exception:  # noqa: BLE001  yksi outo laite ei kaada listaa
                continue
            # Valo tai pistorasia voi myös lähettää käskyjä, mutta se on kytkin vain, jos siitä on painettu tai sidottu.
            if not kan or (self._laitteen_entiteetit(laite.id) and not any(p[1] == laite.id for p in self.loki.painallukset)):
                continue

            def luku(nimi):
                a = getattr(z, nimi, None)
                return a if isinstance(a, (int, float)) and not isinstance(a, bool) else None

            uusi = lisaa(laite, "zigbee", sidottava=True, kuultu=luku("last_seen"), lqi=luku("lqi"), rssi=luku("rssi"), _reititin=emo.get(i))
            if uusi is not None:
                # Mitä eleitä kanava voi lähettää: laitteen omat laukaisimet, muuten sen lähtevät komennot.
                uusi.update(kanavat=kan, ulos={str(ep): sorted(int(x) for x in kl[ep]["out"] if int(x) in (5, 6, 8)) for ep in kan},
                            laitteen_eleet=[{"kanava": t.get("endpoint_id"), "tapa": KK.tapa(t.get("command")) or KK.tapa(n[0])} for n, t in triggerit[laite.id].items() if KK.tapa(t.get("command")) or KK.tapa(n[0])][:80])
                # Laitteen omat laukaisimet: palvelin päättelee niistä painikkeet, kun mallia ei ole kirjastossa.
                if len(triggerit[laite.id]) <= LAUKAISIMIA_MAX:
                    uusi["laukaisimet"] = [[str(n[0])[:60], str(n[1])[:60], r] for n, t in triggerit[laite.id].items() if isinstance(n, tuple) and len(n) == 2 and (r := O.raaka(t))]
                if V.onko(laitekentta(laite, "model")):
                    uusi.update(painikkeet=[{"kanava": n, "nimi": p} for p, n in V.NUMERO.items()], laitteen_eleet=[{"kanava": V.NUMERO[p], "tapa": t} for p, t in V.ELEET])
        for g in list((getattr(gw, "groups", None) or {}).values())[:60]:
            idt = {str(getattr(getattr(m, "device", None), "ieee", "")).lower() for m in getattr(g, "members", None) or []}
            ryhmat.append({"id": int(g.group_id), "nimi": str(getattr(g, "name", "") or "")[:80], "kohteet": [e for i in sorted(idt) if i in laitteet for e in self._laitteen_entiteetit(laitteet[i].id)][:40]})
        self._reitittimet = {i: str(l.name_by_user or l.name or "")[:80] for i, l in laitteet.items()}

    def _z2m_yhteydet(self, rek, lisaa, ryhmat):
        laite = lambda i: laiterekisteri.laite_tunnisteella(rek, "mqtt", f"{Z2M}_{i}")  # noqa: E731
        jasenet = {}
        for g in self._z2m.get("groups") or []:
            e = [x for m in g.get("members") or [] if isinstance(m, dict) and laite(m.get("ieee_address")) for x in self._laitteen_entiteetit(laite(m["ieee_address"]).id)]
            jasenet[g.get("id")] = e
            ryhmat.append({"id": g.get("id"), "nimi": str(g.get("friendly_name") or "")[:80], "kohteet": e[:40]})
        for d in self._z2m["devices"]:
            eps = d.get("endpoints") if isinstance(d.get("endpoints"), dict) else {}
            ulos = [int(k) for k, v in eps.items() if str(k).isdigit() and isinstance(v, dict) and "genOnOff" in ((v.get("clusters") or {}).get("output") or [])]
            sid = [(int(k), b.get("target") or {}) for k, v in eps.items() if str(k).isdigit() and isinstance(v, dict) for b in v.get("bindings") or []
                   if isinstance(b, dict) and b.get("cluster") in ("genOnOff", "genLevelCtrl")]
            koti = {str(x.get("ieee_address")) for x in self._z2m["devices"] if x.get("type") == "Coordinator"}
            kotiin = sorted({k for k, t in sid if str(t.get("ieee_address")) in koti})
            sid = [(k, t) for k, t in sid if str(t.get("ieee_address")) not in koti]
            oma = laite(d.get("ieee_address"))
            if oma is None or not (ulos and (not self._laitteen_entiteetit(oma.id)) or sid):
                continue
            k = lisaa(oma, "zigbee")
            if k is None:
                continue
            k["kanavat"] = sorted(ulos)
            if koti:
                k["koti_kanavat"] = kotiin
            for kanava, t in sid:
                if t.get("type") == "group":
                    self._sidonta(k, kanava, "verkko", ryhma=t.get("id"), entiteetit=jasenet.get(t.get("id")) or [])
                else:
                    kohde = laite(t.get("ieee_address"))
                    self._sidonta(k, kanava, "verkko", kohde=kohde, puuttuu=kohde is None)

    async def _zwave(self, rek, lisaa):
        """Z-Waven assosiaatiot palvelimen välimuistista. Painikkeen ja ryhmän vastaavuutta ei tiedetä: kanava jää tyhjäksi."""
        try:
            from homeassistant.config_entries import ConfigEntryState

            for entry in self.hass.config_entries.async_entries("zwave_js"):
                if entry.state is not ConfigEntryState.LOADED:
                    continue
                ohjain = entry.runtime_data.client.driver.controller
                oma = getattr(ohjain, "own_node_id", None)
                laite = {}
                for l in laiterekisteri.laitteet_entrylle(rek, entry.entry_id):
                    for t in l.identifiers:
                        m = re.fullmatch(r"\d+-(\d+)", str(t[1])) if t[0] == "zwave_js" else None
                        if m:
                            laite[int(m[1])] = l
                for nid, solmu in list(ohjain.nodes.items())[:80]:
                    if nid == oma or nid not in laite:
                        continue
                    ryhmat = await asyncio.wait_for(ohjain.async_get_associations(_zwave_osoite(ohjain, solmu)), 5)
                    for g, l in (ryhmat or {}).items():
                        for a in l or []:
                            kohde = int(getattr(a, "node_id", 0) or 0)
                            if kohde and kohde != oma and int(g) != 1:
                                k = lisaa(laite[nid], "zwave")
                                if k is not None:
                                    self._sidonta(k, None, "verkko", kohde=laite.get(kohde), puuttuu=kohde not in laite)
        except Exception as e:  # noqa: BLE001  Z-Wave on valinnainen
            _LOGGER.debug("Klevra: Z-Waven yhteyksiä ei saatu (%s)", type(e).__name__)

    def _matter(self, rek, lisaa):
        """Matter-kytkimen Binding-attribuutti (30/0) Matter-palvelimen välimuistista."""
        if not self.hass.config_entries.async_entries("matter"):
            return
        try:
            from homeassistant.components.matter.helpers import get_matter, get_node_from_device_entry

            solmut = {n.node_id: n for n in get_matter(self.hass).matter_client.get_nodes()}
            laite = {}
            for l in laiterekisteri.kaikki_laitteet(self.hass, rek):
                if any(t[0] == "matter" for t in l.identifiers):
                    n = get_node_from_device_entry(self.hass, l)
                    if n is not None:
                        laite.setdefault(n.node_id, l)
            for nid, n in solmut.items():
                for polku, arvo in dict(n.node_data.attributes).items():
                    m = re.fullmatch(r"(\d+)/30/0", str(polku))
                    for x in arvo if m and isinstance(arvo, list) else []:
                        kohde = x.get("1", x.get("node")) if isinstance(x, dict) else None
                        k = lisaa(laite[nid], "matter") if kohde is not None and nid in laite else None
                        if k is not None:
                            self._sidonta(k, int(m[1]), "verkko", kohde=laite.get(kohde), puuttuu=kohde not in laite)
        except Exception as e:  # noqa: BLE001
            _LOGGER.debug("Klevra: Matterin yhteyksiä ei saatu (%s)", type(e).__name__)

    def _automaatiot_lue(self, ieeet, triggerit, opit=None):
        """Automaatiot, jotka kytkin laukaisee: laukaisin, kohteet, päälläolo, virhe ja puuttuvat kohteet."""
        from homeassistant.helpers import entity_registry as er

        komponentti = (self.hass.data.get("entity_components") or {}).get("automation") or self.hass.data.get("automation")
        ereg, rek, ulos = er.async_get(self.hass), self._rekisteri(), []
        viidet = {i for i in ieeet.values() if self._viisi(i)}
        for a in list(getattr(komponentti, "entities", None) or []):
            asetus = getattr(a, "raw_config", None)
            try:
                asetus = dict(asetus or {})
                la = KK.laukaisimet(asetus, triggerit, ieeet, self._z2m_nimet, viidet, opit)
                if not la:
                    continue
                k = KK.kohteet(asetus)
            except Exception:  # noqa: BLE001  yksi outo automaatio ei kaada listaa
                continue
            e, puuttuu = [], 0
            for x in k["entiteetit"]:
                m = ereg.async_get(x)                      # laitetoiminto voi viitata rekisteritunnuksella
                eid = m.entity_id if m else x if "." in x else None
                if eid and (m or self.hass.states.get(eid)):
                    e.append(eid)
                elif x not in ("all", "none"):
                    puuttuu += 1
            for x in k["laitteet"]:
                if rek.async_get(x) is None:
                    puuttuu += 1
                elif not e:
                    e.extend(self._laitteen_entiteetit(x))
            for x in k["alueet"]:
                e.extend(y.entity_id for y in ereg.entities.values() if y.domain in VALOT and y.entity_category is None
                         and (y.area_id or (getattr(rek.async_get(y.device_id or ""), "area_id", None))) == x)
            tila = self.hass.states.get(a.entity_id)
            ulos.append({"entiteetti": a.entity_id, "nimi": str((tila and tila.name) or a.entity_id)[:80], "paalla": bool(tila and tila.state == "on"),
                         "virhe": bool(getattr(a, "_validation_error", None)) or bool(tila and tila.state == "unavailable"), "ehdollinen": k["ehdollinen"],
                         "laukaisimet": la, "kohteet": list(OrderedDict.fromkeys(e))[:40], "puuttuvia": puuttuu})
            if len(ulos) >= AUTOMAATIOITA:
                break
        return ulos

    # ── Kokeilu ja yhteystaulukon luku ─────────────────────────────────────

    async def kokeile(self, laite_id=None, lue=False, jatka=None, kuitattu=None, opeta=False):
        """Uusi kokeilu, tai `jatka` = käynnissä olevan tunnus: sama kuuntelu saa lisää aikaa eikä painallus katoa välissä. Tuntematon tunnus aloittaa uuden (eri id)."""
        if not self.kaytossa:
            raise KytkinVirhe("seuranta_pois")
        nyt, k = time.time(), self._koe
        if jatka is not None and k is not None and k.id == str(jatka) and nyt < k.alku + KOE_ENINTAAN_S:
            if isinstance(kuitattu, int) and not isinstance(kuitattu, bool):
                k.kuittaa(kuitattu, nyt)
            k.asti = max(k.asti, min(nyt + KOE_S, k.alku + KOE_ENINTAAN_S))
            k.kerro()
            return self.koe_tila()
        if self._koe and self._koe.asti > nyt:
            self._koe.asti = nyt      # uusi kokeilu korvaa vanhan: omistaja avasi sivun uudelleen
            self._koe.kerro()
        if laite_id is not None and self._rekisteri().async_get(laite_id) is None:
            raise KytkinVirhe("laitetta_ei_loydy")
        k = self._koe = _Koe(nyt, laite_id, bool(lue and laite_id), opeta)
        if k.yhteydet:
            self.hass.async_create_background_task(self._lue_hiljaa(k), "klevra_kytkimen_yhteydet_hiljaa")
        return self.koe_tila()

    def koe_tila(self):
        k, nyt = self._koe, time.time()
        if k is None:
            raise KytkinVirhe("kokeilua_ei_ole")
        auki = k.asti > nyt or k.yhteydet == "luetaan"
        return {"id": k.id, "tila": "kuuntelee" if auki else "valmis", "jaljella_s": max(0, round(k.asti - nyt)), "versio": k.versio,
                "yhteydet": k.yhteydet if auki or k.yhteydet != "odottaa_painallusta" else "ei_painallusta", "painallukset": k.rivit,
                "ilman_painallusta": k.irto, "irto_katkaistu": k.irto_katkaistu, "jatkettavissa": True, "opeta": k.opeta}

    async def koe(self, tunnus, versio=None):
        """Kokeilun tila. Kun `versio` on sama kuin nyt, odotetaan hetki uutta painallusta: painallus näkyy heti eikä koti saa turhia kyselyjä."""
        k = self._koe
        if k is None or k.id != str(tunnus):
            raise KytkinVirhe("kokeilua_ei_ole")
        if versio == k.versio and k.asti > time.time():
            try:
                await asyncio.wait_for(k.muuttui.wait(), min(KOE_ODOTUS_S, max(0.1, k.asti - time.time())))
            except asyncio.TimeoutError:
                pass
        if self._koe is not k:
            raise KytkinVirhe("kokeilua_ei_ole")
        return self.koe_tila()

    async def _lue_hiljaa(self, k):
        """Omistaja pyysi lukua, mutta painallus ei kuulu kotiin: suoraan valoon sidottu kytkin ei lähetä kotiin mitään.
        Omistajaa pyydetään painamaan toistuvasti, ja kytkin hakee sille odottavan kyselyn herätessään."""
        for s in HILJAA_YRITYKSET_S:
            await asyncio.sleep(max(0, k.alku + s - time.time()))
            if self._koe is not k or k.yhteydet != "odottaa_painallusta" or not self.kaytossa:
                return
            v = await self._lue_kerran(k)
            if k.yhteydet == "luetaan" and v == "ei_vastannut":
                return await self._lue_kokeessa(k)     # painettiin luvun aikana: kytkin on nyt hereillä
            if v != "ei_vastannut":
                k.yhteydet = v
                k.kerro()
                return

    async def _lue_kerran(self, k):
        """Yksi luku kokeilun kiintiöstä. Kiintiö täynnä tai kokeilu vaihtunut → ei radioliikennettä."""
        if k.luvut >= LUKUJA:
            return "ei_vastannut"
        k.luvut, k.lukee = k.luvut + 1, True
        try:
            return await self.lue_taulukko(k.laite, lambda: self._koe is k)
        except Exception as e:  # noqa: BLE001
            _LOGGER.debug("Klevra: kytkimen yhteyksiä ei saatu (%s)", type(e).__name__)
            return "ei_vastannut"
        finally:
            k.lukee = False

    async def _lue_kokeessa(self, k):
        k.yhteydet = await self._lue_kerran(k)
        k.kerro()

    async def lue_taulukko(self, laite_id, voimassa=lambda: True):
        """Kytkimen oma yhteystaulukko (Mgmt_Bind_req). 🔴 Vain omistajan kokeilussa. Yksi luku kerrallaan, ei uusintaa."""
        from homeassistant.components.zha.helpers import get_zha_gateway

        laite = self._rekisteri().async_get(laite_id)
        ieee = next((str(t[1]).lower() for t in laite.identifiers if t[0] == "zha"), None) if laite else None
        if not ieee:
            return "ei_tue"
        gw = get_zha_gateway(self.hass)
        z = next((d for i, d in gw.devices.items() if str(i).lower() == ieee), None)
        if z is None:
            return "ei_tue"
        async with self._lukko:           # edellisen kokeilun luku loppuun ensin
            if not voimassa():
                return "ei_vastannut"
            uusinta = _ilman_uusintaa(z.device.zdo.request)
            komento, rivit, alku = _zdo_komento(), [], 0
            for _ in range(TAULUKON_SIVUJA):
                try:
                    v = await asyncio.wait_for(z.device.zdo.request(komento, alku, **uusinta), TAULUKON_AIKA_S)
                except Exception:  # noqa: BLE001  nukahti kesken: osittaista taulukkoa ei tallenneta kokonaisena
                    return "ei_vastannut"
                if not isinstance(v, (list, tuple)) or not v or int(v[0]) != 0:
                    return "ei_tue"
                yhteensa, sivu = int(v[1]), list(v[3])
                rivit += sivu
                alku += len(sivu)
                if not sivu or alku >= yhteensa:
                    break
            else:
                return "ei_vastannut"
        koti = getattr(getattr(gw, "coordinator_zha_device", None), "ieee", None)
        self.taulut[laite_id] = {"luettu": time.time(), "rivit": KK.taulukko(rivit, koti)[:60], "koti_tunnettu": koti is not None}
        while len(self.taulut) > KYTKIMIA:
            del self.taulut[next(iter(self.taulut))]
        await self.talleta()
        return "luettu"


def KK_aika(x):
    from datetime import datetime

    try:
        return datetime.fromisoformat(str(x)).timestamp()
    except ValueError:
        return None


def _ilman_uusintaa(pyynto):
    """zigpyn oma uusinta pois, jos tämä versio tuntee sen: muuten jokainen luku voisi olla monta radiokyselyä."""
    import inspect

    try:
        return {"retries": 0} if "retries" in inspect.signature(pyynto).parameters else {}
    except (TypeError, ValueError):
        return {}


def _zdo_komento():
    import zigpy.zdo.types as zdo_types

    return zdo_types.ZDOCmd.Mgmt_Bind_req


def _zwave_osoite(ohjain, solmu):
    from zwave_js_server.model.association import AssociationAddress

    return AssociationAddress(ohjain, node_id=solmu.node_id)


def _lue_tallennin(hass, alku, tapahtumat, valot, viidet=frozenset(), opit=None):
    """(painallukset, vaihdot) tallentimesta. Vain SELECT. Ajetaan tallentimen omassa säikeessä."""
    from homeassistant.components.recorder.db_schema import EventData, Events, EventTypes, StateAttributes, States, StatesMeta
    from homeassistant.components.recorder.util import session_scope
    from sqlalchemy import select

    painallukset, kutsut, autot, p_ctx, vaihdot = [], {}, {}, {}, []
    with session_scope(hass=hass, read_only=True) as s:
        def rivit(tyypit, katto):
            return s.execute(select(EventTypes.event_type, Events.time_fired_ts, Events.context_id_bin, Events.context_parent_id_bin, EventData.shared_data)
                             .select_from(Events).join(EventTypes, Events.event_type_id == EventTypes.event_type_id).outerjoin(EventData, Events.data_id == EventData.data_id)
                             .where(EventTypes.event_type.in_(tyypit), Events.time_fired_ts >= alku).order_by(Events.time_fired_ts.desc()).limit(katto)).all()

        for tyyppi, t, ctx, _p, data in rivit(("zha_event", "zwave_js_value_notification"), HIST_PAINALLUKSIA):
            try:
                d = json.loads(data or "{}")
            except ValueError:
                continue
            p = KK.zha_painallus(d, d.get("device_id") in viidet, (opit or {}).get(d.get("device_id"))) if tyyppi == "zha_event" else KK.zwave_painallus(d)
            if p and d.get("device_id"):
                painallukset.append([t, str(d["device_id"]), p["kanava"], p["tapa"]])
                p_ctx[ctx] = (str(d["device_id"]), p["kanava"], p["tapa"])

        def tilat(idt, katto, *lisa):
            meta = dict(s.execute(select(StatesMeta.metadata_id, StatesMeta.entity_id).where(StatesMeta.entity_id.in_(idt))).all()) if idt else {}
            if not meta:
                return []
            q = select(States.metadata_id, States.last_updated_ts, States.state, States.last_changed_ts, States.context_id_bin, States.context_parent_id_bin, States.context_user_id_bin, *lisa)
            if lisa:
                q = q.outerjoin(StateAttributes, States.attributes_id == StateAttributes.attributes_id)
            r = s.execute(q.where(States.metadata_id.in_(list(meta)), States.last_updated_ts >= alku).order_by(States.last_updated_ts.desc()).limit(katto)).all()
            return [(meta[x[0]], *x[1:]) for x in reversed(r)]

        nahty = {}
        for eid, _t, tila, _c, ctx, _p, _u, attr in tilat(list(tapahtumat), HIST_PAINALLUKSIA, StateAttributes.shared_attrs):
            t = KK_aika(tila)
            if t is None or t < alku or nahty.get(eid) == tila:
                continue
            nahty[eid] = tila
            try:
                d = json.loads(attr or "{}")
            except ValueError:
                continue
            p = KK.tapahtuma_painallus(d.get("event_type"), d.get("event_types"))
            if p:
                painallukset.append([t, tapahtumat[eid], eid, p])
                p_ctx[ctx] = (tapahtumat[eid], eid, p)
        if not painallukset:
            return [], []
        for tyyppi, _t, ctx, vanhempi, data in rivit(("automation_triggered", "call_service"), HIST_KUTSUJA):
            kutsut[ctx] = vanhempi
            if tyyppi == "automation_triggered":
                try:
                    autot[ctx] = json.loads(data or "{}").get("entity_id")
                except ValueError:
                    pass
        ed = {}
        for eid, t, tila, muuttui, ctx, vanhempi, kayttaja in tilat(valot, HIST_TILOJA):
            vanha, ed[eid] = ed.get(eid), tila
            if tila not in ("on", "off") or vanha not in ("on", "off") or vanha == tila:
                continue
            r, au, p = KK.reitti(ctx, vanhempi, kayttaja, kutsut, p_ctx, autot)
            vaihdot.append([muuttui or t, eid, tila == "on", r, au, *(p or (None, None, None))])
    painallukset.sort(key=lambda r: r[0])
    siivottu = KK.Loki(tarkka=True)          # sama eleen kahdennusten poisto kuin suorassa kuuntelussa
    for r in painallukset:
        siivottu.painallus(*r)
    return siivottu.painallukset, vaihdot


def hae(hass) -> Kytkinkuuntelu:
    if AVAIN not in hass.data:
        hass.data[AVAIN] = Kytkinkuuntelu(hass)
    return hass.data[AVAIN]
