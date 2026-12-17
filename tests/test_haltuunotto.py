"""🔑 Haltuunoton omistajan merkintä ja salasanan palautus (1.87.0, HALLINTA 66).

Merkityksi tulee aina HA-tunnistautunut kutsuja (aktiivinen omistaja), ei rungon id. Salasanan vaihto koskee vain merkittyä
omistajaa, eikä toiminto ota käyttäjän id:tä. __init__.py:n ja hallinta.py:n kytkentä tarkistetaan lähteestä.
"""
import json
import pathlib
import types

import pytest

from test_silta import _lataa

h = _lataa("haltuunotto")
const = _lataa("const")
JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
LAHDE = (JUURI / "haltuunotto.py").read_text()
HALLINTA = (JUURI / "hallinta.py").read_text()
INIT = (JUURI / "__init__.py").read_text()


def kayttaja(id="u1", omistaja=True, aktiivinen=True, jarjestelma=False, tunnus="klevra"):
    return types.SimpleNamespace(id=id, is_owner=omistaja, is_active=aktiivinen, system_generated=jarjestelma,
                                 credentials=[types.SimpleNamespace(auth_provider_type="homeassistant", data={"username": tunnus})])


def test_merkinta_vain_aktiiviselle_omistajalle():
    assert h.voi_merkita(kayttaja(), None, False) == "merkitse"
    for k, syy in ((kayttaja(omistaja=False), "ei_omistaja"), (kayttaja(aktiivinen=False), "ei_omistaja"),
                   (kayttaja(jarjestelma=True), "ei_kayttajaa"), (None, "ei_kayttajaa")):
        with pytest.raises(h.HaltuunottoVirhe) as e:
            h.voi_merkita(k, None, False)
        assert str(e.value) == syy


def test_merkintaa_ei_vaihdeta_toiselle_kun_merkitty_on_olemassa():
    assert h.voi_merkita(kayttaja("u1"), "u1", True) == "sama"
    with pytest.raises(h.HaltuunottoVirhe) as e:
        h.voi_merkita(kayttaja("u2"), "u1", True)
    assert str(e.value) == "jo_merkitty"
    # Merkitty käyttäjä poistettu → uusi omistaja voi merkitä itsensä.
    assert h.voi_merkita(kayttaja("u2"), "u1", False) == "merkitse"


def test_kohde_vain_merkitty_omistaja():
    u = kayttaja("u1")
    assert h.kohde(u, "u1") is u
    for user, mid, syy in ((u, None, "haltuunotto_ei_merkitty"), (None, "u1", "kayttaja_ei_loydy"),
                           (kayttaja("u2"), "u1", "kayttaja_ei_loydy"), (kayttaja("u1", omistaja=False), "u1", "ei_haltuunoton_omistaja")):
        with pytest.raises(h.HaltuunottoVirhe) as e:
            h.kohde(user, mid)
        assert str(e.value) == syy


def test_kayttajatunnus_tunnistautujalta():
    assert h.kayttajatunnus(kayttaja(tunnus="klevra"), "homeassistant") == "klevra"
    assert h.kayttajatunnus(kayttaja(), "muu") is None


def test_nakyma_ha_tunnistautunut_ja_merkitsee_kutsujan():
    assert "requires_auth = True" in LAHDE and 'POLKU = "/api/klevra/haltuunotto"' in LAHDE
    assert 'kutsuja = request.get("hass_user")' in LAHDE
    assert 'async_save({"kayttaja_id": kutsuja.id})' in LAHDE
    assert "await request.json()" not in LAHDE  # runkoa ei lueta lainkaan


def test_toiminto_ei_ota_idta_eika_palauta_salasanaa():
    i = HALLINTA.index("async def _omistaja_salasana_aseta")
    runko = HALLINTA[i:HALLINTA.index("async def _kayttaja_esta")]
    assert "kayttaja_id" not in runko
    assert "kid = await merkitty_id(self.hass)" in runko and "kohde(" in runko
    assert '"salasana"' not in runko.split("return")[-1]
    assert "await provider.async_change_password(tunnus, salasana)" in runko


def test_whitelist_versio_ja_rekisterointi():
    assert "omistaja_salasana_aseta" in const.HALLINTA_TOIMINNOT
    assert const.HALLINTA_VERSIO >= 66 and tuple(map(int, const.LISAOSA_VERSIO.split("."))) >= (1, 88, 0)
    assert json.loads((JUURI / "manifest.json").read_text())["version"] == const.LISAOSA_VERSIO
    assert INIT.index("rekisteroi_haltuunotto(hass)") < INIT.index("    if DOMAIN not in config:\n        return True")
