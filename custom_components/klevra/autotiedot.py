"""🚗 Polestar Home Assistantin kautta: Klevraan vain auton lataustiedot, ja vain nähtäväksi (Niko 1.1.2027).

Integraatio `polestar` tuo noin sata entiteettiä. Klevraan lähtee kuusi (`AVAIMET`): varaus, toimintamatka, lataustila, kaapeli, tavoite ja
matkamittari. Muut jäävät Home Assistantiin, eikä mitään auton entiteettiä ohjata Klevrasta.

Rekisteri- ja valmistenumero jäävät kotiin. Integraatio laittaa ne laitteen nimeen ja entiteettien tunnuksiin, joten ne vaihdetaan ennen
lähetystä: nimestä pois, tunnukseen laitteen satunnainen tunniste. Lisäyslomakkeessa auto valitaan merkillä «auto-1»."""
import re

ALUSTA = "polestar"
AVAIMET = frozenset({"battery_level", "range", "charging_status", "charger_connection", "target_soc", "odometer"})
SYY = "auto_vain_nahtavilla"
PEITE = "•••"
LOMAKE = "klevra_autolomake"
VIN = re.compile(r"(?<![A-Za-z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Za-z0-9])")
#: Lomakkeen kentät, joita ei kysytä: esittelytila ja hakuväli (integraation oletus 10 min säästää auton 12 voltin akkua).
EI_KYSYTA = frozenset({"demo", "update_interval"})
_REKISTERITUNNUS = re.compile(r"[0-9a-f]{32}")
#: Toiminnot, joissa auton kuusi tietoa saavat olla mukana: historian luku ja jaettavien laitteiden valinta.
LUKU = frozenset({"ha_historia", "anturi_historia", "jaa", "jaetut"})
_TUNNUS = re.compile(r"\b[a-z_]+\.[a-z0-9_]+\b|\b[0-9a-f]{32}\b")      # entiteetin tunnus tai sen rekisteritunnus


def _merkinnat(hass):
    try:
        return [e for e in hass.config_entries.async_entries(ALUSTA) if getattr(e, "domain", None) == ALUSTA]
    except Exception:  # noqa: BLE001 — testit ja käynnistys
        return []


def _rivi(hass, eid):
    try:
        from homeassistant.helpers import entity_registry

        rek, eid = entity_registry.async_get(hass), str(eid).strip().lower()
        r = rek.entities.get_entry(eid) if _REKISTERITUNNUS.fullmatch(eid) else rek.async_get(eid)
    except Exception:  # noqa: BLE001 — rekisteri puuttuu (testi)
        return None
    return r if r is not None and getattr(r, "platform", None) == ALUSTA else None


def on_auton(hass, eid) -> bool:
    """Kuuluuko entiteetti autolle."""
    return _rivi(hass, eid) is not None


def piilossa(hass, eid) -> bool:
    """Auton entiteetti, joka ei lähde Klevraan. Tunniste on «<valmistenumero>_<avain>»."""
    r = _rivi(hass, eid)
    if r is None:
        return False
    return not (str(eid).startswith("sensor.") and str(r.unique_id).partition("_")[2] in AVAIMET)


def koskee(hass, toiminto, arvo) -> bool:
    """Viittaako pyyntö (sisäkkäinen rakenne) auton entiteettiin, jota toiminto ei saa käyttää. Myös mallipohjan teksti."""
    if not _merkinnat(hass):
        return False
    return _koskee(hass, arvo, piilossa if toiminto in LUKU else on_auton)


def _koskee(hass, arvo, ehto):
    if isinstance(arvo, str):
        return any(ehto(hass, t) for t in _TUNNUS.findall(arvo.lower()))
    if isinstance(arvo, dict):
        return any(_koskee(hass, x, ehto) for kv in arvo.items() for x in kv)
    if isinstance(arvo, (list, tuple, set)):
        return any(_koskee(hass, x, ehto) for x in arvo)
    return False


def oikeat(hass, toiminto, tiedot):
    """Historian luku peitetyllä tunnuksella (sama, joka lähti Klevraan) → kodin oma tunnus. Muut toiminnot ennallaan."""
    if toiminto not in LUKU or not _merkinnat(hass):
        return tiedot
    from homeassistant.helpers import entity_registry

    korvaukset = peitto(hass)
    kartta = {peita(korvaukset, e.entity_id): e.entity_id for e in list(entity_registry.async_get(hass).entities.values())
              if e.platform == ALUSTA and not piilossa(hass, e.entity_id)}

    def vaihda(x):
        if isinstance(x, str):
            return kartta.get(x, x)
        if isinstance(x, dict):
            return {k: vaihda(v) for k, v in x.items()}
        return [vaihda(y) for y in x] if isinstance(x, (list, tuple)) else x
    return vaihda(tiedot)


def _slug(s):
    try:
        from homeassistant.util import slugify      # sama muunnos kuin entiteettien tunnuksissa (ä → a)

        return slugify(s)
    except ImportError:
        pass
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def _muut_tunnukset(hass, laitteet) -> set:
    """{(valmistenumeron loppu tai rekisterinumero, laitteen tunniste)} entiteettirekisteristä ja auton omasta rekisterinumerotiedosta."""
    from homeassistant.helpers import entity_registry

    ulos = set()
    for e in list(entity_registry.async_get(hass).entities.values()):
        if e.platform != ALUSTA:
            continue
        vin, _, avain = str(e.unique_id).partition("_")
        laite = laitteet.get(e.device_id) if e.device_id else None
        korvike = str(laite.id if laite is not None else e.id)[:8]
        if VIN.fullmatch(vin):
            ulos.add((vin[-6:], korvike))
        if avain == "registration_number":
            tila = getattr(hass.states.get(e.entity_id), "state", None)
            if tila not in (None, "", "unknown", "unavailable") and len(str(tila)) >= 3:
                ulos.add((str(tila).strip(), korvike))
    return ulos


def peitto(hass) -> list:
    """Korvaukset [(lauseke, teksti)] kaikille kodin Polestareille. Tyhjä, kun niitä ei ole."""
    merkinnat = _merkinnat(hass)
    if not merkinnat:
        return []
    from homeassistant.helpers import device_registry

    vinit = {str(v) for e in merkinnat for v in ((getattr(e, "data", None) or {}).get("vin"), getattr(e, "unique_id", None)) if v}
    ulos = []
    laitteet = device_registry.async_get(hass).devices
    for d in list(laitteet.values()):
        omat = {str(t[1]) for t in (getattr(d, "identifiers", None) or ()) if len(t) > 1 and t[0] == ALUSTA}
        if not omat:
            continue
        vinit |= omat
        m = re.search(r"\(([^()]+)\)\s*$", str(getattr(d, "name", "") or ""))
        for tunnus in {m.group(1).strip()} if m else ():
            ulos.append((re.compile(r"\s*\(%s\)" % re.escape(tunnus), re.I), ""))
            ulos.append((re.compile(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(_slug(tunnus))), str(d.id)[:8]))
            ulos.append((re.compile(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(tunnus), re.I), PEITE))
    # Tunnuksen alku voi olla eri kuin laitteen nimi: integraatio vaihtaa nimeen rekisterinumeron, mutta vanhat tunnukset säilyvät.
    for tunnus, korvike in sorted(_muut_tunnukset(hass, laitteet)):
        ulos.append((re.compile(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(_slug(tunnus))), korvike))
        ulos.append((re.compile(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(tunnus), re.I), PEITE))
    koko = []
    for v in vinit:
        koko.append((re.compile(r"\s*\(%s\)" % re.escape(v), re.I), ""))
        koko.append((re.compile(re.escape(v), re.I), PEITE))
    return koko + ulos      # koko valmistenumero ennen sen loppua


def peita(korvaukset, arvo):
    """Sama rakenne ilman rekisteri- ja valmistenumeroa."""
    if not korvaukset:
        return arvo
    if isinstance(arvo, str):
        for lauseke, teksti in korvaukset:
            arvo = lauseke.sub(teksti, arvo)
        return arvo
    if isinstance(arvo, dict):
        return {peita(korvaukset, k): peita(korvaukset, v) for k, v in arvo.items()}
    if isinstance(arvo, (list, tuple)):
        return [peita(korvaukset, x) for x in arvo]
    return arvo


def havainto(korvaukset, rivi):
    """Yksi lähtevä havainto. None, jos numeroita ei voitu peittää: silloin riviä ei lähetetä."""
    if not korvaukset:
        return None
    return {**peita(korvaukset, rivi), "laite_tunnus": None}


# ── Lisäyslomake ─────────────────────────────────────────────────────────────

def _vinit(arvo, loydetyt):
    if isinstance(arvo, str):
        loydetyt += [v for v in VIN.findall(arvo) if v not in loydetyt]
    elif isinstance(arvo, dict):
        for kv in arvo.items():
            for x in kv:
                _vinit(x, loydetyt)
    elif isinstance(arvo, (list, tuple)):
        for x in arvo:
            _vinit(x, loydetyt)
    return loydetyt


def lomake(hass, flow_id, ulos):
    """Lomakkeen vaihe sovellukselle: valmistenumerot merkeiksi «auto-1», ja vain tarpeelliset kentät."""
    vinit = _vinit(ulos, [])
    muisti = hass.data.setdefault(LOMAKE, {})
    if ulos.get("tyyppi") in ("create_entry", "abort"):
        muisti.pop(flow_id, None)
    elif vinit:
        muisti[flow_id] = {f"auto-{i}": v for i, v in enumerate(vinit, 1)}
    korvaukset = []
    for i, v in enumerate(vinit, 1):
        korvaukset += [(re.compile(r"\s*\(%s\)" % v), f" · {i}" if len(vinit) > 1 else ""), (re.compile(v), f"auto-{i}")]
    ulos = peita(korvaukset, ulos)
    if isinstance(ulos.get("kentat"), list):
        ulos["kentat"] = [k for k in ulos["kentat"] if not (isinstance(k, dict) and k.get("name") in EI_KYSYTA)]
    return ulos


def lomakkeen_syote(hass, flow_id, syote):
    """Sovelluksen valinta takaisin valmistenumeroksi."""
    kartta = (hass.data.get(LOMAKE) or {}).get(flow_id) or {}
    return {k: kartta.get(v, v) if isinstance(v, str) else v for k, v in syote.items()} if isinstance(syote, dict) else syote
