"""👤 Usean tunnistimen läsnäolo: tilaehdon `kesto_s` → HA:n state-ehdon `for`. Simulaatio kahdella tunnistimella."""
import pytest

from test_silta import hallinta

OLO, KEITTIO, VALO = "binary_sensor.olo", "binary_sensor.keittio", "light.katto"
KESTO, VARA = 600, 5


def _h():
    return hallinta.Hallinta(None)


def _ehto(**lisa):
    return _h()._ehto_yksi({"laji": "tila", "id": OLO, "on": "off", **lisa})


def test_kesto_kaantyy_for_kentaksi():
    assert _ehto(kesto_s=595) == {"condition": "state", "entity_id": OLO, "state": "off", "for": "00:09:55"}


@pytest.mark.parametrize("lisa", [{}, {"kesto_s": None}, {"kesto_s": 0}])
def test_ilman_kestoa_ehto_on_entinen(lisa):
    assert _ehto(**lisa) == {"condition": "state", "entity_id": OLO, "state": "off"}


@pytest.mark.parametrize("kesto", [-1, "x", 10 ** 6])
def test_kelvoton_kesto_hylataan(kesto):
    with pytest.raises(hallinta.Hylatty):
        _ehto(kesto_s=kesto)


def _s(hms):
    h, m, s = hms.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def _sammuu(muutokset, kesto_ehtoon=True, loppu=4000):
    """Ajaa sovelluksen kirjoittaman läsnäoloautomaation: laukaisin jokaisesta tunnistimesta ja valosta, ehto kaikista tunnistimista."""
    h = _h()
    laukaisimet = [h._laukaisin_yksi({"laji": "tila", "id": i, "mihin": m, "kesto_s": KESTO})
                   for i, m in ((OLO, "off"), (KEITTIO, "off"), (VALO, "on"))]
    lisa = {"kesto_s": KESTO - VARA} if kesto_ehtoon else {}
    ehdot = [h._ehto_yksi({"laji": "tila", "id": i, "on": "off", **lisa}) for i in (OLO, KEITTIO)]
    tila = {OLO: ("off", -9999), KEITTIO: ("off", -9999), VALO: ("off", -9999)}
    for t in range(loppu):
        for hetki, ent, arvo in muutokset:
            if hetki == t and tila[ent][0] != arvo:
                tila[ent] = (arvo, t)
        for l in laukaisimet:
            arvo, alkoi = tila[l["entity_id"]]
            if arvo == l["to"] and t - alkoi == _s(l["for"]) and all(
                    tila[e["entity_id"]][0] == e["state"] and ("for" not in e or t - tila[e["entity_id"]][1] > _s(e["for"]))
                    for e in ehdot):
                return t
    return None


def test_toinen_hiljeni_juuri_aesken_ei_sammuta():
    """Olohuone hiljeni hetkellä 10, keittiö vasta 560: sammutus 600 s keittiön hiljenemisestä, ei olohuoneen eikä valon laukaisimesta."""
    m = [(0, VALO, "on"), (0, OLO, "on"), (0, KEITTIO, "on"), (10, OLO, "off"), (560, KEITTIO, "off")]
    assert _sammuu(m) == 1160
    assert _sammuu(m, kesto_ehtoon=False) == 600  # ilman kestoa valon oma laukaisin sammuttaisi 40 s keittiön liikkeen jälkeen


def test_liike_toisessa_huoneessa_pitaa_valot():
    m = [(0, VALO, "on"), (0, OLO, "on"), (0, KEITTIO, "on"), (10, OLO, "off")]
    assert _sammuu(m) is None


def test_yhta_aikaa_hiljenneet_ja_kasin_sytytetty_valo():
    assert _sammuu([(0, VALO, "on"), (0, OLO, "on"), (0, KEITTIO, "on"), (20, OLO, "off"), (20, KEITTIO, "off")]) == 620
    assert _sammuu([(100, VALO, "on")]) == 700


def test_yhden_tunnistimen_valo_ei_sammu_heti_liikkeen_loputtua():
    """Valo ja liike alkavat hetkellä 0, liike loppuu 590: valon laukaisin 600 ei sammuta, vaan tunnistimen 1190."""
    m = [(0, VALO, "on"), (0, OLO, "on"), (590, OLO, "off")]
    assert _sammuu(m) == 1190
    assert _sammuu(m, kesto_ehtoon=False) == 600
