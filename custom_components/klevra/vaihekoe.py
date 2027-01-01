"""🔌 OHJATTU KOE «TUNNISTA VAIHE» (1.1.2027). Käyttäjä valitsee laitteen ja painaa; laite kytketään neljä kertaa hetkeksi päälle ja pois,
ja päämittarin vaiheista nähdään, minkä vaiheen lukema muuttuu joka kerta.

🔴 Rajat:
  · vain käyttäjän painalluksesta (palvelin jonottaa tehtävän vain omistajan pyynnöstä), yksi koe kerrallaan;
  · SALLIVA LISTA: vain valo, sekä kytkin tai apukytkin, jonka käyttäjä on itse merkinnyt kokeeseen sopivaksi. Ryhmää ei koskaan.
    Kieltolista on silti päällä jokaiselle: ei lämmitys, lämpöpumppu, lämminvesivaraaja, kylmälaite, pumppu, venttiili, lääkintälaite,
    turvalaite, ovi, verkkolaite, auton laturi eikä pääkytkin (`esto`); palvelin tarkistaa saman ja tietää lisäksi, mitä muu ohjaus käyttää;
  · laitteen tila tulee perässä: kytkennän vahvistusta odotetaan `VAHVISTUS_S`, eikä vanhaa tilaa tulkita käyttäjän teoksi;
  · kesto- ja kertaraja (`KERTOJA`, `KESTO_MAX_S`); keskeytys heti;
  · 🔥 palohälytyksen aikana koe ei ala, käynnissä oleva koe loppuu heti, eikä laitteeseen kosketa; hälytyksen jälkeen laitetta ei sammuteta;
  · laite palautetaan alkutilaansa aina: lopussa, keskeytyksessä, virheessä ja aikarajalla. Alkutila kirjataan levylle ennen ensimmäistä kytkentää,
    joten laite palautetaan myös, jos Home Assistant tai lisäosa käynnistyy uudelleen kesken kokeen (`vaihekoe_ha.palauta_kesken`).
    Jos laite ei vastaa, palautusta yritetään uudelleen, kunnes merkintä vanhenee (`MERKINTA_MAX_S`); sen jälkeen käyttäjälle kerrotaan;
  · jos joku muu käyttää laitetta kesken kokeen, koe loppuu heti eikä laitteeseen kosketa enää: käyttäjän valinta voittaa;
  · kokeen tulos on enintään «todennakoinen». «Varma» vaatii, että laite kytkeytyy itse toisena päivänä ja tulos pysyy samana.

Tämä tiedosto on puhdas: kello, uni, laitteen ohjaus ja mittarin luku annetaan funktioina (testit `tests/test_vaihekoe.py`)."""
from __future__ import annotations

import re
import unicodedata

from . import vaihetunnistus as V

KERTOJA = 4                 # päälle–pois-kierroksia
JAKSO_S = 20                # yhden tilan kesto
POHJA_S = 30                # rauhallinen jakso ennen ensimmäistä kytkentää (kohinan mittaus)
LOPPU_S = 20                # viimeisen kytkennän jälkeen
KESTO_S = POHJA_S + 2 * KERTOJA * JAKSO_S + LOPPU_S
KESTO_MAX_S = KESTO_S + 60  # ehdoton yläraja: tämän jälkeen laite palautetaan joka tapauksessa
VAHVISTUS_S = 10            # näin kauan odotetaan, että laitteen tila seuraa kytkentää (Zigbee- ja pilvilaitteen tila tulee 1–10 s myöhässä)
ASETTUMINEN_S = 2           # palautuksen jälkeen tila luetaan vasta tämän jälkeen, ettei vanha lukema kelpaa vahvistukseksi
MERKINTA_MAX_S = 30 * 60    # levyn alkutilamerkinnän enimmäisikä: vanhempi ei enää kytke laitetta, vaan käyttäjälle kerrotaan
PALAUTUS_VALI_S = 15        # uuden palautusyrityksen väli, kun laite ei vastaa
HAVAINTOVALI_MAX_S = 90     # hälytyksen kaksi havaintoa enintään näin kaukana toisistaan, jotta väli lasketaan hälytykseksi eikä katkoksi
SALLITUT_ALUEET = ("light",)                    # 🔴 sallittu ilman merkintää: vain valo
MERKITTAVAT_ALUEET = ("switch", "input_boolean")  # vain, kun käyttäjä on itse merkinnyt laitteen kokeeseen sopivaksi
LOPULLISET = ("valmis", "keskeytetty", "epaonnistui")

# 🔴 Kieltolista on päällä AINA, myös valolle ja käyttäjän merkitsemälle laitteelle. Se on toinen varmistus, ei ainoa: ensimmäinen on sallittujen
# lista yllä. Sama lista on palvelimella (src/services/vaiheet.js ESTOT); test/vaiheet-sivu.mjs vertaa ne.
# 🔴 Mitä pistokkeessa saa olla, kun käyttäjä merkitsee kytkimen kokeeseen sopivaksi. Vain nämä vastaukset kelpaavat; palvelin tarkistaa saman listan.
KUORMAT = ("valaisin", "jouluvalot", "kahvinkeitin", "vedenkeitin", "televisio", "kaiutin", "tuuletin")

_ESTOT = (
    ("lampopumppu", r"lamp[oö]pump|ilmalamp|maalamp|heat.?pump|\bilp\b|\bvilp\b|\bmlp\b|kompressor|compressor|ilmastoin|\bnibe|\bivt\b|thermia|daikin|mitsubishi|panasonic|toshiba|fujitsu"
                    r"|\bbosch\b|oilon|gebwell|lampoassa|viessmann|vaillant|stiebel|\bctc\b"),
    ("varaaja", r"varaaja|lamminvesi|kayttove|boiler|water.?heater|puskuri|\blvv\b|jaspi|haato|akvaterm"),
    ("kylmalaite", r"pakast|jaakaap|kylma|kylmio|kaappi\b|kaapin\b|juomakaap|viinikaap|arkku|jaahdy|freezer|fridge|refriger|cooler|wine|\bac\b|air.?con"),
    ("pumppu", r"pump|kaivo|sump|kierto|circulat|uppo"),
    ("vesi", r"venttiil|valve|toimilait|actuator|jakotuk|manifold|vesi|veden\b|water|kastelu|irrigat|sprinkler|hana\b|sulku|palju|poreal|allas|altaan|uima|\bspa\b|jacuzzi|kylpytynnyr"),
    ("laakinta", r"laak|cpap|apnea|happi|hengity|dialyy|medic|oxygen|hoito|sairaala|nebul|insuliin|patja|sanky|sangyn|nostin|nosturi|hissi|pyoratuol|monitori|itkuhalyt|imulait|apuvaline"),
    ("turva", r"halyt|palo|sireeni|lukko|lukitus|kamera|turva|valvon|alarm|siren|lock|camera|smoke|security|ovi\b|oven\b|ovet|door|portti|gate|garage|autotalli|nosto.?ov"
              r"|ilmoitin|varoitin|kaasu|\bgas\b|haka\b|hakavar|\bco\b|rikos|murto"),
    ("verkko", r"reitit|router|modeem|modem|verkko|netti|internet|wifi|wi.fi|wlan|tukiasema|access.?point|\bap\b|mesh|kuitu|fiber|kytkin.?verkko|\bpoe\b|\bnas\b|palvelin|server"
               r"|home.?assistant|\bha\b|hub\b|silta|bridge|gateway|yhdysk|tietokone|\bpc\b|computer|\bups\b|zigbee|z.?wave|koordinaat"
               r"|telia|elisa|\bdna\b|\bdeco\b|\beero\b|unifi|ubiquiti|\basus\b|netgear|zyxel|huawei|\b[345]g\b|\blte\b|mobiili|yhteys|laajakaist|broadband|starlink"
               r"|synology|qnap"),
    ("laturi", r"latur|lataus|lataaja|charger|charging|wallbox|\bev\b|\bevse\b|amina|tesla|zaptec|easee|go.?e\b|garo|charge.?amps|ocpp|polestar|sahkoauto|\bauto|tolppa|lohko|\bdefa\b"
               r"|volvo|\bbmw\b|\baudi\b|\bkia\b|hyundai|skoda|toyota|nissan|\bford\b|mercedes|volkswagen|\bvw\b|renault|peugeot|\bmg\b|\bbyd\b|cupra|\bseat\b|parkki|pysakoin|puheli[nm]|\bphone|iphone"),
    ("lammitys", r"lammit|lampokaapel|lampo\b|lamppar|patteri|lattia\b|lattian\b|lattial|mukavuuslat|kiuas|sauna|termostaat|sulanapito|sulatus|saattol|kaapeli|raystas|rannik"
                 r"|kuivain|kuivaus|kuivaaja|heater|heating|heat\b|radiator|thermostat|kattila|poltin|burner|dryer"),
    ("sahko", r"paakytk|paavirta|paasulak|keskus|main.?switch|mains|kontaktor|contactor|invertter|inverter|akku|battery|aurinko|solar|generaattor|varavoima"),
    ("ilmanvaihto", r"ilmanvaih|iv.?kone|ventilat|huippuimur|radon"),
    ("elava", r"akvaario|terraario|aquarium|terrarium|hautom|incubat|kasvihuone|greenhouse"),
    ("palovaara", r"liesi|hella|uuni|stove|cooktop|grill|friteer|fryer|silitys|\biron\b|juotin|kolvi|kynttil|takka|paahdin|toaster|lampolamp|infrapun"),
    ("kodinkone", r"pesukone|astianpes|tiskikone|washer|dishwash|imuri|vacuum|robotti"),
)
_ALUE_ESTO = {"climate": "lammitys", "water_heater": "varaaja", "lock": "turva", "alarm_control_panel": "turva", "camera": "turva", "cover": "turva", "valve": "vesi",
              "fan": "ilmanvaihto", "group": "ryhma"}


def esto(entity_id: str, nimi: str = "", laiteluokka: str = "", *, merkitty: bool = False, ryhma: bool = False, valmistaja: str = "", malli: str = "", kuorma: str | None = None) -> str | None:
    """Miksi laitteelle ei tehdä koetta, tai None. 🔴 Salliva lista: valo kelpaa, kytkin ja apukytkin vain käyttäjän merkitsemänä (`merkitty`),
    kaikki muu hylätään. Ryhmä (monta laitetta yhden tunnisteen takana) hylätään aina. Kieltolista tutkii tunnisteen, nimen ja laiteluokan."""
    alue = str(entity_id or "").split(".")[0]
    if alue not in SALLITUT_ALUEET + MERKITTAVAT_ALUEET:
        return _ALUE_ESTO.get(alue, "ei_ohjattava")
    if ryhma:
        return "ryhma"
    # 🔴 Ensin NFC (macOS ja iOS voivat kirjoittaa ä:n kahtena merkkinä), sitten ä, ö ja å → a ja o, ja sanaraja ASCII-säännöillä: sama tulos kuin palvelimen JavaScriptissä (yhteinen aineisto tests/aineisto/koe-esto.json).
    teksti = unicodedata.normalize("NFC", f"{entity_id} {nimi} {laiteluokka} {valmistaja} {malli}").lower().replace("ä", "a").replace("å", "a").replace("ö", "o").replace("_", " ")
    for syy, kuvio in _ESTOT:
        if re.search(kuvio, teksti, re.ASCII):
            return syy
    # Kytkin: käyttäjän merkintä JA nimetty vastaus siihen, mitä pistokkeessa on. Muu vastaus ei kelpaa.
    if alue in MERKITTAVAT_ALUEET and (merkitty is not True or kuorma not in KUORMAT):
        return "ei_merkitty"
    return None


def hetket() -> list:
    """Kytkentöjen hetket kokeen alusta (s) ja suunta suhteessa alkutilaan: [(t, vaihto)], vaihto +1 = alkutilasta poispäin, −1 = takaisin."""
    return [(POHJA_S + i * JAKSO_S, 1 if i % 2 == 0 else -1) for i in range(2 * KERTOJA)]


def analysoi(naytteet, alussa_paalla: bool, suure: str = "virta", akku=None, tuotanto: bool = False) -> dict:
    """Kokeen näytteet [{t (s kokeen alusta), p: [L1, L2, L3] (W)}] → {ryhma, vaiheet, varmuus, osumia, kertoja, portaat}.
    Kohina mitataan pohjajaksosta (ennen ensimmäistä kytkentää), koska kytkennät ovat 20 s välein ja tavallinen tyhjä ikkuna osuisi viereiseen kytkentään."""
    tyhja = {"ryhma": "ei_tiedeta", "vaiheet": [], "varmuus": None, "osumia": 0, "kertoja": KERTOJA, "portaat": []}
    if suure == "virta" and (tuotanto or akku):
        return {**tyhja, "syy": "virta_ja_tuotanto"}
    if akku == "tuntematon":
        return {**tyhja, "syy": "akku_peittaa"}

    def med(a, b, k):
        v = [x["p"][k] for x in naytteet if a <= x["t"] <= b]
        return V._med(v) if len(v) >= 3 else None

    pohjat = [[med(a, a + 7, k) for k in range(3)] for a in (1, 8, 15, 22)]
    if any(x is None for p in pohjat for x in p):
        return {**tyhja, "syy": "liian_vahan_naytteita"}
    s = [max(V.RAJAT["lattia_w"], 1.3 * max(abs(pohjat[i + 1][k] - pohjat[i][k]) for i in range(3))) for k in range(3)]
    lista, portaat, osumat = [], [], {}
    for n, (h, vaihto) in enumerate(hetket()):
        ennen, jalkeen = [med(h - 14, h - 3, k) for k in range(3)], [med(h + 6, h + 17, k) for k in range(3)]
        if any(x is None for x in ennen + jalkeen):
            continue
        d = [jalkeen[k] - ennen[k] for k in range(3)]
        suunta = vaihto * (-1 if alussa_paalla else 1)
        ll = V.uskottavuus({"d": d, "s": s}, suunta, None, suure, akku)
        lista.append({"ll": ll, "paiva": 0, "t": h})
        if vaihto == 1:
            portaat.append({"kerta": n // 2 + 1, "muutos_a": [round(suunta * x / V.SAHKO_V, 1) for x in d]})
        j = V._jarjesta(ll)
        if j[0][0] != "ei_nay" and j[0][1] - j[1][1] >= V.RAJAT["tuki_nat"]:
            osumat.setdefault(j[0][0], set()).add(n // 2)
    tila = V._tulkitse(lista)   # sama päivä: enintään «todennakoinen»
    if tila["selitys"] is None:
        return {**tyhja, "portaat": portaat}
    sel = tila["selitys"]
    return {"ryhma": sel, "vaiheet": [i + 1 for i, e in enumerate(V.SELITYKSET[sel]) if e > 0], "varmuus": "todennakoinen",
            "osumia": len(osumat.get(sel, ())), "kertoja": KERTOJA, "portaat": portaat}


async def vahvista(lue_tila, nuku, kello, haluttu: str, odota_s: float = VAHVISTUS_S, vahintaan_s: float = ASETTUMINEN_S) -> bool:
    """Odottaa, että laite on halutussa tilassa kahdella peräkkäisellä lukukerralla. 🔴 Ensimmäinen luku vasta `vahintaan_s` jälkeen:
    heti luettu tila voi olla vanha (edellinen kytkentä vielä matkalla), eikä se kelpaa vahvistukseksi."""
    alku, perakkain = kello(), 0
    vahintaan_s = max(ASETTUMINEN_S, vahintaan_s)
    odota_s = max(odota_s, vahintaan_s + 2)
    await nuku(vahintaan_s)
    while True:
        perakkain = perakkain + 1 if lue_tila() == haluttu else 0
        if perakkain >= 2:
            return True
        if kello() - alku >= odota_s:
            return False
        await nuku(1)


async def yrita_palautusta(merkinta: dict, *, lue_tila, aseta, nuku, kello, seinakello, poista, ilmoita, palo=None, tallenna=None, valo: bool = False, max_s: float = MERKINTA_MAX_S) -> str:
    """Palauttaa laitteen levylle kirjattuun alkutilaan, kun koe ei itse ehtinyt (laite tai Home Assistant oli poissa). Yrittää uudelleen
    `PALAUTUS_VALI_S` välein. → 'palautettu' | 'vanhentunut' | 'kayttaja' | 'palo'.
    🔥 `palo()` → True (palohälytys päällä), False tai None (ei tiedetä). Hälytyksen aikana ja niin kauan kuin tilaa ei tiedetä laitteeseen EI kosketa.
       Hälytys kirjataan merkintään (`tallenna`), ja sen jälkeen laitetta ei enää koskaan SAMMUTETA tämän merkinnän perusteella: paloturva on voinut
       sytyttää valon poistumista varten. Valon (`valo`) saa sytyttää takaisin (alkutila päällä) jo hälytyksen aikana.
       Hälytyksen jälkeen päälle kytketään VAIN valo; muusta laitteesta kerrotaan käyttäjälle kerran, jos sen tila poikkeaa alkutilasta.
       Hälytyksen aika ei kuluta merkinnän ikää, mutta Home Assistantin alhaallaoloaika kuluttaa. Ennen ilmoitusta tarkistetaan tila: jos laite on jo alkutilassaan, ei ilmoiteta.
    🔴 Merkinnällä on enimmäisikä: vanha merkintä ei enää kytke laitetta (käyttäjä on voinut valita toisin), vaan hänelle kerrotaan (`ilmoita`).
    🔴 `jatetty` = tilat, joihin koe on voinut laitteen jättää (viimeisin vahvistettu tila ja vahvistamaton komento). Jos laite on nyt muussa tilassa,
       joku muu on kytkenyt sen kokeen jälkeen (esimerkiksi Home Assistantin ollessa alhaalla): silloin EI palauteta, käyttäjän valinta voittaa."""
    haluttu = "on" if merkinta.get("paalla") is True else "off"

    async def talteen():
        if tallenna is not None:
            try:
                await tallenna(dict(merkinta))
            except Exception:  # noqa: BLE001 – muistissa tieto säilyy tämän ajon ajan
                pass

    while True:
        tuli = palo() if palo is not None else False
        # 🔥 Hälytyksen aika ei kuluta merkinnän ikää (katselmus K2-2), mutta VAIN se aika, jonka Home Assistant on itse nähnyt hälytyksen olevan päällä.
        # Joka kierroksella `aika` siirtyy eteenpäin edellisestä havainnosta (`palo_nahty`) kuluneen ajan verran, ja havainto kirjataan levylle.
        # 🔴 K2-A: jos havaintojen väli on pitkä (Home Assistant oli alhaalla), sitä EI hyvitetä: alhaallaoloaika kuluttaa ikää, eikä laitetta kytketä tuntien päästä.
        nyt_s = seinakello()
        if merkinta.pop("palo_alkoi", None) is not None:      # 1.189.0:n merkintä: hälytys muistetaan, vanhaa alkuhetkeä ei hyvitetä
            merkinta["palo"] = True
        nahty = merkinta.get("palo_nahty")
        if nahty is not None and 0 <= nyt_s - float(nahty) <= HAVAINTOVALI_MAX_S and tuli is not None:
            merkinta["aika"] = float(merkinta.get("aika") or 0) + (nyt_s - float(nahty))
        if tuli is True:
            merkinta.update(palo=True, palo_nahty=nyt_s)
            await talteen()
        elif tuli is False and nahty is not None:
            merkinta.pop("palo_nahty", None)
            await talteen()
        ika = nyt_s - float(merkinta.get("aika") or 0)
        if ika > max_s or ika < -60:      # myös tulevaisuuden leima (kello siirtynyt) on kelvoton
            await poista()
            try:
                kunnossa = lue_tila() == haluttu
            except Exception:  # noqa: BLE001
                kunnossa = False
            if kunnossa:                  # laite on jo alkutilassaan: ei aiheetonta ilmoitusta
                return "palautettu"
            await ilmoita(haluttu)
            return "vanhentunut"
        if tuli is not False:
            # 🔥 Hälytyksen aikana mitään ei sammuteta eikä muuta laitetta kytketä. Poikkeus: alun perin PÄÄLLÄ ollut valo sytytetään takaisin heti,
            # koska valo auttaa poistumisessa. Jos palon tilaa ei tiedetä (None), ei kosketa.
            if tuli is True and valo and haluttu == "on":
                try:
                    if lue_tila() == "off":
                        if palo() is True:
                            await aseta(True)
                    if await vahvista(lue_tila, nuku, kello, "on"):
                        await poista()
                        return "palautettu"
                except Exception:  # noqa: BLE001
                    pass
            await nuku(PALAUTUS_VALI_S)
            continue
        if merkinta.get("palo") is True and (haluttu == "off" or not valo):
            # 🔥 Hälytyksen jälkeen mitään ei sammuteta, ja päälle kytketään vain valo (K2-A: kahvin- tai vedenkeitintä ei käynnistetä, kun talossa on juuri
            # ollut palohälytys). Muusta laitteesta, jonka tila poikkeaa alkutilasta, kerrotaan käyttäjälle kerran; valosta ei (paloturva on voinut sytyttää sen).
            await poista()
            if not valo:
                try:
                    poikkeaa = lue_tila() != haluttu
                except Exception:  # noqa: BLE001
                    poikkeaa = True
                if poikkeaa:
                    await ilmoita(haluttu)
            return "palo"
        try:
            nyt = lue_tila()
            jatetty = merkinta.get("jatetty")
            if nyt in ("on", "off") and isinstance(jatetty, list) and jatetty and nyt not in jatetty:
                await poista()
                return "kayttaja"
            if nyt in ("on", "off"):
                if nyt != haluttu:
                    if palo is not None and palo() is not False:      # 🔥 heti ennen komentoa, ilman odotusta välissä: hälytys on voinut alkaa juuri nyt
                        continue
                    await aseta(haluttu == "on")
                if await vahvista(lue_tila, nuku, kello, haluttu):
                    await poista()
                    return "palautettu"
        except Exception:  # noqa: BLE001 – yritetään uudelleen, kunnes merkintä vanhenee
            pass
        await nuku(PALAUTUS_VALI_S)


async def aja(tila: dict, *, lue_tila, aseta, lue_vaiheet, nuku, kello, kirjaa_alkutila, poista_alkutila, kirjaa_jatetty=None, palo=None, kirjaa_palo=None, suure="virta", akku=None, tuotanto=False) -> dict:
    """Koko koe. `tila` on jaettu sanakirja, jota tilakysely lukee ja keskeytys muuttaa (`tila["keskeyta"] = True`).
    `lue_tila()` → 'on' | 'off' | muu, `aseta(paalla: bool)` kytkee laitteen, `lue_vaiheet()` → [L1, L2, L3] watteina tai None, `nuku(s)`, `kello()` sekunteina.
    `kirjaa_alkutila(paalla)` tallentaa alkutilan ennen ensimmäistä kytkentää ja `poista_alkutila()` poistaa sen, kun laite on palautettu.
    `kirjaa_jatetty([tilat])` tallentaa levylle, mihin tiloihin koe on voinut laitteen jättää (ks. `yrita_palautusta`).
    🔥 `palo()` → True, kun kodissa on palohälytys (None = ei tiedetä, käsitellään hälytyksenä). Koe loppuu heti eikä laitteeseen kosketa: ei kytkentää
       eikä palautusta. Alkutila jää levylle merkinnällä `palo` (`kirjaa_palo()`), ja palautuksen hoitaa `yrita_palautusta` hälytyksen jälkeen."""
    def tuli():
        return palo is not None and palo() is not False

    async def jatetty(*tilat):
        if kirjaa_jatetty is not None:
            await kirjaa_jatetty(sorted(set(tilat)))

    alku = kello()
    tila.update({"tila": "kaynnissa", "kerta": 0, "kertoja": KERTOJA, "portaat": [], "tulos": None, "palautettu": None, "palautus": None, "syy": None, "kesto_s": KESTO_S})
    alkutila = lue_tila()
    if alkutila not in ("on", "off"):
        tila.update({"tila": "epaonnistui", "syy": "laite_ei_vastannut", "palautettu": True})   # laitteeseen ei koskettu
        return tila
    alussa_paalla = alkutila == "on"
    odotettu, koskettu, naytteet, syy = alkutila, False, [], None
    kytketty = None      # kytkennän hetki, kun laitteen tila ei ole vielä seurannut sitä
    jono = hetket()
    try:
        while True:
            t = kello() - alku
            if tuli():
                syy = "palohalytys"
                break
            if tila.get("keskeyta"):
                syy = "kayttaja"
                break
            if t > KESTO_MAX_S:
                syy = "aikaraja"
                break
            nyt = lue_tila()
            if kytketty is not None:
                # 🔴 Tila tulee perässä (1–10 s): vanha tila EI ole käyttäjän teko. Jos tila ei seuraa `VAHVISTUS_S` kuluessa, koe loppuu ja laite palautetaan.
                if nyt == odotettu:
                    kytketty = None
                    await jatetty(odotettu)
                elif t - kytketty > VAHVISTUS_S:
                    syy = "laite_ei_totellut" if nyt in ("on", "off") else "laite_ei_vastannut"
                    break
            elif nyt != odotettu:
                syy = "laitetta_kaytettiin" if nyt in ("on", "off") else "laite_ei_vastannut"
                break
            p = lue_vaiheet()
            if p is not None:
                naytteet.append({"t": t, "p": list(p)})
            if jono and t >= jono[0][0] and kytketty is None:
                _, vaihto = jono.pop(0)
                if not koskettu:
                    await kirjaa_alkutila(alussa_paalla)   # ennen ensimmäistä kytkentää: uudelleenkäynnistys palauttaa tämän
                    koskettu = True
                paalle = alussa_paalla != (vaihto == 1)
                await jatetty(odotettu, "on" if paalle else "off")   # ennen komentoa: komento voi olla matkalla, kun Home Assistant sammuu
                # 🔥 K2-1: levyn kirjoitus yllä kestää (mitattu 0,3 s), ja hälytys voi alkaa sen aikana. Tarkistus HETI ennen komentoa, ilman odotusta välissä.
                if tuli():
                    syy = "palohalytys"
                    break
                odotettu, kytketty = ("on" if paalle else "off"), t
                await aseta(paalle)
                tila["kerta"] = min(KERTOJA, (2 * KERTOJA - len(jono) + 1) // 2)
            elif not jono and t >= KESTO_S:
                break
            await nuku(1)
    except Exception:  # noqa: BLE001 – laite palautetaan alla, syy kerrotaan
        syy = syy or "virhe"
    # Palautus alkutilaan. 🔴 `palautettu` on tosi vain, kun laitteen tila on LUETTU alkutilaksi komennon jälkeen (kahdesti peräkkäin).
    # Jos joku muu käytti laitetta, siihen ei kosketa: käyttäjän valinta voittaa.
    palautettu = True
    if koskettu and (syy == "palohalytys" or tuli()):
        # 🔥 Hälytyksen aikana laitteeseen ei kosketa: paloturva on voinut sytyttää valon, eikä koe saa sammuttaa sitä. Merkintä jää levylle.
        try:
            if kirjaa_palo is not None:
                await kirjaa_palo()
        except Exception:  # noqa: BLE001
            pass
        palautettu = lue_tila() == alkutila
        tila["palautus"] = "palo"
    elif koskettu and syy == "laitetta_kaytettiin":
        palautettu = lue_tila() == alkutila
        await poista_alkutila()
    elif koskettu:
        palon_takia = False
        try:
            await jatetty(odotettu, alkutila)
            # 🔥 K2-1: levyn kirjoitus yllä kestää, ja hälytys voi alkaa sen aikana. Tarkistus HETI ennen komentoa, ilman odotusta välissä.
            if tuli():
                palon_takia = True
            else:
                await aseta(alussa_paalla)     # aina, vaikka tila näyttäisi jo oikealta: edellinen kytkentä voi olla vielä matkalla
                # Jos edellinen kytkentä on vielä vahvistamatta, näkyvä tila voi olla vanha koko jäljellä olevan viiveen ajan: luetaan vasta sen jälkeen.
                matkalla = max(0.0, VAHVISTUS_S - (kello() - alku - kytketty)) if kytketty is not None else 0.0
                palautettu = await vahvista(lue_tila, nuku, kello, alkutila, odota_s=matkalla + VAHVISTUS_S, vahintaan_s=matkalla)
        except Exception:  # noqa: BLE001
            palautettu = False
        if palon_takia:
            try:
                if kirjaa_palo is not None:
                    await kirjaa_palo()
            except Exception:  # noqa: BLE001
                pass
            palautettu = lue_tila() == alkutila
            tila["palautus"] = "palo"      # merkintä jää levylle: palautuksen hoitaa `yrita_palautusta`
        elif palautettu:
            await poista_alkutila()
        else:
            tila["palautus"] = "yritetaan"   # merkintä jää levylle: vaihekoe_ha yrittää uudelleen, kun laite palaa
    tila["palautettu"] = palautettu
    if syy:
        tila.update({"tila": "keskeytetty" if syy == "kayttaja" else "epaonnistui", "syy": syy})
        return tila
    tulos = analysoi(naytteet, alussa_paalla, suure, akku, tuotanto)
    tila.update({"tila": "valmis", "portaat": tulos.pop("portaat"), "tulos": tulos, "kerta": KERTOJA})
    return tila
