"""🔌 Laitteen uudelleenkäynnistys ja sammutus (HALLINTA 139) oikealla Home Assistant -ytimellä. Supervisor on valekone: mitään ei käynnistetä."""
import asyncio
import time
from types import SimpleNamespace as NS

import pytest
from homeassistant.components.backup import DATA_MANAGER
from homeassistant.components.backup.manager import BackupManagerState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import etayhteys, laitevirta as V
from custom_components.klevra.hallinta import KESKEN, Hallinta, Hylatty

UUSI = "klv_uusi_" + "b" * 27


@pytest.fixture
async def talo(hass, palvelin, koti, monkeypatch):
    """Koko lisäosa käynnissä, Supervisorin tilalla kirjuri."""
    e = MockConfigEntry(domain="klevra", title="Klevra Home", unique_id=UUSI[:16], data={"palvelin": "https://klevra.invalid", "tunnus": UUSI})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    t = NS(ajettu=[], tyot=[], ominaisuudet=["reboot", "shutdown"], kopio=NS(state=BackupManagerState.IDLE), hallinta=Hallinta(hass), silta=e)

    async def tyot():
        if t.tyot is None:
            raise OSError("ei vastaa")
        return NS(jobs=t.tyot)

    def komento(nimi):
        async def aja():
            t.ajettu.append(nimi)
        return aja

    hass.config.components.add("hassio")
    monkeypatch.setitem(hass.data, DATA_MANAGER, t.kopio)
    monkeypatch.setattr("homeassistant.components.hassio.get_host_info", lambda _h: {"features": t.ominaisuudet})
    monkeypatch.setattr(etayhteys, "_supervisor", lambda _h: NS(jobs=NS(info=tyot), host=NS(reboot=komento("reboot"), shutdown=komento("shutdown"))))
    yield t
    hass.config.components.remove("hassio")


def pyynto(tid=1, laji="kaynnista", **muu):
    return {"laji": laji, "jaljella_s": 100, "_id": tid, "_viive": 0.0, "_saatu": time.monotonic(), **muu}


async def kysy(t, **kw):
    """→ vastaus tai syykoodi."""
    try:
        return await t.hallinta._laite_virta(pyynto(**kw))
    except Hylatty as e:
        return str(e)


async def test_kuittaus_ensin_ja_komento_vasta_kun_palvelin_otti_sen_vastaan(hass, talo):
    v = await kysy(talo)
    assert v["kuitattu"] is True and v["palautettu"] == 0 and talo.ajettu == []
    perilla = []
    ajo = hass.async_create_task(V.aja(hass, pyynto(), lambda: bool(perilla)))
    await asyncio.sleep(0.5)
    assert talo.ajettu == []
    perilla.append(1)
    assert await ajo is True and talo.ajettu == ["reboot"]


async def test_koko_reitti_sillan_lapi(hass, talo, pika, palvelin):
    """Palvelimen vastaus → tarkistus → kuittaus palvelimelle → komento, kerran. Ennen kuin matkan viive tunnetaan, pyyntöä ei ajeta."""
    silta = next(s for s in hass.data["klevra"].values() if hasattr(s, "_kasittele"))

    def vastaus(tid=None):
        t = {"id": tid, "toiminto": "laite_virta", "tiedot": {"laji": "kaynnista", "jaljella_s": 100, "_viive": 0, "_id": 0}}
        return {"aika_ms": time.time() * 1000, "hallinta": [t] if tid else []}

    async def tulos(tid):
        for _ in range(100):
            for r in pika.rungot:
                for x in r.get("hallinta_tulokset") or []:
                    if x["id"] == tid:
                        return x
            await asyncio.sleep(0.05)

    silta._matka._erot.clear()
    await silta._kasittele(vastaus(1))
    assert (await tulos(1))["tulos"]["syy"] == "vanhentunut"
    for _ in range(10):
        await silta._kasittele(vastaus())
    palvelin.tilat[UUSI] = 500      # palvelin ei ota kuittausta vastaan: komento ei lähde
    await silta._kasittele(vastaus(2))
    x = await tulos(2)
    await asyncio.sleep(0.6)
    assert talo.ajettu == []
    palvelin.tilat[UUSI] = 200
    assert x["ok"] and x["tulos"]["kuitattu"] is True and not any(k.startswith("_") for k in x["tulos"])
    for _ in range(80):
        if talo.ajettu:
            break
        await asyncio.sleep(0.05)
    assert talo.ajettu == ["reboot"]
    await silta._kasittele(vastaus(2))
    await asyncio.sleep(0.6)
    assert talo.ajettu == ["reboot"]


async def test_sammutus_on_eri_komento(hass, talo):
    assert (await kysy(talo, laji="sammuta"))["kuitattu"] and await V.aja(hass, pyynto(laji="sammuta"), lambda: True) and talo.ajettu == ["shutdown"]


async def test_sama_tehtava_vain_kerran_myos_kaynnistyksen_jalkeen(hass, talo, hass_storage):
    assert (await kysy(talo, tid=7))["kuitattu"]
    assert hass_storage["klevra.laitevirta"]["data"] == {"ajetut": ["7"]}
    assert await kysy(talo, tid=7) == "vanhentunut" and (await kysy(talo, tid=8))["kuitattu"]


@pytest.mark.parametrize("muutos", [{"jaljella_s": None}, {"jaljella_s": 0}, {"jaljella_s": 121}, {"jaljella_s": True}, {"_viive": None}, {"_viive": 101},
                                    {"_saatu": None}, {"_saatu": time.monotonic() - 1000}, {"_id": None}])
async def test_vanha_tai_epaselva_pyynto_ei_mene_lapi(talo, muutos):
    p = pyynto(**muutos)
    with pytest.raises(Hylatty, match="vanhentunut"):
        await talo.hallinta._laite_virta(p)


async def test_kuittaus_ei_mene_perille_ajoissa(hass, talo):
    assert await V.aja(hass, pyynto(jaljella_s=1), lambda: False) is False and talo.ajettu == []


def _tyo(nimi, done=False, lapset=()):
    return NS(name=nimi, done=done, child_jobs=list(lapset))


@pytest.mark.parametrize(("syy", "teko"), [
    ("ei_supervisoria", lambda h, t: t.ominaisuudet.remove("shutdown")),
    ("varmuuskopio_kesken", lambda h, t: setattr(t.kopio, "state", BackupManagerState.CREATE_BACKUP)),
    ("palautus_kesken", lambda h, t: setattr(t.kopio, "state", BackupManagerState.RESTORE_BACKUP)),
    ("varmuuskopio_kesken", lambda h, t: t.tyot.append(_tyo("backup_manager_full_backup"))),
    ("paivitys_kesken", lambda h, t: t.tyot.append(_tyo("x", True, [_tyo("os_manager_update")]))),
    ("tila_ei_tiedossa", lambda h, t: setattr(t, "tyot", None)),
    ("tila_ei_tiedossa", lambda h, t: h.data.pop(DATA_MANAGER)),
    ("halytys", lambda h, t: h.states.async_set("binary_sensor.vuoto", "on", {"device_class": "moisture"})),
    ("halytys", lambda h, t: setattr(h.data["klevra_paloturva"], "p", NS(aktiivinen=True))),
    ("halytys", lambda h, t: h.states.async_set("alarm_control_panel.a", "triggered")),
    ("paivitys_kesken", lambda h, t: h.states.async_set("update.a", "on", {"in_progress": True})),
    ("sauna_kesken", lambda h, t: h.states.async_set("switch.kiuas", "on")),
    ("ohjaus_kesken", lambda h, t: h.data["klevra_puhaltimet"].omat.update(kylpy=True)),
    ("ohjaus_kesken", lambda h, t: h.data["klevra_skene_ajastus"].__setattr__("_ajossa", True)),
    ("ohjaus_kesken", lambda h, t: h.data["klevra_kuorma"].k.a.update({"number.laturi": {"tila": "tasapaino"}})),
    ("ohjaus_kesken", lambda h, t: h.data["klevra_laturivahti"].v.a.update({"number.laturi": {"lauennut": True}})),
    ("ohjaus_kesken", lambda h, t: h.data["klevra_lampopiiri"].j.piirit.update(a={"kaytossa": True, "rele": "switch.rele", "toimilaji": "nc", "anturi": "sensor.a"})),
    ("ohjaus_kesken", lambda h, t: h.states.async_set("automation.x", "on", {"id": "klevra_psaunatila", "current": 1})),
    ("ohjaus_kesken", lambda h, t: KESKEN["toiminnot"].append("palvelu")),
    ("paivitys_kesken", lambda h, t: KESKEN["toiminnot"].append("zha_vaihda_radio")),
])
async def test_este_estaa_pyynnon_ja_viela_kuittauksen_jalkeen(hass, talo, syy, teko, monkeypatch):
    monkeypatch.setitem(KESKEN, "toiminnot", ["laite_virta", "anturi_historia"])      # oma tehtävä ja luku eivät estä
    assert (await kysy(talo, tid=1))["kuitattu"]
    ennen = hass.data["klevra_paloturva"].p
    piirit = hass.data["klevra_lampopiiri"].j.piirit
    try:
        teko(hass, talo)
        assert await kysy(talo, tid=2) == syy
        assert await V.aja(hass, pyynto(), lambda: True) is False and talo.ajettu == []
    finally:
        hass.data["klevra_paloturva"].p = ennen
        piirit.clear()


async def test_viritetty_halytin_ja_laturi_levossa_eivat_esta(hass, talo):
    hass.states.async_set("alarm_control_panel.a", "armed_home")
    hass.data["klevra_kuorma"].k.a["number.laturi"] = {"tila": "pois_paalta"}
    assert (await kysy(talo))["kuitattu"]


@pytest.mark.parametrize(("laji", "arvot", "estaa"), [("teho", ["12"], False), ("teho", ["230"], True), ("teho", ["unavailable"], True), ("teho", [], True), ("teho", ["-5"], True),
                                                     ("vaiheet", ["0", "0.1", "0"], False), ("vaiheet", ["0", "6", "0"], True)])
async def test_valvottu_laturi_ilman_autoa_ei_esta(hass, talo, laji, arvot, estaa):
    """Klevra Care 25.12.2026: kytkin voi olla aina päällä. Vain tuore mittaus, joka näyttää nollaa, vapauttaa."""
    for i, a in enumerate(arvot):
        hass.states.async_set(f"sensor.laturi_{i}", a)
    hass.data["klevra_kuorma"].k.a["number.laturi"] = {"tila": "tasapaino", "laturi_laji": laji, "laturi": [f"sensor.laturi_{i}" for i in range(len(arvot))]}
    v = await kysy(talo)
    assert v == "ohjaus_kesken" if estaa else v["kuitattu"]


async def test_osa_laitteista_jaettu_ei_saa(hass, talo):
    talo.hallinta = Hallinta(hass, jaettu=lambda _: True, rajattu=lambda: True)
    assert await kysy(talo) == "laite_ei_jaettu"
    talo.hallinta = Hallinta(hass, jaettu=lambda _: True, rajattu=lambda: False)
    assert (await kysy(talo))["kuitattu"]


def _aikataulu(hass, tottelee=True):
    """Lämmitys on aikataulun takia 17 asteessa, oma asetus 21."""
    from custom_components.klevra.lammitysaikataulu import iso

    hass.states.async_set("climate.olohuone", "heat", {"temperature": 17.0, "hvac_modes": ["heat", "off"], "min_temp": 5, "max_temp": 30})

    async def aseta(kutsu):
        if tottelee:
            s = hass.states.get("climate.olohuone")
            hass.states.async_set("climate.olohuone", kutsu.data.get("hvac_mode", s.state), {**s.attributes, "temperature": kutsu.data.get("temperature", s.attributes["temperature"])})

    hass.services.async_register("climate", "set_temperature", aseta)
    hass.services.async_register("climate", "set_hvac_mode", aseta)
    o = hass.data["klevra_lammitys"]
    nyt = time.time()
    o.a.a["climate.olohuone"] = {"kh": 1, "versio": 1, "voimassa_asti": nyt + 3600, "jaksot": [{"alku": nyt - 60, "tila": "valmius"}],
                                 "talteen": {"hvac_mode": "heat", "temperature": 21.0}}
    return o, iso


async def test_sammutus_palauttaa_lammityksen_ja_lukee_takaisin(hass, talo):
    o, _ = _aikataulu(hass)
    v = await kysy(talo, laji="sammuta")
    assert v["palautettu"] == 1 and hass.states.get("climate.olohuone").attributes["temperature"] == 21.0 and not o.a.a


async def test_sammutusta_ei_tehda_jos_laite_ei_palaudu(hass, talo, monkeypatch):
    monkeypatch.setattr(V, "TAKAISINLUKU_S", 1)
    _aikataulu(hass, tottelee=False)
    assert await kysy(talo, laji="sammuta") == "aikataulu_ei_palautunut" and talo.ajettu == []


async def test_uudelleenkaynnistys_ei_koske_aikatauluun(hass, talo):
    o, _ = _aikataulu(hass)
    assert (await kysy(talo))["palautettu"] == 0 and "climate.olohuone" in o.a.a and hass.states.get("climate.olohuone").attributes["temperature"] == 17.0
