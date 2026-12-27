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
        self._poikki = None               # sekunti, jolla radion takkuilu viimeksi laskettiin

    def _kori(self, uusi):
        s = int(self._kello())
        if uusi and (not self.korit or self.korit[-1]["s"] != s):
            self.korit.append({"s": s})
        return self.korit[-1] if self.korit and s - self.korit[-1]["s"] <= 2 else None

    def laske(self, laji):
        with self._lukko:
            if (k := self._kori(False)) is not None:
                k[laji] = k.get(laji, 0) + 1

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
    if m["suoritin_ka"] is not None and m["suoritin_ka"] >= 85:
        ulos.append(("od", f"Home Assistant -laitteen suoritin on kuormittunut ({m['suoritin_ka']} %)."))
    if not any(t == "ei" for t, _ in ulos) and not m["radio"] and not m["tyhjeni"]:
        ulos.insert(0, ("ok", "Lisäosa antoi äänen ehjänä eikä mittaus löytänyt häiriöitä. Jos ääni on silti huono, syy on kohdassa, jota ei voi mitata tästä: "
                              "kaiutin itse, sen ja laitteen välinen radio tai musiikin lähde. Kokeile samaa kappaletta puhelimesta samaan kaiuttimeen."))
    return ulos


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
             f"Signaali: {x(y.get('rssi'), ' dBm (viimeisin haku)') if y.get('rssi') is not None else 'ei saatavilla yhteyden aikana'}",
             f"Sovitin: {({'uart': 'laitteen oma', 'usb': 'USB'}).get(y.get('vayla'), 'ei tiedossa')}, kaiuttimia yhteydessä {y.get('yhdistetty', 0)}",
             f"WiFi käytössä laitteessa: {({True: 'kyllä', False: 'ei'}).get(y.get('wifi'), 'ei tiedossa')}",
             f"Voimakkuus: {x(y.get('voimakkuus'), ' %')}"]
    return "\n".join(rivit)
