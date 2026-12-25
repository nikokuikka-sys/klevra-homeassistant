"""📬 Palvelimen komento täsmälleen kerran (Home 10 25.12.2026; palvelimella komentoKuitti.js).

Palvelin antaa kuittaamattoman komennon uudelleen, jos vastaus katosi matkalla. Täällä:
  · jokainen saatu tunnus kuitataan seuraavassa kutsussa, kunnes palvelin vastaa
  · jo saatua tunnusta ei ajeta toista kertaa
  · viivästynyt vanha komento ei kumoa uudempaa saman laitteen komentoa (päälle, joka saapuu pois-komennon jälkeen)
🔴 Muisti elää Home Assistantin käynnistyksen verran, ja `istunto` kertoo sen palvelimelle: käynnistyksen yli palvelin ei uusi mitään.
Komento ilman tunnusta (vanha palvelin) ajetaan kuten ennen.
"""
from __future__ import annotations

import uuid
from collections import OrderedDict

AVAIN = "klevra_komentokuitti"
MUISTI = 1000
KUITTEJA = 200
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
