"""🧩 Pois päältä olevat entiteetit ja «Ota käyttöön» (HALLINTA 75, Tekniset tiedot erä 3, Niko 18.12.2026 Vallox).

Vain integraation oma oletus (disabled_by=integration) saa ottaa käyttöön; käyttäjän poiskytkentää ei ylikirjoiteta.
Vahvistus pakollinen ja vain omistaja (ei jaettu koti)."""
import asyncio
import sys
import types
from types import SimpleNamespace as N

import pytest

from test_silta import hallinta


def _ymparisto(monkeypatch, rivit):
    erm, drm = types.ModuleType("homeassistant.helpers.entity_registry"), types.ModuleType("homeassistant.helpers.device_registry")
    paivitetty = []
    reg = N(async_get=lambda eid: next((r for r in rivit if r.entity_id == eid), None),
            async_update_entity=lambda eid, **kw: paivitetty.append((eid, kw)))
    erm.async_get = lambda _h: reg
    erm.async_entries_for_device = lambda _r, d, include_disabled_entities=False: [r for r in rivit if r.device_id == d] if include_disabled_entities else []
    drm.async_get = lambda _h: N(async_get=lambda d: N(id=d) if d == "d1" else None)
    apu = types.ModuleType("homeassistant.helpers")
    apu.entity_registry, apu.device_registry = erm, drm
    for nimi, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu),
                    ("homeassistant.helpers.entity_registry", erm), ("homeassistant.helpers.device_registry", drm)):
        monkeypatch.setitem(sys.modules, nimi, m)
    return paivitetty


def _rivi(eid, syy, nimi=None, avain=None):
    return N(entity_id=eid, device_id="d1", disabled_by=syy, name=None, original_name=nimi, platform="vallox", translation_key=avain)


def _h(jaettu=None):
    h = hallinta.Hallinta(N(states=N(get=lambda _e: None)))
    h.jaettu = jaettu
    return h


def test_listaa_vain_poissa_olevat_ja_merkitsee_ottokelpoiset(monkeypatch):
    _ymparisto(monkeypatch, [_rivi("sensor.a", "integration", "Jäteilma"), _rivi("sensor.b", "user", "Käyttäjän"), _rivi("sensor.c", None, "Päällä")])
    r = asyncio.run(_h()._entiteetit_poissa({"laite_id": "d1"}))["entiteetit_poissa"]
    assert [x["entiteetti"] for x in r] == ["sensor.a", "sensor.b"]
    assert r[0]["voi_ottaa_kayttoon"] is True and r[1]["voi_ottaa_kayttoon"] is False


def test_rivilla_on_integraation_avain_eika_nimea_tarvita_tunnistukseen(monkeypatch):
    """Lämpöpumpun pois olevat mittaukset (30.12.2026): palvelin sallii käyttöönoton vain integraation avaimen perusteella."""
    kayttajan = _rivi("sensor.oma", "integration", "Heating electricity consumption this month")
    kayttajan.name = "Oma nimi"
    vanha = N(entity_id="sensor.vanha", device_id="d1", disabled_by="integration", name=None, original_name="Ilman kenttää", platform="vicare")
    _ymparisto(monkeypatch, [_rivi("sensor.a", "integration", "Lämmityksen sähkö tässä kuussa", "energy_summary_consumption_heating_currentmonth"), kayttajan, vanha])
    r = {x["entiteetti"]: x for x in asyncio.run(_h()._entiteetit_poissa({"laite_id": "d1"}))["entiteetit_poissa"]}
    assert r["sensor.a"]["avain"] == "energy_summary_consumption_heating_currentmonth"
    assert r["sensor.oma"]["avain"] == "" and r["sensor.oma"]["nimi"] == "Oma nimi"       # avaimeton: tyhjä, ei arvattu nimestä
    assert r["sensor.vanha"]["avain"] == ""                                              # rekisteririvi ilman kenttää ei kaada listaa
    assert all(set(x) == {"entiteetti", "nimi", "alusta", "syy", "voi_ottaa_kayttoon", "avain"} for x in r.values())   # ei tunnisteita (unique_id, sarjanumero)


def test_ota_kayttoon_vaatii_vahvistuksen_ja_omistajan(monkeypatch):
    p = _ymparisto(monkeypatch, [_rivi("sensor.a", "integration")])
    for tiedot, koodi, h in (({"entiteetti": "sensor.a"}, "vahvistus_tarvitaan", _h()),
                             ({"entiteetti": "sensor.a", "vahvistettu": "kyllä"}, "vahvistus_tarvitaan", _h()),
                             ({"entiteetti": "sensor.a", "vahvistettu": True}, "vain_omistaja", _h(jaettu=lambda _e: True))):
        with pytest.raises(hallinta.Hylatty, match=koodi):
            asyncio.run(h._entiteetti_ota_kayttoon(tiedot))
    assert p == []


def test_ota_kayttoon_vain_integraation_oletus(monkeypatch):
    p = _ymparisto(monkeypatch, [_rivi("sensor.a", "integration"), _rivi("sensor.b", "user"), _rivi("sensor.c", None)])
    t = asyncio.run(_h()._entiteetti_ota_kayttoon({"entiteetti": "sensor.a", "vahvistettu": True}))
    assert t["entiteetti_ota_kayttoon"]["jo_kaytossa"] is False and p == [("sensor.a", {"disabled_by": None})]
    with pytest.raises(hallinta.Hylatty, match="entiteetti_ei_integraation_poissa"):
        asyncio.run(_h()._entiteetti_ota_kayttoon({"entiteetti": "sensor.b", "vahvistettu": True}))
    assert asyncio.run(_h()._entiteetti_ota_kayttoon({"entiteetti": "sensor.c", "vahvistettu": True}))["entiteetti_ota_kayttoon"]["jo_kaytossa"] is True
    with pytest.raises(hallinta.Hylatty, match="laitetta_ei_loydy"):
        asyncio.run(_h()._entiteetti_ota_kayttoon({"entiteetti": "sensor.z", "vahvistettu": True}))
    with pytest.raises(hallinta.Hylatty, match="laite_ei_kelpaa"):
        asyncio.run(_h()._entiteetti_ota_kayttoon({"entiteetti": "Väärä", "vahvistettu": True}))
    assert p == [("sensor.a", {"disabled_by": None})]          # mitään muuta ei muutettu


def test_toiminnot_listalla():
    const = __import__("test_silta")._lataa("const")
    assert {"entiteetit_poissa", "entiteetti_ota_kayttoon"} <= set(const.HALLINTA_TOIMINNOT)
