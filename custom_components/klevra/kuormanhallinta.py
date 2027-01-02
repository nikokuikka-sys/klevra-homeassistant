"""Paikallinen kuormanhallinta (pääsulake), säännöt ilman Home Assistantia (HALLINTA_VERSIO 86, Niko 19.12.2026).

Niko 19.12.: «haluan että tämä kuorman hallinta toimii paikallisesti Home Assistant kautta ensisijaisesti.» Suunnitelma: klevra-home
`docs/suunnitelmat/kuorma-paikallinen-1219.md` (hyväksytty). Laskenta on kopio palvelimen `kotiKuorma.js saada()`:sta, korjauksin H2/H3:
  · H2: laturin OMA virta vaiheittain (laturin mitatut vaihevirrat tai teho jaettuna laturin OIKEALLA vaihemäärällä), ei oletusta.
  · H3: lukeman ikä on «viimeksi nähty» (HA:n last_reported), ei last_updated; vanhentuu 60 s jälkeen.
Palvelin lähettää asetukset (`kuorma_hallinta`), lisäosa säätää laturin virtaa paikallisesti tilatapahtumista. Aikataulun virta
(lataus_aikataulu) on katto: kuormanhallinta ei koskaan nosta sen yli.

Periaatteet:
  · 🔴 Virta ei koskaan yli [min_a, max_a] eikä yli laitteen oman rajan (tarkistetaan pyynnössä ja ajettaessa).
  · 🔴 VIKASUOJA: mittarin lukema yli KUORMA_VANHA_S sekuntia vanha, puuttuu tai on unavailable → laturi minimivirtaan.
    Jos laturin omaa mittausta ei ole (laturi päällä) → sama. Ei koskaan nostoa sokkona.
  · ± Negatiivinen VAIHEVIRTA on vientiä verkkoon, ei vikaa (1.1.2027, sama sääntö kuin palvelimen `saada()`): sulakkeen läpi kulkee sama virta
    kumpaankin suuntaan, joten kuorma on itseisarvo. Negatiivinen KOKONAISTEHO on yhä «ei vastaa»: siitä ei näe yhden vaiheen kuormaa.
  · ☀️ PELKKÄ KOKONAISTEHO (1.1.2027): vienti muilla vaiheilla kumoaa laturin vaiheen kuorman (L1 +20, L2 −12, L3 −12 A → summa lähes nolla, ja laturi olisi
    noussut 16 A:iin, L1 36 A). Siksi laturi saa enemmän kuin pienimmän virran vain, kun palvelin kertoo, ettei koti voi syöttää verkkoon (`vienti: false`),
    eikä kokonaisteho ole käynyt miinuksella (yksi lukema: vuorokausi, kaksi: 400 päivää). Puuttuva tieto = voi syöttää. Vaiheittaiseen mittaukseen tämä ei koske.
  · 🔴 Vain number.* (A) ja SAMAN laitteen switch.*; mittarit sensor.*.
  · 🔴 Alas heti, ylös askelittain (NOSTO_VIIVE_S, nosto_askel_a). Oma tauko jatkuu vasta kun tilaa on ollut PALUU_VIIVE_S.
  · ⛰ NOSTO JA PALUU VIIME MINUUTTIEN HUIPUSTA (2.1.2027, nostohuippu.py): 10 s hiljaisuus ei riitä, koska lieden tai kiukaan seuraava jakso ylittäisi
    sulakkeen joka kerta. Virta nousee ja oma tauko päättyy vain sen verran, kuin muun kuorman suurin arvo ikkunan ajalta sallii, ja vasta kun historiaa
    on minuutilta. Lasku ja tauko lasketaan hetken lukemasta kuten ennen. Kun laturin oma lukema nousee, tuoreimmat näytteet unohdetaan: laturin virta
    näkyi niissä hetken talon kuormana, ja muuten jokainen oma nosto jättäisi virran askelen verran vajaaksi koko ikkunan ajaksi.
  · 🧾 OMA NOSTO EI OLE TALON KUORMAA (2.1.2027): noston jälkeen auto ottaa uuden virran parissa sekunnissa, mutta laturin oma tehoraportti tulee myöhemmin.
    Sen ajan nosto näytti talon kuorman kasvulta, ja rajan tuntumassa virta laskettiin heti takaisin: 11 ↔ 13 A kymmenen sekunnin välein, eikä 13 A:a saavutettu
    koskaan (havainto 2.1.2027: kuormanhallinta ei hyödynnä koko kapasiteettia). Siksi ASETTUU_S ajan omasta nostosta, kunnes laturin lukema nousee, muun kuorman
    kasvusta luetaan omaksi enintään noston verran ja enintään varmuusvaran verran. Pahimmillaan talon todellinen, samalla hetkellä tullut kasvu jää
    sen ajan näkemättä varmuusvaran sisällä, eli pääsulake ei ylity.
  · 🔴 Palautus talteen otettuun tilaan vanhenemisessa ja poistossa, mutta EI ylöspäin ilman tuoretta mittausta (Home 1 24.12.2026: poisto nosti
    laturin 7 → 16 A, kun muu kuorma oli 16 A ja pääsulake 25 A). Poistossa virta nousee enintään mitattuun tilaan, vanhenemisessa ei lainkaan,
    eikä kuorman takia tauolla oleva laturi käynnisty. Käsin-ohitus 2 h kuten lataus_aikataulu.
  · 🏠 PALVELIN POISSA (HALLINTA 141, Niko 1.1.2027: «Jos palvelin on alhaalla, käyttäjän laitteet ei toimi» ei saa päteä): asetukset EIVÄT vanhene,
    kun palvelimesta ei ole kuulunut. Säätö jatkuu viimeisillä kuitatuilla asetuksilla levyltä, myös Home Assistantin uudelleenkäynnistyksen yli.
    24 tunnin raja on olemassa siksi, että palvelin ottaa laturin itselleen ilman kuittausta, kun asetukset ovat «varmasti vanhentuneet kodissa»
    (poisto ei mennyt perille, toinen ohjaaja sai laturin, kuormanhallinta kytkettiin pois). Se suoja säilyy: kun palvelin on taas kuulunut
    PALUU_ODOTUS_S eikä ole uusinut asetuksia, ne vanhenevat kuten ennen. Sinä aikana virta ei nouse eikä laturi käynnisty, eikä toisen ohjaajan
    komentoa pidetä käsin tehtynä muutoksena. Kotona asetukset saa pois Home Assistantin palvelulla `klevra.kuorma_pois`.
    🔴 Palvelin, joka vastaa mutta HYLKÄÄ tunnuksen (paikka on poistettu tai liitos katkaistu), ei ole katko: kun hylkäys on jatkunut HYLATTY_S
    eikä uutta tunnusta ole tullut, asetukset vanhenevat kuten ennen. Pelkkä yhteysvirhe on yhä katko.
  · 🕰 Käsin-tauko on enintään TAUKO_S. Jos sen loppu on kauempana (kello oli väärässä, kun tauko alkoi), tauko päättyy heti.
  · Lokiin vain entiteetti, tila ja ampeerit.
Toimet: ("virta", number_entity, ampeerit) · ("kytkin", switch_entity, "on" | "off")
"""
import math
import re

from .lataus_aikataulu import KH, KYTKIN, NUMERO, _luku, _numero, lue_aika
from .nostohuippu import ASETTUU_S, huippu, kattaa, kirjaa, unohda

KUORMA_VANHA_S = 60          # 🔴 lukema vanhenee (suunnitelma §3)
NOSTO_VIIVE_S = 10
PALUU_VIIVE_S = 30
# 🪚 Kasvava paluuviive (1.188.0, sama sääntö kuin palvelimen kotiKuorma.js:ssä): jos lataus joudutaan pysäyttämään heti oman paluun jälkeen ja talon muu
# kuorma on kasvanut enintään paluuvirran verran, paluu itse täytti sulakkeen (laturin oma lukema tuli myöhässä, tai auto lataa yhdellä vaiheella).
# Seuraava paluu vasta 5, 10, 20 ja enintään 30 minuutin päästä. Lykkäys purkautuu heti, kun talon muu kuorma on laskenut selvästi paluuhetkestä.
PALUU_SYY_S = 60             # tauko tämän ajan sisällä omasta paluusta = paluu aiheutti sen
PALUUKIELTO_S = 300          # ensimmäinen lykkäys; kaksinkertaistuu
PALUUKIELTO_MAX_S = 1800
PURKU_A = 6.0                # lykkäys purkautuu, kun muu kuorma on laskenut näin paljon paluuhetkestä
OMA_VARA_A = 0.5             # mittauksen kohina, kun verrataan muun kuorman muutosta omaan paluuvirtaan
MAX_KESTO_S = 24 * 3600      # palvelin uusii; vanhetessa palautus, PAITSI kun palvelimesta ei kuulu (ks. yllä)
KUULTU_TUORE_S = 180         # palvelimen vastaus tätä tuoreempi = yhteys on (silta kysyy vähintään minuutin välein)
PALUU_ODOTUS_S = 300         # palvelin palasi: näin kauan odotetaan uusia asetuksia tai poistoa, ennen kuin vanhat vanhenevat
HYLATTY_S = 3600             # palvelin on hylännyt tunnuksen näin kauan yhtäjaksoisesti: kotia ei enää hallita sieltä, asetukset vanhenevat
HYLKAYS_TUORE_S = 900        # hylkäys tätä tuoreempi = palvelin vastaa yhä (silta yrittää uudelleen muutaman minuutin välein)
TAUKO_S = 2 * 3600
ARMAHDUS_S = 120
TOLERANSSI_A = 0.5
LEPO_W, LEPO_A = 50, 0.3     # laturi ei lataa: sen oma lukema on enintään valmiustilan kulutus
VIENTI_W = 20                # tätä pienempi syöttö on mittarin kohinaa (sama raja kuin palvelimella)
VIENTI_MUISTI_S = 400 * 86400   # nähty syöttö muistetaan yli talven, mutta ei ikuisesti
ANTURI = re.compile(r"^sensor\.[a-z0-9_]{1,80}$")


MIINUS_ERI_S = 2             # sama lukema kahdesti luettuna on yksi lukema
PITO_S = 24 * 3600           # yksi miinuslukema pitää pienimmän virran tämän ajan
MIINUS_VALI_S = 7 * 24 * 3600   # toinen miinus tämän sisällä → syöttö muistetaan (aurinko voi käydä miinuksella vain joinakin päivinä)


def miinuslukema(m, arvo, aika):
    """Syötön muisti, sama sääntö kuin palvelimen syotto.js:ssä. Kun vienti ja laturi ovat lähes tasan, kokonaisteho käy miinuksella vain silloin tällöin: siksi
    positiivinen lukema ei nollaa mitään. `arvo` = tuore kokonaisteho (W), `aika` = lukeman oma hetki. Muistia muutetaan paikallaan."""
    ed = m.get("miinus")
    if arvo > -VIENTI_W or (ed is not None and aika - ed < MIINUS_ERI_S):
        return
    if ed is not None and aika - ed <= MIINUS_VALI_S:
        m["vienti_nahty"] = aika
    m["miinus"] = aika


class KuormaVirhe(Exception):
    """Hylätty pyyntö. Viesti on syy-koodi."""


def _anturi(x, virhe):
    if not isinstance(x, str) or not ANTURI.match(x):
        raise KuormaVirhe(virhe)
    return x


def _anturit(xs, n_min, n_max, virhe):
    if not isinstance(xs, list) or not n_min <= len(xs) <= n_max:
        raise KuormaVirhe(virhe)
    out = [_anturi(x, virhe) for x in xs]
    if len(set(out)) != len(out):
        raise KuormaVirhe(virhe)
    return out


def _l(x, lo, hi, oletus, virhe):
    if x is None:
        return oletus
    try:
        v = _luku(x, virhe)
    except Exception:
        raise KuormaVirhe(virhe) from None
    if not lo <= v <= hi:
        raise KuormaVirhe(virhe)
    return v


def laske(r, lk, laturi_kytkin_paalla, virta_nyt, katto_a, nyt):
    """PUHDAS SÄÄTÖPÄÄTÖS (vrt. kotiKuorma.js saada). `lk` = {"mittari": [(arvo, ika_s)…] (3 vaihetta TAI 1 teho W),
    "laturi": [(arvo, ika_s)…] tai None}. Palauttaa {virta, kytke, syy, muu_a, vapaa_a, tavoite_a, rajaava_vaihe, muu_vaihe_a}.
    Muistia muutetaan paikallaan (r["muisti"])."""
    m = r["muisti"]
    lepaa = False
    V, mn, mx = r["jannite_v"], r["min_a"], r["max_a"]
    omat = [p - 1 for p in r["laturin_vaiheet"]]
    n = len(omat)
    ulos = lambda **o: {"virta": None, "kytke": None, "muu_a": None, "vapaa_a": None, "tavoite_a": None, "rajaava_vaihe": None, "muu_vaihe_a": None, **o}  # noqa: E731
    alas = lambda syy: ulos(virta=(mn if laturi_kytkin_paalla and virta_nyt is not None and virta_nyt > mn else None), syy=syy)  # noqa: E731

    def tuore(x):
        return x is not None and x[0] is not None and x[1] is not None and x[1] <= KUORMA_VANHA_S

    mitt = lk.get("mittari") or []
    if len(mitt) == 1 and tuore(mitt[0]):
        miinuslukema(m, mitt[0][0], nyt - mitt[0][1])
    if not mitt or not all(tuore(x) for x in mitt) or (len(mitt) != 3 and any(x[0] < 0 for x in mitt)):
        m["ylos_alkaen"] = None
        return alas("mittari_ei_vastaa")   # 🔴 vikasuoja: vanha/puuttuva mittari → minimiin
    # Itseisarvo ei yliarvioi vapaata tilaa: jos muu kuorma on o ja laturi l, niin |o + l| − l ≥ o aina. Viennin aikana arvio on varovainen.
    mitt = [(abs(x[0]), x[1]) for x in mitt]
    # Laturin oma virta vaiheittain (H2). Kytkin pois → 0.
    if laturi_kytkin_paalla:
        lat = lk.get("laturi")
        # 😴 Zigbee-laturi raportoi vain muutoksista: kun auto ei lataa, viimeinen lukema (0) vanhenee, vaikka mikään ei ole rikki (Niko 1.1.2027). Lepäävän
        # laturin osuus on 0, jolloin koko talon kuorma on muuta kuormaa. Se ei voi yliarvioida vapaata tilaa, vaikka laturi olisi juuri alkanut ladata.
        # Virta pysyy pienimpänä, kunnes laturi raportoi itse: lasku ja tauko toimivat, nosto ei. Puuttuva lukema (unavailable) tai virta päällä on yhä vika.
        lepo = LEPO_A if lk.get("laturi_laji") == "vaiheet" else LEPO_W
        lepaa = (bool(lat) and all(x is not None and x[0] is not None and x[1] is not None and 0 <= x[0] <= lepo for x in lat)
                 and (not all(tuore(x) for x in lat) or m.get("lepo") is True))   # sama 0 uudestaan ei nosta virtaa minuutiksi
        m["lepo"] = lepaa or None
        if lepaa:
            lat = [(0.0, 0.0) for _ in lat]
        if not lat or not all(tuore(x) for x in lat) or any(x[0] < 0 for x in lat):
            m["ylos_alkaen"] = None
            return alas("ei_laturin_tehoa")
        if lk.get("laturi_laji") == "vaiheet":
            oma = {omat[i]: lat[i][0] for i in range(n)}
        else:
            oma = {i: lat[0][0] / (V * n) for i in omat}
    else:
        oma = {i: 0.0 for i in omat}
    # 🧾 Oma nosto, jota laturin lukema ei vielä näytä: muun kuorman kasvu nostohetkestä on omaa, enintään noston ja varmuusvaran verran.
    oma_nyt = max(oma.values()) if oma else 0.0
    nm = m.get("nosto")
    nm = nm if laturi_kytkin_paalla and isinstance(nm, dict) and 0 <= nyt - nm["aika"] <= ASETTUU_S else None
    hyvita = nm is not None and oma_nyt <= nm["oma"] + OMA_VARA_A
    oma_osa = lambda i, x: min(nm["askel"], r["marginaali_a"], max(0.0, x - nm["muu"][i])) if hyvita and len(nm["muu"]) > i else 0.0  # noqa: E731
    if len(mitt) == 3:
        muu_v = [max(0.0, mitt[i][0] - oma.get(i, 0.0)) for i in range(3)]
        muu_v = [muu_v[i] - (oma_osa(i, muu_v[i]) if i in oma else 0.0) for i in range(3)]
        rv = max(omat, key=lambda i: muu_v[i])
        muu_a = muu_v[rv]
    else:
        muu_a = max(0.0, mitt[0][0] - sum(oma.values()) * V) / (V * n)
        muu_a -= oma_osa(0, muu_a)
        muu_v, rv = None, omat[0]
    # ⛰ Muun kuorman huippu ikkunan ajalta. Laturin osuuden nousu = laturin virta ehti päämittariin ennen laturin omaa lukemaa: ne näytteet pois.
    h = m.get("huiput")
    if nm is None and isinstance(m.get("oma_ed"), (int, float)) and oma_nyt - m["oma_ed"] > OMA_VARA_A:
        h = unohda(h, nyt)                          # auto nosti virtaansa itse (lataus alkoi): oman noston näytteet on jo hyvitetty yllä
    if not hyvita:
        m.pop("nosto", None)
    m["oma_ed"] = oma_nyt
    m["huiput"] = h = kirjaa(h, nyt, muu_v if muu_v is not None else [muu_a])
    hp = huippu(h, nyt)
    huippu_a = max(muu_a, max(hp[i] for i in omat) if muu_v is not None else hp[0])
    valmis = kattaa(h, nyt)
    # Tauko ja paluu lasketaan rajaamattomasta arvosta (`raja`), jotta oma tauko voi päättyä; vain tavoite rajataan.
    nahty, miinus = m.get("vienti_nahty"), m.get("miinus")
    vain_minimi = len(mitt) == 1 and (m.get("vienti") is not False or (nahty is not None and nyt - nahty < VIENTI_MUISTI_S)
                                      or (miinus is not None and nyt - miinus < PITO_S))
    vapaa = r["paasulake_a"] - r["marginaali_a"] - muu_a
    raja = math.floor(min(mx, vapaa))              # kuorman salliman virran yläraja (ennen aikataulun kattoa)
    raja_nosto = math.floor(min(mx, r["paasulake_a"] - r["marginaali_a"] - huippu_a)) if valmis else -1   # sama huipusta: nostoon ja paluuseen
    tavoite = max(0, min(raja, math.floor(katto_a) if katto_a is not None else raja))
    if vain_minimi:
        tavoite = min(tavoite, mn)
    if lepaa:
        tavoite = min(tavoite, mn)                  # myös aikataulun katto (`rajoite`) pysyy pienimmässä
    perus = {"muu_a": round(muu_a, 1), "vapaa_a": round(vapaa, 1), "tavoite_a": tavoite, "rajaava_vaihe": rv + 1,
             "muu_vaihe_a": round(muu_a, 1)}

    # Lepäävän laturin oma alkava virta näkyy jo päämittarissa mutta ei laturin lukemassa: minimiä ei vähennetä kahdesti, muuten laturi alkaisi katkoa (katselmus 1.1.2027).
    if (vapaa < 0) if lepaa else (raja < mn):       # ei mahdu edes minimi → tauko
        m["ylos_alkaen"] = m["paluu_alkaen"] = None
        if laturi_kytkin_paalla:
            m["pysaytti"] = "kuorma"
            # Paluu selittää tauon vain, jos muun kuorman arvio kasvoi enintään paluuvirran verran; suurempi hyppy on talon oma kuorma.
            palattu, ennen = m.get("palattu"), m.get("paluu_muu")
            if palattu is not None and 0 <= nyt - palattu <= PALUU_SYY_S and isinstance(ennen, (int, float)) and muu_a - ennen <= mn + OMA_VARA_A:
                m["paluu_n"] = min((m.get("paluu_n") or 0) + 1, 4)
                m["paluukielto_asti"] = nyt + min(PALUUKIELTO_S * 2 ** (m["paluu_n"] - 1), PALUUKIELTO_MAX_S)
                m["paluukielto_muu"] = ennen
            m["palattu"] = None
            m["huiput"] = unohda(h, nyt)            # tauon laukaisseissa näytteissä voi olla laturin omaa virtaa; tauolla mittaus on puhdas
            return ulos(**perus, kytke=False, syy="tauko_kuorma")
        return ulos(**perus, syy="tauko_kuorma" if m.get("pysaytti") else "pois_paalta")
    if not laturi_kytkin_paalla:
        if not m.get("pysaytti"):
            return ulos(**perus, syy="pois_paalta")     # asukkaan sammuttamaa ei käynnistetä
        if min(raja, raja_nosto) < mn + 1:
            m["paluu_alkaen"] = None
            return ulos(**perus, syy="tauko_kuorma")
        kielto, kmuu = m.get("paluukielto_asti"), m.get("paluukielto_muu")
        # Lykkäys purkautuu, kun tilaa on oikeasti vapautunut. 🕰 Loppu kauempana kuin pisin lykkäys = kello oli väärässä: lykkäys päättyy.
        if kielto and ((isinstance(kmuu, (int, float)) and muu_a <= kmuu - PURKU_A) or kielto - nyt > PALUUKIELTO_MAX_S):
            m["paluukielto_asti"], m["paluu_n"], kielto = None, 0, None
        if kielto and nyt < kielto:
            m["paluu_alkaen"] = None
            return ulos(**perus, syy="paluu_tauolla")
        if not m.get("paluu_alkaen"):
            m["paluu_alkaen"] = nyt
        if nyt - m["paluu_alkaen"] < PALUU_VIIVE_S:
            return ulos(**perus, syy="palaamassa")
        m["pysaytti"] = m["paluu_alkaen"] = m["ylos_alkaen"] = None
        m["nostettu"] = m["palattu"] = nyt
        m["paluu_muu"] = muu_a
        # 😴 Paluun jälkeen laturin lukema on nolla, kunnes auto alkaa ladata: sen alkava virta näkyy ensin vain päämittarissa. Sama sääntö kuin lepäävällä
        # laturilla, ettei oma paluu näytä talon kuormalta ja pysäytä latausta heti uudelleen.
        m["lepo"] = True
        return ulos(**perus, kytke=True, virta=mn, syy="jatkuu")
    m["pysaytti"] = m["paluu_alkaen"] = None
    if m.get("paluu_n") and m.get("palattu") is not None and nyt - m["palattu"] > PALUUKIELTO_MAX_S:
        m["paluu_n"], m["paluukielto_asti"] = 0, None      # paluu on pitänyt pitkään → laskuri nollaan
    if virta_nyt is None:
        return ulos(**perus, virta=mn, syy="virta_tuntematon")
    tavoite = max(mn, tavoite)
    if lepaa:
        m["ylos_alkaen"] = None
        return ulos(**perus, virta=mn if abs(virta_nyt - mn) > 1e-6 else None, syy="tasapaino")
    if vain_minimi:
        m["ylos_alkaen"] = None
        return ulos(**perus, virta=mn if abs(virta_nyt - mn) > 1e-6 else None, syy="ei_vaihevirtoja_vienti")
    if tavoite < virta_nyt:
        m["ylos_alkaen"] = None
        return ulos(**perus, virta=tavoite, syy="lasku")
    if tavoite > virta_nyt:
        tavoite = min(tavoite, max(mn, raja_nosto))
        if tavoite <= virta_nyt:                    # hetken lukema sallisi, viime minuuttien huippu ei vielä
            m["ylos_alkaen"] = None
            return ulos(**perus, syy="nousu_odottaa")
        if not m.get("ylos_alkaen"):
            m["ylos_alkaen"] = nyt
        if nyt - m["ylos_alkaen"] < NOSTO_VIIVE_S or (m.get("nostettu") and nyt - m["nostettu"] < NOSTO_VIIVE_S):
            return ulos(**perus, syy="nousu_odottaa")
        m["nostettu"] = nyt
        uusi = min(tavoite, virta_nyt + r["nosto_askel_a"])
        m["nosto"] = {"aika": nyt, "askel": uusi - virta_nyt, "oma": oma_nyt, "muu": muu_v if muu_v is not None else [muu_a]}
        return ulos(**perus, virta=uusi, syy="nosto")
    m["ylos_alkaen"] = None
    return ulos(**perus, syy="tasapaino")


class KuormaHallinta:
    """Asetukset virtanumeron entity_id:n mukaan. `data` on aiemmin `talteen()`-metodilla tallennettu sanakirja."""

    KENTAT = ("kh", "versio", "voimassa_asti", "kytkin", "mittari", "mittari_laji", "laturi", "laturi_laji", "laturin_vaiheet", "paasulake_a",
              "marginaali_a", "jannite_v", "min_a", "max_a", "nosto_askel_a")

    def __init__(self, data=None):
        self.a = {}
        luku = lambda k: float(k) if isinstance(k, (int, float)) and not isinstance(k, bool) and k == k else None  # noqa: E731
        self.kuultu = luku((data or {}).get("kuultu"))
        self.hylatty = luku((data or {}).get("hylatty"))              # yhtäjaksoisen hylkäyksen alku
        self.hylatty_viimeksi = luku((data or {}).get("hylatty_viimeksi"))
        for eid, r in ((data or {}).get("hallinnat") or {}).items():
            try:
                o = {k: r[k] for k in self.KENTAT}
                o.update({"muisti": dict(r.get("muisti") or {}), "talteen": r.get("talteen"), "odotettu": r.get("odotettu"),
                          "tauko_asti": r.get("tauko_asti"), "virhe": r.get("virhe"), "tila": r.get("tila")})
                if r.get("kello_epaselva") is True:
                    o["kello_epaselva"] = True
                if isinstance(r.get("katko"), dict):
                    o["katko"] = {"alkaen": r["katko"].get("alkaen"), "paluu": r["katko"].get("paluu")}
                self.a[eid] = o
            except (KeyError, TypeError, ValueError):
                continue

    def talteen(self):
        return {"hallinnat": self.a, "kuultu": self.kuultu, "hylatty": self.hylatty, "hylatty_viimeksi": self.hylatty_viimeksi}

    def palvelin_kuultu(self, nyt):
        """Palvelin vastasi hyväksytysti juuri nyt. Vain tämä kertoo, että palvelin voisi uusia tai poistaa asetukset."""
        self.kuultu = nyt
        self.hylatty = self.hylatty_viimeksi = None

    def palvelin_hylkasi(self, nyt):
        """Palvelin vastasi, mutta ei hyväksynyt tunnusta (401). Yhtäjaksoisuus katkeaa, jos hylkäyksiä ei ole tullut HYLKAYS_TUORE_S:ään
        (välissä oli yhteysvirhe) tai kello siirtyi taaksepäin."""
        if self.hylatty is None or self.hylatty_viimeksi is None or not 0 <= nyt - self.hylatty_viimeksi <= HYLKAYS_TUORE_S or nyt < self.hylatty:
            self.hylatty = nyt
        self.hylatty_viimeksi = nyt

    def _hylatty_pitkaan(self, nyt):
        return (self.hylatty is not None and self.hylatty_viimeksi is not None and 0 <= nyt - self.hylatty_viimeksi <= HYLKAYS_TUORE_S
                and nyt - self.hylatty >= HYLATTY_S)

    def _katko(self, r, nyt):
        """Asetusten voimassaolo on ohi. True = vanhenee nyt (palvelin on kuulunut PALUU_ODOTUS_S eikä uusinut). False = säätö jatkuu:
        `katko.paluu` None = palvelimesta ei kuulu, muuten hetki, jolloin se palasi. 🔴 Kellon siirto taaksepäin ei lyhennä odotusta."""
        k = r.get("katko") or {"alkaen": r["voimassa_asti"], "paluu": None}
        yhteys = self.kuultu is not None and 0 <= nyt - self.kuultu <= KUULTU_TUORE_S
        if not yhteys:
            k["paluu"] = None
        elif k["paluu"] is None or k["paluu"] > nyt:
            k["paluu"] = nyt
        r["katko"] = k
        if self._hylatty_pitkaan(nyt):          # 🔴 paikka on poistettu tai liitos katkaistu: kukaan ei enää hallitse näitä asetuksia
            return True
        return yhteys and nyt - k["paluu"] >= PALUU_ODOTUS_S

    # ── Pyynnöt ────────────────────────────────────────────────────────

    def aseta(self, virta_eid, kytkin_eid, kh, versio, voimassa_asti, a, virta, kytkin, nyt):
        """`a` = asetukset (ks. moduulin ylätekstit). `virta`/`kytkin` kuten lataus_aikataulu. Palauttaa {"voimassa_asti"}."""
        if not isinstance(virta_eid, str) or not NUMERO.match(virta_eid):
            raise KuormaVirhe("entiteetti_ei_kelpaa")
        if not isinstance(kytkin_eid, str) or not KYTKIN.match(kytkin_eid):
            raise KuormaVirhe("kytkin_ei_kelpaa")
        if virta is None or kytkin is None:
            raise KuormaVirhe("entiteettia_ei_loydy")
        if virta.get("yksikko") != "A":
            raise KuormaVirhe("ei_virtaraja")
        dn, dx = virta.get("min"), virta.get("max")
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and x == x for x in (dn, dx)) or not dx >= dn or dx <= 0:
            raise KuormaVirhe("virtarajat_puuttuvat")
        if not virta.get("laite_id") or virta.get("laite_id") != kytkin.get("laite_id"):
            raise KuormaVirhe("kytkin_eri_laitteelta")   # 🔴 vain saman laitteen kytkin
        if not isinstance(kh, str) or not KH.match(kh):
            raise KuormaVirhe("kh_ei_kelpaa")
        if isinstance(versio, bool) or not isinstance(versio, int) or versio < 0:
            raise KuormaVirhe("versio_ei_kelpaa")
        vanha = self.a.get(virta_eid)
        if vanha is not None and versio < vanha["versio"]:
            raise KuormaVirhe("vanhentunut_versio")
        try:
            asti = min(lue_aika(voimassa_asti), nyt + MAX_KESTO_S)
        except Exception:
            raise KuormaVirhe("aika_ei_kelpaa") from None
        kello = asti <= nyt
        if kello:
            # 🕰 Palvelin lähettää aina tulevan hetken, ja jono pudottaa yli 5 min vanhat tehtävät. Jo mennyt hetki tarkoittaa siis, että TÄMÄN laitteen kello
            # on edellä (1.1.2027). Hylkäys jättäisi laturin kokonaan ilman kuormanhallintaa, joten asetukset otetaan käyttöön oman kellon mukaan ja
            # asia kerrotaan (`kello_epaselva`). Vanha versio hylätään yhä yllä.
            asti = nyt + MAX_KESTO_S
        if not isinstance(a, dict):
            raise KuormaVirhe("asetukset_puuttuvat")
        if "mittari_vaiheet" in a:
            mittari, laji = _anturit(a["mittari_vaiheet"], 3, 3, "mittari_ei_kelpaa"), "vaiheet"
        else:
            mittari, laji = [_anturi(a.get("mittari_teho"), "mittari_ei_kelpaa")], "teho"
        vaiheet = a.get("laturin_vaiheet", [1, 2, 3])
        if not isinstance(vaiheet, list) or not 1 <= len(vaiheet) <= 3 or len(set(vaiheet)) != len(vaiheet) \
                or any(isinstance(x, bool) or x not in (1, 2, 3) for x in vaiheet):
            raise KuormaVirhe("laturin_vaiheet_ei_kelpaa")
        vaiheet = sorted(vaiheet)
        if "laturi_vaiheet_a" in a:    # 🔴 laturin OMA virta: mitattu vaiheittain (H2) tai teho
            laturi, llaji = _anturit(a["laturi_vaiheet_a"], len(vaiheet), len(vaiheet), "laturin_mittaus_ei_kelpaa"), "vaiheet"
        elif a.get("laturi_teho") is not None:
            laturi, llaji = [_anturi(a["laturi_teho"], "laturin_mittaus_ei_kelpaa")], "teho"
        else:
            raise KuormaVirhe("laturin_mittaus_puuttuu")   # ilman laturin omaa mittausta muuta kuormaa ei voi erottaa
        sulake = _l(a.get("paasulake_a"), 6, 200, None, "paasulake_ei_kelpaa")
        if sulake is None:
            raise KuormaVirhe("paasulake_puuttuu")         # H4: ei oletusta
        mn = _l(a.get("min_a"), 0, 1000, dn, "min_ei_kelpaa")
        mx = _l(a.get("max_a"), 0, 1000, dx, "max_ei_kelpaa")
        if mn < dn or mx > dx or mx < mn:
            raise KuormaVirhe("ampeerit_rajan_ulkopuolella")   # 🔴 ei yli laitteen rajan
        muisti = dict(vanha["muisti"]) if vanha else {}
        muisti["vienti"] = a.get("vienti") is not False    # ☀️ vain nimenomainen false tarkoittaa, ettei koti syötä verkkoon
        # 🧹 Oma muisti tyhjenee, kun palvelin vaihtaa tiedon arvoon false (myös poiston jälkeen) tai välittää käyttäjän uuden nollauksen. Samojen asetusten
        # uusinta vuorokausittain ei ole nollaus: muuten lisäosan yksin näkemä syöttö unohtuisi joka yö.
        nollattu = a.get("vienti_nollattu")
        uusi_nollaus = isinstance(nollattu, int) and not isinstance(nollattu, bool) and nollattu > 0 and nollattu != muisti.get("nollattu")
        if uusi_nollaus or not vanha or vanha["muisti"].get("vienti") is not False:
            muisti.pop("vienti_nahty", None)
            muisti.pop("miinus", None)
        if uusi_nollaus:
            muisti["nollattu"] = nollattu
        self.a[virta_eid] = {
            "kh": kh, "versio": versio, "voimassa_asti": asti, "kytkin": kytkin_eid, "mittari": mittari, "mittari_laji": laji,
            "laturi": laturi, "laturi_laji": llaji, "laturin_vaiheet": vaiheet, "paasulake_a": sulake,
            "marginaali_a": _l(a.get("marginaali_a"), 0, 20, 2.0, "marginaali_ei_kelpaa"),
            "jannite_v": _l(a.get("jannite_v"), 100, 260, 230.0, "jannite_ei_kelpaa"),
            "min_a": mn, "max_a": mx, "nosto_askel_a": _l(a.get("nosto_askel_a"), 1, 8, 2.0, "askel_ei_kelpaa"),
            "muisti": muisti, "talteen": vanha["talteen"] if vanha else None,
            "odotettu": None, "virhe": None, "tila": None,
            "tauko_asti": vanha.get("tauko_asti") if vanha and vanha.get("tauko_asti") else None,
        }
        if kello:
            self.a[virta_eid]["kello_epaselva"] = True
        return {"voimassa_asti": asti}

    def poista(self, virta_eid=None, laite_fn=None, lukema_fn=None, nyt=0.0):
        """Poista (ilman entiteettiä kaikki). Palauttaa palautustoimet talteen otetuille laitteille. Ilman lukemafunktioita virta ei nouse."""
        if virta_eid is not None and (not isinstance(virta_eid, str) or not NUMERO.match(virta_eid)):
            raise KuormaVirhe("entiteetti_ei_kelpaa")
        toimet = []
        for eid in ([virta_eid] if virta_eid else list(self.a)):
            r = self.a.pop(eid, None)
            if r is not None and r.get("talteen"):
                virta, kytkin = (laite_fn(eid), laite_fn(r["kytkin"])) if laite_fn else (None, None)
                toimet += self._palauta(eid, r, virta, kytkin, self._mitattu_tila(r, virta, kytkin, lukema_fn, nyt))
        return toimet

    @staticmethod
    def _lukemat(r, lukema_fn):
        return {"mittari": [lukema_fn(e, r["mittari_laji"]) for e in r["mittari"]], "laturi": [lukema_fn(e, r["laturi_laji"]) for e in r["laturi"]], "laturi_laji": r["laturi_laji"]}

    def _mitattu_tila(self, r, virta, kytkin, lukema_fn, nyt):
        """Virta (A), jonka tuore mittaus sallii laturille nyt; None = ei tuoretta mittausta tai ei mahdu edes minimi."""
        if lukema_fn is None or virta is None or kytkin is None:
            return None
        p = laske({**r, "muisti": dict(r["muisti"])}, self._lukemat(r, lukema_fn), kytkin.get("tila") == "on", _numero(virta), None, nyt)
        a = p["tavoite_a"]
        return float(a) if a is not None and a >= r["min_a"] else None

    @staticmethod
    def _palauta(eid, r, virta, kytkin, sallittu):
        """🔴 Alas saa palauttaa aina, ylös vain mitattuun tilaan (`sallittu`). Tuntematon nykyinen virta: vain minimiin tai sen alle."""
        t, toimet = r["talteen"], []
        nyky = _numero(virta) if virta is not None else None
        if isinstance(t.get("virta"), (int, float)):
            pois = kytkin is None or kytkin.get("tila") != "on"      # tauolla oleva laturi ei kuormita: rajan täytyy mahtua mittaukseen ennen käynnistystä
            nyt_a = nyky if nyky is not None else r["min_a"]
            a = min(float(t["virta"]), sallittu if pois and sallittu is not None else max(nyt_a, sallittu or 0.0))
            if nyky is None or abs(a - nyky) > 1e-6:
                toimet.append(("virta", eid, a))
        if t.get("kytkin") == "off":
            toimet.append(("kytkin", r["kytkin"], "off"))
        elif t.get("kytkin") == "on" and (kytkin is None or kytkin.get("tila") != "on") and sallittu is not None:
            toimet.append(("kytkin", r["kytkin"], "on"))
        return toimet

    # ── Ajo ────────────────────────────────────────────────────────────

    @staticmethod
    def _rajaa(a, r, virta):
        """🔴 Ajonaikainen raja: ei yli omien rajojen eikä laitteen nykyisen max:n, ei alle min:n."""
        a = min(a, r["max_a"])
        mx, mn = virta.get("max"), virta.get("min")
        if isinstance(mx, (int, float)):
            a = min(a, mx)
        if isinstance(mn, (int, float)):
            a = max(a, mn)
        return max(a, r["min_a"])

    def tick(self, nyt, laite_fn, lukema_fn, katto_fn):
        """`laite_fn(eid)` → laitekuvaus|None, `lukema_fn(eid, laji)` → (arvo|None, ika_s|None), laji "teho" (W) tai "vaiheet" (A), `katto_fn(virta_eid)` → {"ohita": bool,
        "ampeerit": float|None} (aikataulun virta nyt; ohita = aikataulu hoitaa, ei kuormanhallintaa). Palauttaa toimet."""
        toimet = []
        for eid in list(self.a):
            r = self.a[eid]
            if nyt < r["voimassa_asti"]:
                r.pop("katko", None)
            elif self._katko(r, nyt):            # 🔴 vanheni ja palvelin on kuulunut uusimatta → palautus kuten ennen
                toimet += self._palauta(eid, r, laite_fn(eid), laite_fn(r["kytkin"]), None) if r.get("talteen") else []
                del self.a[eid]
                continue
            paluussa = bool(r.get("katko")) and r["katko"]["paluu"] is not None   # palvelin palasi: se voi jo ohjata itse → vain alaspäin
            virta, kytkin = laite_fn(eid), laite_fn(r["kytkin"])
            if r.get("tauko_asti"):
                if nyt < r["tauko_asti"] <= nyt + TAUKO_S:      # 🕰 loppu kauempana kuin tauon pituus = kello oli väärässä: tauko päättyy
                    r["tila"] = "kasin_tauko"
                    continue
                r["tauko_asti"] = r["odotettu"] = None
            elif r.get("odotettu") and virta is not None and kytkin is not None and not paluussa:
                o, kt, v = r["odotettu"], kytkin.get("tila"), _numero(virta)
                if kt in ("on", "off"):
                    poikkeaa = bool((o.get("kytkin") and kt != o["kytkin"])
                                    or (o.get("virta") is not None and v is not None and abs(v - o["virta"]) > TOLERANSSI_A))
                    if not poikkeaa:
                        o["vahvistettu"] = True
                    elif o.get("vahvistettu") and nyt - o["aika"] >= ARMAHDUS_S:
                        r["tauko_asti"], r["tila"] = nyt + TAUKO_S, "kasin_tauko"
                        r["talteen"] = r["odotettu"] = None      # käsin asetettua tilaa ei palauteta
                        continue
            katto = katto_fn(eid) or {}
            if katto.get("ohita"):
                r["tila"] = "aikataulu_hoitaa"
                continue
            if virta is None or kytkin is None:
                r["virhe"], r["tila"] = "entiteettia_ei_loydy", "ei_laturia"
                continue
            kp = kytkin.get("tila") == "on"
            if r.get("talteen") is None:
                v0 = _numero(virta)
                r["talteen"] = {"virta": v0, "kytkin": kytkin.get("tila") if kytkin.get("tila") in ("on", "off") else None}
            lk = self._lukemat(r, lukema_fn)
            p = laske(r, lk, kp, _numero(virta), katto.get("ampeerit"), nyt)
            if paluussa:                         # ei nostoa eikä käynnistystä ennen uusia asetuksia; lasku ja tauko toimivat
                if p["virta"] is not None and (_numero(virta) is None or p["virta"] > _numero(virta)):
                    p["virta"] = None if _numero(virta) is not None else r["min_a"]
                if p["kytke"] is True:
                    p["kytke"] = None
                r["odotettu"] = None
            r["virhe"], r["tila"] = None, p["syy"]
            r["viimeisin"] = {k: p[k] for k in ("muu_a", "vapaa_a", "tavoite_a", "rajaava_vaihe", "muu_vaihe_a")}
            r["viimeisin"]["mittari_ika_s"] = max((x[1] for x in lk["mittari"] if x and x[1] is not None), default=None)
            uudet, o = [], {"aika": nyt, "virta": (r["odotettu"] or {}).get("virta"), "kytkin": (r["odotettu"] or {}).get("kytkin")}
            if p["virta"] is not None:
                a = self._rajaa(p["virta"], r, virta)
                if _numero(virta) is None or abs(_numero(virta) - a) > 1e-6:
                    uudet.append(("virta", eid, a))     # 🔴 ensin virta, sitten kytkin päälle
                o["virta"] = a
            if p["kytke"] is True:
                if not any(u[0] == "virta" for u in uudet):
                    uudet.append(("virta", eid, self._rajaa(r["min_a"], r, virta)))
                    o["virta"] = uudet[-1][2]
                uudet.append(("kytkin", r["kytkin"], "on"))
                o["kytkin"] = "on"
            elif p["kytke"] is False:
                uudet.append(("kytkin", r["kytkin"], "off"))
                o["kytkin"] = "off"
            if uudet:
                o["vahvistettu"] = False
                r["odotettu"] = o
            elif not r.get("odotettu"):
                # Ei komentoja: nykytila on odotettu tila → käsin-muutos huomataan (ikääntynyt, jo vahvistettu).
                kt = kytkin.get("tila")
                r["odotettu"] = {"aika": nyt - ARMAHDUS_S, "virta": _numero(virta), "kytkin": kt if kt in ("on", "off") else None, "vahvistettu": True}
            toimet += uudet
        return toimet

    def sovita(self, laji, eid, arvo, nyt):
        """Aikataulun komento (kuormanhallinnan suodattama) ei saa näyttää tälle käsin-muutokselta."""
        for ve, r in self.a.items():
            if (laji == "virta" and eid == ve) or (laji == "kytkin" and eid == r["kytkin"]):
                o = r.get("odotettu") or {"virta": None, "kytkin": None}
                o[laji] = arvo
                o["aika"], o["vahvistettu"] = nyt, False
                r["odotettu"] = o

    # ── Aikataulun yhteensovitus ───────────────────────────────────────

    def rajoite(self, virta_eid):
        """Aikataulun virran yläraja tälle laturille: None = ei kuormanhallintaa; muuten {"pysaytetty": bool, "ampeerit": float}.
        🔴 Ennen ensimmäistä laskentaa rajoite on min_a (ei hyppyä täyteen virtaan)."""
        r = self.a.get(virta_eid)
        if r is None or r.get("tauko_asti"):
            return None
        v = (r.get("viimeisin") or {}).get("tavoite_a")
        return {"pysaytetty": r["muisti"].get("pysaytti") == "kuorma", "ampeerit": float(max(r["min_a"], v)) if v is not None else float(r["min_a"])}

    def kuvaus(self, nyt):
        """`kuorma_hallinta_tila`. Ei tunnisteita."""
        ulos = []
        for eid, r in self.a.items():
            ulos.append({"virta_entity": eid, "kytkin_entity": r["kytkin"], "kh": r["kh"], "versio": r["versio"], "voimassa_asti": r["voimassa_asti"],
                         "tila": r.get("tila"), "paasulake_a": r["paasulake_a"], "marginaali_a": r["marginaali_a"], **(r.get("viimeisin") or {}),
                         **({"viimeisin_virhe": r["virhe"]} if r.get("virhe") else {}),
                         **({"kello_epaselva": True} if r.get("kello_epaselva") else {}),
                         **({"palvelin_poissa": r["katko"]["paluu"] is None, "katko_alkaen": r["katko"]["alkaen"]} if r.get("katko") else {}),
                         **({"tauko_asti": r["tauko_asti"]} if r.get("tauko_asti") and nyt < r["tauko_asti"] else {})})
        return {"hallinnat": ulos}

    def sydan(self, nyt):
        """Palvelimelle (lisaosa.kuorma): `aktiivinen` = vähintään yksi laturi, jota ohjataan paikallisesti (ei käsin-tauolla);
        `tilat` = laturikohtainen syy ja luvut (rajoituksen syy näkyviin). Ei tunnisteita."""
        akt = [e for e, r in self.a.items() if not (r.get("tauko_asti") and nyt < r["tauko_asti"])]
        tilat = []
        for e, r in list(self.a.items())[:4]:
            v = r.get("viimeisin") or {}
            tilat.append({"virta_entity": e, "tila": r.get("tila"), "paasulake_a": r["paasulake_a"], "marginaali_a": r["marginaali_a"],
                          **{k: v.get(k) for k in ("muu_a", "vapaa_a", "tavoite_a", "rajaava_vaihe", "mittari_ika_s")},
                          **({"katko": True} if r.get("katko") else {}),
                          **({"tauko_asti": r["tauko_asti"]} if r.get("tauko_asti") and nyt < r["tauko_asti"] else {})})
        return {"versio": 1, "aktiivinen": bool(akt), "laturit": len(self.a), "aika": nyt, "tilat": tilat}
