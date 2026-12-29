"""🎼 Spotifyn listat omistajasta ja viimeksi soitetut (listatieto.py)."""
import asyncio
import types

from test_silta import hallinta  # noqa: F401 — lataa paketin ilman Home Assistantia
from klevra import listatieto as L

SP = [{"provider_domain": "spotify"}]


def rivi(n, **k):
    return {"uri": f"library://playlist/{n}", "name": f"L{n}", "owner": "Spotify", "is_editable": False, "provider_mappings": SP, **k}


LISTAT = [{"nimi": f"L{n}", "uri": f"library://playlist/{n}"} for n in range(1, 8)]
OMISTAJAT = [rivi(1), rivi(2, owner="Joku"), rivi(3, name="Daily Mix 1", owner="Joku"), rivi(4, is_editable=True), rivi(5, provider_mappings=[{"provider_domain": "builtin"}]),
             rivi(6, owner=None), "roskaa", rivi(7, owner="spotify", name="Kesä")]


def test_vain_omistaja_ratkaisee():
    v = L.yhdista(LISTAT, OMISTAJAT, None)
    assert [x["uri"][-1] for x in v["soittolistat"] if x.get("spotify")] == ["1", "7"] and "viimeksi_soitetut" not in v
    assert "Joku" not in str(v) and [x["nimi"] for x in v["soittolistat"]] == [x["nimi"] for x in LISTAT]


def test_viimeksi_soitetut():
    v = L.yhdista(LISTAT, None, [rivi(3), rivi(1), rivi(3), rivi(99), None])
    assert v["viimeksi_soitetut"] == ["library://playlist/3", "library://playlist/1"] and v["soittolistat"] == LISTAT


def aja(vastaa):
    kutsut = []

    async def laheta(komento, **t):
        kutsut.append((komento, t))
        return vastaa(t)

    m = types.SimpleNamespace(runtime_data=types.SimpleNamespace(mass=types.SimpleNamespace(send_command=laheta)))
    return asyncio.run(L.lisaa(m, LISTAT)), kutsut


def test_luku_ja_virhe():
    v, kutsut = aja(lambda t: [rivi(2)] if t.get("played_only") else [rivi(1)])
    assert v["soittolistat"][0]["spotify"] is True and v["viimeksi_soitetut"] == ["library://playlist/2"]
    assert {k for k, _ in kutsut} == {"music/playlists/library_items"} and len(kutsut) == 2

    def kaatuu(t):
        raise RuntimeError("tuntematon kenttä")
    assert aja(kaatuu)[0] == {"soittolistat": LISTAT}
    assert asyncio.run(L.lisaa(types.SimpleNamespace(), LISTAT)) == {"soittolistat": LISTAT}
