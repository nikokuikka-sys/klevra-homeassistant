"""🌡️ Huonetermostaatin simulaatio: sama keksitty esimerkkitalo ja sama lämpömalli kuin suunnitelman simulaatiossa (laskuhelposti, haara
`claude/huonelampo-0101`, `tyokalut/huonelampo-simu/simu.mjs`), mutta päättäjänä on LISÄOSAN OIKEA KOODI: `huonetermostaatti_ha.py` ajetaan minuutin
välein tynkä-Home Assistantia vasten (sama tynkä kuin `tests/test_huonetermostaatti.py`). Rele, sen oma `auto_on`-ajastin ja toimilaitteen 3 minuutin liike
on mallinnettu. Sää ja pörssihinnat: Helsinki 1.–30.12.2026, mittarit 27 vuorokaudelta (3 ensimmäistä asettumiseen).

Mitattavat: makuuhuoneiden ylilämpö, laatan pinta, pumpun vähimmäisvirtaus, releen kytkennät vuorokaudessa ja mitä katkoissa tapahtuu.
Talo on keksitty. Tulos kertoo tapojen järjestyksen ja sen, pitävätkö suojat, ei euroja.

Aja: python3 tests/simu/huonetermostaatti_simu.py [tulos.json]
"""
import asyncio
import json
import math
import pathlib
import sys

TASSA = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(TASSA.parent))
import test_huonetermostaatti as TH  # noqa: E402  tynkä-Home Assistant ja lisäosan oikea koodi

DATA = json.loads((TASSA / "saa-hinta-2026-12.json").read_text(encoding="utf-8"))["tunnit"]
CP, DT = 4186, 60
H_LATTIA = 10.8
R_PINTA = {"laatta": 0.015, "korkki": 0.07}
LIIKE_S = 180                  # lämpötoimilaite liikkuu päästä päähän noin 3 minuutissa
ASETTUMINEN_S = 3 * 24 * 3600
TALO = {
    "huoneet": [
        {"nimi": "Olohuone+keittiö", "ala": 36, "pinta": "laatta", "ua": 52, "virta": 0.30, "kuorma": (150, 450), "tavoite": 21, "rele": False, "kaytto": "olohuone"},
        {"nimi": "Eteinen+käytävä", "ala": 12, "pinta": "laatta", "ua": 16, "virta": 0.10, "kuorma": (30, 60), "tavoite": 21, "rele": False, "kaytto": "kaytava"},
        {"nimi": "Märkätilat", "ala": 14, "pinta": "laatta", "ua": 16, "virta": 0.16, "kuorma": (40, 120), "tavoite": 22, "rele": False, "kaytto": "markatila"},
        {"nimi": "Makuuhuone 1", "ala": 13, "pinta": "korkki", "ua": 11, "virta": 0.15, "kuorma": (190, 40), "tavoite": 21, "rele": True, "kaytto": "makuuhuone"},
        {"nimi": "Makuuhuone 2", "ala": 11, "pinta": "korkki", "ua": 10, "virta": 0.12, "kuorma": (110, 40), "tavoite": 21, "rele": True, "kaytto": "makuuhuone"},
        {"nimi": "Makuuhuone 3", "ala": 10, "pinta": "korkki", "ua": 9, "virta": 0.12, "kuorma": (110, 80), "tavoite": 21, "rele": True, "kaytto": "makuuhuone"},
        {"nimi": "Vaatehuone", "ala": 4, "pinta": "korkki", "ua": 4, "virta": 0.05, "kuorma": (10, 10), "tavoite": 21, "rele": False, "kaytto": "muu"},
    ],
    "virtaus_lh": 1400, "virta_min": 0.70, "vesi_l": 110, "teho_min_kw": 2.2, "teho_max_kw": 9, "kayra": 0.42, "kayra_pohja": 23,
    "huoneiden_valinen_wk": 14, "kv_kwh_vrk": 6.5, "kv_havio_w": 80, "kv_tavoite": 57, "kv_hystereesi": 6, "kv_litraa": 190,
}


def osto(spot):
    return (spot + 0.5) * 1.255 + 2.827 + 5.2


def cop(tu, tv):
    return max(1.6, min(6, 0.45 * (tv + 3 + 273.15) / max(12, tv + 3 - (tu - 6))))


def tasapainota(talo):
    tarve = [max(0.25 * h["virta"], (h["ua"] * 19 - (h["kuorma"][0] * 9 + h["kuorma"][1] * 15) / 24) / 1000) for h in talo["huoneet"]]
    return [x / sum(tarve) for x in tarve]


async def aja(talo, tapa, tunteja=None):
    """Yksi ajo. `tapa`: {nimi, ohjaus?: bool, tasapainotettu?: bool, piireja?: int, ha_alhaalla?: [(alku_h, loppu_h)], anturi_hiljaa?: (huone, alku_h, loppu_h),
    pumppu_vika?: (alku_h, loppu_h), rele_viive_s?: int}."""
    H, n = talo["huoneet"], len(talo["huoneet"])
    ala_yht = sum(h["ala"] for h in H)
    virrat = tasapainota(talo) if tapa.get("tasapainotettu") else [h["virta"] for h in H]
    m_kok = talo["virtaus_lh"] / 3600
    ta, ts = [float(h["tavoite"]) for h in H], [h["tavoite"] + 1.5 for h in H]
    tw, kay, vaihto, sulatus_kertyma, sulatus = 28.0, False, -1e9, 0, 0
    tkv, kv_lataa = 55.0, False
    vent = [1.0] * n
    # ── koti: lisäosan oikea hallinta tynkä-Home Assistantissa ──
    TH.VARASTOT.clear()
    TH.KELLO[0] = TH.T0
    hass = TH.Hass()
    o = TH.H.HuonetermostaattiHallinta(hass)
    await o.lataa()
    releet = {}
    rele_asetus = {**TH.NC, "auto_on_delay": tapa.get("rele_viive_s", 2400)}
    if tapa.get("ohjaus"):
        assert (await o.aseta({"talo": {"piireja": tapa.get("piireja", n), "kaytossa": True}}))["ok"]
        for i, h in enumerate(H):
            hass.huone(h["nimi"], lattia="vinyylikorkki" if h["pinta"] == "korkki" else "laatta", kaytto=h["kaytto"], tavoite_c=float(h["tavoite"]))
            hass.lampo(f"sensor.h{i}", ta[i])
            if not h["rele"]:
                continue
            hass.rele(f"switch.h{i}", rele_asetus)
            r = await o.aseta({"huone": h["nimi"], "rele": f"switch.h{i}", "anturi": f"sensor.h{i}", "toimilaji": "nc", "pilvitermostaatti_poistettu": True, "kaytossa": True, "hyvaksyn": True})
            assert r["ok"], r
            releet[i] = {"pois_alku": None}
    m = {"kwh": 0.0, "eur": 0.0, "kylma22": 0.0, "pinta_summa": 0.0, "valvottu": 0.0, "kuuma": 0.0, "kuuma_n": 0.0, "kytkentoja": 0, "rikkomus_min": 0.0, "virta_min": 1.0, "kaynnistyksia": 0,
         "askelia": 0, "ta_ka": [0.0] * n, "ta_max": [-99.0] * n, "suljettu_h": [0.0] * n, "pisin_sulku_min": 0.0, "kiinni_max": 0, "katko_pisin_sulku_min": 0.0, "kv_alle55_h": 0.0}
    ed_auki, sulku_alku = [True] * n, [None] * n
    for s in range(0, (tunteja or len(DATA)) * 3600, DT):
        tunti = s // 3600
        klo, tu, spot, mittaa = tunti % 24, DATA[tunti]["to"], DATA[tunti]["spot"], s >= ASETTUMINEN_S
        yo = klo >= 22 or klo < 7
        pinta = [ta[i] + (ts[i] - ta[i]) / (1 + R_PINTA[h["pinta"]] * H_LATTIA) for i, h in enumerate(H)]
        # ── ohjaus: anturit ja pumpun tila kotiin, lisäosan kierros, releen oma ajastin ──
        auki = [True] * n
        if tapa.get("ohjaus"):
            TH.KELLO[0] = TH.T0 + s
            hiljaa = tapa.get("anturi_hiljaa")
            for i in range(n):
                if not (hiljaa and hiljaa[0] == i and hiljaa[1] * 3600 <= s < hiljaa[2] * 3600):
                    hass.lampo(f"sensor.h{i}", round(ta[i], 2))
            vika = tapa.get("pumppu_vika")
            hass.pumput = {"pumput": [{"tilat": {"sulatus": sulatus > 0, "lukko_hairio": bool(vika and vika[0] * 3600 <= s < vika[1] * 3600)}, "mittarit": {"ulko_c": tu}, "ika_s": 60, "vanha": False}]}
            katko = any(a * 3600 <= s < b * 3600 for a, b in tapa.get("ha_alhaalla", ()))
            if not katko:
                await o.aja()
            for i, r in releet.items():
                paalla = hass.on(f"switch.h{i}")
                if paalla:
                    r["pois_alku"] = None
                elif r["pois_alku"] is None:
                    r["pois_alku"] = s
                elif s - r["pois_alku"] >= rele_asetus["auto_on_delay"]:        # releen oma auto_on: avaa ilman Home Assistantia
                    hass.tilat[f"switch.h{i}"] = TH.Tila("on")
                    r["pois_alku"], paalla = None, True
                auki[i] = paalla
                if mittaa and katko and not paalla:
                    m["katko_pisin_sulku_min"] = max(m["katko_pisin_sulku_min"], (s - r["pois_alku"]) / 60 + 1)
        for i in range(n):
            if auki[i] != ed_auki[i]:
                ed_auki[i] = auki[i]
                if mittaa:
                    m["kytkentoja"] += 1
                sulku_alku[i] = None if auki[i] else s
            if not auki[i] and sulku_alku[i] is not None and mittaa:
                m["pisin_sulku_min"] = max(m["pisin_sulku_min"], (s - sulku_alku[i]) / 60 + 1)
            vent[i] = max(0.0, min(1.0, vent[i] + (1 if auki[i] else -1) * DT / LIIKE_S))
        osuus = sum(x * vent[i] for i, x in enumerate(virrat)) / sum(virrat)
        tavoite_meno = max(20, min(40, talo["kayra_pohja"] + talo["kayra"] * (20 - tu)))
        # ── käyttövesi ──
        kv_ala = talo["kv_tavoite"] - talo["kv_hystereesi"]
        if not kv_lataa and tkv < kv_ala:
            kv_lataa = True
        if kv_lataa and tkv >= talo["kv_tavoite"]:
            kv_lataa = False
        kv_c = talo["kv_litraa"] * CP
        kulutus_w = talo["kv_kwh_vrk"] * 1000 / 3 if klo in (7, 20, 21) else 0
        tkv -= (kulutus_w + talo["kv_havio_w"]) * DT / kv_c
        # ── kompressori ──
        q_pumppu, sahko = 0.0, 0.0
        if kv_lataa:
            tkv += 6000 * DT / kv_c
            sahko = 6000 / cop(tu, tkv + 4)
            if not kay:
                kay, vaihto = True, s
                if mittaa:
                    m["kaynnistyksia"] += 1
        else:
            if not kay and tw < tavoite_meno - 2 and s - vaihto >= 600:
                kay, vaihto = True, s
                if mittaa:
                    m["kaynnistyksia"] += 1
            elif kay and tw > tavoite_meno + 2 and s - vaihto >= 600:
                kay, vaihto = False, s
            if kay:
                if sulatus > 0:
                    q_pumppu, sahko = -3000.0, 900.0
                    sulatus -= DT
                else:
                    q_pumppu = max(talo["teho_min_kw"] * 1000, min(talo["teho_max_kw"] * 1000, 1500 * (tavoite_meno - tw) + 2500))
                    sahko = q_pumppu / cop(tu, tw)
                    if -8 < tu < 4:
                        sulatus_kertyma += DT
                        if sulatus_kertyma >= 55 * 60:
                            sulatus_kertyma, sulatus = 0, 4 * 60
                if mittaa and osuus < talo["virta_min"] - 1e-9:
                    m["rikkomus_min"] += DT / 60
        sahko += 45
        # ── huoneet ──
        keski = sum(ta[i] * H[i]["ala"] for i in range(n)) / ala_yht
        q_vesi_yht = 0.0
        for i, h in enumerate(H):
            lisa = vent[i] * virrat[i] * (1 + 0.5 * (1 - osuus) / max(osuus, 0.2)) if vent[i] > 0 else 0
            mi = m_kok * lisa
            eps = 1 - math.exp(-(6 * h["ala"]) / (mi * CP)) if mi > 0 else 0
            q_vesi = 0 if kv_lataa else eps * mi * CP * (tw - ts[i])
            q_lattia = h["ala"] * (ts[i] - ta[i]) / (R_PINTA[h["pinta"]] + 1 / H_LATTIA)
            q_ulos, q_vali = h["ua"] * (ta[i] - tu), talo["huoneiden_valinen_wk"] * (ta[i] - keski)
            ts[i] += (q_vesi - q_lattia) * DT / (162e3 * h["ala"])
            ta[i] += (q_lattia + h["kuorma"][0 if yo else 1] - q_ulos - q_vali) * DT / (60e3 * h["ala"])
            q_vesi_yht += q_vesi
            if mittaa:
                m["ta_ka"][i] += ta[i]
                m["ta_max"][i] = max(m["ta_max"][i], ta[i])
                if not auki[i]:
                    m["suljettu_h"][i] += DT / 3600
                if h["pinta"] == "laatta" and 6 <= klo < 23:
                    m["valvottu"] += DT / 3600
                    m["pinta_summa"] += pinta[i] * DT / 3600
                    if pinta[i] < 22:
                        m["kylma22"] += DT / 3600
                if h["rele"]:
                    m["kuuma_n"] += DT / 3600
                    if ta[i] > h["tavoite"] + 1.5:
                        m["kuuma"] += DT / 3600
        tw = max(15, min(60, tw + (q_pumppu - q_vesi_yht) * DT / (talo["vesi_l"] * CP)))
        if mittaa:
            m["kwh"] += sahko * DT / 3.6e6
            m["eur"] += sahko * DT / 3.6e6 * osto(spot) / 100
            m["virta_min"] = min(m["virta_min"], osuus)
            m["kiinni_max"] = max(m["kiinni_max"], sum(1 for x in auki if not x))
            m["askelia"] += 1
            if tkv < 55:
                m["kv_alle55_h"] += DT / 3600
    laatat, mh, vrk = sum(1 for h in H if h["pinta"] == "laatta"), sum(1 for h in H if h["rele"]), m["askelia"] * DT / 86400
    return {"tapa": tapa["nimi"], "vrk": round(vrk), "laatta_alle22_h_per_huone": round(m["kylma22"] / laatat), "laatan_pinta_ka": round(m["pinta_summa"] / m["valvottu"], 2),
            "ylilampo_h_per_mh": round(m["kuuma"] / mh), "ylilampo_pros": round(100 * m["kuuma"] / m["kuuma_n"], 1), "kwh": round(m["kwh"]), "eur": round(m["eur"], 1),
            "kaynnistyksia_vrk": round(m["kaynnistyksia"] / vrk, 1), "virtausrajan_rikkomus_min": round(m["rikkomus_min"]), "pienin_virta_pros": round(100 * m["virta_min"]),
            "kiinni_enintaan_yhta_aikaa": m["kiinni_max"], "kytkentoja_vrk_per_rele": round(m["kytkentoja"] / mh / vrk, 1), "pisin_sulku_min": round(m["pisin_sulku_min"]),
            "katkon_pisin_sulku_min": round(m["katko_pisin_sulku_min"]),
            "huoneet": [{"nimi": h["nimi"], "ka": round(m["ta_ka"][i] / m["askelia"], 1), "max": round(m["ta_max"][i], 1), "kiinni_pros": round(100 * m["suljettu_h"][i] / (vrk * 24))} for i, h in enumerate(H)]}


async def sovita_kayra(talo, tavoite=21.3):
    """Lämpökäyrä sovitetaan kerran vapaalle kierrolle ja pidetään samana kaikissa tavoissa (reilu vertailu)."""
    ala, yla = 0.15, 0.9
    a_yht = sum(h["ala"] for h in talo["huoneet"])
    for _ in range(14):
        t = {**talo, "kayra": (ala + yla) / 2}
        r = await aja(t, {"nimi": "sovitus"})
        ka = sum(x["ka"] * talo["huoneet"][i]["ala"] for i, x in enumerate(r["huoneet"])) / a_yht
        if ka > tavoite:
            yla = t["kayra"]
        else:
            ala = t["kayra"]
    return round((ala + yla) / 2, 3)


TAVAT = [
    {"nimi": "1 vapaa kierto (ei ohjausta)"},
    {"nimi": "2 perussäätö jakotukilla", "tasapainotettu": True},
    {"nimi": "3 huonetermostaatti (lisäosan koodi)", "ohjaus": True},
    {"nimi": "4 perussäätö + huonetermostaatti", "ohjaus": True, "tasapainotettu": True},
    {"nimi": "5 kuten 3, Home Assistant alhaalla 6 h kerran vrk", "ohjaus": True, "ha_alhaalla_vrk": True},
    {"nimi": "6 kuten 3, MH 1:n anturi hiljaa vrk 10–12", "ohjaus": True, "anturi_hiljaa": (3, 240, 288)},
    {"nimi": "7 kuten 3, pumpussa vika vrk 10–12", "ohjaus": True, "pumppu_vika": (240, 288)},
    {"nimi": "8 kuten 3, releen oma ajastin 20 min", "ohjaus": True, "rele_viive_s": 1200},
    {"nimi": "9 kuten 3, talossa 4 piiriä ilmoitettu (1 kerrallaan)", "ohjaus": True, "piireja": 4},
]


async def kaikki(talo=None):
    talo = dict(talo or TALO)
    talo["kayra"] = await sovita_kayra(talo)
    ulos = []
    for t in TAVAT:
        t = dict(t)
        if t.pop("ha_alhaalla_vrk", False):
            # Home Assistant kaatuu joka vuorokausi klo 22 ja on alhaalla 6 tuntia: pahin hetki, koska makuuhuoneet lämpenevät yöllä.
            t["ha_alhaalla"] = [(d * 24 + 22, d * 24 + 28) for d in range(3, 30)]
        ulos.append(await aja(talo, t))
    return talo["kayra"], ulos


def taulukko(ulos):
    rivit = ["tapa                                                  laatta<22  laatta  ylilämpö   kWh     €  käyn.  rikkom.  virta  kiinni  kytk./vrk  pisin   katkon",
             "                                                        h/huone   ka °C      h/mh               /vrk      min   min%   enint.      /rele  sulku   sulku"]
    for r in ulos:
        rivit.append(f"{r['tapa']:<52}{r['laatta_alle22_h_per_huone']:>10}{r['laatan_pinta_ka']:>8}{r['ylilampo_h_per_mh']:>10}{r['kwh']:>6}{r['eur']:>6}{r['kaynnistyksia_vrk']:>7}"
                     f"{r['virtausrajan_rikkomus_min']:>9}{r['pienin_virta_pros']:>7}{r['kiinni_enintaan_yhta_aikaa']:>8}{r['kytkentoja_vrk_per_rele']:>11}{r['pisin_sulku_min']:>7}{r['katkon_pisin_sulku_min']:>8}")
    return "\n".join(rivit)


if __name__ == "__main__":
    with TH._Tyngat():
        kayra, tulos = asyncio.run(kaikki())
    print(f"Esimerkkitalo 100 m² (keksitty), lämpökäyrä sovitettu {kayra}; sää ja hinnat 1.–30.12.2026, mittarit 27 vrk")
    print(taulukko(tulos))
    for r in tulos:
        print(r["tapa"], "|", "; ".join(f"{h['nimi'][:12]} ka {h['ka']} max {h['max']} kiinni {h['kiinni_pros']} %" for h in r["huoneet"] if h["kiinni_pros"] or "Makuu" in h["nimi"]))
    if len(sys.argv) > 1:
        pathlib.Path(sys.argv[1]).write_text(json.dumps({"kayra": kayra, "tulokset": tulos}, ensure_ascii=False, indent=1), encoding="utf-8")
