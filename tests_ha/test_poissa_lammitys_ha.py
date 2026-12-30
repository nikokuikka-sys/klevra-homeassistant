"""🏠🔥 Poissa-tilan lämmönpudotus ja pörssiaikataulu yhdessä, oikealla Home Assistantin ytimellä (30.12.2026).

Vika: Poissa laski termostaatin, aikataulu tulkitsi sen käsin tehdyksi muutokseksi ja nosti lämmön 2 tunnin päästä tyhjässä kodissa.
Kumpikin sääntö on aito (kotipoissa.py, lammitysaikataulu_ha.py) ja kummallakin on oma varastonsa. Termostaatti on keksitty ja tottelee komentoja.
Kello on testin oma."""
from types import SimpleNamespace as N

import pytest

from custom_components.klevra import kotipoissa as KP, lammitysaikataulu as LS, lammitysaikataulu_ha as LH
from custom_components.klevra.paikkatila import PAIKKA_AVAIN, PaikkaTilaHallinta

T, T2, VESI = "climate.olohuone", "climate.makuuhuone", "water_heater.varaaja"
H = 3600


@pytest.fixture
async def koti(hass, monkeypatch):
    k = N(hass=hass, kello=1_800_000_000.0, komennot=[])
    kello = N(time=lambda: k.kello)
    monkeypatch.setattr(KP, "time", kello)
    monkeypatch.setattr(LH, "time", kello)

    def termostaatti(eid, lampo=21.0, tila="heat", min_temp=7, max_temp=30):
        hass.states.async_set(eid, tila, {"temperature": lampo, "min_temp": min_temp, "max_temp": max_temp, "hvac_modes": ["off", "heat"],
                                          "operation_list": ["eco", "off"], "current_temperature": 20.5})

    async def komento(c):
        """Laite tottelee: tila muuttuu kuten oikealla termostaatilla."""
        eid = c.data["entity_id"]
        s = hass.states.get(eid)
        k.komennot.append((c.service, eid, c.data.get("temperature", c.data.get("hvac_mode", c.data.get("operation_mode")))))
        if c.service == "set_temperature":
            hass.states.async_set(eid, s.state, {**s.attributes, "temperature": c.data["temperature"]})
        else:
            hass.states.async_set(eid, c.data.get("hvac_mode") or c.data.get("operation_mode"), dict(s.attributes))

    for alue, palvelu in (("climate", "set_temperature"), ("climate", "set_hvac_mode"), ("water_heater", "set_temperature"), ("water_heater", "set_operation_mode")):
        hass.services.async_register(alue, palvelu, komento)
    termostaatti(T)
    termostaatti(T2, 20.0)
    termostaatti(VESI, 55.0, "eco", 40, 65)
    k.termostaatti = termostaatti

    async def kaynnista():
        """Lisäosan käynnistysjärjestys: Kotona/Poissa, paikan tila, lämmityksen aikataulu. Varastot ovat Home Assistantin omat."""
        k.kp = hass.data[KP.KOTIPOISSA_AVAIN] = KP.KotiPoissaHallinta(hass)
        await k.kp.lataa()
        k.paikka = hass.data[PAIKKA_AVAIN] = PaikkaTilaHallinta(hass)
        await k.paikka.lataa()
        k.lam = hass.data[LH.LAMMITYS_AVAIN] = LH.LammitysHallinta(hass)
        await k.lam.lataa()

    def sammuta():
        k.kp.lopeta()
        k.lam.lopeta()

    async def aikataulu(eid=T, versio=1, jaksot=((-60, "lammitys", 22.0), (3 * H, "lammitys", 21.0)), kesto=6 * H):
        return await k.lam.aseta({"entity_id": eid, "kh": "home_x", "versio": versio, "voimassa_asti": LS.iso(k.kello + kesto),
                                  "jaksot": [{"alku": LS.iso(k.kello + a), "tila": t, "tavoite": c} for a, t, c in jaksot]})

    async def kulu(s, askel=30):
        """Aika etenee kummankin säännön 30 sekunnin rytmissä."""
        for _ in range(int(s / askel)):
            k.kello += askel
            toimet = k.kp.k.aika(k.kello)
            if toimet:
                await k.kp._tee(toimet)
            await k.lam._aja()
            await hass.async_block_till_done()

    async def tila(uusi, paluu=None):
        await k.kp.kasin(uusi, paluu)
        await hass.async_block_till_done()

    k.kaynnista, k.sammuta, k.aikataulu, k.kulu, k.tila = kaynnista, sammuta, aikataulu, kulu, tila
    k.lampo = lambda eid=T: hass.states.get(eid).attributes["temperature"]
    k.rivi = lambda eid=T: next((x for x in k.lam.kuvaus()["aikataulut"] if x["entity_id"] == eid), None)
    await kaynnista()
    await k.kp.aseta({"termostaatit": [T], "lampo_poissa_c": 17})
    yield k
    sammuta()


# ── Vika: Poissa-lasku kumoutui ──────────────────────────────────────────────

async def test_poissa_lasku_pysyy_vaikka_aikataulu_on_kaynnissa(koti):
    """Aikataulu ajaa 22 astetta. Koti tyhjenee ja lämpö laskee 17:ään. Kuuden tunnin aikana jakso vaihtuu ja palvelin lähettää uuden version."""
    await koti.aikataulu()
    await koti.kulu(300)
    assert koti.lampo() == 22.0
    await koti.tila("poissa")
    assert koti.lampo() == 17.0
    koti.komennot.clear()
    await koti.kulu(2.5 * H)                                  # vanha käytös: «käsin-muutos», ja 2 h:n päästä 22 astetta
    assert koti.lampo() == 17.0 and koti.komennot == []
    await koti.aikataulu(versio=2, jaksot=((-60, "lammitys", 23.0), (1 * H, "lammitys", 21.5)))
    await koti.kulu(3.5 * H)                                  # jakso vaihtuu, eikä uusi versio aja komentoa
    assert koti.lampo() == 17.0 and koti.komennot == []
    assert "tauko_asti" not in koti.rivi() and koti.rivi()["pito"]["syy"] == "poissa"


async def test_aikataulu_joka_saapuu_tyhjaan_kotiin_ei_nosta_lampoa(koti):
    await koti.tila("poissa")
    koti.komennot.clear()
    await koti.aikataulu()
    await koti.kulu(600)
    assert koti.lampo() == 17.0 and koti.komennot == []


# ── Paluu ────────────────────────────────────────────────────────────────────

async def test_paluu_ajaa_aikataulun_nykyisen_jakson_yhdella_komennolla(koti):
    """Koti palaa, kun aikataulun toinen jakso (21 °C) on menossa. Yksi komento, ei Kotona/Poissa-palautusta sen päälle, ei taukoa."""
    await koti.aikataulu()
    await koti.kulu(300)
    await koti.tila("poissa")
    await koti.kulu(3.5 * H)
    koti.komennot.clear()
    await koti.tila("kotona")
    assert koti.komennot == [("set_temperature", T, 21.0)]                 # lämmitystila on jo päällä: sitä ei komenneta uudelleen
    await koti.kulu(600)
    assert koti.komennot == [("set_temperature", T, 21.0)] and "tauko_asti" not in koti.rivi() and "pito" not in koti.rivi()
    assert koti.kp.k.muistetut == {} and koti.lam.a.pidot == {}


async def test_pikainen_paluu_ennen_aikataulun_seuraavaa_kierrosta_palauttaa_jakson_lammon(koti):
    """Lähtö ja paluu samalla puolen minuutin välillä: aikataulu ei ehtinyt nähdä pitoa, mutta ajaa silti jaksonsa uudelleen."""
    await koti.aikataulu()
    await koti.kulu(300)
    await koti.tila("poissa")
    assert koti.lampo() == 17.0
    koti.komennot.clear()
    await koti.tila("kotona")
    assert koti.komennot == [("set_temperature", T, 22.0)]
    await koti.kulu(600)
    assert len(koti.komennot) == 1 and "tauko_asti" not in koti.rivi()


async def test_paluu_ei_laheta_komentoa_kun_laite_on_jo_jakson_tilassa(koti):
    await koti.aikataulu(jaksot=((-60, "lammitys", 17.0),))
    await koti.kulu(300)
    await koti.tila("poissa")
    await koti.kulu(H)
    koti.komennot.clear()
    await koti.tila("kotona")
    await koti.kulu(300)
    assert koti.komennot == [] and koti.lampo() == 17.0 and "tauko_asti" not in koti.rivi()


async def test_paluu_ilman_aikataulua_palauttaa_muistetun_lammon(koti):
    await koti.tila("poissa")
    await koti.kulu(H)
    assert koti.lampo() == 17.0
    koti.komennot.clear()
    await koti.tila("kotona")
    assert koti.komennot == [("set_temperature", T, 21.0)] and koti.lam.a.pidot == {}


async def test_aikataulu_joka_tuli_poissa_ollessa_ei_ota_poissa_lampoa_alkuperaiseksi_tilaksi(koti):
    """Aikataulun vanhetessa laite palaa tilaan ennen aikataulua. Se on lämpö ennen lähtöä (21), ei Poissa-lämpö (17)."""
    await koti.tila("poissa")
    await koti.aikataulu(kesto=2 * H)
    await koti.kulu(H)
    await koti.tila("kotona")
    assert koti.lampo() == 22.0
    await koti.kulu(1.5 * H)                                                # aikataulu vanheni, palvelin ei lähettänyt uutta
    assert koti.rivi() is None and koti.lampo() == 21.0


async def test_aikataulu_vanhenee_tai_poistetaan_poissa_ollessa_eika_lampo_nouse(koti):
    await koti.aikataulu(kesto=2 * H)
    await koti.kulu(300)
    await koti.tila("poissa")
    koti.komennot.clear()
    await koti.kulu(3 * H)
    assert koti.rivi() is None and koti.lampo() == 17.0 and koti.komennot == []
    await koti.aikataulu(versio=2)
    await koti.lam.poista(T)                                                # palvelin lopetti ohjauksen
    assert koti.lampo() == 17.0 and koti.komennot == []
    await koti.tila("kotona")                                               # tila ennen aikataulua: 21 °C, lämmitys päällä
    assert koti.komennot == [("set_temperature", T, 21.0)] and koti.lam.a.pidot == {}


async def test_esilammitys_vapauttaa_pidon_ennen_paluuta(koti):
    await koti.kp.aseta({"esilammitys_min": 60})
    await koti.aikataulu()
    await koti.kulu(300)
    await koti.tila("poissa", LS.iso(koti.kello + 4 * H))
    await koti.kulu(2.9 * H)
    assert koti.lampo() == 17.0
    await koti.kulu(0.3 * H)                                                # tunti ennen paluuta; aikataulun toinen jakso on menossa
    assert koti.kp.k.tila == "poissa" and koti.lampo() == 21.0 and koti.lam.a.pidot == {}


# ── Uudelleenkäynnistys ──────────────────────────────────────────────────────

async def test_pito_sailyy_home_assistantin_uudelleenkaynnistyksen_yli(koti):
    await koti.aikataulu()
    await koti.kulu(300)
    await koti.tila("poissa")
    await koti.kulu(600)
    koti.sammuta()
    koti.komennot.clear()
    await koti.kaynnista()                                                  # samat varastot: lataa() ajaa aikataulut heti
    await koti.kulu(2.5 * H)
    assert koti.lampo() == 17.0 and koti.komennot == [] and koti.rivi()["pito"]["syy"] == "poissa"
    await koti.kulu(H)
    await koti.tila("kotona")
    assert koti.komennot == [("set_temperature", T, 21.0)]


async def test_uudelleenkaynnistys_heti_laskun_jalkeen_ei_nosta_lampoa(koti, monkeypatch):
    """Pito on levyllä ennen komentoa: Home Assistant sammuu, ennen kuin aikataulun seuraava kierros ehtii tallentaa mitään."""
    await koti.aikataulu()
    await koti.kulu(300)
    levylla = []
    oikea = koti.hass.services.async_call

    async def kutsu(alue, palvelu, data=None, **kw):
        if palvelu == "set_temperature" and data["temperature"] == 17:
            levylla.append(dict((await koti.lam._varasto.async_load())["pidot"]))
        return await oikea(alue, palvelu, data, **kw)

    monkeypatch.setattr(type(koti.hass.services), "async_call", lambda _s, *a, **kw: kutsu(*a, **kw))
    await koti.tila("poissa")
    assert levylla and levylla[0][T]["syy"] == "poissa" and levylla[0][T]["tavoite"] == 17.0


# ── Käyttäjän oma muutos ─────────────────────────────────────────────────────

async def test_kayttajan_muutos_poissa_ollessa_tunnistetaan_eika_sita_ylikirjoiteta(koti):
    await koti.aikataulu()
    await koti.kulu(300)
    await koti.tila("poissa")
    await koti.kulu(600)
    koti.termostaatti(T, 19.5)                                              # joku nostaa lämpöä etänä
    koti.komennot.clear()
    await koti.kulu(1.9 * H)
    assert koti.lampo() == 19.5 and koti.komennot == [] and koti.rivi()["tauko_syy"] == "kasin_muutos" and "pito" not in koti.rivi()
    await koti.kulu(0.2 * H)                                                # 2 h tauko päättyi: ohjaus jatkuu kuten käsin-muutoksen jälkeen aina
    assert koti.lampo() == 22.0


async def test_laite_joka_ei_totellut_laskua_ei_ole_kasin_muutos(koti):
    """Termostaatti ei ota 17 astetta vastaan (jää 22:een). Pito pysyy, eikä aikataulu mene tauolle eikä komenna."""
    await koti.aikataulu()
    await koti.kulu(300)
    koti.hass.services.async_remove("climate", "set_temperature")

    async def ei_tottele(c):
        koti.komennot.append(("ei_totellut", c.data["entity_id"], c.data["temperature"]))

    koti.hass.services.async_register("climate", "set_temperature", ei_tottele)
    await koti.tila("poissa")
    await koti.kulu(3 * H)
    assert koti.komennot[-1] == ("ei_totellut", T, 17) and len([x for x in koti.komennot if x[0] == "ei_totellut"]) == 1
    assert "tauko_asti" not in koti.rivi() and koti.rivi()["pito"]["syy"] == "poissa"


async def test_tilaton_laite_ei_ole_kasin_muutos(koti):
    await koti.aikataulu()
    await koti.kulu(300)
    await koti.tila("poissa")
    await koti.kulu(300)
    koti.hass.states.async_set(T, "unavailable", {})
    await koti.kulu(600)
    koti.termostaatti(T, 17.0)
    await koti.kulu(600)
    assert "tauko_asti" not in koti.rivi() and koti.rivi()["pito"]["syy"] == "poissa"


# ── Rajat ────────────────────────────────────────────────────────────────────

async def test_muut_termostaatit_ja_kayttovesi_jatkavat_aikataulullaan(koti):
    """Poissa koskee vain valittuja termostaatteja. Käyttövesi ei saa pitoa koskaan."""
    await koti.aikataulu(T2, jaksot=((-60, "lammitys", 20.0), (H, "lammitys", 23.0)))
    await koti.aikataulu(VESI, jaksot=((-60, "kayttovesi", 55.0), (H, "kayttovesi", 60.0)))
    await koti.tila("poissa")
    await koti.kulu(1.5 * H)
    assert (koti.lampo(), koti.lampo(T2), koti.lampo(VESI)) == (17.0, 23.0, 60.0)
    assert await koti.lam.pida(VESI, "poissa", 17) is None and set(koti.lam.a.pidot) == {T}
    assert "pito" not in koti.rivi(T2) and "pito" not in koti.rivi(VESI)


async def test_lasku_pysyy_laitteen_rajoissa(koti):
    """Poissa-lämpö 5 °C, mutta termostaatin alaraja on 7: komento on 7, ja pito seuraa sitä. Ilman rajausta laite hylkäisi komennon."""
    await koti.kp.aseta({"lampo_poissa_c": 5})
    await koti.aikataulu()
    await koti.kulu(300)
    await koti.tila("poissa")
    await koti.kulu(3 * H)
    assert koti.lampo() == 7.0 and koti.lam.a.pidot[T]["tavoite"] == 7.0 and "tauko_asti" not in koti.rivi()


@pytest.mark.parametrize("vika", ["puuttuu", "kaatuu"])
async def test_lasku_ja_palautus_toimivat_ilman_aikataulun_hallintaa(koti, monkeypatch, vika):
    if vika == "puuttuu":
        koti.hass.data.pop(LH.LAMMITYS_AVAIN)
    else:
        async def rikki(*_a, **_k):
            raise RuntimeError("levy")
        monkeypatch.setattr(koti.lam, "pida", rikki)
        monkeypatch.setattr(koti.lam, "vapauta", rikki)
    await koti.tila("poissa")
    assert koti.lampo() == 17.0
    await koti.tila("kotona")
    assert koti.lampo() == 21.0


async def test_termostaatti_ilman_tavoitetta_ei_jaa_pitoon_paluun_jalkeen(koti):
    """Termostaatilla ei ole lähtiessä tavoitelämpöä, joten Kotona/Poissa ei muista mitään eikä tee palautusta. Pito päättyy silti, kun koti on Kotona."""
    koti.termostaatti(T, None, "off")
    await koti.tila("poissa")
    assert koti.kp.k.muistetut == {} and set(koti.lam.a.pidot) == {T}
    await koti.aikataulu()
    await koti.kulu(600)
    assert koti.lampo() == 17.0
    await koti.tila("kotona")
    await koti.kulu(60)
    assert koti.lam.a.pidot == {} and koti.lampo() == 22.0 and koti.hass.states.get(T).state == "heat"


# ── Suljettu paikka ──────────────────────────────────────────────────────────

async def test_suljettu_paikka_pitaa_aikataulun_ja_avaus_jatkaa(koti):
    """Palvelin sulkee paikan ja laskee lämmön 8 asteeseen omalla komennollaan. Aikataulu ei tulkitse sitä käsin-muutokseksi eikä nosta lämpöä."""
    await koti.aikataulu()
    await koti.kulu(300)
    await koti.paikka.aseta("suljettu", 8, 1)
    koti.termostaatti(T, 8.0)
    koti.komennot.clear()
    await koti.kulu(2.5 * H)
    assert koti.lampo() == 8.0 and koti.komennot == [] and "tauko_asti" not in koti.rivi() and koti.rivi()["pito"]["syy"] == "suljettu"
    await koti.tila("poissa")                                               # suljettu paikka omistaa lämmön: Kotona/Poissa ei koske eikä ota pitoa
    assert koti.lampo() == 8.0 and koti.lam.a.pidot == {}
    await koti.aikataulu(versio=2, kesto=H)
    await koti.kulu(1.5 * H)                                                # vanheni suljettuna: ei palautusta 22 asteeseen
    assert koti.rivi() is None and koti.lampo() == 8.0 and koti.komennot == []
    await koti.aikataulu(versio=3)
    await koti.paikka.aseta("kaytossa", None, 2)
    await koti.kulu(60)
    assert koti.lampo() == 22.0 and "pito" not in koti.rivi()
