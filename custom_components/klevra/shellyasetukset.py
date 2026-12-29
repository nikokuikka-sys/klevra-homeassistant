"""🔌 HALLINTA 68 (Home 1 18.12.2026): Shelly-laitteiden paikallinen ohjaus luettavaksi (vain luku).

Klevra Home tekee Shelly Cloudin scene-yhteyksistä («kytkin X → valo Y») paikallisia. Sitä varten pitää tietää, mikä
kytkin on jo paikallinen. Tämä moduuli tiivistää HA:n Shelly-integraation ajonaikaisen tiedon (aioshelly):
  · malli, sukupolvi, MAC ja IP (IP: webhookin kohdeisäntä yhdistetään laitteeseen)
  · inputien tyyppi (button / switch) ja switch:N in_mode (follow / flip / momentary / detached); Gen1: relays[].btn_type
  · laitteessa jo olevat paikalliset toiminnot: Gen2+ Webhook.List, Gen1 /settings/actions

🔴 Ei salaisuuksia: URL:stä palautetaan vain isäntä, RPC-metodi tai Gen1-polku ja sallitut parametrit (id, on, turn).
🔴 Pois jätetystä kerrotaan vain, ETTÄ sitä on (Niko 28.12.2026, kaksoisohjaus): `ehtoja` = toiminto ei aja joka painalluksella
   (ehto, aikaikkuna, toistoväli tai tuntematon asetus) ja `muita_parametreja` = kutsu tekee muutakin tai menee muualle kuin tästä näkyy
   (kirkkaus, ajastin, oma portti, lukematon osoite). Arvoja ei palauteta. Palvelin ei pidä tällaista toimintoa pilviautomaation vastineena.
   Käyttäjätunnus, salasana, portti ja muut kyselyparametrit (tokenit) jätetään pois. Laitteen salasanaa ei lueta.
Puhdas moduuli: ei Home Assistant -tuontia, testattavissa ilman HA:ta."""
from __future__ import annotations

from urllib.parse import parse_qsl, urlsplit

from .shellysuora import klevra_nimi, naytettava_nimi

SALLITUT_PARAMETRIT = ("id", "on", "turn")
MAKS_LAITTEITA = 200
MAKS_WEBHOOKEJA = 40
MAKS_KOHTEITA = 5
# Webhook.List-rivin kentät, jotka eivät muuta sitä, milloin toiminto ajetaan. Muu kenttä, jolla on arvo, on ehto.
TUNNETUT_HOOK_KENTAT = {"id", "cid", "enable", "event", "name", "urls", "ssl_ca"}


def url_kohde(url) -> dict | None:
    """URL → {isanta, metodi, parametrit, muita_parametreja}. Ei tunnuksia, porttia eikä muita kyselyparametreja."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        u = urlsplit(url.strip())
        isanta, portti = u.hostname, u.port
    except ValueError:
        return None
    if not isanta or u.scheme not in ("http", "https"):
        return None
    polku = (u.path or "/").strip("/")
    if polku.lower().startswith("rpc/"):
        metodi = polku[4:].split("/")[0]
    else:
        metodi = polku
    parametrit = {}
    muita = portti not in (None, 443 if u.scheme == "https" else 80) or (polku.lower().startswith("rpc/") and "/" in polku[4:])
    for k, v in parse_qsl(u.query or "", keep_blank_values=True):
        if k in SALLITUT_PARAMETRIT and k not in parametrit and v:
            parametrit[k] = str(v)[:16]
        else:
            muita = True
    return {"isanta": str(isanta)[:64], "metodi": str(metodi)[:64], "parametrit": parametrit, "muita_parametreja": muita}


def _kohteet(urls) -> list:
    ulos = []
    for url in (urls if isinstance(urls, list) else [])[:MAKS_KOHTEITA]:
        k = url_kohde(url.get("url") if isinstance(url, dict) else url)
        if k:
            ulos.append(k)
    return ulos


def _muita(urls, kohteet) -> bool:
    """Tekeekö toiminto muutakin kuin kohteista näkyy: ylimääräinen parametri, lukematon osoite tai yli MAKS_KOHTEITA osoitetta."""
    return not isinstance(urls, list) or len(kohteet) != len(urls) or any(k["muita_parametreja"] for k in kohteet)


def _hook_ehtoja(h) -> bool:
    """Onko toiminnolla ehto. Tyhjä arvo ei ole ehto; tuntematon kenttä on."""
    return any(v not in (None, "", 0, False) and v != [] and v != {} for k, v in h.items() if k not in TUNNETUT_HOOK_KENTAT)


def _gen1_ehtoja(rivi, urls) -> bool:
    """Gen1: osoitteella voi olla aikaväli ({"url", "int"}), ja rivillä muita kenttiä."""
    return any(v not in (None, "", 0, False) for k, v in rivi.items() if k not in ("index", "enabled", "urls", "name")) or any(
        isinstance(u, dict) and any(v not in (None, "") for k, v in u.items() if k != "url") for u in (urls if isinstance(urls, list) else []))


def _mac(arvo) -> str | None:
    s = "".join(c for c in str(arvo or "").lower() if c in "0123456789abcdef")
    return s if len(s) in (6, 12) else None


def ohitettu(entry, syy) -> dict:
    """Laite, jota ei voitu lukea. Tunnus ja osoite HA:n merkinnästä: muuten toisen laitteen toiminto tänne näyttäisi menevän tuntemattomaan
    laitteeseen aina, kun kohde on poissa verkosta (Niko 29.12.2026). Osoite kulkee vain palvelimen vertailuun kuten luetuilla laitteilla."""
    osoite = (getattr(entry, "data", None) or {}).get("host")
    return {"nimi": entry.title, "syy": syy, "mac": _mac(getattr(entry, "unique_id", None)), "ip": str(osoite)[:64] if osoite else None}


def rpc_kooste(nimi, malli, gen, mac, ip, config, webhookit) -> dict:
    """Gen2+ (RPC): config = Shelly.GetConfig (aioshelly RpcDevice.config), webhookit = Webhook.List-vastaus."""
    config = config if isinstance(config, dict) else {}
    inputit, kytkimet = [], []
    for avain, arvo in sorted(config.items()):
        if not isinstance(arvo, dict) or ":" not in avain:
            continue
        laji, _, numero = avain.partition(":")
        if not numero.isdigit():
            continue
        if laji == "input":
            inputit.append({"id": int(numero), "tyyppi": arvo.get("type"), "nimi": arvo.get("name"), "kaytossa": arvo.get("enable", True),
                            **({"kaanteinen": arvo["invert"]} if isinstance(arvo.get("invert"), bool) else {})})
        elif laji in ("switch", "light"):   # himmennin on light-kohde, ei switch
            kytkimet.append({"id": int(numero), "laji": laji, "in_mode": arvo.get("in_mode"), "nimi": arvo.get("name")})
    hookit = []
    lista = (webhookit or {}).get("hooks") if isinstance(webhookit, dict) else None
    for h in (lista if isinstance(lista, list) else [])[:MAKS_WEBHOOKEJA]:
        if not isinstance(h, dict):
            continue
        kohteet = _kohteet(h.get("urls"))
        hookit.append({"id": h.get("id"), "klevra": klevra_nimi(h.get("name")), "nimi": naytettava_nimi(h.get("name")), "tapahtuma": str(h.get("event") or "")[:48], "cid": h.get("cid"), "kaytossa": bool(h.get("enable", True)),
                       "ehtoja": _hook_ehtoja(h), "muita_parametreja": _muita(h.get("urls"), kohteet), "kohteet": kohteet})
    return {"nimi": nimi, "malli": malli, "gen": gen, "mac": _mac(mac), "ip": ip, "inputit": inputit, "kytkimet": kytkimet,
            "toiminnot": hookit, "toiminnot_luettu": isinstance(webhookit, dict)}


def block_kooste(nimi, malli, mac, ip, settings, actions) -> dict:
    """Gen1 (Block): settings = /settings (aioshelly BlockDevice.settings), actions = /settings/actions-vastaus."""
    settings = settings if isinstance(settings, dict) else {}
    kytkimet = []
    for i, r in enumerate(settings.get("relays") or []):
        if isinstance(r, dict):
            kytkimet.append({"id": i, "in_mode": r.get("btn_type"), "nimi": r.get("name")})
    toiminnot = []
    a = (actions or {}).get("actions") if isinstance(actions, dict) else None
    for tapahtuma, rivit in sorted((a if isinstance(a, dict) else {}).items()):
        for r in (rivit if isinstance(rivit, list) else []):
            if not isinstance(r, dict):
                continue
            kohteet = _kohteet(r.get("urls"))
            if not kohteet:
                continue
            toiminnot.append({"tapahtuma": str(tapahtuma)[:48], "cid": r.get("index"), "kaytossa": bool(r.get("enabled", False)),
                              "ehtoja": _gen1_ehtoja(r, r.get("urls")), "muita_parametreja": _muita(r.get("urls"), kohteet), "kohteet": kohteet})
            if len(toiminnot) >= MAKS_WEBHOOKEJA:
                break
    return {"nimi": nimi, "malli": malli, "gen": 1, "mac": _mac(mac), "ip": ip, "inputit": [], "kytkimet": kytkimet,
            "toiminnot": toiminnot, "toiminnot_luettu": isinstance(actions, dict)}
