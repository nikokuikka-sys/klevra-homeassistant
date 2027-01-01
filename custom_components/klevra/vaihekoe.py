"""🔌 OHJATTU KOE «TUNNISTA VAIHE» (1.1.2027). Käyttäjä valitsee laitteen ja painaa; laite kytketään neljä kertaa hetkeksi päälle ja pois,
ja päämittarin vaiheista nähdään, minkä vaiheen lukema muuttuu joka kerta.

🔴 Rajat:
  · vain käyttäjän painalluksesta (palvelin jonottaa tehtävän vain omistajan pyynnöstä), yksi koe kerrallaan;
  · vain kytkin, valo tai apukytkin (`SALLITUT_ALUEET`), ei koskaan lämmitys, lämpöpumppu, lämminvesivaraaja, kylmälaite, pumppu, lääkintälaite,
    turvalaite, verkkolaite eikä auton laturi (`esto`); palvelin tarkistaa saman ja tietää lisäksi käyttäjän omat merkinnät;
  · kesto- ja kertaraja (`KERTOJA`, `KESTO_MAX_S`); keskeytys heti;
  · laite palautetaan alkutilaansa aina: lopussa, keskeytyksessä, virheessä ja aikarajalla. Alkutila kirjataan levylle ennen ensimmäistä kytkentää,
    joten laite palautetaan myös, jos Home Assistant tai lisäosa käynnistyy uudelleen kesken kokeen (`vaihekoe_ha.palauta_kesken`);
  · jos joku muu käyttää laitetta kesken kokeen, koe loppuu heti eikä laitteeseen kosketa enää: käyttäjän valinta voittaa;
  · kokeen tulos on enintään «todennakoinen». «Varma» vaatii, että laite kytkeytyy itse toisena päivänä ja tulos pysyy samana.

Tämä tiedosto on puhdas: kello, uni, laitteen ohjaus ja mittarin luku annetaan funktioina (testit `tests/test_vaihekoe.py`)."""
from __future__ import annotations

import re

from . import vaihetunnistus as V

KERTOJA = 4                 # päälle–pois-kierroksia
JAKSO_S = 20                # yhden tilan kesto
POHJA_S = 30                # rauhallinen jakso ennen ensimmäistä kytkentää (kohinan mittaus)
LOPPU_S = 20                # viimeisen kytkennän jälkeen
KESTO_S = POHJA_S + 2 * KERTOJA * JAKSO_S + LOPPU_S
KESTO_MAX_S = KESTO_S + 60  # ehdoton yläraja: tämän jälkeen laite palautetaan joka tapauksessa
SALLITUT_ALUEET = ("switch", "light", "input_boolean")
LOPULLISET = ("valmis", "keskeytetty", "epaonnistui")

_ESTOT = (
    ("lampopumppu", r"l[aä]mp[oö]pump|ilmal[aä]mp|maal[aä]mp|heat.?pump|\bilp\b|\bvilp\b|\bmlp\b"),
    ("varaaja", r"varaaja|l[aä]mminvesi|k[aä]ytt[oö]vesi|boiler|water.?heater"),
    ("kylmalaite", r"pakast|j[aä][aä]kaap|kylm[aä]|freezer|fridge|refriger"),
    ("pumppu", r"pumppu|kaivo|pump\b|sump"),
    ("laakinta", r"l[aä][aä]k|cpap|happi|hengity|dialyy|medic|oxygen"),
    ("turva", r"h[aä]lyt|palo|sireeni|lukko|kamera|turva|alarm|siren|lock|camera|smoke"),
    ("verkko", r"reitit|router|modeem|modem|verkko|wifi|wlan|kytkin.?verkko|nas\b|palvelin|server|home.?assistant"),
    ("laturi", r"laturi|lataus|charger|wallbox|\bev\b"),
    ("lammitys", r"l[aä]mmit|patteri|lattial|kiuas|sauna|termostaat|heater|heating|radiator"),
)


def esto(entity_id: str, nimi: str = "", laiteluokka: str = "") -> str | None:
    """Miksi laitteelle ei tehdä koetta, tai None. Tunniste, nimi ja laiteluokka tutkitaan; epäselvä alue → 'ei_ohjattava'."""
    alue = str(entity_id or "").split(".")[0]
    if alue not in SALLITUT_ALUEET:
        return {"climate": "lammitys", "water_heater": "varaaja", "lock": "turva", "alarm_control_panel": "turva", "camera": "turva"}.get(alue, "ei_ohjattava")
    teksti = f"{entity_id} {nimi} {laiteluokka}".lower().replace("_", " ")
    for syy, kuvio in _ESTOT:
        if re.search(kuvio, teksti):
            return syy
    return None


def hetket() -> list:
    """Kytkentöjen hetket kokeen alusta (s) ja suunta suhteessa alkutilaan: [(t, vaihto)], vaihto +1 = alkutilasta poispäin, −1 = takaisin."""
    return [(POHJA_S + i * JAKSO_S, 1 if i % 2 == 0 else -1) for i in range(2 * KERTOJA)]


def analysoi(naytteet, alussa_paalla: bool, suure: str = "virta", akku=None, tuotanto: bool = False) -> dict:
    """Kokeen näytteet [{t (s kokeen alusta), p: [L1, L2, L3] (W)}] → {ryhma, vaiheet, varmuus, osumia, kertoja, portaat}.
    Kohina mitataan pohjajaksosta (ennen ensimmäistä kytkentää), koska kytkennät ovat 20 s välein ja tavallinen tyhjä ikkuna osuisi viereiseen kytkentään."""
    tyhja = {"ryhma": "ei_tiedeta", "vaiheet": [], "varmuus": None, "osumia": 0, "kertoja": KERTOJA, "portaat": []}
    if suure == "virta" and (tuotanto or akku):
        return {**tyhja, "syy": "virta_ja_tuotanto"}
    if akku == "tuntematon":
        return {**tyhja, "syy": "akku_peittaa"}

    def med(a, b, k):
        v = [x["p"][k] for x in naytteet if a <= x["t"] <= b]
        return V._med(v) if len(v) >= 3 else None

    pohjat = [[med(a, a + 7, k) for k in range(3)] for a in (1, 8, 15, 22)]
    if any(x is None for p in pohjat for x in p):
        return {**tyhja, "syy": "liian_vahan_naytteita"}
    s = [max(V.RAJAT["lattia_w"], 1.3 * max(abs(pohjat[i + 1][k] - pohjat[i][k]) for i in range(3))) for k in range(3)]
    lista, portaat, osumat = [], [], {}
    for n, (h, vaihto) in enumerate(hetket()):
        ennen, jalkeen = [med(h - 14, h - 3, k) for k in range(3)], [med(h + 6, h + 17, k) for k in range(3)]
        if any(x is None for x in ennen + jalkeen):
            continue
        d = [jalkeen[k] - ennen[k] for k in range(3)]
        suunta = vaihto * (-1 if alussa_paalla else 1)
        ll = V.uskottavuus({"d": d, "s": s}, suunta, None, suure, akku)
        lista.append({"ll": ll, "paiva": 0, "t": h})
        if vaihto == 1:
            portaat.append({"kerta": n // 2 + 1, "muutos_a": [round(suunta * x / V.SAHKO_V, 1) for x in d]})
        j = V._jarjesta(ll)
        if j[0][0] != "ei_nay" and j[0][1] - j[1][1] >= V.RAJAT["tuki_nat"]:
            osumat.setdefault(j[0][0], set()).add(n // 2)
    tila = V._tulkitse(lista)   # sama päivä: enintään «todennakoinen»
    if tila["selitys"] is None:
        return {**tyhja, "portaat": portaat}
    sel = tila["selitys"]
    return {"ryhma": sel, "vaiheet": [i + 1 for i, e in enumerate(V.SELITYKSET[sel]) if e > 0], "varmuus": "todennakoinen",
            "osumia": len(osumat.get(sel, ())), "kertoja": KERTOJA, "portaat": portaat}


async def aja(tila: dict, *, lue_tila, aseta, lue_vaiheet, nuku, kello, kirjaa_alkutila, poista_alkutila, suure="virta", akku=None, tuotanto=False) -> dict:
    """Koko koe. `tila` on jaettu sanakirja, jota tilakysely lukee ja keskeytys muuttaa (`tila["keskeyta"] = True`).
    `lue_tila()` → 'on' | 'off' | muu, `aseta(paalla: bool)` kytkee laitteen, `lue_vaiheet()` → [L1, L2, L3] watteina tai None, `nuku(s)`, `kello()` sekunteina.
    `kirjaa_alkutila(paalla)` tallentaa alkutilan ennen ensimmäistä kytkentää ja `poista_alkutila()` poistaa sen, kun laite on palautettu."""
    alku = kello()
    tila.update({"tila": "kaynnissa", "kerta": 0, "kertoja": KERTOJA, "portaat": [], "tulos": None, "palautettu": None, "syy": None, "kesto_s": KESTO_S})
    alkutila = lue_tila()
    if alkutila not in ("on", "off"):
        tila.update({"tila": "epaonnistui", "syy": "laite_ei_vastannut", "palautettu": True})
        return tila
    alussa_paalla = alkutila == "on"
    odotettu, koskettu, naytteet, syy = alkutila, False, [], None
    jono = hetket()
    try:
        while True:
            t = kello() - alku
            if tila.get("keskeyta"):
                syy = "kayttaja"
                break
            if t > KESTO_MAX_S:
                syy = "aikaraja"
                break
            nyt = lue_tila()
            if nyt != odotettu:
                syy = "laitetta_kaytettiin" if nyt in ("on", "off") else "laite_ei_vastannut"
                break
            p = lue_vaiheet()
            if p is not None:
                naytteet.append({"t": t, "p": list(p)})
            if jono and t >= jono[0][0]:
                _, vaihto = jono.pop(0)
                if not koskettu:
                    await kirjaa_alkutila(alussa_paalla)   # ennen ensimmäistä kytkentää: uudelleenkäynnistys palauttaa tämän
                    koskettu = True
                paalle = alussa_paalla != (vaihto == 1)
                await aseta(paalle)
                odotettu = "on" if paalle else "off"
                tila["kerta"] = min(KERTOJA, (2 * KERTOJA - len(jono) + 1) // 2)
            elif not jono and t >= KESTO_S:
                break
            await nuku(1)
    except Exception:  # noqa: BLE001 – laite palautetaan alla, syy kerrotaan
        syy = syy or "virhe"
    # Palautus alkutilaan. Jos joku muu käytti laitetta, siihen ei kosketa: käyttäjän valinta voittaa.
    palautettu = True
    if koskettu and syy != "laitetta_kaytettiin":
        try:
            if lue_tila() != alkutila:
                await aseta(alussa_paalla)
            palautettu = lue_tila() == alkutila
        except Exception:  # noqa: BLE001
            palautettu = False
    elif syy == "laitetta_kaytettiin":
        palautettu = lue_tila() == alkutila
    if koskettu and (palautettu or syy == "laitetta_kaytettiin"):
        await poista_alkutila()
    tila["palautettu"] = palautettu
    if syy:
        tila.update({"tila": "keskeytetty" if syy == "kayttaja" else "epaonnistui", "syy": syy})
        return tila
    tulos = analysoi(naytteet, alussa_paalla, suure, akku, tuotanto)
    tila.update({"tila": "valmis", "portaat": tulos.pop("portaat"), "tulos": tulos, "kerta": KERTOJA})
    return tila
