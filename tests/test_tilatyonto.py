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


def test_saadin_tyonnetaan_heti_laturin_virta():
    """Home 10, testikoti 24.12.2026: laturin virta (`number`) näkyi palvelimelle vasta seuraavassa kodin kuvassa (~40 s) → «ei kuitattu»."""
    for eid in ("number.laturi_virta", "input_number.virta", "select.tila", "input_select.tila"):
        assert T.merkittava(S(eid, "6"), S(eid, "16")), eid
        assert not T.merkittava(S(eid, "6"), S(eid, "6")), eid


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


def test_liike_ja_turvatunnistin_tyonnetaan_muu_binary_sensor_ei():
    """Home 7, Home 1 20.12.2026: «kun liiketunnistin sytyttää valon se ei näy sovelluksessa». Turvatunnistimet: Home 1 23.12.2026."""
    for luokka in ("motion", "occupancy", "presence", "door", "window", "opening", "garage_door", "moisture", "smoke", "gas", "carbon_monoxide",
                   "safety", "problem", "tamper", "sound", "lock"):
        assert T.merkittava(S("binary_sensor.liike", "off", device_class=luokka), S("binary_sensor.liike", "on", device_class=luokka))
    for luokka in ("battery", "battery_charging", "running", "update", "power", "plug", "light", None):
        assert not T.merkittava(S("binary_sensor.y", "off", device_class=luokka), S("binary_sensor.y", "on", device_class=luokka))
    assert not T.merkittava(S("binary_sensor.x", "off", device_class="connectivity"), S("binary_sensor.x", "on", device_class="connectivity"))
    assert not T.merkittava(S("binary_sensor.liike", "on", device_class="motion"), S("binary_sensor.liike", "on", device_class="motion"))
    assert not T.merkittava(None, S("binary_sensor.liike", "on", device_class="motion"))
    assert not T.merkittava(S("sensor.liike", "0", device_class="motion"), S("sensor.liike", "1", device_class="motion"))


def test_turvatunnistin_menee_tayden_jonon_ohi():
    t = T.Tyonto(nyt=lambda: 0.0)
    for i in range(300):
        t.tapahtuma(f"alight.l{i:03d}")
    vuoto = S("binary_sensor.vuoto", "on", device_class="moisture")
    assert T.turva(vuoto) and T.turva(S("lock.ovi", "unlocked")) and not T.turva(S("light.a", "on"))
    t.tapahtuma("binary_sensor.vuoto", T.turva(vuoto))
    era = t.pura()
    assert era[0] == "binary_sensor.vuoto" and len(era) == T.KERRALLA and "binary_sensor.vuoto" not in t.pura()


def M(arvo, luokka="temperature", yks="°C", eid="sensor.x"):
    return S(eid, str(arvo), device_class=luokka, unit_of_measurement=yks)


def _kooste():
    aika = [100.0]
    return T.Arvokooste(nyt=lambda: aika[0]), aika


def test_arvot_vain_merkittava_muutos_edelliseen_lahetettyyn():
    k, aika = _kooste()
    assert k.tapahtuma(M(21.0), M(21.1)) is None and k.pura() == []
    assert k.tapahtuma(M(21.1), M(21.2)) == T.KOOSTE_S       # hidas nousu: 21,0 → 21,2 vaikka askel on 0,1
    assert k.pura() == ["sensor.x"]
    aika[0] += 60
    assert k.tapahtuma(M(21.2), M(21.1)) is None and k.tapahtuma(M(21.1), M(21.3)) is None    # värinä 21,2:n ympärillä


def test_arvot_enintaan_yksi_tyonto_kymmenessa_sekunnissa():
    k, aika = _kooste()
    tyonnot, erapaiva, w = 0, None, 100.0
    for _ in range(600):                                      # tehomittari muuttuu joka sekunti 10 min ajan
        u = 3000.0 - w
        v = k.tapahtuma(M(w, "power", "W"), M(u, "power", "W"))
        w = u
        if v is not None:
            erapaiva = aika[0] + v
        aika[0] += 1
        if erapaiva is not None and aika[0] >= erapaiva:
            tyonnot += bool(k.pura())
            j = k.jatka()
            erapaiva = None if j is None else aika[0] + j
    assert 0 < tyonnot <= 61


def test_arvot_kynnykset_yksikot_ja_roskat():
    def lahtee(a, b, luokka, yks):
        return _kooste()[0].tapahtuma(M(a, luokka, yks), M(b, luokka, yks)) is not None
    assert lahtee(1.0, 1.1, "power", "kW") and not lahtee(1.0, 1.01, "power", "kW")
    assert lahtee(0, 25, "power", "W") and not lahtee(5000, 5200, "power", "W") and lahtee(5000, 5300, "power", "W")
    assert lahtee(50, 51, "humidity", "%") and not lahtee(50, 50.5, "humidity", "%")
    assert lahtee(70, 70.4, "temperature", "°F") and not lahtee(70, 70.3, "temperature", "°F")
    # ⚡ Vaihevirrat ja laturin virta: palvelimen kuormanhallinta ei saa jäädä koko kuvan varaan
    assert lahtee(10, 11.1, "current", "A") and not lahtee(10, 10.9, "current", "A") and lahtee(10000, 11100, "current", "mA")
    assert not lahtee(1, 100, "energy", "kWh") and not lahtee(1, 100, "voltage", "V")
    k, _ = _kooste()
    assert k.tapahtuma(M(20), M("unavailable")) is None and k.tapahtuma(None, M(20)) is None and k.tapahtuma(M(20), M("nan")) is None
    assert k.tapahtuma(M("unavailable"), M(20)) == T.KOOSTE_S    # palasi yhteyteen


def test_arvot_era_ja_jarjestys():
    k, _ = _kooste()
    for i in reversed(range(30)):
        k.tapahtuma(M(20, eid=f"sensor.s{i:02d}"), M(22, eid=f"sensor.s{i:02d}"))
    era = k.pura()
    assert len(era) == T.KERRALLA and era[0] == "sensor.s29" and k.jatka() == T.ARVO_VALI_S and len(k.pura()) == 10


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
