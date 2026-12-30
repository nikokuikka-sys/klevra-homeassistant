"""♨️ Lämpöpumpun tiedot etänä, Home Assistant -kerros (Niko 30.12.2026: «haetko myös vikatiedot Home Assistantista»). Säännöt: lampopumpputiedot.py.

Home Assistantin ViCare-integraatio hakee Viessmannilta koko ominaisuuslistan kerran minuutissa, mutta tekee antureiksi vain osan. Lista on sen
muistissa (PyViCaren välimuisti). Tämä lukee SEN, suodattaa tiukalla listalla ja palauttaa yhteenvedon.
🔴 VAIN LUKU, EI YHTÄÄN PILVIKUTSUA: luetaan vain muistissa jo oleva vastaus. Jos sitä ei ole (integraatio ei ole käynnissä, haku epäonnistui),
   vastaus on syy `ei_tuoretta_tietoa`, eikä hakua tehdä: Viessmannin raja on 1 450 kutsua/vrk ja integraatio käyttää niistä 1 440.
🔴 Nojaa toisen integraation sisäiseen rakenteeseen (`entry.runtime_data.devices[].api.service._cache`). Jos rakenne muuttuu, vastaus on
   `ei_tuettu`, ei virhe eikä arvaus. Mitään ei kirjoiteta, eikä integraation olioita muuteta.
🔴 Ulos ei mene sarjanumeroita, asennus- tai laitetunnuksia eikä tokeneita: lampopumpputiedot.yhteenveto poimii vain nimetyt kentät.
"""
from datetime import datetime, timezone

from . import lampopumpputiedot as L

VANHA_S = 15 * 60   # tätä vanhempi muistissa oleva vastaus kerrotaan vanhaksi (integraation oma haku on epäonnistunut)


def _laitteet(entry):
    """ViCare-merkinnän laitteet: [(malli, laitenumero, palvelu)]. Tuntematon rakenne → []."""
    ulos = []
    for d in getattr(getattr(entry, "runtime_data", None), "devices", None) or []:
        api, config = getattr(d, "api", None), getattr(d, "config", None)
        palvelu, kohde = getattr(api, "service", None), getattr(api, "accessor", None)
        if palvelu is None or kohde is None:
            continue
        try:
            malli = config.getModel()
        except Exception:  # noqa: BLE001  toisen integraation olio: mikä tahansa virhe = ei mallia
            malli = None
        ulos.append((malli, str(getattr(kohde, "device_id", "")), palvelu))
    return ulos


def _muistista(palvelu, laitenumero):
    """Muistissa oleva ominaisuuslista tälle laitteelle ja sen ikä sekunteina, tai (None, None). 🔴 Ei kutsu yhtään PyViCaren metodia, joka voisi hakea pilvestä."""
    muisti = getattr(palvelu, "_cache", None)
    lista = muisti.get("data") if isinstance(muisti, dict) else None
    if not isinstance(lista, list):
        return None, None
    merkki = f"/devices/{laitenumero}/"
    omat = [x for x in lista if isinstance(x, dict) and merkki in str(x.get("uri", ""))]
    aika = getattr(palvelu, "_cacheTime", None)
    ika = None
    if isinstance(aika, datetime):
        nyt = datetime.now(aika.tzinfo) if aika.tzinfo else datetime.now()
        ika = max(0, int((nyt - aika).total_seconds()))
    return omat, ika


def hae(hass):
    """→ {"pumput": [{…yhteenveto, ika_s, vanha}], "syy"?}. Pumppu = laite, jolla on kompressori (`heating.compressors.0`)."""
    try:
        merkinnat = list(hass.config_entries.async_entries("vicare"))
    except Exception:  # noqa: BLE001
        merkinnat = []
    if not merkinnat:
        return {"pumput": [], "syy": "ei_vicarea"}
    pumput, laitteita = [], 0
    for e in merkinnat:
        for malli, numero, palvelu in _laitteet(e):
            laitteita += 1
            lista, ika = _muistista(palvelu, numero)
            if not lista or not any(x.get("feature") == "heating.compressors.0" for x in lista):
                continue
            y = L.yhteenveto(lista, malli)
            y["ika_s"], y["vanha"] = ika, bool(ika is not None and ika > VANHA_S)
            pumput.append(y)
    if not pumput:
        return {"pumput": [], "syy": "ei_tuettu" if not laitteita else "ei_tuoretta_tietoa"}
    return {"pumput": pumput[:4], "haettu": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
