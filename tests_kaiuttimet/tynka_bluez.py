"""BlueZin tynkä oikealla D-Bus-väylällä. Yhdistetty kaiutin saa PulseAudioon nielun samalla nimellä kuin HAOSissa."""

import asyncio
import subprocess

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus

A2DP = "0000110b-0000-1000-8000-00805f9b34fb"


def pactl(*a):
    return subprocess.run(["pactl", *a], capture_output=True, text=True, check=True).stdout.strip()


class Kaiutin:
    def __init__(self, osoite, nimi, luokka=0x240414, uuid=(A2DP,), virta=True, varattu=False, torjuu=False, aani=True, katkoo=0, kesken=0):
        self.osoite, self.nimi, self.luokka, self.uuid = osoite, nimi, luokka, list(uuid)
        self.virta, self.varattu, self.torjuu, self.aani = virta, varattu, torjuu, aani
        self.katkoo, self.kesken = katkoo, kesken      # montako kertaa yhteys katkeaa heti / on kesken
        self.moduuli, self.aaniyhteys = None, False
        self.rssi = -50
        self.polku = None              # sovittimen laite, johon ollaan yhteydessä: sama kaiutin voi näkyä kahdella sovittimella
        self.paritustila = True        # uusi sovitin löytää kaiuttimen vain paritustilassa
        self.palaa_itse = False        # ottaa itse yhteyden luotettuun sovittimeen pian katkaisun jälkeen
        self.poistuu_paritustilasta = False     # katkaisu lopettaa paritustilan: painiketta on painettava uudelleen

    @property
    def nielu(self):
        return f"bluez_sink.{self.osoite.replace(':', '_')}.a2dp_sink"


class TynkaBluez:
    def __init__(self, sovittimet=(("hci0", "00:00:5E:00:53:01"),)):
        self.sovittimet = {f"/org/bluez/{n}": o for n, o in sovittimet}
        self.laitteet = {}            # polku → Kaiutin (maailmassa olevat)
        self.tunnetut = {}            # polku → ominaisuudet (BlueZin muistissa)
        self.kutsut = []
        self.jaaneet_estot = []       # paritus poistettiin estettynä: esto jäisi sovittimen muistiin
        self.haku, self.haku_alkaa = {}, set()
        self.suodatin = None
        self.agentti = None
        self.kysy_agentilta = None    # polku, josta agentilta kysytään (None = paritettava laite)
        self.akku = {}
        self.avaus_kestaa = 0         # ConnectProfile vastaa vasta näin monen sekunnin kuluttua

    async def kaynnista(self):
        self.bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        self.bus.add_message_handler(self._viesti)
        await self.bus.request_name("org.bluez")
        return self

    def lisaa(self, k, sovitin="hci0"):
        self.laitteet[f"/org/bluez/{sovitin}/dev_{k.osoite.replace(':', '_')}"] = k
        return k

    def _polku(self, k):
        return k.polku or next(p for p, x in self.laitteet.items() if x is k)

    def signaali(self, polku, raja, jasen, sig, runko):
        self.bus.send(Message(message_type=MessageType.SIGNAL, path=polku, interface=raja, member=jasen, signature=sig, body=runko))

    def _muuta(self, polku, **o):
        self.tunnetut[polku].update(o)
        self.signaali(polku, "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as",
                      ["org.bluez.Device1", {a: _v(a, b) for a, b in o.items()}, []])

    def _nay(self, polku):
        k = self.laitteet[polku]
        if polku not in self.tunnetut:
            self.tunnetut[polku] = {"Address": k.osoite, "Name": k.nimi, "Class": k.luokka, "UUIDs": k.uuid, "Paired": False,
                                    "Trusted": False, "Connected": False, "RSSI": k.rssi}
            self.signaali("/", "org.freedesktop.DBus.ObjectManager", "InterfacesAdded", "oa{sa{sv}}",
                          [polku, {"org.bluez.Device1": {a: _v(a, b) for a, b in self.tunnetut[polku].items()}}])
        else:
            self._muuta(polku, RSSI=k.rssi)

    def yhdisty(self, k):
        """Kaiutin yhdistyy (myös omasta aloitteestaan)."""
        k.aaniyhteys = True
        if k.aani and k.moduuli is None:
            k.moduuli = pactl("load-module", "module-null-sink", f"sink_name={k.nielu}", "rate=48000")
        self._muuta(self._polku(k), Connected=True)

    def katkea(self, k):
        k.aaniyhteys = False
        if k.moduuli is not None:
            pactl("unload-module", k.moduuli)
            k.moduuli = None
        if self._polku(k) in self.tunnetut:
            self._muuta(self._polku(k), Connected=False)
        if k.poistuu_paritustilasta:
            k.paritustila = False
        if k.palaa_itse:
            asyncio.get_running_loop().call_later(0.4, self._palaa, k)

    def _yhdistetty(self, k):
        return any(self.laitteet.get(p) is k and d["Connected"] for p, d in self.tunnetut.items())

    def _palaa(self, k):
        """Kaiutin ottaa itse yhteyden sovittimeen, johon se on paritettu. Estetty (Blocked) sovitin torjuu sen."""
        for p, d in self.tunnetut.items():
            if self.laitteet.get(p) is k and k.virta and d["Trusted"] and not d.get("Blocked") and not self._yhdistetty(k):
                k.polku = p
                self.yhdisty(k)
                return

    async def _kuuluta(self, sovitin):
        """Haku käy: vastaa vain kaiutin, joka ei ole yhteydessä mihinkään (oikea koti 28.12.2026)."""
        while self.haku.get(sovitin):
            for p, x in list(self.laitteet.items()):
                if p.startswith(sovitin + "/") and x.virta and not x.varattu and not self._yhdistetty(x) and (x.paritustila or self.tunnetut.get(p, {}).get("Paired")):
                    self._nay(p)
            await asyncio.sleep(0.3)

    def irrota_sovitin(self, nimi):
        """USB-sovitin vedetään irti: sen laitteet ja lopuksi sovitin itse katoavat."""
        juuri = f"/org/bluez/{nimi}"
        for p in [p for p in self.tunnetut if p.startswith(juuri + "/")]:
            k = self.laitteet[p]
            if k.polku == p:
                self.katkea(k)
                k.polku = None
            self.tunnetut.pop(p)
            self.signaali("/", "org.freedesktop.DBus.ObjectManager", "InterfacesRemoved", "oas", [p, ["org.bluez.Device1"]])
        for p in [p for p in self.laitteet if p.startswith(juuri + "/")]:
            self.laitteet.pop(p)
        self.sovittimet.pop(juuri)
        self.signaali("/", "org.freedesktop.DBus.ObjectManager", "InterfacesRemoved", "oas", [juuri, ["org.bluez.Adapter1"]])

    def _tyhja_katkeaa(self, k):
        if not k.aaniyhteys:
            self.katkea(k)

    def _viesti(self, m):
        if m.message_type is not MessageType.METHOD_CALL or not str(m.path).startswith(("/org/bluez", "/")) or m.interface == "org.freedesktop.DBus":
            return None
        if m.destination not in ("org.bluez", self.bus.unique_name):
            return None
        self.kutsut.append((m.path, m.member, list(m.body)))
        asyncio.get_running_loop().create_task(self._vastaa(m))
        return True

    async def _vastaa(self, m):
        try:
            sig, runko = await self._tee(m) or ("", [])
            self.bus.send(Message.new_method_return(m, sig, runko))
        except _V as e:
            self.bus.send(Message.new_error(m, e.nimi, e.teksti))

    async def _tee(self, m):
        k, t = self.laitteet.get(m.path), self.tunnetut.get(m.path)
        if m.member == "GetManagedObjects":
            o = {p: {"org.bluez.Adapter1": {"Address": Variant("s", a), "Alias": Variant("s", "testi"), "Powered": Variant("b", True)}}
                 for p, a in self.sovittimet.items()}
            for p, d in self.tunnetut.items():
                o[p] = {"org.bluez.Device1": {a: _v(a, b) for a, b in d.items()}}
                if p in self.akku:
                    o[p]["org.bluez.Battery1"] = {"Percentage": Variant("y", self.akku[p])}
            return "a{oa{sa{sv}}}", [o]
        if m.member == "RegisterAgent":
            self.agentti = (m.sender, m.body[0])
        elif m.member == "SetDiscoveryFilter":
            self.suodatin = {a: b.value for a, b in m.body[0].items()}
        elif m.member == "StartDiscovery":
            self.haku[m.path] = True
            self.haku_alkaa.add(m.path)
            await asyncio.sleep(0.2)
            self.haku_alkaa.discard(m.path)
            self.kuulutus = asyncio.get_running_loop().create_task(self._kuuluta(m.path))
            await asyncio.sleep(0)
        elif m.member == "StopDiscovery":
            # Oikea BlueZ (5.79 adapter.c, stop_discovery): StartDiscovery on vielä kesken.
            if m.path in self.haku_alkaa:
                raise _V("org.bluez.Error.InProgress", "Operation already in progress")
            if not self.haku.get(m.path):
                raise _V("org.bluez.Error.Failed", "No discovery started")
            self.haku[m.path] = False
        elif m.member == "Pair":
            if not k.virta or k.varattu:
                raise _V("org.bluez.Error.ConnectionAttemptFailed", "Page Timeout")
            if k.torjuu:
                raise _V("org.bluez.Error.AuthenticationFailed", "Authentication Failed")
            v = await self.bus.call(Message(destination=self.agentti[0], path=self.agentti[1], interface="org.bluez.Agent1",
                                            member="RequestConfirmation", signature="ou", body=[self.kysy_agentilta or m.path, 123456]))
            if v.message_type is MessageType.ERROR:
                raise _V("org.bluez.Error.AuthenticationRejected", "Authentication Rejected")
            # Oikea BlueZ: paritus jättää radioyhteyden auki (Connected), mutta ääniyhteyttä ei ole ja kaiutin katkaisee tyhjän yhteyden.
            k.polku = m.path
            self._muuta(m.path, Paired=True, Connected=True)
            asyncio.get_running_loop().call_later(1.5, self._tyhja_katkeaa, k)
        elif m.member == "Connect":
            if t.get("Blocked"):
                raise _V("org.bluez.Error.Failed", "br-connection-profile-unavailable")
            if any(self.haku.values()):
                raise _V("org.bluez.Error.InProgress", "br-connection-busy")
            if not k.virta:
                await asyncio.sleep(0.3)
                raise _V("org.bluez.Error.Failed", "br-connection-page-timeout")
            if k.varattu:
                raise _V("org.bluez.Error.Failed", "br-connection-refused")
            if k.kesken:
                k.kesken -= 1
                raise _V("org.bluez.Error.InProgress", "br-connection-busy")
            if k.moduuli is not None:
                raise _V("org.bluez.Error.AlreadyConnected", "Already Connected")
            if k.katkoo:
                k.katkoo -= 1
                self._muuta(m.path, Connected=True)
                asyncio.get_running_loop().call_later(0.3, self._tyhja_katkeaa, k)
                return None
            k.polku = m.path
            self.yhdisty(k)
        elif m.member == "ConnectProfile":
            await asyncio.sleep(self.avaus_kestaa)
        elif m.member == "Disconnect":
            if m.path == self._polku(k):
                self.katkea(k)
        elif m.member == "RemoveDevice":
            p = m.body[0]
            if p in self.laitteet and p == self._polku(self.laitteet[p]):
                self.katkea(self.laitteet[p])
            if (self.tunnetut.pop(p, None) or {}).get("Blocked"):
                self.jaaneet_estot.append(p)
            self.signaali("/", "org.freedesktop.DBus.ObjectManager", "InterfacesRemoved", "oas", [p, ["org.bluez.Device1"]])
        elif m.member == "Set":
            if t is not None:
                self._muuta(m.path, **{m.body[1]: m.body[2].value})
                if m.body[1] == "Blocked" and m.body[2].value and t["Connected"]:
                    self.katkea(k)
        return None

    def sulje(self):
        for k in self.laitteet.values():
            if k.moduuli is not None:
                pactl("unload-module", k.moduuli)
                k.moduuli = None
        self.bus.disconnect()


class _V(Exception):
    def __init__(self, nimi, teksti):
        self.nimi, self.teksti = nimi, teksti


def _v(a, b):
    return Variant({"Class": "u", "UUIDs": "as", "RSSI": "n"}.get(a, "b" if isinstance(b, bool) else "s"), b)
