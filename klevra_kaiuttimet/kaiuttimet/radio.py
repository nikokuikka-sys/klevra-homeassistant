"""Bluetooth-radion mittaus ja laskenta: signaali yhteyden aikana, sovittimen lähetysmäärä ja SBC-yhteyksien kuorma.

BlueZ kertoo signaalin D-Busissa vain haun aikana. Yhteyden aikana sen saa sovittimelta HCI-komennolla Read RSSI. Ydin sallii sen ilman
lisäoikeuksia (Linux 6.12 net/bluetooth/hci_sock.c, hci_sec_filter), mutta vain isännän verkossa, joka lisäosalla on jo.
Tämä vain lukee: mikään komento ei muuta sovitinta tai yhteyttä.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import os
import socket
import struct
import time

AF_BLUETOOTH, BTPROTO_HCI, SOL_HCI, HCI_FILTER = 31, 1, 0, 2
HCIGETDEVINFO, HCIGETCONNINFO = 0x800448D3, 0x800448D5        # _IOR('H', 211 / 213, int)
READ_LAATU, READ_RSSI = 0x1403, 0x1405                        # OGF 5 (Status Parameters): Read Link Quality, Read RSSI
KOMENTO, TAPAHTUMA, VALMIS = 0x01, 0x04, 0x0E
ACL = 1
VASTAUS_S = 1.0

# SBC: 8 alikaistaa, 16 lohkoa, joint stereo. PulseAudio 17 käyttää musiikille aina enintään bitpoolia 53 (a2dp-codecs.h).
BITPOOL, TAAJUUS = 53, 44100
OTSIKOT = 12 + 1 + 4                                          # RTP, SBC:n pakettiotsikko, L2CAP
VALI_S = 6 * 625e-6                                           # viiden aikavälin paketti ja kuittaus
PAKETIT = {"3 Mbit/s": 1021, "2 Mbit/s": 679, "1 Mbit/s": 339}  # 3-DH5, 2-DH5 ja DH5: hyötykuorma tavuina (Core Specification, Vol 2 Part B)


def kuorma(kaiuttimia, bitpool=BITPOOL, taajuus=TAAJUUS):
    """Kuinka suuren osan radion ajasta kaiuttimet vievät ilman yhtään uudelleenlähetystä, ja paljonko sovittimelle lähtee (kbit/s).

    Laskettu, ei mitattu: Bluetooth ei kerro, millä nopeudella kukin yhteys toimii. Siksi arvo on jokaiselle nopeudelle."""
    kehys = 13 + 2 * bitpool
    radio, lahetys = {}, 0
    for nopeus, tila in PAKETIT.items():
        kehyksia = max(1, min(15, (tila - OTSIKOT) // kehys))
        paketteja = taajuus / 128 / kehyksia
        radio[nopeus] = kaiuttimia * paketteja * VALI_S
        if nopeus == "2 Mbit/s":
            lahetys = round(kaiuttimia * paketteja * (kehyksia * kehys + OTSIKOT + 5) * 8 / 1000)
    return {"radio": radio, "kbit": lahetys}


def _osoite(teksti):
    return bytes.fromhex(teksti.replace(":", ""))[::-1]


class Hci:
    """Yhden luvun ajaksi avattu raakasoketti sovittimeen."""

    def __init__(self, numero):
        self.numero = numero
        self._s = socket.socket(AF_BLUETOOTH, socket.SOCK_RAW | socket.SOCK_CLOEXEC, BTPROTO_HCI)
        try:
            # Python ei aina osaa Bluetooth-osoitteita (riippuu käännöksestä), joten bind tehdään suoraan.
            libc = ctypes.CDLL(None, use_errno=True)
            osoite = struct.pack("<HHH", AF_BLUETOOTH, numero, 0)
            if libc.bind(self._s.fileno(), osoite, len(osoite)) < 0:
                n = ctypes.get_errno()
                raise OSError(n, os.strerror(n))
            self._s.settimeout(VASTAUS_S)
        except BaseException:
            self._s.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._s.close()

    def lahetetty(self):
        """Tavuja sovittimelle käynnistyksestä alkaen (hci_dev_info.stat.byte_tx, 32-bittinen laskuri)."""
        p = bytearray(92)
        struct.pack_into("<H", p, 0, self.numero)
        fcntl.ioctl(self._s, HCIGETDEVINFO, p)
        return struct.unpack_from("<I", p, 88)[0]

    def _kysy(self, komento, kahva):
        self._s.setsockopt(SOL_HCI, HCI_FILTER, struct.pack("<IIIHxx", 1 << TAPAHTUMA, 1 << VALMIS, 0, komento))
        self._s.send(struct.pack("<BHBH", KOMENTO, komento, 2, kahva))
        loppu = time.monotonic() + VASTAUS_S
        while time.monotonic() < loppu:
            v = self._s.recv(260)
            if len(v) >= 10 and v[0] == TAPAHTUMA and v[1] == VALMIS and struct.unpack_from("<H", v, 4)[0] == komento:
                if v[6]:
                    return None
                if struct.unpack_from("<H", v, 7)[0] == kahva:
                    return v[9]
        return None

    def signaali(self, osoite):
        """(signaali dB, linkin laatu 0–255) tai None, jos kaiutin ei ole yhteydessä tähän sovittimeen."""
        p = bytearray(24)
        p[:7] = _osoite(osoite) + bytes([ACL])
        try:
            fcntl.ioctl(self._s, HCIGETCONNINFO, p)
        except OSError as e:
            if e.errno == errno.ENOENT:
                return None
            raise
        kahva = struct.unpack_from("<H", p, 8)[0]
        db, laatu = self._kysy(READ_RSSI, kahva), self._kysy(READ_LAATU, kahva)
        return None if db is None else (db - 256 if db > 127 else db, laatu)


def lue(sovitin, osoitteet, avaa=Hci):
    """{"lahetetty": tavuja, "signaalit": {osoite: (dB, laatu)}}. Kutsutaan säikeessä. OSError = ei saatavilla."""
    with avaa(int(sovitin.removeprefix("hci"))) as h:
        ulos = {"lahetetty": h.lahetetty(), "aika": time.monotonic(), "signaalit": {}}
        for o in osoitteet:
            try:
                ulos["signaalit"][o] = h.signaali(o)
            except TimeoutError:
                ulos["signaalit"][o] = None
        return ulos


# ── Tulkinta ──

HEIKKO_DB = -10          # näin paljon hyvän vastaanottoalueen alla [raja mitattava kotona]
TULKITTAVA_DB = -40      # tätä pienempi ei voi olla ero hyvään alueeseen: sovitin kertoo jotain muuta, joten sitä ei tulkita
HUONO_KATKOA = 3
HUONO_LAATU_S = 10       # sekuntia minuutissa heikennetyllä laadulla


def tulkittava(db, vayla):
    """Ero hyvään alueeseen tai None, jos lukema ei ole se.

    🔴 USB-sovittimen lukemaa ei tulkita: kotimittauksessa 28.12.2026 (Realtek, UB500) kaiutin soi 10 minuuttia ilman yhtään häiriötä lukemalla −30,
    joka olisi erona hyvään alueeseen lähes kuulumaton. Sovitin kertoo siis jotain muuta."""
    return db if db is not None and db >= TULKITTAVA_DB and vayla != "usb" else None


def yhteys(db, katkoja, soitto_s, kaiuttimia, laatu_alhaalla_s=0):
    """Kaiuttimen yhteys sanoina. `db` = ero hyvään vastaanottoalueeseen (0 = alueella, miinus = sen alla; Core Specification, Read RSSI),
    `katkoja` = radion takkuilut viime minuutin soitossa. Taso tulee ensin mitatuista katkoista, koska pieni miinus ei vielä kuulu."""
    db = tulkittava(db, None)
    heikko = db is not None and db <= HEIKKO_DB
    if katkoja >= HUONO_KATKOA or laatu_alhaalla_s >= HUONO_LAATU_S:
        taso = "huono"
    elif heikko or (katkoja and db is not None and db < 0):
        taso = "heikko"
    elif db is not None or soitto_s >= 30:
        taso = "hyva"
    else:
        return {"taso": None, "selite": "Yhteyttä ei ole vielä mitattu.", "neuvo": None}
    if taso == "hyva":
        return {"taso": taso, "selite": "Yhteys on hyvä.", "neuvo": None}
    if db is not None and db < 0:
        return {"taso": taso, "neuvo": "lahemmas",
                "selite": ("Yhteys pätkii, ja signaali on heikko." if taso == "huono" else "Signaali on heikko.")
                + " Siirrä kaiutin lähemmäs Home Assistant -laitetta tai pois metallin ja seinien takaa."}
    if kaiuttimia > 1:
        return {"taso": taso, "neuvo": "vahemman_kaiuttimia",
                "selite": f"Yhteys pätkii{', vaikka signaali riittää' if db is not None else ''}. Samalla Bluetooth-sovittimella on {kaiuttimia} kaiutinta, "
                          "ja jokainen kuormittaa sitä myös hiljaa ollessaan. Valitse Tarkista ääni, niin näet, onko syy siinä."}
    return {"taso": taso, "neuvo": "tarkista", "selite": "Yhteys pätkii. Valitse Tarkista ääni, niin näet todennäköisimmän syyn."}
