"""🚗 Polestar Home Assistantin kautta: Klevraan vain auton lataustiedot, ja vain nähtäväksi (Niko 1.1.2027).

Integraatio `polestar` tuo noin sata entiteettiä. Klevraan lähtee kuusi (`AVAIMET`): varaus, toimintamatka, lataustila, kaapeli, tavoite ja
matkamittari. Muut jäävät Home Assistantiin, eikä mitään auton entiteettiä ohjata Klevrasta.

Rekisteri- ja valmistenumero jäävät kotiin. Integraatio laittaa ne laitteen nimeen ja entiteettien tunnuksiin, joten lähtevä tunnus ja nimi
muodostetaan aina itse (`lahteva`): `sensor.polestar_<laitteen 8 satunnaista merkkiä>_<avain>` ja «Polestar 2 varaus». Kodin omaa tunnusta ei
siivota, koska numero voi olla siinä missä tahansa kirjoitusasussa eikä sitä aina tiedetä. Lukemia ei muuteta. Lisäyslomakkeessa auto
valitaan merkillä «auto-1»."""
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


#: Lähtevän nimen loppuosa avaimen mukaan: nimi muodostetaan mallista ja tästä, ei koskaan Home Assistantin nimestä.
NIMET = {"battery_level": "varaus", "range": "toimintamatka", "charging_status": "lataustila", "charger_connection": "latauskaapeli",
         "target_soc": "lataustavoite", "odometer": "matkamittari"}
_MALLI = re.compile(r"Polestar\s?[0-9]{1,2}", re.I)
_ATTRIBUUTIT = ("unit_of_measurement", "device_class", "state_class")


def _laite(hass, rivi):
    try:
        from homeassistant.helpers import device_registry

        return device_registry.async_get(hass).async_get(rivi.device_id) if rivi.device_id else None
    except Exception:  # noqa: BLE001
        return None


def _malli(laite) -> str:
    """«Polestar 2» laitteen mallista tai nimen alusta. Muu teksti ei kelpaa: siinä voi olla rekisterinumero."""
    from .laitetunnus import laitekentta      # alilaitteella ei ole mallikenttää: luku vain turvallista reittiä

    try:
        malli = laitekentta(laite, "model") if laite is not None else None
    except Exception:  # noqa: BLE001
        malli = None
    for x in (malli, getattr(laite, "name", None)):
        m = _MALLI.search(str(x or ""))
        if m:
            return "Polestar " + re.sub(r"\D", "", m.group(0))
    return "Polestar"


def _merkki(rivi) -> str:
    """Kahdeksan merkkiä Home Assistantin arpomasta laitetunnisteesta (lopusta: alku on luontiaika, ja kaksi samalla kertaa lisättyä autoa saisi saman).
    Tunniste on satunnainen, joten siitä ei voi päätellä rekisteri- eikä valmistenumeroa."""
    return re.sub(r"[^a-z0-9]", "", str(rivi.device_id or rivi.id).lower())[-8:].rjust(8, "0")


def lahteva(hass, eid):
    """(tunnus, nimi, malli), jolla auton tieto lähtee Klevraan, tai None, jos entiteetti ei ole yksi kuudesta.
    🔴 Tunnus ja nimi MUODOSTETAAN itse: `sensor.polestar_<laitteen 8 merkkiä>_<avain>` ja «<malli> <tieto>». Home Assistantin omaa tunnusta tai nimeä ei
    siivota, koska rekisterinumero voi olla niissä missä tahansa kirjoitusasussa, eikä sitä aina tiedetä (tieto pois käytöstä tai ei saatavilla)."""
    r = _rivi(hass, eid)
    if r is None or piilossa(hass, eid):
        return None
    avain = str(r.unique_id).partition("_")[2]
    malli = _malli(_laite(hass, r))
    return f"sensor.polestar_{_merkki(r)}_{avain}", f"{malli} {NIMET[avain]}", malli


def _auton_rivit(hass):
    from homeassistant.helpers import entity_registry

    return [e for e in list(entity_registry.async_get(hass).entities.values()) if e.platform == ALUSTA]


def oikeat(hass, toiminto, tiedot):
    """Historian luku lähtevällä tunnuksella (sama, joka lähti Klevraan) → kodin oma tunnus. Muut toiminnot ennallaan."""
    if toiminto not in LUKU or not _merkinnat(hass):
        return tiedot
    kartta = {}
    for e in _auton_rivit(hass):
        t = lahteva(hass, e.entity_id)
        if t is not None:
            kartta[t[0]] = e.entity_id

    def vaihda(x):
        if isinstance(x, str):
            return kartta.get(x, x)
        if isinstance(x, dict):
            return {k: vaihda(v) for k, v in x.items()}
        return [vaihda(y) for y in x] if isinstance(x, (list, tuple)) else x
    return vaihda(tiedot)


AJOKIRJA_ASETA = "ajokirja_aseta"


def ajokirjan_mittari(hass, toiminto, tiedot):
    """🚗📒 Ajokirjan asetus Polestarille: palvelin tuntee auton matkamittarin vain lähtevällä (peitetyllä) tunnuksella, joten se muunnetaan tässä
    kodin omaksi tunnukseksi. Palauttaa (tiedot, rajaukseen tarkistettava).

    🔴 Vain toiminto `ajokirja_aseta`, vain kenttä `autot[].mittari` ja vain auton matkamittari (`odometer`): muu auton tieto ei kelpaa ajokirjaan.
    🔴 Muu rajaus säilyy: «tarkistettava» on sama pyyntö ilman MUUNNETTUJA mittarikenttiä, joten kodin oma tunnus suoraan pyynnössä, auton muu
       entiteetti mittarina tai auton entiteetti sijaintina hylätään edelleen (`koskee`).
    🔴 Kodin omaa tunnusta ei palauteta palvelimelle: tulos kulkee saman peiton läpi kuin kaikki muutkin (`peita`)."""
    autot = tiedot.get("autot") if isinstance(tiedot, dict) else None
    if toiminto != AJOKIRJA_ASETA or not isinstance(autot, list) or not _merkinnat(hass):
        return tiedot, tiedot
    kartta = {}
    for e in _auton_rivit(hass):
        if str(e.unique_id).partition("_")[2] == "odometer":
            t = lahteva(hass, e.entity_id)
            if t is not None:
                kartta[t[0]] = e.entity_id
    uudet, tarkistettavat = [], []
    for a in autot:
        if isinstance(a, dict) and isinstance(a.get("mittari"), str) and a["mittari"] in kartta:
            uudet.append({**a, "mittari": kartta[a["mittari"]]})
            tarkistettavat.append({k: v for k, v in a.items() if k != "mittari"})
        else:
            uudet.append(a)
            tarkistettavat.append(a)
    return {**tiedot, "autot": uudet}, {**tiedot, "autot": tarkistettavat}


def _rekisterinumerot(hass, laitteet) -> set:
    """Tiedossa olevat rekisterinumerot vapaata tekstiä varten: laitteen nimen sulkeista ja auton omasta tiedosta. Voi olla tyhjä: tunnukset ja nimet
    eivät nojaa tähän."""
    ulos = set()
    for d in laitteet:
        m = re.search(r"\(([^()]+)\)\s*$", str(getattr(d, "name", "") or ""))
        if m:
            ulos.add(m.group(1).strip())
    for e in _auton_rivit(hass):
        if str(e.unique_id).partition("_")[2] == "registration_number":
            tila = getattr(hass.states.get(e.entity_id), "state", None)
            if tila not in (None, "", "unknown", "unavailable"):
                ulos.add(str(tila).strip())
    # 🔴 Pelkkä numerosarja ei kelpaa hakuun: se osuisi lukemiin (matkamittari 123456). Tunnuksissa ja nimissä se on jo vaihdettu kokonaan.
    return {x for x in ulos if len(re.sub(r"[^A-Za-z0-9]", "", x)) >= 3 and re.search(r"[^\W\d_]", x)}


def peitto(hass) -> list:
    """Korvaukset [(lauseke, teksti)] kaikille kodin Polestareille. Tyhjä, kun niitä ei ole.
    Järjestys: 1) auton entiteettien tunnukset kokonaisina → lähtevä tunnus, 2) auton nimet kokonaisina → malli ja tieto, 3) valmistenumero,
    4) tiedossa oleva rekisterinumero missä tahansa kirjoitusasussa. Lukuja ei muuteta: mikään sääntö ei ole pelkkä numerosarja."""
    merkinnat = _merkinnat(hass)
    if not merkinnat:
        return []
    from homeassistant.helpers import device_registry

    vinit = {str(v) for e in merkinnat for v in ((getattr(e, "data", None) or {}).get("vin"), getattr(e, "unique_id", None)) if v}
    laitteet = []
    for d in list(device_registry.async_get(hass).devices.values()):
        omat = {str(t[1]) for t in (getattr(d, "identifiers", None) or ()) if len(t) > 1 and t[0] == ALUSTA}
        if omat:
            vinit |= omat
            laitteet.append(d)
    tunnukset, nimet = {}, {}
    for e in _auton_rivit(hass):
        t = lahteva(hass, e.entity_id)
        malli = t[2] if t else _malli(_laite(hass, e))
        tunnukset[e.entity_id] = t[0] if t else f"{e.entity_id.split('.')[0]}.polestar_{_merkki(e)}_piilotettu"
        tila = hass.states.get(e.entity_id)
        for n in (getattr(tila, "attributes", None) or {}).get("friendly_name"), getattr(e, "name", None):
            if isinstance(n, str) and len(n) >= 4:
                nimet[n] = t[1] if t else malli
    for d in laitteet:
        for n in (getattr(d, "name", None), getattr(d, "name_by_user", None)):
            if isinstance(n, str) and len(n) >= 4:
                nimet.setdefault(n, _malli(d))
    ulos = [(re.compile(r"(?<![a-z0-9_.])%s(?![a-z0-9_])" % re.escape(k)), v) for k, v in sorted(tunnukset.items(), key=lambda kv: -len(kv[0]))]
    ulos += [(re.compile(re.escape(k), re.I), v) for k, v in sorted(nimet.items(), key=lambda kv: -len(kv[0]))]
    for v in sorted(vinit):
        ulos.append((re.compile(r"\s*\(%s\)" % re.escape(v), re.I), ""))
        ulos.append((re.compile(re.escape(v), re.I), PEITE))
    for tunnus in sorted(_rekisterinumerot(hass, laitteet)):
        merkit = [re.escape(c) for c in tunnus if c.isalnum()]
        valit = r"[\s_\-]?".join(merkit)                       # XYZ-987, XYZ987, xyz_987 ja XYZ 987 ovat sama numero
        ulos.append((re.compile(r"\s*\(\s*%s\s*\)" % valit, re.I), ""))
        ulos.append((re.compile(r"(?<![^\W_])%s(?![^\W_])" % valit, re.I), PEITE))
    return ulos


def peita(korvaukset, arvo):
    """Sama rakenne ilman rekisteri- ja valmistenumeroa. Vain tekstit: luvut ja totuusarvot jäävät ennalleen."""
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


def teksti(hass, arvo) -> str:
    """Virheilmoitus tai muu vapaa teksti lokiin ja vastaukseen ilman auton numeroita. Jos peitto ei onnistu, tekstiä ei näytetä lainkaan."""
    try:
        return peita(peitto(hass), str(arvo))
    except Exception as e:  # noqa: BLE001
        return f"({type(e).__name__})"


def havainto(hass, korvaukset, eid, rivi):
    """Yksi lähtevä havainto: tunnus, nimi ja laitteen nimi muodostetaan itse, lukema lähtee sellaisenaan. None, jos peittoa ei saatu tai
    entiteetti ei ole yksi kuudesta: silloin riviä ei lähetetä."""
    if not korvaukset:
        return None
    t = lahteva(hass, eid)
    if t is None:
        return None
    tunnus, nimi, malli = t
    a = rivi.get("attribuutit") if isinstance(rivi.get("attribuutit"), dict) else {}
    ulos = peita(korvaukset, {k: v for k, v in rivi.items() if k not in ("entiteetti", "tila", "attribuutit")})
    ulos.update({"entiteetti": tunnus, "tila": rivi.get("tila"), "nimi": nimi, "laite_nimi": malli, "malli": malli, "valmistaja": "Polestar",
                 "laite_tunnus": None, "attribuutit": {**{k: a[k] for k in _ATTRIBUUTIT if k in a}, "friendly_name": nimi}})
    return ulos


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
