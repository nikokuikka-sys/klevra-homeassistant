"""💧 LK / Quandify CubicSecure Klevraan (Niko 17.12.2026, suunnitelma b: docs/selvitykset/cubicsecure.md repossa klevra-home).

Pilviyhteys hoituu yhteisön `ha-lksystems`-integraatiolla (domain `lksystems`, HACS-oletusvalikoima, MIT). Klevra EI kysele
pilveä itse: tämä sovitin lukee Home Assistantin tilat. CubicSecuren vuototila on tekstianturi («Leak State»), jota Paloturva,
ilmoitukset ja hälytin eivät tunnista vuotoanturiksi. Siksi siitä tehdään Klevran oma binary_sensor (luokka `moisture`).

Lähde `ha-lksystems` 1.1.0: unique_id `LkUid_leak.leakState_<laite>`, «ei vuotoa» -tilat `noleak` ja `forceopen` (tauko),
pienillä kirjaimilla verrattuna; muut arvot ovat hälytys. Venttiili `valve.*` (`LkUid_valve_<laite>`) kelpaa Paloturvan
vesiventtiiliksi sellaisenaan: sulku automaattisesti, avaus aina omistajan vahvistuksella (Paloturvan säännöt).

🔋 1.83.1 (Niko 17.12.2026, Home 1): CubicDetector (ha-lksystems PR #148) käyttää samaa vuototilan unique_id:tä, joten
vuoto tulee jo 1.83.0:ssa. Nimi tulee laitteen mallista («CubicDetector vuoto»). Detektorin paristo on ha-lksystemsissä vain
jännite (`LkUid_currentBattery_<laite>`, mV). Klevra tekee siitä paristoprosentin, jotta Huolto-valikon paristolista näkee sen.
Paristo 1 × CR123A (litium 3 V; Quandify CubicDetector Manual, support.quandify.com/en/articles/1971714): 3000 mV = 100 %,
2500 mV = 0 %, suoraan väliltä. Tuore paristo näyttää noin 2976 mV (ha-lksystems const.py).

Puhdas moduuli ilman Home Assistantia (`tests/test_cubicsecure.py`).
"""
LKSYSTEMS = "lksystems"
VUOTO_UID_ALKU = "LkUid_leak.leakState_"
EI_VUOTOA = frozenset({"noleak", "forceopen"})
EI_TIETOA = frozenset({"", "unknown", "unavailable", "none"})


def on_vuototila(platform, unique_id):
    """Onko rekisterin entiteetti ha-lksystemsin CubicSecure-vuototila."""
    return platform == LKSYSTEMS and str(unique_id or "").startswith(VUOTO_UID_ALKU)


def laite_tunnus(unique_id):
    return str(unique_id or "")[len(VUOTO_UID_ALKU):]


def vuoto(tila):
    """Vuototilan teksti → True (vuoto), False (ei vuotoa) tai None (ei tietoa)."""
    t = str(tila if tila is not None else "").strip().lower()
    if t in EI_TIETOA:
        return None
    return t not in EI_VUOTOA


# Vuodon arvoja ei ole vielä varmistettu (ei arvata): jokainen muu kuin «ei vuotoa» varoittaa kerran lokiin.
TUNNETUT_VUODOT = frozenset()


def tuntematon_vuototila(tila):
    """Ei-tyhjä arvo, jota emme tunne: tulkitaan vuodoksi (turvallisempi), mutta lokiin varoitus arvolistan korjaamiseksi.
    Ei tietoa (unavailable, unknown, tyhjä, None) EI ole vuoto eikä tuntematon: anturi on silloin unavailable (Home 1 17.12.2026),
    jottei lataus tai pilvikatko sulje vettä."""
    t = str(tila if tila is not None else "").strip().lower()
    return bool(t) and t not in EI_TIETOA and t not in EI_VUOTOA and t not in TUNNETUT_VUODOT


def tauolla(tila):
    return str(tila or "").strip().lower() == "forceopen"


DETEKTORI_MALLI = "cubic detector"
PARISTO_UID_ALKU = "LkUid_currentBattery_"
PARISTO_TAYSI_MV = 3000
PARISTO_TYHJA_MV = 2500


def on_detektori(malli):
    return str(malli or "").strip().lower() == DETEKTORI_MALLI


def vuoto_nimi(malli):
    return "CubicDetector vuoto" if on_detektori(malli) else "CubicSecure vuoto"


def on_paristojannite(platform, unique_id):
    """Onko rekisterin entiteetti ha-lksystemsin CubicDetectorin paristojännite (mV)."""
    return platform == LKSYSTEMS and str(unique_id or "").startswith(PARISTO_UID_ALKU)


def paristo_tunnus(unique_id):
    return str(unique_id or "")[len(PARISTO_UID_ALKU):]


def paristo_prosentti(mv):
    """Jännite millivoltteina → 0–100 % (CR123A) tai None (ei tietoa)."""
    try:
        v = float(mv)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    osuus = (v - PARISTO_TYHJA_MV) / (PARISTO_TAYSI_MV - PARISTO_TYHJA_MV)
    return int(round(max(0.0, min(1.0, osuus)) * 100))
