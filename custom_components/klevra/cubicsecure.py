"""💧 LK / Quandify CubicSecure Klevraan (Niko 17.12.2026, suunnitelma b: docs/selvitykset/cubicsecure.md repossa klevra-home).

Pilviyhteys hoituu yhteisön `ha-lksystems`-integraatiolla (domain `lksystems`, HACS-oletusvalikoima, MIT). Klevra EI kysele
pilveä itse: tämä sovitin lukee Home Assistantin tilat. CubicSecuren vuototila on tekstianturi («Leak State»), jota Paloturva,
ilmoitukset ja hälytin eivät tunnista vuotoanturiksi. Siksi siitä tehdään Klevran oma binary_sensor (luokka `moisture`).

Lähde `ha-lksystems` 1.1.0: unique_id `LkUid_leak.leakState_<laite>`, «ei vuotoa» -tilat `noleak` ja `forceopen` (tauko),
pienillä kirjaimilla verrattuna; muut arvot ovat hälytys. Venttiili `valve.*` (`LkUid_valve_<laite>`) kelpaa Paloturvan
vesiventtiiliksi sellaisenaan: sulku automaattisesti, avaus aina omistajan vahvistuksella (Paloturvan säännöt).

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


def tauolla(tila):
    return str(tila or "").strip().lower() == "forceopen"
