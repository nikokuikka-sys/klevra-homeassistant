"""Valmiit kuulutukset äänitiedostoina: avain + kieli + huone → WAV, tai None → käytetään puhepalvelua kuten ennen.

Sama tiedosto on lisäosassa (`kaiuttimet/`) ja integraatiossa (`custom_components/klevra/`). Muuta molempia:
tests_kaiuttimet/test_kuulutusaanet.py vertaa ne. Vain Pythonin omat kirjastot, ei verkkoa eikä Home Assistantia.
🔴 Mikään funktio ei nosta virhettä puuttuvasta tai rikkinäisestä tiedostosta: palohälytys ei saa kaatua ääneen.
🔴 Luettelo ja tiedostot luetaan levyltä, joten Home Assistantissa kutsu säikeestä (`hass.async_add_executor_job`).
"""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

KIELET = ("fi", "sv", "da", "nb", "en")
PALO = {"savu": "palo_savu", "haka": "palo_haka", "kaasu": "palo_kaasu"}     # paloturvan laji → avain
HUONEITA_MAX = 3             # useampi huone venyttäisi kuulutusta: silloin yleinen kuulutus
TAUKO_S = 0.25               # pätkien väliin
KESTO_MAX_S = 60             # lisäosan rajapinnan raja


def _oletuskansio():
    tama = Path(__file__).resolve().parent
    return next((k for k in (tama / "aanet", tama.parent / "aanet") if (k / "kuulutukset.json").is_file()), tama / "aanet")


KANSIO = _oletuskansio()


def kieli_koodi(kieli):
    """«fi-FI», «sv_SE», «no», «nn» → fi, sv, nb, nb. Tuntematon kieli → None."""
    k = str(kieli or "").strip().lower().replace("_", "-").split("-")[0]
    k = "nb" if k in ("no", "nn") else k
    return k if k in KIELET else None


def _siisti(teksti):
    return " ".join(str(teksti or "").casefold().split()).rstrip(".! ")


def lue_luettelo(kansio=None):
    """Luettelo tai None, jos sitä ei ole tai se on rikki."""
    try:
        d = json.loads((Path(kansio or KANSIO) / "kuulutukset.json").read_text("utf-8"))
        return d if isinstance(d["kuulutukset"], dict) and isinstance(d["huoneet"], dict) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def huone_avain(luettelo, nimi):
    """Kodin huoneen nimi → huoneen avain. Vain täsmälleen sama nimi: «Makuuhuone 2» ja oma nimi → None."""
    n = _siisti(nimi)
    if not n:
        return None
    return next((a for a, h in luettelo["huoneet"].items() if n in map(_siisti, h["nimet"])), None)


def avain_tekstista(teksti, kansio=None):
    """Kodin oman automaation teksti («Sauna on lämmin») → avain. Vain täsmälleen sama teksti millä tahansa kielellä:
    «Sauna on lämmin, 72 astetta» kertoo enemmän kuin valmis ääni, joten se jää puhepalvelulle."""
    luettelo, t = lue_luettelo(kansio), _siisti(teksti)
    if luettelo is None or not t:
        return None
    return next((a for a, k in luettelo["kuulutukset"].items()
                 if any(_siisti(x["teksti"]) == t for x in k.get("tekstit", {}).values())), None)


def laji(avain, kansio=None):
    """palo | sauna | vesi | muu, tai None. Lisäosan rajapinnassa ei ole lajia «vesi»: lähetä se lajina «muu»."""
    luettelo = lue_luettelo(kansio)
    k = luettelo["kuulutukset"].get(avain) if luettelo else None
    return k.get("laji") if isinstance(k, dict) else None


def teksti(avain, kieli, kansio=None):
    """Kuulutuksen sanat näytettäväksi ja puhepalvelulle, tai None. Koosteella (palo_testi) ei ole omaa tekstiä."""
    luettelo = lue_luettelo(kansio)
    try:
        return luettelo["kuulutukset"][avain]["tekstit"][kieli_koodi(kieli)]["teksti"]
    except (KeyError, TypeError):
        return None


def osoite(juuri, avain, kieli, kansio=None):
    """Mediasoittimen osoite, jossa avain kulkee mukana: `<juuri>/fi/sauna_lammin.wav?klevra_kuulutus=sauna_lammin`.

    🔴 Ilman avainta kuulutuksesta jäisi jäljelle vain tiedosto, eikä integraatio tunnistaisi saunaa eikä laajentaisi sitä
    muihin kaiuttimiin. Vain yhden tiedoston kuulutus; muille None."""
    polut = hae(avain, kieli, kansio=kansio)
    if not polut or len(polut) != 1:
        return None
    return f"{str(juuri).rstrip('/')}/{kieli_koodi(kieli)}/{polut[0].name}?klevra_kuulutus={quote(avain)}"


def avain_osoitteesta(url, kansio=None):
    """`osoite`-funktion osoite → avain. Tuntematon avain ja vieras osoite → None."""
    try:
        avain = (parse_qs(urlsplit(str(url or "")).query).get("klevra_kuulutus") or [None])[0]
    except ValueError:
        return None
    return avain if avain and laji(avain, kansio) else None


def hae(avain, kieli, huoneet=(), kansio=None):
    """Kuulutuksen tiedostot soittojärjestyksessä tai None, jos yksikin tarvittava puuttuu.

    `huoneet`: kodin huoneiden nimet. Oma huonenimi (tai yli kolme huonetta) → yleinen kuulutus ilman huoneita: osittainen
    luettelo antaisi väärän kuvan siitä, missä hälyttää."""
    kansio = Path(kansio or KANSIO)
    luettelo, kieli = lue_luettelo(kansio), kieli_koodi(kieli)
    if luettelo is None or kieli is None:
        return None
    try:
        k = luettelo["kuulutukset"][avain]
        nimet = [huoneet] if isinstance(huoneet, str) else [h for h in huoneet or () if h]
        avaimet = list(dict.fromkeys(huone_avain(luettelo, h) for h in nimet))
        if None in avaimet or len(avaimet) > HUONEITA_MAX:
            avaimet = []
        polut = []
        for osa in k.get("osat") or ([avain, "*huone"] if k.get("huone") else [avain]):
            if osa == "*huone":
                huonepolut = [kansio / luettelo["huoneet"][h]["tekstit"][kieli]["tiedosto"] for h in avaimet]
                # Huoneen ääni puuttuu: yleinen hälytys valmiilla äänellä on parempi kuin hälytys puhepalvelun varassa.
                polut += huonepolut if all(_on(p) for p in huonepolut) else []
            else:
                polut.append(kansio / luettelo["kuulutukset"][osa]["tekstit"][kieli]["tiedosto"])
    except (KeyError, TypeError, AttributeError):
        return None
    return polut if polut and all(_on(p) for p in polut) else None


def _on(polku):
    try:
        return polku.is_file() and polku.stat().st_size > 44         # 44 = pelkkä WAV-otsake
    except OSError:
        return False


def aani(avain, kieli, huoneet=(), kansio=None):
    """Kuulutus yhtenä WAV-tiedostona (tavuina), jonka lisäosan `POST /api/v1/kuulutus` ja mediasoittimet hyväksyvät, tai None."""
    polut = hae(avain, kieli, huoneet, kansio)
    if not polut:
        return None
    try:
        muoto, osat = None, []
        for p in polut:
            with wave.open(str(p), "rb") as w:
                m = (w.getnchannels(), w.getsampwidth(), w.getframerate())
                if m[1] != 2 or (muoto or m) != m:
                    return None
                muoto = m
                data = w.readframes(w.getnframes())
                if not data:
                    return None
                osat.append(data)
        kehys = muoto[0] * muoto[1]
        data = bytes(int(TAUKO_S * muoto[2]) * kehys).join(osat)
        if len(data) / kehys / muoto[2] > KESTO_MAX_S:
            return None
        ulos = io.BytesIO()
        with wave.open(ulos, "wb") as w:
            w.setnchannels(muoto[0])
            w.setsampwidth(muoto[1])
            w.setframerate(muoto[2])
            w.writeframes(data)
        return ulos.getvalue()
    except (OSError, EOFError, wave.Error):
        return None
