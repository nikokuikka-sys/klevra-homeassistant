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


def arvioi_teho(tila, nimellis_w, kirkkaus=None):
    """Hetkellinen teho: pois/ei tavoitettavissa = 0, päällä = nimellisteho, himmennetty valo kirkkauden suhteessa.

    🔴 Tuntematon tila (unavailable, unknown) on 0 W eikä nimellisteho: kulutusta ei keksitä laitteelle,
    josta ei tiedetä, onko se päällä.
    """
    w = kelpo_teho(nimellis_w)
    if w is None or str(tila) not in PAALLA_TILAT:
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
