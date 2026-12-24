"""📦 KEVYT LÄHETYS PALVELIMELLE (Home 10 24.12.2026, Niko «Energia lataa edelleen todella hitaasti»). Puhdas moduuli ilman Home Assistantia.

Ennen pitkä kysely kuljetti aina koko kodin tilat (satoja kilotavuja pakkaamattomana), myös jokaisen tehtävän jälkeen, ja komento pääsi kotiin
vasta, kun kuva oli perillä. Lisäksi tulos, jonka pikalähetys ei onnistunut, odotti seuraavan pitkän kyselyn loppua (jopa 55 s). Nyt:
  · pitkä kysely kuljettaa vain tulokset ja ilmoitukset, joten se on heti taas auki,
  · koko kodin kuva lähtee omalla yhteydellään: KUVA_VALI_S välein ja pyynnöstä (komennon tai muuttavan tehtävän jälkeen), enintään kerran
    KUVA_MIN_S sekunnissa. Ohjattavien laitteiden muutokset lähtevät heti kuten ennen (tilatyonto.py),
  · runko pakataan (gzip), ja epäonnistunut tulos lähetetään uudelleen TULOS_TAUOT_S välein eikä vasta kyselyn päätyttyä.
"""
from __future__ import annotations

import gzip
import json

#: Palvelimen kuormanhallinta hylkää yli 60 s vanhan mittarin (kotiKuorma.MITTARI_VANHA_MS), joten kuva lähtee selvästi sitä useammin.
KUVA_VALI_S = 40.0
KUVA_MIN_S = 5.0
KUVA_KOOSTE_S = 1.0
#: Pienempää runkoa ei pakata: hyöty jää pienemmäksi kuin otsake.
PAKKAUSRAJA = 2048
TULOS_AIKARAJA_S = 10
KUVA_AIKARAJA_S = 60
#: Tauko epäonnistuneen tuloslähetyksen jälkeen. Näiden jälkeen tulos lähtee pääsilmukan kyselyssä.
TULOS_TAUOT_S = (1, 2, 4, 8)
#: Näin kauan auki ollut kysely päättyi odotusaikaan: uusi avataan heti. Nopeasti tullut tyhjä vastaus saa palvelimen pyytämän tauon.
PITKA_KYSELY_S = 10.0
#: Palvelimen tavalliset tauot (1 ja 5 s). Pidempi pyyntö on tarkoituksellinen, ja sitä noudatetaan.
TAVALLINEN_TAUKO_S = 5
#: Peräkkäiset nopeat tyhjät vastaukset. Yksittäinen on tavallinen: tehtävä lähti toisen kutsun vastauksessa. Toistuva saa palvelimen tauon.
TYHJAN_TAUOT_S = (0, 0.5, 1, 2)


def pakkaa(runko, pakkaus=True):
    """→ (tavut, otsakkeet). Taso 1: Raspberryllä muutamia millisekunteja, ja tilat pienenevät noin kahdeksasosaan."""
    b = json.dumps(runko, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "replace")
    otsakkeet = {"Content-Type": "application/json"}
    if pakkaus and len(b) >= PAKKAUSRAJA:
        b = gzip.compress(b, 1)
        otsakkeet["Content-Encoding"] = "gzip"
    return b, otsakkeet


def tauko(pyydetty, tehtavia, kesti_s, tyhjia=0):
    """Tauko ennen seuraavaa kyselyä. Kysely on kevyt, joten tehtävän jälkeen ja odotusajan täytyttyä se avataan heti.
    `tyhjia` = montako nopeaa tyhjää vastausta tuli peräkkäin tätä ennen."""
    if pyydetty > TAVALLINEN_TAUKO_S:
        return pyydetty
    if tehtavia or kesti_s >= PITKA_KYSELY_S:
        return 0
    return min(pyydetty, TYHJAN_TAUOT_S[tyhjia]) if tyhjia < len(TYHJAN_TAUOT_S) else pyydetty


class Matkalla:
    """Jono, jonka rivi on enintään yhdessä lähetyksessä kerrallaan ja poistuu vasta, kun palvelin vastasi."""

    def __init__(self):
        self.rivit = []
        self._matkalla = set()

    def __bool__(self):
        return bool(self.rivit)

    def lisaa(self, rivi):
        self.rivit.append(rivi)

    def ota(self, enintaan=20):
        ulos = [r for r in self.rivit if id(r) not in self._matkalla][:enintaan]
        self._matkalla |= {id(r) for r in ulos}
        return ulos

    def valmis(self, lahteneet, ok):
        idt = {id(r) for r in lahteneet}
        if ok:      # 🔴 tunnisteella, ei indeksillä: rinnakkainen lähetys voi muuttaa jonoa saman kutsun aikana (#569)
            self.rivit = [r for r in self.rivit if id(r) not in idt]
        self._matkalla -= idt
