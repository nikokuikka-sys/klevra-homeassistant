#!/usr/bin/env python3
"""🏭 VUOKRALAITTEEN VALMISTELU, VAIHE B: Home Assistantin onboarding valmisteluverkossa.
[Niko 17.12.2026 ~8.15; klevra-home docs/suunnitelmat/VUOKRALAITE-PI5.md 2, vaihe B]

Ajetaan valmistelukoneelta (ei laitteelta), kun laite on käynnistetty NVMe:ltä ERISTETYSSÄ valmisteluverkossa, jossa
ei ole muita laitteita (silloin onboardingin «ensimmäinen lähiverkossa voittaa» -ikkuna ei ole riski):

    python3 -I tehdas_onboarding.py --osoite http://homeassistant.local:8123 --laite KL…

Vaiheet (rajapinnat: HA Core components/onboarding/views.py; samat kuin levykuva/kokeile_ha.py ja HALTUUNOTTO.md):
 1. Odotetaan, että GET /api/onboarding vastaa. Jos user-vaihe on jo tehty → pysähdytään (laitteella on omistaja).
 2. Luodaan omistajan `klevra-yllapito` salasana (32 satunnaista tavua) ja VIEDÄÄN SE AULAN AVAINVARASTOON laitteen
    tunnuksella. 🔴 Jos vienti ei onnistu, onboardingia EI tehdä: muuten laitteella olisi omistaja, jonka salasanaa
    kukaan ei tiedä. Salasanaa ei tulosteta, lokiteta eikä kirjoiteta levylle.
 3. POST /api/onboarding/users → auth_code → POST /auth/token → core_config, analytics, integration.
    403 «User step already done» → joku ehti ensin → laitteeseen ei luoteta (salasana mitätöidään Aulassa, kun
    rajapinta sen sallii).
 4. Tarkistukset: HA-versio, klevra ladattu (liitos.py:n vahti), Supervisorin lauta ja datalevy.

🔴 AULAN RAJAPINTA ON VIELÄ SOPIMATTA (owella-io docs/kanava/K-20261217-klevra-home-vuokralaite-avainvarasto.md).
Siihen asti `AulaVienti.vie()` heittää AulaEiKaytossa, ja skripti pysähtyy vaiheeseen 2 ennen onboardingia. Testit
antavat oman vientifunktion (tests/test_tehdas.py).
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

OMISTAJA = "klevra-yllapito"
OMISTAJAN_NIMI = "Klevra ylläpito"


class Pysahdys(Exception):
    """Valmistelu pysähtyy. `koodi` on prosessin paluukoodi, viesti valmistelijalle (ei salasanaa)."""

    def __init__(self, koodi, viesti):
        super().__init__(viesti)
        self.koodi = koodi


class AulaEiKaytossa(Exception):
    pass


class AulaVienti:
    """Salasanan vienti Aulan avainvarastoon. Toteutus tehdään, kun rajapinta on sovittu kanavassa."""

    def vie(self, laite: str, salasana: str) -> str:
        raise AulaEiKaytossa("Aulan avainvaraston rajapinta on sopimatta (kanava K-20261217)")


class _SamaIsanta307(urllib.request.HTTPRedirectHandler):
    """HA Core voi ohjata 307/308:lla samaan isäntään toiseen porttiin (HALTUUNOTTO.md, QEMU-havainto).
    Ohjaus seurataan vain samaan isäntään, ja metodi ja runko säilyvät. 302 (landingpage) ei seurata."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if code not in (307, 308):
            return None
        if urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            return None
        return urllib.request.Request(newurl, data=req.data, headers=dict(req.header_items()), method=req.get_method())


class HA:
    def __init__(self, osoite: str, aika: float = 15):
        self.osoite = osoite.rstrip("/")
        self.client_id = self.osoite + "/"
        self.aika = aika
        self._avaaja = urllib.request.build_opener(_SamaIsanta307)
        self.token = None

    def pyynto(self, metodi, polku, data=None, lomake=False):
        otsakkeet = {}
        runko = None
        if data is not None:
            if lomake:
                runko = urllib.parse.urlencode(data).encode()
                otsakkeet["Content-Type"] = "application/x-www-form-urlencoded"
            else:
                runko = json.dumps(data).encode()
                otsakkeet["Content-Type"] = "application/json"
        if self.token:
            otsakkeet["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(self.osoite + polku, data=runko, headers=otsakkeet, method=metodi)
        try:
            with self._avaaja.open(req, timeout=self.aika) as v:
                sisalto = v.read()
                return v.status, (json.loads(sisalto) if sisalto else None)
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"null")
            except ValueError:
                return e.code, None


def odota_onboarding(ha: HA, aikaraja: float, vali: float = 5) -> list:
    loppu = time.monotonic() + aikaraja
    while True:
        try:
            tila, vaiheet = ha.pyynto("GET", "/api/onboarding")
            if tila == 200 and isinstance(vaiheet, list):
                return vaiheet
        except (urllib.error.URLError, OSError):
            pass
        if time.monotonic() > loppu:
            raise Pysahdys(2, "Home Assistant ei vastannut aikarajassa")
        time.sleep(vali)


def _vaihe_tehty(vaiheet, nimi) -> bool:
    return any(v.get("step") == nimi and v.get("done") for v in vaiheet if isinstance(v, dict))


def aja(osoite: str, laite: str, vienti=None, aikaraja: float = 2700, vali: float = 5) -> dict:
    vienti = vienti or AulaVienti().vie
    ha = HA(osoite)
    vaiheet = odota_onboarding(ha, aikaraja, vali)
    if _vaihe_tehty(vaiheet, "user"):
        raise Pysahdys(3, "laitteella on jo omistaja: ei kosketa (kirjoita kuva uudelleen)")

    salasana = secrets.token_urlsafe(32)
    try:
        kuittaus = vienti(laite, salasana)
    except AulaEiKaytossa as e:
        raise Pysahdys(4, f"salasanaa ei voi viedä Aulaan: {e}. Onboardingia ei tehty.") from None
    except Exception as e:  # noqa: BLE001
        raise Pysahdys(4, f"salasanan vienti Aulaan epäonnistui ({type(e).__name__}). Onboardingia ei tehty.") from None
    if not kuittaus:
        raise Pysahdys(4, "Aula ei kuitannut salasanaa. Onboardingia ei tehty.")

    tila, v = ha.pyynto("POST", "/api/onboarding/users", {
        "name": OMISTAJAN_NIMI, "username": OMISTAJA, "password": salasana,
        "client_id": ha.client_id, "language": "fi"})
    salasana = None  # ei pidetä muistissa turhaan
    if tila == 403:
        raise Pysahdys(5, "joku ehti luoda omistajan ensin: laitteeseen ei luoteta (onko valmisteluverkko eristetty?)")
    if tila != 200 or not isinstance(v, dict) or not v.get("auth_code"):
        raise Pysahdys(6, f"omistajan luonti epäonnistui ({tila})")

    tila, t = ha.pyynto("POST", "/auth/token", {"grant_type": "authorization_code", "code": v["auth_code"],
                                                 "client_id": ha.client_id}, lomake=True)
    if tila != 200 or not isinstance(t, dict) or not t.get("access_token"):
        raise Pysahdys(6, f"tokenin vaihto epäonnistui ({tila})")
    ha.token = t["access_token"]

    tehdyt = []
    for vaihe, runko in (("core_config", {}), ("analytics", {}),
                         ("integration", {"client_id": ha.client_id,
                                          "redirect_uri": ha.client_id + "?auth_callback=1"})):
        tila, _ = ha.pyynto("POST", f"/api/onboarding/{vaihe}", runko)
        if tila != 200:
            raise Pysahdys(6, f"onboarding-vaihe {vaihe} epäonnistui ({tila})")
        tehdyt.append(vaihe)

    return {"laite": laite, "omistaja": OMISTAJA, "aula": str(kuittaus)[:64], "vaiheet": tehdyt,
            "tarkistukset": tarkistukset(ha)}


def tarkistukset(ha: HA) -> dict:
    """Valmistelun tarkistukset. Puuttuva tieto = None (ei arvata)."""
    tulos = {"ha_versio": None, "klevra_ladattu": None, "lauta": None, "datalevy": None, "os_versio": None}
    tila, c = ha.pyynto("GET", "/api/config")
    if tila == 200 and isinstance(c, dict):
        tulos["ha_versio"] = c.get("version")
        tulos["klevra_ladattu"] = "klevra" in (c.get("components") or [])
    tila, o = ha.pyynto("GET", "/api/hassio/os/info")
    if tila == 200 and isinstance(o, dict):
        d = o.get("data") or {}
        tulos.update(lauta=d.get("board"), datalevy=d.get("data_disk"), os_versio=d.get("version"))
    return tulos


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Vuokralaitteen onboarding valmisteluverkossa.")
    p.add_argument("--osoite", default="http://homeassistant.local:8123")
    p.add_argument("--laite", required=True, help="laitetunnus KL… (sama kuin laitetiedostossa)")
    p.add_argument("--aikaraja", type=float, default=2700)
    args = p.parse_args(argv)
    try:
        tulos = aja(args.osoite, args.laite, aikaraja=args.aikaraja)
    except Pysahdys as e:
        print(f"PYSÄHTYI: {e}", file=sys.stderr)
        return e.koodi
    print(json.dumps(tulos, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
