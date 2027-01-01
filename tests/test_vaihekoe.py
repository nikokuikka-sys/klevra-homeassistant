"""🔌 Ohjattu koe «Tunnista vaihe»: rajat, palautus alkutilaan ja tulos. Puhdas: laite ja mittari ovat tässä tiedostossa keksittyjä."""
import asyncio
import importlib.util
import pathlib
import sys
import types

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
pkg = types.ModuleType("klevra_vk")
pkg.__path__ = [str(JUURI)]
sys.modules["klevra_vk"] = pkg


def _lataa(nimi):
    spec = importlib.util.spec_from_file_location(f"klevra_vk.{nimi}", JUURI / f"{nimi}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


_lataa("vaihetunnistus")
K = _lataa("vaihekoe")


class Maailma:
    """Keksitty laite ja mittari. `vaihe` = millä vaiheilla laite on (osuudet), `teho` W. `hairio(t)` voi muuttaa maailmaa kesken kokeen."""

    def __init__(self, paalla=False, osuudet=(0, 1, 0), teho=1000.0, hairio=None, kaatuu=None):
        self.t, self.paalla, self.osuudet, self.teho, self.hairio, self.kaatuu = 0.0, paalla, osuudet, teho, hairio, kaatuu
        self.tila, self.kutsut, self.levy, self.saatavilla = {}, [], None, True

    def lue_tila(self):
        return ("on" if self.paalla else "off") if self.saatavilla else "unavailable"

    async def aseta(self, paalla):
        self.kutsut.append((round(self.t), paalla))
        if self.kaatuu and self.kaatuu(self):
            raise RuntimeError("laite ei vastaa")
        self.paalla = paalla

    def lue_vaiheet(self):
        return [500.0 + (self.teho * o if self.paalla else 0.0) for o in self.osuudet]

    async def nuku(self, s):
        self.t += s
        if self.hairio:
            self.hairio(self)

    async def kirjaa(self, paalla):
        self.levy = paalla

    async def poista(self):
        self.levy = None

    def aja(self, **lisa):
        return asyncio.run(K.aja(self.tila, lue_tila=self.lue_tila, aseta=self.aseta, lue_vaiheet=self.lue_vaiheet, nuku=self.nuku, kello=lambda: self.t,
                                 kirjaa_alkutila=self.kirjaa, poista_alkutila=self.poista, **{"suure": "teho", **lisa}))


def test_koe_tunnistaa_vaiheen_ja_palauttaa_laitteen():
    m = Maailma()
    r = m.aja()
    assert (r["tila"], r["palautettu"], r["syy"], r["kerta"]) == ("valmis", True, None, 4)
    assert r["tulos"] == {"ryhma": "L2", "vaiheet": [2], "varmuus": "todennakoinen", "osumia": 4, "kertoja": 4}
    assert [p["muutos_a"] for p in r["portaat"]] == [[0.0, 4.3, 0.0]] * 4
    assert m.paalla is False and m.levy is None and [k[1] for k in m.kutsut] == [True, False] * 4 and m.t <= K.KESTO_S + 2


def test_kokeen_tulos_ei_ole_koskaan_varma():
    for osuudet in ((1, 0, 0), (1 / 3, 1 / 3, 1 / 3), (0.5, 0, 0.5)):
        assert Maailma(osuudet=osuudet, teho=3000.0).aja()["tulos"]["varmuus"] == "todennakoinen"


def test_kolmi_ja_kaksivaiheinen():
    assert Maailma(osuudet=(1 / 3, 1 / 3, 1 / 3), teho=6000.0).aja()["tulos"]["ryhma"] == "kolmi"
    r = Maailma(osuudet=(0.5, 0, 0.5), teho=3000.0).aja()["tulos"]
    assert (r["ryhma"], r["vaiheet"]) == ("L1+L3", [1, 3])


def test_paalla_oleva_laite_palaa_paalle():
    m = Maailma(paalla=True)
    r = m.aja()
    assert r["tulos"]["ryhma"] == "L2" and m.paalla is True and [k[1] for k in m.kutsut] == [False, True] * 4


def test_liian_pieni_laite_ei_tuota_arvausta():
    r = Maailma(teho=0.5).aja()
    assert (r["tila"], r["tulos"]["ryhma"], r["tulos"]["varmuus"], r["palautettu"]) == ("valmis", "ei_tiedeta", None, True)


def test_keskeytys_lopettaa_heti_ja_palauttaa():
    def keskeyta(m):
        if m.t >= 35:   # laite on juuri kytketty päälle (t = 30)
            m.tila["keskeyta"] = True
    m = Maailma(hairio=keskeyta)
    r = m.aja()
    assert (r["tila"], r["syy"], r["palautettu"]) == ("keskeytetty", "kayttaja", True) and m.paalla is False and m.levy is None and m.t <= 37
    assert [k[1] for k in m.kutsut] == [True, False]


def test_keskeytys_ennen_ensimmaista_kytkentaa_ei_koske_laitteeseen():
    def keskeyta(m):
        m.tila["keskeyta"] = True
    m = Maailma(hairio=keskeyta)
    r = m.aja()
    assert (r["tila"], r["palautettu"]) == ("keskeytetty", True) and m.kutsut == [] and m.levy is None


def test_joku_muu_kayttaa_laitetta_koe_loppuu_eika_laitteeseen_kosketa():
    def kayttaja(m):
        if m.t == 40 and not getattr(m, "tehty", False):   # laite on päällä (kokeen kytkemä), käyttäjä sammuttaa sen itse
            m.paalla, m.tehty = False, True
    m = Maailma(hairio=kayttaja)
    r = m.aja()
    assert (r["tila"], r["syy"]) == ("epaonnistui", "laitetta_kaytettiin") and len(m.kutsut) == 1 and m.paalla is False and r["palautettu"] is True

    def sytyttaa(m):
        if m.t == 60 and not getattr(m, "tehty", False):   # laite on pois (koe sammutti), käyttäjä sytyttää sen itse
            m.paalla, m.tehty = True, True
    m = Maailma(hairio=sytyttaa)
    r = m.aja()
    assert r["syy"] == "laitetta_kaytettiin" and len(m.kutsut) == 2 and m.paalla is True and r["palautettu"] is False and m.levy is None


def test_laite_katoaa_kesken_koe_loppuu_ja_alkutila_jaa_levylle_jos_palautus_ei_onnistu():
    def katoaa(m):
        if m.t >= 40:
            m.saatavilla = False
    m = Maailma(hairio=katoaa, kaatuu=lambda m: not m.saatavilla)
    r = m.aja()
    assert (r["tila"], r["syy"], r["palautettu"]) == ("epaonnistui", "laite_ei_vastannut", False)
    assert m.levy is False   # alkutila (pois) jää levylle: uudelleenkäynnistys tai seuraava yritys palauttaa laitteen


def test_aikaraja_palauttaa_laitteen():
    m = Maailma()
    kello = {"lisa": 0.0}

    async def hidas(s):
        m.t += s
        if m.t >= 35:
            kello["lisa"] = 10_000.0   # kello hyppää: koe on kestänyt liian kauan
    r = asyncio.run(K.aja(m.tila, lue_tila=m.lue_tila, aseta=m.aseta, lue_vaiheet=m.lue_vaiheet, nuku=hidas, kello=lambda: m.t + kello["lisa"],
                          kirjaa_alkutila=m.kirjaa, poista_alkutila=m.poista, suure="teho"))
    assert (r["tila"], r["syy"], r["palautettu"]) == ("epaonnistui", "aikaraja", True) and m.paalla is False


def test_laite_ilman_tilaa_ei_aloita():
    m = Maailma()
    m.saatavilla = False
    r = m.aja()
    assert (r["tila"], r["syy"]) == ("epaonnistui", "laite_ei_vastannut") and m.kutsut == []


def test_alkutila_kirjataan_ennen_ensimmaista_kytkentaa():
    jarjestys = []
    m = Maailma()

    async def kirjaa(p):
        jarjestys.append("levy")

    async def aseta(p):
        jarjestys.append("kytke")
        m.paalla = p
    asyncio.run(K.aja(m.tila, lue_tila=m.lue_tila, aseta=aseta, lue_vaiheet=m.lue_vaiheet, nuku=m.nuku, kello=lambda: m.t, kirjaa_alkutila=kirjaa,
                      poista_alkutila=m.poista, suure="teho"))
    assert jarjestys[:2] == ["levy", "kytke"] and jarjestys.count("levy") == 1


def test_kieltolista():
    assert K.esto("switch.kahvinkeitin", "Kahvinkeitin") is None and K.esto("light.olohuone", "Olohuoneen valot") is None
    odotus = {"climate.olohuone": "lammitys", "water_heater.varaaja": "varaaja", "lock.ovi": "turva", "sensor.teho": "ei_ohjattava", "fan.iv": "ei_ohjattava",
              "switch.pakastin": "kylmalaite", "switch.jaakaappi_keittio": "kylmalaite", "switch.kaivopumppu": "pumppu", "switch.ilmalampopumppu": "lampopumppu",
              "switch.lamminvesivaraaja": "varaaja", "switch.reititin": "verkko", "switch.auton_laturi": "laturi", "switch.lattialammitys_kph": "lammitys",
              "switch.cpap": "laakinta", "switch.halytin_sireeni": "turva", "switch.kiuas": "lammitys"}
    assert {e: K.esto(e) for e in odotus} == odotus
    assert K.esto("switch.pistorasia_3", "Pakastin kellarissa") == "kylmalaite" and K.esto("switch.x", "", "heater") == "lammitys"


def test_pelkat_virrat_ja_tuotanto_tai_tuntematon_akku_ei_tulosta():
    assert Maailma().aja(suure="virta", tuotanto=True)["tulos"]["ryhma"] == "ei_tiedeta"
    r = Maailma().aja(akku="tuntematon")
    assert (r["tulos"]["ryhma"], r["tulos"]["syy"], r["palautettu"]) == ("ei_tiedeta", "akku_peittaa", True)


def test_kesto_ja_kertaraja():
    assert K.KERTOJA == 4 and K.KESTO_S == 210 and K.KESTO_MAX_S == 270 and len(K.hetket()) == 8 and K.hetket()[0] == (30, 1) and K.hetket()[-1] == (170, -1)


# ── Home Assistant -osa: pyynnön tarkistus ja kesken jääneen kokeen palautus (keksitty hass) ──

stub = types.ModuleType("klevra_vk.vaiheanalyysi_ha")
stub.vaihesuure = lambda y: ("virta", 1.0) if set(y) == {"A"} else ("teho", 1.0) if set(y) == {"W"} else (None, None)
sys.modules["klevra_vk.vaiheanalyysi_ha"] = stub
H = _lataa("vaihekoe_ha")


class Tila:
    def __init__(self, state, **attr):
        self.state, self.attributes = state, attr


class Levy:
    def __init__(self, data=None):
        self.data, self.poistettu = data, False

    async def async_load(self):
        return self.data

    async def async_save(self, d):
        self.data = d

    async def async_remove(self):
        self.data, self.poistettu = None, True


class Hass:
    def __init__(self, tilat):
        self.tilat, self.data, self.kutsut = tilat, {}, []
        self.states = types.SimpleNamespace(get=lambda e: self.tilat.get(e))
        self.services = types.SimpleNamespace(async_call=self._kutsu)

    async def _kutsu(self, alue, palvelu, tiedot, blocking=False):
        self.kutsut.append((alue, palvelu, tiedot["entity_id"], blocking))
        self.tilat[tiedot["entity_id"]].state = "on" if palvelu == "turn_on" else "off"


VAIHEET = {"sensor.l1": Tila("2.0", unit_of_measurement="A"), "sensor.l2": Tila("3.0", unit_of_measurement="A"), "sensor.l3": Tila("4.0", unit_of_measurement="A")}
PYYNTO = {"entiteetti": "switch.kahvi", "vaiheet": ["sensor.l1", "sensor.l2", "sensor.l3"], "koe_id": 7}


def test_pyynnon_tarkistus():
    h = Hass({**VAIHEET, "switch.kahvi": Tila("off", friendly_name="Kahvinkeitin"), "switch.p": Tila("off", friendly_name="Pakastin"), "switch.on": Tila("on"),
              "switch.rikki": Tila("unavailable"), "climate.x": Tila("heat")})
    assert H.tarkista(h, PYYNTO) == (None, {"suure": "virta", "kerroin": 1.0, "vaiheet": PYYNTO["vaiheet"]})
    assert H.tarkista(h, {**PYYNTO, "entiteetti": "switch.p"}) == ("laite_kielletty", {"esto": "kylmalaite"})
    assert H.tarkista(h, {**PYYNTO, "entiteetti": "climate.x"}) == ("laite_kielletty", {"esto": "lammitys"})
    assert H.tarkista(h, {**PYYNTO, "entiteetti": "switch.puuttuu"})[0] == "laitetta_ei_loydy" and H.tarkista(h, {**PYYNTO, "entiteetti": "switch.rikki"})[0] == "laite_ei_vastannut"
    assert H.tarkista(h, {**PYYNTO, "entiteetti": "switch.on"})[0] == "laite_paalla" and H.tarkista(h, {**PYYNTO, "entiteetti": "switch.on", "paalla_vahvistettu": True})[0] is None
    assert H.tarkista(h, {**PYYNTO, "vaiheet": ["sensor.l1", "sensor.l1", "sensor.l3"]})[0] == "vaiheet_ei_kelpaa" and H.tarkista(h, {**PYYNTO, "vaiheet": ["sensor.l1", "sensor.l2"]})[0] == "vaiheet_ei_kelpaa"
    h.data[H.AVAIN] = {"nykyinen": {"koe_id": 3, "tila": "kaynnissa"}}
    assert H.tarkista(h, PYYNTO) == ("koe_kaynnissa", {"koe_id": 3})
    h.data[H.AVAIN]["nykyinen"]["tila"] = "valmis"
    assert H.tarkista(h, PYYNTO)[0] is None


def test_tila_ja_keskeytys():
    h = Hass({})
    assert H.tila(h, 7) is None and H.keskeyta(h, 7) is None
    h.data[H.AVAIN] = {"nykyinen": {"koe_id": 7, "tila": "kaynnissa", "kerta": 2, "salainen": "x"}}
    assert H.tila(h, 7)["kerta"] == 2 and "salainen" not in H.tila(h, 7) and H.tila(h, 8) is None
    assert H.keskeyta(h, 8) is None and H.keskeyta(h, 7)["tila"] == "kaynnissa" and h.data[H.AVAIN]["nykyinen"]["keskeyta"] is True


def _palauta(tilat, levy):
    h, l = Hass(tilat), Levy(levy)
    H._varasto = lambda _h: l
    return asyncio.run(H.palauta_kesken(h)), h, l


def test_kesken_jaanyt_koe_palautetaan_kaynnistyksessa():
    ok, h, l = _palauta({"switch.kahvi": Tila("on")}, {"entiteetti": "switch.kahvi", "paalla": False})
    assert ok is True and h.kutsut == [("homeassistant", "turn_off", "switch.kahvi", True)] and l.poistettu
    ok, h, l = _palauta({"switch.kahvi": Tila("off")}, {"entiteetti": "switch.kahvi", "paalla": True})
    assert ok is True and h.kutsut == [("homeassistant", "turn_on", "switch.kahvi", True)]
    ok, h, l = _palauta({"switch.kahvi": Tila("off")}, {"entiteetti": "switch.kahvi", "paalla": False})
    assert ok is True and h.kutsut == [] and l.poistettu   # laite on jo alkutilassaan: ei kytkentää, merkintä pois


def test_palautus_ei_tee_mitaan_ilman_merkintaa_eika_koske_kiellettyyn_laitteeseen():
    assert _palauta({"switch.kahvi": Tila("on")}, None)[0] is False
    ok, h, l = _palauta({"switch.pakastin": Tila("on")}, {"entiteetti": "switch.pakastin", "paalla": False})
    assert ok is False and h.kutsut == [] and l.poistettu
    ok, h, l = _palauta({"switch.kahvi": Tila("unavailable")}, {"entiteetti": "switch.kahvi", "paalla": False})
    assert ok is False and h.kutsut == [] and not l.poistettu   # laite ei ole valmis: merkintä säilyy seuraavaan käynnistykseen
