"""🔍 LAITTEEN YKSILÖIVÄ TUNNUS LAITEHAKUUN. [Niko 16.12.2026: Shelly BLU H&T (MAC 7c:c6:b6:75:ad:fc) näkyi nimellä
«BTHome sensor ADFC» eikä löytynyt hausta]

Home Assistantin laiterekisterissä laitteella on `connections` ({("mac" | "bluetooth" | "zigbee", osoite)}) ja
`identifiers` ({(integraatio, tunniste)}). Tämä poimii niistä yhden ihmisen tunnistettavan osoitteen: MAC tai
Bluetooth-osoite ensin, sitten Zigbee-IEEE tai muu heksaosoite tunnisteista. Puhdas funktio, testattavissa ilman HA:ta.
🔴 Ei salaisuuksia: osoite on laitteen julkinen radio-osoite, joka näkyy myös HA:n laitesivulla.
"""
import hashlib
import re

_OSOITE = re.compile(r"^[0-9A-Fa-f]{2}([:\-]?[0-9A-Fa-f]{2}){5,7}$")


def normalisoi(osoite):
    """«7cc6b675adfc» / «7C-C6-B6-75-AD-FC» → «7C:C6:B6:75:AD:FC». Muu kuin 6 tai 8 tavun heksa → None."""
    s = str(osoite or "").strip()
    if not _OSOITE.match(s):
        return None
    heksa = re.sub(r"[:\-]", "", s).upper()
    return ":".join(heksa[i:i + 2] for i in range(0, len(heksa), 2))


def laitetunnus(connections, identifiers):
    """Yhteyksistä MAC/Bluetooth, sitten Zigbee; tunnisteista ensimmäinen heksaosoite. None, jos mitään ei löydy."""
    yhteydet = [tuple(x) for x in (connections or ()) if isinstance(x, (tuple, list)) and len(x) == 2]
    for laji in ("mac", "bluetooth", "zigbee"):
        for t, arvo in sorted(yhteydet):
            if t == laji and normalisoi(arvo):
                return normalisoi(arvo)
    for x in sorted(tuple(i) for i in (identifiers or ()) if isinstance(i, (tuple, list)) and len(i) >= 2):
        n = normalisoi(x[1])
        if n:
            return n
    return None


#: Kentät, joita alilaitteella (HA 2026.11+: Shellyn kanava) ei ole. 🔴 Jo yksi luku käy kutsupinon ja kaikki ladatut ohjelmat läpi varoitusta varten,
#: Raspberryllä kymmeniä millisekunteja silmukassa. Koko kodin kuvassa niitä oli tuhansia, ja Home Assistant seisoi 20–40 s (koti B 25.12.2026).
EI_ALILAITTEELLA = frozenset({"configuration_url", "connections", "entry_type", "hw_version", "manufacturer", "model", "model_id", "serial_number", "sw_version", "via_device_id"})


def laitekentta(laite, nimi):
    """Laiterekisterin kenttä, tai None ilman lukua, jos laite on alilaite eikä kenttää ole. Puhdas."""
    if laite is None or (nimi in EI_ALILAITTEELLA and getattr(laite, "parent_device_id", None)):
        return None
    return getattr(laite, nimi, None)


def emo_id(laite):
    """Emolaitteen tunnus: alilaitteella parent_device_id, muuten via_device_id. Puhdas."""
    return (getattr(laite, "parent_device_id", None) or laitekentta(laite, "via_device_id")) if laite is not None else None


#: Sendspin-soittimen client_id: 32 tavun julkinen avain, base64url ilman täytettä.
_SOITIN_ID = re.compile(r"[A-Za-z0-9_-]{43}")


def soitin_tunnus(tunnukset):
    """🔊 Ohjauspaneelin tunnistus Mediassa (Niko 28.12.2026): tiiviste soittimen client_id:stä. Paneelin sovellus laskee saman (SoitinSalaus.soitinTunnus),
    joten palvelin yhdistää paneelin ja soittimen arvaamatta nimestä. None, jos client_id:n muotoisia tunnuksia ei ole täsmälleen yksi. Puhdas."""
    osumat = {t for t in tunnukset or () if isinstance(t, str) and _SOITIN_ID.fullmatch(t)}
    return hashlib.sha256(("klevra-soitin:" + osumat.pop()).encode()).hexdigest()[:32] if len(osumat) == 1 else None


def ma_soittimen_tunnukset(hass, merkinta):
    """Music Assistantin soittimen oma tunnus ja sen protokollien tunnukset. Music Assistant ei ole yhteydessä → vain oma tunnus."""
    oma = [merkinta.unique_id]
    try:
        ma = hass.config_entries.async_get_entry(merkinta.config_entry_id) if merkinta.config_entry_id else None
        return oma + [p.protocol_id for p in getattr(ma.runtime_data.mass.players[merkinta.unique_id], "protocols", None) or []]
    except Exception:  # noqa: BLE001 — Music Assistant ei ole yhteydessä tai sen malli on toinen
        return oma


def nimi_oma(laite):
    """🏷️ Onko laitteelle annettu oma nimi Home Assistantissa (name_by_user)? None, jos laitetta ei ole. Puhdas.
    Palvelin ei ehdota Shelly Cloudin nimeä laitteelle, jonka käyttäjä on jo nimennyt HA:ssa (klevra-home, Shelly-nimet)."""
    if laite is None:
        return None
    return bool(str(getattr(laite, "name_by_user", None) or "").strip())


IOT_LUOKAT = frozenset({"local_push", "local_polling", "cloud_push", "cloud_polling", "assumed_state", "calculated"})


def iot_luokka(integraatio):
    """🌐 Integraation manifestin iot_class (Niko 18.12.2026: «ohjataanko laitetta paikallisesti vai pilven kautta»).
    `integraatio` = homeassistant.loader.Integration tai None. Vain tunnetut arvot; muuten None (palvelin ei arvaa)."""
    arvo = getattr(integraatio, "iot_class", None) if integraatio is not None else None
    return arvo if arvo in IOT_LUOKAT else None


def laitteen_alue_id(laite, hae_laite):
    """🏠 LAITTEEN ALUE, VARANA EMOLAITTEEN ALUE. [Niko 21.12.2026: Shelly 2PM Gen3:n lapsilaitteet Output 0/1 näkyivät
    «Ei huonetta», vaikka emolaite oli alueella MH 1]

    Alalaitteella (`via_device_id`) ei välttämättä ole omaa aluetta; HA:n käyttöliittymä näyttää silloin emon alueen.
    Oma alue voittaa aina. Emon alue otetaan vain, kun oma puuttuu, ja vain yksi taso ylös (ei silmukoita).
    `hae_laite(id)` palauttaa laiterekisterin merkinnän tai None. Puhdas funktio, testattavissa ilman HA:ta."""
    if laite is None:
        return None
    oma = getattr(laite, "area_id", None)
    if oma:
        return oma
    emon_id = emo_id(laite)
    if not emon_id or emon_id == getattr(laite, "id", None):
        return None
    emo = hae_laite(emon_id)
    return (getattr(emo, "area_id", None) or None) if emo is not None else None
