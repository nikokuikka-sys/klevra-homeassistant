"""Arvioidun tehon ja energian laskenta (1.16.0, Niko 14.12.2026).

«Jokaisella laitteella, jos siinä ei ole energiamittausta, voisi määritellä esimerkiksi valaisimen tehon,
jolloin se pystyisi laskemaan kulutuksen päälläoloajasta.»

Puhtaat funktiot ilman Home Assistantia, jotta ne voi testata (`tests/test_laskenta.py`).
"""

# 1.37.0 (Niko 15.12.2026 «television ja muut laitteet … käyntiajan mukaan»): televisio ja soitin myös tauolla ja puskuroidessa
# (ruutu päällä), imuri siivotessa ja palatessa, varaaja lämmitystiloissa. Valmiustila (standby, idle) ei ole päällä.
PAALLA_TILAT = frozenset({"on", "heat", "cool", "heat_cool", "auto", "dry", "fan_only", "playing", "open", "opening",
                          "paused", "buffering", "cleaning", "returning",
                          "eco", "electric", "performance", "high_demand", "heat_pump", "gas"})
TEHO_MAX_W = 20000.0


def kelpo_teho(arvo):
    """Käyttäjän antama teho wateissa: 0 < W ≤ 20 000, muuten None (rivi poistetaan)."""
    try:
        w = float(arvo)
    except (TypeError, ValueError):
        return None
    if w != w or w <= 0 or w > TEHO_MAX_W:  # NaN, nolla, negatiivinen tai mahdoton
        return None
    return round(w, 1)


# 🔌 1.63.0 (Niko 16.12.2026: «Elisa Viihteen osiossa voisi syöttää erikseen television ja Elisa Viihteen tehon»): laitteen
# päälläoloa seuraavat nimetyt lisäkuormat, esim. media_player.elisa_viihde → «Televisio» 155 W. Kullekin oma arvioanturi.
LIITETYT_MAX = 4
LIITETTY_NIMI_MAX = 40


def kelpo_liitetyt(arvo):
    """[{nimi, teho_w}] ≤ 4: nimi 1–40 merkkiä ilman ohjausmerkkejä, nimet yksilöllisiä, teho kuten `kelpo_teho`.
    Tyhjä lista on kelvollinen (poistaa liitetyt). Kelvoton syöte → None (virhe, ei hiljaista poistoa)."""
    if not isinstance(arvo, (list, tuple)) or len(arvo) > LIITETYT_MAX:
        return None
    ulos, nahty = [], set()
    for r in arvo:
        if not isinstance(r, dict):
            return None
        nimi = str(r.get("nimi") or "").strip()
        w = kelpo_teho(r.get("teho_w"))
        if not nimi or len(nimi) > LIITETTY_NIMI_MAX or any(ord(c) < 32 for c in nimi) or w is None:
            return None
        if nimi.lower() in nahty:
            return None
        nahty.add(nimi.lower())
        ulos.append({"nimi": nimi, "teho_w": w})
    return ulos


def liitetty_tunnus(nimi):
    """Anturin pysyvä tunnisteen osa nimestä: pienet kirjaimet, ä→a, ö→o, muut merkit alaviivaksi."""
    import re

    s = str(nimi).lower().replace("ä", "a").replace("ö", "o").replace("å", "a")
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:40] or "kuorma"


# 📺 Mediasoittimen «idle» = laite päällä, mutta mikään ei toista (Elisa Viihde valikossa, TV auki). Palvelin pitää sitä
# päällä-tilana (alykoti.js: vain off/standby ovat pois), joten arviokin laskee sen [korjausehdotus #406, Niko 16.12.2026:
# «miksi Elisa Viihteen kulutus ei näy»]. Muilla domaineilla idle ei ole päällä (esim. imuri telakassa).
MEDIA_PAALLA = frozenset({"idle"})


def arvioi_teho(tila, nimellis_w, kirkkaus=None, domain=None):
    """Hetkellinen teho: pois/ei tavoitettavissa = 0, päällä = nimellisteho, himmennetty valo kirkkauden suhteessa.

    🔴 Tuntematon tila (unavailable, unknown) on 0 W eikä nimellisteho: kulutusta ei keksitä laitteelle,
    josta ei tiedetä, onko se päällä.
    """
    w = kelpo_teho(nimellis_w)
    paalla = str(tila) in PAALLA_TILAT or (domain == "media_player" and str(tila) in MEDIA_PAALLA)
    if w is None or not paalla:
        return 0.0
    if kirkkaus is not None:
        try:
            k = float(kirkkaus)
        except (TypeError, ValueError):
            k = None
        if k is not None and 0 <= k <= 255:
            return round(w * k / 255.0, 2)
    return w


def kertyma_kwh(teho_w, sekunnit):
    """Energia kWh tehosta ja ajasta. Negatiivinen tai yli vuorokauden väli (kello hyppäsi) = 0."""
    try:
        s = float(sekunnit)
        w = float(teho_w)
    except (TypeError, ValueError):
        return 0.0
    if s <= 0 or s > 86400 or w <= 0:
        return 0.0
    return w * s / 3_600_000.0
