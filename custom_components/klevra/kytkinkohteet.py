"""🔘 Kytkimen kohteet: painike ohjaa valoa, pistorasiaa, puhallinta tai tilannetta Home Assistantin kautta (lisäosa 1.174.0, Niko 29.12.2026 klo 10.0x).

Puhdas osa: säännön tarkistus, automaation rivi ja sen lukeminen takaisin sekä skriptin sisällön luku. Ajo: kytkinkohteet_ha.py.
Jokainen sääntö on kodin oma automaatio `klevra_kohde_<tunnus>`, jonka ainoa toiminto on palvelu `klevra.kytkinkohde`. Kiellot tarkistetaan palvelussa
joka painalluksella, joten myöhemmin muuttunut skripti tai laitteen nimi ei pääse niiden ohi.
🔴 Sallittujen lista, ei kiellettyjen: toiminto, jota tämä ei tunne, tekee skriptistä valintakelvottoman."""
from __future__ import annotations

import hashlib
import re
import time

from . import kytkinoppi as O, viisinappi as V
from .suojatut import _kohdelista, _malli

AVAIN = "klevra_kytkinkohteet"         # hass.data: KytkinKohteet (kytkinkohteet_ha.py)
KYKY = 4                               # vastauksen `tuki`: palvelin tunnistaa ominaisuuden tästä. 2 (1.175.0) = huone, liukuva himmennys, tilanteen palautus ja monta sääntöä kerralla. 3 (1.178.0) = sammuta kaikki valot. 4 (1.179.0) = musiikki tilanteessa ja «Pysäytä myös musiikki»
TUNNUS_ALKU = "kohde_"
RIVI_ALKU = "klevra_" + TUNNUS_ALKU
PALVELU = "kytkinkohde"
AJAT = (None, 15, 30, 60, 120)
KOKEILU_S = 60
TUPLA_S = 0.5                          # sama painallus voi tulla kahdesti: vaihto ei saa kumota itseään
YRITYS_S = 60                          # sammutusta yritetään uudelleen näin tiheästi, kunnes laite on pois päältä
LUOVU_S = 6 * 3600

LAITTEET = ("light", "switch", "fan")
SISALTAVAT = ("scene", "script")
ALUE = "area"                          # huoneen valot: area.<alueen tunnus>. Valot haetaan joka painalluksella, joten uusi valo tulee mukaan
KOHDE = re.compile(r"(light|switch|fan|scene|script|area)\.[a-z0-9_]{1,200}")
VALOT = "valot.kaikki"                 # «Sammuta kaikki valot»: alue ja pois jätetyt valot ovat kentässä `valot`
VALO = re.compile(r"(light|switch)\.[a-z0-9_]{1,200}")
HUONE = re.compile(r"[a-z0-9_]{1,200}")
SAMMUTA = "sammuta"
#: «Sama painallus palauttaa valot»: raja minuutteina, None = ei palauteta. Toinen painallus lasketaan vasta tämän jälkeen edellisen KÄSITTELYN lopusta.
PALAUTUSAJAT, SAMMUTA_TUPLA_S = (None, 10, 60, 720), 2.0
VALOJA, KOMENTO_S, RINNAN, KUITTAUS_S = 200, 10.0, 8, 5.0      # yksi jumiutunut valo ei pidä muita odottamassa
TILANNE = re.compile(r"[A-Za-z0-9_-]{1,40}")
HIMMENNYS = ("kirkkaammaksi", "himmeammaksi")
TEOT = ("paalle", "pois", "vaihto", "aja", SAMMUTA, *HIMMENNYS)
PARIT = ({"paalle", "pois"}, set(HIMMENNYS))
#: Pitkä painallus liukuu: porras prosentteina, porrasten väli ja katto, jos vapautus ei kuulu.
LIUKU, LIUKU_S, LIUKU_VALO_S, LIUKU_ENINTAAN_S = 8, 0.4, 0.15, 8.0
LIUKU_KAIKU_S = 0.3          # sammutuksesta näin pian syttynyt valo on oma porras, ei ihmisen toinen painallus
LIUKU_SYTTYY_S = 1.5         # näin kauan sammuksissa ollut valo saa ilmoittaa vanhaa tilaansa, kun liuku sytytti sen
PALAUTA_S, PALAUTA_HETI_S = 12 * 3600, 10      # tilanteen toinen painallus palauttaa edellisen tilan tämän ajan
MONTA = 8                              # sääntöjä yhdessä pyynnössä (kaukosäätimen valmis pohja)
PORRAS, HIMMEIN, PORRAS_MUISTI_S = 20, 5, 3.0      # prosenttia; valon oma tila voi tulla vasta seuraavan painalluksen jälkeen
IEEE = re.compile(r"([0-9a-f]{2}:){7}[0-9a-f]{2}")
KOMENTO = re.compile(r"[a-z0-9_]{1,40}")

#: Skriptissä ja tilanteessa sallitut palvelut lajeittain. Muu palvelu → sisältöä ei hyväksytä.
PAALLE_POIS = ("turn_on", "turn_off", "toggle")
PALVELUT = {
    "light": PAALLE_POIS, "switch": PAALLE_POIS,
    "fan": (*PAALLE_POIS, "set_percentage", "increase_speed", "decrease_speed", "set_preset_mode", "oscillate", "set_direction"),
    "media_player": (*PAALLE_POIS, "volume_up", "volume_down", "volume_mute", "volume_set", "media_play_pause", "media_play", "media_pause", "media_stop", "media_next_track",
                     "media_previous_track", "media_seek", "play_media", "select_source", "select_sound_mode", "shuffle_set", "repeat_set", "clear_playlist"),
    "scene": ("turn_on",), "homeassistant": PAALLE_POIS,
}
#: Viestit eivät ohjaa laitteita.
VIESTIT = ("notify", "tts", "persistent_notification", "logbook")
SISALLON_LAJIT = (*LAITTEET, "media_player", *SISALTAVAT)
#: Askeleet, jotka vain odottavat tai haarautuvat.
_ODOTUS = ("delay", "wait_template", "wait_for_trigger", "condition", "conditions", "variables", "stop", "set_conversation_response", "if", "while", "until")
_HAARAT = ("sequence", "then", "else", "default", "choose", "parallel", "repeat")


def hae(hass):
    return (getattr(hass, "data", None) or {}).get(AVAIN)


def ajastettu(hass, eid):
    """Pitääkö painikkeen oma sammutusaika puhaltimen vielä päällä (puhallin.py)."""
    k = hae(hass)
    return k is not None and time.time() < (k.ajastukset.get(eid) or {}).get("asti", 0)


def kokeilussa(hass, eid):
    k = hae(hass)
    return k is not None and any(x["id"] == eid for x in k.palautus.get("laitteet") or [])


class KohdeVirhe(Exception):
    """Viesti on syy-koodi, `tiedot` lisätietoa palvelimelle."""

    def __init__(self, syy, **tiedot):
        super().__init__(syy)
        self.tiedot = tiedot


def tunnus(laukaisin):
    """Sama painike → sama tunnus: uusi sääntö korvaa vanhan eikä jää sen rinnalle."""
    x = [laukaisin.get(k) for k in ("ieee", "kanava", "komento", "entity_id", "tyyppi")] + ([laukaisin["painike"], laukaisin["tapa"]] if laukaisin.get("painike") else [])
    return TUNNUS_ALKU + hashlib.sha256(repr(x).encode()).hexdigest()[:16]


def _laukaisin(x, ieee, tarjoaa, oppi=lambda _l, _p, _t: None):
    if not isinstance(x, dict) or x.get("teko") not in TEOT:
        raise KohdeVirhe("laukaisin_ei_kelpaa")
    if x.get("entity_id") is not None:
        e, t = x["entity_id"], x.get("tyyppi")
        if not isinstance(e, str) or not re.fullmatch(r"event\.[a-z0-9_]{1,200}", e) or (t is not None and (not isinstance(t, str) or not re.fullmatch(r"[A-Za-z0-9_.\- ]{1,60}", t))):
            raise KohdeVirhe("laukaisin_ei_kelpaa")
        return {"entity_id": e, "tyyppi": t, "teko": x["teko"]}
    i = ieee(x.get("laite_id"))
    k, c = x.get("kanava"), x.get("komento")
    if not i or not IEEE.fullmatch(i):
        raise KohdeVirhe("kytkinta_ei_loydy")
    if isinstance(x.get("painike"), str) and O.NAPPI.fullmatch(x["painike"]):        # omistajan opettama painike (kytkinoppi.py)
        o = oppi(x["laite_id"], x["painike"], x.get("tapa"))
        if o is None:
            raise KohdeVirhe("laukaisin_ei_kelpaa")
        return {"ieee": i, "painike": x["painike"], "tapa": x["tapa"], "laite": None, **o, "teko": x["teko"]}
    if x.get("painike") is not None:        # IKEAn viisipainikkeinen: painike komennosta ja argumenteista
        e = (x["painike"], x.get("tapa")) if isinstance(x["painike"], str) and isinstance(x.get("tapa"), str) else None
        if e is None or V.laukaisin(*e) is None:
            raise KohdeVirhe("laukaisin_ei_kelpaa")
        return {"ieee": i, "painike": e[0], "tapa": e[1], "laite": x["laite_id"] if tarjoaa(x["laite_id"], V.laukaisin(*e)) else None, "teko": x["teko"]}
    if isinstance(k, bool) or not isinstance(k, int) or not 0 < k < 241 or not isinstance(c, str) or not KOMENTO.fullmatch(c):
        raise KohdeVirhe("laukaisin_ei_kelpaa")
    return {"ieee": i, "kanava": k, "komento": c, "teko": x["teko"]}


def tarkista_valot(v):
    """«Sammuta kaikki valot» → {huoneet: [alue] | None (koko koti), pois: [valo], palautus_min, musiikki?: True (pysäytä samoista huoneista)} tai KohdeVirhe. Vakiojärjestys: sama valinta on aina sama teksti. Puhdas."""
    v = v if isinstance(v, dict) else {}
    h, p, m = v.get("huoneet"), v.get("pois"), v.get("palautus_min")
    if h is not None and (not isinstance(h, list) or not 1 <= len(h) <= 50 or not all(isinstance(x, str) and HUONE.fullmatch(x) for x in h)):
        raise KohdeVirhe("kohde_ei_kelpaa")
    if p is not None and (not isinstance(p, list) or len(p) > VALOJA or not all(isinstance(x, str) and VALO.fullmatch(x) for x in p)):
        raise KohdeVirhe("kohde_ei_kelpaa")
    if isinstance(m, bool) or m not in PALAUTUSAJAT:
        raise KohdeVirhe("aika_ei_kelpaa")
    if v.get("musiikki") is not None and not isinstance(v["musiikki"], bool):
        raise KohdeVirhe("kohde_ei_kelpaa")
    return {"huoneet": sorted(set(h)) if h is not None else None, "pois": sorted(set(p or [])), "palautus_min": m, **({"musiikki": True} if v.get("musiikki") else {})}


def _keskeksi(x):
    """Kaukosäätimen (viisinappi.py) keskipainike ennen painikkeiden tunnistusta: kanavan 1 `toggle`."""
    return {"ieee": x.get("ieee"), "painike": "keski", "tapa": "lyhyt"} if not x.get("painike") and x.get("kanava") == V.KANAVA and x.get("komento") == V.ELEET[("keski", "lyhyt")][2] else x


def sama_painike(a, b):
    """🔴 Vanha kanavasääntö ja saman laitteen keskipainike ovat sama painallus: muuten se ohjaisi kahta asiaa (Niko 29.12.2026 klo 19.36)."""
    if a.get("ieee") is not None and "keski" in (a.get("painike"), b.get("painike")):
        a, b = _keskeksi(a), _keskeksi(b)
    return all(a.get(k) == b.get(k) for k in ("ieee", "kanava", "komento", "entity_id", "painike", "tapa")) and (
        a.get("tyyppi") == b.get("tyyppi") or a.get("tyyppi") is None or b.get("tyyppi") is None)


def tarkista(t, ieee=lambda _l: None, tarjoaa=lambda _l, _e: False, oppi=lambda _l, _p, _t: None):
    """Palvelimen pyyntö → sääntö tai KohdeVirhe. `ieee(laite_id)` = Zigbee-osoite laiterekisteristä, `tarjoaa(laite_id, (type, subtype))` = onko laitteella tämä laitelaukaisin. Puhdas."""
    t = t if isinstance(t, dict) else {}
    l = t.get("laukaisimet")
    if not isinstance(l, list) or not 1 <= len(l) <= 2:
        raise KohdeVirhe("laukaisin_ei_kelpaa")
    l = [_laukaisin(x, ieee, tarjoaa, oppi) for x in l]
    if len(l) == 2 and (sama_painike(*l) or {x["teko"] for x in l} not in PARIT):
        raise KohdeVirhe("laukaisin_ei_kelpaa")
    kohde, tilanne, valot = t.get("kohde"), t.get("tilanne"), None
    if kohde == VALOT:
        if tilanne is not None or len(l) != 1 or l[0]["teko"] != SAMMUTA:
            raise KohdeVirhe("teko_ei_kelpaa")
        if (l[0].get("painike"), l[0].get("tapa")) == ("keski", "pitka"):
            raise KohdeVirhe("keskipainike_ei_sovi")        # kaukosäädin lähettää ennen pitkää painallusta aina myös lyhyen
        if t.get("sammuu_min") is not None or t.get("palauta"):
            raise KohdeVirhe("teko_ei_kelpaa")
        valot = tarkista_valot(t.get("valot"))
    elif any(x["teko"] == SAMMUTA for x in l) or t.get("valot") is not None:
        raise KohdeVirhe("teko_ei_kelpaa")
    elif tilanne is not None:
        tilanne = str(tilanne)
        if kohde is not None or not TILANNE.fullmatch(tilanne):
            raise KohdeVirhe("kohde_ei_kelpaa")
    elif not isinstance(kohde, str) or not KOHDE.fullmatch(kohde):
        raise KohdeVirhe("kohde_ei_kelpaa")
    alue = kohde is not None and kohde.startswith(ALUE + ".")
    laite = alue or (kohde is not None and kohde.split(".", 1)[0] in LAITTEET)
    if valot is None and any((x["teko"] == "aja") == laite for x in l) or (len(l) == 1 and laite and l[0]["teko"] not in ("vaihto", *HIMMENNYS)):
        raise KohdeVirhe("teko_ei_kelpaa")
    himmennys = l[0]["teko"] in HIMMENNYS
    if himmennys and not (alue or kohde.startswith("light.")):
        raise KohdeVirhe("teko_ei_kelpaa")
    aika, jatkaa = t.get("sammuu_min"), t.get("kosteus_jatkaa")
    if isinstance(aika, bool) or aika not in AJAT or (jatkaa is not None and not isinstance(jatkaa, bool)):
        raise KohdeVirhe("aika_ei_kelpaa")
    if aika is not None and (not laite or himmennys or alue):
        raise KohdeVirhe("aika_ei_kelpaa")
    palauta = t.get("palauta")
    if palauta is not None and (not isinstance(palauta, bool) or (palauta and laite)):
        raise KohdeVirhe("teko_ei_kelpaa")
    nimi = re.sub(r"[\x00-\x1f{}%]+", " ", str(t.get("nimi") or "")).strip()[:120]
    if not nimi:
        raise KohdeVirhe("nimi_puuttuu")
    return {"tunnus": tunnus(l[0]), "nimi": nimi, "laukaisimet": l, "kohde": kohde, "tilanne": tilanne, "sammuu_min": aika, "kosteus_jatkaa": bool(jatkaa) and aika is not None, **({"palauta": True} if palauta else {}), **({"valot": valot} if valot else {})}


_TEKO_MALLI = "{{ trigger.id if trigger is defined and trigger.id is defined and trigger.id in ['paalle', 'pois', 'vaihto', 'aja', 'kirkkaammaksi', 'himmeammaksi'] else '%s' }}"


def rivi(s):
    """Sääntö → automaation rivi (automations.yaml). Puhdas."""
    laukaisimet, ehdot = [], []
    for x in s["laukaisimet"]:
        if x.get("entity_id"):
            laukaisimet.append({"trigger": "state", "entity_id": x["entity_id"], "not_from": ["unavailable", "unknown"], "not_to": ["unavailable", "unknown"], "id": x["teko"]})
            ehdot.append({"condition": "and", "conditions": [{"condition": "trigger", "id": x["teko"]}, *(
                [{"condition": "state", "entity_id": x["entity_id"], "attribute": "event_type", "state": x["tyyppi"]}] if x["tyyppi"] else [])]})
        elif x.get("painike") and O.NAPPI.fullmatch(x["painike"]):
            laukaisimet.append({"trigger": "event", "event_type": "zha_event", "event_data": O.tapahtuma(x["ieee"], x), "variables": {"klevra_painike": x["painike"], "klevra_tapa": x["tapa"]}, "id": x["teko"]})
            ehdot.append({"condition": "trigger", "id": x["teko"]})
        elif x.get("painike"):
            ty, su = V.laukaisin(x["painike"], x["tapa"])
            laukaisimet.append({"trigger": "device", "domain": "zha", "device_id": x["laite"], "type": ty, "subtype": su, "variables": {"klevra_ieee": x["ieee"]}, "id": x["teko"]} if x.get("laite")
                               else {"trigger": "event", "event_type": "zha_event", "event_data": V.tapahtuma(x["ieee"], x["painike"], x["tapa"]), "id": x["teko"]})
            ehdot.append({"condition": "trigger", "id": x["teko"]})
        else:
            laukaisimet.append({"trigger": "event", "event_type": "zha_event", "event_data": {"device_ieee": x["ieee"], "endpoint_id": x["kanava"], "command": x["komento"]}, "id": x["teko"]})
            ehdot.append({"condition": "trigger", "id": x["teko"]})
    tyypillinen = any(x.get("tyyppi") for x in s["laukaisimet"])
    data = {"saanto": s["tunnus"], "teko": _TEKO_MALLI % (s["laukaisimet"][0]["teko"] if s["laukaisimet"][0]["teko"] in ("aja", *HIMMENNYS) else "vaihto")}
    if s["kohde"] == VALOT:
        data |= {"teko": SAMMUTA, "valot": s["valot"]}
    elif s["kohde"] and s["kohde"].startswith(ALUE + "."):
        data["huone"] = s["kohde"].split(".", 1)[1]        # ei entity_id: Home Assistant etsisi olematonta laitetta
    elif s["kohde"]:
        data["entity_id"] = s["kohde"]
    else:
        data["tilanne"] = s["tilanne"]
    if s.get("palauta"):
        data["palauta"] = True
    if s["sammuu_min"]:
        data |= {"sammuu_min": s["sammuu_min"], "kosteus_jatkaa": s["kosteus_jatkaa"]}
    return {"id": "klevra_" + s["tunnus"], "alias": s["nimi"], "description": "Klevra Home: kytkimen painike. Muuta tai poista Klevra Home -sovelluksessa.",
            "triggers": laukaisimet, "conditions": [{"condition": "or", "conditions": ehdot}] if tyypillinen else [],
            "actions": [{"action": "klevra." + PALVELU, "data": data}], "mode": "queued", "max": 10}


def lue(r):
    """Automaation rivi → sääntö tai None. `muokattu` = Home Assistantissa muutettu niin, ettei sovellus osaa näyttää sitä. Puhdas."""
    if not isinstance(r, dict) or not str(r.get("id") or "").startswith(RIVI_ALKU):
        return None
    pohja = {"tunnus": str(r["id"])[len("klevra_"):], "nimi": str(r.get("alias") or "")[:120], "muokattu": True}
    try:
        l = []
        for x in r.get("triggers") or r.get("trigger") or []:
            if x.get("trigger") == "device":
                p = V.laukaisimesta(x["type"], x["subtype"])
                l.append({"ieee": x["variables"]["klevra_ieee"], "painike": p[0], "tapa": p[1], "laite": x["device_id"], "teko": x["id"]})
            elif x.get("event_type") == "zha_event" and O.NAPPI.fullmatch(str((x.get("variables") or {}).get("klevra_painike"))):
                d = x["event_data"]
                l.append({"ieee": d["device_ieee"], "painike": x["variables"]["klevra_painike"], "tapa": x["variables"]["klevra_tapa"], "laite": None,
                          **{k: d[n] for k, n in (("kanava", "endpoint_id"), ("klusteri", "cluster_id"), ("komento", "command"), ("params", "params"), ("args", "args")) if n in d}, "teko": x["id"]})
            elif x.get("event_type") == "zha_event" and "cluster_id" in x["event_data"]:
                p = V.tunnista(x["event_data"])
                l.append({"ieee": x["event_data"]["device_ieee"], "painike": p[0], "tapa": p[1], "laite": None, "teko": x["id"]})
            elif x.get("event_type") == "zha_event":
                d = x["event_data"]
                l.append({"ieee": d["device_ieee"], "kanava": d["endpoint_id"], "komento": d["command"], "teko": x["id"]})
            else:
                l.append({"entity_id": x["entity_id"], "tyyppi": None, "teko": x["id"]})
        for e in ((r.get("conditions") or [{}])[0].get("conditions") or []):
            for x in e.get("conditions") or []:
                if x.get("attribute") == "event_type":
                    next(y for y in l if y.get("entity_id") == x["entity_id"] and y["teko"] == e["conditions"][0]["id"])["tyyppi"] = x["state"]
        d = r["actions"][0]["data"]
        s = {**pohja, "laukaisimet": l, "kohde": VALOT if "valot" in d else f"{ALUE}.{d['huone']}" if d.get("huone") else d.get("entity_id"), "tilanne": d.get("tilanne"), "sammuu_min": d.get("sammuu_min"), "kosteus_jatkaa": bool(d.get("kosteus_jatkaa")), **({"palauta": True} if d.get("palauta") is True else {}), **({"valot": tarkista_valot(d["valot"])} if "valot" in d else {})}
        odotettu = rivi(s)
        s["muokattu"] = any(r.get(k) != odotettu[k] for k in ("triggers", "conditions", "actions"))
        return s
    except (KeyError, TypeError, AttributeError, IndexError, StopIteration, ValueError, KohdeVirhe):
        return pohja


def sisalto(askeleet, tarkenna=lambda _k, _d: []):
    """Skriptin askeleet → [(palvelu, entiteetti)]. KohdeVirhe, jos yhtäkin askelta ei tunneta tai sen kohdetta ei tiedetä ennen ajoa. Puhdas."""
    ulos = []

    def kohteet(x, dom):
        idt = []
        for k in (x.get("target"), x.get("data"), x.get("data_template"), {"entity_id": x.get("entity_id")}):
            if k is None:
                continue
            if not isinstance(k, dict) or k.get("floor_id") or k.get("label_id") or any(_malli(v) for n in ("entity_id", "device_id", "area_id") for v in (k.get(n) if isinstance(k.get(n), list) else [k.get(n)])):
                raise KohdeVirhe("sisalto_ei_luettavissa")
            idt += [e for e in _kohdelista(k.get("entity_id")) if "." in e or e == "*"] + tarkenna(k, dom)
        return list(dict.fromkeys(idt))

    def kay(x, syvyys):
        if syvyys > 14:
            raise KohdeVirhe("sisalto_ei_luettavissa")
        if isinstance(x, list):
            for y in x:
                kay(y, syvyys + 1)
            return
        if not isinstance(x, dict):
            raise KohdeVirhe("sisalto_ei_luettavissa")
        if x.get("enabled") is False:
            return
        p = x.get("action") if isinstance(x.get("action"), str) else x.get("service")
        if p is not None or "service_template" in x:
            if not isinstance(p, str) or _malli(p) or "." not in p:
                raise KohdeVirhe("sisalto_ei_luettavissa")
            dom, nimi = p.strip().lower().split(".", 1)
            if dom in VIESTIT:
                return
            if dom == "script" and nimi not in PAALLE_POIS:
                if nimi == "reload":
                    raise KohdeVirhe("sisalto_tuntematon", kohde=p)
                ulos.append(("turn_on", f"script.{nimi}"))
                return
            if nimi not in (PAALLE_POIS if dom == "script" else PALVELUT.get(dom, ())):
                raise KohdeVirhe("sisalto_tuntematon", kohde=p)
            idt = kohteet(x, dom)
            if not idt or "*" in idt:
                raise KohdeVirhe("sisalto_ei_luettavissa")
            ulos.extend((nimi, e) for e in idt)
            return
        if isinstance(x.get("scene"), str):
            ulos.append(("turn_on", x["scene"]))
            return
        if x.get("device_id") and x.get("domain") and x.get("type"):
            idt = tarkenna({"entity_id": x.get("entity_id"), "laitetoiminto": True}, str(x["domain"]))
            if x["domain"] not in LAITTEET or x["type"] not in PAALLE_POIS or not idt:
                raise KohdeVirhe("sisalto_tuntematon", kohde=f"{x['domain']}.{x['type']}")
            ulos.extend((x["type"], e) for e in idt)
            return
        haarat = [k for k in _HAARAT if k in x]
        if not haarat and not any(k in x for k in _ODOTUS):
            raise KohdeVirhe("sisalto_tuntematon", kohde=next((str(k)[:40] for k in x if k != "alias"), None))
        for k in haarat:
            kay(x[k], syvyys + 1)

    if not isinstance(askeleet, list) or not askeleet:
        raise KohdeVirhe("sisalto_ei_luettavissa")
    kay(askeleet, 0)
    return ulos


def kuvaus(ohjaukset):
    """[(palvelu, entiteetti)] → [{laji, teko, n}] sovelluksen riviä «Sammuttaa valot ja musiikin» varten. Puhdas."""
    ryhmat = {}
    for p, e in ohjaukset:
        teko = "pois" if p in ("turn_off", "media_stop", "media_pause") else "vaihto" if p in ("toggle", "media_play_pause") else "paalle"
        ryhmat.setdefault((e.split(".", 1)[0], teko), set()).add(e)
    return [{"laji": l, "teko": t, "n": len(s)} for (l, t), s in ryhmat.items()]
