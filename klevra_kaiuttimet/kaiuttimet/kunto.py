"""Äänen kunto: mitä musiikin aikana mitattiin ja mihin se viittaa. Vain lukuja: ei osoitteita, nimiä eikä huoneita.

Luvut kerätään sekunnin koreihin, ja kori syntyy vain, kun musiikki soi. Siksi viimeiset kymmenen soittominuuttia ovat tallessa
vielä soiton jälkeenkin, ja häiriöt voi verrata siihen, mitä samalla sekunnilla tapahtui (haku, yhdistäminen, toinen kaiutin).

Mittaus alkaa alusta, kun sovitin vaihtuu tai omistaja pyytää. Edellinen tulos jää vertailuun. Vain muistissa.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from pathlib import Path

from .radio import HEIKKO_DB, kuorma, tulkittava
from .vuorokausi import Vuorokausi

KOREJA = 600
RADIO_US = 15_000           # näin paljon sovittua vähemmän ääntä kaiuttimen omassa puskurissa = radio ei ole saanut lähetettyä
LAHELLA = 1.5               # lohkoja: PulseAudio heittää ääntä pois, kun lähetys on jäljessä yli kaksi lohkoa
JALJESSA_OSUUS = 0.1        # näin suuren osan soittoajasta myöhässä ollut lähetys mainitaan
RADIO_KERTAA = 3            # tätä harvempi takkuilu on vain huomio: raja on koeteltu vain jäljitellyllä radiolla
MYOHASSA_KPL = 3
JATKUVA_S, JATKUVA_OSUUS = 120, 0.9     # näin pitkään ja näin suuren osan ajasta päällä ollut muu haku on jatkuva, ei hetkellinen
NAAPURI_PROS = 10           # näin suuren osan soittoajasta takkuava kaiutin mainitaan saman sovittimen toiselle
VAHINTAAN_S = 30            # tätä lyhyemmästä soitosta ei päätellä mitään
HAITAT = ("hyppy", "tyhjeni", "loppui", "radio")
TILANTEET = {"haku": "kaiuttimia haettiin", "haku_muu": "jokin muu ohjelma haki Bluetooth-laitteita", "yhdistys": "toiseen kaiuttimeen yhdistettiin",
             "muita": "myös toinen kaiutin soi"}


class Mittari:
    """Yhden kaiuttimen korit. Toistosäie ja tapahtumasilmukka kirjoittavat samaan."""

    def __init__(self, kello=time.monotonic, klo=time.time):
        self._kello, self._lukko, self.korit = kello, threading.Lock(), deque(maxlen=KOREJA)
        self._klo = klo                   # kellonaika näytettäväksi
        self._raja = None                 # tätä sekuntia vanhemmat korit kuuluvat edelliseen mittaukseen
        self.syy = None                   # miksi mittaus alkoi alusta: "sovitin", "omistaja" tai None
        self.edellinen = None
        self._vrk = Vuorokausi(kello)     # viimeiset 24 tuntia: `korit` kattaa vain kymmenen soittominuuttia
        self._poikki = None               # sekunti, jolla radion takkuilu viimeksi laskettiin
        self._viritetty = True            # viive on käynyt tavallisella tasolla edellisen takun jälkeen

    def _kori(self, uusi):
        s = int(self._kello())
        if uusi and (not self.korit or self.korit[-1]["s"] != s):
            self.korit.append({"s": s, "klo": int(self._klo())})
            self._vrk.lisaa("soitto_s")
        return self.korit[-1] if self.korit and s - self.korit[-1]["s"] <= 2 else None

    def laske(self, laji):
        with self._lukko:
            if (k := self._kori(False)) is not None:
                if laji in HAITAT and not any(k.get(h) for h in HAITAT):
                    self._vrk.lisaa("hairioita_s")
                k[laji] = k.get(laji, 0) + 1

    def katkesi(self):
        """Kaiuttimen yhteys tai ääni katkesi ilman omistajan pyyntöä."""
        with self._lukko:
            self._vrk.lisaa("katkoja")

    def vuorokausi(self):
        with self._lukko:
            return self._vrk.yhteenveto()

    def soi(self, puskuri_ms):
        with self._lukko:
            k = self._kori(True)
            k["puskuri"] = min(k.get("puskuri", puskuri_ms), puskuri_ms)

    def pienin(self, nimi, x):
        with self._lukko:
            if (k := self._kori(False)) is not None:
                k[nimi] = min(k.get(nimi, x), x)

    def suurin(self, nimi, x):
        with self._lukko:
            if (k := self._kori(False)) is not None:
                k[nimi] = max(k.get(nimi, x), x)

    def nielu(self, vajaus_us, lohko_us=None):
        """Puuttuva ääni kaiuttimen puskurista. PulseAudio lähettää Bluetoothiin kellon tahdissa, joten määrä pysyy samana, kunnes
        radio takkuaa: silloin se laskee, ja kahden lohkon (noin 40 ms) jälkeen PulseAudio heittää ääntä pois.

        `lohko_us` = lohkon pituus, kun äänen hylkäys näkyy myös laadusta (`Laatu`). 🔴 Silloin pysyvä jälkeenjääneisyys ei ole takku: kun kaiuttimen
        ja sovittimen puskurit ovat täynnä, lähetys on jatkuvasti myöhässä, mutta kaikki ääni kulkee. Takku lasketaan, kun viive nousee tavalliselta
        tasolta lähelle hylkäysrajaa. Ilman tietoa jatkuva jälkeenjääneisyys lasketaan kerran sekunnissa."""
        s = int(self._kello())
        if lohko_us is not None:
            if vajaus_us > RADIO_US and self._poikki != s:
                self._poikki = s
                self.laske("jaljessa")
            if vajaus_us < -lohko_us / 4:
                self._viritetty = True
            elif vajaus_us > max(RADIO_US, LAHELLA * lohko_us) and self._viritetty:
                self._viritetty = False
                self.laske("radio")
            return
        if vajaus_us <= RADIO_US:
            self._poikki = None
        elif self._poikki != s:
            self._poikki = s
            self.laske("radio")

    def tilanne(self, suoritin, **liput):
        """Kerran sekunnissa: mitä muuta samaan aikaan tapahtui."""
        with self._lukko:
            if (k := self._kori(False)) is not None:
                k["tilanne"] = {n for n, x in liput.items() if x}
                if suoritin is not None:
                    k["suoritin"] = suoritin

    def viime(self, laji, sekuntia=60):
        """(montako kertaa, montako soittosekuntia) viimeisten sekuntien aikana."""
        raja = int(self._kello()) - sekuntia
        with self._lukko:
            ks = [k for k in self.korit if k["s"] > raja]
        return sum(k.get(laji, 0) for k in ks), len(ks)

    def _nykyiset(self):
        return [k for k in self.korit if self._raja is None or k["s"] > self._raja]

    @staticmethod
    def _tulos(ks):
        n = sum(1 for k in ks if any(k.get(h) for h in HAITAT))
        return {"alkoi": ks[0]["klo"] if ks else None, "loppui": ks[-1]["klo"] if ks else None, "soitto_s": len(ks), "hairio_s": n,
                "hairio_pros": round(100 * n / len(ks), 1) if ks else None}

    def mittaus(self):
        """Nykyinen mittaus: alkuhetki, soittoaika ja häiriöiden osuus siitä. Enintään viimeiset kymmenen soittominuuttia."""
        with self._lukko:
            return self._tulos(self._nykyiset())

    def aloita_alusta(self, syy, sovitin=None):
        """Uusi mittaus. `sovitin` = missä edellinen mitattiin. Koskee vain lukuja: soittoon, kuulutuksiin ja hälytyksiin ei kosketa.

        Liian lyhyt mittaus ei syrjäytä vertailukohtaa: kaksi painallusta peräkkäin ei hävitä edellistä tulosta."""
        with self._lukko:
            t = self._tulos(self._nykyiset())
            if t["soitto_s"] >= VAHINTAAN_S:
                self.edellinen = {**t, "sovitin": sovitin}
            self.syy, self._raja = syy, int(self._kello())
            if syy == "sovitin":
                self.korit.clear()        # uusi yhteys: myöskään viimeisen minuutin katkot (`viime`) eivät koske sitä

    def yhteenveto(self):
        with self._lukko:
            ks = [dict(k) for k in self._nykyiset()]

        def aarella(nimi, f):
            x = [k[nimi] for k in ks if nimi in k]
            return round(f(x)) if x else None
        haitalla = [k for k in ks if any(k.get(h) for h in HAITAT)]
        tilanteet = {}
        for t in TILANTEET:
            samaan = [k for k in ks if t in k.get("tilanne", ())]
            if samaan:
                tilanteet[t] = {"s": len(samaan), "hairioita_s": sum(1 for k in samaan if k in haitalla)}
        return {"soitto_s": len(ks), "hairioita_s": len(haitalla), "sekunteja": {h: sum(1 for k in ks if k.get(h)) for h in (*HAITAT, "myohassa", "jaljessa")},
                **{h: sum(k.get(h, 0) for k in ks) for h in HAITAT}, "myohassa": sum(k.get("myohassa", 0) for k in ks),
                "puskuri_min_ms": aarella("puskuri", min), "ennakko_min_ms": aarella("ennakko", min),
                "tauko_max_ms": aarella("tauko", max), "suoritin_ka": aarella("suoritin", lambda x: sum(x) / len(x)),
                "suoritin_max": aarella("suoritin", max), "tilanteet": tilanteet}


PULSE_VIIVE_US = 25_000     # PulseAudion kiinteä osa (FIXED_LATENCY_PLAYBACK_A2DP); loppu on yksi lähetettävä lohko
LAATU_RAJA = 40             # bitpool, jonka alla äänen laatu lasketaan pudonneeksi (täysi on 53)
LAATU_KOREJA = 600


class Laatu:
    """Kuinka paljon PulseAudio on pudottanut SBC-äänen laatua. 🔴 Sovittu bitpool on vain yläraja: joka kerta, kun radio jää jälkeen,
    PulseAudio laskee nykyistä viidellä ja nostaa sitä takaisin yhdellä puolessa sekunnissa (module-bluez5-device.c, a2dp-codec-sbc.c).

    PulseAudio ei kerro nykyistä bitpoolia, mutta kertoo lohkon pituuden. Pienempi bitpool = lyhyempi kehys = enemmän kehyksiä samassa
    paketissa. Kehysten määrä antaa siis bitpoolille ylärajan. Yhteyden alussa bitpool on aina sovittu, joten pienin määrä on vertailukohta."""

    def __init__(self):
        self.nollaa()

    def nollaa(self):
        self.alku = self.nyt = None                # kehyksiä paketissa: vähiten tällä yhteydellä, nyt
        self.viite = None                          # (nielun viive nyt, lohkon pituus tai None = seuraava hylkäys ei näkyisi)
        self.pudotuksia = 0
        self._arviot = deque(maxlen=LAATU_KOREJA)   # sekunnin välein

    def aloita_alusta(self):
        """Uusi mittaus samalla yhteydellä: vertailukohta (`alku`) säilyy, koska laatu voi olla juuri nyt pudonnut."""
        self.pudotuksia = 0
        self._arviot.clear()

    def lue(self, lohko_us, taajuus, sovittu):
        """Sekunnin välein, myös hiljaa ollessa: PulseAudio lähettää silloinkin. Palauttaa True, kun laatu putosi: PulseAudio pudottaa sitä
        vain, kun se samalla heittää ääntä pois (module-bluez5-device.c)."""
        kehys_us = 128 / taajuus * 1e6 if taajuus else 0
        n = (lohko_us - PULSE_VIIVE_US) / kehys_us if lohko_us and kehys_us else 0
        if not sovittu or not 0.8 < n < 15.2 or abs(n - round(n)) > 0.1:
            return False                           # ei SBC-kaiutin, tai PulseAudio laskee viiveen toisin
        n = round(n)
        putosi = self.nyt is not None and n > self.nyt
        self.pudotuksia += putosi
        self.viite = lohko_us, lohko_us - PULSE_VIIVE_US if n < 15 else None
        self.nyt, self.alku = n, min(n, self.alku or n)
        self._arviot.append(self.enintaan(sovittu))
        return putosi

    def enintaan(self, sovittu):
        """Bitpool on nyt enintään tämä, tai None, jos sitä ei voi päätellä (paketti on täynnä jo parhaalla laadulla)."""
        if self.nyt is None or self.alku >= 15:
            return None
        if self.nyt == self.alku:
            return sovittu
        return min(sovittu, max(2, int(((13 + 2 * sovittu) * (self.alku + 1) / self.nyt - 13) / 2)))

    def tila(self):
        a = [x for x in self._arviot if x is not None]
        return {"bitpool_nyt_enintaan": self._arviot[-1] if self._arviot else None, "bitpool_alin_enintaan": min(a, default=None),
                "laadun_pudotuksia": self.pudotuksia if a else None, "laatu_alhaalla_s": sum(1 for x in a if x < LAATU_RAJA) if a else None,
                "laatu_mitattu_s": len(a)}

    def alhaalla_min(self):
        """Sekunteja viimeisestä minuutista, jolloin laatu oli pudonnut."""
        return sum(1 for x in list(self._arviot)[-60:] if x is not None and x < LAATU_RAJA)


class Suoritin:
    """Koko laitteen suorittimen kuorma prosentteina edellisestä kysymyksestä."""

    def __init__(self, polku="/proc/stat"):
        self._polku, self._viimeksi = polku, None

    def lue(self):
        try:
            with open(self._polku) as f:
                x = [int(n) for n in f.readline().split()[1:9]]
        except (OSError, ValueError):
            return None
        nyt, vanha = (sum(x), x[3] + x[4]), self._viimeksi
        self._viimeksi = nyt
        if vanha is None or nyt[0] <= vanha[0]:
            return None
        return round(100 * (1 - (nyt[1] - vanha[1]) / (nyt[0] - vanha[0])))


def wifi_kaytossa(kansio=Path("/sys/class/net")):
    """Onko laite WiFissä. None = ei selviä."""
    try:
        verkot = [kansio / n for n in os.listdir(kansio)]
        return any((v / "wireless").exists() and (v / "operstate").read_text().strip() == "up" for v in verkot)
    except OSError:
        return None


HAKUOHJE = ("Home Assistant voi kuunnella Bluetooth-antureita samalla radiolla, myös niin, ettei tämä mittaus näe sitä. "
            "Tarkista ensin, onko tämän laitteen Bluetoothin varassa lukkoja tai palo-, vuoto- tai ovivahteja. Jos on, älä muuta asetusta. "
            "Muuten avaa Home Assistantin asetuksista Bluetooth ja sieltä kaiuttimen sovitin, ja vaihda hakutavaksi (Scanning mode) Auto tai passiivinen. "
            "Tarkista sen jälkeen, että anturit päivittyvät.")


def haku_jatkuvasti(m):
    """Pitikö jokin muu ohjelma hakua päällä koko ajan, ei vain hetken (Home Assistantin Auto hakee noin 10 sekuntia kerrallaan)."""
    x = m["tilanteet"].get("haku_muu", {"s": 0})["s"]
    return x >= JATKUVA_S and x >= JATKUVA_OSUUS * m["soitto_s"]


def _hz(x):
    return "ei tiedossa" if not x else f"{x / 1000:g}".replace(".", ",") + " kHz"


def pros(osa, koko):
    """Osuus soittoajasta. Pientä häiriötä ei pyöristetä nollaan eikä lähes jatkuvaa täyteen."""
    p = 100 * osa / koko if koko else 0
    return "alle 1 %" if 0 < p < 1 else "yli 99 %" if 99 < p < 100 else f"{round(p)} %"


def kesto(s):
    return f"{s} s" if s < 60 else f"{round(s / 60)} min"


def _signaali(y):
    return tulkittava(y.get("signaali_db"), y.get("vayla"))


def _naapuri(m, y):
    """Saman sovittimen toinen kaiutin, joka takkuaa selvästi enemmän ja soi samaan aikaan: häiriöiden osuus prosentteina, muuten None."""
    p = y.get("naapuri_pros")
    oma = 100 * m["hairioita_s"] / max(1, m["soitto_s"])
    return p if p is not None and p >= NAAPURI_PROS and p >= 2 * oma and "muita" in m["tilanteet"] else None


def havainnot(m, y):
    """[(taso, teksti)]: mitä mittaus näyttää. `ei` = vika mitattu, `od` = huomio, `ok` = kunnossa. Syy sanotaan varmaksi vain, jos se on mitattu.
    Häiriöt kerrotaan osuutena soittoajasta. Neuvot ovat `neuvo` ja `lisatiedot`."""
    if y.get("puhelutila"):
        return [("ei", "Kaiutin on puhelutilassa, jossa musiikki kuulostaa tunkkaiselta.")]
    n = m["soitto_s"]
    if n < VAHINTAAN_S:
        return [("od", "Ei vielä mitattu.")]
    ulos, sek = [], m["sekunteja"]

    def osuus(laji):
        return f"{pros(sek[laji], n)} soittoajasta ({kesto(sek[laji])} / {kesto(n)})"
    if m["radio"]:
        ulos.append(("ei" if m["radio"] >= RADIO_KERTAA else "od", f"Bluetooth takkusi {osuus('radio')}. Silloin osa äänestä voi jäädä pois."))
    elif _jaljessa(m):
        ulos.append(("od", f"Bluetooth-lähetys oli myöhässä {osuus('jaljessa')}. Ääntä ei hylätty, mutta kaiutin voi silti pätkiä."))
    if m["tyhjeni"]:
        ulos.append(("ei" if m["tyhjeni"] >= RADIO_KERTAA else "od", f"Home Assistant -laite ei ehtinyt syöttää ääntä ajoissa {osuus('tyhjeni')}."))
    if m["loppui"] > 2 or m["myohassa"] >= MYOHASSA_KPL:
        ulos.append(("ei", f"Musiikki tuli Music Assistantista myöhässä {osuus('myohassa' if sek['myohassa'] >= sek['loppui'] else 'loppui')}."))
    if m["hyppy"] > 1:
        ulos.append(("ei", f"Musiikki kohdistettiin uudelleen {osuus('hyppy')}. Jokainen kerta kuuluu lyhyenä katkona."))
    if _laskenut(y):
        ulos.append(("ei", f"Ääni lähetettiin heikennetyllä laadulla {pros(y['laatu_alhaalla_s'], y['laatu_mitattu_s'])} ajasta. Se voi kuulostaa metalliselta."))
    for t, x in m["tilanteet"].items():
        ilman = (m["hairioita_s"] - x["hairioita_s"]) / max(1, n - x["s"])
        if t == "haku_muu" and haku_jatkuvasti(m):
            continue                                       # ei ole hetkeä ilman hakua, johon verrata
        if x["hairioita_s"] >= RADIO_KERTAA and n - x["s"] >= VAHINTAAN_S and x["hairioita_s"] / x["s"] > 2 * ilman:
            ulos.append(("ei", f"Häiriöitä oli enemmän silloin, kun {TILANTEET[t]}: {pros(x['hairioita_s'], x['s'])} ajasta, muuten "
                               f"{pros(m['hairioita_s'] - x['hairioita_s'], n - x['s'])}."))
    db = _signaali(y)
    if _hairioita(m, y) and db is not None and db < 0:
        ulos.append(("od", "Signaali on heikko." if db <= HEIKKO_DB else "Signaali on hieman hyvän alueen alla."))
    if m["suoritin_ka"] is not None and m["suoritin_ka"] >= 85:
        ulos.append(("od", f"Home Assistant -laitteen suoritin on kuormittunut ({m['suoritin_ka']} %)."))
    if not any(t == "ei" for t, _ in ulos) and not m["radio"] and not m["tyhjeni"] and not _jaljessa(m):
        ulos.insert(0, ("ok", f"Häiriöitä ei mitattu ({kesto(n)} soittoa)."))
    return ulos


def _laskenut(y):
    return bool(y.get("laatu_alhaalla_s")) and y["laatu_alhaalla_s"] >= max(10, 0.1 * y["laatu_mitattu_s"])


def _jaljessa(m):
    """Lähetys oli merkittävän osan ajasta myöhässä, vaikka PulseAudio ei hylännyt ääntä. Kaiuttimen oma puskuri voi silloin tyhjentyä, eikä sitä voi mitata."""
    return m["sekunteja"]["jaljessa"] >= JALJESSA_OSUUS * m["soitto_s"]


def _hairioita(m, y):
    return m["radio"] >= RADIO_KERTAA or _laskenut(y)


def neuvo(m, y):
    """Yksi tärkein neuvo tai None. Järjestys: ensin se, minkä mittaus osoittaa suorimmin."""
    if y.get("puhelutila"):
        return "Katkaise ja yhdistä kaiutin uudelleen."
    if m["soitto_s"] < VAHINTAAN_S:
        return "Soita musiikkia puoli minuuttia ja päivitä."
    if _hairioita(m, y) or _jaljessa(m):
        db = _signaali(y)
        if y.get("yhdistetty", 0) > 1 and y.get("vapaa_sovitin"):
            return f"Kokeile siirtää tämä kaiutin toiselle sovittimelle ({y['vapaa_sovitin']}). Siellä on tilaa."
        if (db is None or db > HEIKKO_DB) and _naapuri(m, y):
            return "Paranna ensin toisen saman sovittimen kaiuttimen kuuluvuutta: se takkuaa enemmän."
        if y.get("vayla") == "usb":
            return "Kokeile siirtää USB-sovitin jatkojohdolla lähemmäs kaiutinta."
        if db is not None and db < 0:
            return "Siirrä kaiutin lähemmäs Home Assistant -laitetta."
        return "Valitse Tarkista ääni, niin näet todennäköisimmän syyn."
    if m["tyhjeni"] >= RADIO_KERTAA:
        return "Tarkista, kuormittaako jokin muu Home Assistant -laitetta."
    if m["loppui"] > 2 or m["myohassa"] >= MYOHASSA_KPL:
        return "Tarkista kodin verkko ja Music Assistant."
    if not any(t == "ei" for t, _ in havainnot(m, y)) and not m["radio"] and not m["tyhjeni"]:
        return "Jos ääni on silti huono, kokeile samaa kappaletta puhelimesta samaan kaiuttimeen."
    return None


def lisatiedot(m, y):
    """[(otsikko, teksti)]: taustaa ja muut neuvot. Vain se, mikä koskee tätä mittausta."""
    if y.get("puhelutila") or m["soitto_s"] < VAHINTAAN_S or not (_hairioita(m, y) or _jaljessa(m) or haku_jatkuvasti(m)):
        return []
    ulos, maara, p, hairio = [], y.get("yhdistetty", 0), _naapuri(m, y), _hairioita(m, y) or _jaljessa(m)
    if hairio and maara > 1:
        ulos.append(("Sama sovitin", f"Sovittimella on {maara} yhdistettyä kaiutinta. Ne jakavat saman lähetysajan, ja jokainen käyttää sitä myös hiljaa ollessaan. "
                     "Heikosti kuuluvalle kaiuttimelle ääni lähetetään uudelleen, ja se vie aikaa muilta."
                     + (f" Toinen kaiutin takkusi {pros(p, 100)} omasta soittoajastaan." if p else "")))
    if hairio and _signaali(y) == 0:
        ulos.append(("Signaali", "Signaali riittää, joten pelkkä siirtäminen lähemmäs ei todennäköisesti auta."))
    if hairio and _laskenut(y):
        ulos.append(("Äänen laatu", "Home Assistant laskee äänen laatua itse, kun Bluetooth ei ehdi lähettää, ja nostaa sen takaisin hitaasti "
                     f"(bitpool alimmillaan enintään {y['bitpool_alin_enintaan']}, sovittu {y['bitpool']})."))
    if haku_jatkuvasti(m):
        ulos.append(("Bluetooth-haku", "Jokin muu ohjelma haki Bluetooth-laitteita samalla radiolla koko mittauksen ajan. Se on todennäköisesti Home Assistantin oma "
                     "Bluetooth-integraatio. Haku voi viedä radiolta aikaa musiikilta, mutta sitä ei ole varmistettu tässä kodissa."))
    if hairio:
        ulos.append(("Home Assistantin anturit", HAKUOHJE))
    return ulos


def _kuorma(y):
    n = y.get("yhdistetty", 0)
    if not n:
        return []
    k = kuorma(n)
    return ["Radion laskettu kuorma ilman uusintoja: " + ", ".join(f"{round(100 * v)} % ({a})" for a, v in k["radio"].items()),
            f"Sovittimelle lähtee: {y['lahetys_kbit'] if y.get('lahetys_kbit') is not None else 'ei tiedossa'} kbit/s, täydellä laadulla noin {k['kbit']} kbit/s"]


def _vertailu(t):
    return f"{pros(t['hairio_s'], t['soitto_s'])} soittoajasta, {kesto(t['soitto_s'])} soittoa" + (f", {t['sovitin']}" if t.get("sovitin") else "")


def teksti(versio, m, y, h, ohje=None, nyt=None, ennen=None):
    """Kopioitava yhteenveto."""
    def x(arvo, yks=""):
        return "ei tiedossa" if arvo is None else f"{arvo}{yks}"
    rivit = [f"Klevra Kaiuttimet {versio}, äänen kunto", *(f"- {t}" for _taso, t in h), *([f"- {ohje}"] if ohje else []), "",
             *([f"Häiriöt ennen: {_vertailu(ennen)}"] if ennen else []), *([f"Häiriöt nyt: {_vertailu(nyt)}"] if nyt and nyt["soitto_s"] else []),
             f"Mitattu soittoa: {m['soitto_s']} s, häiriösekunteja {m['hairioita_s']}",
             f"Radio takkusi: {m['radio']} kertaa, {m['sekunteja']['radio']} eri sekunnilla. Lähetys myöhässä {m['sekunteja']['jaljessa']} s", f"Puskuri tyhjeni: {m['tyhjeni']}, pienimmillään {x(m['puskuri_min_ms'], ' ms')}",
             f"Uudelleen kohdistus: {m['hyppy']}", f"Ääni loppui kesken: {m['loppui']}",
             f"Paloja myöhässä: {m['myohassa']}, pienin ennakko {x(m['ennakko_min_ms'], ' ms')}",
             f"Pisin tauko toistossa: {x(m['tauko_max_ms'], ' ms')}",
             f"Suoritin: keskimäärin {x(m['suoritin_ka'], ' %')}, enintään {x(m['suoritin_max'], ' %')}",
             *(f"Kun {TILANTEET[t]}: {v['s']} s, joista häiriöitä {v['hairioita_s']} s" for t, v in m["tilanteet"].items()),
             f"Muu Bluetooth-haku päällä: {'koko ajan' if haku_jatkuvasti(m) else 'välillä' if 'haku_muu' in m['tilanteet'] else 'ei havaittu'} (passiivista hakua ei näe)",
             f"Viiveen vaihtelu: {x(y.get('viiveen_vaihtelu_ms'), ' ms')}, nopeuden säätö {x(y.get('nopeus_ppm'), ' ppm')}",
             f"Taajuus: musiikki {_hz(y.get('taajuus'))}, kaiutin {_hz(y.get('nielun_taajuus'))}",
             f"Profiili: {y.get('profiili') or 'ei tiedossa'}, koodekki {y.get('koodekki') or 'ei tiedossa'}"
             + (f", bitpool enintään {y['bitpool']}" if y.get("bitpool") else ""),
             f"Laatu nyt: bitpool enintään {x(y.get('bitpool_nyt_enintaan'))}, alimmillaan enintään {x(y.get('bitpool_alin_enintaan'))}, "
             f"pudotuksia {x(y.get('laadun_pudotuksia'))}, alhaalla {x(y.get('laatu_alhaalla_s'), ' s')} / {y.get('laatu_mitattu_s', 0)} s",
             f"Signaali: {x(y.get('signaali_db'), ' dB (USB-sovittimen oma asteikko)' if y.get('vayla') == 'usb' else ' dB hyvästä alueesta (0 = hyvä)')}, linkin laatu {x(y.get('linkin_laatu'), '/255')}",
             *_kuorma(y),
             f"Sovitin: {({'uart': 'laitteen oma', 'usb': 'USB'}).get(y.get('vayla'), 'ei tiedossa')}, kaiuttimia yhteydessä {y.get('yhdistetty', 0)}",
             f"WiFi käytössä laitteessa: {({True: 'kyllä', False: 'ei'}).get(y.get('wifi'), 'ei tiedossa')}",
             f"Voimakkuus: {x(y.get('voimakkuus'), ' %')}"]
    return "\n".join(rivit)
