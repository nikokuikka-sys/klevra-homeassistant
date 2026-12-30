"""🎛️ Kaukosäädin tilanteille ja himmennykseen (Niko 29.12.2026 klo 11.27, lisäosa 1.175.0): huoneen valot, liukuva himmennys, tilanteen palautus ja valmis pohja. Keksityt laitteet."""
import asyncio

import pytest
from homeassistant.const import EntityCategory
from homeassistant.helpers import area_registry as ar, entity_registry as er
from test_kytkinkohteet_ha import LAMPPU, PUH, talo, valmis  # noqa: F401
from test_viisinappi_ha import IKEA, _pyynto, ikea  # noqa: F401

from custom_components.klevra import kytkinkohteet as K

TILANNE = {"nimi": "Leffa", "toiminnot": [{"entity_id": LAMPPU, "kyky": "kirkkaus", "arvo": 20}, {"entity_id": PUH, "kyky": "onoff", "arvo": False}]}


async def odota(ehto, aika=2.0):
    for _ in range(int(aika / 0.01)):
        if ehto():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("ehto ei täyttynyt")


@pytest.fixture
async def olohuone(hass, ikea):  # noqa: F811
    a = ar.async_get(hass).async_get_or_create("Olohuone")
    rek = er.async_get(hass)
    ikea.valot = []
    for n in ("a", "b", "c"):
        e = rek.async_get_or_create("light", "testi", n, suggested_object_id=f"olo_{n}")
        rek.async_update_entity(e.entity_id, area_id=a.id)
        ikea.aseta(e.entity_id, "off", supported_color_modes=["brightness"] if n != "c" else ["onoff"])
        ikea.valot.append(e.entity_id)
    m = rek.async_get_or_create("light", "testi", "merkki", suggested_object_id="olo_merkki", entity_category=EntityCategory.CONFIG)
    rek.async_update_entity(m.entity_id, area_id=a.id)
    ikea.aseta(m.entity_id, "off", supported_color_modes=["brightness"])
    ikea.merkki = m.entity_id
    p = rek.async_get_or_create("light", "testi", "piilo", suggested_object_id="olo_piilo", hidden_by=er.RegistryEntryHider.USER)
    rek.async_update_entity(p.entity_id, area_id=a.id)
    ikea.aseta(p.entity_id, "off", supported_color_modes=["brightness"])

    async def _valo(call):
        idt = call.data["entity_id"]
        for e in [idt] if isinstance(idt, str) else idt:
            ikea.kutsut.append((e, dict(call.data)))
            if e in ikea.rikki:
                raise RuntimeError("ei vastaa")
            kirk = call.data.get("brightness", round(call.data.get("brightness_pct", 100) * 2.55))
            ikea.aseta(e, "on", call.context, brightness=kirk, **{k: v for k, v in call.data.items() if k in ("color_temp_kelvin", "xy_color")})

    hass.services.async_register("light", "turn_on", _valo)
    ikea.huone = f"area.{a.id}"
    return ikea


@pytest.fixture
def nopea(monkeypatch):
    monkeypatch.setattr(K, "LIUKU_S", 0.02), monkeypatch.setattr(K, "LIUKU_VALO_S", 0.0)


async def vapauta(hass, ylos=True):
    hass.bus.async_fire("zha_event", {"device_ieee": IKEA, "endpoint_id": 1, "cluster_id": 8, "command": "stop_with_on_off" if ylos else "stop", "args": [], "params": {}})
    await asyncio.sleep(0)


def taso(t, e=LAMPPU):
    return t.hass.states.get(e).attributes.get("brightness") or 0


async def paina(hass, painike, tapa="pitka"):
    """Painallus ilman odotusta: async_block_till_done odottaisi liu’un loppuun."""
    from test_viisinappi_ha import EVENTIT

    c, k, p = EVENTIT[(painike, tapa)]
    hass.bus.async_fire("zha_event", {"device_ieee": IKEA, "endpoint_id": 1, "cluster_id": k, "command": c, "args": list(p.values()), "params": p})


# ── Liukuva himmennys ──

async def liuku(t, kohde=LAMPPU):
    await t.tee("kytkinkohde_kirjoita", _pyynto(kohde, t.l("ylos", "kirkkaammaksi", "pitka"), t.l("alas", "himmeammaksi", "pitka")))


async def test_pitka_painallus_liukuu_ja_pysahtyy_vapautukseen(hass, ikea, nopea):  # noqa: F811
    await liuku(ikea)
    ikea.aseta(LAMPPU, "on", brightness=26)
    await paina(hass, "ylos")
    await odota(lambda: taso(ikea) > 90)
    await vapauta(hass)
    await valmis(hass)
    n, t = len(ikea.kutsut), taso(ikea)
    await asyncio.sleep(0.1)
    assert len(ikea.kutsut) == n and taso(ikea) == t < 250, "vapautus pysäyttää"
    await paina(hass, "alas")
    await odota(lambda: taso(ikea) < t - 40)
    await vapauta(hass, ylos=False)
    await valmis(hass)
    assert ikea.tila(LAMPPU) == "on"


async def test_liuku_loppuu_ilman_vapautustakin(hass, ikea, nopea, monkeypatch):  # noqa: F811
    await liuku(ikea)
    ikea.aseta(LAMPPU, "on", brightness=200)
    await paina(hass, "ylos")
    await odota(lambda: taso(ikea) == 255)
    await valmis(hass)          # täysi kirkkaus: ei enää komentoja
    n = len(ikea.kutsut)
    assert n <= 5, "täydessä kirkkaudessa liuku loppuu heti eikä vasta katossa"
    await asyncio.sleep(0.1)
    assert len(ikea.kutsut) == n
    monkeypatch.setattr(K, "LIUKU_ENINTAAN_S", 0.05), monkeypatch.setattr(K, "LIUKU", 1)
    ikea.aseta(LAMPPU, "on", brightness=26)
    ikea.k._portaat.clear()
    await paina(hass, "ylos")
    await asyncio.wait_for(valmis(hass), 2)
    assert 26 < taso(ikea) < 100, "katto pysäyttää liu’un, vaikka vapautusta ei kuulu"


async def test_vapautus_ennen_ohjausta_on_yksi_porras(hass, ikea, nopea):  # noqa: F811
    await liuku(ikea)
    ikea.aseta(LAMPPU, "on", brightness=51)
    await paina(hass, "ylos")
    await vapauta(hass)
    await valmis(hass)
    assert len(ikea.kutsut) == 1 and taso(ikea) == 102


async def test_toinen_kaukosaadin_ei_pysayta_eika_liu_uta(hass, ikea, nopea):  # noqa: F811
    await liuku(ikea)
    ikea.aseta(LAMPPU, "on", brightness=26)
    await paina(hass, "ylos")
    hass.bus.async_fire("zha_event", {"device_ieee": "00:00:00:00:00:00:00:99", "endpoint_id": 1, "cluster_id": 8, "command": "stop_with_on_off", "args": [], "params": {}})
    await odota(lambda: taso(ikea) > 120)
    await vapauta(hass)
    await valmis(hass)


async def test_valoa_ei_sytyteta_uudelleen_kesken_liu_un(hass, ikea, nopea, monkeypatch):  # noqa: F811
    monkeypatch.setattr(K, "LIUKU", 1)
    await liuku(ikea)
    ikea.aseta(LAMPPU, "on", brightness=26)
    await paina(hass, "ylos")
    await asyncio.sleep(1.6)
    ikea.aseta(LAMPPU, "off")
    await valmis(hass)
    assert ikea.tila(LAMPPU) == "off"


@pytest.mark.parametrize("vaihe", ["matkalla", "perilla", "vapautus"])
async def test_sammutus_voittaa_matkalla_olevan_portaan(hass, ikea, nopea, monkeypatch, vaihe):  # noqa: F811
    """🔴 Valo sammutetaan, kun porraskomento on jo lähtenyt: komento sytyttää valon, mutta liuku loppuu ja valo sammuu."""
    await liuku(ikea)
    ikea.aseta(LAMPPU, "on", brightness=26)
    n = []

    async def hidas(call):
        n.append(1)
        if len(n) == 3 and vaihe != "perilla":
            ikea.aseta(LAMPPU, "off")
            if vaihe == "vapautus":                            # painike nousee samalla hetkellä
                await vapauta(hass)
            await asyncio.sleep(0.01)
        ikea.aseta(LAMPPU, "on", call.context, brightness=round(call.data["brightness_pct"] * 2.55))
        if len(n) == 3 and vaihe == "perilla":                 # sammutuksen tieto ja portaan tulos tulevat vasta komennon jälkeen
            hass.loop.call_later(0.005, lambda: (ikea.aseta(LAMPPU, "off"), ikea.aseta(LAMPPU, "on", brightness=60)))
    hass.services.async_register("light", "turn_on", hidas)
    await paina(hass, "ylos")
    await odota(lambda: len(n) >= 3)
    await asyncio.sleep(0.15)
    await valmis(hass)
    assert ikea.tila(LAMPPU) == "off" and len(n) == 3


async def test_seinasta_uudelleen_sytytetty_jaa_palamaan(hass, ikea, nopea, monkeypatch):  # noqa: F811
    """Seinäkytkin: valo pois ja heti takaisin portaiden välissä. Liuku loppuu, mutta valo jää palamaan."""
    monkeypatch.setattr(K, "LIUKU_S", 0.4), monkeypatch.setattr(K, "LIUKU_KAIKU_S", 0.05)
    await liuku(ikea)
    ikea.aseta(LAMPPU, "on", brightness=26)
    await paina(hass, "ylos")
    await odota(lambda: ikea.kutsut)
    await asyncio.sleep(0.02)
    ikea.aseta(LAMPPU, "off")
    await asyncio.sleep(0.1)
    ikea.aseta(LAMPPU, "on", brightness=80)
    n = len(ikea.kutsut)
    await asyncio.sleep(0.5)
    await valmis(hass)
    assert ikea.tila(LAMPPU) == "on" and len(ikea.kutsut) == n


async def test_halytyksen_valoa_ei_sammuteta_liu_un_jalkeen(hass, ikea, nopea, monkeypatch):  # noqa: F811
    """🚨 Palohälytys vilkuttaa valoja: liuku loppuu, mutta ei sammuta hälytyksen sytyttämää valoa."""
    await liuku(ikea)
    ikea.aseta(LAMPPU, "on", brightness=26)
    await paina(hass, "ylos")
    await odota(lambda: taso(ikea) > 60)
    monkeypatch.setattr(ikea.k, "_halytys", lambda: True)
    ikea.aseta(LAMPPU, "off")
    ikea.aseta(LAMPPU, "on", brightness=255)
    await asyncio.sleep(0.1)
    await valmis(hass)
    assert ikea.tila(LAMPPU) == "on"


async def test_huoneen_muut_valot_liukuvat_kun_yksi_sammutetaan(hass, olohuone, nopea, monkeypatch):  # noqa: F811
    monkeypatch.setattr(K, "LIUKU", 2)
    t = olohuone
    await liuku(t, t.huone)
    for e in t.valot[:2]:
        t.aseta(e, "on", brightness=26)
    await paina(hass, "ylos")
    await odota(lambda: taso(t, t.valot[0]) > 60)
    t.aseta(t.valot[0], "off")
    t.aseta(t.valot[0], "on", brightness=70)                   # matkalla ollut porras
    await odota(lambda: t.tila(t.valot[0]) == "off")
    assert taso(t, t.valot[1]) < 200, "sammutettu ei odota liu’un loppua"
    await odota(lambda: taso(t, t.valot[1]) == 255)
    await valmis(hass)
    assert [t.tila(e) for e in t.valot[:2]] == ["off", "on"]


async def test_klevran_pysaytys_lopettaa_liu_un(hass, ikea, nopea, monkeypatch):  # noqa: F811
    monkeypatch.setattr(K, "LIUKU", 1)
    await liuku(ikea)
    ikea.aseta(LAMPPU, "on", brightness=26)
    await paina(hass, "ylos")
    await odota(lambda: ikea.kutsut)
    ikea.k.lopeta()
    await valmis(hass)
    assert taso(ikea) < 120


# ── Huone ──

async def test_huoneen_valot_luettelossa_ja_paalle_pois(hass, olohuone):
    t = olohuone
    h = [x for x in (await t.tee("kytkinkohteet"))["kohteet"] if x["laji"] == "area"]
    assert [(x["id"], x["nimi"], x["valot"], x["himmenee"]) for x in h] == [(t.huone, "Olohuone", t.valot, True)], "merkkivalo ja piilotettu valo eivät ole huoneen valoja"
    r = await t.tee("kytkinkohde_kirjoita", _pyynto(t.huone, t.l("keski")))
    assert r["saanto"]["kohde"] == t.huone and r["saanto"]["muokattu"] is False and "entity_id" not in t.rivit()[0]["actions"][0]["data"]
    t.aseta(t.valot[0], "on")
    await t.nappi("keski")
    assert [t.tila(e) for e in t.valot] == ["off"] * 3, "yksikin palava valo → kaikki pois"
    await t.nappi("keski")
    assert [t.tila(e) for e in t.valot] == ["on"] * 3 and t.tila(t.merkki) == "off"


async def test_huone_kiellot_ja_tyhja_huone(hass, olohuone):
    t = olohuone
    assert await t.syy("kytkinkohde_kirjoita", _pyynto("area.tyhja", t.l("keski"))) == "kohdetta_ei_loydy"
    assert await t.syy("kytkinkohde_kirjoita", _pyynto(t.huone, t.l("keski"), sammuu_min=30)) == "aika_ei_kelpaa"
    t.aseta(t.valot[1], "off", friendly_name="Kiuas")
    await t.tee("kytkinkohde_kirjoita", _pyynto(t.huone, t.l("keski")))
    await t.nappi("keski")
    kielletty = t.k.kielletty(t.valot[1])
    assert kielletty and t.tila(t.valot[1]) == "off" and t.tila(t.valot[0]) == "on"


async def test_huoneen_himmennys_saataa_palavia(hass, olohuone):
    t = olohuone
    await t.tee("kytkinkohde_kirjoita", _pyynto(t.huone, t.l("ylos", "kirkkaammaksi"), t.l("alas", "himmeammaksi")))
    t.aseta(t.valot[0], "on", brightness=102)
    await t.nappi("ylos")
    assert taso(t, t.valot[0]) == 153 and [t.tila(e) for e in t.valot] == ["on", "off", "off"]
    t.aseta(t.valot[0], "off")
    t.k._portaat.clear()
    await t.nappi("ylos")
    assert [t.tila(e) for e in t.valot] == ["on", "on", "off"], "pimeässä huoneessa syttyvät himmennettävät valot"


async def test_huoneen_kokeilu_palauttaa_jokaisen_valon(hass, olohuone):
    t = olohuone
    t.aseta(t.valot[0], "on", brightness=90)
    k = (await t.tee("kytkinkohde_kokeile", _pyynto(t.huone, t.l("keski"))))["koe"]
    assert k["ajetaan"] is True
    await t.nappi("keski")
    assert [t.tila(e) for e in t.valot] == ["off"] * 3
    await t.tee("kytkinkohde_kokeile_lopeta")
    assert [t.tila(e) for e in t.valot] == ["on", "off", "off"] and taso(t, t.valot[0]) == 90 and t.k.palautus == {}


async def test_huoneen_kokeilu_loppuu_painike_pohjassa(hass, olohuone, nopea, monkeypatch):
    """🔴 a1260 29.12.2026: liuku ei saa jatkua palautettujen valojen päälle."""
    monkeypatch.setattr(K, "LIUKU", 3)
    t = olohuone
    for e in t.valot[:2]:
        t.aseta(e, "on", brightness=26)
    await t.tee("kytkinkohde_kokeile", _pyynto(t.huone, t.l("ylos", "kirkkaammaksi", "pitka"), t.l("alas", "himmeammaksi", "pitka")))
    await paina(hass, "ylos")
    await odota(lambda: taso(t, t.valot[0]) > 40)
    await t.tee("kytkinkohde_kokeile_lopeta")
    assert max(d.get("brightness_pct", 0) for _e, d in t.kutsut) < 80, "liuku loppuu heti eikä vasta täydessä kirkkaudessa"
    n = len(t.kutsut)
    await asyncio.sleep(0.15)
    assert [taso(t, e) for e in t.valot[:2]] == [26, 26] and len(t.kutsut) == n and t.k.palautus == {}
    await vapauta(hass)
    await valmis(hass)


async def test_huoneen_epaonnistunut_sammutus_sailyttaa_ajastuksen(hass, olohuone):
    """🔴 a1260 29.12.2026: valo jäi päälle, joten myös sen ajastettu sammutus jää."""
    t = olohuone
    e = t.valot[0]
    t.aseta(e, "on", brightness=90)
    ajastus = {"asti": 4e9, "jatkaa": False, "saanto": "x", "kaynnistys": t.k._kaynnistys}
    t.k.ajastukset[e] = dict(ajastus)

    async def rikki(_call):
        raise RuntimeError("ei vastaa")
    aito = hass.services.async_services_internal()["light"]["turn_off"].job.target
    hass.services.async_register("light", "turn_off", rikki)
    await t.tee("kytkinkohde_kirjoita", _pyynto(t.huone, t.l("keski")))
    await t.nappi("keski")
    assert t.tila(e) == "on" and t.k.ajastukset[e]["asti"] == 4e9
    hass.services.async_register("light", "turn_off", aito)
    await t.nappi("keski")
    assert t.tila(e) == "off" and e not in t.k.ajastukset


# ── Toinen painallus palauttaa ──

async def leffa(t, **x):
    p = {"nimi": "Vasen → Leffa", "kohde": None, "laukaisimet": [t.l("vasen", "aja")], "tilanne": "7", "tilanteen_sisalto": TILANNE, "sammuu_min": None, "kosteus_jatkaa": False, "palauta": True, **x}
    return await t.tee("kytkinkohde_kirjoita", p)


async def test_toinen_painallus_palauttaa_edellisen_tilan(hass, olohuone):
    t = olohuone
    r = await leffa(t)
    assert r["saanto"]["palauta"] is True and r["saanto"]["muokattu"] is False
    t.aseta(LAMPPU, "on", brightness=200, color_mode="color_temp", color_temp_kelvin=2700), t.aseta(PUH, "on")
    await t.nappi("vasen")
    assert taso(t) == 51 and t.tila(PUH) == "off"
    await t.uudelleen()         # Home Assistant käynnistyi välissä
    await t.nappi("vasen")
    assert taso(t) == 200 and t.tila(PUH) == "on" and any(isinstance(d, dict) and d.get("color_temp_kelvin") == 2700 for _e, d in t.kutsut)
    await t.nappi("vasen")
    assert taso(t) == 51, "kolmas painallus ajaa tilanteen uudelleen"


async def test_muutettu_tilanne_ajetaan_uudelleen_eika_palauteta(hass, olohuone, monkeypatch):
    t = olohuone
    monkeypatch.setattr(K, "PALAUTA_HETI_S", 0)
    await leffa(t)
    t.aseta(LAMPPU, "on", brightness=200), t.aseta(PUH, "on")
    await t.nappi("vasen")
    t.aseta(LAMPPU, "off")      # asukas sammutti valon: tilanne ei ole enää voimassa
    await t.nappi("vasen")
    assert t.tila(LAMPPU) == "on" and taso(t) == 51 and t.tila(PUH) == "off"
    next(iter(t.k.ennen.values()))["aika"] -= K.PALAUTA_S + 1
    await t.nappi("vasen")
    assert t.tila(LAMPPU) == "off" and t.tila(PUH) == "off", "vanhaa tilaa ei palauteta: tilanteen valo sammuu"


@pytest.mark.parametrize("vaihto", ["tilanne", "sisalto"])
async def test_vaihdettu_tilanne_ajetaan_eika_palauteta_vanhaa(hass, olohuone, vaihto):
    """🔴 a1260 29.12.2026: painike vaihdettiin Leffasta Iltaan. Ensimmäinen painallus ajaa Illan."""
    t = olohuone
    v = (await leffa(t))["saanto"]["tunnus"]
    t.aseta(LAMPPU, "on", brightness=200)
    await t.nappi("vasen")
    assert taso(t) == 51
    await leffa(t, tilanne="8" if vaihto == "tilanne" else "7", tilanteen_sisalto={"nimi": "Ilta", "toiminnot": [{"entity_id": LAMPPU, "kyky": "kirkkaus", "arvo": 60}]}, korvaa=[v])
    await t.nappi("vasen")
    assert taso(t) == 153, "uusi tilanne ajettiin"
    await t.nappi("vasen")
    assert taso(t) == 51, "toinen painallus palauttaa Iltaa edeltäneen tilan"


async def test_ilman_valintaa_tilanne_ajetaan_joka_painalluksella(hass, olohuone):
    t = olohuone
    await leffa(t, palauta=False)
    t.aseta(LAMPPU, "on", brightness=200)
    await t.nappi("vasen"), await t.nappi("vasen")
    assert taso(t) == 51 and t.k.ennen == {}
    assert await t.syy("kytkinkohde_kirjoita", _pyynto(LAMPPU, t.l("oikea"), palauta=True)) == "teko_ei_kelpaa"


async def test_palautus_ei_ohjaa_kiellettya_laitetta(hass, olohuone):
    t = olohuone
    await leffa(t)
    t.aseta(LAMPPU, "off"), t.aseta(PUH, "on")
    await t.nappi("vasen")
    t.aseta(PUH, "off", friendly_name="Kiuas")
    n = len(t.kutsut)
    await t.nappi("vasen")      # tilanteen oma sisältö on nyt kielletty: mitään ei ajeta eikä palauteta
    assert t.kutsut[n:] == [] and t.tulos()["syy"] == "sisalto_kielletty"
    m = next(iter(t.k.ennen.values()))
    await t.k._peru_tilanne("x", m, {PUH: {"tila": "off", "kirkkaus": None, "vari": None, "varma": True}})      # palautus tarkistaa kiellon itsekin
    assert PUH not in [e for e, _x in t.kutsut[n:]] and t.tila(PUH) == "off"


# ── Valmis pohja ──

def pohja(t, **x):
    return {"saannot": [_pyynto(t.huone, t.l("keski")), _pyynto(t.huone, t.l("ylos", "kirkkaammaksi"), t.l("alas", "himmeammaksi")),
                        _pyynto(t.huone, t.l("ylos", "kirkkaammaksi", "pitka"), t.l("alas", "himmeammaksi", "pitka")),
                        {"nimi": "Vasen → Leffa", "kohde": None, "laukaisimet": [t.l("vasen", "aja")], "tilanne": "7", "tilanteen_sisalto": TILANNE, "sammuu_min": None, "kosteus_jatkaa": False, "palauta": True}], **x}


async def test_valmis_pohja_kerralla(hass, olohuone):
    t = olohuone
    r = await t.tee("kytkinkohde_kirjoita_monta", pohja(t))
    assert len(r["saannot"]) == 4 == len(t.rivit()) and all(x["paalla"] and not x["muokattu"] for x in r["saannot"])
    await t.nappi("keski")
    assert t.tila(t.valot[0]) == "on"
    await t.nappi("vasen")
    assert taso(t) == 51
    assert await t.syy("kytkinkohde_kirjoita_monta", pohja(t)) == "painike_varattu"
    r = await t.tee("kytkinkohde_kirjoita_monta", pohja(t, korvaa=[x["tunnus"] for x in r["saannot"]]))
    assert len(r["korvattu"]) == 4 == len(t.rivit())


async def test_pohja_on_kaikki_tai_ei_mitaan(hass, olohuone, monkeypatch):
    t = olohuone
    vanha = await leffa(t)
    ennen, tilanteet = t.rivit(), dict(t.k.tilanteet)
    p = pohja(t, korvaa=[vanha["saanto"]["tunnus"]])
    assert await t.syy("kytkinkohde_kirjoita_monta", {"saannot": [p["saannot"][0], _pyynto("lock.ovi", t.l("oikea"))]}) == "kohde_ei_kelpaa" and t.rivit() == ennen
    assert await t.syy("kytkinkohde_kirjoita_monta", {"saannot": [p["saannot"][0], p["saannot"][0]]}) == "laukaisin_ei_kelpaa" and t.rivit() == ennen
    alkup, n = t.h._kirjoita_klevran, []

    async def rikki(*a, **k):
        n.append(1)
        if len(n) == 4:
            raise K.KohdeVirhe("takaisinluku_ei_tasmaa")
        return await alkup(*a, **k)

    monkeypatch.setattr(t.h, "_kirjoita_klevran", rikki)
    p["saannot"] = [p["saannot"][3], *p["saannot"][:3]]          # vanha sääntö korvataan ensin, neljäs kirjoitus epäonnistuu
    p["saannot"][0] = _pyynto(LAMPPU, t.l("vasen"))
    assert await t.syy("kytkinkohde_kirjoita_monta", p) == "takaisinluku_ei_tasmaa"
    assert t.rivit() == ennen and t.k.tilanteet == tilanteet
    t.aseta(LAMPPU, "on", brightness=200)
    await t.nappi("vasen")
    assert taso(t) == 51, "vanha tilannepainike toimii yhä"
