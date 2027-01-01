"""Älylatauksen laskenta kotona, säännöt ilman Home Assistantia (vaihe 2 erä 2, Niko 1.1.2027 klo 11.20 ja 12.14). EI KYTKETTY: mikään ei kutsu tätä vielä.

Kaksi kerrosta (Niko klo 12.14: «miksi vain 6 tuntia, kun hinnat tiedetään pidemmälle … ennuste jopa viikon päähän»):
  a) JULKAISTUT hinnat (kodin hintavarasto) → SITOVA suunnitelma: nämä vartit ladataan.
  b) ENNUSTE enintään 7 vrk → ALUSTAVA suunnitelma, merkitty arvioksi. Kun oikea hinta julkaistaan, se korvaa arvion ja suunnitelma lasketaan uudelleen.

🔴 PAKOLLISTA EI LYKÄTÄ ENNUSTEEN VARAAN. Tarve on kaksi lukua: `pakko_kwh` (ajoon tarvittava, valmis hetkeen `pakko_asti`) ja `lisa_kwh`
   (täydennys tavoitteeseen, saa odottaa halvempaa yötä enintään `lisa_asti`). Pakollinen ladataan aina julkaistuilla hinnoilla, ja jos hintoja
   ei ole määräaikaan asti, VIIMEINEN ALOITUSHETKI ratkaisee: lataus alkaa viimeistään silloin, kun jäljellä oleva aika juuri riittää
   (varmuuskerroin 1,25), oli hintaa tai ei. Auto ehtii määräaikaan, vaikka netti on poikki tai ennuste pettää.
🔴 ENNUSTEELLA VAIN SIIRRETÄÄN TÄYDENNYSTÄ. Täydennys lykätään arvion varaan vain, jos arvioitu hinta epävarmuuslisineen on halvempi kuin
   julkaistu vaihtoehto. Epävarmuuslisä kasvaa päivä päivältä (`epavarmuus_snt`: mitattu virhe päivälle 2…7, palvelimen ennustetarkkuus).
🔴 PUUTTUVA HINTA EI OLE NOLLA. Vartti ilman hintaa ei ole ehdokas halvimmaksi. Negatiivinen hinta on oikea hinta.
🔴 KUORMANHALLINTA ON KATTO. `katto_kw` rajaa tehon; tämä ei koskaan pyydä enempää. Laturin uusi ohjaustapa on uusi laiteohjaus ja vaatii oman luvan.
Puhdas: ei Home Assistantia, ei verkkoa, ei kelloa.
"""
import math

VARTTI = 900
TUNTI = 3600
VARMUUS = 1.25                       # viimeinen aloitushetki: aikaa varataan neljännes yli laskennallisen tarpeen
ENNUSTE_MAX_S = 7 * 24 * TUNTI
OLETUS_EPAVARMUUS = (0.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5)   # snt/kWh: päivä 0 (julkaistu) … päivä 7; korvataan mitatulla virheellä


def _vartit(alku, loppu):
    a = int(math.ceil(alku / VARTTI) * VARTTI)
    return range(a, int(loppu), VARTTI)


def viimeinen_aloitus(tarve_kwh, teho_kw, maaraaika):
    """Hetki, jolloin latauksen on viimeistään oltava käynnissä, jotta `tarve_kwh` ehtii määräaikaan. None, jos tarvetta ei ole."""
    if tarve_kwh <= 0:
        return None
    if teho_kw <= 0:
        return -math.inf   # ei tehoa: myöhässä aina, ladataan heti kun voidaan
    return maaraaika - tarve_kwh / teho_kw * TUNTI * VARMUUS


def _arviot(nyt, ennuste, epavarmuus_snt):
    """Ennusteen tunnit vartteina epävarmuuslisineen: {vartti: snt}. Lisä kasvaa päivä päivältä."""
    ulos = {}
    for t, snt in (ennuste or {}).items():
        if snt is None or snt != snt or t + TUNTI <= nyt or t > nyt + ENNUSTE_MAX_S:
            continue
        paiva = min(len(epavarmuus_snt) - 1, max(1, int((t - nyt) // (24 * TUNTI)) + 1))
        for k in range(4):
            ulos[t + k * VARTTI] = float(snt) + epavarmuus_snt[paiva]
    return ulos


def _valitse(nyt_v, asti, tarve_kwh, kwh_v, julk, arviot, varattu, oletus):
    """Halvimmat vartit ensin (tasahinnassa julkaistu ennen arviota ja aikaisempi ensin). Vartti ilman julkaistua hintaa kilpailee arviolla
    (`arviot`) tai, jos arviota ei ole, `oletus`-hinnalla (julkaistujen mediaani). → (sitova {vartti: kWh}, varalla {vartti: kWh}, puuttuu kWh)."""
    ehdokkaat = []
    for t in _vartit(nyt_v, asti):
        if t in julk:
            ehdokkaat.append((julk[t], 0, t))
        elif t in arviot or oletus is not None:
            ehdokkaat.append((arviot.get(t, oletus), 1, t))
    sitova, varalla = {}, {}
    for _h, arvio, t in sorted(ehdokkaat):
        if tarve_kwh <= 1e-9:
            break
        vapaa = kwh_v - varattu.get(t, 0.0)
        if vapaa <= 1e-9:
            continue
        d = min(vapaa, tarve_kwh)
        (varalla if arvio else sitova)[t] = d
        varattu[t] = varattu.get(t, 0.0) + d
        tarve_kwh -= d
    return sitova, varalla, max(0.0, tarve_kwh)


def suunnittele(nyt, hinnat, ennuste, pakko_kwh, pakko_asti, lisa_kwh=0.0, lisa_asti=None, teho_kw=11.0, katto_kw=None,
                epavarmuus_snt=OLETUS_EPAVARMUUS, hyotysuhde=0.9):
    """`hinnat` = {vartin alku: snt} julkaistut, `ennuste` = {tunnin alku: snt} arviot. Energiat akkuun (kWh).
    → {"sitova": {vartti: kW} julkaistuilla hinnoilla, "alustava": [{alku (tunti), kw, ennuste: True}] arvion varassa odottava osa,
       "lataa_nyt": bool, "syy": koodi, "puuttuu_kwh": pakollisesta kattamatta jäävä (määräaika liian lähellä), "teho_kw"}."""
    teho = max(0.0, min(teho_kw, katto_kw if katto_kw is not None else teho_kw))
    kwh_v = teho * hyotysuhde / 4
    nyt_v = int(nyt // VARTTI * VARTTI)
    julk = {t: float(x) for t, x in (hinnat or {}).items() if x is not None and x == x and t >= nyt_v}
    arviot = {t: x for t, x in _arviot(nyt, ennuste, epavarmuus_snt).items() if t not in julk}   # julkaistu hinta voittaa aina arvion
    jarj = sorted(julk.values())
    mediaani = jarj[len(jarj) // 2] if jarj else 0.0
    varattu, sitova, odottaa = {}, {}, {}
    syy, puuttuu, pakko_nyt = "ei_tarvetta", 0.0, False
    if pakko_kwh > 0 and kwh_v > 0:
        # Pakollinen: vartti ilman hintaa saa arvion tai julkaistujen mediaanin, joten halpa julkaistu vartti käytetään ja kallis odottaa julkaisua.
        s1, v1, puuttuu = _valitse(nyt_v, pakko_asti, pakko_kwh, kwh_v, julk, arviot, varattu, mediaani)
        sitova.update(s1)
        odottaa.update(v1)
        syy = "pakollinen"
        # 🔴 Viimeinen aloitushetki: jos osakin pakollisesta on hinnattomien varttien varassa, lataus alkaa viimeistään, kun jäljellä oleva aika juuri riittää.
        if v1 or puuttuu > 0:
            raja = viimeinen_aloitus(pakko_kwh, teho * hyotysuhde, pakko_asti)
            pakko_nyt = raja is not None and nyt_v + VARTTI > raja   # päätös tehdään vartin välein: seuraava vartti olisi jo myöhässä
    elif pakko_kwh > 0:
        puuttuu = pakko_kwh
    if lisa_kwh > 0 and kwh_v > 0:
        # Täydennys: ilman arviota hinnaton vartti ei ole ehdokas (ei oletushintaa): täydennys ladataan julkaistuilla hinnoilla tai odottaa arviota.
        asti = min(lisa_asti if lisa_asti is not None else pakko_asti, nyt + ENNUSTE_MAX_S)
        s2, v2, _ = _valitse(nyt_v, asti, lisa_kwh, kwh_v, julk, arviot, varattu, None)
        for t, e in s2.items():
            sitova[t] = sitova.get(t, 0.0) + e
        for t, e in v2.items():
            odottaa[t] = odottaa.get(t, 0.0) + e
        if syy == "ei_tarvetta":
            syy = "taydennys_odottaa_halvempaa" if v2 and nyt_v not in sitova else "taydennys"
    lataa = nyt_v in sitova or pakko_nyt
    if pakko_nyt and nyt_v not in sitova:
        syy = "viimeinen_aloitushetki"
    elif pakko_kwh > 0 and not julk and not pakko_nyt:
        syy = "ei_hintoja_odottaa_viimeista_aloitushetkea"
    tunnit = {}
    for t, e in odottaa.items():
        tunnit[t // TUNTI * TUNTI] = tunnit.get(t // TUNTI * TUNTI, 0.0) + e
    return {"sitova": {t: round(e * 4 / hyotysuhde, 2) for t, e in sorted(sitova.items())},
            "alustava": [{"alku": t, "kw": round(e / hyotysuhde, 2), "ennuste": True} for t, e in sorted(tunnit.items())],
            "lataa_nyt": lataa, "syy": syy, "puuttuu_kwh": round(puuttuu, 2), "teho_kw": teho}
