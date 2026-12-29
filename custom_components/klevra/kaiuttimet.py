"""🔊 KAIUTTIMET: lisäosan «Klevra Kaiuttimet» käyttö Home Assistantista (Niko 27.12.2026).

Sovellus → Klevran palvelin → tämä → lisäosan rajapinta (`klevra_kaiuttimet/docs/RAJAPINTA.md`) → Bluetooth-kaiutin.
Kolme tehtävää: 1) lisäosan asennus ja rajapinnan avain omistajan painalluksesta, 2) kaiuttimen haku, liittäminen ja säätö,
3) palohälytys ja saunan kuulutus suoraan kaiuttimiin ilman Music Assistantia.

🔴 Bluetooth-osoite ei lähde kodista eikä lokiin: haetulla kaiuttimella on lyhytikäinen `loyto`, liitetyllä lisäosan `tunnus`.
🔴 Rajapinnan avain on vain Home Assistantin omassa tallennuksessa ja lisäosan asetuksissa. Ei lokiin, ei tulokseen.
🔴 Kuulutus on lisä: sen virhe tai hitaus ei saa estää eikä viivästyttää nykyisiä kuulutuksia (paloturva.py ajaa tämän rinnalla).
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
import secrets
import time
import wave
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

from . import etayhteys

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_kaiuttimet"
KAIKKI = "kaikki"              # kuuntelun kohde: jokainen kaiutin ja valitut muut soittimet
LISAOSA = "klevra_kaiuttimet"
OSOITE = "http://172.30.32.1:8747/api/v1"     # vain Supervisorin sisäverkko, kiinteä: palvelin ei voi ohjata pyyntöä muualle
RAJAPINTA = 1
PYYNTO_RAJA_S = 4              # palvelin odottaa koko vastausta 8 s: lisäosa + syyn selvitys + matka
ESTE_RAJA_S = 1.5
ESTE_ILMAN_AVAINTA_S = 5       # lisäosaa ei ole vielä kysytty, joten Supervisorille jää enemmän aikaa
KUULUTUS_RAJA_S = 7            # lisäosa vastaa, kun ääni on alkanut tai Music Assistant on saanut kaiuttimen: viimeistään noin 5,6 s (hälytys 5 s)
PUHE_RAJA_S = 4                # puheen teko; sen jälkeen soitetaan lisäosan oma ääni
ASENNUS_RAJA_S = 20 * 60       # Raspberry rakentaa lisäosan itse
VASTAUS_ODOTUS_S = 120
LOYTO_IKA_S = 600
KAUPPA_RAJA_S = 300            # kauppa noudetaan gitillä: Raspberryllä usein yli Supervisor-asiakkaan oletuksen 10 s
MUSIIKKI_RAJA_S = 1.5          # sivu ei odota pidempään: hitaan vastauksen saa seuraava kysely
MUSIIKKI_IKA_S = 15
MA_VAHINTAAN = (2, 11)         # vanhempi Music Assistant ei hyväksy lisäosan soitinta (klevra_kaiuttimet/docs/RAJAT.md)
SIIRTO_VAHINTAAN = (0, 2, 2)   # lisäosan versio, josta alkaen kaiuttimen voi siirtää toiselle sovittimelle
VALMISTAJA = "Klevra Home"     # lisäosan soittimien valmistaja laiterekisterissä (RAJAPINTA.md: soitin.valmistaja)
TUNNETUT_VALI = timedelta(minutes=1)
SYKE_VALI = timedelta(seconds=20)   # lisäosa jättää soinnin pois, kun yhteyttä ei ole ollut 45 sekuntiin (hälytyksen varatie)
TUORE_S = 150                  # tätä vanhempi tieto ei kerro, kuuluuko hälytys
SAUNA_KERAYS_S = 1.5           # automaatio kutsuu usein jokaista kaiutinta erikseen
SAUNA_TOISTO_S = 10
AANI_MAX_S = 60
# Tapahtumat, jotka omistaja voi valita kuulutettaviksi. 🔴 Oletus on pois (`tapahtumat` on tyhjä). Sauna ja palohälytys kuuluvat omilla ehdoillaan.
TAPAHTUMAT = ("pesukone_valmis", "pyykit_pesukone", "kuivausrumpu_valmis", "pyykit_kuivausrumpu", "astianpesukone_valmis", "vika_pesukone", "vika_kuivausrumpu",
              "vika_astianpesukone", "vika_jaakaappi", "vika_pakastin", "vika_jaakaappi_pakastin", "palovaroitin_testi",
              "sahko_halpa_pian", "sahko_halpa_nyt", "sahko_kallis_pian", "sahko_kallis_nyt", "sahko_halpa_yo")
# Sähkön hinnan kuulutuksen perään: soi vain toisen kanssa, joten sitä ei valita erikseen.
LISAT = ("sahko_muista_pesukone", "sahko_muista_astianpesukone", "sahko_muista_auto", "sahko_siirra")
KUULUTETTU_S = 24 * 3600          # sama `tunniste` ei soi uudelleen tänä aikana
_KUULUTUSTUNNISTE = re.compile(r"^[a-z0-9_:-]{1,60}$")
_SOITIN = re.compile(r"^(?:media_player\.[a-z0-9_]{1,200}|[A-Za-z0-9_-]{1,64})$")
SAUNAN_AANET = {"sauna lämpenee": "sauna_lampenee", "sauna on lämmin": "sauna_lammin"}
# hiljaiset koskee saunan ja valittujen tapahtumien kuulutusta, ei palohälytystä eikä vesivuotoa (paloturva.py)
# `kuulutustaso`: tavallisten ilmoitusten voimakkuus päivällä, None = oletus. `soittimet`: {tunnus tai media_player: {kuulutukset, ero}}. 🔴 Muu soitin
# (televisio, ohjauspaneeli) on mukana vain omistajan valinnasta. `katselun_aikana`: ilmoitus saa sulkea television sovelluksen.
OLETUKSET = {"sauna_kaikkiin": True, "hiljaiset": {"alku": "23:00", "loppu": "07:00"}, "tapahtumat": [],
             "kuulutustaso": None, "soittimet": {}, "katselun_aikana": False, "kuulutuskieli": "fi"}
# Tavallisten ilmoitusten kieli kodissa. 🔴 Ei Home Assistantin kielestä: se on usein englanti suomalaisessakin kodissa. Hälytyksillä on omat kielensä.
KUULUTUSKIELET = ("fi", "sv", "da", "nb", "en")
TASO_PAIVA, TASO_YO = 70, {"sauna": 45, "muu": 40}        # samat kuin kaiutinlisäosan kuulutus.py; yö 22–07
ERO_MAX = 20
VIIVE_HETI_VAHINTAAN = (0, 5, 1)  # lisäosan versio, josta alkaen viiveen muutos kuuluu noin sekunnissa. Ennen: 2 ms sekunnissa
LEIKKEET_VAHINTAAN = (0, 5, 0)    # lisäosan versio, josta alkaen monta kuulutusta peräkkäin, ääni muille soittimille ja yhteinen laturiasetus
_KELLO = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

_MAC = re.compile(r"(?i)(?<![0-9a-f])(?:[0-9a-f]{2}[:_-]){5}[0-9a-f]{2}(?![0-9a-f])")
_TUNNUS = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SOVITIN = re.compile(r"^hci(\d{1,3})$")
_AANI = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_KIELI = re.compile(r"^[a-z]{2}$")
# 🔴 Saunan kuulutus viedään kaikkiin kaiuttimiin vain, kun lause varmasti kertoo saunan lämpenevän tai olevan lämmin. Sana «sauna» ei
# riitä («Saunan siivous on valmis»), eikä kielto, ehto tai kysymys kelpaa.
_SAUNA = re.compile(r"\b(?:(?:sauna|kiuas)(?: (?:on|nyt|jo|taas|pian|kohta|juuri|alkaa|alkoi|alkanut|valmis ja|\d+ (?:astetta|asteessa) ja)){0,4}"
                    r" (?:lämpenee|lämpiää|lämmennyt|lämmin|lämpenemään|lämpiämään|lämmetä|lämpenemässä|lämpiämässä)"
                    r"|(?:saunan|kiukaan) (?:lämmitys|lämpeneminen) (?:on )?(?:alkoi|alkaa|alkanut|käynnistyi|käynnistynyt|aloitettu))\b")
_EHTO = re.compile(r"\b(?:jos|kun|kunnes|onko|ettei|ei|eikä|milloin|koska|ennen kuin)\b")
# Klevran paneelisovellus ilmoittautuu Music Assistantiin tällä nimellä (Soitin.java OLETUSNIMI), kunnes nimi vaihdetaan. Vain varalla: ks. paneelit().
_PANEELI = re.compile(r"(?i)^ohjauspaneeli(?: \S.*)?$")
_TIIVISTE = re.compile(r"^[0-9a-f]{32}$")        # laitetunnus.soitin_tunnus
PANEELEJA_MAX = 50
VIIVE_RAJA_S = 1.5

VIRHEET = {
    "ei_supervisoria": ("Tämä Home Assistant ei tue lisäosia.", None),
    "lisaosa_puuttuu": ("Klevra Kaiuttimet ei ole asennettu.", "Asenna se ensin Kaiuttimet-sivulta."),
    "lisaosa_pois": ("Klevra Kaiuttimet ei ole käynnissä.", "Käynnistä se Kaiuttimet-sivulta."),
    "yhdistettava": ("Klevra ei ole vielä yhteydessä Klevra Kaiuttimiin.", "Ota se käyttöön Kaiuttimet-sivulta."),
    "lisaosa_vanha": ("Klevra Kaiuttimet pitää päivittää.", "Päivitä se Kaiuttimet-sivulta."),
    "lisaosa_ei_vastaa": ("Klevra Kaiuttimet ei vastaa.", "Odota hetki ja yritä uudelleen."),
    "asennus_kaynnissa": ("Klevra Kaiuttimien asennus on kesken.", "Odota, että se valmistuu."),
    "loyto_vanhentunut": ("Haun tulos on vanhentunut.", "Hae kaiuttimet uudelleen."),
    "vaara_pyynto": ("Pyyntöä ei voitu käyttää.", None),
    "aani_puuttuu": ("Tälle kuulutukselle ei ole vielä ääntä.", "Lisää Home Assistantiin puhepalvelu tai odota Klevra Kaiuttimien päivitystä."),
}


class KaiutinVirhe(Exception):
    """Syykoodi hallinnalle. `tiedot`: valmis viesti ja ohje."""

    def __init__(self, koodi, viesti=None, ohje=None):
        super().__init__(koodi)
        oma = VIRHEET.get(koodi, (None, None))
        self.tiedot = {"viesti": viesti or oma[0], "ohje": ohje if viesti else oma[1]}


class EiVastaa(Exception):
    """Lisäosan rajapinta ei vastannut."""


class Tulos(dict):
    """{tunnus: None = kuuluu, muuten syy}. `valmis`: äänitetty kuulutus soi, joten puhetta ei tarvita."""

    valmis = False


# ── Puhtaat funktiot ─────────────────────────────────────────────────────

def teksti(x, katto=300):
    """Näytettävä teksti ilman Bluetooth-osoitetta tai None."""
    if not isinstance(x, str):
        return None
    return _MAC.sub("", x).strip()[:katto] or None


def _luku(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _virhe(x):
    if not isinstance(x, dict) or not x.get("koodi"):
        return None
    return {"koodi": str(x["koodi"])[:40], "viesti": teksti(x.get("viesti")), "ohje": teksti(x.get("ohje"), 500)}


def _hereilla(k):
    """«Pidä hereillä laturissa» (lisäosa 0.2.0). Vanhempi lisäosa ei anna kenttiä: ne jäävät pois, eikä sovellus näytä asetusta."""
    if not isinstance(k.get("pida_hereilla"), bool):
        return {}
    h = k.get("hereilla") if isinstance(k.get("hereilla"), dict) else {}
    lisa = {"laturissa": h["laturissa"] if isinstance(h["laturissa"], bool) else None, "kodin_valinta": h.get("kodin_valinta") is True} if "laturissa" in h else {}
    return {"pida_hereilla": k["pida_hereilla"], "hereilla": {**lisa, "tila": teksti(h.get("tila"), 20), "selite": teksti(h.get("selite")),
                                                              "huomautus": teksti(h.get("huomautus")), "varoitus": _virhe(h.get("varoitus"))}}


SOINTI = ("basso", "keski", "diskantti")
SOINTI_RAJA = 6
_VALINTA = re.compile(r"^[a-z0-9_]{1,30}$")


def _sointi(k):
    """Basso, keskiäänet ja diskantti (lisäosa 0.4.0). Vanhempi lisäosa ei anna kenttää: se jää pois, eikä sovellus näytä riviä."""
    s = k.get("sointi")
    if not isinstance(s, dict) or any(type(s.get(n)) is not int or abs(s[n]) > SOINTI_RAJA for n in SOINTI):
        return {}
    v = s.get("valinta")
    return {"sointi": {**{n: s[n] for n in SOINTI}, "valinta": v if isinstance(v, str) and _VALINTA.match(v) else None,
                       "tila": teksti(s.get("tila"), 20), "selite": teksti(s.get("selite")), "raja": SOINTI_RAJA}}


def _saadetty(k):
    s = _sointi(k).get("sointi")
    return bool(s) and any(s[n] for n in SOINTI)


def kunto_ulos(d):
    """Lisäosan äänen kunto sovellukselle. `luvut` jää pois: sen kentät voivat muuttua."""
    rivit = d.get("havainnot")
    if not isinstance(rivit, list):
        raise KaiutinVirhe("lisaosa_ei_vastaa")
    rivit = [{"taso": x["taso"], "teksti": teksti(x.get("teksti"), 2000)} for x in rivit if isinstance(x, dict) and x.get("taso") in ("ei", "od", "ok")]
    return {"havainnot": [x for x in rivit if x["teksti"]][:20], "teksti": teksti(d.get("teksti"), 12000), **_mittaus_ulos(d)}


def _mittaus(x):
    """Yksi mittaus: ajat Unix-sekunteina ja häiriöiden osuus soitosta. Kelvoton → None."""
    if not isinstance(x, dict) or type(x.get("soitto_s")) is not int:
        return None
    return {**{n: _luku(x.get(n)) for n in ("alkoi", "loppui", "soitto_s", "hairio_s", "hairio_pros")}, "sovitin": teksti(x.get("sovitin"), 40)}


def _mittaus_ulos(d):
    """Mittauksen alku, vertailu ja neuvo (lisäosa 0.4.1). Vanhempi lisäosa ei anna kenttiä: ne jäävät pois, eikä sovellus näytä nappia."""
    if (m := _mittaus(d.get("mittaus"))) is None:
        return {}
    syy = d["mittaus"].get("syy")
    lisat = [{"otsikko": teksti(x.get("otsikko"), 60), "teksti": teksti(x.get("teksti"), 2000)} for x in d.get("lisatiedot") or [] if isinstance(x, dict)]
    return {"mittaus": {**m, "syy": syy if syy in ("sovitin", "omistaja") else None}, "edellinen": _mittaus(d.get("edellinen")),
            "neuvo": teksti(d.get("neuvo")), "lisatiedot": [x for x in lisat if x["otsikko"] and x["teksti"]][:10]}


def _sovitinnro(x):
    """Lisäosan sovitintunnus (hci1) → numero sovellukselle (1) tai None."""
    o = _SOVITIN.match(x) if isinstance(x, str) else None
    return int(o[1]) if o else None


def sovittimet_ulos(rivit):
    """Lisäosan sovittimet sovellukselle. 🔴 Vain nimetyt kentät: `osoite` ja sovittimen oma `nimi` (usein laitteen verkkonimi) eivät lähde."""
    ulos = []
    for s in rivit:
        nro = _sovitinnro(s.get("tunnus"))
        if nro is None:
            continue
        laji = {"usb": "usb", "uart": "oma"}.get(s.get("vayla"), "muu")
        ulos.append({"nro": nro, "laji": laji, "nimi": {"usb": "USB-sovitin", "oma": "Laitteen oma Bluetooth"}.get(laji, "Bluetooth-sovitin"),
                     "paalla": s.get("paalla") is True, "lisatty": _luku(s.get("lisatty")), "suositus": _luku(s.get("suositus")), "yhdistetty": _luku(s.get("yhdistetty"))})
    ulos.sort(key=lambda s: s["nro"])
    nimet = [s["nimi"] for s in ulos]
    for i, s in enumerate(ulos):
        if nimet.count(s["nimi"]) > 1:
            s["nimi"] += f" {nimet[:i + 1].count(nimet[i])}"
    return ulos


def osaa_siirtaa(versio, vahintaan=SIIRTO_VAHINTAAN):
    """Tunteeko kaiutinlisäosa siirron toiselle sovittimelle. Puuttuva tai outo versio = ei."""
    o = re.match(r"(\d+)\.(\d+)\.(\d+)", str(versio or ""))
    return bool(o) and tuple(map(int, o.groups())) >= vahintaan


def kaiutin_ulos(k, media_player=None):
    """Lisäosan kaiutin → sovelluksen kaiutin. `media_player`: sama kaiutin Home Assistantissa, None = ei tunnistettu.
    🔴 Vain nimetyt kentät: `osoite` ja `osoite_lyhyt` eivät lähde. `sovitin` on sovittimen numero (`sovittimet_ulos`), ei osoite."""
    h = k.get("halytys") if isinstance(k.get("halytys"), dict) else {}
    return {
        "tunnus": str(k.get("tunnus") or ""), "nimi": teksti(k.get("nimi"), 60) or "Kaiutin", "huone": teksti(k.get("huone"), 60),
        "malli": teksti(k.get("malli"), 60), "erottelu": None, "media_player": media_player,
        "tila": str(k.get("tila") or "ei_tavoitettavissa")[:30], "tila_selite": teksti(k.get("tila_selite")),
        "soi": k.get("soi") is True, "voimakkuus": _luku(k.get("voimakkuus")), "mykistetty": k.get("mykistetty") is True,
        "viive_ms": _luku(k.get("viive_ms")) or 0, "akku": _luku(k.get("akku")),
        "halytys": {"kuuluu": h.get("kuuluu") is True, "syy": teksti(h.get("syy"), 40), "selite": teksti(h.get("selite"))},
        "virhe": _virhe(k.get("virhe")), "uusi_yritys_s": _luku(k.get("uusi_yritys_s")), "sovitin": _sovitinnro(k.get("sovitin")),
        **_hereilla(k), **_sointi(k),
    }


def erottele(rivit):
    """Samannimisille järjestysnumero (`erottelu`), koska osoitteen loppua ei näytetä. Järjestys on kutsujan."""
    nimet = [r["nimi"].lower() for r in rivit]
    laskuri = {}
    for r, n in zip(rivit, nimet):
        if nimet.count(n) > 1:
            laskuri[n] = laskuri.get(n, 0) + 1
            r["erottelu"] = str(laskuri[n])
    return rivit


def on_saunakuulutus(t):
    """Kertooko teksti varmasti, että sauna lämpenee tai on lämmin."""
    t = re.sub(r"[,:–—-]+ ", " ", " ".join(str(t or "").lower().split()))
    for lause in re.findall(r"[^.!?]+[.!?]*", t):
        o = _SAUNA.search(lause)
        if o and not lause.endswith("?") and not _EHTO.search(lause[:o.start()]):
            return True
    return False


def hiljaista(nyt, alku, loppu):
    """Onko kellonaika «HH:MM» hiljaisissa tunneissa. Sama alku ja loppu = ei hiljaisia tunteja."""
    return alku <= nyt < loppu if alku <= loppu else nyt >= alku or nyt < loppu


def seuraava_vaihe(tila, kaiuttimia, m):
    """Ohjatun käyttöönoton seuraava vaihe koodina. None = ei tiedetä. `m` = musiikki.py:n tila tai None.

    Integraation oman päivityksen kertoo palvelin, koska vanha integraatio ei tunne tätä."""
    if tila == "asennus_kaynnissa":
        return "asennus_kesken"
    if tila in ("lisaosa_puuttuu", "lisaosa_pois", "yhdistettava", "lisaosa_vanha"):
        return "asenna"
    if tila != "kunnossa":
        return "korjaa"                     # tilan oma viesti kertoo, mitä tehdään
    if not kaiuttimia:
        return "liita_kaiutin"
    if not isinstance(m, dict):
        return None
    if m.get("tyo"):
        return "musiikki_kesken"
    if m.get("vaihe") in ("asentamatta", "pysaytetty"):
        return "musiikki_liita"
    versio = re.match(r"(\d+)\.(\d+)", str((m.get("ma") or {}).get("versio") or ""))
    if versio and tuple(map(int, versio.groups())) < MA_VAHINTAAN and versio.group(1) != "0":
        return "musiikki_paivita"
    odottaa = {"ma_onboarding": "musiikki_kayttoonotto", "ma_kirjautuminen": "musiikki_kirjautuminen", "spotify": "spotify"}.get(m.get("odottaa_syy"))
    return odottaa or {"valmis": "valmis", "integraatio": "musiikki_liita", "kayttoonotto": "musiikki_kayttoonotto", "spotify": "spotify"}.get(m.get("vaihe"))


def kuulutuksen_tiedot(domain, palvelu, data):
    """Home Assistantin palvelukutsu → (puhuttu teksti, nimetyt kohdesoittimet) tai (None, []). Tekstiä ei arvata äänitiedoston nimestä."""
    data = data if isinstance(data, dict) else {}
    if domain in ("tts", "assist_satellite"):
        t = data.get("message")
        kohde = data.get("media_player_entity_id") if palvelu == "speak" else data.get("entity_id")
    elif (domain, palvelu) in (("media_player", "play_media"), ("music_assistant", "play_announcement")):
        media = data.get("media_content_id") or data.get("url")
        if isinstance(data.get("media"), dict):
            media = data["media"].get("media_content_id")
        osat = urlsplit(str(media or ""))
        t = (parse_qs(osat.query).get("message") or [None])[0] if osat.scheme == "media-source" and osat.netloc == "tts" else None
        kohde = data.get("entity_id")
    else:
        return None, []
    kohteet = [kohde] if isinstance(kohde, str) else [str(x) for x in kohde] if isinstance(kohde, (list, tuple, set)) else []
    return (t if isinstance(t, str) and t.strip() else None), kohteet


def wav_kuntoon(data):
    """Puheen WAV lisäosalle: PCM 16 bit, 1–2 kanavaa, 8–48 kHz, enintään 60 s, muuten None.

    Muunnin kirjoittaa äänen putkeen, joten otsakkeen pituudet ovat vääriä. Otsake tehdään uudelleen oikeasta äänestä."""
    if not data or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    kohta, muoto = 12, None
    while kohta + 8 <= len(data):
        laji, pituus = data[kohta:kohta + 4], int.from_bytes(data[kohta + 4:kohta + 8], "little")
        alku = kohta + 8
        if laji == b"fmt ":
            f = data[alku:alku + 16]
            if len(f) < 16:
                return None
            muoto = (int.from_bytes(f[0:2], "little"), int.from_bytes(f[2:4], "little"), int.from_bytes(f[4:8], "little"),
                     int.from_bytes(f[14:16], "little"))
        elif laji == b"data":
            if muoto is None or muoto[0] not in (1, 0xFFFE) or muoto[1] not in (1, 2) or not 8000 <= muoto[2] <= 48000 or muoto[3] != 16:
                return None
            kehys = 2 * muoto[1]
            aani = data[alku:alku + min(pituus, AANI_MAX_S * muoto[2] * kehys)]
            aani = aani[:len(aani) - len(aani) % kehys]
            if not aani:
                return None
            ulos = io.BytesIO()
            with wave.open(ulos, "wb") as w:
                w.setnchannels(muoto[1])
                w.setsampwidth(2)
                w.setframerate(muoto[2])
                w.writeframes(aani)
            return ulos.getvalue()
        kohta = alku + pituus + pituus % 2
    return None


async def puhe_wav(hass, puhe, t, kieli="fi"):
    """Teksti puheeksi samalla puhepalvelulla kuin muut kuulutukset. `puhe` = paloturvasaannot.valitse_puhe. Virhe → None."""
    if not puhe:
        return None
    from homeassistant.components import tts

    moottori = puhe[1] if puhe[0] == "speak" else puhe[1].removesuffix("_say")
    maa = {"sv": "SE", "da": "DK", "nb": "NO", "en": "GB"}.get(kieli, kieli.upper())
    for kieli in (kieli, f"{kieli}-{maa}", f"{kieli}_{maa}"):         # moottorit nimeävät kielen eri tavoin
        try:
            tunniste = tts.generate_media_source_id(hass, t, engine=moottori, language=kieli, cache=True, options={
                "preferred_format": "wav", "preferred_sample_rate": 24000, "preferred_sample_channels": 1, "preferred_sample_bytes": 2})
            _paate, data = await tts.async_get_media_source_audio(hass, tunniste)
        except Exception as e:  # noqa: BLE001 — väärä kielen nimi tai puhepalvelu ei vastaa
            _LOGGER.debug("Klevra-kaiuttimet: puhe (%s) ei onnistunut: %s", kieli, type(e).__name__)
            continue
        return wav_kuntoon(data)
    return None


# ── Home Assistant -kerros ───────────────────────────────────────────────

async def _kauppapyynto(hass, polku, runko=None):
    from aiohttp import ClientTimeout

    await etayhteys._supervisor(hass)._client.post(polku, json=runko, timeout=ClientTimeout(total=KAUPPA_RAJA_S))


async def hae_kauppa(hass):
    """Supervisor hakee lisäosien uudet versiot. Ei asenna mitään."""
    await _kauppapyynto(hass, "store/reload")


class Kaiuttimet:
    def __init__(self, hass, kello=time.time, nuku=asyncio.sleep):
        from homeassistant.helpers.storage import Store

        from .kuulutussoittimet import Kuulutussoittimet       # vasta tässä: yhdessa.py tuo tämän tiedoston

        self.hass, self._kello, self._nuku = hass, kello, nuku
        self._varasto = Store(hass, 1, "klevra.kaiuttimet")
        self.asetukset = dict(OLETUKSET)
        self._avain = None
        self.tunnetut = []            # [{tunnus, soitin, valmistaja, malli, nimi, kuuluu, selite}]: samojen kaiuttimien tunnistus kuulutuksessa
        self._loydot = {}             # loyto → {osoite, sovitin, nahty}
        self._lisatyt = {}            # Bluetooth-osoite → {tunnus, nimi, malli, sovitin}. 🔴 Vain muistissa, ei levylle eikä sovellukselle
        self._siivous = None
        self._listattu = None         # tunnukset viimeisimmästä luvusta; None = luku epäonnistui tai luettelo oli vajaa
        self._unohdetut = set()       # omistaja unohti, mutta soitin jäi: poisto jatkuu seuraavasta onnistuneesta luvusta
        self._omat_tunnukset, self._omat_levylla = set(), set()     # kaikki tämän kodin listalla olleet: Music Assistantissa voi olla toisenkin kodin kaiuttimia
        self.soittimet = Kuulutussoittimet(hass, self)
        self._leikkeet = False        # osaako kaiutinlisäosa monta kuulutusta peräkkäin (0.5.0)
        self._aanettomat = set()      # (kuulutus, onko puhepalvelua): lokiin kerran
        self._kuulutetut = {}         # tunniste → aika: sama tapahtuma ei soi kahdesti
        self.viive_heti = False       # kuuluuko viiveen muutos kaiutinlisäosassa heti (0.5.1)
        self._siirto = False          # osaako kaiutinlisäosa siirtää kaiuttimen toiselle sovittimelle
        self._tyo, self._vaihe, self._asennusvirhe = None, None, None
        self._kerattavat, self._saunat = {}, {}
        self._musiikki = (None, None)   # (luettu, musiikki.py:n tila)
        self._musiikkityo = None
        self._purut = []
        self._soinnit = set()         # kaiuttimet, joilla on muu kuin tasainen sointi: niiden vuoksi ilmoittaudutaan lisäosalle
        self._paneelitunnukset = set()   # ohjauspaneelien soitintiivisteet palvelimelta: ne eivät muutu, vaikka paneelin nimi vaihtuu
        self._paneelisoittimet = set()   # paneeleiksi todetut soittimet (Music Assistantin tunnus)
        self._paneelit_levylla = None
        self._luettu = None           # milloin lista luettiin lisäosasta; None = ei luettu tai viimeisin luku epäonnistui
        self.varoitus = None          # lisäosan huomautus viimeisimmästä kuulutuksesta

    async def lataa(self):
        d = await self._varasto.async_load() or {}
        self._avain = d.get("avain") if isinstance(d.get("avain"), str) and len(d["avain"]) >= 32 else None
        self.tunnetut = [x for x in d.get("tunnetut") or [] if isinstance(x, dict) and x.get("tunnus")]
        self._omat_levylla = {str(x) for x in d.get("omat") or []}
        self._unohdetut = {str(x) for x in d.get("unohdetut") or []}
        self._omat_tunnukset = self._omat_levylla | {str(x["tunnus"]) for x in self.tunnetut}
        self._paneelitunnukset = {x for x in d.get("paneelitunnukset") or [] if isinstance(x, str) and _TIIVISTE.match(x)}
        self._paneelisoittimet = {str(x) for x in d.get("paneelisoittimet") or []}
        self._paneelit_levylla = self._paneelimuisti()
        self.asetukset = {**OLETUKSET, **self._asetukset(d.get("asetukset"))}
        self._kuulutetut = {str(k): v for k, v in (d.get("kuulutetut") or {}).items() if isinstance(v, (int, float))}

    @staticmethod
    def _asetukset(x):
        """Kelvolliset asetukset. Kelvoton arvo jää pois."""
        x = x if isinstance(x, dict) else {}
        h, ulos = x.get("hiljaiset"), {}
        if isinstance(x.get("sauna_kaikkiin"), bool):
            ulos["sauna_kaikkiin"] = x["sauna_kaikkiin"]
        if isinstance(h, dict) and all(isinstance(h.get(k), str) and _KELLO.match(h[k]) for k in ("alku", "loppu")):
            ulos["hiljaiset"] = {"alku": h["alku"], "loppu": h["loppu"]}
        elif "hiljaiset" in x and h is None:
            ulos["hiljaiset"] = None
        t = x.get("tapahtumat")
        if isinstance(t, list) and all(isinstance(a, str) and a in TAPAHTUMAT for a in t):
            ulos["tapahtumat"] = [a for a in TAPAHTUMAT if a in t]
        if "kuulutustaso" in x and (x["kuulutustaso"] is None or type(x["kuulutustaso"]) is int and 10 <= x["kuulutustaso"] <= 100):
            ulos["kuulutustaso"] = x["kuulutustaso"]
        if x.get("kuulutuskieli") in KUULUTUSKIELET:
            ulos["kuulutuskieli"] = x["kuulutuskieli"]
        if isinstance(x.get("katselun_aikana"), bool):
            ulos["katselun_aikana"] = x["katselun_aikana"]
        s = x.get("soittimet")
        if isinstance(s, dict) and len(s) <= 100 and all(
                isinstance(k, str) and _SOITIN.match(k) and isinstance(v, dict) and v and not set(v) - {"kuulutukset", "ero"} and isinstance(v.get("kuulutukset", False), bool)
                and type(v.get("ero", 0)) is int and abs(v.get("ero", 0)) <= ERO_MAX for k, v in s.items()):
            ulos["soittimet"] = {k: dict(v) for k, v in s.items()}
        return ulos

    async def aseta_asetukset(self, tiedot):
        """Yksi tai useampi asetus. `soittimet` yhdistetään laitteittain. `hereilla_laturissa` on kaiutinlisäosan asetus: se koskee myös uusia kaiuttimia."""
        tiedot = dict(tiedot)
        laturissa = tiedot.pop("hereilla_laturissa", None)
        uudet = self._asetukset(tiedot)
        if laturissa is None and not uudet or set(tiedot) - set(uudet) or not isinstance(laturissa, (bool, type(None))):
            raise KaiutinVirhe("vaara_pyynto")
        if laturissa is not None:
            try:
                await self._kutsu("POST", "/asetukset", {"pida_laturissa": laturissa})
            except KaiutinVirhe as e:
                if str(e) not in ("ei_loydy", "lisaosa_vanha"):
                    raise
                raise KaiutinVirhe("lisaosa_vanha", "Pidä kaiuttimet päällä laturissa vaatii uudemman Klevra Kaiuttimet -version.",
                                   "Päivitä se: Asetukset → Home Assistant → Tila ja päivitys.") from None
        if "soittimet" in uudet:
            uudet["soittimet"] = {**self.asetukset["soittimet"], **{k: {**self.asetukset["soittimet"].get(k, {}), **v} for k, v in uudet["soittimet"].items()}}
        if uudet:
            self.asetukset = {**self.asetukset, **uudet}
            await self._tallenna()
        return {"asetukset": {**self.asetukset, **({"hereilla_laturissa": laturissa} if laturissa is not None else {})}}

    def kaynnista(self):
        from homeassistant.core import callback
        from homeassistant.helpers.event import async_track_time_interval

        @callback                 # ilman tätä kuuntelija ajettaisiin säikeessä, jossa kuulutusta ei voi aloittaa
        def kuuntele(tapahtuma):
            self._palvelukutsu(tapahtuma)

        self._purut.append(self.hass.bus.async_listen("call_service", kuuntele))
        self._purut.append(async_track_time_interval(self.hass, self._paivita_ajastettu, TUNNETUT_VALI))
        self._purut.append(async_track_time_interval(self.hass, self._syke, SYKE_VALI))
        self._tausta(self._paivita_ajastettu(), "klevra_kaiuttimet_alku")

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    @property
    def kaytossa(self):
        return self._avain is not None

    def _tausta(self, coro, nimi):
        luo = getattr(self.hass, "async_create_background_task", None)
        return luo(coro, nimi) if luo is not None else asyncio.get_running_loop().create_task(coro)

    async def _tallenna(self):
        self._omat_levylla = set(self._omat_tunnukset)
        self._paneelit_levylla = self._paneelimuisti()
        await self._varasto.async_save({**self._paneelit_levylla, "avain": self._avain, "tunnetut": self.tunnetut, "asetukset": self.asetukset, "omat": sorted(self._omat_levylla),
                                         "unohdetut": sorted(self._unohdetut), "kuulutetut": self._kuulutetut})

    # ── Rajapinta ──

    async def _http(self, metodi, polku, *, runko=None, kysely=None, aani=None, raja=None):
        """(tila, vastaus). Nostaa EiVastaa. 🔴 Virheen tekstiä ei kirjata: siinä voi olla osoite."""
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        otsakkeet = {"Authorization": f"Bearer {self._avain}"}
        lisa = {}
        if aani is not None:
            otsakkeet["Content-Type"] = "audio/wav"
            lisa["data"] = aani
        elif metodi != "GET":
            lisa["json"] = runko or {}
        if kysely:
            lisa["params"] = kysely
        try:
            async with asyncio.timeout(raja or PYYNTO_RAJA_S):
                async with async_get_clientsession(self.hass).request(metodi, OSOITE + polku, headers=otsakkeet, allow_redirects=False, **lisa) as v:
                    try:
                        data = await v.json(content_type=None)
                    except ValueError:
                        data = None
                    return v.status, data if isinstance(data, dict) else {}
        except Exception as e:  # noqa: BLE001 — yhteysvirhe tai aikaraja
            raise EiVastaa(type(e).__name__) from None

    async def _kutsu(self, metodi, polku, runko=None, **lisa):
        """Sovelluksen pyyntö lisäosalle. Virhe → KaiutinVirhe lisäosan omalla viestillä."""
        if self._asentaa():
            raise KaiutinVirhe("asennus_kaynnissa")
        if not self.kaytossa:
            raise KaiutinVirhe(await self._este())
        try:
            tila, data = await self._http(metodi, polku, runko=runko, **lisa)
        except EiVastaa:
            raise KaiutinVirhe(await self._este()) from None
        if tila in (401, 403):
            raise KaiutinVirhe("yhdistettava")
        if 200 <= tila < 300:
            return data
        v = _virhe(data.get("virhe"))
        if v is None:
            raise KaiutinVirhe("lisaosa_vanha" if tila in (404, 405) else "lisaosa_ei_vastaa")
        raise KaiutinVirhe(v["koodi"], v["viesti"] or "Toiminto ei onnistunut.", v["ohje"])

    async def _este(self):
        """Miksi rajapinta ei vastaa: Supervisorin tieto lisäosasta."""
        try:
            async with asyncio.timeout(ESTE_RAJA_S if self.kaytossa else ESTE_ILMAN_AVAINTA_S):
                slug = await etayhteys.lisaosan_slug(self.hass, lisaa_varasto=False, lisaosa=LISAOSA)
                if not slug:
                    return "lisaosa_puuttuu"
                tila = etayhteys._tila(await etayhteys._hallinta(self.hass, slug, "Klevra Kaiuttimet").async_get_addon_info())
        except etayhteys.EtayhteysVirhe:
            return "ei_supervisoria"
        except Exception as e:  # noqa: BLE001 — Supervisor ei vastaa juuri nyt
            _LOGGER.warning("Klevra-kaiuttimet: lisäosan tilaa ei saatu (%s)", type(e).__name__)
            return "lisaosa_ei_vastaa"
        if tila == "not_installed":
            return "lisaosa_puuttuu"
        if tila in ("installing", "updating"):
            return "asennus_kaynnissa"
        if tila != "running":
            return "lisaosa_pois"
        return "lisaosa_ei_vastaa" if self.kaytossa else "yhdistettava"

    # ── Asennus omistajan painalluksesta ──

    def _asentaa(self):
        return self._tyo is not None and not self._tyo.done()

    async def asenna(self, _tiedot=None):
        """Asentaa, päivittää, käynnistää ja yhdistää. Palaa heti, eteneminen näkyy tilassa."""
        if "hassio" not in set(getattr(self.hass.config, "components", set()) or set()):
            raise KaiutinVirhe("ei_supervisoria")
        if not self._asentaa():
            self._asennusvirhe, self._vaihe = None, "Haetaan Klevra Kaiuttimia…"
            self._tyo = self._tausta(self._asenna(), "klevra_kaiuttimet_asennus")
        return {"aloitettu": True}

    async def _asenna(self):
        from .hallinta import KESKEN

        KESKEN["n"] += 1              # päivitys ei käynnistä Home Assistantia uudelleen kesken asennuksen
        try:
            async with asyncio.timeout(ASENNUS_RAJA_S):
                await self._asenna_vaiheet()
        except KaiutinVirhe as e:
            self._asennusvirhe = dict(e.tiedot)
        except Exception as e:  # noqa: BLE001 — Supervisorin virhe kerrotaan käyttäjälle selkeästi, teksti jää pois lokista
            _LOGGER.warning("Klevra-kaiuttimet: asennus ei onnistunut (%s)", type(e).__name__)
            self._asennusvirhe = {"viesti": f"{(self._vaihe or 'Asennus').rstrip('…')}: ei onnistunut.",
                                  "ohje": "Tarkista, että Home Assistantilla on internetyhteys ja levytilaa, ja yritä uudelleen."}
        finally:
            self._vaihe = None
            KESKEN["n"] -= 1
            KESKEN["valmis"] = time.time()

    async def _asenna_vaiheet(self):
        kunnossa = self.kaytossa and bool(await self._rajapinta())
        slug, tuore = await self._kaupasta()
        if not slug:
            raise KaiutinVirhe("lisaosa_puuttuu", "Klevra Kaiuttimia ei löytynyt Home Assistantin sovelluskaupasta.", "Yritä myöhemmin uudelleen.")
        m = etayhteys._hallinta(self.hass, slug, "Klevra Kaiuttimet")
        info = await m.async_get_addon_info()
        if etayhteys._tila(info) == "not_installed":
            self._vaihe = "Asennetaan Klevra Kaiuttimia…"
            if not tuore:
                await self._kauppa()
            await m.async_install_addon()
            info = await m.async_get_addon_info()
        elif not kunnossa:
            # 1.161.1 (Nikon koti 27.12.2026): lisäosa 0.1.1 torjui Klevran, ja korjaus 0.1.2 olisi pitänyt hakea käsin. Lisäosa, johon ei saada
            # yhteyttä, päivitetään aina, kun kaupassa on uudempi. Ajan tasalla olevaan ei kosketa.
            if not tuore:
                await self._kauppa()
                info = await m.async_get_addon_info()
            if getattr(info, "update_available", False):
                self._vaihe = "Päivitetään Klevra Kaiuttimia…"
                try:
                    await m.async_update_addon()
                except Exception as e:  # noqa: BLE001 — vanhakin versio käynnistetään; jos sekään ei vastaa, virhe kerrotaan lopussa
                    _LOGGER.warning("Klevra-kaiuttimet: lisäosan päivitys ei onnistunut (%s)", type(e).__name__)
                info = await m.async_get_addon_info()
        self._vaihe = "Käynnistetään Klevra Kaiuttimia…"
        asetukset = dict(getattr(info, "options", None) or {})
        kaynnissa = etayhteys._tila(info) == "running"
        if not self._avain or asetukset.get("rajapinta_avain") != self._avain:
            uusi = secrets.token_urlsafe(32)
            # 🔴 Muut asetukset säilyvät: Supervisor korvaa koko asetusjoukon.
            await m.async_set_addon_options({**asetukset, "rajapinta_avain": uusi})
            self._avain = uusi
            await self._tallenna()
            await (m.async_restart_addon() if kaynnissa else self._kaynnista(m))
        elif not kaynnissa:
            await self._kaynnista(m)
        odotettu = 0
        while await self._rajapinta() is None:
            if odotettu >= VASTAUS_ODOTUS_S:
                raise KaiutinVirhe("lisaosa_ei_vastaa", "Klevra Kaiuttimet asennettiin, mutta se ei vastaa.", "Odota hetki ja yritä uudelleen.")
            await self._nuku(2)
            odotettu += 2
        await self.paivita()

    @staticmethod
    async def _kaynnista(m):
        """Käynnistys. Aikarajan ylitys ei ole virhe: lisäosa voi yhä käynnistyä, ja sen vastausta odotetaan erikseen."""
        try:
            await m.async_start_addon()
        except Exception as e:  # noqa: BLE001
            if not isinstance(e, TimeoutError) and "Timeout" not in type(e.__cause__).__name__:
                raise

    async def _pitka(self, polku, runko=None):
        """Kaupan toiminto pitkällä aikarajalla (sama tapa kuin kauppa.lisaa_varasto)."""
        await _kauppapyynto(self.hass, polku, runko)

    async def _kaupasta(self):
        """(slug, haettiinko kauppa juuri). Jos kauppa ei vielä tunne lisäosaa, luettelo haetaan uudelleen tai varasto lisätään."""
        slug = await etayhteys.lisaosan_slug(self.hass, lisaa_varasto=False, lisaosa=LISAOSA)
        if slug:
            return slug, False
        varastot = [str(getattr(r, "source", "")).rstrip("/").lower() for r in await etayhteys._supervisor(self.hass).store.repositories_list()]
        if any(v in etayhteys.VARASTOT for v in varastot):
            await self._pitka("store/reload")
        else:
            await self._pitka("store/repositories", {"repository": etayhteys.VARASTO})
        return await etayhteys.lisaosan_slug(self.hass, lisaa_varasto=False, lisaosa=LISAOSA), True

    async def _kauppa(self):
        """Supervisor muistaa varaston vanhan version, joten kauppa päivitetään ensin (sama kuin etayhteys.py). Virhe ei estä asennusta."""
        try:
            await self._pitka("store/reload")
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra-kaiuttimet: sovelluskaupan päivitys ohitettiin (%s)", type(e).__name__)

    async def _musiikin_tila(self):
        """Music Assistantin liitoksen tila (musiikki.py, vain luku) tai None. Liitoksen tekee `musiikki_liita`."""
        luettu, m = self._musiikki
        if luettu is not None and 0 <= self._kello() - luettu < MUSIIKKI_IKA_S:
            return m
        if self._musiikkityo is None or self._musiikkityo.done():
            self._musiikkityo = self._tausta(self._lue_musiikki(), "klevra_kaiuttimet_musiikki")
        valmis, _kesken = await asyncio.wait({self._musiikkityo}, timeout=MUSIIKKI_RAJA_S)
        return self._musiikki[1] if valmis else None

    async def _lue_musiikki(self):
        try:
            from . import musiikki

            async with asyncio.timeout(PYYNTO_RAJA_S * 3):
                self._musiikki = (self._kello(), (await musiikki.tila(self.hass)).get("musiikki"))
        except Exception as e:  # noqa: BLE001 — lisätieto
            self._musiikki = (None, None)
            _LOGGER.debug("Klevra-kaiuttimet: Music Assistantin tilaa ei saatu (%s)", type(e).__name__)

    async def _rajapinta(self):
        """Rajapinnan versio, 0 = liian vanha, None = ei vastaa tai avain ei kelpaa."""
        try:
            tila, data = await self._http("GET", "/tila")
        except EiVastaa:
            return None
        if tila == 200 and (_luku(data.get("rajapinta")) or 0) >= RAJAPINTA:
            return data["rajapinta"]
        return 0 if tila in (200, 404, 405) else None

    # ── Sovelluksen toiminnot ──

    def _muista(self, data):
        """Kaiutinlista muistiin. False = väärän muotoinen vastaus: sama kuin epäonnistunut luku, vanha lista jää."""
        try:
            self.tunnetut = self._lue_tunnetut(data)
            self._lisatyt = {str(k["osoite"]).upper(): {"tunnus": str(k["tunnus"]), "nimi": teksti(k.get("nimi"), 60) or "Kaiutin", "malli": teksti(k.get("malli"), 60),
                                                        "sovitin": _sovitinnro(k.get("sovitin"))}
                             for k in data.get("kaiuttimet") or [] if isinstance(k, dict) and k.get("tunnus") and k.get("osoite")}
            self._siirto = osaa_siirtaa(data.get("versio"))
            self._leikkeet = osaa_siirtaa(data.get("versio"), LEIKKEET_VAHINTAAN)
            self.viive_heti = osaa_siirtaa(data.get("versio"), VIIVE_HETI_VAHINTAAN)
        except Exception as e:  # noqa: BLE001 — paloturvan tila ja kokeilu eivät saa kaatua lisäosan vastaukseen
            _LOGGER.warning("Klevra-kaiuttimet: lisäosan vastausta ei voitu lukea (%s)", type(e).__name__)
            self._luettu = None
            self._havaitse(None)
            return False
        self._luettu = self._kello()
        self._havaitse(data.get("kaiuttimet"))
        self._soinnit = {str(k["tunnus"]) for k in data.get("kaiuttimet") or [] if isinstance(k, dict) and k.get("tunnus") and _saadetty(k)}
        return True

    def _havaitse(self, rivit):
        """Lisäosan luettelo siivousta varten jokaisesta luvusta. None = luku epäonnistui."""
        ehja = isinstance(rivit, list) and all(isinstance(k, dict) and k.get("tunnus") for k in rivit)
        self._listattu = {str(k["tunnus"]) for k in rivit} if ehja else None
        self._omat_tunnukset |= self._listattu or set()
        if self._siivous is None:
            from .kaiutinsiivous import Kaiutinsiivous

            self._siivous = Kaiutinsiivous(self.hass, self._kello)
        try:
            self._siivous.havaitse(self._listattu)
        except Exception as e:  # noqa: BLE001 — siivous ei saa estää kaiutinlistan päivitystä
            _LOGGER.debug("Klevra-kaiuttimet: siivouksen tietoa ei saatu (%s)", type(e).__name__)

    @staticmethod
    def _lue_tunnetut(data):
        def soitin(k, kentta):
            x = k["soitin"].get(kentta) if isinstance(k.get("soitin"), dict) else None
            return str(x) if x else None

        return [{"tunnus": str(k["tunnus"]), "soitin": soitin(k, "tunnus"), "valmistaja": soitin(k, "valmistaja"), "malli": soitin(k, "malli"),
                          "nimi": teksti(k.get("nimi"), 60) or "Kaiutin",
                          "kuuluu": (k.get("halytys") or {}).get("kuuluu") is True, "selite": teksti((k.get("halytys") or {}).get("selite"))}
                         for k in data.get("kaiuttimet") or [] if isinstance(k, dict) and k.get("tunnus")]

    def suorat(self):
        """Lisäosan kaiuttimet palohälytystä varten. 🔴 Vanha tai epäonnistunut luku = ei kuulu: kaiutin on voinut sammua sen jälkeen."""
        tuore = self._luettu is not None and 0 <= self._kello() - self._luettu < TUORE_S
        return [{"tunnus": x["tunnus"], "nimi": x.get("nimi"), "kuuluu": tuore and x.get("kuuluu") is True,
                 "selite": x.get("selite") if tuore else "Klevra Kaiuttimet ei vastaa, joten hälytys ei ehkä kuulu tästä kaiuttimesta."} for x in self.tunnetut]

    async def paivita(self):
        """Tuore kaiutinlista. False = lisäosa ei vastannut: vanha lista jää, mutta sen `kuuluu` ei enää päde."""
        if not self.kaytossa:
            return False
        try:
            tila, data = await self._http("GET", "/tila", raja=3)
        except EiVastaa:
            tila = None
        if tila != 200:
            self._luettu = None
            self._havaitse(None)
            return False

        def tunnisteet():
            return {(x["tunnus"], x.get("soitin"), x.get("valmistaja"), x.get("malli")) for x in self.tunnetut}

        vanhat = tunnisteet()
        if not self._muista(data):
            return False
        if tunnisteet() != vanhat or self._omat_tunnukset != self._omat_levylla:
            await self._tallenna()
        await self._jatka_unohdettuja()
        return True

    # ── Poistetun kaiuttimen soitin pois Music Assistantista (kaiutinsiivous.py) ──
    async def _jatka_unohdettuja(self):
        """Unohtamisen jälkeinen luku epäonnistui tai Music Assistant ei vastannut: omistaja on jo pyytänyt poiston, joten se tehdään nyt."""
        if self._unohdetut and self._listattu is not None:
            try:
                jaljella = {t for t, _ in self._siivous.jaaneet(self._listattu)} & self._unohdetut
            except Exception as e:  # noqa: BLE001 — siivous ei saa estää kaiutinlistan päivitystä
                _LOGGER.debug("Klevra-kaiuttimet: unohdettua ei luettu (%s)", type(e).__name__)
                return
            if jaljella != self._unohdetut:
                self._unohdetut = jaljella
                await self._tallenna()
        self._siivoa_poistetut(tuple(self._unohdetut))

    def _siivoa_poistetut(self, heti=()):
        if self._listattu is None or not heti and not self._listattu:
            return                    # 🔴 tyhjä tai puuttuva luettelo ei poista mitään ajastetusti
        try:
            if heti or self._siivous.jaaneet(self._listattu):
                self._tausta(self._siivoustyo(heti), "klevra_kaiuttimet_siivous")
        except Exception as e:  # noqa: BLE001 — siivous ei saa estää kaiutinlistan päivitystä
            _LOGGER.debug("Klevra-kaiuttimet: siivous ei onnistunut (%s)", type(e).__name__)

    def _jaaneet_tilaan(self):
        """[{tunnus, nimi}]: kaiuttimet, joita ei ole enää, mutta joiden soitin jäi. Omistaja voi poistaa ne (kaiutin_unohda)."""
        try:
            return self._siivous.tilaan(self._listattu, self._unohdetut) if self._siivous is not None and self._listattu is not None else []
        except Exception as e:  # noqa: BLE001 — sivu näkyy silti
            _LOGGER.debug("Klevra-kaiuttimet: jääneitä soittimia ei saatu (%s)", type(e).__name__)
            return []

    async def _poista_jaanyt(self, tunnus):
        """Omistajan vahvistama poisto, kun lisäosa ei enää tunne kaiutinta. Yhteydessä olevaan soittimeen ei kosketa."""
        nykyiset = self._listattu
        if await self._siivous.siivoa(nykyiset, {tunnus}, set(self._omat_tunnukset)) and tunnus in {t for t, _ in self._siivous.jaaneet(nykyiset)}:
            raise KaiutinVirhe("epaonnistui", "Kaiutinta ei poistettu. Se on käytössä, tai Music Assistant ei vastaa.", "Yritä hetken päästä uudelleen.")
        return {"poistettu": tunnus}

    async def _siivoustyo(self, heti):
        from .kaiutinsiivous import YRITYKSET_S

        for odotus in YRITYKSET_S if heti else (0,):
            await self._nuku(odotus)
            nykyiset = self._listattu
            if nykyiset is None or self._luettu is None or not 0 <= self._kello() - self._luettu < TUORE_S \
                    or not await self._siivous.siivoa(nykyiset, set(heti) - nykyiset, set(self._omat_tunnukset)):
                return

    async def _paivita_ajastettu(self, _nyt=None):
        try:
            self.paneelit()                  # oletusniminen paneeli opitaan ennen kuin sen nimi vaihdetaan
            await self._tallenna_paneelit()
            await self.paivita()
        except Exception as e:  # noqa: BLE001 — lista on apu, ei edellytys
            self._havaitse(None)
            _LOGGER.debug("Klevra-kaiuttimet: listan päivitys ei onnistunut (%s)", type(e).__name__)

    async def _syke(self, _nyt=None):
        """Ilmoittaudu lisäosalle, kun jollakin kaiuttimella on sointi. Tasaisista ja vanhasta lisäosasta ei synny liikennettä."""
        if not self.kaytossa or not self._soinnit or self._asentaa():
            return
        try:
            await self._http("GET", "/syke")
        except EiVastaa:
            pass                      # lisäosa jättää soinnin itse pois

    def _muista_sointi(self, k):
        (self._soinnit.add if _saadetty(k) else self._soinnit.discard)(str(k.get("tunnus")))

    async def sointi(self, tiedot):
        """{tunnus, basso, keski, diskantti, valinta?} tai {tunnus, vertaa: "ennen"|"nyt"}. Koskee vain tämän kaiuttimen musiikkia."""
        polku = "/kaiuttimet/" + self._polku(tiedot)
        if tiedot.get("vertaa") is not None:
            if tiedot["vertaa"] not in ("ennen", "nyt") or any(tiedot.get(n) is not None for n in (*SOINTI, "valinta")):
                raise KaiutinVirhe("vaara_pyynto")
            runko = {"vertaa": tiedot["vertaa"]}
        else:
            runko = {n: tiedot.get(n) for n in SOINTI}
            if any(type(x) is not int or abs(x) > SOINTI_RAJA for x in runko.values()):
                raise KaiutinVirhe("vaara_pyynto")
            if (v := tiedot.get("valinta")) is not None:
                if not isinstance(v, str) or not _VALINTA.match(v):
                    raise KaiutinVirhe("vaara_pyynto")
                runko["valinta"] = v
        try:
            data = await self._kutsu("POST", polku + "/sointi", runko)
        except KaiutinVirhe as e:
            if str(e) != "ei_loydy":
                raise
            await self._kutsu("GET", polku)             # poistettu kaiutin vai vanha lisäosa
            raise KaiutinVirhe("lisaosa_vanha", "Sointi vaatii uudemman Klevra Kaiuttimet -version.",
                               "Päivitä se: Asetukset → Home Assistant → Tila ja päivitys.") from None
        return self._yksi(data)

    async def tila(self, tiedot=None):
        """Sivun tila ja ohjatun käyttöönoton seuraava vaihe. `paneelit`: palvelimen tuntemien ohjauspaneelien soitintiivisteet."""
        self._opi_paneelit((tiedot or {}).get("paneelit"))
        t = await self._lisaosan_tila()
        async def musiikki():
            return await self._musiikin_tila() if t["tila"] == "kunnossa" and t["kaiuttimet"] else None
        paneelit = t["paneelit"] or []
        m, _, *viiveet = await asyncio.gather(musiikki(), self.soittimet.lue_laitteet(), *(self._paneelin_viive(p["media_player"]) for p in paneelit))
        for p, ms in zip(paneelit, viiveet):
            p["viive_ms"] = ms
        t["kuulutussoittimet"] = self.soittimet.rivit()
        await self._tallenna_paneelit()
        return {**t, "seuraava": seuraava_vaihe(t["tila"], t["kaiuttimet"], m)}

    async def _lisaosan_tila(self):
        ulos = {"tila": None, "vaihe": self._vaihe, "asennusvirhe": self._asennusvirhe, "kaiuttimet": [],
                "halytys": {"kaikki_kuuluvat": False, "ei_kuulu": [], "palo_kaynnissa": False}, "musiikki": None, "sovitin": None, "sovittimet": [], "siirto": False, "lisays_sovitin": False, "haku": None, "bluetooth_virhe": None,
                "jaaneet": [], "paneelit": self.paneelit(),
                "asetukset": {**self.asetukset, "hereilla_laturissa": None}}       # None = kaiutinlisäosa ei kerro sitä (ennen versiota 0.5.0)
        if self._asentaa():
            return {**ulos, "tila": "asennus_kaynnissa"}
        if not self.kaytossa:
            return {**ulos, "tila": await self._este()}
        try:
            koodi, d = await self._http("GET", "/tila")
        except EiVastaa:
            self._havaitse(None)
            return {**ulos, "tila": await self._este()}
        if koodi != 200 or (_luku(d.get("rajapinta")) or 0) < RAJAPINTA:
            self._havaitse(None)
        if koodi in (401, 403):
            return {**ulos, "tila": "yhdistettava"}
        if koodi in (404, 405) or (koodi == 200 and (_luku(d.get("rajapinta")) or 0) < RAJAPINTA):
            return {**ulos, "tila": "lisaosa_vanha"}
        if koodi != 200:
            return {**ulos, "tila": "lisaosa_ei_vastaa"}
        if not self._muista(d):
            return {**ulos, "tila": "lisaosa_ei_vastaa"}
        rivit = sorted((self._ulos(k) for k in d.get("kaiuttimet") or [] if isinstance(k, dict) and k.get("tunnus")), key=lambda k: k["tunnus"])
        sovittimet = [s for s in d.get("sovittimet") or [] if isinstance(s, dict)]
        paalla = any(s.get("paalla") is True for s in sovittimet)
        h = d.get("halytys") if isinstance(d.get("halytys"), dict) else {}
        m = d.get("musiikki") if isinstance(d.get("musiikki"), dict) else {}
        bt = _virhe(d.get("bluetooth_virhe"))
        if bt and bt["koodi"] in ("bluetooth_ei_vastaa", "ei_sovitinta", "sovitin_pois"):
            tila = bt["koodi"]                         # sovitinlista on tyhjä myös silloin, kun Bluetooth-palvelu ei vastaa
        else:
            tila = "ei_sovitinta" if not sovittimet else "kunnossa" if paalla else "sovitin_pois"
        laturissa = (d.get("asetukset") or {}).get("pida_laturissa") if isinstance(d.get("asetukset"), dict) else None
        return {**ulos, "asetukset": {**self.asetukset, "hereilla_laturissa": laturissa if isinstance(laturissa, bool) else None}, "tila": tila, "asennusvirhe": None, "bluetooth_virhe": bt,
                "jaaneet": self._jaaneet_tilaan(),
                "kaiuttimet": sorted(erottele(rivit), key=lambda k: (k["nimi"].lower(), k["erottelu"] or "")),
                "halytys": {"kaikki_kuuluvat": h.get("kaikki_kuuluvat") is True, "ei_kuulu": [str(x) for x in h.get("ei_kuulu") or []],
                            "palo_kaynnissa": h.get("palo_kaynnissa") is True},
                "musiikki": {"tila": teksti(m.get("tila"), 30), "selite": teksti(m.get("selite"))} if m else None,
                "sovitin": {"paalla": paalla, "huomautus": next((teksti(s.get("huomautus")) for s in sovittimet if s.get("huomautus")), None)} if sovittimet else None,
                "sovittimet": sovittimet_ulos(sovittimet), "siirto": self._siirto, "lisays_sovitin": True,
                "haku": str(d["haku"]) if isinstance(d.get("haku"), str) and _TUNNUS.match(d["haku"]) else None}

    def _loyto(self, osoite, sovitin=None):
        """Osoitteen lyhytikäinen tunnus. Sama osoite pitää tunnuksensa haun ajan."""
        nyt = self._kello()
        self._loydot = {k: v for k, v in self._loydot.items() if nyt - v["nahty"] < LOYTO_IKA_S}
        for k, v in self._loydot.items():
            if v["osoite"] == osoite:
                v["nahty"] = nyt
                v["sovitin"] = sovitin
                return k
        k = "l_" + secrets.token_hex(8)
        self._loydot[k] = {"osoite": osoite, "sovitin": sovitin, "nahty": nyt}
        return k

    def _lisatty(self, r, nimi, sovitin):
        """Onko löytynyt kaiutin jo lisätty. `kaiutin` = sama laite (sama Bluetooth-osoite). `samanniminen` = eri osoite mutta sama Bluetooth-nimi:
        voi olla toinen samanlainen kaiutin, joten se vain kerrotaan eikä lisäämistä estetä."""
        lisatty = r.get("lisatty") is True                 # kaiutinlisäosa tietää tämän heti; oma muisti voi olla minuutin vanha
        oma = self._lisatyt.get(str(r["osoite"]).upper()) if lisatty else None
        sama = next((x for x in self._lisatyt.values() if nimi and (x["malli"] or "").lower() == nimi.lower()), None) if not lisatty else None

        def ulos(x):
            return {"tunnus": x["tunnus"], "nimi": x["nimi"], "sovitin": x["sovitin"]} if x else None
        return {"lisatty": lisatty, "sovitin": sovitin, "kaiutin": ulos(oma), "samanniminen": ulos(sama),
                "siirrettavissa": bool(oma and self._siirto and None not in (sovitin, oma["sovitin"]) and sovitin != oma["sovitin"])}

    def _tehtava(self, data):
        x = data.get("tehtava") if isinstance(data.get("tehtava"), dict) else {}
        tulos = x.get("tulos") if isinstance(x.get("tulos"), dict) else {}
        loydetyt = [{"loyto": self._loyto(str(r["osoite"]), _sovitinnro(r.get("sovitin"))), "nimi": teksti(r.get("nimi"), 60) or "Nimetön kaiutin", "erottelu": None,
                     "kuuluvuus": teksti(r.get("kuuluvuus"), 20), **self._lisatty(r, teksti(r.get("nimi"), 60), _sovitinnro(r.get("sovitin")))}
                    for r in tulos.get("loydetyt") or [] if isinstance(r, dict) and r.get("osoite")]
        jarjestys = list(self._loydot)                 # ensin löytynyt pysyy ensimmäisenä, jotta numero ei vaihdu haun aikana
        loydetyt.sort(key=lambda r: jarjestys.index(r["loyto"]))
        k = tulos.get("kaiutin")
        return {"tehtava": {"id": str(x.get("id") or ""), "laji": teksti(x.get("laji"), 20), "tila": teksti(x.get("tila"), 20),
                            "vaihe": teksti(x.get("vaihe"), 20), "selite": teksti(x.get("selite")), "jaljella_s": _luku(x.get("jaljella_s")),
                            "loydetyt": erottele(loydetyt), "kaiutin": self._ulos(k) if isinstance(k, dict) else None,
                            "virhe": _virhe(x.get("virhe"))}}

    @staticmethod
    def _polku(tiedot, kentta="tunnus"):
        t = str(tiedot.get(kentta) or "")
        if not _TUNNUS.match(t):
            raise KaiutinVirhe("vaara_pyynto")
        return t

    @staticmethod
    def _valittu_sovitin(tiedot):
        """Käyttäjän valitsema sovittimen numero tai None = kaiutinlisäosa valitsee."""
        nro = tiedot.get("sovitin")
        if nro is not None and (type(nro) is not int or not 0 <= nro <= 999):
            raise KaiutinVirhe("vaara_pyynto")
        return nro

    async def haku(self, tiedot):
        kesto, nro = _luku(tiedot.get("kesto_s")), self._valittu_sovitin(tiedot)
        return self._tehtava(await self._kutsu("POST", "/haku", {**({"kesto_s": int(min(60, max(10, kesto)))} if kesto else {}),
                                                                 **({"sovitin": f"hci{nro}"} if nro is not None else {})}))

    async def tehtava(self, tiedot):
        ulos = self._tehtava(await self._kutsu("DELETE" if tiedot.get("peru") is True else "GET", "/tehtavat/" + self._polku(tiedot, "id")))
        if ulos["tehtava"]["laji"] in ("liita", "siirra") and ulos["tehtava"]["tila"] == "valmis":
            await self._paivita_ajastettu()
        return ulos

    async def liita(self, tiedot):
        x = self._loydot.get(str(tiedot.get("loyto") or ""))
        if x is None or self._kello() - x["nahty"] >= LOYTO_IKA_S:
            raise KaiutinVirhe("loyto_vanhentunut")
        nro = self._valittu_sovitin(tiedot)
        if None not in (nro, x["sovitin"]) and nro != x["sovitin"]:
            raise KaiutinVirhe("loyto_vanhentunut")        # löytyi toisella sovittimella: valittu ei välttämättä näe kaiutinta
        nro = x["sovitin"] if nro is None else nro         # liitos samalle sovittimelle, jolla kaiutin löytyi
        try:
            return await self._liita(x, nro, tiedot)
        except KaiutinVirhe as e:
            oma = self._lisatyt.get(x["osoite"].upper())
            if str(e) != "on_jo" or not oma:
                raise
        raise KaiutinVirhe("on_jo", f"Kaiutin on jo lisätty nimellä {oma['nimi']}.", "Voit siirtää sen toiselle sovittimelle kaiuttimen kortista." if self._siirto else None)

    async def _liita(self, x, nro, tiedot):
        return self._tehtava(await self._kutsu("POST", "/kaiuttimet", {"osoite": x["osoite"], "nimi": str(tiedot.get("nimi") or "").strip()[:40],
                                                                    "huone": str(tiedot.get("huone") or "").strip()[:40],
                                                                    **({"sovitin": f"hci{nro}"} if nro is not None else {}),
                                                                    # Vasta, kun käyttäjä on nähnyt virheen `sovitin_taynna` ja valinnut lisätä silti.
                                                                    **({"ylita_suositus": True} if tiedot.get("ylita_suositus") is True else {})}))

    async def siirra(self, tiedot):
        """Kaiutin toiselle Bluetooth-sovittimelle (lisäosa 0.2.2). Epäonnistunut siirto jättää kaiuttimen entiselle sovittimelle."""
        nro = tiedot.get("sovitin")
        polku = "/kaiuttimet/" + self._polku(tiedot)
        if type(nro) is not int or not 0 <= nro <= 999:
            raise KaiutinVirhe("vaara_pyynto")
        try:
            return self._tehtava(await self._kutsu("POST", polku + "/siirra", {
                "sovitin": f"hci{nro}", **({"ylita_suositus": True} if tiedot.get("ylita_suositus") is True else {})}))
        except KaiutinVirhe as e:
            if str(e) != "ei_loydy":
                raise
        # Vanha lisäosa ei tunne osoitetta ja vastaa samalla koodilla kuin poistettuun kaiuttimeen: kysytään itse kaiutinta.
        await self._kutsu("GET", polku)
        raise KaiutinVirhe("lisaosa_vanha", "Siirto vaatii uudemman Klevra Kaiuttimet -version.", "Päivitä se: Asetukset → Home Assistant → Tila ja päivitys.")

    def _yksi(self, data):
        k = data.get("kaiutin")
        if not isinstance(k, dict):
            raise KaiutinVirhe("lisaosa_ei_vastaa")
        self._muista_sointi(k)
        return {"kaiutin": self._ulos(k)}

    async def aseta(self, tiedot, kentat=("nimi", "huone", "viive_ms", "pida_hereilla")):
        runko = {k: tiedot[k] for k in kentat if tiedot.get(k) is not None}
        if not runko or not isinstance(runko.get("pida_hereilla", False), bool):
            raise KaiutinVirhe("vaara_pyynto")
        polku = "/kaiuttimet/" + self._polku(tiedot)
        # Vanha lisäosa ohittaisi asetuksen hiljaa. Kysytään ennen muutosta, ettei nimi vaihdu ja asetus jää.
        if "pida_hereilla" in runko and "pida_hereilla" not in self._yksi(await self._kutsu("GET", polku))["kaiutin"]:
            raise KaiutinVirhe("lisaosa_vanha")
        return self._yksi(await self._kutsu("PATCH", polku, runko))

    async def ohjaa(self, tiedot):
        return await self.aseta(tiedot, ("voimakkuus", "mykistetty"))

    async def kunto(self, tiedot):
        """Äänen kunto (lisäosa 0.1.5). Vanhempi lisäosa vastaa tuntemattomaan osoitteeseen samalla koodilla kuin tuntemattomaan kaiuttimeen,
        joten syy tarkistetaan kysymällä itse kaiutinta."""
        if tiedot.get("kaikki") is True:
            return {"bluetooth": await self._bluetooth()}
        polku = "/kaiuttimet/" + self._polku(tiedot)
        try:
            data = await self._kutsu("GET", polku + "/kunto")
        except KaiutinVirhe as e:
            if str(e) != "ei_loydy":
                raise
            await self._kutsu("GET", polku)
            raise KaiutinVirhe("lisaosa_vanha") from None
        return {"kunto": kunto_ulos(data)}

    async def kunto_alusta(self, tiedot):
        """Äänen kunnon mittaus alkaa alusta (lisäosa 0.4.1). Vain luvut: ääni ja hälytykset eivät katkea."""
        polku = "/kaiuttimet/" + self._polku(tiedot)
        try:
            data = await self._kutsu("POST", polku + "/kunto/alusta", {})
        except KaiutinVirhe as e:
            if str(e) != "ei_loydy":
                raise
            await self._kutsu("GET", polku)             # poistettu kaiutin vai vanha lisäosa
            raise KaiutinVirhe("lisaosa_vanha", "Mittauksen aloitus alusta vaatii uudemman Klevra Kaiuttimet -version.",
                               "Päivitä se: Asetukset → Home Assistant → Tila ja päivitys.") from None
        return {"kunto": kunto_ulos(data)}

    async def _bluetooth(self):
        """Kaikkien kaiuttimien, sovittimien ja kuuntelijoiden luvut (bluetoothkunto.py). Vanha tai puuttuva lisäosa → None-kentät, ei virhettä."""
        from . import bluetoothkunto

        async def http(polku):
            if not self.kaytossa:
                return None
            try:
                koodi, d = await self._http("GET", polku, raja=bluetoothkunto.KUNTO_RAJA_S)
            except EiVastaa:
                return None
            return d if koodi == 200 else None
        return await bluetoothkunto.kokoa(self.hass, http, kunto_ulos)

    # ── Valmiit kuulutukset ──

    def _puhepalvelu(self):
        pt = self.hass.data.get("klevra_paloturva")
        return pt.puhe() if pt is not None else None

    async def _aanet(self, kieli):
        """Lisäosan luettelo. Vanhempi lisäosa ei tunne osoitetta: se ohittaisi äänen hiljaa, joten kysytään aina ensin."""
        try:
            d = await self._kutsu("GET", f"/aanet?kieli={kieli}")
        except KaiutinVirhe as e:
            raise KaiutinVirhe("lisaosa_vanha") if str(e) == "ei_loydy" else e from None
        if not isinstance(d.get("aanet"), list):
            raise KaiutinVirhe("lisaosa_ei_vastaa")
        return [r for r in d["aanet"] if isinstance(r, dict) and _AANI.match(str(r.get("avain") or "")) and teksti(r.get("teksti"))], d

    async def _soitettavat(self, kieli):
        """{avain: rivi}: kuunneltavat ja ne, joita lista ei näytä (esim. «Muista pesukone» sähkön hinnan perään)."""
        rivit, d = await self._aanet(kieli)
        return {r["avain"]: r for r in (*(d.get("piilossa") or []), *rivit) if isinstance(r, dict) and teksti(r.get("teksti"))}

    async def _luettelo(self, kieli):
        rivit, d = await self._aanet(kieli)
        ryhmat = {}
        for r in rivit:
            a = r["avain"]
            g = ryhmat.setdefault(str(r.get("ryhma"))[:20], {"ryhma": str(r.get("ryhma"))[:20], "nimi": teksti(r.get("ryhman_nimi"), 40), "kuulutukset": []})
            g["kuulutukset"].append({"avain": a, "nimi": teksti(r.get("nimi"), 80), "teksti": teksti(r["teksti"]), "valmis": r.get("valmis") is True, "kriittinen": r.get("kriittinen") is True,
                                     "valittavissa": a in TAPAHTUMAT, "kaytossa": a in self.asetukset["tapahtumat"] if a in TAPAHTUMAT else None})
        return {"kieli": kieli, "kielet": [k for k in d.get("kielet") or [] if isinstance(k, str) and _KIELI.match(k)], "puhepalvelu": bool(self._puhepalvelu()),
                "ryhmat": list(ryhmat.values())}

    async def _kuulutusaani(self, avain, kieli):
        """(valmis, puheen WAV | None) luettelon kuulutukselle. Puhe tehdään vain, jos valmista ääntä ei ole."""
        r = next((r for r in (await self._aanet(kieli))[0] if r["avain"] == avain), None)
        if r is None:
            raise KaiutinVirhe("vaara_pyynto")
        if r.get("valmis") is True:
            return True, None
        # 🔴 Palohälytys luetaan vain testinä: ilman lisäosan antamaa testin alkua sitä ei soiteta.
        t = teksti(r.get("puhuttava"), 600) or (None if r.get("laji") == "palo" else teksti(r["teksti"]))
        aani = await self.puhe(self._puhepalvelu(), t, None, kieli) if t else None
        if aani is None:
            raise KaiutinVirhe("aani_puuttuu")
        return False, aani

    def _taso(self, laji, tunnus=None):
        """Tavallisen ilmoituksen voimakkuus tässä laitteessa. None = kaiutinlisäosan oma oletus. Yöllä ei koskaan entistä yötasoa kovempaa."""
        from homeassistant.util import dt

        oma, ero = self.asetukset["kuulutustaso"], self.asetukset["soittimet"].get(tunnus, {}).get("ero", 0) if tunnus else 0
        if oma is None and not ero:
            return None
        return max(1, min(100, self._perustaso(laji, dt.now().hour) + ero))

    def _perustaso(self, laji, tunti):
        paiva, yo = self.asetukset["kuulutustaso"] or TASO_PAIVA, TASO_YO.get(laji, TASO_YO["muu"])
        return paiva if 7 <= tunti < 22 else min(paiva, yo)

    async def _omiin(self, laji, teksti=None, avaimet=(), aani=None, vain=None, huoneet=(), kieli="fi", merkki_riittaa=False):
        """Ilmoitus Klevran omiin kaiuttimiin. Eri voimakkuudet lähtevät yhtä aikaa omina pyyntöinään. Vastaus kuten `laheta`. Nostaa EiVastaa.

        `aani` = valmis puhe. Ilman sitä äänitetty kuulutus tai puhe tekstistä.
        `merkki_riittaa`: kodin oma automaatio kertoo saman muualla, joten ilman puhetta soi pelkkä merkkiääni. Muuten kuulutus jää pois."""
        ryhmat, s = {}, self.asetukset["soittimet"]
        for x in self.tunnetut:
            if (vain is None or x["tunnus"] in vain) and s.get(x["tunnus"], {}).get("kuulutukset") is not False:
                ryhmat.setdefault(self._taso(laji, x["tunnus"]), []).append(x["tunnus"])
        if not self.tunnetut and vain is None:
            ryhmat = {self._taso(laji): None}
        elif vain is None and len(ryhmat) == 1 and len(next(iter(ryhmat.values()))) == len(self.tunnetut):
            ryhmat = {next(iter(ryhmat)): None}            # kaikki samalla tasolla: lisäosa tuntee myös juuri lisätyt kaiuttimet
        if not ryhmat:
            return {}
        if aani is None and avaimet and (self._leikkeet or len(avaimet) == 1 and await self._valmiina(avaimet[0], kieli)):      # vanha lisäosa ohittaisi avaimen hiljaa
            oma = {"avain": avaimet[0], "huoneet": huoneet} if len(avaimet) == 1 else {"avaimet": avaimet}
            try:
                return await self._ryhmiin(laji, ryhmat, **oma, **({"kieli": kieli} if kieli != "fi" else {}))
            except EiVastaa as e:
                if str(e) != "409" or not teksti:          # 409: tiedosto puuttui eikä mitään soinut
                    raise
        if aani is None:
            aani = await self.puhe(self._puhepalvelu(), teksti, kieli=kieli) if teksti else None
            if aani is None and not merkki_riittaa:
                self._ei_aanta(avaimet)                    # pelkkä merkkiääni ei kertoisi, mistä on kyse
                raise KaiutinVirhe("aani_puuttuu")
        return await self._ryhmiin(laji, ryhmat, aani=aani)

    def _ei_aanta(self, avaimet):
        """Kerran kutakin kuulutusta kohti: kodin lokista näkee, miksi mitään ei kuulu. Tekstiä ei kirjata."""
        mika, on = ", ".join(avaimet) or "oma teksti", self._puhepalvelu() is not None
        if (mika, on) in self._aanettomat:
            return
        self._aanettomat.add((mika, on))
        _LOGGER.warning("Klevra-kaiuttimet: kuulutus jäi pois (%s). Äänitettä ei ole, ja %s", mika,
                        "puhepalvelu ei vastannut ajoissa" if on else "kodissa ei ole puhepalvelua. Lisää Home Assistantiin puhepalvelu.")

    async def _ryhmiin(self, laji, ryhmat, **mita):
        tulokset = await asyncio.gather(*(self.laheta(laji, voimakkuus=taso, vain=vain, **mita) for taso, vain in ryhmat.items()), return_exceptions=True)
        ulos = {k: v for t in tulokset if isinstance(t, dict) for k, v in t.items()}
        virhe = next((t for t in tulokset if isinstance(t, BaseException)), None)
        if virhe is not None and not ulos:
            raise virhe
        return ulos

    async def _soitinaani(self, avaimet, teksti, aani=None, kieli="fi"):
        """Sama ilmoitus WAV-äänenä muille soittimille: puhe, äänitetty kuulutus tai None."""
        if aani is None and avaimet and self._leikkeet:
            aani = await self._leike(avaimet, kieli)
        return aani if aani is not None else await self.puhe(self._puhepalvelu(), teksti, kieli=kieli) if teksti else None

    async def _leike(self, avaimet, kieli="fi"):
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        try:
            async with asyncio.timeout(PYYNTO_RAJA_S), async_get_clientsession(self.hass).get(
                    OSOITE + "/aanet/aani", params={"avaimet": ",".join(avaimet), "kieli": kieli}, headers={"Authorization": f"Bearer {self._avain}"}, allow_redirects=False) as v:
                return wav_kuntoon(await v.read()) if v.status == 200 else None
        except Exception as e:  # noqa: BLE001 — lisäosa ei vastaa: puhe
            _LOGGER.debug("Klevra-kaiuttimet: äänitettyä kuulutusta ei saatu (%s)", type(e).__name__)
            return None

    async def _kaikkiin(self, laji, teksti, avaimet=(), aani=None, vain=None, pois=(), huoneet=(), kieli="fi", merkki_riittaa=False):
        """Klevran kaiuttimet ja valitut muut soittimet yhtä aikaa → (kaiuttimien tulos | virhe, soittimien tulos)."""
        from homeassistant.util import dt

        async def hae():
            return await self._soitinaani(avaimet, teksti, aani, kieli)
        omat = self._omiin(laji, teksti, avaimet, aani, vain, huoneet, kieli, merkki_riittaa)
        return await asyncio.gather(omat, self.soittimet.soita(hae, self._perustaso(laji, dt.now().hour), pois=pois), return_exceptions=True)

    @staticmethod
    def _syy(omat, muut):
        """None = soi ainakin yhdessä laitteessa, muuten syy."""
        if isinstance(muut, list) and any(x["kuuluu"] is not False for x in muut) or isinstance(omat, dict) and any(s is None for s in omat.values()):
            return None
        if isinstance(omat, BaseException):
            return str(omat) if isinstance(omat, KaiutinVirhe) else "lisaosa_ei_vastaa"
        return next(iter(omat.values()), None) or (muut[0]["syy"] if isinstance(muut, list) and muut else "ei_kaiuttimia")

    @property
    def kuulutuskieli(self):
        return self.asetukset["kuulutuskieli"]

    async def ilmoita(self, laji, teksti, avaimet=(), tapahtuma=None, kieli="fi"):
        """Tavallinen ilmoitus Klevran kaiuttimiin ja omistajan valitsemiin muihin soittimiin. True = soi ainakin yhdessä. Ei nosta virhettä.

        `avaimet`: äänitetyt kuulutukset peräkkäin; jos jokin puuttuu, `teksti` puhutaan. `tapahtuma`: TAPAHTUMAT-avain, joka omistajan pitää olla valinnut.
        `kieli`: kieli, jolla `teksti` on kirjoitettu. Kutsuja valitsee sen `kuulutuskieli`-ominaisuudesta."""
        if not self.kaytossa or tapahtuma is not None and tapahtuma not in self.asetukset["tapahtumat"] or self._hiljaista():
            return False
        omat, muut = await self._kaikkiin(laji, teksti, tuple(avaimet), kieli=kieli)
        syy = self._syy(omat, muut)
        if syy == "aani_puuttuu":
            self._ei_aanta(avaimet)
        elif syy:
            _LOGGER.info("Klevra-kaiuttimet: ilmoitus ei soinut (%s)", syy)
        return syy is None

    async def tapahtuma(self, avain, huoneet=(), lisa=None, tunniste=None):
        """Kodin tapahtuma kaiuttimiin, jos omistaja on valinnut sen. → syy, miksi ei soinut, tai None = soi. Ei nosta virhettä.

        `lisa`: LISAT-kuulutus perään samalla merkkiäänellä. `tunniste`: sama tapahtuma soi vain kerran vuorokaudessa, myös uudelleenkäynnistyksen yli."""
        if not self.kaytossa or avain not in self.asetukset["tapahtumat"]:
            return "pois"
        if self._hiljaista():
            return "hiljaiset_tunnit"
        nyt = self._kello()
        self._kuulutetut = {k: v for k, v in self._kuulutetut.items() if nyt - v < KUULUTETTU_S}
        if tunniste is not None:
            if tunniste in self._kuulutetut:
                return "jo_kuulutettu"
            self._kuulutetut[tunniste] = nyt               # heti: rinnakkainen pyyntö ei soi toiseen kertaan
        kieli = self.kuulutuskieli
        try:
            avaimet, luettelo, aani = (avain, *([lisa] if lisa else [])), await self._soitettavat(kieli), None
            if any(a not in luettelo for a in avaimet):
                raise KaiutinVirhe("lisaosa_vanha")
            t = " ".join(teksti(luettelo[a].get("puhuttava"), 600) or teksti(luettelo[a]["teksti"]) for a in avaimet)
            if not all(luettelo[a].get("valmis") is True for a in avaimet) or lisa and not self._leikkeet:
                aani = await self.puhe(self._puhepalvelu(), t, kieli=kieli)
                if aani is None:
                    self._ei_aanta(avaimet)
                    raise KaiutinVirhe("aani_puuttuu")
            syy = self._syy(*await self._kaikkiin("muu", t, avaimet, aani, huoneet=huoneet, kieli=kieli))
        except Exception as e:  # noqa: BLE001 — kuulutus on lisä
            if str(e) != "aani_puuttuu":
                _LOGGER.warning("Klevra-kaiuttimet: tapahtuman kuulutus ei onnistunut (%s)", type(e).__name__)
            syy = str(e) if isinstance(e, KaiutinVirhe) else "lisaosa_ei_vastaa"
        if tunniste is not None:
            if syy:
                self._kuulutetut.pop(tunniste, None)       # ei soinut mistään: saa yrittää uudelleen
            await self._tallenna()
        return syy

    def ilmoita_tapahtuma(self, avain, huoneet=(), viive_s=0):
        """Sama taustalla: kutsuja ei odota eikä kaadu."""
        async def aja():
            await self._nuku(viive_s)
            await self.tapahtuma(avain, huoneet)
        if self.kaytossa and avain in self.asetukset["tapahtumat"]:
            self._tausta(aja(), "klevra_kaiuttimet_tapahtuma")

    async def _kuuntele_soittimesta(self, avain, kieli, kohteet):
        """Kuuntele valituista muista soittimista. Samat ehdot kuin oikeassa ilmoituksessa. 🔴 Hälytysääni ei soi näin: sitä kokeillaan Paloturvasta."""
        from homeassistant.util import dt

        r = next((r for r in (await self._aanet(kieli))[0] if r["avain"] == avain), None)
        if r is None or r.get("laji") in ("palo", "vesi"):
            raise KaiutinVirhe("vaara_pyynto", "Hälytystä voi kokeilla tästä laitteesta Paloturvasta." if r else None)

        async def hae():
            return await self._soitinaani((avain,), teksti(r["teksti"]), kieli=kieli)
        return await self.soittimet.soita(hae, self._perustaso(str(r.get("laji")), dt.now().hour), kohteet)

    async def _kuuntele(self, tiedot, avain, kieli):
        """Kuulutus kuunneltavaksi: sama merkkiääni ja taso kuin oikeassa. 🔴 Palohälytys soi testinä eikä aloita hälytystä missään."""
        polku = f"/kaiuttimet/{self._polku(tiedot)}/kokeile"
        valmis, aani = await self._kuulutusaani(avain, kieli)
        d = await self._kutsu("POST", polku, {"aani": avain, "kieli": kieli} if valmis else None, **({} if valmis else {"aani": aani, "kysely": {"aani": avain, "kieli": kieli}}))
        x = d.get("kokeilu")
        if not isinstance(x, dict):
            raise KaiutinVirhe("lisaosa_ei_vastaa")
        nimet = {k["tunnus"]: k.get("nimi") for k in self.tunnetut}
        return {"kokeilu": {"aani": avain, "kieli": kieli, "soi": "valmis" if x.get("soi") == "valmis" else "puhe", "harjoitus": x.get("harjoitus") is True,
                            "kesto_s": _luku(x.get("kesto_s")),
                            "kaiuttimet": [{"tunnus": str(k["tunnus"]), "nimi": teksti(k.get("nimi"), 60) or nimet.get(str(k["tunnus"])) or "Kaiutin", "kuuluu": k.get("kuuluu") is True,
                                            "syy": teksti(k.get("syy"), 40), "selite": teksti(k.get("selite"))}
                                           for k in x.get("kaiuttimet") or [] if isinstance(k, dict) and k.get("tunnus")]}}

    async def kokeile(self, tiedot):
        """`luettelo: true` → kuulutusten luettelo. `aani` → kuulutus kuunneltavaksi. `aani` ja `tapahtuma: true` → oikea tapahtuma. Muuten merkkiääni."""
        kieli, avain = tiedot.get("kieli") or "fi", tiedot.get("aani")
        if not _KIELI.match(str(kieli)) or (avain is not None and not _AANI.match(str(avain))):
            raise KaiutinVirhe("vaara_pyynto")
        if tiedot.get("luettelo") is True:
            return {"kuulutukset": await self._luettelo(kieli)}
        lisa, tunniste, mp = tiedot.get("lisa"), tiedot.get("tunniste"), tiedot.get("media_player")
        if avain is not None and tiedot.get("tapahtuma") is True:
            if lisa is not None and lisa not in LISAT or tunniste is not None and not _KUULUTUSTUNNISTE.match(str(tunniste)):
                raise KaiutinVirhe("vaara_pyynto")
            return {"tapahtuma": {"aani": avain, "syy": await self.tapahtuma(avain, lisa=lisa, tunniste=tunniste)}}
        if avain is not None and mp is not None:
            if mp not in {e.entity_id for e in self.soittimet._soittimet()}:
                raise KaiutinVirhe("vaara_pyynto")
            return {"kokeilu": {"aani": avain, "kieli": kieli, "soittimet": await self._kuuntele_soittimesta(avain, kieli, [mp])}}
        if avain is not None:
            if tiedot.get("tunnus") != KAIKKI or not self.soittimet.valitut():
                return await self._kuuntele(tiedot, avain, kieli)
            omat, muut = await asyncio.gather(self._kuuntele(tiedot, avain, kieli), self._kuuntele_soittimesta(avain, kieli, None), return_exceptions=True)
            if isinstance(omat, BaseException):
                raise omat
            return {"kokeilu": {**omat["kokeilu"], "soittimet": muut if isinstance(muut, list) else []}}
        return self._yksi(await self._kutsu("POST", f"/kaiuttimet/{self._polku(tiedot)}/kokeile"))

    async def katkaise(self, tiedot):
        return self._yksi(await self._kutsu("POST", f"/kaiuttimet/{self._polku(tiedot)}/katkaise"))

    async def yhdista(self, tiedot):
        return self._tehtava(await self._kutsu("POST", f"/kaiuttimet/{self._polku(tiedot)}/yhdista"))

    async def unohda(self, tiedot):
        tunnus = self._polku(tiedot)
        if tiedot.get("vahvistus") is not True:
            raise KaiutinVirhe("vahvista", "Vahvista ensin, että kaiutin unohdetaan.")
        if tunnus in {x["tunnus"] for x in self._jaaneet_tilaan()} and await self.paivita() and self._listattu is not None and tunnus not in self._listattu:
            return await self._poista_jaanyt(tunnus)
        await self._kutsu("DELETE", "/kaiuttimet/" + tunnus, {"vahvistus": True})
        self._unohdetut.add(tunnus)
        await self._tallenna()
        await self._paivita_ajastettu()
        return {"poistettu": tunnus}

    # ── Kuulutus suoraan kaiuttimiin ──

    def omat(self):
        """{media_player: tunnus | None}: lisäosan kaiuttimet Music Assistantin soittimina. None = Klevran kaiutin, mutta ei tiedetä mikä.

        Music Assistant antaa soittimelle oman tunnuksen, joten `unique_id` ei kelpaa. 1) laiterekisterin valmistaja ja malli (mallissa on
        kaiuttimen tunnus), 2) Music Assistantin soittimen protokollan tunnus. 🔴 Nimestä ei päätellä: väärä pari jättäisi toisen
        kaiuttimen hiljaiseksi palossa. Tunnistamatonkin Klevran kaiutin on listalla, jotta sama ääni ei soi kahta reittiä."""
        from homeassistant.helpers import device_registry

        from .laitetunnus import laitekentta

        dr = device_registry.async_get(self.hass)
        mallit = {(x["valmistaja"], x["malli"]): x["tunnus"] for x in self.tunnetut if x.get("valmistaja") and x.get("malli")}
        protokollat = {x["soitin"]: x["tunnus"] for x in self.tunnetut if x.get("soitin")}
        ulos = {}
        for e in self._ma_soittimet():
            laite = dr.async_get(e.device_id) if e.device_id else None
            valmistaja, malli = (laitekentta(laite, "manufacturer"), laitekentta(laite, "model")) if laite is not None else (None, None)
            tunnus = mallit.get((valmistaja, malli)) or next((protokollat[p] for p in self._protokollat(e) if p in protokollat), None)
            if tunnus or valmistaja == VALMISTAJA:
                ulos[e.entity_id] = tunnus
        return ulos

    def _protokollat(self, e):
        """Music Assistantin soittimen protokollien tunnukset. Puuttuva tieto → tyhjä."""
        try:
            merkinta = self.hass.config_entries.async_get_entry(e.config_entry_id) if e.config_entry_id else None
            soitin = merkinta.runtime_data.mass.players[e.unique_id]
            return [str(p.protocol_id) for p in getattr(soitin, "protocols", None) or []]
        except Exception:  # noqa: BLE001 — Music Assistant ei ole yhteydessä tai sen malli on toinen
            return []

    def _ma_soittimet(self):
        """Music Assistantin soittimet Home Assistantissa, käytöstä poistetut pois."""
        from homeassistant.helpers import entity_registry

        return [e for e in entity_registry.async_get(self.hass).entities.values()
                if e.platform == "music_assistant" and e.entity_id.startswith("media_player.") and not e.disabled_by]

    def _ulos(self, k):
        try:
            ehdokkaat = [e for e, tunnus in self.omat().items() if tunnus == str(k.get("tunnus"))]
        except Exception as e:  # noqa: BLE001 — lisätieto ei saa kaataa vastausta
            _LOGGER.warning("Klevra-kaiuttimet: soitinta ei voitu tunnistaa (%s)", type(e).__name__)
            ehdokkaat = []
        # Music Assistantiin voi jäädä vanha soitin: tavoitettava ensin.
        return kaiutin_ulos(k, next(iter([e for e in ehdokkaat if self._soittimet([e])] or ehdokkaat), None))

    def _paneelimuisti(self):
        return {"paneelitunnukset": sorted(self._paneelitunnukset), "paneelisoittimet": sorted(self._paneelisoittimet)}

    def _opi_paneelit(self, tunnukset):
        """Palvelin tuntee paneelit niiden omasta ilmoituksesta. Opittua ei unohdeta: palvelimen vajaa lista ei saa piilottaa paneelia."""
        if isinstance(tunnukset, list):
            uudet = {x for x in tunnukset[:PANEELEJA_MAX] if isinstance(x, str) and _TIIVISTE.match(x)}
            if len(self._paneelitunnukset | uudet) <= PANEELEJA_MAX:
                self._paneelitunnukset |= uudet

    async def _tallenna_paneelit(self):
        if self._paneelit_levylla is not None and self._paneelimuisti() != self._paneelit_levylla:
            await self._tallenna()

    def _on_paneeli(self, e, laite, omat):
        """Onko Music Assistantin soitin ohjauspaneeli. Pysyvä tunniste ensin, nimi vain varalla. 🔴 Todettu paneeli muistetaan soittimen
        tunnuksesta: varoitus palohälytyksestä ei katoa, vaikka nimi vaihtuu tai Music Assistant ei ole yhteydessä."""
        from .laitetunnus import ma_soittimen_tunnukset, soitin_tunnus

        if e.entity_id in omat:
            return False                       # Klevran Bluetooth-kaiutin on samanlainen soitin, ja sen voi nimetä miten vain
        if e.unique_id in self._paneelisoittimet:
            return True
        tiiviste = soitin_tunnus(ma_soittimen_tunnukset(self.hass, e))
        if tiiviste in self._paneelitunnukset:
            self._paneelisoittimet.add(e.unique_id)
            return True
        if not _PANEELI.match(str((laite.name if laite is not None else None) or e.original_name or "")):
            return False
        if tiiviste is not None:               # paneelisovelluksen soitin, ei vain samanniminen laite
            self._paneelisoittimet.add(e.unique_id)
        return True

    def on_paneeli(self, media_player):
        return any(p["media_player"] == media_player for p in self.paneelit() or [])

    async def _paneelin_viive(self, eid):
        """Paneelin viive Music Assistantissa, None = ei säädettävissä nyt."""
        from . import yhdessa

        try:
            async with asyncio.timeout(VIIVE_RAJA_S):
                return await yhdessa.hae(self.hass).paneelin_viive(eid)
        except Exception as e:  # noqa: BLE001 — lisätieto
            _LOGGER.debug("Klevra-kaiuttimet: paneelin viivettä ei luettu (%s)", type(e).__name__)
            return None

    def paneelit(self):
        """Ohjauspaneelit soittimina, None = ei tiedetä. Tunnistus: _on_paneeli.

        🔴 `kuuluu` on False, kun palohälytyksen kuulutus ei varmasti lähde paneeliin. True:ta ei anneta: paneeli ei kuittaa soittaneensa."""
        try:
            from homeassistant.helpers import device_registry

            dr = device_registry.async_get(self.hass)
            pt = self.hass.data.get("klevra_paloturva")
            valitut, puhe = (pt.kaiuttimet()[1], pt.puhe()) if pt is not None else ([], None)
            ulos, omat = [], self.omat()
            for e in self._ma_soittimet():
                laite = dr.async_get(e.device_id) if e.device_id else None
                if not self._on_paneeli(e, laite, omat):
                    continue
                s = self.hass.states.get(e.entity_id)
                kuuluu, selite = False, None
                if s is None or s.state in ("unavailable", "unknown"):
                    selite = "Palohälytyksen kuulutus ei kuulu paneelista, koska paneeli ei vastaa."
                elif pt is None:
                    kuuluu, selite = None, "Ei tiedetä, kuuluuko palohälytys paneelista."
                elif e.entity_id not in valitut:
                    selite = "Palohälytyksen kuulutus ei kuulu paneelista, koska paneelia ei ole valittu palohälytyksen kaiuttimiin."
                elif not puhe:
                    selite = "Palohälytyksen kuulutus ei kuulu paneelista, koska Home Assistantissa ei ole puhepalvelua."
                else:
                    kuuluu, selite = None, "Palohälytys lähetetään paneeliin, mutta paneeli ei vahvista, että se kuuluu."
                nimi = (laite.name_by_user if laite is not None else None) or e.name or (s.attributes.get("friendly_name") if s is not None else None) or (laite.name if laite is not None else None)
                ulos.append({"tunnus": "p_" + e.id, "nimi": teksti(nimi, 60) or "Ohjauspaneeli", "media_player": e.entity_id,
                             "halytys": {"kuuluu": kuuluu, "selite": selite}})
            return sorted(ulos, key=lambda p: (p["nimi"].lower(), p["tunnus"]))
        except Exception as e:  # noqa: BLE001 — paneelit ovat lisätieto
            _LOGGER.warning("Klevra-kaiuttimet: ohjauspaneeleja ei voitu lukea (%s)", type(e).__name__)
            return None

    async def puhe(self, puhe, t, raja=None, kieli="fi"):
        """Teksti WAV-ääneksi tai None."""
        try:
            async with asyncio.timeout(raja or PUHE_RAJA_S):
                return await puhe_wav(self.hass, puhe, t, kieli)
        except Exception as e:  # noqa: BLE001 — ilman puhetta soitetaan lisäosan oma ääni
            _LOGGER.debug("Klevra-kaiuttimet: puhetta ei saatu (%s)", type(e).__name__)
            return None

    async def kuuluta(self, laji, t, puhe=None, voimakkuus=None, vain=None, jatkuu=lambda: True, avain=None, huoneet=()):
        """Soittaa kuulutuksen → {tunnus: None = kuuluu, muuten syy}. Nostaa EiVastaa.

        `vain`: tunnukset, None = kaikki. Tyhjä lista = ei yhtään.
        `jatkuu`: False juuri ennen lähetystä (hälytys kuitattiin puheen teon aikana) → ei soiteta.
        `avain`: äänitetty kuulutus, joka soi puheen sijaan, jos se on olemassa. Muuten kuten ennen."""
        if vain is not None and not vain:
            return {}
        if avain and await self._valmiina(avain):
            try:
                return await self.laheta(laji, None, voimakkuus, vain, avain=avain, huoneet=huoneet) if jatkuu() else {}
            except EiVastaa as e:
                if str(e) != "409":            # 409: tiedosto ei kelvannut eikä mitään soinut
                    raise
        aani = await self.puhe(puhe, t)
        return await self.laheta(laji, aani, voimakkuus, vain) if jatkuu() else {}

    async def _valmiina(self, avain, kieli="fi"):
        """Onko äänitetty kuulutus olemassa. Vanha lisäosa, virhe tai hitaus → False: puhe kuten ennen."""
        try:
            tila, d = await self._http("GET", f"/aanet?kieli={kieli}", raja=ESTE_RAJA_S)
        except EiVastaa:
            return False
        r = d.get("aanet") if tila == 200 else None
        return avain == "palo_testi" and isinstance(r, list) or any(isinstance(x, dict) and x.get("avain") == avain and x.get("valmis") is True for x in (*(r or []), *(d.get("piilossa") or [])))

    async def laheta(self, laji, aani=None, voimakkuus=None, vain=None, halytys=None, vali_s=None, avain=None, huoneet=(), avaimet=(), kieli="fi"):
        """Yksi kuulutus heti. Ilman ääntä lisäosa soittaa oman merkkiäänensä. Vastaus kuten `kuuluta`.

        `avain`: äänitetty kuulutus. Äänen kanssa se soi äänen sijaan, jos tiedosto on. Vanha lisäosa ohittaa sen, ja puuttuessa palossa soi silti hälytysääni: `valmis` kertoo, soiko se.
        `avaimet`: äänitetyt kuulutukset peräkkäin (lisäosa 0.5.0). Jos jokin puuttuu, mitään ei soi: EiVastaa("409").
        `halytys`: hälytyksen tunnus, jolla se myös päätetään (palo_ohi). `vali_s`: seuraavaan toistoon, musiikki ei palaa välissä."""
        from . import tahdistus

        tahdistus.keskeyta(self.hass, "palohalytys" if laji == "palo" else "kuulutus")
        self.varoitus = None
        asetukset = {"laji": laji, **({"voimakkuus": int(voimakkuus)} if voimakkuus else {}), **({"kaiuttimet": ",".join(vain)} if vain is not None else {}),
                     **({"halytys": str(halytys)} if halytys else {}), **({"vali_s": int(vali_s)} if vali_s else {})}
        tila, data = 0, {}
        if aani is not None:
            # Huoneet pilkulla erotettuina: pilkullista nimeä ei tunnisteta, jolloin soi yleinen kuulutus.
            oma = {"avain": avain, "kieli": kieli, **({"huoneet": ",".join(str(h) for h in huoneet if h)} if huoneet else {})} if avain else {}
            tila, data = await self._http("POST", "/kuulutus", aani=aani, kysely={k: str(v) for k, v in {**asetukset, **oma}.items()}, raja=KUULUTUS_RAJA_S)
        if aani is None or tila in (400, 413, 415):         # ääni ei kelvannut: lisäosan oma ääni on parempi kuin hiljaisuus
            oma = {"avain": avain, "kieli": kieli, **({"huoneet": [str(h) for h in huoneet if h]} if huoneet else {})} if avain else {}
            oma = {"avaimet": list(avaimet), "kieli": kieli} if avaimet else oma
            tila, data = await self._http("POST", "/kuulutus", runko={**asetukset, **oma}, raja=KUULUTUS_RAJA_S)
            if oma and laji == "palo" and tila in (400, 413, 415):
                tila, data = await self._http("POST", "/kuulutus", runko=asetukset, raja=KUULUTUS_RAJA_S)
        if tila != 200:
            raise EiVastaa(str(tila))
        self.varoitus = teksti(data.get("varoitus"))       # palossa kelvoton puhe on silti 200: hälytysääni soi, puhe jää pois
        ulos = Tulos({str(k["tunnus"]): None if k.get("kuuluu") is True else str(k.get("syy") or "ei_kuulu")
                      for k in data.get("kaiuttimet") or [] if isinstance(k, dict) and k.get("tunnus")})
        ulos.valmis = data.get("valmis") is True
        return ulos

    async def palo_ohi(self, halytys, jatkuu=lambda: True):
        """Hälytys `halytys` päättyi: musiikki ja voimakkuudet takaisin. Lisäosa palauttaa ne lopulta itsekin.

        `jatkuu`: False, kun sama hälytys on yhä päällä → ei lähetetä. Toiseen hälytykseen tämä ei koske."""
        return await self._ohi("/palo/ohi", {"halytys": str(halytys)}, jatkuu)

    async def vesi_ohi(self, jatkuu=lambda: True):
        """Vesivuodon kuulutus seis. Lisäosa ennen versiota 0.3.0 ei tunne osoitetta, eikä se toista kuulutusta itse."""
        return await self._ohi("/vesi/ohi", {}, jatkuu)

    async def _ohi(self, polku, runko, jatkuu):
        for _ in range(3):
            if not jatkuu():
                return False
            try:
                tila = (await self._http("POST", polku, runko=runko, raja=KUULUTUS_RAJA_S))[0]
                if tila in (200, 404):
                    return tila == 200
            except EiVastaa:
                pass
            await self._nuku(2)
        _LOGGER.warning("Klevra-kaiuttimet: hälytyksen loppua ei saatu kaiuttimiin")
        return False

    # ── Saunan kuulutus ──

    def _palvelukutsu(self, tapahtuma):
        """Kodin oma automaatio kuuluttaa saunasta → sama teksti myös kaiuttimiin, joihin automaatio ei kuuluta. Ei odota eikä muuta kutsua."""
        try:
            if not self.kaytossa or not self.asetukset["sauna_kaikkiin"]:
                return
            d = tapahtuma.data
            t, kohteet = kuulutuksen_tiedot(d.get("domain"), d.get("service"), d.get("service_data"))
            if not on_saunakuulutus(t) or self._klevra_sanoi(t, tapahtuma) or self._hiljaista():
                return
            kohteet = set(kohteet) | self._alueen_soittimet(d.get("service_data"))
            if t in self._kerattavat:
                self._kerattavat[t].update(kohteet)
                return
            nyt = self._kello()
            self._saunat = {k: v for k, v in self._saunat.items() if nyt - v < SAUNA_TOISTO_S}
            if t in self._saunat:
                return
            self._saunat[t] = nyt
            self._kerattavat[t] = set(kohteet)
            self._tausta(self._sauna(t), "klevra_kaiuttimet_sauna")
        except Exception as e:  # noqa: BLE001 — kuuntelija ei saa häiritä Home Assistantin palvelukutsuja
            _LOGGER.warning("Klevra-kaiuttimet: saunan kuulutus ohitettiin (%s)", type(e).__name__)

    def _klevra_sanoi(self, t, tapahtuma):
        """Klevran oma saunakuulutus (saunaoppi_ha.py) on jo kertonut saman: automaation lausetta ei toisteta."""
        o = self.hass.data.get("klevra_saunaoppi")
        return o is not None and o.koti_sanoo(t, getattr(tapahtuma, "context", None))

    def _hiljaista(self):
        from homeassistant.util import dt

        h = self.asetukset["hiljaiset"]
        return h is not None and hiljaista(dt.now().strftime("%H:%M"), h["alku"], h["loppu"])

    def _alueen_soittimet(self, data):
        """Kohteet, jotka automaatio antaa laitteena, alueena, kerroksena tai tunnisteena. Virhe → kaikki Klevran kaiuttimet: mieluummin kerran kuin kahdesti."""
        data = data if isinstance(data, dict) else {}
        valinta = {k: data[k] for k in ("device_id", "area_id", "floor_id", "label_id") if data.get(k)}
        kaikki = [e for e in ("all",) if data.get("entity_id") == e]
        if not valinta and not kaikki:
            return set()
        try:
            if kaikki:
                return {t.entity_id for t in self.hass.states.async_all("media_player")}
            from homeassistant.helpers import target

            luokka = getattr(target, "TargetSelection", None) or target.TargetSelectorData
            v = target.async_extract_referenced_entity_ids(self.hass, luokka(valinta))
            return {e for e in v.referenced | v.indirectly_referenced if e.startswith("media_player.")}
        except Exception as e:  # noqa: BLE001 — vanhempi Home Assistant
            _LOGGER.warning("Klevra-kaiuttimet: kuulutuksen kohteita ei saatu (%s)", type(e).__name__)
            return set(self.omat())

    def _soittimet(self, kohteet):
        """Kohteet ja ryhmien jäsenet, jotka ovat tavoitettavissa. Tavoittamaton ei soi Home Assistantista, joten lisäosa soittaa siihen."""
        ulos, jono = set(), list(kohteet)
        while jono:
            e = jono.pop()
            s = self.hass.states.get(e)
            if e in ulos or s is None or s.state in ("unavailable", "unknown"):
                continue
            ulos.add(e)
            for a in ("entity_id", "group_members"):
                jasenet = s.attributes.get(a)
                jono += [str(x) for x in jasenet] if isinstance(jasenet, (list, tuple)) else []
        return ulos

    async def _sauna(self, t):
        try:
            await self._nuku(SAUNA_KERAYS_S)
            kohteet = self._soittimet(self._kerattavat.pop(t, set()))
            tavoitettava, omat = await self.paivita(), self.omat()
            jo = {tunnus for e, tunnus in omat.items() if e in kohteet}
            if None in jo:
                # Automaatio kuuluttaa jo Klevran kaiuttimeen, jota ei tunnisteta: soitetaan vain niihin, jotka varmasti ovat muita.
                jo |= {x["tunnus"] for x in self.tunnetut} - set(omat.values())
            vain = [x["tunnus"] for x in self.tunnetut if x["tunnus"] not in jo] if tavoitettava else []
            avain = SAUNAN_AANET.get(" ".join(t.lower().split()).rstrip(".! "))
            omiin, _muut = await self._kaikkiin("sauna", t, (avain,) if avain else (), vain=vain, pois=kohteet, merkki_riittaa=True)
            if isinstance(omiin, BaseException):
                raise omiin
        except Exception as e:  # noqa: BLE001 — kuulutus on lisä
            _LOGGER.warning("Klevra-kaiuttimet: saunan kuulutus ei onnistunut (%s)", type(e).__name__)
        finally:
            self._kerattavat.pop(t, None)
