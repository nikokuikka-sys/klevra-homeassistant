"""BlueZ isännän D-Busin kautta: sovittimet, haku, paritus ja yhteys.

Home Assistantin oma Bluetooth-integraatio (BLE-anturit) käyttää samaa BlueZia ja usein samaa sovitinta. Siksi:
  · haku käynnistyy vain käyttäjän painalluksesta, on aikarajattu ja koskee vain perinteistä Bluetoothia (Transport=bredr)
  · sovitinta ei koskaan nollata, sammuteta tai aseta näkyväksi
  · paritusagentti ei ole järjestelmän oletusagentti, joten se vastaa vain tämän lisäosan aloittamiin parituksiin
"""

from __future__ import annotations

import asyncio
import logging
import re

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.errors import DBusError
from dbus_fast.service import ServiceInterface, dbus_method

from .loki import harvaan, kunnossa, siivoa
from .virheet import Virhe

_LOKI = logging.getLogger(__name__)

SOVITIN = "org.bluez.Adapter1"
LAITE = "org.bluez.Device1"
AKKU = "org.bluez.Battery1"
SIIRTO = "org.bluez.MediaTransport1"
OMINAISUUDET = "org.freedesktop.DBus.Properties"
OLIOT = "org.freedesktop.DBus.ObjectManager"
A2DP_VASTAANOTIN = "0000110b-0000-1000-8000-00805f9b34fb"
AGENTTI = "/fi/klevra/kaiuttimet/agentti"
YHTEYS_YRITYKSET, YHTEYS_TAUKO_S = 5, 1.5
LOPETUS_YRITYKSET = 10
AVAUS_S = 10                    # musiikkikanavan avaus varaa radion: muut kaiuttimet odottavat enintään tämän
LOPETUS_KATTO_S = 8
OSOITE = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")

# BlueZin syy (lokiin) → meidän koodi. Bluetooth ei kerro varmasti, onko kaiutin toisen laitteen käytössä: torjuttu tai
# katkaistu yhteys viittaa siihen, vastaamaton kutsu voi olla myös sammutettu kaiutin.
TORJUTTU = ("refused", "busy", "aborted-by-remote", "aborted by remote", "reset by peer", "connection-limit", "already in use")
VASTAAMATON = ("page-timeout", "page timeout", "host is down", "timeout", "timed out", "no route", "noreply", "attemptfailed", "br-connection-canceled")
AVAIN = ("authentication", "key-missing", "auth", "not paired")
EI_AANTA = ("profile-unavailable", "protocol not available", "notavailable", "not available")


def tulkitse(nimi, teksti, paritus=False):
    """BlueZin virhe → koodi."""
    t = f"{nimi} {teksti}".lower()
    if any(s in t for s in TORJUTTU):
        return "varattu_toisella"
    if any(s in t for s in EI_AANTA):
        return "aani_ei_valmis"
    if "attemptfailed" in t and paritus:
        # Kaiutin löytyi juuri haussa, joten virta on päällä, mutta se ei ota yhteyttä vastaan.
        return "varattu_toisella"
    if any(s in t for s in AVAIN):
        return "paritus_epaonnistui"
    if any(s in t for s in VASTAAMATON):
        return "varattu_toisella" if paritus else "ei_vastaa"
    return "paritus_epaonnistui" if paritus else "ei_vastaa"


def on_aanilaite(o):
    if A2DP_VASTAANOTIN in [str(u).lower() for u in o.get("UUIDs") or []]:
        return True
    if (int(o.get("Class") or 0) >> 8) & 0x1F == 0x04:   # pääluokka Audio/Video
        return True
    return str(o.get("Icon") or "").startswith("audio-")


def kuuluvuus(rssi):
    if rssi is None:
        return None
    return "hyva" if rssi >= -65 else "kohtalainen" if rssi >= -80 else "heikko"


class _Agentti(ServiceInterface):
    """Hyväksyy vain laitteen, jota käyttäjä on juuri liittämässä."""

    def __init__(self):
        super().__init__("org.bluez.Agent1")
        self.sallittu = None

    def _tarkista(self, laite):
        if not self.sallittu or laite != self.sallittu:
            raise DBusError("org.bluez.Error.Rejected", "ei pyydetty")

    @dbus_method()
    def Release(self):  # noqa: N802
        pass

    @dbus_method()
    def Cancel(self):  # noqa: N802
        pass

    @dbus_method()
    def RequestPinCode(self, device: "o") -> "s":  # noqa: N802, F821
        self._tarkista(device)
        return "0000"

    @dbus_method()
    def RequestPasskey(self, device: "o") -> "u":  # noqa: N802, F821
        self._tarkista(device)
        return 0

    @dbus_method()
    def RequestConfirmation(self, device: "o", passkey: "u"):  # noqa: N802, F821
        self._tarkista(device)

    @dbus_method()
    def RequestAuthorization(self, device: "o"):  # noqa: N802, F821
        self._tarkista(device)

    @dbus_method()
    def AuthorizeService(self, device: "o", uuid: "s"):  # noqa: N802, F821
        self._tarkista(device)


class Bluetooth:
    def __init__(self, muutos=None):
        self.muutos = muutos or (lambda osoite, ominaisuudet: None)   # laitteen muutos: (osoite, {Connected: …})
        self.bus = None
        self.oliot = {}
        self.agentti = _Agentti()
        self._omistaja = None

    # ── Yhteys ──

    async def avaa(self):
        try:
            bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        except Exception as e:  # noqa: BLE001
            harvaan(_LOKI, logging.WARNING, "dbus", "D-Bus ei vastaa: %s", e)
            raise Virhe("bluetooth_ei_vastaa") from None
        self.bus = bus
        try:
            bus.add_message_handler(self._viesti)
            for saanto in ("type='signal',sender='org.bluez'",
                           "type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.bluez'"):
                await self._kutsu("/org/freedesktop/DBus", "org.freedesktop.DBus", "AddMatch", "s", [saanto], kohde="org.freedesktop.DBus")
            bus.export(AGENTTI, self.agentti)
            await self._lue()
            kunnossa("dbus")
        except BaseException:
            await self.sulje()
            raise

    async def _lue(self):
        vastaus = await self._kutsu("/", OLIOT, "GetManagedObjects")
        self.oliot = {p: {r: _pura(o) for r, o in rajat.items()} for p, rajat in vastaus[0].items()}
        try:
            # Ei RequestDefaultAgent-kutsua: muiden paritukset eivät tule meille.
            await self._kutsu("/org/bluez", "org.bluez.AgentManager1", "RegisterAgent", "os", [AGENTTI, "NoInputNoOutput"])
        except _BluezVirhe as e:
            if "AlreadyExists" not in e.nimi:
                harvaan(_LOKI, logging.WARNING, "agentti", "Paritusagentti ei rekisteröitynyt: %s", e)

    async def sulje(self):
        if self.bus:
            self.bus.disconnect()
            self.bus = None
        self.oliot = {}

    @property
    def auki(self):
        return bool(self.bus and self.bus.connected and self.oliot)

    async def _kutsu(self, polku, raja, jasen, allekirjoitus="", runko=(), kohde="org.bluez", aikaraja=25):
        if not self.bus or not self.bus.connected:
            raise Virhe("bluetooth_ei_vastaa")
        viesti = Message(destination=kohde, path=polku, interface=raja, member=jasen, signature=allekirjoitus, body=list(runko))
        try:
            v = await asyncio.wait_for(self.bus.call(viesti), aikaraja)
        except TimeoutError:
            raise _BluezVirhe("NoReply", "timeout") from None
        except (EOFError, OSError):
            raise Virhe("bluetooth_ei_vastaa") from None
        if v.message_type is MessageType.ERROR:
            if v.error_name in ("org.freedesktop.DBus.Error.ServiceUnknown", "org.freedesktop.DBus.Error.NameHasNoOwner"):
                raise Virhe("bluetooth_ei_vastaa")
            raise _BluezVirhe(v.error_name, str(v.body[0]) if v.body else "")
        return v.body

    def _viesti(self, v):
        if v.message_type is not MessageType.SIGNAL:
            return
        if v.member == "NameOwnerChanged" and v.body[0] == "org.bluez":
            # BlueZ käynnistyi uudelleen (tai sammui): vanha tieto ei päde.
            vanhat = [o[LAITE] for o in self.oliot.values() if LAITE in o]
            self.oliot = {}
            for laite in vanhat:
                self.muutos(laite.get("Address"), {"Connected": False})
            if v.body[2]:
                self._tausta = asyncio.get_running_loop().create_task(self._lue_uudelleen())
        elif v.member == "InterfacesAdded":
            polku, rajat = v.body
            self.oliot.setdefault(polku, {}).update({r: _pura(o) for r, o in rajat.items()})
            if LAITE in rajat:
                self.muutos(self.oliot[polku][LAITE].get("Address"), self.oliot[polku][LAITE])
        elif v.member == "InterfacesRemoved":
            polku, rajat = v.body
            olio = self.oliot.get(polku, {})
            for r in rajat:
                vanha = olio.pop(r, None)
                if r == LAITE and vanha:
                    self.muutos(vanha.get("Address"), {"Connected": False})
            if not olio:
                self.oliot.pop(polku, None)
        elif v.member == "PropertiesChanged":
            raja, muutokset, poistetut = v.body
            olio = self.oliot.setdefault(v.path, {}).setdefault(raja, {})
            muutokset = _pura(muutokset)
            olio.update(muutokset)
            for p in poistetut:
                olio.pop(p, None)
            if raja == LAITE and olio.get("Address"):
                self.muutos(olio["Address"], muutokset)

    async def _lue_uudelleen(self):
        await asyncio.sleep(1)
        try:
            await self._lue()
        except (Virhe, _BluezVirhe) as e:
            harvaan(_LOKI, logging.WARNING, "bluez", "BlueZin tietoja ei saatu: %s", e)

    # ── Luku ──

    def sovittimet(self):
        ulos = []
        for polku, o in sorted(self.oliot.items()):
            a = o.get(SOVITIN)
            if a and a.get("Address"):
                yhdistetty = sum(1 for p, x in self.oliot.items()
                                 if p.startswith(polku + "/") and x.get(LAITE, {}).get("Connected") and on_aanilaite(x[LAITE]))
                modalias = str(a.get("Modalias") or "")
                ulos.append({"tunnus": polku.rsplit("/", 1)[-1], "osoite": a["Address"], "nimi": a.get("Alias") or a.get("Name") or "",
                             "paalla": bool(a.get("Powered")), "yhdistetty": yhdistetty, "polku": polku, "modalias": modalias})
        return ulos

    def sovitin(self, tunnus=None):
        """Sovitin tunnuksella (hci0) tai osoitteella; ilman valintaa ensimmäinen päällä oleva."""
        kaikki = self.sovittimet()
        if not kaikki:
            raise Virhe("ei_sovitinta" if self.auki else "bluetooth_ei_vastaa")
        if tunnus:
            s = next((x for x in kaikki if tunnus in (x["tunnus"], x["osoite"])), None)
            if s is None:
                raise Virhe("ei_sovitinta")
            return s
        return next((x for x in kaikki if x["paalla"]), kaikki[0])

    def laite(self, osoite, sovitin_osoite=None):
        """(polku, ominaisuudet) tai (None, {}). Yhdistetty ja pariliitetty voittavat, jos sama laite näkyy kahdella sovittimella."""
        ehdokkaat = []
        for polku, o in self.oliot.items():
            d = o.get(LAITE)
            if not d or str(d.get("Address")).upper() != osoite:
                continue
            isanta = self.oliot.get(polku.rsplit("/", 1)[0], {}).get(SOVITIN, {}).get("Address")
            ehdokkaat.append((bool(sovitin_osoite) and isanta == sovitin_osoite, bool(d.get("Connected")), bool(d.get("Paired")), polku, d))
        if not ehdokkaat:
            return None, {}
        paras = max(ehdokkaat, key=lambda e: e[:3])
        return paras[3], paras[4]

    def sovittimella(self, osoite, sovitin_osoite):
        """Laitteen tiedot juuri tällä sovittimella tai None. `laite` palauttaisi toisen sovittimen laitteen."""
        return self._tarkka(osoite, sovitin_osoite)[1]

    def _tarkka(self, osoite, sovitin_osoite):
        for polku, o in self.oliot.items():
            d = o.get(LAITE)
            if d and str(d.get("Address")).upper() == osoite and self.oliot.get(polku.rsplit("/", 1)[0], {}).get(SOVITIN, {}).get("Address") == sovitin_osoite:
                return polku, d
        return None, None

    def akku(self, osoite):
        polku, _ = self.laite(osoite)
        p = self.oliot.get(polku, {}).get(AKKU, {}).get("Percentage") if polku else None
        return int(p) if p is not None else None

    def siirto(self, osoite):
        """Avoinna oleva ääniyhteys: {koodekki, bitpool, taajuus}. SBC:n asetusten neljäs tavu on suurin bitpool ja ensimmäisen ylemmät bitit
        taajuus (A2DP 4.3.2)."""
        polku, _ = self.laite(osoite)
        for p, o in self.oliot.items():
            t = o.get(SIIRTO)
            if polku and t and p.startswith(polku + "/"):
                koodi, a = t.get("Codec"), bytes(t.get("Configuration") or b"")
                sbc = koodi == 0 and len(a) == 4
                return {"koodekki": {0: "sbc", 2: "aac"}.get(koodi), "bitpool": a[3] if sbc else None, "bitpool_alaraja": a[2] if sbc else None,
                        "taajuus": {1: 48000, 2: 44100, 4: 32000, 8: 16000}.get(a[0] >> 4) if sbc else None}
        return {}

    def haku_kay(self, sovitin_osoite=None):
        """Hakeeko mikä tahansa ohjelma laitteita (myös Home Assistantin oma Bluetooth)."""
        return any(bool(o[SOVITIN].get("Discovering")) for o in self.oliot.values()
                   if SOVITIN in o and sovitin_osoite in (None, "", o[SOVITIN].get("Address")))

    # ── Toimet ──

    async def _varmista_paalla(self, s):
        if s["paalla"]:
            return
        try:
            await self._kutsu(s["polku"], OMINAISUUDET, "Set", "ssv", [SOVITIN, "Powered", Variant("b", True)])
        except _BluezVirhe as e:
            _LOKI.warning("Sovitin %s ei käynnistynyt: %s", s["tunnus"], e)
            raise Virhe("sovitin_pois") from None

    async def hae(self, kesto_s, tulos, sovitin=None):
        """Etsi kaiuttimia. `tulos(lista)` kutsutaan sekunnin välein, ja tosi arvo lopettaa haun. Haku päättyy aina, myös peruttaessa."""
        s = self.sovitin(sovitin)
        await self._varmista_paalla(s)
        ennen, aloitus = {p for p in self.oliot}, None
        try:
            # Käynnistys on saman finally-lohkon sisällä: peruutus voi osua hetkeen, jolloin haku jo käy mutta vastaus on matkalla.
            try:
                await self._kutsu(s["polku"], SOVITIN, "SetDiscoveryFilter", "a{sv}", [{"Transport": Variant("s", "bredr")}])
                aloitus = asyncio.ensure_future(self._kutsu(s["polku"], SOVITIN, "StartDiscovery"))
                await asyncio.shield(aloitus)
            except _BluezVirhe as e:
                _LOKI.warning("Haku ei käynnistynyt: %s", e)
                raise Virhe("kaynnissa" if "InProgress" in e.nimi else "bluetooth_ei_vastaa") from None
            for jaljella in range(int(kesto_s), 0, -1):
                if tulos(self._loydetyt(s, ennen), jaljella):
                    break
                await asyncio.sleep(1)
        finally:
            if aloitus is not None:
                # Oma tehtävä: lopetus menee loppuun, vaikka tämä peruttaisiin toisen kerran.
                self._lopetus = asyncio.ensure_future(self._lopeta_haku(s["polku"], aloitus))
                await asyncio.wait([self._lopetus], timeout=LOPETUS_KATTO_S)      # jumissa oleva BlueZ ei saa varata radiota: loput taustalla
        return self._loydetyt(s, ennen)

    async def _lopeta_haku(self, polku, aloitus):
        """BlueZ vastaa StopDiscoveryyn InProgress niin kauan kuin StartDiscovery on kesken (5.79 adapter.c, stop_discovery): haku jäisi käyntiin."""
        await asyncio.wait([aloitus])
        if not aloitus.cancelled():
            aloitus.exception()                 # virhe on jo kerrottu tai haku peruttiin
        for _ in range(LOPETUS_YRITYKSET):
            try:
                await self._kutsu(polku, SOVITIN, "StopDiscovery", aikaraja=5)
                return
            except _BluezVirhe as e:
                if "InProgress" not in e.nimi and "NoReply" not in e.nimi:
                    _LOKI.debug("Haun lopetus: %s", e)      # esimerkiksi «No discovery started»
                    return
                await asyncio.sleep(0.5)
            except Virhe as e:
                _LOKI.debug("Haun lopetus: %s", e)
                return
        _LOKI.warning("Bluetooth-haku ei pysähtynyt.")

    def _loydetyt(self, s, ennen):
        ulos = []
        for polku, o in self.oliot.items():
            d = o.get(LAITE)
            if not d or not polku.startswith(s["polku"] + "/") or not on_aanilaite(d):
                continue
            # BlueZ muistaa vanhoja laitteita. Näytä vain ne, jotka vastasivat nyt (RSSI), tulivat haun aikana tai ovat yhteydessä.
            if d.get("RSSI") is None and polku in ennen and not d.get("Connected"):
                continue
            ulos.append({"osoite": d["Address"], "osoite_lyhyt": d["Address"][-5:], "nimi": d.get("Name") or "Nimetön kaiutin",
                         "sovitin": s["tunnus"], "kuuluvuus": kuuluvuus(d.get("RSSI")), "_rssi": d.get("RSSI") or -200})
        ulos.sort(key=lambda x: -x["_rssi"])
        return [{k: v for k, v in x.items() if k != "_rssi"} for x in ulos]

    async def parita(self, osoite, sovitin_osoite=None):
        polku, d = self.laite(osoite, sovitin_osoite)
        if not polku:
            raise Virhe("ei_vastaa")
        if not on_aanilaite(d):
            raise Virhe("ei_aanilaite")
        if not d.get("Paired"):
            self.agentti.sallittu = polku
            try:
                await self._kutsu(polku, LAITE, "Pair", aikaraja=45)
            except _BluezVirhe as e:
                if "AlreadyExists" not in e.nimi:
                    _LOKI.warning("Paritus epäonnistui (%s): %s", osoite[-5:], e)
                    raise Virhe(tulkitse(e.nimi, e.teksti, paritus=True)) from None
            finally:
                self.agentti.sallittu = None
        # Luotettu: kaiutin saa itse ottaa yhteyden, kun siihen kytketään virta.
        try:
            await self._kutsu(polku, OMINAISUUDET, "Set", "ssv", [LAITE, "Trusted", Variant("b", True)])
        except _BluezVirhe as e:
            _LOKI.warning("Luottamusta ei saatu asetettua: %s", e)

    async def yhdista(self, osoite, sovitin_osoite=None):
        polku, d = self.laite(osoite, sovitin_osoite)
        if not polku or not d.get("Paired"):
            raise Virhe("paritus_epaonnistui")
        await self._esto(polku, d, False)      # kesken jäänyt siirto (virta poikki) ei saa jättää kaiutinta estetyksi
        # 🔴 `Connected` ei riitä: heti parituksen jälkeen se on tosi, vaikka ääniyhteyttä ei ole, ja kaiutin katkaisee tyhjän yhteyden parissa
        # sekunnissa (oikea koti 27.12.2026). Connect avaa puuttuvan ääniyhteyden, ja valmiiseen yhteyteen BlueZ vastaa AlreadyConnected.
        for yritys in range(YHTEYS_YRITYKSET):
            try:
                await self._kutsu(polku, LAITE, "Connect", aikaraja=30)
                return
            except _BluezVirhe as e:
                if "AlreadyConnected" in e.nimi:
                    return
                kesken = "InProgress" in e.nimi or "connection-busy" in e.teksti      # kaiutin avaa yhteyttä juuri itse
                if kesken and yritys + 1 < YHTEYS_YRITYKSET:
                    await asyncio.sleep(YHTEYS_TAUKO_S)
                    continue
                _LOKI.warning("Yhteys ei onnistunut (%s): %s", osoite[-5:], e)
                raise Virhe("ei_vastaa" if kesken else tulkitse(e.nimi, e.teksti)) from None

    async def avaa_musiikki(self, osoite, sovitin_osoite=None):
        """Avaa pelkkä musiikkikanava (A2DP) valmiiseen yhteyteen. Kaiutin voi avata itse vain puhelukanavan, eikä Connect silloin aina
        avaa puuttuvaa. Puhelukanavaa ei suljeta: PulseAudio saa akun prosentin siitä."""
        polku, d = self.laite(osoite, sovitin_osoite)
        if not polku or not d.get("Connected"):
            return
        try:
            await self._kutsu(polku, LAITE, "ConnectProfile", "s", [A2DP_VASTAANOTIN], aikaraja=AVAUS_S)
        except _BluezVirhe as e:
            if "AlreadyConnected" not in e.nimi:
                _LOKI.info("Musiikkikanava ei auennut (%s): %s", osoite[-5:], e)

    async def katkaise(self, osoite, sovitin_osoite=None):
        polku, d = self.laite(osoite, sovitin_osoite)
        if polku and d.get("Connected"):
            try:
                await self._kutsu(polku, LAITE, "Disconnect", aikaraja=10)
            except _BluezVirhe as e:
                _LOKI.info("Katkaisu (%s): %s", osoite[-5:], e)

    async def esta(self, osoite, sovitin_osoite, paalla):
        """Estä tai salli kaiuttimen oma yhteydenotto tähän sovittimeen (Device1.Blocked). Paritus säilyy.
        🔴 BlueZ muistaa eston uudelleenkäynnistyksen yli, ja estettyyn kaiuttimeen ei saa yhteyttä: `yhdista` purkaa sen aina."""
        await self._esto(*self._tarkka(osoite, sovitin_osoite), paalla)

    async def _esto(self, polku, d, paalla):
        if polku and bool(d.get("Blocked")) != paalla:
            try:
                await self._kutsu(polku, OMINAISUUDET, "Set", "ssv", [LAITE, "Blocked", Variant("b", paalla)], aikaraja=10)
            except _BluezVirhe as e:
                _LOKI.warning("Yhteyden %s ei onnistunut (%s): %s", "esto" if paalla else "salliminen", str(d.get("Address"))[-5:], e)

    async def poista(self, osoite, sovitin_osoite=None):
        polku, _ = self.laite(osoite, sovitin_osoite)
        if polku:
            try:
                await self._kutsu(polku.rsplit("/", 1)[0], SOVITIN, "RemoveDevice", "o", [polku], aikaraja=10)
            except _BluezVirhe as e:
                _LOKI.info("Parituksen poisto (%s): %s", osoite[-5:], e)


class _BluezVirhe(Exception):
    def __init__(self, nimi, teksti):
        self.nimi, self.teksti = nimi or "", siivoa(teksti)
        super().__init__(f"{self.nimi}: {self.teksti}")


def _pura(o):
    return {k: v.value if isinstance(v, Variant) else v for k, v in o.items()}
