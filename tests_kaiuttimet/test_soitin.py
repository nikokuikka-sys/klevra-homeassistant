"""Oikea aiosendspin-palvelin Music Assistantin tilalla: itsestään tehty paritus, toisto, voimakkuus, nimi ja viive."""

import array
import asyncio
import math

import aiohttp
import pytest
from aiosendspin.models.types import PairMethod
from aiosendspin.noise.keys import Identity
from aiosendspin.noise.pairing import PairingAttempt
from aiosendspin.noise.pairing_token import decode_psk_token
from aiosendspin.noise.trust_store import InMemoryServerPairingStore
from aiosendspin.server import AudioFormat, SendspinServer
from conftest import Kuuntelija, Talo, odota, vapaa_portti
from tynka_bluez import Kaiutin

A = "00:00:5E:00:53:A1"
ROOLI = "_ohf_local_pairing@v1_support"


class Palvelin:
    """Tekee saman kuin Music Assistantin LocalAutoPairer: lukee tunnisteen soittimen portista ja parittaa."""

    isanta = "127.0.0.1"

    async def auki(self, portti, identiteetti=None, varasto=None):
        self.identiteetti = identiteetti or Identity.generate()
        self.varasto = varasto or InMemoryServerPairingStore()
        self.api = SendspinServer(asyncio.get_running_loop(), self.identiteetti, "Testi", pairing_store=self.varasto)
        self.paritukset = 0
        self.portit = []
        self.api.add_event_listener(lambda _s, _t: None)
        await self.api.start_server(port=portti, host=self.isanta, discover_clients=False)
        self.tyo = asyncio.create_task(self._parita())
        return self

    async def _parita(self):
        while True:
            for c in list(self.api.clients):
                tuki = c.info_or_none.application_objects.get(ROOLI) if c.info_or_none and c.is_connected else None
                if tuki and not c.is_paired:
                    self.portit.append(tuki["port"])
                    async with aiohttp.ClientSession() as s, s.get(f"http://{self.isanta}:{tuki['port']}/") as v:
                        t = decode_psk_token((await v.text()).strip())
                    assert t.client_id == c.client_id
                    await self.api.initiate_pairing(c.client_id, PairingAttempt(PairMethod.PAIRING_PSK, client_id=t.client_id, pairing_psk=t.pairing_psk))
                    self.paritukset += 1
            await asyncio.sleep(0.1)

    def asiakas(self, tunnus):
        c = self.api.get_client(tunnus)
        return c if c and c.is_connected and c.is_paired and c.roles_by_family("player") else None

    async def soita(self, tunnus, sekuntia, hz=440, taso=16000):
        """Lähetä siniaalto; palauttaa hetken, jolloin sen pitää alkaa kuulua."""
        virta = self.asiakas(tunnus).group.start_stream()
        self.virta = virta
        muoto = AudioFormat(sample_rate=48000, bit_depth=16, channels=2)
        n, alku = 0, None
        for _ in range(int(sekuntia * 10)):
            pala = array.array("h")
            for i in range(n, n + 4800):
                x = int(taso * math.sin(2 * math.pi * hz * i / 48000))
                pala += array.array("h", (x, x))
            n += 4800
            virta.prepare_audio(pala.tobytes(), muoto)
            t = await virta.commit_audio()
            alku = alku or t
            await virta.sleep_to_limit_buffer(1_500_000)
        return alku

    async def kiinni(self):
        self.tyo.cancel()
        await self.api.close()


@pytest.fixture
async def koti(tmp_path, bluez):
    portti = vapaa_portti()
    ma = await Palvelin().auki(portti)
    t = await Talo(tmp_path / "data", f"ws://127.0.0.1:{portti}/sendspin").auki()
    t.ma, t.ma_portti = ma, portti
    yield t
    await t.kiinni()
    await t.ma.kiinni()


async def liitetty(koti, bluez, osoite=A, nimi="Kylpyhuone"):
    k = bluez.lisaa(Kaiutin(osoite, "Esimerkki 3"))
    x = await koti.lisaa(k, nimi)
    await odota(lambda: koti.ma.asiakas(x["soitin"]["tunnus"]), mita="Music Assistant sai soittimen")
    await odota(lambda: koti.ma.asiakas(x["soitin"]["tunnus"]).available, mita="soitin valmis")
    # Nauhoitus on nielun voimakkuuden jälkeen, joten täysi taso, jotta luvut ovat vertailukelpoisia.
    await koti("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 100})
    return k, x


async def test_paritus_itsestaan_ja_tunniste_suljetaan(koti, bluez):
    _k, x = await liitetty(koti, bluez)
    assert koti.ma.paritukset == 1
    y = await koti.kaiutin(x["tunnus"])
    # Integraatio tunnistaa kaiuttimen näistä: palvelimen näkemä = rajapinnan palauttama.
    (c,) = koti.ma.api.clients
    assert (c.client_id, c.info.device_info.manufacturer, c.info.device_info.product_name) == (
        y["soitin"]["tunnus"], y["soitin"]["valmistaja"], y["soitin"]["malli"])
    assert y["tunnus"] in y["soitin"]["malli"]
    assert y["soitin"]["yhdistetty"] is True
    assert (await koti("GET", "tila"))[1]["musiikki"]["tila"] == "yhdistetty"

    async def suljettu():
        try:
            async with koti.http.get(f"http://127.0.0.1:{koti.ma.portit[0]}/"):
                return False
        except aiohttp.ClientError:
            return True
    await odota(suljettu, mita="paritustunniste ei ole enää luettavissa")


async def test_tunniste_vain_omalta_laitteelta(koti, bluez, monkeypatch):
    koti.asetukset.omat = ("127.0.0.9",)
    k = bluez.lisaa(Kaiutin(A, "E"))
    koti.ma.tyo.cancel()
    x = await koti.lisaa(k, "Eteinen")
    c = await odota(lambda: koti.ma.api.get_client(x["soitin"]["tunnus"]), mita="soitin yhdistyi")
    portti = c.info_or_none.application_objects[ROOLI]["port"]
    async with koti.http.get(f"http://127.0.0.1:{portti}/") as v:
        assert v.status == 403
        assert "SP:" not in await v.text()
    monkeypatch.setattr("kaiuttimet.verkko.omat_osoitteet", lambda: {"127.0.0.1"})      # Docker vaihtoi Music Assistantin osoitteen omaksi
    async with koti.http.get(f"http://127.0.0.1:{portti}/") as v:
        assert v.status == 200 and "SP:" in await v.text()


async def test_aani_kuuluu_ajallaan_ja_loppu_ei_leikkaudu(koti, bluez):
    k, x = await liitetty(koti, bluez)
    async with Kuuntelija(k) as n:
        alku = await koti.ma.soita(x["soitin"]["tunnus"], 4)
        await odota(lambda: koti.p.kaiuttimet[x["tunnus"]].soitin.toistin.tahdistusvirhe_us is not None)
        assert (await koti.kaiutin(x["tunnus"]))["soi"] is True
        virheet = []
        for _ in range(5):
            await asyncio.sleep(0.1)
            if (v := koti.p.kaiuttimet[x["tunnus"]].soitin.toistin.tahdistusvirhe_us) is not None:
                virheet.append(abs(v))
        assert virheet and max(virheet) < 10_000, f"tahdistus {virheet} µs"
        # Palvelin lopettaa virran vähän ennen kuin viimeinen sana on kuulunut: loppu soitetaan silti.
        await asyncio.sleep(max(0, (alku + 4_000_000 - 300_000 - koti.ma.api.clock.now_us()) / 1e6))
        await koti.ma.asiakas(x["soitin"]["tunnus"]).group.stop()
        await asyncio.sleep(1.2)
    assert 3.85 <= n.kesto_yli(3000) <= 4.15, f"kuului {n.kesto_yli(3000):.2f} s neljästä"


async def test_tauko_hiljentaa_heti(koti, bluez):
    k, x = await liitetty(koti, bluez)
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 20))
    async with Kuuntelija(k) as n:
        await odota(lambda: n.huippu() > 3000, mita="ääni alkaa")
        await asyncio.sleep(0.5)
        soitto.cancel()
        await koti.ma.asiakas(x["soitin"]["tunnus"]).group.stop()
        await asyncio.sleep(0.9)
        kohta = len(n.data) - len(n.data) % 2
        await asyncio.sleep(0.6)
    assert n.huippu(kohta) < 100, "ääni jatkui tauon jälkeen"


async def test_voimakkuus_kumpaankin_suuntaan(koti, bluez):
    k, x = await liitetty(koti, bluez)
    rooli = koti.ma.asiakas(x["soitin"]["tunnus"]).roles_by_family("player")[0]
    rooli.set_player_volume(63)

    async def perilla():
        return (await koti.kaiutin(x["tunnus"]))["voimakkuus"] == 63 and (await koti.p.ohjaus.nielut())[A]["voimakkuus"] == 63
    await odota(perilla, mita="Music Assistant → kaiutin")
    await koti("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 27, "mykistetty": True})
    await odota(lambda: (rooli.volume, rooli.muted) == (27, True), mita="kaiutin → Music Assistant")


@pytest.mark.parametrize("mista", ("ma", "sivu"))
async def test_viiveen_muutos_kohdistaa_soiton_heti(koti, bluez, mista):
    """Music Assistantin SET_OUTPUT_DELAY ja lisäosan sivu: sama polku, ja soittoaika on jo siirtynyt, kun kohdistus pyydetään."""
    _k, x = await liitetty(koti, bluez)
    s = koti.p.kaiuttimet[x["tunnus"]].soitin
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 20))
    await odota(lambda: s.toistin.kaynnissa, mita="ääni alkaa")
    ennen, kutsut, oma = s.toistin.soittoaika(10**12), [], s.toistin.kohdista
    s.toistin.kohdista = lambda: (kutsut.append(ennen - s.toistin.soittoaika(10**12)), oma())
    if mista == "ma":
        koti.ma.asiakas(x["soitin"]["tunnus"]).roles_by_family("player")[0].set_output_delay(60)
    else:
        await koti("PATCH", f"kaiuttimet/{x['tunnus']}", {"viive_ms": 60})
    await odota(lambda: kutsut, mita="kohdistus")
    assert len(kutsut) == 1 and abs(kutsut[0] - 60_000) < 5_000
    await odota(lambda: s.tieto.viive_ms == 60, mita="viive talteen")
    await asyncio.sleep(1)
    assert s.toistin.kaynnissa and abs(s.toistin.tahdistusvirhe_us) < 15_000
    soitto.cancel()


async def test_nimen_vaihto_ei_luo_uutta_soitinta(koti, bluez):
    _k, x = await liitetty(koti, bluez)
    await koti("PATCH", f"kaiuttimet/{x['tunnus']}", {"nimi": "Sauna", "viive_ms": 120})
    c = koti.ma.asiakas(x["soitin"]["tunnus"])
    await odota(lambda: c.name == "Sauna", mita="nimi perillä")
    await odota(lambda: c.roles_by_family("player")[0].output_delay_ms == 120, mita="viive perillä")
    assert len(koti.ma.api.clients) == 1


async def test_katkos_irrottaa_soittimen_ja_paluu_ilman_uutta_paritusta(koti, bluez):
    k, x = await liitetty(koti, bluez)
    k.virta = False
    bluez.katkea(k)
    await odota(lambda: koti.ma.asiakas(x["soitin"]["tunnus"]) is None, mita="soitin poistui Music Assistantista")
    k.virta = True
    await odota(lambda: koti.ma.asiakas(x["soitin"]["tunnus"]), mita="soitin palasi")
    assert koti.ma.paritukset == 1
    assert len(koti.ma.api.clients) == 1


async def test_katkenneen_aani_ei_siirry_toiseen_huoneeseen(koti, bluez):
    a, x = await liitetty(koti, bluez)
    b = bluez.lisaa(Kaiutin("00:00:5E:00:53:B2", "Esimerkki 3"))
    await koti.lisaa(b, "Eteinen", ylita_suositus=True)
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 20))
    async with Kuuntelija(a) as na:
        await odota(lambda: na.huippu() > 3000, mita="A soi")
    async with Kuuntelija(b) as nb:
        a.virta = False
        bluez.katkea(a)
        await asyncio.sleep(2)
    soitto.cancel()
    await asyncio.gather(soitto, return_exceptions=True)
    assert nb.huippu() < 100, "kylpyhuoneen ääni kuului eteisestä"


async def test_palvelin_kaynnistyy_uudelleen(koti, bluez, tmp_path):
    _k, x = await liitetty(koti, bluez)
    vanha = koti.ma
    await vanha.kiinni()
    await odota(lambda: not koti.p.kaiuttimet[x["tunnus"]].soitin.yhdistetty, mita="katkos huomattu")
    assert "Music Assistant" in (await koti("GET", "tila"))[1]["musiikki"]["selite"]
    koti.ma = await Palvelin().auki(koti.ma_portti, vanha.identiteetti, vanha.varasto)
    await odota(lambda: koti.ma.asiakas(x["soitin"]["tunnus"]), 20, "soitin palasi itsestään")
    assert koti.ma.paritukset == 0
