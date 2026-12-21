"""🏷️ SHELLY-KANAVAN NIMI LAITTEEN OMASTA CONFIGISTA [Home 1 21.12.2026, Niko: kanavat nimetty Shelly-sovelluksessa, mutta HA:ssa «Output 0»].

HA:n shelly-integraatio luo Gen2+ -monikanavalaitteelle kanava-alalaitteet (via_device), joiden tunniste on (shelly, «<mac>-<avain>»), esim.
«…-switch:0». Kanavan nimi on laitteen omassa configissa (`config["switch:0"]["name"]`), joka luetaan paikallisesti: ei pilveä.
Puhtaat funktiot, testattavissa ilman HA:ta. 🔴 Palautetaan vain nimi; tunnisteita, MAC:ia tai osoitteita ei kirjata mihinkään.
"""
import re

_AVAIN = re.compile(r"^(switch|light|cover|input|rgb|rgbw|cct):\d{1,3}$")
MAKS_PITUUS = 40


def kanava_avain(identifiers):
    """Laiterekisterin identifiers → kanavan config-avain («switch:0») tai None. Vain shelly-integraation «<tunniste>-<avain>»."""
    for x in identifiers or ():
        if not isinstance(x, (tuple, list)) or len(x) != 2 or x[0] != "shelly":
            continue
        loppu = str(x[1]).rsplit("-", 1)
        if len(loppu) == 2 and _AVAIN.match(loppu[1]):
            return loppu[1]
    return None


def kanavan_nimi(config, avain):
    """Config + avain → (nimi, luettu). nimi: puhdistettu teksti tai None; luettu: configissa oli tämä kanava.
    Tyhjä tai puuttuva nimi → (None, True): laite tunnettiin, mutta kanavalla ei ole nimeä."""
    if not isinstance(config, dict) or not avain:
        return None, False
    kanava = config.get(avain)
    if not isinstance(kanava, dict):
        return None, False
    nimi = kanava.get("name")
    nimi = re.sub(r"\s+", " ", str(nimi)).strip()[:MAKS_PITUUS] if isinstance(nimi, str) else ""
    return (nimi or None), True


def emon_tunniste(identifiers):
    """🔗 Kanava-alalaitteen emon tunniste unique_id/identifiers-muodosta «<tunniste>-<avain>» (Home 1 21.12.2026: via_device puuttuu, mutta
    «<MAC>-switch:N» kertoo emon deterministisesti). Palauttaa «<tunniste>» tai None; vain shelly-integraatio. Ei MAC:ia lokiin."""
    for x in identifiers or ():
        if not isinstance(x, (tuple, list)) or len(x) != 2 or x[0] != "shelly":
            continue
        osat = str(x[1]).rsplit("-", 1)
        if len(osat) == 2 and osat[0] and _AVAIN.match(osat[1]):
            return osat[0]
    return None


def kanava_numero(avain):
    """«switch:1» → 1 (0-pohjainen, kuten laitteen config); muuten None."""
    if not avain or not _AVAIN.match(str(avain)):
        return None
    return int(str(avain).rsplit(":", 1)[1])
