#!/usr/bin/env python3
"""🏭 VUOKRALAITTEEN VALMISTELU, VAIHE A: kuva NVMe:lle ja laitetiedosto data-osiolle.
[Niko 17.12.2026 ~8.15: vuokralaitteen pilotti, Raspberry Pi 5 + NVMe; klevra-home docs/suunnitelmat/VUOKRALAITE-PI5.md 2]

Ajetaan Raspberry Pi 5:llä, joka on käynnistetty «tehdas-SD-kortilta» (Raspberry Pi OS Lite), rootina:

    sudo python3 -I tehdas_kirjoita.py --kuva klevra-home-pi_rpi5-64_<v>.zip --sha256 <tiiviste> \
        --era /media/era [--eeprom]

Tekee järjestyksessä ja pysähtyy ensimmäiseen virheeseen:
 1. (--eeprom) Käynnistysjärjestys NVMe ensin: BOOT_ORDER=0xf416 ja PCIE_PROBE=1 (rpi-eeprom-config).
 2. Tarkistaa kohteen: NVMe-levy (/dev/nvmeXnY), ei se levy, jolta tämä järjestelmä käynnistyi, eikä liitettynä.
 3. Tarkistaa kuvan SHA256:n ENNEN kirjoitusta (levykuva/versiot.env), kirjoittaa sen ja lukee takaisin.
 4. Data-osio (GPT-nimi hassos-data): e2fsck, tarkistus että kuvassa on klevra (Klevra Home Pi) ja ettei laitetiedostoa
    ole, sitten `klevra-laite.json` polkuun supervisor/homeassistant/ (laitteella /config/klevra-laite.json, jota
    custom_components/klevra/liitos.py lukee). Kirjoitus debugfs:llä ilman liittämistä, oikeudet 600 / root.
 5. Erän laitetiedosto poistetaan eräkansiosta (ylikirjoitus + poisto), ja kaytetyt.log saa rivin (aika, laitetunnus).

🔴 ERÄN LAITETIEDOSTOT tekee klevra-homen/laskuhelpostin `tyokalut/korttiprovisio.mjs --vain-tarra --montako N`
palvelimen ympäristössä (laitesalaisuus syntyy siellä, Klevraan jää vain tiiviste; korttilaite.js:n turvamalli: ei
HTTP-reittiä). Yksi tiedosto per laite, muoto {laite, salaisuus, palvelin}. Tämä skripti ei luo salaisuuksia.
🔴 SALAISUUS EI MENE LOKIIN EIKÄ TULOSTEESEEN. Vain laitetunnus.
🔴 LEVYN YLIKIRJOITUS ON PERUUTTAMATON. Siksi kohde tarkistetaan tiukasti, eikä tavallista levyä (/dev/sdX, mmcblk)
hyväksytä. `--testi` sallii tavallisen tiedoston kohteena (simulaatiotestit, ei laitteella).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile

LOHKO = 4 * 1024 * 1024
KOHDE_RE = re.compile(r"^/dev/nvme\d+n\d+$")
LAITE_RE = re.compile(r"^KL[0-9A-HJKMNP-TV-Z]{12}$")  # korttilaite.js: 'KL' + AAKKOSET (ei I, L, O, U)
SALAISUUS_RE = re.compile(r"^[A-Za-z0-9_-]{40,64}$")  # 32 tavua base64url = 43 merkkiä
DATA_NIMI = "hassos-data"
HA_HAKEMISTO = "/supervisor/homeassistant"
LAITETIEDOSTO = HA_HAKEMISTO + "/klevra-laite.json"
KLEVRA_MANIFEST = HA_HAKEMISTO + "/custom_components/klevra/manifest.json"
EEPROM = {"BOOT_ORDER": "0xf416", "PCIE_PROBE": "1"}


class Virhe(Exception):
    """Pysäyttää valmistelun. Viesti näytetään valmistelijalle (ei salaisuuksia)."""


# ── Puhtaat osat ─────────────────────────────────────────────────────────────

def eeprom_asetukset(teksti: str) -> str:
    """rpi-eeprom-config-teksti → sama, jossa BOOT_ORDER ja PCIE_PROBE asetettu. Muut rivit ennallaan."""
    rivit, nahty = [], set()
    for r in (teksti or "").splitlines():
        avain = r.split("=", 1)[0].strip()
        if avain in EEPROM and "=" in r:
            rivit.append(f"{avain}={EEPROM[avain]}")
            nahty.add(avain)
        else:
            rivit.append(r)
    for avain, arvo in EEPROM.items():
        if avain not in nahty:
            rivit.append(f"{avain}={arvo}")
    return "\n".join(rivit) + "\n"


def lue_eran_tiedosto(polku: str) -> dict:
    """Erän laitetiedosto → {laite, salaisuus, palvelin}. Virheellinen tiedosto pysäyttää (ei puolivalmista)."""
    try:
        with open(polku, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        raise Virhe(f"erän tiedostoa ei voi lukea: {os.path.basename(polku)}") from None
    laite, salaisuus, palvelin = (str(d.get(k) or "").strip() for k in ("laite", "salaisuus", "palvelin"))
    if not LAITE_RE.match(laite):
        raise Virhe(f"laitetunnus ei kelpaa: {os.path.basename(polku)}")
    if not SALAISUUS_RE.match(salaisuus):
        raise Virhe(f"salaisuus puuttuu tai ei kelpaa: {laite}")
    if not re.match(r"^https://[a-z0-9.-]+\.[a-z]{2,}$", palvelin):
        raise Virhe(f"palvelin ei kelpaa (vaaditaan https): {laite}")
    return {"laite": laite, "salaisuus": salaisuus, "palvelin": palvelin}


def seuraava_eran_tiedosto(kansio: str) -> str:
    try:
        nimet = sorted(n for n in os.listdir(kansio) if n.endswith(".json") and not n.startswith("."))
    except OSError:
        raise Virhe(f"eräkansiota ei voi lukea: {kansio}") from None
    if not nimet:
        raise Virhe("erässä ei ole enää laitetiedostoja")
    return os.path.join(kansio, nimet[0])


def laitetiedosto(d: dict) -> bytes:
    """Sama muoto kuin korttiprovisio.mjs:n laitetiedosto (liitos.py lukee kentät laite, salaisuus, palvelin)."""
    return (json.dumps({
        "laite": d["laite"], "salaisuus": d["salaisuus"], "palvelin": d["palvelin"],
        "_ohje": "Klevra Home -laitetunniste. Älä kopioi toiselle kortille: tunnus on laitekohtainen.",
    }, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def tarkista_kohde(kohde: str, mounts: str, juurilevy: str | None, testi: bool = False) -> None:
    """Peruuttamattoman kirjoituksen portti."""
    if testi:
        if not os.path.isfile(kohde):
            raise Virhe("testitilassa kohteen on oltava tavallinen tiedosto")
        return
    if not KOHDE_RE.match(kohde):
        raise Virhe(f"kohde ei ole NVMe-levy (/dev/nvmeXnY): {kohde}")
    if juurilevy and os.path.basename(kohde) == os.path.basename(juurilevy):
        raise Virhe("kohde on levy, jolta tämä järjestelmä käynnistyi")
    for rivi in (mounts or "").splitlines():
        laite = rivi.split(" ", 1)[0]
        if laite == kohde or laite.startswith(kohde + "p"):
            raise Virhe(f"kohteen osio on liitettynä: {laite}")


# ── Kuva ─────────────────────────────────────────────────────────────────────

def _avaa_kuva(polku: str):
    """(virta, koko). Zip: ainoa .img-jäsen puretaan virtana; muuten raakakuva."""
    if polku.endswith(".zip"):
        z = zipfile.ZipFile(polku)
        jasenet = [i for i in z.infolist() if i.filename.endswith(".img")]
        if len(jasenet) != 1:
            raise Virhe("zipissä pitää olla täsmälleen yksi .img")
        return z.open(jasenet[0]), jasenet[0].file_size
    return open(polku, "rb"), os.path.getsize(polku)


def kuvan_tiiviste(polku: str) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    virta, _ = _avaa_kuva(polku)
    with virta:
        while b := virta.read(LOHKO):
            h.update(b)
            n += len(b)
    return h.hexdigest(), n


def kirjoita_kuva(polku: str, kohde: str, odotettu: str) -> int:
    tiiviste, koko = kuvan_tiiviste(polku)
    if tiiviste != odotettu.lower():
        raise Virhe("kuvan SHA256 ei täsmää: ei kirjoiteta")
    virta, _ = _avaa_kuva(polku)
    with virta, open(kohde, "r+b" if os.path.exists(kohde) else "wb") as ulos:
        while b := virta.read(LOHKO):
            ulos.write(b)
        ulos.flush()
        os.fsync(ulos.fileno())
    h = hashlib.sha256()
    with open(kohde, "rb") as f:
        jaljella = koko
        while jaljella > 0 and (b := f.read(min(LOHKO, jaljella))):
            h.update(b)
            jaljella -= len(b)
    if h.hexdigest() != tiiviste:
        raise Virhe("takaisinluku ei täsmää: levy voi olla viallinen")
    return koko


# ── Data-osio (debugfs, ei liittämistä) ──────────────────────────────────────

def _aja(*komento, syote=None, sallitut=(0,)):
    r = subprocess.run(list(komento), input=syote, capture_output=True, text=True)
    if r.returncode not in sallitut:
        raise Virhe(f"{komento[0]} epäonnistui ({r.returncode})")
    return r


def _debugfs(osio, *pyynnot, kirjoitus=False):
    """debugfs komennot vakiosyötteestä. Paluukoodi on 0 myös epäonnistuneesta komennosta, joten tulos tarkistetaan
    erikseen (_on_olemassa)."""
    args = ["debugfs"] + (["-w"] if kirjoitus else []) + ["-f", "-", osio]
    return subprocess.run(args, input="\n".join(pyynnot) + "\n", capture_output=True, text=True)


def _on_olemassa(osio, polku) -> bool:
    r = _debugfs(osio, f"stat {polku}")
    return r.returncode == 0 and "Inode:" in r.stdout


def data_osio(kohde: str) -> str:
    """hassos-data GPT-nimellä (kuten esitayta.sh), ei numerolla."""
    _aja("partprobe", kohde, sallitut=(0, 1))
    t = json.loads(_aja("sfdisk", "-J", kohde).stdout)["partitiontable"]
    for o in t["partitions"]:
        if o.get("name") == DATA_NIMI:
            return o["node"]
    raise Virhe("hassos-data-osiota ei löytynyt kirjoitetulta levyltä")


def kirjoita_laitetiedosto(osio: str, d: dict) -> None:
    _aja("e2fsck", "-fy", osio, sallitut=(0, 1))
    nimio = _aja("e2label", osio).stdout.strip()
    if nimio != DATA_NIMI:
        raise Virhe(f"osion nimiö ei ole {DATA_NIMI}")
    if not _on_olemassa(osio, KLEVRA_MANIFEST):
        raise Virhe("data-osiolla ei ole klevra-integraatiota: väärä kuva (ei Klevra Home Pi)")
    if _on_olemassa(osio, LAITETIEDOSTO):
        raise Virhe("data-osiolla on jo klevra-laite.json: ei ylikirjoiteta")
    # Väliaikainen tiedosto muistissa (/dev/shm), oikeudet 600, ylikirjoitus ennen poistoa.
    hakemisto = "/dev/shm" if os.path.isdir("/dev/shm") else None
    fd, tmp = tempfile.mkstemp(prefix="klevra-", dir=hakemisto)
    sisalto = laitetiedosto(d)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, sisalto)
        os.close(fd)
        r = _debugfs(osio, f"write {tmp} {LAITETIEDOSTO}", f"sif {LAITETIEDOSTO} mode 0100600",
                     f"sif {LAITETIEDOSTO} uid 0", f"sif {LAITETIEDOSTO} gid 0", kirjoitus=True)
        if r.returncode != 0:
            raise Virhe("laitetiedoston kirjoitus epäonnistui")
    finally:
        try:
            with open(tmp, "r+b") as f:
                f.write(b"\0" * len(sisalto))
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if not _on_olemassa(osio, LAITETIEDOSTO):
        raise Virhe("laitetiedostoa ei löydy kirjoituksen jälkeen")
    _aja("e2fsck", "-fn", osio)


def havita_eran_tiedosto(polku: str, laite: str, kansio: str) -> None:
    koko = os.path.getsize(polku)
    with open(polku, "r+b") as f:
        f.write(b"\0" * koko)
        f.flush()
        os.fsync(f.fileno())
    os.unlink(polku)
    with open(os.path.join(kansio, "kaytetyt.log"), "a", encoding="utf-8") as f:
        f.write(f"{_dt.datetime.now(_dt.timezone.utc).isoformat(timespec='seconds')} {laite}\n")
        f.flush()
        os.fsync(f.fileno())


# ── Pääohjelma ───────────────────────────────────────────────────────────────

def _juurilevy() -> str | None:
    try:
        juuri = subprocess.run(["findmnt", "-no", "SOURCE", "/"], capture_output=True, text=True).stdout.strip()
        isa = subprocess.run(["lsblk", "-no", "PKNAME", juuri], capture_output=True, text=True).stdout.strip()
        return "/dev/" + isa if isa else juuri
    except OSError:
        return None


def paivita_eeprom() -> bool:
    nyt = _aja("rpi-eeprom-config").stdout
    uusi = eeprom_asetukset(nyt)
    if uusi.strip() == nyt.strip():
        return False
    with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
        f.write(uusi)
    try:
        _aja("rpi-eeprom-config", "--apply", f.name)
    finally:
        os.unlink(f.name)
    return True


def aja(args) -> dict:
    tiedosto = seuraava_eran_tiedosto(args.era)
    d = lue_eran_tiedosto(tiedosto)
    with open("/proc/mounts", encoding="utf-8") if os.path.exists("/proc/mounts") else open(os.devnull) as f:
        mounts = f.read()
    tarkista_kohde(args.kohde, mounts, None if args.testi else _juurilevy(), args.testi)
    eeprom = paivita_eeprom() if args.eeprom else None
    if args.kuiva:
        return {"kuiva": True, "laite": d["laite"], "kohde": args.kohde, "eeprom": eeprom}
    koko = kirjoita_kuva(args.kuva, args.kohde, args.sha256)
    osio = args.osio or data_osio(args.kohde)
    kirjoita_laitetiedosto(osio, d)
    havita_eran_tiedosto(tiedosto, d["laite"], args.era)
    return {"laite": d["laite"], "kohde": args.kohde, "kirjoitettu_mt": round(koko / 1e6, 1), "eeprom": eeprom}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Vuokralaitteen valmistelu: kuva NVMe:lle ja laitetiedosto.")
    p.add_argument("--kuva", required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--era", required=True, help="eräkansio: yksi laitetiedosto (.json) per laite")
    p.add_argument("--kohde", default="/dev/nvme0n1")
    p.add_argument("--osio", help="data-osio (vain testeissä; muuten haetaan GPT-nimellä)")
    p.add_argument("--eeprom", action="store_true")
    p.add_argument("--kuiva", action="store_true", help="tarkista kaikki, älä kirjoita levylle")
    p.add_argument("--testi", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    if args.osio and not args.testi:
        print("VIRHE: --osio vain testitilassa", file=sys.stderr)
        return 2
    try:
        tulos = aja(args)
    except Virhe as e:
        print(f"VIRHE: {e}", file=sys.stderr)
        return 1
    print(json.dumps(tulos, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
