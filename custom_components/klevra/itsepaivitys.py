"""🔄 ITSEPÄIVITYS ILMAN HACSIA (HALLINTA 65, 1.86.0; Home 1 17.12.2026).

Levykuvan laitteissa on vain HA 2026.11+:n Marketplace, eikä Klevra ole sen luettelossa, joten `hacs_lataa` ei päivitä niitä
(Nikon Pi jäi versioon 1.80.2). Tämä lataa integraation suoraan Klevran julkaisusta:

· Osoite rakennetaan TÄÄLLÄ versiosta: vain `nikokuikka-sys/klevra-homeassistant`, vain tagin `vX.Y.Z` julkaisun liite
  `klevra-X.Y.Z.zip`. Palvelin ei voi antaa mielivaltaista URL:ia.
· SHA256 on pakollinen ja tulee palvelimelta (julkaisutyönkulku laskee sen). Väärä tiiviste → ei mitään muutoksia.
· Paketti puretaan custom_components-kansion ULKOPUOLELLE (`/config/.klevra_paivitys/`). 🔴 HA:n lataaja ei ohita
  pisteellä alkavia kansioita (loader._get_custom_components: kaikki `is_dir()`), joten `.klevra_vanha` custom_componentsissa
  ladattaisiin toisena `klevra`-integraationa. Varakopio on samassa paikassa, samassa tiedostojärjestelmässä (`os.replace`).
· Ennen vaihtoa: zip-slip-suoja, manifest (domain ja versio) ja tuontitesti erillisessä prosessissa.
· Vaihto: nykyinen → varakopioksi, uusi → paikalleen. Jos jälkimmäinen epäonnistuu, vanha palautetaan heti.
· Merkki `tila.json`: uusi versio vahvistaa onnistuneen käynnistyksen (`vahvista`). Jos uuden version käynnistys kaatuu ja
  merkki on tuore, `__init__` palauttaa edellisen version ja käynnistää HA:n uudelleen (`palauta`).
"""
from __future__ import annotations

import hashlib
import io
import json
import ctypes
import errno
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

# 🔁 Repon siirto R7media-organisaatioon (Niko 19.12.2026): ladataan ensin uudesta osoitteesta ja vasta sitten vanhasta. Ennen siirtoa uusi
# osoite antaa 404 ja vanha toimii; siirron jälkeen uusi toimii suoraan. Paketin aitous on SHA256 palvelimelta, ei osoite.
REPOT = ("R7media/klevra-homeassistant", "nikokuikka-sys/klevra-homeassistant")
REPO = REPOT[0]
MAX_TAVUA = 5 * 1024 * 1024
MAX_PURETTU = 25 * 1024 * 1024
TUORE_S = 30 * 60
_VERSIO = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


class EiKelpaa(Exception):
    """Syy on käyttäjälle näytettävä koodi."""


def urlit(versio: str) -> list[str]:
    """Kaikki sallitut latausosoitteet kokeilujärjestyksessä (uusi repo, vanha repo)."""
    return [f"https://github.com/{r}/releases/download/v{versio}/klevra-{versio}.zip" for r in REPOT]


def url(versio: str) -> str:
    return urlit(versio)[0]


def _osat(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def tarkista_pyynto(versio, sha, nykyinen: str) -> tuple[str, str]:
    v, s = str(versio or ""), str(sha or "").lower()
    if not _VERSIO.match(v):
        raise EiKelpaa("versio_ei_kelpaa")
    if not _SHA.match(s):
        raise EiKelpaa("tiiviste_ei_kelpaa")
    if _VERSIO.match(str(nykyinen or "")) and _osat(v) <= _osat(nykyinen):
        raise EiKelpaa("versio_ei_uudempi")
    return v, s


async def lue_kokonaan(virta, max_tavua: int = MAX_TAVUA) -> bytes:
    """Lukee vastauksen loppuun asti paloina (aiohttp `StreamReader.iter_chunked`).

    🔴 EI `read(n)`: se palauttaa vain puskurissa olevan palan (HA:n aiohttp 3.13: 16 384 tavua 603 438:sta), jolloin
    tiiviste ei koskaan täsmännyt ja jokainen itsepäivitys 1.86.0–1.88.0 hylättiin hiljaa (klevra-home #702, Niko 17.12.2026).
    """
    buf = bytearray()
    async for pala in virta.iter_chunked(65536):
        buf += pala
        if len(buf) > max_tavua:
            raise EiKelpaa("paketti_liian_suuri")
    return bytes(buf)


def tarkista_tiiviste(data: bytes, sha: str) -> None:
    if len(data) > MAX_TAVUA:
        raise EiKelpaa("paketti_liian_suuri")
    if hashlib.sha256(data).hexdigest() != sha:
        raise EiKelpaa("tiiviste_ei_tasmaa")


def pura(data: bytes, kohde: Path) -> Path:
    """Purkaa paketin kansioon `kohde/klevra`. Vain polut `klevra/…`, ei absoluuttisia, ei `..`, ei symlinkkejä."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise EiKelpaa("paketti_ei_kelpaa") from None
    yhteensa = 0
    for i in z.infolist():
        n = i.filename
        if "\\" in n or n.startswith("/") or ".." in Path(n).parts or not n.startswith("klevra/"):
            raise EiKelpaa("paketti_ei_kelpaa")
        if stat.S_ISLNK(i.external_attr >> 16):
            raise EiKelpaa("paketti_ei_kelpaa")
        yhteensa += i.file_size
        if yhteensa > MAX_PURETTU:
            raise EiKelpaa("paketti_liian_suuri")
    if kohde.exists():
        shutil.rmtree(kohde)
    kohde.mkdir(parents=True)
    z.extractall(kohde)
    return kohde / "klevra"


def tarkista_paketti(hakemisto: Path, versio: str) -> None:
    try:
        m = json.loads((hakemisto / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise EiKelpaa("paketti_ei_kelpaa") from None
    if m.get("domain") != "klevra" or str(m.get("version")) != versio:
        raise EiKelpaa("paketti_vaara_versio")
    for t in ("__init__.py", "const.py"):
        if not (hakemisto / t).is_file():
            raise EiKelpaa("paketti_ei_kelpaa")


def tuontitesti(juuri: Path, python: str | None = None) -> None:
    """Uusi paketti tuodaan erillisessä prosessissa (HA:n omalla Pythonilla): syntaksi- ja tuontivirhe estää vaihdon."""
    koodi = "import sys; sys.path.insert(0, sys.argv[1]); import klevra, klevra.const, klevra.hallinta"
    try:
        r = subprocess.run([python or sys.executable, "-c", koodi, str(juuri)], cwd=str(juuri),
                           capture_output=True, timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise EiKelpaa("tuontitesti_epaonnistui") from None
    if r.returncode != 0:
        raise EiKelpaa("tuontitesti_epaonnistui")


def _merkki(tyo: Path) -> Path:
    return tyo / "tila.json"


#: Merkin luku ja kirjoitus tehdään eri säikeistä: odotuksen virkistys ei saa kirjoittaa vanhaa merkkiä juuri vaihdetun version päälle.
_LUKKO = threading.RLock()


def kirjoita_merkki(tyo: Path, versio: str, edellinen: str, nyt: float | None = None, **lisa) -> None:
    with _LUKKO:
        tyo.mkdir(parents=True, exist_ok=True)
        vali = tyo / "tila.uusi"                    # sähkökatko kesken kirjoituksen ei saa viedä merkkiä
        vali.write_text(json.dumps({**lisa, "versio": versio, "edellinen": edellinen, "aika": nyt or time.time()}), encoding="utf-8")
        os.replace(vali, _merkki(tyo))


def virkista_merkki(tyo: Path, nyt: float | None = None) -> None:
    """Uudelleenkäynnistys odotti toista asennusta: palautuksen aikaraja (TUORE_S) alkaa vasta käynnistyksestä. Ilman merkkiä ei tehdä mitään."""
    with _LUKKO:
        m = lue_merkki(tyo)
        if m and m.get("versio"):
            kirjoita_merkki(tyo, m["versio"], m.get("edellinen"), nyt, **{k: m[k] for k in ("kaynnistyi",) if k in m})


def merkitse_kaynnistys(tyo: Path, nykyinen: str, nyt: float | None = None) -> None:
    """Uuden version ensimmäinen käynnistys: palautuksen aikaraja alkaa tästä. Home Assistant saattoi käynnistyä vasta tuntien päästä vaihdosta
    (este, sähkökatko, käynnistys muualta), eikä automaattinen palautus saa silloin olla pois päältä."""
    with _LUKKO:
        m = lue_merkki(tyo)
        if m and m.get("versio") == nykyinen and not m.get("kaynnistyi"):
            kirjoita_merkki(tyo, nykyinen, m.get("edellinen"), nyt, kaynnistyi=True)


def lue_merkki(tyo: Path) -> dict | None:
    try:
        return json.loads(_merkki(tyo).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def vahvista(tyo: Path) -> bool:
    """Uusi versio käynnistyi: merkki pois (varakopio jää palautusta varten)."""
    with _LUKKO:
        try:
            _merkki(tyo).unlink()
            return True
        except OSError:
            return False


def tuore_paivitys(tyo: Path, nykyinen: str, nyt: float | None = None) -> bool:
    m = lue_merkki(tyo)
    return bool(m and m.get("versio") == nykyinen and (nyt or time.time()) - float(m.get("aika") or 0) < TUORE_S)


# 🔁 ATOMINEN VAIHTO (Levykuvakoodari 17.12.2026, 1.86.1): Linuxin renameat2(RENAME_EXCHANGE) vaihtaa kaksi olemassa olevaa kansiota
# yhdellä kutsulla, joten custom_components/klevra ei puutu hetkeäkään (ei edes sähkökatkossa). HAOS:n levykuvaan ei voi lisätä
# korjaavaa käynnistysriviä (järjestelmäosio vain luku), joten ikkuna poistetaan täällä. Tuntematon arkkitehtuuri, vanha ydin tai
# tiedostojärjestelmä ilman tukea (ENOSYS/EINVAL) → vanha kahden os.replace-kutsun vaihto.
_RENAMEAT2 = {"x86_64": 316, "amd64": 316, "aarch64": 276, "arm64": 276, "armv7l": 382, "armv6l": 382, "i686": 353, "i386": 353}
_AT_FDCWD = -100
_RENAME_EXCHANGE = 2


def vaihda_atomisesti(a: Path, b: Path) -> bool:
    """Vaihtaa kansiot a ja b keskenään atomisesti. False = ei tukea (kutsuja käyttää varatapaa); muu virhe → OSError."""
    nro = _RENAMEAT2.get(platform.machine().lower())
    if nro is None or not sys.platform.startswith("linux"):
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return False
    r = libc.syscall(ctypes.c_long(nro), ctypes.c_int(_AT_FDCWD), os.fsencode(str(a)),
                     ctypes.c_int(_AT_FDCWD), os.fsencode(str(b)), ctypes.c_uint(_RENAME_EXCHANGE))
    if r == 0:
        return True
    e = ctypes.get_errno()
    if e in (errno.ENOSYS, errno.EINVAL):
        return False
    raise OSError(e, os.strerror(e))


def vaihda(cc: Path, uusi: Path, tyo: Path) -> None:
    """Uusi custom_components/klevraksi, nykyinen tyo/vanha/klevra-kansioon.
    🔴 Ensisijaisesti atominen vaihto: klevra ei puutu hetkeäkään. Varatapa: nykyinen pois ja uusi tilalle; jos jälkimmäinen
    epäonnistuu, vanha palautetaan heti."""
    nyky, vanha = cc / "klevra", tyo / "vanha" / "klevra"
    if vanha.exists():
        shutil.rmtree(vanha)
    vanha.parent.mkdir(parents=True, exist_ok=True)
    if vaihda_atomisesti(uusi, nyky):
        try:
            os.replace(uusi, vanha)   # uusi-polussa on nyt edellinen versio (custom_componentsin ulkopuolella)
        except OSError:
            vaihda_atomisesti(uusi, nyky)   # takaisin: ilman varakopiota ei vaihdeta (palautus ja vahvistus tarvitsevat sen)
            raise
        return
    os.replace(nyky, vanha)
    try:
        os.replace(uusi, nyky)
    except OSError:
        os.replace(vanha, nyky)
        raise


def palauta(cc: Path, tyo: Path) -> str:
    """Edellinen versio takaisin. Hylätty versio jää kansioon tyo/hylatty. Palauttaa palautetun version."""
    nyky, vanha, hylatty = cc / "klevra", tyo / "vanha" / "klevra", tyo / "hylatty" / "klevra"
    try:
        versio = str(json.loads((vanha / "manifest.json").read_text(encoding="utf-8")).get("version") or "")
    except (OSError, ValueError):
        raise EiKelpaa("ei_edellista_versiota") from None
    if hylatty.exists():
        shutil.rmtree(hylatty)
    hylatty.parent.mkdir(parents=True, exist_ok=True)
    if nyky.exists() and vaihda_atomisesti(vanha, nyky):
        os.replace(vanha, hylatty)   # vanha-polussa on nyt hylätty versio
        return versio
    if nyky.exists():
        os.replace(nyky, hylatty)
    try:
        os.replace(vanha, nyky)
    except OSError:
        if hylatty.exists() and not nyky.exists():
            os.replace(hylatty, nyky)
        raise
    return versio
