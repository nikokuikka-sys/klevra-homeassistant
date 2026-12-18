"""📷 Kameran tapahtumat (kameratapahtumat.py, HALLINTA 81): puhtaat säännöt ja hallinnan portinvartijat."""
import asyncio
import types

from test_silta import _lataa, hallinta

K = _lataa("kameratapahtumat")


def test_rajat_oletukset_ja_ylarajat():
    assert K.rajat(None, None) == (24, 30)
    assert K.rajat(9999, 9999) == (168, 100)
    assert K.rajat(0, -5) == (1, 1)
    assert K.rajat("x", True) == (24, 30) and K.rajat(float("nan"), 2.9) == (24, 2)


def test_koosta_uusin_ensin_laji_ja_enimmaismaara():
    tilat = [
        {"state": "2026-12-18T10:00:00+00:00", "attributes": {"event_type": "motion"}},
        {"state": "2026-12-18T12:00:00+00:00", "attributes": {"event_type": "ding"}},
        {"state": "unavailable", "last_changed": "2026-12-18T13:00:00+00:00", "attributes": {}},
        {"state": "unknown", "attributes": {}},
        {"state": "2026-12-18T11:00:00+00:00", "attributes": {"event_type": "Roskaa <b>"}},   # kelvoton laji → null
        {"state": "ei aikaa", "attributes": {}},
    ]
    r = K.koosta(tilat, 10)
    assert [x["tyyppi"] for x in r] == ["ding", None, "motion"]
    assert r[0]["t"] > r[1]["t"] > r[2]["t"]
    assert len(K.koosta(tilat, 2)) == 2
    assert K.koosta(None) == []


def _h(tila=True, jaettu=None):
    hass = types.SimpleNamespace(states=types.SimpleNamespace(get=lambda e: object() if tila else None))
    h = hallinta.Hallinta(hass)
    h.jaettu = jaettu
    return h


def test_vain_event_entiteetti_olemassa_ja_jaettu():
    for eid in ("camera.x", "sensor.x", "event.", "event.X", "", "event.a;b"):
        try:
            asyncio.run(_h()._kamera_tapahtumat({"entiteetti": eid}))
            assert False, eid
        except hallinta.Hylatty as e:
            assert str(e) == "laite_ei_kelpaa"
    try:
        asyncio.run(_h(tila=False)._kamera_tapahtumat({"entiteetti": "event.ring_events"}))
        assert False
    except hallinta.Hylatty as e:
        assert str(e) == "laitetta_ei_loydy"
    try:
        asyncio.run(_h(jaettu=lambda e: False)._kamera_tapahtumat({"entiteetti": "event.ring_events"}))
        assert False
    except hallinta.Hylatty as e:
        assert str(e) == "laite_ei_jaettu"


def test_toiminto_luettelossa_ja_funktio_olemassa():
    const = _lataa("const")
    assert "kamera_tapahtumat" in const.HALLINTA_TOIMINNOT and hasattr(hallinta.Hallinta, "_kamera_tapahtumat")
