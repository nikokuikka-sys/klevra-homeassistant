"""⏸ Automaatioiden tauko oikealla HA-ytimellä: vain alussa käytössä olleet palaavat, myös uudelleenkäynnistyksen jälkeen."""
import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component

from custom_components.klevra import automaatiotauko as T

A, B, OMA = "automation.kosteus", "automation.liike", "automation.oma"
TIEDOT = {"avain": "sauna", "tunnukset": ["kosteus", "liike", "puuttuu"]}


@pytest.fixture
async def koti(hass):
    def rivi(i, nimi):
        return {"id": i, "alias": nimi, "trigger": {"platform": "state", "entity_id": "sensor.x"}, "action": []}
    assert await async_setup_component(hass, "automation", {"automation": [rivi("klevra_kosteus", "kosteus"), rivi("klevra_liike", "liike"), rivi("liike", "oma")]})
    T.rekisteroi(hass)
    T.rekisteroi(hass)                                    # toinen Klevra-merkintä ei haittaa
    await hass.async_block_till_done()

    class Koti:
        async def tauko(self, paalle, **x):
            await hass.services.async_call("klevra", T.PALVELU, {**TIEDOT, "tauko": paalle, **x}, blocking=True)
            await hass.async_block_till_done()

        async def kytke(self, e, paalle):
            await hass.services.async_call("automation", "turn_on" if paalle else "turn_off", {"entity_id": e}, blocking=True)

        def tilat(self):
            return tuple(hass.states.get(e).state for e in (A, B, OMA))
    return Koti()


async def test_kaytossa_olevat_tauolle_ja_takaisin(koti):
    await koti.tauko(True)
    assert koti.tilat() == ("off", "off", "on")           # käyttäjän omaan automaatioon ei kosketa
    await koti.tauko(False)
    assert koti.tilat() == ("on", "on", "on")


async def test_pois_kaytosta_otettu_ei_palaa(koti):
    """🔴 Käyttäjä otti kosteusautomaation pois tallennuksen jälkeen: sauna ei tuo sitä takaisin (kaksoisohjaus)."""
    await koti.kytke(A, False)
    await koti.tauko(True)
    await koti.tauko(False)
    assert koti.tilat() == ("off", "on", "on")
    await koti.kytke(B, False)                            # seuraava sauna: muisti ei jää edellisestä
    await koti.tauko(True)
    await koti.tauko(False)
    assert koti.tilat() == ("off", "off", "on")


async def test_toinen_alku_kesken_tauon_ei_unohda(koti):
    await koti.tauko(True)
    await koti.tauko(True)
    await koti.tauko(False)
    assert koti.tilat() == ("on", "on", "on")


async def test_loppu_ilman_alkua_ei_kytke_mitaan(koti):
    await koti.kytke(A, False)
    await koti.tauko(False)
    assert koti.tilat() == ("off", "on", "on")


async def test_kaynnistys_kesken_tauon(koti, hass):
    await koti.tauko(True)
    uusi = T.Automaatiotauko(hass)                        # muisti luetaan levyltä
    assert sorted(await uusi.aja({**TIEDOT, "tauko": False})) == ["kosteus", "liike"]
    assert koti.tilat() == ("on", "on", "on")


async def test_muisti_levylla_ennen_sammutusta(koti, hass, hass_storage):
    nahty = []

    async def katso(kutsu):
        nahty.append(hass_storage["klevra.automaatiotauko"]["data"]["sauna"])
    hass.services.async_register("automation", "turn_off", katso)
    await koti.tauko(True)
    assert nahty and nahty[0] == ["kosteus", "liike"]


async def test_hetken_poissa_oleva_jaa_muistiin(koti, hass):
    await koti.tauko(True)
    vanha = hass.states.get(A)
    hass.states.async_set(A, "unavailable", vanha.attributes)
    await koti.tauko(False)
    hass.states.async_set(A, "off", vanha.attributes)
    await koti.tauko(False)
    assert koti.tilat() == ("on", "on", "on")


async def test_kaytossa_olevaan_ei_kosketa_lopussa_eri_avain_erikseen(koti):
    await koti.tauko(True)
    await koti.tauko(False, avain="toinen")
    assert koti.tilat() == ("off", "off", "on")
    with pytest.raises(ServiceValidationError):
        await koti.tauko(True, tunnukset=["a b"])
