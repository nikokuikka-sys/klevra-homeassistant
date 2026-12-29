"""🎵 MUSIIKKI, KUN TULEN KOTIIN (Niko 29.12.2026 noin klo 13.22). Säännöt ilman Home Assistantia; ajo: musiikkiajastus_ha.py, saapuminen: kotipoissasaannot.py.

Asetukset ovat herätysten kanssa samassa tiedostossa eivätkä Kotona/Poissa-asetuksissa: vanha Klevra tai vanha sovellus ei voi kadottaa niitä.
🔴 Kaikki on oletuksena pois. «Kenen paluu» on puhelimen tunnus Kotona/Poissa-listasta: ei nimeä, ei lokiin.
"""
from __future__ import annotations

import re

from .const import MEDIA_URI
from .musiikkiajastus import KELLO, LOPETA_MIN, AjastusVirhe, _totuus, kohteet

TULO = "*tulo"                        # soiton avain: ei kelpaa ajastuksen tunnukseksi
IKKUNA_S = 600                        # oven tai liikkeen pitää tulla näin pian saapumisesta
ENNEN_S = 120                         # puhelin huomaa saapumisen usein vasta, kun ovi on jo avattu
POISSA_S = 600                        # lyhyempi poissaolo on läsnäolon heilahdus tai käynti pihalla
ALOITUS, NOUSU_S = ("ovi", "liike", "heti"), (0, 10, 30, 60)
OVET, LIIKKEET = ("door", "garage_door", "opening"), ("motion", "occupancy", "presence")
PUHELIN = re.compile(r"[A-Za-z0-9-]{1,64}")
ANTURI = re.compile(r"binary_sensor\.[a-z0-9_]{1,200}")


def puhdista_tulo(t):
    """Sovelluksen asetus → tallennettava muoto, tai AjastusVirhe."""
    if not isinstance(t, dict) or t.get("aloitus") not in ALOITUS:
        raise AjastusVirhe("tulo_ei_kelpaa")
    kuka = t.get("kuka", [])                                        # tyhjä = kuka tahansa
    if not isinstance(kuka, list) or len(kuka) > 20 or any(not isinstance(x, str) or not PUHELIN.fullmatch(x) for x in kuka):
        raise AjastusVirhe("tulo_ei_kelpaa")
    anturi = t.get("tunnistin")
    if t["aloitus"] == "heti":
        anturi = None
    elif not isinstance(anturi, str) or not ANTURI.fullmatch(anturi):
        raise AjastusVirhe("tunnistin_puuttuu")
    if any(not isinstance(t.get(k), str) or not KELLO.fullmatch(t[k]) for k in ("alku", "loppu")):
        raise AjastusVirhe("kello_ei_kelpaa")
    m, nousu, lopeta = t.get("lista") if isinstance(t.get("lista"), dict) else {}, t.get("nousu_s", 10), t.get("lopeta_min")
    if not isinstance(m.get("uri"), str) or not re.fullmatch(MEDIA_URI, m["uri"]):
        raise AjastusVirhe("lista_ei_kelpaa")
    if isinstance(nousu, bool) or nousu not in NOUSU_S or isinstance(lopeta, bool) or lopeta is not None and lopeta not in LOPETA_MIN:
        raise AjastusVirhe("tulo_ei_kelpaa")
    return {"paalla": _totuus(t, "paalla", False), "aloitus": t["aloitus"], "tunnistin": anturi, "alku": t["alku"], "loppu": t["loppu"], "kuka": sorted(set(kuka)),
            "lista": {"uri": m["uri"], "nimi": str(m.get("nimi") or "")[:120]}, "sekoita": _totuus(t, "sekoita", True), "kohteet": kohteet(t.get("kohteet")), "nousu_s": nousu, "lopeta_min": lopeta}


def lue_tulo(t):
    try:
        return puhdista_tulo(t)
    except AjastusVirhe:
        return None


def ajastukseksi(t):
    """Sama soitto kuin herätyksellä, mutta ilman varaääntä: tyhjä koti ei tarvitse herätysääntä."""
    return {"id": "tulo", "kello": t["alku"], "paivat": [], "lista": t["lista"], "sekoita": t["sekoita"], "kohteet": t["kohteet"], "voimistuu": t["nousu_s"] > 0, "nousu_s": t["nousu_s"],
            "lopeta_min": t["lopeta_min"], "vara": False, "paalla": True, "tulo": True}


def kellossa(nyt, alku, loppu):
    """Onko «HH:MM» välillä alku–loppu, myös yli keskiyön. Sama alku ja loppu = koko vuorokausi."""
    return alku <= nyt < loppu if alku < loppu else alku == loppu or nyt >= alku or nyt < loppu


def kelpaa(t, s):
    """Saako tämä saapuminen aloittaa musiikin? `s` = KotiPoissa.saapuminen.

    Valittu asukas kelpaa myös, kun joku muu ehti ilmoittaa hetkeä ennen. 🔴 Toinen valittu ei aloita uudelleen."""
    if not t or not t["paalla"] or s["poissa_s"] < POISSA_S or t["kuka"] and s["id"] not in t["kuka"]:
        return False
    return bool(s["tyhja"] or t["kuka"] and s["ennen"] and not set(s["ennen"]) & set(t["kuka"]))
