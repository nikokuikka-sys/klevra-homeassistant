"""Pitoääni: laturissa oleva kaiutin pysyy hereillä. Kodin yhteinen valinta tai kaiutinkohtainen asetus, oletus pois.

Kaiuttimen oma virransäästö sammuttaa sen, kun ääntä ei kuulu 5–30 minuuttiin. Jatkuva virta pitää Bluetoothin äänikanavan auki, ja siinä
soi 30 Hz siniääni, jota ihminen ei tällä tasolla kuule. Pelkkä digitaalinen hiljaisuus ei riitä kaikille malleille. Valinnan perustelut ja lähteet: docs/RAJAT.md.

🔴 Pitoääni ei koskaan muuta kaiuttimen voimakkuutta tai mykistystä. Se väistää kuulutuksia, koska ne nostavat voimakkuuden.
"""

from __future__ import annotations

import logging
import math
import threading
from array import array

from .aani import AaniVirhe, Virta

_LOKI = logging.getLogger(__name__)

TAAJUUS, HZ = 44100, 30              # Bluetooth-kaiuttimen tavallinen taajuus: muunnosta ei yleensä tarvita
LAHTO = 64                           # tavoite voimakkuuden jälkeen (−54 dBFS); alle 50 %:n voimakkuudella KATTO jättää tason tätä pienemmäksi
KATTO = 512                          # virran suurin taso: jos voimakkuus nousee äkisti, puskurissa oleva ääni jää −36 dBFS:ään
ALIN = 4                             # tätä pienempi pyöristyisi matkalla pois
PUSKURI_MS = 1000                    # 400 ms jätti ääneen aukkoja (mitattu)
VALI_S = 0.1
UUSINTA_S = 5

AKKU_LASKU = 15                      # %-yksikköä: malli, joka kertoo akun 10 %:n askelin, ei varoita yhdestä askeleesta
AKKU_VAHISSA = 20
AKKU_NOUSU = 5                       # tätä pienempi nousu on heilahdus, ei latausta

SELITE = {
    "pois": None,
    "odottaa": "Pitoääni alkaa, kun kaiutin on yhteydessä.",
    "tauko": "Kuulutus on käynnissä.",
    "radio": "Tauolla, kunnes kaiuttimen haku, liittäminen tai testi on valmis.",
    "kuorma": "Tauolla, koska samalla Bluetooth-sovittimella soiva musiikki pätki. Pitoääni jatkuu itsestään, kun musiikki on ehjä.",
    "akku": "Tauolla, jotta akku ei tyhjene. Laita kaiutin laturiin.",
    "mykistetty": "Kaiutin on mykistetty, joten pitoääni ei kulje. Kaiutin voi sammua itsestään.",
    "hiljaa": "Voimakkuus on niin pieni, että kaiutin voi silti sammua itsestään. Nosta se vähintään 50 prosenttiin.",
    "heikko": "Pitoääni on päällä, mutta näin pienellä voimakkuudella se on hyvin hiljainen, ja kaiutin voi silti sammua itsestään.",
    "paalla": "Pitoääni on päällä. Kaikki kaiuttimet eivät pysy hereillä sillä.",
}


def virran_taso(voimakkuus):
    """Näytteen huippu ennen kaiuttimen voimakkuutta. PulseAudion voimakkuus on kuutiollinen."""
    v = (max(0, min(100, voimakkuus)) / 100) ** 3
    return min(KATTO, round(LAHTO / v)) if v else KATTO


def kuuluu_kaiuttimeen(voimakkuus):
    return virran_taso(voimakkuus) * (voimakkuus / 100) ** 3 >= ALIN


def heikko(voimakkuus):
    """Rajoittaako KATTO tasoa: 35 %:n voimakkuudella jää −63,5 dBFS ja 20 %:lla −78 dBFS."""
    return LAHTO / max(1e-9, (voimakkuus / 100) ** 3) > KATTO


def jakso(taso):
    """Yksi täysi 30 Hz:n jakso: alkaa ja päättyy nollaan, joten tason vaihto ei napsahda."""
    n = TAAJUUS // HZ
    return array("h", [round(taso * math.sin(2 * math.pi * i / n)) for i in range(n)]).tobytes()


class Pito:
    """Yhden kaiuttimen pitoääni omassa säikeessään. `aseta` ja `pysayta` kutsutaan tapahtumasilmukasta."""

    def __init__(self, nimi, virta=Virta):
        self.nimi, self._avaa = nimi, virta
        self.soi = False
        self._halu = None             # (nielu, taso) tai None
        self._heraa = threading.Event()
        self._saie = None

    def aseta(self, nielu, voimakkuus):
        """Soi tähän nieluun tällä voimakkuudella, tai vaikene (`nielu` = None). Ei odota mitään."""
        halu = (nielu, virran_taso(voimakkuus)) if nielu else None
        if halu == self._halu and (halu is None or self._saie.is_alive()):
            return
        self._halu = halu
        if halu and (self._saie is None or not self._saie.is_alive()):
            self._saie = threading.Thread(target=self._aja, name=f"pito {self.nimi}", daemon=True)
            self._saie.start()
        self._heraa.set()

    def _aja(self):
        virta = auki = pala = tasolla = None
        try:
            while (halu := self._halu) is not None:
                self._heraa.clear()
                nielu, taso = halu
                odotus = VALI_S
                try:
                    if virta is None or auki != nielu:
                        if virta is not None:
                            virta.sulje()
                            virta = None
                        virta, auki = self._avaa(nielu, TAAJUUS, 1, f"{self.nimi}: pitoääni", PUSKURI_MS), nielu
                    if tasolla != taso:
                        pala, tasolla = jakso(taso), taso
                    n = virta.vapaata() // len(pala)
                    if n and self._halu is halu:
                        virta.kirjoita(pala * n)
                        self.soi = True
                except AaniVirhe as e:
                    _LOKI.info("Pitoääni ei soi (%s): %s", self.nimi, e)
                    self.soi, odotus = False, UUSINTA_S
                    if virta is not None:
                        virta.sulje()
                        virta = None
                self._heraa.wait(odotus)
        finally:
            self.soi = False
            if virta is not None:
                virta.sulje()


class Akkuvahti:
    """Bluetooth ei kerro latausta, vain prosentin. Laturissa prosentti ei laske, joten selvä lasku kertoo, ettei kaiutin lataudu.

    🔴 Pitoääni ei saa ajaa akkua loppuun. Kun akku on vähissä eikä sen ole nähty nousevan, pitoääni on tauolla. Lisäosan käynnistyessä
    suuntaa ei tiedetä, joten vähissä oleva akku tarkoittaa silloinkin taukoa.

    `laturissa_vain`: kodin yhteinen valinta «Pidä kaiuttimet päällä laturissa». Tauko alkaa jo 5 %-yksikön laskusta ja päättyy
    5 %-yksikön nousuun tai täyteen akkuun. Sama sääntö kuin ohjauspaneelin sovelluksessa."""

    def __init__(self, laturissa_vain=False):
        self.laturissa_vain = laturissa_vain
        self.huippu = self.pohja = self.viimeksi = None
        self._matala = None                        # tauon alin prosentti, None = ei taukoa
        self._laskussa = False                     # sama yhteisessä valinnassa: akku on laskenut
        self._alin = None                          # pienin lukema, josta nousu lasketaan
        self.laturissa = None                      # päätelmä: True = täynnä tai noussut, False = laskee tai vähissä, None = ei tiedetä

    def lue(self, akku):
        if akku is None:
            return
        oli = self.tauko
        if self._matala is not None:
            self._matala = min(self._matala, akku)
            if akku - self._matala >= AKKU_NOUSU:
                self._matala = None
        elif akku <= AKKU_VAHISSA and (self.viimeksi is None or akku < self.viimeksi):
            self._matala = akku
        if self.viimeksi is None or akku > self.huippu or akku - self.pohja >= AKKU_NOUSU:
            self.huippu = self.pohja = akku        # selvä nousu = lataus on alkanut
        self.pohja = min(self.pohja, akku)
        self._alin = akku if self._alin is None else min(self._alin, akku)
        laskenut, noussut = self.huippu - akku >= AKKU_NOUSU, akku >= 100 or akku - self._alin >= AKKU_NOUSU
        self._laskussa = self.laturissa_vain and (not noussut if self._laskussa else laskenut)
        if self.tauko or laskenut:
            self.laturissa = False
            if not oli:
                self._alin = akku
        elif noussut or oli:
            self.laturissa, self._alin = True, akku
        self.viimeksi = akku

    @property
    def tauko(self):
        """Tauko päättyy vasta selvään nousuun: prosentin heilahdus rajalla ei käynnistä pitoääntä."""
        return self._matala is not None or self._laskussa

    def varoitus(self):
        if self.viimeksi is None:
            return None
        if self._laskussa and self._matala is None:
            return None                # yhteisessä valinnassa irti laturista oleva kaiutin on tavallinen tilanne, ei vika
        if self.tauko:
            return {"koodi": "akku_laskee", "viesti": f"Kaiuttimen akku on vähissä ({self.viimeksi} %), joten pitoääni on tauolla.",
                    "ohje": "Laita kaiutin laturiin. Pitoääni jatkuu, kun akku on noussut."}
        lasku = self.huippu - self.viimeksi
        if lasku >= AKKU_LASKU or (lasku and self.viimeksi <= AKKU_VAHISSA):
            return {"koodi": "akku_laskee", "viesti": f"Kaiuttimen akku laskee ({self.huippu} → {self.viimeksi} %), vaikka se pidetään hereillä.",
                    "ohje": "Tarkista, että kaiutin on laturissa, tai ota Pidä hereillä pois."}
        return None
