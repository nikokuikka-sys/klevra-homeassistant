"""⚡ 1.65.0 tilan työntö heti: rajaus, kooste ja tahti (Home 1 16.12.2026). Ilman Home Assistantia."""
import pathlib
import types

from test_silta import _lataa

T = _lataa("tilatyonto")


def S(eid, tila, **attr):
    return types.SimpleNamespace(entity_id=eid, state=tila, attributes=attr)


def test_ohjattavan_laitteen_tila_ja_tavoite_tyonnetaan():
    assert T.merkittava(S("climate.wc", "heat", temperature=25), S("climate.wc", "heat", temperature=25.5))
    assert T.merkittava(S("light.k", "off"), S("light.k", "on"))
    assert T.merkittava(S("light.k", "on", brightness=100), S("light.k", "on", brightness=150))


def test_anturit_pelkka_mittaus_ja_uusi_entiteetti_eivat_tyonna():
    assert not T.merkittava(S("sensor.teho", "100"), S("sensor.teho", "120"))
    assert not T.merkittava(S("binary_sensor.liike", "off"), S("binary_sensor.liike", "on"))
    assert not T.merkittava(S("climate.wc", "heat", current_temperature=25.1), S("climate.wc", "heat", current_temperature=25.2))
    assert not T.merkittava(None, S("light.uusi", "on")) and not T.merkittava(S("light.k", "on"), None)


def test_kooste_ja_tahti_enintaan_yksi_tyonto_kahdessa_sekunnissa():
    aika = [100.0]
    t = T.Tyonto(nyt=lambda: aika[0])
    assert t.tapahtuma("light.a") == T.KOOSTE_S          # ensimmäinen: 0,5 s kooste
    assert t.tapahtuma("light.b") is None                 # sama purku
    assert t.pura() == ["light.a", "light.b"] and t.jatka() is None
    aika[0] += 0.3
    v = t.tapahtuma("light.c")
    assert abs(v - (T.VALI_S - 0.3)) < 1e-9               # tahti: ei ennen kuin 2 s edellisestä
    t.pura()
    aika[0] += 5
    assert t.tapahtuma("light.d") == T.KOOSTE_S           # pitkä tauko edellisestä työnnöstä → taas 0,5 s


def test_tulva_jaetaan_eriin_eika_jono_kasva_rajatta():
    t = T.Tyonto(nyt=lambda: 0.0)
    for i in range(500):
        t.tapahtuma(f"light.l{i:03d}")
    assert len(t.odottavat) == 200
    era = t.pura()
    assert len(era) == T.KERRALLA and t.jatka() == T.VALI_S and t.jatka() is None


def test_silta_kytkee_kuuntelijan_callbackina_ja_perii_kahvan():
    lahde = (pathlib.Path(__file__).parent.parent / "custom_components/klevra/__init__.py").read_text()
    assert "_kytke_tilatyonto(hass, entry, silta)" in lahde
    assert "@callback\n    def _muutos(ev):" in lahde
    assert 'entry.async_on_unload(hass.bus.async_listen("state_changed", _muutos))' in lahde and "entry.async_on_unload(_lopeta)" in lahde
    assert "await silta.laheta_heti(eidit)" in lahde


def test_liike_ja_lasnaolotunnistin_tyonnetaan_muu_binary_sensor_ei():
    """Home 7, Home 1 20.12.2026: «kun liiketunnistin sytyttää valon se ei näy sovelluksessa». Vain motion/occupancy/presence."""
    for luokka in ("motion", "occupancy", "presence"):
        assert T.merkittava(S("binary_sensor.liike", "off", device_class=luokka), S("binary_sensor.liike", "on", device_class=luokka))
    assert not T.merkittava(S("binary_sensor.ovi", "off", device_class="door"), S("binary_sensor.ovi", "on", device_class="door"))
    assert not T.merkittava(S("binary_sensor.x", "off", device_class="connectivity"), S("binary_sensor.x", "on", device_class="connectivity"))
    assert not T.merkittava(S("binary_sensor.liike", "on", device_class="motion"), S("binary_sensor.liike", "on", device_class="motion"))
    assert not T.merkittava(None, S("binary_sensor.liike", "on", device_class="motion"))
    assert not T.merkittava(S("sensor.liike", "0", device_class="motion"), S("sensor.liike", "1", device_class="motion"))


def test_ovikellon_painallus_tyonnetaan_heti_liike_ja_kaukosaadin_ei():
    """Niko 22.12.2026, «Joku on ovella»: painallus ei saa odottaa kierrosta. Tapahtuman tila on sen aikaleima."""
    a, b = "2026-12-22T16:00:00+00:00", "2026-12-22T16:32:00+00:00"
    assert T.merkittava(S("event.ovi", a, event_type="ding"), S("event.ovi", b, event_type="ding"))
    assert T.merkittava(S("event.ovi", a), S("event.ovi", b, device_class="doorbell", event_type="press"))
    assert T.merkittava(S("event.ovi", "unknown"), S("event.ovi", b, event_type="ding"))
    assert not T.merkittava(S("event.ovi", a), S("event.ovi", b, event_type="motion"))
    assert not T.merkittava(S("event.ovi", a), S("event.ovi", b, device_class="doorbell", event_type="motion"))
    assert not T.merkittava(S("event.kaukosaadin", a), S("event.kaukosaadin", b, event_type="press", device_class="button"))
    assert not T.merkittava(S("event.ovi", b, event_type="ding"), S("event.ovi", b, event_type="ding"))
    assert not T.merkittava(S("event.ovi", b, event_type="ding"), S("event.ovi", "unavailable", event_type="ding", device_class="doorbell"))
