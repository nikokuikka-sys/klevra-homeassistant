"""🌬 Ilmanvaihtokoneen tiedot Valloxin mittarilistasta: tiukalta listalta poimittu yhteenveto (Niko 30.12.2026, vaihe 1: Klevra huomaa ja ilmoittaa).

Puhdas: ei Home Assistantia, ei verkkoa. Syöte on `{mittarin nimi: arvo}` niistä mittareista, jotka `AVAIMET` nimeää. Home Assistantin
vallox-integraatio hakee koneelta KOKO mittarilistan kerran minuutissa, mutta tekee entiteeteiksi vain osan: vikalista ei ole entiteettinä lainkaan.
🔴 Ulos vain `KENTAT`. Mittarilistassa on myös sarjanumero, IP-osoite ja UUID (A_CYC_SERIAL_NUMBER_*, A_CYC_IP_ADDRESS_*, A_CYC_UUID*):
   niitä ei ole listalla `AVAIMET`, joten niitä ei edes lueta.
🔴 Puuttuva tai mahdoton arvo jää pois. Ei nollaa, ei arvausta: CO₂ 0 ppm tarkoittaa, ettei anturia ole, ja se jää pois.
"""
from datetime import date, timedelta

MUOTO = 1
VIKOJA = 32                      # vikalistan paikat koneen muistissa (A_CYC_FAULT_CODE, _2 … _32)
VIAN_PAIVA_0 = date(1990, 4, 8)  # vian päivämäärä on päiviä tästä (vallox_websocket_api 6.1.0, _get_alarm_date)
PAIVA_MIN = date(2010, 1, 1)     # tätä vanhempi päivämäärä on koneen tyhjä tai nollattu kello, ei tieto

LUVUT = {
    "tavoite_koti_c": "A_CYC_HOME_AIR_TEMP_TARGET", "tavoite_poissa_c": "A_CYC_AWAY_AIR_TEMP_TARGET", "tavoite_tehostus_c": "A_CYC_BOOST_AIR_TEMP_TARGET",
    "nopeus_koti": "A_CYC_HOME_SPEED_SETTING", "nopeus_poissa": "A_CYC_AWAY_SPEED_SETTING", "nopeus_tehostus": "A_CYC_BOOST_SPEED_SETTING",
    "co2": "A_CYC_CO2_VALUE", "hyotysuhde": "A_CYC_EXTRACT_EFFICIENCY",
}
# kenttä → (pienin, suurin, desimaalit). Rajojen ulkopuolinen arvo ei ole tieto vaan roskaa, ja se jää pois.
RAJAT = {"tavoite_koti_c": (0, 40, 1), "tavoite_poissa_c": (0, 40, 1), "tavoite_tehostus_c": (0, 40, 1),
         "nopeus_koti": (0, 100, 0), "nopeus_poissa": (0, 100, 0), "nopeus_tehostus": (0, 100, 0),
         "co2": (1, 10000, 0), "hyotysuhde": (0, 100, 0)}
PUHALTIMET = {"tulo": "A_CYC_SUPP_FAN_SPEED", "poisto": "A_CYC_EXTR_FAN_SPEED"}
RPM_MAX = 20000
SUODATIN = ("A_CYC_FILTER_CHANGED_YEAR", "A_CYC_FILTER_CHANGED_MONTH", "A_CYC_FILTER_CHANGED_DAY")
SUODATIN_VALI = "A_CYC_FILTER_CHANGE_INTERVAL"
OHITUS = "A_CYC_BYPASS_LOCKED"
TILA, AJASTIMET = "A_CYC_STATE", (("boost", "A_CYC_BOOST_TIMER"), ("fireplace", "A_CYC_FIREPLACE_TIMER"), ("extra", "A_CYC_EXTRA_TIMER"))
# Samat nimet kuin toiminnossa ilmanvaihto_profiili.
PROFIILIT = {0: "home", 1: "away", 2: "auto"}
KENNO, KENNON_TILAT = "A_CYC_CELL_STATE", {0: "lammon_talteenotto", 1: "kylman_talteenotto", 2: "ohitus", 3: "sulatus"}
VIKOJA_YHT = "A_CYC_TOTAL_FAULT_COUNT"
VIAN_OSAT = ("CODE", "SEVERITY", "FIRST_DATE", "LAST_DATE", "COUNT", "ACTIVITY")
VAKAVUUDET, VIAN_TILAT = {0: "lieva", 1: "vakava"}, {0: "passiivinen", 1: "aktiivinen", 2: "kuitattu"}
# Vikakoodi → laji (vallox_websocket_api 6.1.0, data/constants.py ALARM_MESSAGES, etuliite «alarm_» pois). tests_ha vertaa tätä kirjastoon.
VIKALAJIT = (None, "extract_stop", "supply_stop", "cell_frozen", "temp_sensor1", "temp_sensor2", "temp_sensor3", "temp_sensor4", "temp_sensor5", "filter",
             "optional_temp_sensor", "postheater", "liquid_radiator_freezing", "tor0_duct_sensor", "tor0_STB2", "tor1_duct_sensor", "tor1_STB2", "tor0_STB1",
             "tor1_STB1", "tor0_frost_temp", "tor1_frost_temp", "tor0_frost_coil", "tor1_frost_coil", "supply_too_low", "tor0_communication")


def _vian_avain(osa, n):
    return f"A_CYC_FAULT_{osa}" + ("" if n == 1 else f"_{n}")


#: 🔴 Ainoat mittarit, jotka koneen mittarilistasta luetaan. Ei sarjanumeroa, osoitetta eikä UUID:ta.
AVAIMET = tuple(sorted({*LUVUT.values(), *PUHALTIMET.values(), *SUODATIN, SUODATIN_VALI, OHITUS, TILA, *(a for _, a in AJASTIMET), KENNO, VIKOJA_YHT,
                        *(_vian_avain(o, n) for o in VIAN_OSAT for n in range(1, VIKOJA + 1))}))
#: 🔴 Ainoat kentät, jotka koneesta lähtevät ulos. `laite` ja `vastaa` lisää Home Assistant -kerros.
KENTAT = frozenset({*LUVUT, "suodatin_vaihdettu", "suodatin_vaihto", "ohitus_lukittu", "profiili", "kennon_tila", "viat", "puhaltimet_rpm", "laite", "vastaa"})
VIAN_KENTAT = frozenset({"koodi", "laji", "vakavuus", "tila", "ensin", "viimeksi", "kerrat"})


def _luku(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) < 1e9 else None


def _kokonais(x, pienin, suurin):
    x = _luku(x)
    return int(x) if x is not None and x == int(x) and pienin <= x <= suurin else None


def _paiva(vuosi, kk, paiva):
    try:
        d = date(vuosi, kk, paiva)
    except (TypeError, ValueError):
        return None
    return d if d >= PAIVA_MIN else None


def _suodatin(a):
    """→ (vaihdettu, seuraava vaihto) ISO-päivinä tai None. Vuosi on koneessa kaksinumeroinen (vuodesta 2000)."""
    v, kk, p = (_kokonais(a.get(k), 0, 99) for k in SUODATIN)
    d = _paiva(2000 + v, kk, p) if None not in (v, kk, p) else None
    vali = _kokonais(a.get(SUODATIN_VALI), 1, 3650)
    return (d.isoformat() if d else None), ((d + timedelta(days=vali)).isoformat() if d and vali else None)


def _profiili(a):
    """Sama päättely kuin kirjaston MetricData.profile: käynnissä oleva ajastin voittaa perustilan. Tuntematon → None."""
    for nimi, avain in AJASTIMET:
        if (_luku(a.get(avain)) or 0) > 0:
            return nimi
    return PROFIILIT.get(_kokonais(a.get(TILA), 0, 2))


def _vian_paiva(x):
    n = _kokonais(x, 1, 60000)
    d = VIAN_PAIVA_0 + timedelta(days=n) if n else None
    return d.isoformat() if d and d >= PAIVA_MIN else None


def _viat(a):
    """Vikalista tai None, jos kone ei antanut vikalistaa (eri asia kuin tyhjä lista). Koodi 0 = tyhjä paikka."""
    yht = _kokonais(a.get(VIKOJA_YHT), 0, 1000)
    if yht is None:
        return None
    ulos = []
    for n in range(1, min(yht, VIKOJA) + 1):
        koodi = a.get(_vian_avain("CODE", n))
        if koodi is None:
            break
        koodi = _kokonais(koodi, 1, 999)
        if koodi is None:
            continue
        rivi = {"koodi": koodi, "laji": VIKALAJIT[koodi] if koodi < len(VIKALAJIT) else None,
                "vakavuus": VAKAVUUDET.get(_kokonais(a.get(_vian_avain("SEVERITY", n)), 0, 1)), "tila": VIAN_TILAT.get(_kokonais(a.get(_vian_avain("ACTIVITY", n)), 0, 2)),
                "ensin": _vian_paiva(a.get(_vian_avain("FIRST_DATE", n))), "viimeksi": _vian_paiva(a.get(_vian_avain("LAST_DATE", n))),
                "kerrat": _kokonais(a.get(_vian_avain("COUNT", n)), 1, 65534)}
        ulos.append({k: v for k, v in rivi.items() if v is not None})
    return ulos


def kone(arvot):
    """`{mittari: arvo}` → koneen tiedot. Lukee vain `AVAIMET`, palauttaa vain `KENTAT`. Puuttuva tai mahdoton arvo jää pois."""
    a = {k: arvot.get(k) for k in AVAIMET} if isinstance(arvot, dict) else {}
    u = {}
    for kentta, avain in LUVUT.items():
        pienin, suurin, desimaalit = RAJAT[kentta]
        x = _luku(a.get(avain))
        if x is not None and pienin <= x <= suurin:
            u[kentta] = round(x, desimaalit) if desimaalit else int(round(x))
    u["suodatin_vaihdettu"], u["suodatin_vaihto"] = _suodatin(a)
    lukko = _kokonais(a.get(OHITUS), 0, 1)
    u["ohitus_lukittu"] = None if lukko is None else lukko == 1
    u["profiili"] = _profiili(a)
    u["kennon_tila"] = KENNON_TILAT.get(_kokonais(a.get(KENNO), 0, 3))
    u["viat"] = _viat(a)
    rpm = {nimi: x for nimi, avain in PUHALTIMET.items() if (x := _kokonais(a.get(avain), 0, RPM_MAX)) is not None}
    u["puhaltimet_rpm"] = rpm or None
    return {k: v for k, v in u.items() if v is not None and k in KENTAT}
