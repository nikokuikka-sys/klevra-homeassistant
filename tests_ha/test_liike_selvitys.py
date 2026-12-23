"""🚶 «Miksi valo ei syttynyt?» oikealla HA-ytimellä (Niko 23.12.2026, vaatehuone). Automaatiot kootaan samoista rungoista kuin sovellus
tallentaa (tests/test_liike_simulaatio.py), ja syy luetaan HA:n omista ajojäljistä. Aika on aamu 23.12.2026 Helsingissä."""
import asyncio
import pathlib
import sys
from datetime import timedelta

import pytest
from homeassistant.setup import async_setup_component

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests"))
import test_liike_simulaatio as L  # noqa: E402

from custom_components.klevra import hallinta as H  # noqa: E402

A, KATTO, KAAPIT, LUX = "binary_sensor.vaatehuone_liike", "light.vaatehuone_katto", "switch.vaatekaapit", "sensor.vaatehuone_lux"
KUVA = dict(valitut=[KATTO, KAAPIT], odotus_min=3, vain_pimealla=True, yotila=True, yo_kirkkaus=10, yo_alku="22:00", yo_loppu="08:00", lasnaolo=True, lasnaolo_min=5)


@pytest.fixture
async def koti(hass, freezer, monkeypatch):
    monkeypatch.setattr(L, "HIMMENNETTAVAT", L.HIMMENNETTAVAT | {KATTO})
    await hass.config.async_set_time_zone("Europe/Helsinki")
    hass.config.latitude, hass.config.longitude = 60.2, 24.9
    freezer.move_to("2026-12-23 05:50:00+00:00")          # klo 7.50, aurinko nousee noin 9.25
    h = H.Hallinta(hass)

    async def kytke(k):
        for e in L_lista(k.data.get("entity_id")):
            hass.states.async_set(e, "on" if k.service == "turn_on" else "off", {"friendly_name": e.split(".")[1]})

    def L_lista(x):
        return x if isinstance(x, list) else [x]

    for d in ("light", "switch"):
        hass.services.async_register(d, "turn_on", kytke)
        hass.services.async_register(d, "turn_off", kytke)
    for e in (A, KATTO, KAAPIT):
        hass.states.async_set(e, "off", {"friendly_name": e.split(".")[1]})

    class Koti:
        async def asetu(self):
            for _ in range(40):
                await asyncio.sleep(0)

        async def automaatiot(self, *paketit, **kuva):
            rivit = L.automaatiot(L.liike_rungot(A, **kuva)) if kuva else []
            rivit += [h._automaatio_yaml(p) for p in paketit]
            assert await async_setup_component(hass, "automation", {"automation": rivit})
            await hass.async_block_till_done()

        async def klo(self, utc):
            freezer.move_to("2026-12-23 %s:00+00:00" % utc)

        async def tila(self, e, s):
            hass.states.async_set(e, s, {"friendly_name": e.split(".")[1]})
            await self.asetu()

        async def liike(self):
            await self.tila(A, "off")
            await self.tila(A, "on")

        async def kulu(self, s):
            freezer.tick(timedelta(seconds=s))
            await self.asetu()

        async def kytke(self, eid, palvelu):
            await hass.services.async_call("automation", palvelu, {"entity_id": eid}, blocking=True)

        async def selvita(self):
            return (await h._liike_selvitys({"entiteetti": A}))["liike_selvitys"]

    yield Koti()
    if hass.services.has_service("automation", "turn_off"):
        await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)


def lux(tapa="lux", alle=5):
    return {"tunnus": "lvlux", "nimi": "Liike · lux", "laukaisimet": [{"laji": "tila", "id": A, "mihin": "on"}],
            "ehdot": [{"laji": "pimea_lux", "tapa": tapa, "id": LUX, "alle": alle, "vanha_h": 6}],
            "toiminnot": [{"entity_id": KATTO, "palvelu": "light.turn_on", "data": {}}]}


async def test_vaatehuoneen_asetus_klo_750_syttyy_himmeana(koti):
    await koti.automaatiot(**KUVA)
    await koti.liike()
    r = await koti.selvita()
    assert r["syy"] == {"koodi": "himmea", "kirkkaus": 10, "laitteet": ["vaatehuone_katto"]}
    paiva = next(a for a in r["automaatiot"] if a["tunnus"].startswith("lv"))
    assert paiva["tulos"] == {"koodi": "aika", "alku": "08:00", "loppu": "22:00"} and paiva["viimeksi"] is None


async def test_paivalla_aurinko_estaa(koti):
    await koti.automaatiot(**KUVA)
    await koti.klo("10:00")
    await koti.liike()
    r = await koti.selvita()
    assert r["syy"]["koodi"] == "valoisaa_aurinko" and r["syy"]["automaatio"].startswith("Liike")


async def test_puolikirkas_ei_ole_himmea(koti):
    await koti.automaatiot(**{**KUVA, "yo_kirkkaus": 60})
    await koti.liike()
    assert (await koti.selvita())["syy"]["koodi"] == "sytytti"


async def test_yolla_ei_kaytossa(koti):
    await koti.automaatiot(**{**KUVA, "yo_tapa": "pois", "lasnaolo": False})
    await koti.liike()
    assert (await koti.selvita())["syy"]["koodi"] == "aika"


@pytest.mark.parametrize("lukema,koodi", [("5.1", "valoisaa_lux"), ("5.04", "sytytti"), ("4.9", "sytytti"), ("unavailable", "sytytti")])
async def test_lux_raja_kuuluu_mukaan(koti, lukema, koodi):
    """Sovellus ehdottaa kynnykseksi nykyistä lukemaa (yksi desimaali): tasainen pimeä huone ei saa jäädä siihen. Puuttuva lukema palaa aurinkoon (klo 7.50 pimeää)."""
    await koti.kulu(60)
    await koti.tila(LUX, lukema)
    await koti.automaatiot(lux())
    await koti.liike()
    s = (await koti.selvita())["syy"]
    assert s["koodi"] == koodi
    if koodi == "valoisaa_lux":
        assert s["raja"] == 5 and s["lukema_nyt"] == 5.1 and s["vanha"] is False and s["anturi"] == LUX


async def test_vanha_lux_paivalla(koti):
    await koti.tila(LUX, "1")
    await koti.automaatiot(lux())
    await koti.klo("12:00")
    await koti.liike()
    s = (await koti.selvita())["syy"]
    assert s["koodi"] == "valoisaa_lux" and s["vanha"] is True


async def test_valon_palaessa_mitattu_lux_ei_esta(koti):
    """Paristoanturi mittasi 80 lx valon palaessa eikä raportoi sammutuksen jälkeen. Aamulla pimeässä uusi liike sytyttää silti."""
    await koti.automaatiot(lux())
    await koti.tila(KATTO, "on")
    await koti.kulu(20)
    await koti.tila(LUX, "80")
    await koti.kulu(60)
    await koti.tila(KATTO, "off")
    await koti.kulu(60)
    await koti.liike()
    assert (await koti.selvita())["syy"]["koodi"] == "sytytti"


async def test_sammutuksen_jalkeen_mitattu_lux_estaa(koti):
    """Lukema on mitattu valon sammuttua: huone on aidosti valoisa, joten raja pitää."""
    await koti.automaatiot(lux())
    await koti.tila(KATTO, "on")
    await koti.kulu(20)
    await koti.tila(KATTO, "off")
    await koti.kulu(60)
    await koti.tila(LUX, "80")
    await koti.liike()
    s = (await koti.selvita())["syy"]
    assert s["koodi"] == "valoisaa_lux" and s["vanha"] is False


async def test_valon_palaessa_mitattu_lux_paivalla_ei_sytyta_arvauksella(koti):
    await koti.klo("10:00")
    await koti.automaatiot(lux())
    await koti.tila(KATTO, "on")
    await koti.tila(LUX, "80")
    await koti.kulu(60)
    await koti.tila(KATTO, "off")
    await koti.liike()
    s = (await koti.selvita())["syy"]
    assert s["koodi"] == "valoisaa_lux" and s["vanha"] is True


async def test_automaatio_pois(koti):
    await koti.automaatiot(valitut=[KATTO])
    await koti.kytke("automation.liike_binary_sensor_vaatehuone_liike", "turn_off")
    await koti.liike()
    r = await koti.selvita()
    assert r["syy"]["koodi"] == "automaatio_pois" and r["automaatiot"][0]["kaytossa"] is False


async def test_sammutettu_liikkeen_aikana_ja_tunnistin_jai_paalle(koti):
    await koti.automaatiot(valitut=[KATTO])
    await koti.liike()
    assert (await koti.selvita())["syy"]["koodi"] == "sytytti" and (await koti.selvita())["jatkuu"] is False
    await koti.kulu(30)
    await koti.tila(KATTO, "off")                       # käsin kytkimestä
    await koti.kulu(60)
    await koti.tila(A, "on")                            # uusi liike, mutta tila ei muutu
    r = await koti.selvita()
    assert r["syy"]["koodi"] == "sammutettu_liikkeen_aikana" and r["jatkuu"] is True


async def test_jata_paalle_estaa_uuden_sytytyksen(koti):
    await koti.automaatiot(valitut=[KATTO], aamu=True, aamu_laitteet=[KATTO])
    await koti.liike()
    await koti.kulu(120)
    await koti.tila(KATTO, "off")
    await koti.liike()
    assert (await koti.selvita())["syy"]["koodi"] == "jo_kaynnissa"


async def test_valo_ei_yhteytta_ja_puuttuva_valo(koti):
    await koti.automaatiot(valitut=[KATTO])
    await koti.liike()
    await koti.tila(KATTO, "unavailable")
    assert (await koti.selvita())["syy"] == {"koodi": "valo_ei_yhteytta", "laitteet": ["vaatehuone_katto"]}


async def test_entiteetin_nimi_vaihtui(hass, koti):
    await koti.automaatiot(valitut=[KATTO])
    await koti.liike()
    hass.states.async_remove(KATTO)
    assert (await koti.selvita())["syy"]["koodi"] == "valo_puuttuu"
    hass.states.async_remove(A)
    assert (await koti.selvita())["syy"]["koodi"] == "anturi_puuttuu"


async def test_anturi_ei_yhteytta_ja_ei_ohjausta(koti):
    await koti.automaatiot(valitut=[KATTO])
    await koti.tila(A, "unavailable")
    assert (await koti.selvita())["syy"]["koodi"] == "anturi_ei_yhteytta"


async def test_ei_ohjausta(koti):
    await koti.automaatiot({"tunnus": "muu", "nimi": "Muu", "kello": "06:00", "toiminnot": [{"entity_id": KATTO, "palvelu": "light.turn_on", "data": {}}]})
    await koti.liike()
    assert (await koti.selvita())["syy"]["koodi"] == "ei_ohjausta"


async def test_kaksi_automaatiota_toinen_ajaa(koti):
    """Saman tunnistimen toinen automaatio on estetty, toinen sytyttää: tulos on sytytys, ja molemmat näkyvät."""
    await koti.tila(LUX, "50")
    await koti.automaatiot(lux(), valitut=[KATTO])
    await koti.liike()
    r = await koti.selvita()
    assert r["syy"]["koodi"] == "sytytti" and sorted(a["tulos"]["koodi"] for a in r["automaatiot"]) == ["ajoi", "valoisaa_lux"]


async def test_kaatunut_valo_on_virhe(hass, koti):
    async def kaadu(_k):
        raise RuntimeError("laite ei vastaa")

    await koti.automaatiot(valitut=[KATTO])
    hass.services.async_register("light", "turn_on", kaadu)
    await koti.liike()
    s = (await koti.selvita())["syy"]
    assert s["koodi"] == "virhe" and "laite ei vastaa" in s["viesti"]


async def test_vain_tunnistin_kelpaa(koti):
    from custom_components.klevra.hallinta import Hylatty

    h = H.Hallinta(None)
    for x in ("light.a", "", None, "binary_sensor.a; b", "binary_sensor.A"):
        with pytest.raises(Hylatty, match="laite_ei_kelpaa"):
            await h._liike_selvitys({"entiteetti": x})
