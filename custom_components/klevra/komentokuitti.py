"""📬 Palvelimen komento täsmälleen kerran (Home 10 25.12.2026; palvelimella komentoKuitti.js).

Palvelin antaa kuittaamattoman komennon uudelleen, jos vastaus katosi matkalla. Täällä:
  · jokainen saatu tunnus kuitataan seuraavassa kutsussa, kunnes palvelin vastaa
  · jo saatua tunnusta ei ajeta toista kertaa
  · viivästynyt vanha komento ei kumoa uudempaa saman laitteen komentoa (päälle, joka saapuu pois-komennon jälkeen)
🔴 Muisti elää Home Assistantin käynnistyksen verran, ja `istunto` kertoo sen palvelimelle: käynnistyksen yli palvelin ei uusi mitään.
  · 🔴 arka komento (lukko, ovi, verho, painike, vaihto), joka viipyi matkalla yli MYOHASSA_S, ei aja: käyttäjä on jo saanut virheen, eikä ovi
    saa aueta hänen selkänsä takana
Komento ilman tunnusta (vanha palvelin) ajetaan kuten ennen.
"""
from __future__ import annotations

import time
import uuid
from collections import OrderedDict, deque

AVAIN = "klevra_komentokuitti"
MUISTI = 1000
KUITTEJA = 200
#: Palvelin odottaa kuittia 6 s ennen virhettä käyttäjälle.
MYOHASSA_S = 8.0
_VIRTA = frozenset({"turn_on", "turn_off", "toggle", "set_hvac_mode"})
_LUKKO = frozenset({"lock", "unlock", "open"})


def perhe(palvelu) -> str:
    """Samaa asiaa säätävät palvelut yhteen. Puhdas; sama jako kuin palvelimella."""
    alue, _, nimi = str(palvelu or "").partition(".")
    if nimi in _VIRTA:
        nimi = "virta"
    elif alue in ("cover", "valve"):
        nimi = "liike"
    elif alue == "lock" and nimi in _LUKKO:
        nimi = "lukko"
    return f"{alue}.{nimi}"


class Komentomuisti:
    def __init__(self):
        self.istunto = uuid.uuid4().hex
        self._nahdyt: OrderedDict = OrderedDict()
        self._uusin: OrderedDict = OrderedDict()

    @staticmethod
    def _lisaa(muisti, avain, arvo):
        muisti[avain] = arvo
        muisti.move_to_end(avain)
        while len(muisti) > MUISTI:
            muisti.popitem(last=False)

    def ajetaanko(self, komento) -> bool:
        """Kirjaa tunnuksen ENNEN ajoa: keskeytynyt ajo ei johda toiseen ajoon."""
        tunnus = komento.get("tunnus")
        if not isinstance(tunnus, str) or not tunnus:
            return True
        if tunnus in self._nahdyt:
            return False
        self._lisaa(self._nahdyt, tunnus, True)
        jarj = komento.get("jarj")
        if not isinstance(jarj, (int, float)) or isinstance(jarj, bool):
            return True
        kohde = (komento.get("entiteetti") or komento.get("entity_id"), perhe(komento.get("palvelu")))
        if jarj < self._uusin.get(kohde, jarj):
            return False
        self._lisaa(self._uusin, kohde, jarj)
        return True


class Matka:
    """Kuinka kauan vastaus viipyi matkalla? Kellojen ero on pienin nähty erotus, joten Home Assistantin kellon ei tarvitse olla oikeassa."""

    def __init__(self, kello=time.monotonic):
        self._kello, self._erot = kello, deque(maxlen=100)

    def viive(self, data) -> float:
        aika = data.get("aika_ms")
        if not isinstance(aika, (int, float)) or isinstance(aika, bool):
            return 0.0
        self._erot.append(self._kello() - aika / 1000)
        return self._erot[-1] - min(self._erot)

    @property
    def arvioitavissa(self) -> bool:
        """Ensimmäisten vastausten viivettä ei tiedetä: ne voivat olla kaikki myöhässä."""
        return len(self._erot) >= 10


def liian_myohassa(komento, viive) -> bool:
    return komento.get("arka") is True and viive > MYOHASSA_S


class Kuitit:
    """Yhden sillan lähtevät kuitit."""

    def __init__(self):
        self._lahtevat: OrderedDict = OrderedDict()

    def lisaa(self, komento):
        tunnus = komento.get("tunnus")
        if isinstance(tunnus, str) and tunnus:
            self._lahtevat[tunnus] = True

    def ota(self) -> list:
        return list(self._lahtevat)[:KUITTEJA]

    def perilla(self, tunnukset):
        for t in tunnukset:
            self._lahtevat.pop(t, None)


def muisti(hass) -> Komentomuisti:
    """Yhteinen koko Home Assistantille: säilyy Klevran asetusten uudelleenlatauksen yli."""
    return hass.data.setdefault(AVAIN, Komentomuisti())
