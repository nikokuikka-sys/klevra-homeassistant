"""🔬 Shelly-analyysi (HALLINTA N, Home 1 antaa; Niko 20.12.2026 klo 18.31: «Analysoi» lukee myös HA:n puolen).

Puhdas moduuli (ei Home Assistant -tuontia): HA:n historia, lokirivit ja paikallinen diagnoosi → luokitellut löydökset.
VAIN LUKU. 🔴 Ei MAC-, IP-, SSID- eikä BSSID-tietoa tulokseen: lokirivit luokitellaan ja lasketaan, raakatekstiä ei palauteta.
Kellonajat ovat UTC-aikaleimoja (iOS muuntaa paikalliseksi). Kaikki kynnykset ovat arvauksia (⚠️ TARKISTETTAVAT), paitsi signaalin
rajat −67 (huomio) ja −70 (heikko) dBm (Home 1 24.12.2026).
Fail-closed: jos lähde ei ole luettavissa, löydös kertoo sen (`*_ei_luettavissa`); tyhjä lähde ei ole «ei katkoja»."""
from __future__ import annotations

import ipaddress
import re
import secrets
from datetime import datetime, timedelta, timezone

from .shellydiagnoosi import HUOM, INFO, OK, RAJA_HUOMIO_DBM, RAJA_SIGNAALI_DBM, VIKA

HISTORIA_PV = 7
MAKS_KELLONAJAT = 10
YHTEYS_RAJA_MIN = 10          # ⚠️ arvaus: katko ja heikko signaali «osuvat yhteen», kun ne ovat ≤ 10 min toisistaan
MIN_KATKOJA_YHTEYTEEN = 2     # ⚠️ arvaus: yksittäinen katko ei riitä väitteeseen
MIN_KATKOJA_TOISTUVA = 3      # ⚠️ arvaus: toistuvat katkot
MAKS_LOKIRIVEJA = 5000

# löydökset
KATKOJA = "katkoja_historiassa"
EI_KATKOJA = "ei_katkoja_historiassa"
HISTORIA_EI_LUETTAVISSA = "historia_ei_luettavissa"
RSSI_HISTORIA = "rssi_historia"
RSSI_SENSORI_POIS = "rssi_sensori_pois"
RSSI_SENSORIA_EI_LOYDY = "rssi_sensoria_ei_loydy"
LOKI_EI_LUETTAVISSA = "loki_ei_luettavissa"
LOKI_VIRHEITA = "loki_virheita"
KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN = "katkot_osuvat_heikkoon_signaaliin"
LAITE_KAYNNISTYY_UUDELLEEN = "laite_kaynnistyy_uudelleen"
PILVI_IRTOAA_LAHIVERKKO_TOIMII = "pilvi_irtoaa_lahiverkko_toimii"

EPAVARMAT = ("unavailable", "unknown")

# lokirivin luokka → mallit (englanninkielinen HA/aioshelly-teksti, pienillä kirjaimilla). Raakaa riviä ei palauteta.
LOKILUOKAT = (
    ("aikakatkaisu", re.compile(r"timed? ?out|timeout")),
    ("yhteys_katkesi", re.compile(r"connection (reset|refused|lost|closed)|disconnected|unreachable|no route|cannot connect|clientconnector|client error")),
    ("kutsu_epaonnistui", re.compile(r"rpc call|devicerpcerror|invalid response|call failed")),
    ("tunnistautuminen", re.compile(r"auth|unauthorized|forbidden|password")),
    ("ohjelmisto", re.compile(r"firmware|update (failed|error)|ota")),
)
SHELLY_RIVI = re.compile(r"shelly|aioshelly", re.I)
TASO_RIVI = re.compile(r"\b(warning|error|critical)\b", re.I)


MAKS_AJOJA = 4                # muistissa pidettävät ajot (kirjaimet); vanhin pois
AJO_MUOTO = re.compile(r"^[0-9a-f]{8}$")


def kirjain(n: int) -> str:
    """0 → A, 25 → Z, 26 → AA."""
    return (kirjain(n // 26 - 1) if n >= 26 else "") + chr(ord("A") + n % 26)


def ryhma(muisti: dict, arvo) -> str | None:
    """Sama arvo → sama kirjain saman ajon ajan. Arvoa (osoite, verkon nimi) ei palauteta."""
    s = str(arvo or "").strip()
    if not s:
        return None
    if s not in muisti:
        muisti[s] = kirjain(len(muisti))
    return muisti[s]


def alue(ip, adapterit) -> str | None:
    """Onko laite samassa osoitealueessa kuin jokin HA-koneen verkko: «sama» | «eri» | None (ei tiedetä). `adapterit` = [(osoite, etuliite)]."""
    try:
        a = ipaddress.ip_address(str(ip))
    except ValueError:
        return None
    verkot = []
    for osoite, etuliite in adapterit or []:
        try:
            verkot.append(ipaddress.ip_network(f"{osoite}/{int(etuliite)}", strict=False))
        except (ValueError, TypeError):
            continue
    if not verkot:
        return None
    return "sama" if any(a.version == v.version and a in v for v in verkot) else "eri"


def verkko(ajot: dict, ajo: str, wifi, adapterit) -> dict | None:
    """(ajot, ajon tunnus, (bssid, verkon nimi, ip) | None, HA:n verkot) → {lahetin, nimi, alue}. Kirjain = lähetin, ei tukiasema."""
    if not wifi or not AJO_MUOTO.match(ajo or ""):
        return None
    if ajo not in ajot:
        while len(ajot) >= MAKS_AJOJA:
            ajot.pop(next(iter(ajot)))
        # `sarja` on satunnainen: jos lisäosa käynnistyy kesken ajon, sama kirjain voisi tarkoittaa eri lähetintä, ja vaihtunut tunnus paljastaa sen.
        ajot[ajo] = {"lahetin": {}, "nimi": {}, "sarja": secrets.token_hex(4)}
    bssid, nimi, ip = wifi
    return {"lahetin": ryhma(ajot[ajo]["lahetin"], str(bssid or "").lower()), "nimi": ryhma(ajot[ajo]["nimi"], nimi), "alue": alue(ip, adapterit),
            "sarja": ajot[ajo]["sarja"]}


def itsekorjaukset(vastaus) -> dict | None:
    """KVS.Get «klevra_vahti» → {maara}. Puuttuu tai epäkelpo → None (ei «nolla»)."""
    arvo = vastaus.get("value") if isinstance(vastaus, dict) else None
    try:
        n = int(arvo)
    except (TypeError, ValueError):
        return None
    return {"maara": n} if 0 <= n < 100000 else None


def _utc(x) -> datetime | None:
    if isinstance(x, datetime):
        return x if x.tzinfo else x.replace(tzinfo=timezone.utc)
    return None


def _parit(lista):
    """Vain kelvolliset (aika, tila) -parit; muu ohitetaan (rakenne voi olla epäkelpo)."""
    if not isinstance(lista, (list, tuple)):
        return []
    return [(r[0], r[1]) for r in lista if isinstance(r, (list, tuple)) and len(r) == 2]


def katkot(tilat, alku, loppu):
    """[(aika, tila)] aikajärjestyksessä → {maara, pisin_s, yhteensa_s, jaksot: [{alku, kesto_s}], kellonajat: [ISO UTC]}.

    Jakso alkaa tilasta unavailable/unknown ja päättyy seuraavaan kelvolliseen tilaan (tai `loppu`:un). Alkua edeltävä katko lasketaan alusta.
    Epäkelvot rivit ohitetaan; tyhjä lista → ei jaksoja (kutsuja päättää, onko lähde luettu)."""
    rivit = sorted(((_utc(t), str(s)) for t, s in _parit(tilat) if _utc(t) is not None), key=lambda r: r[0])
    jaksot, auki = [], None
    for t, s in rivit:
        t = max(t, alku)
        if s in EPAVARMAT:
            if auki is None:
                auki = t
        elif auki is not None:
            jaksot.append((auki, t))
            auki = None
    if auki is not None:
        jaksot.append((auki, loppu))
    jaksot = [(a, min(b, loppu)) for a, b in jaksot if a < loppu and b > a]
    kestot = [int((b - a).total_seconds()) for a, b in jaksot]
    return {"maara": len(jaksot), "pisin_s": max(kestot, default=0), "yhteensa_s": sum(kestot),
            "jaksot": [{"alku": a.isoformat(), "kesto_s": k, **({"auki": True} if a == auki else {})}
                       for i, ((a, _), k) in enumerate(zip(jaksot, kestot))][-MAKS_KELLONAJAT:],
            "_alut": [a for a, _ in jaksot]}


def historiarivit(rivit) -> list:
    """Tallentimen rivit → [(aika, tila)]. Tiiviissä vastauksessa (minimal_response) vain ensimmäinen rivi on State-olio,
    muut ovat sanakirjoja {"state", "last_changed": ISO-teksti}. Lukukelvoton aika → None (rivi ohitetaan myöhemmin)."""
    ulos = []
    for s in rivit or []:
        if isinstance(s, dict):
            try:
                aika = datetime.fromisoformat(str(s.get("last_changed")))
            except ValueError:
                aika = None
            ulos.append((aika, s.get("state")))
        else:
            ulos.append((getattr(s, "last_changed", None), getattr(s, "state", None)))
    return ulos


def laite_tilat(raaka):
    """{entiteetti: [(aika, tila)]} → laitteen yhteinen aikajana [(aika, «unavailable»|«ok»)].

    Laite on poissa vain, kun KAIKKI seurattavat entiteetit ovat unavailable/unknown yhtä aikaa (yksittäisen entiteetin hetkellinen
    katko ei ole laitteen katko). Entiteetti, jonka tilaa ei vielä tunneta, ei ole poissa. Tyhjä → tyhjä."""
    rivit = {e: sorted(((_utc(t), str(s)) for t, s in _parit(v) if _utc(t) is not None), key=lambda r: r[0]) for e, v in (raaka if isinstance(raaka, dict) else {}).items()}
    rivit = {e: v for e, v in rivit.items() if v}
    if not rivit:
        return []
    ajat = sorted({t for v in rivit.values() for t, _ in v})
    nyt = {e: None for e in rivit}
    idx = {e: 0 for e in rivit}
    ulos = []
    for t in ajat:
        for e, v in rivit.items():
            while idx[e] < len(v) and v[idx[e]][0] <= t:
                nyt[e] = v[idx[e]][1]
                idx[e] += 1
        poissa = all(x in EPAVARMAT for x in nyt.values())
        tila = "unavailable" if poissa else "ok"
        if not ulos or ulos[-1][1] != tila:
            ulos.append((t, tila))
    return ulos


def rssi_naytteet(tilat):
    """[(aika, tila)] → [(aika, dBm)] vain kelvolliset negatiiviset luvut."""
    ulos = []
    for t, s in _parit(tilat):
        t = _utc(t)
        try:
            v = float(s)
        except (TypeError, ValueError):
            continue
        if t is not None and v < 0 and v == v:
            ulos.append((t, int(v)))
    return sorted(ulos, key=lambda r: r[0])


def lokiluokat(rivit):
    """Lokirivit → {luokka: lukumäärä} vain shelly-riveistä, joilla on warning/error/critical. Raakatekstiä ei palauteta."""
    laskuri = {}
    n = 0
    for r in (rivit if isinstance(rivit, (list, tuple)) else []):
        n += 1
        if n > MAKS_LOKIRIVEJA:
            break
        r = str(r)
        if not (SHELLY_RIVI.search(r) and TASO_RIVI.search(r)):
            continue
        pieni = r.lower()
        luokka = next((nimi for nimi, mallit in LOKILUOKAT if mallit.search(pieni)), "muu")
        laskuri[luokka] = laskuri.get(luokka, 0) + 1
    return laskuri


def katkot_osuvat_heikkoon(katkojen_alut, naytteet):
    """Montako katkoa alkoi ≤ YHTEYS_RAJA_MIN min päässä heikosta signaalinäytteestä (lähin näyte ratkaisee). Ilman näytteitä 0."""
    if not naytteet:
        return 0
    raja = timedelta(minutes=YHTEYS_RAJA_MIN)
    n = 0
    for a in katkojen_alut:
        lahin = min(naytteet, key=lambda r: abs(r[0] - a))
        if abs(lahin[0] - a) <= raja and lahin[1] < RAJA_SIGNAALI_DBM:
            n += 1
    return n


def analysoi(diagnoosi, tilat, rssi_tilat, rssi_tila, loki, alku, loppu):
    """Kaikki lähteet → {loydokset: [{koodi, taso, arvo?}], katkot, rssi}.

    diagnoosi: shellydiagnoosi.luokittele:n löydökset (paikallinen RPC) tai None. tilat: laitteen entiteettien yhdistetty unavailable-historia
    [(aika, tila)] tai None (= ei luettavissa). rssi_tilat: RSSI-sensorin historia tai None. rssi_tila: «kaytossa» | «pois» | «ei_loydy».
    loki: lokirivit tai None (= ei luettavissa)."""
    loydokset = []

    def lisaa(koodi, taso, arvo=None):
        loydokset.append({"koodi": koodi, "taso": taso, **({"arvo": arvo} if arvo is not None else {})})

    diagnoosi_koodit = {x.get("koodi") for x in (diagnoosi or []) if isinstance(x, dict)}
    yhteenveto, naytteet, osuvat = None, [], 0

    if not tilat:   # None tai tyhjä: recorder palauttaa aina alkutilan, joten tyhjä = ei luettu (ei «ei katkoja»)
        lisaa(HISTORIA_EI_LUETTAVISSA, INFO)
    else:
        yhteenveto = katkot(tilat, alku, loppu)
        if yhteenveto["maara"] == 0:
            lisaa(EI_KATKOJA, OK)
        else:
            lisaa(KATKOJA, HUOM, yhteenveto["maara"])

    if rssi_tila == "pois":
        lisaa(RSSI_SENSORI_POIS, INFO)
    elif rssi_tila == "ei_loydy":
        lisaa(RSSI_SENSORIA_EI_LOYDY, INFO)
    elif rssi_tilat is not None:
        naytteet = rssi_naytteet(rssi_tilat)
        if naytteet:
            lisaa(RSSI_HISTORIA, HUOM if min(v for _, v in naytteet) < RAJA_HUOMIO_DBM else OK, min(v for _, v in naytteet))

    luokat = None
    if loki is None:
        lisaa(LOKI_EI_LUETTAVISSA, INFO)
    else:
        luokat = lokiluokat(loki)
        if luokat:
            lisaa(LOKI_VIRHEITA, HUOM, sum(luokat.values()))

    # yhdistävät löydökset
    if yhteenveto and yhteenveto["maara"] >= MIN_KATKOJA_YHTEYTEEN and naytteet:
        osuvat = katkot_osuvat_heikkoon(yhteenveto["_alut"], naytteet)
        if osuvat * 2 >= yhteenveto["maara"] and osuvat >= MIN_KATKOJA_YHTEYTEEN:
            lisaa(KATKOT_OSUVAT_HEIKKOON_SIGNAALIIN, VIKA, osuvat)
    if yhteenveto and yhteenveto["maara"] >= MIN_KATKOJA_TOISTUVA and "kaynnistyi_askettain" in diagnoosi_koodit:
        lisaa(LAITE_KAYNNISTYY_UUDELLEEN, VIKA)
    if "pilvi_ei_yhteytta" in diagnoosi_koodit and diagnoosi is not None:
        # diagnoosi syntyi paikallisella RPC:llä, joten lähiverkko toimii
        lisaa(PILVI_IRTOAA_LAHIVERKKO_TOIMII, HUOM)

    yhteenveto_ulos = None if yhteenveto is None else {k: v for k, v in yhteenveto.items() if not k.startswith("_")}
    rssi = None if not naytteet else {"min": min(v for _, v in naytteet), "max": max(v for _, v in naytteet), "naytteita": len(naytteet)}
    return {"loydokset": loydokset, "katkot": yhteenveto_ulos, "rssi": rssi, "loki": luokat}
