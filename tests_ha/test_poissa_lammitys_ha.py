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

    def termostaatti(eid, lampo=21.0, tila="heat", min_temp=7, max_temp=30, **lisa):
        hass.states.async_set(eid, tila, {"temperature": lampo, "min_temp": min_temp, "max_temp": max_temp, "hvac_modes": ["off", "heat"],
                                          "operation_list": ["eco", "off"], "current_temperature": 20.5, **lisa})

    k.tottelee = lambda _palvelu: True

    async def komento(c):
        """Laite tottelee: tila muuttuu kuten oikealla termostaatilla. Sammutettu laite ottaa tavoitteen vastaan, mutta ei käynnisty siitä;
        eco-esiasetuksessa oleva laite ei ota tavoitetta vastaan lainkaan."""
        eid = c.data["entity_id"]
        s = hass.states.get(eid)
        k.komennot.append((c.service, eid, c.data.get("temperature", c.data.get("hvac_mode", c.data.get("operation_mode", c.data.get("preset_mode"))))))
        if s is None or s.state == "unavailable" or not k.tottelee(c.service):
            return
        if c.service == "set_temperature":
            if s.attributes.get("preset_mode") != "eco":
                hass.states.async_set(eid, s.state, {**s.attributes, "temperature": c.data["temperature"]})
        elif c.service == "set_preset_mode":
            hass.states.async_set(eid, s.state, {**s.attributes, "preset_mode": c.data["preset_mode"]})
        else:
            hass.states.async_set(eid, c.data.get("hvac_mode") or c.data.get("operation_mode"), dict(s.attributes))

    hass.services.async_register("climate", "set_preset_mode", komento)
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
    """Pito ja sen korjaus ovat levyllä ennen ensimmäistäkään komentoa: Home Assistant voi sammua minkä tahansa komennon kohdalla."""
    await koti.aikataulu(jaksot=((-60, "pois", None),))
    await koti.kulu(300)
    levylla = []
    oikea = koti.hass.services.async_call

    async def kutsu(alue, palvelu, data=None, **kw):
        if alue == "climate":
            levylla.append((palvelu, await koti.lam._varasto.async_load()))
        return await oikea(alue, palvelu, data, **kw)

    monkeypatch.setattr(type(koti.hass.services), "async_call", lambda _s, *a, **kw: kutsu(*a, **kw))
    await koti.tila("poissa")
    palvelu, levy = levylla[0]
    assert palvelu == "set_hvac_mode" and levy["pidot"][T]["syy"] == "poissa" and levy["pidot"][T]["tavoite"] == 17.0
    assert levy["korjaukset"][T]["hvac"] == "heat" and levy["korjaukset"][T]["tavoite"] == 17.0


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
    """Termostaatti ei ota 17 astetta vastaan (jää 22:een). Pito pysyy, eikä aikataulu mene tauolle. Tavoitetta yritetään uudelleen rajatusti:
    Kotona/Poissa kerran ja vahti enintään viisi kertaa harvenevin välein, sitten ei enää."""
    await koti.aikataulu()
    await koti.kulu(300)
    koti.tottelee = lambda _p: False
    koti.komennot.clear()
    await koti.tila("poissa")
    await koti.kulu(H)
    assert koti.komennot == [("set_temperature", T, 17.0)] * 6
    await koti.kulu(4 * H)
    assert len(koti.komennot) == 6 and koti.lampo() == 22.0
    assert "tauko_asti" not in koti.rivi() and koti.rivi()["pito"] == {"syy": "poissa", "alkaen": koti.rivi()["pito"]["alkaen"]}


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
    assert [x for x in koti.komennot if x[0] == "set_temperature"][-1:] == [("set_temperature", T, 7.0)]
    assert ("set_temperature", T, 5) not in koti.komennot and ("set_temperature", T, 5.0) not in koti.komennot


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


# ── Jäätymisvaara: pito ei jätä voimaan sitä, mihin aikataulu laitteen komensi ──

POIS = ((-60, "pois", None), (2 * H, "lammitys", 21.0))


async def test_aikataulun_sammuttama_lammitys_kaynnistyy_kun_koti_tyhjenee(koti):
    """Jakso «pois» on sammuttanut termostaatin. Poissa lähettää vain tavoitteen, joka ei käynnistä sammutettua laitetta, ja pito estää
    aikataulun seuraavan lämmitysjakson. Ilman korjausta lämmitys olisi pois koko poissaolon."""
    await koti.aikataulu(jaksot=POIS)
    await koti.kulu(300)
    assert koti.hass.states.get(T).state == "off"
    koti.komennot.clear()
    await koti.tila("poissa")
    assert koti.komennot == [("set_hvac_mode", T, "heat"), ("set_temperature", T, 17.0)]     # lämmitys päälle heti, ei vasta seuraavalla kierroksella
    await koti.kulu(5 * H)                                                  # aikataulun lämmitysjakso 2 h:n kohdalla ei aja komentoa
    assert (koti.hass.states.get(T).state, koti.lampo()) == ("heat", 17.0) and len(koti.komennot) == 2
    assert koti.lam.a.korjaukset == {} and koti.rivi()["pito"] == {"syy": "poissa", "alkaen": koti.rivi()["pito"]["alkaen"]}


async def test_kayttajan_itse_sammuttamaa_laitetta_ei_kaynnisteta(koti):
    """Kolme tapaa: laite oli pois jo ennen aikataulua; käyttäjä sammutti sen aikataulun aikana; aikataulua ei ole."""
    koti.termostaatti(T, 21.0, "off")
    await koti.aikataulu(jaksot=POIS)                                       # tila ennen aikataulua: pois
    await koti.kulu(300)
    await koti.tila("poissa")
    await koti.kulu(H)
    assert koti.hass.states.get(T).state == "off" and not [x for x in koti.komennot if x[0] == "set_hvac_mode" and x[2] != "off"]
    await koti.tila("kotona")
    await koti.lam.poista()
    koti.termostaatti(T, 21.0, "heat")
    await koti.aikataulu(versio=5)
    await koti.kulu(300)
    koti.termostaatti(T, 22.0, "off")                                       # käyttäjä sammuttaa: aikataulu menee tauolle
    await koti.kulu(300)
    koti.komennot.clear()
    await koti.tila("poissa")
    await koti.kulu(H)
    assert koti.hass.states.get(T).state == "off" and [x[0] for x in koti.komennot] == ["set_temperature"]
    await koti.tila("kotona")
    await koti.lam.poista()
    koti.termostaatti(T, 21.0, "off")
    await koti.tila("poissa")
    await koti.kulu(H)
    assert koti.hass.states.get(T).state == "off"


async def test_kayttaja_sammuttaa_laitteen_pidon_aikana_eika_sita_kaynnisteta_uudelleen(koti):
    await koti.aikataulu(jaksot=POIS)
    await koti.kulu(300)
    await koti.tila("poissa")
    await koti.kulu(600)
    koti.termostaatti(T, 17.0, "off")
    koti.komennot.clear()
    await koti.kulu(3 * H)
    assert koti.hass.states.get(T).state == "off" and koti.komennot == []


async def test_kayttaja_sammuttaa_laitteen_kun_tavoite_on_viela_kesken(koti):
    """Lämmitys käynnistyi, mutta laite ei ota Poissa-lämpöä vastaan, joten vahti on yhä työssä. Käyttäjän sammutus jää silti voimaan."""
    await koti.aikataulu(jaksot=POIS)
    await koti.kulu(300)
    koti.tottelee = lambda p: p != "set_temperature"
    await koti.tila("poissa")
    await koti.kulu(60)
    assert koti.hass.states.get(T).state == "heat" and T in koti.lam.a.korjaukset
    koti.termostaatti(T, 21.0, "off")
    koti.komennot.clear()
    await koti.kulu(2 * H)
    assert koti.hass.states.get(T).state == "off" and not [x for x in koti.komennot if x[0] == "set_hvac_mode"]


async def test_eco_esiasetus_puretaan_jotta_poissa_lampo_tulee_voimaan(koti):
    """Jakso «valmius» asetti eco-esiasetuksen. Sen aikana laite ei ota tavoitetta vastaan, joten Poissa-lämpö ei tulisi voimaan."""
    koti.termostaatti(T, 21.0, preset_modes=["none", "eco"], preset_mode="none")
    await koti.aikataulu(jaksot=((-60, "valmius", None),))
    await koti.kulu(300)
    assert koti.hass.states.get(T).attributes["preset_mode"] == "eco"
    koti.komennot.clear()
    await koti.tila("poissa")
    await koti.kulu(300)
    assert koti.komennot[0] == ("set_preset_mode", T, "none") and koti.hass.states.get(T).attributes["preset_mode"] == "none" and koti.lampo() == 17.0
    await koti.kulu(5 * H)
    assert len(koti.komennot) <= 3 and koti.lam.a.korjaukset == {} and "tauko_asti" not in koti.rivi()


async def test_eco_jota_ei_voi_purkaa_jaa_voimaan_ilman_loputtomia_komentoja(koti):
    """Laitteella ei ole esiasetusta «none». Eco on lämmittävä tila, joten se saa jäädä; tavoitetta yritetään rajatusti."""
    koti.termostaatti(T, 21.0, preset_modes=["eco", "boost"], preset_mode=None)
    await koti.aikataulu(jaksot=((-60, "valmius", None),))
    await koti.kulu(300)
    koti.komennot.clear()
    await koti.tila("poissa")
    await koti.kulu(6 * H)
    assert koti.hass.states.get(T).state == "heat" and koti.hass.states.get(T).attributes["preset_mode"] == "eco"
    assert koti.komennot == [("set_temperature", T, 17.0)] * 6 and koti.lam.a.korjaukset == {}


@pytest.mark.parametrize("ylla", [8, None])
async def test_suljettu_paikka_kaynnistaa_aikataulun_sammuttaman_lammityksen(koti, ylla):
    """Paikan tila (paikkatila.py) ei itse ohjaa mitään, ja palvelin lähettää vain tavoitteen. Aikataulun sammuttama laite jäisi pois päältä."""
    await koti.aikataulu(jaksot=POIS)
    await koti.kulu(300)
    await koti.paikka.aseta("suljettu", ylla, 1)
    koti.komennot.clear()
    await koti.kulu(60)
    assert koti.komennot == [("set_hvac_mode", T, "heat")] + ([("set_temperature", T, 8.0)] if ylla else [])
    await koti.kulu(6 * H)
    assert koti.hass.states.get(T).state == "heat" and koti.lampo() == (8.0 if ylla else 21.0) and len(koti.komennot) == (2 if ylla else 1)
    koti.termostaatti(T, 12.0)                                              # omistaja muuttaa lämpöä suljetussa paikassa: siihen ei kosketa
    await koti.aikataulu(versio=2, jaksot=POIS)
    await koti.kulu(H)
    assert koti.lampo() == 12.0 and len(koti.komennot) == (2 if ylla else 1)


async def test_suljettu_paikka_ei_kaynnista_kayttajan_sammuttamaa_laitetta(koti):
    koti.termostaatti(T, 21.0, "off")
    await koti.aikataulu(jaksot=POIS)
    await koti.kulu(300)
    await koti.paikka.aseta("suljettu", 8, 1)
    koti.komennot.clear()
    await koti.kulu(H)
    assert koti.hass.states.get(T).state == "off" and koti.komennot == []


async def test_uudelleenkaynnistys_kesken_pidon_alun_paatyy_samaan_tilaan(koti):
    """Home Assistant sammuu heti, kun pito on levyllä: lämmityksen käynnistys ja Poissa-lämpö eivät ehtineet laitteelle."""
    await koti.aikataulu(jaksot=POIS)
    await koti.kulu(300)
    koti.tottelee = lambda _p: False                                        # komennot hukkuvat sammuvaan Home Assistantiin
    await koti.tila("poissa")
    assert koti.hass.states.get(T).state == "off"
    koti.sammuta()
    koti.tottelee = lambda _p: True
    koti.komennot.clear()
    await koti.kaynnista()
    await koti.kulu(300)
    assert (koti.hass.states.get(T).state, koti.lampo()) == ("heat", 17.0)
    await koti.kulu(6 * H)
    assert koti.komennot == [("set_hvac_mode", T, "heat"), ("set_temperature", T, 17.0)]


@pytest.mark.parametrize("poissa", ["unavailable", "ei_tilaa"])
async def test_laite_joka_on_poissa_pidon_alkaessa_korjataan_kun_se_palaa(koti, poissa):
    await koti.aikataulu(jaksot=POIS)
    await koti.kulu(300)
    if poissa == "unavailable":
        koti.hass.states.async_set(T, "unavailable", dict(koti.hass.states.get(T).attributes))      # attribuutit jäävät, tila ei kerro mitään
    else:
        koti.hass.states.async_remove(T)
    await koti.tila("poissa")
    await koti.kulu(2.5 * H)                                                # aikataulun lämmitysjakso alkaisi: pito pitää
    assert set(koti.lam.a.pidot) == {T}
    koti.termostaatti(T, None, "off", min_temp=18)                          # laite palaa sammutettuna, ja sen alaraja on 18
    koti.komennot.clear()
    await koti.kulu(120)
    assert koti.komennot == [("set_hvac_mode", T, "heat"), ("set_temperature", T, 18.0)]
    await koti.kulu(4 * H)
    assert (koti.hass.states.get(T).state, koti.lampo()) == ("heat", 18.0) and len(koti.komennot) == 2 and "tauko_asti" not in (koti.rivi() or {})


async def test_vahti_yrittaa_lammityksen_kaynnistysta_uudelleen_rajatusti(koti):
    """Laite ei käynnisty kahdella ensimmäisellä komennolla. Laite, joka ei käynnisty lainkaan, saa 60 komentoa noin vuorokaudessa; sen jälkeen
    vika näkyy tilassa ja yritys jatkuu 6 tunnin välein niin kauan kuin pito kestää. Kun laite lopulta käynnistyy, vika poistuu."""
    await koti.aikataulu(jaksot=POIS)
    await koti.kulu(300)
    kerrat = []
    koti.tottelee = lambda p: p != "set_hvac_mode" or kerrat.append(1) or len(kerrat) > 2
    koti.komennot.clear()
    await koti.tila("poissa")
    assert koti.hass.states.get(T).state == "off"
    await koti.kulu(30)                                                     # ei yhtä kierrosta pidempään ilman uutta yritystä
    assert [x for x in koti.komennot if x[0] == "set_hvac_mode"] == [("set_hvac_mode", T, "heat")] * 2
    await koti.kulu(90)
    assert koti.hass.states.get(T).state == "heat" and len(kerrat) == 3
    await koti.tila("kotona")
    await koti.kulu(300)
    assert koti.hass.states.get(T).state == "off"                          # aikataulun jakso «pois» on yhä menossa
    koti.tottelee = lambda p: p != "set_hvac_mode"
    koti.komennot.clear()
    await koti.tila("poissa")
    versio = [10]

    async def tunteja(n):
        """Palvelin lähettää uuden aikataulun neljän tunnin välein, kuten oikeasti (aikataulu on voimassa enintään 6 h)."""
        for _ in range(int(n / 4)):
            versio[0] += 1
            await koti.aikataulu(versio=versio[0], jaksot=POIS)
            await koti.kulu(4 * H, 600)
        return len([x for x in koti.komennot if x[0] == "set_hvac_mode"])

    assert await tunteja(28) == LS.KORJAUS_HVAC_MAX == 60 and koti.rivi()["pito"]["virhe"] == "lammitys_ei_kaynnisty"
    assert await tunteja(12) == 62 and koti.lam.a.korjaukset[T]["virhe"] is True      # kaksi harvaa yritystä 6 tunnin välein, vika yhä näkyvissä
    koti.tottelee = lambda _p: True
    await tunteja(8)                                                       # laite toimii taas: seuraava yritys käynnistää sen
    assert koti.hass.states.get(T).state == "heat" and koti.lampo() == 17.0 and "virhe" not in koti.rivi()["pito"] and koti.lam.a.korjaukset == {}


async def test_laite_jolla_on_vain_heat_cool_kaynnistyy_samaan_tilaan(koti):
    """Lämpöpumppu, jolla ei ole tilaa «heat»: aikataulun sammuttama laite palaa tilaan, jossa se oli ennen aikataulua."""
    koti.termostaatti(T, 21.0, "heat_cool", hvac_modes=["off", "heat_cool"])
    await koti.aikataulu(jaksot=POIS)
    await koti.kulu(300)
    assert koti.hass.states.get(T).state == "off"
    koti.komennot.clear()
    await koti.tila("poissa")
    assert koti.komennot == [("set_hvac_mode", T, "heat_cool"), ("set_temperature", T, 17.0)]
    await koti.kulu(4 * H)
    assert koti.hass.states.get(T).state == "heat_cool" and len(koti.komennot) == 2


# ── Yhdessä palvelimen komentojonon kanssa ───────────────────────────────────

async def test_pito_ei_odota_palvelimen_komentojonoa_ja_sovelluksen_komento_on_kayttajan_muutos(koti):
    """Palvelimen komento toiselle termostaatille on jumissa hitaassa laitteessa. Poissa-lasku ja lämmityksen käynnistys eivät odota sitä.
    Sovelluksesta annettu lämpö pidossa olevalle termostaatille toteutuu, ja aikataulu kohtelee sitä käyttäjän omana muutoksena."""
    import asyncio

    from custom_components.klevra import Klevrasilta

    silta = N(hass=koti.hass, suodatin=None)
    vapauta, oikea = asyncio.Event(), koti.tottelee

    await koti.aikataulu(jaksot=POIS)
    await koti.kulu(300)
    koti.hass.services.async_remove("climate", "set_preset_mode")

    async def hidas(_c):
        await vapauta.wait()

    koti.hass.services.async_register("climate", "set_preset_mode", hidas)
    koti.termostaatti(T2, 20.0, preset_modes=["none", "eco"], preset_mode="none")
    await Klevrasilta._aja_komento(silta, {"palvelu": "climate.set_preset_mode", "entiteetti": T2, "tiedot": {"preset_mode": "eco"}})
    await Klevrasilta._aja_komento(silta, {"palvelu": "climate.set_temperature", "entiteetti": T2, "tiedot": {"temperature": 19}})
    koti.komennot.clear()
    await asyncio.wait_for(koti.kp.kasin("poissa"), 2)                      # ei jää odottamaan jumissa olevaa komentoa
    await asyncio.sleep(0.05)
    assert koti.komennot[:2] == [("set_hvac_mode", T, "heat"), ("set_temperature", T, 17.0)] and koti.lampo(T2) == 20.0
    assert (koti.hass.states.get(T).state, koti.lampo()) == ("heat", 17.0) and set(koti.hass.data["klevra_komentojono"]) == {T2}
    vapauta.set()                                                           # (testin oma odotus async_block_till_done jäisi muuten jumiin)
    await koti.hass.async_block_till_done()
    assert koti.lampo(T2) == 19.0                                           # jonossa ollut toinen komento toteutui ensimmäisen jälkeen
    await koti.kulu(600)
    await Klevrasilta._aja_komento(silta, {"palvelu": "climate.set_temperature", "entiteetti": T, "tiedot": {"temperature": 20}})
    await asyncio.sleep(0.05)
    assert koti.lampo() == 20.0
    await koti.kulu(300)
    assert koti.rivi()["tauko_syy"] == "kasin_muutos" and "pito" not in koti.rivi() and koti.lampo() == 20.0
    assert koti.hass.data["klevra_komentojono"] == {} and koti.tottelee is oikea
