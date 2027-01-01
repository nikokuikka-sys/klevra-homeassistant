"""⬆️ LAITTEIDEN PÄIVITYKSET (klevra-home, Niko 16.12.2026 klo 22.35: «Voisitko huomioida ja tunnistaa myös päivitykset ja
tarjota niitä käyttäjälle»; kuvassa Shelly «Sauna lämpötila» 1.8.99 → 2.0.3, asennus 17 %).

Kaksi osaa:
  · `rivi()` (puhdas): HA:n update-entiteetti → Klevran päivitysrivi. Ryhmä kertoo, mitä asennus tekee: «ha» = Home Assistant
    Core, OS, Supervisor ja sovellukset (hassio-alusta, asennus käynnistää HA:n tai sovelluksen uudelleen), «hacs» =
    HACS-integraatiot (vaatii HA:n uudelleenkäynnistyksen), «laite» = laiteohjelmistot (Shelly, Zigbee, ESPHome …).
    Laite, huone ja laitteen muut entiteetit linkittävät rivin sovelluksen laitesivulle.
  · `PaivitysVahti`: ilmoitus uudesta päivityksestä ENINTÄÄN KERRAN PER ENTITEETTI JA VERSIO. Muisti on
    `.storage/klevra.paivitysvahti`, joten uudelleenkäynnistys ei toista ilmoitusta. Tarkistus käynnistyksessä ja 30 min välein;
    samalla kierroksella löytyneet kootaan yhdeksi ilmoitukseksi. Silta vie ilmoituksen Klevraan (`laji` «paivitys»).
"""
from __future__ import annotations

import logging
import itertools
import json
import re
import time

from .const import ETENEMINEN, LISAOSA_VERSIO, OMAT_REPOT

_LOGGER = logging.getLogger(__name__)

PAIVITYS_AVAIN = "klevra_paivitysvahti"
TIIVISTELMA_MAX = 500
ENTITEETTEJA_MAX = 20
#: Ilmoitukseen nimetään enintään näin monta kohdetta.
NIMIA_MAX = 4
_juokseva = itertools.count(1)


def _luku(x):
    try:
        n = float(x)
    except (TypeError, ValueError):
        return None
    return int(round(n)) if 0 <= n <= 100 else None


def ryhma(alusta: str | None) -> str:
    """Integraation alusta → päivitysryhmä."""
    a = str(alusta or "")
    if a == "hassio":
        return "ha"
    if a in ("hacs", "marketplace"):       # 🛒 1.85.0: sisäänrakennettu HACS (HA 2026.11+) samaan ryhmään
        return "hacs"
    return "laite"


def rivi(eid: str, tila: str, a: dict, alusta=None, laite=None, huone=None, entiteetit=()) -> dict:
    """Yksi update-entiteetti → päivitysrivi (sama kenttäjoukko kuin ennen + 1.71.0:n uudet)."""
    a = a or {}
    kaynnissa = a.get("in_progress")
    prosentti = _luku(a.get("update_percentage"))
    if prosentti is None and not isinstance(kaynnissa, bool):
        prosentti = _luku(kaynnissa)           # vanha HA: in_progress oli prosenttiluku
    # 0 % ei kerro mitään: paikallisesti rakennettava sovellus ilmoittaa sen koko asennuksen ajan (Niko 28.12.2026: «Päivitetään 0 %»).
    prosentti = prosentti or None
    tiivistelma = a.get("release_summary")
    return {
        "entiteetti": eid,
        "nimi": str(a.get("title") or a.get("friendly_name") or eid)[:80],
        "saatavilla": tila == "on",
        "versio": a.get("installed_version"),
        "uusin": a.get("latest_version"),
        "kaynnissa": bool(kaynnissa),
        "prosentti": prosentti,
        "eteneminen": ETENEMINEN if kaynnissa and prosentti is None else None,
        "ohitettu": a.get("skipped_version"),
        "tiedotteet": a.get("release_url"),
        "tiivistelma": str(tiivistelma)[:TIIVISTELMA_MAX] if tiivistelma else None,
        "varmuuskopio": bool(int(a.get("supported_features") or 0) & 8),
        "ohitettavissa": tila == "on" and bool(a.get("latest_version")),
        # ⬆️ Home 5: INSTALL-ominaisuus (HA UpdateEntityFeature.INSTALL = 1). None = tieto puuttuu (ei arvata «ei»).
        "asennettavissa": None if a.get("supported_features") is None else bool(int(a.get("supported_features") or 0) & 1),
        "ryhma": ryhma(alusta),
        "laite": str(laite)[:80] if laite else None,
        "huone": str(huone)[:60] if huone else None,
        "laitteen_entiteetit": sorted(e for e in entiteetit if e != eid)[:ENTITEETTEJA_MAX],
    }


def uudet(ilmoitetut: dict, rivit: list) -> list:
    """Saatavilla olevat päivitykset, joiden versiosta ei ole vielä ilmoitettu."""
    return [r for r in rivit if r.get("saatavilla") and r.get("uusin")
            and ilmoitetut.get(r["entiteetti"]) != str(r["uusin"])]


def ilmoitus(lista: list, nyt=None) -> dict | None:
    """Yksi ilmoitus kierroksen uusista päivityksistä, tai None."""
    if not lista:
        return None
    def nimi(r):
        return r.get("laite") or r.get("nimi") or r["entiteetti"]
    if len(lista) == 1:
        r = lista[0]
        otsikko = "Päivitys saatavilla: %s" % nimi(r)
        teksti = ("%s → %s" % (r["versio"], r["uusin"])) if r.get("versio") else "Uusi versio %s" % r["uusin"]
    else:
        otsikko = "%d päivitystä saatavilla" % len(lista)
        nimet = [nimi(r) for r in lista[:NIMIA_MAX]]
        teksti = ", ".join(nimet) + (" ja %d muuta" % (len(lista) - NIMIA_MAX) if len(lista) > NIMIA_MAX else "")
    return {"laji": "paivitys", "aihe": "paivitys", "id": next(_juokseva), "otsikko": otsikko[:120], "teksti": teksti[:300],
            "aika": int(nyt if nyt is not None else time.time()),
            "paivitykset": [{"entiteetti": r["entiteetti"], "versio": str(r["uusin"])} for r in lista]}


def merkitse(ilmoitetut: dict, lista: list) -> dict:
    """Muisti päivittyy: entiteetti → ilmoitettu versio. Poistuneet entiteetit karsitaan kutsujan rivien mukaan."""
    uusi = dict(ilmoitetut)
    for r in lista:
        uusi[r["entiteetti"]] = str(r["uusin"])
    return uusi


# ── 🧩 HACS / Marketplace -repot ilman update-entiteettiä (Home 5, Niko 20.12.2026 klo 14.20) ──────────────────────────
# Niko: HA:n Marketplace näytti LK Systemsille «261cd8e asennettu, 17a77bf saatavilla», mutta Klevran Päivitykset-osiossa ei ollut riviä.
# Rivi luetaan siksi suoraan Marketplacen/HACSin repo-datasta, ei update-entiteetistä (entiteetti voi puuttua tai olla pois käytöstä).
HACS_TUNNUS = "hacs:"


def lyhyt_versio(v) -> str | None:
    """Commit-tiiviste lyhyenä (261cd8e); julkaisuversio ja muu teksti ennallaan."""
    if v is None or str(v).strip() == "":
        return None
    t = str(v).strip()
    if len(t) >= 12 and all(c in "0123456789abcdefABCDEF" for c in t):
        return t[:7].lower()
    return t[:40]


def hacs_rivi(repo: str, asennettu, uusin, nimi=None) -> dict | None:
    """Yksi asennettu HACS-/Marketplace-repo → päivitysrivi. None, jos repo ei ole asennettu tai versiot puuttuvat."""
    if not asennettu or not uusin or "/" not in str(repo):
        return None
    a, u = str(asennettu), str(uusin)
    return {
        "entiteetti": HACS_TUNNUS + str(repo),
        "nimi": str(nimi or str(repo).split("/", 1)[1])[:80],
        "saatavilla": a != u,
        "versio": lyhyt_versio(a),
        "uusin": lyhyt_versio(u),
        "kaynnissa": False,
        "prosentti": None,
        "ohitettu": None,
        "tiedotteet": "https://github.com/%s/commits" % repo,
        "tiivistelma": None,
        "varmuuskopio": False,
        "ohitettavissa": False,
        "asennettavissa": True,
        "ryhma": "hacs",
        "laite": None,
        "huone": None,
        "laitteen_entiteetit": [],
        "vaatii_uudelleenkaynnistyksen": True,
    }


def karsi_kaksoiset(rivit: list, hacs_rivit: list) -> list:
    """HACS-rivit, joita ei jo ole update-entiteettinä (sama repon nimi rivin nimessä tai tunnuksessa)."""
    ulos = []
    for h in hacs_rivit:
        lyhyt = h["nimi"].lower()
        if any(r.get("ryhma") == "hacs" and (lyhyt in str(r.get("nimi", "")).lower() or lyhyt in r["entiteetti"].lower()) for r in rivit):
            continue
        ulos.append(h)
    return ulos


# ── 🏠 Klevran oma rivi ───────────────────────────────────────────────────────
# Itsepäivitys vaihtaa lisäosan ohi HACSin, joten HACS muistaa vanhan version ja tarjoaa samaa päivitystä uudelleen (Niko 28.12.2026: käytössä
# 1.169.1, rivillä «Asennettu v1.168.5, saatavilla v1.169.1»). HACS lukee asennetun version vain omasta tallennuksestaan, eikä sillä ole
# julkista tapaa lukea sitä uudelleen; ainoa on ladata lisäosa toiseen kertaan. Totuus on siksi käynnissä oleva versio.
_OMA_ENTITEETTI = re.compile(r"^update\.klevra_home(?:_update)?(?:_\d+)?$")
_VERSIO = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


def on_oma(eid) -> bool:
    e = str(eid or "")
    return bool(_OMA_ENTITEETTI.match(e)) or any(e.lower() == HACS_TUNNUS + r.lower() for r in OMAT_REPOT)


def _osat(v):
    m = _VERSIO.match(str(v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def oma_ajan_tasalla(eid, asennettu, uusin, kaytossa: str = LISAOSA_VERSIO) -> bool:
    """HACS tarjoaa Klevralle versiota, joka on jo käytössä. Lukukelvoton versio → False (rivi näkyy)."""
    k, u, a = _osat(kaytossa), _osat(uusin), _osat(asennettu)
    return on_oma(eid) and None not in (k, u, a) and a < u <= k


def oma_puuttuu(eid, asennettu, uusin, levylla, kaytossa: str = LISAOSA_VERSIO) -> bool:
    """HACS luulee uusimman olevan asennettuna, mutta edellinen versio on palautettu: levyllä ja käytössä on vanhempi.
    Levyllä uudempi = ladattu, odottaa uudelleenkäynnistystä. Levyn versio ei tiedossa → False."""
    k, u, a, levy = _osat(kaytossa), _osat(uusin), _osat(asennettu), _osat(levylla)
    return on_oma(eid) and None not in (k, u, a, levy) and levy == k < u <= a


async def levyn_versio(hass):
    """Klevran versio levyllä (voi olla uudempi kuin käytössä oleva) tai None."""
    def lue():
        with open(hass.config.path("custom_components", "klevra", "manifest.json"), encoding="utf-8") as t:
            return str(json.load(t).get("version") or "") or None

    try:
        return await hass.async_add_executor_job(lue)
    except Exception:  # noqa: BLE001 — ei tiedossa
        return None


def oikaise_oma(r: dict, kaytossa: str = LISAOSA_VERSIO, levylla=None) -> dict:
    """Klevran oma rivi käytössä olevan version mukaan: jo asennettu versio ei ole päivitys, eikä palautettu versio piilota päivitystä."""
    if not oma_ajan_tasalla(r["entiteetti"], r.get("versio"), r.get("uusin"), kaytossa):
        k, u, a = _osat(kaytossa), _osat(r.get("uusin")), _osat(r.get("versio"))
        puuttuu = oma_puuttuu(r["entiteetti"], r.get("versio"), r.get("uusin"), levylla, kaytossa)
        if puuttuu or (on_oma(r["entiteetti"]) and None not in (k, u, a) and k < u and a < u and a != k):
            etu = "v" if str(r["versio"]).startswith("v") else ""
            return {**r, "versio": etu + kaytossa, **({"saatavilla": True} if puuttuu else {})}
        return r
    versio = r["uusin"] if _osat(r["uusin"]) == _osat(kaytossa) else kaytossa
    return {**r, "saatavilla": False, "versio": versio, "uusin": versio, "ohitettu": None, "ohitettavissa": False}


# ── Home Assistant -kerros ───────────────────────────────────────────────────

def lue_rivit(hass, tulokset=None, levylla=None) -> list:
    """Kodin kaikki update-entiteetit riveiksi (rekisterit: alusta, laite, huone, laitteen entiteetit)."""
    from . import autotiedot
    from .paivitapalatessa import estetty_paivitys

    er = dr = ar = None
    try:
        from homeassistant.helpers import area_registry, device_registry, entity_registry

        er, dr, ar = entity_registry.async_get(hass), device_registry.async_get(hass), area_registry.async_get(hass)
    except Exception:  # noqa: BLE001 — testit ja vanha HA: pelkät tilat
        pass
    rivit = []
    for st in hass.states.async_all():
        eid = st.entity_id
        if not eid.startswith("update.") or autotiedot.on_auton(hass, eid):      # 🚗 auton ohjelmistoa ei päivitetä Klevrasta
            continue
        alusta = laite = huone = None
        entiteetit = ()
        try:
            r = er.async_get(eid) if er is not None else None
            if r is not None:
                alusta = r.platform
                d = dr.async_get(r.device_id) if (dr is not None and r.device_id) else None
                if d is not None:
                    laite = d.name_by_user or d.name
                    alue = r.area_id or d.area_id
                    a = ar.async_get_area(alue) if (ar is not None and alue) else None
                    huone = a.name if a is not None else None
                    entiteetit = [x.entity_id for x in entity_registry.async_entries_for_device(er, d.id)]
        except Exception:  # noqa: BLE001 — rivi näytetään ilman laitetietoja
            pass
        r = oikaise_oma(rivi(eid, st.state, dict(st.attributes), alusta, laite, huone, entiteetit), levylla=levylla)
        # 🔴 Shellyn 2.2.0 vaihtaisi laitteen tunnuksen: ei tarjota, ei ilmoiteta eikä asenneta yöllä (paivitapalatessa.estetty_paivitys).
        try:
            if er is not None and r["saatavilla"] and estetty_paivitys(hass, eid, r["uusin"]):
                r.update(saatavilla=False, ohitettavissa=False, estetty="versio_estetty")
        except Exception as e:  # noqa: BLE001 — muut rivit näytetään silti
            _LOGGER.warning("Klevra: päivityksen estoa ei voitu tarkistaa (%s)", type(e).__name__)
        asennus = tulokset.hae(eid) if tulokset is not None else None
        # Ennen uudelleenkäynnistystä epäonnistunut koskee vain sitä versiota, jota yhä tarjotaan.
        if asennus is not None and not (asennus.get("palautettu") and asennus["tila"] == "epaonnistui"
                                        and not (r["saatavilla"] and str(r["uusin"]) == asennus["tavoite"])):
            r["asennus"] = asennus       # ⬆️ Home 5: asennuksen lopputulos (kaynnissa / onnistui / epaonnistui + syykoodi)
        rivit.append(r)
    rivit.sort(key=lambda x: (not x["saatavilla"], x["nimi"].lower()))
    return rivit


class PaivitysVahti:
    """Ilmoittaa uudesta päivityksestä kerran per entiteetti ja versio. Ilmoitukset lähtevät sillan kautta."""

    def __init__(self, hass):
        from homeassistant.helpers.storage import Store

        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.paivitysvahti")
        self.ilmoitetut = {}
        self.ilmoitukset = []
        self._purut = []

    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self.ilmoitetut = {k: str(v) for k, v in (d.get("ilmoitetut") or {}).items() if isinstance(k, str)}

    async def tallenna(self):
        await self._varasto.async_save({"ilmoitetut": self.ilmoitetut})

    def kaynnista(self):
        from datetime import timedelta

        from homeassistant.helpers.event import async_track_time_interval

        self._purut.append(async_track_time_interval(self.hass, self.tarkista, timedelta(minutes=30)))

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    async def tarkista(self, _nyt=None):
        rivit = lue_rivit(self.hass)
        lista = uudet(self.ilmoitetut, rivit)
        olemassa = {r["entiteetti"] for r in rivit}
        karsittu = {k: v for k, v in self.ilmoitetut.items() if k in olemassa}
        if not lista and karsittu == self.ilmoitetut:
            return None
        i = ilmoitus(lista)
        if i is not None:
            self.ilmoitukset = (self.ilmoitukset + [i])[-10:]
        self.ilmoitetut = merkitse(karsittu, lista)
        await self.tallenna()
        return i
