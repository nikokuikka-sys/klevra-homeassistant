"""🧵 HA:n Thread-verkko ensisijaiseksi asennuksen lopuksi (thread.py), aidolla HA:n Thread-varastolla."""
import types

import pytest
from homeassistant.components.thread import dataset_store, discovery

from custom_components.klevra import thread as T

# Kaksi eri verkkoa (laajennettu PAN ID eroaa), HA:n omien testien muoto
A = "0E080000000000010000000300000F35060004001FFFE0020811111111222222220708FDAD70BFE5AA15DD051000112233445566778899AABBCCDDEEFF030E4F70656E54687265616444656D6F010212340410445F2B5CA6F2A93A55CE570A70EFEECB0C0402A0F7F8"
B = A.replace("1111111122222222", "3333333344444444")


@pytest.fixture(autouse=True)
def nopeasti(monkeypatch):
    monkeypatch.setattr(T, "ENSISIJAINEN_AIKA_S", 0)
    monkeypatch.setattr(T, "MUUT_AIKA_S", 0)
    monkeypatch.setattr(T, "ODOTUS_S", 0)


def _haku(monkeypatch, *panit):
    class Haku:
        def __init__(self, hass, loytyi, poistui):
            self.loytyi = loytyi

        async def async_start(self):
            for p in panit:
                self.loytyi(p, types.SimpleNamespace(extended_pan_id=p))

        async def async_stop(self):
            pass
    monkeypatch.setattr(discovery, "ThreadRouterDiscovery", Haku)


async def _varasto(hass, *verkot):
    v = await dataset_store.async_get_store(hass)
    for lahde, tlv in verkot:
        v.async_add(lahde, tlv, None, None)
    return v


async def test_ainoa_verkko_valitaan(hass, monkeypatch):
    v = await _varasto(hass, ("otbr", A))
    _haku(monkeypatch, "1111111122222222")                       # vain oma reititin näkyy
    assert v.preferred_dataset is None
    assert await T._ensisijainen(hass) is True
    assert v.preferred_dataset == next(iter(v.datasets))


async def test_toinen_verkko_nakyy_ei_valita(hass, monkeypatch):
    v = await _varasto(hass, ("otbr", A))
    _haku(monkeypatch, "1111111122222222", "aabbccddeeff0011")
    assert await T._ensisijainen(hass) is False and v.preferred_dataset is None


async def test_kayttajan_valintaa_ei_vaihdeta_eika_monesta_valita(hass, monkeypatch):
    _haku(monkeypatch)
    v = await _varasto(hass, ("otbr", A), ("oma", B))
    assert await T._ensisijainen(hass) is False and v.preferred_dataset is None
    oma = next(k for k, x in v.datasets.items() if x.source == "oma")
    v.preferred_dataset = oma
    assert await T._ensisijainen(hass) is True and v.preferred_dataset == oma


async def test_muun_kuin_otbrn_verkkoa_ei_valita(hass, monkeypatch):
    _haku(monkeypatch)
    v = await _varasto(hass, ("oma", B))
    assert await T._ensisijainen(hass) is False and v.preferred_dataset is None
