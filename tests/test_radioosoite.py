"""📡 Radion osoite pysyy, vaikka IP vaihtuu (radioosoite.py). [Niko 16.12.2026: «löytää jatkossa ilman IP-osoitetta»]

Skenaariot: IP vaihtui → korjattu samaan laitteeseen (mDNS-nimeen, jos varmistettu), eri laite → ei kosketa, mDNS puuttuu →
uusi IP, ennaltaehkäisevä vaihto nimeen, USB ohitetaan, tunnistamaton laite ei arvata, uusi kohde ei vastaa → ei muutosta.
"""
import asyncio
import sys
import types

from test_silta import _lataa


def _moduuli(nimi, **attr):
    m = sys.modules.get(nimi) or types.ModuleType(nimi)
    for k, v in attr.items():
        setattr(m, k, v)
    sys.modules[nimi] = m
    return m


class Varasto:
    levy = {}

    def __init__(self, _h, _v, avain):
        self.avain = avain

    async def async_load(self):
        return Varasto.levy.get(self.avain)

    async def async_save(self, d):
        Varasto.levy[self.avain] = d


_moduuli("homeassistant")
_moduuli("homeassistant.helpers")
_moduuli("homeassistant.helpers.storage", Store=Varasto)

R = _lataa("radioosoite")

MRW = {"unique_id": "aa:bb:cc:01", "nimi": "SLZB-MRW10U", "host": "192.168.32.150", "mdns": ["slzb-mrw10u.local"]}
TOINEN = {"unique_id": "aa:bb:cc:99", "nimi": "SLZB-06 (naapurin)", "host": "192.168.32.148", "mdns": ["slzb-06.local"]}
ZHA = {"lahde": "zha", "polku": "socket://192.168.32.148:7638"}
ZW = {"lahde": "zwave", "polku": "tcp://192.168.32.148:6638"}


# ── Suunnittelu (puhdas) ────────────────────────────────────────────────────

def test_ip_vaihtui_korjataan_saman_laitteen_mdns_nimeen():
    muisti = {"zha": "aa:bb:cc:01", "zwave": "aa:bb:cc:01"}
    ratk = {"slzb-mrw10u.local": "192.168.32.150"}
    koeta = R.kohteet_koettavaksi([ZHA, ZW], [MRW], muisti, ratk, {"zha": False, "zwave": False})
    assert koeta == {("192.168.32.150", 7638), ("192.168.32.150", 6638)}
    m, uusi_muisti, rivit = R.suunnittele([ZHA, ZW], [MRW], muisti, ratk, {"zha": False, "zwave": False}, koeta)
    assert [x["uusi"] for x in m] == ["socket://slzb-mrw10u.local:7638", "tcp://slzb-mrw10u.local:6638"]
    assert all(x["syy"] == "ip_vaihtui" and x["unique_id"] == "aa:bb:cc:01" for x in m)
    assert uusi_muisti == muisti and [r["tila"] for r in rivit] == ["korjattu", "korjattu"]


def test_mdns_puuttuu_korjataan_uuteen_ipeen():
    laite = {**MRW, "mdns": ["slzb-mrw10u.local"]}
    m, _mu, _r = R.suunnittele([ZHA], [laite], {"zha": "aa:bb:cc:01"}, {}, {"zha": False}, {("192.168.32.150", 7638)})
    assert m[0]["uusi"] == "socket://192.168.32.150:7638"


def test_eri_laite_vanhassa_ipssa_ei_kosketa():
    # Vanhaan IP:hen on tullut TOINEN laite: polku tunnistuu sen laitteeksi, ei muistin laitteeksi → ei vaihtoa toiseen.
    muisti = {"zha": "aa:bb:cc:01"}
    m, uusi_muisti, rivit = R.suunnittele([ZHA], [MRW, TOINEN], muisti, {}, {"zha": False}, {("192.168.32.150", 7638)})
    assert m == [] and rivit[0]["unique_id"] == "aa:bb:cc:99"
    # 🔴 Rikkinäisestä polusta ei opita: muuten muisti siirtyisi vieraaseen laitteeseen ja veisi radion myöhemmin sen perässä.
    assert uusi_muisti["zha"] == "aa:bb:cc:01" and rivit[0]["tila"] == "vaara_laite"


def test_tunnistamaton_ei_arvata():
    m, _mu, rivit = R.suunnittele([ZHA], [MRW], {}, {}, {"zha": False}, {("192.168.32.150", 7638)})
    assert m == [] and rivit[0]["tila"] == "tunnistamaton"


def test_uusi_kohde_ei_vastaa_ei_muutosta():
    m, _mu, rivit = R.suunnittele([ZHA], [MRW], {"zha": "aa:bb:cc:01"}, {}, {"zha": False}, set())
    assert m == [] and rivit[0]["tila"] == "ei_vastaa"


def test_ennaltaehkaisy_vaihtaa_toimivan_ipn_nimeen_ja_oppii_laitteen():
    laite = {**MRW, "host": "192.168.32.148"}
    ratk = {"slzb-mrw10u.local": "192.168.32.148"}
    m0, muisti, rivit = R.suunnittele([ZHA], [laite], {}, ratk, {"zha": True}, set())
    assert m0 == [] and rivit[0]["tila"] == "ip_toimii" and rivit[0]["nimi"] == "slzb-mrw10u.local"
    assert muisti == {"zha": "aa:bb:cc:01"}                # opittu, kun IP vielä toimii
    m, _mu, _r = R.suunnittele([ZHA], [laite], {}, ratk, {"zha": True}, set(), ennaltaehkaisy=True)
    assert m[0]["uusi"] == "socket://slzb-mrw10u.local:7638" and m[0]["syy"] == "nimeen"


def test_nimi_vain_kun_se_ratkeaa_samaan_laitteeseen():
    laite = {**MRW, "host": "192.168.32.148"}
    m, _mu, rivit = R.suunnittele([ZHA], [laite], {}, {"slzb-mrw10u.local": "192.168.32.77"}, {"zha": True}, set(), True)
    assert m == [] and rivit[0]["nimi"] is None


def test_usb_ja_jo_nimetty_ohitetaan():
    polut = [{"lahde": "zha", "polku": "/dev/serial/by-id/usb-SMLIGHT-if00"}, {"lahde": "zwave", "polku": "tcp://slzb-mrw10u.local:6638"}]
    m, _mu, rivit = R.suunnittele(polut, [MRW], {}, {"slzb-mrw10u.local": "192.168.32.150"}, {"zwave": True}, set(), True)
    assert m == [] and [r["tila"] for r in rivit] == ["nimi"]


def test_nimiehdokkaat_ja_parempi_host():
    assert R.nimi_ehdokkaat("http://slzb-mrw10u.local/", "SLZB-MRW10U", "192.168.1.4", "", "SLZB MRW10U") == ["slzb-mrw10u.local"]
    laite = {**MRW, "host": "192.168.32.148"}
    assert R.parempi_host("192.168.32.148", [laite], {"slzb-mrw10u.local": "192.168.32.148"}) == "slzb-mrw10u.local"
    assert R.parempi_host("192.168.32.148", [laite], {}) == "192.168.32.148"
    assert R.parempi_host("192.168.32.9", [laite], {"slzb-mrw10u.local": "192.168.32.148"}) == "192.168.32.9"


# ── HA-kerros valemerkinnöillä ───────────────────────────────────────────────

class Merkinta:
    def __init__(self, domain, data, unique_id=None, tila="loaded", title=""):
        self.domain, self.data, self.unique_id, self.title = domain, data, unique_id, title
        self.entry_id = domain + "1"
        self.state = types.SimpleNamespace(value=tila)


class Hass:
    def __init__(self, merkinnat):
        self.m = merkinnat
        self.paivitykset, self.lataukset, self.tapahtumat = [], [], []
        self.config_entries = self
        self.bus = types.SimpleNamespace(async_fire=lambda t, d=None: self.tapahtumat.append((t, d)))

    def async_entries(self, domain=None):
        return [e for e in self.m if domain is None or e.domain == domain]

    def async_update_entry(self, e, data):
        e.data = data
        self.paivitykset.append((e.domain, data))

    async def async_reload(self, eid):
        self.lataukset.append(eid)


def _ha(zha_tila, smlight_host):
    zha = Merkinta("zha", {"device": {"path": "socket://192.168.32.148:7638", "baudrate": 115200}}, tila=zha_tila)
    sm = Merkinta("smlight", {"host": smlight_host}, unique_id="aa:bb:cc:01", title="SLZB-MRW10U")
    hass = Hass([zha, sm])
    r = R.RadioOsoite(hass)
    r._laitteet = lambda: [{"unique_id": "aa:bb:cc:01", "nimi": "SLZB-MRW10U", "host": sm.data["host"], "mdns": ["slzb-mrw10u.local"]}]
    return hass, r, zha, sm


def test_ha_kerros_oppii_ja_korjaa_ip_vaihdon():
    Varasto.levy = {}
    hass, r, zha, sm = _ha("loaded", "192.168.32.148")

    async def ratk(nimet):
        return {"slzb-mrw10u.local": sm.data["host"]}
    r._ratkaise = ratk
    koetut = []

    async def vastaa(host, portti, aika=2.5):
        koetut.append((host, portti))
        return host == "192.168.32.150"
    r._vastaa = vastaa
    asyncio.run(r.tarkista(korjaa=True))
    assert hass.paivitykset == [] and r.muisti == {"zha": "aa:bb:cc:01"} and koetut == []   # toimivaa sokettia ei koeta
    # Reititin antoi uuden IP:n: ZHA ei saa yhteyttä, HA päivitti SMLIGHT-merkinnän zeroconf-löydöstä.
    zha.state.value = "setup_retry"
    sm.data["host"] = "192.168.32.150"
    tulos = asyncio.run(r.tarkista(korjaa=True))
    assert zha.data["device"]["path"] == "socket://slzb-mrw10u.local:7638" and zha.data["device"]["baudrate"] == 115200
    assert hass.lataukset == ["zha1"] and tulos["muutokset"][0]["ok"] and hass.tapahtumat[0][0] == "klevra_radio_osoite"
    assert koetut == [("192.168.32.150", 7638)]


def test_ha_kerros_luku_ei_muuta_mitaan():
    Varasto.levy = {}
    hass, r, zha, sm = _ha("setup_retry", "192.168.32.150")
    r.muisti, r.muistipolut = {"zha": "aa:bb:cc:01"}, {"zha": "socket://192.168.32.148:7638"}

    async def ratk(nimet):
        return {}
    r._ratkaise = ratk

    async def vastaa(*a, **k):
        raise AssertionError("lukutoiminto ei koe portteja")
    r._vastaa = vastaa
    tulos = asyncio.run(r.tarkista(korjaa=False))
    assert hass.paivitykset == [] and tulos["muutokset"] == [] and tulos["rivit"][0]["tila"] == "ei_vastaa"


def test_toimivaa_polkua_ei_koeta_vaikka_laitteen_osoite_eroaa():
    # ZHA on yhä yhteydessä vanhaan IP:hen, vaikka SMLIGHT-merkintä kertoo jo uuden: soketti palvelee yhtä asiakasta.
    assert R.kohteet_koettavaksi([ZHA], [MRW], {"zha": "aa:bb:cc:01"}, {}, {"zha": True}) == set()
    assert R.kohteet_koettavaksi([ZHA], [MRW], {"zha": "aa:bb:cc:01"}, {}, {"zha": False}) == {("192.168.32.150", 7638)}


# ── 🔴 Kaksi samannimistä SLZB-MRW10U:ta samassa verkossa (23.12.2026) ──────────────────────────────────────
NIMI = "slzb-mrw10u.local"
VANHA = {"unique_id": "aa:bb:cc:00:00:01", "nimi": "vanha", "host": "10.0.0.5", "mdns": [NIMI]}
UUSI = {"unique_id": "aa:bb:cc:00:00:02", "nimi": "uusi", "host": "10.0.0.6", "mdns": [NIMI]}
M = {"zha": VANHA["unique_id"], "zwave": VANHA["unique_id"]}
MACIT = {"10.0.0.5": "AA:BB:CC:00:00:01", "10.0.0.6": "aabbcc000002"}
NIMELLA = [{"lahde": "zha", "polku": "socket://%s:7638" % NIMI}, {"lahde": "zwave", "polku": "tcp://%s:6638" % NIMI}]
IPLLA = [{"lahde": "zha", "polku": "socket://10.0.0.5:7638"}, {"lahde": "zwave", "polku": "tcp://10.0.0.5:6638"}]
RIKKI, OK = {"zha": False, "zwave": False}, {"zha": True, "zwave": True}


def _aja(polut, laitteet, ratk, toimii, macit=MACIT, muisti=M, polkumuisti=None, ennalta=False):
    k = {"macit": macit, "muistipolut": polkumuisti}
    koeta = R.kohteet_koettavaksi(polut, laitteet, muisti, ratk, toimii, **k)
    return R.suunnittele(polut, laitteet, muisti, ratk, toimii, koeta, ennaltaehkaisy=ennalta, **k)


def test_nimi_ratkeaa_uuteen_laitteeseen_korjataan_vanhan_ipeen():
    for jarjestys in ([VANHA, UUSI], [UUSI, VANHA]):
        m, muisti, rivit = _aja(NIMELLA, jarjestys, {NIMI: "10.0.0.6"}, RIKKI)
        assert [x["uusi"] for x in m] == ["socket://10.0.0.5:7638", "tcp://10.0.0.5:6638"] and {x["syy"] for x in m} == {"vaara_laite"}
        assert muisti == M


def test_nimi_uuteen_laitteeseen_verkko_yha_toimii_ei_muutosta_eika_opita():
    m, muisti, rivit = _aja(NIMELLA, [UUSI, VANHA], {NIMI: "10.0.0.6"}, OK, ennalta=True)
    assert m == [] and muisti == M and all(x["tila"] == "vaara_laite" and x["nimi_monella"] for x in rivit)


def test_ilman_mac_todistetta_ei_siirreta():
    for macit in ({}, {"10.0.0.6": "aabbcc000002"}, {**MACIT, "10.0.0.5": "aabbcc000009"}):
        assert _aja(NIMELLA, [VANHA, UUSI], {NIMI: "10.0.0.6"}, RIKKI, macit=macit)[0] == []


def test_yhteista_nimea_ei_kayteta_polkuna():
    # Nimi ratkeaa juuri nyt oikein, mutta se on kahdella laitteella: IP jää, ja IP:n vaihtuessa mennään uuteen IP:hen.
    assert _aja(IPLLA, [VANHA, UUSI], {NIMI: "10.0.0.5"}, OK, ennalta=True)[0] == []
    assert R.parempi_host("10.0.0.5", [VANHA, UUSI], {NIMI: "10.0.0.5"}, MACIT) == "10.0.0.5"
    siirtynyt = {**VANHA, "host": "10.0.0.7"}
    m, _mu, _r = _aja(IPLLA, [siirtynyt, UUSI], {NIMI: "10.0.0.7"}, RIKKI, macit={"10.0.0.7": VANHA["unique_id"], "10.0.0.6": UUSI["unique_id"]})
    assert [x["uusi"] for x in m] == ["socket://10.0.0.7:7638", "tcp://10.0.0.7:6638"]


def test_nimen_takana_tuntematon_mac_ei_kelpaa():
    # Toista laitetta ei ole vielä HA:ssa: laitteen oma MAC paljastaa sen.
    assert R.parempi_host("10.0.0.5", [VANHA], {NIMI: "10.0.0.5"}, {"10.0.0.5": "aabbcc000002"}) == "10.0.0.5"
    assert R.parempi_host("10.0.0.5", [VANHA], {NIMI: "10.0.0.5"}, MACIT) == NIMI


def test_uusi_laite_sai_vanhan_ipn_eika_muisti_siirry():
    v, u = {**VANHA, "host": "10.0.0.7"}, {**UUSI, "host": "10.0.0.5"}
    m, muisti, _r = _aja(IPLLA, [v, u], {}, RIKKI, macit={"10.0.0.5": u["unique_id"]})       # vanha ei vastaa
    assert m == [] and muisti == M
    # Uusi laite siirtyy pois: radio ei seuraa sitä vaan menee vanhan laitteen osoitteeseen.
    m, muisti, _r = _aja(IPLLA, [v, {**UUSI, "host": "10.0.0.8"}], {}, RIKKI, macit={"10.0.0.7": v["unique_id"], "10.0.0.8": u["unique_id"]}, muisti=muisti)
    assert [x["uusi"] for x in m] == ["socket://10.0.0.7:7638", "tcp://10.0.0.7:6638"]


def test_kayttajan_vaihtamaa_radiota_ei_palauteta():
    # ZHA siirrettiin uuteen laitteeseen (polku muuttui): vanhan polun muisti ei koske sitä.
    polut = [{"lahde": "zha", "polku": "socket://10.0.0.6:7638"}]
    pm = {"zha": "socket://10.0.0.5:7638"}
    m, muisti, _r = _aja(polut, [VANHA, UUSI], {}, RIKKI, polkumuisti=pm)
    assert m == [] and muisti["zha"] == VANHA["unique_id"]
    assert _aja(polut, [VANHA, UUSI], {}, OK, polkumuisti=pm)[1]["zha"] == UUSI["unique_id"]


def test_ha_kerros_loyto_tekee_nimesta_epaselvan_ja_kaytossa_kertoo_molemmat():
    Varasto.levy = {}
    sm = Merkinta("smlight", {"host": "10.0.0.5"}, unique_id=VANHA["unique_id"], title="SLZB-MRW10U")
    zha = Merkinta("zha", {"device": {"path": NIMELLA[0]["polku"]}})
    hass = Hass([zha, sm])
    hass.flow = types.SimpleNamespace(_progress={"f": types.SimpleNamespace(handler="smlight", unique_id=UUSI["unique_id"], _host="10.0.0.6", _device_name="SLZB-MRW10U")})
    r = R.RadioOsoite(hass)
    aito = r._laitteet
    r._laitteet = lambda: [{**l, "mdns": l["mdns"] or [NIMI]} for l in aito()]
    osoite = ["10.0.0.6"]

    async def osoitteet(nimet):
        return {n: list(osoite) for n in nimet}

    async def macit(_o):
        return dict(MACIT)

    async def vastaa(*a, **k):
        return True
    async def soketit(_ip):
        return {7638: 5}
    r._osoitteet, r._macit, r._vastaa, r._soketit = osoitteet, macit, vastaa, soketit
    assert asyncio.run(r.kaytossa(NIMELLA[0]["polku"])) == {NIMI, "10.0.0.5", "10.0.0.6"}      # ei muistia: kumpaakaan ei koeta
    osoite[:] = ["10.0.0.5"]
    asyncio.run(r.tarkista(korjaa=True))
    assert r.muisti == {"zha": VANHA["unique_id"]} and Varasto.levy["klevra.radioosoite"]["polut"] == {"zha": NIMELLA[0]["polku"]}
    osoite[:] = ["10.0.0.6"]
    assert "10.0.0.5" in asyncio.run(r.kaytossa(NIMELLA[0]["polku"]))                         # nimi hyppäsi: oikea radio pysyy varattuna
    zha.state.value = "setup_retry"
    asyncio.run(r.tarkista(korjaa=True))
    assert zha.data["device"]["path"] == "socket://10.0.0.5:7638" and r.muistipolut == {"zha": "socket://10.0.0.5:7638"}


def test_nimi_kahteen_osoitteeseen_ei_ratkea():
    r = R.RadioOsoite(Hass([]))

    async def osoitteet(nimet):
        return {NIMI: ["10.0.0.5", "10.0.0.6"]}
    r._osoitteet = osoitteet
    assert asyncio.run(r._ratkaise([NIMI])) == {}


def test_sama_ip_uudelle_radiolle_hyvaksytaan_vasta_tunnin_paasta():
    r, muisti = R.RadioOsoite(Hass([])), dict(M)
    rivi = lambda: [{"lahde": "zha", "polku": "socket://10.0.0.5:7638", "tila": "vaara_laite", "toimii": True, "ip": True, "unique_id": UUSI["unique_id"], "varma": False}]
    r._hyvaksy_vaihtunut(rivi(), muisti)
    r._hyvaksy_vaihtunut(rivi(), muisti)
    assert muisti == M
    k = r._vaihtunut["zha"]
    r._vaihtunut["zha"] = (*k[:2], k[2] - 3001)
    x = rivi()
    r._hyvaksy_vaihtunut(x, muisti)
    assert muisti["zha"] == UUSI["unique_id"] and x[0]["varma"]


# ── Kodin tapaus 23.12.2026: vanha slzb-mrw10u.local (Zigbee + Z-Wave), uusi slzb-thread.local (radio 2: Thread, 7638, 460800) ──
def _koti(muisti=True):
    Varasto.levy = {}
    sm = Merkinta("smlight", {"host": "10.0.0.5"}, unique_id=VANHA["unique_id"], title="SLZB-MRW10U")
    hass = Hass([Merkinta("zha", {"device": {"path": NIMELLA[0]["polku"]}}), Merkinta("zwave_js", {"socket_path": NIMELLA[1]["polku"]}), sm])
    r = R.RadioOsoite(hass)
    r._laitteet = lambda: [{**VANHA, "host": sm.data["host"]}] if sm.data["host"] else []
    r.osoitteet = {NIMI: ["10.0.0.5"], "slzb-thread.local": ["10.0.0.6"]}
    r.macit = {k: R.mac_avain(v) for k, v in MACIT.items()}

    async def osoitteet(nimet):
        return {n: r.osoitteet[n] for n in nimet if r.osoitteet.get(n)}

    async def macit(o):
        return {k: v for k, v in r.macit.items() if k in o}

    async def vastaa(*_a, **_k):
        return True
    r._osoitteet, r._macit, r._vastaa = osoitteet, macit, vastaa
    if muisti:
        r.muisti, r.muistipolut = dict(M), {p["lahde"]: p["polku"] for p in NIMELLA}
    return hass, r, sm


def test_koti_uusi_laite_vapaa_ja_vanha_varattu():
    _h, r, _sm = _koti()
    v = asyncio.run(r.kaytossa(NIMELLA[0]["polku"], ["10.0.0.5", "10.0.0.6"]))
    assert "10.0.0.5" in v and "10.0.0.6" not in v
    m = asyncio.run(r.tarkista(korjaa=True, ennaltaehkaisy=True))
    assert m["muutokset"] == [] and [x["tila"] for x in m["rivit"]] == ["nimi", "nimi"] and not any("nimi_monella" in x for x in m["rivit"])


def test_nimi_ei_ratkea_vanha_silti_varattu():
    _h, r, sm = _koti()
    r.osoitteet = {}
    assert "10.0.0.5" in asyncio.run(r.kaytossa(NIMELLA[0]["polku"], ["10.0.0.5", "10.0.0.6"]))      # merkinnän osoite
    sm.data["host"] = None
    v = asyncio.run(r.kaytossa(NIMELLA[0]["polku"], ["10.0.0.5", "10.0.0.6"]))
    assert "10.0.0.5" in v and "10.0.0.6" not in v                                                   # laitteen oma MAC
    r.macit = {}
    assert {"10.0.0.5", "10.0.0.6"} <= asyncio.run(r.kaytossa(NIMELLA[0]["polku"], ["10.0.0.5", "10.0.0.6"]))   # 🔴 epäselvä: ei kosketa


def _otbr(nd, tila="started", **lisat):
    kirjaus = []

    async def tiedot(_s):
        return {"options": {"device": "/dev/ttyS3", "network_device": nd, "baudrate": "460800", "nat64": True}, "state": tila}

    async def aseta(_s, o):
        kirjaus.append(("asetukset", o["options"]))

    async def uudelleen(_s):
        kirjaus.append("uudelleen")

    async def kaynnista(_s):
        kirjaus.append("kaynnista")
    return types.SimpleNamespace(addons=types.SimpleNamespace(addon_info=tiedot, set_addon_options=aseta, restart_addon=uudelleen, start_addon=kaynnista)), kirjaus


def _mallit(monkeypatch):
    mm = types.ModuleType("aiohasupervisor.models")
    mm.AddonsOptions = lambda *, config: {"options": config}               # kentän nimi kuten aidossa kirjastossa
    monkeypatch.setitem(sys.modules, "aiohasupervisor", types.ModuleType("aiohasupervisor"))
    monkeypatch.setitem(sys.modules, "aiohasupervisor.models", mm)


def test_otbr_seuraa_samaa_laitetta_uuteen_ipeen(monkeypatch):
    _mallit(monkeypatch)
    _h, r, _sm = _koti()
    asyncio.run(r.muista_otbr("10.0.0.6:7638", "slzb-thread.local"))
    c, k = _otbr("10.0.0.6:7638")
    assert asyncio.run(r.korjaa_otbr(c)) == {"tila": "ok"} and k == []
    r.osoitteet["slzb-thread.local"], r.macit = ["10.0.0.9"], {"10.0.0.5": "aabbcc000001", "10.0.0.9": "aabbcc000002"}
    assert asyncio.run(r.korjaa_otbr(c))["uusi"] == "10.0.0.9:7638"
    assert k == [("asetukset", {"device": "/dev/ttyS3", "network_device": "10.0.0.9:7638", "baudrate": "460800", "nat64": True}), "uudelleen"]
    assert Varasto.levy["klevra.radioosoite"]["otbr"]["polku"] == "10.0.0.9:7638"


def test_otbr_ei_siirry_vaaraan_eika_kaytossa_olevaan_laitteeseen(monkeypatch):
    _mallit(monkeypatch)
    for macit in ({}, {"10.0.0.9": "aabbcc000009"}):                       # ei todistetta tai väärä laite
        _h, r, _sm = _koti()
        asyncio.run(r.muista_otbr("10.0.0.6:7638", "slzb-thread.local"))
        r.osoitteet["slzb-thread.local"], r.macit = ["10.0.0.9"], macit
        c, k = _otbr("10.0.0.6:7638")
        assert asyncio.run(r.korjaa_otbr(c)) == {"tila": "ei_loydy"} and k == []
    # OTBR osoittaa Zigbeen laitteeseen: sitä ei opita Thread-radioksi.
    _h, r, _sm = _koti()
    c, k = _otbr("10.0.0.5:7638")
    assert asyncio.run(r.korjaa_otbr(c)) is None                          # ei OTBR:ää eikä muistia: Supervisoria ei kysytä
    r.otbr = {"polku": "vanha", "mac": "x"}
    assert asyncio.run(r.korjaa_otbr(c)) == {"tila": "tunnistamaton"} and r.otbr["polku"] == "vanha" and k == []


def test_otbr_pysaytettya_ei_kaynnisteta(monkeypatch):
    _mallit(monkeypatch)
    for tila, odotus in (("stopped", []), ("error", ["kaynnista"])):
        _h, r, _sm = _koti()
        asyncio.run(r.muista_otbr("10.0.0.6:7638", "slzb-thread.local"))
        r.osoitteet["slzb-thread.local"], r.macit = ["10.0.0.9"], {"10.0.0.9": "aabbcc000002"}
        c, k = _otbr("10.0.0.6:7638", tila)
        assert asyncio.run(r.korjaa_otbr(c))["tila"] == "korjattu" and k[1:] == odotus
def test_thread_vahti_saa_nimella_olevat_radiot_ip_osoitteina(monkeypatch):
    T = _lataa("thread")
    saatu = []

    async def vahti(_hass, varatut, asiakas=None):
        saatu.append(varatut)
    monkeypatch.setattr(T, "vahti", vahti)
    monkeypatch.setattr(sys.modules["klevra"], "thread", T, raising=False)   # `from . import thread` riippumatta testien järjestyksestä
    hass = Hass([Merkinta("zha", {"device": {"path": "socket://slzb-mrw10u.local:7638"}}), Merkinta("zwave_js", {"socket_path": "tcp://10.0.0.7:6638"})])
    r = R.RadioOsoite(hass)

    async def ratk(nimet):
        return {n: "10.0.0.5" for n in nimet}
    r._ratkaise = ratk
    asyncio.run(r._tunneittain())
    assert saatu == [{("10.0.0.5", 7638), ("10.0.0.7", 6638)}]


# ── 🔴 Kaksi SLZB:tä samalla mDNS-nimellä ──
A_, B_ = "aa:bb:cc:00:00:01", "aa:bb:cc:00:00:02"


def _samat(laitteet, merkinnat=(), loydot=(), ratkeaa=(), polku="socket://slzb-mrw10u.local:7638"):
    """laitteet {ip: (nimi, mac)} vastaavat /ha_info:iin; merkinnät ja löydöt ovat osoitteita. HA:n otsikko on aina vanha."""
    hass = Hass([Merkinta("zha", {"device": {"path": polku}})] + [Merkinta("smlight", {"host": ip}, title="SLZB-MRW10U") for ip in merkinnat])
    hass.flow = types.SimpleNamespace(_progress={i: types.SimpleNamespace(handler="smlight", _host=ip) for i, ip in enumerate(loydot)})
    kutsut = []

    async def call(_d, palvelu, tiedot):
        kutsut.append((palvelu, tiedot))
    hass.services = types.SimpleNamespace(async_call=call)
    r = R.RadioOsoite(hass)

    async def kaikki(_n):
        return list(ratkeaa)

    async def info(ip):
        return {"nimi": laitteet[ip][0], "mac": laitteet[ip][1]} if ip in laitteet else None
    r._kaikki_osoitteet, r._ha_info = kaikki, info
    return r, kutsut


def test_samannimiset_kolmesta_lahteesta():
    sama = {"10.0.0.5": ("SLZB-MRW10U", A_), "10.0.0.6": ("SLZB-MRW10U", B_.upper())}
    eri = {**sama, "10.0.0.6": ("slzb-thread", B_)}
    for kw in ({"merkinnat": sama}, {"merkinnat": ["10.0.0.5"], "loydot": ["10.0.0.6"]}, {"ratkeaa": sama}, {"merkinnat": ["10.0.0.5"], "ratkeaa": ["10.0.0.6"]}):
        assert asyncio.run(_samat(sama, **kw)[0].samannimiset()) == ["slzb-mrw10u.local"]
    # Eri nimet (HA:n otsikko on yhä vanha), sama laite kahdesti, toinen irti, polku IP:nä.
    assert asyncio.run(_samat(eri, merkinnat=eri)[0].samannimiset()) == []
    assert asyncio.run(_samat(sama, merkinnat=["10.0.0.5"], ratkeaa=["10.0.0.5"])[0].samannimiset()) == []
    assert asyncio.run(_samat({"10.0.0.5": sama["10.0.0.5"]}, merkinnat=sama)[0].samannimiset()) == []
    assert asyncio.run(_samat(sama, merkinnat=sama, polku="socket://10.0.0.5:7638")[0].samannimiset()) == []


def test_samasta_nimesta_ilmoitetaan_kerran_ja_ilmoitus_poistuu():
    laitteet = {"10.0.0.5": ("SLZB-MRW10U", A_), "10.0.0.6": ("SLZB-MRW10U", B_)}
    r, kutsut = _samat(laitteet, merkinnat=list(laitteet))
    asyncio.run(r.ilmoita_samannimiset())
    asyncio.run(r.ilmoita_samannimiset())
    assert [k for k, _t in kutsut] == ["create"] and "slzb-mrw10u.local" in kutsut[0][1]["message"] and "10.0." not in str(kutsut)
    laitteet["10.0.0.6"] = ("slzb-thread", B_)
    asyncio.run(r.ilmoita_samannimiset())
    assert [k for k, _t in kutsut] == ["create", "dismiss"]


def test_otbr_korjataan_ennen_vahtia_jotta_threadia_ei_pysayteta_turhaan(monkeypatch):
    """Reititin antoi OTBR:n IP:n vanhalle laitteelle: OTBR seuraa omaa laitettaan, eikä vahdin tarvitse pysäyttää sitä."""
    _h, r, _sm = _koti()
    jarjestys = []

    def merkitse(nimi):
        async def ajo(*_a, **_k):
            jarjestys.append(nimi)
        return ajo
    for n in ("ilmoita_samannimiset", "korjaa_otbr", "thread_vahti", "tarkista"):
        monkeypatch.setattr(r, n, merkitse(n))
    asyncio.run(r._tunneittain())
    assert jarjestys == ["ilmoita_samannimiset", "korjaa_otbr", "thread_vahti", "tarkista"]


def test_koti_23_12_nimi_vie_uuteen_ja_polku_palaa_vanhaan():
    """Uusi samanniminen laite liitettiin, ZHA ja Z-Wave putosivat. Vanhan osoite tunnetaan ja se kertoo MACinsa: polku palaa siihen."""
    hass, r, _sm = _koti()
    r.osoitteet[NIMI] = ["10.0.0.6"]
    for e in hass.m[:2]:
        e.state.value = "setup_retry"
        e.entry_id = e.domain + "1"
    m = asyncio.run(r.tarkista(korjaa=True))["muutokset"]
    assert [(x["uusi"], x["ok"]) for x in m] == [("socket://10.0.0.5:7638", True), ("tcp://10.0.0.5:6638", True)]
    assert hass.m[0].data["device"]["path"] == "socket://10.0.0.5:7638" and hass.m[1].data["socket_path"] == "tcp://10.0.0.5:6638"
