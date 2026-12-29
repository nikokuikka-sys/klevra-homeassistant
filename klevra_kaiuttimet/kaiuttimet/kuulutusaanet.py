"""Valmiit kuulutukset äänitiedostoina: avain + kieli + huone → ääni, tai None → integraatio käyttää puhepalvelua.

🔴 Mikään funktio ei nosta virhettä puuttuvasta tai rikkinäisestä tiedostosta: palohälytys ei saa kaatua ääneen.
🔴 Luettelo ja äänet luetaan levyltä: kutsu säikeestä (`asyncio.to_thread`).
"""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path

from .kuulutus import KESTO_MAX_S, MERKIT, Aani
from . import purku
from .purku import lue_aani

KIELET = ("fi", "sv", "da", "nb", "en")
HUONEITA_MAX = 3             # useampi huone venyttäisi kuulutusta: silloin yleinen kuulutus
TAUKO_S = 0.25               # pätkien väliin
KRIITTISET = ("palo", "vesi")              # toistuvat kuittaukseen asti (Niko 18.12.2026)
SARJAT = (*KRIITTISET, "rauhallinen")      # lajit, jotka kuulutetaan aina kaikilla näillä kielillä. rauhallinen = kuitattu, ohi ja koekäyttö: kerran
KRIITTISET_KIELET = ("fi", "sv", "en")
KIELITAUKO_S = 0.3
KIERROSTAUKO_S = 0.9         # äänitteen loppuun. Toiston väliin jää 1,5 s: lisäksi tason tarkistus ja merkkiäänen hiljainen alku
EVAC = "evac"                # «Evac! Evac!» palohälytyksissä merkkiäänen jälkeen, aina englanniksi
KANSIO = Path(__file__).resolve().parent.parent / "aanet"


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


def laji(avain, kansio=None):
    """palo | sauna | vesi | muu, tai None."""
    luettelo = lue_luettelo(kansio)
    k = luettelo["kuulutukset"].get(avain) if luettelo else None
    return k.get("laji") if isinstance(k, dict) else None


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
    return polut if polut and all(_on(p) for p in polut) and purku.toimii() else None


def _on(polku):
    try:
        return polku.is_file() and polku.stat().st_size > 0
    except OSError:
        return False


def aani(avain, kieli, huoneet=(), kansio=None):
    """Kuulutus yhtenä äänenä tai None."""
    polut = hae(avain, kieli, huoneet, kansio)
    if not polut:
        return None
    try:
        osat = [lue_aani(p) for p in polut]
    except OSError:
        return None
    taajuus, kanavat = osat[0].taajuus, osat[0].kanavat
    if any((o.taajuus, o.kanavat) != (taajuus, kanavat) for o in osat):
        return None
    ulos = Aani(taajuus, kanavat, bytes(int(TAUKO_S * taajuus) * kanavat * 2).join(o.data for o in osat))
    return ulos if ulos.kesto_s <= KESTO_MAX_S else None


def wav(avaimet, kieli, kansio=None):
    """Tavalliset kuulutukset peräkkäin yhtenä WAV-tiedostona tai None. Hälytystä ei anneta ulos: se soi vain hälytyksessä."""
    if not avaimet or any(laji(a, kansio) in (None, *KRIITTISET) for a in avaimet):
        return None
    osat = [aani(a, kieli, kansio=kansio) for a in avaimet]
    if None in osat or any((o.taajuus, o.kanavat) != (osat[0].taajuus, osat[0].kanavat) for o in osat):
        return None
    ulos, tauko = io.BytesIO(), bytes(int(TAUKO_S * osat[0].taajuus) * osat[0].kanavat * 2)
    with wave.open(ulos, "wb") as w:
        w.setnchannels(osat[0].kanavat)
        w.setsampwidth(2)
        w.setframerate(osat[0].taajuus)
        w.writeframes(tauko.join(o.data for o in osat))
    return ulos.getvalue()


_viimeisin = (None, None)      # hälytys toistuu samana: levyltä luetaan vain kerran, myös silloin kun ensimmäinen luku ei ehtinyt


def kriittiset_kielet(avain, kansio=None):
    """Kielet, joilla sarja soi valmiina. Ilman suomea [] → puhepalvelu."""
    kielet = [k for k in KRIITTISET_KIELET if hae(avain, k, kansio=kansio)]
    return kielet if KRIITTISET_KIELET[0] in kielet else []


def sarja(avain, huoneet=(), kansio=None):
    """Lajien SARJAT kuulutus yhtenä katkottomana äänenä: merkkiääni, palossa «Evac! Evac!», sitten sama kuulutus suomeksi,
    ruotsiksi ja englanniksi. None, jos suomi puuttuu.

    Evacin, ruotsin tai englannin puuttuminen ei estä suomea."""
    global _viimeisin
    if laji(avain, kansio) not in SARJAT:
        return None
    try:
        polut = {k: hae(avain, k, huoneet, kansio) or [] for k in KRIITTISET_KIELET}
        evac = (hae(EVAC, "en", kansio=kansio) or []) if laji(avain, kansio) == "palo" else []
        tunnus = (avain, [(str(p), p.stat().st_mtime_ns, p.stat().st_size) for x in (evac, *polut.values()) for p in x])
    except OSError:
        return None
    vanha, ulos = _viimeisin
    if vanha == tunnus:
        return ulos
    merkki = MERKIT[laji(avain, kansio)]
    osat = [aani(avain, k, huoneet, kansio) for k in KRIITTISET_KIELET]
    if osat[0] is None:
        return None
    osat = [o for o in ([aani(EVAC, "en", kansio=kansio)] if evac else []) + osat if o is not None and (o.taajuus, o.kanavat) == (merkki.taajuus, merkki.kanavat)]
    tauko = bytes(int(KIELITAUKO_S * merkki.taajuus) * merkki.kanavat * 2)
    ulos = Aani(merkki.taajuus, merkki.kanavat, merkki.data + tauko.join(o.data for o in osat) + bytes(int(KIERROSTAUKO_S * merkki.taajuus) * merkki.kanavat * 2))
    if ulos.kesto_s > KESTO_MAX_S:
        return sarja(avain, (), kansio) if huoneet else None
    _viimeisin = (tunnus, ulos)
    return ulos


def kokeilun_osat(avain, kansio=None):
    """Kuunneltavan kuulutuksen avaimet soittojärjestyksessä, tai None, jos avain ei ole kuunneltavissa.

    🔴 Hälytys kuunnellaan aina koekäyttönä: alku kertoo sen ennen hälytystä. Jos alku puuttuu, mitään ei soiteta."""
    luettelo = lue_luettelo(kansio)
    k = luettelo["kuulutukset"].get(avain) if luettelo and isinstance(avain, str) else None
    if not isinstance(k, dict) or not k.get("ryhma"):
        return None
    return ["koekaytto", avain, "testi_loppu"] if k.get("laji") in KRIITTISET else [avain]


def piilossa_ulos(kieli, kansio=None):
    """Tavalliset kuulutukset, joita ei näytetä kuunneltavien listalla: {avain, laji, teksti, valmis}. Integraatio soittaa ne muiden kanssa."""
    luettelo, kieli = lue_luettelo(kansio), kieli_koodi(kieli)
    if luettelo is None or kieli is None:
        return []
    return [{"avain": a, "laji": k["laji"], "teksti": k["tekstit"][kieli]["teksti"], "valmis": hae(a, kieli, kansio=kansio) is not None}
            for a, k in luettelo["kuulutukset"].items() if not k.get("ryhma") and k.get("laji") not in SARJAT and kieli in (k.get("tekstit") or {})]


def luettelo_ulos(kieli, kansio=None):
    """Kuunneltavat kuulutukset riveinä: {avain, ryhma, ryhman_nimi, nimi, laji, teksti, puhuttava, valmis, kriittinen, kielet}.

    `kielet` = millä kielillä kuulutus soi peräkkäin. Kriittisissä se ei riipu valitusta kielestä.

    `puhuttava` luetaan puhepalvelulla sellaisenaan, jos valmista ei ole. Palohälytyksessä siinä on testin alku ja loppu."""
    luettelo, kieli = lue_luettelo(kansio), kieli_koodi(kieli)
    if luettelo is None or kieli is None:
        return []
    kuulutukset, ulos = luettelo["kuulutukset"], []
    for a, k in kuulutukset.items():
        if k.get("ryhma"):
            osat, kriittinen_ = kokeilun_osat(a, kansio), k["laji"] in KRIITTISET
            omat = kriittiset_kielet(a, kansio) if k["laji"] in SARJAT else [kieli] if hae(a, kieli, kansio=kansio) else []
            valmis = bool(omat) and all(hae(x, kieli, kansio=kansio) for x in osat if x != a)
            ulos.append({"avain": a, "ryhma": k["ryhma"], "ryhman_nimi": luettelo["ryhmat"][k["ryhma"]], "nimi": k["nimi"], "laji": k["laji"],
                         "teksti": k["tekstit"][kieli]["teksti"], "puhuttava": " ".join(kuulutukset[x]["tekstit"][kieli]["teksti"] for x in osat),
                         "valmis": valmis, "kriittinen": kriittinen_, "kielet": omat if valmis else [kieli]})
    return ulos
