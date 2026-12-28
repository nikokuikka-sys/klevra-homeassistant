"""Haku, liittäminen, pysyvyys, katkos ja paluu rajapinnan kautta."""

import asyncio
import json
import stat

import pytest
from conftest import Talo, odota
from tynka_bluez import Kaiutin

A, B, C = "00:00:5E:00:53:A1", "00:00:5E:00:53:B2", "00:00:5E:00:53:C3"


async def test_haku_vain_painalluksesta_ja_vain_aanilaitteet(talo, bluez):
    bluez.lisaa(Kaiutin(A, "Esimerkki 3"))
    bluez.lisaa(Kaiutin(B, "Puhelin", luokka=0x5A020C, uuid=()))
    await asyncio.sleep(2.5)
    assert not [k for k in bluez.kutsut if k[1] == "StartDiscovery"], "haku käynnistyi itsestään"
    koodi, o = await talo("POST", "haku", {"kesto_s": 10})
    assert koodi == 202
    tid = o["tehtava"]["id"]

    async def loytyi():
        t = (await talo("GET", f"tehtavat/{tid}"))[1]["tehtava"]
        return t["tulos"] and t["tulos"]["loydetyt"]
    assert [x["nimi"] for x in await odota(loytyi)] == ["Esimerkki 3"]
    assert bluez.suodatin == {"Transport": "bredr"}, "haku saa koskea vain perinteistä Bluetoothia (BLE-anturit)"
    assert (await talo("POST", "haku"))[1]["virhe"]["koodi"] == "kaynnissa"
    assert (await talo("DELETE", f"tehtavat/{tid}"))[1]["tehtava"]["tila"] == "peruttu"
    assert bluez.haku == {"/org/bluez/hci0": False}, "peruttu haku jäi päälle"


async def test_liita_nimea_ja_pysyvyys(talo, bluez, tmp_path):
    k = bluez.lisaa(Kaiutin(A, "Esimerkki 3"))
    x = await talo.lisaa(k, "Kylpyhuoneen kaiutin", "Kylpyhuone")
    assert (x["tila"], x["huone"], x["malli"], x["osoite_lyhyt"]) == ("yhdistetty", "Kylpyhuone", "Esimerkki 3", "53:A1"[-5:])
    assert x["halytys"]["kuuluu"] is True
    polku = "/org/bluez/hci0/dev_" + A.replace(":", "_")
    assert bluez.tunnetut[polku]["Trusted"] is True
    koodi, o = await talo("PATCH", f"kaiuttimet/{x['tunnus']}", {"nimi": "Uusi nimi", "voimakkuus": 22, "viive_ms": 150})
    assert koodi == 200
    assert (o["kaiutin"]["tunnus"], o["kaiutin"]["soitin"]["tunnus"]) == (x["tunnus"], x["soitin"]["tunnus"]), "nimen vaihto loi uuden soittimen"
    tiedosto = talo.asetukset.data / "kaiuttimet.json"
    assert stat.S_IMODE(tiedosto.stat().st_mode) == 0o600
    await talo.kiinni()

    toinen = await Talo(talo.asetukset.data, talo.asetukset.ma_osoite).auki()
    try:
        await odota(lambda: toinen.p.kaiuttimet[x["tunnus"]].tila == "yhdistetty")
        y = await toinen.kaiutin(x["tunnus"])
        assert (y["nimi"], y["voimakkuus"], y["viive_ms"], y["soitin"]["tunnus"]) == ("Uusi nimi", 22, 150, x["soitin"]["tunnus"])
        assert (await toinen.p.ohjaus.nielut())[A]["voimakkuus"] == 22
    finally:
        await toinen.kiinni()
    await talo.auki()


async def test_rikkinainen_tiedosto_palautuu_varakopiosta(talo, bluez):
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "E")), "Yksi")
    await talo("PATCH", f"kaiuttimet/{x['tunnus']}", {"huone": "Eteinen"})
    (talo.asetukset.data / "kaiuttimet.json").write_text('{"kaiutt')
    talo.p.varasto.kaiuttimet = {}
    talo.p.varasto.lataa()
    assert list(talo.p.varasto.kaiuttimet) == [x["tunnus"]]


async def test_kaksi_samannimista(talo, bluez):
    a, b = bluez.lisaa(Kaiutin(A, "Esimerkki 3")), bluez.lisaa(Kaiutin(B, "Esimerkki 3"))
    x = await talo.lisaa(a, "Kaiutin")
    t = await talo("POST", "kaiuttimet", {"osoite": B, "nimi": "Kaiutin"})
    assert (t[0], t[1]["virhe"]["koodi"]) == (409, "sovitin_taynna"), "toinen kaiutin samaan sovittimeen vaatii vahvistuksen"
    y = await talo.lisaa(b, "Kaiutin", ylita_suositus=True)
    assert x["tunnus"] != y["tunnus"] and x["soitin"]["tunnus"] != y["soitin"]["tunnus"]
    assert {x["osoite_lyhyt"], y["osoite_lyhyt"]} == {"53:A1", "53:B2"}
    tila = (await talo("GET", "tila"))[1]
    assert "pätkiä" in tila["sovittimet"][0]["huomautus"]
    await talo("PATCH", f"kaiuttimet/{y['tunnus']}", {"voimakkuus": 11})
    n = await talo.p.ohjaus.nielut()
    assert (n[A]["voimakkuus"], n[B]["voimakkuus"]) == (35, 11), "voimakkuus meni väärään kaiuttimeen"
    assert (await talo("POST", "kaiuttimet", {"osoite": B, "nimi": "x"}))[1]["virhe"]["koodi"] == "on_jo"


@pytest.mark.parametrize("vika,koodi", [({"varattu": True}, "varattu_toisella"), ({"torjuu": True}, "paritus_epaonnistui"), ({"aani": False}, "aani_ei_valmis")])
async def test_liittaminen_epaonnistuu_selkokielella(talo, bluez, vika, koodi, monkeypatch):
    monkeypatch.setattr("kaiuttimet.palvelu.AANI_ODOTUS_S", 2)
    k = bluez.lisaa(Kaiutin(A, "Esimerkki 3"))
    await talo.p.hae(1).ajo
    for a, b in vika.items():
        setattr(k, a, b)
    t = await talo.valmis(await talo("POST", "kaiuttimet", {"osoite": A, "nimi": "Kaiutin"}))
    assert (t["tila"], t["virhe"]["koodi"]) == ("virhe", koodi)
    teksti = json.dumps(t, ensure_ascii=False)
    assert "org.bluez" not in teksti and "br-connection" not in teksti and "Page" not in teksti
    if koodi != "aani_ei_valmis":
        assert "Unohda" in t["virhe"]["ohje"] and "paritustilaan" in t["virhe"]["ohje"]
    assert (await talo("GET", "tila"))[1]["kaiuttimet"] == [], "epäonnistunut kaiutin jäi listalle"
    assert not bluez.tunnetut, "epäonnistunut paritus jäi BlueZiin"


@pytest.mark.parametrize("vika", [{}, {"katkoo": 1}, {"katkoo": 2}, {"kesken": 2}])
async def test_aaniyhteys_avataan_parituksen_jalkeen(talo, bluez, vika):
    """Oikea koti 27.12.2026: paritus jätti laitteen «yhdistetyksi» ilman ääntä, Connect jäi kutsumatta ja kaiutin katkaisi yhteyden."""
    x = await talo.lisaa(bluez.lisaa(Kaiutin(A, "Esimerkki 3", **vika)), "Kylpyhuone")
    assert (await talo.kaiutin(x["tunnus"]))["tila"] == "yhdistetty"
    assert [c for c in bluez.kutsut if c[1] == "Connect"], "ääniyhteyttä ei avattu"


async def test_toistuva_katkaisu_kerrotaan_oikein(talo, bluez):
    k = bluez.lisaa(Kaiutin(A, "Esimerkki 3", katkoo=99))
    await talo.p.hae(1).ajo
    t = await talo.valmis(await talo("POST", "kaiuttimet", {"osoite": A, "nimi": "Kaiutin"}))
    assert t["virhe"]["koodi"] == "yhteys_katkesi" and "toiseen laitteeseen" not in t["virhe"]["viesti"]
    assert not bluez.tunnetut and k.katkoo == 96


async def test_haun_peruutus_heti_alussa_pysayttaa_radion(talo, bluez):
    """Peruutus osuu hetkeen, jolloin BlueZ on jo aloittanut haun mutta vastaus on matkalla."""
    tid = (await talo("POST", "haku", {"kesto_s": 60}))[1]["tehtava"]["id"]
    while not any(bluez.haku.values()):
        await asyncio.sleep(0)
    await talo("DELETE", f"tehtavat/{tid}")
    await odota(lambda: not any(bluez.haku.values()), 3, "haku jäi käyntiin")


async def test_jumissa_oleva_haku_vapauttaa_radion(talo, bluez, monkeypatch):
    """Lopetus ei onnistu: haun peruminen palaa silti, ja lopetusta jatketaan taustalla."""
    from kaiuttimet import bluez as B
    monkeypatch.setattr(B, "LOPETUS_KATTO_S", 0.3)
    t = talo.p.hae(60)
    await odota(lambda: any(bluez.haku.values()) and not bluez.haku_alkaa, 3, "haku käy")
    bluez.haku_alkaa.add("/org/bluez/hci0")
    t.ajo.cancel()
    await asyncio.wait([t.ajo], timeout=2)
    assert t.ajo.done() and any(bluez.haku.values())
    bluez.haku_alkaa.clear()
    await odota(lambda: not any(bluez.haku.values()), 3, "haku jäi käyntiin")


async def test_haku_pysahtyy_vaikka_bluez_on_varattu(talo, bluez):
    """BlueZ torjuu lopetuksen vielä kerran, ja koko lisäosan sammutus voi perua haun toisen kerran."""
    t = talo.p.hae(60)
    await odota(lambda: any(bluez.haku.values()) and not bluez.haku_alkaa, 3, "haku käy")
    bluez.haku_alkaa.add("/org/bluez/hci0")
    t.ajo.cancel()
    await asyncio.sleep(0.2)
    t.ajo.cancel()
    await asyncio.sleep(0.2)
    bluez.haku_alkaa.clear()
    await odota(lambda: not any(bluez.haku.values()), 3, "haku jäi käyntiin")


async def test_agentti_hylkaa_vieraan(talo, bluez):
    bluez.lisaa(Kaiutin(A, "Esimerkki 3"))
    await talo.p.hae(1).ajo
    bluez.kysy_agentilta = "/org/bluez/hci0/dev_VIERAS"
    t = await talo.valmis(await talo("POST", "kaiuttimet", {"osoite": A, "nimi": "K"}))
    assert t["virhe"]["koodi"] == "paritus_epaonnistui"
    assert not [k for k in bluez.kutsut if k[1] == "RequestDefaultAgent"]


async def test_katkos_ja_paluu(talo, bluez):
    k = bluez.lisaa(Kaiutin(A, "Esimerkki 3"))
    x = await talo.lisaa(k, "Eteinen")
    k.virta = False
    bluez.katkea(k)
    await odota(lambda: talo.p.kaiuttimet[x["tunnus"]].tila != "yhdistetty")
    y = await odota(lambda: _virheellinen(talo, x["tunnus"]), mita="virhe näkyy")
    assert y["halytys"] == {"kuuluu": False, "syy": "ei_tavoitettavissa", "selite": "Ei tavoitettavissa, hälytys ei kuulu tästä kaiuttimesta."}
    assert "yhteydessä toiseen laitteeseen" in y["virhe"]["viesti"]
    tila = (await talo("GET", "tila"))[1]
    assert tila["halytys"] == {"kaikki_kuuluvat": False, "ei_kuulu": [x["tunnus"]], "palo_kaynnissa": False, "vesi_kaynnissa": False}
    assert len(tila["kaiuttimet"]) == 1, "katkennut kaiutin katosi listalta"

    async def harvenee():
        return ((await talo.kaiutin(x["tunnus"]))["uusi_yritys_s"] or 0) >= 3
    await odota(harvenee, mita="yritysten väli harvenee (testissä 1, 2, 4 s)")
    assert len([c for c in bluez.kutsut if c[1] == "Connect"]) >= 3, "ei yrittänyt itse uudelleen"
    k.virta = True
    await odota(lambda: talo.p.kaiuttimet[x["tunnus"]].tila == "yhdistetty", mita="paluu itsestään")
    assert (await talo.kaiutin(x["tunnus"]))["virhe"] is None


async def _virheellinen(talo, tunnus):
    y = await talo.kaiutin(tunnus)
    return y if y["tila"] == "ei_tavoitettavissa" and y["virhe"] else None


async def test_katkaise_unohda(talo, bluez):
    k = bluez.lisaa(Kaiutin(A, "Esimerkki 3"))
    x = await talo.lisaa(k, "Eteinen")
    o = (await talo("POST", f"kaiuttimet/{x['tunnus']}/katkaise"))[1]["kaiutin"]
    assert (o["tila"], o["halytys"]["kuuluu"]) == ("katkaistu", False)
    n = len(bluez.kutsut)
    await asyncio.sleep(3)
    assert "Connect" not in [c[1] for c in bluez.kutsut[n:]], "katkaistu yhdistettiin itsestään"
    assert (await talo("POST", f"kaiuttimet/{x['tunnus']}/kokeile"))[1]["virhe"]["koodi"] == "ei_yhteytta"
    assert (await talo.valmis(await talo("POST", f"kaiuttimet/{x['tunnus']}/yhdista")))["tila"] == "valmis"
    assert (await talo("DELETE", f"kaiuttimet/{x['tunnus']}"))[1]["virhe"]["koodi"] == "vahvista"
    assert (await talo("DELETE", f"kaiuttimet/{x['tunnus']}", {"vahvistus": True})) == (200, {"poistettu": x["tunnus"]})
    assert not bluez.tunnetut
    assert (await talo("GET", f"kaiuttimet/{x['tunnus']}"))[0] == 404


async def test_kaiuttimen_omat_napit(talo, bluez):
    from tynka_bluez import pactl
    k = bluez.lisaa(Kaiutin(A, "Esimerkki 3"))
    x = await talo.lisaa(k, "Eteinen")
    pactl("set-sink-volume", k.nielu, "61%")

    async def nakyy():
        return (await talo.kaiutin(x["tunnus"]))["voimakkuus"] == 61
    await odota(nakyy, mita="kaiuttimesta tehty muutos näkyy")
