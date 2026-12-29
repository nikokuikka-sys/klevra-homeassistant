# Radiokanavat: sopimus kodin ja palvelimen välillä

Niko 28.12.2026 klo 16.30, hyväksytty «Rakenna kaikki». Koodi: `radio.py` ja `radiotauko.py`. Testit: `tests/test_radio.py`, `tests_ha/test_radio_ha.py`.
Lähde on Music Assistantin oma RadioBrowser. Suunnitelma: klevra-home `docs/suunnitelmat/RADIO-2812.md`.

🔴 Käyttöoikeutta kanaviin ei ole vahvistettu, joten ominaisuus on kytkimen takana, oletus pois, ja aluksi vain Klevran omassa kodissa.

## 1. Kytkin
Palvelimen havaintovastauksen kenttä `radio: true`. Puuttuva tai muu arvo = pois. Kytkin koskee vain käyttöönottoa. Se on eri kuin Spotifyn `spotify_liitos`.
Sovellukselle radion piilottaa ja soiton estää palvelin.

## 2. `radio_aloita`
Pyyntö: `{vahvistettu: true, vahvistettu_aika, vahvistus_id: "radio_aloita:<32 heksaa>"}`. Vahvistus toimii kuten Spotifyn liitoksessa (docs/SPOTIFY-LIITOS.md): kerran, 120 s.
Vastaus: `{radio: {tila: "kaytossa", lisatty: true|false}}`. `lisatty: false` = radio oli jo käytössä.

Klevra avaa Music Assistantiin yhden yhteyden Home Assistantin omistajana, lisää lähteen ja sulkee yhteyden. Lähetetään vain `config/providers` ja `config/providers/setup`,
ja ainoa sallittu uusi lähde on `radiobrowser`. Lähdettä ei poisteta, eikä pois otettua käännetä päälle.

| Syy | Merkitys |
|---|---|
| `ei_kaytossa` | Kytkin on pois |
| `vain_omistaja` | Klevralle on jaettu vain osa kodin laitteista |
| `vahvistus_tarvitaan`, `vahvistus_vanhentunut` | Vahvistus puuttuu tai on käytetty |
| `musiikki_ei_valmis` | Music Assistant ei ole käynnissä tai liitetty |
| `radio_luettelo_ei_vastaa` | Music Assistant kokeilee luettelon ennen lisäystä. Lähdettä ei syntynyt: yritä uudelleen |
| `radio_pois` | RadioBrowser on otettu pois päältä Music Assistantissa |
| `ma_*`, `ei_oikeutta`, `omistaja_puuttuu`, `omistajalla_ei_tunnusta`, `yhteys_katkesi` | Kuten Spotifyn liitoksessa |

## 3. `radio_kanavat`
Vain luku. Pyyntö `{}`, vastaus:
`{radio: {ma: true|false, tila: "kaytossa"|"ei_kaytossa"|"luettelo_ei_vastaa"|null, kanavat: [{uri, nimi}], viimeksi: [{uri, nimi}]}}`

- `kanavat`: Suomen kanavat, kuunnelluin ensin, enintään 400. Samanniminen on mukana kerran. Music Assistant pitää luettelon muistissa vuorokauden.
- `viimeksi`: enintään 6 viimeksi kuunneltua suomalaista kanavaa. Music Assistant ei kerro kuunteluaikaa.
- 🔴 Logon, kotisivun ja lähetyksen osoite ei lähde kotoa. Myöskään soittimen kansikuvaa ei anneta, kun radio soi.
- 🔴 Haku tehdään sovelluksessa tästä luettelosta, joten hakuteksti ei tule kotiin eikä lokiin.
- Kun radio on käytössä, `musiikki_haku` ei pyydä radioita. Muuten Music Assistant lähettäisi musiikkihaun sanat kanavaluetteloon.

## 4. Soitto
`media_player.play_media`, `media_content_id: "radiobrowser://radio/<uuid>"`, `media_content_type: "music"`, `enqueue: "replace"`. Muu osoite hylätään (`MEDIA_URI`), myös palvelimella.
Kanavan lähetysosoite haetaan luettelosta joka soitolla. Pysäytys on `media_stop`.

## 5. Hälytys
Palohälytys ja vesivuodon kuulutus pysäyttävät radion kaikista kaiuttimista. Radio **ei** jatku itsestään, vaan käyttäjä käynnistää sen.
Pysäytys lähtee kuulutuksen rinnalla eikä viivästä sitä. Music Assistant tai kaiutinlisäosa voi yrittää jatkaa radiota, joten tilaa katsotaan sekunnin välein
hälytyksen ajan ja 30 s sen jälkeen. Käyttäjän oma soittokomento lopettaa vartioinnin. Muu musiikki toimii kuten ennenkin.
Tavallinen kuulutus (ovikello, saunan viesti) keskeyttää radion hetkeksi, ja Music Assistant jatkaa sitä. Murtohälyttimeen tätä ei ole kytketty.
