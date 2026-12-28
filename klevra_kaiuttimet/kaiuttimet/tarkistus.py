"""«Tarkista ääni»: soittaa testiäänen ensin niin, että kaiutin on sovittimella yksin, ja sitten kaikkien yhteyksien ollessa auki.

Ero kertoo sen, mitä pelkkä kuuntelu ei: johtuuko pätkiminen paikasta vai siitä, että samalla sovittimella on liian monta kaiutinta.
Yhdistetty kaiutin kuormittaa radiota myös hiljaa, koska Home Assistantin PulseAudio lähettää sille hiljaisuutta. Siksi muut lepuutetaan
ensimmäisen vaiheen ajaksi, ja toisessa vaiheessa ne saavat hiljaista ääntä: testi kuuluu vain tarkistettavasta kaiuttimesta.
"""

from __future__ import annotations

import asyncio
import math
import time
from array import array

from .kunto import Mittari
from .radio import HUONO_KATKOA, tulkittava
from .toisto import Toistin
from .virheet import Virhe

KESTO_S = 15
TAAJUUS = 48000
PALA_US = 100_000
ENNAKKO_US = 1_200_000
TAUKO_S = 1.0               # radion on ehdittävä vapautua ja käynnistyä vaiheiden välissä


def savel():
    """Kaksi sekuntia pehmeää kolmisointua, joka alkaa ja päättyy hiljaisuuteen: toistuu napsahtamatta."""
    n, ulos = 2 * TAAJUUS, array("h")
    for i in range(n):
        x = sum(math.sin(2 * math.pi * hz * i / TAAJUUS) for hz in (262, 330, 392)) / 3
        y = int(9000 * x * math.sin(math.pi * i / n) ** 2)
        ulos.extend((y, y))
    return ulos.tobytes()


def _nyt():
    return time.monotonic_ns() // 1000


async def soita(kohde, muut, keskeyta, kesto_s, virta):
    """Soita testiääni `kohde`-kaiuttimeen ja hiljaista ääntä muihin. Palauttaa {tunnus: yhteenveto}."""
    data = await asyncio.to_thread(savel)
    pala = TAAJUUS * PALA_US // 1_000_000 * 4
    hiljaa = bytes(pala)
    soittimet = {}
    try:
        for k in (kohde, *muut):
            t = soittimet[k.tieto.tunnus] = Toistin(f"{k.tieto.tunnus} testi", _nyt, lambda a: a, virta, Mittari(), viite=lambda k=k: k.laatu.viite)
            k.testimittarit = (t.mittari,)
            t.nielu = k.nielu
            t.aloita(TAAJUUS, 2)
        k.p.testit = list(soittimet.values())
        alku, i = _nyt() + ENNAKKO_US, 0
        loppu = alku + int(kesto_s * 1_000_000)
        while _nyt() < loppu:
            keskeyta()
            while alku + i * PALA_US < min(loppu, _nyt() + ENNAKKO_US):
                kohta = i * pala % len(data)
                for tunnus, t in soittimet.items():
                    t.lisaa(alku + i * PALA_US, data[kohta:kohta + pala] if tunnus == kohde.tieto.tunnus else hiljaa)
                i += 1
            await asyncio.sleep(0.05)
        return {tunnus: {**t.mittari.yhteenveto(), "virhe": t.virhe} for tunnus, t in soittimet.items()}
    finally:
        kohde.p.testit = []
        for k in (kohde, *muut):
            k.testimittarit = ()
        for t in soittimet.values():
            t.sulje()


def paattele(yksin, ryhma, y):
    """(syy, taso, selite, teko). Mittaustulos sanotaan varmasti, sen syy vain niin varmasti kuin mittaus riittää."""
    db, n = tulkittava(y.get("signaali_db"), y.get("vayla")), y.get("kaiuttimia", 1)
    signaali = "" if db is None else " Signaali on heikko." if db < 0 else " Signaali riittää."
    if y.get("puhelutila"):
        return ("puhelutila", "ei", "Kaiutin on puhelutilassa, jossa ääni kuulostaa tunkkaiselta.", "Katkaise kaiutin ja yhdistä se uudelleen.")
    kaikki = [x for x in (yksin, ryhma) if x]
    if any(x["virhe"] or x["soitto_s"] < 5 for x in kaikki):
        return ("ei_mitattu", "od", "Testiääni ei kulkenut kaiuttimeen kunnolla, joten yhteyttä ei voitu mitata.", "Katkaise kaiutin, yhdistä se uudelleen ja tarkista vielä kerran.")
    if any(x["tyhjeni"] >= HUONO_KATKOA for x in kaikki):
        return ("laite", "ei", "Home Assistant -laite ei ehtinyt syöttää ääntä ajoissa.", "Käynnistä laite uudelleen. Jos se ei auta, vähennä raskaita lisäosia.")
    if yksin["radio"] >= HUONO_KATKOA:
        if db is not None and db < 0:
            return ("signaali", "ei", f"Yhteys pätki, vaikka kaiutin oli sovittimella yksin.{signaali}",
                    "Siirrä kaiutin lähemmäs Home Assistant -laitetta tai pois metallin ja seinien takaa, ja tarkista uudelleen.")
        return ("hairio", "ei", f"Yhteys pätki, vaikka kaiutin oli sovittimella yksin.{signaali} Syy voi olla häiriö samalla taajuudella.",
                "Kokeile yksi kerrallaan: kaiutin samaan huoneeseen laitteen kanssa, laite verkkojohtoon ja sen WiFi pois, USB 3 -levyt kauemmas laitteesta.")
    if ryhma and ryhma["radio"] >= HUONO_KATKOA:
        return ("sovitin", "ei", f"Yksin yhteys oli ehjä, mutta {n} yhdistetyn kaiuttimen kanssa se pätki. Bluetooth-sovitin ei ehdi palvella kaikkia.",
                "Katkaise kaiuttimet, joita et käytä, tai siirrä osa toiselle Bluetooth-sovittimelle. Katkaistusta kaiuttimesta ei kuulu hälytystä.")
    if any(x["radio"] for x in kaikki):
        return ("yksittaisia", "od", f"Yhteys takkusi yksittäisen kerran.{signaali} Niin harva ei yleensä selitä jatkuvasti huonoa ääntä.",
                "Tarkista uudelleen silloin, kun ääni kuulostaa huonolta.")
    return ("ehja", "ok", f"Bluetooth-yhteys toimi testin ajan ehjästi.{signaali}",
            "Jos musiikki kuulostaa silti huonolta, soita sama kappale puhelimesta samaan kaiuttimeen. Jos sekin on huono, vika on kaiuttimessa tai kappaleessa.")


async def aja(p, k, tehtava, kesto_s=KESTO_S):
    """Testin kulku. Palauttaa tuloksen. Lepuutetut kaiuttimet herätetään aina, myös virheen ja perumisen jälkeen."""
    muut = [x for x in p.kaiuttimet.values() if x is not k and x.tieto.sovitin_osoite == k.tieto.sovitin_osoite and x.nielu and x.bluetooth]

    def keskeyta():
        if p.palo_asti or any(x.kuuluttaja.varattu for x in (k, *muut)):
            raise Virhe("testi_keskeytyi", "Kuulutus keskeytti testin.")
        if any(x.soitin.toistin is not None and x.soitin.toistin.kaynnissa for x in (k, *muut)):
            raise Virhe("testi_keskeytyi", "Musiikki alkoi soida ja keskeytti testin.")
        if not all(x.nielu for x in (k, *muut)):
            raise Virhe("testi_keskeytyi", "Kaiuttimen yhteys katkesi kesken testin.")
    keskeyta()
    ryhma = {}
    try:
        await p.lepuuta(muut)
        if muut:
            await asyncio.sleep(TAUKO_S)
        yksin = (await soita(k, (), keskeyta, kesto_s, p.virta))[k.tieto.tunnus]
    finally:
        hetki = time.monotonic()
        await p.herata()
        heratys_ms = round((time.monotonic() - hetki) * 1000) if muut else None
    if muut:
        tehtava.vaihe, tehtava.selite = "yhdessa", "Testataan, kun kaikki samalla sovittimella olevat kaiuttimet ovat mukana…"
        await asyncio.sleep(TAUKO_S)
        ryhma = await soita(k, muut, keskeyta, kesto_s, p.virta)
    y = k.kunto()["luvut"]
    syy, taso, selite, teko = paattele(yksin, ryhma.get(k.tieto.tunnus), {**y, "kaiuttimia": 1 + len(muut)})

    def tiivis(x):
        return x and {"soitto_s": x["soitto_s"], "katkoja": x["radio"], "puskuri_tyhjeni": x["tyhjeni"]}
    return {"syy": syy, "taso": taso, "selite": selite, "teko": teko, "yksin": tiivis(yksin), "yhdessa": tiivis(ryhma.get(k.tieto.tunnus)),
            "kaiuttimia": 1 + len(muut), "heratys_ms": heratys_ms, "profiili": y["profiili"], "koodekki": y["koodekki"], "bitpool": y["bitpool"],
            "signaali_db": y["signaali_db"], "linkin_laatu": y["linkin_laatu"], "bitpool_alin_enintaan": y["bitpool_alin_enintaan"], "laadun_pudotuksia": y["laadun_pudotuksia"]}
