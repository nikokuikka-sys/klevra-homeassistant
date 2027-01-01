"""Kuormanhallinta, kun palvelimesta ei kuulu (HALLINTA 141, Niko 1.1.2027). Ilman Home Assistantia.

Katkokoe simuloituna: palvelin poissa 48 h, Home Assistantin uudelleenkäynnistys kesken katkon, kellon siirto ja palvelimen paluu uusilla, vanhoilla
tai puuttuvilla asetuksilla. 🔴 Pääsulakkeen raja pitää joka hetki, eikä laturi jää koskaan ilman säätöä niin kauan kuin asetukset ovat kodissa.
"""
import json
from datetime import datetime, timezone

import test_kuorma_hallinta as P

K, T, H, V, S, Maailma = P.K, P.T, P.H, P.V, P.S, P.Maailma
RAJA = 25 - 2          # pääsulake − marginaali
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()  # noqa: E731


def koti(muu=(3, 3, 3), asti_h=24):
    k = K.KuormaHallinta()
    d = {V: dict(P.VIRTA), S: dict(P.KYTK)}
    k.aseta(V, S, "kh-1", 1, iso(T + asti_h * H), P.asetus(), d[V], d[S], T)
    return k, d, Maailma(k, d, muu=muu)


def huippu(w):
    return max(w.lukema(e)[0] for e in P.M3)


def aja_h(w, tunnit, muutos=None):
    """Ajaa `tunnit` tuntia 11 s kierroksin. `muutos(w, i)` saa muuttaa talon kuormaa. Palauttaa suurimman vaihevirran laskun jälkeen."""
    pahin = 0.0
    for i in range(int(tunnit * H / 11)):
        if muutos:
            muutos(w, i)
        w.kierros()
        pahin = max(pahin, huippu(w))
    return pahin


def test_palvelin_poissa_48_h_saato_jatkuu():
    k, d, w = koti()
    w.aja(20)
    assert w.virta() == 16
    aja_h(w, 26)                                  # 24 h raja ohi, palvelimesta ei ole kuulunut kertaakaan
    assert V in k.a and k.a[V]["katko"]["paluu"] is None
    w.muu = [19, 3, 3]                            # kiuas päälle toisena yönä
    w.aja(3)
    assert not w.kp() and huippu(w) <= RAJA      # 4 A:n tila ei riitä pienimmälle virralle: lataus tauolle
    w.muu = [3, 3, 3]
    aja_h(w, 22)
    assert V in k.a and w.virta() == 16           # 48 h: yhä hallinnassa, ja tilaa on taas käytetty
    assert k.kuvaus(w.t)["hallinnat"][0]["palvelin_poissa"] is True and k.sydan(w.t)["tilat"][0]["katko"] is True


def test_katkossa_vanha_mittari_laskee_minimiin():
    k, d, w = koti()
    aja_h(w, 25)
    w.ika = 120
    w.aja(2)
    assert w.virta() == 6 and V in k.a


def test_home_assistantin_uudelleenkaynnistys_kesken_katkon():
    k, d, w = koti(muu=(12, 3, 3))
    aja_h(w, 30)
    assert w.virta() == 11
    k2 = K.KuormaHallinta(json.loads(json.dumps(k.talteen())))      # levyltä, palvelinta ei ole
    assert V in k2.a and k2.a[V]["paasulake_a"] == 25 and k2.a[V]["katko"]["paluu"] is None
    w2 = Maailma(k2, d, muu=(12, 3, 3))
    w2.t = w.t + 120
    w2.muu = [18, 3, 3]
    w2.aja(3)
    assert not w2.kp() and huippu(w2) <= RAJA                       # 5 A:n tila ei riitä pienimmälle virralle: lataus tauolle
    w2.muu = [3, 3, 3]
    assert w2.aja(40) == 16


def test_kello_siirtyy_kesken_katkon():
    k, d, w = koti()
    aja_h(w, 25)
    w.t += 3 * 86400                               # kello hyppää eteenpäin: säätö jatkuu
    w.muu = [15, 3, 3]
    w.aja(3)
    assert V in k.a and w.virta() == 8
    w.t -= 5 * 86400                               # ja taaksepäin, ennen voimassaolon loppua: tavallinen tila, katko unohtuu
    w.aja(3)
    assert V in k.a and "katko" not in k.a[V]


def test_kello_taaksepain_ei_lyhenna_paluun_odotusta():
    k, d, w = koti()
    aja_h(w, 25)
    w.palvelin = True
    w.aja(5)
    paluu = k.a[V]["katko"]["paluu"]
    w.t -= 100                                     # palvelimen vastaus on nyt «tulevaisuudessa»: ei yhteyttä, odotus alkaa alusta
    k.tick(w.t, lambda e: d.get(e), w.lukema, lambda e: {})
    assert k.a[V]["katko"]["paluu"] is None and paluu is not None


def test_palvelin_palaa_ja_uusii():
    k, d, w = koti(muu=(14, 3, 3))
    aja_h(w, 30)
    w.palvelin = True
    w.aja(3)
    assert k.a[V]["katko"]["paluu"] is not None
    k.aseta(V, S, "kh-1", 2, iso(w.t + 24 * H), P.asetus(paasulake_a=20), d[V], d[S], w.t)   # pienempi sulake sillä välin
    assert "katko" not in k.a[V]
    w.aja(40)
    assert V in k.a and not w.kp() and huippu(w) <= 18              # uusi raja 18 A: 4 A:n tila ei riitä, lataus tauolle


def test_palvelin_palaa_vanhoilla_asetuksilla():
    k, d, w = koti()
    k.aseta(V, S, "kh-1", 7, iso(T + 24 * H), P.asetus(), d[V], d[S], T)
    aja_h(w, 30)
    w.palvelin = True
    w.kierros()
    try:
        k.aseta(V, S, "kh-1", 3, iso(w.t + 24 * H), P.asetus(paasulake_a=63), d[V], d[S], w.t)
        assert False, "vanha versio hyväksyttiin"
    except K.KuormaVirhe as e:
        assert str(e) == "vanhentunut_versio"
    assert k.a[V]["paasulake_a"] == 25 and k.a[V]["versio"] == 7      # kodin asetukset pysyvät


def test_palvelin_palaa_eika_uusi_vanhenee_kuten_ennen():
    k, d, w = koti(muu=(16, 16, 16))
    aja_h(w, 30)
    assert w.virta() == 7
    w.muu = [0, 0, 0]
    w.palvelin = True
    for _ in range(int(K.PALUU_ODOTUS_S / 11) - 1):
        w.kierros()
        assert V in k.a and w.virta() == 7        # 🔴 ei nostoa: palvelin voi jo ohjata itse
    w.aja(3)
    assert V not in k.a and w.virta() == 7        # vanheni, eikä virta noussut


def test_paluun_aikana_toisen_ohjaajan_komento_ei_ole_kasin_muutos():
    k, d, w = koti()
    aja_h(w, 30)
    w.palvelin = True
    w.aja(2)
    d[V]["arvo"], d[V]["tila"] = 10.0, "10"       # palvelin laski laturin itse
    w.aja(15)
    assert not k.a[V].get("tauko_asti") and w.virta() == 10


def test_paluun_aikana_lasku_toimii():
    k, d, w = koti()
    aja_h(w, 30)
    w.palvelin = True
    w.aja(2)
    w.muu = [17, 3, 3]
    w.aja(2)
    assert w.virta() == 6


def test_yhteys_katkeaa_uudelleen_ennen_vanhenemista():
    k, d, w = koti()
    aja_h(w, 30)
    w.palvelin = True
    w.aja(10)
    w.palvelin = False
    aja_h(w, 2)
    assert V in k.a and k.a[V]["katko"]["paluu"] is None and w.virta() == 16


def test_kotona_pois_ilman_palvelinta():
    k, d, w = koti(muu=(16, 16, 16))
    aja_h(w, 30)
    w.muu = [12, 3, 3]
    toimet = k.poista(V, lambda e: d.get(e), w.lukema, w.t)
    assert V not in k.a and ("virta", V, 11.0) in toimet             # enintään mitattuun tilaan, ei alkuperäiseen 16 A:iin


def test_pitka_katko_sulake_pitaa_joka_kierroksella():
    k, d, w = koti()

    def kuorma(w, i):
        if i % 2 == 0:
            j = i // 2
            w.muu = [3 + (j * 7) % 17, 3 + (j * 5) % 11, 3 + (j * 3) % 13]

    aja_h(w, 26)
    for i in range(2000):
        kuorma(w, i)
        w.kierros()
        if i % 2:                                   # kuorma vaihtui edellisellä kierroksella, nyt lasku on tehty
            assert huippu(w) <= RAJA + 1e-6 or not w.kp() or w.virta() == 6
    assert V in k.a


def test_levymuoto_vanha_tiedosto_kelpaa():
    k, d, w = koti()
    vanha = json.loads(json.dumps(k.talteen()))
    vanha.pop("kuultu")
    k2 = K.KuormaHallinta(vanha)
    assert V in k2.a and k2.kuultu is None


def test_laitteen_kello_edella_asetukset_otetaan_silti_kayttoon():
    """Home Assistantin kello on päiviä edellä: palvelimen «voimassa huomiseen» on jo mennyt. Ennen asetus hylättiin ja laturi jäi ilman kuormanhallintaa."""
    k = K.KuormaHallinta()
    d = {V: dict(P.VIRTA), S: dict(P.KYTK)}
    nyt = T + 5 * 86400
    r = k.aseta(V, S, "kh-1", 1, iso(T + 24 * H), P.asetus(), d[V], d[S], nyt)
    assert r["voimassa_asti"] == nyt + 24 * H and k.a[V]["kello_epaselva"] is True and k.kuvaus(nyt)["hallinnat"][0]["kello_epaselva"] is True
    w = Maailma(k, d, muu=(15, 3, 3))
    w.t = nyt
    w.aja(3)
    assert w.virta() == 8
    try:
        k.aseta(V, S, "kh-1", 0, iso(T + 24 * H), P.asetus(paasulake_a=63), d[V], d[S], nyt)      # vanha versio hylätään yhä
        assert False
    except K.KuormaVirhe as e:
        assert str(e) == "vanhentunut_versio"
    k.aseta(V, S, "kh-1", 2, iso(nyt + 24 * H), P.asetus(), d[V], d[S], nyt)                   # kello kunnossa: merkintä pois
    assert "kello_epaselva" not in k.a[V]
    assert K.KuormaHallinta(json.loads(json.dumps(k.talteen()))).a[V]["paasulake_a"] == 25


def _hylkaa(w, k, sekuntia, vali=300):
    for _ in range(int(sekuntia / vali)):
        for _ in range(int(vali / 11)):
            w.kierros()
        k.palvelin_hylkasi(w.t)


def test_palvelin_hylkaa_tunnuksen_tunnin_asetukset_vanhenevat():
    """Paikka on poistettu: palvelin vastaa 401. Se ei ole katko, eikä säätö saa jatkua ikuisesti ilman omistajaa."""
    k, d, w = koti(muu=(16, 16, 16))
    aja_h(w, 25)
    assert V in k.a and w.virta() == 7
    w.muu = [0, 0, 0]
    _hylkaa(w, k, K.HYLATTY_S - 600)
    assert V in k.a                                 # alle tunnin: tunnus voi vielä vaihtua
    _hylkaa(w, k, 1200)
    w.kierros()
    assert V not in k.a and w.virta() <= 16         # vanheni kuten ennen: palautus enintään talteen otettuun, ei sokkona


def test_hylkays_ennen_voimassaolon_loppua_ei_pudota_asetuksia():
    k, d, w = koti()
    _hylkaa(w, k, 2 * H)
    assert V in k.a and "katko" not in k.a[V]


def test_hylkays_katkeaa_yhteysvirheeseen_on_taas_katko():
    k, d, w = koti()
    aja_h(w, 25)
    _hylkaa(w, k, K.HYLATTY_S - 600)
    aja_h(w, 1)                                     # ei vastauksia lainkaan: hylkäys ei ole enää tuore
    _hylkaa(w, k, 1200)
    assert V in k.a                                 # laskenta alkoi alusta
    k.palvelin_kuultu(w.t)                          # uusi tunnus kelpasi
    assert k.hylatty is None
    k2 = K.KuormaHallinta(json.loads(json.dumps(k.talteen())))
    assert k2.hylatty is None and V in k2.a


def test_hylkays_sailyy_uudelleenkaynnistyksen_yli():
    k, d, w = koti()
    aja_h(w, 25)
    _hylkaa(w, k, 1800)
    k2 = K.KuormaHallinta(json.loads(json.dumps(k.talteen())))
    w2 = Maailma(k2, d)
    w2.t = w.t
    _hylkaa(w2, k2, 2400)
    w2.kierros()
    assert V not in k2.a


def test_kasin_tauko_vaaralla_kellolla_paattyy():
    """Tauko alkoi, kun kello oli vuosia edellä: loppu on kauempana kuin tauon pituus, joten tauko päättyy eikä laturi jää ilman säätöä."""
    k, d, w = koti(muu=(16, 16, 16))
    w.aja(3)
    k.a[V]["tauko_asti"] = w.t + 3 * 365 * 86400
    w.kierros()
    assert not k.a[V].get("tauko_asti") and k.a[V]["tila"] != "kasin_tauko" and w.virta() == 7
    k.a[V]["tauko_asti"] = w.t + K.TAUKO_S - 60     # oikea tauko pysyy
    w.muu = [3, 3, 3]
    w.aja(3)
    assert k.a[V]["tila"] == "kasin_tauko" and w.virta() == 7
