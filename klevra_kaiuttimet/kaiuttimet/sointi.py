"""Kaiuttimen sointi: basso, keskiäänet ja diskantti (Niko 28.12.2026).

Suodin koskee vain musiikkivirtaa (toisto.py). Kuulutukset, hälytykset ja pitoääni ovat PulseAudiossa omia virtojaan eivätkä kulje tästä.
🔴 Hälytyksen varatie voi tulla Music Assistantin kautta musiikkivirtana. Siksi suodin ohitetaan aina, kun palo- tai vesihälytys on päällä, ja myös,
kun Klevran integraatio ei ole ottanut yhteyttä hetkeen: silloin lisäosa ei voi tietää hälytyksestä. Epäselvässä tilanteessa ohitetaan.

«Tasainen» ei tee äänelle mitään, eikä numpya silloin ladata lainkaan.
"""

from __future__ import annotations

import cmath
import functools
import importlib.util
import logging
import math
import os
import time

from .loki import harvaan

_LOKI = logging.getLogger(__name__)

RAJA_DB = 6
KENTAT = ("basso", "keski", "diskantti")
TAAJUUDET = (48000, 44100)           # muodot, jotka soitin ilmoittaa Music Assistantille (soitin.py)
VASTE = 2049                         # suotimen vasteen pituus näytteinä
HISTORIA = VASTE - 1                 # näin monta edeltävää kehystä suodin tarvitsee
_LOHKO = 4096
_UUTTA = _LOHKO - HISTORIA           # kerralla laskettavat uudet kehykset
YHTEYS_S = 45                        # integraatio ilmoittautuu 20 s välein: yksi menetetty ilmoitus mahtuu väliin
VAIMENNUS_MAX_DB = 6                 # 🔴 hälytysalueella enintään näin paljon hiljempaa: varatie voi tulla musiikkivirtana ohituksesta huolimatta
HALYTYSALUE = (300, 4000)            # Hz: hälytyksen merkkiäänet ja puhe
RAJATTU_S = 60                       # rajauksen selite näkyy näin kauan
VERTAILU_S = 60                      # «Ennen» palaa itsestään
KUORMA_OSUUS = 0.3                   # suodin saa viedä enintään tämän osan äänen kestosta
KUORMA_S = 2.0                       # näin pitkältä ääneltä keskiarvo lasketaan
KUORMA_KERRAT = 3                    # näin monta liian raskasta jaksoa peräkkäin: yksi HA:n käynnistymisen piikki ei riitä
TYHJENI_MAX = 2                      # puskurin tyhjenemisiä minuutissa, kun suodin on päällä ja kuorma koholla
TYHJENI_OSUUS = 0.1                  # tätä kevyempi suodin ei ole tyhjenemisen syy (heikko radio tyhjentää samoin)
_np = None
_ON = importlib.util.find_spec("numpy") is not None

SELITE = {
    "pois": None,
    "paalla": None,
    "vertailu": "Kuuntelet ääntä ilman säätöä.",
    "halytys": "Hälytys on käynnissä, joten sointi on tauolla.",
    "kuulutus": "Sointi on tauolla, koska viimeisin kuulutus ei kuulunut tästä kaiuttimesta tavalliseen tapaan.",
    "yhteys": "Sointi on tauolla, koska kodin yhteys kaiuttimiin katkesi. Näin hälytys kuuluu varmasti täysillä.",
    "kuorma": "Sointi kytkettiin pois, koska kodin laite ei ehtinyt laskea sitä. Musiikki soi ilman säätöä. Voit valita soinnin uudelleen.",
    "vika": "Sointi kytkettiin pois virheen takia. Musiikki soi ilman säätöä.",
}


RAJATTU = "Säätöä rajoitettiin, jotta hälytys kuuluu varmasti. Pienennä ensin muita säätöjä."


def tuettu():
    return _ON and _np is not False


def lataa():
    """numpy vasta tarvittaessa. Kutsutaan muualla kuin äänisäikeessä: lataus kestää. False = ei toimi tässä laitteessa."""
    global _np
    if _np is None:
        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
        try:
            import numpy
            numpy.fft.rfft(numpy.zeros(8, "float32"))
            _np = numpy
        except Exception as e:  # noqa: BLE001 — rikkinäinen paketti ei saa vaikuttaa ääneen
            _LOKI.error("Sointi ei ole käytettävissä: %s", type(e).__name__)
            _np = False
    return _np is not False


# ── Käyrä (Audio EQ Cookbook) ──

def _hylly(hz, db, taajuus, ala):
    a, w = 10 ** (db / 40), 2 * math.pi * hz / taajuus
    k, r, s = math.cos(w), math.sqrt(2 * a) * math.sin(w), 1 if ala else -1
    return ((a * ((a + 1) - s * (a - 1) * k + r), s * 2 * a * ((a - 1) - s * (a + 1) * k), a * ((a + 1) - s * (a - 1) * k - r)),
            ((a + 1) + s * (a - 1) * k + r, -s * 2 * ((a - 1) + s * (a + 1) * k), (a + 1) + s * (a - 1) * k - r))


def _huippu(hz, db, taajuus, q):
    a, w = 10 ** (db / 40), 2 * math.pi * hz / taajuus
    r, k = math.sin(w) / (2 * q), math.cos(w)
    return (1 + r * a, -2 * k, 1 - r * a), (1 + r / a, -2 * k, 1 - r / a)


def _osat(arvot, taajuus):
    basso, keski, diskantti = arvot
    return [o for db, o in ((basso, _hylly(120, basso, taajuus, True)), (keski, _huippu(1000, keski, taajuus, 0.7)),
                            (diskantti, _hylly(5000, diskantti, taajuus, False))) if db]


def vahvistus_db(arvot, hz, taajuus=48000):
    """Käyrän vahvistus taajuudella `hz` ilman esivaimennusta."""
    z, h = cmath.exp(-2j * math.pi * hz / taajuus), 1
    for b, a in _osat(arvot, taajuus):
        h *= (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)
    return 20 * math.log10(abs(h))


def esivaimennus_db(arvot, taajuus=48000):
    """Käyrän huipun verran alas, jotta täysi taso ei leikkaudu. Pelkkä vähentäminen ei vaimenna."""
    return -max(0.0, *(vahvistus_db(arvot, 20 * 1000 ** (i / 200), taajuus) for i in range(201)))


@functools.lru_cache(maxsize=256)
def vaimennus_db(arvot):
    """Suurin kokonaisvaimennus hälytysalueella, esivaimennus mukana."""
    a, b = HALYTYSALUE
    return max(-vahvistus_db(arvot, a * (b / a) ** (i / 48), t) - e for t in TAAJUUDET for e in (esivaimennus_db(arvot, t),) for i in range(49))


def _sallittu(arvot):
    return vaimennus_db(arvot) <= VAIMENNUS_MAX_DB + 0.05      # pyöristysvara: pelkkä −6 dB on sallittu


def rajaa(uudet, vanhat=(0, 0, 0)):
    """Lähimmät sallitut arvot. Yksi muuttunut säädin pysähtyy matkalla uuteen arvoonsa, eivätkä muut liiku. Muuten pienennetään suurinta."""
    uudet, vanhat = list(uudet), tuple(vanhat)
    muuttui = [i for i in range(3) if uudet[i] != vanhat[i]]
    yksi = len(muuttui) == 1 and _sallittu(vanhat)
    while not _sallittu(tuple(uudet)):
        i = muuttui[0] if yksi else max(range(3), key=lambda n: abs(uudet[n]))
        uudet[i] += 1 if uudet[i] < (vanhat[i] if yksi else 0) else -1
    return tuple(uudet)


class Suodin:
    """Valmis suodin kaikille tuetuille taajuuksille. Tilaton: äänen historia tulee kutsujalta, joten puskurin voi laskea uudelleen."""

    def __init__(self, arvot, vain_taso=False):
        self.h = {}
        for t in TAAJUUDET:
            x = _np.zeros(VASTE)
            x[0] = 10 ** (esivaimennus_db(arvot, t) / 20)
            if not vain_taso:
                for (b0, b1, b2), (a0, a1, a2) in _osat(arvot, t):
                    y, x1, x2, y1, y2 = _np.empty(VASTE), 0.0, 0.0, 0.0, 0.0
                    for i, v in enumerate(x.tolist()):
                        y[i] = u = (b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2) / a0
                        x1, x2, y1, y2 = v, x1, u, y1
                    x = y
            self.h[t] = _np.fft.rfft(x.astype("float32"), _LOHKO).astype("complex64")[:, None]

    def __call__(self, historia, data, taajuus, kanavat):
        """Suodata `data`. `historia` = sitä edeltävä ääni suodattamatta (saa olla vajaa). Yhtä monta tavua ulos."""
        h = self.h.get(taajuus)
        if h is None or not data:
            return data
        uusi = _np.frombuffer(data, "<i2").reshape(-1, kanavat)
        vanha = _np.frombuffer(bytes(historia[-HISTORIA * 2 * kanavat:]), "<i2").reshape(-1, kanavat)
        x = _np.zeros((HISTORIA + len(uusi), kanavat), "float32")
        x[HISTORIA - len(vanha):HISTORIA], x[HISTORIA:] = vanha, uusi
        ulos = _np.empty((len(uusi), kanavat), "float32")
        for i in range(0, len(uusi), _UUTTA):
            y = _np.fft.irfft(_np.fft.rfft(x[i:i + _LOHKO], _LOHKO, axis=0) * h, _LOHKO, axis=0)[HISTORIA:]
            n = min(_UUTTA, len(uusi) - i)
            ulos[i:i + n] = y[:n]
        return _np.clip(_np.rint(ulos), -32768, 32767).astype("<i2").tobytes()


def ristihaivyta(vanha, uusi, kanavat, kehyksia):
    """`vanha` vaihtuu ääneen `uusi` ensimmäisten kehysten aikana, jotta soinnin vaihto ei napsahda."""
    n = min(kehyksia, len(uusi) // (2 * kanavat))
    raja = n * 2 * kanavat
    a, b = (_np.frombuffer(x[:raja], "<i2").reshape(-1, kanavat).astype("float32") for x in (vanha, uusi))
    k = (_np.arange(1, n + 1, dtype="float32") / max(1, n))[:, None]
    return _np.rint(a + (b - a) * k).astype("<i2").tobytes() + uusi[raja:]


class Sointi:
    """Yhden kaiuttimen sointi. Asetetaan tapahtumasilmukasta, luetaan äänisäikeestä: `nykyinen` on joka palalla kysyttävä suodin tai None."""

    def __init__(self, este=lambda: None, kello=time.monotonic):
        self.este, self._kello = este, kello         # este() → "halytys" | "kuulutus" | "yhteys" | None
        self._suodin = self._taso = None
        self.pysahtyi = None                         # "kuorma" | "vika": pois, kunnes käyttäjä valitsee soinnin uudelleen
        self._vertailu_asti = 0.0
        self._nollaa()

    def _nollaa(self):
        self._aika = self._kesto = 0.0
        self.kuorma = None                           # viimeisin mitattu osuus äänen kestosta
        self._tyhjeni, self._raskaita = [], 0

    def aseta(self, arvot, suotimet=None):
        """`suotimet` = `valmistele(arvot)`, None = tasainen."""
        self._suodin, self._taso = suotimet or (None, None)
        self.pysahtyi, self._vertailu_asti = None, 0.0
        self._nollaa()

    @staticmethod
    def valmistele(arvot):
        """Laske suotimet. Hidas: kutsutaan säikeessä. None = tasainen tai ei tuettu."""
        return (Suodin(arvot), Suodin(arvot, True)) if any(arvot) and lataa() else None

    def vertaa(self, ennen):
        self._vertailu_asti = self._kello() + VERTAILU_S if ennen and self._suodin else 0.0

    def _syy(self):
        try:
            return self.este()
        except Exception:  # noqa: BLE001 — 🔴 epäselvä tila: hälytys ensin
            return "halytys"

    @property
    def nykyinen(self):
        if self._suodin is None or self.pysahtyi or self._syy():
            return None
        return self._taso if self._kello() < self._vertailu_asti else self._suodin

    @property
    def tila(self):
        if self._suodin is None:
            return "pois"
        return self.pysahtyi or self._syy() or ("vertailu" if self._kello() < self._vertailu_asti else "paalla")

    # ── Äänisäikeestä ──

    def vika(self, e):
        self.pysahtyi = "vika"
        harvaan(_LOKI, logging.ERROR, "sointi", "Sointi kytkettiin pois: %s", type(e).__name__)

    def kului(self, s, kesto):
        """Suodatus kesti `s` sekuntia, ja ääntä syntyi `kesto` sekuntia."""
        self._aika += s
        self._kesto += kesto
        if self._kesto >= KUORMA_S:
            self.kuorma = self._aika / self._kesto
            self._aika = self._kesto = 0.0
            self._raskaita = self._raskaita + 1 if self.kuorma > KUORMA_OSUUS else 0
            if self._raskaita >= KUORMA_KERRAT:
                self._pois()

    def tyhjeni(self):
        """Kaiuttimen puskuri tyhjeni, kun suodin oli käytössä."""
        if max(self.kuorma or 0.0, self._aika / self._kesto if self._kesto else 0.0) < TYHJENI_OSUUS:
            return
        nyt = self._kello()
        self._tyhjeni = [t for t in self._tyhjeni if t > nyt - 60] + [nyt]
        if len(self._tyhjeni) > TYHJENI_MAX:
            self._pois()

    def _pois(self):
        self.pysahtyi = "kuorma"
        _LOKI.warning("Sointi kytkettiin pois: laite ei ehdi (osuus %s, tyhjenemisiä %d).", self.kuorma and round(self.kuorma, 2), len(self._tyhjeni))
