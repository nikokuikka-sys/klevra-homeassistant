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


def merkinta(vastaa, versio="2.11.2"):
    kutsut = []

    async def laheta(komento, **t):
        kutsut.append((komento, t))
        return vastaa(t)

    mass = types.SimpleNamespace(send_command=laheta, server_info=types.SimpleNamespace(server_version=versio))
    return types.SimpleNamespace(entry_id="ma", state="loaded", runtime_data=types.SimpleNamespace(mass=mass)), kutsut


def aja(vastaa, versio="2.11.2", **k):
    m, kutsut = merkinta(vastaa, versio)
    return asyncio.run(L.lisaa(m, LISTAT, **k)), kutsut


def molemmat(t):
    return [rivi(2)] if t.get("played_only") else [rivi(1)]


def test_luku_ja_virhe():
    v, kutsut = aja(molemmat)
    assert v["soittolistat"][0]["spotify"] is True and v["viimeksi_soitetut"] == ["library://playlist/2"]
    assert {k for k, _ in kutsut} == {"music/playlists/library_items"} and len(kutsut) == 2

    def kaatuu(t):
        raise RuntimeError("tuntematon kenttä")
    assert aja(kaatuu)[0] == {"soittolistat": LISTAT}
    assert asyncio.run(L.lisaa(types.SimpleNamespace(), LISTAT)) == {"soittolistat": LISTAT}


def test_vanha_music_assistant_ei_kerro_soittamattomia_soitettuina():
    for versio in ("2.9.9", "2.6.0", None, "", "outo"):
        v, kutsut = aja(molemmat, versio)
        assert "viimeksi_soitetut" not in v and len(kutsut) == 1 and v["soittolistat"][0]["spotify"] is True
    for versio in ("2.10.0", "2.10.0b3", "3.0.0"):
        assert "viimeksi_soitetut" in aja(molemmat, versio)[0]


def test_outo_rivi_ei_kaada_listoja():
    assert aja(lambda t: [rivi(1, uri=["x"])])[0] == {"soittolistat": LISTAT}


def test_hidas_vastaus_ei_viivyta_listoja(monkeypatch):
    monkeypatch.setattr(L, "RAJA_S", 0.01)
    m, _ = merkinta(molemmat)

    async def hidas(komento, **t):
        await asyncio.sleep(5)
    m.runtime_data.mass.send_command = hidas
    assert asyncio.run(asyncio.wait_for(L.lisaa(m, LISTAT), 1)) == {"soittolistat": LISTAT}


def test_kuunteluhistoria_vain_kodin_omille():
    v, kutsut = aja(molemmat, historia=False)
    assert "viimeksi_soitetut" not in v and len(kutsut) == 1 and v["soittolistat"][0]["spotify"] is True


def test_yhteyden_katkos_ei_hukkaa_listoja():
    """Music Assistantin asiakas peruu odottavat kyselyt katkoksessa: CancelledError, ei ConnectionError."""
    m, _ = merkinta(molemmat)

    async def katkos(komento, **t):
        f = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_soon(f.cancel)
        return await f
    m.runtime_data.mass.send_command = katkos
    assert asyncio.run(L.lisaa(m, LISTAT)) == {"soittolistat": LISTAT}


def test_oma_peruutus_menee_lapi():
    m, _ = merkinta(molemmat)

    async def hidas(komento, **t):
        await asyncio.sleep(5)
    m.runtime_data.mass.send_command = hidas

    async def koe():
        t = asyncio.ensure_future(L.lisaa(m, LISTAT))
        await asyncio.sleep(0.01)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        return t.cancelled()
    assert asyncio.run(koe())
