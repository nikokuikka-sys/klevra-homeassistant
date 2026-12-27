"""Äänen kunto: mitä musiikin aikana mitattiin ja mihin se viittaa. Vain lukuja: ei osoitteita, nimiä eikä huoneita.

Luvut kerätään sekunnin koreihin, ja kori syntyy vain, kun musiikki soi. Siksi viimeiset kymmenen soittominuuttia ovat tallessa
vielä soiton jälkeenkin, ja häiriöt voi verrata siihen, mitä samalla sekunnilla tapahtui (haku, yhdistäminen, toinen kaiutin).
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from pathlib import Path

from .radio import kuorma
from .vuorokausi import Vuorokausi

KOREJA = 600
RADIO_US = 15_000           # näin paljon sovittua vähemmän ääntä kaiuttimen omassa puskurissa = radio ei ole saanut lähetettyä
RADIO_KERTAA = 3            # tätä harvempi takkuilu on vain huomio: raja on koeteltu vain jäljitellyllä radiolla
MYOHASSA_KPL = 3
JATKUVA_S, JATKUVA_OSUUS = 120, 0.9     # näin pitkään ja näin suuren osan ajasta päällä ollut muu haku on jatkuva, ei hetkellinen
VAHINTAAN_S = 30            # tätä lyhyemmästä soitosta ei päätellä mitään
HAITAT = ("hyppy", "tyhjeni", "loppui", "radio")
TILANTEET = {"haku": "kaiuttimia haettiin", "haku_muu": "jokin muu ohjelma haki Bluetooth-laitteita", "yhdistys": "toiseen kaiuttimeen yhdistettiin",
             "muita": "myös toinen kaiutin soi"}


class Mittari:
    """Yhden kaiuttimen korit. Toistosäie ja tapahtumasilmukka kirjoittavat samaan."""

    def __init__(self, kello=time.monotonic):
        self._kello, self._lukko, self.korit = kello, threading.Lock(), deque(maxlen=KOREJA)
        self._vrk = Vuorokausi(kello)     # viimeiset 24 tuntia: `korit` kattaa vain kymmenen soittominuuttia
        self._poikki = None               # sekunti, jolla radion takkuilu viimeksi laskettiin

    def _kori(self, uusi):
        s = int(self._kello())
        if uusi and (not self.korit or self.korit[-1]["s"] != s):
            self.korit.append({"s": s})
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

    def nielu(self, vajaus_us):
        """Puuttuva ääni kaiuttimen puskurista. PulseAudio lähettää Bluetoothiin kellon tahdissa, joten määrä pysyy samana, kunnes
        radio takkuaa: silloin se laskee, ja kahden lohkon (noin 40 ms) jälkeen PulseAudio heittää ääntä pois.
        Jatkuva takkuilu lasketaan kerran sekunnissa."""
        s = int(self._kello())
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

    def yhteenveto(self):
        with self._lukko:
            ks = [dict(k) for k in self.korit]

        def aarella(nimi, f):
            x = [k[nimi] for k in ks if nimi in k]
            return round(f(x)) if x else None
        haitalla = [k for k in ks if any(k.get(h) for h in HAITAT)]
        tilanteet = {}
        for t in TILANTEET:
            samaan = [k for k in ks if t in k.get("tilanne", ())]
            if samaan:
                tilanteet[t] = {"s": len(samaan), "hairioita_s": sum(1 for k in samaan if k in haitalla)}
        return {"soitto_s": len(ks), "hairioita_s": len(haitalla),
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
        self.pudotuksia = 0
        self._arviot = deque(maxlen=LAATU_KOREJA)   # sekunnin välein

    def lue(self, lohko_us, taajuus, sovittu):
        """Sekunnin välein, myös hiljaa ollessa: PulseAudio lähettää silloinkin."""
        kehys_us = 128 / taajuus * 1e6 if taajuus else 0
        n = (lohko_us - PULSE_VIIVE_US) / kehys_us if lohko_us and kehys_us else 0
        if not sovittu or not 0.8 < n < 15.2 or abs(n - round(n)) > 0.1:
            return                                 # ei SBC-kaiutin, tai PulseAudio laskee viiveen toisin
        n = round(n)
        self.pudotuksia += self.nyt is not None and n > self.nyt
        self.nyt, self.alku = n, min(n, self.alku or n)
        self._arviot.append(self.enintaan(sovittu))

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


BLE_KOKEILU = ("Tarkista ensin, onko tämän laitteen Bluetoothin varassa lukkoja tai palo-, vuoto- tai ovivahteja. Jos on, älä muuta asetusta. "
               "Muuten voit kokeilla: avaa Home Assistantin asetuksista Bluetooth ja sieltä tämän laitteen sovitin, ja vaihda hakutavaksi (Scanning mode) Auto, "
               "tai passiivinen haku, jos Autoa ei ole. Tarkista sen jälkeen, että anturit päivittyvät. "
               "Jos se ei auta, poista tämän sovittimen Bluetooth-integraatio hetkeksi käytöstä, mittaa uudelleen ja ota se heti takaisin käyttöön. Sen aikana ne "
               "Bluetooth-laitteet, jotka kuuluvat vain tämän laitteen kautta, eivät toimi (esimerkiksi Shelly BLU, Ruuvi ja Xiaomi). "
               "WiFi-laitteisiin tämä ei vaikuta.")


def haku_jatkuvasti(m):
    """Pitikö jokin muu ohjelma hakua päällä koko ajan, ei vain hetken (Home Assistantin Auto hakee noin 10 sekuntia kerrallaan)."""
    x = m["tilanteet"].get("haku_muu", {"s": 0})["s"]
    return x >= JATKUVA_S and x >= JATKUVA_OSUUS * m["soitto_s"]


def _hz(x):
    return "ei tiedossa" if not x else f"{x / 1000:g}".replace(".", ",") + " kHz"


def havainnot(m, y):
    """[(taso, teksti)]: mitä mittaus näyttää. `ei` = vika mitattu, `od` = huomio, `ok` = kunnossa. Syy sanotaan varmaksi vain, jos se on mitattu."""
    if y.get("puhelutila"):
        return [("ei", "Kaiutin on puhelutilassa, jossa musiikki kuulostaa tunkkaiselta. Katkaise ja yhdistä kaiutin uudelleen.")]
    if m["soitto_s"] < VAHINTAAN_S:
        return [("od", "Ei vielä mitattu. Soita musiikkia puoli minuuttia ja avaa tämä uudelleen.")]
    ulos = []
    if m["radio"] >= RADIO_KERTAA:
        ulos.append(("ei", f"Mittaus viittaa siihen, että Bluetooth-yhteys takkusi {m['radio']} kertaa: radio jäi jälkeen, ja silloin osa äänestä voi jäädä pois."))
    elif m["radio"]:
        ulos.append(("od", "Mittaus viittaa siihen, että Bluetooth-yhteys takkusi yksittäisen kerran. Se ei yleensä selitä jatkuvasti huonoa ääntä."))
    if m["tyhjeni"]:
        ulos.append(("ei" if m["tyhjeni"] >= RADIO_KERTAA else "od",
                     f"Äänen puskuri tyhjeni {m['tyhjeni']} kertaa. Se viittaa siihen, että Home Assistant -laite ei ehtinyt syöttää ääntä ajoissa."))
    if m["loppui"] > 2 or m["myohassa"] >= MYOHASSA_KPL:
        ulos.append(("ei", f"Musiikki tuli Music Assistantista myöhässä (paloja myöhässä {m['myohassa']}, ääni loppui kesken {m['loppui']} kertaa)."))
    if m["hyppy"] > 1:
        ulos.append(("ei", f"Musiikki kohdistettiin uudelleen {m['hyppy']} kertaa, ja jokainen kuuluu lyhyenä katkona."))
    laskenut = bool(y.get("laatu_alhaalla_s")) and y["laatu_alhaalla_s"] >= max(10, 0.1 * y["laatu_mitattu_s"])
    if laskenut:
        ulos.append(("ei", f"Ääni on lähetetty heikennetyllä laadulla {round(100 * y['laatu_alhaalla_s'] / y['laatu_mitattu_s'])} % ajasta "
                           f"(bitpool alimmillaan enintään {y['bitpool_alin_enintaan']}, sovittu {y['bitpool']}). Home Assistant laskee laatua, kun Bluetooth ei ehdi "
                           "lähettää, ja nostaa sen takaisin hitaasti. Se voi kuulostaa metalliselta."))
    muualla = m["soitto_s"], m["hairioita_s"]
    for t, x in m["tilanteet"].items():
        ilman = (muualla[1] - x["hairioita_s"]) / max(1, muualla[0] - x["s"])
        if t == "haku_muu" and haku_jatkuvasti(m):
            continue                                       # ei ole hetkeä ilman hakua, johon verrata
        if x["hairioita_s"] >= RADIO_KERTAA and muualla[0] - x["s"] >= VAHINTAAN_S and x["hairioita_s"] / x["s"] > 2 * ilman:
            ulos.append(("ei", f"Häiriöitä oli selvästi enemmän silloin, kun {TILANTEET[t]} ({x['hairioita_s']} häiriösekuntia, kaikkiaan {m['hairioita_s']})."))
        elif x["hairioita_s"] >= 2:
            ulos.append(("od", f"Häiriöiden aikana {TILANTEET[t]}. Yhteyttä ei ole varmistettu."))
    takkuaa = m["radio"] >= RADIO_KERTAA
    if haku_jatkuvasti(m):
        ulos.append(("od", "Jokin muu ohjelma haki Bluetooth-laitteita samalla radiolla koko mittauksen ajan. Se on todennäköisesti Home Assistantin oma "
                           "Bluetooth-integraatio aktiivisessa haussa. Haku voi viedä radiolta aikaa musiikilta, mutta sitä ei ole varmistettu tässä kodissa."
                           + (" " + BLE_KOKEILU if takkuaa else "")))
    elif takkuaa:
        ulos.append(("od", "Home Assistantin Bluetooth-integraatio voi kuunnella antureita samalla radiolla myös tavalla, jota tämä mittaus ei näe. " + BLE_KOKEILU))
    if (takkuaa or laskenut) and y.get("signaali_db") is not None:
        ulos.append(("od", "Signaali on heikko: siirrä kaiutin lähemmäs Home Assistant -laitetta." if y["signaali_db"] < 0
                     else "Signaali riittää, joten pelkkä siirtäminen lähemmäs ei todennäköisesti auta."))
    if (takkuaa or laskenut) and y.get("yhdistetty", 0) > 1:
        ulos.append(("od", f"Samalla Bluetooth-sovittimella on {y['yhdistetty']} yhdistettyä kaiutinta, ja jokainen kuormittaa sitä myös hiljaa ollessaan. "
                           "Vertaa: katkaise hetkeksi kaiuttimet, joita et kuuntele, ja yhdistä ne heti sen jälkeen. Katkaistusta kaiuttimesta ei kuulu hälytystä."))
    if m["suoritin_ka"] is not None and m["suoritin_ka"] >= 85:
        ulos.append(("od", f"Home Assistant -laitteen suoritin on kuormittunut ({m['suoritin_ka']} %)."))
    if not any(t == "ei" for t, _ in ulos) and not m["radio"] and not m["tyhjeni"]:
        ulos.insert(0, ("ok", "Lisäosa antoi äänen ehjänä eikä mittaus löytänyt häiriöitä. Jos ääni on silti huono, syy on kohdassa, jota ei voi mitata tästä: "
                              "kaiutin itse, sen ja laitteen välinen radio tai musiikin lähde. Kokeile samaa kappaletta puhelimesta samaan kaiuttimeen."))
    return ulos


def _kuorma(y):
    n = y.get("yhdistetty", 0)
    if not n:
        return []
    k = kuorma(n)
    return ["Radion laskettu kuorma ilman uusintoja: " + ", ".join(f"{round(100 * v)} % ({a})" for a, v in k["radio"].items()),
            f"Sovittimelle lähtee: {y['lahetys_kbit'] if y.get('lahetys_kbit') is not None else 'ei tiedossa'} kbit/s, täydellä laadulla noin {k['kbit']} kbit/s"]


def teksti(versio, m, y, h):
    """Kopioitava yhteenveto."""
    def x(arvo, yks=""):
        return "ei tiedossa" if arvo is None else f"{arvo}{yks}"
    rivit = [f"Klevra Kaiuttimet {versio}, äänen kunto", *(f"- {t}" for _taso, t in h), "",
             f"Mitattu soittoa: {m['soitto_s']} s, häiriösekunteja {m['hairioita_s']}",
             f"Radio takkusi: {m['radio']}", f"Puskuri tyhjeni: {m['tyhjeni']}, pienimmillään {x(m['puskuri_min_ms'], ' ms')}",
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
             f"Signaali: {x(y.get('signaali_db'), ' dB hyvästä alueesta (0 = hyvä)')}, linkin laatu {x(y.get('linkin_laatu'), '/255')}",
             *_kuorma(y),
             f"Sovitin: {({'uart': 'laitteen oma', 'usb': 'USB'}).get(y.get('vayla'), 'ei tiedossa')}, kaiuttimia yhteydessä {y.get('yhdistetty', 0)}",
             f"WiFi käytössä laitteessa: {({True: 'kyllä', False: 'ei'}).get(y.get('wifi'), 'ei tiedossa')}",
             f"Voimakkuus: {x(y.get('voimakkuus'), ' %')}"]
    return "\n".join(rivit)
