"""Noston huippusääntö: latausvirtaa nostetaan talon muun kuorman VIIME MINUUTTIEN HUIPUN mukaan, ei hetken lukeman.

Jaksottainen kuorma (liesi, kiuas) käy pois päältä kymmeniksi sekunneiksi. Jos virta nousee jo 10 s hiljaisuuden jälkeen, seuraava jakso
ylittää sulakkeen joka kerta. Siksi jokaisen vaiheen muu kuorma kirjataan LOHKO_S sekunnin lohkoihin ja nosto lasketaan IKKUNA_S sekunnin
suurimmasta arvosta. Lasku ja tauko lasketaan yhä hetken lukemasta, heti.

🔴 SAMA SÄÄNTÖ KAHDESSA PAIKASSA: tämä tiedosto (kodin lisäosa) ja palvelimen `src/services/nostohuippu.js`. Yhteinen testiaineisto
`nostohuippu-aineisto.json` on kummassakin repossa tavulleen sama (testi vahtii tiivisteen), ja kumpikin toteutus ajetaan sitä vasten.
Muuta sääntöä vain molempiin yhtä aikaa. Ei pyöristyksiä: vain vertailuja, jotta Python ja JavaScript antavat saman tuloksen.

Muisti on lista lohkoja [alku_s, a1, a2, a3] (tai [alku_s, a], kun mitataan vain kokonaistehoa), vanhin ensin.
"""
import math

IKKUNA_S = 180        # huippu tältä ajalta (valittu simulaatiolla, ks. tests/test_kuorma_simulaatio.py)
LOHKO_S = 10
KATTAVUUS_S = 60      # nosto vasta, kun historiaa on vähintään tältä ajalta
ASETTUU_S = 30        # laturin oman lukeman noustessa näin tuoreet näytteet unohdetaan: laturin virta näkyi niissä talon kuormana


def _kelpaa(h, nyt):
    return [x for x in (h or []) if isinstance(x, (list, tuple)) and len(x) >= 2 and nyt - IKKUNA_S < x[0] + LOHKO_S and x[0] <= nyt]


def kirjaa(h, nyt, arvot):
    """Lisää näyte (muu kuorma vaiheittain, A). Palauttaa uuden listan: ikkunan ulkopuoliset ja tulevaisuuden lohkot (kello siirtyi) putoavat pois."""
    ulos = [list(x) for x in _kelpaa(h, nyt)]
    alku = math.floor(nyt / LOHKO_S) * LOHKO_S
    if ulos and ulos[-1][0] == alku and len(ulos[-1]) == len(arvot) + 1:
        ulos[-1] = [alku] + [max(a, b) for a, b in zip(ulos[-1][1:], arvot)]
    else:
        ulos = [x for x in ulos if x[0] != alku and len(x) == len(arvot) + 1] + [[alku] + list(arvot)]
    return ulos


def unohda(h, nyt, s=ASETTUU_S):
    """Pudota lohkot, joissa on näytteitä viimeisen `s` sekunnin ajalta."""
    return [list(x) for x in _kelpaa(h, nyt) if x[0] + LOHKO_S <= nyt - s]


def huippu(h, nyt):
    """Suurin arvo vaiheittain ikkunan ajalta, tai None, kun näytteitä ei ole."""
    k = _kelpaa(h, nyt)
    if not k:
        return None
    n = min(len(x) for x in k) - 1
    return [max(x[i + 1] for x in k) for i in range(n)]


def kattaa(h, nyt):
    """Onko historiaa vähintään KATTAVUUS_S ajalta (vanhin lohko alkoi niin kauan sitten)?"""
    k = _kelpaa(h, nyt)
    return bool(k) and k[0][0] <= nyt - KATTAVUUS_S
