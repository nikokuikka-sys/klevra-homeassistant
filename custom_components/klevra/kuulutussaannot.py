"""📢 KUULUTUSTEN PUHTAAT SÄÄNNÖT (kattokaiutinsuunnitelma, vaihe 2 runko; Home 10 19.12.2026).

Suunnitelma: klevra-home `docs/suunnitelmat/KATTOKAIUTTIMET-1219.md`. Tässä VAIN laskenta, ei Home Assistantia eikä palvelukutsuja:
kohteen valinta, toistosuunnitelma, hiljainen aika, vaimennuksen ja palautuksen askeleet, releiden suunnitelma ja äänitteen valinta.
Moduuli ei tunne kaiutinvalmistajaa eikä soitinta: soitin ja rele ovat entiteettien tunnisteita (`media_player.*`, `switch.*`).

🔴 Palo (`palo`) ohittaa hiljaisen ajan ja kaikki vyöhykevalinnat: kuuluu aina kaikkialla (fail-safe, suunnitelman §6).
🔴 Moduuli ei koskaan nosta äänenvoimakkuutta yli asetetun katon eikä jätä musiikkia vaimennetuksi (palautus on aina mukana suunnitelmassa).
"""
from __future__ import annotations

LAJIT = ("sauna_lampoa", "ovikello", "palo", "oma")
KIELET = ("fi", "sv", "en")

TOISTO_MIN, TOISTO_MAX = 1, 5          # sauna, ovikello, oma
PALO_TOISTO_MAX = 10
VALI_MIN_S, VALI_MAX_S = 5, 120
OLETUS_TOISTO = {"sauna_lampoa": 3, "ovikello": 1, "palo": 5, "oma": 1}
OLETUS_VALI_S = {"sauna_lampoa": 20, "ovikello": 20, "palo": 15, "oma": 20}
TASO_KATTO = 0.9                        # 90 % soittimen äänestä


def _rajaa(arvo, alin, ylin, oletus):
    try:
        n = int(arvo)
    except (TypeError, ValueError):
        return oletus
    return max(alin, min(ylin, n))


def toistosuunnitelma(laji, asetukset=None):
    """Lista viiveitä sekunteina kuulutuksen alusta: [0, vali, 2*vali, ...]. Toistot ja väli asetuksista, rajattuina."""
    a = (asetukset or {}).get(laji) or {}
    ylin = PALO_TOISTO_MAX if laji == "palo" else TOISTO_MAX
    kertaa = _rajaa(a.get("toistot"), TOISTO_MIN, ylin, OLETUS_TOISTO.get(laji, 1))
    vali = _rajaa(a.get("vali_s"), VALI_MIN_S, VALI_MAX_S, OLETUS_VALI_S.get(laji, 20))
    return [i * vali for i in range(kertaa)]


def hiljainen_aika(laji, nyt_min, asetus=None):
    """True = ei kuulutusta. `asetus` = {paalla: bool, alku: min, loppu: min}; OLETUS POIS. Palo ei koskaan hiljene."""
    if laji == "palo":
        return False
    a = asetus or {}
    if a.get("paalla") is not True:
        return False
    alku, loppu = _rajaa(a.get("alku"), 0, 1439, 22 * 60), _rajaa(a.get("loppu"), 0, 1439, 7 * 60)
    nyt = int(nyt_min) % 1440
    if alku == loppu:
        return False
    return alku <= nyt < loppu if alku < loppu else (nyt >= alku or nyt < loppu)


def kohteet(vyohykkeet, valinta=None, koko_talo=False, laji="oma"):
    """Vyöhykkeet, joihin kuulutus menee. `vyohykkeet`: {id: {huoneet:[...], rele?, soitin?}}.
    Palo: kaikki. Muuten koko_talo = kaikki, tai valitut id:t (tuntemattomat pudotetaan, järjestys säilyy)."""
    kaikki = list(vyohykkeet or {})
    if laji == "palo" or koko_talo:
        return kaikki
    valitut = set(valinta or [])
    return [v for v in kaikki if v in valitut]


def vyohyke_huoneelle(vyohykkeet, huone):
    """Vyöhyke, jossa huone on (yksi huone kuuluu enintään yhteen vyöhykkeeseen); None jos ei ole."""
    for vid, v in (vyohykkeet or {}).items():
        if huone in (v.get("huoneet") or []):
            return vid
    return None


def vaimennus(soitin, asetukset):
    """Askeleet musiikin vaimennukseen ja palautukseen yhdelle soittimelle.
    `soitin`: {entity_id, tila ('playing'|'paused'|'idle'|...), volume_level 0..1 tai None}.
    Palauttaa {alku: [(palvelu, tiedot)], loppu: [...]} — loppu palauttaa täsmälleen vanhan tason ja jatkaa vain jos soi."""
    e = soitin["entity_id"]
    vanha = soitin.get("volume_level")
    soi = soitin.get("tila") == "playing"
    kuul = min(float(asetukset.get("kuulutus_taso", 0.5)), TASO_KATTO)
    alku, loppu = [], []
    if isinstance(vanha, (int, float)):
        if soi:
            alku.append(("volume_set", {"entity_id": e, "volume_level": min(float(vanha), float(asetukset.get("musiikki_vaimennettu", 0.2)))}))
        alku.append(("volume_set_kuulutus", {"entity_id": e, "volume_level": kuul}))
        loppu.append(("volume_set", {"entity_id": e, "volume_level": float(vanha)}))
    if soi:
        loppu.append(("media_play", {"entity_id": e}))
    return {"alku": alku, "loppu": loppu}


def rele_suunnitelma(kohdevyohykkeet, vyohykkeet, releiden_tilat, laji, musiikki_soi=()):
    """Releet (vahvistinten virta, malli B). Palauttaa {paalle: [rele], takaisin_pois: [rele]}.
    `releiden_tilat`: {rele: 'on'|'off'|'unavailable'}. Takaisin pois vain releet, jotka kuulutus itse kytki päälle, eikä silloin kun
    vyöhykkeellä soi musiikki (`musiikki_soi`: vyöhykkeet) tai kyseessä on palo (palo jättää vahvistimet päälle kuittaukseen asti)."""
    paalle, pois = [], []
    for vid in kohdevyohykkeet:
        rele = (vyohykkeet.get(vid) or {}).get("rele")
        if not rele:
            continue
        tila = releiden_tilat.get(rele)
        if tila != "on":
            paalle.append(rele)           # myös 'unavailable': yritetään silti (fail-safe)
            if tila == "off" and laji != "palo" and vid not in set(musiikki_soi):
                pois.append(rele)
    return {"paalle": paalle, "takaisin_pois": pois}


def aanite(huone, kieli, tiedostot):
    """Äänitteen valinta: huonekohtainen → kielen yleistiedosto → None (kutsuja siirtyy sireeniin ja push-ilmoitukseen).
    `tiedostot`: {(huone|None, kieli): polku}. Tuntematon kieli → fi."""
    k = kieli if kieli in KIELET else "fi"
    for avain in ((huone, k), (None, k)):
        if tiedostot.get(avain):
            return tiedostot[avain]
    if k != "fi":
        for avain in ((huone, "fi"), (None, "fi")):
            if tiedostot.get(avain):
                return tiedostot[avain]
    return None


def puuttuvat_aanitteet(huoneet, kielet, tiedostot):
    """Lista (huone, kieli), joille huonekohtainen äänite puuttuu (näkymä näyttää nimeltä)."""
    return [(h, k) for h in huoneet for k in kielet if not tiedostot.get((h, k))]
