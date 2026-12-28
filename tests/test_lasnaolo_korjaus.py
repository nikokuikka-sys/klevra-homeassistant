"""👤 Vanhan läsnäoloautomaation puuttuva kesto: tarkistus vain lukee, korjaus ja peruutus vaativat omistajan vahvistuksen."""
import asyncio
import copy
import types

import pytest

from test_silta import _lataa, hallinta

L = _lataa("lasnaolo_korjaus")
const = _lataa("const")
OLO, KEITTIO, VALO = "binary_sensor.olo", "binary_sensor.keittio", "light.katto"


def _rivi(tunnus="lpolo", tunnistimet=(OLO,), valo=True, kesto="00:10:00", ehdon_for=None, **lisa):
    lisays = {"for": ehdon_for} if ehdon_for else {}
    return {"id": "klevra_" + tunnus, "alias": "Läsnäolo · Olohuone", "description": "Klevran kirjoittama.", "mode": "single",
            "trigger": [{"platform": "state", "entity_id": t, "to": "off", "for": kesto} for t in tunnistimet]
            + ([{"platform": "state", "entity_id": VALO, "to": "on", "for": kesto}] if valo else []),
            "condition": [{"condition": "state", "entity_id": t, "state": "off", **lisays} for t in tunnistimet]
            + [{"condition": "time", "after": "09:00:00", "before": "06:00:00"}],
            "action": [{"service": "light.turn_off", "target": {"entity_id": VALO}}], **lisa}


OMA = {**_rivi(), "id": "1700000000001", "alias": "Oma"}
VALOLIIKE = {**_rivi(), "id": "klevra_lvolo"}


class Koti:
    def __init__(self, rivit, kirjoitus_kaatuu=False, lataus_kaatuu=False, kopio_kaatuu=False, rikkoutuu=()):
        self.rivit, self.loki, self.kopio = copy.deepcopy(list(rivit)), [], None
        self.lataus_kaatuu, self.rikkoutuu, self.rikki = lataus_kaatuu, set(rikkoutuu), set()
        koti = self

        async def ajo(f, *a):
            return f(*a)

        def tilat(_domain):
            return [types.SimpleNamespace(state="unavailable" if r["id"] in koti.rikki else "on", attributes={"id": r["id"]}) for r in koti.rivit]

        self.h = hallinta.Hallinta(types.SimpleNamespace(config=types.SimpleNamespace(components=set()), async_add_executor_job=ajo,
                                                         states=types.SimpleNamespace(async_all=tilat)))

        class Varasto:
            async def async_load(self):
                return copy.deepcopy(koti.kopio)

            async def async_save(self, d):
                if kopio_kaatuu:
                    raise OSError("levy täynnä")
                koti.loki.append("kopio")
                koti.kopio = copy.deepcopy(d)

        def kirjoita(uudet):
            if kirjoitus_kaatuu:
                raise OSError("levy täynnä")
            koti.loki.append("kirjoitus")
            koti.kopiot_kirjoittaessa = set(koti.kopio["rivit"])
            koti.rivit = copy.deepcopy(uudet)

        async def lataa():
            koti.loki.append("lataus")
            if koti.lataus_kaatuu:
                raise RuntimeError("lataus")
            koti.rikki = {r["id"] for r in koti.rivit if r["id"] in koti.rikkoutuu and L.puute(r) is None}

        self.h._lasnaolovarasto = Varasto
        self.h._lue_automaatiot = lambda: copy.deepcopy(koti.rivit)
        self.h._kirjoita_automaatiot = kirjoita
        self.h._lataa_automaatiot = lataa

    def tee(self, toiminto, **tiedot):
        return asyncio.run(self.h.suorita(toiminto, tiedot))

    def tarkista(self):
        ok, d = self.tee("lasnaolo_tarkista")
        assert ok, d
        return d

    def korjaa(self, vahvistettu=True, korjattavat=None):
        k = korjattavat if korjattavat is not None else [{"tunnus": x["tunnus"], "tunniste": x["tunniste"]} for x in self.tarkista()["korjattavat"]]
        return self.tee("lasnaolo_korjaa", vahvistettu=vahvistettu, korjattavat=k)


def _tulokset(d):
    return {t["tunnus"]: t["tulos"] for t in d["tulokset"]}


def test_toiminnot_ovat_sallitut_ja_vain_tarkistus_on_luku():
    R = _lataa("rinnakkain")
    nimet = {"lasnaolo_tarkista", "lasnaolo_korjaa", "lasnaolo_korjaus_peru"}
    assert nimet <= set(const.HALLINTA_TOIMINNOT)
    assert nimet & R.LUKUTOIMINNOT == {"lasnaolo_tarkista"}


@pytest.mark.parametrize("arvo,s", [("00:10:00", 600), ("00:10", 600), (600, 600), ({"minutes": 10}, 600), ({"hours": 1, "seconds": 5}, 3605),
                                    (None, None), (True, None), ("x", None), ({"kuut": 1}, None), ({"minutes": "{{ x }}"}, None), (-5, None)])
def test_kesto_luetaan_kaikista_muodoista(arvo, s):
    assert L.sekunteina(arvo) == s


def test_puute_loytyy_valon_laukaisimesta_ja_toisesta_tunnistimesta():
    assert L.puute(_rivi()) == {"kesto_s": 600, "tunnistimet": [OLO]}
    assert L.puute(_rivi(valo=False, tunnistimet=(OLO, KEITTIO))) == {"kesto_s": 600, "tunnistimet": [KEITTIO, OLO]}


def test_uudet_avaimet_kelpaavat():
    r = _rivi()
    r["triggers"] = [{("trigger" if k == "platform" else k): v for k, v in t.items()} for t in r.pop("trigger")]
    r["conditions"] = r.pop("condition")
    assert L.puute(r)["kesto_s"] == 600
    assert L.korjaa(r)["conditions"][0]["for"] == "00:09:55"


@pytest.mark.parametrize("rivi", [
    _rivi(ehdon_for="00:09:55"), _rivi(ehdon_for="00:01:00"), _rivi(valo=False), OMA, VALOLIIKE, _rivi(kesto="{{ x }}"), _rivi(kesto=5),
    {"id": "klevra_lpolo"}, {"id": "klevra_lpolo", "trigger": "x", "condition": "y"}, None])
def test_kunnossa_oleva_vieras_ja_tuntematon_eivat_ole_korjattavia(rivi):
    assert L.puute(rivi) is None


def test_poissa_kaytosta_oleva_osa_ei_laske():
    r = _rivi()
    r["trigger"][1]["enabled"] = False
    assert L.puute(r) is None
    r = _rivi()
    r["condition"][0]["enabled"] = False
    assert L.puute(r) is None


def test_korjaus_lisaa_vain_keston():
    r = _rivi(tunnistimet=(OLO, KEITTIO))
    alku = copy.deepcopy(r)
    u = L.korjaa(r)
    assert r == alku and L.puute(u) is None
    assert [c.pop("for") for c in u["condition"][:2]] == ["00:09:55"] * 2
    assert u == alku


def test_tarkistus_ei_kirjoita():
    k = Koti([OMA, VALOLIIKE, _rivi(), _rivi("lphyva", ehdon_for="00:09:55")])
    d = k.tarkista()
    assert [(x["tunnus"], x["kesto_s"], x["nimi"]) for x in d["korjattavat"]] == [("lpolo", 600, "Läsnäolo · Olohuone")]
    assert d["korjattavat"][0]["entiteetit"] == [OLO, VALO] and d["peruttavissa"] == [] and k.loki == []


@pytest.mark.parametrize("vahvistettu", [None, False, "true", 1])
def test_ilman_vahvistusta_ei_kirjoiteta(vahvistettu):
    k = Koti([_rivi()])
    assert k.korjaa(vahvistettu=vahvistettu) == (False, {"syy": "vahvistus_tarvitaan"})
    assert k.tee("lasnaolo_korjaus_peru", vahvistettu=vahvistettu, tunnukset=["lpolo"]) == (False, {"syy": "vahvistus_tarvitaan"})
    assert k.loki == []


@pytest.mark.parametrize("lista", [[], "lpolo", ["lpolo"], [{"tunnus": "lpolo"}], [{"tunnus": "lvolo", "tunniste": "x"}]])
def test_ilman_nahtya_luetteloa_ei_kirjoiteta(lista):
    k = Koti([_rivi(), VALOLIIKE])
    assert k.korjaa(korjattavat=lista) == (False, {"syy": "lasnaolot_ei_kelpaa"}) and k.loki == []


def test_korjaus_varmuuskopioi_ensin_ja_muut_rivit_pysyvat():
    k = Koti([OMA, _rivi(), VALOLIIKE, _rivi("lpmh", tunnistimet=(KEITTIO,), kesto="00:15:00")])
    ok, d = k.korjaa()
    assert ok and d["korjattu"] == 2 and _tulokset(d) == {"lpolo": "korjattu", "lpmh": "korjattu"}
    assert k.loki[:3] == ["kopio", "kirjoitus", "lataus"] and k.loki.count("kirjoitus") == 1
    assert k.rivit[0] == OMA and k.rivit[2] == VALOLIIKE and [r["id"] for r in k.rivit] == [OMA["id"], "klevra_lpolo", "klevra_lvolo", "klevra_lpmh"]
    assert k.rivit[3]["condition"][0]["for"] == "00:14:55"
    assert k.tarkista() == {"korjattavat": [], "peruttavissa": ["lpolo", "lpmh"]}


def test_vain_valittu_korjataan():
    k = Koti([_rivi(), _rivi("lpmh")])
    k.korjaa(korjattavat=[{"tunnus": x["tunnus"], "tunniste": x["tunniste"]} for x in k.tarkista()["korjattavat"] if x["tunnus"] == "lpmh"])
    assert [x["tunnus"] for x in k.tarkista()["korjattavat"]] == ["lpolo"]


def test_tarkistuksen_jalkeen_muuttunut_ei_muutu():
    k = Koti([_rivi(), _rivi("lphyva", ehdon_for="00:09:55")])
    nahty = [{"tunnus": x["tunnus"], "tunniste": x["tunniste"]} for x in k.tarkista()["korjattavat"]]
    k.rivit[0]["alias"] = "Muokattu"
    ennen = copy.deepcopy(k.rivit)
    ok, d = k.korjaa(korjattavat=nahty + [{"tunnus": "lphyva", "tunniste": "x"}, {"tunnus": "lppois", "tunniste": "x"}])
    assert ok and _tulokset(d) == {"lpolo": "muuttunut", "lphyva": "ei_korjattavaa", "lppois": "ei_loydy"} and d["korjattu"] == 0
    assert k.rivit == ennen and k.loki == []


def test_ilman_varmuuskopiota_ei_kirjoiteta():
    k = Koti([_rivi()], kopio_kaatuu=True)
    assert k.korjaa()[0] is False and k.rivit == [_rivi()] and k.loki == []


def test_kirjoitusvirhe_ei_jata_peruttavaa():
    k = Koti([_rivi()], kirjoitus_kaatuu=True)
    assert k.korjaa()[0] is False and k.rivit == [_rivi()] and k.kopio == {"rivit": {}} and "lataus" not in k.loki


def test_latausvirhe_palauttaa_tiedoston():
    k = Koti([_rivi(), OMA], lataus_kaatuu=True)
    assert k.korjaa()[0] is False and k.rivit == [_rivi(), OMA] and k.kopio == {"rivit": {}}


def test_automaatio_joka_ei_lataudu_palaa_ja_muut_jaavat_korjatuiksi():
    k = Koti([_rivi(), _rivi("lpmh")], rikkoutuu={"klevra_lpmh"})
    ok, d = k.korjaa()
    assert ok and d["korjattu"] == 1 and _tulokset(d) == {"lpolo": "korjattu", "lpmh": "ei_latautunut"}
    assert k.rivit[1] == _rivi("lpmh") and L.puute(k.rivit[0]) is None and k.loki[-1] == "kopio" and k.loki.count("lataus") == 2
    assert set(k.kopio["rivit"]) == {"lpolo"}


def test_takaisinluku_paljastaa_kirjoituksen_joka_ei_tallentunut():
    k = Koti([_rivi()])
    k.h._kirjoita_automaatiot = lambda uudet: k.loki.append("kirjoitus")
    ok, d = k.korjaa()
    assert ok and d["korjattu"] == 0 and _tulokset(d) == {"lpolo": "ei_vahvistunut"}


def test_peruutus_palauttaa_tasmalleen_vanhan():
    alku = [OMA, _rivi(), _rivi("lpmh")]
    k = Koti(alku)
    k.korjaa()
    ok, d = k.tee("lasnaolo_korjaus_peru", vahvistettu=True, tunnukset=["lpolo"])
    assert ok and d == {"tulokset": [{"tunnus": "lpolo", "tulos": "peruttu"}], "peruttu": 1}
    assert k.rivit[:2] == alku[:2] and L.puute(k.rivit[2]) is None
    assert [x["tunnus"] for x in k.tarkista()["korjattavat"]] == ["lpolo"] and k.tarkista()["peruttavissa"] == ["lpmh"]
    assert _tulokset(k.tee("lasnaolo_korjaus_peru", vahvistettu=True, tunnukset=["lpolo"])[1]) == {"lpolo": "ei_peruttavaa"}


def test_peruutus_ei_koske_muutettuun_eika_poistettuun():
    k = Koti([_rivi(), _rivi("lpmh")])
    k.korjaa()
    k.rivit[0]["action"] = []
    del k.rivit[1]
    ennen, n = copy.deepcopy(k.rivit), len(k.loki)
    assert k.tarkista()["peruttavissa"] == []
    ok, d = k.tee("lasnaolo_korjaus_peru", vahvistettu=True, tunnukset=["lpolo", "lpmh"])
    assert ok and _tulokset(d) == {"lpolo": "muuttunut", "lpmh": "ei_loydy"} and k.rivit == ennen and len(k.loki) == n


def test_toinen_korjaus_sailyttaa_aiemman_peruutuksen():
    k = Koti([_rivi()])
    k.korjaa()
    k.rivit.append(_rivi("lpmh"))
    k.korjaa()
    assert k.kopiot_kirjoittaessa == {"lpolo", "lpmh"}
    assert k.tarkista()["peruttavissa"] == ["lpolo", "lpmh"]
