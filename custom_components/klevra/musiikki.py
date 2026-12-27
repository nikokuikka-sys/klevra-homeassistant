"""🎵 MUSIC ASSISTANT -LIITOS KLEVRASTA (HALLINTA 57, Niko 17.12.2026 klo 7.49, video: «saisiko sen liitoksen toimimaan
sovelluksesta käsin»).

Ennen (HALLINTA 52) sovellus pyysi `sovellus_asenna`-tehtävän ja odotti sitä 180 s. Se ei valmistunut:
  · varaston lisäyksen aikaraja oli aiohasupervisorin oletus 10 s (git-kloonaus Raspberryllä kestää kauemmin),
  · asennus odotti koko imagen latauksen hallintasilmukassa (minuutteja, muut tehtävät seisoivat),
  · Music Assistant -integraatiota ei lisätty koskaan, joten `musiikki_soittolistat` palautti aina `ma: false`.

Nyt `musiikki_liita` käynnistää TAUSTATYÖN ja palaa heti; `musiikki_tila` kertoo vaiheen ja viimeisimmän virheen:
  varasto → asennetaan → kaynnistyy → integraatio → kayttoonotto → spotify → valmis.
Integraatio lisätään vahvistamalla Home Assistantin oma löytö (MA-sovellus ilmoittaa itsensä, flow odottaa vaiheessa
`hassio_confirm`); jos löytöä ei tule, aloitetaan integraation oma user-flow «käytä sovellusta» -valinnalla.
Music Assistantin käyttöönotto ja Spotify-kirjautuminen tehdään MA:n omassa näkymässä (monivaiheinen ohjattu toiminto
MA:n omalla tunnistautumisella); sovellus avaa sen toimivalla linkillä (`supervisor_addon`, ei poistettua
`supervisor_ingress`-linkkiä).

🔴 Asennetaan VAIN Music Assistant (kiinteä slug), ja vain kun sen varaston osoite täsmää (`kauppa.suositeltu`).
`vaihe()` on puhdas ja testattu.
"""
from __future__ import annotations

import asyncio
import time

from . import kauppa

MA_SLUG = "d5369777_music_assistant"
DOMAIN = "music_assistant"
#: Kuinka kauan odotetaan Home Assistantin omaa löytöä käynnistyksen jälkeen, ennen kuin aloitetaan oma flow.
LOYTO_ODOTUS_S = 120
LOYTO_VALI_S = 5
#: ⏳ HALLINTA 108 (Nikon Musiikki-kortti jäi jumiin «integraatio»-vaiheeseen): kun integraation oma flow jatkaa itse («kesken»),
#: odotetaan MA-integraation latautumista tämä aika ja sen jälkeen kerrotaan syy, ettei kortti pyöri ikuisesti.
INTEGRAATIO_ODOTUS_S = 180
#: Taustatyö saa olla samassa vaiheessa enintään tämän ajan: sen jälkeen peruutetaan ja uusi yritys sallitaan.
TYO_AIKARAJA_S = 600
VAIHEET = ("asentamatta", "varasto", "asennetaan", "pysaytetty", "kaynnistyy", "integraatio", "kayttoonotto", "spotify",
           "valmis")

#: Taustatyön tila (yksi kerrallaan). Ei pysy uudelleenkäynnistyksen yli, eikä tarvitse: tila luetaan aina Supervisorilta.
_TYO = {"vaihe": None, "virhe": None, "alku": None, "tehtava": None, "vaihe_alku": None}


def _vaihda_vaihe(v):
    """Aseta taustatyön vaihe ja kirjaa sen alkuhetki (aikarajaa varten)."""
    _TYO["vaihe"] = v
    _TYO["vaihe_alku"] = time.time() if v else None


class MusiikkiVirhe(Exception):
    def __init__(self, syy, tiedot=None):
        super().__init__(syy)
        self.tiedot = tiedot or {}


def vaihe(asennettu: bool, tila: str | None, integraatio: bool, kayttoonotto_valmis, spotify, tyon_vaihe=None) -> str:
    """Todellinen vaihe. `kayttoonotto_valmis` ja `spotify`: None = ei tiedossa (integraatio ei ladattu)."""
    if not asennettu:
        return tyon_vaihe if tyon_vaihe in ("varasto", "asennetaan") else "asentamatta"
    if tila != "started":
        return "kaynnistyy" if tyon_vaihe else "pysaytetty"
    if not integraatio:
        return "integraatio"
    if kayttoonotto_valmis is False:
        return "kayttoonotto"
    if not spotify:
        return "spotify"
    return "valmis"


def selko(e: Exception) -> dict:
    """Virhe sovellukselle: syykoodi + Supervisorin tai Home Assistantin oma viesti (esim. levytila)."""
    if isinstance(e, (MusiikkiVirhe, kauppa.KauppaVirhe)):
        return {"syy": str(e), **{k: v for k, v in (e.tiedot or {}).items() if isinstance(v, (str, int, bool))}}
    if isinstance(e, asyncio.TimeoutError):
        return {"syy": "musiikki_aikaraja"}
    return {"syy": "musiikki_virhe", "viesti": (str(e) or type(e).__name__)[:300]}


def _a(x, nimi, oletus=None):
    if isinstance(x, dict):
        return x.get(nimi, oletus)
    return getattr(x, nimi, oletus)


def _arvo(x):
    v = getattr(x, "value", x)
    return None if v is None else str(v)


# ── Home Assistant -kerros ───────────────────────────────────────────────────

async def _sovellus(c):
    """(asennettu, tila). Varasto puuttuu → (False, None)."""
    try:
        s = await c.store.addon_info(MA_SLUG)
    except Exception:  # noqa: BLE001 — varastoa ei vielä ole
        return False, None
    if not _a(s, "installed"):
        return False, None
    try:
        return True, _arvo(_a(await c.addons.addon_info(MA_SLUG), "state"))
    except Exception:  # noqa: BLE001
        return True, None


def _merkinta(hass):
    """Käytössä oleva music_assistant-merkintä (ei poistettu käytöstä) tai None."""
    for e in hass.config_entries.async_entries(DOMAIN):
        if not getattr(e, "disabled_by", None):
            return e
    return None


def _ma_tiedot(merkinta):
    """(ladattu, käyttöönotto valmis, Spotify lisätty). Integraation asiakas: entry.runtime_data.mass."""
    if merkinta is None or _arvo(getattr(merkinta, "state", None)) != "loaded":
        return False, None, None
    mass = getattr(getattr(merkinta, "runtime_data", None), "mass", None)
    if mass is None:
        return True, None, None
    info = getattr(mass, "server_info", None)
    valmis = getattr(info, "onboard_done", None) if info is not None else None
    try:
        spotify = any(getattr(p, "domain", None) == "spotify" and getattr(p, "available", True) is not False for p in (getattr(mass, "providers", None) or []))
    except Exception:  # noqa: BLE001
        spotify = None
    return True, valmis, spotify


def _aikaraja(nyt=None):
    """⏱ Taustatyö yli `TYO_AIKARAJA_S` samassa vaiheessa: peruuta ja kirjaa `musiikki_aikaraja`, jolloin `liita` sallii uuden yrityksen."""
    t = _TYO["tehtava"]
    if not t or t.done() or not _TYO["vaihe_alku"]:
        return False
    if (nyt or time.time()) - _TYO["vaihe_alku"] <= TYO_AIKARAJA_S:
        return False
    t.cancel()
    _TYO.update(tehtava=None, vaihe=None, vaihe_alku=None, virhe={"syy": "musiikki_aikaraja"})
    return True


#: 🩺 HALLINTA N (Home 1 antaa): MA-lisäosan sisäinen osoite (Supervisorin DNS: slug alaviivat → viivat). Vain julkinen /info, ei tunnuksia.
MA_INFO_URL = "http://d5369777-music-assistant:8095/info"
MA_INFO_AIKARAJA_S = 3


def flow_tiedot(hass):
    """HA:n oma music_assistant-flow: {step_id, tyyppi, lahde} tai None. Ei flow_id:tä eikä kontekstin muuta sisältöä."""
    try:
        lista = list(hass.config_entries.flow.async_progress_by_handler(DOMAIN))
    except Exception:  # noqa: BLE001
        return None
    if not lista:
        return None
    f = lista[0]
    lahde = (f.get("context") or {}).get("source")
    return {"step_id": str(f.get("step_id") or "")[:60] or None,
            "tyyppi": str(_arvo(f.get("type")) or "")[:30] or None,
            "lahde": str(lahde)[:30] if lahde else None}


async def ma_info(hass):
    """MA-lisäosan julkinen /info: {saavutettavissa, onboard_done, versio}. Vain nämä kentät; sisältöä ei lokiteta.
    saavutettavissa None = ei voitu yrittää, False = ei vastannut, True = vastasi."""
    try:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        istunto = async_get_clientsession(hass)
    except Exception:  # noqa: BLE001
        return {"saavutettavissa": None, "onboard_done": None, "versio": None}
    try:
        async with asyncio.timeout(MA_INFO_AIKARAJA_S):
            async with istunto.get(MA_INFO_URL) as r:
                if r.status != 200:
                    return {"saavutettavissa": True, "onboard_done": None, "versio": None}
                d = await r.json(content_type=None)
    except Exception:  # noqa: BLE001
        return {"saavutettavissa": False, "onboard_done": None, "versio": None}
    d = d if isinstance(d, dict) else {}
    ob = d.get("onboard_done")
    versio = d.get("server_version") or d.get("version")
    return {"saavutettavissa": True, "onboard_done": ob if isinstance(ob, bool) else None,
            "versio": str(versio)[:40] if isinstance(versio, (str, int, float)) and not isinstance(versio, bool) else None}


def odottaa_syy(v, ma, flow, ladattu, kayttoonotto, spotify):
    """Selkokielinen koodi, mitä käyttäjän pitää tehdä (sovellus kertoo): ma_onboarding | ma_kirjautuminen | spotify | None.
    Puhdas funktio. Ei arvata: tuntematon tila → None.
      ma_onboarding    MA:n oma käyttöönotto kesken (onboard_done false, joko MA:n /infosta tai ladatusta integraatiosta)
      ma_kirjautuminen MA on käyttöönotettu mutta HA:n integraatio ei lataudu (flow odottaa tai integraatiota ei ole): HA-kirjautuminen MA:ssa
      spotify          integraatio ladattu ja käyttöönotettu, Spotify puuttuu"""
    if v == "valmis":
        return None
    if kayttoonotto is False or (ma or {}).get("onboard_done") is False:
        return "ma_onboarding"
    if v == "integraatio" and not ladattu and ((ma or {}).get("onboard_done") is True or flow is not None):
        return "ma_kirjautuminen"
    if v == "spotify" and ladattu and kayttoonotto is not False:
        return "spotify"
    return None


async def tila(hass, tiedot=None, c=None) -> dict:
    c = c or kauppa.asiakas(hass)
    _aikaraja()
    asennettu, t = await _sovellus(c)
    ladattu, valmis, spotify = _ma_tiedot(_merkinta(hass))
    # Lähde voi olla määritetty mutta pois pelistä (kirjautuminen vanhentunut, moottori estetty): silloin Spotify ei ole liitetty, vaikka listat näkyvät.
    from . import soittosyy

    lahde = await soittosyy.spotify_lahde(hass) if ladattu else {"tila": "ei_tiedossa", "syy": None}
    if lahde["tila"] in ("kirjautuminen", "virhe", "pois", "puuttuu"):
        spotify = False
    toiminto = None if spotify or not ladattu or valmis is False else {"puuttuu": "spotify_aloita", "kirjautuminen": "spotify_uudelleen", "virhe": "spotify_uudelleen"}.get(lahde["tila"])
    # Kaiuttimet Spotify-sovelluksen laitelistassa (spotify.py). Nappi vain, kun lähde toimii ja kytkin on päällä.
    from . import spotify as sp

    connect = None
    if spotify and (getattr(hass, "data", None) or {}).get(sp.KYTKIN) is True:
        try:
            connect = await sp.connect_tila(hass)
        except Exception:  # noqa: BLE001 — lisätieto ei kaada tilaa
            connect = {"tila": "ei_tiedossa", "kaiuttimia": 0, "puuttuu": 0}
    connect_toiminto = "spotify_connect" if connect and connect["puuttuu"] and connect["tila"] in ("puuttuu", "kunnossa") else None
    kaynnissa = bool(_TYO["tehtava"]) and not _TYO["tehtava"].done()
    v = vaihe(asennettu, t, ladattu, valmis, spotify, _TYO["vaihe"] if kaynnissa else None)
    nyt = time.time()
    # 🩺 Diagnostiikka (vain luku): MA:n /info haetaan vain, kun lisäosa on käynnissä.
    ma = await ma_info(hass) if asennettu and t == "started" else {"saavutettavissa": None, "onboard_done": None, "versio": None}
    flow = flow_tiedot(hass)
    # Kentät lisätty (HALLINTA 108); vanhat säilyvät ennallaan. `odottaa`: vaihe «integraatio» ilman työtä (esim. integraation flow
    # odottaa tai lataus jäi kesken): sovellus ei näytä sitä käynnissä olevana työnä.
    return {"musiikki": {"vaihe": v, "tyo": kaynnissa, "virhe": _TYO["virhe"] if v != "valmis" else None,
                         "asennettu": asennettu, "tila": t, "integraatio": ladattu, "kayttoonotto": valmis,
                         "spotify": spotify, "spotify_lahde": lahde, "spotify_toiminto": toiminto,
                         "spotify_connect": connect, "spotify_connect_toiminto": connect_toiminto, "slug": MA_SLUG,
                         "tyo_alku": _TYO["alku"] if kaynnissa else None,
                         "tyo_ika_s": int(max(0, nyt - _TYO["alku"])) if kaynnissa and _TYO["alku"] else None,
                         "vaihe_ika_s": int(max(0, nyt - _TYO["vaihe_alku"])) if kaynnissa and _TYO["vaihe_alku"] else None,
                         "odottaa": v == "integraatio" and not kaynnissa,
                         "flow": flow, "ma": ma, "odottaa_syy": odottaa_syy(v, ma, flow, ladattu, valmis, spotify)}}


async def _integraatio(hass, odota_s=LOYTO_ODOTUS_S, vali_s=LOYTO_VALI_S):
    """Vahvista Home Assistantin oma löytö (`hassio_confirm`) tai aloita integraation user-flow sovelluksella."""
    flow = hass.config_entries.flow
    kierrokset = max(1, int(odota_s // max(vali_s, 0.001)) + 1)
    for i in range(kierrokset):
        if _merkinta(hass) is not None:
            return "olemassa"
        for f in flow.async_progress_by_handler(DOMAIN):
            if f.get("step_id") == "hassio_confirm":
                r = await flow.async_configure(f["flow_id"], {})
                if _arvo(r.get("type")) == "abort" and r.get("reason") != "already_configured":
                    raise MusiikkiVirhe("musiikki_integraatio_keskeytyi", {"peruste": str(r.get("reason") or "")[:80]})
                return "vahvistettu"
        if i < kierrokset - 1:
            await asyncio.sleep(vali_s)
    # Löytöä ei tullut: integraation oma flow, valinta «käytä Music Assistant -sovellusta». Kesken oleva user-flow
    # (esim. edellinen liitos odottaa MA:n käyttöönottoa) jatkaa itse: ei toista rinnalle.
    if any((f.get("context") or {}).get("source") == "user" for f in flow.async_progress_by_handler(DOMAIN)):
        return "kesken"
    r = await flow.async_init(DOMAIN, context={"source": "user"})
    if _arvo(r.get("type")) == "form" and r.get("step_id") == "on_supervisor":
        r = await flow.async_configure(r["flow_id"], {"use_app": True})
    tyyppi = _arvo(r.get("type"))
    if tyyppi == "create_entry":
        return "lisatty"
    if tyyppi in ("show_progress", "show_progress_done", "external", "external_done"):
        return "kesken"   # integraatio jatkaa itse (käynnistys tai MA:n käyttöönotto); tila näkyy `musiikki_tila`ssa
    if tyyppi == "abort":
        if r.get("reason") == "already_configured":
            return "olemassa"
        raise MusiikkiVirhe("musiikki_integraatio_keskeytyi", {"peruste": str(r.get("reason") or "")[:80]})
    # Tuntematon lomake (vanha Home Assistant kysyy osoitetta): ei arvata, flow pois ja syy sovellukselle.
    if r.get("flow_id"):
        try:
            flow.async_abort(r["flow_id"])
        except Exception:  # noqa: BLE001
            pass
    raise MusiikkiVirhe("musiikki_integraatio_kasin", {"vaihe": str(r.get("step_id") or "")[:40]})


async def _aja(hass, c, odota_s=LOYTO_ODOTUS_S, vali_s=LOYTO_VALI_S, integraatio_odotus_s=INTEGRAATIO_ODOTUS_S):
    try:
        _vaihda_vaihe("varasto")
        try:
            s = await c.store.addon_info(MA_SLUG)
        except Exception:  # noqa: BLE001 — varasto puuttuu: lisätään (vain tämä, pitkällä aikarajalla)
            await kauppa.lisaa_varasto(c, MA_SLUG)
            s = await c.store.addon_info(MA_SLUG)
        repo = str(_a(s, "repository") or "")
        # 🔴 Sama portti kuin kaupassa: suositeltu vain, kun varaston osoite täsmää (Home 5, #96).
        if not kauppa.suositeltu(MA_SLUG, await kauppa._repo_url(c, repo)):
            raise MusiikkiVirhe("musiikki_varasto_ei_tasmaa")
        if not _a(s, "installed"):
            _vaihda_vaihe("asennetaan")
            await c.store.install_addon(MA_SLUG)   # ei aikarajaa (aiohasupervisor), taustatyössä
        try:
            from aiohasupervisor.models import AddonBoot, AddonsOptions

            await c.addons.set_addon_options(MA_SLUG, AddonsOptions(boot=AddonBoot.AUTO))
        except Exception:  # noqa: BLE001 — automaattinen käynnistys on mukavuus
            pass
        _vaihda_vaihe("kaynnistyy")
        _asennettu, t = await _sovellus(c)
        if t != "started":
            await c.addons.start_addon(MA_SLUG)
        _vaihda_vaihe("integraatio")
        if await _integraatio(hass, odota_s, vali_s) == "kesken":
            # Integraation oma flow jatkaa itse. Odotetaan MA-integraation latautumista; ellei se lataudu, syy näkyviin (ei ikuista «integraatio»-tilaa).
            kierrokset = max(1, int(integraatio_odotus_s // max(vali_s, 0.001)))
            for _ in range(kierrokset):
                if _ma_tiedot(_merkinta(hass))[0]:   # ladattu (ei pelkkä merkintä)
                    break
                await asyncio.sleep(vali_s)
            else:
                _TYO["virhe"] = {"syy": "musiikki_integraatio_odottaa", "viesti": "Music Assistant odottaa käyttöönottoa. Avaa Music Assistant."}
        _vaihda_vaihe(None)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 — syy talteen, sovellus näyttää sen
        _TYO["virhe"] = selko(e)
        _vaihda_vaihe(None)


async def liita(hass, tiedot=None, c=None, odota_s=LOYTO_ODOTUS_S, vali_s=LOYTO_VALI_S,
                integraatio_odotus_s=INTEGRAATIO_ODOTUS_S) -> dict:
    """Käynnistä liitos taustalle (jos tarpeen) ja palauta tila heti."""
    c = c or kauppa.asiakas(hass)
    nyt = await tila(hass, c=c)
    if nyt["musiikki"]["tyo"] or nyt["musiikki"]["vaihe"] not in ("asentamatta", "pysaytetty", "integraatio"):
        return nyt
    _TYO.update(vaihe="varasto", virhe=None, alku=time.time(), vaihe_alku=time.time())
    tyo = _aja(hass, c, odota_s, vali_s, integraatio_odotus_s)
    luo = getattr(hass, "async_create_background_task", None)
    _TYO["tehtava"] = luo(tyo, "klevra_musiikki_liita") if luo else asyncio.ensure_future(tyo)
    return await tila(hass, c=c)
