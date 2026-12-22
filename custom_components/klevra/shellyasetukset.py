"""🔌 HALLINTA 68 (Home 1 18.12.2026): Shelly-laitteiden paikallinen ohjaus luettavaksi (vain luku).

Klevra Home tekee Shelly Cloudin scene-yhteyksistä («kytkin X → valo Y») paikallisia. Sitä varten pitää tietää, mikä
kytkin on jo paikallinen. Tämä moduuli tiivistää HA:n Shelly-integraation ajonaikaisen tiedon (aioshelly):
  · malli, sukupolvi, MAC ja IP (IP: webhookin kohdeisäntä yhdistetään laitteeseen)
  · inputien tyyppi (button / switch) ja switch:N in_mode (follow / flip / momentary / detached); Gen1: relays[].btn_type
  · laitteessa jo olevat paikalliset toiminnot: Gen2+ Webhook.List, Gen1 /settings/actions

🔴 Ei salaisuuksia: URL:stä palautetaan vain isäntä, RPC-metodi tai Gen1-polku ja sallitut parametrit (id, on, turn).
   Käyttäjätunnus, salasana, portti ja muut kyselyparametrit (tokenit) jätetään pois. Laitteen salasanaa ei lueta.
Puhdas moduuli: ei Home Assistant -tuontia, testattavissa ilman HA:ta."""
from __future__ import annotations

from urllib.parse import parse_qsl, urlsplit

from .shellysuora import klevra_nimi, naytettava_nimi

SALLITUT_PARAMETRIT = ("id", "on", "turn")
MAKS_LAITTEITA = 200
MAKS_WEBHOOKEJA = 40
MAKS_KOHTEITA = 5


def url_kohde(url) -> dict | None:
    """URL → {isanta, metodi, parametrit}. Ei tunnuksia, porttia eikä muita kyselyparametreja."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        u = urlsplit(url.strip())
        isanta = u.hostname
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
    for k, v in parse_qsl(u.query or "", keep_blank_values=False):
        if k in SALLITUT_PARAMETRIT and k not in parametrit:
            parametrit[k] = str(v)[:16]
    return {"isanta": str(isanta)[:64], "metodi": str(metodi)[:64], "parametrit": parametrit}


def _kohteet(urls) -> list:
    ulos = []
    for url in (urls if isinstance(urls, list) else [])[:MAKS_KOHTEITA]:
        k = url_kohde(url.get("url") if isinstance(url, dict) else url)
        if k:
            ulos.append(k)
    return ulos


def _mac(arvo) -> str | None:
    s = "".join(c for c in str(arvo or "").lower() if c in "0123456789abcdef")
    return s if len(s) in (6, 12) else None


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
            inputit.append({"id": int(numero), "tyyppi": arvo.get("type"), "nimi": arvo.get("name"), "kaytossa": arvo.get("enable", True)})
        elif laji in ("switch", "light"):   # himmennin on light-kohde, ei switch
            kytkimet.append({"id": int(numero), "laji": laji, "in_mode": arvo.get("in_mode"), "nimi": arvo.get("name")})
    hookit = []
    lista = (webhookit or {}).get("hooks") if isinstance(webhookit, dict) else None
    for h in (lista if isinstance(lista, list) else [])[:MAKS_WEBHOOKEJA]:
        if not isinstance(h, dict):
            continue
        hookit.append({"id": h.get("id"), "klevra": klevra_nimi(h.get("name")), "nimi": naytettava_nimi(h.get("name")), "tapahtuma": str(h.get("event") or "")[:48], "cid": h.get("cid"), "kaytossa": bool(h.get("enable", True)),
                       "kohteet": _kohteet(h.get("urls"))})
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
            toiminnot.append({"tapahtuma": str(tapahtuma)[:48], "cid": r.get("index"), "kaytossa": bool(r.get("enabled", False)), "kohteet": kohteet})
            if len(toiminnot) >= MAKS_WEBHOOKEJA:
                break
    return {"nimi": nimi, "malli": malli, "gen": 1, "mac": _mac(mac), "ip": ip, "inputit": [], "kytkimet": kytkimet,
            "toiminnot": toiminnot, "toiminnot_luettu": isinstance(actions, dict)}
