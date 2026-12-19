"""🔌 Laite pois tästä paikasta (HALLINTA 77, Niko 18.12.2026: Sensibo-tili toi mökille toisen paikan laitteen «Halli»).

disabled_by=user ↔ None laiterekisterissä. Vain pyydetyn integraation laite, ei radioita, ei muiden syiden poiskytkentöjen ylikirjoitusta."""
import asyncio
import sys
import types
from enum import Enum
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta


class _Esto(str, Enum):
    USER = "user"
    INTEGRATION = "integration"
    CONFIG_ENTRY = "config_entry"


def _ymparisto(monkeypatch, laitteet, entryt):
    drm = types.ModuleType("homeassistant.helpers.device_registry")
    paivitetty = []
    rek = N(async_get=lambda d: laitteet.get(d), devices=laitteet, async_update_device=lambda d, **kw: paivitetty.append((d, kw)))
    drm.async_get = lambda _h: rek
    drm.DeviceEntryDisabler = _Esto
    erm = types.ModuleType("homeassistant.helpers.entity_registry")
    erm.async_get = lambda _h: N(async_get=lambda _e: None, entities={})
    arm = types.ModuleType("homeassistant.helpers.area_registry")
    arm.async_get = lambda _h: N(async_list_areas=lambda: [])
    apu = types.ModuleType("homeassistant.helpers")
    apu.device_registry, apu.entity_registry, apu.area_registry = drm, erm, arm
    for nimi, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu),
                    ("homeassistant.helpers.device_registry", drm), ("homeassistant.helpers.entity_registry", erm),
                    ("homeassistant.helpers.area_registry", arm)):
        monkeypatch.setitem(sys.modules, nimi, m)
    hass = N(config_entries=N(async_get_entry=lambda i: entryt.get(i), async_entries=lambda: [N(entry_id=k, domain=v.domain) for k, v in entryt.items()]))
    return paivitetty, hass


def _laite(id, entryt, esto=None):
    return N(id=id, config_entries=set(entryt), disabled_by=esto, name="Laite", name_by_user=None, manufacturer=None,
             model=None, area_id=None, entry_type=None)


def _h(hass, jaettu=None):
    h = hallinta.Hallinta(hass)
    h.jaettu = jaettu
    return h


def _t(**k):
    return {"laite_id": "d1", "integraatio": "sensibo", "poissa": True, "vahvistettu": True, **k}


def _perus(monkeypatch, esto=None, entryt=None, laite_entryt=("e1",)):
    e = entryt or {"e1": N(domain="sensibo"), "e2": N(domain="zha")}
    p, hass = _ymparisto(monkeypatch, {"d1": _laite("d1", laite_entryt, esto)}, e)
    return p, _h(hass)


def test_kytkee_pois_ja_takaisin(monkeypatch):
    p, h = _perus(monkeypatch)
    r = asyncio.run(h._laite_kaytto(_t()))["laite_kaytto"]
    assert r == {"laite_id": "d1", "poissa": True, "jo_tehty": False} and p == [("d1", {"disabled_by": _Esto.USER})]
    p, h = _perus(monkeypatch, esto=_Esto.USER)
    r = asyncio.run(h._laite_kaytto(_t(poissa=False)))["laite_kaytto"]
    assert r["jo_tehty"] is False and p == [("d1", {"disabled_by": None})]


def test_idempotentti_ei_kirjoita(monkeypatch):
    p, h = _perus(monkeypatch, esto=_Esto.USER)
    assert asyncio.run(h._laite_kaytto(_t()))["laite_kaytto"]["jo_tehty"] is True
    p2, h2 = _perus(monkeypatch)
    assert asyncio.run(h2._laite_kaytto(_t(poissa=False)))["laite_kaytto"]["jo_tehty"] is True
    assert p == [] and p2 == []


def test_vahvistus_omistaja_ja_tiedot(monkeypatch):
    p, h = _perus(monkeypatch)
    for tiedot, koodi, hh in ((_t(vahvistettu=None), "vahvistus_tarvitaan", h), (_t(vahvistettu="kyllä"), "vahvistus_tarvitaan", h),
                              (_t(), "vain_omistaja", _h(h.hass, jaettu=lambda _e: True)),
                              (_t(poissa="kyllä"), "laite_ei_kelpaa", h), (_t(integraatio=""), "laite_ei_kelpaa", h),
                              (_t(integraatio="Sensibo!"), "laite_ei_kelpaa", h), (_t(laite_id="x"), "laitetta_ei_loydy", h)):
        with pytest.raises(hallinta.Hylatty, match=koodi):
            asyncio.run(hh._laite_kaytto(tiedot))
    assert p == []


def test_ei_radioita_eika_klevran_omaa(monkeypatch):
    for domain in ("zha", "zwave_js", "otbr", "thread", "klevra", "hassio"):
        p, h = _perus(monkeypatch, entryt={"e1": N(domain=domain)})
        with pytest.raises(hallinta.Hylatty, match="laite_suojattu"):
            asyncio.run(h._laite_kaytto(_t(integraatio=domain)))
        assert p == []


def test_vain_pyydetyn_integraation_laite(monkeypatch):
    p, h = _perus(monkeypatch, laite_entryt=("e2",))                    # laite on ZHA:n, pyydetty sensibo
    with pytest.raises(hallinta.Hylatty, match="laite_ei_integraatiolla"):
        asyncio.run(h._laite_kaytto(_t()))
    p, h = _perus(monkeypatch, laite_entryt=("e1", "e2"))               # laite kuuluu myös toiselle integraatiolle
    with pytest.raises(hallinta.Hylatty, match="laite_usean_integraation"):
        asyncio.run(h._laite_kaytto(_t()))
    assert p == []


def test_ei_ylikirjoita_muuta_poiskytkentaa(monkeypatch):
    for esto in (_Esto.INTEGRATION, _Esto.CONFIG_ENTRY):
        for poissa in (True, False):
            p, h = _perus(monkeypatch, esto=esto)
            with pytest.raises(hallinta.Hylatty, match="laite_poissa_muusta_syysta"):
                asyncio.run(h._laite_kaytto(_t(poissa=poissa)))
            assert p == []


def test_laitteet_kertovat_poiskytkennan(monkeypatch):
    p, hass = _ymparisto(monkeypatch, {"d1": _laite("d1", ("e1",), _Esto.USER), "d2": _laite("d2", ("e1",))}, {"e1": N(domain="sensibo")})
    r = asyncio.run(_h(hass)._laitteet({}))["laitteet"]
    kartta = {x["id"]: x for x in r}
    assert kartta["d1"]["poissa_kaytosta"] is True and kartta["d1"]["poissa_syy"] == "user"
    assert kartta["d2"]["poissa_kaytosta"] is False and kartta["d2"]["poissa_syy"] is None


def test_toiminto_listalla_ja_suojatut():
    const = _lataa("const")
    assert "laite_kaytto" in const.HALLINTA_TOIMINNOT and {"zha", "zwave_js", "otbr", "thread"} <= set(const.LAITE_KAYTTO_SUOJATUT)


def test_oma_koti_ilman_rajausta_sallii(monkeypatch):
    """🔴 1.110.0: silta antaa `jaettu`-funktion aina. Ilman «Jaettavat laitteet» -suodatinta toiminto sallitaan (Niko 19.12.2026)."""
    p, h = _perus(monkeypatch)
    h.jaettu = lambda _e: True
    h.rajattu = lambda: False
    assert asyncio.run(h._laite_kaytto(_t()))["laite_kaytto"]
    h.rajattu = lambda: True
    with pytest.raises(hallinta.Hylatty, match="vain_omistaja"):
        asyncio.run(h._laite_kaytto(_t()))


def test_silta_antaa_rajauksen_suodattimesta():
    lahde = open(__import__("pathlib").Path(hallinta.__file__).with_name("__init__.py"), encoding="utf-8").read()
    assert "rajattu=lambda: bool(self.suodatin)" in lahde
