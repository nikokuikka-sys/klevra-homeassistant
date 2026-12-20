"""🖼 HALLINTA 113 (Home 3, Niko 20.12.2026): mediasoittimen kansikuva ja tila. Puhtaat säännöt, portinvartijat ja se, ettei kuvaosoite lähde kotoa."""
import asyncio
import base64
import types

from test_silta import _lataa, hallinta, const

MK = _lataa("mediakuva")
LAHDE = open("custom_components/klevra/__init__.py", encoding="utf-8").read()


def test_versio_ja_toiminto():
    assert const.HALLINTA_VERSIO >= 113 and "media_kuva" in const.HALLINTA_TOIMINNOT
    assert MK.LEVEYS == 400 and MK.ENIMMAIS_TAVUA == 150_000


def test_kentat_rajat():
    k = MK.kentat({"media_duration": 240, "media_position": 30.5, "media_position_updated_at": "2026-12-20T17:00:00+00:00",
                   "app_name": "Spotify" * 20, "media_album_name": "Albumi", "entity_picture": "/api/x?token=SALAINEN", "media_image_hash": "abc_DEF-12"})
    assert k["media_duration"] == 240 and k["media_position"] == 30.5 and k["media_position_updated_at"].startswith("2026-12-20")
    assert len(k["app_name"]) == 40 and k["media_album_name"] == "Albumi" and k["kuva"] is True and k["kuva_v"] == "abc_DEF-12"
    assert "SALAINEN" not in str(k) and "entity_picture" not in k


def test_kesto_ja_positio_vain_jarkevina():
    for kesto in (0, -5, 86400, 999999, True, "240", None, float("nan")):
        k = MK.kentat({"media_duration": kesto, "media_position": 10})
        assert "media_duration" not in k and "media_position" not in k, kesto
    assert "media_position" not in MK.kentat({"media_duration": 100, "media_position": -1})
    assert "media_position" not in MK.kentat({"media_duration": 100, "media_position": 500})
    assert "media_position_updated_at" not in MK.kentat({"media_duration": 100, "media_position_updated_at": "x"})   # ilman positiota ei aikaa


def test_kuva_ja_versio():
    assert MK.kentat({}) == {"kuva": False, "kuva_v": ""}
    assert MK.kentat({"entity_picture_local": "/x"})["kuva"] is True
    for huono in ("a b", "x" * 33, "a/b", "", 5, "ä"):
        assert MK.kentat({"entity_picture": "/x", "media_image_hash": huono})["kuva_v"] == "", huono
    assert MK.kentat({"media_image_hash": "abc"})["kuva_v"] == ""          # ei kuvaa → ei versiotakaan


def test_lahdetta_ei_vuoda_kuvaosoitetta():
    assert '"entity_picture", "entity_picture_local", "media_image_url", "access_token"' in LAHDE
    assert 'ulos.update(mediakuva.kentat(tila.attributes))' in LAHDE and 'tila.entity_id.startswith("media_player.")' in LAHDE


def test_koodaa_koko_ja_tyyppi():
    t, b = MK.koodaa("image/jpeg", b"\xff\xd8abc")
    assert base64.b64decode(b) == b"\xff\xd8abc"
    for tyyppi, data, syy in (("text/html", b"x", "kuva_tyyppi"), ("image/jpeg", b"", "kuva_tyhja"), ("image/jpeg", b"x" * 150_001, "kuva_liian_iso")):
        try:
            MK.koodaa(tyyppi, data)
            assert False, syy
        except ValueError as e:
            assert str(e) == syy
    assert MK.koodaa("image/png", b"x" * 150_000)[0] == "image/png"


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


def test_portinvartijat():
    for eid in ("camera.x", "sensor.x", "media_player.", "media_player.A", "media_player.a;b", "media_player.a/b", "", "media_player.a b"):
        assert _syy(_h()._media_kuva({"entiteetti": eid})) == "laite_ei_kelpaa", eid
    assert _syy(_h(tila=False)._media_kuva({"entiteetti": "media_player.olohuone"})) == "laitetta_ei_loydy"
    assert _syy(_h(jaettu=lambda e: False)._media_kuva({"entiteetti": "media_player.olohuone"})) == "laite_ei_jaettu"


class Soitin:
    def __init__(self, tulos=None, virhe=None):
        self.tulos, self.virhe = tulos, virhe

    async def async_get_media_image(self):
        if self.virhe:
            raise self.virhe
        return self.tulos


def _hae(soitin):
    MK._entiteetti = lambda hass, eid: soitin
    return asyncio.run(MK.hae(None, "media_player.x"))


def test_hae_ei_kuvaa_ja_virhe_ei_vuoda_tekstia():
    for s in (Soitin((None, None)), Soitin((b"", "image/jpeg")), Soitin(virhe=RuntimeError("http://10.0.0.5/?token=SALAINEN"))):
        try:
            _hae(s)
            assert False
        except ValueError as e:
            assert str(e) == "ei_kuvaa" and "SALAINEN" not in str(e)


def test_hae_palauttaa_kuvan_ja_hylkaa_vaaran_tyypin():
    r = _hae(Soitin((b"\xff\xd8abc", "image/jpeg")))
    assert r["tyyppi"] == "image/jpeg" and base64.b64decode(r["kuva_base64"]) == b"\xff\xd8abc" and set(r) == {"tyyppi", "kuva_base64"}
    try:
        _hae(Soitin((b"<svg/>", "image/svg+xml")))
        assert False
    except ValueError as e:
        assert str(e) == "kuva_tyyppi"
