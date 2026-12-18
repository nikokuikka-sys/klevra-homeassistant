# Klevra Home Pi -levykuva: tilanne ja selvitys

> **SIIRTOMUISTIO 18.12.2026 (levykuvakoodari):** Ei keskeneräisiä haaroja eikä PR:iä, ja main on ehjä. Viimeisin julkaisu on levykuva-v1.3.1 (klevra 1.88.1). Nimimuutos «Klevra Home Pi» on mainissa (c490916) ja tulee voimaan seuraavassa julkaisussa. Seuraava julkaisu: nosta `LEVYKUVA_VERSIO` (versiot.env) ja pushaa mainiin. Tee se vasta Home 1:n pyynnöstä ja kun klevra-homen LEVYKUVA_URL tuntee tiedostonimen klevra-home-pi_. Odotan Home 1:ltä tai Home 5/9:ltä tietoa, että klevra-home on päivitetty uuteen nimeen.

Klevra Home Pi (Home Assistant valmiiksi asennettuna; v1.3.1 asti nimellä Klevra Home OS) on HAOS-levykuva Raspberry Pi 4:lle ja 5:lle.
Siinä on valmiina Klevra-integraatio (`custom_components/klevra`). HACS on HA 2026.11:stä
alkaen sisäänrakennettu (Marketplace), joten sitä ei enää esitäytetä.

Pyyntö: Niko 16.12.2026. Tunnusmalli on hyväksytty: kuvassa ei ole kiinteää tunnusta
eikä salasanaa. Klevra-sovellus ottaa laitteen haltuun lähiverkossa.

## Tila

| Vaihe | Tila |
|---|---|
| 1. Selvitys | ✅ tehty 16.12.2026, raportoitu Home 1:lle |
| Esitäyttöskripti `esitayta.sh` | ✅ kokeiltu paikallisesti rpi5-64- ja rpi4-64 18.5 -kuviin |
| 2. Työnkulku `.github/workflows/levykuva.yml` | ✅ QEMU-koe vihreä 16.12. (ajo 49843426722): HAOS 18.4 (ova) + HA Core 2026.12.2, onboarding valmis 110 s, 403-lukko toimii, klevran flow → lomake, Marketplace-merkintä `loaded` |
| Julkaisu `levykuva-v<versio>` | ✅ [levykuva-v1.0.0](https://github.com/nikokuikka-sys/klevra-homeassistant/releases/tag/levykuva-v1.0.0) 16.12.2026 (Niko hyväksyi julkaisun ilman HACSia): HAOS 18.5, klevra 1.64.4, koe main-ajossa vihreä (90 s). Haltuunotto varmistetaan vielä oikealla Raspberryllä. |
| Julkaisu levykuva-v1.1.0 | ✅ [levykuva-v1.1.0](https://github.com/nikokuikka-sys/klevra-homeassistant/releases/tag/levykuva-v1.1.0) 17.12.2026 Nikon pyynnöstä: HAOS 18.5, klevra 1.80.2, koe vihreä (90 s). OHJE: kohta «Kun verkossa on jo toinen Home Assistant». |
| Oikea Pi 4 -koe | ✅ 17.12.2026 klo 12.44 levykuva-v1.1.0 rpi4-64: ensikäynnistys kaapelilla ongelmitta, portti 80 vahvistettu. Haltuunotto Klevra Homella (build 1121) varmistettu oikealla Pi 4:llä 17.12. klo 15.57: «Laite on käytössä ja liitetty Klevraan». Pi 5 kokeilematta. |
| Julkaisu levykuva-v1.2.0 | ✅ [levykuva-v1.2.0](https://github.com/nikokuikka-sys/klevra-homeassistant/releases/tag/levykuva-v1.2.0) 17.12.2026: HAOS 18.5, klevra 1.85.0, korjattu OHJE (portti 80), koe vihreä (ajo 50069796339). |
| Julkaisu levykuva-v1.2.1 | ✅ [levykuva-v1.2.1](https://github.com/nikokuikka-sys/klevra-homeassistant/releases/tag/levykuva-v1.2.1) 17.12.2026 kiireellinen (ajo 50074346511 vihreä): klevra 1.85.1 (Zigbee-korjaus). Nikon Pi (v1.1.0, klevra 1.80.2) ei päivity etänä, koska 1.80.2:n itsepäivitys vaatii HACSin. |
| Julkaisu levykuva-v1.3.0 | ✅ [levykuva-v1.3.0](https://github.com/nikokuikka-sys/klevra-homeassistant/releases/tag/levykuva-v1.3.0) 17.12.2026 (ajo 50077135963 vihreä): klevra 1.86.0 (itsepäivitys ilman HACSia, HALLINTA 65). Tämän jälkeen laitteet päivittyvät itse. |
| Julkaisu levykuva-v1.3.1 | ✅ [levykuva-v1.3.1](https://github.com/nikokuikka-sys/klevra-homeassistant/releases/tag/levykuva-v1.3.1) 17.12.2026 (ajo 50093024394 vihreä): klevra 1.88.1. 1.86.0:n itsepäivitys katkesi (aiohttp read(n), tiiviste ei täsmää, #702). |

Koeajoista opittua (16.12.): generic-x86-64-ytimessä ei ole virtio-ajureita (→ ova);
landingpage vastaa 302 ilman porttia; Core vastaa portissa 8123 ohjauksella 307 porttiin 80
(ks. HALTUUNOTTO.md; varmistettu oikealla Pi 4:llä 17.12.: konsoli näyttää http://homeassistant.local ja :8123 ohjautuu porttiin 80); HACS on HA 2026.11:stä alkaen
sisäänrakennettu Marketplace, joten sitä ei esitäytetä.
| 3. Ohje `OHJE.md` | ✅ |
| 4. Haltuunottoehdotus `HALTUUNOTTO.md` | ✅ ehdotus Home 1:lle, iOS-toteutus myöhemmin |

## Selvitys (HAOS 18.5, kortit rpi5-64 ja rpi4-64)

Lähde: home-assistant/operating-system, tagi 18.5 (6.11.2026):
`buildroot-external/genimage/*`, `package/hassio/create-data-partition.sh`,
`rootfs-overlay/usr/libexec/haos-expand`. Lisäksi purin oikeat julkaisukuvat ja tarkistin ne.

### a) Osiot

Molemmissa kuvissa on 8 osiota. rpi5 käyttää GPT:tä. rpi4 käyttää hybridiä: GPT ja MBR,
jossa on vain boot-osio, koska Pi 4:n firmware lukee MBR:n.

| # | GPT-nimi | Koko | Sisältö |
|---|---|---|---|
| 1 | hassos-boot | 64 Mt (rpi5) / 32 Mt (rpi4) | FAT, firmware ja cmdline.txt |
| 2 | hassos-kernel0 | 24 Mt | ydin A (squashfs) |
| 3 | hassos-system0 | 256 Mt | järjestelmä A (squashfs) |
| 4 | hassos-kernel1 | 24 Mt | ydin B, tyhjä (RAUC-päivitys) |
| 5 | hassos-system1 | 256 Mt | järjestelmä B, tyhjä |
| 6 | hassos-bootstate | 8 Mt | A/B-tila |
| 7 | hassos-overlay | 96 Mt | ext4, tyhjä (/etc-muutokset) |
| 8 | hassos-data | 214 Mt | ext4, nimiö hassos-data |

**Data-osio on kuvassa valmiina.** Sitä ei luoda ensimmäisellä käynnistyksellä. Osiolla
ovat Supervisorin ja liitännäisten Docker-kontit, `supervisor/apparmor` ja
`supervisor/updater.json`. HA Core ei ole mukana: kuvassa on vain `landingpage`, ja Supervisor
lataa Coren ensimmäisellä käynnistyksellä (vaatii verkon, kestää 5–20 min). Data-osio on
kutistettu minimiin (`resize2fs -M`), ja vapaata on noin 21 Mt. Ensimmäisellä
käynnistyksellä `haos-expand` venyttää osion koko kortin kokoiseksi.

### b) custom_components-hakemiston esitäyttö

HA:n asetushakemisto on data-osion polussa `supervisor/homeassistant`, joka näkyy
laitteella polkuna `/mnt/data/supervisor/homeassistant`. Kuvassa hakemistoa ei vielä ole.
Supervisor luo sen, jos se puuttuu, ja HA luo puuttuvan `configuration.yaml`:n itse.

Alkuperäinen suunnitelma sisälsi HACSin (51 Mt), joka ei mahtunut 21 Mt:n vapaaseen tilaan.
Varaa jätetään edelleen, joten `esitayta.sh` toimii näin:
1. Kuvaa kasvatetaan 192 Mt (`truncate`), ja GPT:n varaotsake siirretään kuvan loppuun.
2. Osio 8 venytetään loppuun asti komennolla `sfdisk -N 8 ", +"`. Komento on sama kuin
   HAOS:n oma `haos-expand`. rpi4:n hybridi-MBR säilyy, koska sfdisk ilmoittaa
   «hybrid MBR, writing GPT only». Tarkistin tämän tavu tavulta.
3. Osio liitetään loop-laitteeksi (offset ja sizelimit), ja ajetaan `e2fsck` ja `resize2fs`.
4. Tiedostot kopioidaan hakemistoon `supervisor/homeassistant/custom_components/klevra`,
   omistajaksi asetetaan root, ja lopuksi ajetaan `e2fsck -n`.

Tulos (kokeiltu 16.12. rpi5- ja rpi4-kuviin): osion koko on 365 Mt, josta 130 Mt on vapaana.
`sfdisk -V` ja `e2fsck` eivät löydä virheitä. Kortilla haos-expand venyttää osion edelleen.

**Toimiiko ensimmäinen käynnistys silti?** Supervisor ei tyhjennä olemassa olevaa
asetushakemistoa, kun se vaihtaa landingpagen Coreen. Tämä varmistetaan QEMU-kokeella
(kohta 2), koska Raspberryä ei voi käynnistää CI:ssä.

### c) Omistaja ilman kiinteää salasanaa ja haltuunoton aikaikkuna

Lähde: home-assistant/core, `components/onboarding/views.py`.

- `GET /api/onboarding` ja `POST /api/onboarding/users` toimivat ilman tunnistautumista
  (`requires_auth = False`), kunnes user-vaihe on tehty. Pyynnön kentät ovat `name`,
  `username`, `password`, `client_id` ja `language`. Vastaus on `{"auth_code": …}`, joka
  vaihdetaan tokeniksi kutsulla `POST /auth/token` (grant_type=authorization_code).
  Kun user-vaihe on tehty, rajapinta vastaa **403 «User step already done»**. Käyttäjiä ei
  siis voi luoda toista kertaa.
- Tämän jälkeen sovellus tekee tokenilla vaiheet `core_config`, `analytics` ja `integration`.
- **Aikaikkuna:** ikkuna aukeaa, kun HA Core on käynnistynyt ensimmäisen kerran (5–20 min
  virran kytkemisestä). Se sulkeutuu, kun joku tekee POST-pyynnön `/api/onboarding/users`.
  Tänä aikana kuka tahansa samassa lähiverkossa voi ehtiä luoda omistajan ensin.
  Tavallinen HAOS toimii samoin.
- Laitekohtaista salaisuutta ei voi lisätä kuvaan, koska kaikille laitteille jaetaan sama
  zip. Kortti- tai tarrakohtainen QR vaatisi laitekohtaisen kirjoituksen. Siksi tunnusmalli
  on «ensimmäinen lähiverkossa voittaa», ja riskiä pienennetään näin:
  1. Sovellus kysyy `GET /api/onboarding` muutaman sekunnin välein ja tekee user-vaiheen heti.
  2. Jos vastaus on 403 eikä sovellus itse tehnyt vaihetta, sovellus **ei luota laitteeseen**.
     Se kertoo omistajalle, että joku muu ehti ensin, ja neuvoo kirjoittamaan kortin uudelleen.
  3. Ohjeessa neuvotaan käynnistämään laite vain kotiverkossa, ei vierasverkossa.
  4. QR:llä liitetään Klevra-tili ja silta, ei HA:n tunnusta.
  Tarkempi kuvaus: `HALTUUNOTTO.md`.

### d) HACS

**Muutos 16.12. QEMU-kokeen jälkeen:** HA 2026.11:stä alkaen HACS on sisäänrakennettu
integraationa `marketplace`. HA:n `loader.py` estää custom-integraation `hacs`
(`BLOCKED_CUSTOM_INTEGRATIONS`, «is now built into Home Assistant as the Marketplace»), joten
esitäytetty hakemisto jäi lataamatta (koe 6: «Cannot find integration hacs»). HACS poistettiin
esitäytöstä, ja koe tarkistaa sen sijaan, että Marketplacen config flow käynnistyy. Alla
oleva alkuperäinen selvitys on historiaa.

- (alkuperäinen) Esiasennetaan `custom_components/hacs` (hacs/integration 2.0.5, `hacs.zip`, SHA256
  kiinnitetty). HACS näkyy HA:ssa lisättävänä integraationa.
- Käyttäjälle jää HACSin lisäys. Siihen kuuluvat ehtojen kuittaus ja **GitHub-laitekirjautuminen**
  (koodi syötetään osoitteessa github.com/login/device). Tätä ei voi tehdä etukäteen, koska
  token on henkilökohtainen.
- HACS ei ole pakollinen. Klevra-integraatio päivittää itsensä ilman sitä (itsepäivitys).
  Sovellus ei siis lisää HACSia haltuunotossa, ja HACS on valmiina vain sitä tarvitseville.

### e) Lisenssi ja nimi

- HAOS on Apache 2.0. Kuvaa saa jakaa edelleen, kun LICENSE ja NOTICE säilyvät. Kuvan omat
  järjestelmäosiot pysyvät koskemattomina, joten niiden lisenssitiedot säilyvät sellaisinaan.
- Julkaisuun liitetään `LISENSSIT.md`: alkuperä, versiot, SHA256-tiivisteet, lähdekoodilinkit
  ja maininta muutoksista (Apache 2.0, kohta 4b).
- Nimi on «Klevra Home Pi», alaotsikko «Home Assistant valmiiksi asennettuna» (Niko 18.12.2026).
  Ei «Home Assistant Pi» (tavaramerkki). Julkaisussa mainitaan pohja («pohjana Home Assistant OS»).
  HA:n logoa ei käytetä. v1.3.1 asti nimi oli «Klevra Home OS», ja vanhat tagit ja tiedostonimet säilyvät.

### Huomiot

- **HAOS 18.5:stä on julkaistu vain osa korteista.** rpi4-64 ja rpi5-64 löytyvät, mutta
  generic-x86-64 ja ova puuttuvat (404). QEMU-koe käyttää siksi kuvaa **ova 18.4** (qcow2 muunnetaan raakakuvaksi). generic-x86-64-ytimessä ei ole virtio-ajureita, ja ensimmäinen koe jäi siksi jumiin grubin jälkeen.
  Osiorakenne ja data-osio ovat siinä samat, ja esitäyttö on sama skripti.
- HAOS ei julkaise `.sha256`-tiedostoja. Tiivisteet on laskettu 16.12.2026 ladatuista
  kuvista ja kiinnitetty tiedostoon `levykuva/versiot.env`. Jos lataus muuttuu, työnkulku pysähtyy.
