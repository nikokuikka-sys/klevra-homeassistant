"""Riippumattoman katselmuksen löydökset 27.12.2026: jokaisella oma vartija."""

import asyncio
import subprocess
import threading
import time

import pytest
from conftest import Kuuntelija, odota
from kaiuttimet import kuulutus as km
from kaiuttimet.aani import AaniVirhe, Ohjaus
from kaiuttimet.kuulutus import Aani, Kuulutus, Kuuluttaja, soita_aani
from kaiuttimet.toisto import Jono
from test_kuulutus import huippuvoima, puhe, taso, voima
from test_soitin import A, koti, liitetty  # noqa: F401
from tynka_bluez import Kaiutin, pactl

B = "00:00:5E:00:53:B2"
WAV = {"Content-Type": "audio/wav"}


# ── Yhden kaiuttimen vika ei koske muita ──

@pytest.mark.parametrize("vika", [AaniVirhe("rikki"), RuntimeError("rikki")])
async def test_yhden_vika_ei_irrota_muita(talo, bluez, vika):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Kylpyhuone")
    y = await talo.lisaa(bluez.lisaa(Kaiutin(B, "E")), "Eteinen", ylita_suositus=True)

    async def rikki(*_a):
        raise vika
    talo.p.kaiuttimet[x["tunnus"]].soitin.kaynnista = rikki      # ensimmäinen kaiutin nostaa virheen joka kierroksella
    hyva, irtosi = talo.p.kaiuttimet[y["tunnus"]], 0
    for _ in range(40):
        irtosi += hyva.nielu is None
        await asyncio.sleep(0.1)
    assert irtosi == 0, "toisen kaiuttimen virhe irrotti ehjän kaiuttimen"
    bluez.katkea(bluez.laitteet["/org/bluez/hci0/dev_" + B.replace(":", "_")])
    await odota(lambda: hyva.nielu is None, 5, "valvonta jatkuu muille kaiuttimille")


async def test_jumiutunut_aaniohjaus_ei_pysayta_toista():
    o, seis = Ohjaus(), threading.Event()
    try:
        alku = time.monotonic()
        jumi = asyncio.create_task(o._aja("jumi", lambda _p: seis.wait(20)))
        await asyncio.sleep(0.1)
        assert await o._aja("ehja", lambda _p: 1) == 1
        assert time.monotonic() - alku < 1.5, "jumiutunut kaiutin pysäytti toisen"
        with pytest.raises(AaniVirhe):
            await asyncio.wait_for(jumi, 6)
        # Jumin aikana jokainen kutsu hylätään heti, eikä säikeitä synny lisää.
        saikeita = threading.active_count()
        for _ in range(20):
            with pytest.raises(AaniVirhe):
                await asyncio.wait_for(o._aja("jumi", lambda _p: 2), 0.5)
        assert threading.active_count() == saikeita, "jumiutunut ääni vuotaa säikeitä"
        seis.set()
        await asyncio.sleep(0.2)
        assert await asyncio.wait_for(o._aja("jumi", lambda _p: 2), 2) == 2, "jumin jälkeen ei toivuttu"
    finally:
        seis.set()
        await o.sulje()


# ── Kuuluttaja ilman laitteistoa ──

class Virta:
    """Vastaanottaa kaiken heti, tai ei mitään (jumi)."""
    jumi = False
    soitot = []

    def __init__(self, *_a):
        Virta.soitot.append(self)
        self.n = 0

    def vapaata(self):
        return 0 if Virta.jumi else 4096

    def kirjoita(self, d):
        self.n += len(d)

    def viive_us(self):
        return 0

    def sulje(self):
        pass


@pytest.fixture
def kuuluttaja():
    Virta.jumi, Virta.soitot = False, []
    tasot = []

    async def aseta(v, m):
        tasot.append(v)

    async def palauta():
        await asyncio.sleep(0.6)          # pidempi kuin noston 0,2 s, jotta järjestys paljastuu
        tasot.append("oma")
    ma = []
    k = Kuuluttaja("t", lambda: "n", aseta, palauta, lambda kerroin, _taso=None, **_l: ma.append(kerroin), Virta)
    k.tasot, k.ma = tasot, ma
    return k


LYHYT = Aani(8000, 1, bytes(800))


async def test_palo_edellisen_palautuksen_aikana_ei_huku(kuuluttaja):
    k = kuuluttaja
    k.lisaa(Kuulutus("muu", 40, [LYHYT]))
    await odota(lambda: len(Virta.soitot) == 1 and k.nyt is None, mita="palautus alkoi")
    assert "oma" not in k.tasot
    k.lisaa(Kuulutus("palo", 100, [LYHYT]))
    await odota(lambda: len(Virta.soitot) == 2, 3, "palohälytys soi")
    assert k.tasot[-1] == 100, "taso jäi alas hälytyksen ajaksi"


async def test_palo_kuittauksen_palautuksen_aikana(kuuluttaja):
    k = kuuluttaja
    k.lisaa(Kuulutus("palo", 100, [LYHYT]))
    await odota(lambda: len(Virta.soitot) == 1 and k.nyt is None)
    ohi = asyncio.create_task(k.palo_ohi())
    await asyncio.sleep(0.1)
    k.lisaa(Kuulutus("palo", 100, [LYHYT]))
    await ohi
    await odota(lambda: len(Virta.soitot) == 2 and k.nyt is None, 3)
    assert k.tasot[-1] == 100, "kuittauksen palautus laski uuden hälytyksen tason"


async def test_jumiutunut_kaiutin_vapautuu(monkeypatch):
    monkeypatch.setattr(km, "YLIAIKA_S", 0.5)
    Virta.jumi = True
    alku, seis = time.monotonic(), threading.Event()
    try:
        with pytest.raises(AaniVirhe):
            await asyncio.wait_for(asyncio.to_thread(soita_aani, "n", LYHYT, "t", seis, Virta), 5)
        assert time.monotonic() - alku < 2
    finally:
        seis.set()
        Virta.jumi = False


async def test_uusi_palo_keskeyttaa_jumiutuneen(kuuluttaja):
    k = kuuluttaja
    Virta.jumi = True
    k.lisaa(Kuulutus("palo", 100, [LYHYT]))
    await odota(lambda: len(Virta.soitot) == 1)
    Virta.jumi = False
    Virta.soitot[0].vapaata = lambda: 0           # vain ensimmäinen virta on jumissa
    k._valmis_viim = time.monotonic() - 1         # sen olisi pitänyt jo päättyä
    k.lisaa(Kuulutus("palo", 100, [LYHYT]))
    await odota(lambda: len(Virta.soitot) == 2, 2, "uusi hälytys soi heti")


async def test_palo_soi_vaikka_taso_ei_nouse(kuuluttaja):
    k = kuuluttaja

    async def ei(*_a):
        raise AaniVirhe("ei vastaa")
    k._aseta = ei
    k.lisaa(Kuulutus("muu", 40, [LYHYT]))
    await odota(lambda: k._tehtava.done())
    assert not Virta.soitot, "muu kuulutus ei saa soida väärällä tasolla"
    k.lisaa(Kuulutus("palo", 100, [LYHYT]))
    await odota(lambda: len(Virta.soitot) == 1, 3, "palohälytys soi")


# ── Rajapinta ──

async def test_palo_soi_vaikka_puhe_ei_kelpaa(talo, bluez):
    k = bluez.lisaa(Kaiutin(A, "E"))
    await talo.lisaa(k, "Eteinen")
    for data, lisa in ((b"ei wav", {}), (puhe(61, taajuus=8000), {}), (bytes(13 * 1024 * 1024), {}), (b"ei wav", {"voimakkuus": "900"})):
        async with Kuuntelija(k) as n:
            koodi, o = await talo("POST", "kuulutus", data=data, params={"laji": "palo", **lisa}, headers=WAV)
            assert koodi == 200 and o["varoitus"] and o["kaiuttimet"][0]["kuuluu"] is True
            await odota(lambda: voima(n.data[-9600:], 3000) > 500, 5, "hälytysääni soi")
        await talo("POST", "palo/ohi")
        await odota(lambda: not next(iter(talo.p.kaiuttimet.values())).kuuluttaja.varattu)
    koodi, o = await talo("POST", "kuulutus", {"laji": "palo", "voimakkuus": "kova", "kaiuttimet": 5})
    assert koodi == 200 and o["kaiuttimet"][0]["kuuluu"] is True


async def test_minuutin_puhe_mahtuu(talo):
    import io
    import wave
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(48000)
        w.writeframes(bytes(60 * 48000 * 4))
    koodi, o = await talo("POST", "kuulutus", data=b.getvalue(), params={"laji": "muu"}, headers=WAV)
    assert koodi == 200, o


async def test_tyhja_lista_ei_tarkoita_kaikkia(talo, bluez):
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    assert (await talo("POST", "kuulutus", {"laji": "muu", "kaiuttimet": []}))[1]["kaiuttimet"] == []
    assert len((await talo("POST", "kuulutus", {"laji": "muu"}))[1]["kaiuttimet"]) == 1


async def test_avain_joka_ei_ole_utf8(talo):
    talo.p.asetukset.ingress = ()
    from test_suojaus import AVAIN  # noqa: F401
    r, w = await asyncio.open_connection("127.0.0.1", talo.asetukset.portti)
    w.write(b"GET /api/v1/tila HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer \xff\xfe\r\nConnection: close\r\n\r\n")
    vastaus = await r.read()
    w.close()
    assert b" 401 " in vastaus.split(b"\r\n")[0] + b" ", vastaus[:80]


# ── Ääni ──

async def test_kaiutin_ei_jaa_oletusulostuloksi(talo, bluez):
    muu = pactl("load-module", "module-null-sink", "sink_name=testi_hdmi")
    try:
        pactl("set-default-sink", "testi_hdmi")
        await asyncio.sleep(1.5)
        k = bluez.lisaa(Kaiutin(A, "E"))
        await talo.lisaa(k, "Eteinen")
        pactl("set-default-sink", k.nielu)      # sama kuin module-switch-on-connect tekee kaiuttimen yhdistyessä
        await odota(lambda: pactl("get-default-sink") == "testi_hdmi", 5, "aiempi oletusulostulo palasi")
    finally:
        subprocess.run(["pactl", "unload-module", muu], check=True)


def test_musiikkijonolla_on_katto():
    j = Jono(lambda t: t, 48000, 2)
    for i in range(3000):
        j.lisaa(i * 20_000, bytes(3840))
    assert len(j.palat) <= 1001 and j.palat[-1][0] == 2999 * 20_000
    j.tyhjenna()
    for i in range(9000):
        j.lisaa(1, bytes(4))
    assert len(j.palat) <= 4000


async def test_palon_aikana_yhdistyva_soitin_on_hiljaa(koti, bluez):  # noqa: F811
    k, x = await liitetty(koti, bluez)
    await koti("POST", "kuulutus", {"laji": "palo"})
    await odota(lambda: koti.p.kaiuttimet[x["tunnus"]].vaimennus == 0)
    await koti.p.kaiuttimet[x["tunnus"]].soitin.pysayta()          # soitin yhdistyy uudelleen kesken hälytyksen
    await odota(lambda: koti.ma.asiakas(x["soitin"]["tunnus"]), mita="soitin palasi")
    await asyncio.sleep(4)
    async with Kuuntelija(k) as n:
        await koti.ma.soita(x["soitin"]["tunnus"], 3)
    assert huippuvoima(n.data, 440) < 1000, "musiikki soi palohälytyksen aikana"


async def test_kuulutuksen_taso_ei_jaa_kayttajan_tasoksi(talo, bluez):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    for _ in range(4):
        await talo("POST", "kuulutus", data=puhe(0.7), params={"laji": "muu", "voimakkuus": "90"}, headers=WAV)
        await odota(lambda: not talo.p.kaiuttimet[x["tunnus"]].kuuluttaja.varattu)
        await asyncio.sleep(0.4)
    await asyncio.sleep(2.5)
    assert (await talo.kaiutin(x["tunnus"]))["voimakkuus"] == 35
    assert await taso(talo) == (35, False)


@pytest.mark.parametrize("laji,tapa", [("sauna", "palautus"), ("vesi", "palautus"), ("palo", "palautus"), ("sauna", "jumi")])
async def test_epaonnistunut_palautus_ei_muuta_kayttajan_tasoa(koti, bluez, laji, tapa):  # noqa: F811
    """Palautus epäonnistuu, tai tason nosto jumittaa yli aikarajan ja tulee voimaan myöhässä. Kuulutuksen taso ei jää
    käyttäjän tasoksi, eikä musiikki soi sillä."""
    _k, x = await liitetty(koti, bluez)
    await koti("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 20})
    k, ohjaus, viat, nostot = koti.p.kaiuttimet[x["tunnus"]], koti.p.ohjaus, [], []
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 40))
    await odota(lambda: k.soitin.soi)
    aseta, aja = ohjaus.aseta, ohjaus._aja

    async def epaonnistuu(nielu, voimakkuus=None, mykistetty=None):
        if voimakkuus == 20 and nostot and len(viat) < 4:
            viat.append((k.vaimennus, k.tieto.voimakkuus))
            raise AaniVirhe("ääni ei vastannut ajoissa")
        if voimakkuus != 20:
            nostot.append(voimakkuus)
        await aseta(nielu, voimakkuus, mykistetty)

    async def jumittaa(kohde, f, *a):
        if kohde is not None and not viat and k.kuuluttaja.nyt is not None:
            viat.append((0.0, 20))
            return await aja(kohde, lambda *b: (time.sleep(3.4), f(*b))[1], *a)
        return await aja(kohde, f, *a)
    if tapa == "jumi":
        ohjaus._aja = jumittaa
    else:
        ohjaus.aseta = epaonnistuu
    pyynto = asyncio.create_task(koti("POST", "kuulutus", data=puhe(0.7), params={"laji": laji}, headers=WAV))
    if laji != "sauna":
        await odota(lambda: nostot)
        await asyncio.sleep(1.5)
        await koti("POST", f"{laji}/ohi", {})
    await odota(lambda: viat, 10, "vika osui")
    await pyynto
    loppu = time.monotonic() + 9
    while time.monotonic() < loppu:
        nyt = await taso(koti)
        assert k.tieto.voimakkuus == 20, "kuulutuksen taso tallentui käyttäjän tasoksi"
        assert nyt[0] == 20 or k.vaimennus < 0.5 or k.kuuluttaja.varattu or not k.palautus_kesken, "musiikki soi kuulutuksen tasolla"
        await asyncio.sleep(0.1)
    assert await taso(koti) == (20, False) and k.vaimennus == 1.0 and not k.palautus_kesken
    assert tapa == "jumi" or len(viat) == 4 and all(v < 0.2 for v, _t in viat[1:]), viat
    await koti("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 45})
    assert await taso(koti) == (45, False) and k.vaimennus == 1.0
    soitto.cancel()


@pytest.mark.parametrize("laji,varatie", [("sauna", False), ("muu", False), ("vesi", True), ("palo", True)])
async def test_vapautus_ilman_palautusta(laji, varatie):
    """Ääni ei alkanut eikä taso palautunut: musiikki pysyy vaimennettuna, mutta hälytyksessä Klevran varatien on kuuluttava."""
    tasot = []

    async def nosta(*_a):
        pass

    async def vika(*_a):
        raise AaniVirhe("ei vastaa")

    def ei_virtaa(*_a):
        raise AaniVirhe("ei aukea")
    k = Kuuluttaja("t", lambda: "nielu", nosta, vika, lambda t, _v=None, **_l: tasot.append(t), ei_virtaa)
    k.lisaa(Kuulutus(laji, 70, [Aani(48000, 1, bytes(9600))]))
    await asyncio.wait({k._tehtava}, timeout=8)
    assert k._tehtava.done()
    assert (1.0 in tasot) is varatie, tasot
    await k.pysayta()


async def test_kayttajan_oma_saato_paattaa_kesken_jaaneen_palautuksen(talo, bluez, monkeypatch):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    k = talo.p.kaiuttimet[x["tunnus"]]

    async def ei_nyt():
        pass
    monkeypatch.setattr(k.kuuluttaja, "uusi_palautus", ei_nyt)
    k.vaimennus, k.palautus_kesken = 0.1, True
    await talo("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 40})
    assert (k.palautus_kesken, k.vaimennus, k.tieto.voimakkuus) == (False, 1.0, 40)


async def test_oma_taso_kesken_luvun(talo, bluez):
    """Nielun luku alkoi ennen palautusta ja päättyi sen jälkeen: vanha taso ei ole käyttäjän muutos."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    k = talo.p.kaiuttimet[x["tunnus"]]
    vanha = {"nimi": k.nielu, "voimakkuus": 90, "mykistetty": False}
    k.luettu = vanha
    await talo.p._tahdista_yksi(k, dict(vanha), k.tasoversio - 1)
    assert k.tieto.voimakkuus == 35


async def test_patkii_poistuu_itsestaan(talo, bluez, monkeypatch):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    k = talo.p.kaiuttimet[x["tunnus"]]
    monkeypatch.setattr("kaiuttimet.toisto.Toistin.patkii", lambda _s: True)
    await odota(lambda: (k.virhe or {}).get("koodi") == "aani_patkii", mita="pätkiminen näkyy")
    ensin = k.virhe
    await asyncio.sleep(1.3)
    assert k.virhe is ensin, "ilmoituksen aika ei saa vaihtua joka kierroksella"
    monkeypatch.setattr("kaiuttimet.toisto.Toistin.patkii", lambda _s: False)
    await odota(lambda: k.virhe is None, mita="ilmoitus poistuu")


@pytest.mark.parametrize("koodi", ["ei_vastaa", "aani_ei_valmis", "yhteys_katkesi", "varattu_toisella"])
async def test_yhteysvirhe_poistuu_kun_kaiutin_on_yhdistetty(talo, bluez, koodi):
    """Nikon video 27.12.2026: rivillä luki yhtä aikaa «Yhdistetty» ja «Kaiutin ei vastaa». Yritys päättyi virheeseen vasta, kun
    kaiutin oli jo itse palannut."""
    from kaiuttimet.virheet import Virhe
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    k = talo.p.kaiuttimet[x["tunnus"]]

    async def myohassa(_k):
        raise Virhe(koodi)
    talo.p._yhdista = myohassa
    await talo.p._yrita(k)
    assert k.virhe["koodi"] == koodi and k.tila == "yhdistetty"
    await odota(lambda: k.virhe is None, 4, "vanha virhe poistuu")
    assert (await talo.kaiutin(x["tunnus"]))["virhe"] is None


async def test_yhteysvirhe_jaa_kun_kaiutin_on_poissa(talo, bluez, monkeypatch):
    monkeypatch.setattr("kaiuttimet.palvelu.YRITYSVALIT", (60,))
    laite = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(laite, "Eteinen")
    k = talo.p.kaiuttimet[x["tunnus"]]
    bluez.katkea(laite)
    await odota(lambda: k.nielu is None, 5, "kaiutin poissa")
    await asyncio.sleep(2.2)
    assert k.tila != "yhdistetty" and k.virhe["koodi"] in ("ei_vastaa", "aani_ei_valmis")


async def test_liukusaadin_ei_kirjoita_levylle_joka_askeleella(talo, bluez, monkeypatch):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    k, n = talo.p.kaiuttimet[x["tunnus"]], []
    oikea = talo.p.varasto.tallenna
    monkeypatch.setattr(talo.p.varasto, "tallenna", lambda: (n.append(1), oikea()))
    for v in range(40, 70):
        k._maalta("voimakkuus", v)
        await asyncio.sleep(0.02)
    await odota(lambda: n, 5, "tallennettiin")
    await asyncio.sleep(1)
    assert len(n) == 1
    assert '"voimakkuus": 69' in talo.p.varasto.polku.read_text()
