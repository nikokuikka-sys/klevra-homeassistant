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
| `spotify_uudelleen` | `{vahvistettu: true, vahvistettu_aika, vahvistus_id}` | `{spotify: Tila}`, olemassa oleva lähde uudelleen Soloistilla |
| `spotify_connect` | `{vahvistettu: true, vahvistettu_aika, vahvistus_id}` | `{spotify: Tila}`, kaiuttimet Spotify-sovellukseen (luku 10) |
| `musiikki_kunto` | `{}` tai `{vahvistettu: true, vahvistettu_aika, vahvistus_id}` | `{musiikki_kunto}`, vain luku (luku 9) |
| `musiikki_synkkaa` | `{vahvistettu: true, vahvistettu_aika, vahvistus_id}` | `{soittolistahaku: {aloitettu, haku}}`, Spotifyn soittolistat heti (luku 11) |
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
- `spotify_uudelleen` korjaa lähteen, joka on Music Assistantissa mutta ei käytettävissä. Vaiheet, tila, `spotify_jatka` ja `spotify_peru` ovat samat kuin
  uudessa liitoksessa. Kumpi tarvitaan, on `musiikki_tila.spotify_toiminto` (`spotify_aloita` | `spotify_uudelleen` | `null`). Lähteen tunnusta ei anneta
  sovellukselle: jos lähteitä on monta, korjataan ainoa rikkinäinen. Music Assistant tallentaa uudet tiedot vasta onnistuneessa lopussa.
- `spotify_aloita` ja `spotify_uudelleen`, kun liitos on jo kesken, palauttaa kesken olevan tilan eikä aloita toista.

## 4. Tila

```json
{"tila": "kaynnissa", "liitos": "32 heksaa", "vaihe": "avain", "paattyy": 1798300000,
 "osoite": null, "avain_julkinen": "base64, 32 tavua", "laite": null, "huomautus": null, "syy": null,
 "connect": null}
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
| `spotify_uudelleen_tarvitaan` | `spotify_aloita`: lähde on jo Music Assistantissa mutta ei käytettävissä. Käytä toimintoa `spotify_uudelleen` |
| `spotify_puuttuu` | `spotify_uudelleen` ja `spotify_connect`: käytössä olevaa Spotify-lähdettä ei ole |
| `spotify_useita` | `spotify_uudelleen`: lähteitä on monta, eikä korjattavaa voi päätellä. Korjaa Music Assistantissa |
| `omistaja_puuttuu`, `omistajalla_ei_tunnusta` | Home Assistantissa ei ole omistajaa, jolla on käyttäjätunnus |
| `ma_ei_vastaa` | yhteys Music Assistantiin ei auennut |
| `ma_kirjautuminen_estetty` | Music Assistant ei hyväksynyt omistajaa (esim. käyttäjä on estetty siellä) |
| `ei_oikeutta` | omistajan Music Assistant -käyttäjällä ei ole oikeutta lisätä musiikkilähdettä |
| `ma_versio_ei_tuettu` | Music Assistant on vanhempi kuin 2.11 |
| `liitosta_ei_ole`, `vaara_vaihe` | tila on vanhentunut, lue `spotify_tila` |
| `avain_ei_kelpaa` | salaus ei aukea tai avain on väärän muotoinen |

Liitos päättyi (`tila: "virhe"`, `syy`): `premium_vaaditaan`, `tili_jo_liitetty`, `vaara_tili`, `soloist_ei_tueta`, `oma_kehittajaavain`, `aikaraja`, `peruttu`, `yhteys_katkesi`,
`tuntematon_vaihe` (Music Assistant on muuttunut) tai `ma_virhe`. Aloita silloin alusta.
`ma_virhe` tulee myös, jos Music Assistant ei saa Spotifya käyntiin viimeisessä vaiheessa (esim. Soloistin lataus katkeaa). Silloin mitään ei tallentunut.
`vaara_tili`: uudelleenmäärityksessä kirjauduttiin eri tilille kuin ennen. `oma_kehittajaavain`: lähteellä on omistajan oma Spotify-kehittäjäavain, jonka
liitos poistaisi. Mitään ei muutettu, ja lähde korjataan Music Assistantissa.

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
- Sallitut komennot: `config/onboard_complete`, `config/providers` ja `config/providers/setup` (vain `spotify` ja `spotify_connect`), `config/providers/get_value` ja `config/providers/save` (vain Spotify Connectin `connected_players`), `config/providers/reconfigure` (vain Spotify-lähde), `diagnostics/get`, `music/sync` (vain Spotify-lähteet ja vain soittolistat), `tasks/get` (vain saman haun tila), `config/flows/submit` (vain tunnetut kentät), `config/flows/get`, `config/flows/abort`.
- Olemassa olevia Music Assistantin asetuksia ei poisteta. Muutoksia on kaksi: `spotify_uudelleen` vaihtaa omistajan pyynnöstä yhden Spotify-lähteen
  kirjautumisen ja soittomoottorin, ja Klevran kaiuttimet lisätään Spotify Connectin soittimiin (aiemmin valitut säilyvät). Kirjautuminen itsessään luo Music Assistantiin omistajan käyttäjän tai yhdistää
  samannimisen käyttäjän ja päivittää sen nimen ja kuvan. Sama tapahtuu, kun omistaja avaa Music Assistantin Home Assistantin valikosta.
- Oletukset: soittomoottori `soloist` ja oma kehittäjäavain pois.
- Avain on kotona vain muistissa sen ajan, kun se välitetään Music Assistantille, joka tallentaa sen salattuna.

## 9. Soiton syy (`soittosyy.py`)

`media_player.play_media` ajetaan omassa taustatehtävässä. Palvelun virhe luokitellaan, ja Music Assistantin soittimen tilaa seurataan enintään 40 s.

**Yksi uusi yritys.** Jos Music Assistant hyväksyi soiton, mutta kaiutin on yhä hiljaa 18 s:n kuluttua (Spotifyn istunto oli vapautumassa), sama soitto lähetetään kerran uudelleen ja odotetaan vielä 25 s. Heräävää kaiutinta odotetaan 8 s. Uutta yritystä ei tehdä, jos soitto lisättiin jonoon, kaiutin soi tai puskuroi, uudempi komento on tullut, soitto ehti jo alkaa tai on tauolla, painalluksesta on yli 60 s, Spotify soi toisessa kaiuttimessa tai puhelimesta, palohälytys tai kuulutus on kesken, tai syy ei korjaannu yrittämällä (kirjautuminen, oikeus, tyhjä lista). Virheeseen päättynyttä palvelua ei yritetä tällä säännöllä uudelleen.
Pyynnöllä on yksi tulos: havaintokutsun `lisaosa.soittovuorot`-rivi `{komento, entiteetti, kohde, tila, koodi, syy, siirretty_pois, ika_s}` (soittovuoro.py)
saa kentän `soitto`: `{tila, syy, soitin, ika_s}`. Rivin omat kentät kertovat, menikö komento läpi, ja `soitto`, soiko musiikki ja miksi ei. Rivi lähtee
kahden minuutin ajan, ja niin kauan kuin sen `soitto` on alle tunnin vanha. `soitto` puuttuu, jos soittoa ei aloitettu (palohälytys, kuulutus, vanhentunut
pyyntö, suojattu laite). Soitto kuuluu soittimelle `kohde` (ryhmän johtaja). Alla olevat `tila` ja `syy` ovat kentän `soitto` arvoja.

`tila`: `kesken` | `soi` | `virhe` | `siirtyi` | `tauolla` | `keskeytyi` (uusi komento samaan soittimeen) | `lahetetty` (lisäys jonoon) | `jonossa`.
Myöhempi tieto voi tarkentaa tulosta: `virhe` voi vaihtua tilaksi `soi`, jos Music Assistant saa kappaleen soimaan vasta 40 s:n jälkeen.

| `syy` | Merkitys | Korjaus |
|---|---|---|
| `moottori_vanhentunut` | Spotify ei anna tilin soittaa vanhalla moottorilla (librespot) | `spotify_uudelleen` |
| `spotify_kirjautuminen_vanhentunut` | kirjautuminen tai paritus on vanhentunut | `spotify_uudelleen` |
| `moottori_ei_kaynnisty` | moottori ei anna ääntä, ei käynnisty tai jäi jumiin | lähteen uudelleenlataus Music Assistantissa |
| `spotify_varattu` | tili soi jo toisessa Music Assistantin soittimessa (virhekoodi 29). `soitin` on sen nimi tai `null` | pysäytä se ensin |
| `soi_muualla` | tili soi laitteessa, joka ei ole Music Assistantissa. `soitin` on laitteen nimi, jos se tiedetään | |
| `ei_oikeutta` | kappale ei ole tilin tai maan valikoimassa, tai Premium puuttuu | |
| `spotify_siirtyi` (`tila` `siirtyi`) | soitto alkoi, mutta Spotify-sovellus siirsi sen toiseen laitteeseen tai samaan kaiuttimeen puhelimen ohjaukseen | |
| `spotify_tauko` (`tila` `tauolla`) | soitto laitettiin tauolle Spotify-sovelluksesta | |
| `lista_tyhja` | listassa ei ole soitettavaa: se on tyhjä, poistettu, kokonaan estetty tai Spotifyn oma, jonka kappaleita rajapinta ei anna | |
| `soitin_ei_vastaa` | kaiutin ei vastaa tai ei ala soittaa | |
| `tuntematon` | syytä ei saatu luettua | |

Music Assistant antaa rajapinnassaan useimmiten vain yleisen virheen. Silloin syy luetaan Spotify-lähteen tilasta ja sen jälkeen Music Assistantin
sovelluksen lokista Supervisorilta (vain tämän yrityksen aikana kirjatut varoitukset). Lokista lähtee eteenpäin vain syykoodi. Jos syytä ei löydy, lähde on
kunnossa eikä ääntä tullut 15 sekuntiin, syy on `moottori_ei_kaynnisty`.

Alkanutta Spotify-soittoa seurataan 12 tuntia tai seuraavaan komentoon asti. Kun Spotify-sovellus vie soiton, Music Assistant pysäyttää jonon ilman
virhettä. Se tunnistetaan Music Assistantin lokirivistä, ja `ika_s` lasketaan silloin siirtymisestä.

`musiikki_kunto`:

```json
{"music_assistant": {"yhdistetty": true, "versio": "2.11.2"}, "spotify": {"tila": "kirjautuminen", "syy": "moottori_vanhentunut"},
 "moottori": {"tila": "vahvistus_tarvitaan"}, "soitot": [], "korjaus": "spotify_uudelleen"}
```

- `spotify.tila`: `kunnossa` | `latautuu` | `pois` | `puuttuu` | `kirjautuminen` | `virhe` | `ei_tiedossa`. `korjaus`: `spotify_uudelleen` | `lahteen_uudelleenlataus` | `null`.
- Moottorin tiedot (`laji`, `versio`, `asennettu`, `paritettu` ja viisi viimeistä ajoa) ovat vain Music Assistantin diagnostiikassa, joka vaatii hallinnoijan.
  Ne luetaan vain omistajan vahvistamasta pyynnöstä samalla lyhyellä yhteydellä kuin liitos. Muuten `moottori.tila` on `vahvistus_tarvitaan` tai `ei_tiedossa` ja `syy`.
- Kappaleita, tilitunnuksia, avaimia ja Music Assistantin tekstejä ei palauteta.
- `musiikki_tila.spotify` on tosi vain, kun lähde on käytettävissä. Lähteen tila on kentässä `spotify_lahde`.

## 10. Kaiuttimet Spotify-sovelluksen laitelistassa (Spotify Connect)

Music Assistantin lisäosa `spotify_connect` näyttää valitut soittimet laitteina puhelimen Spotify-sovelluksessa. Sama kytkin kuin liitoksella.

**Mitkä kaiuttimet:** kaikki Klevraan jaetut Music Assistantin soittimet ja Klevran omat Bluetooth-kaiuttimet. Ei televisioita, Music Assistantin
selainnäyttöjä eikä käytöstä poistettuja. Käsin valitut soittimet säilyvät. Jokainen kaiutin on oma moottoriprosessinsa Music Assistantissa.
Jos Spotify on jo liitetty Soloistilla, `spotify_connect` käyttää lähteen omaa avainta: mitään ei kysytä, eikä toista lähdettä tehdä.

- **Vain omalla vahvistuksella:** `spotify_connect`, kun `musiikki_tila.spotify_connect_toiminto` on `spotify_connect`. Yksi vahvistus lisää kaikki
  puuttuvat kaiuttimet, ja niiden määrä on kentässä `musiikki_tila.spotify_connect.puuttuu`. Eteneminen `spotify_tila`ssa.
- Spotifyn liitos tai kaiuttimen liittäminen ei lisää mitään. Sovellus kysyy vahvistuksen heti liitoksen jälkeen, ja uudesta kaiuttimesta uudelleen.

`connect`: `null` tai `{"tila": "kaynnissa" | "valmis" | "virhe", "kaiuttimia": 2, "syy": null}`. Syyt: `ei_kaiuttimia` (Klevralla ei ole kaiutinta
Music Assistantissa), `connect_avain_puuttuu` (Spotify-lähteellä ei ole Soloist-avainta: `spotify_uudelleen`), `connect_pois` (omistaja on poistanut
Connectin käytöstä Music Assistantissa, eikä sitä kytketä takaisin), `connect_ei_onnistu`, sekä luvun 5 `soloist_ei_tueta`, `aikaraja`, `peruttu`,
`yhteys_katkesi`, `tuntematon_vaihe`, `ma_ei_vastaa` ja `ma_virhe`. Toiminnossa `spotify_connect` sama syy on myös kentässä `syy`.

`musiikki_tila.spotify_connect`: `null` (Spotifya ei ole liitetty tai kytkin on pois) tai `{"tila", "kaiuttimia", "puuttuu"}`. `tila` kuten luvun 9
`spotify.tila`. `puuttuu` on niiden Klevran kaiuttimien määrä, jotka eivät näy Spotifyssa.

**Soitto Spotify-sovelluksesta näkyy ja tottelee Klevrassa** (todettu Music Assistant 2.11.2:lla, moottori tynkänä): `media_title`, `media_artist`,
`media_album_name`, kansi, kesto, kohta ja voimakkuus tulevat soittimen tilaan. Tauko, jatko, seuraava, edellinen ja voimakkuus menevät moottorille, ja
puhelimen tauko, kappaleen vaihto ja voimakkuus näkyvät soittimessa. Tunniste: `media_content_id` alkaa `spotify_connect://`. `musiikki_jono` on silloin
tyhjä, koska jono on Spotifyssa. Siirto toiseen huoneeseen hylätään syyllä `soi_spotify_sovelluksesta`: Music Assistant siirtäisi kaiuttimen vanhan jonon.
Kuulutus ja palohälytys keskeyttävät soiton, joka jatkuu niiden jälkeen. Hälytyksen aikana puhelimen voimakkuussäädin ei hiljennä kaiutinta.

**Yksi tili soi yhdessä paikassa.** Lähde ja Connect voivat olla käytössä yhtä aikaa, mutta ne soivat vuorotellen:

- Puhelin ottaa soiton: Klevran aloittama soitto loppuu, ja `soitto` kertoo `spotify_siirtyi`. Jos puhelin valitsi saman kaiuttimen, se jatkaa soimista.
- Klevra aloittaa soiton: puhelimen soitto loppuu. Jos sama kaiutin soi Connectilla, integraatio vapauttaa sen ensin (`players/cmd/select_source`), koska
  Music Assistant 2.11.2 pysäyttäisi muuten juuri alkaneen soiton.

Kaiuttimen lisäys tallentaa Connectin asetuksen, mikä katkaisee hetkeksi Connectilla soivan musiikin.
Spotifyssa laitteen nimi on `<kaiutin> | Music Assistant` (Music Assistantin oletus).

## 11. Uudet soittolistat Spotifysta heti (`soittolistahaku.py`)

Music Assistant hakee soittolistat Spotifysta itse 12 tunnin välein. `musiikki_synkkaa` käynnistää saman haun heti: komento `music/sync`, vain käytössä
olevat Spotify-lähteet ja vain soittolistat. Komento vaatii hallinnoijan oikeudet, joita Home Assistantin integraation tunnuksella ei ole. Siksi kytkin,
omistajan vahvistus ja yhteyden rajat ovat samat kuin liitoksella. Spotifyyn ei kirjoiteta mitään.

- **Enintään kerran 5 minuutissa**, myös uudelleenkäynnistyksen yli. Liian aikainen tai kesken oleva pyyntö palauttaa tilan ja `aloitettu: false`.
- **Haku avattaessa** (Niko 29.12.2026): koti hakee listat itse taustalla, kun `musiikki_soittolistat` luetaan, enintään 5 minuutin välein (1.180.0; ennen puolen tunnin). Epäonnistuneen haun
  jälkeen uusi saa alkaa jo minuutin päästä, myös napista. Oletus päällä, mutta vain
  kodissa, jossa liitos on sallittu (palvelimen `KLEVRA_SPOTIFY_LIITOS_KODIT`). Lukija saa nykyiset listat heti, ja `tila` on `kaynnissa`, kunnes haku on ohi. Omistaja ottaa haun
  pois kentällä `itse: false` samassa vahvistetussa pyynnössä ja takaisin kentällä `itse: true`. Valinta säilyy uudelleenkäynnistyksen yli. Jos valintaa ei voi lukea, koti ei hae itse, ja jos sitä ei voi
  tallentaa, vastaus on `tallennus_ei_onnistunut` ja vanha valinta jää voimaan. Haku ei ala, kun Spotifyn liitos on kesken, eikä Klevran tuen tai vieraan luvusta (`ei_hakua: true`).
  Koti, jossa ei voi hakea lainkaan (Spotify, omistaja tai hänen tunnuksensa puuttuu, tai Music Assistantin versiota ei tueta), ei näytä avaajalle virhettä: syy on kentässä `itse_syy` (1.180.0), muuten `null`.
- Eteneminen luetaan `musiikki_soittolistat`-vastauksen kentästä `haku`. `null` = hakua ei voi käynnistää (kytkin on pois tai koti on rajattu).

`haku`: `{"tila": "ei_tiedossa" | "kaynnissa" | "valmis" | "virhe", "viimeksi": 1798460000 | null, "uudelleen_s": 0, "syy": null, "itse": true, "itse_syy": null}`.
`viimeksi` on viimeisin tällä toiminnolla onnistunut haku (Unix-sekunnit). Music Assistantin omien hakujen aikaa integraation tunnus ei näe, joten sovellus
ei saa väittää, että listoja ei ole haettu sen jälkeen. `uudelleen_s` kertoo, milloin uusi haku on sallittu.
Syyt: luvun 5 hylkäykset sekä `soittolistahaku_pois` (soittolistojen haku on otettu pois Music Assistantissa). Kentässä `syy`: `aikaraja` (seuranta päättyi
3 minuutissa, haku voi yhä jatkua), `peruttu`, `yhteys_katkesi`, `ma_ei_vastaa` ja `ma_virhe`.

Spotifyn rajapinta antaa soittolistat ilman kansioita (`me/playlists`), joten Spotifyssa tehtyjä kansioita ei voi hakea.

### Listan kappaleet (`musiikki_lista`, Niko 28.12.2026 klo 16.22)

`music/sync` tuo listojen määrän, nimet ja kuvat, mutta ei kappaleita. Music Assistant 2.11.2 pitää kappaleet välimuistissa: koko listan 15 minuuttia ja
Spotifyn sivut 3 tuntia, ja vanhentunutkin sivu annetaan vielä kerran. Klevra pyytää ne uudelleen (`playlist_tracks`, `force_refresh`), kun soittolista avataan.
Lukuoikeus riittää, joten kytkintä tai vahvistusta ei tarvita, ja vaihtuu myös se, mitä lista soittaa.

- Vastaus tulee heti nykyisestä muistista, ja haku tehdään taustalla: Music Assistant lähettää Spotifyyn yhden pyynnön kahdessa sekunnissa (ilman omaa Client ID:tä).
- Soittolistan ensimmäinen sivu (`alku` 0) kertoo `haku`: `kaynnissa`, `valmis`, `virhe` tai `null`, ja `haettu`: viimeisin onnistunut haku (Unix-sekunnit) tai `null`.
  Sovellus kysyy sivun uudelleen, kunnes `haku` ei ole `kaynnissa`. Aika on vain muistissa, joten uudelleenkäynnistyksen jälkeen se on `null`.
- Avaus hakee enintään 5 minuutin välein. `tuore: true` (alas vetäminen) hakee heti, enintään 20 sekunnin välein. Sama lista haetaan kerran kerrallaan.
- Kodissa on enintään kaksi hakua kerrallaan. Muut odottavat, ja viimeksi avattu lista on ensimmäisenä. Yhden haun aikaraja on 5 minuuttia.
- Vanha sovellus saa uuden sisällön toisella avauksella.
