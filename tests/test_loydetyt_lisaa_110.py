"""➕ HALLINTA 110 (Niko 20.12.2026, 48 Shellyä): «Lisää kaikki» taustalla. Työ käy löydöt läpi yksi kerrallaan, tallentaa kunkin tilan,
ei lisää uudelleenkirjautumisia eikä jätä lomakkeita auki ilman kysyvää tilaa, ja jatkuu käynnistyksen jälkeen ilman tuplia."""
import asyncio
import types

from test_silta import hallinta, const



class Required:     # voluptuous.Required -korvike (HA:ta ei ole testiympäristössä): skeema luetaan lisäosan omalla lukijalla
    def __init__(self, nimi):
        self.schema = nimi


class Skeema:
    def __init__(self, **kentat):
        self.schema = {Required(k): v for k, v in kentat.items()}


KYSYVA = Skeema(host=str)


def _flow(fid, domain="shelly", nimi="a", lahde="zeroconf"):
    return {"flow_id": fid, "handler": domain, "step_id": "confirm_discovery", "context": {"source": lahde, "title_placeholders": {"name": nimi}}}


class Varasto:
    def __init__(self):
        self.d = None

    async def async_load(self):
        return self.d

    async def async_save(self, d):
        import copy
        self.d = copy.deepcopy(d)


def tee(flowt, tulokset, varasto=None):
    """flowt: lista HA:n progress-rivejä; tulokset: flow_id → lista FlowResult-sanakirjoja (jokainen configure kuluttaa yhden)."""
    kutsut = []

    async def configure(fid, syote):
        kutsut.append((fid, syote))
        t = tulokset[fid].pop(0)
        if t["type"] in ("create_entry", "abort"):
            flowt[:] = [f for f in flowt if f["flow_id"] != fid]
        return {"flow_id": fid, "handler": "shelly", **t}

    flow = types.SimpleNamespace(async_configure=configure, async_abort=lambda f: None, async_progress=lambda: list(flowt))
    hass = types.SimpleNamespace(data={}, config_entries=types.SimpleNamespace(flow=flow))
    h = hallinta.Hallinta(hass)
    h._tausta = lambda coro, nimi: asyncio.ensure_future(coro)

    async def kaannokset(domain):
        return {}
    h._kaannokset = kaannokset
    lk = h._lisaa_kaikki()
    lk._varasto_olio = varasto or Varasto()
    return h, lk, kutsut


async def valmiiksi(lk):
    for _ in range(200):
        if not lk._ajaa:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("työ ei päättynyt")


def test_toiminnot_ja_versio():
    assert const.HALLINTA_VERSIO >= 110
    assert "loydetyt_lisaa" in const.HALLINTA_TOIMINNOT and "loydetyt_lisaa_tila" in const.HALLINTA_TOIMINNOT


def test_lisaa_kaikki_tallentaa_kunkin_tilan():
    async def a():
        flowt = [_flow("f1", nimi="a"), _flow("f2", nimi="b"), _flow("f3", nimi="c"), _flow("f4", nimi="d", lahde="reauth")]
        tulokset = {
            "f1": [{"type": "form", "step_id": "confirm_discovery", "data_schema": None}, {"type": "create_entry", "title": "A"}],  # tyhjä lomake → {}
            "f2": [{"type": "abort", "reason": "already_configured"}],
            "f3": [{"type": "form", "step_id": "credentials", "data_schema": KYSYVA}],
        }
        h, lk, kutsut = tee(flowt, tulokset)
        ok, t = await h.suorita("loydetyt_lisaa", {"flow_idt": ["f1", "f2", "f3", "f4", "vanha"]})
        assert ok and t["yhteensa"] == 4
        await valmiiksi(lk)
        ok, t = await h.suorita("loydetyt_lisaa_tila", {})
        tilat = {k["nimi"]["name"]: (k["tila"], k["syy"]) for k in t["kohteet"]}
        assert t["tila"] == "valmis" and t["luvut"]["lisatty"] == 1 and t["luvut"]["ei_lisatty"] == 1 and t["luvut"]["ohitettu"] == 1
        assert tilat["a"][0] == "lisatty" and tilat["b"] == ("ei_lisatty", "already_configured") and tilat["d"] == ("ohitettu", "kirjautuminen")
        assert ("f1", {}) in kutsut and all(k[0] != "f4" for k in kutsut)
    asyncio.run(a())


def test_tyhja_syote_vain_ilman_kenttia():
    """Lomake, jossa on kenttiä, jää kysyväksi eikä saa syötettä."""
    async def a():
        flowt = [_flow("f1")]
        tulokset = {"f1": [{"type": "form", "step_id": "x", "data_schema": KYSYVA}]}
        h, lk, kutsut = tee(flowt, tulokset)
        await h.suorita("loydetyt_lisaa", {"flow_idt": ["f1"]})
        await valmiiksi(lk)
        t = (await h.suorita("loydetyt_lisaa_tila", {}))[1]
        assert t["kohteet"][0]["tila"] == "kysyy" and kutsut == [("f1", None)]
    asyncio.run(a())


def test_toinen_tyo_ei_kaynnisty_kesken():
    async def a():
        flowt = [_flow("f1")]
        tulokset = {"f1": [{"type": "create_entry", "title": "A"}]}
        h, lk, _ = tee(flowt, tulokset)
        await h.suorita("loydetyt_lisaa", {"flow_idt": ["f1"]})
        ok, t = await h.suorita("loydetyt_lisaa", {"flow_idt": ["f1"]})
        assert not ok and t["syy"] == "lisays_kaynnissa"
        await valmiiksi(lk)
    asyncio.run(a())


def test_vanhentunut_kaikki_hylataan_ja_tyhja_lista():
    async def a():
        h, lk, _ = tee([], {})
        assert (await h.suorita("loydetyt_lisaa", {"flow_idt": ["x"]}))[1]["syy"] == "flow_vanhentunut"
        assert (await h.suorita("loydetyt_lisaa", {"flow_idt": []}))[1]["syy"] == "lisattavat_ei_kelpaa"
        assert (await h.suorita("loydetyt_lisaa", {}))[1]["syy"] == "lisattavat_ei_kelpaa"
        assert (await h.suorita("loydetyt_lisaa_tila", {}))[1]["tila"] == "ei_tyota"
    asyncio.run(a())


def test_uudelleenkaynnistys_jatkaa_jaljella_olevista_ilman_tuplia():
    asyncio.run(_jatko())


async def _jatko():
    import importlib
    lkmod = importlib.import_module(hallinta.__package__ + ".lisaakaikki") if hallinta.__package__ else None
    vs = Varasto()
    # Ensimmäinen elämä: a lisätty, b keskeytyi kesken, c odottaa
    vs.d = {"tunnus": "t1", "alku": 1.0, "tila": "kaynnissa", "loppu": None, "kohteet": [
        {"avain": lkmod.avain("shelly", {"name": "a"}), "domain": "shelly", "nimi": {"name": "a"}, "flow_id": "vanha1", "tila": "lisatty"},
        {"avain": lkmod.avain("shelly", {"name": "b"}), "domain": "shelly", "nimi": {"name": "b"}, "flow_id": "vanha2", "tila": "kasittelyssa"},
        {"avain": lkmod.avain("shelly", {"name": "c"}), "domain": "shelly", "nimi": {"name": "c"}, "flow_id": "vanha3", "tila": "odottaa"},
        {"avain": lkmod.avain("shelly", {"name": "d"}), "domain": "shelly", "nimi": {"name": "d"}, "flow_id": "vanha4", "tila": "odottaa"},
    ]}
    # Käynnistyksen jälkeen: flow_id:t uudet; b ja c löytyvät, d on poistunut; a:ta ei saa ajaa uudelleen
    flowt = [_flow("uusi_a", nimi="a"), _flow("uusi_b", nimi="b"), _flow("uusi_c", nimi="c")]
    tulokset = {"uusi_b": [{"type": "create_entry", "title": "B"}], "uusi_c": [{"type": "create_entry", "title": "C"}], "uusi_a": []}
    h, lk, kutsut = tee(flowt, tulokset, vs)
    lkmod.KAYNNISTYS_ODOTUS_S = 0
    await lk.jatka_kaynnistyksessa()
    await valmiiksi(lk)
    t = await lk.tila()
    tilat = {k["nimi"]["name"]: k["tila"] for k in t["kohteet"]}
    assert tilat == {"a": "lisatty", "b": "lisatty", "c": "lisatty", "d": "ei_enaa"} and t["tila"] == "valmis"
    assert [k[0] for k in kutsut] == ["uusi_b", "uusi_c"]          # a ei kosketa uudelleen
    assert vs.d["tila"] == "valmis"


def test_jatko_ei_kaynnisty_valmiille_tyolle():
    async def a():
        import importlib
        lkmod = importlib.import_module(hallinta.__package__ + ".lisaakaikki")
        lkmod.KAYNNISTYS_ODOTUS_S = 0
        vs = Varasto()
        vs.d = {"tunnus": "t1", "alku": 1.0, "tila": "valmis", "loppu": 2.0, "kohteet": [
            {"avain": "x|{}", "domain": "shelly", "nimi": {}, "flow_id": "f", "tila": "odottaa"}]}
        h, lk, kutsut = tee([_flow("f")], {"f": [{"type": "create_entry", "title": "A"}]}, vs)
        await lk.jatka_kaynnistyksessa()
        await asyncio.sleep(0.05)
        assert kutsut == []
    asyncio.run(a())
