"""🔐 Lisäyslomakkeen kentät salattuina kotiin (lomakesalaus.py). VEKTORI on palvelimen (lomakeSalaus.js) tekemä paketti: muodot pysyvät samoina."""
import asyncio
import json
import types

from test_silta import hallinta

ls = hallinta.lomakesalaus
VEKTORI = json.loads('''{"yks":"0MbAd0fOaGrtd9tHD3sXC87kRnlh9xUAcVIpq4uoE2g=","pub":"1DMAanxh/xEz/93IoX3Z9lm3na28PNcwF6X8yFZhA1Y=","t":{"flow_id":"f1","syote_kentat":["username","password"],"salattu":{"julkinen":"PzWgyfh0wIfWCSjMiyItMftKyZA3nu8Qw7Lj8bvV9EQ=","sinetti":"i6WmTL3s+k5m5M4fBihg2Kl+vk2w6DIvu0JZdN/mskdl162WxtzJTSbBNMCv+mZO/y5fHaBxOBFGCSyluShFQ/nzqkD/4V+pvuDZ9L10A0jY0U8IynUdtIvpugfxLHudSsZYCP5E6VGTcwQAB0eEX4vPZMiLgf7nuc0UiApWE/jFzdgk8OVkAC3vUw=="}}}''')


def _pari_vektorista():
    import base64

    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    return X25519PrivateKey.from_private_bytes(base64.b64decode(VEKTORI["yks"])), VEKTORI["pub"]


def _hass(data=None):
    saadut, progress = [], [{"flow_id": "f1", "handler": "lksystems", "step_id": "user", "context": {"source": "user"}}]

    async def configure(flow_id, syote):
        saadut.append(syote)
        return {"type": "create_entry", "handler": "lksystems", "title": "LK", "flow_id": flow_id}

    flow = types.SimpleNamespace(async_configure=configure, async_abort=lambda f: None, async_progress=lambda: progress)
    return types.SimpleNamespace(data=data if data is not None else {}, config_entries=types.SimpleNamespace(flow=flow)), saadut


def _aja(hass, toiminto, tiedot):
    h = hallinta.Hallinta(hass)
    h.omat_flowt.add("f1")
    return asyncio.run(h.suorita(toiminto, tiedot))


def test_palvelimen_paketti_aukeaa_ja_lomake_saa_kentat():
    hass, saadut = _hass({ls.AVAIN: _pari_vektorista()})
    ok, t = _aja(hass, "flow_jatka", VEKTORI["t"])
    assert ok and saadut == [{"username": "esimerkki", "password": "Ääkkönen 1"}], t
    assert "Ääkkönen" not in str(t)


def test_vanha_palvelin_lahettaa_kentat_kuten_ennen():
    hass, saadut = _hass()
    ok, _ = _aja(hass, "flow_jatka", {"flow_id": "f1", "syote": {"a": "b"}})
    assert ok and saadut == [{"a": "b"}]


def test_vaara_avain_tai_tehtava_ei_aja_lomaketta():
    toinen, saadut = _hass()                                   # Home Assistant käynnistyi uudelleen: uusi avain
    assert ls.julkinen(toinen) != VEKTORI["pub"]
    assert _aja(toinen, "flow_jatka", VEKTORI["t"]) == (False, {"syy": "lomake_ei_avautunut"}) and saadut == []
    hass, saadut = _hass({ls.AVAIN: _pari_vektorista()})
    for toiminto, tiedot in (("flow_jatka", {**VEKTORI["t"], "flow_id": "f2"}), ("kayttaja_salasana", VEKTORI["t"]),
                             ("flow_jatka", {"flow_id": "f1", "salattu": {"julkinen": "x", "sinetti": "y"}}), ("flow_jatka", {"flow_id": "f1", "salattu": None})):
        assert _aja(hass, toiminto, tiedot) == (False, {"syy": "lomake_ei_avautunut"}), toiminto
    assert saadut == []


def test_salatun_rinnalla_tullut_selvakielinen_kentta_ohitetaan():
    hass, saadut = _hass({ls.AVAIN: _pari_vektorista()})
    ok, _ = _aja(hass, "flow_jatka", {**VEKTORI["t"], "syote": {"username": "toinen"}})
    assert ok and saadut[0]["username"] == "esimerkki"
    assert "salasana" not in ls.avaa(hass, "flow_jatka", {**VEKTORI["t"], "salasana": "x"})


def test_avain_pysyy_kaynnistyksen_ajan_ja_virhe_ei_kaada():
    hass, _ = _hass()
    assert ls.julkinen(hass) == ls.julkinen(hass) and len(ls.julkinen(hass)) == 44
    assert ls.julkinen(types.SimpleNamespace(data=None)) is None


def test_avain_lahtee_palvelimelle():
    from pathlib import Path

    koodi = (Path(__file__).resolve().parent.parent / "custom_components" / "klevra" / "__init__.py").read_text()
    runko = koodi.split("def _lisaosa_tiedot")[1].split("\n\n\n")[0]
    ns = {"LISAOSA_VERSIO": "1", "HALLINTA_VERSIO": 1, "_KAYNNISTETTY": 0, "OMINAISUUDET": (), "yhteysketju": __import__("types").SimpleNamespace(raportti=lambda _h: None)}
    exec("def _lisaosa_tiedot" + runko, ns)
    hass, _ = _hass()
    assert "lomakeavain" not in ns["_lisaosa_tiedot"](hass)
    assert ls.julkinen(hass) == ns["_lisaosa_tiedot"](hass)["lomakeavain"]
    assert "lomakesalaus.julkinen(hass)" in koodi.split("async def async_setup_entry(")[1]
