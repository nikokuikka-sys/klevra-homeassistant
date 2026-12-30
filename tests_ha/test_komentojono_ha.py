"""🔁🔐 Palvelimen komennot kotona: saman laitteen komennot peräkkäin, muut eivät odota, ja avaava komento ei toteudu vanhana (simulaatio 30.12.2026)."""
import asyncio
from types import SimpleNamespace

from custom_components.klevra import Klevrasilta


def _silta(hass):
    return SimpleNamespace(hass=hass, suodatin=None)


async def test_saman_laitteen_komennot_toteutuvat_antojarjestyksessa(hass):
    """🔴 Hidas «pois» ja nopea «päälle» samalle valolle: ennen ne lähtivät yhtä aikaa, ja hitaampi toteutui viimeisenä."""
    hass.states.async_set("light.koe", "off", {"supported_color_modes": ["onoff"]})
    hass.states.async_set("light.muu", "off", {"supported_color_modes": ["onoff"]})
    valmiit, alkaneet = [], []

    def palvelu(nimi, viive):
        async def ota(k):
            e = k.data["entity_id"]
            e = e[0] if isinstance(e, list) else e
            alkaneet.append((nimi, e))
            await asyncio.sleep(viive if e == "light.koe" else 0)
            valmiit.append((nimi, e))
            hass.states.async_set(e, "on" if nimi == "turn_on" else "off", {"supported_color_modes": ["onoff"]})
        return ota

    hass.services.async_register("light", "turn_off", palvelu("turn_off", 0.3))
    hass.services.async_register("light", "turn_on", palvelu("turn_on", 0))
    s = _silta(hass)
    await Klevrasilta._aja_komento(s, {"palvelu": "light.turn_off", "entiteetti": "light.koe", "tiedot": {}})
    await Klevrasilta._aja_komento(s, {"palvelu": "light.turn_on", "entiteetti": "light.koe", "tiedot": {}})
    await Klevrasilta._aja_komento(s, {"palvelu": "light.turn_on", "entiteetti": "light.muu", "tiedot": {}})
    await asyncio.sleep(0.05)
    assert ("turn_on", "light.muu") in valmiit                       # toinen laite ei odota hidasta
    assert ("turn_on", "light.koe") not in alkaneet                  # sama laite odottaa edellistä
    await hass.async_block_till_done()
    assert [x for x in valmiit if x[1] == "light.koe"] == [("turn_off", "light.koe"), ("turn_on", "light.koe")]
    assert hass.states.get("light.koe").state == "on"                # viimeinen käsky voittaa
    assert hass.data["klevra_komentojono"] == {}                     # jono ei jää kasvamaan


async def test_jumissa_oleva_laite_ei_pidata_seuraavaa_loputtomiin(hass, monkeypatch):
    import custom_components.klevra as K

    monkeypatch.setattr(K, "KOMENTOJONO_S", 0.1)
    hass.states.async_set("switch.koe", "on")
    tehty, vapauta = [], asyncio.Event()

    async def pois(k):
        await vapauta.wait()
        tehty.append("turn_off")

    async def paalle(k):
        tehty.append("turn_on")

    hass.services.async_register("switch", "turn_off", pois)
    hass.services.async_register("switch", "turn_on", paalle)
    s = _silta(hass)
    await Klevrasilta._aja_komento(s, {"palvelu": "switch.turn_off", "entiteetti": "switch.koe", "tiedot": {}})
    await Klevrasilta._aja_komento(s, {"palvelu": "switch.turn_on", "entiteetti": "switch.koe", "tiedot": {}})
    await asyncio.sleep(0.3)
    assert tehty == ["turn_on"]
    vapauta.set()
    await hass.async_block_till_done()


async def test_vanha_avaava_komento_ei_toteudu(hass):
    """🔴 Lukon avaus 60 s vanhana ei avaa ovea; lukitus toteutuu vielä 10 min vanhana; ikä, jota ei kerrottu, ei estä (vanhempi palvelin)."""
    hass.states.async_set("lock.ovi", "locked")
    hass.states.async_set("cover.talli", "closed", {"device_class": "garage", "supported_features": 3})
    hass.states.async_set("cover.verho", "closed", {"device_class": "blind", "supported_features": 3})
    kutsut = []

    def ota(nimi):
        async def f(k):
            e = k.data["entity_id"]
            kutsut.append((nimi, e[0] if isinstance(e, list) else e))
        return f

    for d, n in (("lock", "unlock"), ("lock", "lock"), ("cover", "open_cover")):
        hass.services.async_register(d, n, ota(n))
    s = _silta(hass)

    async def aja(palvelu, e, **lisa):
        await Klevrasilta._aja_komento(s, {"palvelu": palvelu, "entiteetti": e, "tiedot": {}, **lisa})
        await hass.async_block_till_done()

    await aja("lock.unlock", "lock.ovi", ika_s=60)
    await aja("cover.open_cover", "cover.talli", ika_s=60)
    assert kutsut == []
    await aja("lock.unlock", "lock.ovi", ika_s=20)
    await aja("lock.lock", "lock.ovi", ika_s=600)
    await aja("cover.open_cover", "cover.verho", ika_s=600)
    await aja("lock.unlock", "lock.ovi")
    assert kutsut == [("unlock", "lock.ovi"), ("lock", "lock.ovi"), ("open_cover", "cover.verho"), ("unlock", "lock.ovi")]
