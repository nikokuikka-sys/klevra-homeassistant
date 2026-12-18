"""🏷️ Löydetyn Shellyn oma nimi lähiverkosta (Home 8 18.12.2026). Kentät Shellyn API-dokumentaatiosta: Gen2 Sys.GetConfig device.name,
Gen1 /settings name. Ei nimeä arvata: tyhjä, tehdasnimi tai sama kuin löydön nimi → None."""
import asyncio

from test_silta import _lataa

SN = _lataa("shellynimi")


def test_kelpaa_nimeksi():
    assert SN.kelpaa_nimeksi("Olohuoneen valo") == "Olohuoneen valo"
    assert SN.kelpaa_nimeksi("  Sauna   katto ") == "Sauna katto"
    assert SN.kelpaa_nimeksi("Sauna Shelly") == "Sauna Shelly"
    for huono in (None, "", "   ", 5, "shellyplus1pm-a8032ab12345", "ShellyBulbDuo-3494546BD956", "x" * 65, "a\x01b"):
        assert SN.kelpaa_nimeksi(huono) is None, huono
    assert SN.kelpaa_nimeksi("Eteinen", tehdasnimi="eteinen") is None


def test_vastaukset():
    assert SN.nimi_vastauksesta({"device": {"name": "Eteinen"}}, True) == "Eteinen"
    assert SN.nimi_vastauksesta({"device": {"name": None}}, True) is None
    assert SN.nimi_vastauksesta({"name": "Eteinen"}, True) is None, "Gen2 ei lue Gen1-kenttää"
    assert SN.nimi_vastauksesta({"name": "Sauna"}, False) == "Sauna"
    assert SN.nimi_vastauksesta({"device": {"name": "Sauna"}}, False) is None
    assert SN.nimi_vastauksesta(None, True) is None


def _hae(vastaukset, kutsut):
    async def hae(url):
        kutsut.append(url)
        v = vastaukset.get(url.split("://", 1)[1].split("/", 1)[1] if "/" in url.split("://", 1)[1] else "")
        if isinstance(v, Exception):
            raise v
        return v
    return hae


def test_hae_nimi_gen2_ensin_sitten_gen1():
    k = []
    assert asyncio.run(SN.hae_nimi(_hae({"rpc/Sys.GetConfig": {"device": {"name": "Eteinen"}}}, k), "10.0.0.5")) == "Eteinen"
    assert k == ["http://10.0.0.5/rpc/Sys.GetConfig"], "vain luku, vain yksi kutsu"
    k = []
    assert asyncio.run(SN.hae_nimi(_hae({"rpc/Sys.GetConfig": None, "settings": {"name": "Sauna"}}, k), "10.0.0.6")) == "Sauna"
    assert k == ["http://10.0.0.6/rpc/Sys.GetConfig", "http://10.0.0.6/settings"]
    k = []
    assert asyncio.run(SN.hae_nimi(_hae({"rpc/Sys.GetConfig": {"device": {"name": None}}}, k), "10.0.0.7")) is None
    assert len(k) == 1, "Gen2 vastasi ilman nimeä: Gen1:tä ei kokeilla"


def test_virhe_ei_kaada():
    k = []
    assert asyncio.run(SN.hae_nimi(_hae({"rpc/Sys.GetConfig": TimeoutError(), "settings": OSError()}, k), "10.0.0.8")) is None
