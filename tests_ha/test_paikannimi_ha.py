"""📍 Paikan nimi palvelimen vastauksesta puhelimen palohälytykseen, koko integraatiolla aidolla HA-ytimellä. Palvelin on tynkä."""
from pytest_homeassistant_custom_component.common import async_mock_service

from test_palo_kuittaus_131 import SAVU, SAVU2, VUOTO, Vastaus, kulje, talo  # noqa: F401 — talo on fixture


class NimiVastaus(Vastaus):
    nimi = None

    async def json(self):
        d = await super().json()
        return d if self.nimi is None else {**d, "paikan_nimi": self.nimi}


async def _vastaa(hass, talo, monkeypatch, nimi):
    """Seuraava pitkä kysely saa vastauksen, jossa on nimi."""
    import test_palo_kuittaus_131 as T

    luokka = type("V", (NimiVastaus,), {"nimi": nimi})
    monkeypatch.setattr(T, "Vastaus", luokka)
    talo.herata.set()
    await kulje(hass)


async def test_nimi_vastauksesta_puhelimeen_ja_levylle(hass, talo, monkeypatch, hass_storage):  # noqa: F811
    puhelin = async_mock_service(hass, "notify", "mobile_app_testi")
    hass.states.async_set(SAVU, "on", {"device_class": "smoke"})
    await kulje(hass)
    assert [k.data["title"].count("Mökki") for k in puhelin] == [0]      # palvelin ei ole antanut nimeä
    await _vastaa(hass, talo, monkeypatch, "Mökki")
    assert hass_storage["klevra.paikannimi"]["data"] == {"nimi": "Mökki"}
    await _vastaa(hass, talo, monkeypatch, None)                          # puuttuva kenttä ei poista nimeä
    hass.states.async_set(VUOTO, "on", {"device_class": "moisture"})
    await kulje(hass)
    uudet = [k.data["title"] for k in puhelin[1:]]
    assert uudet and all("Mökki" in o for o in uudet)
    assert talo.ilmoitukset and not any("Mökki" in i["otsikko"] for i in talo.ilmoitukset)   # Klevralle ilman nimeä
