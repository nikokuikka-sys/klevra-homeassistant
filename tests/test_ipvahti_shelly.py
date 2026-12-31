"""🔌 IP-vaihdon seuranta Shellylle (Shelly Cloud -apuri, erä 3): `GET /shelly` kertoo MAC:n, entryn unique_id on sama MAC.
Vartijat: vain täsmäävä MAC vaihtaa osoitteen, kaksi osumaa tai toinen laite ei vaihda, MAC ei lähde lokiin eikä tapahtumaan."""
import asyncio
import json
import sys
import types
from types import SimpleNamespace as N

from test_silta import _lataa

V = _lataa("ipvahti")
LH = _lataa("laitehaku")

MAC = "e4b3233f8960"


def _runko(**kw):
    return json.dumps(kw).encode()


def test_shelly_mac_gen1_ja_gen2():
    assert LH.shelly_mac(_runko(type="SHSW-1", mac="E4B3233F8960", auth=False)) == MAC            # Gen1
    assert LH.shelly_mac(_runko(id="shellyplus1pm-e4b3233f8960", mac="E4B3233F8960", gen=2)) == MAC  # Gen2+
    assert LH.shelly_mac(_runko(gen=2, mac="E4:B3:23:3F:89:60")) == MAC


def test_shelly_mac_hylkaa_muut():
    for huono in (b"", b"ei json", b"[]", _runko(mac="E4B3233F8960"),                  # ei Shellyn kenttää
                  _runko(type="x", mac="E4B3233F89"), _runko(type="x", mac="ZZB3233F8960"), _runko(type="x"), _runko(type="x", mac="E4B3233F8960FF"),
                  _runko(type="x", mac=None)):
        assert LH.shelly_mac(huono) is None, huono


def test_entryn_unique_id():
    assert V.shelly_mac_entrysta("E4B3233F8960") == MAC and V.shelly_mac_entrysta("e4:b3:23:3f:89:60") == MAC
    assert V.shelly_mac_entrysta("abc") is None and V.shelly_mac_entrysta(None) is None and V.shelly_mac_entrysta("E4B3233F8960EXTRA") is None


def test_uusi_osoite_vain_samalla_macilla():
    k = {"host": "10.0.0.5", "mac": MAC}
    assert V.valitse_shelly_osoite(k, {"10.0.0.7": MAC, "10.0.0.8": "aabbccddeeff"}) == "10.0.0.7"
    assert V.valitse_shelly_osoite(k, {"10.0.0.8": "aabbccddeeff"}) is None            # toinen laite
    assert V.valitse_shelly_osoite(k, {"10.0.0.5": MAC}) is None                         # sama osoite
    assert V.valitse_shelly_osoite(k, {"10.0.0.7": MAC, "10.0.0.9": MAC}) is None       # kaksi osumaa: ei arvata
    assert V.valitse_shelly_osoite({"host": "x"}, {"10.0.0.7": MAC}) is None and V.valitse_shelly_osoite(None, {}) is None


def test_hae_shelly_macit_skannaa_vain_aliverkon_ja_tunnistaa():
    skannattu = []

    async def skanneri(osoitteet, portti, polku, kokeile=None):
        skannattu.append((len(osoitteet), portti))
        return ["192.168.1.40", "192.168.1.41"]

    async def tunnista(host):
        return MAC if host == "192.168.1.40" else None

    r = asyncio.run(LH.hae_shelly_macit([("192.168.1.10", 24)], skanneri, tunnista))
    assert r == {"192.168.1.40": MAC} and skannattu == [(253, 80)]
    # ei skannata julkista eikä Dockerin verkkoa
    assert asyncio.run(LH.hae_shelly_macit([("8.8.8.8", 24), ("172.30.32.5", 24)], skanneri, tunnista)) == {}


def test_seurattavat_sisaltaa_shellyn_eika_laitehaun_kohteita_laajenneta():
    assert "shelly" in V.SEURATTAVAT and "vallox" in V.SEURATTAVAT
    assert "shelly" not in LH.KOHTEET     # laitehaku-toiminto (käyttäjän painallus) ei saa alkaa skannata Shellyjä


def _vahti(monkeypatch, entry, shelly_osoitteet):
    class Store:
        def __init__(self, *a, **k):
            self.tallennettu = None

        async def async_load(self):
            return None

        async def async_save(self, d):
            self.tallennettu = d

    st = types.ModuleType("homeassistant.helpers.storage")
    st.Store = Store
    ev = types.ModuleType("homeassistant.helpers.event")
    netw = types.ModuleType("homeassistant.components.network")

    async def adapterit(_h):
        return [{"enabled": True, "ipv4": [{"address": "10.0.0.2", "network_prefix": 24}]}]

    netw.async_get_adapters = adapterit
    for n, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", types.ModuleType("homeassistant.helpers")),
                 ("homeassistant.helpers.storage", st), ("homeassistant.helpers.event", ev),
                 ("homeassistant.components", types.ModuleType("homeassistant.components")), ("homeassistant.components.network", netw)):
        monkeypatch.setitem(sys.modules, n, m)
    paivitykset, tapahtumat, uudelleen = [], [], []

    def async_update_entry(e, data=None):
        paivitykset.append(data)
        e.data = data

    async def async_reload(i):
        uudelleen.append(i)

    async def exe(f, *a):
        return f(*a)

    hass = N(config_entries=N(async_entries=lambda *a: [entry], async_update_entry=async_update_entry, async_reload=async_reload),
             bus=N(async_fire=lambda n, d: tapahtumat.append((n, d))), async_add_executor_job=exe,
             async_create_task=lambda c: asyncio.ensure_future(c))
    v = V.IpVahti(hass)

    async def hae_macit(osoitteet):
        return shelly_osoitteet

    # `from . import laitehaku` hakee sys.modules-tietueesta sen version, jonka jokin testi latasi viimeksi: paikataan juuri se.
    monkeypatch.setattr(sys.modules["klevra.laitehaku"], "hae_shelly_macit", lambda o, *a, **k: hae_macit(o))
    return v, paivitykset, tapahtumat


def test_vahti_vaihtaa_shellyn_hostin_ja_ei_vuoda_macia(monkeypatch):
    async def aja():
        entry = N(domain="shelly", entry_id="e1", title="Kattovalo", unique_id="E4B3233F8960", data={"host": "10.0.0.5"}, state="loaded")
        v, paivitykset, tapahtumat = _vahti(monkeypatch, entry, {"10.0.0.7": MAC})
        monkeypatch.setattr(V, "_arp_nyt", lambda: {})
        await v.lataa()
        await v.tarkista()                      # ladattu: kirjaus muistiin
        assert v.kirjaukset["e1"] == {"host": "10.0.0.5", "mac": MAC}
        entry.state = "setup_retry"
        v._ei_kaynnissa["e1"] = 0               # ollut pitkään ei-ladattuna
        await v.tarkista(_nyt=None)
        assert paivitykset and paivitykset[-1]["host"] == "10.0.0.7"
        assert v.kirjaukset["e1"]["host"] == "10.0.0.7"
        assert MAC not in json.dumps(tapahtumat) and MAC not in json.dumps(v.loki)
        assert v.loki and v.loki[-1]["domain"] == "shelly"

    asyncio.run(aja())


def _koti(*entryt):
    return N(config_entries=N(async_entries=lambda *a: list(entryt)))


def test_shellyjen_oma_osoitealue_haetaan_myos(monkeypatch):
    """🔴 Niko 28.12.2026 (koti B): seinäkytkin siirtyi viereiselle osoitealueelle, jolla oli jo toinen kodin Shelly."""
    async def omat(_h):
        return [("10.0.1.2", 24)]

    monkeypatch.setattr(V, "aliverkot", omat)
    e = lambda host, state="loaded": N(data={"host": host}, state=state)
    haku = lambda *l: asyncio.run(V.shelly_aliverkot(_koti(*l)))
    assert haku(e("10.0.1.9"), e("10.0.0.57"), e("10.0.0.58")) == [("10.0.1.2", 24), ("10.0.0.0", 24)]
    assert haku(e("100.100.1.5"), e("8.8.8.8"), e("9.9.9.9"), e("172.30.32.9"), e("10.0.0.57")) == [("10.0.1.2", 24), ("10.0.0.0", 24)]   # kelpaamaton ei vie kiintiötä
    assert haku(e("10.0.0.57", "setup_retry"), e("shelly.local"), e(None), e("::1")) == [("10.0.1.2", 24)]   # vain nyt toimiva osoite todistaa alueen
    assert len(haku(*[e(f"10.0.{i}.5") for i in range(2, 20)])) == V.VERKKOJA_MAX


def test_haku_kay_alueet_yksi_kerrallaan():
    erat = []

    async def skanneri(osoitteet, portti, polku, kokeile=None):
        erat.append(len(osoitteet))
        return [h for h in osoitteet if h == "10.0.0.53"]

    async def tunnista(_host):
        return MAC

    r = asyncio.run(LH.hae_shelly_macit([("10.0.1.2", 24), ("10.0.0.0", 24), ("8.8.8.8", 24)], skanneri, tunnista))
    assert r == {"10.0.0.53": MAC} and erat == [253, 254]


def test_pitkaan_poissa_ollutta_haetaan_harvemmin():
    k = {"mac": MAC}
    assert V.tarvitaanko_haku(k, "setup_retry", 3600, 0, 31 * 60) and not V.tarvitaanko_haku(k, "setup_retry", 90000, 0, 31 * 60)
    assert V.tarvitaanko_haku(k, "setup_retry", 90000, 0, 121 * 60)


def test_vahti_loytaa_kytkimen_viereiselta_alueelta(monkeypatch):
    async def aja():
        kytkin = N(domain="shelly", entry_id="e1", title="Kytkin", unique_id="E4B3233F8960", data={"host": "10.0.0.5"}, state="setup_retry")
        naytto = N(domain="shelly", entry_id="e2", title="Näyttö", unique_id="AABBCCDDEEFF", data={"host": "10.0.9.57"}, state="loaded")
        v, paivitykset, _t = _vahti(monkeypatch, kytkin, {})
        v.hass.config_entries.async_entries = lambda *a: [kytkin, naytto]
        haetut = []

        async def hae(osoitteet, *a, **k):
            haetut.append(osoitteet)
            return {"10.0.9.53": MAC} if any(str(o).startswith("10.0.9.") for o, _p in osoitteet) else {}

        monkeypatch.setattr(sys.modules["klevra.laitehaku"], "hae_shelly_macit", hae)
        monkeypatch.setattr(V, "_arp_nyt", lambda: {})
        monkeypatch.setattr(V.IpVahti, "_mykka_kasittely", lambda self, e, n: asyncio.sleep(0, False))
        await v.lataa()
        v._ei_kaynnissa["e1"] = 1
        await v.tarkista()
        assert haetut and paivitykset[-1]["host"] == "10.0.9.53" and naytto.data["host"] == "10.0.9.57"

    asyncio.run(aja())


# ── Vallox: kone tunnistetaan omasta uuid:stä (Niko 31.12.2026: osoite vaihtui kodin /22-verkon toiseen osaan) ──

def _vallox(monkeypatch, tila="setup_retry", uuidt=None, muut=(), rekisteri="u-1", mykka=(0, 0), prefix=22):
    entry = N(domain="vallox", entry_id="v1", title="Vallox", unique_id=None, data={"host": "192.168.1.5", "name": "Vallox"}, state=tila, disabled_by=None)
    v, paivitykset, tapahtumat = _vahti(monkeypatch, entry, {})
    v.hass.config_entries.async_entries = lambda *a: [entry, *muut]
    uuidt, haut = uuidt or {}, []

    async def adapterit(_h):
        return [("192.168.1.10", prefix)]

    async def skanneri(osoitteet, *_a, **_k):
        haut.append(len(osoitteet))
        return [h for h in osoitteet if h in uuidt]

    async def uuid(h, *_a, **_k):
        return uuidt.get(h)

    async def varmista(*_a, **_k):
        return True

    L = sys.modules["klevra.laitehaku"]
    monkeypatch.setattr(L, "skannaa", skanneri)
    monkeypatch.setattr(L, "varmista", varmista)
    monkeypatch.setattr(L, "vallox_uuid", uuid)
    monkeypatch.setattr(V, "aliverkot", adapterit)
    monkeypatch.setattr(V, "_arp_nyt", lambda: {})
    monkeypatch.setattr(V, "vallox_uuid_rekisterista", lambda *_a: rekisteri)
    monkeypatch.setattr(V, "entry_mykka", lambda *_a: mykka)
    v._ei_kaynnissa["v1"] = 0
    return v, entry, paivitykset, haut


def test_vallox_loytyy_22_verkon_toisesta_osasta_omalla_tunnisteella(monkeypatch):
    async def aja():
        v, entry, _p, haut = _vallox(monkeypatch, uuidt={"192.168.0.62": "u-1", "192.168.0.63": "u-2"})
        await v.tarkista()                      # ei kirjausta eikä MAC:ia: laiterekisterin tunniste riittää
        assert entry.data == {"host": "192.168.0.62", "name": "Vallox"} and haut == [1021]

    asyncio.run(aja())


def test_vallox_ei_vaihdu_vaaraan_koneeseen(monkeypatch):
    async def aja():
        for kw in ({"uuidt": {"192.168.0.63": "u-2"}}, {"uuidt": {"192.168.0.62": "u-1", "192.168.0.63": "u-1"}},
                   {"uuidt": {"192.168.0.62": "u-1"}, "rekisteri": None},
                   {"uuidt": {"192.168.0.62": "u-1"}, "tila": "loaded", "mykka": (20, 5)},
                   {"uuidt": {"192.168.0.62": "u-1"}, "muut": [N(domain="vallox", entry_id="v2", data={"host": "192.168.0.62"}, state="loaded", disabled_by="user")]}):
            v, entry, paivitykset, _h = _vallox(monkeypatch, **kw)
            await v.tarkista()
            assert paivitykset == [] and entry.data["host"] == "192.168.1.5", kw

    asyncio.run(aja())


def test_vallox_ladattu_mutta_kaikki_poissa_haetaan(monkeypatch):
    async def aja():
        v, entry, _p, _h = _vallox(monkeypatch, tila="loaded", mykka=(20, 0), uuidt={"192.168.0.62": "u-1"})
        await v.tarkista()
        assert entry.data["host"] == "192.168.0.62"

    asyncio.run(aja())


def test_haun_virhe_yhdessa_ei_pysayta_kierrosta(monkeypatch):
    async def aja():
        v, _e, _p, _h = _vallox(monkeypatch, uuidt={"192.168.0.62": "u-1"})
        v.kirjaukset["x"] = {"host": "a", "mac": "b"}
        v.odottaa = {"m": 1}
        kutsut = []

        async def kaatuu(*_a):
            raise KeyError

        async def suorat(_n):
            kutsut.append(1)
            return True

        monkeypatch.setattr(v, "_vaihda", kaatuu)
        monkeypatch.setattr(v, "_paivita_suorat", suorat)
        await v.tarkista()
        assert kutsut == [1]

    asyncio.run(aja())


def test_vallox_haku_heti_painalluksesta_enintaan_kerran_minuutissa(monkeypatch):
    async def aja():
        v, entry, _p, haut = _vallox(monkeypatch, uuidt={})
        assert await v.hae_heti(entry) is False and await v.hae_heti(entry) is False and len(haut) == 1
        v, entry, _p, _h = _vallox(monkeypatch, uuidt={"192.168.0.62": "u-1"})
        assert await v.hae_heti(entry) is True and entry.data["host"] == "192.168.0.62"

    asyncio.run(aja())
