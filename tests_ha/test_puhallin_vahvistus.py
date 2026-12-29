"""Oma komento odottaa laitteen vahvistusta (Niko 29.12.2026, Shelly-relepuhallin). Oikealla HA-ytimellä.

Laite kuittaa palvelukutsun heti ja ilmoittaa uuden tilan vasta myöhemmin ilman tunnistettavaa kontekstia. Kodin lokissa oma sammutus
näkyi «Käsin: sammutettiin HA:n ulkopuolelta», ja vielä päällä näkyvä puhallin otettiin hoitoon ja käynnistettiin uudelleen."""
import asyncio
import time

import pytest
from conftest import KOS, PUH
from pytest_homeassistant_custom_component.common import async_fire_time_changed

LAM = "sensor.lampo"
PUH2 = "fan.toinen"


@pytest.fixture
async def laite(hass, koti, hass_storage, freezer):
    """Kaksi puhallinta, joiden tilailmoitus tulee vasta, kun testi kutsuu `ilmoita`. Käynti kestää 11 min ja kosteus on tavallinen."""
    from custom_components.klevra.puhallin import OppivatPuhaltimet

    kutsut = []

    async def ohjaa(kutsu):
        kutsut.append((kutsu.data["entity_id"] if isinstance(kutsu.data["entity_id"], str) else kutsu.data["entity_id"][0], kutsu.service))

    for palvelu in ("turn_on", "turn_off"):
        hass.services.async_register("fan", palvelu, ohjaa)
    nyt = time.time()

    def tila():
        return {"lokerot": [[nyt - i * 300, 47.0] for i in range(500, 0, -1)], "lyhyt": [[nyt - 60, 52.0]], "tila": "kay",
                "syy": "akillinen_nousu", "alkoi": nyt - 11 * 60, "lahto": 47.0, "viimeisin": 52.0}

    pohja = {"kosteus": KOS, "lampo": LAM, "oma": True, "asetukset": {"nousu": 16, "min_kaynti_min": 5, "max_kaynti_min": 30}}
    hass_storage["klevra.puhaltimet"]["data"]["puhaltimet"] = {
        "kylpy": {**pohja, "nimi": "Kylpy", "puhallin": PUH, "tila": tila()},
        "toinen": {**pohja, "nimi": "Toinen", "puhallin": PUH2, "kosteus": "sensor.toinen", "lampo": None, "tila": tila()}}
    hass.states.async_set(PUH, "on")
    hass.states.async_set(PUH2, "on")
    hass.states.async_set(KOS, "52")
    hass.states.async_set("sensor.toinen", "52")
    hass.states.async_set(LAM, "22")

    class Laite:
        def __init__(self):
            self.kutsut = kutsut

        async def alusta(self):
            self.p = OppivatPuhaltimet(hass)
            await self.p.lataa()
            return self.p

        async def ilmoita(self, eid, tila):
            hass.states.async_set(eid, tila)
            await hass.async_block_till_done()

        async def kulu(self, s):
            for _ in range(int(s // 60)):
                freezer.tick(60)
                async_fire_time_changed(hass)
                await hass.async_block_till_done()
            freezer.tick(s % 60)

        async def kuivaksi(self, eid=KOS):
            hass.states.async_set(eid, "48")
            await hass.async_block_till_done()

        def huomiot(self, pid="kylpy"):
            return [h["laji"] for h in self.p.huomiot.get(pid, [])]

    olio = Laite()
    await olio.alusta()
    yield olio
    olio.p.lopeta()


async def test_kodin_ketju_myohassa_tuleva_off(hass, laite):
    """29.12. klo 9.27: kosteus ja lämpö tulevat samalla hetkellä. Kosteus sammuttaa, lämpö arvioi vielä vanhan «on»-tilan."""
    p = laite.p
    await laite.kuivaksi()
    hass.states.async_set(LAM, "22.5")          # toinen lukema ennen laitteen tilailmoitusta
    await hass.async_block_till_done()
    assert p.oppivat["kylpy"].tila == "odottaa" and p.omat["kylpy"] is False
    await laite.kulu(8)
    await laite.ilmoita(PUH, "off")
    await laite.kulu(180)
    assert laite.kutsut == [(PUH, "turn_off")]              # ei uutta käynnistystä
    assert laite.huomiot() == [] and [x["tulos"] for x in p.loki["kylpy"]] == ["ok"]
    assert p.oppivat["kylpy"].kasin_pois is False and p.oppivat["kylpy"].tila == "odottaa"


async def test_toinen_lukema_palvelukutsun_aikana(hass, laite):
    """Kutsu on kesken: lämpö muuttuu ja tilailmoitus tulee ennen kutsun loppua, kuten kodin lokissa «Käynnisti» sammutuksen perään."""
    p = laite.p

    async def hidas(kutsu):
        laite.kutsut.append((PUH, kutsu.service))
        if kutsu.service == "turn_off":
            hass.states.async_set(LAM, "22.7")
            await asyncio.sleep(0)
            hass.states.async_set(PUH, "off")
    hass.services.async_register("fan", "turn_off", hidas)
    await laite.kuivaksi()
    await laite.kulu(180)
    assert laite.kutsut == [(PUH, "turn_off")] and laite.huomiot() == [] and p.omat["kylpy"] is False


async def test_enimmaisaika_ei_kirjaudu_kasin(hass, laite):
    """29.12. klo 9.57: enimmäisaika sammuttaa, ja ilmoitus tulee kutsun jälkeen."""
    p = laite.p
    p.oppivat["kylpy"].alkoi -= 30 * 60
    p._arvioi("kylpy", ajastettu=True)
    await hass.async_block_till_done()
    await laite.kulu(5)
    await laite.ilmoita(PUH, "off")
    assert p.oppivat["kylpy"].tila == "tauko" and laite.huomiot() == ["odotti"] and p.oppivat["kylpy"].kasin_pois is False


async def test_myohassa_tuleva_on_ja_aito_sammutus(hass, laite):
    p = laite.p
    await laite.kuivaksi()
    await laite.ilmoita(PUH, "off")
    o = p.oppivat["kylpy"]
    o._aloita(time.time(), "kay", "akillinen_nousu", 60.0)
    p.omat["kylpy"] = True
    p._komenna("kylpy", True)
    await hass.async_block_till_done()
    await laite.kulu(7)
    await laite.ilmoita(PUH, "on")
    assert o.tila == "kay" and o.syy == "akillinen_nousu" and laite.huomiot() == []
    await laite.kulu(1)
    await laite.ilmoita(PUH, "off")                         # asukas painaa heti perään
    assert laite.huomiot() == ["kasin_pois"] and o.tila == "tauko" and o.kasin_pois is True and p.omat["kylpy"] is False


async def test_aito_kaynnistys_heti_oman_sammutuksen_jalkeen(hass, laite):
    p = laite.p
    await laite.kuivaksi()
    await laite.kulu(3)
    await laite.ilmoita(PUH, "off")
    await laite.ilmoita(PUH, "on")
    assert p.oppivat["kylpy"].syy == "kasin_paalle" and p.omat["kylpy"] is True
    await laite.ilmoita(PUH, "off")
    assert laite.huomiot() == ["kasin_pois"] and p.oppivat["kylpy"].kasin_pois is True


async def test_kaksi_puhallinta_yhta_aikaa(hass, laite):
    """Yhden oma komento ei peitä toisen puhaltimen aitoa painallusta (ennen yhteinen lippu)."""
    p = laite.p

    async def hidas(kutsu):
        laite.kutsut.append((PUH, kutsu.service))
        hass.states.async_set(PUH2, "off")       # asukas sammuttaa toisen kutsun aikana
    hass.services.async_register("fan", "turn_off", hidas)
    await laite.kuivaksi()
    await laite.ilmoita(PUH, "off")
    assert laite.huomiot("toinen") == ["kasin_pois"] and p.oppivat["toinen"].kasin_pois is True and p.omat["toinen"] is False
    assert laite.huomiot("kylpy") == []
    await laite.kulu(180)
    assert laite.kutsut == [(PUH, "turn_off")]


async def test_uudelleenkaynnistys_ennen_vahvistusta(hass, laite):
    await laite.kuivaksi()
    await hass.async_block_till_done()
    laite.p.lopeta()
    p = await laite.alusta()
    hass.states.async_set(LAM, "23")
    await hass.async_block_till_done()
    assert p.oppivat["kylpy"].tila == "odottaa"
    await laite.ilmoita(PUH, "off")
    await laite.kulu(180)
    assert laite.kutsut == [(PUH, "turn_off")] and laite.huomiot() == []


async def test_uudelleenkaynnistys_eika_laite_totellut(hass, laite):
    """Tarkistus jatkuu käynnistyksen jälkeen: yhä päällä oleva puhallin sammutetaan uudelleen eikä sitä oteta «käsin käynnistettynä»."""
    await laite.kuivaksi()
    laite.p.lopeta()
    p = await laite.alusta()
    await laite.kulu(180)
    assert laite.kutsut == [(PUH, "turn_off")] * 2 and p.oppivat["kylpy"].tila == "odottaa"


async def test_asukkaan_painallukset_vanhentuneen_odotuksen_aikana(hass, laite):
    """Vahvistus ehti ennen uudelleenkäynnistystä, mutta varastossa odotus on yhä. Asukkaan «päälle» päättää sen, ja «pois» on asukkaan."""
    await laite.kuivaksi()
    await laite.ilmoita(PUH, "off")
    laite.p.lopeta()
    p = await laite.alusta()
    assert p._odotettu("kylpy") == "off"
    await laite.ilmoita(PUH, "on")
    assert p.oppivat["kylpy"].syy == "kasin_paalle" and p.omat["kylpy"] is True
    await laite.ilmoita(PUH, "off")
    assert laite.huomiot() == ["kasin_pois"] and p.oppivat["kylpy"].kasin_pois is True


async def test_yhteys_katkeaa_kesken_sammutuksen(hass, laite):
    p = laite.p
    await laite.kuivaksi()
    await laite.ilmoita(PUH, "unavailable")
    await laite.ilmoita(PUH, "on")
    assert p.oppivat["kylpy"].tila == "odottaa"
    await laite.ilmoita(PUH, "off")
    assert laite.huomiot() == [] and p._odottaa["kylpy"] == []


async def test_vahvistamaton_odotus_vanhenee(hass, laite):
    """Laite ei tottele: sammutus uusitaan kerran, sitten virhe ja jarru. Odotus ei jää voimaan loputtomiin."""
    p = laite.p
    await laite.kuivaksi()
    await laite.kulu(8 * 60)
    assert laite.kutsut == [(PUH, "turn_off")] * 2 and "ei sammu" in p.ohjausvirheet["kylpy"]["viesti"]
    assert p._odotettu("kylpy") is None
    await laite.ilmoita(PUH, "off")
    assert laite.huomiot() == ["kasin_pois"]


async def test_palohalytys_sammuttaa_heti_molemmat(hass, laite):
    p = laite.p
    await p.aseta_palotauko(True)                            # ei odota tilailmoitusta eikä aikaa
    assert sorted(laite.kutsut) == [(PUH, "turn_off"), (PUH2, "turn_off")]
    hass.states.async_set(LAM, "40")
    await laite.ilmoita(PUH, "off")
    assert laite.huomiot() == [] and len(laite.kutsut) == 2


async def test_palohalytys_vahvistamattoman_kaynnistyksen_perassa(hass, laite):
    """Käynnistys on matkalla, kun palohälytys sammuttaa: myöhässä tuleva «on» ei ole asukkaan käynnistys."""
    p = laite.p
    await laite.kuivaksi()
    await laite.ilmoita(PUH, "off")
    await p._ohjaa("kylpy", True)
    hass.states.async_set(PUH2, "off")
    await hass.async_block_till_done()
    laite.kutsut.clear()
    p.palotauko = True
    await p._ohjaa("kylpy", False)
    await laite.ilmoita(PUH, "on")
    await laite.ilmoita(PUH, "off")
    assert p.oppivat["kylpy"].tila == "odottaa" and p.omat["kylpy"] is False and laite.huomiot() == []


async def _kaynnistys_matkalla(hass, laite):
    """Klevran käynnistys on lähetetty, laite näyttää vielä «off»."""
    p = laite.p
    await laite.kuivaksi()
    await laite.ilmoita(PUH, "off")
    await laite.kulu(180)                                    # edellisen sammutuksen tarkistus on ohi
    p.oppivat["kylpy"]._aloita(time.time(), "kay", "akillinen_nousu", 60.0)
    p.omat["kylpy"] = True
    hass.states.async_set(PUH2, "off")
    await hass.async_block_till_done()
    laite.kutsut.clear()
    return p


async def test_palohalytys_kun_oma_kaynnistys_on_matkalla(hass, laite):
    p = await _kaynnistys_matkalla(hass, laite)
    p._komenna("kylpy", True)
    await hass.async_block_till_done()
    await p.aseta_palotauko(True)                            # laitteen tila on vielä «off»
    assert laite.kutsut == [(PUH, "turn_on"), (PUH, "turn_off")]
    await laite.ilmoita(PUH, "on")
    await laite.ilmoita(PUH, "off")
    await laite.kulu(5 * 60)
    assert len(laite.kutsut) == 2 and laite.huomiot() == [] and p.omat["kylpy"] is False


async def test_palohalytys_ennen_jonossa_olevaa_kaynnistysta(hass, laite):
    p = await _kaynnistys_matkalla(hass, laite)
    jonossa = p._ohjaa("kylpy", True)
    p._odota_vahvistusta("kylpy", True)
    await p.aseta_palotauko(True)
    await jonossa
    assert laite.kutsut == [(PUH, "turn_off")]


async def test_palohalytyksen_sammutus_uusitaan_jos_laite_ei_tottele(hass, laite):
    p = await _kaynnistys_matkalla(hass, laite)
    p._komenna("kylpy", True)
    await hass.async_block_till_done()
    await p.aseta_palotauko(True)
    await laite.ilmoita(PUH, "on")
    await laite.kulu(125)
    assert laite.kutsut == [(PUH, "turn_on"), (PUH, "turn_off"), (PUH, "turn_off")]


async def test_asukkaan_kaynnistysta_ei_sammuteta_tarkistuksessa(hass, laite):
    """«Sammuta käsin käynnistetty» on pois: asukas käynnistää puhaltimen alle 2 min oman sammutuksen jälkeen."""
    p = laite.p
    p.oppivat["kylpy"].aset["kasin_sammutus"] = 0.0
    await laite.kuivaksi()
    await laite.ilmoita(PUH, "off")
    await laite.kulu(60)
    await laite.ilmoita(PUH, "on")
    await laite.kulu(5 * 60)
    assert laite.kutsut == [(PUH, "turn_off")] and [x["tulos"] for x in p.loki["kylpy"]] == ["ok"]
