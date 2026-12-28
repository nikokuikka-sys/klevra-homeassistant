# Klevra Home Pi: uuden Raspberry Pi -laitteen asennus

*Home Assistant valmiiksi asennettuna.*

Klevra Home Pi on Home Assistant OS, jossa Klevra Home -integraatio on
valmiina. Siinä ei ole tunnusta eikä salasanaa. Klevra-sovellus luo laitteelle oman
satunnaisen salasanan, kun otat laitteen käyttöön.

## Tarvitset

- Raspberry Pi 5 tai Raspberry Pi 4, jossa on vähintään 4 Gt muistia, ja sen virtalähde.
- Muistikortin: vähintään 32 Gt, luokka A1 tai A2 (merkintä kortissa). A1 riittää. Kortin aiempi sisältö häviää.
  Tavallinen kortti kuluu jatkuvassa käytössä, joten ota varmuuskopiot käyttöön heti.
  Pitkäaikaiseen käyttöön suositellaan USB-SSD:tä. Sen voi ottaa käyttöön myöhemmin
  Home Assistantissa (*Asetukset → Järjestelmä → Tallennustila → Siirrä datalevy*).
- Verkkopiuhan reitittimeen. Ensimmäinen käynnistys ei toimi WLANilla.
- Tietokoneen, jossa on kortinlukija.
- Puhelimen, jossa on Klevra-sovellus, samassa kotiverkossa.

## 1. Lataa oikea kuva

Avaa GitHubin julkaisu `levykuva-v…` (Releases) ja lataa kortille sopiva zip:

| Laite | Tiedosto |
|---|---|
| Raspberry Pi 5 | `klevra-home-os_rpi5-64_1.3.1.zip` |
| Raspberry Pi 4 | `klevra-home-os_rpi4-64_1.3.1.zip` |

Versiosta 1.3.1 seuraavien julkaisujen tiedostot alkavat `klevra-home-pi_`. Laitteen tunnus
(`rpi5-64` tai `rpi4-64`) on nimessä aina. Raspberry Pi 4:n lyhyt ohje: [PIKAOHJE-PI4.md](PIKAOHJE-PI4.md).

**Zipiä ei pureta, eikä tiedostoja kopioida kortille.** Kuva kirjoitetaan kortille
ohjelmalla, joka rakentaa kortille osiot. Pelkkä kopio ei käynnisty.

## 2. Kirjoita kuva kortille

**Raspberry Pi Imager** (suositus, raspberrypi.com/software):
1. Valitse *Choose Device*: Raspberry Pi 5 tai 4.
2. Valitse *Choose OS* → listan lopusta **Use custom** → ladattu `.zip`.
3. Valitse *Choose Storage* → muistikortti.
4. Valitse *Next*. Jos ohjelma kysyy, haluatko muuttaa asetuksia (OS customisation),
   vastaa **No**. Klevra Home Pi ei käytä niitä.
5. Vahvista. Imager kirjoittaa ja tarkistaa kortin, mihin menee muutama minuutti.

**balenaEtcher** (vaihtoehto): *Flash from file* → `.zip` → *Select target* → kortti → *Flash!*

## 3. Ensimmäinen käynnistys

1. Laita kortti Raspberryyn.
2. Kytke **verkkopiuha** reitittimeen.
3. Kytke virta viimeisenä.
4. Odota **10–20 minuuttia**. Laite valmistelee kortin ja lataa Home Assistantin
   internetistä. Älä katkaise virtaa tänä aikana.
5. Tilannetta voi seurata selaimella osoitteessa **http://homeassistant.local**
   (ilman porttia, sama osoite näkyy laitteen konsolissa). Jos nimi ei toimi, katso
   laitteen IP-osoite reitittimen laitelistasta ja avaa `http://<ip-osoite>`.
   Osoite `:8123` ei välttämättä vastaa kaikissa laitteissa; käytä osoitetta ilman porttia. Sivu näyttää ensin valmisteluvaihetta.

## 4. Ota laite käyttöön Klevra-sovelluksella

Avaa Klevra-sovellus samassa kotiverkossa. Sovellus löytää uuden laitteen ja ottaa sen
haltuun:
- Se luo omistajan, jolla on satunnainen salasana. Salasana tallentuu puhelimen
  avainnippuun ja näkyy vain sinulle sovelluksessa.
- Se lisää Klevra-integraation ja liittää laitteen Klevra-kotiisi.

🔴 **Tee käyttöönotto heti**, ja käynnistä laite vain omassa kotiverkossasi. Siihen asti
kun omistaja on luotu, kuka tahansa samassa verkossa voi ottaa laitteen haltuunsa.
Jos sovellus ilmoittaa, että laite on jo jonkun muun hallussa, kirjoita kortti uudelleen
(kohta 2) ja aloita alusta.

## Kun verkossa on jo toinen Home Assistant

Jos kotona on jo käytössä Home Assistant, toimi näin:

1. **Etsi uuden laitteen osoite.** Molemmat laitteet käyttävät nimeä
   `homeassistant.local`, joten nimi voi viitata vanhaan laitteeseen. Etsi uusi
   laite reitittimen sovelluksen laitelistasta. Nimi on *homeassistant*, ja uusin
   laite tai juuri liitetty kaapeli auttaa erottamaan sen. Avaa selaimessa
   `http://<uuden laitteen IP>` (ilman porttia; `:8123` ei välttämättä vastaa).
2. **Tunnista vapaa laite.** Uusi laite näyttää ensin sivun «Valmistellaan Home
   Assistantia» ja valmiina tervetulosivun, jossa luodaan omistaja. Vanha Home
   Assistant pyytää aina kirjautumista. **Älä luo omistajaa selaimessa**, vaan anna
   Klevra-sovelluksen ottaa laite haltuun (kohta 4). Jos sovellus näyttää useamman
   laitteen, valitse se, joka on vapaa.
3. **Luo Klevra Homessa uusi paikka ennen liitosta**, esimerkiksi «Testi-Pi». Liitä uusi
   laite siihen siltatunnuksella. Näin olemassa olevan kodin liitos ei korvaudu.

Kaikissa laitteissa on sama kuva, joten kuvaan ei voi asettaa laitekohtaista nimeä.
Nimen voi vaihtaa käyttöönoton jälkeen: *Asetukset → Järjestelmä → Verkko →
Isäntänimi* (esimerkiksi `klevra-testi`), jolloin osoite on `http://klevra-testi.local`.

## Marketplace (entinen HACS, valinnainen)

HACS on Home Assistantin versiosta 2026.11 alkaen rakennettu Home Assistantiin nimellä
Marketplace, joten sitä ei tarvitse asentaa erikseen. Klevra-integraatio päivittää itsensä
ilman sitä. Jos haluat käyttää Marketplacea, valitse Home Assistantissa
*Asetukset → Laitteet ja palvelut → Lisää integraatio → Marketplace* ja seuraa
GitHub-kirjautumisen ohjetta.

Klevra-sovelluksen yhteisön integraatioiden «Lataa»-nappi (esimerkiksi LK Systems / myLK,
ConnectLife) käyttää Marketplacea Klevra-lisäosan versiosta 1.85.0 alkaen. Ota Marketplace
käyttöön kerran ja hyväksy sen varoitus avaamalla Marketplace-paneeli Home Assistantissa.
Ilman hyväksyntää Klevra ei lataa mitään, vaan kertoo, mitä puuttuu.

## Päivitykset

Kuvaa ei tarvitse kirjoittaa uudelleen päivityksiä varten. Home Assistant OS ja
Home Assistant päivittyvät HA:n omalla päivityksellä (*Asetukset → Päivitykset*).
Klevra-integraatio päivittää itsensä. Tee ensimmäinen päivitys käsin heti liittämisen jälkeen
(*Asetukset → Home Assistant → Päivitykset* Klevra-sovelluksessa), koska vanha versio odottaa muuten noin viikon. Uusi levykuva tarvitaan vain uusiin laitteisiin.

## Ongelmia

- **homeassistant.local ei vastaa:** odota 20 minuuttia. Tarkista verkkopiuha ja
  reitittimen laitelista. Jotkin reitittimet eivät välitä .local-nimiä.
- **Laite ei käynnisty lainkaan:** kirjoita kortti uudelleen Imagerilla ja varmista,
  että valitsit oikean laitteen (Pi 5 / Pi 4) ja oikean zipin.
