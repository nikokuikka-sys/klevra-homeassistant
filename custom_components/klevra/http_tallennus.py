"""🌐 ETÄYHTEYDEN HTTP-ASETUS HOME ASSISTANTIN UUDESSA MALLISSA (1.33.0). [Rukotie 15.12.2026, HA 2026.12.2]

Home Assistant siirsi `http:`-asetukset configuration.yaml:sta omaan tallennukseensa (Asetukset → Järjestelmä →
Verkko). YAML luetaan enää kerran (siirto), sen jälkeen se ohitetaan, ja HA näyttää korjausilmoituksen
«HTTP YAML configuration is ignored after migration». Uusi asetus otetaan käyttöön KOEKÄYTTÖNÄ (`pending`):
jos sitä ei vahvisteta (`promote`) viidessä minuutissa, HA palauttaa vanhan ja käynnistyy uudelleen.

Mitattu Rukotiessa: silta 1.28.0 kirjoitti YAML-lohkon, HA siirsi sen koekäyttöön, kukaan ei vahvistanut, ja viiden
minuutin päästä välityspalvelinasetus palautui. Tunneli nousi, mutta HA hylkäsi sen pyynnöt («Ei yhteyttä»).

Tämä moduuli:
  · `varmista(hass)`  lukee voimassa olevan (`stable`) asetuksen, lisää vain etäyhteyden tarvitsemat kentät ja tallentaa
                      sen koekäyttöön. Palauttaa "ok" (jo kunnossa), "odottaa" (tarvitaan uudelleenkäynnistys) tai None
                      (vanha HA ilman uutta mallia → käytetään YAML-polkua).
  · `vahvista_kun_toimii(hass)`  koekäytön aikana: kokeilee yhteyttä ja vahvistaa vasta, kun se toimii (28.12.2026).
                      Jos yhteys ei toimi, ei tehdä mitään ja HA palauttaa vanhan asetuksen itse.
                      🔴 Vahvistetaan vain koekäyttö, jonka Klevra on itse kirjoittanut: tallennettu `created_at` (HA:n
                      leima) täsmää JA sisältö on täsmälleen stable + Klevran kentät. Käyttäjän muutosta ei koskaan
                      vahvisteta eikä korvata.
                      Merkitön, mutta täsmälleen Klevran asetus (vanha lisäosa kirjoitti sen, ja uusi versio tuli samassa
                      käynnistyksessä) vahvistetaan vain, kun etäyhteyslisäosa on käynnissä ja julkinen osoite vie tähän kotiin.
  · `asetuksen_tila(hass)`  vaihe sovellukselle: odottaa vahvistusta, peruuntunut, kunnossa…
  Vahvistus on sama kutsu kuin HA:n oma websocket-komento `http/config/promote` (`async_promote_pending`).
  · `kunnossa(hass)`  onko käynnissä oleva asetus etäyhteydelle kelpaava.
"""
from __future__ import annotations

import asyncio
import hmac
import ipaddress
import logging
import secrets
from datetime import datetime, timedelta, timezone

_LOGGER = logging.getLogger(__name__)

VALIPALVELIN = "172.30.33.0/24"   # Supervisorin lisäosaverkko: tunnelin lisäosa tulee tästä
META = ("created_at", "error", "error_message")
EI_RAJAA = -1                     # HA:n NO_LOGIN_ATTEMPT_THRESHOLD


class Ristiriita(Exception):
    """Käyttäjä on itse kytkenyt X-Forwarded-For-tuen pois: ei muuteta."""


class MuuMuutos(Ristiriita):
    """Home Assistantissa odottaa toisen tekemä, vahvistamaton HTTP-asetuksen muutos: sitä ei korvata eikä vahvisteta."""


# ── Klevran oma merkki koekäytöstä ──────────────────────────────────────────

MERKKI_AVAIN = "klevra.http_koekaytto"
VAHTI_AVAIN = "klevra_http_vahvistus"
UUSI_AVAIN = "klevra_http_kirjoitettu"   # tällä käynnistyksellä kirjoitetun koekäytön leima
ETAYHTEYS, PORTTI = "etayhteys", "portti8123"
KOKEILUVALI_S = 5
VARA_S = 5                   # viimeinen kokeilu ennen HA:n omaa palautusta
KOE_POLKU = "/api/klevra/yhteyskoe"
KOE_AVAIN = "klevra_yhteyskoe"             # {tunniste: (vastaus, vanhenee)}, vain muistissa
KOE_IKA_S = 15
OSOITE_AVAIN = "klevra_etayhteys_osoite"  # palvelimen kertoma julkinen osoite, vain muistissa
OLETUSAIKA_S = 285           # jos HA ei kerro palautuksen hetkeä (HA:n raja on 5 min)


def _merkkivarasto(hass):
    from homeassistant.helpers.storage import Store

    return Store(hass, 1, MERKKI_AVAIN, private=True)


async def _merkki(hass) -> dict:
    m = await _merkkivarasto(hass).async_load()
    return m if isinstance(m, dict) else {}


async def _koekayton_merkki(hass, kauppa) -> dict | None:
    """Käytössä olevan koekäytön merkki, jos Klevra saa vahvistaa sen. `merkiton` = tässä kodissa ei ole koskaan ollut merkkiä, mutta
    sisältö on täsmälleen Klevran muutos: vanha lisäosa kirjoitti sen. Kun merkki on kerran tallennettu, merkitön on käyttäjän oma."""
    if not _kaytossa(hass, kauppa):
        return None
    m = await _merkkivarasto(hass).async_load()
    if m is None:
        kaytot = [ETAYHTEYS]
        if riittaa_silmukka(kauppa.pending) and not riittaa_silmukka(kauppa.stable):
            kaytot.append(PORTTI)
        m = {"luotu": kauppa.pending.get("created_at"), "kaytot": kaytot, "vahvistettu": False, "merkiton": True,
             "osoite": hass.data.get(OSOITE_AVAIN) or str(getattr(hass.config, "external_url", None) or "").rstrip("/") or None}
    return m if isinstance(m, dict) and on_oma(kauppa, m) else None


async def _merkitse(hass, kauppa, kaytto: str, osoite: str | None = None, korvattu: str | None = None) -> None:
    """Muistaa, että nyt odottava koekäyttö on Klevran. Sama koekäyttö voi palvella kahta käyttöä: silloin molempien on toimittava.
    `korvattu` = juuri korvatun oman koekäytön leima, jonka käyttö ja osoite jatkuvat."""
    luotu = (kauppa.pending or {}).get("created_at")
    vanha = await _merkki(hass)
    sama = bool(luotu) and vanha.get("luotu") in (luotu, korvattu or luotu)
    kaytot = sorted({kaytto, *(vanha.get("kaytot") or [] if sama else [])})
    await _merkkivarasto(hass).async_save({"luotu": luotu, "kaytot": kaytot, "vahvistettu": False,
                                           "osoite": osoite or (vanha.get("osoite") if sama else None)})


def _aktiivinen(kauppa) -> str:
    return str(getattr(kauppa.active_config_type, "value", kauppa.active_config_type))


def _kaytossa(hass, kauppa) -> bool:
    """HA käynnistyi juuri tällä koekäytöllä. HA:n `active_config_type` jää arvoon pending, vaikka koekäyttö vaihdettaisiin
    käynnistyksen jälkeen, joten tällä käynnistyksellä kirjoitettu ei ole käytössä."""
    if _aktiivinen(kauppa) != "pending" or not kauppa.pending:
        return False
    uusi = (getattr(hass, "data", None) or {}).get(UUSI_AVAIN)
    return uusi is None or uusi != kauppa.pending.get("created_at")


def on_oma(kauppa, merkki: dict) -> bool:
    """Odottava, virheetön koekäyttö on Klevran kirjoittama ja muuttumaton."""
    p = kauppa.pending
    return bool(p and not p.get("error") and merkki.get("luotu") and p.get("created_at") == merkki["luotu"]
                and on_klevran_muutos(kauppa.stable, p))


def _kauppa_hakija():
    try:
        from homeassistant.components.http.config import async_get_and_load_store
    except ImportError:
        return None
    return async_get_and_load_store


def ilman_meta(c) -> dict:
    return {k: v for k, v in dict(c or {}).items() if k not in META}


def _verkot(lista) -> list[str]:
    ulos = []
    for p in lista or []:
        try:
            ulos.append(str(ipaddress.ip_network(str(p), strict=False)))
        except ValueError:
            ulos.append(str(p))
    return ulos


def _kattaa(lista) -> bool:
    tarve = ipaddress.ip_network(VALIPALVELIN)
    for p in lista or []:
        try:
            n = ipaddress.ip_network(str(p), strict=False)
        except ValueError:
            continue
        if n.version == tarve.version and tarve.subnet_of(n):
            return True
    return False


def riittaa(conf) -> bool:
    c = dict(conf or {})
    return c.get("use_x_forwarded_for") is True and _kattaa(c.get("trusted_proxies"))


def tavoite(conf) -> dict:
    """Voimassa oleva asetus + etäyhteyden kentät. Muut kentät (portti, SSL, CORS…) säilyvät ennallaan.
    Käyttäjän oma kirjautumisraja ja IP-esto säilyvät; raja asetetaan viiteen vain, jos sitä ei ole."""
    c = ilman_meta(conf)
    if c.get("use_x_forwarded_for") is False and "use_x_forwarded_for" in dict(conf or {}) and c.get("trusted_proxies"):
        # Käyttäjä on määrittänyt välityspalvelimet mutta kytkenyt tuen pois: tietoinen valinta.
        raise Ristiriita("use_x_forwarded_for on asetettu pois")
    c["use_x_forwarded_for"] = True
    proksit = _verkot(c.get("trusted_proxies"))
    if not _kattaa(proksit):
        proksit.append(VALIPALVELIN)
    c["trusted_proxies"] = proksit
    if c.get("login_attempts_threshold") in (None, EI_RAJAA):
        c["login_attempts_threshold"] = 5
    c.setdefault("ip_ban_enabled", True)
    return c


SILMUKKA = "127.0.0.1/32"   # portti 8123 -välitys (portti8123.py) tulee Coreen omasta koneesta


def riittaa_silmukka(conf) -> bool:
    """HA luottaa 127.0.0.1:een välityspalvelimena (X-Forwarded-For uskotaan): portin 8123 välitys voi välittää asiakkaan oikean IP:n."""
    c = dict(conf or {})
    if c.get("use_x_forwarded_for") is not True:
        return False
    tarve = ipaddress.ip_network(SILMUKKA)
    for p in c.get("trusted_proxies") or []:
        try:
            n = ipaddress.ip_network(str(p), strict=False)
        except ValueError:
            continue
        if n.version == tarve.version and tarve.subnet_of(n):
            return True
    return False


def tavoite_silmukka(conf) -> dict:
    """Etäyhteyden tavoite + 127.0.0.1 luotettuna välityspalvelimena (portti 8123 rinnalle)."""
    c = tavoite(conf)
    proksit = _verkot(c.get("trusted_proxies"))
    if not riittaa_silmukka({"use_x_forwarded_for": True, "trusted_proxies": proksit}):
        proksit.append(SILMUKKA)
    c["trusted_proxies"] = proksit
    return c


def _vertailtava(c) -> dict:
    x = ilman_meta(c)
    if "trusted_proxies" in x:
        x["trusted_proxies"] = sorted(_verkot(x["trusted_proxies"]))
    return {k: (str(getattr(v, "value", v)) if k == "ssl_profile" else v) for k, v in x.items()}


def on_klevran_muutos(stable, pending) -> bool:
    """Onko koekäytössä täsmälleen Klevran muutos (stable + etäyhteyden kentät), ei mitään muuta."""
    if not pending:
        return False
    try:
        p = _vertailtava(pending)
        return _vertailtava(tavoite(stable)) == p or _vertailtava(tavoite_silmukka(stable)) == p
    except Ristiriita:
        return False


async def _koekayttoon(hass, kauppa, uusi: dict, kelpaa, kaytto: str, osoite: str | None) -> str:
    """Yhteinen kirjoitus: "odottaa" = tarvitaan uudelleenkäynnistys, "ok" = koekäyttö on jo käynnissä."""
    pending, korvattu = kauppa.pending, None
    if pending and not pending.get("error"):
        if on_klevran_muutos(kauppa.stable, pending) and kelpaa(pending):
            # Täsmälleen ne arvot, joita juuri pyydettiin. Vahvistus vasta, kun yhteys toimii.
            await _merkitse(hass, kauppa, kaytto, osoite)
            if _kaytossa(hass, kauppa):
                aloita_vahvistus(hass)
                return "ok"
            return "odottaa"
        # Käynnissä olevaa koekäyttöä ei vaihdeta, vaikka se olisi oma: HA:n ajastettu palautus kohdistuisi uuteen.
        if not on_oma(kauppa, await _merkki(hass)) or _kaytossa(hass, kauppa):
            raise MuuMuutos("HTTP-asetuksessa on vahvistamaton muutos")
        korvattu = pending.get("created_at")
    from homeassistant.components.http.config import HTTP_STORAGE_SCHEMA

    uusi = dict(HTTP_STORAGE_SCHEMA(uusi))
    await kauppa.async_set_pending({**uusi, "created_at": None, "error": None, "error_message": None})
    hass.data[UUSI_AVAIN] = (kauppa.pending or {}).get("created_at")
    await _merkitse(hass, kauppa, kaytto, osoite, korvattu)
    return "odottaa"


async def varmista(hass, osoite: str | None = None) -> str | None:
    hae = _kauppa_hakija()
    if hae is None:
        return None
    kauppa = await hae(hass)
    if riittaa(kauppa.stable):
        return "ok"
    tulos = await _koekayttoon(hass, kauppa, tavoite(kauppa.stable), riittaa, ETAYHTEYS, osoite)  # nostaa Ristiriita
    if tulos == "odottaa":
        _LOGGER.info("Klevra-etäyhteys: http-asetus koekäyttöön, uudelleenkäynnistys ottaa sen käyttöön")
    return tulos


async def peru_oma(hass) -> bool:
    """Käyttöönotto epäonnistui ennen uudelleenkäynnistystä: Klevran oma, vielä käyttämätön muutos pois.
    Jos sama muutos odottaa myös portin 8123 käyttöön, se jää, ja vain etäyhteyden osuus poistuu.
    True = uutta mallia käyttävä HA, uudelleenkäynnistystä ei tarvita."""
    hae = _kauppa_hakija()
    if hae is None:
        return False
    kauppa = await hae(hass)
    merkki = await _merkki(hass)
    if on_oma(kauppa, merkki) and not _kaytossa(hass, kauppa):
        if PORTTI in (merkki.get("kaytot") or []):
            await _merkkivarasto(hass).async_save({**merkki, "kaytot": [PORTTI], "osoite": None})
        else:
            await kauppa.async_set_pending(None)
            await _merkkivarasto(hass).async_save({})
    return True


# ── Vahvistus vasta, kun yhteys toimii ──────────────────────────────────────

def _rekisteroi_koe(hass) -> None:
    """Kirjautumaton polku yhteyden kokeiluun. Vastaa vain juuri nyt kokeiltavaan kertakäyttöiseen tunnisteeseen; muuten 404, sama kuin olematon polku."""
    if hass.data.get(KOE_AVAIN) is not None:
        return
    from aiohttp import web
    from homeassistant.components.http import HomeAssistantView

    kokeet: dict = {}

    class YhteyskoeNakyma(HomeAssistantView):
        url = KOE_POLKU + "/{tunniste}"
        name = "api:klevra:yhteyskoe"
        requires_auth = False  # kokeilija on Home Assistant itse julkisen osoitteen kautta; vastauksessa vain kokeilun oma satunnaisluku

        async def get(self, request, tunniste):
            vastaus, vanhenee = kokeet.pop(tunniste, (None, 0))
            if vastaus is None or hass.loop.time() > vanhenee:
                raise web.HTTPNotFound
            return web.Response(text=vastaus, headers={"Cache-Control": "no-store"})

    hass.http.register_view(YhteyskoeNakyma())
    hass.data[KOE_AVAIN] = kokeet


async def _vastaako(hass, perus: str) -> bool:
    """Osoite vie juuri tähän Home Assistantiin: se palauttaa satunnaisluvun, jonka vain tämä käynnistys tietää.
    Jos HA ei luota välityspalvelimeen, se vastaa 400; suljettu tunneli antaa 5xx ja vieras koti 404."""
    import aiohttp
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    _rekisteroi_koe(hass)
    kokeet, tunniste, odotettu = hass.data[KOE_AVAIN], secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    kokeet[tunniste] = (odotettu, hass.loop.time() + KOE_IKA_S)
    try:
        async with async_get_clientsession(hass).get(f"{perus}{KOE_POLKU}/{tunniste}", allow_redirects=False, timeout=aiohttp.ClientTimeout(total=10)) as v:
            return v.status == 200 and hmac.compare_digest(await v.content.read(200), odotettu.encode())
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
        return False
    finally:
        kokeet.pop(tunniste, None)


async def _toimii(hass, merkki: dict) -> bool:
    """Jokaisen käytön, jota varten asetus kirjoitettiin, on toimittava. Tuntematon käyttö tai osoite = ei toimi."""
    kaytot = merkki.get("kaytot") or []
    for k in kaytot:
        if k == ETAYHTEYS:
            from .etayhteys import OSOITE

            osoite = str(merkki.get("osoite") or "")
            if not OSOITE.match(osoite) or not await _vastaako(hass, osoite):
                return False
        elif k == PORTTI:
            from . import portti8123

            if await portti8123.kaynnista(hass) != "kaynnissa" or not await _vastaako(hass, f"http://127.0.0.1:{portti8123.PORTTI}"):
                return False
        else:
            return False
    if merkki.get("merkiton"):
        from .etayhteys import lisaosa_kaynnissa

        return bool(kaytot) and await lisaosa_kaynnissa(hass)
    return bool(kaytot)


async def vahvista_kun_toimii(hass, *, toimii=None, odota=asyncio.sleep, nyt=lambda: datetime.now(timezone.utc)) -> bool:
    """Kokeilee yhteyttä, kunnes se toimii tai HA:n oma palautus lähestyy. Vahvistaa vain Klevran oman koekäytön."""
    hae = _kauppa_hakija()
    if hae is None:
        return False
    toimii = toimii or _toimii
    kauppa = await hae(hass)
    varalta = nyt() + timedelta(seconds=OLETUSAIKA_S)
    if await _koekayton_merkki(hass, kauppa) is None:
        alussa = await _merkki(hass)
        if (kauppa.pending or {}).get("error") and kauppa.pending.get("created_at") == alussa.get("luotu"):
            _LOGGER.warning("Klevra: Home Assistant perui http-asetuksen (%s), etäyhteys tai portti 8123 ei toimi", kauppa.pending["error"])
        return False
    while True:
        merkki = await _koekayton_merkki(hass, kauppa)
        if merkki is None:
            return False                        # käyttäjä vahvisti, perui tai muutti asetusta itse
        if nyt() >= (getattr(kauppa, "revert_deadline", None) or varalta) - timedelta(seconds=VARA_S):
            _LOGGER.warning("Klevra: yhteys ei toiminut koekäytön aikana, http-asetusta ei vahvistettu. Home Assistant palauttaa vanhan")
            return False
        if await toimii(hass, merkki):
            # 🔴 Uusi tarkistus kokeilun jälkeen: asetus on voinut vaihtua sen aikana. Tästä vahvistukseen ei ole odotusta välissä.
            if not (on_oma(kauppa, merkki) and _kaytossa(hass, kauppa)):
                return False
            await kauppa.async_promote_pending()
            await _merkkivarasto(hass).async_save({**{k: v for k, v in merkki.items() if k != "merkiton"}, "vahvistettu": True})
            _LOGGER.info("Klevra: yhteys toimii, http-asetus vahvistettu")
            return True
        await odota(KOKEILUVALI_S)


def aloita_vahvistus(hass) -> None:
    """Yksi vahti kerrallaan, taustalla: ei hidasta Home Assistantin käynnistymistä."""
    vanha = hass.data.get(VAHTI_AVAIN)
    if vanha is not None and not vanha.done():
        return

    async def _aja():
        try:
            await vahvista_kun_toimii(hass)
        except Exception as e:  # noqa: BLE001  vahvistus ei saa kaataa siltaa; HA palauttaa vanhan itse
            _LOGGER.warning("Klevra: http-asetuksen vahvistus epäonnistui: %s", type(e).__name__)

    hass.data[VAHTI_AVAIN] = hass.async_create_background_task(_aja(), "klevra_http_vahvistus")


async def asetuksen_tila(hass, kaytto: str = ETAYHTEYS) -> dict:
    """Sovellukselle (ei osoitetta eikä asetuksen sisältöä): {http_vaihe, http_peruuntuu?, http_syy?}.
    kunnossa | odottaa_kaynnistysta | odottaa_vahvistusta | peruuntunut | muu_muutos_odottaa | puuttuu | vanha_malli"""
    hae = _kauppa_hakija()
    if hae is None:
        return {"http_vaihe": "vanha_malli"}
    kauppa, merkki = await hae(hass), await _merkki(hass)
    pending = kauppa.pending or {}
    oma_kaytto = kaytto in (merkki.get("kaytot") or [])
    if (riittaa if kaytto == ETAYHTEYS else riittaa_silmukka)(kauppa.stable):
        return {"http_vaihe": "kunnossa"}
    if on_oma(kauppa, merkki) and oma_kaytto and not _kaytossa(hass, kauppa):
        return {"http_vaihe": "odottaa_kaynnistysta"}
    koe = await _koekayton_merkki(hass, kauppa)       # 🔴 sama tarkistus kuin vahvistuksessa: tila ei saa väittää muuta kuin vahti tekee
    if koe is not None and kaytto in koe["kaytot"]:
        raja = getattr(kauppa, "revert_deadline", None)
        return {"http_vaihe": "odottaa_vahvistusta", "http_peruuntuu": raja.isoformat() if raja else None}
    if pending and not pending.get("error"):
        return {"http_vaihe": "muu_muutos_odottaa"}
    if oma_kaytto and merkki.get("luotu"):
        sama = pending.get("created_at") == merkki["luotu"]
        syy = {"not_promoted": "ei_vahvistettu", "apply_failed": "ei_kelvannut"}.get(pending.get("error"), "virhe") if sama else "poistettu"
        return {"http_vaihe": "peruuntunut", "http_syy": syy}
    return {"http_vaihe": "puuttuu"}


async def kunnossa(hass) -> bool | None:
    """Käynnissä oleva asetus kelpaa etäyhteydelle? None = vanha HA (käytä YAML-tarkistusta)."""
    hae = _kauppa_hakija()
    if hae is None:
        return None
    kauppa = await hae(hass)
    kaytossa = kauppa.pending if _kaytossa(hass, kauppa) else kauppa.stable
    return riittaa(kaytossa)


async def salli_silmukka(hass) -> str | None:
    """Lisää 127.0.0.1:n luotetuksi välityspalvelimeksi (koekäyttöön, uudelleenkäynnistys ottaa käyttöön).
    "ok" (jo kunnossa), "odottaa" (tarvitaan uudelleenkäynnistys) tai None (vanha HA ilman uutta mallia).
    Nostaa Ristiriita, jos käyttäjä on itse kytkenyt X-Forwarded-For-tuen pois."""
    hae = _kauppa_hakija()
    if hae is None:
        return None
    kauppa = await hae(hass)
    if riittaa_silmukka(kauppa.stable):
        return "ok"
    tulos = await _koekayttoon(hass, kauppa, tavoite_silmukka(kauppa.stable), riittaa_silmukka, PORTTI, None)
    if tulos == "odottaa":
        _LOGGER.info("Klevra: http-asetus koekäyttöön (127.0.0.1 luotettu välityspalvelin), uudelleenkäynnistys ottaa sen käyttöön")
    return tulos


async def silmukka_kunnossa(hass) -> bool | None:
    """Käynnissä oleva asetus luottaa 127.0.0.1:een? None = vanha HA (ei tietoa)."""
    hae = _kauppa_hakija()
    if hae is None:
        return None
    kauppa = await hae(hass)
    kaytossa = kauppa.pending if _kaytossa(hass, kauppa) else kauppa.stable
    return riittaa_silmukka(kaytossa)
