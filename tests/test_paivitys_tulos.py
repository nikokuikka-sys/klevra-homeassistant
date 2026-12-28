"""⬆️ Päivityksen asennuksen lopputulos ja «Päivitä kaikki» (Home 5, Niko build 1183: «Päivitä» ei vienyt laitetta uuteen versioon).

Juurisyy: `update.install` ajettiin `blocking=False`, joten HA:n virhe nielaistiin ja tehtävä näytti «valmis». Nyt asennus ajetaan
taustatehtävässä `blocking=True` ja onnistuminen vaatii, että asennettu versio on tavoiteversio."""
import asyncio
import types

import pytest

from test_silta import _lataa, hallinta

PT = _lataa("paivitystulos")
E = "update.lk_lammitin_firmware"
E2 = "update.lk_sauna_firmware"
E3 = "update.vapaa_firmware"


class Tila:
    def __init__(self, eid, state, **a):
        self.entity_id, self.state, self.attributes = eid, state, a


def fw(eid, ennen="2.1.1", uusin="2.2.0", features=1 | 4 | 16, tila="on"):
    return Tila(eid, tila, title="Shelly", installed_version=ennen, latest_version=uusin, supported_features=features)


class Palvelut:
    """update.install: `kaytos` päättää, mitä tapahtuu (onnistuu ja versio vaihtuu / virhe / versio ei vaihdu)."""

    def __init__(self, tilat, kaytos):
        self.tilat, self.kaytos, self.kutsut = tilat, kaytos, []

    async def async_call(self, d, p, data, blocking=False):
        self.kutsut.append((d, p, dict(data), blocking))
        if (d, p) != ("update", "install"):
            return
        eid = data["entity_id"]
        k = self.kaytos.get(eid, "ok")
        if isinstance(k, Exception):
            raise k
        if k == "ok":
            self.tilat[eid].attributes["installed_version"] = self.tilat[eid].attributes["latest_version"]
            self.tilat[eid].state = "off"


def _koti(tilat, kaytos=None):
    s = {t.entity_id: t for t in tilat}
    hass = types.SimpleNamespace(states=types.SimpleNamespace(get=s.get, async_all=lambda d=None: list(s.values())), services=None)
    hass.services = Palvelut(s, kaytos or {})
    h = hallinta.Hallinta(hass)
    return h, hass


async def _valmis(h, eid, kierroksia=2000):
    for _ in range(kierroksia):
        if not h._paivitystulokset().kaynnissa(eid):
            return h._paivitystulokset().hae(eid)
        await asyncio.sleep(0.001)
    raise AssertionError("asennus ei valmistunut")


@pytest.fixture(autouse=True)
def _nopea(monkeypatch):
    monkeypatch.setattr(PT, "VARMISTUS_VALI_S", 0)
    monkeypatch.setattr(PT, "VARMISTUS_ODOTUS_S", 0)


# ── syykoodit ────────────────────────────────────────────────────────────────

def test_syykoodit_eivat_sisalla_tekstia():
    class HassVirhe(Exception):
        pass

    assert PT.syykoodi(asyncio.TimeoutError()) == "aikaraja"
    assert PT.syykoodi(HassVirhe("Device is sleeping (battery powered)")) == "laite_nukkuu"
    assert PT.syykoodi(HassVirhe("Connection refused to 192.168.1.50")) == "laite_ei_vastaa"
    assert PT.syykoodi(HassVirhe("401 Unauthorized")) == "tunnistautuminen"
    assert PT.syykoodi(HassVirhe("OTA update failed")) == "asennus_epaonnistui"
    assert PT.syykoodi(None) == "asennus_epaonnistui"
    assert all(PT.syykoodi(HassVirhe(x)) in PT.SYYT for x in ("a", "timeout", "offline", "auth failed"))


def test_tulokset_kaynnissa_ja_loppu():
    t = PT.Tulokset()
    assert t.alku(E, "2.1.1", "2.2.0", 100) is True and t.kaynnissa(E)
    assert t.alku(E, "2.1.1", "2.2.0", 101) is False                 # sama entiteetti ei kahta kertaa
    t.loppu(E, False, "tuntematon_syy", 110)
    r = t.hae(E)
    assert r["tila"] == "epaonnistui" and r["syy"] == "asennus_epaonnistui" and r["paattyi"] == 110 and not t.kaynnissa(E)
    assert t.alku(E, "2.1.1", "2.2.0", 120) is True                  # uusi yritys sallittu epäonnistumisen jälkeen
    t.loppu(E, True, None, 130, "2.2.0")
    assert t.hae(E)["tila"] == "onnistui" and t.hae(E)["jalkeen"] == "2.2.0" and t.hae(E)["syy"] is None


# ── «varattu» ────────────────────────────────────────────────────────────────

def _v(*rivit):
    return PT.varattu([(e, s, a) for e, s, *a_ in rivit for a in [a_[0] if a_ else {}]])


def test_varattu_saannot():
    assert _v(("switch.k", "off"), ("sensor.lampo", "21")) is None
    assert _v(("switch.k", "on")) == "kaytossa"
    assert _v(("light.l", "on")) == "kaytossa"
    assert _v(("climate.c", "heat")) == "kaytossa" and _v(("climate.c", "off")) is None
    assert _v(("water_heater.w", "electric")) == "kaytossa"
    assert _v(("cover.c", "open")) is None and _v(("cover.c", "opening")) == "kaytossa"
    assert _v(("sensor.teho", "1500", {"device_class": "power", "unit_of_measurement": "W"})) == "kuormaa"
    assert _v(("sensor.teho", "1.2", {"device_class": "power", "unit_of_measurement": "kW"})) == "kuormaa"
    assert _v(("sensor.teho", "2", {"device_class": "power", "unit_of_measurement": "W"})) is None
    assert _v(("sensor.lampo", "999", {"device_class": "temperature"})) is None


def test_varattu_fail_closed():
    assert PT.varattu([]) == "tila_ei_tiedossa" and PT.varattu(None) == "tila_ei_tiedossa"
    assert _v(("switch.k", "unknown")) == "tila_ei_tiedossa"
    assert _v(("switch.k", "unavailable")) == "ei_tavoitettavissa"
    assert _v(("switch.k", "unavailable"), ("light.l", "on")) == "kaytossa"        # varmin syy voittaa


# ── yksittäinen asennus ──────────────────────────────────────────────────────

def test_onnistunut_asennus_kirjataan_vasta_kun_versio_vaihtui():
    async def aja():
        h, hass = _koti([fw(E)])
        ok, t = await h.suorita("paivita", {"entiteetti": E})
        assert ok and t["aloitettu"] == E
        tulos = await _valmis(h, E)
        assert tulos["tila"] == "onnistui" and tulos["jalkeen"] == "2.2.0" and tulos["ennen"] == "2.1.1"
        assert hass.services.kutsut[0][3] is True                                    # blocking=True (ei ammu ja unohda)
    asyncio.run(aja())


def test_ha_virhe_nakyy_syykoodina_eika_osoitteena():
    async def aja():
        h, _ = _koti([fw(E)], {E: Exception("Connection refused 192.168.1.50")})
        await h.suorita("paivita", {"entiteetti": E})
        tulos = await _valmis(h, E)
        assert tulos["tila"] == "epaonnistui" and tulos["syy"] == "laite_ei_vastaa"
        assert "192" not in str(tulos)
    asyncio.run(aja())


def test_palvelukutsu_palaa_mutta_versio_ei_vaihdu():
    async def aja():
        h, _ = _koti([fw(E)], {E: "ei_muutosta"})
        await h.suorita("paivita", {"entiteetti": E})
        tulos = await _valmis(h, E)
        assert tulos["tila"] == "epaonnistui" and tulos["syy"] == "versio_ei_vaihtunut" and tulos["jalkeen"] == "2.1.1"
    asyncio.run(aja())


def test_hidas_laite_paivittyy_yha_ei_ole_virhe(monkeypatch):
    """Matter-pistorasia: palvelukutsu palaa, mutta laite kertoo päivittyvänsä yhä. Tulos vasta, kun se on valmis."""
    async def aja():
        h, hass = _koti([fw(E)], {E: "ei_muutosta"})
        a = hass.states.get(E).attributes
        a["in_progress"] = True
        await h.suorita("paivita", {"entiteetti": E})
        for _ in range(20):
            await asyncio.sleep(0.001)
        assert h._paivitystulokset().kaynnissa(E)
        a["installed_version"], a["in_progress"] = a["latest_version"], False
        assert (await _valmis(h, E))["tila"] == "onnistui"
        # sama jumittunut laite: yläraja lopettaa odotuksen
        monkeypatch.setattr(PT, "AIKARAJA_S", 0)
        h, hass = _koti([fw(E)], {E: "ei_muutosta"})
        hass.states.get(E).attributes["in_progress"] = True
        h._paivitystulokset().alku(E, "2.1.1", "2.2.0", 1)
        monkeypatch.setattr(asyncio, "wait_for", _heti)
        await h._asenna(E, {"entity_id": E})
        assert h._paivitystulokset().hae(E)["syy"] == "versio_ei_vaihtunut"
    asyncio.run(aja())


async def _heti(coro, _aika):
    return await coro


def test_aikaraja_on_syy_aikaraja(monkeypatch):
    async def aja():
        h, hass = _koti([fw(E)])

        async def jaa(*a, **k):
            await asyncio.sleep(10)
        hass.services.async_call = jaa
        monkeypatch.setattr(PT, "AIKARAJA_S", 0.01)
        await h.suorita("paivita", {"entiteetti": E})
        assert (await _valmis(h, E))["syy"] == "aikaraja"
    asyncio.run(aja())


def test_ei_asennettavissa_hylataan_heti_ja_puuttuva_tieto_ei_estä():
    async def aja():
        h, hass = _koti([fw(E, features=16)])
        ok, t = await h.suorita("paivita", {"entiteetti": E})
        assert not ok and t["syy"] == "ei_asennettavissa" and hass.services.kutsut == []
        vanha = Tila(E2, "on", latest_version="2", installed_version="1")                  # ei supported_features lainkaan
        h2, hass2 = _koti([vanha])
        ok, _ = await h2.suorita("paivita", {"entiteetti": E2})
        assert ok and hass2.services.kutsut
    asyncio.run(aja())


def test_kaksi_yhtaaikaista_asennusta_samalle_ei_sallita():
    async def aja():
        h, hass = _koti([fw(E)])

        async def hidas(d, p, data, blocking=False):
            await asyncio.sleep(0.05)
        hass.services.async_call = hidas
        ok, _ = await h.suorita("paivita", {"entiteetti": E})
        ok2, t2 = await h.suorita("paivita", {"entiteetti": E})
        assert ok and not ok2 and t2["syy"] == "asennus_kaynnissa"
    asyncio.run(aja())


def test_peruttu_tehtava_ei_jaa_kaynnissa_tilaan():
    h, hass = _koti([fw(E)])

    async def jaa(*a, **k):
        await asyncio.sleep(10)
    hass.services.async_call = jaa
    asyncio.run(h.suorita("paivita", {"entiteetti": E}))             # asyncio.run perutaan lopuksi taustatehtävä
    r = h._paivitystulokset().hae(E)
    assert r["tila"] == "epaonnistui" and r["syy"] == "peruttu"


class KopioPalvelut(Palvelut):
    """Kuten Home Assistant: toinen varmuuskopio samaan aikaan hylätään heti (kääritty virhe)."""

    def __init__(self, tilat, varattu=0):
        super().__init__(tilat, {})
        self.kesken, self.varattu, self.jarjestys, self.hylatty = False, varattu, [], 0

    async def async_call(self, d, p, data, blocking=False):
        if data.get("backup") and (self.kesken or self.varattu > 0):
            self.hylatty += 1
            self.varattu -= 1
            try:
                raise RuntimeError("Backup manager busy: create_backup")
            except RuntimeError as e:
                raise ValueError("Error creating backup") from e
        if data.get("backup"):
            self.kesken = True
            await asyncio.sleep(0.02)
            self.kesken = False
        self.jarjestys.append(data["entity_id"])
        await super().async_call(d, p, data, blocking)


def test_kolme_sovellusta_perakkain_napista_onnistuvat_jonossa(monkeypatch):
    """🔴 Niko 28.12.2026 klo 8.06: Kaiuttimet, Matter Server ja Music Assistant peräkkäin → kaksi hylättiin."""
    monkeypatch.setattr(PT, "KOPIO_VALI_S", 0)
    async def aja():
        h, hass = _koti([fw(e, features=1 | 4 | 8) for e in (E, E2, E3)])
        hass.services = KopioPalvelut(hass.services.tilat)
        for e in (E, E2, E3):
            await h._paivita({"entiteetti": e})
        await asyncio.sleep(0.005)
        t = h._paivitystulokset()
        assert [bool(t.hae(e).get("odottaa")) for e in (E, E2, E3)] == [False, True, True]
        loput = [await _valmis(h, e) for e in (E, E2, E3)]
        assert [x["tila"] for x in loput] == ["onnistui"] * 3 and not any("odottaa" in x for x in loput)
        assert hass.services.jarjestys == [E, E2, E3]
        assert hass.services.hylatty == 0                       # jono, ei uusintayrityksiä törmäyksen jälkeen
    asyncio.run(aja())


def test_muualta_aloitettu_varmuuskopio_odotetaan_ja_raja_kertoo_syyn(monkeypatch):
    monkeypatch.setattr(PT, "KOPIO_VALI_S", 0)
    async def aja(varattu):
        h, hass = _koti([fw(E, features=1 | 4 | 8)])
        hass.services = KopioPalvelut(hass.services.tilat, varattu)
        await h._paivita({"entiteetti": E})
        return await _valmis(h, E)
    assert asyncio.run(aja(3))["tila"] == "onnistui"
    monkeypatch.setattr(PT, "KOPIO_ODOTUS_S", -1)
    t = asyncio.run(aja(3))
    assert (t["tila"], t["syy"]) == ("epaonnistui", "varmuuskopio_kesken")


def test_jonossa_oleva_joka_paivittyi_muualta_on_onnistunut():
    async def aja():
        h, hass = _koti([fw(e, features=1 | 4 | 8) for e in (E, E2)])
        hass.services = KopioPalvelut(hass.services.tilat)
        await h._paivita({"entiteetti": E})
        await h._paivita({"entiteetti": E2})
        await asyncio.sleep(0.005)
        t = hass.states.get(E2)
        t.attributes["installed_version"], t.state = t.attributes["latest_version"], "off"
        assert (await _valmis(h, E2))["tila"] == "onnistui" and hass.services.jarjestys == [E]
    asyncio.run(aja())


def test_laitteen_paivitys_ei_odota_sovelluksen_kopiota():
    async def aja():
        h, hass = _koti([fw(E, features=1 | 4 | 8), fw(E2)])
        hass.services = KopioPalvelut(hass.services.tilat)
        await h._paivita({"entiteetti": E})
        await h._paivita({"entiteetti": E2})
        await _valmis(h, E2)
        assert h._paivitystulokset().kaynnissa(E)
        await _valmis(h, E)
    asyncio.run(aja())


def test_paivitykset_rivilla_asennettavissa_ja_asennus():
    async def aja():
        h, _ = _koti([fw(E), fw(E2, features=16)])
        await h.suorita("paivita", {"entiteetti": E})
        await _valmis(h, E)
        ok, t = await h.suorita("paivitykset", {})
        rivit = {r["entiteetti"]: r for r in t["paivitykset"]}
        assert rivit[E]["asennus"]["tila"] == "onnistui" and rivit[E]["asennettavissa"] is True
        assert rivit[E2]["asennettavissa"] is False and "asennus" not in rivit[E2]
    asyncio.run(aja())


# ── Päivitä kaikki ───────────────────────────────────────────────────────────

def _era_koti(kaytos=None):
    tilat = [fw(E), fw(E2), fw(E3), fw("update.vain_luku_firmware", features=16),
             fw("update.ajan_tasalla", "2.2.0", "2.2.0", tila="off"),
             Tila("update.home_assistant_core_update", "on", latest_version="2026.12.2", installed_version="2026.12.1", supported_features=1)]
    h, hass = _koti(tilat, kaytos)
    PV = _lataa("paivitysvahti")
    alku = PV.lue_rivit

    def ryhmilla(hass, tulokset=None, levylla=None):
        # Testissä ei ole rekisteriä (alusta puuttuu), joten HA:n oma rivi merkitään kuten rekisteri tekisi (platform hassio → «ha»).
        return [{**r, "ryhma": "ha"} if r["entiteetti"] == "update.home_assistant_core_update" else r for r in alku(hass, tulokset, levylla)]
    PV.lue_rivit = ryhmilla
    # laitteen muut entiteetit: E2:n kytkin on päällä (varattu), E:llä ja E3:lla ei kuormaa, vain luku -rivi ohitetaan ennen tilatarkistusta
    laitteet = {E: [("switch.lammitin", "off", {})], E2: [("switch.sauna", "on", {})], E3: [("switch.vapaa", "off", {})],
                "update.vain_luku_firmware": [("switch.x", "off", {})]}
    h._laitteen_tilat = lambda rivi: laitteet.get(rivi["entiteetti"], [])
    h._laitteen_kaikki_entiteetit = lambda rivi: [e for e, _t, _a in laitteet.get(rivi["entiteetti"], [])]
    return h, hass


async def _era_valmis(h):
    for _ in range(2000):
        t = (await h.suorita("paivita_era_tila", {}))[1]
        if t["tila"] == "valmis":
            return t
        await asyncio.sleep(0.001)
    raise AssertionError("erä ei valmistunut")


def test_paivita_kaikki_ajaa_vapaat_peräkkäin_ja_ohittaa_varatut_ja_kelpaamattomat():
    async def aja():
        h, hass = _era_koti()
        ok, t = await h.suorita("paivita_kaikki", {})
        assert ok and t["kohteita"] == 2 and t["tila"] == "kaynnissa"
        syyt = {o["entiteetti"]: o["syy"] for o in t["ohitetut"]}
        assert syyt == {E2: "kaytossa", "update.vain_luku_firmware": "ei_asennettavissa"}
        lopuksi = await _era_valmis(h)
        assert [x["entiteetti"] for x in lopuksi["tulokset"]] == [E, E3]                 # peräkkäin, vain vapaat
        assert all(x["tila"] == "onnistui" for x in lopuksi["tulokset"])
        asennetut = [k[2]["entity_id"] for k in hass.services.kutsut if k[1] == "install"]
        assert asennetut == [E, E3]                                                       # HA:n päivitystä ja varattua ei kosketa
        assert all(k[3] is True for k in hass.services.kutsut)
    asyncio.run(aja())


def test_era_tarkistaa_varatun_uudelleen_juuri_ennen_asennusta():
    async def aja():
        h, hass = _era_koti()
        tila = {"vapaa": True}
        h._laitteen_tilat = lambda rivi: [("switch.x", "off" if (rivi["entiteetti"] != E3 or tila["vapaa"]) else "on", {})]
        oikea = hass.services.async_call

        async def kutsu(d, p, data, blocking=False):
            tila["vapaa"] = False                    # kun ensimmäinen asennus on käynnissä, E3:n kytkin menee päälle
            await oikea(d, p, data, blocking)
        hass.services.async_call = kutsu
        ok, t = await h.suorita("paivita_kaikki", {"entiteetit": [E, E3]})
        lopuksi = await _era_valmis(h)
        e3 = [x for x in lopuksi["tulokset"] if x["entiteetti"] == E3][0]
        assert e3["tila"] == "ohitettu" and e3["syy"] == "kaytossa"
        assert [k[2]["entity_id"] for k in hass.services.kutsut] == [E]
    asyncio.run(aja())


def test_era_virhe_yhdelle_ei_pysayta_muita():
    async def aja():
        h, _ = _era_koti({E: Exception("OTA update failed")})
        await h.suorita("paivita_kaikki", {})
        lopuksi = await _era_valmis(h)
        tilat = {x["entiteetti"]: x["tila"] for x in lopuksi["tulokset"]}
        assert tilat == {E: "epaonnistui", E3: "onnistui"}
    asyncio.run(aja())


def test_kaksi_erää_yhtaaikaa_ei_sallita_ja_rajaus_toimii():
    async def aja():
        h, hass = _era_koti()

        async def hidas(d, p, data, blocking=False):
            await asyncio.sleep(0.05)
        hass.services.async_call = hidas
        ok, t = await h.suorita("paivita_kaikki", {"entiteetit": [E]})
        assert ok and t["kohteita"] == 1
        ok2, t2 = await h.suorita("paivita_kaikki", {})
        assert not ok2 and t2["syy"] == "era_kaynnissa"
        ok3, t3 = await h.suorita("paivita_kaikki", {"entiteetit": "kaikki"})
        assert not ok3
    asyncio.run(aja())


def test_tyhja_era_on_heti_valmis_ja_fail_closed_kun_laitetta_ei_tunneta():
    async def aja():
        h, hass = _koti([fw(E)])                                  # ei rekisteriä → laitteen entiteettejä ei tiedetä
        ok, t = await h.suorita("paivita_kaikki", {})
        assert ok and t["kohteita"] == 0 and t["tila"] == "valmis"
        assert t["ohitetut"] == [{"entiteetti": E, "syy": "tila_ei_tiedossa"}] and hass.services.kutsut == []
        assert (await h.suorita("paivita_era_tila", {}))[1]["tila"] == "valmis"
    asyncio.run(aja())


def test_era_tila_ilman_erää_ja_toiminnot_sallittu():
    from test_silta import const

    assert {"paivita_kaikki", "paivita_era_tila"} <= set(const.HALLINTA_TOIMINNOT)
    h, _ = _koti([])
    assert asyncio.run(h.suorita("paivita_era_tila", {}))[1]["tila"] == "ei_erää"


def test_palvelimen_varatut_ohittaa_myos_pois_paalta_olevan():
    async def aja():
        h, hass = _era_koti()
        ok, t = await h.suorita("paivita_kaikki", {"varatut": {"switch.lammitin": "varttivahti", E3: "lampopiiri"}})
        assert ok and t["kohteita"] == 0
        syyt = {o["entiteetti"]: o["syy"] for o in t["ohitetut"]}
        assert syyt[E] == "varttivahti" and syyt[E3] == "lampopiiri" and syyt[E2] == "kaytossa"
        assert hass.services.kutsut == []
    asyncio.run(aja())


def test_palvelimen_varatut_ei_koske_muita_eika_jaa_voimaan_seuraavaan_eraan():
    async def aja():
        h, hass = _era_koti()
        ok, t = await h.suorita("paivita_kaikki", {"entiteetit": [E, E3], "varatut": {"switch.lammitin": "varttivahti"}})
        assert ok and t["kohteita"] == 1
        await _era_valmis(h)
        ok, t = await h.suorita("paivita_kaikki", {"entiteetit": [E]})
        assert ok and t["kohteita"] == 1
        await _era_valmis(h)
    asyncio.run(aja())


@pytest.mark.parametrize("huono", [["switch.lammitin"], "kaikki", {"switch.lammitin": 1}, {"switch.lammitin": "Ei Koodi!"}])
def test_lukukelvoton_varatut_hylataan_eika_mitaan_asenneta(huono):
    async def aja():
        h, hass = _era_koti()
        ok, t = await h.suorita("paivita_kaikki", {"varatut": huono})
        assert not ok and t["syy"] == "varatut_ei_kelpaa" and hass.services.kutsut == []
    asyncio.run(aja())
