#!/usr/bin/env python3
"""Tekee kuulutusten äänitiedostot luettelosta aanet/kuulutukset.json ElevenLabsilla. Ohje: docs/KUULUTUSAANET.md.

  tee_aanet.py --kuiva                    mitä tehtäisiin, merkit ja hinta-arvio. Ei verkkoa.
  tee_aanet.py --listaa-aanet             tilin äänet: tunnus, nimi, kuvaus
  tee_aanet.py --listaa-mallit            tilin puhemallit ja mitkä viidestä kielestä kukin tukee
  tee_aanet.py --nayte fi --aanet A,B --mallit X,Y     sama lause eri äänillä ja malleilla kuunneltavaksi (ei repoon)
  tee_aanet.py [--kieli fi,sv]            tekee puuttuvat ja muuttuneet
  tee_aanet.py --palvelimelta LUETTELO    hakee valmiit äänet palvelimelta. LUETTELO = laskuhelpostin src/data/kuulutusaanet.json
  tee_aanet.py --tarkista                 tarkistaa tiedostot. Ei verkkoa.
  tee_aanet.py --tiivisteet               laskee luettelon tiivisteet uudelleen, kun tekstiä on muutettu

Avain: ELEVENLABS_API_KEY. Jos sitä ei ole, lähetetään paikkamerkki ja välityspalvelin vaihtaa oikean otsakkeen.
🔴 Avainta ei tulosteta eikä tallenneta. Äänitunnus ja malli ovat tiedostossa aanet_asetukset.json, joka ei mene repoon.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import http.client
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path

TAMA = Path(__file__).resolve().parent
KANSIO = TAMA.parent / "aanet"
ASETUKSET = TAMA / "aanet_asetukset.json"
RAJAPINTA = "https://api.elevenlabs.io"
PALVELIN = "https://laskuposti.com"
MP3_MAX = 3_000_000
KIELET = ("fi", "sv", "da", "nb", "en")
KIELIKOODIT = {"nb": ("no", "nb", "nor")}       # palvelun kielitunnus: se, jonka malli ilmoittaa
HAKUMUOTO = "mp3_44100_128"  # 44,1 kHz ilman kalliimpaa tilausta. Pro-tilauksessa --haku pcm_44100: ei pakkaushäviötä
TAAJUUS = 44100              # musiikkikaiutin toistaa puheen s-äänet, 16 kHz:n tiedostossa kaikki yli 8 kHz puuttuisi
LAATU = 6                    # Ogg Vorbis mono, noin 80 kbit/s eli 10 kt sekunnissa. WAV veisi 88 kt sekunnissa
TAVOITE_LUFS = -16.0
HUIPPU_DB = -1.5
HUIPPU_MAX_DB = -1.0
HILJAISUUS_DB = -45
HINTA_1000 = 0.08            # dollaria / 1000 merkkiä (elevenlabs.io/pricing/api 27.12.2026), vaihda --hinta
NAYTE_MAX = 9
MERKKIA_S = (4, 32)          # puheen nopeus, jonka ulkopuolella ääni on katkennut tai siinä on ylimääräistä


class Virhe(Exception):
    pass


# ── Luettelo ─────────────────────────────────────────────────────────────

def tiiviste(kieli, teksti):
    return hashlib.sha256(f"{kieli}\n{teksti}".encode()).hexdigest()[:16]


def lue(polku, oletus=None):
    try:
        return json.loads(polku.read_text("utf-8"))
    except FileNotFoundError:
        if oletus is not None:
            return oletus
        raise Virhe(f"{polku.name} puuttuu.") from None
    except ValueError:
        raise Virhe(f"{polku.name} ei ole kelvollista JSONia.") from None


def kirjoita(polku, d):
    vali = polku.with_name(polku.name + ".osa")
    vali.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", "utf-8")
    vali.replace(polku)


def patkat(luettelo, kielet=KIELET):
    """[(kieli, avain, {teksti, tiedosto, tiiviste})] kaikista tehtävistä tiedostoista."""
    ulos = []
    for alku, ryhma in (("", luettelo["kuulutukset"]), ("huone_", luettelo["huoneet"])):
        for avain, k in ryhma.items():
            ulos += [(kieli, alku + avain, t) for kieli, t in k.get("tekstit", {}).items() if kieli in kielet]
    return ulos


# ── Asetukset ────────────────────────────────────────────────────────────

def kielen_asetus(asetukset, kieli):
    oletus, oma = asetukset.get("oletus") or {}, (asetukset.get("kielet") or {}).get(kieli) or {}
    return {k: oma.get(k) or oletus.get(k) or v for k, v in (("aani", ""), ("malli", ""), ("asetukset", {}))}


def aanitiiviste(a):
    """Muuttuu, kun ääni, malli tai säätö vaihtuu. Repoon menee vain tämä, ei äänen eikä mallin tunnusta."""
    return hashlib.sha256(json.dumps(a, sort_keys=True).encode()).hexdigest()[:16]


def tehtavat(luettelo, tehdyt, asetukset, kansio, kielet=KIELET, kaikki=False):
    ulos = []
    for kieli, avain, t in patkat(luettelo, kielet):
        vanha, a = tehdyt.get(t["tiedosto"]) or {}, kielen_asetus(asetukset, kieli)
        syy = ("kaikki" if kaikki else "puuttuu" if not (kansio / t["tiedosto"]).is_file()
               else "teksti" if vanha.get("teksti") != tiiviste(kieli, t["teksti"])
               else "ääni" if a["aani"] and vanha.get("aani") != aanitiiviste(a) else None)
        if syy:
            ulos.append({"kieli": kieli, "avain": avain, **t, "syy": syy})
    return ulos


def arvio(rivit, hinta=HINTA_1000):
    """{kieli: (tiedostoja, merkkejä)} ja kokonaisuus."""
    ulos = {}
    for r in rivit:
        n, m = ulos.get(r["kieli"], (0, 0))
        ulos[r["kieli"]] = (n + 1, m + len(r["teksti"]))
    merkit = sum(m for _n, m in ulos.values())
    return ulos, merkit, merkit / 1000 * hinta


# ── ElevenLabs ───────────────────────────────────────────────────────────

class _EiOhjausta(urllib.request.HTTPRedirectHandler):
    """Uudelleenohjaus veisi avaimen toiseen osoitteeseen."""

    def redirect_request(self, *_a, **_k):
        return None


def pyyda(polku, runko=None, nuku=time.sleep):
    """Vastauksen tavut. 🔴 Virheeseen vain tilakoodi ja palvelun lyhyt syykoodi."""
    pyynto = urllib.request.Request(RAJAPINTA + polku, data=None if runko is None else json.dumps(runko).encode(), headers={
        "xi-api-key": os.environ.get("ELEVENLABS_API_KEY", "").strip() or "paikkamerkki",
        "Content-Type": "application/json", "User-Agent": "tee-aanet"})
    avaaja = urllib.request.build_opener(_EiOhjausta)
    for yritys in range(4):
        try:
            with avaaja.open(pyynto, timeout=60) as v:
                return v.read()
        except urllib.error.HTTPError as e:
            try:
                d = json.loads(e.read()).get("detail")
                syy = str((d.get("status") or d.get("code") or "") if isinstance(d, dict) else "")
            except (ValueError, AttributeError, OSError):
                syy = ""
            syy = syy if re.fullmatch(r"[a-z_]{1,60}", syy) else ""
            if e.code in (429, 500, 502, 503) and syy != "quota_exceeded" and yritys < 3:
                nuku(5 * 2 ** yritys)
                continue
            ohje = {401: "Avain puuttuu, on väärä tai siltä puuttuu oikeus (Text to Speech, Models, Voices).",
                    403: "Pyyntö estettiin.", 404: "Ääntä tai mallia ei löydy tililtä."}.get(e.code, "")
            raise Virhe(f"ElevenLabs vastasi {e.code} {syy}. {ohje}".replace(" .", ".").strip()) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if yritys < 3:
                nuku(5 * 2 ** yritys)
                continue
            raise Virhe(f"ElevenLabsiin ei saatu yhteyttä ({type(e).__name__}).") from None
    raise AssertionError


def mallit():
    """{malli: {kielitunnus, …}} puhetta tekevistä malleista."""
    return {m["model_id"]: {str(k.get("language_id", "")).lower() for k in m.get("languages") or []}
            for m in json.loads(pyyda("/v1/models")) if m.get("can_do_text_to_speech")}


def kielikoodi(tuetut, malli, kieli):
    """Kielitunnus, jolla malli tuntee kielen. 🔴 Palvelu ei hylkää kieltä, jota malli ei osaa, vaan lukee tekstin väärällä kielellä."""
    if malli not in tuetut:
        raise Virhe(f"Mallia {malli} ei ole tilillä. Katso --listaa-mallit.")
    koodi = next((k for k in KIELIKOODIT.get(kieli, (kieli,)) if k in tuetut[malli]), None)
    if koodi is None:
        raise Virhe(f"Malli {malli} ei tue kieltä {kieli}. Valitse toinen malli, katso --listaa-mallit.")
    return koodi


def puhu(teksti, a, koodi, muoto=HAKUMUOTO):
    """Palvelun ääni tavuina muodossa `muoto`."""
    return pyyda(f"/v1/text-to-speech/{urllib.parse.quote(a['aani'], safe='')}?output_format={muoto}", {
        "text": teksti, "model_id": a["malli"], "language_code": koodi, "seed": int(tiiviste(koodi, teksti)[:8], 16),
        **({"voice_settings": a["asetukset"]} if a["asetukset"] else {})})


# ── Ääni ─────────────────────────────────────────────────────────────────

def ffmpeg(*osat, syote=None):
    try:
        v = subprocess.run(["ffmpeg", "-hide_banner", *(["-nostdin"] if syote is None else []), "-y", *osat], input=syote, capture_output=True, timeout=60)
    except FileNotFoundError:
        raise Virhe("ffmpeg puuttuu.") from None
    if v.returncode:
        raise Virhe("ffmpeg: " + (v.stderr.decode(errors="replace").strip().splitlines() or ["virhe"])[-1][:200])
    return v.stderr.decode(errors="replace")


def viimeistele(data, kohde, muoto=HAKUMUOTO):
    """Hiljaisuudet pois alusta ja lopusta, sama äänekkyys kaikille, huippu rajattu, lyhyet reunat. Tulos Ogg Vorbis, mono."""
    if len(data) < 1000:
        raise Virhe("palvelu palautti tyhjän äänen.")
    lahde = ("-f", "s16le", "-ar", muoto.split("_")[1], "-ac", "1") if muoto.startswith("pcm_") else ()
    leikkaa = f"silenceremove=start_periods=1:start_threshold={HILJAISUUS_DB}dB:start_silence=0.03"
    kohde.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        raaka = Path(t) / "raaka.wav"
        ffmpeg(*lahde, "-i", "pipe:0", "-ac", "1", "-af",
               f"highpass=f=60,{leikkaa},areverse,{leikkaa},areverse,aresample={TAAJUUS}", "-c:a", "pcm_s16le", str(raaka), syote=data)
        mitta = re.findall(r"I:\s+(-?[\d.]+|-inf|nan) LUFS", ffmpeg("-i", str(raaka), "-af", "apad=pad_dur=0.4,ebur128", "-f", "null", "-"))
        lufs = float(mitta[-1]) if mitta else math.nan
        if not math.isfinite(lufs) or lufs <= -60:
            raise Virhe("ääni on hiljaa.")
        vali = kohde.with_name(kohde.name + ".osa")
        try:
            ffmpeg("-i", str(raaka), "-af", f"volume={TAVOITE_LUFS - lufs:.2f}dB,alimiter=limit={HUIPPU_DB}dB:level=false:attack=2:release=50,"
                   "afade=t=in:d=0.01,apad=pad_dur=0.12", "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact",
                   "-ac", "1", "-c:a", "libvorbis", "-q:a", str(LAATU), "-f", "ogg", str(vali))
            vali.replace(kohde)
        finally:
            vali.unlink(missing_ok=True)


def mittaa(polku):
    """(kesto_s, huippu_db, muoto). Nostaa Virheen, jos tiedosto ei ole Ogg-ääni. Pakkaus säilyttää taajuuden ja kanavat."""
    try:
        if polku.read_bytes()[:4] != b"OggS":
            raise Virhe("ei ole Ogg-tiedosto")
    except OSError:
        raise Virhe("ei aukea") from None
    with tempfile.TemporaryDirectory() as t:
        purettu = Path(t) / "purettu.wav"
        ffmpeg("-i", str(polku), "-c:a", "pcm_s16le", str(purettu))
        with wave.open(str(purettu), "rb") as w:
            muoto, data = (w.getnchannels(), w.getframerate()), w.readframes(w.getnframes())
    a = array.array("h", data)
    if sys.byteorder == "big":
        a.byteswap()
    huippu = max((abs(x) for x in a), default=0)
    return len(a) / muoto[0] / muoto[1], 20 * math.log10(huippu / 32768) if huippu else -math.inf, muoto


def aanivirhe(polku, teksti):
    """Miksi tiedosto ei kelpaa, tai None."""
    if not polku.stat().st_size:
        return "on tyhjä"
    try:
        kesto, huippu, muoto = mittaa(polku)
    except Virhe as e:
        return str(e)
    if muoto != (1, TAAJUUS):
        return f"väärä muoto {muoto}"
    if huippu > HUIPPU_MAX_DB:
        return f"huippu {huippu:.1f} dB leikkaa"
    if huippu < -20:
        return "on hiljaa"
    if not max(0.4, len(teksti) / MERKKIA_S[1]) <= kesto <= 1.5 + len(teksti) / MERKKIA_S[0]:
        return f"kesto {kesto:.1f} s ei sovi tekstiin ({len(teksti)} merkkiä)"
    return None


def tarkista(luettelo, tehdyt, kansio, kielet=KIELET):
    """(virheet, puuttuvat). Puuttuva tiedosto erikseen: ennen ensimmäistä ajoa ei ole yhtään."""
    virheet, puuttuvat, tunnetut = [], [], set()
    for kieli, _avain, t in patkat(luettelo):
        tunnetut.add(t["tiedosto"])
        if kieli not in kielet:
            continue
        nimi, polku, oikea = t["tiedosto"], kansio / t["tiedosto"], tiiviste(kieli, t["teksti"])
        if t["tiiviste"] != oikea:
            virheet.append(f"{nimi}: luettelon tiiviste ei vastaa tekstiä (aja --tiivisteet)")
        if not polku.is_file():
            puuttuvat.append(nimi)
            continue
        vika, tieto = aanivirhe(polku, t["teksti"]), tehdyt.get(nimi) or {}
        if vika:
            virheet.append(f"{nimi}: {vika}")
        if tieto.get("teksti") != oikea:
            virheet.append(f"{nimi}: ääni on tehty eri tekstistä")
        if tieto.get("sha256") != hashlib.sha256(polku.read_bytes()).hexdigest():
            virheet.append(f"{nimi}: tiedosto ei ole se, jonka työkalu teki")
    virheet += [f"{p.relative_to(kansio).as_posix()}: ei ole luettelossa" for p in sorted(kansio.rglob("*.ogg"))
                if p.relative_to(kansio).as_posix() not in tunnetut]
    return virheet, puuttuvat


# ── Valmiit äänet palvelimelta ───────────────────────────────────────────

def tekstit(luettelo):
    """{avain: {kieli: teksti}} samassa muodossa kuin palvelimen luettelossa."""
    ulos = {}
    for kieli, avain, t in patkat(luettelo):
        ulos.setdefault(avain, {})[kieli] = t["teksti"]
    return ulos


def tekstien_tiiviste(d):
    """Sama luku lisäosan ja palvelimen luettelosta, kun jokainen teksti on sama. Palvelimen testi: test/kuulutustekstit.mjs."""
    rivit = sorted([a, k, t] for a, x in d.items() for k, t in x.items())
    return hashlib.sha256(json.dumps(rivit, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:16]


def tekstierot(luettelo, palvelin):
    a, b = tekstit(luettelo), palvelin.get("tekstit") or {}
    return sorted(f"{avain} ({kieli})" for avain in {*a, *b} for kieli in {*a.get(avain, {}), *b.get(avain, {})}
                  if a.get(avain, {}).get(kieli) != b.get(avain, {}).get(kieli))


def _js(x):
    """JavaScript kirjoittaa luvun 1.0 muodossa 1."""
    return int(x) if isinstance(x, float) and x.is_integer() else x


def palvelintiiviste(teksti, kieli, aani, malli, asetukset):
    """Tiedoston nimi palvelimella. 🔴 Sama kaava kuin laskuhelpostin src/services/kuulutusaanet.js `tiiviste`."""
    d = [teksti, kieli, aani, malli, [[k, _js(asetukset[k])] for k in sorted(asetukset)], HAKUMUOTO]
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:32]


def aanilaji(palvelin, avain):
    return next((x for x in ("kriittinen", "rauhallinen") if avain in (palvelin.get("kriittiset" if x == "kriittinen" else "rauhalliset") or [])), "muut")


def palvelimen_aanet(palvelin, laji):
    """Vaihtoehdot, joilla palvelin on voinut tehdä äänet: valittu ääni tai sen vara, ja kukin malli. Kaikki kuulutukset puhuu sama ääni
    (Niko 27.12.2026 klo 19.28), säädöt ovat luettelossa lajeittain (kriittinen, rauhallinen, muut)."""
    valinta = palvelin.get("valinta")
    valitut = set(valinta.values()) if isinstance(valinta, dict) else {valinta}
    tunnus = valitut.pop() if len(valitut) == 1 else None
    asetukset = (palvelin.get(f"asetukset_{laji}") if laji != "muut" else None) or palvelin.get("asetukset") or {}
    a = next((x for x in palvelin.get("aanet") or [] if x.get("tunnus") == tunnus), None)
    if palvelin.get("vaihe") != 2 or a is None:
        raise Virhe("Palvelimen luettelossa ei ole vielä valittu yhtä ääntä kaikille kuulutuksille (vaihe 2, valinta).")
    return [{"aani": x, "malli": m, "asetukset": asetukset} for x in (a.get("id"), a.get("vara_id")) if x for m in palvelin["mallit"]]


def hae_mp3(osoite, tv, nuku=time.sleep):
    """Ääni tavuina tai None, jos palvelimella ei ole sitä."""
    avaaja = urllib.request.build_opener(_EiOhjausta)
    for yritys in range(4):
        try:
            with avaaja.open(urllib.request.Request(f"{osoite}/aanet/kuulutus/{tv}.mp3", headers={"User-Agent": "tee-aanet"}), timeout=60) as v:
                data = v.read(MP3_MAX + 1)
            if len(data) > MP3_MAX or not (data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0)):
                raise Virhe("palvelin antoi tiedoston, joka ei ole mp3-ääni.")
            return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code not in (429, 500, 502, 503, 504) or yritys == 3:
                raise Virhe(f"palvelin vastasi {e.code}.") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
            if yritys == 3:
                raise Virhe(f"palvelimeen ei saatu yhteyttä ({type(e).__name__}).") from None
        nuku(5 * 2 ** yritys)
    raise AssertionError


def palvelimelta(luettelo, palvelin, tehdyt, kansio, kielet, osoite):
    """Hakee puuttuvat ja muuttuneet. → (viat, tekemättä palvelimella). Maksullisia pyyntöjä ei lähde."""
    erot = tekstierot(luettelo, palvelin)
    if erot:
        raise Virhe(f"Tekstit eivät ole samat palvelimen luettelossa: {', '.join(erot[:5])}. Korjaa ensin luettelot.")
    kriittiset = set(palvelin.get("kriittiset") or [])
    halytykset = {a for a, k in luettelo["kuulutukset"].items() if k.get("laji") in ("palo", "vesi") or a == "evac"}
    if halytykset - kriittiset:
        raise Virhe(f"Palvelimen luettelossa nämä eivät ole kriittisiä: {', '.join(sorted(halytykset - kriittiset))}.")
    omat = {k: palvelimen_aanet(palvelin, k) for k in ("kriittinen", "rauhallinen", "muut")}
    rivit, viat, puuttuu = patkat(luettelo, kielet), [], []
    for i, (kieli, avain, t) in enumerate(rivit, 1):
        nimi, polku, vanha = t["tiedosto"], kansio / t["tiedosto"], tehdyt.get(t["tiedosto"]) or {}
        vaihdot = [(palvelintiiviste(t["teksti"], kieli, **a), a) for a in omat[aanilaji(palvelin, avain)]]
        if polku.is_file() and vanha.get("lahde") in [x for x, _a in vaihdot] and vanha.get("sha256") == hashlib.sha256(polku.read_bytes()).hexdigest():
            continue
        try:
            for tv, a in vaihdot:
                if data := hae_mp3(osoite, tv):
                    break
            else:
                puuttuu.append(nimi)
                continue
            viimeistele(data, polku)
        except Virhe as e:
            raise Virhe(f"{nimi}: {e} Aja uudelleen, niin työ jatkuu tästä.") from None
        omat[aanilaji(palvelin, avain)].sort(key=lambda x: x != a)              # sama ääni ja malli löytyvät todennäköisesti myös seuraaville
        tehdyt[nimi] = {"teksti": tiiviste(kieli, t["teksti"]), "aani": aanitiiviste(a), "lahde": tv,
                        "sha256": hashlib.sha256(polku.read_bytes()).hexdigest(), "kesto_s": round(mittaa(polku)[0], 2)}
        kirjoita(kansio / "tehdyt.json", dict(sorted(tehdyt.items())))
        vika = aanivirhe(polku, t["teksti"])
        viat += [f"{nimi}: {vika}"] if vika else []
        print(f"[{i}/{len(rivit)}] {nimi}" + (f"  VIKA: {vika}" if vika else ""))
    return viat, puuttuu


# ── Komennot ─────────────────────────────────────────────────────────────

def tulosta_arvio(rivit, hinta):
    kielittain, merkit, dollarit = arvio(rivit, hinta)
    for kieli, (n, m) in kielittain.items():
        print(f"  {kieli}: {n} tiedostoa, {m} merkkiä")
    print(f"  yhteensä: {len(rivit)} tiedostoa, {merkit} merkkiä, arviolta {dollarit:.2f} $ (hinta {hinta} $ / 1000 merkkiä)")


def tee(rivit, asetukset, tehdyt, kansio, muoto=HAKUMUOTO):
    kielet = dict.fromkeys(r["kieli"] for r in rivit)
    omat = {k: kielen_asetus(asetukset, k) for k in kielet}
    for k, a in omat.items():
        if not a["aani"] or not a["malli"]:
            raise Virhe(f"Kieleltä {k} puuttuu ääni tai malli ({ASETUKSET.name}). Kokeile ensin --nayte.")
    tuetut = mallit()
    koodit = {k: kielikoodi(tuetut, a["malli"], k) for k, a in omat.items()}      # kaikki kielet ennen ensimmäistä maksullista pyyntöä
    viat = []
    for i, r in enumerate(rivit, 1):
        a, polku = omat[r["kieli"]], kansio / r["tiedosto"]
        try:
            viimeistele(puhu(r["teksti"], a, koodit[r["kieli"]], muoto), polku, muoto)
        except Virhe as e:
            raise Virhe(f"{r['tiedosto']}: {e} Valmiina {i - 1}/{len(rivit)}, aja uudelleen, niin työ jatkuu tästä.") from None
        tehdyt[r["tiedosto"]] = {"teksti": tiiviste(r["kieli"], r["teksti"]), "aani": aanitiiviste(a),
                                 "sha256": hashlib.sha256(polku.read_bytes()).hexdigest(), "kesto_s": round(mittaa(polku)[0], 2)}
        kirjoita(kansio / "tehdyt.json", dict(sorted(tehdyt.items())))
        vika = aanivirhe(polku, r["teksti"])
        viat += [f"{r['tiedosto']}: {vika}"] if vika else []
        print(f"[{i}/{len(rivit)}] {r['tiedosto']}" + (f"  VIKA: {vika}" if vika else ""))
    return viat


def nayte(luettelo, kieli, aanet, mallit_, avain, asetukset, ulos, kuiva, muoto=HAKUMUOTO):
    try:
        teksti = luettelo["kuulutukset"][avain]["tekstit"][kieli]["teksti"]
    except KeyError:
        raise Virhe(f"Kuulutusta {avain} ei ole kielellä {kieli}.") from None
    a = kielen_asetus(asetukset, kieli)
    parit = [(x, m) for x in aanet or [a["aani"]] for m in mallit_ or [a["malli"]]]
    if not all(x and m for x, m in parit):
        raise Virhe("Anna --aanet ja --mallit (tai täytä asetukset). Tunnukset: --listaa-aanet, --listaa-mallit.")
    if len(parit) > NAYTE_MAX:
        raise Virhe(f"Enintään {NAYTE_MAX} näytettä kerralla.")
    print(f"«{teksti}»\n  {len(parit)} näytettä, {len(parit) * len(teksti)} merkkiä")
    if kuiva:
        return
    tuetut = mallit()
    koodit = {m: kielikoodi(tuetut, m, kieli) for _x, m in parit}
    for x, m in parit:
        polku = ulos / "{}_{}_{}_{}.ogg".format(kieli, avain, *(re.sub(r"[^A-Za-z0-9_-]", "", y) for y in (x, m)))
        viimeistele(puhu(teksti, {"aani": x, "malli": m, "asetukset": a["asetukset"]}, koodit[m], muoto), polku, muoto)
        print(f"  {polku}")


def main(argit=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--kansio", type=Path, default=KANSIO)
    p.add_argument("--asetukset", type=Path, default=ASETUKSET)
    p.add_argument("--kieli", help="esim. fi,sv (oletus kaikki)")
    p.add_argument("--hinta", type=float, default=HINTA_1000, help="dollaria / 1000 merkkiä")
    p.add_argument("--haku", default=HAKUMUOTO, choices=(HAKUMUOTO, "mp3_44100_192", "pcm_44100", "pcm_48000", "pcm_24000"), help="palvelun äänimuoto")
    p.add_argument("--kaikki", action="store_true", help="tee myös muuttumattomat")
    p.add_argument("--aanet", help="näytteen äänitunnukset pilkulla")
    p.add_argument("--mallit", help="näytteen mallit pilkulla")
    p.add_argument("--lause", default="palo_savu", help="näytteen kuulutuksen avain")
    p.add_argument("--ulos", type=Path, default=TAMA / "naytteet", help="näytteiden kansio")
    p.add_argument("--kuiva", action="store_true")
    t = p.add_mutually_exclusive_group()
    for nimi in ("tarkista", "tiivisteet", "listaa-aanet", "listaa-mallit"):
        t.add_argument("--" + nimi, action="store_true")
    t.add_argument("--nayte", metavar="KIELI", choices=KIELET)
    t.add_argument("--palvelimelta", metavar="LUETTELO", type=Path)
    o = p.parse_args(argit)
    kielet = tuple(x for x in (o.kieli or ",".join(KIELET)).split(",") if x)
    if not kielet or set(kielet) - set(KIELET):
        raise Virhe("Kieli on fi, sv, da, nb tai en.")

    if o.listaa_mallit:
        for m, tuetut in sorted(mallit().items()):
            osaa = [k for k in KIELET if any(x in tuetut for x in KIELIKOODIT.get(k, (k,)))]
            print(f"{m}: {', '.join(osaa) or 'ei yhtään viidestä'}{'  ← kaikki viisi' if len(osaa) == len(KIELET) else ''}")
        return 0
    if o.listaa_aanet:
        for v in json.loads(pyyda("/v1/voices")).get("voices") or []:
            print(f"{v.get('voice_id')}  {v.get('name')}  {', '.join(str(x) for x in (v.get('labels') or {}).values())}")
        return 0

    luettelo = lue(o.kansio / "kuulutukset.json")
    if o.tiivisteet:
        for kieli, _avain, t in patkat(luettelo):
            t["tiiviste"] = tiiviste(kieli, t["teksti"])
        kirjoita(o.kansio / "kuulutukset.json", luettelo)
        return 0
    tehdyt = lue(o.kansio / "tehdyt.json", {})
    if o.tarkista:
        virheet, puuttuvat = tarkista(luettelo, tehdyt, o.kansio, kielet)
        for v in virheet:
            print("VIRHE " + v)
        if puuttuvat:
            print(f"PUUTTUU {len(puuttuvat)} tiedostoa, esim. {', '.join(puuttuvat[:3])}")
        if not virheet:
            print("Kaikki kunnossa." if not puuttuvat else "Muut ovat kunnossa. Puuttuvat puhutaan kodin puhepalvelulla.")
        return 1 if virheet else 0
    if o.palvelimelta:
        viat, puuttuu = palvelimelta(luettelo, lue(o.palvelimelta), tehdyt, o.kansio, kielet, PALVELIN)
        if puuttuu:
            print(f"Palvelimella ei ole vielä {len(puuttuu)} ääntä, esim. {', '.join(puuttuu[:3])}. Ne puhutaan kodin puhepalvelulla. Aja myöhemmin uudelleen.")
        return 1 if viat else 0
    asetukset = lue(o.asetukset, {})
    if o.nayte:
        nayte(luettelo, o.nayte, *([x for x in (y or "").split(",") if x] for y in (o.aanet, o.mallit)), o.lause, asetukset, o.ulos, o.kuiva, o.haku)
        return 0
    rivit = tehtavat(luettelo, tehdyt, asetukset, o.kansio, kielet, o.kaikki)
    tulosta_arvio(rivit, o.hinta)
    if o.kuiva or not rivit:
        return 0
    viat = tee(rivit, asetukset, tehdyt, o.kansio, o.haku)
    return 1 if viat else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Virhe as e:
        sys.exit(str(e))
