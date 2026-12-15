"""🌐 ETÄYHTEYDEN HTTP-ASETUS configuration.yaml:iin (1.28.0) [Niko 15.12.2026].

Cloudflaren tunneli tuo pyynnöt Home Assistantiin lisäosan kautta (Supervisorin sisäverkko 172.30.33.0/24).
Jotta HA näkee oikean asiakas-IP:n ja estää kirjautumisen arvaajat, `http:`-lohkoon tarvitaan:

    use_x_forwarded_for: true
    trusted_proxies: [172.30.33.0/24]
    ip_ban_enabled: true
    login_attempts_threshold: 5

🔴 Nikon ehdot: ensin varmuuskopio, olemassa olevaa ei rikota, sitten `ha core check` ja vasta sitten yksi
uudelleenkäynnistys; virheessä varmuuskopio takaisin. Tämä tiedosto tekee vain tekstimuutoksen suunnitelman
(ei Home Assistantia, ei levyä), jotta sen voi testata ilman kotia. YAMLia ei ladata ja kirjoiteta uudelleen,
koska HA:n tunnisteet (!include, !secret) ja käyttäjän kommentit hukkuisivat: muutos tehdään riveinä.

Käyttäjän oma valinta säilyy: jos `ip_ban_enabled` tai `login_attempts_threshold` on jo asetettu, sitä ei
muuteta. Vain `use_x_forwarded_for: false` on ristiriita (tunneli ei toimisi), ja silloin ei muuteta mitään.
"""
from __future__ import annotations

import re

VALIPALVELIN = "172.30.33.0/24"
MERKKI = "# Klevra Home: etäyhteys (Cloudflare-tunneli). Lisätty automaattisesti."

_YLATASO_HTTP = re.compile(r"^http:[ \t]*(#.*)?$")
_YLATASO_HTTP_ARVO = re.compile(r"^http:[ \t]*[^\s#]")
_AVAIN = re.compile(r"^( +)([A-Za-z_][A-Za-z0-9_]*):[ \t]*(.*?)[ \t]*(#.*)?$")


class Ristiriita(Exception):
    """Muutosta ei tehdä. `syy` on hallinnan syykoodi."""

    def __init__(self, syy: str, selite: str = ""):
        super().__init__(syy)
        self.syy = syy
        self.selite = selite


def _tosi(arvo: str) -> bool | None:
    a = arvo.strip().strip("'\"").lower()
    if a in ("true", "yes", "on"):
        return True
    if a in ("false", "no", "off"):
        return False
    return None


def _uusi_lohko() -> list[str]:
    return [MERKKI, "http:", "  use_x_forwarded_for: true", "  trusted_proxies:", f"    - {VALIPALVELIN}",
            "  ip_ban_enabled: true", "  login_attempts_threshold: 5"]


def poista_oma(teksti: str) -> str | None:
    """1.33.0: poistaa Klevran oman http-lohkon, jos se on täsmälleen sellaisena kuin Klevra sen kirjoitti.
    Käyttäjän muokkaamaa tai täydennettyä lohkoa ei kosketa (None)."""
    rivit = teksti.split("\n")
    lohko = _uusi_lohko()
    for i in range(len(rivit) - len(lohko) + 1):
        if [r.rstrip() for r in rivit[i:i + len(lohko)]] == lohko:
            seuraava = rivit[i + len(lohko)] if i + len(lohko) < len(rivit) else ""
            if seuraava.startswith((" ", "\t")) and seuraava.strip():
                return None  # lohkoon on lisätty rivejä: ei Klevran oma enää
            alku = i - 1 if i > 0 and rivit[i - 1].strip() == "" else i
            return "\n".join(rivit[:alku] + rivit[i + len(lohko):])
    return None


def suunnittele(teksti: str) -> str | None:
    """Palauttaa uuden configuration.yaml-tekstin tai None, jos asetus on jo kunnossa.

    Nostaa `Ristiriita`, jos muutosta ei voi tehdä rikkomatta käyttäjän asetusta.
    """
    rivit = teksti.split("\n")
    loppu_rivinvaihto = teksti.endswith("\n")
    if loppu_rivinvaihto:
        rivit = rivit[:-1]

    alut = [i for i, r in enumerate(rivit) if _YLATASO_HTTP.match(r)]
    if any(_YLATASO_HTTP_ARVO.match(r) for r in rivit):
        raise Ristiriita("http_asetus_muualla", "http: on toisessa tiedostossa (!include) tai yhdellä rivillä.")
    if len(alut) > 1:
        raise Ristiriita("http_ristiriita", "configuration.yaml:ssa on useampi http:-lohko.")

    if not alut:
        uusi = list(rivit)
        while uusi and not uusi[-1].strip():
            uusi.pop()
        uusi += ([""] if uusi else []) + _uusi_lohko()
        return "\n".join(uusi) + "\n"

    alku = alut[0]
    loppu = alku + 1  # ensimmäinen rivi lohkon jälkeen
    while loppu < len(rivit):
        r = rivit[loppu]
        if r.strip() == "" or r.startswith((" ", "\t")):
            loppu += 1
            continue
        break
    # Lohkon viimeinen sisältörivi (tyhjät ja ylätason kommentit jäävät lohkon ulkopuolelle).
    viimeinen = alku
    for i in range(alku + 1, loppu):
        if rivit[i].strip() and not rivit[i].lstrip().startswith("#"):
            viimeinen = i
    lohko = rivit[alku + 1: viimeinen + 1]
    if any("\t" in r[: len(r) - len(r.lstrip())] for r in lohko):
        raise Ristiriita("http_ristiriita", "http:-lohkossa on sarkaimia.")

    sisennys = None
    avaimet: dict[str, tuple[int, str]] = {}
    for j, r in enumerate(lohko):
        m = _AVAIN.match(r)
        if not m:
            continue
        if sisennys is None:
            sisennys = len(m.group(1))
        if len(m.group(1)) == sisennys:
            avaimet[m.group(2)] = (alku + 1 + j, m.group(3))
    sis = " " * (sisennys or 2)

    uusi = list(rivit)
    lisattavat: list[str] = []
    korvaukset: dict[int, str] = {}
    lisaa_jalkeen: dict[int, list[str]] = {}

    # use_x_forwarded_for
    if "use_x_forwarded_for" in avaimet:
        i, arvo = avaimet["use_x_forwarded_for"]
        if _tosi(arvo) is not True:
            raise Ristiriita("http_ristiriita", "use_x_forwarded_for on asetettu muuksi kuin true.")
    else:
        lisattavat.append(f"{sis}use_x_forwarded_for: true")

    # trusted_proxies
    if "trusted_proxies" in avaimet:
        i, arvo = avaimet["trusted_proxies"]
        if arvo.startswith("!"):
            raise Ristiriita("http_asetus_muualla", "trusted_proxies tulee toisesta tiedostosta.")
        if arvo == "":
            # Lohkolista seuraavilla riveillä.
            kohteet = []
            k = i + 1
            while k <= viimeinen:
                r = rivit[k]
                s_ = len(r) - len(r.lstrip())
                if r.strip() and s_ <= len(sis) and not (s_ == len(sis) and r.lstrip().startswith("- ")):
                    break
                if r.strip().startswith("- "):
                    kohteet.append(k)
                k += 1
            arvot = [rivit[k].strip()[2:].split("#")[0].strip().strip("'\"") for k in kohteet]
            if VALIPALVELIN not in arvot:
                if not kohteet:
                    raise Ristiriita("http_ristiriita", "trusted_proxies on tyhjä tai tuntemattomassa muodossa.")
                viim = kohteet[-1]
                alkuosa = rivit[viim][: len(rivit[viim]) - len(rivit[viim].lstrip())]
                lisaa_jalkeen.setdefault(viim, []).append(f"{alkuosa}- {VALIPALVELIN}")
        elif arvo.startswith("["):
            if not arvo.endswith("]"):
                raise Ristiriita("http_ristiriita", "trusted_proxies-lista jatkuu usealle riville.")
            sisalto = [x.strip().strip("'\"") for x in arvo[1:-1].split(",") if x.strip()]
            if VALIPALVELIN not in sisalto:
                uusi_arvo = "[" + ", ".join([x.strip() for x in arvo[1:-1].split(",") if x.strip()] + [VALIPALVELIN]) + "]"
                korvaukset[i] = rivit[i].replace(arvo, uusi_arvo, 1)
        else:
            yksi = arvo.strip("'\"")
            if yksi != VALIPALVELIN:
                korvaukset[i] = rivit[i].replace(arvo, f"[{arvo}, {VALIPALVELIN}]", 1)
    else:
        lisattavat += [f"{sis}trusted_proxies:", f"{sis}  - {VALIPALVELIN}"]

    # Käyttäjän oma valinta säilyy, jos avain on jo olemassa.
    if "ip_ban_enabled" not in avaimet:
        lisattavat.append(f"{sis}ip_ban_enabled: true")
    if "login_attempts_threshold" not in avaimet:
        lisattavat.append(f"{sis}login_attempts_threshold: 5")

    if not lisattavat and not korvaukset and not lisaa_jalkeen:
        return None

    for i, r in korvaukset.items():
        uusi[i] = r
    for i in sorted(lisaa_jalkeen, reverse=True):
        uusi[i + 1:i + 1] = lisaa_jalkeen[i]
    # Uudet avaimet lohkon loppuun (lisäysten jälkeen viimeinen rivi on siirtynyt).
    siirtyma = sum(len(v) for k, v in lisaa_jalkeen.items() if k <= viimeinen)
    kohta = viimeinen + 1 + siirtyma
    if lisattavat:
        uusi[kohta:kohta] = [f"{sis}{MERKKI}"] + lisattavat
    return "\n".join(uusi) + ("\n" if loppu_rivinvaihto else "")


def kunnossa(teksti: str) -> bool:
    """True, kun tarvittavat asetukset ovat jo tiedostossa (ei muutettavaa eikä ristiriitaa)."""
    try:
        return suunnittele(teksti) is None
    except Ristiriita:
        return False
