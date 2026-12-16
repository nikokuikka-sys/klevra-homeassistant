"""📜 Kotona/Poissa-toimien oma konteksti (korjausehdotus klevra-home #361, Niko 16.12.2026).

Kuvassa 614-1 «Liike ohjaa» -asetus ei voi sammuttaa mitään (sytytettäviä 0, läsnäolo pois, aamu 6–8 «Jätä päälle»;
todistus test_liike_simulaatio.py), mutta valot sammuivat. Historia näytti vain «Klevra tai integraatio», koska
Poissa-tilan `valot_pois` kutsui palveluita ilman omaa kontekstia. Nyt jokainen toimierä saa oman `Context`-olion,
ensin laukaistaan `klevra_kotipoissa_toimi` ja sitten palvelukutsut samalla kontekstilla → historia «Kotona/Poissa: Poissa – valot pois».

Home Assistantia ei ole testikoneessa: `homeassistant.*` korvataan minimaalisilla tynkämoduuleilla.
"""
import asyncio
import importlib.util
import pathlib
import sys
import types

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


class Konteksti:
    laskuri = 0

    def __init__(self):
        Konteksti.laskuri += 1
        self.id = f"ctx{Konteksti.laskuri}"


def _tynka():
    core = types.ModuleType("homeassistant.core")
    core.Context = Konteksti
    core.callback = lambda f: f
    event = types.ModuleType("homeassistant.helpers.event")
    event.async_track_time_interval = lambda *a, **k: (lambda: None)
    storage = types.ModuleType("homeassistant.helpers.storage")

    class Store:
        def __init__(self, *a, **k):
            pass

        async def async_load(self):
            return None

        async def async_save(self, _d):
            return None

    storage.Store = Store
    return {"homeassistant": types.ModuleType("homeassistant"), "homeassistant.core": core,
            "homeassistant.helpers": types.ModuleType("homeassistant.helpers"),
            "homeassistant.helpers.event": event, "homeassistant.helpers.storage": storage}


def _lataa(nimi, tynkat):
    vanhat = {k: sys.modules.get(k) for k in tynkat}
    sys.modules.update(tynkat)
    try:
        paketti = sys.modules.setdefault("klevra", types.ModuleType("klevra"))
        paketti.__path__ = [str(POLKU)]
        spec = importlib.util.spec_from_file_location(f"klevra.{nimi}", POLKU / f"{nimi}.py")
        m = importlib.util.module_from_spec(spec)
        sys.modules[f"klevra.{nimi}"] = m
        spec.loader.exec_module(m)
        return m
    finally:
        for k, v in vanhat.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


TYNKAT = _tynka()
_lataa("kotipoissasaannot", TYNKAT)
KP = _lataa("kotipoissa", TYNKAT)
LB = _lataa("logbook", TYNKAT)
LH = _lataa("laitehistoria", TYNKAT)


class Tila:
    def __init__(self, eid, attr=None):
        self.entity_id, self.attributes = eid, attr or {}


class Hass:
    """Kirjaa tapahtumat ja palvelukutsut järjestyksessä kontekstin kanssa."""

    def __init__(self, tilat):
        self.loki, self.data = [], {}
        self._tilat = {t.entity_id: t for t in tilat}
        hass = self

        class Bus:
            def async_fire(self, tyyppi, data=None, context=None):
                hass.loki.append(("tapahtuma", tyyppi, data, context))

        class Services:
            async def async_call(self, domain, palvelu, data, blocking=False, context=None):
                hass.loki.append(("palvelu", f"{domain}.{palvelu}", data, context))

        class States:
            def async_all(self, domain):
                return [t for e, t in hass._tilat.items() if e.startswith(domain + ".")]

            def get(self, eid):
                return hass._tilat.get(eid)

        self.bus, self.services, self.states = Bus(), Services(), States()

    def async_create_task(self, c):
        return asyncio.get_event_loop().create_task(c)


def _poissa(toimet=(("valot_pois", None),), valot=()):
    h = Hass([Tila("light.yla_lippa"), Tila("light.tyotaso"), Tila("climate.olohuone", {"temperature": 21})])
    k = KP.KotiPoissaHallinta(h)
    k.k.aseta({"valot": list(valot), "termostaatit": ["climate.olohuone"], "lampo_poissa_c": 17})
    k.k.tila = "poissa"
    asyncio.run(k._tee(list(toimet)))
    return h


def test_poissa_valot_pois_saa_oman_kontekstin_ja_tapahtuman_ensin():
    h = _poissa()
    tapahtuma, *kutsut = [r for r in h.loki if r[1] != KP.KOTIPOISSA_AVAIN]
    assert tapahtuma[:2] == ("tapahtuma", "klevra_kotipoissa_toimi")
    assert tapahtuma[2] == {"tila": "poissa", "viesti": "Poissa – valot pois", "entity_id": "select.klevra_kotona_poissa"}
    assert kutsut and all(k[0] == "palvelu" and k[3] is tapahtuma[3] for k in kutsut)
    assert kutsut[0][1] == "light.turn_off" and sorted(kutsut[0][2]["entity_id"]) == ["light.tyotaso", "light.yla_lippa"]


def test_kaikki_poissa_toimet_samalla_kontekstilla_ja_viesti_luettelee_ne():
    h = _poissa([("valot_pois", None), ("lampo_alas", 17)], valot=["light.yla_lippa", "switch.kahvinkeitin"])
    tapahtumat = [r for r in h.loki if r[1] == "klevra_kotipoissa_toimi"]
    kutsut = [r for r in h.loki if r[0] == "palvelu"]
    assert len(tapahtumat) == 1 and tapahtumat[0][2]["viesti"] == "Poissa – valot pois, lämpö alas"
    assert {k[1] for k in kutsut} == {"light.turn_off", "switch.turn_off", "climate.set_temperature"}
    assert all(k[3] is tapahtumat[0][3] for k in kutsut)


def test_jokainen_toimiera_saa_eri_kontekstin():
    a, b = _poissa(), _poissa()
    assert a.loki[0][3] is not b.loki[0][3]


def test_ilman_toimia_ei_lokikirjarivia():
    h = _poissa(toimet=())
    assert not any(r[1] == "klevra_kotipoissa_toimi" for r in h.loki)


def test_lokikirjan_kuvaus():
    kuvatut = []
    LB.async_describe_events(None, lambda d, t, f: kuvatut.append((d, t, f)))
    assert [(d, t) for d, t, _ in kuvatut] == [("klevra", "klevra_kotipoissa_toimi")]
    tapahtuma = types.SimpleNamespace(data={"tila": "poissa", "viesti": "Poissa – valot pois", "entity_id": "select.klevra_kotona_poissa"})
    assert kuvatut[0][2](tapahtuma) == {"name": "Kotona/Poissa", "message": "Poissa – valot pois",
                                        "entity_id": "select.klevra_kotona_poissa"}


def test_laitehistoria_tunnistaa_kotipoissan():
    """HA:n lokikirja liittää valon rivin kontekstin alkutapahtumaan (logbook ContextAugmenter)."""
    rivi = {"context_event_type": "klevra_kotipoissa_toimi", "context_domain": "klevra", "context_name": "Kotona/Poissa",
            "context_message": "Poissa – valot pois", "context_entity_id": "select.klevra_kotona_poissa"}
    assert LH.luokittele(rivi) == {"syy": "kotipoissa", "selite": "Kotona/Poissa: Poissa – valot pois"}
    # Vain tapahtumatyyppi (kuvaus ei latautunut) riittää silti.
    assert LH.luokittele({"context_event_type": "klevra_kotipoissa_toimi"}) == {"syy": "kotipoissa", "selite": "Kotona/Poissa-tila"}
    # Ennen korjausta (palvelukutsu ilman omaa kontekstia) → «Klevra tai integraatio».
    assert LH.luokittele({"context_event_type": "call_service"})["syy"] == "klevra"


def test_tapahtuman_nimi_sama_kaikissa_tiedostoissa():
    assert KP.TOIMI_TAPAHTUMA == LH.KOTIPOISSA_TAPAHTUMA and KP.VALINTA_ID == LH.KOTIPOISSA_VALINTA
