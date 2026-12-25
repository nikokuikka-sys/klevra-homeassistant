"""Katkon jälkeen yli 10 min myöhässä ajettavat tilanteet (Home 1 25.12.2026): lippu pois oletuksena; päällä vain turvallinen suunta,
ei koskaan lukkoa, ovea, verhoa, venttiiliä, hälytintä eikä lämmitystä, eikä sama hetki kahdesti."""
import pytest

from test_skene_ajastus_118 import aja, klo, luo, sk, t

TOIMET = [{"entity_id": e, "kyky": k, "arvo": v} for e, k, v in (
    ("light.a", "onoff", "paalla"), ("light.b", "onoff", "pois"), ("switch.c", "onoff", "pois"), ("fan.d", "onoff", "pois"),
    ("lock.e", "lukko", "lukitse"), ("cover.f", "kansi", "sulje"), ("valve.g", "onoff", "pois"), ("siren.h", "onoff", "pois"),
    ("climate.i", "tavoite", 18))]
LOPPU = [{"entity_id": "light.a", "kyky": "onoff", "arvo": "pois"}, {"entity_id": "light.z", "kyky": "onoff", "arvo": "paalla"}]


def _ids(e):
    return sorted(x["entity_id"] for x in e["toiminnot"])


def _tilanne(loppu=True):
    k = t(toiminnot=TOIMET, lopeta_toiminnot=LOPPU)
    return k if loppu else {**k, "loppu": None}


@pytest.fixture
def paalle(monkeypatch):
    monkeypatch.setattr(sk, "MYOHASSA_PIDENNETTY", True)


def test_lippu_pois_ei_muuta_mitaan():
    assert sk.MYOHASSA_PIDENNETTY is False
    a = luo(_tilanne(), viimeksi=klo(17, 59).timestamp())
    assert aja(a, klo(18, 20)) == [] and a.kuittaukset[-1]["tulos"] == "myohassa"


def test_alku_alle_30_min_kun_loppu_edessa(paalle):
    a = luo(_tilanne(), viimeksi=klo(17, 59).timestamp())
    (e,) = aja(a, klo(18, 20))
    assert e["rajattu"] and _ids(e) == ["fan.d", "light.a", "light.b", "switch.c"]      # pistorasia ei koskaan päälle, muita lajeja ei lainkaan
    a = luo(_tilanne(), viimeksi=klo(17, 59).timestamp())
    assert aja(a, klo(18, 31)) == []


def test_loppu_vain_sammutukset_6_h(paalle):
    a = luo(_tilanne(), viimeksi=klo(22, 59).timestamp())
    (e,) = aja(a, klo(4, 0, paiva=22))
    assert e["hetki"] == "loppu" and _ids(e) == ["light.a"]
    a = luo(_tilanne(), viimeksi=klo(22, 59).timestamp())
    assert aja(a, klo(5, 30, paiva=22)) == []


def test_alku_ilman_loppua_vain_sammutukset_tunnin(paalle):
    a = luo(_tilanne(loppu=False), viimeksi=klo(17, 59).timestamp())
    (e,) = aja(a, klo(18, 50))
    assert _ids(e) == ["fan.d", "light.b", "switch.c"]
    a = luo(_tilanne(loppu=False), viimeksi=klo(17, 59).timestamp())
    assert aja(a, klo(19, 5)) == []


def test_katkon_jalkeen_sama_hetki_ei_aja_kahdesti():
    """Automaatio ehti ajaa, sitten HA käynnistyi ennen kuin `viimeksi` tallentui: `viime_ajo` on tyhjä, `ajetut` säilyy."""
    a = luo(_tilanne(), viimeksi=klo(17, 59).timestamp())
    assert aja(a, klo(18, 0, 10))
    a.viime_ajo, a.viimeksi = {}, klo(17, 59).timestamp()
    assert a.erat(klo(18, 3), lambda *_: None, True, [_tilanne()], katko=True) == []
