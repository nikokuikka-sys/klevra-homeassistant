"""🎶 KAPPALEEN TOIMINNOT: SUOSIKIT JA OMAT SOITTOLISTAT (Niko 29.12.2026: «Rakenna Media mallikuvien mukaan», osa C).

`musiikki_omat` {} → {ma, listat: [{uri, nimi, lahde: "spotify"|"ma", kuva|null}], suosikki, spotify}, tai {tehtava} → {tulos} (kesken jääneen lisäyksen tila)
  Vain listat, joihin voi lisätä kappaleen. `spotify`: "kunnossa" | "uudelleen" (kirjautuminen on vanhentunut) | "virhe" | null (ei käytössä tässä kodissa).
`musiikki_omat_tee` {teko: "suosikki", uri} | {teko: "listalle", lista, uri} | {teko: "uusi", nimi, uri?} → {tulos, spotify, lista?, tehtava?}
  tulos: "lisatty" | "jo_listalla" | "ei_lisatty" (on jo listalla tai puuttuu Spotifysta) | "kesken" (kysy tehtävällä, jos se on mukana) | "lista_tehty" (lista syntyi ilman kappaletta).

Komennot ja oikeudet luettu Music Assistant 2.11.2:n lähdekoodista (controllers/music/media/playlists.py, controllers/music/controller.py). Home Assistantin
integraation tunnuksella on `library.write`, joka riittää kaikkeen tähän. Spotifyn oikeudet `playlist-modify-*` ja `user-library-modify` sisältyvät Music
Assistantin tavalliseen Spotify-kirjautumiseen, joten uutta lupaa ei tarvita; vanhentunut kirjautuminen pitää uusia.

🔴 Spotifyyn kirjoitetaan vain kodissa, jossa Spotify-liitos on sallittu (kytkin tulee palvelimelta). Muualla näkyvät vain Music Assistantin omat listat,
   eikä suosikkia voi lisätä, jos kodissa on Spotify-lähde: Music Assistant veisi sen myös tykättyihin.
🔴 Music Assistant vie tykkäyksen Spotifyyn taustalla eikä kerro, onnistuiko se. Siksi vastaus kertoo lähteen tilan, ei väitä vientiä valmiiksi.
🔴 Nimiä ja osoitteita ei kirjata lokiin. Virheestä palautuu vain sovittu koodi.
"""
from __future__ import annotations

import asyncio
import re

from .musiikkihaku import HakuVirhe, _merkinta, kuva, osoite
from .peruutus import vastaus

KATTO_S, SUOSIKKI_S, SEURANTA_S, KYSELY_S = 9, 6, 2.5, 0.4
LISTOJA, NIMI_MAX = 500, 80
KAPPALE = re.compile(r"^(?:spotify|library):(?://)?track[:/][A-Za-z0-9_-]{1,64}$")
LISTA = re.compile(r"^library://playlist/([0-9]{1,12})$")
TEHTAVA = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_KESKEN, _VALMIS = ("pending", "running"), ("success", "partial_success")
#: Kirjautuminen tai lupa puuttuu: LoginFailed, ProviderPermissionDenied, AuthenticationRequired, AuthenticationFailed, InvalidToken.
_LUPA_KOODIT = (6, 18, 20, 21, 23)
#: Hylätty ennen kirjoitusta: ProviderUnavailable ja InsufficientPermissions. 🔴 RetriesExhausted (16) ei kuulu tänne: se kattaa myös 502-vastauksen, jonka jälkeen lista on voinut syntyä.
_EI_KIRJOITETTU = (1, 22)
#: Tulos ei ole tiedossa: tuntematon virhe palvelimella (999 → 0), uusinnat loppuivat ja palvelu ei juuri nyt vastaa. None = yhteys katkesi.
_EPASELVA = (None, 0, 16, 17)
_LUPA_TEKSTI = re.compile(r"\b40[13]\b|insufficient client scope|token (?:expired|revoked)|login failed", re.I)


def lupa_puuttuu(koodi, teksti) -> bool:
    return koodi in _LUPA_KOODIT or bool(_LUPA_TEKSTI.search(str(teksti or "")))


def spotifyn_tila(rivit, sallittu):
    """(tila, lähteiden tunnukset, onko lähteitä). Vain `kunnossa` olevaan voi kirjoittaa. `rivit` None = ei saatu luettua."""
    from .soittosyy import lahteen_tila

    omat = [r for r in rivit or [] if isinstance(r, dict) and r.get("domain", "spotify") == "spotify"]
    if not sallittu:
        return None, [], rivit is None or bool(omat)
    kunnossa = [str(r["instance_id"]) for r in omat if r.get("instance_id") and lahteen_tila([r])["tila"] == "kunnossa"]
    tila = lahteen_tila(rivit)["tila"]
    return {"kunnossa": "kunnossa", "puuttuu": None, "kirjautuminen": "uudelleen"}.get(tila, "virhe"), kunnossa, bool(omat)


def omat(vastaus, lahteet, mina=None):
    """Music Assistantin kirjaston listat → muokattavat. `lahteet` = Spotify-lähteet, joihin saa kirjoittaa. `mina` = integraation oma tunnus."""
    ulos = []
    for x in vastaus if isinstance(vastaus, list) else []:
        if not isinstance(x, dict) or x.get("is_editable") is not True or x.get("is_dynamic") or not x.get("name") or not re.fullmatch(r"[0-9]{1,12}", str(x.get("item_id"))):
            continue
        if "track" not in (x.get("supported_mediatypes") or ["track"]):
            continue
        oikeus = x.get("access")
        if isinstance(oikeus, dict) and oikeus.get("collaborative") is not True and (not mina or oikeus.get("owner") != mina):      # toisen käyttäjän oma lista
            continue
        m = [y for y in x.get("provider_mappings") or [] if isinstance(y, dict)]
        lahde = "spotify" if any(y.get("provider_instance") in lahteet for y in m) else "ma" if any(y.get("provider_domain") == "builtin" for y in m) else None
        if lahde is None:
            continue
        kuvat = ((x.get("metadata") or {}).get("images") or []) + [x.get("image")]
        ulos.append({"uri": f"library://playlist/{x['item_id']}", "nimi": str(x["name"])[:120], "lahde": lahde, "kuva": next((k for k in map(kuva, kuvat) if k), None)})
    return ulos


def lisayksen_tulos(t):
    """Music Assistantin tehtävä → tulos. Kappale, jota ei lisätty, on siellä onnistunut tehtävä: tieto on vain tekstissä."""
    tila, teksti = t.get("status"), str(t.get("progress_text") or "")
    if tila in _KESKEN:
        return "kesken"
    if tila not in _VALMIS:
        raise HakuVirhe("spotify_uudelleen" if lupa_puuttuu(None, t.get("last_error")) else "music_assistant_virhe")
    if teksti.startswith("No new"):
        return "jo_listalla" if any("already exists" in str(r) for r in t.get("logs") or []) else "ei_lisatty"
    return "ei_lisatty" if re.match(r"Added (?:0|-\d+) ", teksti) else "lisatty"


def nimeksi(nimi):
    nimi = " ".join(nimi.split()) if isinstance(nimi, str) else ""
    if not 1 <= len(nimi) <= NIMI_MAX or not nimi.isprintable():
        raise HakuVirhe("nimi_ei_kelpaa")
    return nimi


class Kirjasto:
    """Yksi pyyntö. Kaikki komennot kulkevat Home Assistantin Music Assistant -integraation omalla yhteydellä."""

    def __init__(self, hass):
        self.hass = hass
        m = _merkinta(hass)
        self.mass = getattr(getattr(m, "runtime_data", None), "mass", None)
        self.luotu = None               # tässä pyynnössä syntynyt lista

    async def _ma(self, komento, **tiedot):
        return await vastaus(self.mass.send_command(komento, **tiedot))

    async def _avaa(self):
        from . import soittosyy, spotify

        rivit = await soittosyy._kysy(self.mass, "config/providers", provider_domain="spotify")
        self.spotify, self.lahteet, on = spotifyn_tila(rivit, self.hass.data.get(spotify.KYTKIN) is True)
        self.suosikki = self.spotify is not None or not on

    async def listat(self):
        from . import soittosyy

        v, mina = await self._ma("music/playlists/library_items", limit=LISTOJA, order_by="name"), None
        if any(isinstance(x, dict) and x.get("access") for x in v or []):        # integraatio voi olla liitetty myös tavallisella käyttäjällä: sen luomat listat ovat sen omia
            mina = (await soittosyy._kysy(self.mass, "auth/me") or {}).get("user_id")
        return omat(v, self.lahteet, mina)

    async def tila(self, tehtava=None):
        if self.mass is None:
            return {"ma": False, "listat": [], "suosikki": False, "spotify": None}
        if tehtava is not None:
            return {"ma": True, "tulos": lisayksen_tulos(await self._tehtava(tehtava))}
        await self._avaa()
        return {"ma": True, "listat": await self.listat(), "suosikki": self.suosikki, "spotify": self.spotify}

    async def _tehtava(self, tunnus):
        t = await self._ma("tasks/get", task_id=tunnus)
        return t if isinstance(t, dict) else {}

    async def _lisaa(self, lista, uri):
        return await self._seuraa(await self._ma("music/playlists/add_playlist_tracks", db_playlist_id=LISTA.match(lista).group(1), uris=[uri]))

    async def uusi_nimi(self, nimi):
        if any(x["nimi"].casefold() == nimi.casefold() for x in await self.listat()):          # myös uusinta, kun edellinen vastaus ei ehtinyt perille
            raise HakuVirhe("nimi_varattu")

    async def _seuraa(self, t):
        """Lisäyksen tehtävä → {tulos, maara?, tehtava?}."""
        if not isinstance(t, dict) or not TEHTAVA.match(str(t.get("id"))):       # vanha Music Assistant palaa vasta lisättyään
            return {"tulos": "lisatty"}
        loppu = asyncio.get_running_loop().time() + SEURANTA_S
        while (tulos := lisayksen_tulos(t)) == "kesken" and asyncio.get_running_loop().time() < loppu:
            await asyncio.sleep(KYSELY_S)
            try:
                uusi = await self._tehtava(t["id"])
            except Exception:  # noqa: BLE001 — lisäys on jo jonossa, ja se voi mennä listalle: kysytään myöhemmin uudelleen
                uusi = {}
            t = {**(uusi or t), "id": t["id"]}
        maara = re.match(r"Added (\d+) ", str(t.get("progress_text") or "")) if tulos == "lisatty" else None
        return {"tulos": tulos, **({"tehtava": t["id"]} if tulos == "kesken" else {}), **({"maara": int(maara.group(1))} if maara else {})}

    async def _luo(self, nimi):
        """(lista, Spotifyn tila). Spotifyyn, jos se onnistuu, muuten Music Assistantiin."""
        tila, lahde = self.spotify, "ma"
        if self.lahteet:
            try:
                x = await self._ma("music/playlists/create_playlist", name=nimi, provider_instance_or_domain=self.lahteet[0], strict_provider_instance=True)
                lahde = "spotify"
            except Exception as e:  # noqa: BLE001 — viestissä voi olla listan nimi
                koodi = getattr(e, "error_code", None)
                if koodi not in _EI_KIRJOITETTU and not lupa_puuttuu(koodi, e):      # lista on voinut syntyä, joten toista ei tehdä
                    raise HakuVirhe("ei_varmaa") from None
                tila = "uudelleen" if lupa_puuttuu(koodi, e) else "virhe"
        if lahde == "ma":
            x = await self._ma("music/playlists/create_playlist", name=nimi)
        if not isinstance(x, dict) or not LISTA.match(f"library://playlist/{x.get('item_id')}"):
            raise HakuVirhe("music_assistant_virhe")
        lista = {"uri": f"library://playlist/{x['item_id']}", "nimi": nimi, "lahde": lahde, "kuva": None}
        self.luotu = {"lista": lista, "spotify": tila}
        return lista, tila

    async def tee(self, tiedot):
        teko, uri, nimi = tiedot.get("teko"), tiedot.get("uri"), tiedot.get("nimi")
        kappale = osoite(uri) if isinstance(uri, str) and KAPPALE.match(uri) else None
        if teko not in ("suosikki", "listalle", "uusi") or (kappale is None and (teko != "uusi" or uri is not None)):
            raise HakuVirhe("kappale_ei_kelpaa")
        if teko == "uusi":
            nimi = nimeksi(nimi)
        if self.mass is None:
            raise HakuVirhe("musiikki_ei_valmis")
        await self._avaa()
        if teko == "suosikki":
            if not self.suosikki:
                raise HakuVirhe("ei_kaytossa")
            # Uudelle kappaleelle Music Assistant hakee ensin sanat ja kuvat netistä, ja vastaus voi tulla vasta sen jälkeen. Työ jatkuu, vaikka emme odota.
            try:
                async with asyncio.timeout(SUOSIKKI_S):
                    await self._ma("music/favorites/add_item", item=kappale)
            except TimeoutError:
                return {"tulos": "kesken", "spotify": self.spotify}
            return {"tulos": "lisatty", "spotify": self.spotify}
        if teko == "listalle":
            lista = next((x for x in await self.listat() if x["uri"] == tiedot.get("lista")), None)
            if lista is None:
                raise HakuVirhe("lista_ei_loydy")
            return {**await self._lisaa(lista["uri"], kappale), "lista": lista, "spotify": self.spotify}
        await self.uusi_nimi(nimi)
        lista, tila = await self._luo(nimi)
        tulos = {"tulos": "lista_tehty"}
        if kappale:
            try:
                tulos = await self._lisaa(lista["uri"], kappale)
            except Exception:  # noqa: BLE001 — lista on jo olemassa: epäonnistunut lisäys ei saa näyttää siltä, ettei sitä tehty
                pass
        return {**tulos, "lista": lista, "spotify": tila}


async def _aja(tyo, tee, kirjasto=None):
    try:
        async with asyncio.timeout(KATTO_S):
            return await tyo
    except HakuVirhe:
        raise
    except TimeoutError:
        if kirjasto is not None and kirjasto.luotu:          # lista on jo olemassa: uusi yritys törmäisi sen nimeen
            return {"tulos": "kesken", **kirjasto.luotu}
        raise HakuVirhe("ei_varmaa" if tee else "music_assistant_virhe") from None
    except Exception as e:  # noqa: BLE001 — viestissä voi olla nimiä
        koodi = getattr(e, "error_code", None)
        if tee and koodi in _EPASELVA and not lupa_puuttuu(koodi, e):
            raise HakuVirhe("ei_varmaa") from None
        raise HakuVirhe("spotify_uudelleen" if lupa_puuttuu(koodi, e) else "music_assistant_virhe") from None


async def tila(hass, tiedot):
    t = (tiedot or {}).get("tehtava")
    if t is not None and not (isinstance(t, str) and TEHTAVA.match(t)):
        raise HakuVirhe("tehtava_ei_kelpaa")
    return await _aja(Kirjasto(hass).tila(t), False)


async def tee(hass, tiedot):
    k = Kirjasto(hass)
    return await _aja(k.tee(tiedot or {}), True, k)
