"""HTTP: ingress-sivu ja JSON-rajapinta (docs/RAJAPINTA.md)."""

from __future__ import annotations

import hmac
import ipaddress
import json
import logging
from pathlib import Path

from aiohttp import web

from .kuulutus import lue_wav
from .virheet import Virhe

_LOKI = logging.getLogger(__name__)

SIVU = Path(__file__).parent / "sivu"
JSON_MAX = 64 * 1024
AANI_MAX = 12 * 1024 * 1024       # 60 s, 48 kHz, stereo = 11,5 Mt
AVAIN_MIN = 32


def _virhe(v):
    return web.json_response({"virhe": v.json()}, status=v.http)


def valikerros(asetukset):
    verkko = ipaddress.ip_network(asetukset.sisaverkko)

    def sallittu(pyynto):
        """Vain Supervisorin välityspalvelin, tai sisäverkko oikealla avaimella. Otsakkeisiin (X-Forwarded-For) ei luoteta."""
        lahde = pyynto.remote or ""
        if lahde in asetukset.ingress:
            return
        try:
            sisalla = ipaddress.ip_address(lahde) in verkko
        except ValueError:
            sisalla = False
        if not sisalla or not pyynto.path.startswith("/api/"):
            raise Virhe("ei_lupaa")
        annettu = pyynto.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if len(asetukset.avain) < AVAIN_MIN or not hmac.compare_digest(annettu.encode("utf-8", "surrogateescape"), asetukset.avain.encode()):
            raise Virhe("ei_lupaa", http=401)

    @web.middleware
    async def kerros(pyynto, handler):
        try:
            sallittu(pyynto)
            if pyynto.method not in ("GET", "HEAD") and pyynto.content_type not in (
                    ("application/json", "audio/wav") if pyynto.path == "/api/v1/kuulutus" else ("application/json",)):
                raise Virhe("vaara_pyynto", "Pyynnön sisältötyyppi ei kelpaa.", http=415)
            vastaus = await handler(pyynto)
        except Virhe as v:
            vastaus = _virhe(v)
        except web.HTTPRequestEntityTooLarge:
            vastaus = _virhe(Virhe("vaara_pyynto", "Pyyntö on liian suuri.", http=413))
        except web.HTTPNotFound:
            vastaus = _virhe(Virhe("ei_loydy", "Osoitetta ei löydy."))
        except web.HTTPMethodNotAllowed:
            vastaus = _virhe(Virhe("vaara_pyynto", "Toimintoa ei ole.", http=405))
        except web.HTTPException:
            raise
        except Exception:  # noqa: BLE001
            _LOKI.exception("Pyyntö %s %s kaatui", pyynto.method, pyynto.path)
            vastaus = _virhe(Virhe("sisainen"))
        vastaus.headers.setdefault("Cache-Control", "no-store")
        vastaus.headers["X-Content-Type-Options"] = "nosniff"
        return vastaus
    return kerros


async def _runko(pyynto):
    raaka = await pyynto.content.read(JSON_MAX + 1)
    while raaka and len(raaka) <= JSON_MAX and (lisaa := await pyynto.content.read(JSON_MAX + 1)):
        raaka += lisaa
    if len(raaka) > JSON_MAX:
        raise Virhe("vaara_pyynto", "Pyyntö on liian suuri.", http=413)
    if not raaka:
        return {}
    try:
        o = json.loads(raaka)
    except ValueError:
        raise Virhe("vaara_pyynto", "Pyyntö ei ole kelvollista JSONia.") from None
    if not isinstance(o, dict):
        raise Virhe("vaara_pyynto")
    return o


def _teksti(o, kentta, pakollinen=False):
    arvo = o.get(kentta, "")
    if not isinstance(arvo, str):
        raise Virhe("vaara_pyynto", f"Kenttä {kentta} ei kelpaa.")
    arvo = " ".join("".join(m if m.isprintable() else " " for m in arvo).split())
    if pakollinen and not arvo:
        raise Virhe("vaara_pyynto", "Anna kaiuttimelle nimi.")
    if len(arvo) > 40:
        raise Virhe("vaara_pyynto", f"{'Nimi' if kentta == 'nimi' else 'Huone'} on liian pitkä (enintään 40 merkkiä).")
    return arvo


def _luku(o, kentta, ala, yla):
    arvo = o[kentta]
    if isinstance(arvo, bool) or not isinstance(arvo, int) or not ala <= arvo <= yla:
        raise Virhe("vaara_pyynto", f"Arvo {kentta} on oltava kokonaisluku {ala}–{yla}.")
    return arvo


async def _kuulutus(p):
    """(laji, ääni, voimakkuus, kohteet)."""
    aani = None
    if p.content_type == "audio/wav":
        aani, o = lue_wav(await p.read()), dict(p.query)
        if "voimakkuus" in o:
            o["voimakkuus"] = int(o["voimakkuus"]) if o["voimakkuus"].isdecimal() else None
    else:
        o = {**p.query, **await _runko(p)}
    laji = o.get("laji")
    palo = laji == "palo"
    try:
        voimakkuus = _luku(o, "voimakkuus", 1, 100) if "voimakkuus" in o else None
        kohteet = o.get("kaiuttimet")
        if isinstance(kohteet, str):
            kohteet = [x for x in kohteet.split(",") if x]
        if kohteet is not None and not (isinstance(kohteet, list) and all(isinstance(x, str) for x in kohteet)):
            raise Virhe("vaara_pyynto", "Kaiuttimet on lista tunnuksia.")
    except Virhe:
        if not palo:
            raise
        voimakkuus = kohteet = None
    return laji, aani, voimakkuus, kohteet


def sovellus(palvelu):
    app = web.Application(middlewares=[valikerros(palvelu.asetukset)], client_max_size=AANI_MAX)
    r = web.RouteTableDef()

    def kaiutin(k):
        return web.json_response({"kaiutin": k.json()})

    def tehtava(t):
        return web.json_response({"tehtava": t.json()}, status=202)

    @r.get("/")
    async def sivu(_p):
        v = web.FileResponse(SIVU / "index.html")
        v.headers["Content-Security-Policy"] = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; "
                                                "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
        return v

    @r.get("/terveys")
    async def terveys(_p):
        return web.json_response({"ok": True})

    @r.get("/api/v1/tila")
    async def tila(_p):
        return web.json_response(palvelu.tila())

    @r.post("/api/v1/haku")
    async def haku(p):
        o = await _runko(p)
        kesto = _luku(o, "kesto_s", 10, 60) if "kesto_s" in o else 30
        return tehtava(palvelu.hae(kesto, _teksti(o, "sovitin") or None))

    @r.get("/api/v1/tehtavat/{id}")
    async def tehtava_lue(p):
        return web.json_response({"tehtava": palvelu.tehtava(p.match_info["id"]).json()})

    @r.delete("/api/v1/tehtavat/{id}")
    async def tehtava_peru(p):
        return web.json_response({"tehtava": (await palvelu.peru(p.match_info["id"])).json()})

    @r.post("/api/v1/kaiuttimet")
    async def liita(p):
        o = await _runko(p)
        return tehtava(palvelu.liita(_teksti(o, "osoite"), _teksti(o, "nimi", True), _teksti(o, "huone"), o.get("ylita_suositus") is True,
                                     _teksti(o, "sovitin") or None))

    @r.get("/api/v1/kaiuttimet/{t}")
    async def lue(p):
        return kaiutin(palvelu.kaiutin(p.match_info["t"]))

    @r.patch("/api/v1/kaiuttimet/{t}")
    async def muuta(p):
        o, m = await _runko(p), {}
        if "nimi" in o:
            m["nimi"] = _teksti(o, "nimi", True)
        if "huone" in o:
            m["huone"] = _teksti(o, "huone")
        if "voimakkuus" in o:
            m["voimakkuus"] = _luku(o, "voimakkuus", 0, 100)
        if "viive_ms" in o:
            m["viive_ms"] = _luku(o, "viive_ms", 0, 2000)
        if "mykistetty" in o:
            if not isinstance(o["mykistetty"], bool):
                raise Virhe("vaara_pyynto", "Mykistys on true tai false.")
            m["mykistetty"] = o["mykistetty"]
        if not m:
            raise Virhe("vaara_pyynto", "Muutettavaa ei annettu.")
        return kaiutin(await palvelu.muuta(p.match_info["t"], m))

    @r.delete("/api/v1/kaiuttimet/{t}")
    async def unohda(p):
        o, t = await _runko(p), p.match_info["t"]
        palvelu.kaiutin(t)
        if o.get("vahvistus") is not True:
            raise Virhe("vahvista")
        await palvelu.unohda(t)
        return web.json_response({"poistettu": t})

    @r.post("/api/v1/kaiuttimet/{t}/yhdista")
    async def yhdista(p):
        return tehtava(palvelu.yhdista(p.match_info["t"]))

    @r.post("/api/v1/kaiuttimet/{t}/katkaise")
    async def katkaise(p):
        return kaiutin(await palvelu.katkaise(p.match_info["t"]))

    @r.post("/api/v1/kaiuttimet/{t}/kokeile")
    async def kokeile(p):
        return kaiutin(palvelu.kokeile(p.match_info["t"]))

    @r.post("/api/v1/kuulutus")
    async def kuulutus(p):
        # Palohälytys soi aina: jos puhe tai asetukset eivät kelpaa, soitetaan merkkiääni ja kerrotaan siitä vastauksessa.
        if p.query.get("laji") == "palo":
            try:
                _laji, aani, voimakkuus, _kohteet = await _kuulutus(p)
                varoitus = None
            except (Virhe, web.HTTPRequestEntityTooLarge) as v:
                aani = voimakkuus = None
                varoitus = v.viesti if isinstance(v, Virhe) else "Ääni on liian suuri."
                _LOKI.warning("Palokuulutuksen ääni ei kelpaa, soitetaan vain hälytysääni: %s", varoitus)
            return web.json_response({**palvelu.kuuluta("palo", voimakkuus, None, aani), "varoitus": varoitus})
        laji, aani, voimakkuus, kohteet = await _kuulutus(p)
        return web.json_response(palvelu.kuuluta(laji, voimakkuus, kohteet, aani))

    @r.post("/api/v1/palo/ohi")
    async def palo_ohi(_p):
        await palvelu.palo_ohi()
        return web.json_response({"palo_kaynnissa": False})

    app.add_routes(r)
    return app
