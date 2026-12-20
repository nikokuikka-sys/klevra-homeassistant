"""📷 Kameran kuva pyynnöstä (kamerakuva.py, kamerat-1220 vaihe 1): puhtaat säännöt ja hallinnan portinvartijat."""
import asyncio
import base64
import types

from test_silta import _lataa, hallinta

K = _lataa("kamerakuva")


def test_leveys_oletus_ja_rajat():
    assert K.leveys(None) == 640 and K.leveys("x") == 640 and K.leveys(True) == 640 and K.leveys(float("nan")) == 640
    assert K.leveys(1) == 160 and K.leveys(99999) == 1280 and K.leveys(800.9) == 800


def test_tyyppi_vain_kuvat():
    assert K.tarkista_tyyppi("image/JPEG; charset=x") == "image/jpeg"
    for t in ("text/html", "image/svg+xml", "image/gif", "", None, "application/octet-stream"):
        assert K.tarkista_tyyppi(t) is None


def test_koodaa_tyyppi_tyhja_ja_koko():
    t, b = K.koodaa("image/jpeg", b"\xff\xd8abc")
    assert t == "image/jpeg" and base64.b64decode(b) == b"\xff\xd8abc"
    for tyyppi, data, syy in (("text/html", b"x", "kuva_tyyppi"), ("image/jpeg", b"", "kuva_tyhja"), ("image/jpeg", None, "kuva_tyhja"),
                              ("image/jpeg", b"x" * (K.ENIMMAIS_TAVUA + 1), "kuva_liian_iso")):
        try:
            K.koodaa(tyyppi, data)
            assert False, syy
        except ValueError as e:
            assert str(e) == syy
    assert K.koodaa("image/png", b"x" * K.ENIMMAIS_TAVUA)[0] == "image/png"


def test_pienenna_ilman_kelvollista_kuvaa_palauttaa_alkuperaisen():
    assert K.pienenna(b"ei kuva", "image/png", 640) == ("image/png", b"ei kuva")


def test_pienenna_pienentaa_ison_kuvan_jos_pillow():
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001
        return
    import io
    ulos = io.BytesIO()
    Image.new("RGB", (1920, 1080), (200, 30, 30)).save(ulos, format="PNG")
    t, d = K.pienenna(ulos.getvalue(), "image/png", 640)
    assert t == "image/jpeg"
    with Image.open(io.BytesIO(d)) as k:
        assert k.size == (640, 360)


def _h(tila=True, jaettu=None):
    hass = types.SimpleNamespace(states=types.SimpleNamespace(get=lambda e: object() if tila else None))
    h = hallinta.Hallinta(hass)
    h.jaettu = jaettu
    return h


def _syy(coro):
    try:
        asyncio.run(coro)
    except hallinta.Hylatty as e:
        return str(e)
    return None


def test_vain_camera_entiteetti_olemassa_ja_jaettu():
    for eid in ("event.x", "sensor.x", "camera.", "camera.X", "", "camera.a;b", "camera.a/b", "camera.a b"):
        assert _syy(_h()._kamera_kuva({"entiteetti": eid})) == "laite_ei_kelpaa", eid
    assert _syy(_h(tila=False)._kamera_kuva({"entiteetti": "camera.ring_piha"})) == "laitetta_ei_loydy"
    assert _syy(_h(jaettu=lambda e: False)._kamera_kuva({"entiteetti": "camera.ring_piha"})) == "laite_ei_jaettu"


def test_toiminto_luettelossa_ja_funktio_olemassa():
    const = _lataa("const")
    assert "kamera_kuva" in const.HALLINTA_TOIMINNOT and hasattr(hallinta.Hallinta, "_kamera_kuva")
