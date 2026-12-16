#!/usr/bin/env python3
"""QEMU-koe: nouseeko esitäytetty HAOS, ja latautuuko klevra-integraatio.

Ajetaan Actionsissa, kun kuva on käynnistetty QEMU:lla ja portti 8123 on ohjattu
koneelle. Käytetään vain vakiokirjastoa.

Vaiheet (samat kuin sovelluksen haltuunotossa, ks. HALTUUNOTTO.md):
 1. Odotetaan, että GET /api/onboarding näyttää user-vaiheen tekemättömänä.
 2. Luodaan omistaja satunnaisella salasanalla (POST /api/onboarding/users).
    Salasanaa ei tulosteta.
 3. Toinen yritys saa 403. Haltuunotto on lukossa.
 4. auth_code vaihdetaan tokeniksi, ja loput onboarding-vaiheet tehdään.
 5. Aloitetaan config flow klevralle. Vastauksen on oltava lomake,
    eli HA löysi esitäytetyn custom_components-hakemiston ja latasi integraation.

Käyttö: kokeile_ha.py [osoite] [aikaraja_s]
"""

from __future__ import annotations

import json
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

OSOITE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8123").rstrip("/")
AIKARAJA = int(sys.argv[2]) if len(sys.argv) > 2 else 2700
CLIENT_ID = OSOITE + "/"
# Pyyntöjen pohjaosoite. Vaihtuu, jos Core ohjaa 307:llä toiseen porttiin.
PERUS = OSOITE


class _EiOhjauksia(urllib.request.HTTPRedirectHandler):
    """Landingpage vastaa 302 ja ohjaa osoitteeseen ilman porttia. Ohjausta ei
    seurata, vaan 302 tarkoittaa, että HA Core on vielä asentumassa."""

    def redirect_request(self, *args, **kwargs):
        return None


_AVAAJA = urllib.request.build_opener(_EiOhjauksia)


def pyynto(metodi, polku, data=None, token=None, lomake=False, aika=15, yrityksia=1):
    """Yhteysvirheet yritetään uudelleen yrityksia kertaa 10 s välein."""
    for kerta in range(yrityksia):
        try:
            return _pyynto(metodi, polku, data, token, lomake, aika)
        except (urllib.error.URLError, OSError) as virhe:
            if kerta + 1 >= yrityksia:
                raise
            print(f"  {polku}: {type(virhe).__name__}, yritetään uudelleen", flush=True)
            time.sleep(10)


def _pyynto(metodi, polku, data, token, lomake, aika):
    global PERUS
    otsakkeet = {}
    runko = None
    if data is not None:
        if lomake:
            runko = urllib.parse.urlencode(data).encode()
            otsakkeet["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            runko = json.dumps(data).encode()
            otsakkeet["Content-Type"] = "application/json"
    if token:
        otsakkeet["Authorization"] = f"Bearer {token}"
    url = PERUS + polku
    for _ in range(3):
        req = urllib.request.Request(url, data=runko, headers=otsakkeet, method=metodi)
        try:
            with _AVAAJA.open(req, timeout=aika) as vastaus:
                sisalto = vastaus.read()
                tila = vastaus.status
            break
        except urllib.error.HTTPError as virhe:
            sisalto = virhe.read()
            tila = virhe.code
            kohde = virhe.headers.get("Location") or ""
            if 300 <= tila < 400:
                # Ohjausta seurataan vain samaan isäntään ja porttiin. Muuten
                # palautetaan ohjauksen kohde lokia varten.
                uusi = urllib.parse.urljoin(url, kohde)
                if (tila in (307, 308) and kohde
                        and urllib.parse.urlsplit(uusi).hostname == urllib.parse.urlsplit(OSOITE).hostname):
                    # Sama isäntä, portti voi vaihtua (koe ohjaa myös portin 80).
                    if urllib.parse.urlsplit(uusi).netloc != urllib.parse.urlsplit(url).netloc:
                        print(f"  seurataan {tila} → {uusi}", flush=True)
                        osat = urllib.parse.urlsplit(uusi)
                        PERUS = f"{osat.scheme}://{osat.netloc}"
                    url = uusi
                    continue
                return tila, f"Location: {kohde}"
            break
    else:
        return tila, f"ohjauskierre, viimeisin Location: {url}"
    try:
        return tila, json.loads(sisalto or b"null")
    except ValueError:
        return tila, sisalto.decode(errors="replace")


def odota_onboarding():
    alku = time.monotonic()
    viimeisin = None
    while time.monotonic() - alku < AIKARAJA:
        try:
            tila, data = pyynto("GET", "/api/onboarding", aika=5)
        except Exception as virhe:  # yhteys ei vielä auki
            tila, data = None, f"{type(virhe).__name__}: {virhe}"
        kuvaus = "302 (landingpage, HA Core asentuu)" if tila == 302 else f"{tila} {str(data)[:120]}"
        if kuvaus != viimeisin:
            print(f"[{time.monotonic() - alku:6.0f} s] /api/onboarding → {kuvaus}", flush=True)
            viimeisin = kuvaus
        if tila == 200 and isinstance(data, list):
            vaiheet = {v.get("step"): v.get("done") for v in data if isinstance(v, dict)}
            if vaiheet.get("user") is False:
                kesto = time.monotonic() - alku
                print(f"HA Core valmis haltuunottoon {kesto:.0f} s kuluttua", flush=True)
                return kesto
            if vaiheet.get("user") is True:
                sys.exit("VIRHE: user-vaihe on jo tehty. Joku ehti ensin?")
        time.sleep(10)
    sys.exit(f"VIRHE: HA ei noussut {AIKARAJA} sekunnissa")


def tarkista_flow(handler, sallitut=("form",)):
    tila, data = pyynto("POST", "/api/config/config_entries/flow", {"handler": handler}, token=TOKEN, aika=60, yrityksia=6)
    print(f"config flow {handler}: {tila} type={data.get('type') if isinstance(data, dict) else data}"
          f" step={data.get('step_id') if isinstance(data, dict) else '-'}", flush=True)
    if tila != 200 or not isinstance(data, dict) or data.get("type") not in sallitut:
        sys.exit(f"VIRHE: {handler}-integraatio ei latautunut: {tila} {data}")
    pyynto("DELETE", f"/api/config/config_entries/flow/{data['flow_id']}", token=TOKEN)


kesto = odota_onboarding()

salasana = secrets.token_urlsafe(24)  # vain muistissa, ei tulosteta
omistaja = {"name": "Klevra-koe", "username": "klevra", "password": salasana,
            "client_id": CLIENT_ID, "language": "fi"}
tila, data = pyynto("POST", "/api/onboarding/users", omistaja, aika=60)
if tila != 200 or not isinstance(data, dict) or "auth_code" not in data:
    sys.exit(f"VIRHE: omistajan luonti epäonnistui: {tila} {data}")
auth_code = data["auth_code"]
print("Omistaja luotu (onboarding/users 200)")

tila, data = pyynto("POST", "/api/onboarding/users", dict(omistaja, username="toinen"), aika=30)
if tila != 403:
    sys.exit(f"VIRHE: toinen omistajan luonti ei saanut 403: {tila} {data}")
print("Toinen yritys: 403 (haltuunotto lukossa)")

tila, data = pyynto("POST", "/auth/token",
                    {"grant_type": "authorization_code", "code": auth_code, "client_id": CLIENT_ID},
                    lomake=True)
if tila != 200 or not isinstance(data, dict) or "access_token" not in data:
    sys.exit(f"VIRHE: tokenin vaihto epäonnistui: {tila}")
TOKEN = data["access_token"]
print("Token saatu")

for polku, runko in (("/api/onboarding/core_config", {}),
                     ("/api/onboarding/analytics", {}),
                     ("/api/onboarding/integration", {"client_id": CLIENT_ID, "redirect_uri": CLIENT_ID + "?auth_callback=1"})):
    tila, data = pyynto("POST", polku, runko, token=TOKEN, aika=60)
    print(f"{polku}: {tila}")
    if tila != 200:
        sys.exit(f"VIRHE: {polku}: {tila} {data}")

tila, data = pyynto("GET", "/api/onboarding", yrityksia=12)
print(f"/api/onboarding lopuksi: {data}")

tila, data = pyynto("GET", "/api/config", token=TOKEN, yrityksia=12)
print(f"HA Core {data.get('version') if isinstance(data, dict) else data}")

tarkista_flow("klevra")
# Marketplace (entinen HACS) on sisäänrakennettu. Sillä ei ole käyttäjän flowta:
# HA luo merkinnän itse järjestelmä-flowlla (SOURCE_SYSTEM) käynnistyksen jälkeen,
# joten merkintää odotetaan enintään 3 min.
mp = []
for _ in range(18):
    tila, merkinnat = pyynto("GET", "/api/config/config_entries/entry", token=TOKEN, yrityksia=6)
    if isinstance(merkinnat, list):
        mp = [m.get("state") for m in merkinnat if isinstance(m, dict) and m.get("domain") == "marketplace"]
    if mp:
        break
    time.sleep(10)
if not mp:
    sys.exit("VIRHE: marketplace-merkintää ei syntynyt 3 minuutissa")
print(f"marketplace: merkintä valmiina, tila {mp}")

tila, loki = pyynto("GET", "/api/error_log", token=TOKEN, aika=30, yrityksia=6)
if isinstance(loki, str):
    for rivi in loki.splitlines():
        if "klevra" in rivi.lower() or "hacs" in rivi.lower() or "marketplace" in rivi.lower():
            print("loki:", rivi[:300])

print(f"Pyynnöt lopuksi osoitteeseen {PERUS}")
print(f"KOE OK: HA nousi ({kesto:.0f} s), klevra latautui esitäytetystä kuvasta, Marketplace (HACS) on käytettävissä.")
