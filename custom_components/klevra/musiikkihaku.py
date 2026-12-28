"""🎵 KAPPALEIDEN HAKU JA SOITTOJONO (Niko 27.12.2026: «hakea kappaleita Klevrasta ja lisätä jonoon»).

`musiikki_haku` {haku: 2–80 merkkiä, raja ≤ 25} → {ma, tulokset: [{uri, nimi, alarivi, laji, kuva|null}]}
`musiikki_jono` {entity_id} → {nyt: {nimi, alarivi, tunnus, kuva|null}|null, seuraavat: [sama muoto] (≤ 20), yhteensa}
`musiikki_lista` {uri: soittolista tai albumi, alku, raja ≤ 50} → {ma, kappaleet: [{uri, nimi, alarivi, kesto_s|null, kuva|null}], alku, lisaa, yhteensa|null}

Home Assistantin omat palvelut music_assistant.search ja .get_queue (muodot luettu 2026.12.3:n vastauksista). Vain luku.
🔴 Tulokseen pääsee vain osoite, jonka `play_media` hyväksyisi (MEDIA_URI). 🔴 Hakutekstiä ei kirjata lokiin.
🔴 Kuva vain julkisesta https-osoitteesta: Music Assistantin oma kuvaosoite (/imageproxy) on kodin sisäverkossa ja kertoo tiedostopolun ja tilin tunnuksen.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
from urllib.parse import urlsplit

from .const import MEDIA_URI

MA = "music_assistant"
HAKU_MIN, HAKU_MAX, RAJA_MAX, SEURAAVIA = 2, 80, 25, 20
SIVU_MAX, ALKU_MAX, LISTA_S = 50, 20_000, 11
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
        if "/imageproxy" in o.path or o.scheme != "https" or o.username or o.port not in (None, 443) or "." not in nimi or nimi.endswith((".local", ".lan", ".home", ".internal", ".arpa")):
            return None
        try:
            ipaddress.ip_address(nimi)
            return None
        except ValueError:
            return x
    except ValueError:
        return None


def kansi(x):
    """Rivin kuva Home Assistantin palvelun vastauksesta. Kappaleella ei aina ole omaa kuvaa: albumin kansi."""
    albumi = x.get("album") if isinstance(x.get("album"), dict) else {}
    return kuva(x.get("image")) or kuva(albumi.get("image"))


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
            rivit.append({"uri": u, **rivi(x), "laji": laji, "kuva": kansi(x)})
    muut = [r for _a, laji in LAJIT[1:] for r in lajit[laji][:3]][:raja // 2]
    kappaleet = lajit["track"][:raja - len(muut)]
    ulos = kappaleet + muut
    loput = [r for _a, laji in LAJIT[1:] for r in lajit[laji] if r not in muut]
    return ulos + loput[:raja - len(ulos)]


def jonorivi(x):
    """Jonon alkio → rivi. Tiedot ovat kappaleessa (media_item); radiossa vain alkion nimi."""
    if not isinstance(x, dict):
        return None
    media = x["media_item"] if isinstance(x.get("media_item"), dict) else {}
    r = rivi(media)
    r["nimi"] = r["nimi"] or str(x.get("name") or "")[:120]
    tunnus = x.get("queue_item_id")
    return {**r, "tunnus": tunnus if isinstance(tunnus, str) and tunnus else None, "kuva": kansi(media)} if r["nimi"] else None


def listarivi(x):
    """Listan tai albumin kappale → rivi, tai None (ei voi soittaa). Muoto on Music Assistantin oma: kuvat ovat kentässä metadata.images."""
    u = osoite(x.get("uri")) if isinstance(x, dict) and x.get("name") and x.get("media_type") == "track" else None
    if u is None or (x.get("provider_mappings") and not any(m.get("available", True) for m in x["provider_mappings"])):
        return None
    albumi = x.get("album") if isinstance(x.get("album"), dict) else {}
    kuvat = [k for o in (x, albumi) for k in (((o.get("metadata") or {}).get("images") or []) + [o.get("image")])]
    kesto = x.get("duration")
    return {"uri": u, **rivi(x), "kesto_s": round(kesto) if isinstance(kesto, (int, float)) and kesto > 0 else None, "kuva": next((k for k in map(kuva, kuvat) if k), None)}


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


async def lista(hass, tiedot):
    """Soittolistan tai albumin kappaleet sivuittain. 🔴 `alku` laskee listan rivejä, ei palautettuja: rivi, jota ei voi soittaa, jää pois."""
    osat = re.fullmatch(r"(spotify|library):(?://)?(playlist|album)[:/]([A-Za-z0-9_-]+)", str(tiedot.get("uri") or ""))
    alku, raja = tiedot.get("alku", 0), tiedot.get("raja", SIVU_MAX)
    luvut = all(isinstance(x, int) and not isinstance(x, bool) for x in (alku, raja))
    if osat is None or not re.fullmatch(MEDIA_URI, tiedot["uri"]) or not luvut or not 0 <= alku <= ALKU_MAX or not 1 <= raja <= SIVU_MAX:
        raise HakuVirhe("lista_ei_kelpaa")
    m = _merkinta(hass)
    if m is None:
        return {"ma": False, "kappaleet": [], "alku": alku, "lisaa": False, "yhteensa": None}
    lahde, laji, tunnus = osat.groups()
    try:
        async with asyncio.timeout(LISTA_S):
            v = await m.runtime_data.mass.send_command(f"music/{laji}s/{laji}_tracks", item_id=tunnus, provider_instance_id_or_domain=lahde, limit=raja + 1, offset=alku)
    except Exception as e:  # noqa: BLE001 — virheessä voi olla listan nimi
        raise HakuVirhe("lista_ei_loydy" if getattr(e, "error_code", None) == 2 else "music_assistant_virhe") from None
    v = v if isinstance(v, list) else []
    if len(v) > raja + 1:            # vanha Music Assistant ei tunne sivutusta: koko lista tuli kerralla
        v = v[alku:]
    lisaa = len(v) > raja
    return {"ma": True, "kappaleet": [r for r in map(listarivi, v[:raja]) if r], "alku": alku, "lisaa": lisaa,
            "yhteensa": None if lisaa or (alku and not v) else alku + len(v)}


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
