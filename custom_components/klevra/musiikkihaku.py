"""🎵 KAPPALEIDEN HAKU JA SOITTOJONO (Niko 27.12.2026: «hakea kappaleita Klevrasta ja lisätä jonoon»).

`musiikki_haku` {haku: 2–80 merkkiä, raja ≤ 25} → {ma, tulokset: [{uri, nimi, alarivi, laji, kuva|null}]}
`musiikki_jono` {entity_id} → {nyt: {nimi, alarivi}|null, seuraavat: [{nimi, alarivi}] (≤ 20), yhteensa}

Home Assistantin omat palvelut music_assistant.search ja .get_queue (muodot luettu 2026.12.3:n vastauksista). Vain luku.
🔴 Tulokseen pääsee vain osoite, jonka `play_media` hyväksyisi (MEDIA_URI). 🔴 Hakutekstiä ei kirjata lokiin.
🔴 Kuva vain julkisesta https-osoitteesta: Music Assistantin oma kuvaosoite on kodin sisäverkossa.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from .const import MEDIA_URI

MA = "music_assistant"
HAKU_MIN, HAKU_MAX, RAJA_MAX, SEURAAVIA = 2, 80, 25, 20
LAJIT = (("tracks", "track"), ("artists", "artist"), ("albums", "album"), ("playlists", "playlist"), ("radio", "radio"))
_LAHDE = re.compile(r"^spotify--[A-Za-z0-9_-]{1,40}://")


class HakuVirhe(Exception):
    pass


def osoite(uri):
    """Soitettava osoite tai None. Tilin oma tunnus (spotify--abc://…) on sama sisältö kuin spotify://…"""
    u = _LAHDE.sub("spotify://", str(uri or ""))
    return u if re.fullmatch(MEDIA_URI, u) else None


def kuva(x):
    """Julkinen https-osoite tai None."""
    x = (x.get("path") or x.get("url")) if isinstance(x, dict) else x
    if not isinstance(x, str) or len(x) > 500:
        return None
    try:
        o = urlsplit(x)
        nimi = o.hostname or ""
        if o.scheme != "https" or o.username or o.port not in (None, 443) or "." not in nimi or nimi.endswith((".local", ".lan", ".home", ".internal", ".arpa")):
            return None
        try:
            ipaddress.ip_address(nimi)
            return None
        except ValueError:
            return x
    except ValueError:
        return None


def _nimet(x):
    return ", ".join(str(a["name"]) for a in (x.get("artists") or []) if isinstance(a, dict) and a.get("name"))[:80]


def rivi(x):
    """{nimi, alarivi}. Kappaleella alarivi on «Artisti · Albumi», muilla artisti. Puuttuva on tyhjä merkkijono."""
    nimi = str(x.get("name") or "")
    if x.get("version"):
        nimi += f" ({x['version']})"
    albumi = x.get("album") if isinstance(x.get("album"), dict) else {}
    return {"nimi": nimi[:120], "alarivi": " · ".join(o for o in (_nimet(x), str(albumi.get("name") or "")[:80]) if o)}


def hakutulokset(vastaus, raja):
    """Kappaleet ensin. Muille lajeille jää aina tilaa: enintään kolme kutakin, loput kappaleille."""
    lajit, nahty = {}, set()
    for avain, laji in LAJIT:
        rivit = lajit[laji] = []
        for x in (vastaus or {}).get(avain) or []:
            u = osoite(x.get("uri")) if isinstance(x, dict) and x.get("name") else None
            if u is None or u in nahty:
                continue
            nahty.add(u)
            # Kappaleella ei aina ole omaa kuvaa: albumin kansi
            k = kuva(x.get("image")) or kuva((x.get("album") or {}).get("image") if isinstance(x.get("album"), dict) else None)
            rivit.append({"uri": u, **rivi(x), "laji": laji, "kuva": k})
    muut = [r for _a, laji in LAJIT[1:] for r in lajit[laji][:3]][:raja // 2]
    kappaleet = lajit["track"][:raja - len(muut)]
    ulos = kappaleet + muut
    loput = [r for _a, laji in LAJIT[1:] for r in lajit[laji] if r not in muut]
    return ulos + loput[:raja - len(ulos)]


def jonorivi(x):
    """Jonon alkio → rivi. Tiedot ovat kappaleessa (media_item); radiossa vain alkion nimi."""
    if not isinstance(x, dict):
        return None
    r = rivi(x["media_item"]) if isinstance(x.get("media_item"), dict) else {"nimi": "", "alarivi": ""}
    r["nimi"] = r["nimi"] or str(x.get("name") or "")[:120]
    return r if r["nimi"] else None


def _merkinta(hass):
    return next((e for e in hass.config_entries.async_entries(MA) if str(getattr(e.state, "value", e.state)) == "loaded"), None)


async def hae(hass, tiedot):
    haku = " ".join(tiedot["haku"].split()) if isinstance(tiedot.get("haku"), str) else ""
    raja = tiedot.get("raja", RAJA_MAX)
    if not HAKU_MIN <= len(haku) <= HAKU_MAX or not haku.isprintable() or isinstance(raja, bool) or not isinstance(raja, int) or not 1 <= raja <= RAJA_MAX:
        raise HakuVirhe("haku_ei_kelpaa")
    m = _merkinta(hass)
    if m is None:
        return {"ma": False, "tulokset": []}
    try:
        v = await hass.services.async_call(MA, "search", {"config_entry_id": m.entry_id, "name": haku, "media_type": [laji for _a, laji in LAJIT], "limit": raja},
                                           blocking=True, return_response=True)
    except Exception:  # noqa: BLE001 — virheessä voi olla hakuteksti
        raise HakuVirhe("music_assistant_virhe") from None
    return {"ma": True, "tulokset": hakutulokset(v, raja)}


async def jono(hass, tiedot, jaettu=None):
    from . import soittovuoro

    eid = str(tiedot.get("entity_id") or "")
    s = soittovuoro.hae(hass)
    if s.merkinta(eid) is None or (jaettu is not None and not jaettu(eid)):
        raise HakuVirhe("soitin_ei_kelpaa")
    # Ryhmän jono on johtajalla.
    eid = s.johtaja(eid, jaettu or (lambda _e: True))

    async def kysy(**lisa):
        v = await hass.services.async_call(MA, "get_queue", {"entity_id": eid, **lisa}, blocking=True, return_response=True)
        return (v or {}).get(eid) or {}

    try:
        q = await kysy()
    except Exception:  # noqa: BLE001 — soittimella ei ole jonoa
        return {"nyt": None, "seuraavat": [], "yhteensa": 0}
    nyt = jonorivi(q.get("current_item"))
    i = q.get("current_index")
    rivit = None
    try:
        rivit = (await kysy(limit=SEURAAVIA, offset=i + 1 if isinstance(i, int) else 0)).get("queue_items")
    except Exception:  # noqa: BLE001 — vanha Home Assistant ei tunne rajausta: vain seuraava kappale
        pass
    if rivit is None:
        rivit = [q.get("next_item")]
    maara = q.get("items")
    return {"nyt": nyt, "seuraavat": [r for r in map(jonorivi, rivit[:SEURAAVIA]) if r], "yhteensa": maara if isinstance(maara, int) else 0}
