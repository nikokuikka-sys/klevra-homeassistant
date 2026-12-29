"""Kuulutukset suoraan kaiuttimeen: palohälytys, sauna ja muut. Ei riipu Music Assistantista.

Kuulutuksen aikana mykistys avataan, voimakkuus asetetaan ja musiikki vaimenee. Käyttäjän oma voimakkuus on tallessa
tiedoissa eikä muutu, joten se palautuu myös silloin, kun lisäosa käynnistyy kesken kuulutuksen.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import math
import secrets
import threading
import time
import wave
from array import array
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .aani import AaniVirhe, Virta
from .virheet import Virhe

_LOKI = logging.getLogger(__name__)

LAJIT = {"palo": 100, "vesi": 80, "sauna": 70, "muu": 70}     # oletusvoimakkuus. PulseAudion asteikko on kuutiollinen: 40 % = −24 dB, 70 % = −9 dB
YOLLA = {"sauna": 45, "muu": 40}                               # kello 22–07 entiset tasot
YO = (22, 7)
MUSIIKKI = {"palo": 0.0, "vesi": 0.0}                         # musiikin taso hälytyksen aikana
TAUSTALLE = 0.2                                                # muuten −14 dB: musiikki kuuluu taustalla, ja puhe (−16 LUFS) on noin 12 dB tavallista musiikkia (−14 LUFS) voimakkaampi
LIUKU_ALAS_S, LIUKU_YLOS_S = 0.6, 1.5                          # tavallinen kuulutus. Hälytys hiljentää musiikin heti
PALO_VALI_MAX_S = 300      # pisin kuulutusväli, jota tuetaan
PITO_MIN_S = 90             # vesivuoto: lyhin raja viimeisestä pyynnöstä
PALO_PITO_S = 2 * PALO_VALI_MAX_S + 30   # palo aina, ja vesi kun kutsuja ei kerro väliään: yksi kuulutus saa jäädä välistä
PALO_NOSTO_S = 1.0         # palossa tason nostoa ei odoteta tätä pidempään
VAPAUTUS_S = 1.7           # oma ääni ei ole alkanut: Music Assistant saa kaiuttimen ennen kuin Klevran varatie lähtee (2 s)
VARATIE_S = 30             # näin kauan Music Assistantin kuulutukselle annetaan tilaa palokuulutusten välissä
KESTO_MAX_S = 60
JONO_MAX = 3
UUSI_YRITYS_S = (1, 2, 4)   # soitto epäonnistui: näin pian toistuvaa hälytystä yritetään uudelleen
YLIAIKA_S = 5             # jumiutunut kaiutin vapautetaan, kun ääni on myöhässä näin paljon


def _tunti():
    return time.localtime().tm_hour


def oletustaso(laji):
    """Kuulutuksen voimakkuus, kun pyytäjä ei anna sitä. Kello on kodin aika (Supervisor antaa lisäosalle aikavyöhykkeen)."""
    tunti = _tunti()
    return YOLLA.get(laji, LAJIT[laji]) if tunti >= YO[0] or tunti < YO[1] else LAJIT[laji]


@dataclass
class Aani:
    taajuus: int
    kanavat: int
    data: bytes = field(repr=False)

    @property
    def kesto_s(self):
        return len(self.data) / (2 * self.kanavat * self.taajuus)


@dataclass
class Kuulutus:
    laji: str
    voimakkuus: int | None        # None = kaiuttimen oma taso (kokeiluääni)
    aanet: list
    toisto: bool = False          # palo ja vesi: sama ääni alusta uudelleen, kunnes hälytys päätetään
    halytys: str = ""             # minkä palohälytyksen ääni tämä on
    kohteet: frozenset | None = None      # kaiuttimien tunnukset, None = kaikki
    id: str = field(default_factory=lambda: "a_" + secrets.token_hex(3))


class _Vuoro:
    """Kuulutus yhden kaiuttimen jonossa."""

    def __init__(self, k, alkoi):
        self.laji, self.voimakkuus, self.aanet, self.alkoi = k.laji, k.voimakkuus, k.aanet, alkoi
        self.toisto, self.halytys = k.toisto, k.halytys
        self.uusinta = 0              # monesko uusi yritys epäonnistuneen soiton jälkeen
        self.liuku = False            # musiikki soi ja liukuu taustalle, joten oma ääni alkaa liu'un verran myöhemmin
        self.nostettu = True          # muuttuu, jos tason nosto ei onnistunut

    def kerro(self, onnistui):
        if not self.alkoi.done():
            self.alkoi.set_result(onnistui)


def lue_wav(raaka):
    try:
        with wave.open(io.BytesIO(raaka)) as w:
            if w.getsampwidth() != 2 or w.getnchannels() not in (1, 2) or not 8000 <= w.getframerate() <= 48000:
                raise Virhe("vaara_pyynto", "Äänen on oltava 16-bittinen WAV, 1–2 kanavaa, 8–48 kHz.")
            data = w.readframes(w.getnframes())
            data = data[:len(data) - len(data) % (2 * w.getnchannels())]
            if not data:
                raise Virhe("vaara_pyynto", "Ääni on tyhjä.")
            if len(data) / (2 * w.getnchannels()) / w.getframerate() > KESTO_MAX_S:
                raise Virhe("vaara_pyynto", f"Ääni on liian pitkä (enintään {KESTO_MAX_S} s).")
            return Aani(w.getframerate(), w.getnchannels(), data)
    except (wave.Error, EOFError):
        raise Virhe("vaara_pyynto", "Ääni ei ole WAV-tiedosto.") from None


def _savel(jaksot, taajuus=24000):
    """[(Hz, sekuntia, taso 0–1)] → ääni. 0 Hz on tauko. Reunat pehmennetään, ettei kaiutin napsahda."""
    ulos = array("h")
    for hz, s, taso in jaksot:
        n = int(taajuus * s)
        reuna = max(1, int(taajuus * 0.008))
        for i in range(n):
            verho = min(1.0, i / reuna, (n - 1 - i) / reuna)
            ulos.append(int(32000 * taso * verho * math.sin(2 * math.pi * hz * i / taajuus)) if hz else 0)
    return Aani(taajuus, 1, ulos.tobytes())


def hiljaisuus(kesto_s, taajuus=24000):
    return Aani(taajuus, 1, bytes(int(taajuus * kesto_s) * 2))


def _merkki(pari, huippu, taajuus=44100):
    """Hälytyksen merkkiääni: 0,4 s hiljaisuutta ja `pari` = [(Hz alussa, Hz lopussa, sekuntia)] kolmesti. 0 Hz on tauko.

    Pehmeä ja puhetta hiljaisempi (−24 LUFS, puhe −16; Niko 27.12.2026 klo 19.19). Samat äänet kuin laskuhelpostin tyokalut/evakuointiaani.mjs (pehmea_*)."""
    pala = array("h")
    for hz, loppu, kesto in pari:
        n, vaihe = int(taajuus * kesto), 0.0
        for i in range(n):
            s = i / taajuus
            vaihe += 2 * math.pi * (hz + (loppu - hz) * s / kesto) / taajuus
            r = max(0.0, min(1.0, s / 0.06, (kesto - s) / 0.18))
            pala.append(int(huippu * r * r * (3 - 2 * r) * (math.sin(vaihe) + 0.12 * math.sin(2 * vaihe)) / 1.12) if hz else 0)
    return Aani(taajuus, 1, bytes(int(0.4 * taajuus) * 2) + pala.tobytes() * 3)


def _gongi(taajuus=44100):
    """Rauhallisten kuulutusten alku: kaksi pehmeää, laskevaa lyöntiä. −24 LUFS. Sama ääni kuin laskuhelpostin tyokalut/evakuointiaani.mjs (pehmea_gong)."""
    ulos = array("h", bytes(int(0.4 * taajuus) * 2))
    for kesto, hz in ((0.6, 587), (1.4, 440)):
        for i in range(int(taajuus * kesto)):
            s = i / taajuus
            soi = sum(v * math.exp(-h * s) * math.sin(2 * math.pi * hz * k * s) for k, v, h in ((1, 1, 3), (2, 0.35, 5), (2.76, 0.2, 7)))
            ulos.append(int(10400 * max(0.0, min(1.0, s / 0.005, (kesto - s) / 0.05)) * soi / 1.6))
    return Aani(taajuus, 1, ulos.tobytes() + bytes(int(0.2 * taajuus) * 2))


# Alku on hiljainen, koska moni Bluetooth-kaiutin herää vasta, kun ääni alkaa, ja nielaisee ensimmäiset sadat millisekunnit.
MERKIT = {
    "palo": _merkki([(440, 587, 0.5), (0, 0, 0.5)], 4980),                         # evakuointimerkin rytmi (ISO 8201)
    "palo_yksin": _savel([(0, 0.4, 0)] + ([(3000, 0.5, 0.9), (0, 0.5, 0)] * 3)),     # 🔴 kova: soi, kun hälytykselle ei ole äänitettä eikä puhetta
    "vesi": _merkki([(523, 523, 0.26), (392, 392, 0.26), (0, 0, 0.3)], 6720),      # ei evakuointimerkki: asunnosta ei tarvitse poistua
    "vesi_yksin": _savel([(0, 0.4, 0)] + ([(1047, 0.26, 0.9), (784, 0.26, 0.9), (0, 0.3, 0)] * 3)),     # sama vesivuodolle, ei evakuointimerkin rytmiä
    "rauhallinen": _gongi(),
    "sauna": _savel([(0, 0.4, 0), (659, 0.18, 0.5), (880, 0.35, 0.5), (0, 0.2, 0)]),
    "muu": _savel([(0, 0.4, 0), (784, 0.25, 0.5), (0, 0.15, 0)]),
    "kokeilu": _savel([(0, 0.4, 0), (523, 0.2, 0.5), (659, 0.2, 0.5), (784, 0.4, 0.5), (0, 0.2, 0)]),
}


def soita_aani(nielu, aani, nimi, seis, virta=Virta, alkoi=lambda: None):
    """Soita yksi ääni loppuun asti (säikeessä). Palauttaa True, jos kaikki lähetettiin kaiuttimeen.
    `alkoi` kutsutaan, kun kaiutin on oikeasti alkanut kuluttaa ääntä, ei vielä puskurin täytyttyä."""
    takaraja = time.monotonic() + aani.kesto_s + YLIAIKA_S
    v = virta(nielu, aani.taajuus, aani.kanavat, nimi, 200)
    try:
        ohi, taynna, kerrottu = 0, False, False
        while ohi < len(aani.data):
            if seis.is_set():
                return False
            if time.monotonic() > takaraja:
                raise AaniVirhe("kaiutin ei ota ääntä vastaan")
            n = min(v.vapaata(), len(aani.data) - ohi)
            if n:
                v.kirjoita(aani.data[ohi:ohi + n])
                ohi += n
                if not kerrottu and (taynna or ohi >= len(aani.data)):
                    kerrottu = True
                    alkoi()
            else:
                taynna = True
                time.sleep(0.005)
        # Odota, että puskurissa oleva loppu kuuluu, ja täytä perään hiljaisuutta.
        loppu = time.monotonic() + min(2.0, (v.viive_us() or 200_000) / 1e6 + 0.05)
        while time.monotonic() < loppu and not seis.is_set():
            v.kirjoita(bytes(v.vapaata()))
            time.sleep(0.01)
        return True
    finally:
        v.sulje()


class Kuuluttaja:
    """Yhden kaiuttimen kuulutusjono. `lisaa` palauttaa odotettavan: True, kun ääni alkoi, False, jos se ei alkanut. `aseta(voimakkuus, mykistetty)` ohjaa kaiutinta, `palauta()` palauttaa käyttäjän tason."""

    def __init__(self, nimi, nielu, aseta, palauta, musiikki, virta=Virta):
        self.nimi, self.nielu, self._aseta, self._palauta, self._musiikki, self._virta = nimi, nielu, aseta, palauta, musiikki, virta
        self.jono = []
        self.nyt = None
        self.palo = False           # palovaihe: taso pidetään ylhäällä ja musiikki hiljaa kuulutusten välissä
        self.vesi = False           # vesivuotovaihe: vesikuulutus toistuu
        self.virhe = None
        self.vapaana = False        # oma ääni ei kuulu: Music Assistant käyttää kaiutinta, vaikka palovaihe on päällä
        self.tasolla = False        # vapaana, mutta palon taso on yhä ylhäällä ja musiikki vaimennettu käyttäjän tasolle
        self._lainassa = None
        self._luuppi = None               # toistuva hälytys: jatkuu, vaikka väliin tulisi puhuttu kuulutus samasta lajista
        self._uutta = asyncio.Event()     # jono muuttui tai hälytys päättyi: uuden yrityksen tauko loppuu heti
        self._loppu = False               # pysäytetty: toistuva hälytys ei enää jatku
        self._tehtava = None
        self._seis = threading.Event()
        self._lukko = asyncio.Lock()      # tason nosto ja palautus eivät saa mennä päällekkäin
        self._saie = ThreadPoolExecutor(1, thread_name_prefix="kuulutus")
        self._kesken = None               # säikeessä jumissa oleva soitto
        self._valmis_viim = 0.0           # hetki, jolloin nykyisen kuulutuksen pitäisi olla ohi

    @property
    def varattu(self):
        """Kuulutus pitää kaiuttimen tasoa: käyttäjän muutos tallennetaan, mutta otetaan käyttöön vasta lopuksi."""
        return not self.vapaana and (self.palo or self.nyt is not None)

    @property
    def soi(self):
        """Oma ääni kuuluu juuri nyt. Myöhässä oleva kuulutus on jumissa, vaikka se alkoikin. Katkaistu on jo loppumassa."""
        k = self.nyt
        return k is not None and k.alkoi.done() and k.alkoi.result() and time.monotonic() <= self._valmis_viim and not self._seis.is_set()

    def alkamassa(self, laji):
        """Saman hälytyksen kierros, joka on juuri alkamassa: odotettava sen alkuun. None, jos sellaista ei ole."""
        k = self.nyt
        return k.alkoi if k is not None and k.laji == laji and not k.alkoi.done() and time.monotonic() <= self._valmis_viim and not self._seis.is_set() else None

    def lisaa(self, k):
        silmukka, self._loppu = asyncio.get_running_loop(), False
        self._uutta.set()
        k = _Vuoro(k, silmukka.create_future())
        if k.laji == "palo":
            self.palo = True
            if k.toisto or self._luuppi is not None and self._luuppi.laji != "palo":
                self._luuppi = k if k.toisto else None
            for vanha in self.jono:
                vanha.kerro(False)
            self.jono = [k]
            if self.nyt is not None and (self.nyt.laji != "palo" or time.monotonic() > self._valmis_viim):
                self._seis.set()
        elif self.palo:
            return None
        elif k.laji == "vesi":
            self.vesi = True
            if k.toisto:
                self._luuppi = k
            for vanha in self.jono:           # toisto korvaa odottavan, muuten samat kuulutukset kasaantuisivat
                vanha.kerro(False)
            self.jono = [k]
            if self.nyt is not None and self.nyt.laji != "vesi":
                self._seis.set()              # hälytys ei odota tavallisen kuulutuksen loppua
        elif self.vesi or len(self.jono) >= JONO_MAX:
            return None
        else:
            self.jono.append(k)
        if self._tehtava is None or self._tehtava.done():
            self._tehtava = silmukka.create_task(self._aja())
        return k.alkoi

    def _poista(self, laji):
        if self._luuppi is not None and self._luuppi.laji == laji:
            self._luuppi = None
        for k in self.jono:
            if k.laji == laji:
                k.kerro(False)
        self.jono = [k for k in self.jono if k.laji != laji]
        self._uutta.set()

    def palo_vaihda(self, halytys, k, heti):
        """Yksi palohälytys kuitattiin, mutta toinen jatkuu: kuitatun ääni vaihtuu kuulutukseen `k` ilman hiljaisuutta."""
        nyt = self.nyt is not None and self.nyt.laji == "palo" and self.nyt.halytys == halytys
        if (heti or nyt or any(x.halytys == halytys for x in (self._luuppi, *self.jono) if x is not None and x.laji == "palo")) \
                and self.lisaa(k) is not None and nyt:
            self._seis.set()

    def vesi_ohi(self):
        """Vesikuulutus katkeaa heti. Taso ja musiikki palautuvat jonon lopuksi."""
        self.vesi = False
        self._poista("vesi")
        if self.nyt is not None and self.nyt.laji == "vesi":
            self._seis.set()

    def palo_ohi(self, seuraava=None):
        """Palokuulutus katkeaa heti. `seuraava` = yhä voimassa oleva vesikuulutus, joka jatkuu palon jälkeen.

        🔴 Tila muuttuu jo kutsussa, ei vasta odotettaessa: muuten juuri tullut uusi palohälytys voisi kadota kuittaukseen."""
        self.palo = False
        self._poista("palo")
        if self.nyt is not None and self.nyt.laji == "palo":
            self._seis.set()
        if seuraava is not None:
            self.lisaa(seuraava)
        return self._lepo() if self.nyt is None and not self.jono else asyncio.sleep(0)

    async def pysayta(self):
        self._loppu = True
        self._uutta.set()
        for k in self.jono:
            k.kerro(False)
        self.jono = []
        self._seis.set()
        if self._lainassa:
            self._lainassa.cancel()
        if self._tehtava:
            await asyncio.gather(self._tehtava, return_exceptions=True)

    async def _lepo(self, raja=None, liuku_s=0.0):
        async with self._lukko:
            if self.varattu:
                return              # uusi kuulutus ehti väliin: se palauttaa tason itse
            self.tasolla = False
            # Ensin taso, sitten musiikki: toisin päin musiikki pamahtaisi hetkeksi kuulutuksen tasolla.
            try:
                await asyncio.wait_for(self._palauta(), raja)
                onnistui = True
            except (AaniVirhe, TimeoutError) as e:
                onnistui = False
                _LOKI.info("Voimakkuutta ei voitu palauttaa (%s): %s", self.nimi, e or "ei vastannut ajoissa")
            if not self.varattu:
                if onnistui:
                    self._musiikki(1.0, liuku_s=liuku_s)       # 🔴 muuten musiikki soisi kuulutuksen tasolla. `uusi_palautus` yrittää kohta uudelleen
                if self.nyt is None and not self.palo:
                    self.vapaana, self.virhe = False, None

    async def uusi_palautus(self):
        """Tason palautus jäi kesken: valvonta yrittää uudelleen joka kierroksella."""
        if not self._lukko.locked():
            await self._lepo(PALO_NOSTO_S)        # lyhyt raja: uusi hälytys odottaa samaa lukkoa

    def _jatkuu(self, laji):
        """Toistuva hälytys on voimassa, eikä muuta ole jonossa."""
        return self._luuppi is not None and self._luuppi.laji == laji and not self.jono and not self._loppu and getattr(self, laji)

    async def _aja(self):
        while self.jono:
            while self.jono:
                k = self.jono.pop(0)
                loppuun = await self._yksi(k)
                uusinta = 0
                if not loppuun:
                    # 🔴 Hetkellinen virhe ei lopeta toistuvaa hälytystä. Kolmen uuden yrityksen jälkeen odotetaan uutta pyyntöä, ettei se jää kiertämään.
                    if k.uusinta >= len(UUSI_YRITYS_S) or not self._jatkuu(k.laji):
                        continue
                    self._uutta.clear()
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._uutta.wait(), UUSI_YRITYS_S[k.uusinta])
                    uusinta = k.uusinta + 1
                if self._jatkuu(k.laji):
                    s = _Vuoro(self._luuppi, asyncio.get_running_loop().create_future())
                    s.uusinta = uusinta
                    self.jono.append(s)
            if not self.palo:
                await self._lepo(liuku_s=0.0 if k.laji in MUSIIKKI else LIUKU_YLOS_S)          # tämän aikana voi tulla uusi kuulutus, siksi jono tarkistetaan uudelleen

    async def _nosta(self, k):
        """Taso ylös. Palohälytys soi, vaikka tason asetus ei onnistuisi: hiljainen hälytys on parempi kuin ei mitään."""
        if k.voimakkuus is None:
            return True
        try:
            await asyncio.wait_for(self._aseta(k.voimakkuus, False), PALO_NOSTO_S if k.laji == "palo" else None)
            return True
        except (AaniVirhe, TimeoutError) as e:
            if k.laji != "palo":
                raise
            _LOKI.warning("Palohälytyksen voimakkuutta ei voitu asettaa (%s): %s", self.nimi, e or "ei vastannut ajoissa")
            return False

    async def _ota(self, k):
        """Kaiutin kuulutukselle: musiikki hiljaa ja taso ylös."""
        async with self._lukko:
            soi_jo, self.vapaana, self.tasolla = self.vapaana, False, False       # kuulutus soi jo käyttäjän tasolla: ei aikaa liukua
            if self._musiikki(MUSIIKKI.get(k.laji, TAUSTALLE), k.voimakkuus, liuku_s=0.0 if soi_jo or k.laji in MUSIIKKI else LIUKU_ALAS_S):
                k.liuku = True
                loppu = time.monotonic() + LIUKU_ALAS_S
                while time.monotonic() < loppu:
                    if self._seis.is_set():
                        return                    # hälytys tuli: se ei odota liukua
                    await asyncio.sleep(0.02)
            # Puskurissa on vielä vaimentamatonta musiikkia: anna sen kulua, ennen kuin mykistys aukeaa ja taso nousee.
            await asyncio.sleep(0.2)
            k.nostettu = await self._nosta(k)

    async def _vapauta(self, saa=lambda: True, palo=None):
        """Oma ääni ei kuulu: Music Assistant saa kaiuttimen käyttäjän tasolla, kunnes oma ääni taas alkaa.

        🔴 Ilman tätä Klevran varatie (kuulutus Music Assistantin kautta) soisi mykkänä koko palovaiheen.

        `palo` = kuulutus, jonka ääni on vasta myöhässä. Taso pidetään silloin ylhäällä ja Music Assistantin ääni lasketaan käyttäjän
        tasolle, jotta hälytys ei ala hiljaa. Taso laskee vasta, kun Music Assistant itse asettaa sen, oma ääni kaatuu tai palo on ohi."""
        async with self._lukko:
            if not saa():
                return              # oma kuulutus ehti alkaa lukkoa odotellessa
            self.vapaana = True
            if palo is not None and palo.laji == "palo" and palo.nostettu:
                self.tasolla = True
                self._musiikki(1.0, palo.voimakkuus)
                return
            self.tasolla = False
            try:
                await asyncio.wait_for(self._palauta(), PALO_NOSTO_S)
            except (AaniVirhe, TimeoutError) as e:
                _LOKI.info("Voimakkuutta ei voitu palauttaa (%s): %s", self.nimi, e or "ei vastannut ajoissa")
                if not (self.palo or self.vesi):
                    return          # musiikki pysyy vaimennettuna, kunnes `uusi_palautus` onnistuu. 🔴 Hälytyksessä varatien on kuuluttava
            self._musiikki(1.0)

    async def vapautettu(self, alkoi):
        """Odottaa, että oma ääni alkaa tai Music Assistant on saanut kaiuttimen. Vasta sitten saa vastata «ei kuulu»: vastaus käynnistää Klevran varatien."""
        while not (alkoi.done() or self.soi or not self._lukko.locked() and (self.vapaana or self.nyt is None)):
            await asyncio.sleep(0.02)

    async def _vahdi(self, k):
        """Vapauta kaiutin, jos oma ääni ei ala ajoissa, ja ota se takaisin heti, kun ääni alkaa."""
        alkoi = (await asyncio.wait({k.alkoi}, timeout=VAPAUTUS_S))[0]
        if not alkoi and k.liuku:
            alkoi = (await asyncio.wait({k.alkoi}, timeout=LIUKU_ALAS_S))[0]
        if not alkoi and not self.vapaana:
            await self._vapauta(lambda: not k.alkoi.done(), k)
        if await asyncio.shield(k.alkoi) and self.vapaana:
            try:
                await self._ota(k)
            except AaniVirhe as e:
                _LOKI.info("Kuulutuksen tasoa ei voitu asettaa (%s): %s", self.nimi, e)

    def ma_pyysi(self):
        """Music Assistant asetti voimakkuuden kesken palovaiheen, kun oma ääni ei soi: Klevran varatie on tulossa sitä kautta."""
        if self.palo and self.nyt is None and not self.vapaana:
            if self._lainassa:
                self._lainassa.cancel()          # edellinen laina, jonka oma ääni jo päätti
            self._lainassa = asyncio.get_running_loop().create_task(self._lainaa())

    async def _lainaa(self):
        await self._vapauta(lambda: self.nyt is None)
        await asyncio.sleep(VARATIE_S)
        async with self._lukko:
            if self.palo and self.nyt is None and self.vapaana and self.virhe is None:
                self.vapaana = False
                self._musiikki(0.0)

    async def _yksi(self, k):
        self.nyt = k
        self._seis = seis = threading.Event()
        self._valmis_viim = time.monotonic() + sum(a.kesto_s for a in k.aanet) + 3
        vahti = asyncio.create_task(self._vahdi(k))
        loppuun = False                # soiko koko kuulutus
        try:
            nielu = self.nielu()
            if not nielu:
                raise AaniVirhe("kaiutin ei ole yhteydessä")
            if self.virhe is None or not self.vapaana:       # epäonnistuneen jälkeen kaiutin otetaan vasta, kun ääni alkaa
                await self._ota(k)
            for aani in k.aanet:
                if not k.nostettu and not self.vapaana:
                    k.nostettu = await self._nosta(k)
                if not await self._soita(nielu, aani, seis, k):
                    break
            else:
                loppuun = True
            self.virhe = None
        except AaniVirhe as e:
            self.virhe = str(e)
            _LOKI.warning("Kuulutus (%s) ei kuulunut kaiuttimesta %s: %s", k.laji, self.nimi, e)
            vahti.cancel()
            await asyncio.gather(vahti, return_exceptions=True)
            await self._vapauta()
        finally:
            k.kerro(False)            # ei vaikuta, jos alkaminen on jo kerrottu
            await asyncio.gather(vahti, return_exceptions=True)
            self.nyt = None
        return loppuun

    async def _soita(self, nielu, aani, seis, k):
        if self._kesken is not None and not self._kesken.done():
            raise AaniVirhe("kaiutin on jumissa")     # ei uutta säiettä jumiutuneen päälle
        silmukka = asyncio.get_running_loop()
        tyo = self._kesken = self._saie.submit(soita_aani, nielu, aani, f"{self.nimi}: kuulutus", seis, self._virta,
                                               lambda: silmukka.call_soon_threadsafe(k.kerro, True))
        try:
            return await asyncio.wait_for(asyncio.wrap_future(tyo), aani.kesto_s + YLIAIKA_S + 6)
        except TimeoutError:
            seis.set()
            raise AaniVirhe("kaiutin jumiutui") from None
