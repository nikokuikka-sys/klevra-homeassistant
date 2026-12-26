"""🌐 Internetin nopeusmittauksen oma prosessi (nettinopeus.py käynnistää). Vain Pythonin vakiokirjasto.

Ajetaan erillään Home Assistantista: `python -I nettinopeus_ajo.py '<asetukset>'`, tulos yhtenä JSON-rivinä. Lataus tai lähetys gigabitin nopeudella
kuormittaa suoritinta, eikä se saa viedä vuoroa Home Assistantin silmukalta. `-I` on pakollinen: samassa kansiossa on `select.py`, joka peittäisi
Pythonin oman moduulin.

🔴 Siirretyn datan yläraja on pyynnöissä: jokainen yhteys pyytää vain oman osansa, joten raja ei ylity nopeallakaan verkolla.
🔴 Mittauspalvelimen vastausotsakkeita (IP-osoite, operaattori, sijainti) ei lueta eikä tulosteta.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import sys
import threading
import time
from statistics import median
from urllib.parse import urlsplit

PALA = 64 * 1024
NAYTE_S = 0.02
LAMMITTELY_S = 1.0          # yhteys kiihtyy: alku ei kuulu nopeuteen
LAMMITTELY_OSA = 0.25
IKKUNA_MIN_S = 0.02
VIIVEKOKEITA = 8


class Virhe(Exception):
    pass


def nopeus(naytteet, katto):
    """[(aika s, tavut)] siirron alusta → Mbit/s tai None. Lämmittelyn jälkeinen osa; hyvin lyhyessä siirrossa koko siirto. Puhdas."""
    if len(naytteet) < 2:
        return None
    t0, _ = naytteet[0]
    loppu_t, loppu_b = naytteet[-1]
    alku = next(((t, b) for t, b in naytteet if t - t0 >= LAMMITTELY_S or b >= katto * LAMMITTELY_OSA), naytteet[0])
    if loppu_t - alku[0] < IKKUNA_MIN_S or loppu_b <= alku[1]:
        alku = naytteet[0]
    kesto, tavut = loppu_t - alku[0], loppu_b - alku[1]
    return round(tavut * 8 / kesto / 1e6, 1) if kesto > 0 and tavut > 0 else None


def _matkalla(s) -> int:
    """Tavut, jotka on annettu käyttöjärjestelmälle mutta joita vastapää ei ole kuitannut (Linux)."""
    try:
        import fcntl
        import struct
        import termios

        return struct.unpack("i", fcntl.ioctl(s, termios.TIOCOUTQ, b"\0" * 4))[0]
    except (ImportError, OSError, ValueError, AttributeError):
        return 0


class Mittaus:
    def __init__(self, a, kello=time.monotonic):
        self.a, self.kello = a, kello
        self.osoite = urlsplit(a["piste"])
        self.takaraja = kello() + a["aikaraja_s"]
        self.siirretty = 0
        self.tls = None
        if self.osoite.scheme == "https":
            try:
                import certifi          # Home Assistantin oma riippuvuus; ilman sitä käyttöjärjestelmän varmenteet

                self.tls = ssl.create_default_context(cafile=certifi.where())
            except ImportError:
                self.tls = ssl.create_default_context()

    def _yhteys(self):
        raja = min(5.0, self.takaraja - self.kello())
        if raja <= 0:
            raise Virhe("aikaraja")
        o = self.osoite
        y = http.client.HTTPSConnection(o.hostname, o.port, timeout=raja, context=self.tls) if self.tls else http.client.HTTPConnection(o.hostname, o.port, timeout=raja)
        y.connect()
        return y

    @staticmethod
    def _tarkista(v):
        if v.status != 200:
            raise Virhe("mittauspiste_hylkasi")

    def viive(self):
        """Pienen pyynnön edestakainen aika millisekunteina (mediaani). Yhteyden avaus ei ole mukana."""
        y = self._yhteys()
        try:
            ajat = []
            for _ in range(VIIVEKOKEITA + 1):
                alku = self.kello()
                y.request("GET", self.a["lataus"] + "0", headers={"User-Agent": self.a["ohjelma"]})
                v = y.getresponse()
                self._tarkista(v)
                self.siirretty += len(v.read(PALA))
                ajat.append((self.kello() - alku) * 1000)
            return round(median(ajat[1:]), 1)
        finally:
            y.close()

    def _lataaja(self, y, osuus, laskuri, i, seis):
        y.request("GET", self.a["lataus"] + str(osuus), headers={"User-Agent": self.a["ohjelma"]})
        v = y.getresponse()
        self._tarkista(v)
        while not seis.is_set() and laskuri[i] < osuus:
            n = len(v.read1(min(PALA, osuus - laskuri[i])))      # read1: hidas verkko näkyy heti, ei vasta täydestä palasta
            if not n:
                if laskuri[i] < osuus:
                    raise Virhe("ei_yhteytta")
                break
            laskuri[i] += n

    def _lahettaja(self, y, osuus, laskuri, i, seis):
        data = memoryview(os.urandom(PALA))
        y.putrequest("POST", self.a["lahetys"])
        for k, x in (("User-Agent", self.a["ohjelma"]), ("Content-Type", "application/octet-stream"), ("Content-Length", str(osuus))):
            y.putheader(k, x)
        y.endheaders()
        while not seis.is_set() and laskuri[i] < osuus:
            n = min(PALA, osuus - laskuri[i])
            y.sock.sendall(data[:n])
            laskuri[i] += n
        if not seis.is_set():
            self._tarkista(y.getresponse())

    def siirto(self, tyo, katto):
        """Yksi suunta rinnakkaisilla yhteyksillä. Loppuu aikaan tai siihen, että ensimmäinen yhteys on siirtänyt osuutensa. → Mbit/s tai Virhe."""
        n = self.a["yhteyksia"]
        osuus, laskuri, virheet, seis = katto // n, [0] * n, [], threading.Event()
        yhteydet = []
        valmis = [False] * n
        try:
            for _ in range(n):
                yhteydet.append(self._yhteys())
        except BaseException:
            for y in yhteydet:
                y.close()
            raise
        vastakkeet = [y.sock for y in yhteydet]

        def aja(i):
            try:
                tyo(yhteydet[i], osuus, laskuri, i, seis)
            except (Virhe, OSError, http.client.HTTPException, AttributeError, ValueError) as e:
                if not seis.is_set():       # mittaus sulki yhteyden itse: ei virhe
                    virheet.append(str(e) if isinstance(e, Virhe) else "ei_yhteytta")
            valmis[i] = True

        saikeet = [threading.Thread(target=aja, args=(i,), daemon=True) for i in range(n)]
        lahetys = tyo == self._lahettaja

        def summa():
            return sum(max(0, b - (_matkalla(s) if lahetys else 0)) for b, s in zip(laskuri, vastakkeet))

        avattu = edellinen = self.kello()
        for s in saikeet:
            s.start()
        naytteet = []
        try:
            while True:
                nyt, tavut = self.kello(), summa()
                if tavut > 0:
                    if not naytteet:
                        naytteet.append((edellinen, 0))     # siirto alkoi edellisen näytteen jälkeen
                    naytteet.append((nyt, tavut))
                edellinen = nyt
                if virheet or nyt >= self.takaraja or nyt - (naytteet[0][0] if naytteet else avattu) >= self.a["suunta_s"]:
                    break
                if any(b >= osuus for b in laskuri) and (not lahetys or any(valmis)):
                    break
                time.sleep(NAYTE_S)
        finally:
            seis.set()
            for s in vastakkeet:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            for s in saikeet:
                s.join(1)
            self.siirretty += sum(laskuri)
            for y in yhteydet:
                y.close()
        if virheet:
            raise Virhe(virheet[0])
        tulos = nopeus(naytteet, katto)
        if tulos is None:
            raise Virhe("aikaraja" if self.kello() >= self.takaraja else "ei_yhteytta")
        return tulos

    def aja(self):
        """Lataus on mittauksen ydin: ilman sitä tulosta ei ole. Puuttuva lähetys tai viive on None, ei nolla."""
        ulos = {"lataus": None, "lahetys": None, "viive": None, "tavut": 0, "syy": None}
        for nimi, tee in (("viive", self.viive), ("lataus", lambda: self.siirto(self._lataaja, self.a["lataus_max"])),
                          ("lahetys", lambda: self.siirto(self._lahettaja, self.a["lahetys_max"]))):
            try:
                ulos[nimi] = tee()
            except Virhe as e:
                ulos["syy"] = ulos["syy"] or str(e)
            except (OSError, http.client.HTTPException):
                ulos["syy"] = ulos["syy"] or "ei_yhteytta"
            if nimi == "lataus" and ulos["lataus"] is None:
                break
        ulos["tavut"] = self.siirretty
        return ulos


def main():
    try:
        os.nice(10)
    except (OSError, AttributeError):
        pass
    print(json.dumps(Mittaus(json.loads(sys.argv[1])).aja()), flush=True)


if __name__ == "__main__":
    main()
