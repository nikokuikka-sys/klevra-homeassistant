"""🌙 AUTOMAATTISET PÄIVITYKSET (1.71.0 / HALLINTA 49) [Niko 16.12.2026 klo 22.40: «Olisiko mahdollista sallia automaattiset
päivitykset, jolloin järjestelmä päivittäisi automaattisesti ja käynnistyisi uudelleen»].

Ajetaan KODISSA (toimii ilman sovellusta ja nettikatkossa), tarkistus 5 min välein:
  · Ryhmät omin kytkimin: Klevra-lisäosa ja laitteiden laiteohjelmistot oletuksena päällä; Home Assistantin sovellukset
    (lisäosat) sekä Core/OS/Supervisor oletuksena pois. HACS-integraatioita (muut kuin Klevra) ei päivitetä automaattisesti.
  · Vain ajoikkunassa (oletus 3.00–5.00, voi ylittää keskiyön).
  · Ei, jos hälytin on viritetty, palo- tai vuotohälytys on päällä, sauna tai Saunatila on käynnissä tai jokin päivitys
    on kesken (`esteet()`).
  · Versio odottaa `odota_paivaa` (oletus 7, 0–30) siitä, kun koti näki sen ensimmäisen kerran. HA ei kerro julkaisupäivää,
    joten ensinäkemä on varovainen arvio (myöhäisempi kuin julkaisu).
  · Yksi kerrallaan: seuraava vasta, kun edellinen on valmis ja laite/HA palannut. Järjestys: laitteet, sovellukset,
    Klevra, Home Assistant (uudelleenkäynnistys viimeisenä).
  · Varmuuskopio ennen HA:n ja sovellusten päivitystä, jos kohde tukee sitä.
  · 🔒 Laiteohjelmisto ei päivity laitteeseen, jota Klevra Home tai Varttivahti ohjaa tai joka on käytössä (30.12.2026): sama tarkistus kuin
    «Päivitä kaikki» -erässä (hallinta.Hallinta._varaus) ja lisäksi yön käyttösääntö, jossa epäselvä rele jää väliin. Kodin omat ohjaukset luetaan
    kodin levyltä, joten tämä toimii ilman nettiä; palvelimen lista on se, jonka koti on saanut «Päivitä kaikki» -pyynnöissä (`varatut`, rivi säilyy 30 vrk).
    Tarkistus tehdään uudelleen juuri ennen komentoa. Ohitettu laite ja syy näkyvät lokissa ja kuvauksen kentässä `ohitetut`; seuraava laite
    saa vuoron samalla kierroksella. 🔴 Virhe tarkistuksessa = ei päivitetä.
  · Epäonnistunut versio ei yritä uudelleen automaattisesti (`epaonnistuneet`), ja siitä tulee ilmoitus heti.
  · Yön onnistuneet kootaan yhdeksi ilmoitukseksi ikkunan päätyttyä: «Päivitetty yöllä: Sauna lämpötila 1.8.99 → 2.0.3, …».
  · Ennen HA:n uudelleenkäynnistystä Klevraan lähtee `paivitys_kaynnistys`, jolloin palvelin ilmoittaa, jos koti ei palaa
    15 minuutissa (HA ei voi itse kertoa omasta poissaolostaan).
  · 🌙 Klevra ilman update.klevra_home -entiteettiä (levykuvakodit, ei HACSia/Marketplacea; Home 1 17.12.2026): palvelin antaa
    havaintovastauksessa `itsepaivitys {versio, sha256}` (vain ≥ 1.88.1), ja tästä tulee näennäisrivi `klevra.itsepaivitys`.
    Samat säännöt (ikkuna, esteet, odotus, epäonnistuneet), mutta asennus on oma itsepäivitys (hallinta._itsepaivita:
    kiinteä GitHub-osoite, tiiviste, purku, manifest, tuontitesti), joka käynnistää HA:n itse. Tulos luetaan uudelleen-
    käynnistyksen jälkeen omasta versiosta (LISAOSA_VERSIO), koska palvelin ei silloin enää anna tietoa.
  · ⚡ HETI-PÄIVITYS (Niko 19.12.2026): kun palvelin lähettää `itsepaivitys.heti: true` (rajattu KOKEILU_OMISTAJAT-omistajiin), Klevran
    oma päivitys ei odota yöikkunaa eikä `odota_paivaa`:ta (muut ryhmät ennallaan) ja kierros herää heti sillan vastauksesta. Esteet:
    `heti_esteet()` = `esteet()` + käynnissä tai alle 2 min sitten valmistunut hallintatehtävä, HA:n varmuuskopiointi, alle 2 min sitten
    annettu komento. Este lykkää (5 min välein); esteet tarkistetaan uudestaan myös juuri ennen HA:n uudelleenkäynnistystä
    (`_restart_jos_saa`, lykkäys max 2 h). HACS-kodissa HACS pyydetään tarkistamaan versio (homeassistant.update_entity) kerran per versio.
    Lokiin `tapa` («heti» tai «yo»); onnistunut heti-päivitys ilmoitetaan heti («Päivitetty automaattisesti»).
"""
from __future__ import annotations

import itertools
import logging
import re
import time

from .paloturvasaannot import PALO_LUOKAT, VUOTO_LUOKAT

_LOGGER = logging.getLogger(__name__)

AUTO_AVAIN = "klevra_autopaivitys"
KLEVRA_ENTITEETTI = "update.klevra_home"
#: 🌙 Näennäisrivi omalle itsepäivitykselle, kun KLEVRA_ENTITEETTIÄ ei ole. Ei HA:n entiteetti.
ITSE_ENTITEETTI = "klevra.itsepaivitys"
#: `epaonnistuneet`-avain versiolle, joka asennettiin itse mutta ei jäänyt käyttöön (esim. yhteysvahti palautti edellisen).
PALAUTETTU = "klevra.palautettu"
#: hass.data-avain: palvelimen viimeisin itsepäivitystieto (silta asettaa jokaisella pääkierroksella, None = ei tarjolla).
ITSE_AVAIN = "klevra_itsepaivitys"
#: Näin kauan HACSille annetaan aikaa huomata uusi versio pyynnön jälkeen. Sen jälkeen Klevra päivittyy itse.
HACS_ODOTUS_S = 600
_VERSIO = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
HA_ENTITEETIT = ("update.home_assistant_core_update", "update.home_assistant_operating_system_update",
                 "update.home_assistant_supervisor_update")
#: Palo-, kaasu- ja vuotoanturien luokat: samat kuin paloturvalla.
VAARA_LUOKAT = (*PALO_LUOKAT, *VUOTO_LUOKAT)
RYHMAT = ("klevra", "laite", "sovellus", "ha")
OLETUS = {"ryhmat": {"klevra": True, "laite": True, "sovellus": False, "ha": False},
          "alku": "03:00", "loppu": "05:00", "odota_paivaa": 7}
JARJESTYS = {"laite": 0, "sovellus": 1, "klevra": 2, "ha": 3}
#: Laitteen tai sovelluksen päivitys katsotaan epäonnistuneeksi, jos versio ei vaihdu tässä ajassa.
AIKARAJA_S = 45 * 60
#: Kun asennus ei enää ole käynnissä eikä versio vaihtunut, odotetaan vielä tämän verran (laite käynnistyy uudelleen).
PALUU_S = 10 * 60
LOKI_MAX = 50
#: Yöllä ohitettuja laitteita näytetään enintään näin monta (uusimmat).
OHITETTUJA_MAX = 50
#: Palvelimen `varatut`-listan rivi pysyy voimassa näin kauan viimeisestä kerrasta, kun palvelin lähetti sen.
VARATUT_SAILYTYS_S = 30 * 86400
#: HACS-reitin uudelleenkäynnistys: viive asennuksesta, lykkäysväli esteen aikana ja enimmäislykkäys (sen jälkeen ei käynnistetä).
#: ⚡ Heti-päivitys: näin kauan hallintatehtävän valmistumisesta tai käyttäjän komennosta pitää olla hiljaista.
HETI_HILJAA_S = 120
RESTART_VIIVE_S = 90
RESTART_LYKKAYS_S = 120
RESTART_LYKKAYS_MAX_S = 2 * 3600
_juokseva = itertools.count(1)
#: Kello (testit korvaavat tämän; ei kosketa globaaliin time-moduuliin).
_nyt = time.time


class AsetusVirhe(ValueError):
    pass


def _kello(k):
    try:
        h, m = (int(x) for x in str(k).split(":")[:2])
    except (TypeError, ValueError):
        raise AsetusVirhe("kello_ei_kelpaa") from None
    if not (0 <= h < 24 and 0 <= m < 60):
        raise AsetusVirhe("kello_ei_kelpaa")
    return "%02d:%02d" % (h, m)


def asetukset(d=None, vanha=None) -> dict:
    """Tarkistettu asetus: tuntematon avain pois, puuttuva oletuksesta (tai vanhasta)."""
    pohja = vanha or OLETUS
    d = d if isinstance(d, dict) else {}
    ryhmat = dict(pohja["ryhmat"])
    for r, v in (d.get("ryhmat") or {}).items() if isinstance(d.get("ryhmat"), dict) else ():
        if r in RYHMAT:
            ryhmat[r] = v is True
    odota = d.get("odota_paivaa", pohja["odota_paivaa"])
    if isinstance(odota, bool) or not isinstance(odota, (int, float)) or not 0 <= odota <= 30:
        raise AsetusVirhe("odotus_ei_kelpaa")
    alku, loppu = _kello(d.get("alku", pohja["alku"])), _kello(d.get("loppu", pohja["loppu"]))
    if alku == loppu:
        raise AsetusVirhe("ikkuna_tyhja")
    return {"ryhmat": ryhmat, "alku": alku, "loppu": loppu, "odota_paivaa": int(odota)}


def uudempi(v, nykyinen) -> bool:
    """Onko versio `v` uudempi kuin `nykyinen`. Tuntematon nykyinen ei estä päivitystä, tuntematon `v` ei ole uudempi."""
    v, n = str(v or "").removeprefix("v"), str(nykyinen or "").removeprefix("v")
    if not _VERSIO.match(v):
        return False
    return not _VERSIO.match(n) or tuple(map(int, v.split("."))) > tuple(map(int, n.split(".")))


def klevra_reitti(rivit: list, tieto, nykyinen: str, epaonnistuneet: dict, odotettu_s) -> list:
    """Rivit ilman HACSin Klevra-riviä silloin, kun se ei vie uusimpaan versioon (Niko 31.12.2026: koti jäi versioon 1.181.0, koska HACS tarjosi
    yhä sitä, vaikka 1.183.0 oli julkaistu). HACS tarkistaa versiot harvoin eikä tiedä Klevran omasta itsepäivityksestä.
    · 🔴 Rivi, jonka versio on jo käytössä tai vanhempi, ei koskaan asennu: se käynnistäisi kodin turhaan tai palauttaisi vanhan version.
    · HACSin versio on palvelimen kertoma → HACS-reitti kuten ennen, ellei se ole jo epäonnistunut.
    · Muuten HACSille annetaan HACS_ODOTUS_S, ja sitten Klevra päivittyy itse (`itse_rivi`). `odotettu_s` None = pyyntöä ei ole vielä tehty.
    Odotuksen ajaksi rivi jää listalle ei-saatavana, jotta `itse_rivi` ei vielä synny."""
    ulos = []
    for r in rivit:
        if r.get("entiteetti") != KLEVRA_ENTITEETTI:
            ulos.append(r)
            continue
        v = str(r.get("uusin") or "").removeprefix("v")
        if (epaonnistuneet or {}).get(PALAUTETTU) == v and v and not r.get("kaynnissa"):
            ulos.append({**r, "saatavilla": False})      # 🔴 palautettua versiota ei asenneta HACSin kautta: siltä reitiltä paluu ei toimi
        elif tieto is None:
            ulos.append(r if uudempi(v, nykyinen) or not _VERSIO.match(v) else {**r, "saatavilla": False})
        elif r.get("kaynnissa"):
            ulos.append(r)
        elif v == tieto["versio"] and r.get("saatavilla"):
            if (epaonnistuneet or {}).get(KLEVRA_ENTITEETTI) != str(r.get("uusin")):
                ulos.append(r)
        elif odotettu_s is None or odotettu_s < HACS_ODOTUS_S:
            ulos.append({**r, "saatavilla": False})
    return ulos


def itse_tieto(d, nykyinen: str):
    """Palvelimen `itsepaivitys`-kenttä tarkistettuna: {versio, sha256} vain, jos versio on muotoa X.Y.Z ja uudempi kuin
    nykyinen ja tiiviste 64 heksaa. Muuten None (ei koskaan muita kenttiä)."""
    if not isinstance(d, dict):
        return None
    v, s = str(d.get("versio") or ""), str(d.get("sha256") or "").lower()
    if not _VERSIO.match(v) or not _SHA.match(s):
        return None
    if not uudempi(v, nykyinen):
        return None
    return {"versio": v, "sha256": s, "heti": d.get("heti") is True}


def itse_rivi(rivit: list, tieto, nykyinen: str):
    """Näennäisrivi omalle itsepäivitykselle, tai None. 🔴 Ei koskaan, jos update.klevra_home on olemassa (HACS-reitti)."""
    if tieto is None or any(r.get("entiteetti") == KLEVRA_ENTITEETTI for r in rivit):
        return None
    return {"entiteetti": ITSE_ENTITEETTI, "nimi": "Klevra Home", "saatavilla": True, "versio": nykyinen,
            "uusin": tieto["versio"], "kaynnissa": False, "ryhma": "klevra", "varmuuskopio": False}


def luokka(rivi: dict):
    """Päivitysrivi (paivitysvahti.rivi) → automaattiryhmä tai None (ei automaattisesti)."""
    eid = rivi.get("entiteetti") or ""
    if eid in (KLEVRA_ENTITEETTI, ITSE_ENTITEETTI):
        return "klevra"
    r = rivi.get("ryhma")
    if r == "ha":
        return "ha" if eid in HA_ENTITEETIT else "sovellus"
    if r == "laite":
        return "laite"
    return None


def minuutit(aika_s: float) -> int:
    t = time.localtime(aika_s)
    return t.tm_hour * 60 + t.tm_min


def ikkunassa(nyt_min: int, alku: str, loppu: str) -> bool:
    a = int(alku[:2]) * 60 + int(alku[3:5])
    b = int(loppu[:2]) * 60 + int(loppu[3:5])
    return a <= nyt_min < b if a < b else (nyt_min >= a or nyt_min < b)


def paivita_nahty(nahty: dict, rivit: list, nyt: float) -> dict:
    """Ensinäkemä per entiteetti ja versio. Uusi versio nollaa ajan; poistuneet karsitaan."""
    ulos = {}
    for r in rivit:
        if not r.get("uusin"):
            continue
        e, v = r["entiteetti"], str(r["uusin"])
        vanha = nahty.get(e)
        ulos[e] = vanha if isinstance(vanha, dict) and vanha.get("versio") == v else {"versio": v, "aika": int(nyt)}
    return ulos


def seuraava(rivit: list, a: dict, tila: dict, nyt: float, heti: bool = False, sisalla: bool = True):
    """Seuraava automaattisesti päivitettävä rivi, tai None. `tila`: nahty, epaonnistuneet.
    ⚡ `heti` (palvelin: `itsepaivitys.heti`): Klevran oma päivitys ei odota `odota_paivaa`:ta eikä ajoikkunaa; muut ryhmät noudattavat
    ikkunaa (`sisalla`) ja odotusta kuten ennen."""
    raja = nyt - a["odota_paivaa"] * 86400
    ehdokkaat = []
    for r in rivit:
        lk = luokka(r)
        if lk is None or not a["ryhmat"].get(lk) or not r.get("saatavilla") or r.get("kaynnissa") or not r.get("uusin"):
            continue
        e, v = r["entiteetti"], str(r["uusin"])
        if (tila.get("epaonnistuneet") or {}).get(e) == v:
            continue
        heti_rivi = heti and lk == "klevra"
        if not sisalla and not heti_rivi:
            continue
        n = (tila.get("nahty") or {}).get(e)
        if not heti_rivi and (not isinstance(n, dict) or n.get("versio") != v or n.get("aika", nyt) > raja):
            continue
        ehdokkaat.append((JARJESTYS[lk], r.get("nimi") or e, r, lk))
    if not ehdokkaat:
        return None
    ehdokkaat.sort(key=lambda x: (x[0], str(x[1]).lower()))
    return ehdokkaat[0][2], ehdokkaat[0][3]


def tulos(kesken: dict, rivi, nyt: float) -> str | None:
    """Kesken olevan päivityksen tila: «ok», «virhe» tai None (odotetaan)."""
    if rivi is None:
        return "virhe" if nyt - kesken["aika"] > AIKARAJA_S else None
    if str(rivi.get("versio") or "") == kesken["uusi"] or (not rivi.get("saatavilla") and rivi.get("uusin") == kesken["uusi"]
                                                           and not rivi.get("ohitettu")):
        return "ok"
    if rivi.get("kaynnissa"):
        return "virhe" if nyt - kesken["aika"] > AIKARAJA_S else None
    # Paluuaika alkaa, kun asennus lakkasi: laitteessa rakennettu sovellus voi olla valmis vasta kymmenien minuuttien päästä.
    return "virhe" if nyt - max(kesken["aika"], kesken.get("kaynnissa_viimeksi") or 0) > PALUU_S else None


def yhteenveto(onnistuneet: list, nyt=None, otsikko: str = "Päivitetty yöllä") -> dict | None:
    """Yön onnistuneet yhdeksi ilmoitukseksi."""
    if not onnistuneet:
        return None
    osat = ["%s %s → %s" % (x["nimi"], x["vanha"], x["uusi"]) if x.get("vanha") else "%s %s" % (x["nimi"], x["uusi"])
            for x in onnistuneet]
    return {"laji": "paivitys", "aihe": "paivitys_tehty", "id": next(_juokseva), "otsikko": otsikko,
            "teksti": ", ".join(osat)[:300], "aika": int(nyt if nyt is not None else time.time()), "paivitykset": []}


def virheilmoitus(x: dict, nyt=None, syy=None) -> dict:
    """`syy` lähtee vain syykoodina (palvelin kertoo sen selkokielellä); poikkeuksen vapaa teksti ei lähde kodista."""
    koodi = {"syy": syy} if isinstance(syy, str) and re.fullmatch(r"[a-z0-9_]{1,60}", syy) else {}
    return {**koodi, "laji": "paivitys", "aihe": "paivitys_virhe", "id": next(_juokseva),
            "otsikko": ("Automaattinen päivitys epäonnistui: %s" % x["nimi"])[:120],
            "teksti": ("%s → %s ei asentunut. Samaa versiota ei yritetä uudelleen automaattisesti; päivitä käsin "
                       "Päivitykset-sivulta." % (x.get("vanha") or "?", x["uusi"]))[:300],
            "aika": int(nyt if nyt is not None else time.time()), "paivitykset": []}


# ── Home Assistant -kerros ───────────────────────────────────────────────────

def _ohitettu(hass, eid) -> bool:
    """Onko anturi paloturvan `ohitetut`-listalla (esim. sadeanturi)? Jos listaa ei saada luettua, ei ole."""
    try:
        return eid in hass.data["klevra_paloturva"].p.asetukset["ohitetut"]
    except Exception:  # noqa: BLE001 — paloturva ei ole vielä käynnissä
        return False


def _varoitin(hass, eid) -> bool | None:
    """Päällä oleva palo- tai vuotoanturi paloturvan mukaan. True = kuittaamaton hälytys, None = ohitettu tai kuitattu. False = paloturva ei
    kerro sitä (pois käytöstä, ei vielä käynnissä tai ei nähnyt muutosta): kuittausta ei ole tulossa, joten odotuksella on yläraja."""
    if _ohitettu(hass, eid):
        return None
    try:
        p = hass.data["klevra_paloturva"].p
        if eid in p.laukaisijat or eid in p.vuodot:
            return True
        return None if eid in p.kuitatut or eid in p.vuoto_kuitatut else False
    except Exception:  # noqa: BLE001 — varovasti: anturi estää
        return False


def _halyttaa(hass, st, vain_varmat=False) -> str | None:
    """Kertooko tämä tila hälytyksestä juuri nyt? Viritetty tai virittyvä hälytin ei ole hälytys."""
    if st.entity_id.startswith("alarm_control_panel.") and st.state in ("triggered", "pending"):
        return "halytys"
    if st.entity_id.startswith("binary_sensor.") and st.state == "on" and st.attributes.get("device_class") in VAARA_LUOKAT:
        varma = _varoitin(hass, st.entity_id)
        if varma or (varma is False and not vain_varmat):
            return "vuoto_tai_palo"
    return None


def halytykset(hass, vain_varmat=False) -> list:
    """Käynnissä olevat hälytykset syykoodeina: laukeamassa tai lauennut hälytin, palo ja vuoto (myös kuivunut, jota ei ole kuitattu).
    `vain_varmat`: ilman antureita, joiden hälytystä paloturva ei tunne (`_varoitin`)."""
    syyt = {x for x in (_halyttaa(hass, st, vain_varmat) for st in hass.states.async_all()) if x}
    if getattr(getattr(hass.data.get("klevra_halytin"), "h", None), "vaihe", None) in ("sisaantulo", "halytys"):
        syyt.add("halytys")
    p = getattr(hass.data.get("klevra_paloturva"), "p", None)
    if getattr(p, "aktiivinen", False):
        syyt.add("palohalytys")
    if getattr(p, "vuodot", None):
        syyt.add("vuoto_tai_palo")
    return sorted(syyt)


def esteet(hass) -> list:
    """Miksi päivitystä ei nyt ajeta. Tyhjä = saa ajaa."""
    syyt = []
    h = hass.data.get("klevra_halytin")
    if h is not None and getattr(getattr(h, "h", None), "tila", "kotona") in ("kuorisuoja", "poissa"):
        syyt.append("halytin_viritetty")
    pt = hass.data.get("klevra_paloturva")
    if pt is not None and getattr(getattr(pt, "p", None), "aktiivinen", False):
        syyt.append("palohalytys")
    if getattr(hass.data.get("klevra_spotify"), "kesken", False):
        syyt.append("spotify_liitos")
    for st in hass.states.async_all():
        e, s, a = st.entity_id, st.state, st.attributes
        if e.startswith("alarm_control_panel.") and (s.startswith("armed") or s in ("triggered", "pending", "arming")):
            syyt.append("halytin_viritetty")
        elif e.startswith("binary_sensor.") and s == "on" and a.get("device_class") in VAARA_LUOKAT and not _ohitettu(hass, e):
            syyt.append("vuoto_tai_palo")
        elif e.startswith("sensor.klevra_puhallin_") and e.endswith("_tila") and s == "sauna":
            syyt.append("saunatila")
        elif ("sauna" in e or "kiuas" in e) and e.split(".", 1)[0] in ("switch", "climate", "water_heater") and s in ("on", "heat"):
            syyt.append("sauna")
        elif e.startswith("update.") and a.get("in_progress"):
            syyt.append("paivitys_kesken")
    return sorted(set(syyt))


def heti_esteet(hass, nyt: float | None = None, hiljaa_s: float = HETI_HILJAA_S) -> list:
    """⚡ Heti-päivityksen esteet (Home 1 19.12.2026): kaikki `esteet()` + käynnissä tai juuri valmistunut hallintatehtävä, HA:n
    varmuuskopiointi käynnissä ja äsken annettu käyttäjän komento. Lataus ei estä: älylatauksen aikataulu säilyy uudelleenkäynnistyksen yli.
    `hiljaa_s=0` (nettinopeus.py, «Mittaa nyt»): vain juuri nyt käynnissä olevat, ei jälkirauhaa."""
    from .hallinta import hallinta_kesken

    nyt = _nyt() if nyt is None else nyt
    syyt = list(esteet(hass))
    if hallinta_kesken(nyt, hiljaa_s):
        syyt.append("hallintatehtava")
    if nyt - float(hass.data.get("klevra_viime_komento") or 0) < hiljaa_s:
        syyt.append("komento_aivan_aiemmin")
    for st in hass.states.async_all():
        e = st.entity_id
        if e.startswith("sensor.backup_") and e.endswith("_manager_state") and str(st.state) not in ("idle", "unknown", "unavailable"):
            syyt.append("varmuuskopiointi")
    return sorted(set(syyt))


def palautuksen_esteet(hass) -> list:
    """Edellisen version palautus ei odota muita asennuksia, ja vanhentunut `in_progress` estäisi sen pysyvästi. Muut esteet ennallaan."""
    return [x for x in heti_esteet(hass) if x != "paivitys_kesken"]


async def esteet_ja_asennukset(hass, syyt: list) -> list:
    """`esteet()` + keskeneräiset asennukset (paivitysjono.kesken): myös Supervisorin työt, Klevran omat asennukset ja varmuuskopio.
    Vanhentunut `in_progress` (Supervisorilla ei ole työtä) ei estä. Tarkistuksen virhe jättää alkuperäiset esteet voimaan."""
    from . import paivitysjono as J

    try:
        muut = await J.kesken(hass, J.jono(hass).tulokset)
    except Exception:  # noqa: BLE001
        return syyt
    ulos = set(syyt) - {"paivitys_kesken"}
    if "varmuuskopio" in muut or "supervisor:kopio" in muut:
        ulos.add("varmuuskopiointi")
    if set(muut) - {"varmuuskopio", "supervisor:kopio"}:
        ulos.add("paivitys_kesken")
    return sorted(ulos)


class AutoPaivitys:
    def __init__(self, hass):
        from homeassistant.helpers.storage import Store

        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.autopaivitys")
        self.asetukset = asetukset()
        # varatut: palvelimelta saatu lista {aika, lista, nahty} tai None (ei koskaan saatu). ohitetut: entiteetti → {nimi, versio, syy, aika}.
        self.tila = {"nahty": {}, "epaonnistuneet": {}, "kesken": None, "yo": [], "loki": [], "varatut": None, "ohitetut": {}}
        self.ilmoitukset = []
        self.viimeisin_este = []
        self._purut = []

    async def lataa(self):
        d = await self._varasto.async_load() or {}
        try:
            self.asetukset = asetukset(d.get("asetukset"))
        except AsetusVirhe:
            self.asetukset = asetukset()
        for k in ("nahty", "epaonnistuneet"):
            self.tila[k] = d.get(k) if isinstance(d.get(k), dict) else {}
        self.tila["kesken"] = d.get("kesken") if isinstance(d.get("kesken"), dict) else None
        for k in ("yo", "loki"):
            self.tila[k] = d.get(k) if isinstance(d.get(k), list) else []
        self.tila["varatut"] = d.get("varatut")      # sellaisenaan: rikkinäinen lista ei ole «ei varattuja» (`_varaus`)
        self.tila["ohitetut"] = d.get("ohitetut") if isinstance(d.get("ohitetut"), dict) else {}

    async def tallenna(self):
        await self._varasto.async_save({"asetukset": self.asetukset, **self.tila})

    def kaynnista(self):
        from datetime import timedelta

        from homeassistant.helpers.event import async_track_time_interval

        self._purut.append(async_track_time_interval(self.hass, self.kierros, timedelta(minutes=5)))

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    def kuvaus(self):
        ohitetut = sorted(({"entiteetti": e, **x} for e, x in (self.tila.get("ohitetut") or {}).items() if isinstance(x, dict)),
                          key=lambda x: -(x.get("aika") or 0))[:OHITETTUJA_MAX]
        return {"asetukset": self.asetukset, "kesken": self.tila["kesken"], "epaonnistuneet": {e: v for e, v in self.tila["epaonnistuneet"].items() if e != PALAUTETTU},
                "loki": list(reversed(self.tila["loki"][-20:])), "esteet": self.viimeisin_este, "ohitetut": ohitetut}

    async def aseta(self, d):
        self.asetukset = asetukset(d, self.asetukset)
        await self.tallenna()
        return self.kuvaus()

    async def muista_varatut(self, varatut: dict):
        """Palvelimen `varatut` talteen («Päivitä kaikki» -pyynnöstä, hallinta._paivita_kaikki): yö ajetaan myös ilman nettiä.
        🔴 Lista on omistajakohtainen, ja samassa kodissa voi olla kaksi omistajaa: uusi lista ei siksi pyyhi vanhaa, vaan rivi poistuu vasta, kun
        sitä ei ole nähty VARATUT_SAILYTYS_S:ään. Liika ohitus on turvallinen (laitteen oma Päivitä-nappi toimii), puuttuva ei."""
        nyt, vanha = int(_nyt()), self.tila.get("varatut")
        ok = isinstance(vanha, dict) and isinstance(vanha.get("lista"), dict) and isinstance(vanha.get("nahty"), dict)
        nahty = {e: t for e, t in (vanha["nahty"].items() if ok else ()) if e in vanha["lista"] and isinstance(t, (int, float)) and 0 <= nyt - t < VARATUT_SAILYTYS_S}
        nahty.update(dict.fromkeys(varatut, nyt))
        self.tila["varatut"] = {"aika": nyt, "lista": {e: varatut.get(e) or vanha["lista"][e] for e in nahty}, "nahty": nahty}
        await self.tallenna()

    def _varaus(self, r) -> str | None:
        """🔒 Miksi laitetta ei päivitetä yöllä; None = vapaa. Sama tarkistus kuin «Päivitä kaikki» + yön käyttösääntö (hallinta.Hallinta._varaus).
        🔴 FAIL-CLOSED: tarkistuksen virhe tai lukukelvoton lista ohittaa laitteen."""
        from . import paivitystulos as PT
        from .hallinta import Hallinta

        try:
            v = self.tila.get("varatut")
            if v is not None and not (isinstance(v, dict) and PT.varatut_kelpaa(v.get("lista"))):
                return "varaus_ei_tiedossa"
            return Hallinta(self.hass)._varaus(r, v["lista"] if v else {}, yo=True)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: yöpäivityksen varausta ei voitu tarkistaa (%s)", type(e).__name__)
            return "varaus_ei_tiedossa"

    def _ohita(self, r, syy):
        """Ohitettu laite ja syy muistiin ja lokiin. Sama laite, versio ja syy kirjataan lokiin vain kerran."""
        e, versio = r["entiteetti"], str(r.get("uusin"))
        ohitetut = self.tila.setdefault("ohitetut", {})
        vanha = ohitetut.get(e)
        if not isinstance(vanha, dict) or (vanha.get("versio"), vanha.get("syy")) != (versio, syy):
            _LOGGER.info("Klevra: yöpäivitys ohitti laitteen %s (%s): %s", r.get("laite") or r.get("nimi") or e, e, syy)
            ohitetut[e] = {"nimi": str(r.get("laite") or r.get("nimi") or e)[:80], "versio": versio, "syy": syy, "aika": int(_nyt())}

    def _vapaa(self, rivit, a, nyt, heti, sisalla):
        """Seuraava päivitettävä rivi, jota mikään ei varaa. Varattu laiteohjelmisto ohitetaan syineen, ja vuoro siirtyy seuraavalle."""
        # Muisti seuraa tilannetta: laite, jolle päivitystä ei enää tarjota (asennettu käsin tai uusi versio), ei jää listalle.
        tarjolla = {r["entiteetti"]: str(r.get("uusin")) for r in rivit if r.get("saatavilla")}
        self.tila["ohitetut"] = {e: x for e, x in (self.tila.get("ohitetut") or {}).items() if isinstance(x, dict) and tarjolla.get(e) == x.get("versio")}
        while True:
            valinta = seuraava(rivit, a, self.tila, nyt, heti=heti, sisalla=sisalla)
            if valinta is None or valinta[1] != "laite":
                return valinta
            syy = self._varaus(valinta[0])
            if syy is None:
                self.tila["ohitetut"].pop(valinta[0]["entiteetti"], None)
                return valinta
            self._ohita(valinta[0], syy)
            rivit = [r for r in rivit if r is not valinta[0]]

    def _kirjaa(self, x, tulos_):
        self.tila["loki"] = (self.tila["loki"] + [{**x, "tulos": tulos_, "valmis": int(_nyt())}])[-LOKI_MAX:]

    async def kierros(self, _hetki=None):
        """Yksi kierros kerrallaan: 5 min tikki ja sillan heti-herätys (`klevra_itsepaivitys` muuttui) eivät mene päällekkäin."""
        if getattr(self, "_kierroksella", False):
            return
        self._kierroksella = True
        try:
            await self._kierros()
        finally:
            self._kierroksella = False

    async def _kierros(self):
        from .paivitysvahti import lue_rivit

        from .const import LISAOSA_VERSIO

        nyt = _nyt()
        rivit = lue_rivit(self.hass)
        tieto = itse_tieto(self.hass.data.get(ITSE_AVAIN), LISAOSA_VERSIO)
        # HACSin rivi pois, kun se ei vie palvelimen kertomaan versioon. Kesken oleva HACS-asennus luetaan alkuperäisestä rivistä.
        kaikki = rivit
        rivit = klevra_reitti(rivit, tieto, LISAOSA_VERSIO, self.tila["epaonnistuneet"], self._hacs_odotettu(tieto, nyt))
        itse = itse_rivi(rivit, tieto, LISAOSA_VERSIO)
        if itse is not None:
            rivit = rivit + [itse]
        self.tila["nahty"] = paivita_nahty(self.tila["nahty"], rivit, nyt)
        a = self.asetukset
        sisalla = ikkunassa(minuutit(nyt), a["alku"], a["loppu"])
        # ⚡ Heti-päivitys (palvelin `itsepaivitys.heti`, rajattu KOKEILU_OMISTAJAT): vain Klevra-ryhmä, vain jos ryhmä on päällä.
        heti = bool(tieto and tieto.get("heti") and a["ryhmat"].get("klevra"))
        k = self.tila["kesken"]
        if k is not None:
            if k["entiteetti"] == ITSE_ENTITEETTI:
                # 🌙 Tulos omasta versiosta: uudelleenkäynnistyksen jälkeen palvelin ei enää anna tietoa (ajan tasalla). Kunnes
                # versio vaihtuu, rivi on «käynnissä» → virhe vasta AIKARAJA_S:n jälkeen (lataus, tuontitesti ja Pi:n
                # uudelleenkäynnistys voivat yhdessä kestää lähes 10 min = PALUU_S). Palautus (async_setup_entry) → virhe.
                rivi = {"entiteetti": ITSE_ENTITEETTI, "versio": LISAOSA_VERSIO, "uusin": k["uusi"],
                        "saatavilla": LISAOSA_VERSIO != k["uusi"], "kaynnissa": LISAOSA_VERSIO != k["uusi"]}
            else:
                rivi = next((r for r in kaikki if r["entiteetti"] == k["entiteetti"]), None)
                if rivi is not None:
                    from . import paivitysjono as J

                    rivi = (await J.oikaise(self.hass, [rivi], J.jono(self.hass).tulokset))[0]
            t = tulos(k, rivi, nyt)
            if rivi is not None and rivi.get("kaynnissa"):
                k["kaynnissa_viimeksi"] = int(nyt)
            if t is None:
                await self.tallenna()
                return
            self.tila["kesken"] = None
            self._kirjaa(k, t)
            if t == "ok" and k.get("tapa") == "heti":
                self.ilmoitukset = (self.ilmoitukset + [yhteenveto([k], nyt, "Päivitetty automaattisesti")])[-10:]
            elif t == "ok":
                self.tila["yo"].append(k)
            else:
                self.tila["epaonnistuneet"][k["entiteetti"]] = k["uusi"]
                if k["entiteetti"] == ITSE_ENTITEETTI:
                    self.tila["epaonnistuneet"][PALAUTETTU] = k["uusi"]
                self.ilmoitukset = (self.ilmoitukset + [virheilmoitus(k, nyt)])[-10:]
        if not sisalla:
            if self.tila["yo"]:
                i = yhteenveto(self.tila["yo"], nyt)
                self.ilmoitukset = (self.ilmoitukset + [i])[-10:]
                self.tila["yo"] = []
            if not heti:
                await self.tallenna()
                return
        if heti:
            await self._hacs_tarkistus(kaikki, tieto, nyt)
        self.viimeisin_este = await esteet_ja_asennukset(self.hass, heti_esteet(self.hass, nyt) if (heti and not sisalla) else esteet(self.hass))
        if self.viimeisin_este or self.tila["kesken"] is not None:
            await self.tallenna()
            return
        valinta = self._vapaa(rivit, a, nyt, heti, sisalla)
        if valinta is None:
            await self.tallenna()
            return
        r, lk = valinta
        k = {"entiteetti": r["entiteetti"], "nimi": r.get("laite") or r.get("nimi") or r["entiteetti"], "ryhma": lk,
             "vanha": r.get("versio"), "uusi": str(r["uusin"]), "aika": int(nyt),
             "tapa": "heti" if (heti and lk == "klevra") else "yo"}
        self.tila["kesken"] = k
        await self.tallenna()
        data = {"entity_id": r["entiteetti"]}
        if lk in ("ha", "sovellus") and r.get("varmuuskopio"):
            data["backup"] = True
        if lk in ("ha", "klevra"):
            self._kaynnistyy(k)
        if r["entiteetti"] == ITSE_ENTITEETTI:
            await self._itsepaivita(k, tieto, nyt)
            return
        # 🔴 Tarjottu versio on voinut vaihtua esteiden tarkistuksen ja tallennuksen aikana: 2.2.0-esto vielä juuri ennen komentoa.
        from .paivitapalatessa import estetty_paivitys

        st = getattr(getattr(self.hass, "states", None), "get", lambda e: None)(r["entiteetti"])
        if estetty_paivitys(self.hass, r["entiteetti"], st.attributes.get("latest_version") if st is not None else r["uusin"]):
            self.tila["kesken"] = None
            await self.tallenna()
            return
        # 🔒 Varaus UUDELLEEN juuri ennen komentoa: rele on voinut mennä päälle tai ohjaus alkaa tallennuksen aikana. Synkroninen, mitään ei ehdi väliin.
        syy = self._varaus(r) if lk == "laite" else None
        if syy is not None:
            self._ohita(r, syy)
            self.tila["kesken"] = None
            await self.tallenna()
            return
        try:
            await self.hass.services.async_call("update", "install", data, blocking=False)
        except Exception:  # noqa: BLE001 — palvelukutsun virhe = epäonnistunut päivitys
            self.tila["kesken"] = None
            self._kirjaa(k, "virhe")
            self.tila["epaonnistuneet"][k["entiteetti"]] = k["uusi"]
            self.ilmoitukset = (self.ilmoitukset + [virheilmoitus(k, nyt)])[-10:]
            await self.tallenna()
            return
        if lk == "klevra":
            # HACS lataa tiedostot; uusi koodi tulee käyttöön vasta uudelleenkäynnistyksessä (ks. hallinta._paivita).
            self._restart_myohemmin(_nyt(), heti=k["tapa"] == "heti")

    def _restart_myohemmin(self, alku: float, viive: float = RESTART_VIIVE_S, heti: bool = False, palautus: bool = False):
        self.hass.loop.call_later(viive, lambda: self.hass.async_create_task(self._restart_jos_saa(alku, heti, palautus)))

    def _hacs_odotettu(self, tieto, nyt):
        """Sekunnit siitä, kun HACSia pyydettiin tarkistamaan tämä versio. None = ei pyydetty."""
        p = getattr(self, "_pyydetty", None)
        return nyt - p[1] if tieto is not None and p is not None and p[0] == tieto["versio"] else None

    async def _hacs_tarkistus(self, rivit, tieto, nyt):
        """⚡ HACS-koti: HACS tarkistaa uudet versiot harvoin, joten heti-päivitys pyytää sen kerran per versio (homeassistant.update_entity).
        Myös silloin, kun HACS tarjoaa vanhempaa versiota: ennen se esti pyynnön ja koti jäi vanhaan versioon (31.12.2026)."""
        tila = getattr(getattr(self.hass, "states", None), "get", lambda e: None)(KLEVRA_ENTITEETTI)
        if tila is None or any(r.get("entiteetti") == KLEVRA_ENTITEETTI and r.get("saatavilla")
                               and str(r.get("uusin") or "").removeprefix("v") == tieto["versio"] for r in rivit):
            return
        if self._hacs_odotettu(tieto, nyt) is not None:
            return
        self._pyydetty = (tieto["versio"], nyt)
        try:
            await self.hass.services.async_call("homeassistant", "update_entity", {"entity_id": KLEVRA_ENTITEETTI}, blocking=False)
        except Exception:  # noqa: BLE001 — HACS ei vastaa: Klevra päivittyy itse odotuksen jälkeen
            pass

    async def _restart_jos_saa(self, alku: float, heti: bool = False, palautus: bool = False):
        """🔴 Esteet tarkistetaan UUDESTAAN juuri ennen HA:n uudelleenkäynnistystä (Home 1 19.12.2026): 90 s asennuksen jälkeen voi olla
        viritetty hälytin, sauna tai käynnissä oleva hallintatehtävä. Este → yritetään uudelleen LYKKAYS_S välein; max LYKKAYS_MAX_S, sitten
        ei käynnistetä (uusi koodi tulee käyttöön seuraavassa käynnistyksessä, eikä tämä pakota sitä)."""
        from . import paivitysjono as J

        await J.virkista(self.hass)           # tiedostot on voitu jo vaihtaa: palautuksen aikaraja ei kulu lykkäyksen aikana
        if palautus:
            syyt = palautuksen_esteet(self.hass)
        else:
            syyt = await esteet_ja_asennukset(self.hass, heti_esteet(self.hass) if heti else esteet(self.hass))
        if syyt:
            self.viimeisin_este = syyt
            if _nyt() - alku < RESTART_LYKKAYS_MAX_S:
                self._restart_myohemmin(alku, RESTART_LYKKAYS_S, heti, palautus)
            return
        await J.kaynnista_heti(self.hass)

    async def _itsepaivita(self, k, tieto, nyt):
        """🌙 Oma itsepäivitys (hallinta._itsepaivita): samat tarkistukset kuin käsin, ja se käynnistää HA:n itse (5 s).
        Hylkäys (mikä tahansa syykoodi) = epäonnistunut versio: ei uutta yritystä samalle versiolle, ilmoitus heti."""
        from .hallinta import Hallinta

        heti = k.get("tapa") == "heti"

        def esteet_nyt():
            """Lataus ja tuontitesti kestävät minuutteja: esteet uudelleen ennen tiedostojen vaihtoa. Asennukset tarkistaa _itsepaivita itse."""
            return [x for x in (heti_esteet(self.hass) if heti else esteet(self.hass)) if x != "paivitys_kesken"]

        try:
            await Hallinta(self.hass)._itsepaivita({"versio": tieto["versio"], "sha256": tieto["sha256"]},
                                                   kaynnista=lambda: self._restart_myohemmin(_nyt(), 5, heti), esteet=esteet_nyt)
        except Exception as e:  # noqa: BLE001 — Hylatty tai odottamaton virhe: ei asennettu
            self.tila["kesken"] = None
            if str(e) == "asennus_kaynnissa":      # este alkoi latauksen aikana: tiedostoja ei vaihdettu, seuraava kierros yrittää uudelleen
                self.viimeisin_este = esteet_nyt() or ["paivitys_kesken"]
                await self.tallenna()
                return
            self._kirjaa({**k, "syy": str(e)[:60]}, "virhe")
            self.tila["epaonnistuneet"][k["entiteetti"]] = k["uusi"]
            self.ilmoitukset = (self.ilmoitukset + [virheilmoitus(k, nyt, str(e))])[-10:]
            await self.tallenna()

    def _kaynnistyy(self, k):
        """Klevraan tieto, että koti käynnistyy: palvelin ilmoittaa, jos koti ei palaa 15 minuutissa."""
        self.ilmoitukset = (self.ilmoitukset + [{"laji": "paivitys_kaynnistys", "id": next(_juokseva), "nimi": k["nimi"],
                                                 "versio": k["uusi"], "aika": int(_nyt()), "odota_min": 15}])[-10:]
        from .yksimerkinta import aktiiviset_sillat

        for silta in aktiiviset_sillat(self.hass):
            if hasattr(silta, "laheta_ilmoitukset_heti"):
                self.hass.async_create_task(silta.laheta_ilmoitukset_heti())
                break
