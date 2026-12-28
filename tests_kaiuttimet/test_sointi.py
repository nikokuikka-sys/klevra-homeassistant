"""Sointi (0.4.0): käyrä, ohitukset, kuorman suoja ja rajapinta. 🔴 Hälytys, kuulutus ja pitoääni eivät saa heiketä soinnista."""

import array
import asyncio
import inspect
import math
import random
import subprocess
import sys
import threading
import time

import pytest
from conftest import AVAIN, odota
from kaiuttimet import kuulutus, pito, sointi, soitin
from kaiuttimet.sointi import Sointi, Suodin
from kaiuttimet.toisto import Toistin
from test_aanenlaatu import napsahdukset, nyt, soita  # noqa: F401
from tynka_bluez import Kaiutin

BASSOA = (4, 0, -1)
AARI = (6, 6, 6)
VAIMEA = (-6, -6, -6)


@pytest.fixture(autouse=True)
def _numpy():
    assert sointi.lataa()


def sini(hz, s=1.0, taso=8000, t=48000):
    return array.array("h", [v for i in range(int(t * s)) for v in [round(taso * math.sin(2 * math.pi * hz * i / t))] * 2]).tobytes()


def tehollinen(data):
    a = array.array("h", bytes(data))[::2]
    a = a[len(a) // 2:]
    return math.sqrt(sum(x * x for x in a) / len(a))


@pytest.mark.parametrize("t", [44100, 48000])
@pytest.mark.parametrize("arvot", [BASSOA, (2, -1, -4), (-4, 3, 1), AARI, VAIMEA])
def test_kayra_on_luvattu(arvot, t):
    s = Suodin(arvot)
    for hz in (60, 1000, 10000):
        x = sini(hz, 0.5, 6000, t)
        mitattu = 20 * math.log10(tehollinen(s(b"", x, t, 2)) / tehollinen(x))
        assert mitattu == pytest.approx(sointi.vahvistus_db(arvot, hz, t) + sointi.esivaimennus_db(arvot, t), abs=0.15), hz


def test_suunta_ja_rajat():
    v = sointi.vahvistus_db
    assert v(BASSOA, 40) > 3.5 and abs(v(BASSOA, 1000)) < 0.3 and v(BASSOA, 15000) < -0.8
    assert v((0, 5, 0), 1000) == pytest.approx(5, abs=0.01)
    assert sointi.esivaimennus_db((0, 0, 0)) == 0 and sointi.esivaimennus_db(VAIMEA) == 0
    assert sointi.esivaimennus_db(BASSOA) == pytest.approx(-4, abs=0.15)


@pytest.mark.parametrize("arvot", [BASSOA, AARI])
def test_taysi_taso_ei_leikkaudu(arvot):
    for hz in (50, 1000, 12000):
        ulos = array.array("h", Suodin(arvot)(b"", sini(hz, 0.4, 32700), 48000, 2))[9600:]
        assert max(map(abs, ulos)) < 32767, hz


def _pahin(arvot):
    """Vaimennus hälytysalueella tiheämmin ja muilla taajuuksilla kuin koodin oma tarkistus."""
    return max(-sointi.vahvistus_db(arvot, hz, t) - e for t in sointi.TAAJUUDET for e in (sointi.esivaimennus_db(arvot, t),) for hz in range(300, 4001, 90))


def test_halytysalue_vaimenee_enintaan_kuusi_desibelia():
    """🔴 Varatie tai kodin oma automaatio voi soittaa hälytyksen musiikkivirtana: mikään säätö ei saa hiljentää sitä enempää."""
    assert _pahin((6, -6, 6)) > 8, "ilman rajausta vaimennus olisi liian suuri"
    arvot = range(-6, 7)
    kaikki = [(b, k, d) for b in arvot for k in arvot for d in arvot]
    rajatut = {a: sointi.rajaa(a) for a in kaikki}
    assert max(map(_pahin, set(rajatut.values()))) <= 6.1
    assert all(abs(u) <= abs(v) and u * v >= 0 for a, t in rajatut.items() for u, v in zip(t, a)), "rajaus vain pienentää"
    assert all(sointi.rajaa(t) == t for t in set(rajatut.values())), "rajattu arvo säilyy uudelleenkäynnistyksessä"
    for valmis in ((0, 0, 0), BASSOA, (2, -1, -4), (-4, 3, 1), (6, 0, 0), (0, 6, 0), (0, 0, 6), (-6, 0, 0), (0, -6, 0), (0, 0, -6), (6, 0, 6), AARI):
        assert rajatut[valmis] == valmis


def test_vain_liikutettu_saadin_pysahtyy():
    b, k, d = sointi.rajaa((6, -6, 0), (6, 0, 0))
    assert (b, d) == (6, 0) and -6 < k <= 0
    b, k, d = sointi.rajaa((6, -6, 0), (0, -6, 0))
    assert (k, d) == (-6, 0) and 0 <= b < 6


def test_palat_jatkuvat_ehjina_ja_pituus_sailyy():
    """Vaihtelevat palat = sama ääni kuin yhtenä palana, eikä yhtään näytettä lisää tai vähemmän."""
    r = random.Random(1)
    x = array.array("h", [r.randint(-9000, 9000) for _ in range(2 * 30000)]).tobytes()
    s = Suodin(BASSOA)
    koko, osat, i = s(b"", x, 48000, 2), b"", 0
    while i < len(x):
        n = 4 * r.randint(1, 5000)
        osat += s(x[:i], x[i:i + n], 48000, 2)
        i += n
    assert len(koko) == len(x) == len(osat)
    a, b = array.array("h", koko), array.array("h", osat)
    assert max(abs(p - q) for p, q in zip(a, b)) <= 1


def test_tasainen_ei_tee_mitaan_eika_lataa_numpya():
    s = Sointi()
    s.aseta((0, 0, 0), Sointi.valmistele((0, 0, 0)))
    assert s.nykyinen is None and s.tila == "pois"
    t = Toistin("x", lambda: 0, lambda x: x, sointi=s)
    data = b"\x01\x02" * 100
    assert t._suodata(s.nykyinen, None, data, (48000, 2)) is data, "tasainen ei saa koskea ääneen"
    koodi = "import sys; import kaiuttimet.palvelu; from kaiuttimet.sointi import Sointi; Sointi.valmistele((0,0,0)); sys.exit('numpy' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", koodi], cwd=sointi.__file__.rsplit("/", 2)[0]).returncode == 0, "numpy ladattiin turhaan"


def paalla(este=lambda: None, kello=time.monotonic):
    s = Sointi(este, kello)
    s.aseta(BASSOA, Sointi.valmistele(BASSOA))
    return s


def test_este_ohittaa_myos_vertailun_ja_virheen():
    syy = [None]
    s = paalla(lambda: syy[0])
    assert s.nykyinen is not None and s.tila == "paalla"
    s.vertaa(True)
    for syy[0] in ("halytys", "yhteys", "kuulutus"):
        assert s.nykyinen is None and s.tila == syy[0] and sointi.SELITE[s.tila]

    def rikki():
        raise RuntimeError
    s.este = rikki
    assert s.nykyinen is None and s.tila == "halytys"


def test_ennen_on_yhta_vaimea_mutta_tasainen_ja_palautuu():
    nyt = [100.0]
    s = paalla(kello=lambda: nyt[0])
    kayra = s.nykyinen
    s.vertaa(True)
    ennen = s.nykyinen
    assert ennen is not kayra and s.tila == "vertailu"
    tasot = [20 * math.log10(tehollinen(ennen(b"", sini(hz, 0.4), 48000, 2)) / tehollinen(sini(hz, 0.4))) for hz in (60, 1000, 10000)]
    assert all(t == pytest.approx(sointi.esivaimennus_db(BASSOA), abs=0.1) for t in tasot)
    nyt[0] += sointi.VERTAILU_S + 1
    assert s.nykyinen is kayra and s.tila == "paalla"
    s.vertaa(True)
    s.vertaa(False)
    assert s.nykyinen is kayra


def test_kuorma_kytkee_pois_ja_kertoo():
    s = paalla()
    for _ in range(100):
        s.kului(0.001, 0.02)                 # 5 %
    s.kului(1.5, 2)                          # yksi piikki ei riitä
    for _ in range(100):
        s.kului(0.001, 0.02)
    assert s.tila == "paalla" and s.kuorma == pytest.approx(0.05)
    for _ in range(5):
        s.tyhjeni()                          # kevyt suodin ei ole syy
    assert s.tila == "paalla"
    for _ in range(3):
        s.kului(1.0, 2)
    assert s.nykyinen is None and s.tila == "kuorma" and "ei ehtinyt" in sointi.SELITE["kuorma"]
    s.aseta(BASSOA, Sointi.valmistele(BASSOA))
    assert s.tila == "paalla", "uusi valinta yrittää uudelleen"
    s.kului(0.4, 2)
    for _ in range(3):
        s.tyhjeni()
    assert s.tila == "kuorma"


def test_suotimen_virhe_ei_hiljenna():
    s = paalla()
    t = Toistin("x", lambda: 0, lambda x: x, sointi=s)

    def rikki(*_a):
        raise ValueError
    data = sini(100, 0.1)
    assert t._suodata(rikki, b"", data, (48000, 2)) == data and s.nykyinen is None and s.tila == "vika"


def test_kuorma_on_pieni():
    s, x = Suodin(AARI), sini(300, 0.02)
    h, alku = bytes(sointi.HISTORIA * 4), time.thread_time()
    for _ in range(200):
        s(h, x, 48000, 2)
    osuus = (time.thread_time() - alku) / 4
    print(f"\nsuodin vie {osuus:.2%} ytimestä")
    assert osuus < 0.05


def test_kuulutus_ja_pitoaani_eivat_kulje_soinnin_lapi():
    for m in (kuulutus, pito):
        assert "sointi" not in inspect.getsource(m), m.__name__


# ── Oikea PulseAudio ──

def huippu(x):
    return max(map(abs, x), default=0)


@pytest.mark.yksin
async def test_vaihto_ja_halytyksen_ohitus_kuuluvat_heti_ilman_napsahdusta(soita, monkeypatch):  # noqa: F811
    (n,), (t,), _ = await soita({"ryoppy": (5, 20)})
    syy = [None]
    t.sointi = Sointi(lambda: syy[0])
    await odota(lambda: huippu(n.naytteet()[-4800:]) > 15000, 8, "musiikki soi")
    await asyncio.sleep(1)
    alku = time.monotonic()
    t.sointi.aseta((0, -6, 0), Sointi.valmistele((0, -6, 0)))
    await asyncio.sleep(1.5)
    assert huippu(n.naytteet()[-9600:]) == pytest.approx(8020, rel=0.03), "sointi kuuluu"
    assert n.viive_ms(alku, lambda h: h < 8500) < 700
    halytys = time.monotonic()
    syy[0] = "halytys"
    await asyncio.sleep(1.5)
    assert huippu(n.naytteet()[-9600:]) == pytest.approx(16000, rel=0.01), "ohitettuna täysi taso"
    assert n.viive_ms(halytys, lambda h: h > 15800) < 700, "ohitus ei odota puskurin loppua"
    assert not napsahdukset(n.naytteet(alku)), "vaihto napsahti"
    assert t.mittaus()["tyhjenemiset_min"] == 0


@pytest.mark.yksin
async def test_kuulutus_kuuluu_samalla_tasolla_soinnista_huolimatta(soita):  # noqa: F811
    (n,), (t,), _ = await soita({"ryoppy": (5, 20)})
    t.sointi = paalla()
    t.sointi.aseta(VAIMEA, Sointi.valmistele(VAIMEA))
    t.vaimennus = 0.0
    await asyncio.sleep(2)
    assert huippu(n.naytteet()[-4800:]) < 50
    aani = kuulutus.Aani(48000, 2, sini(997, 1.0, 12000))
    await asyncio.to_thread(kuulutus.soita_aani, n.nimi, aani, "testi", threading.Event())
    assert huippu(n.naytteet()[-96000:]) == pytest.approx(12000, rel=0.02)


# ── Palvelu ──

async def test_rajapinta_tallennus_ja_ohitus(talo, bluez):
    k = bluez.lisaa(Kaiutin("AA:BB:CC:00:00:01", "Esimerkki 3"))
    t = (await talo.lisaa(k, "Olohuone"))["tunnus"]
    polku, palvelun = f"kaiuttimet/{t}/sointi", talo.p.kaiuttimet[t]
    assert (await talo.kaiutin(t))["sointi"] == {"basso": 0, "keski": 0, "diskantti": 0, "valinta": None, "tila": "pois", "selite": None, "raja": 6}
    arvot = {"basso": 4, "keski": 0, "diskantti": -1}
    koodi, o = await talo("POST", polku, {**arvot, "valinta": "bassoa"})
    assert koodi == 200 and {n: o["kaiutin"]["sointi"][n] for n in arvot} == arvot and o["kaiutin"]["sointi"]["valinta"] == "bassoa"
    # Ingress-sivu tai väärä avain ei ole integraatio: yhteydestä ei ole tietoa, joten sointi on tauolla.
    assert o["kaiutin"]["sointi"]["tila"] == "yhteys" and palvelun.sointi.nykyinen is None
    talo.p.asetukset.ingress = ()
    assert (await talo("GET", "syke", headers={"Authorization": "Bearer vaara"}))[0] == 401
    assert not talo.p.integraatio_tavoittaa()
    oikea = {"headers": {"Authorization": f"Bearer {AVAIN}"}}
    assert (await talo("GET", "syke", **oikea))[0] == 200
    assert palvelun.sointi.nykyinen is not None and palvelun.sointi_json()["tila"] == "paalla"
    # 🔴 Hälytys ja katkennut yhteys ohittavat heti.
    p = talo.p
    for tila, paalle, pois in (
            ("halytys", lambda: p.palot.update(x=time.monotonic() + 60), p.palot.clear),
            ("halytys", lambda: p.vedet.update(x=time.monotonic() + 60), p.vedet.clear),
            ("halytys", lambda: setattr(palvelun.kuuluttaja, "palo", True), lambda: setattr(palvelun.kuuluttaja, "palo", False)),
            ("halytys", lambda: setattr(palvelun.kuuluttaja, "vesi", True), lambda: setattr(palvelun.kuuluttaja, "vesi", False)),
            ("kuulutus", lambda: setattr(palvelun.kuuluttaja, "virhe", "x"), lambda: setattr(palvelun.kuuluttaja, "virhe", None)),
            ("yhteys", lambda: setattr(p, "_integraatio", time.monotonic() - 46), p.integraatio_kavi)):
        paalle()
        assert palvelun.sointi.nykyinen is None and palvelun.sointi_json()["tila"] == tila
        pois()
        assert palvelun.sointi.nykyinen is not None
    for vaara in ({}, {"basso": 1}, {**arvot, "basso": 7}, {**arvot, "keski": 1.5}, {**arvot, "basso": True}, {**arvot, "muu": 1},
                  {**arvot, "valinta": "ÄÄ"}, {"vertaa": "muu"}, {"vertaa": "ennen", "basso": 1}):
        assert (await talo("POST", polku, vaara, **oikea))[0] == 400, vaara
    assert (await talo("POST", polku, {"vertaa": "ennen"}, **oikea))[1]["kaiutin"]["sointi"]["tila"] == "vertailu"
    assert (await talo("POST", polku, {"vertaa": "nyt"}, **oikea))[1]["kaiutin"]["sointi"]["tila"] == "paalla"
    # 🔴 Liikaa vaimentava säätö: vastaus, tallennus ja soiva ääni ovat samat rajatut arvot, ja syy kerrotaan.
    s = (await talo("POST", polku, {"basso": 6, "keski": -6, "diskantti": 6, "valinta": "bassoa"}, **oikea))[1]["kaiutin"]["sointi"]
    saatu = tuple(s[n] for n in sointi.KENTAT)
    assert saatu != (6, -6, 6) and _pahin(saatu) <= 6.1 and s["valinta"] is None and s["selite"] == sointi.RAJATTU
    assert saatu == tuple(getattr(palvelun.tieto, n) for n in sointi.KENTAT) == palvelun._sointiarvot()
    palvelun.rajattu_asti = 0.0
    assert palvelun.sointi_json()["selite"] is None
    s = (await talo("POST", polku, {**arvot, "valinta": "bassoa"}, **oikea))[1]["kaiutin"]["sointi"]
    assert {n: s[n] for n in arvot} == arvot and s["valinta"] == "bassoa" and s["selite"] is None
    # Uudelleenkäynnistys muistaa soinnin.
    p._tallenna_nyt()
    p.asetukset.ingress = ("127.0.0.1",)
    await talo.kiinni()
    await talo.auki()
    k2 = talo.p.kaiuttimet[t]
    await odota(lambda: k2.sointi.tila == "yhteys", 5, "sointi ladattiin")
    talo.p.integraatio_kavi()
    assert k2.sointi.nykyinen is not None and k2.tieto.sointi_valinta == "bassoa"
    k2.tieto.basso, k2.tieto.keski, k2.tieto.diskantti = 6, -6, 6      # tiedostossa vanha tai käsin muutettu arvo
    assert _pahin(k2._sointiarvot()) <= 6.1
    k2.tieto.basso = "rikki"
    assert k2._sointiarvot() == (0, 0, 0)


def test_soittimen_taajuudet_ovat_tuettuja():
    lahde = inspect.getsource(soitin)
    assert all(str(t) in lahde for t in sointi.TAAJUUDET)
