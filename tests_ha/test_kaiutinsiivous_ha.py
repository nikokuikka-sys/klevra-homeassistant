"""🧹 Poistetun kaiuttimen soitin pois Music Assistantista (Niko 28.12.2026 klo 15.15). Tiedot samaa muotoa kuin oikean Music Assistant 2.11.2:n kokeessa."""
import asyncio
import types

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klevra import kaiutinsiivous as S, kaiuttimet as K

ETEINEN, SAUNA = "k_0a1b2c3d", "k_0a1b2c3e"


def soitin(pid, saatavilla=False, laajat=("sendspin",), tyyppi="player"):
    return {"player_id": pid, "type": tyyppi, "available": saatavilla, "provider": "sendspin", "output_protocols": [{"output_protocol_id": pid + "u", "protocol_domain": x} for x in laajat]}


@pytest.fixture
async def koti(hass, monkeypatch):
    monkeypatch.setattr(S, "SIIVOUS_S", 0)
    monkeypatch.setattr(S, "YRITYKSET_S", (0, 0))
    ma = MockConfigEntry(domain="music_assistant")
    ma.add_to_hass(hass)
    k = types.SimpleNamespace(hass=hass, ma=ma, poistetut=[], poikki=False, hylkaa=False, aika=0.0, soittimet={}, r=er.async_get(hass), d=dr.async_get(hass))

    async def send_command(komento, **t):
        if k.poikki:
            raise ConnectionError("x")
        if komento == "players/all":
            return list(k.soittimet.values())
        assert komento == "config/players/remove", komento
        if k.hylkaa:
            raise RuntimeError("x")
        k.poistetut.append(t["player_id"])
        k.soittimet.pop(t["player_id"])
    ma.runtime_data = types.SimpleNamespace(mass=types.SimpleNamespace(send_command=send_command))
    k.eidt = {}
    for pid, nimi, valmistaja, malli in (("p_ete", "eteinen", "Klevra Home", f"JBL Go ({ETEINEN})"), ("p_sau", "sauna", "Klevra Home", f"JBL Go ({SAUNA})"),
                                         ("p_muu", "muu", "Toinen", f"JBL Go ({ETEINEN})"), ("p_pan", "paneeli", "Klevra Home", "Ohjauspaneeli")):
        l = k.d.async_get_or_create(config_entry_id=ma.entry_id, identifiers={("music_assistant", pid)}, manufacturer=valmistaja, model=malli)
        k.r.async_get_or_create("media_player", "music_assistant", pid, suggested_object_id=nimi, config_entry=ma, device_id=l.id)
        k.soittimet[pid] = soitin(pid)
        k.eidt[pid] = l.id
    k.s = S.Kaiutinsiivous(hass, kello=lambda: k.aika)
    return k


def nakyvat(k):
    return sorted(e.unique_id for e in k.r.entities.values())


async def test_unohdettu_poistuu_heti_ja_vain_se(koti):
    assert await koti.s.siivoa({SAUNA}, {ETEINEN}) is False
    assert koti.poistetut == ["p_ete"] and nakyvat(koti) == ["p_muu", "p_pan", "p_sau"]
    assert koti.d.async_get(koti.eidt["p_ete"]) is None and koti.d.async_get(koti.eidt["p_sau"]) is not None


@pytest.mark.parametrize("muutos", [{"saatavilla": True}, {"laajat": ("sendspin", "chromecast")}, {"tyyppi": "group"}])
async def test_kaytossa_oleva_tai_muu_soitin_jaa(koti, muutos):
    koti.soittimet["p_ete"] = soitin("p_ete", **muutos)
    assert await koti.s.siivoa({SAUNA}, {ETEINEN}) is True and koti.poistetut == [] and "p_ete" in nakyvat(koti)


async def test_ma_ei_vastaa_yritetaan_myohemmin(koti):
    koti.poikki = True
    assert await koti.s.siivoa({SAUNA}, {ETEINEN}) is True and "p_ete" in nakyvat(koti)
    koti.poikki, koti.hylkaa = False, True
    assert await koti.s.siivoa({SAUNA}, {ETEINEN}) is True and "p_ete" in nakyvat(koti)
    kaikki, koti.soittimet = koti.soittimet, {}          # Music Assistant käynnistyy: lista on vielä tyhjä
    assert await koti.s.siivoa({SAUNA}, {ETEINEN}) is True and "p_ete" in nakyvat(koti)
    koti.soittimet, koti.hylkaa = kaikki, False
    assert await koti.s.siivoa({SAUNA}, {ETEINEN}) is False and koti.poistetut == ["p_ete"]


async def test_entiteetti_poistuu_vaikka_ma_ei_enaa_tunne_soitinta(koti):
    koti.soittimet.pop("p_ete")
    assert await koti.s.siivoa({SAUNA}, {ETEINEN}) is False and koti.poistetut == [] and nakyvat(koti) == ["p_muu", "p_pan", "p_sau"]


async def test_jaetun_laitteen_muut_tiedot_jaavat(koti):
    muu = MockConfigEntry(domain="muu")
    muu.add_to_hass(koti.hass)
    koti.r.async_get_or_create("sensor", "muu", "x", device_id=koti.eidt["p_ete"], config_entry=muu)
    await koti.s.siivoa({SAUNA}, {ETEINEN})
    assert koti.d.async_get(koti.eidt["p_ete"]) is not None and nakyvat(koti) == ["p_muu", "p_pan", "p_sau", "x"]


@pytest.mark.parametrize("valmistaja,malli,odotus", [("Klevra Home", "JBL (k_0a1b2c3d)", "k_0a1b2c3d"), ("Klevra", "JBL (k_0a1b2c3d)", None), ("Klevra Home", "JBL (k_1)", None),
                                                     ("Klevra Home", "(k_0a1b2c3d) JBL", None), ("Klevra Home", None, None), (None, "JBL (k_0a1b2c3d)", None)])
def test_vain_oma_tunnus(valmistaja, malli, odotus):
    assert S.tunnus_mallista(valmistaja, malli) == odotus


async def test_unohtaminen_kaynnistaa_siivouksen_vain_tuoreella_listalla(koti, monkeypatch):
    k = K.Kaiuttimet(koti.hass)
    kaiuttimet, vastaa = [ETEINEN, SAUNA], [True]

    async def kutsu(metodi, polku, *_a, **_k):
        assert (metodi, polku) == ("DELETE", "/kaiuttimet/" + ETEINEN)
        kaiuttimet.remove(ETEINEN)
        return {}

    async def http(*_a, **_k):
        return (200 if vastaa[0] else 503), {"kaiuttimet": [{"tunnus": t} for t in kaiuttimet]}
    monkeypatch.setattr(k, "_kutsu", kutsu)
    monkeypatch.setattr(k, "_http", http)
    monkeypatch.setattr(K.Kaiuttimet, "kaytossa", True)
    await k.paivita()
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert koti.poistetut == []
    vastaa[0] = False
    kaiuttimet_ennen = list(kaiuttimet)
    await k.unohda({"tunnus": ETEINEN, "vahvistus": True})
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert koti.poistetut == [], "🔴 vanha lista ei kelpaa perusteeksi"
    vastaa[0], kaiuttimet[:] = True, kaiuttimet_ennen
    assert await k.unohda({"tunnus": ETEINEN, "vahvistus": True}) == {"poistettu": ETEINEN}
    await koti.hass.async_block_till_done(wait_background_tasks=True)
    assert koti.poistetut == ["p_ete"] and nakyvat(koti) == ["p_muu", "p_pan", "p_sau"]


# ── Ajastettu poisto oikean paivita()-polun kautta ──
@pytest.fixture
async def lista(koti, monkeypatch):
    """`luku(vastaus)`: yksi minuutin välein tehtävä luku. Vastaus on tunnusten lista, None (lisäosa ei vastaa) tai valmis data."""
    monkeypatch.setattr(K.Kaiuttimet, "kaytossa", True)
    koti.k = K.Kaiuttimet(koti.hass, kello=lambda: koti.aika)
    koti.vastaus = [ETEINEN, SAUNA]

    async def http(*_a, **_k):
        if koti.vastaus is None:
            raise K.EiVastaa("x")
        if isinstance(koti.vastaus, int):
            return koti.vastaus, {}
        return 200, {"rajapinta": K.RAJAPINTA, **(koti.vastaus if isinstance(koti.vastaus, dict) else {"kaiuttimet": [{"tunnus": t} for t in koti.vastaus]})}
    monkeypatch.setattr(koti.k, "_http", http)

    async def luku(vastaus, s=60, tapa="paivita"):
        koti.aika += s
        koti.vastaus = vastaus
        await getattr(koti.k, tapa)()
        await koti.hass.async_block_till_done(wait_background_tasks=True)
    koti.luku = luku
    return koti


async def test_ajastettu_poisto_vasta_varmasti_puututtuaan(lista):
    await lista.luku([ETEINEN, SAUNA])
    await lista.luku([SAUNA])
    await lista.luku([SAUNA], S.VARMA_S - 1)
    assert lista.poistetut == []
    await lista.luku([SAUNA], 1)
    assert lista.poistetut == ["p_ete"] and nakyvat(lista) == ["p_muu", "p_pan", "p_sau"]


@pytest.mark.parametrize("valissa", [[ETEINEN, SAUNA], None, 503, 401, [], {}, {"kaiuttimet": None}, {"kaiuttimet": [{"tunnus": SAUNA}, {}]}, {"kaiuttimet": {"x": 1}}])
@pytest.mark.parametrize("tapa", ["_paivita_ajastettu", "tila"])
async def test_jokainen_epavarma_tai_taysi_luku_aloittaa_odotuksen_alusta(lista, valissa, tapa):
    await lista.luku([ETEINEN, SAUNA])
    await lista.luku([SAUNA])
    await lista.luku([SAUNA], S.VARMA_S - 60)
    await lista.luku(valissa, 30, tapa)
    await lista.luku([SAUNA], 60)
    await lista.luku([SAUNA], S.VARMA_S - 1)
    assert lista.poistetut == [], "🔴 odotus jatkui epävarman luvun yli"
    await lista.luku([SAUNA], 1)
    assert lista.poistetut == ["p_ete"]


@pytest.mark.parametrize("vastaus", [[], {}, {"kaiuttimet": None}, {"kaiuttimet": [{}]}])
async def test_tyhja_tai_puuttuva_luettelo_ei_poista_koskaan(lista, vastaus):
    await lista.luku([ETEINEN, SAUNA])
    for _ in range(40):
        await lista.luku(vastaus, S.VARMA_S)
    assert lista.poistetut == [] and nakyvat(lista) == ["p_ete", "p_muu", "p_pan", "p_sau"]


async def test_viimeisen_kaiuttimen_unohtaminen_poistaa_vain_sen(lista, monkeypatch):
    await lista.luku([ETEINEN])

    async def kutsu(*_a, **_k):
        lista.vastaus = []
        return {}
    monkeypatch.setattr(lista.k, "_kutsu", kutsu)
    await lista.k.unohda({"tunnus": ETEINEN, "vahvistus": True})
    await lista.hass.async_block_till_done(wait_background_tasks=True)
    assert lista.poistetut == ["p_ete"] and "p_sau" in nakyvat(lista)


async def test_toisen_kodin_kaiuttimeen_ei_kosketa(lista):
    """Sama Music Assistant kahdessa kodissa: naapurin kaiutin ei ole koskaan ollut tällä listalla."""
    await lista.luku([ETEINEN])
    for _ in range(9):
        await lista.luku([ETEINEN], S.VARMA_S)
    assert lista.poistetut == [], "🔴 toisen kodin kaiutin"


async def test_muisti_omista_kaiuttimista_sailyy_kaynnistyksen_yli(lista):
    await lista.luku([ETEINEN, SAUNA])
    await lista.luku([SAUNA])
    uusi = K.Kaiuttimet(lista.hass)
    await uusi.lataa()
    assert uusi._omat_tunnukset == {ETEINEN, SAUNA}


async def test_tuntematon_alkupera_nakyy_tilassa_ja_poistuu_vain_pyynnosta(lista, monkeypatch):
    """Ennen tätä versiota poistettu («Eteinen»): ei koskaan itsestään, mutta omistaja voi poistaa sen."""
    async def kutsu(*_a, **_k):
        raise AssertionError("lisäosa ei tunne kaiutinta")
    monkeypatch.setattr(lista.k, "_kutsu", kutsu)
    monkeypatch.setattr(lista.k, "_musiikin_tila", lambda: asyncio.sleep(0))
    eteinen = "media_player.eteinen"
    lista.hass.states.async_set(eteinen, "unavailable", {"friendly_name": "Eteinen"})
    await lista.luku([SAUNA])
    await lista.luku([SAUNA], S.VARMA_S - 60)
    assert (await lista.k.tila())["jaaneet"] == [], "ei vielä varma"
    for _ in range(5):
        await lista.luku([SAUNA], S.VARMA_S)
    assert lista.poistetut == [], "🔴 ei poisteta kysymättä"
    assert (await lista.k.tila())["jaaneet"] == [{"tunnus": ETEINEN, "nimi": "Eteinen"}]
    lista.hass.states.async_set(eteinen, "idle", {"friendly_name": "Eteinen"})
    assert (await lista.k.tila())["jaaneet"] == [], "toisen kodin käytössä oleva kaiutin ei ole jäänyt"
    lista.hass.states.async_set(eteinen, "unavailable", {"friendly_name": "Eteinen"})
    with pytest.raises(K.KaiutinVirhe):
        await lista.k.unohda({"tunnus": ETEINEN})
    lista.soittimet["p_ete"]["available"] = True
    with pytest.raises(K.KaiutinVirhe, match="epaonnistui"):
        await lista.k.unohda({"tunnus": ETEINEN, "vahvistus": True})
    assert lista.poistetut == [], "🔴 yhteydessä oleva soitin jää"
    lista.soittimet["p_ete"]["available"] = False
    assert await lista.k.unohda({"tunnus": ETEINEN, "vahvistus": True}) == {"poistettu": ETEINEN}
    assert lista.poistetut == ["p_ete"] and nakyvat(lista) == ["p_muu", "p_pan", "p_sau"] and (await lista.k.tila())["jaaneet"] == []


async def test_jaaneen_poisto_kun_kaiutin_palasi_listalle(lista, monkeypatch):
    """Luettelo luetaan uudelleen ennen poistoa: palannut kaiutin kulkee tavallista reittiä."""
    kutsut = []

    async def kutsu(metodi, polku, *_a, **_k):
        kutsut.append(metodi)
        return {}
    monkeypatch.setattr(lista.k, "_kutsu", kutsu)
    lista.hass.states.async_set("media_player.eteinen", "unavailable")
    await lista.luku([SAUNA])
    await lista.luku([SAUNA], S.VARMA_S)
    lista.vastaus = [ETEINEN, SAUNA]
    await lista.k.unohda({"tunnus": ETEINEN, "vahvistus": True})
    assert kutsut == ["DELETE"]


async def test_viimeisen_unohtaminen_jatkuu_kun_luku_epaonnistui(lista, monkeypatch):
    """Lisäosa poisti kaiuttimen, mutta seuraava luku epäonnistui: soitin ei jää ikuisesti, vaikka lista on sen jälkeen tyhjä."""
    lista.hass.states.async_set("media_player.eteinen", "unavailable", {"friendly_name": "Eteinen"})
    await lista.luku([ETEINEN])

    async def kutsu(*_a, **_k):
        lista.vastaus = None
        return {}
    monkeypatch.setattr(lista.k, "_kutsu", kutsu)
    monkeypatch.setattr(lista.k, "_musiikin_tila", lambda: asyncio.sleep(0))
    await lista.k.unohda({"tunnus": ETEINEN, "vahvistus": True})
    await lista.hass.async_block_till_done(wait_background_tasks=True)
    assert lista.poistetut == []
    lista.vastaus = []
    assert (await lista.k.tila())["jaaneet"] == [{"tunnus": ETEINEN, "nimi": "Eteinen"}]
    uusi = K.Kaiuttimet(lista.hass)
    await uusi.lataa()
    assert uusi._unohdetut == {ETEINEN}, "🔴 muistissa käynnistyksen yli"
    await lista.luku([])
    assert lista.poistetut == ["p_ete"] and "p_sau" in nakyvat(lista)
    await lista.luku([])
    assert lista.k._unohdetut == set() and (await lista.k.tila())["jaaneet"] == []


async def test_poisto_onnistuu_vaikka_toinen_jai_kesken(lista):
    lista.soittimet["p_sau"]["available"] = True
    lista.k._omat_tunnukset = {SAUNA}
    await lista.luku(["k_00000001"])
    await lista.luku(["k_00000001"], S.VARMA_S)
    lista.hass.states.async_set("media_player.eteinen", "unavailable")
    assert await lista.k.unohda({"tunnus": ETEINEN, "vahvistus": True}) == {"poistettu": ETEINEN}
    assert lista.poistetut == ["p_ete"] and "p_sau" in nakyvat(lista)
