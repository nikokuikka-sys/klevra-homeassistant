"""🏖 HALLINTA 109 (saunatilan liikevalo, Niko 20.12.2026): alkutila pois, askel automaatio_kytke ja toiminto automaatio_aja.
Vain klevra_-automaatiot; tuntematon tunnus ei kaada automaatiota; päälläolevan automaation tila säilyy päivityksessä."""
import asyncio
import types

import jinja2
import pytest
import yaml

from test_silta import hallinta, const

H = hallinta.Hallinta
PAK = {"tunnus": "sauna_liike", "nimi": "Sauna liike",
       "laukaisimet": [{"laji": "tila", "id": "binary_sensor.sauna_liike", "mihin": "on"}],
       "toiminnot": [{"entity_id": "light.sauna", "palvelu": "light.turn_on", "data": {}}]}


def h():
    return H(None)


class Tila:
    def __init__(self, eid, id_, state="off"):
        self.entity_id, self.state, self.attributes = eid, state, {"id": id_}


class Palvelut:
    def __init__(self):
        self.kutsut = []

    async def async_call(self, d, p, data=None, blocking=False):
        self.kutsut.append((d, p, data, blocking))


def hass_tiloilla(*tilat):
    return types.SimpleNamespace(states=types.SimpleNamespace(async_all=lambda d=None: list(tilat)), services=Palvelut())


# ── 1. alkutila ──
def test_alkutila_pois_asettaa_initial_state_false():
    a = h()._automaatio_yaml({**PAK, "alkutila": "pois"})
    assert a["initial_state"] is False


def test_ilman_alkutilaa_ei_initial_statea():
    assert "initial_state" not in h()._automaatio_yaml(PAK)


@pytest.mark.parametrize("v", ["paalla", "on", "", True, False, 0, "POIS"])
def test_muu_alkutila_hylataan(v):
    with pytest.raises(hallinta.Hylatty) as e:
        h()._automaatio_yaml({**PAK, "alkutila": v})
    assert str(e.value) == "alkutila_ei_kelpaa"


def test_paalla_oleva_ei_sammu_paivityksessa():
    """🔴 Päivitys (sama tunnus) ei sammuta päällä olevaa automaatiota; uusi tai sammunut alkaa sammutettuna."""
    for tila, odotettu in (("on", False), ("off", True), (None, True)):
        rivit = [{"id": "klevra_sauna_liike", "alias": "vanha"}]
        tilat = [Tila("automation.sauna_liike", "klevra_sauna_liike", tila)] if tila else []
        hs = hass_tiloilla(*tilat)
        kirjoitettu = {}
        o = H(hs)
        o._lue_automaatiot = lambda: rivit
        o._kirjoita_automaatiot = lambda r: kirjoitettu.setdefault("r", r)

        async def aja():
            async def exe(f, *a):
                return f(*a)
            hs.async_add_executor_job = exe
            return await o._automaatio_kirjoita({**PAK, "alkutila": "pois"})
        asyncio.run(aja())
        rivi = [r for r in kirjoitettu["r"] if r.get("id") == "klevra_sauna_liike"][0]
        assert ("initial_state" in rivi) is odotettu, (tila, rivi)


# ── 2. askel automaatio_kytke ──
def test_kytke_paalle_ja_pois_vain_klevra_automaatiolle():
    for paalle, palvelu in ((True, "automation.turn_on"), (False, "automation.turn_off")):
        a = h()._askel({"laji": "automaatio_kytke", "tunnus": "sauna_liike", "paalle": paalle})
        oletus = a["default"][0]
        assert oletus["service"] == palvelu
        assert "'klevra_sauna_liike'" in oletus["target"]["entity_id"]          # etuliite lisätään aina
        assert "klevra_sauna_liike" in a["choose"][0]["conditions"][0]["value_template"]


@pytest.mark.parametrize("t,syy", [
    ({"tunnus": "x'}} {{ evil", "paalle": True}, "tunnus_ei_kelpaa"),
    ({"tunnus": "automation.oma", "paalle": True}, "tunnus_ei_kelpaa"),
    ({"tunnus": "", "paalle": True}, "tunnus_ei_kelpaa"),
    ({"tunnus": "a" * 41, "paalle": True}, "tunnus_ei_kelpaa"),
    ({"tunnus": "sauna_liike", "paalle": "true"}, "paalle_ei_kelpaa"),
    ({"tunnus": "sauna_liike"}, "paalle_ei_kelpaa"),
])
def test_kytke_hylkaa_vaaran_tunnuksen_ja_arvon(t, syy):
    with pytest.raises(hallinta.Hylatty) as e:
        h()._askel({"laji": "automaatio_kytke", **t})
    assert str(e.value) == syy


def _render(mall, tilat):
    env = jinja2.Environment()
    return env.from_string(mall).render(states=types.SimpleNamespace(automation=tilat))


def test_kytke_malli_loytaa_oikean_entiteetin_ja_tuntematon_on_tyhja():
    a = h()._askel({"laji": "automaatio_kytke", "tunnus": "sauna_liike", "paalle": True})
    tilat = [Tila("automation.muu", "klevra_muu"), Tila("automation.sauna_liike", "klevra_sauna_liike"), Tila("automation.oma", "1234")]
    assert _render(a["default"][0]["target"]["entity_id"], tilat) == "['automation.sauna_liike']"
    assert _render(a["default"][0]["target"]["entity_id"], tilat[:1]) == "[]"
    ehto = a["choose"][0]["conditions"][0]["value_template"]
    assert _render(ehto, tilat[:1]) == "True" and _render(ehto, tilat) == "False"       # tuntematon → loki, ei kaadu
    assert a["choose"][0]["sequence"][0]["service"] == "logbook.log"


def test_kytke_toimii_paketissa_ja_yaml_on_ladattava():
    p = {**PAK, "toiminnot": [{"laji": "automaatio_kytke", "tunnus": "sauna_liike", "paalle": True}] + PAK["toiminnot"]}
    a = h()._automaatio_yaml(p)
    assert yaml.safe_load(yaml.safe_dump(a)) == a
    assert "choose" in a["action"][0]


# ── 3. toiminto automaatio_aja ──
def aja(tiedot, *tilat):
    hs = hass_tiloilla(*tilat)
    return asyncio.run(H(hs)._automaatio_aja(tiedot)), hs


def test_aja_kutsuu_trigger_skip_condition_klevra_automaatiolle():
    tulos, hs = aja({"tunnus": "sauna_liike"}, Tila("automation.oma", "klevra_x"), Tila("automation.sauna_liike", "klevra_sauna_liike"))
    assert hs.services.kutsut == [("automation", "trigger", {"entity_id": "automation.sauna_liike", "skip_condition": True}, False)]
    assert tulos == {"id": "klevra_sauna_liike", "ajettu": True}


@pytest.mark.parametrize("t,syy", [
    ({"tunnus": "automation.oma_automaatio"}, "ha_automaatio_ei_ajettava"),
    ({"tunnus": "oma_ha_automaatio"}, "automaatiota_ei_loydy"),          # etuliitteetön HA:n oma id ei löydy klevra_-etuliitteellä
    ({"tunnus": ""}, "tunnus_ei_kelpaa"),
    ({"tunnus": "x y"}, "tunnus_ei_kelpaa"),
])
def test_aja_hylkaa(t, syy):
    hs = hass_tiloilla(Tila("automation.oma", "oma_ha_automaatio"))
    with pytest.raises(hallinta.Hylatty) as e:
        asyncio.run(H(hs)._automaatio_aja(t))
    assert str(e.value) == syy and hs.services.kutsut == []              # HA:n omaa automaatiota ei ajeta


def test_versio_ja_toiminto_rekisterissa():
    assert const.HALLINTA_VERSIO >= 109 and "automaatio_aja" in const.HALLINTA_TOIMINNOT
