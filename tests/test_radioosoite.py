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
    # Toimivalla polulla muisti päivittyy siihen laitteeseen, jota polku todella käyttää.
    assert uusi_muisti["zha"] == "aa:bb:cc:99"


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
    r.muisti = {"zha": "aa:bb:cc:01"}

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


def test_thread_vahti_saa_nimella_olevat_radiot_ip_osoitteina(monkeypatch):
    T = _lataa("thread")
    saatu = []

    async def vahti(_hass, varatut, asiakas=None):
        saatu.append(varatut)
    monkeypatch.setattr(T, "vahti", vahti)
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
