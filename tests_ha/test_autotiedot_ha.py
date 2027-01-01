"""🚗 Auton (Polestar) tiedot Klevraan aidoilla HA-rekistereillä: kuusi tietoa, ei ohjausta, ei rekisteri- eikä valmistenumeroa.

Valmistenumerot ja rekisterinumero ovat keksittyjä. Nimet ja tunnisteet ovat samassa muodossa kuin integraatiossa 0.4.0."""
import json
import re

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import Klevrasilta, autotiedot, paivitysvahti
from custom_components.klevra.hallinta import Hallinta

VIN, VIN2 = "LPSVSEDEEML000001", "LPSVSEDEEML000002"
SALAISET = (VIN, VIN2, "ÄBC-123", "äbc", "abc_123", "ABC-123", "000002")
MUUT = [("lock", "central_lock"), ("lock", "charge_port"), ("button", "honk"), ("switch", "climate"), ("climate", "climatisation"), ("sensor", "vin"), ("sensor", "registration_number"),
        ("sensor", "window_front_left"), ("binary_sensor", "door_front_left"), ("device_tracker", "location"), ("update", "software"), ("number", "target_soc"),
        ("sensor", "battery_level_extra")]


@pytest.fixture
def auto(hass):
    """Kaksi autoa (rekisterinumerolla ja ilman) ja tavallinen anturi."""
    d, r, idt = dr.async_get(hass), er.async_get(hass), {}
    for vin, nimi in ((VIN, "Polestar 2 (ÄBC-123)"), (VIN2, "Polestar 4 (000002)")):
        e = MockConfigEntry(domain="polestar", title=f"Polestar ({vin})", unique_id=vin, data={"vin": vin, "email": "a@example.com"})
        e.add_to_hass(hass)
        laite = d.async_get_or_create(config_entry_id=e.entry_id, identifiers={("polestar", vin)}, name=nimi, manufacturer="Polestar", serial_number=vin)
        for dom, avain in [*(("sensor", a) for a in sorted(autotiedot.AVAIMET)), *MUUT]:
            x = r.async_get_or_create(dom, "polestar", f"{vin}_{avain}", config_entry=e, device_id=laite.id, suggested_object_id=f"{nimi} {avain}", original_name=avain)
            idt[vin, dom, avain] = x.entity_id
            hass.states.async_set(x.entity_id, "55", {"friendly_name": f"{nimi} {avain}", "device_class": "battery" if avain == "battery_level" else None})
    m = MockConfigEntry(domain="shelly", title="Shelly")
    m.add_to_hass(hass)
    laite = d.async_get_or_create(config_entry_id=m.entry_id, identifiers={("shelly", "x1")}, name="Shelly (X)")
    hass.states.async_set(r.async_get_or_create("sensor", "shelly", "x1_t", config_entry=m, device_id=laite.id, suggested_object_id="shelly_t").entity_id, "1", {"friendly_name": "Shelly (X) t"})
    hass.states.async_set(r.async_get_or_create("lock", "shelly", "x1_l", config_entry=m, device_id=laite.id, suggested_object_id="ulko_ovi").entity_id, "locked", {})
    return idt


def _puhdas(x):
    t = json.dumps(x, ensure_ascii=False, default=str)
    assert not [s for s in SALAISET if s in t], t
    return t


def _silta(hass):
    return Klevrasilta(hass, "a" * 64, "https://x.invalid", [])


def _hallinta(hass):
    return Hallinta(hass)


async def test_kuusi_tietoa_autosta_ilman_numeroita(hass, auto):
    assert any("abc_123" in e for e in auto.values())          # HA laittaa rekisterinumeron tunnukseen: testi kattaa oikean muodon
    rivit = _silta(hass)._kerää()
    oma = [r for r in rivit if r["integraatio"] == "polestar"]
    assert len(oma) == 12 and len({r["entiteetti"] for r in oma}) == 12
    _puhdas(oma)
    assert all(re.fullmatch(r"sensor\.polestar_[a-z0-9]{8}_(%s)" % "|".join(sorted(autotiedot.AVAIMET)), r["entiteetti"]) for r in oma), [r["entiteetti"] for r in oma]
    assert {r["nimi"] for r in oma} == {f"Polestar {n} {t}" for n in (2, 4) for t in autotiedot.NIMET.values()} and all(r["attribuutit"]["friendly_name"] == r["nimi"] for r in oma)
    assert all(r["laite_nimi"] in ("Polestar 2", "Polestar 4") and r["laite_tunnus"] is None and r["raportoitu_ika_s"] >= 0 and r["tila"] == "55" for r in oma)
    assert {r["entiteetti"] for r in _silta(hass)._kerää() if r["integraatio"] == "polestar"} == {r["entiteetti"] for r in oma}        # tunnus pysyy
    assert next(r for r in rivit if r["entiteetti"] == "sensor.shelly_t")["laite_nimi"] == "Shelly (X)"


async def test_tunnuksen_alku_eroaa_laitteen_nimesta(hass, auto):
    """Integraatio vaihtoi nimeen rekisterinumeron, mutta tunnuksessa on yhä valmistenumeron loppu; toisessa nimi on käyttäjän ja tunnuksessa rekisterinumero."""
    d, r = dr.async_get(hass), er.async_get(hass)
    d.async_update_device(d.async_get_device(identifiers={("polestar", VIN2)}).id, name="Polestar 4 (XYZ-987)")
    d.async_update_device(d.async_get_device(identifiers={("polestar", VIN)}).id, name="Polestar 2")
    hass.states.async_set(auto[VIN, "sensor", "registration_number"], "ÄBC-123")
    r.async_update_entity(auto[VIN2, "sensor", "range"], new_entity_id="sensor.oma_xyz_987_range")
    hass.states.async_set("sensor.oma_xyz_987_range", "55", {"friendly_name": "Oma XYZ-987 range"})
    oma = [x for x in _silta(hass)._kerää() if x["integraatio"] == "polestar"]
    assert len({x["entiteetti"] for x in oma}) == 12
    assert "xyz" not in _puhdas(oma).lower()


async def test_heti_paivitys_noudattaa_samaa_rajausta(hass, auto):
    rivit = _silta(hass)._kerää(vain=[auto[VIN, "lock", "central_lock"], auto[VIN, "sensor", "charging_status"], auto[VIN, "device_tracker", "location"]])
    assert len(rivit) == 1 and rivit[0]["entiteetti"].endswith("_charging_status")
    _puhdas(rivit)


async def test_numeroita_ei_voitu_peittaa_niin_autoa_ei_laheteta(hass, auto, monkeypatch):
    assert autotiedot.havainto(hass, [], auto[VIN, "sensor", "range"], {"tila": "1"}) is None

    def virhe(_h):
        raise RuntimeError("x")
    for korvike in (virhe, lambda _h: []):
        monkeypatch.setattr(autotiedot, "peitto", korvike)
        rivit = _silta(hass)._kerää()
        assert not [r for r in rivit if r["integraatio"] == "polestar"] and [r for r in rivit if r["entiteetti"] == "sensor.shelly_t"]


async def test_komento_autoon_ei_mene(hass, auto):
    kutsut = []

    async def ota(k):
        kutsut.append(k.data["entity_id"])
    for pal in ("lock", "unlock"):
        hass.services.async_register("lock", pal, ota)
    s = _silta(hass)
    await s._aja_komento({"id": 1, "entiteetti": auto[VIN, "lock", "central_lock"], "palvelu": "lock.unlock", "tiedot": {}})
    await hass.async_block_till_done()
    lukko = auto[VIN, "lock", "central_lock"]
    for kiertava in (lukko.upper(), "Lock." + lukko.split(".")[1], f"lock.ulko_ovi,{lukko}", f"lock.ulko_ovi, {lukko}", f" {lukko}", er.async_get(hass).async_get(lukko).id, [lukko], "lock.ulko_ovi,lock.ulko_ovi"):
        await s._aja_komento({"id": 3, "entiteetti": kiertava, "palvelu": "lock.unlock", "tiedot": {}})
    await hass.async_block_till_done()
    assert kutsut == []
    await s._aja_komento({"id": 2, "entiteetti": "lock.ulko_ovi", "palvelu": "lock.lock", "tiedot": {}})
    await hass.async_block_till_done()
    assert len(kutsut) == 1
    soitot = []
    s._soitto = lambda *a, **_k: soitot.append(a[0]) or True
    for kohde in ("media_player.a,lock.ulko_ovi", "media_player.A", "media_player.a"):
        await s._aja_komento({"id": 4, "entiteetti": kohde, "palvelu": "music_assistant.play_media", "tiedot": {}})
    assert soitot == ["media_player.a"]


async def test_hallinta_hylkaa_auton_entiteetin(hass, auto):
    lukko, varaus = auto[VIN, "lock", "central_lock"], auto[VIN, "sensor", "battery_level"]
    h = _hallinta(hass)
    for toiminto, t in (("automaatio_kirjoita", {"automaatio": {"toiminnot": [{"a": {"entiteetti": lukko}}]}}), ("automaatio_kirjoita", {"malli": "{{ states('%s') }}" % varaus}),
                        ("paivita", {"entiteetti": auto[VIN, "update", "software"]}), ("ha_historia", {"entiteetit": [varaus, lukko]}), ("automaatio_kirjoita", {"avain": {lukko: 1}})):
        ok, v = await h.suorita(toiminto, t)
        assert not ok and v["syy"] == autotiedot.SYY, (toiminto, v)
    for kiertava in (lukko.upper(), f"lock.ulko_ovi,{lukko}", er.async_get(hass).async_get(lukko).id, {"target": {"entity_id": [er.async_get(hass).async_get(lukko).id]}}):
        ok, v = await h.suorita("automaatio_kirjoita", {"automaatio": {"toiminnot": [{"entity_id": kiertava}]}})
        assert not ok and v["syy"] == autotiedot.SYY, (kiertava, v)
    assert not autotiedot.koskee(hass, "ha_historia", {"entiteetit": [varaus]}) and autotiedot.koskee(hass, "automaatio_kirjoita", {"e": varaus})
    assert not autotiedot.koskee(hass, "automaatio_kirjoita", {"e": ["lock.ulko_ovi", "sensor.shelly_t"]})


async def test_hallinnan_tulokset_ilman_numeroita(hass, auto):
    h = _hallinta(hass)
    for toiminto in ("tila", "laitteet"):
        ok, v = await h.suorita(toiminto, {})
        assert ok, v
        t = _puhdas(v)
        assert "Polestar" in t, t                            # auto näkyy, numero ei
    assert "Shelly (X)" in t


async def test_paivitykset_ilman_autoa(hass, auto):
    hass.states.async_set("update.muu", "on", {"installed_version": "1", "latest_version": "2"})
    t = json.dumps(paivitysvahti.lue_rivit(hass), default=str)
    assert "update.muu" in t and "polestar" not in t


async def test_palosivu_ei_listaa_auton_lukkoa(hass, auto):
    from custom_components.klevra import paloturva

    p = paloturva.PaloturvaHallinta(hass)
    assert [x["entity"] for x in p.kuvaus()["lukot"]] == ["lock.ulko_ovi"]


async def test_merkinnan_otsikko_ja_sarjanumero(hass, auto):
    k = autotiedot.peitto(hass)
    assert autotiedot.peita(k, {"otsikko": f"Polestar ({VIN})", VIN2.lower(): [f"x {VIN}"]}) == {"otsikko": "Polestar", "•••": ["x •••"]}


async def test_historia_peitetylla_tunnuksella(hass, auto):
    """Palvelin tuntee vain peitetyn tunnuksen: koti lukee oikean entiteetin, ja vastaus on taas peitetty."""
    h, varaus = _hallinta(hass), auto[VIN, "sensor", "battery_level"]
    peitetty = autotiedot.peita(autotiedot.peitto(hass), varaus)
    assert peitetty != varaus and peitetty.endswith("_battery_level")
    nahty = []

    async def historia(t):
        nahty.append(t)
        return {"pisteet": {varaus: [1]}}
    h._ha_historia = h._anturi_historia = historia
    ok, v = await h.suorita("ha_historia", {"entiteetit": [peitetty, "sensor.shelly_t"]})
    assert ok and nahty[-1] == {"entiteetit": [varaus, "sensor.shelly_t"]} and v == {"pisteet": {peitetty: [1]}}
    ok, _ = await h.suorita("anturi_historia", {"entiteetti": peitetty, "jakso": "24h"})
    assert ok and nahty[-1]["entiteetti"] == varaus
    vin = autotiedot.peita(autotiedot.peitto(hass), auto[VIN, "sensor", "vin"])
    await h.suorita("ha_historia", {"entiteetit": [vin]})
    assert nahty[-1]["entiteetit"] == [vin]                      # piilotetun tiedon tunnusta ei palauteta kotona
    assert autotiedot.oikeat(hass, "automaatio_kirjoita", {"e": peitetty}) == {"e": peitetty}


# ── Rekisterinumero ei lähde, vaikka sitä ei tiedetä tai se on kirjoitettu eri tavalla (katselmus 1.1.2027). Kaikki numerot keksittyjä. ──

def _nimea(hass, auto, vin, laitenimi, etuliite, rekisteritieto):
    """Auton laite ja tunnukset sellaisiksi kuin ne ovat kodissa: nimi, tunnusten alku ja rekisterinumerotiedon tila (None = pois käytöstä)."""
    d, r = dr.async_get(hass), er.async_get(hass)
    d.async_update_device(d.async_get_device(identifiers={("polestar", vin)}).id, name=laitenimi)
    for (v, dom, avain), eid in list(auto.items()):
        if v != vin:
            continue
        uusi = f"{dom}.{etuliite}_{avain}"
        r.async_update_entity(eid, new_entity_id=uusi)
        hass.states.async_remove(eid)
        auto[v, dom, avain] = uusi
        if avain == "registration_number":
            if rekisteritieto is None:
                r.async_update_entity(uusi, disabled_by=er.RegistryEntryDisabler.USER)
            else:
                hass.states.async_set(uusi, rekisteritieto, {"friendly_name": f"{laitenimi} rekisteri"})
        else:
            hass.states.async_set(uusi, "55", {"friendly_name": f"{laitenimi} {avain}"})


TAPAUKSET = [
    ("tieto ei saatavilla", "Oma auto", "polestar_2_xyz_987", "unavailable"),
    ("tieto pois käytöstä", "Oma auto", "polestar_2_xyz_987", None),
    ("tiedossa XYZ987, tunnuksessa xyz_987", "Polestar 2", "polestar_2_xyz_987", "XYZ987"),
    ("tiedossa XYZ-987, nimessä Auto XYZ987", "Auto XYZ987", "auto_xyz987", "XYZ-987"),
]


@pytest.mark.parametrize("selite,laitenimi,etuliite,rekisteritieto", TAPAUKSET, ids=[t[0] for t in TAPAUKSET])
async def test_rekisterinumero_ei_lahde_missaan_kirjoitusasussa(hass, auto, selite, laitenimi, etuliite, rekisteritieto):
    _nimea(hass, auto, VIN, laitenimi, etuliite, rekisteritieto)
    assert "xyz" in auto[VIN, "sensor", "range"]                                  # kodin oma tunnus sisältää numeron: testi kattaa vuotavan muodon
    oma = [x for x in _silta(hass)._kerää() if x["integraatio"] == "polestar"]
    assert len(oma) == 12 and len({x["entiteetti"] for x in oma}) == 12
    t = _puhdas(oma).lower()
    assert "xyz" not in t and "987" not in t, t
    h, kodin = _hallinta(hass), auto[VIN, "sensor", "range"]
    lahteva = autotiedot.lahteva(hass, kodin)[0]
    assert lahteva in {x["entiteetti"] for x in oma} and re.fullmatch(r"sensor\.polestar_[a-z0-9]{8}_range", lahteva)
    nahty = []

    async def historia(tiedot):
        nahty.append(tiedot)
        return {"pisteet": {kodin: [1]}, "nimi": f"{laitenimi} range"}
    h._ha_historia = historia
    ok, v = await h.suorita("ha_historia", {"entiteetit": [lahteva]})
    assert ok and nahty[-1] == {"entiteetit": [kodin]}                               # lähtevä tunnus kääntyy takaisin kodin omaksi
    assert list(v["pisteet"]) == [lahteva] and "xyz" not in json.dumps(v).lower() and "987" not in json.dumps(v)


async def test_laitteen_merkit_eivat_tule_numeroista_ja_ovat_autokohtaiset(hass, auto):
    a, b = autotiedot.lahteva(hass, auto[VIN, "sensor", "range"])[0], autotiedot.lahteva(hass, auto[VIN2, "sensor", "range"])[0]
    m1, m2 = a.split("_")[1], b.split("_")[1]
    assert m1 != m2 and all(re.fullmatch(r"[a-z0-9]{8}", m) for m in (m1, m2))
    laite = dr.async_get(hass).async_get_device(identifiers={("polestar", VIN)})
    assert re.sub(r"[^a-z0-9]", "", laite.id.lower()).endswith(m1)                 # Home Assistantin arpoma tunniste
    for salainen in (VIN, VIN2, "abc123", "abc_123"):
        assert m1 not in salainen.lower() and m2 not in salainen.lower()


async def test_valmistenumeron_numeroloppu_ei_muuta_lukemia(hass, auto):
    """Valmistenumero päättyy 000002: matkamittarin lukema 000002 tai 2 ei saa muuttua, eikä mikään muukaan luku."""
    hass.states.async_set(auto[VIN2, "sensor", "odometer"], "000002", {"friendly_name": "Polestar 4 (000002) odometer", "unit_of_measurement": "km"})
    hass.states.async_set(auto[VIN, "sensor", "odometer"], "123456", {"friendly_name": "Polestar 2 (ÄBC-123) odometer", "unit_of_measurement": "km"})
    oma = {x["entiteetti"]: x for x in _silta(hass)._kerää() if x["integraatio"] == "polestar"}
    assert oma[autotiedot.lahteva(hass, auto[VIN2, "sensor", "odometer"])[0]]["tila"] == "000002"
    m = oma[autotiedot.lahteva(hass, auto[VIN, "sensor", "odometer"])[0]]
    assert m["tila"] == "123456" and m["attribuutit"] == {"unit_of_measurement": "km", "friendly_name": "Polestar 2 matkamittari"}
    k = autotiedot.peitto(hass)
    assert autotiedot.peita(k, {"pisteet": ["000002", "123456", 2, 123456.0]}) == {"pisteet": ["000002", "123456", 2, 123456.0]}


async def test_virheen_teksti_lokiin_ja_vastaukseen_peitettyna(hass, auto, caplog):
    _nimea(hass, auto, VIN, "Auto XYZ987", "auto_xyz987", "XYZ-987")
    h, kodin = _hallinta(hass), auto[VIN, "sensor", "range"]

    async def kaatuu(_t):
        raise RuntimeError(f"entity {kodin} (Auto XYZ987, {VIN}) ei vastaa, rekisteri XYZ 987")
    h._ha_historia = kaatuu
    caplog.clear()
    ok, v = await h.suorita("ha_historia", {"entiteetit": [autotiedot.lahteva(hass, kodin)[0]]})
    loki = " ".join(r.getMessage() for r in caplog.records)
    assert not ok and v["syy"] == "virhe" and "epäonnistui" in loki
    for teksti in (v["viesti"], loki):
        assert "xyz" not in teksti.lower() and "987" not in teksti and VIN not in teksti, teksti
    assert autotiedot.lahteva(hass, kodin)[0] in v["viesti"]
