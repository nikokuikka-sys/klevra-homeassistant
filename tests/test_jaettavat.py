"""1.39.0: «Jaettavat laitteet» sovelluksesta (Niko 15.12.2026: «joulukuusi joka on pistorasia plugi ei näy»)."""
import asyncio
import types

from test_silta import hallinta  # sama lataus kuin muissa testeissä (ilman Home Assistantia)


class Tila:
    def __init__(self, eid, **a):
        self.entity_id = eid
        self.attributes = a


def _h(suodatin, tilat):
    paivitykset, ajastetut = [], []
    hass = types.SimpleNamespace(
        states=types.SimpleNamespace(get={t.entity_id: t for t in tilat}.get, async_all=lambda: list(tilat)),
        config_entries=types.SimpleNamespace(async_update_entry=lambda e, options: paivitykset.append(options)),
        loop=types.SimpleNamespace(call_later=lambda s, f: (ajastetut.append(s), f())),
    )
    h = hallinta.Hallinta(hass)
    h.entry = types.SimpleNamespace(options={"entiteetit": list(suodatin), "tehot": {"light.a": 9}})
    return h, paivitykset


def test_ehdokas_pistorasia_kylla_klevran_oma_ja_tavallinen_sensori_ei():
    h, _ = _h(["light.a"], [])
    assert h._jaettava_ehdokas(Tila("switch.joulukuusi"))
    assert not h._jaettava_ehdokas(Tila("sensor.klevra_puhallin_x_tila"))
    assert not h._jaettava_ehdokas(Tila("sensor.tyotaso_arvioitu_teho", arvio=True))
    assert h._jaettava_ehdokas(Tila("sensor.kylpy_kosteus", device_class="humidity"))
    assert not h._jaettava_ehdokas(Tila("sensor.wifi_signaali", device_class="signal_strength"))


def test_jaa_lisaa_listaan_ja_sailyttaa_muut_asetukset():
    h, paiv = _h(["light.a"], [Tila("switch.joulukuusi"), Tila("light.a")])
    r = asyncio.run(h._jaa({"entiteetit": ["switch.joulukuusi"]}))["jaettavat"]
    assert r["lisatty"] == 1 and r["jaetut"] == 2
    assert paiv[-1]["entiteetit"] == ["light.a", "switch.joulukuusi"] and paiv[-1]["tehot"] == {"light.a": 9}


def test_jaa_ei_tyhjenna_listaa_eika_ota_kelvotonta():
    h, _ = _h(["light.a"], [Tila("light.a"), Tila("sensor.wifi", device_class="signal_strength")])
    for tiedot, syy in (({"poista": ["light.a"]}, "viimeista_ei_voi_poistaa"),
                        ({"entiteetit": ["sensor.wifi"]}, "laite_ei_jaettavissa"),
                        ({"entiteetit": ["switch.puuttuu"]}, "laitetta_ei_loydy"),
                        ({}, "jaettavia_ei_valittu")):
        try:
            asyncio.run(h._jaa(tiedot))
            raise AssertionError(tiedot)
        except hallinta.Hylatty as v:
            assert str(v) == syy


def test_ilman_rajausta_kaikki_jo_jaettu():
    h, paiv = _h([], [Tila("switch.joulukuusi")])
    assert asyncio.run(h._jaetut({}))["jaettavat"]["rajattu"] is False
    assert asyncio.run(h._jaa({"entiteetit": ["switch.joulukuusi"]}))["jaettavat"]["lisatty"] == 0 and not paiv


def test_jaa_kaikki_poistaa_rajauksen_ja_sailyttaa_muut():
    h, paiv = _h(["light.a"], [Tila("light.a")])
    r = asyncio.run(h._jaa({"kaikki": True}))["jaettavat"]
    assert r["rajattu"] is False and r["kaikki"] is True
    assert paiv[-1]["entiteetit"] == [] and paiv[-1]["tehot"] == {"light.a": 9}
    h2, paiv2 = _h([], [])
    assert asyncio.run(h2._jaa({"kaikki": True}))["jaettavat"]["rajattu"] is False and not paiv2
