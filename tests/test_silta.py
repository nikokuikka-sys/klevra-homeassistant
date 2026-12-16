"""Klevra Home -sillan yksikkötestit ilman Home Assistantia (erä 1, 14.12.2026).

Ladataan vain `const.py` ja `hallinta.py`: ne eivät tarvitse Home Assistantia. Paketin `__init__.py`
(joka tuo homeassistantin) ohitetaan rakentamalla tyhjä `klevra`-paketti käsin.
Aja: python3 -m pytest tests/ -q
"""
import importlib.util
import json
import pathlib
import sys
import types

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


def _lataa(nimi):
    paketti = sys.modules.setdefault("klevra", types.ModuleType("klevra"))
    paketti.__path__ = [str(POLKU)]
    spec = importlib.util.spec_from_file_location(f"klevra.{nimi}", POLKU / f"{nimi}.py")
    moduuli = importlib.util.module_from_spec(spec)
    sys.modules[f"klevra.{nimi}"] = moduuli
    spec.loader.exec_module(moduuli)
    return moduuli


const = _lataa("const")
hallinta = _lataa("hallinta")

UUDET = ("scene", "script", "vacuum", "valve", "humidifier", "siren", "lawn_mower")


def test_versio_sama_manifestissa():
    manifest = json.loads((POLKU / "manifest.json").read_text())
    assert manifest["version"] == const.LISAOSA_VERSIO


def test_uudet_lajit_lahetetaan_ja_ohjataan():
    for d in UUDET:
        assert f"{d}." in const.KIINNOSTAVAT, d
        assert const.SALLITUT.get(d), d


def test_jokainen_ohjattava_laji_myos_lahetetaan():
    """Laji, jota saa ohjata mutta jota ei lähetetä, olisi nappi ilman laitetta."""
    lahetettavat = {k.rstrip(".") for k in const.KIINNOSTAVAT}
    assert set(const.SALLITUT) <= lahetettavat, set(const.SALLITUT) - lahetettavat


def test_vaaralliset_palvelut_eivat_ole_sallittuja():
    for domain in ("shell_command", "hassio", "homeassistant", "persistent_notification", "python_script", "rest_command"):
        assert domain not in const.SALLITUT
    pari, syy = hallinta.tarkista_palvelu("shell_command.x", "shell_command.x")
    assert pari is None and syy == "palvelu_ei_sallittu"


def test_palvelun_domain_vastaa_entiteettia():
    assert hallinta.tarkista_palvelu("vacuum.imuri", "vacuum.start") == (("vacuum", "start"), None)
    assert hallinta.tarkista_palvelu("light.olohuone", "vacuum.start")[1] == "palvelu_ei_sovi_entiteetille"
    assert hallinta.tarkista_palvelu("scene.elokuva", "scene.turn_on") == (("scene", "turn_on"), None)
    assert hallinta.tarkista_palvelu("scene.elokuva", "scene.apply")[1] == "palvelu_ei_sallittu"


def test_kielletyt_kentat_poistetaan_ja_entity_id_paikallinen():
    puhdas = hallinta.puhdista_tiedot({"entity_id": "all", "area_id": "koti", "device_id": "x", "label_id": "y", "position": 40}, "valve.vesi")
    assert puhdas == {"position": 40, "entity_id": "valve.vesi"}


def test_kaannokset_samat_avaimet():
    fi = json.loads((POLKU / "translations" / "fi.json").read_text())
    en = json.loads((POLKU / "translations" / "en.json").read_text())
    st = json.loads((POLKU / "strings.json").read_text())

    def avaimet(d, p=""):
        return {p + k for k, v in d.items() for k in ([k] if not isinstance(v, dict) else [k + "/" + x for x in avaimet(v)])}

    assert avaimet(fi) == avaimet(en) == avaimet(st)
    assert st["options"]["step"]["laitteet"]["data"]["entiteetit"]
    assert set(st["options"]["step"]["init"]["menu_options"]) == {"laitteet", "tehot"}


def test_automaation_entiteetit():
    """1.19.0: automaation laitteet huonetta varten. Laukaisin, ehto ja toiminto (myös target ja lista)."""
    rivi = {
        "id": "klevra_pliikevaloliike",
        "alias": "Liike · Eteinen",
        "trigger": [{"platform": "state", "entity_id": "binary_sensor.eteinen_liike", "to": "on"}],
        "condition": [{"condition": "state", "entity_id": ["sun.sun"], "state": "below_horizon"}],
        "action": [
            {"service": "light.turn_on", "target": {"entity_id": ["light.katto", "light.seina"]}},
            {"delay": {"seconds": 180}},
            {"service": "light.turn_off", "target": {"entity_id": "light.katto"}},
            {"service": "notify.x", "data": {"message": "entity_id: light.huijaus"}},
        ],
    }
    assert hallinta.automaation_entiteetit(rivi) == [
        "binary_sensor.eteinen_liike", "light.katto", "light.seina", "sun.sun"]
    assert hallinta.automaation_entiteetit({"entity_id": "ei kelpaa"}) == []
    assert len(hallinta.automaation_entiteetit({"action": [{"entity_id": f"light.v{i}"} for i in range(99)]})) == 40


def test_120_lajit_ja_palvelut():
    """1.20.0: henkilöt, apurit, ajastimet, HA:n automaatiot ja painikkeet lähetetään; vain turvalliset palvelut."""
    for d in ("person", "input_number", "input_select", "input_button", "timer", "automation", "event"):
        assert f"{d}." in const.KIINNOSTAVAT, d
    assert const.SALLITUT["automation"] == {"turn_on", "turn_off", "trigger"}
    assert "person" not in const.SALLITUT and "event" not in const.SALLITUT  # vain luettavia
    assert {"latitude", "longitude", "gps_accuracy"} <= const.SIJAINTI_ATTR


def test_painallus_laukaisin():
    h = hallinta.Hallinta(None)
    t = h._laukaisin_yksi({"laji": "painallus", "id": "event.eteisen_painike", "tyyppi": "double_press"})
    assert t["platform"] == "state" and t["entity_id"] == "event.eteisen_painike"
    assert t["_ehto"] == {"condition": "state", "entity_id": "event.eteisen_painike", "attribute": "event_type", "state": "double_press"}
    assert "_ehto" not in h._laukaisin_yksi({"laji": "painallus", "id": "event.x"})
    for huono in ({"laji": "painallus", "id": "switch.x"}, {"laji": "painallus", "id": "event.x", "tyyppi": "a;b"}):
        try:
            h._laukaisin_yksi(huono)
            assert False, huono
        except hallinta.Hylatty:
            pass


def test_asetukset_kuvauksessa():
    """1.21.0: lomakkeen asetukset kulkevat automaation kuvauksessa ja palaavat samoina (muokkaus)."""
    a = {"pohja": "ulkovalot", "nimi": "Ilta", "laitteet": ["light.terassi"], "alku": {"aurinko": "lasku", "siirto_min": -15}}
    k = "Klevran kirjoittama." + hallinta.asetukset_kuvaukseen(a)
    assert hallinta.asetukset_kuvauksesta(k) == a
    assert hallinta.asetukset_kuvaukseen({"x": "y" * 5000}) == ""  # liian suuri jätetään pois, ei katkaista
    assert hallinta.asetukset_kuvaukseen("ei sanakirja") == ""
    assert hallinta.asetukset_kuvauksesta("Klevran kirjoittama.") is None
    assert hallinta.asetukset_kuvauksesta("x" + hallinta.ASETUS_MERKKI + "{rikki") is None


def test_teho_sovelluksesta():
    """1.22.0: tehot ja teho_aseta hallinnassa; lajit samat kuin asetusten valitsimessa, tallennus viiveellä."""
    import re

    assert {"tehot", "teho_aseta"} <= set(const.HALLINTA_TOIMINNOT) and const.HALLINTA_VERSIO >= 12
    assert all(hasattr(hallinta.Hallinta, "_" + t) for t in const.HALLINTA_TOIMINNOT)
    with open("custom_components/klevra/config_flow.py", encoding="utf-8") as f:
        valitsin = re.search(r'domain=\[([^\]]+)\]', f.read()).group(1)
    # 🧺 #475: kodinkoneen tila-anturi (sensor) vain sovelluksesta: HA:n valitsin tarjoaisi kaikki anturit, myös mittarit.
    assert tuple(re.findall(r'"(\w+)"', valitsin)) == tuple(d for d in hallinta.TEHO_DOMAINIT if d != "sensor")
    # 🔴 Viive: asetusten muutos lataa sillan uudelleen, joten tulos ehtii palvelimelle ensin.
    assert hallinta.TEHO_VIIVE_S >= 5
    with open("custom_components/klevra/hallinta.py", encoding="utf-8") as f:
        lahde = f.read()
    osa = lahde[lahde.index("async def _teho_aseta"):lahde.index("def _kirjoita_tehot")]
    assert "async_update_entry" not in osa and "call_later(TEHO_VIIVE_S" in osa


def test_ha_omat_kohteet_1_57_0():
    """HA:n omien automaatioiden kohteet ryhmittelyä varten: Klevran omat ja entiteetittömät pois."""
    rivit = [
        {"id": "111", "alias": "Aamuvalot", "action": [{"service": "light.turn_on", "target": {"entity_id": ["light.keittio", "light.eteinen"]}}]},
        {"id": "klevra_pliikevalo1", "alias": "Klevran oma", "action": [{"entity_id": "light.x"}]},
        {"id": "222", "alias": "Ei entiteettiä", "action": []},
        {"id": "333", "alias": "Ovi", "trigger": [{"platform": "state", "entity_id": "binary_sensor.etuovi"}]},
        "ei sanakirja",
    ]
    kartta = {"111": "automation.aamuvalot", "klevra_pliikevalo1": "automation.klevra_x", "333": "automation.ovi"}
    ulos = hallinta.ha_omat_kohteet(rivit, kartta)
    assert ulos == [
        {"entity_id": "automation.aamuvalot", "kohteet": ["light.eteinen", "light.keittio"], "automaatio_id": "111", "muokattava": True},
        {"entity_id": "automation.ovi", "kohteet": ["binary_sensor.etuovi"], "automaatio_id": "333", "muokattava": True},
    ]
    assert hallinta.ha_omat_kohteet(rivit, {}) == []
    assert len(hallinta.ha_omat_kohteet([{"id": str(i)} for i in range(400)], {str(i): f"automation.a{i}" for i in range(400)}, katto=150)) == 150


def test_automaatiot_vastaus_sisaltaa_ha_omat():
    """`_automaatiot` tarvitsee Home Assistantin, joten tarkistetaan lähteestä, että vastaus kantaa `ha_omat`-kentän."""
    import pathlib
    src = (pathlib.Path(hallinta.__file__)).read_text(encoding="utf-8")
    assert '"ha_omat": ha_omat' in src and "ha_omat_kohteet(rivit, id_kartta, self.AUTOMAATIO_ETULIITE)" in src
