"""Kello hetken edellä oikealla HA-ytimellä: HA-kerros antaa säännöille monotonisen kellon, joten aikataulu toipuu."""
from unittest.mock import patch

from homeassistant.util import dt as dt_util

import custom_components.klevra.lammitysaikataulu_ha as HA

E = "climate.olohuone"


async def test_edella_ollut_kello_toipuu(hass, hass_storage):
    asetetut, aika = [], {"mono": 1000.0, "virhe": 0.0}
    alku = dt_util.utcnow().timestamp()

    async def lampo(kutsu):
        asetetut.append(kutsu.data["temperature"])

    async def toiminta(_kutsu):
        pass

    hass.services.async_register("climate", "set_temperature", lampo)
    hass.services.async_register("climate", "set_hvac_mode", toiminta)
    hass.states.async_set(E, "heat", {"temperature": 21, "min_temp": 5, "max_temp": 30, "hvac_modes": ["heat", "off"]})

    async def kulje(h, minuutteja):
        for _ in range(minuutteja * 2):
            aika["mono"] += 30
            await h._tick(None)

    with patch.object(HA, "time") as t:
        t.monotonic.side_effect = lambda: aika["mono"]
        t.time.side_effect = lambda: alku + aika["mono"] - 1000 + aika["virhe"]
        h = HA.LammitysHallinta(hass)
        await h.lataa()
        iso = lambda s: dt_util.utc_from_timestamp(alku + s).isoformat()  # noqa: E731
        await h.aseta({"entity_id": E, "kh": "x", "versio": 1, "voimassa_asti": iso(4 * 3600), "jaksot": [
            {"alku": iso(-1), "tila": "lammitys", "tavoite": 20}, {"alku": iso(3 * 3600), "tila": "lammitys", "tavoite": 23}]})
        aika["virhe"] = 3 * 3600
        await kulje(h, 1)
        aika["virhe"] = 0
        await kulje(h, 25)
        assert asetetut == [20, 23] and h.a._jaljessa[E][0] <= aika["mono"]   # monotoninen, ei seinäkello
        await kulje(h, 10)
        assert asetetut == [20, 23, 20]
        h.lopeta()
