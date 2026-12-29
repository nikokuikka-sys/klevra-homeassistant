"""🔗 Shelly-kytkinten yhteydet erissä (Niko 24.12.2026 klo 13.3x, Home 1:n välittämä): «Lue kytkinten yhteydet» kysyy asetukset hereillä olevilta Shellyiltä.

🔴 VAIN LUKU: Gen2+ Webhook.List ja Gen1 GET settings/actions. Muu tieto on HA:n Shelly-integraation muistissa.
🔴 EI HERÄTYSTÄ: paristolaitteelta (sleep_period) ei kysytä mitään, vaikka se olisi juuri hereillä.
🔴 Enintään MAKS_ERA laitetta kerralla ja aikaraja laitetta kohden: puuttuva laite ei kaada eikä viivytä muita.
🔴 Tuloksessa ei ole nimiä, IP- eikä MAC-osoitteita, SSID:tä, salasanoja eikä skriptejä. Laite on HA:n laitetunnus, ja toiminnon kohde on
   toisen Shellyn laitetunnus tai pelkkä «muu».
Puhdas moduuli: ei Home Assistant -tuontia."""
from __future__ import annotations

import asyncio

from .shellyasetukset import block_kooste, rpc_kooste

MAKS_ERA = 5
MAKS_LAITTEITA = 200
AIKARAJA_S = 8


def rajat(tiedot) -> tuple[int, int]:
    """{alku, maara} → kelvolliset rajat. Era on aina 1–5."""
    t = tiedot if isinstance(tiedot, dict) else {}

    def luku(x, oletus):
        return x if isinstance(x, int) and not isinstance(x, bool) else oletus

    return min(max(luku(t.get("alku"), 0), 0), MAKS_LAITTEITA), min(max(luku(t.get("maara"), MAKS_ERA), 1), MAKS_ERA)


def _kanava(parametrit, metodi) -> int | None:
    x = (parametrit or {}).get("id")
    if x is None and "/" in str(metodi or ""):
        x = str(metodi).rsplit("/", 1)[1]
    return int(x) if str(x or "").isdigit() and len(str(x)) <= 2 else None


def tiivista(kooste, laite_id, laite_isannasta) -> dict:
    """Asetuskooste → vain numerot, tyypit ja laitetunnukset. `laite_isannasta(isanta)` → toisen Shellyn laitetunnus tai None."""
    suorat = []
    for t in kooste.get("toiminnot") or []:
        if not t.get("kaytossa"):
            continue
        tapahtuma = str(t.get("tapahtuma") or "")
        if not (tapahtuma.startswith("input.") or tapahtuma.startswith(("btn", "shortpush", "longpush"))):
            continue   # vain painikkeen tai tulon toiminnot
        for k in t.get("kohteet") or [{}]:   # osoitetta ei voi lukea: toiminto on silti olemassa
            kohde = laite_isannasta(k.get("isanta"))
            suorat.append({"tulo": t.get("cid") if isinstance(t.get("cid"), int) else None, "kohde": kohde or "muu",
                           "kanava": _kanava(k.get("parametrit"), k.get("metodi")) if kohde else None})
    return {
        "laite_id": laite_id,
        "gen": kooste.get("gen") if isinstance(kooste.get("gen"), int) else None,
        "tulot": [{"id": i["id"], "tyyppi": i.get("tyyppi") if i.get("tyyppi") in ("button", "switch", "analog", "count") else None, "pois": i.get("kaytossa") is False,
                   **({"kaanteinen": i["kaanteinen"]} if isinstance(i.get("kaanteinen"), bool) else {})}
                  for i in kooste.get("inputit") or []],
        "releet": [{"id": k["id"], "in_mode": k.get("in_mode") if isinstance(k.get("in_mode"), str) and k["in_mode"].isidentifier() and len(k["in_mode"]) <= 20 else None}
                   for k in kooste.get("kytkimet") or []],
        "suorat": suorat[:40],
        "toiminnot_luettu": kooste.get("toiminnot_luettu") is True,
    }


async def lue_yksi(entry, laite_id, laite_isannasta, aikaraja=AIKARAJA_S) -> dict:
    """Yksi laite → {laite: {...}} tai {ohitettu: {laite_id, syy}}. Ei heitä."""
    if (getattr(entry, "data", None) or {}).get("sleep_period"):
        return {"ohitettu": {"laite_id": laite_id, "syy": "nukkuu"}}
    data = getattr(entry, "runtime_data", None)
    rpc = getattr(getattr(data, "rpc", None), "device", None)
    block = getattr(getattr(data, "block", None), "device", None)
    laite = rpc or block
    if laite is None or not getattr(laite, "initialized", False) or getattr(laite, "connected", True) is False:
        return {"ohitettu": {"laite_id": laite_id, "syy": "ei_yhteytta"}}
    try:
        try:
            vastaus = await asyncio.wait_for(rpc.call_rpc("Webhook.List") if rpc is not None else block.http_request("get", "settings/actions"), aikaraja)
        except Exception:  # noqa: BLE001 — vanha laiteohjelma, suojattu tai hidas laite: muistissa oleva tieto silti
            vastaus = None
        if rpc is not None:
            kooste = rpc_kooste(None, None, getattr(rpc, "gen", None), None, None, getattr(rpc, "config", None), vastaus)
        else:
            kooste = block_kooste(None, None, None, None, getattr(block, "settings", None), vastaus)
        return {"laite": tiivista(kooste, laite_id, laite_isannasta)}
    except Exception:  # noqa: BLE001 — yksi laite ei kaada muita, eikä virheen teksti (voi sisältää osoitteen) lähde
        return {"ohitettu": {"laite_id": laite_id, "syy": "virhe"}}


async def lue_era(entryt, laite_idt, tiedot, aikaraja=AIKARAJA_S) -> dict:
    """entryt = kaikki Shelly-entryt, laite_idt = {entry_id: HA:n laitetunnus}."""
    alku, maara = rajat(tiedot)
    kaikki = sorted(entryt, key=lambda e: str(e.entry_id))[:MAKS_LAITTEITA]
    isannat = {}
    for e in kaikki:
        data = getattr(e, "runtime_data", None)
        for osa in ("rpc", "block"):
            ip = getattr(getattr(getattr(data, osa, None), "device", None), "ip_address", None)
            if ip and laite_idt.get(e.entry_id):
                isannat[str(ip)] = laite_idt[e.entry_id]
    era = kaikki[alku:alku + maara]
    tulokset = await asyncio.gather(*(lue_yksi(e, laite_idt.get(e.entry_id), lambda i: isannat.get(str(i or "")), aikaraja) for e in era))
    return {"yhteensa": len(kaikki), "alku": alku, "luettu": len(era),
            "laitteet": [t["laite"] for t in tulokset if "laite" in t], "ohitetut": [t["ohitettu"] for t in tulokset if "ohitettu" in t]}
