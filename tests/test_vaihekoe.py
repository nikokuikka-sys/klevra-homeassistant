"""🔌 Ohjattu koe «Tunnista vaihe»: rajat, palautus alkutilaan ja tulos. Puhdas: laite ja mittari ovat tässä tiedostossa keksittyjä."""
import asyncio
import time as _time
import importlib.util
import re as re_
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
    """Keksitty laite ja mittari. `osuudet` = millä vaiheilla laite on, `teho` W. `hairio(m)` voi muuttaa maailmaa kesken kokeen.
    `viive` = montako sekuntia laitteen NÄKYVÄ tila tulee todellisen perässä (Zigbee- tai pilvilaite); `tottelee(m)` = ottaako laite komennon vastaan."""

    def __init__(self, paalla=False, osuudet=(0, 1, 0), teho=1000.0, hairio=None, kaatuu=None, viive=0.0, tottelee=None):
        self.t, self.paalla, self.osuudet, self.teho, self.hairio, self.kaatuu = 0.0, paalla, osuudet, teho, hairio, kaatuu
        self.tila, self.kutsut, self.levy, self.saatavilla = {}, [], None, True
        self.viive, self.tottelee, self.nakyva, self.tulossa = viive, tottelee, paalla, []
        self.palo, self.palomerkinta = False, 0

    def lue_tila(self):
        return ("on" if self.nakyva else "off") if self.saatavilla else "unavailable"

    def kayttaja(self, paalla):
        """Joku muu kytkee laitteen: tila muuttuu heti."""
        self.paalla = self.nakyva = paalla
        self.tulossa = []

    async def aseta(self, paalla):
        self.kutsut.append((round(self.t), paalla))
        if self.kaatuu and self.kaatuu(self):
            raise RuntimeError("laite ei vastaa")
        if self.tottelee and not self.tottelee(self):
            return
        self.paalla = paalla
        if self.viive:
            self.tulossa.append((self.t + self.viive, paalla))
        else:
            self.nakyva = paalla

    def lue_vaiheet(self):
        return [500.0 + (self.teho * o if self.paalla else 0.0) for o in self.osuudet]

    async def nuku(self, s):
        self.t += s
        while self.tulossa and self.tulossa[0][0] <= self.t:
            self.nakyva = self.tulossa.pop(0)[1]
        if self.hairio:
            self.hairio(self)

    async def kirjaa(self, paalla):
        self.levy = paalla

    async def poista(self):
        self.levy = None

    def aja(self, **lisa):
        return asyncio.run(K.aja(self.tila, lue_tila=self.lue_tila, aseta=self.aseta, lue_vaiheet=self.lue_vaiheet, nuku=self.nuku, kello=lambda: self.t,
                                 kirjaa_alkutila=self.kirjaa, poista_alkutila=self.poista, **{"suure": "teho", "palo": lambda: self.palo, "kirjaa_palo": self.kirjaa_palo, **lisa}))

    async def kirjaa_palo(self):
        self.palomerkinta += 1


def test_koe_tunnistaa_vaiheen_ja_palauttaa_laitteen():
    m = Maailma()
    r = m.aja()
    assert (r["tila"], r["palautettu"], r["syy"], r["kerta"]) == ("valmis", True, None, 4)
    assert r["tulos"] == {"ryhma": "L2", "vaiheet": [2], "varmuus": "todennakoinen", "osumia": 4, "kertoja": 4}
    assert [p["muutos_a"] for p in r["portaat"]] == [[0.0, 4.3, 0.0]] * 4
    assert m.paalla is False and m.levy is None and [k[1] for k in m.kutsut] == [True, False] * 4 + [False] and m.t <= K.KESTO_S + 6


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
    assert r["tulos"]["ryhma"] == "L2" and m.paalla is True and [k[1] for k in m.kutsut] == [False, True] * 4 + [True]


def test_liian_pieni_laite_ei_tuota_arvausta():
    r = Maailma(teho=0.5).aja()
    assert (r["tila"], r["tulos"]["ryhma"], r["tulos"]["varmuus"], r["palautettu"]) == ("valmis", "ei_tiedeta", None, True)


def test_keskeytys_lopettaa_heti_ja_palauttaa():
    def keskeyta(m):
        if m.t >= 35:   # laite on juuri kytketty päälle (t = 30)
            m.tila["keskeyta"] = True
    m = Maailma(hairio=keskeyta)
    r = m.aja()
    assert (r["tila"], r["syy"], r["palautettu"]) == ("keskeytetty", "kayttaja", True) and m.paalla is False and m.levy is None and m.t <= 40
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
            m.kayttaja(False); m.tehty = True
    m = Maailma(hairio=kayttaja)
    r = m.aja()
    assert (r["tila"], r["syy"]) == ("epaonnistui", "laitetta_kaytettiin") and len(m.kutsut) == 1 and m.paalla is False and r["palautettu"] is True

    def sytyttaa(m):
        if m.t == 60 and not getattr(m, "tehty", False):   # laite on pois (koe sammutti), käyttäjä sytyttää sen itse
            m.kayttaja(True); m.tehty = True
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


# ── Katselmus 1.1.2027: laitteen tila tulee perässä, palautus vahvistetaan luetusta tilasta, ja palautusta yritetään uudelleen ──

def test_tilan_viive_ei_ole_kayttajan_teko():
    for viive in (2, 5, 9):
        m = Maailma(viive=viive)
        r = m.aja()
        assert (r["tila"], r["syy"], r["tulos"]["ryhma"], r["palautettu"]) == ("valmis", None, "L2", True), (viive, r)
        assert m.paalla is False and m.nakyva is False and m.levy is None and len(m.kutsut) == 9   # 8 kytkentää ja palautuskomento


def test_laite_joka_ei_tottele_lopettaa_kokeen_vahvistusajan_jalkeen():
    m = Maailma(tottelee=lambda m: False)
    r = m.aja()
    assert (r["tila"], r["syy"]) == ("epaonnistui", "laite_ei_totellut") and m.kutsut[0] == (30, True)
    assert 40 <= m.kutsut[1][0] <= 42 and m.kutsut[1][1] is False and len(m.kutsut) == 2   # yksi kytkentä, sitten palautuskomento; ei uusia kytkentöjä
    assert r["palautettu"] is True and m.paalla is False


def test_keskeytys_kun_kytkenta_on_viela_matkalla_palauttaa_silti():
    """Ennen: näkyvä tila oli vielä alkutila, palautusta ei lähetetty, laite jäi päälle ja vastaus oli silti palautettu: true."""
    def keskeyta(m):
        if m.t >= 33:
            m.tila["keskeyta"] = True
    m = Maailma(viive=8, hairio=keskeyta)
    r = m.aja()
    assert (r["tila"], r["palautettu"]) == ("keskeytetty", True)
    assert m.kutsut[0] == (30, True) and m.kutsut[-1][1] is False and m.paalla is False and m.nakyva is False and m.levy is None


def test_palautettu_on_tosi_vain_luetusta_tilasta():
    def keskeyta(m):
        if m.t >= 45:
            m.tila["keskeyta"] = True
    m = Maailma(hairio=keskeyta, tottelee=lambda m: m.t < 40)   # kytkeytyy päälle, mutta ei ota palautuskomentoa vastaan
    r = m.aja()
    assert (r["tila"], r["palautettu"], r["palautus"]) == ("keskeytetty", False, "yritetaan")
    assert m.paalla is True and m.levy is False   # alkutila (pois) jää levylle uutta yritystä varten


def test_vanha_tila_ei_kelpaa_palautuksen_vahvistukseksi():
    """Kytkentä on matkalla (tila näkyy 8 s myöhässä), käyttäjä keskeyttää, eikä laite ota palautuskomentoa vastaan. Näkyvä tila on hetken yhä
    alkutila, vaikka laite on päällä: sitä ei saa lukea palautukseksi."""
    def keskeyta(m):
        if m.t >= 33:
            m.tila["keskeyta"] = True
    m = Maailma(viive=8, hairio=keskeyta, tottelee=lambda m: m.t < 32)
    r = m.aja()
    assert m.paalla is True and (r["palautettu"], r["palautus"]) == (False, "yritetaan") and m.levy is False


def test_jos_joku_muu_on_kytkenyt_laitteen_kokeen_jalkeen_ei_palauteta():
    """V1 (katselmus 1.1.2027): koe jätti laitteen pois, Home Assistant sammui, käyttäjä sytytti laitteen, Home Assistant nousi → ennen Klevra sammutti sen."""
    m = Maailma(paalla=True)                                   # alkutila pois, koe jätti pois (vahvistettu), nyt laite on päällä: käyttäjän teko
    p = Palautus(m); p.merkinta["jatetty"] = ["off"]
    assert p.aja() == "kayttaja" and m.kutsut == [] and m.paalla is True and m.levy is None and p.ilmoitettu == []
    m = Maailma(paalla=True)                                   # koe jätti PÄÄLLE (alkutila pois): palautetaan
    p = Palautus(m); p.merkinta["jatetty"] = ["on"]
    assert p.aja() == "palautettu" and m.paalla is False
    m = Maailma(paalla=True)                                   # komento oli matkalla, kun Home Assistant sammui: kumpikin tila voi olla kokeen tekemä → palautetaan
    p = Palautus(m); p.merkinta["jatetty"] = ["off", "on"]
    assert p.aja() == "palautettu" and m.paalla is False
    m = Maailma(paalla=False)                                  # koe jätti päälle, joku sammutti: ei kosketa (ja tila on jo alkutila)
    p = Palautus(m); p.merkinta["jatetty"] = ["on"]
    assert p.aja() == "kayttaja" and m.kutsut == []


def test_koe_kirjaa_levylle_mihin_tilaan_laite_on_voitu_jattaa():
    kirjaukset, m = [], Maailma()

    async def kirjaa(tilat):
        kirjaukset.append((round(m.t), tuple(tilat), m.paalla))
    m.aja(kirjaa_jatetty=kirjaa)
    assert kirjaukset[0] == (30, ("off", "on"), False)          # ENNEN ensimmäistä komentoa: kumpikin tila mahdollinen, laite vielä pois
    assert kirjaukset[1][1] == ("on",) and kirjaukset[1][2] is True and kirjaukset[1][0] <= 32   # vahvistuksen jälkeen vain se tila
    assert kirjaukset[2][1] == ("off", "on") and kirjaukset[3][1] == ("off",)
    assert kirjaukset[-1][1] == ("off",) or kirjaukset[-1][1] == ("off", "on")
    # viiveellinen laite: vahvistus tulee myöhemmin, ja siihen asti kumpikin tila on kirjattu
    kirjaukset.clear(); m = Maailma(viive=6); m.aja(kirjaa_jatetty=kirjaa)
    assert kirjaukset[0][1] == ("off", "on") and kirjaukset[1][0] >= 36 and kirjaukset[1][1] == ("on",)


# ── K1 (lisäosan 1.189.0 katselmus): palohälytys ──

def test_palohalytys_kesken_kokeen_lopettaa_heti_eika_laitteeseen_kosketa():
    """Ennen: paloturva sytytti valon, koe sammutti sen seuraavalla kytkennällä ja jätti sammuksiin."""
    def syttyy(m):
        if m.t >= 40:
            m.palo = True
    m = Maailma(hairio=syttyy)                       # t = 40: koe on kytkenyt laitteen päälle (alkutila pois)
    r = m.aja()
    assert (r["tila"], r["syy"], r["palautus"]) == ("epaonnistui", "palohalytys", "palo") and m.t <= 42
    assert m.kutsut == [(30, True)] and m.paalla is True and m.levy is False and m.palomerkinta == 1 and r["palautettu"] is False   # ei sammutusta, merkintä jää levylle

    def paloturva_sytyttaa(m):
        if m.t >= 60 and not m.palo:                 # koe on sammuttanut laitteen (pois-vaihe); hälytys alkaa ja paloturva sytyttää valon
            m.palo = True
            m.kayttaja(True)
    m = Maailma(hairio=paloturva_sytyttaa)
    r = m.aja()
    assert r["syy"] == "palohalytys" and [k[1] for k in m.kutsut] == [True, False] and m.paalla is True and m.levy is False


def test_palohalytys_kokeen_lopussa_ei_palauteta_alkutilaa():
    def syttyy(m):
        if m.t >= 209:                               # kaikki kytkennät tehty, hälytys alkaa juuri ennen palautusta
            m.palo = True
            m.kayttaja(True)
    m = Maailma(hairio=syttyy)
    r = m.aja()
    assert m.paalla is True and [k[1] for k in m.kutsut] == [True, False] * 4 and r["palautus"] == "palo" and m.levy is False
    m = Maailma()                                    # tilaa ei tiedetä (paloturva lataamatta): sama kuin hälytys
    r = m.aja(palo=lambda: None)
    assert r["syy"] == "palohalytys" and m.kutsut == []


def test_halytys_joka_alkaa_juuri_kun_koe_kaatuu_ei_palauteta():
    def kaatuu(m):
        if m.t >= 50:                                # toinen kytkentä kaatuu, ja samalla hetkellä alkaa hälytys
            m.palo = True
            return True
        return False
    m = Maailma(kaatuu=kaatuu)
    r = m.aja()
    assert r["tila"] == "epaonnistui" and r["palautus"] == "palo" and len(m.kutsut) == 2 and m.paalla is True and m.levy is False and m.palomerkinta == 1


def test_palautus_odottaa_halytyksen_loppua_eika_sammuta_sen_jalkeen():
    tallennettu = []

    async def tallenna(d):
        tallennettu.append(dict(d))

    def loppuu(m):
        m.palo = m.t < 300
    m = Maailma(paalla=True, hairio=loppuu)          # alkutila pois, laite päällä (paloturva tai koe), hälytys päällä 5 min
    m.palo = True
    p = Palautus(m); p.merkinta["jatetty"] = ["on"]
    assert p.aja(palo=lambda: m.palo, tallenna=tallenna, valo=True) == "palo"
    assert m.kutsut == [] and m.paalla is True and m.levy is None and m.t >= 300 and tallennettu and tallennettu[0]["palo"] is True and p.ilmoitettu == []
    # alkutila PÄÄLLÄ ja laite (ei valo) jäi pois: ei kytketä hälytyksen aikana EIKÄ sen jälkeen (K2-A), käyttäjälle kerrotaan kerran
    m = Maailma(paalla=False, hairio=loppuu); m.palo = True
    p = Palautus(m); p.merkinta.update(paalla=True, jatetty=["off"])
    assert p.aja(palo=lambda: m.palo, tallenna=tallenna) == "palo" and m.kutsut == [] and m.paalla is False and p.ilmoitettu == ["on"] and m.levy is None and m.t >= 300
    # merkintä, jossa hälytys on jo kirjattu (uudelleenkäynnistyksen jälkeen): ei sammuteta, vaikka hälytys on ohi
    m = Maailma(paalla=True)
    p = Palautus(m); p.merkinta.update(palo=True, jatetty=["on"])
    assert p.aja(palo=lambda: False) == "palo" and m.kutsut == [] and m.paalla is True
    # ilman hälytystä sama merkintä palautetaan kuten ennenkin
    m = Maailma(paalla=True)
    p = Palautus(m); p.merkinta["jatetty"] = ["on"]
    assert p.aja(palo=lambda: False) == "palautettu" and m.paalla is False


# ── K2 (katselmuksen jäljet): hälytys levyn kirjoituksen aikana, merkinnän ikä hälytyksessä, valo takaisin päälle ──

def _levyviive(m, monesko):
    """`kirjaa_jatetty`, jonka levyn kirjoitus kestää 0,3 s. Hälytys alkaa kirjoituksen `monesko` aikana (paloturva sytyttää valon)."""
    n = {"k": 0}

    async def kirjaa(tilat):
        n["k"] += 1
        m.t += 0.3
        if n["k"] == monesko:
            m.palo = True
            m.kayttaja(True)
    return kirjaa


def test_k2_1_halytys_alkaa_levyn_kirjoituksen_aikana_ennen_kytkentaa():
    """Ennen: tarkistus → levyn kirjoitus 0,3 s → komento. Hälytys kirjoituksen aikana → sammutus lähti silti."""
    m = Maailma()
    r = m.aja(kirjaa_jatetty=_levyviive(m, 3))       # 1 = ennen 1. komentoa, 2 = vahvistus, 3 = ennen 2. komentoa (sammutus)
    assert r["syy"] == "palohalytys" and m.kutsut == [(30, True)] and m.paalla is True and r["palautus"] == "palo" and m.levy is False
    m = Maailma()
    r = m.aja(kirjaa_jatetty=_levyviive(m, 1))       # hälytys ennen ensimmäistä komentoa: ei yhtään kytkentää
    assert r["syy"] == "palohalytys" and m.kutsut == []


def test_k2_1_halytys_alkaa_levyn_kirjoituksen_aikana_ennen_palautusta():
    m = Maailma(paalla=True)                         # alkutila päällä: viimeinen kytkentä jättää päälle, palautus olisi «päälle»; käytetään sammuksiin jäävää tapausta alla
    r = m.aja(kirjaa_jatetty=_levyviive(m, 17))      # 8 kytkentää × 2 kirjausta, 17. = palautusta edeltävä
    assert r["tila"] == "valmis" and r["palautus"] == "palo" and len(m.kutsut) == 8 and m.palomerkinta == 1 and m.levy is True
    def keskeyta(m):
        if m.t >= 45:
            m.tila["keskeyta"] = True
    m = Maailma(hairio=keskeyta)                     # keskeytys, laite päällä; hälytys alkaa palautusta edeltävän kirjoituksen aikana → EI sammutusta
    r = m.aja(kirjaa_jatetty=_levyviive(m, 3))
    assert m.kutsut == [(30, True)] and m.paalla is True and r["palautus"] == "palo" and r["tila"] == "keskeytetty" and m.levy is False


def test_k2_2_halytys_ei_kuluta_merkinnan_ikaa():
    """Ennen: 50 minuutin hälytyksessä 30 minuutin merkintä vanheni, ja alun perin päällä ollut valo jäi pois päältä."""
    tallennettu = []

    async def tallenna(d):
        tallennettu.append(dict(d))

    def tilanne(m):
        m.palo = m.t < 3000
        m.saatavilla = m.t >= 3100                                     # valo ei vastaa hälytyksen aikana, palaa vasta sen jälkeen
    m = Maailma(paalla=False, hairio=tilanne); m.palo, m.saatavilla = True, False
    p = Palautus(m); p.merkinta.update(paalla=True, jatetty=["off"])
    assert p.aja(palo=lambda: m.palo, tallenna=tallenna, valo=True) == "palautettu"      # 50 min hälytys ei vanhentanut merkintää: valo sytytetään, kun se palaa
    assert m.paalla is True and m.kutsut[0][0] >= 3100 and p.ilmoitettu == []
    assert tallennettu[0]["palo"] is True and tallennettu[0]["palo_nahty"] == 1_000_000.0 and "palo_nahty" not in tallennettu[-1] and tallennettu[-1]["aika"] >= 1_000_000.0 + 2900
    # hälytys, joka alkaa vasta kun merkintä on jo vanhentunut, ei herätä sitä henkiin
    m = Maailma(paalla=False); p = Palautus(m, ika=K.MERKINTA_MAX_S + 10); p.merkinta.update(paalla=True)
    assert p.aja(palo=lambda: True, valo=True) == "vanhentunut" and m.kutsut == []


def test_k2a_home_assistantin_katko_kuluttaa_ikaa_vaikka_halytys_oli_paalla():
    """Ennen: hälytys + 10 tunnin katko → ikä oli pysähdyksissä koko ajan, ja laite kytkettiin päälle 10 tunnin päästä."""
    # merkintä 5 min vanha, viimeisin hälytyshavainto 10 h sitten (Home Assistant sammui hälytyksen aikana), hälytys on nyt ohi
    m = Maailma(paalla=False)
    p = Palautus(m, ika=36300); p.merkinta.update(paalla=True, jatetty=["off"], palo=True, palo_nahty=1_000_000.0 - 36000)
    assert p.aja(palo=lambda: False, valo=True) == "vanhentunut" and m.kutsut == [] and m.paalla is False and p.ilmoitettu == ["on"]
    # sama, mutta hälytys on yhä päällä käynnistyksen jälkeen: katkoa ei hyvitetä silloinkaan
    m = Maailma(paalla=False)
    p = Palautus(m, ika=36300); p.merkinta.update(paalla=True, jatetty=["off"], palo=True, palo_nahty=1_000_000.0 - 36000)
    assert p.aja(palo=lambda: True, valo=True) == "vanhentunut" and m.kutsut == []
    # lyhyt uudelleenkäynnistys (alle 90 s havaintojen välissä) hälytyksen aikana lasketaan hälytykseksi: merkintä ei vanhene siitä
    m = Maailma(paalla=False)
    p = Palautus(m, ika=K.MERKINTA_MAX_S + 50); p.merkinta.update(paalla=True, jatetty=["off"], palo=True, palo_nahty=1_000_000.0 - 60)
    assert p.aja(palo=lambda: True, valo=True) == "palautettu" and m.paalla is True
    # 1.189.0:n merkintä (palo_alkoi): hälytys muistetaan, mutta vanhaa alkuhetkeä ei hyvitetä
    m = Maailma(paalla=True)
    p = Palautus(m, ika=36300); p.merkinta.update(jatetty=["on"], palo=True, palo_alkoi=1_000_000.0 - 36000)
    assert p.aja(palo=lambda: False) == "vanhentunut" and m.kutsut == [] and "palo_alkoi" not in p.merkinta
    assert K.HAVAINTOVALI_MAX_S <= 120


def test_k2a_halytyksen_jalkeen_paalle_kytketaan_vain_valo():
    """Ennen: kahvin- tai vedenkeitin (alkutila päällä, koe jätti pois) kytkettiin päälle heti hälytyksen loputtua."""
    def loppuu(m):
        m.palo = m.t < 100
    m = Maailma(paalla=False, hairio=loppuu); m.palo = True           # kytkin, alkutila päällä, jäi pois
    p = Palautus(m); p.merkinta.update(paalla=True, jatetty=["off"])
    assert p.aja(palo=lambda: m.palo, valo=False) == "palo" and m.kutsut == [] and m.paalla is False and m.levy is None
    assert p.ilmoitettu == ["on"]                                      # tila poikkeaa alkutilasta: kerrotaan kerran
    m = Maailma(paalla=True)                                           # kytkin, hälytys kirjattu, laite on jo alkutilassaan (päällä): ei ilmoitusta
    p = Palautus(m); p.merkinta.update(paalla=True, jatetty=["on"], palo=True)
    assert p.aja(palo=lambda: False, valo=False) == "palo" and m.kutsut == [] and p.ilmoitettu == []
    m = Maailma(paalla=True)                                           # kytkin, alkutila pois, jäi PÄÄLLE: ei sammuteta, mutta kerrotaan
    p = Palautus(m); p.merkinta.update(jatetty=["on"], palo=True)
    assert p.aja(palo=lambda: False, valo=False) == "palo" and m.kutsut == [] and m.paalla is True and p.ilmoitettu == ["off"]
    m = Maailma(paalla=True)                                           # valo, alkutila pois, jäi päälle: ei sammuteta EIKÄ ilmoiteta (paloturva on voinut sytyttää sen)
    p = Palautus(m); p.merkinta.update(jatetty=["on"], palo=True)
    assert p.aja(palo=lambda: False, valo=True) == "palo" and m.kutsut == [] and p.ilmoitettu == []
    m = Maailma(paalla=False)                                          # valo, alkutila päällä: hälytyksen jälkeenkin sytytetään
    p = Palautus(m); p.merkinta.update(paalla=True, jatetty=["off"], palo=True)
    assert p.aja(palo=lambda: False, valo=True) == "palautettu" and m.paalla is True and p.ilmoitettu == []
    m = Maailma(paalla=False)                                          # ilman hälytystä kytkin palautetaan päälle kuten ennenkin
    p = Palautus(m); p.merkinta.update(paalla=True, jatetty=["off"])
    assert p.aja(palo=lambda: False, valo=False) == "palautettu" and m.paalla is True


def test_k2_2_valon_saa_sytyttaa_takaisin_halytyksen_aikana_muuta_ei():
    m = Maailma(paalla=False); m.palo = True                          # valo, alkutila päällä, koe jätti pois: sytytetään HETI, vaikka hälytys on päällä
    p = Palautus(m); p.merkinta.update(paalla=True, jatetty=["off"])
    assert p.aja(palo=lambda: m.t < 5000, valo=True) == "palautettu" and m.paalla is True and m.kutsut == [(0, True)] and m.levy is None
    def loppuu(m):
        m.palo = m.t < 100
    m = Maailma(paalla=True, hairio=loppuu); m.palo = True            # valo, alkutila POIS, nyt päällä: ei sammuteta hälytyksessä eikä sen jälkeen
    p = Palautus(m); p.merkinta.update(jatetty=["on"])
    assert p.aja(palo=lambda: m.palo, valo=True) == "palo" and m.kutsut == [] and m.paalla is True
    m = Maailma(paalla=False)                                         # palon tilaa ei tiedetä: valoonkaan ei kosketa
    p = Palautus(m); p.merkinta.update(paalla=True, jatetty=["off"])
    assert p.aja(palo=lambda: None, valo=True) == "vanhentunut" and m.kutsut == []


def test_k2_2_ei_ilmoitusta_kun_laite_on_jo_alkutilassaan():
    m = Maailma(paalla=False)                                         # merkintä vanheni, mutta laite on jo pois kuten alussa: ei aiheetonta ilmoitusta
    p = Palautus(m, ika=K.MERKINTA_MAX_S + 1)
    assert p.aja() == "palautettu" and m.kutsut == [] and p.ilmoitettu == [] and m.levy is None
    m = Maailma(paalla=True)
    p = Palautus(m, ika=K.MERKINTA_MAX_S + 1)
    assert p.aja() == "vanhentunut" and p.ilmoitettu == ["off"]
    m = Maailma(paalla=False); m.saatavilla = False                   # tilaa ei saada luettua: kerrotaan
    p = Palautus(m, ika=K.MERKINTA_MAX_S + 1)
    assert p.aja() == "vanhentunut" and p.ilmoitettu == ["off"]


def test_palautus_ei_koske_laitteeseen_kun_palon_tilaa_ei_tiedeta():
    m = Maailma(paalla=True)
    p = Palautus(m); p.merkinta["jatetty"] = ["on"]
    assert p.aja(palo=lambda: None) == "vanhentunut" and m.kutsut == [] and m.paalla is True and p.ilmoitettu == ["off"]   # odottaa, kunnes merkintä vanhenee; sitten kerrotaan


class Palautus:
    """Palautusyritysten maailma: laite `m`, seinäkello etenee unen mukana."""

    def __init__(self, m, ika=0.0):
        self.m, self.ilmoitettu, self.merkinta = m, [], {"entiteetti": "light.x", "paalla": False, "aika": 1_000_000.0 - ika}
        m.levy = False

    async def ilmoita(self, haluttu):
        self.ilmoitettu.append(haluttu)

    def aja(self, **lisa):
        m = self.m
        return asyncio.run(K.yrita_palautusta(self.merkinta, lue_tila=m.lue_tila, aseta=m.aseta, nuku=m.nuku, kello=lambda: m.t, seinakello=lambda: 1_000_000.0 + m.t,
                                              poista=m.poista, ilmoita=self.ilmoita, **lisa))


def test_palautus_yrittaa_uudelleen_kun_laite_palaa():
    def palaa(m):
        m.saatavilla = m.t >= 100
    m = Maailma(paalla=True, hairio=palaa)
    m.saatavilla = False
    p = Palautus(m)
    assert p.aja() == "palautettu" and m.paalla is False and m.levy is None and p.ilmoitettu == []
    assert len(m.kutsut) == 1 and 100 <= m.kutsut[0][0] <= 100 + K.PALAUTUS_VALI_S


def test_palautus_ei_luota_komentoon_vaan_luettuun_tilaan():
    m = Maailma(paalla=True, tottelee=lambda m: m.t >= 60)   # ensimmäiset komennot katoavat matkalle
    p = Palautus(m)
    assert p.aja() == "palautettu" and m.paalla is False and len(m.kutsut) >= 2 and m.levy is None


def test_vanha_merkinta_ei_kytke_laitetta_vaan_kertoo_kayttajalle():
    m = Maailma(paalla=True)
    p = Palautus(m, ika=K.MERKINTA_MAX_S + 1)
    assert p.aja() == "vanhentunut" and m.kutsut == [] and m.paalla is True and m.levy is None and p.ilmoitettu == ["off"]
    m = Maailma(paalla=True)
    p = Palautus(m, ika=-3600)          # tulevaisuuden leima: kelloa on siirretty, merkintään ei luoteta
    assert p.aja() == "vanhentunut" and m.kutsut == []
    assert K.MERKINTA_MAX_S <= 3600     # viikkojen takainen merkintä ei voi kumota käyttäjän valintaa


def test_palautus_luovuttaa_kun_laite_ei_palaa_ja_kertoo_kayttajalle():
    m = Maailma(paalla=True)
    m.saatavilla = False
    p = Palautus(m)
    assert p.aja() == "vanhentunut" and m.kutsut == [] and p.ilmoitettu == ["off"] and m.levy is None
    assert K.MERKINTA_MAX_S < m.t <= K.MERKINTA_MAX_S + 2 * K.PALAUTUS_VALI_S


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


def test_salliva_lista_vain_valo_ja_kayttajan_merkitsema_kytkin():
    assert K.esto("light.olohuone", "Olohuoneen valot") is None
    assert K.esto("switch.kahvinkeitin", "Kahvinkeitin") == "ei_merkitty" and K.esto("switch.kahvinkeitin", "Kahvinkeitin", merkitty=True, kuorma="valaisin") is None
    assert K.esto("input_boolean.testi") == "ei_merkitty" and K.esto("input_boolean.testi", merkitty=True, kuorma="valaisin") is None
    # ryhmä ei koskaan, ei valona eikä merkittynä
    assert K.esto("light.alakerta", "Alakerta", ryhma=True) == "ryhma" and K.esto("switch.kaikki", merkitty=True, kuorma="valaisin", ryhma=True) == "ryhma" and K.esto("group.valot") == "ryhma"
    # muu alue ei koskaan, vaikka se olisi merkitty
    muut = {"climate.olohuone": "lammitys", "water_heater.varaaja": "varaaja", "lock.ovi": "turva", "cover.autotalli": "turva", "valve.vesi": "vesi", "fan.iv": "ilmanvaihto",
            "sensor.teho": "ei_ohjattava", "button.x": "ei_ohjattava", "script.x": "ei_ohjattava", "automation.x": "ei_ohjattava", "scene.x": "ei_ohjattava"}
    assert {e: K.esto(e, merkitty=True, kuorma="valaisin") for e in muut} == muut


def test_kieltolista_on_paalla_myos_merkitylle_ja_valolle():
    odotus = {"switch.pakastin": "kylmalaite", "switch.jaakaappi_keittio": "kylmalaite", "switch.kaivopumppu": "pumppu", "switch.ilmalampopumppu": "lampopumppu",
              "switch.lamminvesivaraaja": "varaaja", "switch.reititin": "verkko", "switch.auton_laturi": "laturi", "switch.lattialammitys_kph": "lammitys",
              "switch.cpap": "laakinta", "switch.halytin_sireeni": "turva", "switch.kiuas": "lammitys"}
    assert {e: K.esto(e, merkitty=True, kuorma="valaisin") for e in odotus} == odotus
    assert K.esto("switch.pistorasia_3", "Pakastin kellarissa", merkitty=True, kuorma="valaisin") == "kylmalaite" and K.esto("switch.x", "", "heater", merkitty=True, kuorma="valaisin") == "lammitys"
    # katselmuksen 1.1.2027 vuodot: jokainen näistä pääsi aiemmin läpi
    vuodot = ["Kiertovesipumpun rele", "Pumpun rele", "Lämpökaapeli räystäs", "Toimilaite olohuone", "Amina S", "Tesla", "Netti", "Tukiasema yläkerta", "Autotallin ovi",
              "Vesiventtiili", "Uniapnealaite", "Viinikaappi", "Pääkytkin", "Jakotukki 2", "Zaptec Go", "Easee Home", "Invertteri", "IV-kone", "Akvaario", "UPS", "Kuitumuunnin",
              "Sulanapito", "Kattila", "Portti", "Kastelu", "Liesi", "Silitysrauta", "Uuni"]
    for nimi in vuodot:
        assert K.esto("switch.rele_4", nimi, merkitty=True, kuorma="valaisin") is not None, nimi
        assert K.esto("light.rele_4", nimi) is not None, nimi
    # tavalliset valot ja merkityt pistorasiat kelpaavat yhä
    for nimi in ("Olohuoneen kattovalo", "Keittiön työtaso", "Makuuhuone", "Jalkalamppu", "Eteinen", "Kahvinkeitin", "Televisio", "Tuuletin"):
        assert K.esto("light.x1", nimi) is None and K.esto("switch.x1", nimi, merkitty=True, kuorma="valaisin") is None, nimi


def test_yhteinen_aineisto_sama_tulos_kuin_palvelimella():
    """Sama tiedosto ajetaan palvelimen testissä (laskuhelposti test/vaiheet-sivu.mjs, test/simu2/vaihe/koe-esto.json): lisäosan ja palvelimen listat eivät voi erota huomaamatta."""
    import json
    d = json.loads((pathlib.Path(__file__).parent / "aineisto" / "koe-esto.json").read_text(encoding="utf-8"))
    erot = [x for x in d["tapaukset"] if K.esto(x["id"], x["nimi"], x["luokka"], merkitty=x["merkitty"], ryhma=x["ryhma"], valmistaja=x["valmistaja"], malli=x["malli"], kuorma=x["kuorma"]) != x["esto"]]
    assert len(d["tapaukset"]) >= 400 and erot == [] and d["kuormat"] == list(K.KUORMAT)
    # katselmuksen 1.1.2027 toinen kierros: nämä pääsivät läpi itse merkittyinä; aineistossa jokainen on nyt kielletty kytkimenä ja valona
    lapi = [x["nimi"] for x in d["tapaukset"] if x["nimi"] in d["vuodot_2"] and x["esto"] is None]
    assert lapi == [] and len(d["vuodot_2"]) >= 40 and all(any(x["nimi"] == n for x in d["tapaukset"]) for n in d["vuodot_2"])
    # 1.1.2027, koonti 1.189.0: hautomakone (elävä), verkkolevy ja puhelin eivät saa sammua kokeessa, eivät myöskään taivutettuina
    assert d["vuodot_3"] == ["Hautomakone", "Synology", "Puhelin"]
    for nimi in (*d["vuodot_3"], "Hautomakoneen pistorasia", "Synology NAS", "Puhelimen laturi", "iPhone-laturi", "Incubator"):
        for id_, lisa in (("light.x1", {}), ("switch.x1", {"merkitty": True, "kuorma": "valaisin"}), ("switch.x1", {"merkitty": True, "kuorma": "kahvinkeitin"})):
            assert K.esto(id_, nimi, "", **lisa) is not None, (nimi, id_)
    assert K.esto("light.x1", "Hautomakone") == "elava" and K.esto("light.x1", "Synology") == "verkko" and K.esto("light.x1", "Puhelin") == "laturi"
    assert K.esto("light.x1", "Kuulokkeet headphones") is None and K.esto("light.x1", "Mikrofoni microphone") is None      # ei liian laaja


def test_kytkin_vaatii_merkinnan_ja_nimetyn_kuorman():
    assert K.esto("switch.x1", "Pistorasia", merkitty=True) == "ei_merkitty"                       # merkitty, mutta ei kerrottu, mitä pistokkeessa on
    assert K.esto("switch.x1", "Pistorasia", merkitty=True, kuorma="lammitin") == "ei_merkitty"    # vastaus, joka ei ole listalla
    assert K.esto("switch.x1", "Pistorasia", merkitty=True, kuorma="kahvinkeitin") is None
    assert K.esto("switch.x1", "Pistorasia", merkitty=False, kuorma="kahvinkeitin") == "ei_merkitty"
    assert K.esto("switch.x1", "Pakastin", merkitty=True, kuorma="valaisin") == "kylmalaite"      # vastaus ei ohita kieltolistaa
    assert "valaisin" in K.KUORMAT and not any(re_.search(k, " ".join(K.KUORMAT)) for _, k in K._ESTOT)


def test_valmistaja_ja_malli_tutkitaan_ja_nfd_kirjoitus_tunnistetaan():
    assert K.esto("switch.rele_2", "Rele 2", merkitty=True, kuorma="valaisin") is None
    assert K.esto("switch.rele_2", "Rele 2", merkitty=True, kuorma="valaisin", valmistaja="NIBE") == "lampopumppu"
    assert K.esto("switch.rele_2", "Rele 2", merkitty=True, kuorma="valaisin", malli="Wall Connector", valmistaja="Tesla") == "laturi"
    assert K.esto("light.x", "Valo", valmistaja="Signify", malli="Hue white lamp") is None
    nfd = "La\u0308mmitin"       # ä kahtena merkkinä (a + yhdistyvä treema), kuten macOS ja iOS voivat kirjoittaa
    assert nfd != "Lämmitin" and K.esto("light.x", nfd) == "lammitys" and K.esto("light.x", "Pa\u0308a\u0308kytkin") == "sahko" and K.esto("light.x", "Ja\u0308a\u0308kaappi") == "kylmalaite"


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


class Suoja:
    """Keksitty suojattujen luettelo: `kielletyt` ovat käyttäjän suojaamia."""

    def __init__(self):
        self.laitteet, self.kielletyt = {}, set()

    def estetty(self, eid, palvelu, _nahty=()):
        return eid in self.kielletyt


def oletusdata(hass):
    """Mitä lisäosan käynnistys lataa aina: suojatut, kuormanhallinta, laturin älylataus, huonelämmitys ja paloturva."""
    ns = types.SimpleNamespace
    return {"klevra_suojatut": Suoja(), "klevra_kuorma": ns(k=ns(talteen=lambda: {})), "klevra_lataus": ns(a=ns(talteen=lambda: {})),
            "klevra_huonelammitys": ns(d={"asetukset": {}, "anturit": {}, "huoneet": []}), "klevra_paloturva": ns(p=ns(aktiivinen=False))}


class Hass:
    def __init__(self, tilat):
        self.tilat, self.kutsut, self.ilmoitukset = tilat, [], []
        self.data = oletusdata(self)
        self.states = types.SimpleNamespace(get=lambda e: self.tilat.get(e))
        self.services = types.SimpleNamespace(async_call=self._kutsu)

    async def _kutsu(self, alue, palvelu, tiedot, blocking=False):
        if alue == "persistent_notification":
            self.ilmoitukset.append(tiedot)
            return
        self.kutsut.append((alue, palvelu, tiedot["entity_id"], blocking))
        self.tilat[tiedot["entity_id"]].state = "on" if palvelu == "turn_on" else "off"


VAIHEET = {"sensor.l1": Tila("2.0", unit_of_measurement="A"), "sensor.l2": Tila("3.0", unit_of_measurement="A"), "sensor.l3": Tila("4.0", unit_of_measurement="A")}
PYYNTO = {"entiteetti": "switch.kahvi", "vaiheet": ["sensor.l1", "sensor.l2", "sensor.l3"], "koe_id": 7, "merkitty_turvalliseksi": True, "kuorma": "kahvinkeitin", "aika": _time.time()}


def test_pyynnon_tarkistus():
    PYYNTO["aika"] = _time.time()   # tuore leima: moduulin PYYNTO on leimattu testien keräyshetkellä, ja koko ajo kestää yli PYYNTO_MAX_S (90 s)
    h = Hass({**VAIHEET, "switch.kahvi": Tila("off", friendly_name="Kahvinkeitin"), "switch.p": Tila("off", friendly_name="Pakastin"), "switch.on": Tila("on"),
              "switch.rikki": Tila("unavailable"), "climate.x": Tila("heat")})
    assert H.tarkista(h, PYYNTO) == (None, {"suure": "virta", "kerroin": 1.0, "vaiheet": PYYNTO["vaiheet"]})
    assert H.tarkista(h, {**PYYNTO, "entiteetti": "switch.p"}) == ("laite_kielletty", {"esto": "kylmalaite"})
    assert H.tarkista(h, {**PYYNTO, "entiteetti": "climate.x"}) == ("laite_kielletty", {"esto": "lammitys"})
    assert H.tarkista(h, {**PYYNTO, "entiteetti": "switch.puuttuu"})[0] == "laitetta_ei_loydy" and H.tarkista(h, {**PYYNTO, "entiteetti": "switch.rikki"})[0] == "laite_ei_vastannut"
    assert H.tarkista(h, {**PYYNTO, "entiteetti": "switch.on"})[0] == "laite_paalla" and H.tarkista(h, {**PYYNTO, "entiteetti": "switch.on", "paalla_vahvistettu": True})[0] is None
    assert H.tarkista(h, {**PYYNTO, "vaiheet": ["sensor.l1", "sensor.l1", "sensor.l3"]})[0] == "vaiheet_ei_kelpaa" and H.tarkista(h, {**PYYNTO, "vaiheet": ["sensor.l1", "sensor.l2"]})[0] == "vaiheet_ei_kelpaa"
    # salliva lista: kytkin vain käyttäjän merkitsemänä, valo ilman; ryhmä ei koskaan
    h.tilat.update({"light.olo": Tila("off", friendly_name="Olohuone"), "light.ryhma": Tila("off", friendly_name="Alakerta", entity_id=["light.a", "light.b"]),
                    "light.hue": Tila("off", friendly_name="Keittiö", is_hue_group=True)})
    assert H.tarkista(h, {**PYYNTO, "merkitty_turvalliseksi": False}) == ("laite_kielletty", {"esto": "ei_merkitty"})
    assert H.tarkista(h, {k: v for k, v in PYYNTO.items() if k != "merkitty_turvalliseksi"}) == ("laite_kielletty", {"esto": "ei_merkitty"})
    assert H.tarkista(h, {**PYYNTO, "merkitty_turvalliseksi": "true"})[0] == "laite_kielletty"
    assert H.tarkista(h, {**PYYNTO, "entiteetti": "light.olo", "merkitty_turvalliseksi": False})[0] is None
    assert H.tarkista(h, {**PYYNTO, "entiteetti": "light.ryhma"}) == ("laite_kielletty", {"esto": "ryhma"}) and H.tarkista(h, {**PYYNTO, "entiteetti": "light.hue"})[1] == {"esto": "ryhma"}
    h.data[H.AVAIN] = {"palautus": True}
    assert H.tarkista(h, PYYNTO) == ("koe_kaynnissa", {"palautus": True})   # palautuksen aikana ei uutta koetta: levyn merkintää ei kirjoiteta yli
    h.data[H.AVAIN] = {"nykyinen": {"koe_id": 3, "tila": "kaynnissa"}}
    assert H.tarkista(h, PYYNTO) == ("koe_kaynnissa", {"koe_id": 3})
    h.data[H.AVAIN]["nykyinen"]["tila"] = "valmis"
    assert H.tarkista(h, PYYNTO)[0] is None


def test_vanha_tai_peruttu_pyynto_ei_kaynnista_koetta():
    h = Hass({**VAIHEET, "switch.kahvi": Tila("off", friendly_name="Kahvinkeitin")})
    assert H.tarkista(h, {**PYYNTO, "aika": _time.time()})[0] is None
    assert H.tarkista(h, {**PYYNTO, "aika": _time.time() - H.PYYNTO_MAX_S - 5})[0] == "pyynto_vanhentunut"     # jäi jonoon yhteyskatkon ajaksi
    assert H.tarkista(h, {**PYYNTO, "aika": _time.time() + 3600})[0] == "pyynto_vanhentunut"                   # kello pielessä
    assert H.tarkista(h, {k: v for k, v in PYYNTO.items() if k != "aika"})[0] == "pyynto_vanhentunut" and H.tarkista(h, {**PYYNTO, "aika": "x"})[0] == "pyynto_vanhentunut"
    # keskeytys ehti kotiin ennen aloitusta: sama koe ei enää käynnisty, muut käynnistyvät
    assert H.keskeyta(h, 7) is None and H.tarkista(h, {**PYYNTO, "aika": _time.time()})[0] == "koe_peruttu"
    assert H.tarkista(h, {**PYYNTO, "koe_id": 8, "aika": _time.time()})[0] is None


def test_kuorma_laitetiedot_ja_muu_ohjaaja():
    h = Hass({**VAIHEET, "switch.kahvi": Tila("off", friendly_name="Kahvinkeitin"), "switch.rele": Tila("off", friendly_name="Rele 2")})
    p = {**PYYNTO, "aika": _time.time()}
    assert H.tarkista(h, {**p, "kuorma": "lammitin"}) == ("laite_kielletty", {"esto": "ei_merkitty"})
    assert H.tarkista(h, {k: v for k, v in p.items() if k != "kuorma"}) == ("laite_kielletty", {"esto": "ei_merkitty"})
    assert H.tarkista(h, {**p, "kuorma": ["valaisin"]})[0] == "laite_kielletty"
    # valmistaja ja malli laiterekisteristä
    vanha = H.laitetiedot
    try:
        H.laitetiedot = lambda _h, e: ("NIBE", "F1255") if e == "switch.rele" else ("Shelly", "Plus Plug S")
        assert H.tarkista(h, {**p, "entiteetti": "switch.rele"}) == ("laite_kielletty", {"esto": "lampopumppu"}) and H.tarkista(h, p)[0] is None
    finally:
        H.laitetiedot = vanha
    assert H.laitetiedot(h, "switch.kahvi") == ("", "")          # rekisteriä ei ole: ei kaadu
    # muu ohjaaja kotona: lämpöpiiri, pakkas- tai kosteusvahti, Home Assistantin termostaatti
    assert H.muu_ohjaaja(h, "switch.kahvi") is None
    h.data["klevra_lampopiiri"] = types.SimpleNamespace(j=types.SimpleNamespace(piirit={"1": {"rele": "switch.kahvi"}}))
    assert H.muu_ohjaaja(h, "switch.kahvi") == "lampopiiri" and H.tarkista(h, p) == ("laite_kielletty", {"esto": "ohjauksessa", "ohjaaja": "lampopiiri"}) and H.muu_ohjaaja(h, "switch.rele") is None
    h.data.pop("klevra_lampopiiri")
    h.data["klevra_vahdit"] = types.SimpleNamespace(aikataulut={"a": {"saannot": {0: {"laitteet": ["switch.kahvi"]}}}})
    assert H.muu_ohjaaja(h, "switch.kahvi") == "vahti" and H.tarkista(h, p)[1]["ohjaaja"] == "vahti"
    h.data.pop("klevra_vahdit")
    h.config_entries = types.SimpleNamespace(async_entries=lambda alue: [types.SimpleNamespace(data={}, options={"heater": "switch.kahvi"})] if alue == "generic_thermostat" else [])
    assert H.muu_ohjaaja(h, "switch.kahvi") == "termostaatti" and H.muu_ohjaaja(h, "switch.rele") is None
    h.config_entries = types.SimpleNamespace(async_entries=lambda alue: [types.SimpleNamespace(data={"humidifier": "switch.kahvi"}, options=None)] if alue == "generic_hygrostat" else [])
    assert H.muu_ohjaaja(h, "switch.kahvi") == "termostaatti"
    # 🔴 tarkistus kaatuu → koetta ei tehdä
    h.config_entries = types.SimpleNamespace(async_entries=lambda alue: (_ for _ in ()).throw(RuntimeError("x")))
    assert H.muu_ohjaaja(h, "switch.kahvi") == "tarkistus_epaonnistui" and H.tarkista(h, p)[0] == "laite_kielletty"


def test_k1_koe_ei_ala_palohalytyksen_aikana():
    h = Hass({**VAIHEET, "switch.kahvi": Tila("off", friendly_name="Kahvinkeitin")})
    p = {**PYYNTO, "aika": _time.time()}
    assert H.tarkista(h, p)[0] is None and H.palo(h) is False
    h.data["klevra_paloturva"].p.aktiivinen = True
    assert H.palo(h) is True and H.tarkista(h, p) == ("palohalytys", {})
    h.data["klevra_paloturva"].p.aktiivinen = False
    h.data["klevra_puhaltimet"] = types.SimpleNamespace(palotauko=True)          # sama ehto kuin taloasetus_ha._ei_paloa
    assert H.palo(h) is True and H.tarkista(h, p)[0] == "palohalytys"
    h.data["klevra_puhaltimet"].palotauko = False
    assert H.tarkista(h, p)[0] is None
    h.data.pop("klevra_paloturva")                                               # paloturvaa ei ole ladattu: ei tiedetä → ei aloiteta
    assert H.palo(h) is None and H.tarkista(h, p)[0] == "palohalytys"
    lahde = (JUURI / "taloasetus_ha.py").read_text(encoding="utf-8")
    assert 'getattr(getattr(d.get("klevra_paloturva"), "p", None), "aktiivinen", False) or getattr(d.get("klevra_puhaltimet"), "palotauko", False)' in lahde   # ehto on yhä sama siellä


def test_k1_uudelleenkaynnistyksen_jalkeen_ei_sammuteta_palon_aikana_eika_sen_jalkeen():
    # hälytys on päällä käynnistyessä: laitteeseen ei kosketa ennen kuin se loppuu, eikä sen jälkeenkään sammuteta
    def loppuu(h, n):
        if n == 6:
            h.data["klevra_paloturva"].p.aktiivinen = False
    h, l = Hass({"light.olo": Tila("on")}), Levy({**_m("light.olo", False), "jatetty": ["on"]})
    h.data["klevra_paloturva"].p.aktiivinen = True
    H._varasto = lambda _h: l
    n = {"unia": 0}

    async def nuku(s):
        n["unia"] += 1
        loppuu(h, n["unia"])
        assert n["unia"] < 500
    assert asyncio.run(H.palauta_kesken(h, odota=nuku)) is True
    assert h.kutsut == [] and h.tilat["light.olo"].state == "on" and l.poistettu and n["unia"] >= 6
    # merkintä, johon hälytys kirjattiin ennen uudelleenkäynnistystä: hälytys on jo ohi, silti ei sammuteta
    ok, h, l = _palauta({"light.olo": Tila("on")}, {**_m("light.olo", False), "jatetty": ["on"], "palo": True})
    assert ok is True and h.kutsut == [] and l.poistettu
    # ilman hälytystä sama merkintä sammuttaa laitteen kuten ennenkin
    ok, h, l = _palauta({"light.olo": Tila("on")}, {**_m("light.olo", False), "jatetty": ["on"]})
    assert h.kutsut == [("homeassistant", "turn_off", "light.olo", True)]
    # paloturvaa ei ole ladattu: ei kosketa (merkintä vanhenee aikanaan)
    h, l = Hass({"light.olo": Tila("on")}), Levy({**_m("light.olo", False, ika=K.MERKINTA_MAX_S - 1), "jatetty": ["on"]})
    h.data.pop("klevra_paloturva")
    H._varasto = lambda _h: l
    k = {"n": 0}

    async def nuku2(s):
        k["n"] += 1
        if k["n"] == 3:
            l.data = None                     # testi ei odota puolta tuntia: merkintä vanhenee seuraavalla kierroksella
            raise asyncio.CancelledError()
    try:
        asyncio.run(H.palauta_kesken(h, odota=nuku2))
    except BaseException:  # noqa: BLE001
        pass
    assert h.kutsut == []


def test_k2_2_kaynnistyksessa_valo_sytytetaan_halytyksessa_mutta_kytkinta_ei():
    def aja(eid):
        h, l = Hass({eid: Tila("off")}), Levy({**_m(eid, True), "jatetty": ["off"]})     # alkutila PÄÄLLÄ, koe jätti pois
        h.data["klevra_paloturva"].p.aktiivinen = True
        H._varasto = lambda _h: l
        n = {"unia": 0, "kutsuja_halytyksessa": None}

        async def nuku(s):
            n["unia"] += 1
            if n["unia"] == 8:
                n["kutsuja_halytyksessa"] = len(h.kutsut)
                h.data["klevra_paloturva"].p.aktiivinen = False
            assert n["unia"] < 500
        asyncio.run(H.palauta_kesken(h, odota=nuku))
        return h, l, n
    h, l, n = aja("light.olo")
    assert h.kutsut == [("homeassistant", "turn_on", "light.olo", True)] and n["kutsuja_halytyksessa"] is None and l.poistettu     # valo syttyi heti, hälytyksen aikana
    h, l, n = aja("switch.kahvi")
    assert n["kutsuja_halytyksessa"] == 0 and h.kutsut == [] and l.poistettu           # kytkintä ei kytketä hälytyksen aikana eikä sen jälkeen (K2-A)
    assert len(h.ilmoitukset) == 1 and "ei palauttanut" in h.ilmoitukset[0]["message"] and h.tilat["switch.kahvi"].state == "off"


def test_k2a_koti_tarkistaa_itse_suojatut_ja_ohjatut():
    h = Hass({**VAIHEET, "switch.kahvi": Tila("off", friendly_name="Kahvinkeitin"), "light.olo": Tila("off", friendly_name="Olohuone")})
    p = {**PYYNTO, "aika": _time.time()}
    assert H.muu_ohjaaja(h, "switch.kahvi") is None and H.tarkista(h, p)[0] is None
    # käyttäjän suojaama laite
    h.data["klevra_suojatut"].kielletyt.add("switch.kahvi")
    assert H.muu_ohjaaja(h, "switch.kahvi") == "suojattu" and H.tarkista(h, p) == ("laite_kielletty", {"esto": "ohjauksessa", "ohjaaja": "suojattu"}) and H.muu_ohjaaja(h, "light.olo") is None
    h.data["klevra_suojatut"].kielletyt.clear()
    # kuormanhallinta, laturin älylataus ja huonelämmitys
    ns = types.SimpleNamespace
    h.data["klevra_kuorma"] = ns(k=ns(talteen=lambda: {"sensor.virta": {"kytkin": "switch.kahvi"}}))
    assert H.muu_ohjaaja(h, "switch.kahvi") == "kuormanhallinta" and H.tarkista(h, p)[1] == {"esto": "ohjauksessa", "ohjaaja": "kuormanhallinta"}
    h.data["klevra_kuorma"] = ns(k=ns(talteen=lambda: {}))
    h.data["klevra_lataus"] = ns(a=ns(talteen=lambda: {"x": {"releet": ["switch.kahvi"]}}))
    assert H.muu_ohjaaja(h, "switch.kahvi") == "alylataus"
    h.data["klevra_lataus"] = ns(a=ns(talteen=lambda: {}))
    h.data["klevra_huonelammitys"] = ns(d={"asetukset": {"Olohuone": {"rele": "switch.kahvi"}}, "anturit": {}, "huoneet": ["Olohuone"]})
    assert H.muu_ohjaaja(h, "switch.kahvi") == "huonelammitys" and H.muu_ohjaaja(h, "light.olo") is None
    h.data["klevra_huonelammitys"] = ns(d={"asetukset": {}, "anturit": {}, "huoneet": []})
    assert H.muu_ohjaaja(h, "switch.kahvi") is None
    # 🔴 jos jotakin ei voi lukea, koetta ei tehdä
    for avain, _kentta in H.PAKOLLISET:
        talteen = h.data.pop(avain)
        assert H.muu_ohjaaja(h, "switch.kahvi") == "tarkistus_epaonnistui" and H.tarkista(h, p) == ("laite_kielletty", {"esto": "ohjauksessa", "ohjaaja": "tarkistus_epaonnistui"}), avain
        h.data[avain] = talteen
    assert [a for a, _ in H.PAKOLLISET] == ["klevra_suojatut", "klevra_kuorma", "klevra_lataus", "klevra_huonelammitys"]
    h.data["klevra_kuorma"] = ns(k=None)
    assert H.muu_ohjaaja(h, "switch.kahvi") == "tarkistus_epaonnistui"
    h.data["klevra_kuorma"] = ns(k=ns(talteen=lambda: (_ for _ in ()).throw(RuntimeError("x"))))
    assert H.muu_ohjaaja(h, "switch.kahvi") == "tarkistus_epaonnistui"
    h.data["klevra_kuorma"] = ns(k=ns(talteen=lambda: {}))
    h.data["klevra_suojatut"].estetty = lambda *a: (_ for _ in ()).throw(RuntimeError("x"))
    assert H.muu_ohjaaja(h, "switch.kahvi") == "tarkistus_epaonnistui"


def test_k2a_kytkenta_kulkee_suojattujen_kautta():
    S = sys.modules["klevra_vk.suojatut"]
    h = Hass({"switch.kahvi": Tila("off"), "light.olo": Tila("off")})
    asyncio.run(H._aseta(h, "light.olo", True))
    assert h.kutsut == [("homeassistant", "turn_on", "light.olo", True)]
    su = h.data["klevra_suojatut"]                       # käyttäjä on suojannut laitteen: oikea suojatut.kutsu ei päästä kytkentää läpi
    su.laitteet, su.kielletyt = {"switch.kahvi": S.KODINKONE}, {"switch.kahvi"}
    for paalle in (False, True):
        try:
            asyncio.run(H._aseta(h, "switch.kahvi", paalle))
            raise AssertionError("suojattu laite kytkettiin")
        except S.SuojattuVirhe:
            pass
    asyncio.run(H._aseta(h, "light.olo", False))         # muu laite kytkeytyy yhä
    assert h.kutsut == [("homeassistant", "turn_on", "light.olo", True), ("homeassistant", "turn_off", "light.olo", True)]
    lahde = (JUURI / "vaihekoe_ha.py").read_text(encoding="utf-8")
    assert 'async_call("homeassistant"' not in lahde and "suojattu_kutsu(hass, \"homeassistant\"" in lahde      # ei suoraa palvelukutsua laitteelle


def test_tila_ja_keskeytys():
    h = Hass({})
    assert H.tila(h, 7) is None and H.keskeyta(h, 7) is None
    h.data[H.AVAIN] = {"nykyinen": {"koe_id": 7, "tila": "kaynnissa", "kerta": 2, "salainen": "x"}}
    assert H.tila(h, 7)["kerta"] == 2 and "salainen" not in H.tila(h, 7) and H.tila(h, 8) is None
    assert H.keskeyta(h, 8) is None and H.keskeyta(h, 7)["tila"] == "kaynnissa" and h.data[H.AVAIN]["nykyinen"]["keskeyta"] is True


def _palauta(tilat, levy, hairio=None):
    h, l = Hass(tilat), Levy(levy)
    H._varasto = lambda _h: l
    n = {"unia": 0}

    async def nuku(s):
        n["unia"] += 1
        if hairio:
            hairio(h, n["unia"])
        if n["unia"] > 500:
            raise AssertionError("palautus ei pääty")
    return asyncio.run(H.palauta_kesken(h, odota=nuku)), h, l


def _m(eid, paalla, ika=0.0):
    return {"entiteetti": eid, "paalla": paalla, "aika": _time.time() - ika}


def test_kesken_jaanyt_koe_palautetaan_kaynnistyksessa():
    ok, h, l = _palauta({"switch.kahvi": Tila("on")}, _m("switch.kahvi", False))
    assert ok is True and h.kutsut == [("homeassistant", "turn_off", "switch.kahvi", True)] and l.poistettu and h.ilmoitukset == []
    ok, h, l = _palauta({"light.olo": Tila("off")}, _m("light.olo", True))
    assert ok is True and h.kutsut == [("homeassistant", "turn_on", "light.olo", True)]
    ok, h, l = _palauta({"switch.kahvi": Tila("off")}, _m("switch.kahvi", False))
    assert ok is True and h.kutsut == [] and l.poistettu   # laite on jo alkutilassaan: ei kytkentää, merkintä pois
    assert h.data[H.AVAIN]["palautus"] is False


def test_kaynnistyksessa_ei_palauteta_jos_kayttaja_on_kytkenyt_laitteen():
    ok, h, l = _palauta({"switch.kahvi": Tila("on")}, {**_m("switch.kahvi", False), "jatetty": ["off"]})
    assert ok is True and h.kutsut == [] and h.tilat["switch.kahvi"].state == "on" and l.poistettu and h.ilmoitukset == []
    ok, h, l = _palauta({"switch.kahvi": Tila("on")}, {**_m("switch.kahvi", False), "jatetty": ["on"]})
    assert h.kutsut == [("homeassistant", "turn_off", "switch.kahvi", True)]


def test_palautus_odottaa_laitetta_kaynnistyksen_jalkeen():
    def herää(h, n):
        if n == 5:
            h.tilat["switch.kahvi"].state = "on"      # laite ilmestyy vasta hetken päästä käynnistyksestä
    ok, h, l = _palauta({"switch.kahvi": Tila("unavailable")}, _m("switch.kahvi", False), herää)
    assert ok is True and h.kutsut == [("homeassistant", "turn_off", "switch.kahvi", True)] and l.poistettu


def test_vanha_merkinta_kaynnistyksessa_ei_kytke_vaan_ilmoittaa():
    ok, h, l = _palauta({"switch.kahvi": Tila("on", friendly_name="Kahvinkeitin")}, _m("switch.kahvi", False, ika=K.MERKINTA_MAX_S + 5))
    assert ok is False and h.kutsut == [] and l.poistettu and len(h.ilmoitukset) == 1
    assert "Kahvinkeitin" in h.ilmoitukset[0]["message"] and h.ilmoitukset[0]["title"] == "Klevra Home"
    ok, h, l = _palauta({"switch.kahvi": Tila("on")}, {"entiteetti": "switch.kahvi", "paalla": False})   # merkintä ilman aikaa: ei luoteta
    assert ok is False and h.kutsut == [] and l.poistettu


def test_palautus_ei_tee_mitaan_ilman_merkintaa_eika_koske_kiellettyyn_laitteeseen():
    assert _palauta({"switch.kahvi": Tila("on")}, None)[0] is False
    ok, h, l = _palauta({"switch.pakastin": Tila("on")}, _m("switch.pakastin", False))
    assert ok is False and h.kutsut == [] and l.poistettu
    ok, h, l = _palauta({"climate.x": Tila("heat")}, _m("climate.x", False))
    assert ok is False and h.kutsut == [] and l.poistettu
