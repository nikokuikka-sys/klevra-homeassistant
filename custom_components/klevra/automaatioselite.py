"""Home Assistantin automaation laukaisimet, ehdot ja toiminnot suomenkielisinä lauseina (1.27.0).

Niko 15.12.2026 klo 8.45: «Assistentin automaatiot ei pääse avaamaan ja näkemään mikä automaatio on kyseessä».
Klevra Home näyttää HA:ssa tehdyn automaation luettavana: «Kun Eteisen liike muuttuu tilaan päällä», «Sytytä Eteisen katto».

Puhdas moduuli: ei Home Assistantia. Entiteetin nimi haetaan parametrina annetulla funktiolla (`nimi(entity_id) -> str|None`).
Kattaa sekä vanhan (`platform`, `service`) että uuden (`trigger`, `action`) avainmuodon.
Tuntematon rakenne kerrotaan «Muu: <avain>», ei arvata. Enintään RIVEJA riviä osaa kohden, rivi enintään PITUUS merkkiä.
"""
import re

RIVEJA = 20
PITUUS = 140

TILASANAT = {
    "on": "päällä", "off": "pois", "home": "kotona", "not_home": "poissa", "open": "auki", "closed": "kiinni",
    "opening": "aukeamassa", "closing": "sulkeutumassa", "locked": "lukossa", "unlocked": "auki",
    "playing": "toistaa", "paused": "tauolla", "idle": "valmiina", "unavailable": "ei yhteyttä",
    "unknown": "tuntematon", "heat": "lämmitys", "cool": "jäähdytys", "auto": "automaatti",
    "armed_away": "viritetty (poissa)", "armed_home": "viritetty (kotona)", "disarmed": "purettu", "triggered": "hälyttää",
    "below_horizon": "laskenut", "above_horizon": "noussut",
}
PAIVAT = {"mon": "ma", "tue": "ti", "wed": "ke", "thu": "to", "fri": "pe", "sat": "la", "sun": "su"}
LAITETYYPIT = {
    "turned_on": "kytkeytyy päälle", "turned_off": "kytkeytyy pois", "changed_states": "vaihtaa tilaa",
    "motion": "havaitsee liikettä", "no_motion": "ei havaitse liikettä", "opened": "avautuu", "not_opened": "sulkeutuu",
    "occupied": "havaitsee läsnäolon", "not_occupied": "ei havaitse läsnäoloa",
    "remote_button_short_press": "painike lyhyesti", "remote_button_long_press": "painike pitkään",
    "remote_button_double_press": "painike kahdesti", "is_on": "on päällä", "is_off": "on pois", "toggle": "vaihda",
    "turn_on": "kytke päälle", "turn_off": "kytke pois",
}
# (domain, palvelu) → verbi; domainin oletus alla.
VERBIT = {
    ("light", "turn_on"): "Sytytä", ("light", "turn_off"): "Sammuta", ("light", "toggle"): "Vaihda valo",
    ("switch", "turn_on"): "Kytke päälle", ("switch", "turn_off"): "Kytke pois", ("switch", "toggle"): "Vaihda",
    ("fan", "turn_on"): "Käynnistä", ("fan", "turn_off"): "Pysäytä",
    ("cover", "open_cover"): "Avaa", ("cover", "close_cover"): "Sulje", ("cover", "stop_cover"): "Pysäytä",
    ("lock", "lock"): "Lukitse", ("lock", "unlock"): "Avaa lukko",
    ("scene", "turn_on"): "Aktivoi tilanne", ("script", "turn_on"): "Aja skripti",
    ("media_player", "media_play"): "Toista", ("media_player", "media_pause"): "Tauko",
    ("media_player", "turn_on"): "Käynnistä", ("media_player", "turn_off"): "Sammuta",
    ("media_player", "volume_set"): "Aseta äänenvoimakkuus",
    ("climate", "set_temperature"): "Aseta lämpötila", ("climate", "set_hvac_mode"): "Aseta tila",
    ("climate", "turn_on"): "Käynnistä", ("climate", "turn_off"): "Sammuta",
    ("input_boolean", "turn_on"): "Kytke päälle", ("input_boolean", "turn_off"): "Kytke pois",
    ("homeassistant", "turn_on"): "Kytke päälle", ("homeassistant", "turn_off"): "Kytke pois",
    ("homeassistant", "toggle"): "Vaihda", ("automation", "turn_on"): "Ota käyttöön automaatio",
    ("automation", "turn_off"): "Poista käytöstä automaatio", ("automation", "trigger"): "Aja automaatio",
    ("alarm_control_panel", "alarm_arm_away"): "Viritä hälytin (poissa)",
    ("alarm_control_panel", "alarm_arm_home"): "Viritä hälytin (kotona)",
    ("alarm_control_panel", "alarm_disarm"): "Pura hälytin",
    ("vacuum", "start"): "Käynnistä imuri", ("vacuum", "return_to_base"): "Imuri latausasemaan",
}


def _lista(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _lyhenna(s):
    s = " ".join(str(s).split())
    return s if len(s) <= PITUUS else s[: PITUUS - 1] + "…"


def _nimi(nimi, e):
    try:
        n = nimi(e) if nimi else None
    except Exception:  # noqa: BLE001 — nimihaku ei saa kaataa selitettä
        n = None
    return n or str(e)


def _entiteetit(x, nimi):
    l = [_nimi(nimi, e) for e in _lista(x) if e]
    if not l:
        return "laite"
    return l[0] if len(l) == 1 else ", ".join(l[:-1]) + " tai " + l[-1]


def _kaikki(x, nimi):
    l = [_nimi(nimi, e) for e in _lista(x) if e]
    if not l:
        return ""
    return l[0] if len(l) == 1 else ", ".join(l[:-1]) + " ja " + l[-1]


def _tila(s):
    if isinstance(s, list):
        return " tai ".join(_tila(x) for x in s)
    return TILASANAT.get(str(s), str(s))


def _kesto(v):
    """for/delay: dict, «HH:MM:SS» tai sekunnit → «5 min», «1 h 30 min», «45 s»."""
    if v is None:
        return ""
    s = 0
    if isinstance(v, dict):
        s = (int(v.get("days", 0)) * 86400 + int(v.get("hours", 0)) * 3600
             + int(v.get("minutes", 0)) * 60 + int(float(v.get("seconds", 0))))
    elif isinstance(v, (int, float)):
        s = int(v)
    else:
        osat = str(v).split(":")
        try:
            if len(osat) == 3:
                s = int(osat[0]) * 3600 + int(osat[1]) * 60 + int(float(osat[2]))
            elif len(osat) == 2:
                s = int(osat[0]) * 3600 + int(osat[1]) * 60
            else:
                s = int(float(osat[0]))
        except ValueError:
            return str(v)
    if s <= 0:
        return "0 s"
    h, m, sek = s // 3600, (s % 3600) // 60, s % 60
    osat = ([f"{h} h"] if h else []) + ([f"{m} min"] if m else []) + ([f"{sek} s"] if sek else [])
    return " ".join(osat)


def _klo(v):
    """«06:30:00» → «6.30». Entiteetti (input_datetime) palautetaan sellaisenaan."""
    s = str(v)
    osat = s.split(":")
    if len(osat) >= 2 and osat[0].isdigit() and osat[1].isdigit():
        return f"{int(osat[0])}.{osat[1]}"
    return s


def _siirto(v):
    """sun offset «-00:30:00» / «+01:00:00» / -1800 → «(−30 min)»; nolla → ''."""
    if v in (None, "", 0, "0", "00:00:00"):
        return ""
    s = str(v).strip()
    miinus = s.startswith("-")
    k = _kesto(s.lstrip("+-") if isinstance(v, str) else abs(int(v)))
    if isinstance(v, (int, float)):
        miinus = v < 0
    return f" ({'−' if miinus else '+'}{k})"


def _paivat(l):
    l = [str(x) for x in _lista(l)]
    if not l:
        return ""
    if set(l) == {"mon", "tue", "wed", "thu", "fri"}:
        return "Arkisin"
    if set(l) == {"sat", "sun"}:
        return "Viikonloppuisin"
    if len(set(l)) == 7:
        return "Joka päivä"
    return ", ".join(PAIVAT.get(x, x) for x in l)


def _laji(d, *avaimet):
    for a in avaimet:
        if a in d:
            return str(d.get(a))
    return ""


# ── Laukaisimet ──────────────────────────────────────────────────────────────

def laukaisin(t, nimi=None):
    if not isinstance(t, dict):
        return "Muu: laukaisin"
    p = _laji(t, "trigger", "platform")
    e = t.get("entity_id")
    if p == "state":
        kuka = _entiteetit(e, nimi)
        if t.get("attribute"):
            s = f"Kun {kuka}: {t['attribute']} muuttuu"
        elif "to" in t and t.get("to") is not None:
            s = f"Kun {kuka} muuttuu" + (f" tilasta {_tila(t['from'])}" if t.get("from") is not None else "") + f" tilaan {_tila(t['to'])}"
        elif t.get("from") is not None:
            s = f"Kun {kuka} muuttuu tilasta {_tila(t['from'])}"
        else:
            s = f"Kun {kuka} muuttuu"
        if t.get("for"):
            s += f" (vähintään {_kesto(t['for'])})"
        return s
    if p == "numeric_state":
        kuka = _entiteetit(e, nimi) + (f": {t['attribute']}" if t.get("attribute") else "")
        a, b = t.get("above"), t.get("below")
        if a is not None and b is not None:
            s = f"Kun {kuka} on välillä {a}–{b}"
        elif a is not None:
            s = f"Kun {kuka} nousee yli {a}"
        elif b is not None:
            s = f"Kun {kuka} laskee alle {b}"
        else:
            s = f"Kun {kuka} muuttuu"
        return s + (f" (vähintään {_kesto(t['for'])})" if t.get("for") else "")
    if p == "time":
        ajat = [(_nimi(nimi, x) if str(x).count(".") == 1 and ":" not in str(x) else "klo " + _klo(x)) for x in _lista(t.get("at"))]
        s = ("Ajassa " if ajat and not ajat[0].startswith("klo") else "") + " ja ".join(ajat)
        s = s[0].upper() + s[1:] if s else "Kellonaika"
        paiva = _paivat(t.get("weekday"))
        return f"{paiva} {s[0].lower() + s[1:]}" if paiva else s
    if p == "time_pattern":
        h, m, sek = t.get("hours"), t.get("minutes"), t.get("seconds")
        for arvo, yks in ((m, "minuutin"), (h, "tunnin"), (sek, "sekunnin")):
            if isinstance(arvo, str) and arvo.startswith("/"):
                return f"{arvo[1:]} {yks} välein"
        if m is not None and h is None:
            return "Joka tunti" + (f" minuutilla {m}" if str(m) not in ("0", "00") else " tasalta")
        return "Aikataulun mukaan" + (f" (tunnit {h})" if h is not None else "") + (f" (minuutit {m})" if m is not None else "")
    if p == "sun":
        tapa = "laskee" if t.get("event") == "sunset" else "nousee"
        return f"Kun aurinko {tapa}{_siirto(t.get('offset'))}"
    if p == "device":
        tyyppi = LAITETYYPIT.get(str(t.get("type")), str(t.get("type") or "tapahtuma"))
        kuka = _entiteetit(e, nimi) if e else "Laite"
        if t.get("subtype"):
            tyyppi += f" ({t['subtype']})"
        return f"Kun {kuka}: {tyyppi}" + (f" (vähintään {_kesto(t['for'])})" if t.get("for") else "")
    if p == "event":
        return f"Tapahtuma {t.get('event_type') or ''}".strip()
    if p == "homeassistant":
        return "Kun Home Assistant käynnistyy" if t.get("event") == "start" else "Kun Home Assistant sammuu"
    if p == "zone":
        kuka, alue = _entiteetit(e, nimi), _nimi(nimi, t.get("zone"))
        return f"Kun {kuka} saapuu alueelle {alue}" if t.get("event", "enter") == "enter" else f"Kun {kuka} poistuu alueelta {alue}"
    if p == "template":
        return "Ehto mallista"
    if p == "webhook":
        return "Verkkokutsu (webhook)"
    if p == "mqtt":
        return f"MQTT-viesti {t.get('topic') or ''}".strip()
    if p == "tag":
        return "NFC-tunniste luettu"
    if p == "calendar":
        return "Kalenteritapahtuma " + ("alkaa" if t.get("event") == "start" else "päättyy")
    return f"Muu: {p or next(iter(t), 'laukaisin')}"


# ── Ehdot ───────────────────────────────────────────────────────────────────

def ehto(c, nimi=None):
    if isinstance(c, str):
        return "Ehto mallista"
    if not isinstance(c, dict):
        return "Muu: ehto"
    p = str(c.get("condition") or "")
    e = c.get("entity_id")
    if p == "state":
        s = f"{_kaikki(e, nimi) or 'Laite'} on {_tila(c.get('state'))}"
        return s + (f" (vähintään {_kesto(c['for'])})" if c.get("for") else "")
    if p == "numeric_state":
        kuka = _kaikki(e, nimi) or "Arvo"
        a, b = c.get("above"), c.get("below")
        if a is not None and b is not None:
            return f"{kuka} on välillä {a}–{b}"
        return f"{kuka} on yli {a}" if a is not None else f"{kuka} on alle {b}"
    if p == "time":
        paiva = _paivat(c.get("weekday"))
        a, b = c.get("after"), c.get("before")
        if a and b:
            aika = f"klo {_klo(a)}–{_klo(b)}"
        elif a:
            aika = f"klo {_klo(a)} jälkeen"
        elif b:
            aika = f"ennen klo {_klo(b)}"
        else:
            aika = ""
        s = " ".join(x for x in (paiva, aika) if x)
        return (s[0].upper() + s[1:]) if s else "Aikaehto"
    if p == "sun":
        osat = []
        if c.get("after"):
            osat.append(("auringonlaskun jälkeen" if c["after"] == "sunset" else "auringonnousun jälkeen") + _siirto(c.get("after_offset")))
        if c.get("before"):
            osat.append(("ennen auringonlaskua" if c["before"] == "sunset" else "ennen auringonnousua") + _siirto(c.get("before_offset")))
        s = " ja ".join(osat) or "aurinkoehto"
        return s[0].upper() + s[1:]
    if p == "or" and str(c.get("alias") or "").startswith("Pimeä:"):
        # 🌙 HALLINTA 101: Klevran kirjoittama «pimeä»-ehto (lux/aurinko) luetaan selkokielellä sellaisenaan.
        return str(c["alias"])[:120]
    if p in ("and", "or", "not"):
        sis = [ehto(x, nimi) for x in _lista(c.get("conditions"))]
        etu = {"and": "Kaikki", "or": "Jokin", "not": "Ei"}[p]
        return f"{etu}: " + "; ".join(sis)
    if p == "template":
        return "Ehto mallista"
    if p == "zone":
        return f"{_kaikki(e, nimi) or 'Henkilö'} on alueella {_nimi(nimi, c.get('zone'))}"
    if p == "device":
        tyyppi = LAITETYYPIT.get(str(c.get("type")), str(c.get("type") or "ehto"))
        return f"{_kaikki(e, nimi) or 'Laite'}: {tyyppi}"
    if p == "trigger":
        return f"Laukaisin {c.get('id')}"
    return f"Muu: {p or 'ehto'}"


# ── Toiminnot ───────────────────────────────────────────────────────────────

def _kohteet(a, nimi):
    kohde = a.get("target") or {}
    data = a.get("data") or a.get("data_template") or {}
    e = kohde.get("entity_id") or data.get("entity_id") or a.get("entity_id")
    if e:
        return _kaikki(e, nimi)
    if kohde.get("area_id"):
        return "alue " + ", ".join(str(x) for x in _lista(kohde["area_id"]))
    if kohde.get("device_id"):
        return "laite"
    return ""


def toiminto(a, nimi=None):
    if not isinstance(a, dict):
        return "Muu: toiminto"
    palvelu = a.get("action") or a.get("service")
    if palvelu and isinstance(palvelu, str) and "." in palvelu:
        d, p = palvelu.split(".", 1)
        if d == "light" and p == "turn_off" and ((a.get("target") or {}).get("entity_id") == "all"):
            return "Sammuta kaikki valot"      # 1.46.0 (vanha muoto)
        kohde = _kohteet(a, nimi)
        data = a.get("data") or {}
        if d == "notify" or d == "persistent_notification":
            viesti = str(data.get("message") or "")[:60]
            return "Lähetä ilmoitus" + (f": {viesti}" if viesti else "")
        verbi = VERBIT.get((d, p))
        if verbi is None and d == "script":
            return f"Aja skripti {_nimi(nimi, palvelu)}"
        s = f"{verbi or 'Palvelu ' + palvelu}" + (f" {kohde}" if kohde else "")
        lisat = []
        if "brightness_pct" in data:
            lisat.append(f"kirkkaus {data['brightness_pct']} %")
        if "temperature" in data:
            lisat.append(f"{data['temperature']} °C")
        if "hvac_mode" in data:
            lisat.append(_tila(data["hvac_mode"]))
        if "volume_level" in data:
            lisat.append(f"äänenvoimakkuus {int(float(data['volume_level']) * 100)} %")
        return s + (f" ({', '.join(lisat)})" if lisat else "")
    if "delay" in a:
        return f"Odota {_kesto(a['delay'])}"
    if "wait_for_trigger" in a:
        l = _lista(a["wait_for_trigger"])
        return "Odota: " + (laukaisin(l[0], nimi)[0].lower() + laukaisin(l[0], nimi)[1:] if l else "laukaisinta")
    if "wait_template" in a:
        m = re.fullmatch(r"\{\{ is_state\('([a-z_]+\.[a-z0-9_]+)', 'off'\) \}\}", str(a["wait_template"]))
        if m:
            # ⏳ HALLINTA 101: Klevran odota_tila — odotetaan, kunnes anturi ei havaitse liikettä.
            return f"Odottaa, kunnes {_kaikki(m.group(1), nimi)} ei havaitse liikettä" + (f" (enintään {_kesto(a['timeout'])})" if a.get("timeout") else "")
        return "Odota ehtoa (malli)"
    if "choose" in a:
        n = len(_lista(a["choose"])) + (1 if "default" in a else 0)
        return f"Valinta: {n} vaihtoehtoa"
    if a.get("alias") == "klevra_pida_paalla" and _lista(a.get("then")):
        # 🌅 1.54.1 (#278): Klevran suojaama sammutus «Jätä päälle» -ikkunan laitteelle.
        ajat = [f"{str(c.get('after', ''))[:5]}–{str(c.get('before', ''))[:5]}"
                for e in _lista(a.get("if")) if isinstance(e, dict) for c in _lista(e.get("conditions")) if isinstance(c, dict)]
        return toiminto(_lista(a["then"])[0], nimi) + (f" (ei «Jätä päälle» -aikana {', '.join(ajat)})" if ajat else "")
    if "if" in a:
        n = 1 + (1 if "else" in a else 0)
        return f"Valinta: {n} vaihtoehtoa (jos {'; '.join(ehto(x, nimi) for x in _lista(a['if']))})"
    if "scene" in a:
        return f"Aktivoi tilanne {_nimi(nimi, a['scene'])}"
    if a.get("device_id") and a.get("domain"):
        tyyppi = LAITETYYPIT.get(str(a.get("type")), str(a.get("type") or "toiminto"))
        kuka = _kaikki(a.get("entity_id"), nimi) or "laite"
        return f"Laite {kuka}: {tyyppi}"
    if "condition" in a:
        return "Jatka vain jos: " + ehto(a, nimi)
    if "repeat" in a:
        r = a.get("repeat") or {}
        return f"Toista {r['count']} kertaa" if isinstance(r, dict) and r.get("count") else "Toista"
    if "parallel" in a:
        return f"Rinnakkain: {len(_lista(a['parallel']))} toimintoa"
    if "sequence" in a:
        return f"Sarja: {len(_lista(a['sequence']))} toimintoa"
    if "event" in a:
        return f"Lähetä tapahtuma {a['event']}"
    if "stop" in a:
        return "Lopeta"
    if "variables" in a:
        return "Aseta muuttujat"
    return f"Muu: {next(iter(a), 'toiminto')}"


def _rivit(lista, f, nimi):
    ulos = [_lyhenna(f(x, nimi)) for x in _lista(lista)]
    if len(ulos) > RIVEJA:
        ulos = ulos[: RIVEJA - 1] + [f"… ja {len(ulos) - RIVEJA + 1} muuta"]
    return ulos


def selita(config, nimi=None):
    """{laukaisimet, ehdot, toiminnot}: lauselistat automaation raakakonfiguraatiosta."""
    c = config if isinstance(config, dict) else {}
    return {
        "laukaisimet": _rivit(c.get("triggers", c.get("trigger")), laukaisin, nimi),
        "ehdot": _rivit(c.get("conditions", c.get("condition")), ehto, nimi),
        "toiminnot": _rivit(c.get("actions", c.get("action")), toiminto, nimi),
    }
