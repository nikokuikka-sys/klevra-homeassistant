"""🔌 AMINA S -SÄHKÖAUTOLATURIN ZHA-QUIRK (HALLINTA_VERSIO 71) [Niko 18.12.2026, Home 1:n hyväksymä suunnitelma].

Amina S pariutuu ZHA:han, mutta ZHA tekee entiteetit vain perustoiminnoille (kytkin, vaiheiden virta/jännite/teho).
Latausvirran raja, energia (kWh) ja latauksen tila puuttuvat, joten Klevra ei voi tunnistaa laitetta laturiksi eikä
laskea sen kulutusta. Virallinen tuki on vielä avoimissa PR:issä (zigpy/zha-device-handlers #5450, #5771; #3122
suljettiin ilman tukea). Klevra toimittaa PR #5450:n quirkin muuttamattomana (`quirkit/amina_s.py.txt`, Apache-2.0,
tekijämerkintä säilyy) ZHA:n `custom_quirks_path`-hakemistoon.

Säännöt:
  · Ei omaa toteutusta: vain upstream-PR:n tiedosto, otsakkeella lähde ja lisenssi.
  · 🔴 Kun HA:n ZHA sisältää virallisen tuen (`zhaquirks.amina`), Klevra EI kirjoita omaa, vaan poistaa sen.
  · 🔴 zhaquirks ≥ 2.4.1 (QuirkBuilderin `reporting_config` ja `attribute_initialized_from_cache`); vanhemmalla quirk
    kaatuisi latauksessa, joten asennus hylätään selityksellä («päivitä Home Assistant»).
  · configuration.yaml muutetaan riveinä (kuten etäyhteyden http-asetus): varmuuskopio ensin, käyttäjän omaa
    `custom_quirks_path`-asetusta ei muuteta (sitä käytetään). Quirk latautuu vasta HA:n uudelleenkäynnistyksessä.
  · Tämä tiedosto: puhtaat funktiot (testattavissa ilman kotia) + `tila` / `asenna` Home Assistantin päällä.
"""
from __future__ import annotations

import re
from pathlib import Path

VALMISTAJA = "amina distribution as"
MALLI = "amina s"
QUIRK_TIEDOSTO = "klevra_amina_s.py"
OLETUSPOLKU = "custom_zha_quirks"
ZHAQUIRKS_MIN = (2, 4, 1)
LAHDE = "zigpy/zha-device-handlers PR #5450 (attaxia, 85845a4)"
MERKKI = "# Klevra Home: Amina S -laturin quirk-hakemisto. Lisätty automaattisesti."

_YLATASO_ZHA = re.compile(r"^zha:[ \t]*(#.*)?$")
_YLATASO_ZHA_ARVO = re.compile(r"^zha:[ \t]*[^\s#]")
_POLKU = re.compile(r"^( +)custom_quirks_path:[ \t]*(.*?)[ \t]*(#.*)?$")


class Ristiriita(Exception):
    """Muutosta ei tehdä. `syy` on hallinnan syykoodi."""

    def __init__(self, syy: str, selite: str = ""):
        super().__init__(syy)
        self.syy = syy
        self.selite = selite


def quirk_teksti() -> str:
    """Toimitettava quirk (upstream-PR:n tiedosto lähde- ja lisenssiotsakkeella)."""
    return (Path(__file__).parent / "quirkit" / "amina_s.py.txt").read_text(encoding="utf-8")


def on_amina(valmistaja: str | None, malli: str | None) -> bool:
    """ZHA-laitteen valmistaja ja malli kuten quirk ne tunnistaa («amina distribution AS», «amina S»)."""
    return (valmistaja or "").strip().lower() == VALMISTAJA and (malli or "").strip().lower() == MALLI


def versio(teksti: str | None) -> tuple[int, ...] | None:
    """«2.5.1» → (2, 5, 1). Tuntematon → None."""
    m = re.match(r"^\s*(\d+)\.(\d+)(?:\.(\d+))?", str(teksti or ""))
    return tuple(int(x or 0) for x in m.groups()) if m else None


def versio_riittaa(teksti: str | None) -> bool:
    v = versio(teksti)
    return v is not None and v >= ZHAQUIRKS_MIN


def suunnittele_yaml(teksti: str, polku: str = OLETUSPOLKU) -> tuple[str | None, str]:
    """(uusi teksti tai None, käytettävä hakemisto). None = asetus on jo olemassa (käyttäjän oma polku voittaa).

    Nostaa `Ristiriita`, jos zha:-lohko on toisessa tiedostossa (!include) tai yhdellä rivillä.
    """
    rivit = teksti.split("\n")
    loppu_rivinvaihto = teksti.endswith("\n")
    if loppu_rivinvaihto:
        rivit = rivit[:-1]
    if any(_YLATASO_ZHA_ARVO.match(r) for r in rivit):
        raise Ristiriita("zha_asetus_muualla", "zha: on toisessa tiedostossa (!include) tai yhdellä rivillä.")
    alut = [i for i, r in enumerate(rivit) if _YLATASO_ZHA.match(r)]
    if len(alut) > 1:
        raise Ristiriita("zha_ristiriita", "configuration.yaml:ssa on useampi zha:-lohko.")
    if not alut:
        uusi = list(rivit)
        while uusi and not uusi[-1].strip():
            uusi.pop()
        uusi += ([""] if uusi else []) + [MERKKI, "zha:", f"  custom_quirks_path: /config/{polku}/"]
        return "\n".join(uusi) + "\n", polku
    alku = alut[0]
    loppu = alku + 1
    while loppu < len(rivit) and (rivit[loppu].strip() == "" or rivit[loppu].startswith((" ", "\t"))):
        loppu += 1
    sisennys = None
    for i in range(alku + 1, loppu):
        r = rivit[i]
        if not r.strip() or r.lstrip().startswith("#"):
            continue
        if "\t" in r[: len(r) - len(r.lstrip())]:
            raise Ristiriita("zha_ristiriita", "zha:-lohkossa on sarkaimia.")
        s = len(r) - len(r.lstrip())
        sisennys = s if sisennys is None else sisennys
        m = _POLKU.match(r)
        if m and len(m.group(1)) == sisennys:
            arvo = m.group(2).strip().strip("'\"")
            if not arvo or arvo.startswith("!"):
                raise Ristiriita("zha_asetus_muualla", "custom_quirks_path tulee toisesta tiedostosta.")
            # Käyttäjän oma hakemisto: /config/x/ → x (suhteessa asetushakemistoon), muuten sellaisenaan.
            oma = arvo[len("/config/"):] if arvo.startswith("/config/") else arvo
            return None, oma.rstrip("/") or OLETUSPOLKU
    sis = " " * (sisennys or 2)
    viimeinen = alku
    for i in range(alku + 1, loppu):
        if rivit[i].strip():
            viimeinen = i
    uusi = rivit[: viimeinen + 1] + [f"{sis}custom_quirks_path: /config/{polku}/"] + rivit[viimeinen + 1:]
    return "\n".join(uusi) + ("\n" if loppu_rivinvaihto else ""), polku


# ── Home Assistantin päällä ──────────────────────────────────────────────────────────────────────────────────────────

def _upstream_tuki() -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec("zhaquirks.amina") is not None
    except (ImportError, ValueError):
        return False


def _zhaquirks_versio() -> str | None:
    try:
        from importlib.metadata import version
        return version("zha-quirks")
    except Exception:  # noqa: BLE001
        return None


def _aminat(hass) -> list[dict]:
    from homeassistant.helpers import device_registry as dr

    from . import laiterekisteri   # julkinen helper: `devices`-mapping lakkaa HA 2027.9
    from .laitetunnus import laitekentta

    return [{"id": d.id, "nimi": d.name_by_user or d.name, "alue": d.area_id}
            for d in laiterekisteri.kaikki_laitteet(hass, dr.async_get(hass)) if on_amina(laitekentta(d, "manufacturer"), laitekentta(d, "model"))]


def _polku(hass, hakemisto: str) -> Path:
    p = Path(hakemisto)
    return p if p.is_absolute() else Path(hass.config.path(hakemisto))


def kaynnistysaika() -> float | None:
    """HA-prosessin käynnistysaika (epoch-sekunnit) Linuxin /proc:sta; None, jos ei saada (ei arvata)."""
    try:
        import os
        with open("/proc/self/stat", encoding="utf-8") as f:
            loppu = f.read().rsplit(")", 1)[1].split()
        ticks = int(loppu[19])     # kenttä 22 (starttime), kun pid ja comm on poistettu
        with open("/proc/stat", encoding="utf-8") as f:
            btime = next(int(r.split()[1]) for r in f if r.startswith("btime "))
        return btime + ticks / os.sysconf("SC_CLK_TCK")
    except Exception:  # noqa: BLE001
        return None


def kaytossa(tiedoston_aika: float | None, kaynnistetty: float | None) -> bool | None:
    """Onko quirk-tiedosto asennettu ENNEN HA:n nykyistä käynnistystä (silloin HA lataa sen)? None = ei tiedossa.
    Ei todista, että ZHA otti quirkin käyttöön, vain että käynnistys on tapahtunut asennuksen jälkeen."""
    if tiedoston_aika is None or kaynnistetty is None:
        return None
    return tiedoston_aika <= kaynnistetty


async def tila(hass) -> dict:
    """Sovelluksen nappia varten: onko Aminaa, onko virallinen tuki, riittääkö versio, onko quirk jo paikallaan."""
    yaml_polku = Path(hass.config.path("configuration.yaml"))
    teksti = await hass.async_add_executor_job(lambda: yaml_polku.read_text(encoding="utf-8") if yaml_polku.exists() else "")
    try:
        _, hakemisto = suunnittele_yaml(teksti)
    except Ristiriita:
        hakemisto = OLETUSPOLKU
    tiedosto = _polku(hass, hakemisto) / QUIRK_TIEDOSTO
    asennettu = await hass.async_add_executor_job(tiedosto.exists)
    aika = await hass.async_add_executor_job(lambda: tiedosto.stat().st_mtime if tiedosto.exists() else None)
    v = _zhaquirks_versio()
    return {"laitteet": _aminat(hass), "upstream": _upstream_tuki(), "zhaquirks": v, "versio_riittaa": versio_riittaa(v),
            "asennettu": asennettu, "lahde": LAHDE,
            # 🔌 Käytössä = HA on käynnistynyt asennuksen jälkeen (sovellus ei enää tarjoa uudelleenkäynnistystä); None = ei tiedossa
            "kaytossa": kaytossa(aika, kaynnistysaika()) if asennettu else None}


async def asenna(hass) -> dict:
    """Kirjoita quirk (ja tarvittaessa custom_quirks_path configuration.yaml:iin). Vaatii HA:n uudelleenkäynnistyksen."""
    import shutil
    import time

    if _upstream_tuki():
        return {"tila": "upstream", **(await poista_oma(hass))}
    v = _zhaquirks_versio()
    if not versio_riittaa(v):
        raise Ristiriita("zhaquirks_vanha", f"Home Assistantin ZHA-kirjasto {v or 'tuntematon'} on liian vanha (vaatii 2.4.1). Päivitä Home Assistant.")
    if not _aminat(hass):
        raise Ristiriita("ei_aminaa", "Amina S -laturia ei löydy ZHA:sta. Parita laturi ensin.")
    yaml_polku = Path(hass.config.path("configuration.yaml"))
    teksti = await hass.async_add_executor_job(lambda: yaml_polku.read_text(encoding="utf-8") if yaml_polku.exists() else "")
    uusi, hakemisto = suunnittele_yaml(teksti)
    sisalto = quirk_teksti()
    kohde = _polku(hass, hakemisto)

    def kirjoita():
        if uusi is not None:
            if yaml_polku.exists():
                shutil.copy2(yaml_polku, yaml_polku.with_name(f"configuration.yaml.klevra-{int(time.time())}.bak"))
            yaml_polku.write_text(uusi, encoding="utf-8")
        kohde.mkdir(parents=True, exist_ok=True)
        (kohde / QUIRK_TIEDOSTO).write_text(sisalto, encoding="utf-8")

    await hass.async_add_executor_job(kirjoita)
    return {"tila": "asennettu", "hakemisto": str(kohde), "yaml_muutettu": uusi is not None, "uudelleenkaynnistys": True, "lahde": LAHDE}


async def poista_oma(hass) -> dict:
    """Virallinen tuki tuli HA:han tai käyttäjä haluaa pois: Klevran quirk-tiedosto pois (yaml-asetus jää, se on harmiton)."""
    yaml_polku = Path(hass.config.path("configuration.yaml"))
    teksti = await hass.async_add_executor_job(lambda: yaml_polku.read_text(encoding="utf-8") if yaml_polku.exists() else "")
    try:
        _, hakemisto = suunnittele_yaml(teksti)
    except Ristiriita:
        hakemisto = OLETUSPOLKU
    tiedosto = _polku(hass, hakemisto) / QUIRK_TIEDOSTO

    def poista():
        if tiedosto.exists():
            tiedosto.unlink()
            return True
        return False

    return {"poistettu": await hass.async_add_executor_job(poista)}
