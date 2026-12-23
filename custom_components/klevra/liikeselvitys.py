"""🚶 Miksi valo ei syttynyt? (Niko 23.12.2026: «vaatehuoneen liiketunnistin ei toiminut» eikä sovellus kertonut syytä.)

Lähde on Home Assistantin oma ajojälki (trace): se tallentuu myös silloin, kun automaation ehto esti ajon. `last_triggered` ei muutu
silloin, joten pelkkä viimeinen ajo ei kerro esteestä mitään.

Puhdas moduuli: ei Home Assistantia. Vain luku. 🔴 Syytä ei arvata: ilman jälkeä tulos on «ei_lauennut» tai «ei_tietoa».
"""
import re

IKKUNA_S = 10            # liikkeen ja automaation käynnistymisen väli
HIMMEA_PCT = 20          # tätä himmeämpi valo voi näyttää sammuneelta
JATKUU_S = 60            # tunnistin «liikettä»-tilassa näin kauan: uusi liike ei ole enää muutos
JALKIA = 5               # HA säilyttää viisi viimeistä ajoa
POIS_TILAT = ("unavailable", "unknown")
# Kun mikään automaatio ei ajanut, näytetään tärkein este. Aikaväli viimeisenä: yön ja päivän automaatio estävät vuorollaan toisensa.
JARJESTYS = ("jo_kaynnissa", "virhe", "automaatio_pois", "valoisaa_lux", "valoisaa_aurinko", "paikka_suljettu", "ehto", "ei_lauennut", "ei_tietoa", "aika")


def _lista(x):
    return [] if x is None else x if isinstance(x, list) else [x]


def _osa(config, *avaimet):
    for a in avaimet:
        if config.get(a) is not None:
            return _lista(config[a])
    return []


def laukaisee(config, anturi):
    """Käynnistyykö automaatio tämän tunnistimen liikkeestä (tila → on)?"""
    for l in _osa(config, "trigger", "triggers"):
        if not isinstance(l, dict) or (l.get("platform") or l.get("trigger")) != "state" or anturi not in _lista(l.get("entity_id")):
            continue
        if "to" not in l or l["to"] is None or "on" in [str(t) for t in _lista(l["to"])]:
            return True
    return False


def sytytettavat(config):
    """[(entity_id | None = alue tai malli, kirkkaus-% | None)] päälle-askelista, myös sisäkkäisistä."""
    ulos = []

    def kay(askeleet):
        for a in _lista(askeleet):
            if not isinstance(a, dict):
                continue
            palvelu = str(a.get("service") or a.get("action") or "")
            if palvelu.endswith(".turn_on") and not palvelu.startswith(("automation.", "script.", "scene.")):
                pct = (a.get("data") or {}).get("brightness_pct") if isinstance(a.get("data"), dict) else None
                kohde = a.get("target") if isinstance(a.get("target"), dict) else {}
                eid = kohde.get("entity_id") or a.get("entity_id") or (a.get("data") or {}).get("entity_id")
                idt = [e for e in _lista(eid) if re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", str(e))]
                ulos.extend((e, pct) for e in idt)
                if not idt:
                    ulos.append((None, pct))
            for avain in ("then", "else", "sequence", "default", "parallel"):
                kay(a.get(avain))
            for c in _lista(a.get("choose")):
                kay(c.get("sequence") if isinstance(c, dict) else None)

    kay(_osa(config, "action", "actions"))
    return ulos


def _tulokset(jalki, polku):
    return [r.get("result") or {} for r in (jalki.get("trace") or {}).get(polku) or [] if isinstance(r, dict)]


def _este(config, jalki, lukema):
    """Ensimmäinen ehto, joka ei täyttynyt."""
    ehdot = _osa(config, "condition", "conditions")
    for i, e in enumerate(ehdot):
        t = _tulokset(jalki, "condition/%d" % i)
        if not t or t[-1].get("result") is not False:
            continue
        if not isinstance(e, dict):
            return {"koodi": "ehto", "ehto": i}
        laji = e.get("condition")
        if laji == "time":
            return {"koodi": "aika", "alku": str(e.get("after") or "")[:5] or None, "loppu": str(e.get("before") or "")[:5] or None}
        if laji == "sun":
            return {"koodi": "valoisaa_aurinko"}
        teksti = str(e)
        m = re.search(r"states\.(sensor\.[a-z0-9_]+)[\s\S]*?float(?: \| round\(1\))? <=? ([0-9.]+)", teksti)
        if laji == "or" and m:
            tila = lukema(m[1]) or {}
            vanha = _tulokset(jalki, "condition/%d/conditions/1/conditions/0" % i)
            return {"koodi": "valoisaa_lux", "anturi": m[1], "raja": float(m[2]), "lukema_nyt": tila.get("luku"),
                    "vanha": bool(vanha and vanha[-1].get("result") is True)}
        if laji == "state" and "binary_sensor.klevra_paikka_suljettu" in _lista(e.get("entity_id")):
            return {"koodi": "paikka_suljettu"}
        return {"koodi": "ehto", "ehto": i}
    return {"koodi": "ehto", "ehto": None}


def ajo(automaatio, t, lukema):
    """Mitä automaatio teki hetken `t` (epoch s) liikkeestä."""
    c = automaatio["config"]
    osuma = [j for j in automaatio["jaljet"] if j.get("alku") is not None and -2 <= j["alku"] - t <= IKKUNA_S]
    if not osuma:
        if automaatio["tila"] == "off":
            return {"koodi": "automaatio_pois"}
        if automaatio["tila"] != "on":
            return {"koodi": "virhe", "viesti": "automaatio ei ole käytettävissä"}
        ajat = [j["alku"] for j in automaatio["jaljet"] if j.get("alku") is not None]
        # Jälkiä säilyy vain viisi: jos vanhinkin on liikettä uudempi, tästä liikkeestä ei tiedetä.
        return {"koodi": "ei_tietoa" if len(ajat) >= JALKIA and min(ajat) > t else "ei_lauennut"}
    j = osuma[-1]
    tulos = j.get("script_execution")
    if tulos == "failed_conditions":
        return _este(c, j, lukema)
    if tulos in ("failed_single", "failed_max_runs"):
        return {"koodi": "jo_kaynnissa"}
    virhe = j.get("error") or next((r.get("error") for p, rr in (j.get("trace") or {}).items() if p.startswith("action/")
                                    for r in rr if isinstance(r, dict) and r.get("error")), None)
    if virhe:
        return {"koodi": "virhe", "viesti": str(virhe)[:160]}
    return {"koodi": "ajoi"}


def selvita(anturi, automaatiot, liikkeet, tilat, nyt):
    """anturi {id, tila | None, muuttunut epoch}; automaatiot [{entity_id, tunnus, nimi, klevran, tila, viimeksi, config, jaljet}];
    liikkeet = historian liikkeen alut (epoch) tai None, kun historiaa ei saatu; tilat(entity_id) → {tila, muuttunut, luku, nimi} | None."""
    sytyttavat = [a for a in automaatiot if laukaisee(a["config"], anturi["id"]) and sytytettavat(a["config"])]
    paalla = anturi["tila"] == "on"
    ajat = list(liikkeet or [])
    if paalla and anturi.get("muuttunut"):
        ajat.append(anturi["muuttunut"])
    if not ajat:
        ajat = [j["alku"] for a in sytyttavat for j in a["jaljet"] if j.get("alku") is not None]
    t = max(ajat) if ajat else None
    rivit = []
    for a in sytyttavat:
        kohteet = []
        for e, pct in sytytettavat(a["config"]):
            s = tilat(e) if e else None
            kohteet.append({"id": e, "nimi": (s or {}).get("nimi"), "kirkkaus": pct, "tila": s["tila"] if s else ("puuttuu" if e else None),
                            "_muuttunut": (s or {}).get("muuttunut")})
        rivit.append({"id": a["entity_id"], "tunnus": a["tunnus"], "nimi": a["nimi"], "klevran": a["klevran"],
                      "kaytossa": {"on": True, "off": False}.get(a["tila"]), "viimeksi": a["viimeksi"],
                      "tulos": ajo(a, t, tilat) if t is not None else None, "laitteet": kohteet})
    syy = _paasyy(anturi, rivit, t, paalla)
    for r in rivit:
        for k in r["laitteet"]:
            k.pop("_muuttunut")
    return {"anturi": {"id": anturi["id"], "tila": anturi["tila"], "muuttunut": anturi.get("muuttunut"), "paristo": anturi.get("paristo")},
            "viimeisin_liike": t, "historia": liikkeet is not None,
            "jatkuu": bool(paalla and anturi.get("muuttunut") and nyt - anturi["muuttunut"] >= JATKUU_S),
            "syy": syy, "automaatiot": rivit}


def _paasyy(anturi, rivit, t, paalla):
    if anturi["tila"] is None:
        return {"koodi": "anturi_puuttuu"}
    if anturi["tila"] in POIS_TILAT:
        return {"koodi": "anturi_ei_yhteytta"}
    if not rivit:
        return {"koodi": "ei_ohjausta"}
    if t is None:
        return {"koodi": "ei_liiketta"}
    ajoi = [r for r in rivit if r["tulos"]["koodi"] == "ajoi"]
    if ajoi:
        k = [x for r in ajoi for x in r["laitteet"]]
        for koodi, tilat in (("valo_puuttuu", ("puuttuu",)), ("valo_ei_yhteytta", POIS_TILAT)):
            nimet = [x["nimi"] or x["id"] for x in k if x["tila"] in tilat]
            if nimet:
                return {"koodi": koodi, "laitteet": nimet}
        tunnetut = [x for x in k if x["id"]]
        if paalla and tunnetut and all(x["tila"] == "off" for x in tunnetut) and all((x["_muuttunut"] or 0) > t for x in tunnetut):
            return {"koodi": "sammutettu_liikkeen_aikana", "aika": max(x["_muuttunut"] for x in tunnetut)}
        himmeat = [x["kirkkaus"] for x in k if isinstance(x["kirkkaus"], (int, float)) and x["kirkkaus"] <= HIMMEA_PCT]
        if himmeat:
            return {"koodi": "himmea", "kirkkaus": min(himmeat), "laitteet": [x["nimi"] or x["id"] for x in k if x["kirkkaus"] in himmeat and x["id"]]}
        return {"koodi": "sytytti"}
    paras = min(rivit, key=lambda r: JARJESTYS.index(r["tulos"]["koodi"]))
    return {**paras["tulos"], "automaatio": paras["nimi"]}
