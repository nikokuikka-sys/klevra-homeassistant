"""🔑 Sovellustunnus (sovellustunnus.py, HALLINTA 76): puhtaat säännöt ja kytkentä lähteestä. Oikea ViCare-lisäys vaatii kodin (ei pilvessä)."""
import asyncio
import pathlib
import sys
import types

import pytest

from test_silta import _lataa

S = _lataa("sovellustunnus")
const = _lataa("const")
JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
HALLINTA = (JUURI / "hallinta.py").read_text()


def test_vain_tuetut_domainit():
    assert S.kohde(" ViCare ") == "vicare"
    for ei in ("hue", "", None, "../vicare"):
        with pytest.raises(S.SovellustunnusVirhe) as e:
            S.kohde(ei)
        assert str(e.value) == "sovellustunnus_ei_tuettu"


def test_client_id_muoto():
    assert S.tarkista_client_id("  abcdEFGH1234-_.~  ") == "abcdEFGH1234-_.~"
    for ei, syy in ((None, "client_id_puuttuu"), ("  ", "client_id_puuttuu"), (12345678, "client_id_puuttuu"), ("lyhyt", "client_id_virheellinen"),
                    ("on väli tässä", "client_id_virheellinen"), ('"lainaus1234"', "client_id_virheellinen"), ("a" * 129, "client_id_virheellinen")):
        with pytest.raises(S.SovellustunnusVirhe) as e:
            S.tarkista_client_id(ei)
        assert str(e.value) == syy, ei


def test_maski_ei_paljasta_koko_tunnusta():
    assert S.maski("abcdefgh12345678") == "…5678" and "abcdefgh" not in S.maski("abcdefgh12345678")
    assert S.maski("lyhyt") == "" and S.maski(None) == ""


def test_idempotentti_samalle_tunnukselle_ei_kutsu_ha_ta():
    muisti = {"vicare": "abcdefgh12345678"}
    r = asyncio.run(S.aseta(None, "vicare", "abcdefgh12345678", muisti))
    assert r == {"domain": "vicare", "client_id_loppu": "…5678", "lisatty": False}


def test_lisays_kutsuu_ha_n_tunnusrajapintaa_tyhjalla_secretilla(monkeypatch):
    kutsut = []

    class Tunnus:
        def __init__(self, client_id, client_secret, name=None):
            self.client_id, self.client_secret, self.name = client_id, client_secret, name

    async def tuo(hass, domain, tunnus, auth_domain=None):
        kutsut.append((domain, tunnus.client_id, tunnus.client_secret))

    async def setup(hass, domain, conf):
        return True

    ac = types.ModuleType("homeassistant.components.application_credentials")
    ac.ClientCredential, ac.async_import_client_credential = Tunnus, tuo
    st = types.ModuleType("homeassistant.setup")
    st.async_setup_component = setup
    for nimi, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.components", types.ModuleType("homeassistant.components")),
                    ("homeassistant.components.application_credentials", ac), ("homeassistant.setup", st)):
        monkeypatch.setitem(sys.modules, nimi, m)
    muisti = {}
    r = asyncio.run(S.aseta(object(), "vicare", "abcdefgh12345678", muisti))
    assert r["lisatty"] is True and kutsut == [("vicare", "abcdefgh12345678", "")] and muisti == {"vicare": "abcdefgh12345678"}
    assert "abcdefgh12345678" not in str(r)
    asyncio.run(S.aseta(object(), "vicare", "abcdefgh12345678", muisti))
    assert len(kutsut) == 1                      # toisella kerralla ei enää HA:han


def test_kytkenta_toiminto_listassa_ja_hallinnassa():
    assert "sovellustunnus_aseta" in const.HALLINTA_TOIMINNOT
    assert "async def _sovellustunnus_aseta" in HALLINTA and "sovellustunnus.aseta(self.hass" in HALLINTA
    assert 'raise Hylatty(str(e)) from None' in HALLINTA.split("async def _sovellustunnus_aseta")[1][:700]
    assert S.KOHTEET["vicare"]["secret"] is False
