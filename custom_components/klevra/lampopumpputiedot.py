"""♨️ Lämpöpumpun tiedot ViCaren ominaisuuslistasta: tiukalta listalta suodatettu yhteenveto ja kahden pumpun vertailu (Niko 30.12.2026).

Puhdas: ei Home Assistantia, ei verkkoa. Syöte on Viessmannin ominaisuuslista (`[{feature, properties, timestamp, …}]`), sama jonka
Home Assistantin ViCare-diagnostiikka ja PyViCaren diagnostiikkavedos antavat.
🔴 Ulos vain alla nimetyt ominaisuudet ja niistä vain luvut, totuusarvot, lyhyet tekstit ja lukutaulukot. Ei `uri`-, `gatewayId`- tai `deviceId`-kenttiä,
   ei sarjanumeroita, asennustunnuksia eikä tokeneita. Tuntematon ominaisuus jää pois.
"""
import re

KK = 13      # kuukausitaulukko: kuluva + 12 edellistä
PIIREJA = 4
VIESTIT = {"viat": "device.messages.errors.raw", "tila": "device.messages.status.raw", "huolto": "device.messages.service.raw", "info": "device.messages.info.raw"}
JAKSOT = ("currentDay", "lastSevenDays", "currentMonth", "lastMonth", "currentYear", "lastYear")
SUMMAT = {"sahko_lammitys": "heating.power.consumption.summary.heating", "sahko_kayttovesi": "heating.power.consumption.summary.dhw", "sahko_jaahdytys": "heating.power.consumption.summary.cooling",
          "vastus_lammitys": "heating.heatingRod.power.consumption.summary.heating", "vastus_kayttovesi": "heating.heatingRod.power.consumption.summary.dhw",
          "lampo_lammitys": "heating.heat.production.summary.heating", "lampo_kayttovesi": "heating.heat.production.summary.dhw"}
SARJAT = {"sahko_yhteensa": "heating.power.consumption.total", "sahko_lammitys": "heating.power.consumption.heating", "sahko_kayttovesi": "heating.power.consumption.dhw",
          "vastus_yhteensa": "heating.heatingRod.power.consumption.total", "vastus_lammitys": "heating.heatingRod.power.consumption.heating", "vastus_kayttovesi": "heating.heatingRod.power.consumption.dhw",
          "lampo_lammitys": "heating.heat.production.heating", "lampo_kayttovesi": "heating.heat.production.dhw"}
# asetus → (ominaisuus, ominaisuuden kenttä). {n} = lämmityspiirin numero.
ASETUKSET = {
    "kayttovesi_tavoite_c": ("heating.dhw.temperature.main", "value"), "kayttovesi_tila": ("heating.dhw.operating.modes.active", "value"),
    "kayttovesi_hystereesi_k": ("heating.dhw.temperature.hysteresis", "value"), "kayttovesi_hystereesi_paalle_k": ("heating.dhw.temperature.hysteresis", "switchOnValue"),
    "kayttovesi_hystereesi_pois_k": ("heating.dhw.temperature.hysteresis", "switchOffValue"), "kayttovesi_hygienia": ("heating.dhw.hygiene", "enabled"),
    "kayttovesi_kierto_tila": ("heating.dhw.pumps.circulation.schedule", "active"), "vastus_sallittu_kayttovedelle": ("heating.configuration.heatingRod.dhw", "useApproved"),
    "vastus_sallittu_lammitykselle": ("heating.configuration.heatingRod.heating", "useApproved"),
}
PIIRIN_ASETUKSET = {
    "kayra_kaltevuus": ("heating.circuits.{n}.heating.curve", "slope"), "kayra_siirtyma": ("heating.circuits.{n}.heating.curve", "shift"),
    "menovesi_min_c": ("heating.circuits.{n}.temperature.levels", "min"), "menovesi_max_c": ("heating.circuits.{n}.temperature.levels", "max"),
    "tila": ("heating.circuits.{n}.operating.modes.active", "value"), "ohjelma": ("heating.circuits.{n}.operating.programs.active", "value"),
    "normaali_c": ("heating.circuits.{n}.operating.programs.normalHeating", "temperature"), "alennettu_c": ("heating.circuits.{n}.operating.programs.reducedHeating", "temperature"),
    "mukavuus_c": ("heating.circuits.{n}.operating.programs.comfortHeating", "temperature"),
    "normaali_vanha_c": ("heating.circuits.{n}.operating.programs.normal", "temperature"), "alennettu_vanha_c": ("heating.circuits.{n}.operating.programs.reduced", "temperature"),
    "kesakatkaisu_c": ("heating.circuits.{n}.configuration.summerEco.absolute", "threshold"),
}
TILAT = {
    "kompressori_kay": ("heating.compressors.0", "active"), "kompressori_vaihe": ("heating.compressors.0", "phase"), "vastus_paalla": ("heating.heatingRod", "active"),
    "lisalammon_tila": ("heating.secondaryHeatGenerator.state", "value"), "lisalammon_status": ("heating.secondaryHeatGenerator.status", "value"),
    "piirin_tila_nyt": ("heating.secondaryCircuit.operation.state", "currentValue"), "piirin_tila_tavoite": ("heating.secondaryCircuit.operation.state", "targetValue"),
    "sulatus": ("heating.outdoor.defrosting", "active"), "lukko_ulkoinen": ("device.lock.external", "active"), "lukko_hairio": ("device.lock.malfunction", "active"),
    "lukko_lammitys": ("heating.external.lock", "active"),
}
MITTARIT = {
    "kompressori_h": ("heating.compressors.0.statistics", "hours"), "kompressori_kaynnistyksia": ("heating.compressors.0.statistics", "starts"),
    "vastus_h": ("heating.heatingRod.statistics", "hours"), "vastus_kaynnistyksia": ("heating.heatingRod.statistics", "starts"),
    "vastus_taso1": ("heating.heatingRod.runtime", "levelOne"), "vastus_taso2": ("heating.heatingRod.runtime", "levelTwo"),
    "hyotysuhde_yhteensa": ("heating.spf.total", "value"), "hyotysuhde_lammitys": ("heating.spf.heating", "value"), "hyotysuhde_kayttovesi": ("heating.spf.dhw", "value"),
    "scop_yhteensa": ("heating.scop.total", "value"), "scop_lammitys": ("heating.scop.heating", "value"), "scop_kayttovesi": ("heating.scop.dhw", "value"),
    "ulko_c": ("heating.sensors.temperature.outside", "value"), "paluu_c": ("heating.sensors.temperature.return", "value"),
    "menovesi_c": ("heating.secondaryCircuit.sensors.temperature.supply", "value"), "kayttovesi_c": ("heating.dhw.sensors.temperature.dhwCylinder", "value"),
    "virtaus": ("heating.sensors.volumetricFlow.allengra", "value"), "paine_bar": ("heating.sensors.pressure.supply", "value"),
    "sahkoteho_nyt_kw": ("heating.power.consumption.current", "value"), "lampoteho_nyt_kw": ("heating.heat.production.current", "value"),
    "hoyrystin_c": ("heating.evaporators.0.sensors.temperature.liquid", "value"), "kompressori_lahto_c": ("heating.compressors.0.sensors.temperature.outlet", "value"),
    "kompressori_nopeus": ("heating.compressors.0.speed.current", "value"), "puhallin_pros": ("heating.primaryCircuit.fans.0.current", "value"),
    "ulkoyksikon_tulo_c": ("heating.primaryCircuit.sensors.temperature.supply", "value"), "piirin_menovesi_c": ("heating.circuits.0.sensors.temperature.supply", "value"),
}
# Uskottavuusrajat vikapäättelyyn (koti B 30.12.2026: höyrystimen anturi 89,7 °C, kun ulkona 0 °C).
HOYRYSTIN_YLI_ULKO_C = 40
LASKURI_VANHA_H = 36
# Käsikäyttö ja hätäkäyttö: ominaisuuden nimeä ei tunneta varmasti, joten mukaan otetaan vain nimeltään tällaiset ja niistä vain totuusarvot ja lyhyet tilat.
KASIKAYTTO = re.compile(r"(?i)(manual|emergency)")
TURVALLINEN_NIMI = re.compile(r"^[A-Za-z0-9.]{1,80}$")
KOODI = re.compile(r"^[A-Za-z]\.?\d{1,5}$")
AIKA = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")


def _luku(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) < 1e9 else None


def _arvo(x):
    """Vain luku, totuusarvo tai lyhyt tunnisteen kaltainen teksti. Pitkä numerosarja (tunniste) ei kelpaa."""
    if isinstance(x, bool):
        return x
    if _luku(x) is not None:
        return round(x, 3)
    if isinstance(x, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_/ -]{0,39}", x):
        return x
    return None


def _kartta(ominaisuudet):
    return {x["feature"]: x for x in ominaisuudet or [] if isinstance(x, dict) and isinstance(x.get("feature"), str) and isinstance(x.get("properties"), dict)}


def _kentta(k, ominaisuus, kentta):
    p = (k.get(ominaisuus) or {}).get("properties", {}).get(kentta)
    return _arvo(p.get("value")) if isinstance(p, dict) else None


def _aika(x):
    return x[:19] + "Z" if isinstance(x, str) and AIKA.match(x) else None


def _kuukaudet(lukuhetki, n):
    """Taulukon kuukausien nimet: paikka 0 = lukuhetken kuukausi, siitä taaksepäin. → ['2026-12', '2026-11', …] tai None."""
    if not lukuhetki:
        return None
    v, kk = int(lukuhetki[:4]), int(lukuhetki[5:7])
    ulos = []
    for _ in range(n):
        ulos.append(f"{v:04d}-{kk:02d}")
        kk -= 1
        if kk == 0:
            v, kk = v - 1, 12
    return ulos


def yhteenveto(ominaisuudet, malli=None):
    """Ominaisuuslista → yhteenveto. Puuttuva tieto jää pois (ei nollaa, ei arvausta)."""
    k = _kartta(ominaisuudet)
    u = {"muoto": 1}
    if isinstance(malli, str) and re.fullmatch(r"[A-Za-z0-9_ -]{1,40}", malli):
        u["malli"] = malli
    viestit = {}
    for laji, f in VIESTIT.items():
        rivit = (k.get(f) or {}).get("properties", {}).get("entries", {})
        rivit = rivit.get("value") if isinstance(rivit, dict) else None
        if not isinstance(rivit, list):
            continue                      # ominaisuutta ei ole: eri asia kuin tyhjä lista
        ulos = []
        for r in rivit[:50]:
            koodi = r.get("errorCode") if isinstance(r, dict) else None
            if not isinstance(koodi, str) or not KOODI.match(koodi):
                continue
            ulos.append({"koodi": koodi, "aika": _aika(r.get("timestamp")), **({"tarkeys": r["priority"]} if _arvo(r.get("priority")) else {}),
                         **({"paalla": r["active"]} if isinstance(r.get("active"), bool) else {})})
        viestit[laji] = ulos
    u["viestit"] = viestit
    summat = {}
    for nimi, f in SUMMAT.items():
        rivi = {j: _kentta(k, f, j) for j in JAKSOT}
        rivi = {a: b for a, b in rivi.items() if _luku(b) is not None}
        if rivi:
            summat[nimi] = {**rivi, "paivitetty": _aika((k.get(f) or {}).get("timestamp"))}
    u["summat_kwh"] = summat
    sarjat = {}
    for nimi, f in SARJAT.items():
        p = (k.get(f) or {}).get("properties", {})
        rivi = {}
        for jakso, n in (("day", 8), ("month", KK), ("year", 3)):
            a = p.get(jakso, {}).get("value") if isinstance(p.get(jakso), dict) else None
            if isinstance(a, list) and a and all(_luku(x) is not None for x in a):
                rivi[jakso] = [round(x, 1) for x in a[:n]]
                luettu = p.get(jakso + "ValueReadAt", {})
                rivi[jakso + "_luettu"] = _aika(luettu.get("value") if isinstance(luettu, dict) else None)
        if rivi:
            sarjat[nimi] = rivi
    u["sarjat_kwh"] = sarjat
    u["mittarit"] = {a: v for a, (f, kn) in MITTARIT.items() if (v := _kentta(k, f, kn)) is not None}
    u["tilat"] = {a: v for a, (f, kn) in TILAT.items() if (v := _kentta(k, f, kn)) is not None}
    u["asetukset"] = {a: v for a, (f, kn) in ASETUKSET.items() if (v := _kentta(k, f, kn)) is not None}
    piirit = {}
    for n in range(PIIREJA):
        rivi = {a: v for a, (f, kn) in PIIRIN_ASETUKSET.items() if (v := _kentta(k, f.format(n=n), kn)) is not None}
        if rivi:
            piirit[str(n)] = rivi
    u["piirit"] = piirit
    kasi = {}
    for f in sorted(k):
        if KASIKAYTTO.search(f) and TURVALLINEN_NIMI.match(f):
            rivi = {a: v for a, p in k[f]["properties"].items() if TURVALLINEN_NIMI.match(str(a)) and isinstance(p, dict) and isinstance((v := _arvo(p.get("value"))), (bool, str))}
            if rivi:
                kasi[f] = rivi
    u["kasikaytto"] = kasi
    ajat = [x.get("timestamp") for x in k.values() if _aika(x.get("timestamp"))]
    u["luettu"] = _aika(max(ajat)) if ajat else None
    return u


def _tunnit(a, b):
    """Kahden ISO-ajan ero tunteina tai None."""
    from datetime import datetime
    try:
        return (datetime.strptime(b, "%Y-%m-%dT%H:%M:%SZ") - datetime.strptime(a, "%Y-%m-%dT%H:%M:%SZ")).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


def sahko(y):
    """Sähkö jaksoittain: {jakso: {pumppu_kwh, vastus_kwh, kompressori_kwh, vastuksen_osuus_pros, lampo_kwh, hyotysuhde, ristiriita}}.
    🔴 Pumpun laskuri (`heating.power.consumption.summary.*`) SISÄLTÄÄ vastuksen (kodit B ja C 30.12.2026: vain näin laskettu hyötysuhde täsmää pumpun
       omaan vuosihyötysuhteeseen). Vastusta EI lisätä pumpun lukuun. Kompressorin osuus = pumppu − vastus.
    🔴 Laskurit voivat olla eri-ikäisiä: jos vastus on suurempi kuin pumpun laskuri, pumpun laskuri on jäänyt jälkeen (`ristiriita`), eikä osuutta tai
       hyötysuhdetta silloin lasketa. Puuttuva osa → kenttä puuttuu, ei nollaa."""
    s, ulos = y.get("summat_kwh", {}), {}
    for j in JAKSOT:
        pumppu = [s.get(n, {}).get(j) for n in ("sahko_lammitys", "sahko_kayttovesi")]
        vastus = [s.get(n, {}).get(j) for n in ("vastus_lammitys", "vastus_kayttovesi")]
        lampo = [s.get(n, {}).get(j) for n in ("lampo_lammitys", "lampo_kayttovesi")]
        r = {}
        if all(x is not None for x in pumppu):
            r["pumppu_kwh"] = round(sum(pumppu), 1)
        if all(x is not None for x in vastus):
            r.update(vastus_kwh=round(sum(vastus), 1), vastus_lammitys_kwh=vastus[0], vastus_kayttovesi_kwh=vastus[1])
        if all(x is not None for x in lampo):
            r["lampo_kwh"] = round(sum(lampo), 1)
        if "pumppu_kwh" in r and "vastus_kwh" in r:
            if r["vastus_kwh"] > r["pumppu_kwh"] + 0.5:
                r["ristiriita"] = True
            elif r["pumppu_kwh"] > 0:
                r["kompressori_kwh"] = round(r["pumppu_kwh"] - r["vastus_kwh"], 1)
                r["vastuksen_osuus_pros"] = round(100 * r["vastus_kwh"] / r["pumppu_kwh"], 1)
        if r.get("pumppu_kwh") and "lampo_kwh" in r and not r.get("ristiriita"):
            r["hyotysuhde"] = round(r["lampo_kwh"] / r["pumppu_kwh"], 2)
        if r:
            ulos[j] = r
    return ulos


def vastuksen_osuus(y):
    """Jaksot, joilta vastuksen osuus on laskettavissa: {jakso: {vastus_kwh, pumppu_kwh, osuus_pros, …}}."""
    return {j: {**r, "osuus_pros": r["vastuksen_osuus_pros"]} for j, r in sahko(y).items() if "vastuksen_osuus_pros" in r}


def vika(y):
    """Vikapäättely yhteenvedosta: {tila: 'vastuksella' | 'hairio' | None, paatelty: True, merkit: [...], laskurit_vanhat: bool}.
    Pumppu ei anna vikalistaa eikä «manuaalinen käyttö» -kohtaa (kodit B ja C), joten tila päätellään. Yksi merkki ei riitä tilaan «vastuksella»."""
    m, t, s = y.get("mittarit", {}), y.get("tilat", {}), y.get("summat_kwh", {})
    merkit = []
    if t.get("lukko_hairio") is True:
        merkit.append("hairiolukko")
    if y.get("viestit", {}).get("viat"):
        merkit.append("vikalistalla_vikoja")
    if t.get("kompressori_kay") is False and m.get("kompressori_nopeus") in (0, None) and m.get("puhallin_pros") == 0:
        merkit.append("ulkoyksikko_ei_kay")
    if t.get("piirin_tila_nyt") == "off" and (m.get("lampoteho_nyt_kw") or 0) > 0.3:
        merkit.append("lampoa_ilman_kylmapiiria")
    if isinstance(m.get("hoyrystin_c"), (int, float)) and isinstance(m.get("ulko_c"), (int, float)) and m["hoyrystin_c"] - m["ulko_c"] > HOYRYSTIN_YLI_ULKO_C:
        merkit.append("hoyrystimen_anturi_epauskottava")
    v7 = [s.get(n, {}).get("lastSevenDays") for n in ("vastus_lammitys", "vastus_kayttovesi")]
    l7 = [s.get(n, {}).get("lastSevenDays") for n in ("lampo_lammitys", "lampo_kayttovesi")]
    if all(x is not None for x in v7 + l7) and sum(l7) > 20 and sum(v7) >= 0.95 * sum(l7):
        merkit.append("kaikki_lampo_vastuksesta_7vrk")
    lammittaa = "lampoa_ilman_kylmapiiria" in merkit or "kaikki_lampo_vastuksesta_7vrk" in merkit
    tila = "vastuksella" if lammittaa and ("ulkoyksikko_ei_kay" in merkit or "hairiolukko" in merkit) else ("hairio" if "hairiolukko" in merkit or "hoyrystimen_anturi_epauskottava" in merkit else None)
    luettu = [v.get("day_luettu") or v.get("month_luettu") for v in y.get("sarjat_kwh", {}).values() if v.get("month_luettu")]
    ika = _tunnit(min(luettu), y.get("luettu")) if luettu and y.get("luettu") else None
    return {"tila": tila, "paatelty": True, "merkit": merkit, "laskurit_vanhat": bool(ika is not None and ika > LASKURI_VANHA_H), "laskurit_ika_h": None if ika is None else round(ika)}


def kuukausitaulukko(y):
    """[{kk, sahko_yhteensa, sahko_lammitys, sahko_kayttovesi, lampo_…, vastus_…}] uusimmasta vanhimpaan. Kuukauden nimi lukuhetkestä; ilman sitä None."""
    sarjat = y.get("sarjat_kwh", {})
    pituus = max([len(v.get("month", [])) for v in sarjat.values()] or [0])
    luettu = next((v.get("month_luettu") for v in sarjat.values() if v.get("month_luettu")), None) or y.get("luettu")
    nimet = _kuukaudet(luettu, pituus) or [None] * pituus
    return [{"kk": nimet[i], **{n: v["month"][i] for n, v in sarjat.items() if len(v.get("month", [])) > i}} for i in range(pituus)]


def vertaa(a, b):
    """Kaksi yhteenvetoa → {kuukaudet, vastus, asetuserot, mittarit, viestit}. Ei nimeä syytä: ero ei todista sitä."""
    ta, tb = {r["kk"]: r for r in kuukausitaulukko(a)}, {r["kk"]: r for r in kuukausitaulukko(b)}
    yhteiset = [kk for kk in ta if kk is not None and kk in tb]
    kuukaudet = [{"kk": kk, "a": {n: v for n, v in ta[kk].items() if n != "kk"}, "b": {n: v for n, v in tb[kk].items() if n != "kk"}} for kk in yhteiset]
    erot = []

    def ero(nimi, x, y):
        if x != y and not (x is None and y is None):
            erot.append({"asetus": nimi, "a": x, "b": y})
    for n in ASETUKSET:
        ero(n, a.get("asetukset", {}).get(n), b.get("asetukset", {}).get(n))
    for p in sorted(set(a.get("piirit", {})) | set(b.get("piirit", {}))):
        for n in PIIRIN_ASETUKSET:
            ero(f"piiri {p}: {n}", a.get("piirit", {}).get(p, {}).get(n), b.get("piirit", {}).get(p, {}).get(n))
    for n in TILAT:
        ero(f"tila: {n}", a.get("tilat", {}).get(n), b.get("tilat", {}).get(n))
    for f in sorted(set(a.get("kasikaytto", {})) | set(b.get("kasikaytto", {}))):
        ero(f"käsikäyttö: {f}", a.get("kasikaytto", {}).get(f), b.get("kasikaytto", {}).get(f))
    mittarit = {n: {"a": a.get("mittarit", {}).get(n), "b": b.get("mittarit", {}).get(n)} for n in MITTARIT if n in a.get("mittarit", {}) or n in b.get("mittarit", {})}
    for x, y in ((a, "a"), (b, "b")):
        m = x.get("mittarit", {})
        if m.get("kompressori_h") and m.get("vastus_h") is not None:
            mittarit.setdefault("vastus_h_osuus_pros", {})[y] = round(100 * m["vastus_h"] / (m["vastus_h"] + m["kompressori_h"]), 1)
        if m.get("kompressori_h") and m.get("kompressori_kaynnistyksia"):
            mittarit.setdefault("kompressori_h_per_kaynnistys", {})[y] = round(m["kompressori_h"] / m["kompressori_kaynnistyksia"], 2)
    return {"kuukaudet": kuukaudet, "sahko": {"a": sahko(a), "b": sahko(b)}, "vika": {"a": vika(a), "b": vika(b)}, "asetuserot": erot, "mittarit": mittarit,
            "viestit": {"a": a.get("viestit", {}), "b": b.get("viestit", {})}, "luettu": {"a": a.get("luettu"), "b": b.get("luettu")}}
