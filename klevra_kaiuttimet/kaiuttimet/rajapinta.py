"""HTTP: ingress-sivu ja JSON-rajapinta (docs/RAJAPINTA.md)."""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import logging
import re
from pathlib import Path

from aiohttp import web

from . import kuulutusaanet
from .kuulutus import PALO_VALI_MAX_S, lue_wav
from .palvelu import KAIKKI
from .sointi import KENTAT, RAJA_DB
from .verkko import tama_laite
from .virheet import Virhe

_LOKI = logging.getLogger(__name__)

SIVU = Path(__file__).parent / "sivu"
JSON_MAX = 64 * 1024
AANI_MAX = 12 * 1024 * 1024       # 60 s, 48 kHz, stereo = 11,5 Mt
AVAIN_MIN = 32
WAV = ("audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave")
VALINTA = re.compile(r"[a-z0-9_]{0,30}")
AVAIN = re.compile(r"[a-z0-9_]{1,40}")
AVAIMIA_MAX = 6          # peräkkäin soitettavia kuulutuksia
LOMAKE = ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data")


def palohalytys(p):
    return p.path == "/api/v1/kuulutus" and p.method == "POST" and p.query.get("laji") == "palo"


def _aania(p):
    """Polut, joihin saa lähettää äänen."""
    return p.path == "/api/v1/kuulutus" or p.path.startswith("/api/v1/kaiuttimet/") and p.path.endswith("/kokeile")


def lomake(p):
    """Tyypit, jotka selain lähettää toiselle sivustolle kysymättä lupaa (CORS)."""
    return "Content-Type" not in p.headers or p.content_type in LOMAKE


def _virhe(v):
    return web.json_response({"virhe": v.json()}, status=v.http)


def valikerros(asetukset, kavi=lambda: None):
    verkko = ipaddress.ip_network(asetukset.sisaverkko)

    def sallittu(pyynto):
        """Vain Supervisorin välityspalvelin, tai sisäverkko ja tämä laite oikealla avaimella. Otsakkeisiin (X-Forwarded-For) ei luoteta."""
        lahde = pyynto.remote or ""
        if lahde in asetukset.ingress:
            return
        try:
            sisalla = ipaddress.ip_address(lahde) in verkko
        except ValueError:
            sisalla = False
        if not (sisalla or tama_laite(lahde)) or not pyynto.path.startswith("/api/"):
            raise Virhe("ei_lupaa")
        annettu = pyynto.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if len(asetukset.avain) < AVAIN_MIN or not hmac.compare_digest(annettu.encode("utf-8", "surrogateescape"), asetukset.avain.encode()):
            raise Virhe("ei_lupaa", http=401)
        kavi()

    @web.middleware
    async def kerros(pyynto, handler):
        try:
            sallittu(pyynto)
            if pyynto.method not in ("GET", "HEAD") and pyynto.content_type not in (
                    ("application/json", *WAV) if _aania(pyynto) else ("application/json",)):
                # Palohälytystä ei torjuta äänen muodon vuoksi. Poikkeus on selaimen sivu: tavallinen lomake ei saa laukaista hälytystä.
                if not (palohalytys(pyynto) and (pyynto.remote not in asetukset.ingress or not lomake(pyynto))):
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


def _avaimet(x):
    """Peräkkäin soitettavat kuulutukset: lista tai pilkuilla erotettuna."""
    x = [a.strip() for a in x.split(",")] if isinstance(x, str) else x or []
    if not isinstance(x, list) or len(x) > AVAIMIA_MAX or not all(isinstance(a, str) and AVAIN.fullmatch(a) for a in x):
        raise Virhe("vaara_pyynto", "Kuulutusten lista ei kelpaa.")
    return x


async def _kuulutus(p):
    """(laji, ääni, asetukset)."""
    aani = None
    if p.content_type != "application/json" and palohalytys(p) or p.content_type in WAV:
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
    huoneet = o.get("huoneet")
    if isinstance(huoneet, str):               # kyselyssä pilkulla erotettuina, kuten kaiuttimet
        huoneet = [x.strip() for x in huoneet.split(",") if x.strip()]
    asetukset = {"voimakkuus": voimakkuus, "tunnukset": kohteet, "avain": o["avain"] if isinstance(o.get("avain"), str) else None, "kieli": o.get("kieli") or "fi",
                 "avaimet": _avaimet(o.get("avaimet")) if laji not in ("palo", "vesi") else [],
                 "huoneet": [x for x in huoneet if isinstance(x, str)] if isinstance(huoneet, list) else []}
    if palo:
        asetukset.update(_palotiedot(o))
    elif laji == "vesi":
        asetukset["vali_s"] = _palotiedot(o)["vali_s"]
    return laji, aani, asetukset


def _palotiedot(o):
    """Kuulutusväli ja hälytyksen tunnus. Kelvoton arvo ohitetaan: hälytys soi silti."""
    try:
        vali = min(PALO_VALI_MAX_S, max(10, int(o.get("vali_s"))))
    except (TypeError, ValueError):
        vali = None
    return {"vali_s": vali, "halytys": str(o.get("halytys") or "")[:64]}


def sovellus(palvelu):
    app = web.Application(middlewares=[valikerros(palvelu.asetukset, palvelu.integraatio_kavi)], client_max_size=AANI_MAX)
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

    @r.get("/api/v1/syke")
    async def syke(_p):
        """Integraatio ilmoittautuu. Ilman tätä sointi menee tauolle (sointi.py)."""
        return web.json_response({"ok": True})

    @r.get("/api/v1/tila")
    async def tila(_p):
        return web.json_response(palvelu.tila())

    @r.post("/api/v1/asetukset")
    async def asetukset(p):
        """Kodin yhteiset valinnat."""
        o = await _runko(p)
        if set(o) != {"pida_laturissa"} or not isinstance(o["pida_laturissa"], bool):
            raise Virhe("vaara_pyynto", "Pidä kaiuttimet päällä laturissa on true tai false.")
        return web.json_response({"asetukset": await palvelu.aseta_yhteiset(o["pida_laturissa"])})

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

    @r.get("/api/v1/kaiuttimet/{t}/kunto")
    async def kunto(p):
        return web.json_response(palvelu.kaiutin(p.match_info["t"]).kunto())

    @r.post("/api/v1/kaiuttimet/{t}/kunto/alusta")
    async def kunto_alusta(p):
        k = palvelu.kaiutin(p.match_info["t"])
        k.aloita_mittaus_alusta("omistaja", k.sovittimen_nimi())
        return web.json_response(k.kunto())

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
        for kentta, nimi in (("mykistetty", "Mykistys"), ("pida_hereilla", "Pidä hereillä")):
            if kentta in o:
                if not isinstance(o[kentta], bool):
                    raise Virhe("vaara_pyynto", f"{nimi} on true tai false.")
                m[kentta] = o[kentta]
        if not m:
            raise Virhe("vaara_pyynto", "Muutettavaa ei annettu.")
        return kaiutin(await palvelu.muuta(p.match_info["t"], m))

    @r.post("/api/v1/kaiuttimet/{t}/sointi")
    async def sointi_aseta(p):
        o, t = await _runko(p), p.match_info["t"]
        if "vertaa" in o:
            if o["vertaa"] not in ("ennen", "nyt") or len(o) != 1:
                raise Virhe("vaara_pyynto", "Vertailu on ennen tai nyt.")
            return kaiutin(palvelu.vertaa_sointia(t, o["vertaa"] == "ennen"))
        if set(o) - {*KENTAT, "valinta"} or not set(KENTAT) <= set(o):
            raise Virhe("vaara_pyynto", "Anna basso, keskiäänet ja diskantti.")
        valinta = o.get("valinta") or ""
        if not isinstance(valinta, str) or not VALINTA.fullmatch(valinta):
            raise Virhe("vaara_pyynto", "Valinta ei kelpaa.")
        return kaiutin(await palvelu.saada_sointi(t, tuple(_luku(o, n, -RAJA_DB, RAJA_DB) for n in KENTAT), valinta))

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

    @r.post("/api/v1/kaiuttimet/{t}/siirra")
    async def siirra(p):
        o = await _runko(p)
        if not (sovitin := _teksti(o, "sovitin")):
            raise Virhe("vaara_pyynto", "Valitse sovitin.")
        return tehtava(palvelu.siirra(p.match_info["t"], sovitin, o.get("ylita_suositus") is True))

    @r.post("/api/v1/kaiuttimet/{t}/tarkista")
    async def tarkista(p):
        await _runko(p)
        return tehtava(palvelu.tarkista(p.match_info["t"]))

    @r.post("/api/v1/kaiuttimet/{t}/katkaise")
    async def katkaise(p):
        return kaiutin(await palvelu.katkaise(p.match_info["t"]))

    @r.post("/api/v1/kaiuttimet/{t}/kokeile")
    async def kokeile(p):
        puhe = lue_wav(await p.read()) if p.content_type in WAV else None
        o = dict(p.query) if puhe else await _runko(p)
        if o.get("aani") is None and p.match_info["t"] != KAIKKI:
            return kaiutin(palvelu.kokeile(p.match_info["t"]))
        return web.json_response(await palvelu.kuuntele(p.match_info["t"], o.get("aani"), o.get("kieli") or "fi", puhe))

    @r.get("/api/v1/aanet")
    async def aanet(p):
        kieli = kuulutusaanet.kieli_koodi(p.query.get("kieli") or "fi")
        if kieli is None:
            raise Virhe("vaara_pyynto", "Kieltä ei tunneta.")
        return web.json_response({"kieli": kieli, "kielet": list(kuulutusaanet.KIELET), "aanet": await asyncio.to_thread(kuulutusaanet.luettelo_ulos, kieli),
                                  "piilossa": await asyncio.to_thread(kuulutusaanet.piilossa_ulos, kieli)})

    @r.get("/api/v1/aanet/aani")
    async def aani(p):
        """Valmiit kuulutukset peräkkäin yhtenä WAV-äänenä muita soittimia varten, ilman merkkiääntä. 409 aani_puuttuu, jos yksikin puuttuu."""
        avaimet = _avaimet(p.query.get("avaimet"))
        wav = await asyncio.to_thread(kuulutusaanet.wav, avaimet, p.query.get("kieli") or "fi") if avaimet else None
        if wav is None:
            raise Virhe("aani_puuttuu")
        return web.Response(body=wav, content_type="audio/wav")

    @r.post("/api/v1/kuulutus")
    async def kuulutus(p):
        # Palohälytys soi aina: jos puhe tai asetukset eivät kelpaa, soitetaan merkkiääni ja kerrotaan siitä vastauksessa.
        if p.query.get("laji") == "palo":
            try:
                _laji, aani, asetukset = await _kuulutus(p)
                varoitus = None
            except (Virhe, web.HTTPRequestEntityTooLarge) as v:
                aani, asetukset = None, _palotiedot(p.query)
                varoitus = v.viesti if isinstance(v, Virhe) else "Ääni on liian suuri."
                _LOKI.warning("Palokuulutuksen ääni ei kelpaa, soitetaan vain hälytysääni: %s", varoitus)
            return web.json_response({**await palvelu.kuuluta("palo", aani=aani, **asetukset), "varoitus": varoitus})
        laji, aani, asetukset = await _kuulutus(p)
        return web.json_response(await palvelu.kuuluta(laji, aani=aani, **asetukset))

    @r.post("/api/v1/palo/ohi")
    async def palo_ohi(p):
        o = await _runko(p)
        await palvelu.palo_ohi(str(o["halytys"])[:64] if o.get("halytys") else None)
        return web.json_response({"palo_kaynnissa": bool(palvelu.palo_asti)})

    @r.post("/api/v1/vesi/ohi")
    async def vesi_ohi(_p):
        palvelu.vesi_ohi()
        return web.json_response({"vesi_kaynnissa": False})

    app.add_routes(r)
    return app
