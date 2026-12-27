# Spotifyn liittäminen Klevra Homesta: sopimus v1

Integraation (`spotify.py`), palvelimen ja iOS-sovelluksen yhteinen sopimus. Lähde: Music Assistant 2.11.2, Home Assistant Core ja Supervisor (joulukuu 2026).
Kaikki on kytkimen takana. Oletus on pois. Lisäosan versio, josta toiminnot löytyvät, päätetään julkaisussa.

## 1. Käyttäjän vaiheet

1. **Music Assistant valmiiksi.** Sovellus kysyy luvan: «Klevra kirjautuu Music Assistantiin kotisi Home Assistant -omistajana.» Salasanaa ei kysytä.
2. **Kirjaudu Spotifyhin.** Sovellus avaa Spotifyn sivun. Puhelimen on oltava kodin verkossa, koska Spotify palauttaa selaimen Music Assistantin
   paikalliseen osoitteeseen.
3. **Salli Spotifyn soittomoottorin (Soloist) lataus.**
4. **Luo avain Spotifyn sivulla ja liitä se.** <https://developer.spotify.com/dashboard/soloist>, «Generate API Key».
5. **Valitse laite Spotify-sovelluksessa.** Soita jokin kappale, avaa laitelista ja valitse «Music Assistant Pairing». Aikaa on 5 minuuttia.

Kohdat 2, 4 ja 5 on pakko tehdä Spotifyn omalla sivulla tai sovelluksessa. Tarvitaan Spotify Premium ja sama tili kohdissa 2 ja 5.

## 2. Kytkin

Palvelin lisää havaintovastaukseen `"spotify_liitos": true`. Puuttuva tai muu arvo = pois. Integraatio lukee kentän jokaisesta vastauksesta.
Kun kytkin menee pois, toiminnot vastaavat heti `ei_kaytossa`, eikä keskeneräinen aloitus tai käyttöönotto lähetä enää komentoja, vaikka kytkin
palaisi. Kesken oleva liitos perutaan taustalla, eikä muiden tehtävien ajo odota sitä. Integraation purku tekee saman.

## 3. Toiminnot (`silta_hallinta`)

| Toiminto | Tiedot | Vastaus |
|---|---|---|
| `musiikki_kayttoonotto` | `{vahvistettu: true, vahvistettu_aika, vahvistus_id}` | `{kayttoonotto: "valmis" \| "jo_valmis"}` |
| `spotify_aloita` | `{vahvistettu: true, vahvistettu_aika, vahvistus_id}` | `{spotify: Tila}` |
| `spotify_tila` | `{}` | `{spotify: Tila}`, vain luku, kysely 2–3 s välein |
| `spotify_jatka` | `{liitos, lupa: true}` tai `{liitos, syote: {julkinen, sinetti}}` | `{spotify: Tila}` |
| `spotify_peru` | `{liitos}` | `{spotify: Tila}` |

- `vahvistettu_aika` on **palvelimen** asettama Unix-aika sekunteina siltä hetkeltä, kun omistaja painoi nappia. Sovelluksen lähettämä arvo korvataan.
  Integraatio hylkää yli 120 s vanhan vahvistuksen (`vahvistus_vanhentunut`). Puuttuva tai kelvoton arvo on `vahvistus_tarvitaan`.
- `vahvistus_id` on **palvelimen** luoma kertakäyttöinen tunniste: `<toiminto>:<32 satunnaista heksaa>`, esim. `spotify_aloita:` + 16 satunnaista tavua
  heksoina. Jokaisella painalluksella on uusi. Sovelluksen lähettämä arvo korvataan. Puuttuva, kelvoton tai toisen toiminnon tunniste on
  `vahvistus_tarvitaan`, jo käytetty `vahvistus_vanhentunut`. Integraatio kirjaa käytön levylle ennen kuin se tekee mitään ja muistaa sen tunnin, myös
  uudelleenkäynnistyksen yli.
- Järjestys: `musiikki_liita` → `musiikki_kayttoonotto`, kun `musiikki_tila.odottaa_syy` on `ma_onboarding` → odota, että `odottaa_syy` on `spotify` →
  `spotify_aloita`. Käyttöönoton jälkeen integraatio jatkaa liitosta itse. `musiikki_liita` voi silti olla tarpeen, jos vaihe jää `integraatio`on.
- `spotify_aloita`, kun liitos on jo kesken, palauttaa kesken olevan tilan eikä aloita toista.

## 4. Tila

```json
{"tila": "kaynnissa", "liitos": "32 heksaa", "vaihe": "avain", "paattyy": 1798300000,
 "osoite": null, "avain_julkinen": "base64, 32 tavua", "laite": null, "huomautus": null, "syy": null}
```

`tila`: `ei_kaynnissa` | `kaynnissa` | `valmis` | `virhe`. Kaikki kentät ovat aina mukana. `paattyy` on vaiheen takaraja (Unix-sekunnit) tai `null`.

| `vaihe` | Sovellus näyttää | Kentät | Jatko |
|---|---|---|---|
| `tyostaa` | odotus | | itsestään |
| `kirjautuminen` | «Kirjaudu Spotifyhin» | `osoite` | itsestään, kun kirjautuminen on tehty |
| `lupa` | Soloist-latauksen lupa ja linkit Spotifyn ehtoihin | | `spotify_jatka {liitos, lupa: true}` |
| `avain` | ohje, linkki ja liitäkenttä | `avain_julkinen`, `huomautus` | `spotify_jatka {liitos, syote}` |
| `paritus` | ohje laitteen valintaan | `laite` | itsestään |

- Lupaa ei saa olettaa: `lupa: true` lähtee vain käyttäjän painalluksesta. Kieltäytyminen on `spotify_peru`.
- `osoite` alkaa aina `https://accounts.spotify.com/authorize?`. Avaa järjestelmän selaimessa (`SFSafariViewController`), älä upotetussa näkymässä.
- `huomautus` (vaihe `avain`): `avain_lyhyt`, `paritus_ei_valmis`, `paritus_epaonnistui`, `eri_tili`, `lataus_epaonnistui` tai `muu`.
  Pyydä avain uudelleen. `avain_julkinen` on silloin uusi, joten salaa aina viimeksi luetulla.
- Koko liitoksella on aikaa 30 minuuttia.

## 5. Virheet

Toiminnon hylkäys (`syy`):

| Syy | Merkitys |
|---|---|
| `ei_kaytossa` | kytkin on pois |
| `vain_omistaja` | koti on rajattu jaettuihin laitteisiin |
| `vahvistus_tarvitaan`, `vahvistus_vanhentunut` | pyydä vahvistus uudelleen |
| `musiikki_ei_valmis` | Music Assistant puuttuu, ei ole käynnissä tai käyttöönotto on kesken |
| `spotify_jo_liitetty` | Spotify on jo Music Assistantissa. Olemassa olevaa ei muuteta |
| `omistaja_puuttuu`, `omistajalla_ei_tunnusta` | Home Assistantissa ei ole omistajaa, jolla on käyttäjätunnus |
| `ma_ei_vastaa` | yhteys Music Assistantiin ei auennut |
| `ma_kirjautuminen_estetty` | Music Assistant ei hyväksynyt omistajaa (esim. käyttäjä on estetty siellä) |
| `ei_oikeutta` | omistajan Music Assistant -käyttäjällä ei ole oikeutta lisätä musiikkilähdettä |
| `ma_versio_ei_tuettu` | Music Assistant on vanhempi kuin 2.11 |
| `liitosta_ei_ole`, `vaara_vaihe` | tila on vanhentunut, lue `spotify_tila` |
| `avain_ei_kelpaa` | salaus ei aukea tai avain on väärän muotoinen |

Liitos päättyi (`tila: "virhe"`, `syy`): `premium_vaaditaan`, `tili_jo_liitetty`, `soloist_ei_tueta`, `aikaraja`, `peruttu`, `yhteys_katkesi`,
`tuntematon_vaihe` (Music Assistant on muuttunut) tai `ma_virhe`. Aloita silloin alusta.
`ma_virhe` tulee myös, jos Music Assistant ei saa Spotifya käyntiin viimeisessä vaiheessa (esim. Soloistin lataus katkeaa). Silloin mitään ei tallentunut.

Music Assistantin omia virhetekstejä ei välitetä, koska niissä voi olla Spotifyn vastauksen sisältöä.

## 6. Avaimen salaus

Sovellus salaa avaimen kodille. Palvelin näkee vain salatun tekstin. Tapa on sama kuin varmuuskopioavaimen siirrossa (`pilvivarmuus.py`), mutta `info` on eri.

1. Luo kertakäyttöinen X25519-avainpari.
2. `jaettu = X25519(oma yksityinen, avain_julkinen)`
3. `suola = oma julkinen (32 tavua) + avain_julkinen (32 tavua)`
4. `info = "klevra-spotify-avain-v1|" + liitos` (ASCII)
5. `avain = HKDF-SHA256(jaettu, suola, info, 32 tavua)`
6. `sinetti = AES-256-GCM`, nonce 12 satunnaista tavua, ei lisätietoa (AAD). Muoto nonce + salattu + tunniste 16 = CryptoKitin `AES.GCM.SealedBox.combined`.
7. Lähetä `syote: {julkinen: base64(oma julkinen), sinetti: base64(sinetti)}`.

Poista avaimen alusta ja lopusta tyhjät ennen salausta. Avain on 16–512 tulostuvaa ASCII-merkkiä ilman välejä. Sovellus ei tallenna sitä.

**Raja:** salaus suojaa avaimen kannalta, lokeilta ja varmuuskopioilta. Se ei suojaa palvelimelta, joka vaihtaisi `avain_julkinen`-kentän omaansa.

### Testivektori

Avaimet ovat vain testiä varten (tavut 1–32 ja 33–64, nonce 0–11). Kaikki arvot ovat base64-muodossa, paitsi `liitos` ja selkoteksti.

| Kenttä | Arvo |
|---|---|
| liitos | `0123456789abcdef0123456789abcdef` |
| kodin yksityinen | `AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA=` |
| `avain_julkinen` | `B6N8vBQgk8i3VdwbEOhstCY3StFqqFPtC9/AsrhtHHw=` |
| sovelluksen yksityinen | `ISIjJCUmJygpKissLS4vMDEyMzQ1Njc4OTo7PD0+P0A=` |
| `syote.julkinen` | `WGmv9FBUlzLLqu1eXfmzCm2jHLDldCutWtShp2jxpns=` |
| jaettu | `qE3Hw8jwWLGy3EzR6bXcCnmH+ItqlWTN4zkfxCEVnnc=` |
| AES-avain | `rBCgGa+KfyRxr+pw8+z/DbBkazyzXPpQnRFek5/DL5k=` |
| nonce | `AAECAwQFBgcICQoL` |
| selkoteksti | `TESTIAVAIN-ei-oikea-0123456789` |
| `syote.sinetti` | `AAECAwQFBgcICQoL08NS0bGI+OV1qFJfmoOCP3pgdu3WvxC5h2RkVZPl0Q1frAnHH1/iOnZtGfPQAw==` |

## 7. Palvelimen velvollisuudet

- Toiminnot vain kodin omistajalle. `spotify_aloita` ja `musiikki_kayttoonotto` vain sovelluksen painalluksesta, ei automaatiosta eikä avustajalta.
- Asettaa `vahvistettu_aika`- ja `vahvistus_id`-kentät itse.
- `spotify_jatka`: hyväksyy vain kentät `liitos`, `lupa` ja `syote {julkinen, sinetti}`. Hylkää selväkielisen avaimen kaikissa muissa kentissä.
  `syote` pyyhitään noudettaessa kuten nyt, ja lokiin menevät vain kenttien nimet.
- `spotify.osoite` ei jää kantaan eikä lokiin: siinä on kodin paikallinen osoite ja kertakäyttöinen paluuosoite. Pidä se vain muistissa ja pyyhi tuloksesta,
  kun sovellus on lukenut sen, viimeistään vaiheen vaihtuessa. Koti antaa osoitteen jokaisessa `spotify_tila`-vastauksessa niin kauan kuin vaihe on
  `kirjautuminen`, joten matkalla kadonnut vastaus korjautuu seuraavalla kyselyllä.

## 8. Mitä integraatio tekee ja ei tee

- Ingress-istunto luodaan vain vahvistetusta pyynnöstä Home Assistantin omistajalle ja vain Music Assistantin osoitteeseen. Yhteys suljetaan ja tunnus
  unohdetaan heti työn jälkeen. Tunnusta ei tallenneta eikä kirjata. **Supervisorissa ei ole istunnon poistoa**, joten se vanhenee siellä itse 15 minuutissa.
- Sallitut komennot: `config/onboard_complete`, `config/providers/setup` (vain `spotify`), `config/flows/submit` (vain neljä tunnettua kenttää), `config/flows/get`, `config/flows/abort`.
- Olemassa olevia Music Assistantin asetuksia ei muuteta eikä poisteta. Kirjautuminen itsessään luo Music Assistantiin omistajan käyttäjän tai yhdistää
  samannimisen käyttäjän ja päivittää sen nimen ja kuvan. Sama tapahtuu, kun omistaja avaa Music Assistantin Home Assistantin valikosta.
- Oletukset: soittomoottori `soloist` ja oma kehittäjäavain pois.
- Avain on kotona vain muistissa sen ajan, kun se välitetään Music Assistantille, joka tallentaa sen salattuna.
