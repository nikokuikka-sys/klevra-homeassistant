"""⏳ PÄIVITYSTEN JONO JA KESKEN JÄÄNEET ASENNUKSET (Niko 28.12.2026: Klevra ja Klevra Kaiuttimet päivitettiin yhtä aikaa kotona. Home Assistant
käynnistyi uudelleen kesken Kaiuttimien asennuksen, ja Päivitykset-sivulle jäi «Päivitetään 0 %».)

  · `kesken()`: mitä on juuri nyt asentumassa. Kolme lähdettä: update-entiteetit (`in_progress`), Klevran omat asennukset (paivitystulos) ja
    Supervisorin työt. Supervisorin työlista ratkaisee sovellusten osalta: Home Assistant jättää `in_progress`-tiedon päälle, jos asennus
    hylättiin, ja kadottaa sen, jos asennus jatkuu uudelleenkäynnistyksen yli.
  · `odota_vuoroa()`: uudelleenkäynnistyksen vaativa asennus (Home Assistant, käyttöjärjestelmä, Supervisor, HACS) odottaa muita, ja muut
    odottavat käynnissä olevaa Home Assistantin päivitystä.
  · `kaynnista_vuorollaan()`: Home Assistantin uudelleenkäynnistys odottaa keskeneräisiä asennuksia, enintään ODOTUS_MAX_S.
  · Klevran oma päivitys odottaa vuoroaan ENNEN tiedostojen vaihtoa (hallinta._itsepaivita), ja vaihdon jälkeen käynnistetään heti
    (`kaynnista_heti`). Edellisen version palautus ei odota.
  · `Paivitysjono`: jonon lukot ja asennusten tila myös levyllä. `selvita()` ratkaisee uudelleenkäynnistyksen jälkeen jokaisen kesken jääneen:
    valmistui, jatkuu yhä tai keskeytyi («peruttu», jolloin rivillä on syy ja päivityksen voi aloittaa uudelleen).

🔴 Vain luku- ja odotuslogiikkaa: tämä ei koskaan aloita asennusta eikä yritä sitä uudelleen itse.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

from . import paivitystulos as PT
from .const import ETENEMINEN

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_paivitysjono"
KAYNNISTYS = "klevra_kaynnistys_odottaa"
#: Uudelleenkäynnistys on juuri tulossa (Klevran tiedostot vaihdetaan tai vaihdettiin): uusia asennuksia ei aloiteta. Arvo = voimassa asti.
KAYNNISTYY = "klevra_kaynnistyy"
KAYNNISTYY_S = 180
#: Näin kauan toista asennusta odotetaan (laitteessa rakennettava sovellus voi kestää kymmeniä minuutteja).
ODOTUS_MAX_S = 3600
ODOTUS_VALI_S = 10
#: Uudelleenkäynnistyksen jälkeen laitteella ja Supervisorilla on tämän verran aikaa palata, ennen kuin asennus todetaan keskeytyneeksi.
PALUU_ODOTUS_S = 180
TYOT_RAJA_S = 10
#: Vanhempaa keskeytynyttä asennusta ei enää näytetä rivillä.
MUISTI_S = 7 * 86400

JARJESTELMA = {"update.home_assistant_core_update": "core", "update.home_assistant_operating_system_update": "os",
               "update.home_assistant_supervisor_update": "supervisor"}
_JARJESTELMATYO = {"home_assistant_core_update": "core", "home_assistant_core_install": "core", "os_manager_update": "os",
                   "supervisor_update": "supervisor"}
#: Supervisorin nimet: vanha `addon_manager_update`, uusi `app_manager_update`.
_SOVELLUSTYO = re.compile(r"^(?:addon|app)_(?:manager_)?(?:install|update|rebuild|restore)$")
_KOPIOTYO = re.compile(r"^backup_manager_(?:full|partial)_(?:backup|restore)$")
_TUNNUS = "_version_latest"


def _paalla(st) -> bool:
    return st is not None and (getattr(st, "attributes", None) or {}).get("in_progress") not in (None, False)


# ── Supervisorin työt ────────────────────────────────────────────────────────

def poimi_tyot(tyot) -> list:
    """Supervisorin keskeneräiset työt (myös alityöt) → [(laji, kohde)], laji: core / os / supervisor / sovellus / kopio."""
    ulos, jono = [], list(tyot or [])
    while jono:
        t = jono.pop(0)
        jono.extend(getattr(t, "child_jobs", None) or [])
        nimi = str(getattr(t, "name", None) or "")
        if getattr(t, "done", None) is not False:
            continue
        if nimi in _JARJESTELMATYO:
            ulos.append((_JARJESTELMATYO[nimi], None))
        elif _SOVELLUSTYO.match(nimi):
            ulos.append(("sovellus", str(getattr(t, "reference", None) or "") or None))
        elif _KOPIOTYO.match(nimi):
            ulos.append(("kopio", None))
    return ulos


async def supervisorin_tyot(hass):
    """[(laji, kohde)] tai None, kun työlistaa ei saada (ei Supervisoria tai se ei vastaa). 🔴 None ei ole «ei töitä»."""
    if "hassio" not in set(getattr(getattr(hass, "config", None), "components", None) or ()):
        return None
    try:
        from .etayhteys import _supervisor

        async with asyncio.timeout(TYOT_RAJA_S):
            return poimi_tyot((await _supervisor(hass).jobs.info()).jobs)
    except Exception as e:  # noqa: BLE001 — Supervisor käynnistyy tai ei tunne kyselyä: entiteetit kertovat silloin tilan
        _LOGGER.debug("Klevra: Supervisorin töitä ei saatu (%s)", type(e).__name__)
        return None


def kohde(hass, eid: str):
    """Supervisorin päivitysentiteetti → (laji, sovelluksen tunnus). None = muu kuin Supervisorin entiteetti."""
    if eid in JARJESTELMA:
        return JARJESTELMA[eid], None
    try:
        from homeassistant.helpers import entity_registry

        r = entity_registry.async_get(hass).async_get(eid)
    except Exception:  # noqa: BLE001 — rekisteriä ei ole (testit)
        return None
    if r is None or r.platform != "hassio" or not str(r.unique_id).endswith(_TUNNUS):
        return None
    tunnus = str(r.unique_id)[:-len(_TUNNUS)]
    laji = {"home_assistant_core": "core", "home_assistant_os": "os", "home_assistant_supervisor": "supervisor"}.get(tunnus)
    return (laji, None) if laji else ("sovellus", tunnus)


def kopio_kaynnissa(hass) -> bool:
    return any(st.entity_id.startswith("sensor.backup_") and st.entity_id.endswith("_manager_state")
               and str(st.state) not in ("idle", "unknown", "unavailable") for st in hass.states.async_all())


def kaynnistava(hass, eid: str) -> bool:
    """Vaatiiko kohteen päivitys Home Assistantin uudelleenkäynnistyksen (tai tekeekö se sen itse)?"""
    if eid.startswith("hacs:") or eid == PT.ITSE:
        return True
    k = kohde(hass, eid)
    if k is not None:
        return k[0] != "sovellus"
    try:
        from homeassistant.helpers import entity_registry

        r = entity_registry.async_get(hass).async_get(eid)
        return r is not None and r.platform in ("hacs", "marketplace")
    except Exception:  # noqa: BLE001
        return False


async def kesken(hass, tulokset=None, oma=None, vain_jarjestelma=False) -> list:
    """Muut keskeneräiset asennukset: [tunnus]. `oma` = asennus, joka kysyy vuoroaan. Tyhjä = vapaa.

    `vain_jarjestelma`: vain Home Assistantin, käyttöjärjestelmän ja Supervisorin päivitys (tavallisen laitteen tai sovelluksen este)."""
    tyot = await supervisorin_tyot(hass)
    ulos, kopio = [], kopio_kaynnissa(hass) or any(laji == "kopio" for laji, _ in tyot or ())
    for st in hass.states.async_all():
        eid = st.entity_id
        if not eid.startswith("update.") or eid == oma or not _paalla(st):
            continue
        k = kohde(hass, eid)
        if vain_jarjestelma and (k is None or k[0] == "sovellus"):
            continue
        # Entiteetti väittää päivittyvänsä, mutta Supervisorilla ei ole työtä eikä kopiota: vanhentunut tieto, ei este.
        if k is not None and tyot is not None and k not in tyot and not kopio and not (tulokset is not None and tulokset.kaynnissa(eid)):
            continue
        ulos.append(eid)
    for laji, tunnus in tyot or ():
        if vain_jarjestelma and laji in ("sovellus", "kopio"):
            continue
        ulos.append("supervisor:%s" % (tunnus or laji))
    if kopio and not vain_jarjestelma:
        ulos.append("varmuuskopio")
    for eid, t in (tulokset.kaikki() if tulokset is not None else {}).items():
        if eid == oma or t["tila"] != "kaynnissa":
            continue
        jarj = kaynnistava(hass, eid)
        if vain_jarjestelma and (not jarj or t.get("odottaa") or eid.startswith("hacs:") or kohde(hass, eid) is None):
            continue
        # Kaksi uudelleenkäynnistävää eivät odota toisiaan tästä (lukko antaa niille järjestyksen).
        if oma is not None and not vain_jarjestelma and jarj:
            continue
        ulos.append(eid)
    if not vain_jarjestelma:
        kaiuttimet = (getattr(hass, "data", None) or {}).get("klevra_kaiuttimet")
        if getattr(kaiuttimet, "_asentaa", lambda: False)() is True:
            ulos.append("klevra_kaiuttimet")
    return sorted(set(ulos))


def halytykset(hass, alku: float | None = None) -> list:
    """Laukeamassa tai lauennut hälytys, palo ja vuoto. 🔴 Uudelleenkäynnistys katkaisisi sireenin, kuulutuksen ja ilmoituksen. Ei koskaan heitä.

    `alku` = milloin odotus alkoi: enimmäisajan jälkeen estää vain varma hälytys, ei anturi, jonka hälytystä paloturva ei tunne."""
    from .autopaivitys import halytykset as lue

    yli = alku is not None and time.monotonic() - alku >= ODOTUS_MAX_S
    try:
        return lue(hass, vain_varmat=yli)
    except Exception as e:  # noqa: BLE001 — varovasti: tarkistuksen virhe estää, mutta ei enimmäisajan jälkeen
        _LOGGER.warning("Klevra: hälytyksiä ei voitu tarkistaa (%s)", type(e).__name__)
        return [] if yli else ["halytys"]


def halytysviesti(hass, mita: str) -> tuple:
    """(odotuksen yläraja, viesti käyttäjälle), kun `halytykset` estää. Vain paloturvan tuntema hälytys odottaa kuittausta ilman ylärajaa."""
    from .autopaivitys import halytykset as lue

    try:
        varma = bool(lue(hass, vain_varmat=True))
    except Exception:  # noqa: BLE001 — syy on jo lokissa
        return ODOTUS_MAX_S, "Hälytyksiä ei voitu tarkistaa. %s viimeistään tunnin kuluttua." % mita
    if varma:
        return None, "Hälytys on käynnissä. %s, kun se on ohi ja kuitattu." % mita
    return ODOTUS_MAX_S, "Palo- tai vuotovaroitin on päällä. %s, kun se on ohi, viimeistään tunnin kuluttua." % mita


def varaa_kaynnistys(hass, varaa=True) -> None:
    """Käynnistys tulee heti: `odota_vuoroa` ei päästä uutta asennusta alkamaan. Raukeaa itse, jos Home Assistant ei käynnistynytkään."""
    data = getattr(hass, "data", None)
    if isinstance(data, dict):
        data.pop(KAYNNISTYY, None)
        if varaa:
            data[KAYNNISTYY] = time.monotonic() + KAYNNISTYY_S


def kaynnistyy(hass) -> bool:
    data = getattr(hass, "data", None)
    return isinstance(data, dict) and time.monotonic() < data.get(KAYNNISTYY, 0)


async def virkista(hass) -> None:
    """Itsepäivityksen palautus (itsepaivitys.tuore_paivitys) laskee aikaa merkistä: odotus ei saa kuluttaa sitä. Ei koskaan heitä."""
    from pathlib import Path

    from . import itsepaivitys as I

    try:
        await hass.async_add_executor_job(I.virkista_merkki, Path(hass.config.path(".klevra_paivitys")))
    except Exception as e:  # noqa: BLE001 — merkin virhe ei saa estää käynnistystä
        _LOGGER.debug("Klevra: itsepäivityksen merkkiä ei virkistetty (%s)", type(e).__name__)


async def kaynnista_heti(hass) -> None:
    """Uudelleenkäynnistys ilman jonoa: tiedostot on jo vaihdettu, tai edellinen versio palautettiin."""
    varaa_kaynnistys(hass)
    await virkista(hass)
    await hass.services.async_call("homeassistant", "restart", {}, blocking=False)


async def odota_vuoroa(hass, tulokset, eid: str) -> bool:
    """Odota, kunnes asennus saa alkaa. False = Supervisorin työ oli yhä kesken enimmäisajan jälkeen."""
    jarj, alku = kaynnistava(hass, eid), time.monotonic()
    while True:
        muut = await kesken(hass, tulokset, eid, vain_jarjestelma=not jarj) or (["kaynnistys"] if kaynnistyy(hass) else [])
        if not muut:
            tulokset.odottaa(eid, False, time.time())
            return True
        if time.monotonic() - alku >= ODOTUS_MAX_S:
            # Laitteen oma «päivitys kesken» voi jäädä päälle ikuisesti; Supervisorin työ on aito.
            return not any(x.startswith("supervisor:") for x in muut)
        tulokset.odottaa(eid, True, time.time())
        await asyncio.sleep(ODOTUS_VALI_S)


async def kaynnista_vuorollaan(hass, tulokset=None) -> bool:
    """Home Assistantin uudelleenkäynnistys, kun mikään asennus ei ole kesken. False = toinen pyyntö odottaa jo vuoroaan.

    Enimmäisajan jälkeen käynnistetään silti: käyttäjä pyysi sitä, eikä Home Assistantin käynnistys keskeytä Supervisorin työtä.
    🔴 Hälytyksen, palon ja vuodon aikana ei käynnistetä koskaan, ei myöskään enimmäisajan jälkeen. Paloturvan ohittama tai kuitattu anturi ei estä."""
    data = getattr(hass, "data", None)
    if isinstance(data, dict):
        if data.get(KAYNNISTYS):
            return False
        data[KAYNNISTYS] = True
    try:
        alku = time.monotonic()
        while True:
            await virkista(hass)          # joka kierroksella: Home Assistant voi käynnistyä odotuksen aikana muualta
            try:
                muut = await kesken(hass, tulokset)
            except Exception as e:  # noqa: BLE001 — tarkistuksen virhe ei saa estää käyttäjän pyytämää käynnistystä
                _LOGGER.warning("Klevra: keskeneräisiä asennuksia ei voitu tarkistaa (%s)", type(e).__name__)
                muut = []
            if not halytykset(hass, alku):        # viimeisenä: tämän ja käynnistyksen välissä ei odoteta mitään
                if not muut:
                    break
                if time.monotonic() - alku >= ODOTUS_MAX_S:
                    _LOGGER.warning("Klevra: asennus on yhä kesken, mutta Home Assistant käynnistetään uudelleen")
                    break
            await asyncio.sleep(ODOTUS_VALI_S)
        await hass.services.async_call("homeassistant", "restart", {}, blocking=False)
        return True
    finally:
        if isinstance(data, dict):
            data.pop(KAYNNISTYS, None)


async def oikaise(hass, rivit: list, tulokset=None) -> list:
    """Sovellusten ja järjestelmän rivien «käynnissä» Supervisorin työlistan mukaan. Lista ennallaan, jos työlistaa ei saada."""
    omat = [(r, kohde(hass, r["entiteetti"])) for r in rivit if r.get("ryhma") == "ha"]
    if not omat:
        return rivit
    tyot = await supervisorin_tyot(hass)
    if tyot is None:
        return rivit
    kopio = kopio_kaynnissa(hass) or ("kopio", None) in tyot
    for r, k in omat:
        if k is None:
            continue
        if k in tyot:
            if not r["kaynnissa"]:
                r.update(kaynnissa=True, eteneminen=ETENEMINEN)
        elif r["kaynnissa"] and not kopio and not (tulokset is not None and tulokset.kaynnissa(r["entiteetti"])):
            r.update(kaynnissa=False, prosentti=None, eteneminen=None)
    return rivit


# ── Tila levyllä ja kesken jääneiden selvitys ────────────────────────────────

class Paivitysjono:
    """Yksi per Home Assistant: kaksi Klevra-merkintää ja autopäivitys jakavat saman jonon."""

    def __init__(self, hass):
        self.hass = hass
        self.tulokset = PT.Tulokset()
        self.lukko = asyncio.Lock()            # uudelleenkäynnistyksen vaativat yksi kerrallaan
        self.kopiojono = asyncio.Lock()        # yksi varmuuskopio kerrallaan
        self._varasto = None

    async def lataa(self, nyt=None):
        """Edellisen ajon tila levyltä. Palauttaa kesken jääneiden tunnukset."""
        from homeassistant.helpers.storage import Store

        if self._varasto is not None:
            return []
        self._varasto = Store(self.hass, 1, "klevra.paivitysjono")
        try:
            d = await self._varasto.async_load()
            kesken_ = self.tulokset.palauta((d or {}).get("asennukset"), time.time() if nyt is None else nyt, MUISTI_S)
        except Exception as e:  # noqa: BLE001 — lukukelvoton tiedosto ei saa estää käynnistystä
            _LOGGER.warning("Klevra: keskeneräisten asennusten tietoa ei voitu lukea (%s)", type(e).__name__)
            kesken_ = []
        self.tulokset.muuttui = self._tallenna
        return kesken_

    def _tallenna(self):
        self._varasto.async_delay_save(lambda: {"asennukset": self.tulokset.levylle()}, 0)

    async def selvita(self, eid: str, versio=None):
        """Yksi kesken jäänyt asennus: onnistui, jatkuu (odotetaan niin kauan kuin Supervisor tekee työtä) tai keskeytyi.
        🔴 Supervisorin tilaa ei saada → tilaa ei tiedetä, eikä asennusta sanota keskeytyneeksi. Pitkän epätietoisuuden jälkeen tieto unohtuu. `versio(eid)` = asennettu versio (HACS-repot)."""
        t = self.tulokset
        tavoite = (t.hae(eid) or {}).get("tavoite")
        alku = hiljaa = time.monotonic()
        jatkui = False
        while t.kaynnissa(eid):
            st = self.hass.states.get(eid)
            nyt = (st.attributes.get("installed_version") if st is not None else None) if versio is None else versio(eid)
            if nyt is not None and tavoite is not None and str(nyt) == tavoite:
                t.loppu(eid, True, None, time.time(), nyt)
                return
            tyot = await supervisorin_tyot(self.hass)
            k = kohde(self.hass, eid)
            sovellus = k is not None
            tuntematon = sovellus and tyot is None
            jatkuu = k in tyot if (sovellus and not tuntematon) else _paalla(st)
            kello = time.monotonic()
            if not getattr(self.hass, "is_running", True):
                alku = hiljaa = kello                       # Home Assistant käynnistyy yhä: laitteet ja HACS eivät ole vielä mukana
            elif tuntematon:
                hiljaa = kello
                if kello - alku >= PT.AIKARAJA_S:
                    _LOGGER.warning("Klevra: päivityksen %s lopputulosta ei saatu selville, koska Supervisor ei vastaa", eid)
                    t.unohda(eid)
                    return
            elif jatkuu and kello - alku < PT.AIKARAJA_S:
                hiljaa, jatkui = kello, True
                if sovellus:
                    alku = kello                            # Supervisorin työ on aito: seuranta jatkuu, kunnes se päättyy
            elif kello - hiljaa >= PALUU_ODOTUS_S or kello - alku >= PT.AIKARAJA_S:
                _LOGGER.warning("Klevra: päivitys %s jäi kesken Home Assistantin uudelleenkäynnistyksessä", eid)
                t.loppu(eid, False, "aikaraja" if jatkuu else "peruttu", time.time(), nyt)
                return
            elif jatkui and k is not None:
                # Supervisorin työ päättyi: Home Assistant lukisi uuden version itse vasta minuuttien päästä.
                jatkui = False
                try:
                    await self.hass.services.async_call("homeassistant", "update_entity", {"entity_id": eid}, blocking=False)
                except Exception:  # noqa: BLE001 — versio luetaan silti seuraavilla kierroksilla
                    pass
            await asyncio.sleep(ODOTUS_VALI_S)


def jono(hass, oma=None):
    """Home Assistantin yhteinen jono. `oma` = kutsujan varapaikka, jos hass.data puuttuu (testit)."""
    data = getattr(hass, "data", None)
    if isinstance(data, dict):
        if AVAIN not in data:
            data[AVAIN] = Paivitysjono(hass)
        return data[AVAIN]
    if getattr(oma, "_jono", None) is None:
        j = Paivitysjono(hass)
        if oma is None:
            return j
        oma._jono = j
    return oma._jono


async def kaynnista(hass, versio=None):
    """Käynnistyksessä: lue edellisen ajon asennukset ja selvitä kesken jääneet taustalla."""
    j = jono(hass)
    for eid in await j.lataa():
        hass.async_create_background_task(j.selvita(eid, versio if eid.startswith("hacs:") else None), "klevra_paivitys_selvitys")
