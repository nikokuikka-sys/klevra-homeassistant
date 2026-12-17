"""🛍 SOVELLUSKAUPPA (klevra-home, Niko 16.12.2026 ~22.20: «Löysin Home Assistantista tällaisen lisäosan (Spotify Connect,
Community App). Pystyykö näitä sovelluksia selaamaan myös Klevra-sovelluksen kautta?»).

Home Assistantin Supervisorin kauppa (store/addons) Klevran kautta: selaus haulla ja ryhmittäin, sovelluksen tiedot (README
tiivistettynä, luokitus), asennus, käynnistys, pysäytys ja automaattinen käynnistys. Asetuksia (options) EI kirjoiteta:
sovellus antaa linkin Home Assistantiin.

🔴 TURVALLISUUS:
  · Viralliset (Home Assistantin oma repositorio `core`) ja Klevran suosittelemat (`SUOSITELLUT`) asennetaan suoraan.
  · Muut (yhteisön repositoriot) vain, kun sovellus kertoo käyttäjän vahvistaneen («Yhteisön sovellus, ei Klevran
    tarkistama»). Ilman vahvistusta hylkäys `vahvistus_tarvitaan` + luokitus, jotta sovellus voi näyttää sen.
  · Käynnistys, pysäytys ja automaattinen käynnistys vain asennetuille; Klevran oma lisäosa ja Supervisorin sisäiset eivät
    ole tällä reitillä hallittavissa.
`ryhma()`, `rivi()`, `suodata()`, `tiivista()` ja `asennus_lupa()` ovat puhtaita ja testattuja.
"""
from __future__ import annotations

import re

#: Home Assistantin virallinen repositorio Supervisorissa.
VIRALLINEN_REPO = "core"
#: Klevran suosittelemat (tarkistettu): radioiden edellytykset, MQTT ja yleisimmät yhteisön sovellukset.
SUOSITELLUT = (
    "core_matter_server", "core_mosquitto", "core_openthread_border_router", "core_zwave_js", "core_samba", "core_ssh",
    "core_configurator", "a0d7b954_vscode", "45df7312_zigbee2mqtt",
)
#: Suosittelemat, joiden varasto ei ole Supervisorissa valmiina: slug → virallinen varasto ja näytettävä nimi/kuvaus.
#: Kauppa näyttää rivin jo ennen varastoa, ja `asenna` lisää VAIN tämän varaston, jos slugia ei löydy.
#: 🔴 Suositeltu VAIN, kun slug JA varaston osoite täsmäävät (`suositeltu`): slugin etuliite on vain 32 bittiä
#: (sha1(URL)[:8]), ja paikallinen tai väärennetty varasto voi tuottaa saman nimen (Home 5, #96).
#: 🎵 HALLINTA 52 (Niko 16.12.2026 ~22.30, hyväksytty kysymyksestä: «Music Assistant sallittu»).
SUOSITELLUT_VARASTOT = {
    "d5369777_music_assistant": {
        "varasto": "https://github.com/music-assistant/home-assistant-addon",
        "nimi": "Music Assistant Server",
        "kuvaus": "Spotify ja muut musiikkipalvelut kodin kaiuttimiin (Cast, Sonos, AirPlay). Spotify vaatii Premiumin.",
    },
}
LISTA_MAX = 300
#: Varaston lisäys (git-kloonaus) Supervisorissa: HALLINTA 57, ei oletuksen 10 s.
VARASTO_AIKARAJA_S = 300
README_MAX = 4000
KUVAKE_MAX = 60_000
HAKU_MAX = 60
SLUG = re.compile(r"[a-z0-9_]{1,64}")
#: Ei hallittavissa tältä reitiltä (oma silta toimii HA:n sisällä; nämä ovat Supervisorin omia palveluita).
KIELLETYT = frozenset({"klevra"})


class KauppaVirhe(Exception):
    def __init__(self, syy, tiedot=None):
        super().__init__(syy)
        self.tiedot = tiedot or {}


def tarkista_slug(slug) -> str:
    s = str(slug or "")
    if not SLUG.fullmatch(s) or s in KIELLETYT:
        raise KauppaVirhe("sovellus_ei_kelpaa")
    return s


def _url(u) -> str:
    return str(u or "").strip().rstrip("/").lower().removesuffix(".git")


def suositeltu(slug: str, repo_url: str | None = None) -> bool:
    """Klevran suosittelema: tarkistettu luettelo TAI SUOSITELLUT_VARASTOT-rivi, jonka varaston osoite täsmää."""
    if slug in SUOSITELLUT:
        return True
    v = SUOSITELLUT_VARASTOT.get(slug)
    return bool(v) and bool(_url(repo_url)) and _url(repo_url) == _url(v["varasto"])


def ryhma(slug: str, repositorio: str, repo_url: str | None = None) -> str:
    if suositeltu(slug, repo_url):
        return "suositellut"
    if repositorio == VIRALLINEN_REPO:
        return "viralliset"
    return "yhteiso"


def _a(x, nimi, oletus=None):
    if isinstance(x, dict):
        return x.get(nimi, oletus)
    return getattr(x, nimi, oletus)


def _str(x):
    v = getattr(x, "value", x)
    return None if v is None else str(v)


def rivi(addon, repo_nimet: dict, tilat: dict, repo_urlit: dict | None = None) -> dict:
    """Kaupan sovellus (StoreAddon) → Klevran rivi. `tilat`: asennettujen slug → tila (InstalledAddon.state)."""
    slug, repo = str(_a(addon, "slug") or ""), str(_a(addon, "repository") or "")
    asennettu = bool(_a(addon, "installed"))
    return {
        "slug": slug,
        "nimi": str(_a(addon, "name") or slug)[:80],
        "kuvaus": str(_a(addon, "description") or "")[:200],
        "versio": _a(addon, "version"),
        "uusin": _a(addon, "version_latest"),
        "asennettu": asennettu,
        "tila": tilat.get(slug) if asennettu else None,
        "paivitys": bool(_a(addon, "update_available")) and asennettu,
        "repositorio": repo,
        "repo_nimi": str(repo_nimet.get(repo) or repo)[:80],
        "ryhma": ryhma(slug, repo, (repo_urlit or {}).get(repo)),
        "kuvake": bool(_a(addon, "icon")),
        "edistynyt": bool(_a(addon, "advanced")),
        "saatavilla": bool(_a(addon, "available", True)),
    }


def suodata(rivit: list, haku: str | None = None, ryhma_: str | None = None) -> list:
    """Haku nimestä, kuvauksesta ja slugista (kirjainkoko ei merkitse); ryhmä «asennetut» tai rivin ryhmä."""
    q = str(haku or "").strip().lower()[:HAKU_MAX]
    ulos = []
    for r in rivit:
        if ryhma_ == "asennetut" and not r["asennettu"]:
            continue
        if ryhma_ in ("suositellut", "viralliset", "yhteiso") and r["ryhma"] != ryhma_:
            continue
        if q and q not in (r["nimi"] + " " + r["kuvaus"] + " " + r["slug"]).lower():
            continue
        ulos.append(r)
    jarjestys = {"suositellut": 0, "viralliset": 1, "yhteiso": 2}
    ulos.sort(key=lambda r: (not r["asennettu"], jarjestys.get(r["ryhma"], 3), r["nimi"].lower()))
    return ulos[:LISTA_MAX]


def tiivista(teksti: str | None, maksimi: int = README_MAX) -> str | None:
    """README tiivistettynä: HTML-kommentit ja kuvat pois, tyhjät rivit tiivistetään, katkaisu kappaleen rajalle."""
    if not teksti:
        return None
    t = re.sub(r"<!--.*?-->", "", str(teksti), flags=re.S)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
    t = re.sub(r"<img[^>]*>", "", t, flags=re.I)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    if len(t) <= maksimi:
        return t
    katko = t.rfind("\n\n", 0, maksimi)
    return t[: katko if katko > maksimi // 2 else maksimi].rstrip() + "\n\n…"


def asennus_lupa(slug: str, repositorio: str, vahvistettu: bool, luokitus=None, repo_url: str | None = None):
    """Saako asentaa? Viralliset ja suositellut suoraan; yhteisön vain vahvistettuna. Palauttaa None tai heittää."""
    if ryhma(slug, repositorio, repo_url) in ("viralliset", "suositellut"):
        return None
    if vahvistettu is True:
        return None
    raise KauppaVirhe("vahvistus_tarvitaan", {"slug": slug, "luokitus": luokitus, "repositorio": repositorio})


# ── Home Assistant -kerros ───────────────────────────────────────────────────

def asiakas(hass):
    if "hassio" not in set(getattr(hass.config, "components", set()) or set()):
        raise KauppaVirhe("ei_supervisoria")
    try:
        from homeassistant.components.hassio.handler import get_supervisor_client
    except Exception:  # noqa: BLE001 — vanha HA ilman aiohasupervisoria
        raise KauppaVirhe("kauppa_ei_tuettu") from None
    return get_supervisor_client(hass)


def puuttuvat_suositellut(rivit: list) -> list:
    """🎵 Suositellut, joiden varasto ei vielä ole kaupassa → paikkarivi (asennus lisää varaston). Puhdas funktio."""
    olemassa = {r["slug"] for r in rivit}
    return [{"slug": slug, "nimi": v["nimi"], "kuvaus": v["kuvaus"], "versio": None, "uusin": None, "asennettu": False,
             "tila": None, "paivitys": False, "repositorio": slug.split("_", 1)[0], "ryhma": "suositellut",
             "varasto_puuttuu": True}
            for slug, v in SUOSITELLUT_VARASTOT.items() if slug not in olemassa]


async def lisaa_varasto(c, slug: str) -> bool:
    """Lisää suositellun sovelluksen virallisen varaston (vain SUOSITELLUT_VARASTOT). True = lisättiin tai ladattiin."""
    v = SUOSITELLUT_VARASTOT.get(slug)
    if not v:
        return False
    varastot = [_url(_a(r, "url") or _a(r, "source")) for r in await c.store.repositories_list()]
    if _url(v["varasto"]) in varastot:
        await c.store.reload()
    else:
        # 🎵 HALLINTA 57 (Niko 17.12.2026 klo 7.49): EI `c.store.add_repository`: sen aikaraja on aiohasupervisorin oletus
        # 10 s, ja Supervisor kloonaa varaston gitillä (Raspberryllä usein yli 10 s) → TimeoutError ilman tekstiä,
        # ja sovellus näki «asennus ei valmistunut». Sama kutsu pitkällä aikarajalla.
        try:
            from aiohttp import ClientTimeout

            aika = ClientTimeout(total=VARASTO_AIKARAJA_S)
        except ImportError:  # testit ilman aiohttp:tä
            aika = VARASTO_AIKARAJA_S
        await c._client.post("store/repositories", json={"repository": v["varasto"]}, timeout=aika)
    return True


async def kauppa(hass, tiedot: dict, c=None) -> dict:
    c = c or asiakas(hass)
    lisat = await c.store.addons_list()
    repolista = await c.store.repositories_list()
    repot = {str(_a(r, "slug")): str(_a(r, "name") or "") for r in repolista}
    urlit = {str(_a(r, "slug")): str(_a(r, "url") or _a(r, "source") or "") for r in repolista}
    tilat = {}
    try:
        tilat = {str(_a(a, "slug")): _str(_a(a, "state")) for a in await c.addons.list()}
    except Exception:  # noqa: BLE001 — tila puuttuu, lista silti
        pass
    rivit = [rivi(a, repot, tilat, urlit) for a in lisat if str(_a(a, "slug") or "") not in KIELLETYT]
    yhteensa = len(rivit)   # kaupan oikeat sovellukset; paikkarivit eivät kasvata lukua
    rivit += puuttuvat_suositellut(rivit)   # 🎵 HALLINTA 52: Music Assistant näkyy ennen varastoa
    ryhma_ = tiedot.get("ryhma") if tiedot.get("ryhma") in ("asennetut", "suositellut", "viralliset", "yhteiso") else None
    lista = suodata(rivit, tiedot.get("haku"), ryhma_)
    # 🔴 Avain `kauppa`, ei `sovellukset`: sovelluksen tulosmallissa `sovellukset` on jo vanhan toiminnon (eri muoto).
    return {"kauppa": lista, "yhteensa": yhteensa, "naytetaan": len(lista)}


async def _repo_url(c, repo: str) -> str | None:
    """Varaston osoite Supervisorilta; puuttuu → None (ei suositeltu: varovainen suunta)."""
    try:
        for r in await c.store.repositories_list():
            if str(_a(r, "slug")) == repo:
                return str(_a(r, "url") or _a(r, "source") or "")
    except Exception:  # noqa: BLE001
        pass
    return None


async def tiedot(hass, tiedot_: dict, c=None) -> dict:
    slug = tarkista_slug(tiedot_.get("slug"))
    c = c or asiakas(hass)
    try:
        s = await c.store.addon_info(slug)
    except Exception:  # noqa: BLE001 — 🎵 suositeltu ilman varastoa: perustiedot ilman README:tä
        if slug not in SUOSITELLUT_VARASTOT:
            raise
        v = SUOSITELLUT_VARASTOT[slug]
        return {"sovellus": {"slug": slug, "nimi": v["nimi"], "kuvaus": v["kuvaus"], "asennettu": False,
                             "repositorio": slug.split("_", 1)[0], "ryhma": "suositellut", "varasto_puuttuu": True,
                             "readme": None, "kuvake": False, "asetukset_url": "/hassio/addon/%s/info" % slug}}
    repo = str(_a(s, "repository") or "")
    ulos = {
        "slug": slug, "nimi": _a(s, "name"), "kuvaus": _a(s, "description"), "versio": _a(s, "version"),
        "uusin": _a(s, "version_latest"), "asennettu": bool(_a(s, "installed")), "repositorio": repo,
        "ryhma": ryhma(slug, repo, await _repo_url(c, repo)),
        "luokitus": _a(s, "rating"), "url": _a(s, "url"), "ingress": bool(_a(s, "ingress")),
        "readme": tiivista(_a(s, "long_description")), "kuvake": bool(_a(s, "icon")),
        "taysi_paasy": bool(_a(s, "full_access")), "allekirjoitettu": bool(_a(s, "signed")),
        "asetukset_url": "/hassio/addon/%s/config" % slug,
    }
    if ulos["asennettu"]:
        try:
            i = await c.addons.addon_info(slug)
            ulos.update(tila=_str(_a(i, "state")), automaattinen=_str(_a(i, "boot")) == "auto",
                        vahti=bool(_a(i, "watchdog")), asetukset=sorted((_a(i, "options") or {}).keys())[:40])
        except Exception:  # noqa: BLE001
            pass
    return {"sovellus": ulos}


async def kuvake(hass, tiedot_: dict, c=None) -> dict:
    """Sovelluksen kuvake base64:nä (≤ 60 kt), tai `kuvake: null`."""
    import base64

    slug = tarkista_slug(tiedot_.get("slug"))
    c = c or asiakas(hass)
    try:
        from aiohasupervisor.const import ResponseType

        r = await c._client.get("store/addons/%s/icon" % slug, response_type=ResponseType.STREAM)
        data = await r.data.read(KUVAKE_MAX + 1)
    except Exception:  # noqa: BLE001 — kuvake ei ole välttämätön
        return {"kuvake": {"slug": slug, "base64": None}}
    if not data or len(data) > KUVAKE_MAX:
        return {"kuvake": {"slug": slug, "base64": None}}
    return {"kuvake": {"slug": slug, "base64": base64.b64encode(data).decode()}}


async def asenna(hass, tiedot_: dict, c=None) -> dict:
    slug = tarkista_slug(tiedot_.get("slug"))
    c = c or asiakas(hass)
    try:
        s = await c.store.addon_info(slug)
    except Exception:  # noqa: BLE001 — 🎵 suositellun varasto puuttuu: lisätään se (vain tämä) ja yritetään kerran uudelleen
        if not await lisaa_varasto(c, slug):
            raise
        s = await c.store.addon_info(slug)
    repo = str(_a(s, "repository") or "")
    asennus_lupa(slug, repo, tiedot_.get("vahvistettu") is True, _a(s, "rating"), await _repo_url(c, repo))
    oli = bool(_a(s, "installed"))
    if not oli:
        await c.store.install_addon(slug)
    try:
        from aiohasupervisor.models import AddonBoot, AddonsOptions

        await c.addons.set_addon_options(slug, AddonsOptions(boot=AddonBoot.AUTO))
    except Exception:  # noqa: BLE001 — automaattinen käynnistys on mukavuus, ei asennuksen ehto
        pass
    await c.addons.start_addon(slug)
    return {"sovellus": {"slug": slug, "asennettiin": not oli, "tila": "started"}}


async def _asennettu(c, slug):
    s = await c.store.addon_info(slug)
    if not _a(s, "installed"):
        raise KauppaVirhe("sovellus_ei_asennettu")


async def kaynnista(hass, tiedot_: dict, c=None) -> dict:
    slug = tarkista_slug(tiedot_.get("slug"))
    c = c or asiakas(hass)
    await _asennettu(c, slug)
    await c.addons.start_addon(slug)
    return {"sovellus": {"slug": slug, "tila": "started"}}


async def pysayta(hass, tiedot_: dict, c=None) -> dict:
    slug = tarkista_slug(tiedot_.get("slug"))
    c = c or asiakas(hass)
    await _asennettu(c, slug)
    await c.addons.stop_addon(slug)
    return {"sovellus": {"slug": slug, "tila": "stopped"}}


async def kaynnistys_auto(hass, tiedot_: dict, c=None) -> dict:
    slug = tarkista_slug(tiedot_.get("slug"))
    if not isinstance(tiedot_.get("auto"), bool):
        raise KauppaVirhe("asetus_ei_kelpaa")
    c = c or asiakas(hass)
    await _asennettu(c, slug)
    from aiohasupervisor.models import AddonBoot, AddonsOptions

    await c.addons.set_addon_options(slug, AddonsOptions(boot=AddonBoot.AUTO if tiedot_["auto"] else AddonBoot.MANUAL))
    return {"sovellus": {"slug": slug, "automaattinen": tiedot_["auto"]}}
