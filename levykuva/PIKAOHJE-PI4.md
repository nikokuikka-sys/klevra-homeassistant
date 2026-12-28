# Pikaohje: Klevra Home Pi, Raspberry Pi 4

Tee kohdat järjestyksessä. Kortin kirjoitus vie muutaman minuutin ja ensimmäinen käynnistys 10–20 minuuttia.

## 1. Tarvitset

- Raspberry Pi 4 Model B, 4 Gt
- Muistikortti, vähintään 32 Gt. Luokka A1 riittää. **Kortin vanha sisältö häviää.**
- Virtalähde: USB-C, **5 V / 3 A**. Puhelimen laturi ei aina riitä.
- Verkkojohto reitittimeen. Ensimmäinen käynnistys ei toimi Wi-Fillä.
- Kotelo ja jäähdytys, esimerkiksi jäähdytyssiili tai tuuletin
- Mac ja kortinlukija
- iPhone, jossa on Klevra Home -sovellus

## 2. Mitä laitteessa on

**Näitä tarvitset:**

| Osa | Mihin |
|---|---|
| Muistikorttipaikka | Piirilevyn alapinnalla, DISPLAY-liittimen päädyssä. Tähän Klevran kortti. |
| Verkkoliitin | Verkkojohto reitittimeen |
| USB-C, merkintä POWER IN | Virtalähde |

**Nämä jätät tyhjiksi:**

| Osa | Mikä se on |
|---|---|
| 2 sinistä USB-liitintä | USB 3.0, nopeampi |
| 2 mustaa USB-liitintä | USB 2.0. Mahdollinen Zigbee- tai Z-Wave-tikku lisätään myöhemmin. |
| 2 micro-HDMI-liitintä | Näytölle. Näyttöä ei tarvita. |
| 3,5 mm liitin | Ääni ja kuva |
| 40 GPIO-nastaa | Lisäkorteille |
| PoE-nastat | Vain PoE-lisäkortille |
| CAMERA ja DISPLAY | Kameralle ja näytölle |

**Näihin ei kytketä mitään:**

- Prosessori (BCM2711): laitteen kuumin osa
- Muistipiiri: laitteen työmuisti
- Metallikuori: sen alla ovat Wi-Fi ja Bluetooth
- PWR-valo (punainen): laite saa virtaa
- ACT-valo (vihreä): vilkkuu, kun muistikorttia luetaan

**Muista:**

- Prosessori on paljas ja kuumenee. Käytä koteloa ja jäähdytystä.
- Älä käytä paljasta piirilevyä metallipinnalla. Se voi mennä oikosulkuun.
- Laita kortti paikalleen **ennen** virtaa. Älä irrota korttia, kun virta on päällä.
- Älä koske GPIO-nastoihin, kun virta on päällä.

## 3. Lataa kuva Macilla

[Lataa klevra-home-os_rpi4-64_1.3.1.zip (noin 350 Mt)](https://github.com/nikokuikka-sys/klevra-homeassistant/releases/download/levykuva-v1.3.1/klevra-home-os_rpi4-64_1.3.1.zip)

Nimessä pitää lukea **rpi4**. Älä pura tiedostoa. Jos Mac purki sen itse, käytä purettua `.img`-tiedostoa.

## 4. Kirjoita kortti Macilla

1. Asenna [Raspberry Pi Imager](https://www.raspberrypi.com/software/) ja avaa se.
2. Laita kortti lukijaan.
3. **Device**: valitse Raspberry Pi 4.
4. **OS**: valitse listan lopusta **Use custom** ja sitten ladattu tiedosto.
5. **Storage**: valitse muistikortti. Tarkista koko: 64 Gt:n kortti näkyy noin 64 GB:n kokoisena.
6. Jos ohjelma tarjoaa omia asetuksia (Customisation), ohita ne. Klevra ei käytä niitä.
7. Aloita kirjoitus (**Write**) ja vahvista.
8. Odota, että myös tarkistus valmistuu. Ota kortti sitten pois.

Nappien nimet voivat vaihdella hieman Imagerin version mukaan. Jos Mac sanoo lopuksi, ettei levyä voi lukea, valitse **Poista levy** (Eject). **Älä alusta korttia.**

## 5. Ensimmäinen käynnistys

Tee tämä laitteen tulevassa kodissa.

1. Laita kortti laitteeseen.
2. Kytke verkkojohto laitteesta reitittimeen.
3. Kytke virta viimeisenä.
4. Odota 10–20 minuuttia. Laite lataa Home Assistantin internetistä. **Älä katkaise virtaa.**

Voit seurata tilannetta selaimella osoitteessa `http://homeassistant.local`. **Älä luo siellä käyttäjää.** Klevra tekee sen.

## 6. Tee uusi paikka ja liitä laite

Puhelimen pitää olla **saman kodin Wi-Fissä** kuin laite. Kirjaudu sovellukseen sillä tilillä, jolle laite tulee.

1. Avaa **Asetukset → Home Assistant → Uusi Home Assistant -laite**.
2. Valitse **Ota uusi Home Assistant -laite käyttöön**.
3. Kohdassa «Mihin paikkaan laite tulee?» pidä **Uusi paikka** päällä ja kirjoita paikalle nimi. **Älä valitse toista kotia.** Näin toisen kodin liitos ei muutu.
4. Paina **Jatka**.
5. Valitse laite listasta. Jos lista on tyhjä, paina **Kokeile homeassistant.local**. Salli lähiverkon käyttö, jos puhelin kysyy.
6. Jos näet «Laite valmistelee, 10–20 min», pidä sovellus auki.
7. Kun näet «Vapaa laite löytyi», paina heti **Ota laite käyttöön**. Siihen asti kuka tahansa samassa verkossa voi ottaa laitteen.
8. Odota tekstiä «Laite on käytössä ja liitetty Klevraan». Älä sulje sovellusta ennen sitä.

Salasana tallentuu puhelimen avainnippuun. Löydät sen myöhemmin: **Asetukset → Home Assistant → Tunnukset**.

## 7. Päivitä Klevra-lisäosa

Kuvassa on vanha lisäosa, 1.88.1. Päivitä se kerran käsin. Muuten se odottaa noin viikon.

1. Tarkista, että uusi paikka on valittuna sovelluksessa.
2. Avaa **Asetukset → Home Assistant → Päivitykset**.
3. Paina kohdassa **Klevra-lisäosa** ensin **Päivitä** ja sitten **Päivitä nyt**.
4. Odota, että kohdassa lukee «Ajan tasalla». Koti on hetken poissa yhteydestä.

Tämän jälkeen lisäosa päivittyy itse. Home Assistant ei oletuksena päivity itse. Päivitä se samalta sivulta, kun päivitys on tarjolla.

## 8. Ota varmuuskopiot käyttöön

Varmuuskopiot ovat aluksi pois päältä. Muistikortti voi rikkoutua, joten tee tämä heti.

1. Avaa **Asetukset → Home Assistant → Varmuuskopiot**.
2. Laita **Varmuuskopioi joka yö** päälle ja odota tekstiä «Tallennettu».
3. Paina **Varmuuskopioi nyt**.
4. Paina **Salausavain** ja tallenna avain myös salasanojen hallintaan. Ilman avainta kopiota ei voi palauttaa uudelle laitteelle.
5. Tarkista myöhemmin, että sivulla näkyy «Viimeisin varmuuskopio».

Jos sivulla lukee «Pilvivarmuuskopio otetaan käyttöön pian», pilvikopioita ei vielä oteta.

## 9. Tarkistuslista

- [ ] Laite on kotelossa, ja ilma kiertää
- [ ] Uusi paikka näkyy: **Asetukset → Koti → Kodit ja paikat**
- [ ] Toinen koti toimii kuten ennen
- [ ] **Tila ja lisäosa** näyttää, että yhteys on kunnossa
- [ ] Klevra-lisäosa on ajan tasalla
- [ ] Ensimmäinen varmuuskopio on valmis
- [ ] Salausavain on tallessa

## 10. Jos jokin ei onnistu

**Kortti ei kirjoitu**
- Irrota kortti ja laita se uudelleen lukijaan.
- Jos sovittimessa on lukituskytkin, siirrä se pois LOCK-asennosta.
- Salli Imagerille kortin käyttö, jos Mac kysyy.
- Lataa kuva uudelleen. Kokeile sitten toista lukijaa tai korttia.

**Laite ei käynnisty**
- Punainen valo ei pala: tarkista virtalähde ja johto.
- Vihreä valo ei vilku lainkaan: katkaise virta ja paina kortti kunnolla paikalleen. Jos se ei auta, kirjoita kortti uudelleen rpi4-kuvalla.

**Sivu ei aukea**
- Odota 20 minuuttia virran kytkemisestä.
- Tarkista verkkojohto ja se, että puhelin on saman kodin Wi-Fissä, ei vierasverkossa.
- Kirjoita osoitteen alkuun `http://`, ei `https://`.
- Etsi laitteen IP-osoite reitittimen laitelistasta nimellä *homeassistant*. Kirjoita se sovelluksen kohtaan **Osoite käsin** ja paina **Yhdistä**. Jos yhteys ei synny, lisää osoitteen perään `:80`.
- Sovellus ei löydä laitetta: tarkista iPhonen **Asetukset → Tietosuoja ja suojaus → Lähiverkko**, että Klevra Home on sallittu.

**Kaksi laitetta samalla nimellä**
- Uusi ja vanha laite voivat molemmat olla `homeassistant.local`. Älä silloin käytä nimeä.
- Etsi uuden laitteen IP-osoite reitittimestä ja kirjoita se kohtaan **Osoite käsin**.
- Vanha laite näkyy sovelluksessa tekstillä «Laite on jo otettu käyttöön». Paina silloin **Valitse toinen laite**.

**«Laite on jo otettu käyttöön»**
- Varmista ensin, ettei kyseessä ole kodin toinen Home Assistant.
- Jos uusi laite on varattu etkä ottanut sitä itse, älä käytä sitä. Katkaise virta, kirjoita kortti uudelleen (kohta 4) ja aloita alusta.

**Liittäminen jäi kesken**
- Näet napin **Yritä liitosta uudelleen**: paina sitä. Älä sulje sovellusta.
- Suljit sovelluksen, ja laite näkyy nyt varattuna: kirjoita kortti uudelleen.
- Paikka on jo luotu: ota **Uusi paikka** pois päältä ja valitse luomasi paikka listasta. Näin samaa paikkaa ei tule kahta.
