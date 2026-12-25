"""🔗 Kanavan emo tunnisteesta «<MAC>-switch:N», kun via_device puuttuu (Home 1 21.12.2026, Nikon 2PM G3: kanavat eivät ryhmity emon alle)."""
import pathlib
import sys
import types
from types import SimpleNamespace as N

from test_silta import _lataa

kn = _lataa("kanavanimi")
INIT = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text()


def test_emon_tunniste_ja_numero():
    assert kn.emon_tunniste({("shelly", "AABBCCDDEEFF-switch:1")}) == "AABBCCDDEEFF"
    assert kn.emon_tunniste([("shelly", "aabb-cover:0")]) == "aabb"
    assert kn.emon_tunniste({("shelly", "AABBCCDDEEFF")}) is None            # emolaite itse
    assert kn.emon_tunniste({("muu", "AABB-switch:0")}) is None and kn.emon_tunniste(None) is None
    assert kn.emon_tunniste({("shelly", "-switch:0")}) is None                # tyhjä emo
    assert kn.kanava_numero("switch:1") == 1 and kn.kanava_numero("light:12") == 12
    assert kn.kanava_numero("x:1") is None and kn.kanava_numero(None) is None


def _x(monkeypatch, merkinta, laitteet, emot):
    er = types.ModuleType("homeassistant.helpers.entity_registry")
    er.async_get = lambda _h: N(async_get=lambda eid: merkinta)
    dr = types.ModuleType("homeassistant.helpers.device_registry")
    dr.async_get = lambda _h: N(async_get=lambda i: laitteet.get(i),
                                async_get_device=lambda identifiers=None, **k: emot.get(next(iter(identifiers))[1]))
    apu = types.ModuleType("homeassistant.helpers")
    apu.entity_registry, apu.device_registry = er, dr
    for n, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu),
                 ("homeassistant.helpers.entity_registry", er), ("homeassistant.helpers.device_registry", dr)):
        monkeypatch.setitem(sys.modules, n, m)
    i = INIT.index("    def _isanta_laite(self, eid):")
    j = INIT.index("    def _iot_luokka(self, domain):")
    ns = {"laiterekisteri": _lataa("laiterekisteri"), "emo_id": _lataa("laitetunnus").emo_id, "emon_tunniste": kn.emon_tunniste, "kanava_avain": kn.kanava_avain, "kanava_numero": kn.kanava_numero, "kanavan_nimi": kn.kanavan_nimi}
    exec("class _X:\n" + INIT[i:j], ns)  # noqa: S102  testi ajaa vain oman repon lähdekoodia
    x = ns["_X"]()
    entry = N(runtime_data=N(rpc=N(device=N(config={"switch:0": {"name": "Ulkovalot"}, "switch:1": {"name": ""}}))))
    x.hass = N(config_entries=N(async_get_entry=lambda _i: entry))
    return x


EMO = N(id="emo-id", identifiers={("shelly", "AABBCCDDEEFF")}, via_device_id=None)
K0 = N(id="k0", identifiers={("shelly", "AABBCCDDEEFF-switch:0")}, via_device_id=None)         # via_device puuttuu (Nikon tilanne)
K1 = N(id="k1", identifiers={("shelly", "AABBCCDDEEFF-switch:1")}, via_device_id=None)
VIERAS = N(id="v", identifiers={("shelly", "112233445566-switch:0")}, via_device_id=None)
M = lambda d: N(device_id=d, platform="shelly", config_entry_id="e")  # noqa: E731
L = {"emo-id": EMO, "k0": K0, "k1": K1, "v": VIERAS}
E = {"AABBCCDDEEFF": EMO}


def test_emo_loytyy_ilman_via_devicea(monkeypatch):
    assert _x(monkeypatch, M("k0"), L, E)._isanta_laite("switch.o0") == "emo-id"
    assert _x(monkeypatch, M("k1"), L, E)._isanta_laite("switch.o1") == "emo-id"


def test_via_device_voittaa_kun_se_on(monkeypatch):
    k = N(id="k0", identifiers={("shelly", "AABBCCDDEEFF-switch:0")}, via_device_id="oikea-emo")
    assert _x(monkeypatch, M("k0"), {**L, "k0": k}, E)._isanta_laite("switch.o0") == "oikea-emo"


def test_ei_emoa_rekisterissa_ei_arvausta(monkeypatch):
    assert _x(monkeypatch, M("v"), L, E)._isanta_laite("switch.v") is None            # toisen MAC:n emoa ei ole


def test_emolaite_itse_ei_ole_alalaite(monkeypatch):
    assert _x(monkeypatch, M("emo-id"), L, E)._isanta_laite("sensor.emo") is None
    assert _x(monkeypatch, M("emo-id"), L, E)._kanava_nro("sensor.emo") is None


def test_muu_integraatio_ei_koske(monkeypatch):
    m = N(device_id="k0", platform="zha", config_entry_id="e")
    assert _x(monkeypatch, m, L, E)._kanava_nro("a") is None and _x(monkeypatch, m, L, E)._kanavanimi("a") is None


def test_kanavanumero_ja_nimi_ilman_via_devicea(monkeypatch):
    assert _x(monkeypatch, M("k0"), L, E)._kanava_nro("a") == 0 and _x(monkeypatch, M("k1"), L, E)._kanava_nro("a") == 1
    assert _x(monkeypatch, M("k0"), L, E)._kanavanimi("a") == "Ulkovalot"
    assert _x(monkeypatch, M("k1"), L, E)._kanavanimi("a") == ""             # ei nimeä laitteella


def test_vastaus_ei_sisalla_mac_ia(monkeypatch):
    x = _x(monkeypatch, M("k0"), L, E)
    assert "AABB" not in repr((x._isanta_laite("a"), x._kanava_nro("a"), x._kanavanimi("a")))


def test_havainto_sisaltaa_kentan():
    assert '"kanava_nro": self._kanava_nro(eid),' in INIT


def test_oma_laite_ei_ole_emo(monkeypatch):
    itse = N(id="k0", identifiers={("shelly", "AABBCCDDEEFF-switch:0")}, via_device_id="k0")      # via_device osoittaa itseen
    assert _x(monkeypatch, M("k0"), {**L, "k0": itse}, E)._isanta_laite("a") is None


def test_tunniste_pienilla_kirjaimilla_loytaa_isoilla_rekisteroidyn_emon(monkeypatch):
    k = N(id="k0", identifiers={("shelly", "aabbccddeeff-switch:0")}, via_device_id=None)
    assert _x(monkeypatch, M("k0"), {**L, "k0": k}, E)._isanta_laite("a") == "emo-id"


def test_alilaitteen_emo_ilman_hakua(monkeypatch):
    """HA 2026.12: Shellyn kanava on alilaite. Emo on suoraan kentässä, eikä rekisteristä haeta mitään (koti B 25.12.2026: haku joka entiteetille pysäytti kodin)."""
    k = N(id="k0", identifiers={("shelly", "AABBCCDDEEFF-switch:0")}, parent_device_id="emo-id")

    class Kielletty(dict):
        def get(self, *_a):
            raise AssertionError("emoa ei saa hakea")

    assert _x(monkeypatch, M("k0"), {**L, "k0": k}, Kielletty())._isanta_laite("switch.o0") == "emo-id"


def test_uusi_haku_ensin():
    lr = _lataa("laiterekisteri")

    def vanha(**_k):
        raise AssertionError("vanhaa hakua ei kutsuta, kun uusi on olemassa")

    kysytyt = []
    dr = N(async_get_devices=lambda identifiers=None: kysytyt.append(identifiers) or ["laite"], async_get_device=vanha)
    assert lr.laite_tunnisteella(dr, "zha", "aa") == "laite" and kysytyt == [{("zha", "aa")}]
    assert lr.laite_tunnisteella(N(async_get_devices=lambda identifiers=None: []), "zha", "aa") is None
    assert lr.laite_tunnisteella(N(async_get_device=lambda identifiers=None: "vanha"), "zha", "aa") == "vanha"


def test_useasta_osumasta_alueen_oma_laite():
    """Pääkoodari 2 25.12.2026: Klevran vanha nimetön kaksonen samalla tunnisteella ei saa voittaa oikeaa laitetta."""
    haku = _lataa("laiterekisteri").laite_tunnisteella
    kaksonen, oikea = N(id="kaksonen", config_entry_id="k"), N(id="oikea", config_entry_id="z")
    alueet = {"k": N(domain="klevra"), "z": N(domain="zha")}

    def dr(osumat, hae=alueet.get):
        return N(async_get_devices=lambda identifiers=None: osumat, hass=N(config_entries=N(async_get_entry=hae)))

    def rikki(_i):
        raise RuntimeError("rekisteri")

    assert haku(dr([kaksonen, oikea]), "zha", "aa") is oikea and haku(dr([oikea, kaksonen]), "zha", "aa") is oikea
    assert haku(dr([kaksonen, oikea]), "zwave_js", "aa") is kaksonen and haku(dr([kaksonen, oikea], lambda _i: None), "zha", "aa") is kaksonen
    assert haku(dr([kaksonen, oikea], rikki), "zha", "aa") is kaksonen and haku(dr([kaksonen], rikki), "zha", "aa") is kaksonen and haku(dr([]), "zha", "aa") is None


def test_vanhaa_hakua_ei_kutsuta_muualta():
    kansio = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
    assert [p.name for p in kansio.glob("*.py") if "async_get_device(" in p.read_text(encoding="utf-8")] == ["laiterekisteri.py"]
