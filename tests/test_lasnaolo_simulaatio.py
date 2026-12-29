"""📍 LÄSNÄOLON SIMULAATIO (korjausehdotus #327, Niko 16.12.2026: «olen aikaisemmin jo sallinut tämän mutta jostain syystä
se on hävittänyt paikan eikä tunnista että olen kotona»; kuvassa yläpalkki «Rukotie · Poissa», säde 300 m).

Ketju: iOS-alue (puhelin) → Klevra-palvelin (jono) → lisäosan OIKEA `KotiPoissa` (kotipoissasaannot.py).
  · Puhelin (malli Lasnaolo.swiftistä): iOS kertoo rajan ylityksen; alueen tila (`requestState`) kysyttiin ennen vain, kun
    alue otettiin valvontaan. Korjattu malli kysyy sen joka käynnistyksessä ja etualalle palatessa.
  · Palvelin (malli haHallinta.js:stä): ennen läsnäolo jonotettiin oletuskodin numerolla, vaikka silta oli liitetty ilman kotia
    → silta ei noutanut sitä koskaan. Korjattu: sama koti (`sillanKoti`).
  · Lisäosa: oikea sääntöluokka.
Löydökset (kirjattu klevra-homen TILANTEESEEN):
  1. Paikan koordinaatti ei kadonnut: se on vain puhelimessa (kuvassa «Siirrä paikan sijainti tähän» = koordinaatti on).
     Asetusten tallennus ei koske siihen. Läsnäolo ei vain koskaan päätynyt kotiin.
  2. Poissa jäi, koska puhelimen «kotona» ei mennyt perille (koti-id) eikä sitä kysytty uudelleen (requestState).
  3. Usea käyttäjä: joku kotona → Kotona; kaikki poissa + lähtöviive → Poissa. Jaetun kodin käyttäjän puhelin ei ennen päässyt
     ilmoittamaan lainkaan (omistajan hallintareitti) → oma reitti /api/koti/lasnaolo.
"""
from test_silta import _lataa

K = _lataa("kotipoissasaannot")
T = 1_765_900_000
NIKO = "a1b2c3d4-0000-4000-8000-000000000001"
PUOLISO = "a1b2c3d4-0000-4000-8000-000000000002"


class Puhelin:
    """Lasnaolo.swiftin malli. `korjattu`: requestState joka käynnistyksessä (ei vain uudelle alueelle)."""

    def __init__(self, laite, korjattu):
        self.laite, self.korjattu, self.alue, self.sisalla = laite, korjattu, False, None

    def kaynnista(self, sisalla):
        self.sisalla = sisalla
        if not self.alue:
            self.alue = True
            return ["kotona" if sisalla else "poissa"]          # uusi alue: alkutila kysytään aina
        return ["kotona" if sisalla else "poissa"] if self.korjattu else []

    def liiku(self, sisalla):
        if sisalla == self.sisalla:
            return []
        self.sisalla = sisalla
        return ["kotona" if sisalla else "poissa"]


class Palvelin:
    """Jono kotiin. `korjattu`: läsnäolo päätyy sillan kotiin (ennen: oletuskodin numero → silta ei noutanut)."""

    def __init__(self, korjattu):
        self.korjattu = korjattu

    def toimita(self, koti, laite, nimi, tila, nyt):
        if not self.korjattu:
            return False
        koti.jasen(laite, nimi, tila, nyt, K.iso(nyt))   # palvelin välittää puhelimen tapahtuma-ajan
        return True


def koti_kasin_poissa():
    k = K.KotiPoissa()
    k.aseta({"lahtoviive_min": 10})
    k.kasin("poissa", None, T - 3600)
    return k


def aja(puhelin, palvelin, koti, tapahtumat, nyt, nimi="Niko"):
    for tila in tapahtumat:
        palvelin.toimita(koti, puhelin.laite, nimi, tila, nyt)


def test_nikon_tilanne_vanhalla_ketjulla_jaa_poissa():
    koti, p, s = koti_kasin_poissa(), Puhelin(NIKO, korjattu=False), Palvelin(korjattu=False)
    aja(p, s, koti, p.kaynnista(sisalla=True), T)        # alue luotiin kotona → «kotona», mutta ei perillä
    aja(p, s, koti, p.kaynnista(sisalla=True), T + 60)   # seuraava käynnistys: ei kysytä uudelleen
    assert koti.tila == "poissa" and koti.jasenet == {}


def test_pelkka_palvelinkorjaus_ei_riita_jos_tilaa_ei_kysyta_uudelleen():
    koti, p, s = koti_kasin_poissa(), Puhelin(NIKO, korjattu=False), Palvelin(korjattu=False)
    aja(p, s, koti, p.kaynnista(sisalla=True), T)        # alkutila hukkui vanhaan palvelimeen
    s.korjattu = True                                    # palvelin korjattu, puhelin vanha
    aja(p, s, koti, p.kaynnista(sisalla=True), T + 60)
    assert koti.tila == "poissa"                         # vain rajan ylitys muuttaisi tilaa


def test_korjattu_ketju_tunnistaa_kotona_kaynnistyksessa():
    koti, p, s = koti_kasin_poissa(), Puhelin(NIKO, korjattu=False), Palvelin(korjattu=False)
    aja(p, s, koti, p.kaynnista(sisalla=True), T)
    p.korjattu, s.korjattu = True, True                  # päivitetty sovellus + palvelin
    aja(p, s, koti, p.kaynnista(sisalla=True), T + 60)
    assert koti.tila == "kotona" and koti.lahde == "lasnaolo" and koti.jasenet[NIKO]["tila"] == "kotona"


def test_lahto_ja_paluu_rajan_ylityksella():
    koti, p, s = K.KotiPoissa(), Puhelin(NIKO, True), Palvelin(True)
    koti.aseta({"lahtoviive_min": 10})
    aja(p, s, koti, p.kaynnista(True), T)
    aja(p, s, koti, p.liiku(False), T + 100)
    koti.aika(T + 100 + 9 * 60)
    assert koti.tila == "kotona"                         # lähtöviive kesken
    koti.aika(T + 100 + 10 * 60)
    assert koti.tila == "poissa"
    aja(p, s, koti, p.liiku(True), T + 2000)
    assert koti.tila == "kotona"


def test_kaksi_kayttajaa_kaikki_poissa_vasta_kun_viimeinenkin_lahtee():
    koti, s = K.KotiPoissa(), Palvelin(True)
    koti.aseta({"lahtoviive_min": 5})
    niko, puoliso = Puhelin(NIKO, True), Puhelin(PUOLISO, True)
    aja(niko, s, koti, niko.kaynnista(True), T)
    aja(puoliso, s, koti, puoliso.kaynnista(True), T, nimi="Puoliso")
    aja(niko, s, koti, niko.liiku(False), T + 60)
    koti.aika(T + 60 + 3600)
    assert koti.tila == "kotona"                         # puoliso yhä kotona
    aja(puoliso, s, koti, puoliso.liiku(False), T + 4000, nimi="Puoliso")
    koti.aika(T + 4000 + 4 * 60)
    assert koti.tila == "kotona"                         # viive viimeisestä lähdöstä
    koti.aika(T + 4000 + 5 * 60)
    assert koti.tila == "poissa"
    aja(puoliso, s, koti, puoliso.liiku(True), T + 9000, nimi="Puoliso")
    assert koti.tila == "kotona" and koti.jasenet[NIKO]["tila"] == "poissa"


def test_sama_tila_uudelleen_ei_kumoa_kasin_asetusta():
    # Käynnistyksen uusintailmoitus (sama tila) ei kumoa käsin asetettua Poissa-tilaa: vain jäsenen MUUTOS väistää sen.
    koti, p, s = K.KotiPoissa(), Puhelin(NIKO, True), Palvelin(True)
    aja(p, s, koti, p.kaynnista(True), T)
    koti.kasin("poissa", None, T + 60)                   # «lähden lomalle», asetettu käsin kotona
    aja(p, s, koti, p.kaynnista(True), T + 120)          # sovellus avataan vielä kotona
    assert koti.tila == "poissa" and koti.lahde == "kasin"
    aja(p, s, koti, p.liiku(False), T + 600)
    aja(p, s, koti, p.liiku(True), T + 90000)            # paluu lomalta
    assert koti.tila == "kotona"
