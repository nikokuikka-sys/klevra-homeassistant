"""🔘 Tilannepainikkeen toinen painallus (Niko 30.12.2026 klo 9.50: «kerran sammutti, sen jälkeen vain sytytti»). Puhdas osa, ajo: kytkinkohteet_ha.py.

Kun «Toinen painallus palauttaa» on valittu, painallus vaihtaa aina jotain näkyvää:
· tilanne ei ole voimassa → aja tilanne
· tilanne on voimassa → takaisin edelliseen tilaan
· tilanne on voimassa, mutta edellinen tila on sama kuin nykyinen, sitä ei tunneta tai se eroaa vain muutaman valon kirkkaudessa → sammuta tilanteen sytyttämät valot
🔴 Muisti poistuu vasta, kun palautus onnistui. Tilanteen omaa tilaa ei muisteta edelliseksi, ja vanha sellainen muisti ei palauta mitään."""
from __future__ import annotations

TILANNE, PALAUTUS, SAMMUTUS, EI_VASTANNUT, KOKEILU = "tilanne", "palautus", "sammutus", "ei_vastannut", "kokeilu"      # tuloksen `vaikutus`
KIRKKAUSVARA = 13                      # 0–255: valo pyöristää pyydetyn kirkkauden omiin portaisiinsa
VARIVARA = {"color_temp_kelvin": 150, "hs_color": 6, "xy_color": 0.03}
VARIT = {"color_temp": "color_temp_kelvin", "hs": "hs_color", "xy": "xy_color", "rgb": "rgb_color", "rgbw": "rgbw_color", "rgbww": "rgbww_color"}
SULJETTU = ("unavailable", "unknown")


def varitila(a):
    return str(getattr(a.get("color_mode"), "value", a.get("color_mode")))


def tilanteen_vari(a):
    """Home Assistantin tilanteen valon väri: ([nimi, arvo] tai None, tiedetäänkö se)."""
    n = VARIT.get(varitila(a)) or next((x for x in VARIT.values() if a.get(x) is not None), None)
    if n is None:
        return None, not any(a.get(x) is not None for x in ("color_temp", "color_name", "effect"))
    return ([n, a[n]], True) if a.get(n) is not None else (None, False)


def tavoitteet(sisalto, lajit, tilat=None):
    """Tilanteen sisältö → {laite: {tila, kirkkaus, vari, varma}}. `sisalto` = [(domain, palvelu, data)] tai [(palvelu, laite)], `tilat` = Home Assistantin tilanteen omat tilat.
    `varma` = kirkkaus tiedetään (None = tilanne ei määrää sitä). Skriptin kirkkautta ei tiedetä. Vaihto (`toggle`) ei kerro lopputilaa, joten laite jää pois."""
    ulos = {}
    for x in sisalto:
        p, data = (x[1], x[2]) if len(x) == 3 else (x[0], {"entity_id": x[1]})
        e = data["entity_id"]
        ulos.pop(e, None)                  # viimeinen toiminto voittaa
        if e.split(".", 1)[0] not in lajit or p not in ("turn_on", "turn_off", "set_percentage"):
            continue
        paalle = p == "turn_on" or p == "set_percentage" and bool(data.get("percentage"))
        t = {"tila": "on" if paalle else "off", "kirkkaus": None, "vari": None, "varma": len(x) == 3 or not paalle or not e.startswith("light.")}
        if paalle:
            k = data.get("brightness", round(data["brightness_pct"] * 2.55) if data.get("brightness_pct") is not None else None)
            oma = (tilat or {}).get(e)
            t["kirkkaus"] = k
            t["vari"] = next(([n, data[n]] for n in ("color_temp_kelvin", "hs_color", "xy_color", "rgb_color") if data.get(n) is not None), None)
            if oma is not None:
                a = getattr(oma, "attributes", {})
                t["kirkkaus"], (t["vari"], t["varma"]) = a.get("brightness"), tilanteen_vari(a)
        ulos[e] = t
    return ulos


def _lista(v):
    return list(v) if isinstance(v, (list, tuple)) else [v]


def vari_eri(nimi, a, b):
    a, b, vara = _lista(a), _lista(b), VARIVARA.get(nimi, 30)
    try:
        return len(a) != len(b) or any(abs(x - y) > vara for x, y in zip(a, b))
    except TypeError:
        return True


def kirkkaus_eri(a, b):
    return a is not None and b is not None and abs(a - b) > KIRKKAUSVARA


def toteutuu(t, s, tarkasti):
    """Onko laite tilanteen mukainen. `tarkasti` = myös kirkkaus ja väri."""
    if s.state != t["tila"]:
        return False
    if not tarkasti or t["tila"] == "off":
        return True
    if t["kirkkaus"] is not None and (s.attributes.get("brightness") is None or kirkkaus_eri(t["kirkkaus"], s.attributes.get("brightness"))):
        return False
    return t["varma"] and (t["vari"] is None or (s.attributes.get(t["vari"][0]) is not None and not vari_eri(t["vari"][0], t["vari"][1], s.attributes[t["vari"][0]])))


def voimassa(tav, tila, muisti, heti):
    """Onko tilanne voimassa. `tila(laite)` = State tai None. `muisti` = tämän painikkeen oma ajo tai None, `heti` = se ajettiin juuri eikä valojen tila ole vielä varma.
    Omassa ajossa riittää päällä tai pois: asukas on voinut himmentää, tai valo ei tue pyydettyä kirkkautta. Ilman muistia jokaisen pitää olla oikein päällä tai pois ja yli puolen palavista tilanteen kirkkaudessa ja värissä."""
    if muisti is not None and heti:
        return True
    nahdyt = [(e, t, s) for e, t in tav.items() if (s := tila(e)) is not None and s.state not in SULJETTU]
    if muisti is not None:
        nahdyt = [(e, t, s) for e, t, s in nahdyt if e not in (muisti.get("vaiti") or ()) or s.state == t["tila"]]       # valo ei totellut jo ajossa: muut ratkaisevat
        return bool(nahdyt) and all(toteutuu(t, s, False) for _e, t, s in nahdyt)
    if not any(t["tila"] == "on" for _e, t, _s in nahdyt) or not all(toteutuu(t, s, False) for _e, t, s in nahdyt):
        return False
    # 🔴 Yksi muualla himmennetty valo ei saa tehdä tilanteesta «ei voimassa» (Niko 30.12.2026): muuten painallus vain korjaa sen kirkkauden,
    # seuraava palauttaa sen, eikä mikään valo syty tai sammu. Valtaosan palavista pitää silti olla tilanteen kirkkaudessa: «Leffa 20 %» ajetaan, kun valot palavat täysillä.
    palavat = [(t, s) for _e, t, s in nahdyt if t["tila"] == "on"]
    return sum(toteutuu(t, s, True) for t, s in palavat) * 2 > len(palavat)


def eroaa(kuva, nyt):
    """Muuttaisiko palautus jotain näkyvää. Kumpikin on tilakuva {tila, kirkkaus, teho, vari}."""
    if kuva["tila"] != nyt["tila"]:
        return True
    if kuva["tila"] != "on":
        return False
    v, w = kuva.get("vari"), nyt.get("vari")
    return kirkkaus_eri(kuva.get("kirkkaus"), nyt.get("kirkkaus")) or (kuva.get("teho") or 0) != (nyt.get("teho") or 0) or bool(v and w and (v[0] != w[0] or vari_eri(v[0], v[1], w[1])))


def palautus_nakyy(kuvat, nyt, palavia):
    """Vaihtaisiko palautus jotain, minkä asukas huomaa: jokin laite syttyy tai sammuu, tai yli puolet tilanteen palavista valoista vaihtaa kirkkautta tai väriä.
    🔴 Muuten painallus sammuttaa tilanteen valot (Niko 30.12.2026): yhden valon kirkkauden palautus ei saa olla painalluksen ainoa tulos. `kuvat` ja `nyt` = [tilakuva] samassa järjestyksessä."""
    eri = [(k, n) for k, n in zip(kuvat, nyt) if eroaa(k, n)]
    return any(k["tila"] != n["tila"] for k, n in eri) or len(eri) * 2 > max(1, palavia)


def oma_tila(tav, kuvat):
    """Tila ennen ajoa oli jo tilanteen oma: sitä ei muisteta edelliseksi."""
    return bool(kuvat) and all((t := tav.get(k["id"])) is not None and t["varma"] and k["tila"] == t["tila"] and not (k["tila"] == "on" and (
        kirkkaus_eri(t["kirkkaus"], k.get("kirkkaus")) or t["vari"] is not None)) for k in kuvat)
