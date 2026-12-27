"""Kuulutukset: kaikista kaiuttimista, mykistettynäkin, musiikin yli, ja tasot palautuvat."""

import array
import asyncio
import io
import math
import wave

import pytest
from conftest import Kuuntelija, odota
from test_soitin import A, koti, liitetty  # noqa: F401
from tynka_bluez import Kaiutin

B = "00:00:5E:00:53:B2"


def puhe(s=1.0, hz=300, taajuus=16000):
    k = io.BytesIO()
    with wave.open(k, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(taajuus)
        w.writeframes(array.array("h", [int(20000 * math.sin(2 * math.pi * hz * i / taajuus)) for i in range(int(s * taajuus))]).tobytes())
    return k.getvalue()


def voima(data, hz, taajuus=48000):
    """Yhden taajuuden taso (Goertzel), jotta musiikki ja kuulutus erottuvat samasta nauhoituksesta."""
    a = array.array("h", bytes(data[:len(data) - len(data) % 2]))
    c = 2 * math.cos(2 * math.pi * hz / taajuus)
    s1 = s2 = 0.0
    for x in a:
        s1, s2 = x + c * s1 - s2, s1
    return math.sqrt(max(0, s1 * s1 + s2 * s2 - c * s1 * s2)) / max(1, len(a)) * 2


def huippuvoima(data, hz):
    """Suurin taso 0,1 s ikkunoissa: pitkässä pätkässä tahdistuksen pienet korjaukset kumoaisivat taajuuden.
    Puheen jyrkkä alku vuotaa muihin taajuuksiin noin 450 verran, vaimennettukin musiikki olisi 2400."""
    return max(voima(data[i:i + 9600], hz) for i in range(0, len(data) - 9600, 9600))


async def taso(talo, osoite=A):
    n = (await talo.p.ohjaus.nielut())[osoite]
    return n["voimakkuus"], n["mykistetty"]


async def test_sauna_kuuluu_mykistettyna_ja_hiljaa_ja_tasot_palautuvat(talo, bluez):
    k = bluez.lisaa(Kaiutin(A, "E"))
    x = await talo.lisaa(k, "Kylpyhuone")
    await talo("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 3, "mykistetty": True})
    async with Kuuntelija(k) as n:
        koodi, o = await talo("POST", "kuulutus", data=puhe(), params={"laji": "sauna"}, headers={"Content-Type": "audio/wav"})
        assert (koodi, o["kaiuttimet"][0]["kuuluu"]) == (200, True)
        await odota(lambda: voima(n.data[-9600:], 300) > 500, mita="puhe kuuluu")
        assert await taso(talo) == (45, False)

        async def palautui():
            return await taso(talo) == (3, True)
        await odota(palautui, mita="taso palautuu")
    y = await talo.kaiutin(x["tunnus"])
    assert (y["voimakkuus"], y["mykistetty"]) == (3, True)


async def test_palo_kaikista_ja_katkennut_nakyy(talo, bluez):
    a, b = bluez.lisaa(Kaiutin(A, "E")), bluez.lisaa(Kaiutin(B, "E"))
    x = await talo.lisaa(a, "Kylpyhuone")
    y = await talo.lisaa(b, "Eteinen", ylita_suositus=True)
    b.virta = False
    bluez.katkea(b)
    await odota(lambda: talo.p.kaiuttimet[y["tunnus"]].tila != "yhdistetty")
    # Palo ohittaa rajauksen: aina kaikki.
    koodi, o = await talo("POST", "kuulutus", {"laji": "palo", "kaiuttimet": [x["tunnus"]]})
    rivit = {r["tunnus"]: r for r in o["kaiuttimet"]}
    assert koodi == 200 and rivit[x["tunnus"]]["kuuluu"] is True
    assert rivit[y["tunnus"]]["kuuluu"] is False
    assert rivit[y["tunnus"]]["selite"] == "Ei tavoitettavissa, hälytys ei kuulu tästä kaiuttimesta."
    assert (await talo("POST", "haku"))[1]["virhe"]["koodi"] == "kaynnissa"

    async def ylhaalla(osoite=A):
        return await taso(talo, osoite) == (100, False)
    await odota(ylhaalla, mita="palon taso")
    # Muu kuulutus ei mene palon ohi, eikä voimakkuuden säätö laske tasoa kesken palon.
    r = (await talo("POST", "kuulutus", {"laji": "sauna"}))[1]["kaiuttimet"]
    assert r[0]["kuuluu"] is False
    await talo("PATCH", f"kaiuttimet/{x['tunnus']}", {"voimakkuus": 10, "mykistetty": True})
    await asyncio.sleep(5.5)      # hälytysääni on jo loppunut
    assert await ylhaalla(), "taso laski palokuulutusten välissä"
    # Palaava kaiutin tulee hälytykseen mukaan itsestään.
    b.virta = True
    await odota(lambda: b.moduuli and talo.p.kaiuttimet[y["tunnus"]].nielu, mita="kaiutin palasi")
    await odota(lambda: ylhaalla(B), mita="palannut kaiutin hälyttää")
    assert (await talo("POST", "palo/ohi"))[1] == {"palo_kaynnissa": False}

    async def palautui():
        return await taso(talo) == (10, True) and await taso(talo, B) == (35, False)
    await odota(palautui, mita="tasot palautuvat palon jälkeen")


async def test_palovaihe_paattyy_itsestaan(talo, bluez, monkeypatch):
    monkeypatch.setattr("kaiuttimet.palvelu.PALO_PITO_S", 1)
    await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Eteinen")
    await talo("POST", "kuulutus", {"laji": "palo"})

    async def ohi():
        return not (await talo("GET", "tila"))[1]["halytys"]["palo_kaynnissa"] and await taso(talo) == (35, False)
    await odota(ohi, mita="palovaihe päättyy aikarajaan")


async def test_palo_keskeyttaa_muun_kuulutuksen(talo, bluez):
    k = bluez.lisaa(Kaiutin(A, "E"))
    await talo.lisaa(k, "Eteinen")
    await talo("POST", "kuulutus", data=puhe(8), params={"laji": "muu"}, headers={"Content-Type": "audio/wav"})
    async with Kuuntelija(k) as n:
        await odota(lambda: voima(n.data[-9600:], 300) > 200, mita="puhe alkoi")
        await talo("POST", "kuulutus", {"laji": "palo"})
        await odota(lambda: voima(n.data[-9600:], 3000) > 5000, 3, "palohälytys kuuluu heti")
        assert voima(n.data[-4800:], 300) < 200


@pytest.mark.parametrize("laji,osuus", [("muu", (0.05, 0.4)), ("palo", (0, 0.02))])
async def test_musiikki_vaimenee_ja_palaa(koti, bluez, laji, osuus):  # noqa: F811
    k, x = await liitetty(koti, bluez)
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 30))
    async with Kuuntelija(k) as n:
        await odota(lambda: voima(n.data[-9600:], 440) > 12000, mita="musiikki soi")
        koodi, _o = await koti("POST", "kuulutus", data=puhe(3), params={"laji": laji, "voimakkuus": "100"}, headers={"Content-Type": "audio/wav"})
        assert koodi == 200
        await odota(lambda: voima(n.data[-9600:], 300) > 5000, 10, "puhe kuuluu musiikin yli")
        await asyncio.sleep(0.4)
        suhde = voima(n.data[-19200:], 440) / 16000
        assert osuus[0] <= suhde <= osuus[1], f"musiikin taso kuulutuksen aikana {suhde:.2f}"
        if laji == "palo":
            await asyncio.sleep(4)
            assert voima(n.data[-9600:], 440) < 300, "musiikki palasi kesken palovaiheen"
            await koti("POST", "palo/ohi")
        await odota(lambda: voima(n.data[-9600:], 440) > 12000, mita="musiikki palaa")
    soitto.cancel()


async def test_kelvoton_aani_ja_laji(talo, bluez):
    ots = {"Content-Type": "audio/wav"}
    for data, p in ((b"ei wav", {"laji": "muu"}), (puhe(61, taajuus=8000), {"laji": "muu"}), (puhe(), {"laji": "juhla"}),
                    (puhe(), {"laji": "muu", "voimakkuus": "900"})):
        koodi, o = await talo("POST", "kuulutus", data=data, params=p, headers=ots)
        assert (koodi, o["virhe"]["koodi"]) == (400, "vaara_pyynto")
    assert not talo.p.palo_asti, "kelvoton pyyntö käynnisti palovaiheen"


async def test_mykistetyn_kaiuttimen_musiikki_ei_kuulu_kuulutuksen_alta(koti, bluez):  # noqa: F811
    k, x = await liitetty(koti, bluez)
    await koti("PATCH", f"kaiuttimet/{x['tunnus']}", {"mykistetty": True})
    soitto = asyncio.create_task(koti.ma.soita(x["soitin"]["tunnus"], 30))
    await odota(lambda: koti.p.kaiuttimet[x["tunnus"]].soitin.soi)
    await asyncio.sleep(1.5)
    async with Kuuntelija(k) as n:
        await koti("POST", "kuulutus", data=puhe(3), params={"laji": "sauna", "voimakkuus": "100"}, headers={"Content-Type": "audio/wav"})
        await odota(lambda: voima(n.data[-9600:], 300) > 5000, 10, "puhe kuuluu")
        await asyncio.sleep(3.5)
    assert huippuvoima(n.data, 440) < 1000, "mykistetty musiikki kuului kuulutuksen aikana"
    soitto.cancel()
