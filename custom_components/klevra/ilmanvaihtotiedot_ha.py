"""🌬 Ilmanvaihtokoneen tiedot etänä, Home Assistant -kerros (Niko 30.12.2026). Säännöt ja kentät: ilmanvaihtotiedot.py.

Home Assistantin vallox-integraatio hakee koneelta koko mittarilistan kerran minuutissa ja pitää sen muistissa (`entry.runtime_data.data`).
Tämä lukee SIITÄ nimetyt mittarit ja palauttaa koneen asetukset, tilan ja vikalistan.
🔴 VAIN LUKU, EI YHTÄÄN KUTSUA KONEELLE: luetaan vain muistissa jo oleva vastaus. Ei päivityspyyntöä, ei asiakasolion metodeja, ei palvelukutsua.
🔴 Kone ei vastaa (integraation viimeisin haku epäonnistui tai integraatio ei ole käynnissä) → `vastaa: false` ILMAN lukuja: muistissa
   oleva vanha vastaus ei ole tämän hetken tieto.
🔴 Nojaa toisen integraation sisäiseen rakenteeseen. Jos rakenne muuttuu, kone on `vastaa: false`, ei virhe eikä arvaus.
🔴 Ulos ei mene sarjanumeroa, osoitetta eikä UUID:ta: mittarilistasta luetaan vain ilmanvaihtotiedot.AVAIMET. `laite` on Home Assistantin oma
   laitetunniste (sama kuin muissa toiminnoissa), ja se haetaan merkinnän perusteella, ei koneen UUID:lla.
"""
from . import ilmanvaihtotiedot as I

KONEITA = 8


def _laite(hass, merkinta_id):
    """Merkinnän laitteen tunniste Home Assistantin laiterekisterissä tai None."""
    try:
        from homeassistant.helpers import device_registry

        laitteet = device_registry.async_entries_for_config_entry(device_registry.async_get(hass), merkinta_id)
    except Exception:  # noqa: BLE001  rekisteri ei ole käytettävissä: tiedot lähtevät ilman laitetunnistetta
        return None
    return str(laitteet[0].id) if len(laitteet) == 1 else None


def _muistista(merkinta):
    """Muistissa oleva mittarilista `{mittari: arvo}` tai None, jos viimeisin haku epäonnistui tai rakenne on tuntematon."""
    tila = getattr(getattr(merkinta, "state", None), "value", None)
    if tila is not None and tila != "loaded":
        return None                       # purettu tai uudelleen yrittävä merkintä: runtime_data voi olla edellisen latauksen jäänne
    k = getattr(merkinta, "runtime_data", None)
    data = getattr(k, "data", None)
    lue = getattr(data, "get", None)
    if k is None or getattr(k, "last_update_success", None) is not True or not callable(lue):
        return None
    try:
        return {avain: lue(avain) for avain in I.AVAIMET}
    except Exception:  # noqa: BLE001  toisen integraation olio
        return None


def hae(hass):
    """→ {"muoto": 1, "koneet": [{laite?, vastaa, …kentät}]}. Ei Valloxia → tyhjä lista."""
    try:
        merkinnat = [e for e in hass.config_entries.async_entries("vallox") if not getattr(e, "disabled_by", None)]
    except Exception:  # noqa: BLE001
        merkinnat = []
    koneet = []
    for e in merkinnat[:KONEITA]:
        laite = _laite(hass, getattr(e, "entry_id", None))
        arvot = _muistista(e)
        rivi = {"vastaa": False} if arvot is None else {**I.kone(arvot), "vastaa": True}
        koneet.append({**({"laite": laite} if laite else {}), **rivi})
    return {"muoto": I.MUOTO, "koneet": koneet}
