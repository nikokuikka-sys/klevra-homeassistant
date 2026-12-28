"""Sivu oikeassa selaimessa puhelimen levyisenä. KUVAT=<kansio> tallentaa kuvat."""

import asyncio
import os
from pathlib import Path

import pytest
from conftest import odota
from playwright.async_api import async_playwright, expect
from test_soitin import A, koti  # noqa: F401
from tynka_bluez import Kaiutin

B = "00:00:5E:00:53:B2"


@pytest.fixture
async def sivu(koti):  # noqa: F811
    async with async_playwright() as pw:
        selain = await pw.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        k = await selain.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, locale="fi-FI",
                                     color_scheme="dark" if os.environ.get("TUMMA") else "light")
        s = await k.new_page()
        s.virheet = []
        s.on("pageerror", lambda e: s.virheet.append(str(e)))
        await s.goto(koti.osoite + "/")
        yield s
        assert not s.virheet, s.virheet
        await selain.close()


async def kuva(s, nimi):
    leveys = await s.evaluate("document.documentElement.scrollWidth")
    assert leveys <= 390, f"sivu vuotaa yli puhelimen leveyden: {leveys}"
    if k := os.environ.get("KUVAT"):
        Path(k).mkdir(parents=True, exist_ok=True)
        await s.wait_for_timeout(250)
        await s.screenshot(path=f"{k}/{nimi}{'-tumma' if os.environ.get('TUMMA') else ''}.png")


async def test_koko_polku(koti, bluez, sivu):  # noqa: F811
    s = sivu
    a = bluez.lisaa(Kaiutin(A, "Esimerkki 3"))
    b = bluez.lisaa(Kaiutin(B, "Esimerkki <b>3</b>"))
    b.rssi = -85
    await expect(s.get_by_text("Ei vielä kaiuttimia")).to_be_visible()
    await kuva(s, "01-tyhja")
    await s.get_by_role("button", name="Lisää kaiutin").click()
    await expect(s.get_by_text("Unohda tai Katkaise")).to_be_visible()
    await kuva(s, "02-paritustila")
    await s.get_by_role("button", name="Valo vilkkuu, etsi kaiutin").click()
    await expect(s.get_by_text("Tunniste 53:A1")).to_be_visible(timeout=8000)
    assert await s.locator("dialog b").count() == 0, "kaiuttimen nimi tulkittiin HTML:ksi"
    await kuva(s, "03-haku")
    await s.get_by_role("button", name="Tunniste 53:A1").click()
    liita = s.get_by_role("button", name="Liitä kaiutin")
    await expect(liita).to_be_disabled()
    await s.get_by_role("textbox", name="Nimi").fill("Kylpyhuoneen kaiutin")
    await s.get_by_role("textbox", name="Huone").fill("Kylpyhuone")
    await kuva(s, "04-nimi")
    # Kaiutin onkin kiinni toisessa laitteessa: selvä ohje ja uusi yritys.
    a.varattu = True
    await liita.click()
    await expect(s.get_by_text("Kaiutin on ehkä yhteydessä toiseen laitteeseen.")).to_be_visible(timeout=8000)
    await kuva(s, "05-varattu")
    a.varattu = False
    await koti.p.hae(1).ajo                 # paritustilassa oleva kaiutin näkyy taas
    await s.get_by_role("button", name="Yritä uudelleen").click()
    await expect(s.get_by_text("Kylpyhuoneen kaiutin on valmis")).to_be_visible(timeout=15000)
    await kuva(s, "06-valmis")
    await s.get_by_role("button", name="Valmis").click()
    await expect(s.get_by_text("Yhdistetty", exact=True)).to_be_visible()
    await odota(lambda: next(iter(koti.p.kaiuttimet.values())).soitin.yhdistetty)
    bluez.akku["/org/bluez/hci0/dev_" + A.replace(":", "_")] = 80
    bluez.signaali("/org/bluez/hci0/dev_" + A.replace(":", "_"), "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as",
                   ["org.bluez.Battery1", {"Percentage": __import__("dbus_fast").Variant("y", 80)}, []])
    await expect(s.get_by_text("akku 80 %")).to_be_visible(timeout=8000)
    await expect(s.get_by_text("Music Assistantia")).to_have_count(0)
    await s.get_by_text("Asetukset", exact=True).click()
    await kuva(s, "07-kaiutin")

    async def odottava(reitti):
        v = await reitti.fetch()
        o = await v.json()
        o["kaiuttimet"][0].update(tila="ei_tavoitettavissa", uusi_yritys_s=230, odottaa_musiikkia=True,
                                  halytys={"kuuluu": False, "syy": "ei_tavoitettavissa", "selite": "Ei tavoitettavissa."})
        await reitti.fulfill(response=v, json=o)
    await s.route("**/api/v1/tila", odottava)
    await expect(s.get_by_text("noin 4 min kuluttua, ettei musiikki pätki toisessa kaiuttimessa. «Yhdistä nyt» ei odota.")).to_be_visible(timeout=15000)
    await s.unroute("**/api/v1/tila")
    await expect(s.get_by_text("«Yhdistä nyt» ei odota")).to_have_count(0, timeout=15000)
    await s.get_by_role("button", name="Äänen kunto").click()
    await expect(s.get_by_text("Ei vielä mitattu")).to_be_visible()
    await s.get_by_text("Kaikki luvut").click()
    teksti = await s.get_by_role("textbox", name="Kopioitava yhteenveto").input_value()
    assert "Radio takkusi: 0" in teksti and "Kylpy" not in teksti and "53:A1" not in teksti
    await kuva(s, "07b-kunto")
    await s.get_by_role("button", name="Kopioi tiedot").click()
    await expect(s.get_by_role("button", name="Kopioitu")).to_be_visible()
    await s.get_by_role("button", name="Sulje").click()
    # Voimakkuus liukusäätimestä kaiuttimeen asti.
    await s.get_by_role("slider").focus()
    await s.keyboard.press("End")

    async def taysi():
        return (await koti.p.ohjaus.nielut())[A]["voimakkuus"] == 100
    await odota(taysi, mita="liukusäädin ohjaa kaiutinta")
    # Toinen samanlainen samaan sovittimeen: selite ja oma valinta.
    x = b
    await koti.p.hae(1).ajo
    await s.get_by_role("button", name="Lisää kaiutin").click()
    await s.get_by_role("button", name="Valo vilkkuu, etsi kaiutin").click()
    await s.get_by_role("button", name="Tunniste 53:B2").click(timeout=8000)
    await s.get_by_role("textbox", name="Nimi").fill("Eteisen kaiutin")
    await s.get_by_role("textbox", name="Huone").fill("Eteinen")
    await liita.click()
    await expect(s.get_by_text("jo suositeltu määrä")).to_be_visible(timeout=8000)
    await kuva(s, "08-sovitin-taynna")
    await s.get_by_role("button", name="Lisää silti").click()
    await expect(s.get_by_text("Eteisen kaiutin on valmis")).to_be_visible(timeout=15000)
    await s.get_by_role("button", name="Valmis").click()
    x.virta = False
    bluez.katkea(x)
    await expect(s.get_by_text("hälytys ei kuulu tästä kaiuttimesta")).to_be_visible(timeout=10000)
    await asyncio.sleep(3.2)
    await kuva(s, "09-katkennut")
    await s.locator("section").nth(1).scroll_into_view_if_needed()
    await s.evaluate("scrollTo(0, document.body.scrollHeight)")
    await kuva(s, "10-katkennut-alas")
    await s.get_by_role("button", name="Ohje").click()
    await expect(s.get_by_text("ei ole palovaroitin")).to_be_visible()
    await kuva(s, "11-ohje")
    await s.get_by_role("button", name="Selvä").click()
    k = s.locator("section", has_text="Eteisen kaiutin")
    await k.get_by_text("Asetukset", exact=True).click()
    await k.get_by_role("button", name="Unohda kaiutin").click()
    await kuva(s, "12-unohda")
    await s.get_by_role("button", name="Unohda", exact=True).click()
    await expect(s.locator("section")).to_have_count(1, timeout=8000)


async def test_pida_hereilla(koti, bluez, sivu):  # noqa: F811
    s, polku = sivu, "/org/bluez/hci0/dev_" + A.replace(":", "_")
    x = await koti.lisaa(bluez.lisaa(Kaiutin(A, "Esimerkki 3")), "Kylpyhuoneen kaiutin", "Kylpyhuone")
    p = koti.p.kaiuttimet[x["tunnus"]]
    await s.get_by_text("Asetukset", exact=True).click(timeout=8000)
    v = s.get_by_role("checkbox", name="Pidä hereillä")
    await expect(v).not_to_be_checked()
    await v.click()
    await expect(s.get_by_text("Pitoääni on päällä, mutta näin pienellä voimakkuudella")).to_be_visible(timeout=8000)
    await expect(v).to_be_checked()
    await expect(s.get_by_text("Kaiutin ei kerro akkuaan")).to_be_visible()
    assert p.tieto.pida_hereilla is True
    bluez.akku[polku] = 80
    for arvo in (80, 60):
        bluez.signaali(polku, "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as",
                       ["org.bluez.Battery1", {"Percentage": __import__("dbus_fast").Variant("y", arvo)}, []])
        await odota(lambda a=arvo: p.akkuvahti.viimeksi == a, 5)
    await expect(s.get_by_text("Kaiuttimen akku laskee (80 → 60 %)")).to_be_visible(timeout=8000)
    await kuva(s, "13-hereilla")
    muu = await koti.lisaa(bluez.lisaa(Kaiutin(B, "Esimerkki 3")), "Eteisen kaiutin", "Eteinen", ylita_suositus=True)
    k = s.locator("section", has_text="Eteisen kaiutin")
    await k.get_by_text("Asetukset", exact=True).click(timeout=8000)
    await expect(k.get_by_text("pidetään hereillä jo yhtä muuta kaiutinta")).to_be_visible()
    await k.scroll_into_view_if_needed()
    await kuva(s, "15-kuorma")
    await koti("DELETE", f"kaiuttimet/{muu['tunnus']}", {"vahvistus": True})
    await expect(s.locator("section")).to_have_count(1, timeout=8000)
    await s.get_by_role("button", name="Mikä Pidä hereillä on").click()
    await expect(s.get_by_text("kokeile tunti")).to_be_visible()
    await kuva(s, "14-hereilla-ohje")
    await s.get_by_role("button", name="Selvä").click()
    await v.click()
    await expect(s.get_by_text("Kaiuttimen akku laskee")).to_have_count(0)
    await odota(lambda: not p.tieto.pida_hereilla and not p.pito.soi)


async def test_tarkista_ja_siirra(koti, bluez, sivu, monkeypatch):  # noqa: F811
    from kaiuttimet import tarkistus
    from kaiuttimet.kunto import Mittari
    aja = tarkistus.aja
    monkeypatch.setattr(tarkistus, "aja", lambda p, k, t: aja(p, k, t, 6))
    monkeypatch.setattr(Mittari, "nielu", lambda *_a: None)       # tyhjä nielu näyttää radion takkuilulta
    s, k = sivu, bluez.lisaa(Kaiutin(A, "Esimerkki 3"))
    await koti.lisaa(k, "Kylpyhuoneen kaiutin", "Kylpyhuone")
    await s.get_by_text("Asetukset", exact=True).click(timeout=8000)
    await expect(s.get_by_text("Siirrä toiselle sovittimelle")).to_have_count(0)      # vain yksi sovitin
    await s.get_by_role("button", name="Tarkista ääni").click()
    await expect(s.get_by_text("Kuulutus ja hälytys keskeyttävät testin")).to_be_visible()
    await kuva(s, "16-tarkista")
    await s.get_by_role("button", name="Aloita").click()
    await expect(s.get_by_text("Bluetooth-yhteys toimi testin ajan ehjästi.")).to_be_visible(timeout=20000)
    await s.get_by_text("Mitatut luvut").click()
    teksti = await s.get_by_role("textbox", name="Kopioitava tulos").input_value()
    assert "Yhdessä (1 kaiutinta): ei mitattu" in teksti and "Kylpy" not in teksti and "53:A1" not in teksti and "undefined" not in teksti, teksti
    print(teksti)
    await s.get_by_role("button", name="Kopioi tulos").click()
    await expect(s.get_by_role("button", name="Kopioitu")).to_be_visible()
    await kuva(s, "17-tarkistettu")
    await s.get_by_role("button", name="Sulje").click()

    # Ikkunan sulkeminen keskeyttää testin.
    await s.get_by_role("button", name="Tarkista ääni").click()
    await s.get_by_role("button", name="Aloita").click()
    await odota(lambda: koti.p.testit, 5)
    await s.get_by_role("button", name="Keskeytä").click()
    await odota(lambda: not koti.p.testit, 4, "testi loppuu, kun ikkuna suljetaan")

    # Toinen sovitin kytketään: siirto tulee näkyviin.
    polku = "/org/bluez/hci1"
    bluez.sovittimet[polku] = "00:00:5E:00:53:02"
    v = __import__("dbus_fast").Variant
    bluez.signaali("/", "org.freedesktop.DBus.ObjectManager", "InterfacesAdded", "oa{sa{sv}}",
                   [polku, {"org.bluez.Adapter1": {"Address": v("s", "00:00:5E:00:53:02"), "Alias": v("s", "testi"), "Powered": v("b", True)}}])
    bluez.lisaa(k, "hci1")
    await s.get_by_role("button", name="Siirrä toiselle sovittimelle").click(timeout=8000)
    await expect(s.get_by_text("Siirron aikana kaiuttimesta ei kuulu hälytystä")).to_be_visible()
    await kuva(s, "18-siirra")
    k.poistuu_paritustilasta = True
    await s.get_by_role("button", name="Siirrä kaiutin", exact=True).click()
    await expect(s.get_by_text("kunnes valo vilkkuu")).to_be_visible(timeout=8000)
    await expect(s.get_by_text("Aikaa jäljellä noin")).to_be_visible()
    await kuva(s, "18b-paina-nyt")
    k.paritustila = True
    await expect(s.get_by_text("Kaiutin on siirretty")).to_be_visible(timeout=20000)
    await expect(s.get_by_text("Sovitin: Bluetooth-sovitin hci1. Kokeile vielä")).to_be_visible()
    await kuva(s, "19-siirretty")
    await s.get_by_role("button", name="Valmis").click()
    assert next(iter(koti.p.kaiuttimet.values())).tieto.sovitin_osoite == "00:00:5E:00:53:02"


async def test_kunto_alusta_vertailu_ja_lisatiedot(koti, bluez, sivu):  # noqa: F811
    s, a = sivu, bluez.lisaa(Kaiutin(A, "Esimerkki 3"))
    x = await koti.lisaa(a, "Kylpyhuone")
    k = koti.p.kaiuttimet[x["tunnus"]]
    m, alku = k.mittari, int(k.mittari._kello()) - 540
    m.korit.extend({"s": alku + i, "klo": 1798470420 + i, "puskuri": 300, **({"radio": 1} if i % 2 else {})} for i in range(540))
    await s.reload()
    await s.get_by_text("Asetukset", exact=True).click(timeout=8000)
    await s.get_by_role("button", name="Äänen kunto").click()
    await expect(s.get_by_text("alkaen, 9 min soittoa")).to_be_visible()
    assert await s.get_by_text("Häiriöt ennen").count() == 0
    await s.get_by_text("Lisätietoja").click()
    await expect(s.get_by_text("Home Assistantin anturit")).to_be_visible()
    await kuva(s, "20-kunto")
    await s.get_by_role("button", name="Aloita mittaus alusta").click()
    await expect(s.get_by_text("Mittaus alkaa, kun musiikki soi.")).to_be_visible()
    await expect(s.get_by_text("Häiriöt ennen: 50 % soittoajasta")).to_be_visible()
    await expect(s.get_by_text("Häiriöt nyt: ei mitattu")).to_be_visible()
    await kuva(s, "21-kunto-alusta")
