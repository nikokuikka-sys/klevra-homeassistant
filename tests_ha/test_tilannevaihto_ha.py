"""🔘 Tilannepainike vaihtaa aina jotain näkyvää (Niko 30.12.2026 klo 9.50: «kerran sammutti, sen jälkeen vain sytytti»). Kaukosäädin, kaksi valoa ja oikea automaatio. Keksityt laitteet."""
import asyncio
from types import SimpleNamespace as N

import pytest
from test_kaukosaadin_pohja_ha import leffa, odota, olohuone, taso  # noqa: F401
from test_kytkinkohteet_ha import LAMPPU, PUH, talo, valmis  # noqa: F401
from test_viisinappi_ha import ikea  # noqa: F401

from custom_components.klevra import kytkinkohteet as K, kytkinkohteet_ha as KH, tilannevaihto as TV


@pytest.fixture
async def elokuva(hass, olohuone, monkeypatch):  # noqa: F811
    t = olohuone
    monkeypatch.setattr(K, "PALAUTA_HETI_S", 0)              # painallusten välissä on aikaa, ellei testi sano muuta
    t.a, t.b = t.valot[:2]
    await leffa(t, tilanteen_sisalto=sisalto(t.a, t.b))

    async def paina():
        await t.nappi("vasen")
        for x, _omat in list(t.k._varmistus.values()):
            await asyncio.wait([x])
        await valmis(hass)
        return t.tulos().get("vaikutus")
    t.paina = paina
    t.kaksi = lambda: (t.tila(t.a), t.tila(t.b))
    t.muisti = lambda: next(iter(t.k.ennen.values()), None)
    return t


def sisalto(*valot, **x):
    return {"nimi": "Elokuva", "toiminnot": [{"entity_id": e, "kyky": "onoff", "arvo": True} for e in valot], **x}


async def test_kotona_nahty_sarja(elokuva):
    """Valot palavat jo ensimmäisellä painalluksella: aiemmin tilanteen oma tila muistettiin, ja jokainen painallus sytytti."""
    t = elokuva
    t.aseta(t.a, "on", brightness=255), t.aseta(t.b, "on", brightness=255)
    assert [(await t.paina(), t.kaksi()) for _ in range(4)] == [(TV.SAMMUTUS, ("off", "off")), (TV.TILANNE, ("on", "on")), (TV.PALAUTUS, ("off", "off")), (TV.TILANNE, ("on", "on"))]


@pytest.mark.parametrize("saavutettu", [False, True])
async def test_jumittunut_muisti_korjautuu_paivityksessa(elokuva, saavutettu):
    t = elokuva
    await t.paina()
    m = t.muisti()
    m["laitteet"] = [{"id": e, "tila": "on", "kirkkaus": 255} for e in (t.a, t.b)]
    for k in ("saavutettu", "vaiti", "kohteet"):
        m.pop(k)
    m["odotettu"] = {t.a: "on", t.b: "on"}                 # vanhan version muoto
    await t.k._tallenna()
    await t.uudelleen()
    assert await t.paina() == TV.SAMMUTUS and t.kaksi() == ("off", "off") and not t.k.ennen
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("on", "on")


async def test_yksi_vastaamaton_palautuksessa(elokuva, monkeypatch):
    """🔴 Muisti säilyy, valoa yritetään kahdesti, syy jää talteen, ja seuraavat painallukset vaihtavat yhä."""
    t = elokuva
    await t.paina()
    t.rikki.add(t.b)
    t.kutsut.clear()
    assert await t.paina() == TV.EI_VASTANNUT and t.kaksi() == ("off", "on")
    assert t.tulos()["syy"] == "osa_ei_vastannut" and t.tulos()["kohde"] and t.kutsut.count((t.b, "turn_off")) == 2 and t.kutsut.count((t.a, "turn_off")) == 1
    assert {x["id"]: x["tila"] for x in t.muisti()["laitteet"]} == {t.a: "off", t.b: "off"} and list(t.muisti()["kesken"]) == [t.b]
    await t.paina()
    assert t.kaksi() == ("on", "on") and {x["id"]: x["tila"] for x in t.muisti()["laitteet"]} == {t.a: "off", t.b: "off"}, "jumiin jäänyt valo ei muuta edellistä tilaa"
    t.rikki.clear()
    assert await t.paina() == TV.PALAUTUS and t.kaksi() == ("off", "off") and not t.k.ennen


async def test_kuollut_valo_ei_jumita(elokuva):
    """Toinen valo ei tottele koskaan: toinen vaihtaa silti joka painalluksella."""
    t = elokuva
    t.rikki.add(t.b)
    tilat = []
    for _ in range(4):
        await t.paina()
        tilat.append(t.tila(t.a))
    assert tilat == ["on", "off", "on", "off"]


async def test_tilanteen_vaiti_jaanyt_valo_yritetaan_uudelleen(hass, elokuva):
    t, n = elokuva, []
    aito = hass.services.async_services_internal()["light"]["turn_on"].job.target

    async def hidas(call):
        if call.data["entity_id"] == t.b and not n:
            n.append(1)                                      # ensimmäinen komento katosi matkalla
            return
        await aito(call)
    hass.services.async_register("light", "turn_on", hidas)
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("on", "on") and t.tulos()["ok"] and t.muisti()["vaiti"] == []


async def test_vastaamaton_tilanteessa_nakyy_tuloksessa(hass, elokuva):
    t = elokuva

    async def vaiti(call):
        if call.data["entity_id"] == t.a:
            t.aseta(t.a, "on", call.context)
    hass.services.async_register("light", "turn_on", vaiti)
    assert await t.paina() == TV.EI_VASTANNUT and t.tulos()["ok"] is False and t.tulos()["syy"] == "osa_ei_vastannut" and t.muisti()["vaiti"] == [t.b]


@pytest.mark.parametrize("n", [2, 3, 4])
async def test_nopeat_painallukset(hass, elokuva, monkeypatch, n):
    """Valojen tila tulee vasta hetken päästä: jokainen painallus kääntää silti, eikä valo jää väärään tilaan."""
    t = elokuva
    monkeypatch.setattr(K, "PALAUTA_HETI_S", 10)

    def laahaa(palvelu):
        async def kutsu(call):
            idt = call.data["entity_id"]
            t.kutsut.append((idt, palvelu))
            hass.loop.call_later(0.05, lambda: t.aseta(idt, "on" if palvelu == "turn_on" else "off", call.context))
        return kutsu
    for p in ("turn_on", "turn_off"):
        hass.services.async_register("light", p, laahaa(p))
    for _ in range(n):
        await t.nappi("vasen")
    await asyncio.sleep(0.15)
    await valmis(hass)
    assert t.kaksi() == (("off", "off") if n % 2 == 0 else ("on", "on"))
    assert [p for e, p in t.kutsut if e == t.a] == ["turn_on", "turn_off", "turn_on", "turn_off"][:n]


async def test_asukkaan_oma_muutos_valissa(elokuva, monkeypatch):
    t = elokuva
    monkeypatch.setattr(K, "PALAUTA_HETI_S", 10)
    await t.paina()
    t.aseta(t.a, "off"), t.aseta(t.b, "off")                 # seinästä heti perään: tilanne ei ole enää voimassa
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("on", "on")
    t.aseta(t.a, "on", brightness=60)                        # himmennys ei päätä tilannetta
    assert await t.paina() == TV.PALAUTUS and t.kaksi() == ("off", "off")


async def test_osin_paalla_olevat_valot(elokuva):
    t = elokuva
    t.aseta(t.a, "on", brightness=200)
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("on", "on")
    assert await t.paina() == TV.PALAUTUS and t.kaksi() == ("on", "off") and taso(t, t.a) == 200
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("on", "on")


async def test_uudelleenkaynnistys_valissa(elokuva):
    t = elokuva
    await t.paina()
    await t.uudelleen()
    assert await t.paina() == TV.PALAUTUS and t.kaksi() == ("off", "off")
    await t.uudelleen()
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("on", "on")


async def test_himmennys_joka_tilanne_vaihtaa_kirkkautta(hass, elokuva):
    """Kirkkaat valot, himmeä tilanne: ensimmäinen painallus himmentää eikä sammuta."""
    t = elokuva
    v = next(iter(t.k.tilanteet))
    t.k.tilanteet[v]["toiminnot"] = [{"entity_id": e, "kyky": "kirkkaus", "arvo": 20} for e in (t.a, t.b)]
    t.aseta(t.a, "on", brightness=255), t.aseta(t.b, "on", brightness=255)
    assert await t.paina() == TV.TILANNE and taso(t, t.a) == 51
    assert await t.paina() == TV.PALAUTUS and taso(t, t.a) == 255
    t.k.ennen.clear()
    t.aseta(t.a, "on", brightness=54), t.aseta(t.b, "on", brightness=50)       # valon oma pyöristys
    assert await t.paina() == TV.SAMMUTUS and t.kaksi() == ("off", "off")


async def test_kirkkautta_tukematon_valo_kaantyy_silti(hass, elokuva):
    t = elokuva
    t.k.tilanteet[next(iter(t.k.tilanteet))]["toiminnot"] = [{"entity_id": t.a, "kyky": "kirkkaus", "arvo": 20}]

    async def aina_taysi(call):
        t.aseta(t.a, "on", call.context, brightness=255)
    hass.services.async_register("light", "turn_on", aina_taysi)
    t.aseta(t.a, "on", brightness=255)
    assert [await t.paina() for _ in range(3)] == [TV.TILANNE, TV.SAMMUTUS, TV.TILANNE] and t.tila(t.a) == "on"


async def test_tilanne_joka_sammuttaa(elokuva):
    t = elokuva
    t.k.tilanteet[next(iter(t.k.tilanteet))]["toiminnot"] = [{"entity_id": t.a, "kyky": "onoff", "arvo": True}, {"entity_id": t.b, "kyky": "onoff", "arvo": False}, {"entity_id": PUH, "kyky": "onoff", "arvo": False}]
    t.aseta(t.b, "on", brightness=120), t.aseta(PUH, "on")
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("on", "off") and t.tila(PUH) == "off"
    assert await t.paina() == TV.PALAUTUS and t.kaksi() == ("off", "on") and taso(t, t.b) == 120 and t.tila(PUH) == "on"
    t.aseta(t.a, "on"), t.aseta(t.b, "off"), t.aseta(PUH, "off")
    assert await t.paina() == TV.SAMMUTUS and t.kaksi() == ("off", "off") and t.tila(PUH) == "off", "sammutus koskee vain valoja, jotka tilanne sytyttää"


async def test_pelkka_sammutustilanne_ei_sytyta(elokuva):
    t = elokuva
    t.k.tilanteet[next(iter(t.k.tilanteet))]["toiminnot"] = [{"entity_id": e, "kyky": "onoff", "arvo": False} for e in (t.a, t.b)]
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("off", "off")
    t.aseta(t.a, "on", brightness=90)
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("off", "off")
    assert await t.paina() == TV.PALAUTUS and t.kaksi() == ("on", "off") and taso(t, t.a) == 90


async def test_halytys_ei_sammuta_valoja(hass, elokuva):
    t = elokuva
    await t.paina()
    hass.data["klevra_paloturva"] = N(p=N(aktiivinen=True, asetukset={"valot": True}))
    t.kutsut.clear()
    await t.paina()
    assert t.tulos()["syy"] == "halytys_valot" and t.kaksi() == ("on", "on") and not t.kutsut and t.muisti()["laitteet"]
    hass.data["klevra_paloturva"].p.aktiivinen = False
    assert await t.paina() == TV.PALAUTUS and t.kaksi() == ("off", "off")


async def test_kesken_alkanut_halytys_palauttaa_valot(hass, elokuva):
    t = elokuva
    await t.paina()
    aito = hass.services.async_services_internal()["light"]["turn_off"].job.target

    async def syttyy(call):
        await aito(call)
        hass.data["klevra_paloturva"] = N(p=N(aktiivinen=True, asetukset={"valot": False}))
    hass.services.async_register("light", "turn_off", syttyy)
    await t.paina()
    assert t.tulos()["syy"] == "halytys_valot" and t.kaksi() == ("on", "on") and t.muisti()["laitteet"]


HALYTYKSET = {
    "palo": ("klevra_paloturva", lambda: N(p=N(aktiivinen=True, asetukset={"valot": False}))),
    "vuoto": ("klevra_paloturva", lambda: N(p=N(aktiivinen=False, vuodot={"binary_sensor.x": {}}, asetukset={}))),
    "murto": ("klevra_halytin", lambda: N(h=N(vaihe="halytys")))}


def pimea(t, **kirkas):
    """Tilanne «Yö»: ensimmäinen valo pois, toinen `kirkas` mukaan."""
    t.k.tilanteet[next(iter(t.k.tilanteet))]["toiminnot"] = [{"entity_id": t.a, "kyky": "onoff", "arvo": False}, {"entity_id": t.b, **(kirkas or {"kyky": "onoff", "arvo": True})}]


@pytest.mark.parametrize("laji", HALYTYKSET)
async def test_ensimmainen_ajo_ei_sammuta_halytyksessa(hass, elokuva, laji):
    """🚨 Myös ensimmäinen painallus: palo, vuoto tai murto. Mitään ei muisteta, joten hälytyksen jälkeen painike toimii alusta."""
    t = elokuva
    pimea(t)
    t.aseta(t.a, "on", brightness=200)
    avain, h = HALYTYKSET[laji]
    hass.data[avain] = h()
    t.kutsut.clear()
    await t.paina()
    assert t.tulos()["syy"] == "halytys_valot" and t.kaksi() == ("on", "off") and not t.kutsut and not t.k.ennen
    hass.data.pop(avain)
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("off", "on")


async def test_halytyksessa_ei_himmenneta_mutta_saa_sytyttaa(hass, elokuva):
    t = elokuva
    pimea(t, kyky="kirkkaus", arvo=10)
    t.k.tilanteet[next(iter(t.k.tilanteet))]["toiminnot"].pop(0)
    t.aseta(t.b, "on", brightness=250)
    avain, h = HALYTYKSET["vuoto"]
    hass.data[avain] = h()
    t.kutsut.clear()
    await t.paina()
    assert t.tulos()["syy"] == "halytys_valot" and not t.kutsut and taso(t, t.b) == 250
    t.aseta(t.b, "off")
    assert await t.paina() == TV.TILANNE and t.tila(t.b) == "on", "pimeään huoneeseen saa valon"


async def test_halytys_alkaa_kesken_ensimmaisen_ajon(hass, elokuva):
    t = elokuva
    t.k.tilanteet[next(iter(t.k.tilanteet))]["toiminnot"] = [{"entity_id": e, "kyky": "onoff", "arvo": False} for e in (t.a, t.b)]
    t.aseta(t.a, "on", brightness=200), t.aseta(t.b, "on", brightness=90)
    aito = hass.services.async_services_internal()["light"]["turn_off"].job.target

    async def syttyy(call):
        await aito(call)
        hass.data["klevra_paloturva"] = N(p=N(aktiivinen=True, asetukset={"valot": False}))
    hass.services.async_register("light", "turn_off", syttyy)
    t.kutsut.clear()
    await t.paina()
    assert t.tulos()["syy"] == "halytys_valot" and t.kaksi() == ("on", "on") and taso(t, t.a) == 200 and t.kutsut.count((t.b, "turn_off")) == 0


@pytest.mark.parametrize("vika", ["valo", "musiikki"])
async def test_halytys_kesken_ja_osa_epaonnistuu(hass, elokuva, monkeypatch, vika):
    """🔴 a1260 30.12.2026: virhe ohitti palautuksen, ja sammutettu valo jäi pimeäksi hälytyksen ajaksi."""
    t = elokuva
    t.k.tilanteet[next(iter(t.k.tilanteet))]["toiminnot"] = [{"entity_id": e, "kyky": "onoff", "arvo": False} for e in (t.a, t.b)]
    t.aseta(t.a, "on", brightness=200), t.aseta(t.b, "on", brightness=90)
    aito, aja, halyttaa = hass.services.async_services_internal()["light"]["turn_off"].job.target, t.k._aja_tilanne, [True]

    async def syttyy(call):
        await aito(call)
        if halyttaa[0]:
            hass.data["klevra_paloturva"] = N(p=N(aktiivinen=True, asetukset={"valot": False}))

    async def virheeseen(*x):
        await aja(*x)
        raise K.KohdeVirhe("osa_ei_vastannut" if vika == "valo" else "musiikki_ei_alkanut", vaikutus=TV.EI_VASTANNUT)
    hass.services.async_register("light", "turn_off", syttyy)
    monkeypatch.setattr(t.k, "_aja_tilanne", virheeseen)
    await t.paina()
    assert t.tulos()["syy"] == "halytys_valot" and t.kaksi() == ("on", "on") and taso(t, t.a) == 200
    hass.data.pop("klevra_paloturva")
    halyttaa[0] = False
    t.k.ennen.clear()
    await t.paina()
    assert t.tulos()["syy"] == ("osa_ei_vastannut" if vika == "valo" else "musiikki_ei_alkanut"), "ilman hälytystä virhe kerrotaan"


async def test_puhaltimen_saa_sammuttaa_palossa(hass, elokuva):
    t = elokuva
    t.k.tilanteet["7"] = {"nimi": "Yö", "toiminnot": [{"entity_id": PUH, "kyky": "onoff", "arvo": False}]}
    hass.data["klevra_paloturva"] = N(p=N(aktiivinen=True, asetukset={"valot": True}))
    t.aseta(PUH, "on")
    await t.paina()
    assert t.tila(PUH) == "off" and t.tulos()["ok"], t.tulos()


async def test_toisen_painikkeen_tilanne_valissa(hass, elokuva):
    """Kaksi tilannepainiketta samoihin valoihin: valot palavat yhä, mutta ensimmäisen tilanne ei ole enää voimassa."""
    t = elokuva
    t.k.tilanteet["7"]["toiminnot"] = [{"entity_id": e, "kyky": "kirkkaus", "arvo": 20} for e in (t.a, t.b)]
    await leffa(t, nimi="Oikea → Siivous", laukaisimet=[t.l("oikea", "aja")], tilanne="8", tilanteen_sisalto={"nimi": "Siivous", "toiminnot": [{"entity_id": e, "kyky": "kirkkaus", "arvo": 100} for e in (t.a, t.b)]})
    await t.paina()
    await t.nappi("oikea")
    assert taso(t, t.a) == 255 and len(t.k.ennen) == 1
    await t.paina()
    assert taso(t, t.a) == 51, "elokuva ajetaan uudelleen eikä palauteta aikaa ennen sitä"


async def test_uusi_painallus_peruu_vanhan_uusintayrityksen(hass, elokuva, monkeypatch):
    """🔴 Valo ei vastannut sytytykseen. Jos se sammutetaan toisella painalluksella, vanha uusinta ei sytytä sitä."""
    t = elokuva
    monkeypatch.setattr(K, "PALAUTA_HETI_S", 10)
    aito = hass.services.async_services_internal()["light"]["turn_on"].job.target

    async def hiljaa(call):
        if call.data["entity_id"] == t.b:
            t.kutsut.append((t.b, "turn_on"))
            return
        await aito(call)
    hass.services.async_register("light", "turn_on", hiljaa)
    await t.nappi("vasen")
    assert t.k._varmistus
    await t.nappi("vasen")
    n = len(t.kutsut)
    await asyncio.sleep(3 * KH.VASTAUS_S)
    assert t.kutsut[n:] == [] and t.tila(t.a) == "off"


async def test_kokeilun_aikana_tulos_kertoo_sen(elokuva):
    t = elokuva
    p = {"nimi": "Vasen → Elokuva", "kohde": None, "laukaisimet": [t.l("vasen", "aja")], "tilanne": "7", "tilanteen_sisalto": sisalto(t.a, t.b), "sammuu_min": None, "kosteus_jatkaa": False}
    await t.tee("kytkinkohde_kokeile", p)
    assert await t.paina() == TV.KOKEILU and t.kaksi() == ("off", "off")
    await t.tee("kytkinkohde_kokeile_lopeta")
    assert await t.paina() == TV.TILANNE and t.kaksi() == ("on", "on")


@pytest.mark.parametrize("rikki", [False, True])
async def test_skriptin_painallus_kaantyy(hass, elokuva, rikki):
    """Skriptin kirkkautta ei tiedetä: ensimmäinen painallus ajaa sen, mutta seuraava kääntää aina. Yksi kuollut valo ei jumita."""
    from homeassistant.setup import async_setup_component

    t = elokuva
    assert await async_setup_component(hass, "script", {"script": {"elokuva": {"sequence": [{"action": "light.turn_on", "target": {"entity_id": [t.a, t.b]}}]}}})
    await valmis(hass)
    r = await t.tee("kytkinkohde_saannot")
    await leffa(t, kohde="script.elokuva", tilanne=None, tilanteen_sisalto=None, korvaa=[r["saannot"][0]["tunnus"]])
    aito = hass.services.async_services_internal()["light"]["turn_on"].job.target

    async def osa(call):
        for e in call.data["entity_id"]:
            if not (rikki and e == t.b):
                await aito(N(data={"entity_id": e}, context=call.context, service="turn_on"))
    hass.services.async_register("light", "turn_on", osa)
    t.aseta(t.a, "on", brightness=255), t.aseta(t.b, "off" if rikki else "on")
    tilat = []
    for _ in range(4):
        await t.paina()
        tilat.append(t.tila(t.a))
    assert tilat == ["on", "off", "on", "off"]


RASIA = "switch.pistorasia"


async def _hidas(hass, t, viiveet, muut=None):
    """Valo vastaa vasta viiveen jälkeen, None = ei koskaan."""
    aito = hass.services.async_services_internal()["light"]["turn_on"].job.target

    async def valo(call):
        e = call.data["entity_id"]
        t.kutsut.append((e, "turn_on"))
        if viiveet.get(e, 0) is None:
            return
        hass.loop.call_later(viiveet.get(e, 0), lambda: hass.async_create_task(aito(call)))
    hass.services.async_register("light", "turn_on", valo)


async def test_impulssikytkin_saa_yhden_komennon(hass, elokuva):
    """🔴 a1260 30.12.2026: itsestään sammuva kytkin näytti vaiti jääneeltä, ja toinen komento olisi kumonnut impulssin. Se ei myöskään estä painallusta kääntymästä."""
    t, n = elokuva, []
    t.k.tilanteet["7"] = sisalto(RASIA, t.a)

    async def impulssi(call):
        n.append(1)
        t.aseta(RASIA, "on", call.context)
        hass.loop.call_later(0.03, lambda: t.aseta(RASIA, "off"))
    hass.services.async_register("switch", "turn_on", impulssi)
    await _hidas(hass, t, {t.a: 0.06})
    assert await t.paina() == TV.TILANNE and len(n) == 1 and t.tila(t.a) == "on" and t.tila(RASIA) == "off" and t.tulos()["ok"]
    assert await t.paina() == TV.PALAUTUS and t.tila(t.a) == "off" and len(n) == 1


async def test_vaiti_jaanyt_kytkin_ei_saa_toista_komentoa(hass, elokuva):
    t, n = elokuva, []
    t.k.tilanteet["7"] = sisalto(RASIA, t.a)

    async def vaiti(_call):
        n.append(1)
    hass.services.async_register("switch", "turn_on", vaiti)
    assert await t.paina() == TV.EI_VASTANNUT and len(n) == 1 and t.muisti()["vaiti"] == [RASIA]


async def test_asukkaan_sammuttamaa_valoa_ei_syteta_uusinnassa(hass, elokuva):
    t = elokuva
    await _hidas(hass, t, {t.b: None})
    await t.nappi("vasen")
    await asyncio.sleep(0.02)
    assert t.kaksi() == ("on", "off")
    t.aseta(t.a, "off")                                      # seinästä, kun toinen valo on vielä kesken
    await asyncio.sleep(3 * KH.VASTAUS_S)
    assert t.tila(t.a) == "off" and t.kutsut.count((t.a, "turn_on")) == 1 and t.kutsut.count((t.b, "turn_on")) == 2


async def test_home_assistantin_tilanteen_vari(hass, elokuva):
    """🔴 a1260 30.12.2026: sama kirkkaus, eri väri. Tilanne ei ole voimassa, ja edellinen väri palaa."""
    from homeassistant.setup import async_setup_component

    t = elokuva
    t.aseta(t.a, "off", supported_color_modes=["color_temp"])
    assert await async_setup_component(hass, "scene", {"scene": [{"name": "Ilta", "entities": {t.a: {"state": "on", "brightness": 200, "color_mode": "color_temp", "color_temp_kelvin": 2200}}}]})
    await valmis(hass)
    r = await t.tee("kytkinkohde_saannot")
    await leffa(t, kohde="scene.ilta", tilanne=None, tilanteen_sisalto=None, korvaa=[r["saannot"][0]["tunnus"]])
    aito = hass.services.async_services_internal()["light"]["turn_on"].job.target

    async def tilanne(call):
        await aito(N(data={"entity_id": t.a, "brightness": 200, "color_temp_kelvin": 2200}, context=call.context))
    hass.services.async_register("scene", "turn_on", tilanne)
    k = lambda: t.hass.states.get(t.a).attributes["color_temp_kelvin"]  # noqa: E731
    t.aseta(t.a, "on", brightness=200, color_mode="color_temp", color_temp_kelvin=6000)
    assert await t.paina() == TV.TILANNE and k() == 2200
    assert await t.paina() == TV.PALAUTUS and k() == 6000
    t.aseta(t.a, "on", color_temp_kelvin=2210)
    assert await t.paina() == TV.SAMMUTUS and t.tila(t.a) == "off"


async def test_muun_laitteen_painallus_ei_peru_varmistusta(hass, elokuva):
    t = elokuva
    await _hidas(hass, t, {t.b: None})
    await t.nappi("vasen")
    await t.k._palvelu(N(data={"saanto": "kohde_z", "teko": "vaihto", "entity_id": RASIA}, context=None))
    assert len(t.k._varmistus) == 1
    await t.k._palvelu(N(data={"saanto": "kohde_y", "teko": "vaihto", "entity_id": t.b}, context=None))
    assert not t.k._varmistus


# ── Sarjat: jokainen painallus näkyy (Niko 30.12.2026 klo 16.43: «ei se käännä sitä tilannetta») ──

ILTA = [115, 255, 255, 153, 128, 128]            # kuusi valoa eri huoneissa, kirkkaudet 0–255


@pytest.fixture
async def ilta(hass, elokuva):
    """Painikkeen tilanne sytyttää kuusi valoa, ja ajastus on jo sytyttänyt ne."""
    from homeassistant.helpers import entity_registry as er

    t = elokuva
    t.v = [t.a, t.b]
    for n in ("k", "l", "m", "n"):
        e = er.async_get(hass).async_get_or_create("light", "testi", "muu_" + n, suggested_object_id="muu_" + n)
        t.aseta(e.entity_id, "off", supported_color_modes=["brightness"])
        t.v.append(e.entity_id)
    t.k.tilanteet["7"]["toiminnot"] = [{"entity_id": e, "kyky": "kirkkaus", "arvo": round(k / 2.55)} for e, k in zip(t.v, ILTA)]
    for e, k in zip(t.v, ILTA):
        t.aseta(e, "on", brightness=k)
    t.kuva = lambda: [(t.tila(e), taso(t, e) if t.tila(e) == "on" else 0) for e in t.v]
    return t


def nakyi(ennen, jalkeen):
    """Asukas huomaa painalluksen: jokin valo syttyi tai sammui, tai yli puolet valoista vaihtoi kirkkautta."""
    return any(a[0] != b[0] for a, b in zip(ennen, jalkeen)) or sum(abs(a[1] - b[1]) > K_VARA for a, b in zip(ennen, jalkeen)) * 2 > len(ennen)


K_VARA = TV.KIRKKAUSVARA


async def sarja(t, n=5, paina=None):
    ulos, kuva = [], t.kuva()
    for _ in range(n):
        v = await (paina or t.paina)()
        ulos.append((v, nakyi(kuva, t.kuva())))
        kuva = t.kuva()
    return ulos


async def test_sarja_yksi_valo_himmennetty_muualla(ilta):
    """🔴 Ennen: tilanne, palautus, tilanne, palautus, eikä yksikään valo syttynyt tai sammunut. Painallus vain korjasi yhden valon kirkkauden ja himmensi sen taas."""
    t = ilta
    t.aseta(t.v[5], "on", brightness=40)
    s = await sarja(t)
    assert [v for v, _n in s] == [TV.SAMMUTUS, TV.TILANNE, TV.PALAUTUS, TV.TILANNE, TV.PALAUTUS] and all(n for _v, n in s), s
    assert all(x == "off" for x, _k in t.kuva())


@pytest.mark.parametrize("poikkeavia", [1, 2, 3])
async def test_sarja_pelkka_kirkkauden_palautus_ei_ole_painalluksen_tulos(ilta, poikkeavia):
    """Kuudesta valosta 1–3 on eri kirkkaudessa. Kaksi peräkkäistä painallusta ei koskaan jää pelkäksi muutaman valon kirkkauden vaihdoksi."""
    t = ilta
    for e in t.v[:poikkeavia]:
        t.aseta(e, "on", brightness=30)
    s = await sarja(t, 6)
    assert all(a[1] or b[1] for a, b in zip(s, s[1:])), s
    assert TV.SAMMUTUS in [v for v, _n in s[:2]], s


async def test_sarja_kaksi_valoa_toinen_eri_kirkkaudessa(elokuva):
    """Kahdesta valosta toinen poikkeaa: tilanne ajetaan, ja seuraava painallus sammuttaa eikä palauta yhden valon kirkkautta."""
    t = elokuva
    t.k.tilanteet[next(iter(t.k.tilanteet))]["toiminnot"] = [{"entity_id": e, "kyky": "kirkkaus", "arvo": 60} for e in (t.a, t.b)]
    t.aseta(t.a, "on", brightness=153), t.aseta(t.b, "on", brightness=40)
    assert await t.paina() == TV.TILANNE and taso(t, t.b) == 153
    assert await t.paina() == TV.SAMMUTUS and t.kaksi() == ("off", "off")
    assert await t.paina() == TV.TILANNE and await t.paina() == TV.PALAUTUS and t.kaksi() == ("off", "off")


async def test_sarja_liikevalo_sammutti_osan(ilta):
    """Liikeohjaus sammutti kaksi valoa: painallus sytyttää ne, seuraava sammuttaa ne, eikä muihin kosketa."""
    t = ilta
    t.aseta(t.v[0], "off"), t.aseta(t.v[1], "off")
    s = await sarja(t, 4)
    assert s == [(TV.TILANNE, True), (TV.PALAUTUS, True), (TV.TILANNE, True), (TV.PALAUTUS, True)], s
    assert [x for x, _k in t.kuva()] == ["off", "off", "on", "on", "on", "on"]


async def test_sarja_leffa_himmentaa_taysilla_palavat(ilta):
    """Valot palavat täysillä, tilanne on 20 %: ensimmäinen painallus himmentää, toinen palauttaa täydet."""
    t = ilta
    t.k.tilanteet[next(iter(t.k.tilanteet))]["toiminnot"] = [{"entity_id": e, "kyky": "kirkkaus", "arvo": 20} for e in t.v]
    for e in t.v:
        t.aseta(e, "on", brightness=255)
    s = await sarja(t, 4)
    assert s == [(TV.TILANNE, True), (TV.PALAUTUS, True), (TV.TILANNE, True), (TV.PALAUTUS, True)] and {k for _x, k in t.kuva()} == {255}, s


async def test_sarja_kaksi_tilannetta_samoissa_valoissa(ilta):
    """Ilta vasemmalla ja Leffa oikealla samoihin valoihin: kumpikin painike vaihtaa aina jotain näkyvää, eikä toisen muisti sotke toista."""
    t = ilta
    await leffa(t, nimi="Oikea → Leffa", laukaisimet=[t.l("oikea", "aja")], tilanne="8", tilanteen_sisalto={"nimi": "Leffa", "toiminnot": [{"entity_id": e, "kyky": "kirkkaus", "arvo": 20} for e in t.v]})

    async def paina(nappi):
        await t.nappi(nappi)
        for x, _omat in list(t.k._varmistus.values()):
            await asyncio.wait([x])
        await valmis(t.hass)
        return next(v for k, v in reversed(list(t.k.tulokset.items())))["vaikutus"]

    ulos, kuva = [], t.kuva()
    for nappi in ("oikea", "oikea", "oikea", "vasen", "oikea", "vasen", "vasen", "vasen"):
        v = await paina(nappi)
        ulos.append((nappi, v, nakyi(kuva, t.kuva())))
        kuva = t.kuva()
    assert all(n for _p, _v, n in ulos), ulos
    assert [v for _p, v, _n in ulos[:5]] == [TV.TILANNE, TV.PALAUTUS, TV.TILANNE, TV.TILANNE, TV.TILANNE], ulos
