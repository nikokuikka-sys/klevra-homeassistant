# Klevra Kaiuttimet: JSON-rajapinta v1

Sopimus lisäosan ja muiden Klevran osien välillä (Klevran integraatio Home Assistantissa → Klevra Home -sovellus).
Kentät voivat lisääntyä v1:ssä, mutta nykyisiä ei poisteta eikä niiden merkitys muutu. Tuntematon kenttä ohitetaan.

## Osoite ja suojaus

| Kutsuja | Osoite | Tunnistus |
|---|---|---|
| Lisäosan oma sivu (ingress) | suhteellinen `api/v1/…` | Home Assistant on kirjannut käyttäjän; vain osoite `172.30.32.2` (Supervisorin välityspalvelin) kelpaa ilman avainta |
| Klevran integraatio (Home Assistant) | `http://172.30.32.1:8747/api/v1/…` | otsake `Authorization: Bearer <avain>` |

- Palvelu kuuntelee **vain** Supervisorin sisäverkon osoitetta `172.30.32.1`, ei kotiverkkoa. Lisäksi lähettäjän osoitteen on oltava
  verkossa `172.30.32.0/23`; muut saavat 403.
- Avain on lisäosan asetus `rajapinta_avain` (vähintään 32 merkkiä). Integraatio arpoo sen ja asettaa sen Supervisorin kautta samalla tavalla kuin
  etäyhteyden tunnelitokenin, ja käynnistää lisäosan uudelleen. **Tyhjä avain = rajapinta kiinni**, vain ingress toimii.
- Sovellus (iPhone) ei kutsu tätä suoraan eikä saa avainta: pyyntö kulkee integraation kautta.
- Muuttavat pyynnöt (`POST`, `PATCH`, `DELETE`) vaativat `Content-Type: application/json` (tai `audio/wav` kuulutuksessa), muuten 415.
  WAV kelpaa myös nimillä `audio/x-wav`, `audio/wave` ja `audio/vnd.wave`. Tämä estää
  vieraan verkkosivun lomakepyynnöt. Runko enintään 64 kt, kuulutuksen ääni enintään 12 Mt (60 s, 48 kHz, stereo).

## Virheet

Virhevastaus on aina samaa muotoa. `viesti` ja `ohje` ovat valmista näytettävää suomea; BlueZin virhekoodia ei koskaan palauteta.

```json
{"virhe": {"koodi": "varattu_toisella", "viesti": "Kaiutin on ehkä yhteydessä toiseen laitteeseen.",
           "ohje": "Avaa sen puhelimen tai tabletin Bluetooth-asetukset, johon kaiutin on liitetty, ja valitse Unohda tai Katkaise. Laita kaiutin sitten paritustilaan ja yritä uudelleen."}}
```

| koodi | HTTP | Milloin |
|---|---|---|
| `ei_lupaa` | 401 / 403 | avain puuttuu tai on väärä / väärä verkko |
| `vaara_pyynto` | 400 / 415 | kenttä puuttuu tai ei kelpaa (`viesti` kertoo mikä) |
| `ei_loydy` | 404 | kaiutinta tai tehtävää ei ole |
| `ei_sovitinta` | 409 | Bluetooth-sovitinta ei löydy |
| `sovitin_pois` | 409 | sovitin on pois päältä eikä käynnistynyt |
| `bluetooth_ei_vastaa` | 503 | yhteys isännän Bluetooth-palveluun puuttuu |
| `kaynnissa` | 409 | haku tai liittäminen on jo käynnissä |
| `on_jo` | 409 | kaiutin on jo lisätty |
| `vahvista` | 409 | unohtaminen ilman `vahvistus: true` |
| `ei_yhteytta` | 409 | toiminto vaatii yhdistetyn kaiuttimen |
| `ei_vastaa` | tehtävässä / tilassa | kaiutin on sammuksissa tai liian kaukana |
| `varattu_toisella` | tehtävässä / tilassa | kaiutin on **ehkä** kiinni toisessa laitteessa (Bluetooth ei kerro tätä varmasti) |
| `yhteys_katkesi` | tehtävässä / tilassa | kaiutin hyväksyi liittämisen, mutta katkaisi yhteyden toistuvasti |
| `paritus_epaonnistui` | tehtävässä / tilassa | kaiutin hylkäsi parituksen tai paritus on vanhentunut |
| `ei_aanilaite` | tehtävässä | laite ei vastaanota ääntä (A2DP) |
| `aani_ei_valmis` | tehtävässä / tilassa | Bluetooth yhdistyi, mutta Home Assistantin ääni ei löytänyt kaiutinta |
| `sovitin_taynna` | 409 | sovittimella on jo suositeltu määrä kaiuttimia; lisää silti kentällä `ylita_suositus: true` |
| `musiikki_ei_soi` | tilassa | ääniyhteys kaiuttimeen ei aukea; poistuu itsestään, kun musiikki soi |
| `aani_patkii` | tilassa | ääni myöhästyy toistuvasti; poistuu itsestään, kun toisto on taas ehjä |
| `sisainen` | 500 | odottamaton virhe, lisäosan loki kertoo |

## Tehtävät (haku ja liittäminen)

Pitkä toiminto vastaa heti `202` ja tehtävällä. Kysy sitä 1 s välein: `GET /api/v1/tehtavat/{id}`. Tehtävä säilyy 10 minuuttia valmistumisesta.

```json
{"tehtava": {"id": "t_4f1c09", "laji": "haku", "tila": "kaynnissa", "vaihe": "haetaan", "selite": "Etsitään kaiuttimia…",
             "jaljella_s": 24, "tulos": null, "virhe": null}}
```

`tila`: `kaynnissa` | `valmis` | `virhe` | `peruttu`. Kun `tila` on `virhe`, `virhe` on samaa muotoa kuin yllä (`koodi`, `viesti`, `ohje`).
`DELETE /api/v1/tehtavat/{id}` peruu käynnissä olevan.

## Polut

### `GET /api/v1/tila`
Kaikki yhdellä kutsulla. Kysy 3–5 s välein, kun näkymä on auki.

```json
{
  "versio": "0.3.0", "rajapinta": 1,
  "sovittimet": [{"tunnus": "hci0", "osoite": "AA:BB:CC:00:00:01", "nimi": "homeassistant", "paalla": true, "vayla": "uart",
                  "yhdistetty": 1, "lisatty": 1, "suositus": 1, "huomautus": null}],
  "musiikki": {"tila": "yhdistetty", "selite": "Music Assistant löytyi."},
  "kaiuttimet": [ { "…": "kaiutin, alla" } ],
  "halytys": {"kaikki_kuuluvat": false, "ei_kuulu": ["k_9b2e7710"], "palo_kaynnissa": false},
  "haku": null, "bluetooth_virhe": null,
  "asetukset": {"pida_laturissa": false}
}
```

`asetukset` (0.5.0): kodin yhteiset valinnat. **Jos kenttä puuttuu, lisäosa on vanhempi: älä näytä asetusta.**

`musiikki.tila`: `yhdistetty` | `osittain` | `ei_loydy` | `ei_kaiuttimia`. `haku`: käynnissä olevan haun tehtävän id tai `null`.
`bluetooth_virhe`: `{koodi, viesti, ohje}` tai `null`, kun Bluetooth ei ole käytettävissä. Näytä `sovittimet[].huomautus` aina, kun se ei ole `null`.

### Kaiutin

```json
{
  "tunnus": "k_5d02c1aa", "nimi": "Kylpyhuoneen kaiutin", "huone": "Kylpyhuone",
  "osoite": "AA:BB:CC:12:34:56", "osoite_lyhyt": "34:56", "malli": "Esimerkki 3", "sovitin": "hci0",
  "tila": "yhdistetty", "tila_selite": "Yhdistetty",
  "soi": false, "voimakkuus": 35, "mykistetty": false, "viive_ms": 0, "akku": 80,
  "pida_hereilla": true, "hereilla": {"tila": "paalla", "selite": "Pitoääni on päällä. Kaikki kaiuttimet eivät pysy hereillä sillä.", "huomautus": null, "varoitus": null},
  "soitin": {"yhdistetty": true, "tunnus": "<Sendspin client_id>", "valmistaja": "Klevra Home", "malli": "Esimerkki 3 (k_5d02c1aa)"},
  "aani": {"virhe": null, "hypyt_min": 0, "tyhjenemiset_min": 0, "viiveen_vaihtelu_ms": 6.5, "ero_ms": 0.4, "nopeus_ppm": -21},
  "halytys": {"kuuluu": true, "syy": null, "selite": "Hälytys kuuluu tästä kaiuttimesta."},
  "virhe": null, "uusi_yritys_s": null, "odottaa_musiikkia": false,
  "yhteys": {"taso": "hyva", "selite": "Yhteys on hyvä.", "neuvo": null, "signaali_db": 0, "linkin_laatu": 255, "katkoja_min": 0},
  "bluetooth": {"profiili": "a2dp_sink", "puhelutila": false, "koodekki": "sbc", "bitpool": 53, "bitpool_alaraja": 2, "bitpool_nyt_enintaan": 53,
                "bitpool_alin_enintaan": 53, "laadun_pudotuksia": 0, "laatu_alhaalla_s": 0, "laatu_mitattu_s": 600, "signaali_db": 0, "linkin_laatu": 255,
                "yhdistetty": 3, "lahetys_kbit": 1210}
}
```

- `aani` (0.1.4 alkaen): miten musiikin toisto sujuu, `null` ennen kuin soitin on yhdistynyt. `virhe` = miksi musiikkia ei voitu soittaa (teksti lokia varten) tai `null`. `hypyt_min` ja `tyhjenemiset_min` = montako kertaa ääni on viimeisen
  minuutin aikana kohdistettu uudelleen tai loppunut puskurista (viidestä tulee virhe `aani_patkii`). `viiveen_vaihtelu_ms` = kuinka paljon kaiuttimen ilmoittama viive
  heiluu, `ero_ms` = ero tahdista (positiivinen = edellä) ja `nopeus_ppm` = toiston säätö. Kolme viimeistä ovat `null`, kun musiikki ei soi.
  Bluetoothissa katoavaa ääntä nämä eivät näe: se on `kunto`-polussa.
- `tunnus` ja `soitin.tunnus` eivät muutu nimen, huoneen tai uudelleenkäynnistyksen vuoksi. Kaksi samannimistä kaiutinta erottuvat `osoite_lyhyt`-kentällä.
- **Sama kaiutin Home Assistantissa.** `soitin.tunnus` on täsmälleen se tunnus, jonka lisäosa ilmoittaa Music Assistantille, mutta **se ei ole Home Assistantin
  `unique_id`**: Music Assistant 2.11 antaa soittimelle oman tunnuksen (`pl…`) ja pitää meidän tunnuksemme sen `protocols[].protocol_id`-kentässä.
  Tunnista `media_player` jommallakummalla, älä koskaan nimellä:
  1. laiterekisteri: `music_assistant`-laite, jonka `manufacturer` = `soitin.valmistaja` ja `model` = `soitin.malli` (mallissa on kaiuttimen `tunnus`)
  2. Music Assistantin soitin, jonka `protocols[].protocol_id` = `soitin.tunnus`

  Kun kuulutus lähetetään lisäosan kautta, jätä nämä `media_player`it pois tavallisesta kuulutuksesta, muuten se kuuluu kahdesti.
- `tila`: `yhdistetty` | `yhdistaa` | `ei_tavoitettavissa` | `katkaistu` (käyttäjä katkaisi, ei yhdistetä itsestään).
- `akku`: prosentti tai `null`, jos kaiutin ei kerro sitä.
- `yhteys` (0.2.1): `null`, kun kaiutin ei ole yhteydessä. `taso`: `hyva` | `heikko` | `huono` | `null` (ei vielä mitattu). Näytä `selite`.
  `neuvo`: `lahemmas` | `vahemman_kaiuttimia` | `tarkista` | `null`. `katkoja_min` = radion takkuilut viimeisen minuutin soitossa.
- `bluetooth` (0.2.1): luvut koneelle, myös kun musiikki ei soi. `null`, kun kaiutin ei ole yhteydessä. Jokainen kenttä voi olla `null` = ei tiedossa.
  - `profiili`: `a2dp_sink` = musiikki. `puhelutila` = `true`: ääni on kapea ja tunkkainen.
  - `bitpool` ja `bitpool_alaraja`: kaiuttimen kanssa sovitut rajat. **`bitpool` ei kerro nykyistä laatua.**
  - `bitpool_nyt_enintaan`: arvio, nykyinen bitpool on enintään tämä. `bitpool_alin_enintaan`: pienin arvio viimeisen 10 minuutin ajalta.
  - `laadun_pudotuksia`: havaitut pudotukset tämän yhteyden aikana. Todellinen määrä voi olla suurempi, koska mittaus on sekunnin välein.
  - `laatu_alhaalla_s` / `laatu_mitattu_s`: sekunteja viimeisestä 10 minuutista, jolloin arvio oli alle 40.
  - `signaali_db`: ero hyvään vastaanottoalueeseen (0 = alueella, miinus = heikompi), minuutin mediaani. Ei ole dBm. `linkin_laatu`: 0–255, asteikko riippuu sovittimesta.
  - `yhdistetty`: kaiuttimia samalla sovittimella. `lahetys_kbit`: koko sovittimelle lähtevä määrä; täydellä laadulla noin 420 kaiutinta kohden.
- `tulos.tarkistus` (0.2.2): `syy` = `ehja` | `yksittaisia` | `signaali` | `hairio` | `sovitin` | `laite` | `puhelutila` | `ei_mitattu`, `taso` = `ok` | `od` | `ei`, `selite` ja `teko` asukkaalle.
  `yksin` ja `yhdessa`: `{soitto_s, katkoja, puskuri_tyhjeni}`, `yhdessa` on `null`, jos sovittimella ei ole muita. `heratys_ms`: kauanko muiden kaiuttimien herättäminen kesti, `null`, jos muita ei ollut.
- `pida_hereilla` (0.2.0): asetus, oletus `false`. **Jos kenttä puuttuu, lisäosa on vanhempi: älä näytä asetusta.**
- `hereilla` (0.2.0): `{tila, selite, huomautus, varoitus}`.
  - `tila`: `pois` | `paalla` | `odottaa` (ei vielä yhteydessä) | `tauko` (kuulutus, haku tai liittäminen käynnissä, tai 0.2.1 alkaen akku vähissä) | `mykistetty` | `hiljaa` (voimakkuus alle 20 %).
    Tiloissa `mykistetty` ja `hiljaa` pitoääni ei kulje kunnolla, ja kaiutin voi sammua. Näytä `selite` asetuksen alla.
  - `huomautus`: teksti tai `null`. Samalla sovittimella pidetään hereillä muitakin kaiuttimia. Näytä asetuksen kohdalla myös silloin, kun asetus on pois.
  - `varoitus`: `null` tai `{koodi: "akku_laskee", viesti, ohje}`. Akku on laskenut vähintään 15 prosenttiyksikköä, tai se laskee ja on enintään 20 %.
    Kun pitoääni on tauolla akun vuoksi, varoitus on aina mukana.
    Bluetooth ei kerro, onko kaiutin laturissa, vain prosentin. Kun `akku` on `null`, varoitusta ei voi tulla: kerro se asetuksen alla.
  - `laturissa` (0.5.0): `true` = akku täynnä tai noussut, `false` = laskenut tai vähissä, `null` = ei tiedetä. Päätelmä prosentista, ei kaiuttimen kertoma.
  - `kodin_valinta` (0.5.0): yhteinen «Pidä kaiuttimet päällä laturissa» on päällä. Silloin tauko alkaa jo 5 prosenttiyksikön laskusta, ja pitoääni väistää 10 minuuttia, jos samalla sovittimella soiva musiikki pätkii.
- `sointi` (0.4.0): `{basso, keski, diskantti, valinta, tila, selite, raja}`, arvot kokonaisia desibelejä −`raja`…`raja`. **Jos kenttä puuttuu tai on `null`, älä näytä säätöä.**
  - `valinta`: valmiin valinnan tunnus, jonka kutsuja antoi arvojen kanssa, tai `null`. Lisäosa vain muistaa sen: valintojen nimet ja arvot tulevat Klevran palvelimelta.
  - `tila`: `pois` (tasainen) | `paalla` | `vertailu` («Ennen» kuuluu) | tauolla: `halytys`, `kuulutus`, `yhteys` | kytketty pois: `kuorma`, `vika`. Näytä `selite`, kun se ei ole `null`.
  - 🔴 Sointi koskee vain musiikkivirtaa. Se ohitetaan heti palo- ja vesihälytyksessä, kun viimeisin kuulutus ei kuulunut lisäosan kautta, ja kun hyväksyttyä pyyntöä
    omalla avaimella ei ole tullut 60 sekuntiin. Hälytys voi silloin tulla Music Assistantin kautta samaa reittiä kuin musiikki. Lisäosan oma sivu ei ole tällainen pyyntö.
- Pitoääni ei vaikuta kenttiin `soi`, `voimakkuus` ja `mykistetty`.
- `virhe`: `{koodi, viesti, ohje, aika}` viimeisimmästä virheestä tai `null`. `uusi_yritys_s`: sekunteja seuraavaan automaattiseen yritykseen tai `null`.
  `odottaa_musiikkia` (0.1.5 alkaen): yritys odottaa, koska musiikki soi toisesta kaiuttimesta. `yhdista` ei odota.
- `halytys.syy`: `null` | `ei_tavoitettavissa` | `katkaistu` | `aani_ei_valmis`. **Näytä `halytys.selite` aina, kun `kuuluu` on `false`**
  («Ei tavoitettavissa, hälytys ei kuulu tästä kaiuttimesta.»).


### `GET /api/v1/kaiuttimet/{tunnus}/kunto` (0.1.5 alkaen)
Äänen kunto enintään viimeisten kymmenen soittominuutin ajalta: `{"havainnot": [{"taso": "ei", "teksti": "…"}], "luvut": {…}, "teksti": "…"}`. Lisäksi 0.4.1 alkaen:

- `neuvo`: yksi tärkein neuvo tai `null`. **Sama teksti on myös havainnoissa** (vanha sovellus): jätä se rivi pois listasta, jos näytät neuvon erikseen.
- `lisatiedot`: `[{"otsikko", "teksti"}]`, voi olla tyhjä. Näytä kohdassa «Lisätietoja».
- `mittaus`: `{"alkoi", "loppui", "soitto_s", "hairio_s", "hairio_pros", "sovitin", "syy"}`. Ajat ovat Unix-sekunteja, `alkoi` on `null`, kunnes musiikki on soinut. `hairio_pros` on häiriösekuntien osuus soitosta (0–100, yksi desimaali) tai `null`.
  `syy`: miksi mittaus alkoi alusta, `sovitin` | `omistaja` | `null`.
- `edellinen`: sama ilman kenttää `syy`, tai `null`. Alle 30 sekunnin mittaus ei korvaa sitä. Vain muistissa: lisäosan käynnistys tyhjentää sen.

`POST /api/v1/kaiuttimet/{tunnus}/kunto/alusta` (0.4.1) aloittaa mittauksen alusta ja vastaa samalla muodolla. Se ei koske ääneen, joten sen voi tehdä myös hälytyksen aikana.
Mittaus alkaa alusta itsestään, kun siirto toiselle sovittimelle onnistuu.

`taso`: `ei` = häiriö mitattu, `od` = huomio, `ok` = häiriöitä ei mitattu. `teksti` on kopioitava yhteenveto ilman osoitetta, nimeä ja huonetta.
`luvut` on kehittäjälle, ja sen kentät voivat muuttua. Tuntematon arvo on `null`: esimerkiksi signaalin voimakkuutta ei saa yhteyden aikana.
`luvut.vuorokausi`: `{"katkoja", "soitto_s", "hairioita_s", "seurattu_h"}` viimeisen 24 tunnin ajalta. Laskurit alkavat alusta, kun lisäosa käynnistyy: `seurattu_h` kertoo ajan. Omistajan katkaisu ei ole katko.

### Lisääminen

1. `POST /api/v1/haku` `{"kesto_s": 30, "sovitin": "hci0"}` (molemmat valinnaisia, kesto 10–60) → 202 tehtävä. Haku käynnistyy vain käyttäjän painalluksesta.
   Ilman sovitinta (0.3.2) käytetään `oletussovitin`-kentän sovitinta (`GET /api/v1/tila`): päällä oleva, jolla on tilaa, USB ensin. Liitos ilman sovitinta käyttää samaa kuin haku.
   Tulokset näkyvät jo haun aikana:

```json
{"tehtava": {"id": "t_4f1c09", "laji": "haku", "tila": "valmis", "vaihe": "valmis", "selite": "Löytyi 2 kaiutinta.", "jaljella_s": 0, "virhe": null,
  "tulos": {"loydetyt": [
    {"osoite": "AA:BB:CC:12:34:56", "osoite_lyhyt": "34:56", "nimi": "Esimerkki 3", "sovitin": "hci0", "kuuluvuus": "hyva", "lisatty": false},
    {"osoite": "AA:BB:CC:65:43:21", "osoite_lyhyt": "43:21", "nimi": "Esimerkki 3", "sovitin": "hci0", "kuuluvuus": "heikko", "lisatty": false}]}}}
```

   `kuuluvuus`: `hyva` | `kohtalainen` | `heikko` | `null`.

2. `POST /api/v1/kaiuttimet` `{"osoite": "AA:BB:CC:12:34:56", "nimi": "Kylpyhuoneen kaiutin", "huone": "Kylpyhuone"}` → 202 tehtävä (`laji: "liita"`).
   Valinnaiset: `sovitin` (haun tuloksesta) ja `ylita_suositus: true`. Laitteen oman sovittimen suositus on 1 kaiutin ja USB-sovittimen 3
   (docs/RAJAT.md). Suosituksen täytyttyä vastaus on 409 `sovitin_taynna`: näytä `viesti` ja `ohje` ja tarjoa «Lisää silti».
   `nimi` 1–40 merkkiä pakollinen, `huone` 0–40. `vaihe`: `paritus` → `yhteys` → `aani` → `valmis`. Kun `valmis`, `tulos` on `{"kaiutin": {…}}`.
   Virheessä kaiutinta ei jää listalle, ja saman voi yrittää heti uudelleen.

Ohje ennen hakua (näytä aina, myös sovelluksessa): *«Jos kaiutin on ollut käytössä puhelimen tai tabletin kanssa, vapauta se ensin: avaa
sen laitteen Bluetooth-asetukset ja valitse Unohda tai Katkaise. Laita kaiutin sitten paritustilaan (yleensä Bluetooth-painike pohjassa, kunnes valo vilkkuu).»*

### Muut toiminnot

| Pyyntö | Runko | Vastaus |
|---|---|---|
| `GET /api/v1/kaiuttimet/{tunnus}` | | `{"kaiutin": {…}}` |
| `PATCH /api/v1/kaiuttimet/{tunnus}` | mikä tahansa näistä: `nimi`, `huone`, `voimakkuus` 0–100, `mykistetty`, `viive_ms` 0–2000, `pida_hereilla` (true/false) | `{"kaiutin": {…}}` |
| `POST /api/v1/kaiuttimet/{tunnus}/sointi` (0.4.0) | `{"basso": 4, "keski": 0, "diskantti": -1, "valinta": "bassoa"}`, `valinta` valinnainen (`a-z0-9_`, enintään 30). Tai `{"vertaa": "ennen" \| "nyt"}`: «ennen» on sama taso ilman säätöä ja palaa itsestään 60 s kuluttua | `{"kaiutin": {…}}`. Arvot voivat olla pyydettyä pienempiä: hälytysalueen vaimennus on enintään 6 dB. Silloin `valinta` on null ja `selite` kertoo syyn 60 s ajan. Näytä vastauksen arvot. Virhe `sointi_ei_toimi` |
| `GET /api/v1/syke` (0.4.0) | | `{"ok": true}`. Integraatio kutsuu 20 s välein, kun jollakin kaiuttimella on sointi |
| `POST /api/v1/asetukset` (0.5.0) | `{"pida_laturissa": true}` | `{"asetukset": {…}}`. Koskee kaikkia nykyisiä ja uusia kaiuttimia. Ei muuta kaiuttimen omaa `pida_hereilla`-asetusta |
| `GET /api/v1/aanet/aani?avaimet=a,b&kieli=fi` (0.5.0) | | `audio/wav`: valmiit kuulutukset peräkkäin ilman merkkiääntä, muita soittimia varten. 409 `aani_puuttuu`, jos yksikin puuttuu. Hälytyksiä ei anneta |
| `POST /api/v1/kaiuttimet/{tunnus}/yhdista` | `{}` | 202 tehtävä (`laji: "yhdista"`) |
| `POST /api/v1/kaiuttimet/{tunnus}/siirra` (0.2.2) | `sovitin` (tunnus, esim. `hci1`), `ylita_suositus` | tehtävä. `vaihe` (0.3.2): `katkaistaan` → `haku` (enintään 90 s, `jaljella_s`) → `paritus` → `yhteys` → `aani` → `valmis`. Paritustila laitetaan päälle vasta vaiheessa `haku`: näytä `selite`. Kaiuttimen `sovitin_nimi` = «USB-sovitin» tai «Laitteen oma Bluetooth». `tulos.kaiutin`. Epäonnistuessa kaiutin jää entiselle sovittimelle. Virheet: `sama_sovitin`, `sovitin_taynna`, `ei_loytynyt` |
| `POST /api/v1/kaiuttimet/{tunnus}/tarkista` (0.2.2) | – | tehtävä, noin 20–40 s. `tulos.tarkistus`. Virheet: `musiikki_soi`, `ei_yhteytta`, `kaynnissa`, `testi_keskeytyi` |
| `POST /api/v1/kaiuttimet/{tunnus}/katkaise` | `{}` | `{"kaiutin": {…}}`; ei yhdistetä itsestään ennen `yhdista`-kutsua |
| `POST /api/v1/kaiuttimet/{tunnus}/kokeile` | `{}` | `{"kaiutin": {…}}`; soittaa lyhyen kokeiluäänen nykyisellä voimakkuudella |
| `POST /api/v1/kaiuttimet/{tunnus tai kaikki}/kokeile` | `{"aani": "sauna_lammin", "kieli": "fi"}` tai puhe `audio/wav` ja kentät kyselyssä | `{"kokeilu": {…}}`, katso «Kuulutusten kuuntelu» |
| `GET /api/v1/aanet?kieli=fi` | | `{"kieli", "kielet", "aanet": [{"avain", "ryhma", "ryhman_nimi", "nimi", "laji", "teksti", "puhuttava", "valmis", "kriittinen", "kielet"}], "piilossa": [{"avain", "laji", "teksti", "valmis"}]}`. `piilossa` (0.5.0) = tavalliset kuulutukset, joita ei näytetä kuunneltavina, esim. saunan muut minuutit ja sähkön muistutukset. `kielet` = kielet, joilla se soi peräkkäin |
| `DELETE /api/v1/kaiuttimet/{tunnus}` | `{"vahvistus": true}` | `{"poistettu": "k_…"}`; poistaa myös Bluetooth-parituksen |

Suurempi `viive_ms` tarkoittaa, että ääni lähetetään tälle kaiuttimelle sen verran aiemmin: säädä sitä, jos kaiutin kuuluu muita jäljessä.

### Kuulutusten kuuntelu
`kokeile` ja `aani` (avain luettelosta `GET /aanet`) soittaa saman merkkiäänen ja kuulutuksen samalla voimakkuudella kuin oikea kuulutus.

- Vastaus `{"kokeilu": {"aani", "kieli", "soi": "valmis" | "puhe", "harjoitus", "kesto_s", "kaiuttimet": [rivit kuten kuulutuksessa]}}`, kun ääni alkoi ainakin yhdestä kaiuttimesta.
- `harjoitus: true` = kriittinen kuulutus (palo, häkä, kaasu, vesivuoto). Näytä silloin sana «Harjoitus». Sama äänite kuin hälytyksessä, mutta kerran ja tavallisella voimakkuudella.
- Rungon puhe (`audio/wav`) soi vain, jos valmista ääntä ei ole. Ilman sitä virhe on `aani_puuttuu`.
- Mykistettyä kaiutinta ei avata (`mykistetty`), eikä kuulutuksen päälle soiteta (`kaynnissa`, rivillä `varattu`). Musiikki vaimenee ja jatkuu.
- 🔴 Hälytyksen kuuntelu alkaa aina kuulutuksella «Tämä on kuulutusten koekäyttö» ja soi tavallisella voimakkuudella. Se ei aloita palo- eikä vesivaihetta. Oikea hälytys keskeyttää kuuntelun.
- Vanhempi lisäosa ohittaa kentän `aani` ja soittaa vain kokeiluäänen: tarkista tuki ensin osoitteesta `GET /aanet` (vanhassa 404).

### `POST /api/v1/kuulutus`
Soittaa ilmoituksen **suoraan kaiuttimista ilman Music Assistantia**. Kaikki tai valitut kaiuttimet, mykistys avataan, musiikki vaimenee, ja voimakkuus
ja mykistys palautuvat lopuksi.

- Runko on joko ääni `Content-Type: audio/wav` (PCM 16 bit, 1–2 kanavaa, 8–48 kHz, enintään 60 s) ja asetukset kyselyssä, tai JSON ilman ääntä,
  jolloin soitetaan lisäosan oma merkkiääni.
- Kysely tai JSON-kentät: `laji` = `palo` | `vesi` | `sauna` | `muu` (pakollinen; `vesi` 0.3.0 alkaen, vanhempi vastaa 400), `voimakkuus` 1–100 (oletus palo 100, vesi 80, sauna ja muu 70; kello 22–07 sauna 45 ja muu 40. 0.4.0: sauna ja muu ovat vähintään soivan musiikin tasolla), `kaiuttimet` = tunnukset pilkulla erotettuina
  (oletus kaikki; tyhjä lista = ei yhtään; **palossa ohitetaan, aina kaikki**).
- `avain`, `kieli` (oletus `fi`) ja `huoneet` (JSON-rungossa lista, kyselyssä pilkulla erotettuina): valmis kuulutus levyltä. Vastauksen `valmis` kertoo, soiko se. Palossa hälytysääni soi heti, vaikka tiedosto
  puuttuu. Muissa lajeissa puuttuva tiedosto ilman puhetta on `aani_puuttuu`, eikä mitään soiteta. Poikkeus on `vesi`: virhe on sama, mutta kova merkkiääni soi ja toistuu.
- `avaimet` (0.5.0; JSON-rungossa lista, kyselyssä pilkulla erotettuina, enintään 6): valmiit kuulutukset peräkkäin yhdellä merkkiäänellä, vain lajeissa `sauna` ja `muu`. Jos yksikin puuttuu, soi pyynnön puhe,
  ja ilman puhetta virhe on `aani_puuttuu` eikä mitään soiteta. Vanhempi lisäosa ohittaa kentän.
- `palo` keskeyttää muut kuulutukset, hiljentää musiikin kokonaan ja soittaa hälytysäänen ennen puhetta. Muut odottavat vuoroaan; palon aikana ne hylätään.
  Musiikki pysyy hiljaa ja voimakkuus nostettuna `POST /api/v1/palo/ohi` -kutsuun asti, kuitenkin enintään 630 s viimeisestä palokuulutuksesta (0.3.1; vesivuoto `2 × vali_s + 30` s, vähintään 90 s).
  Lähetä palokuulutus uudelleen, kunnes hälytys kuitataan, ja kerro väli kentässä `vali_s` (10–300).
- **Kriittinen kuulutus (0.3.0):** `palo` avaimella `palo_savu`, `palo_haka` tai `palo_kaasu` ja `vesi` avaimella `vesivuoto` soi yhtenä katkottomana äänenä:
  merkkiääni, palossa «Evac! Evac!», sitten suomi, ruotsi ja englanti (`kieli` ei vaikuta), jokaisen perässä huoneet. Se **toistuu 1,5 s tauoin**, kunnes `POST /palo/ohi` tai `POST /vesi/ohi`
  katkaisee sen heti. Jos kutsuja katoaa, toisto päättyy samaan aikarajaan kuin palovaihe: lähetä kuulutus uudelleen `vali_s` välein. Uusi pyyntö ei katkaise soivaa.
  Jos suomen tiedosto puuttuu, `valmis` on `false`: lähetä puhe. Lähetä `avain` ja `huoneet` myös puheen kanssa: äänite soi puheen sijaan heti, kun se on.
- **Ilman äänitettä toisto on silti lisäosan oma, eikä se tarvitse nettiä.** `palo` ja `vesi` ilman tiedostoa ja puhetta toistavat heti kovaa merkkiääntä (palo 3 kHz, vesi 1047/784 Hz).
  Kun puhe tulee, se vaihtuu tilalle ja toistuu (merkkiääni, puhe, tauko), ja kun äänite löytyy, se. Vastaukset pyytävät puhetta: palo `valmis: false`, vesi avaimella `409 aani_puuttuu`.
  🔴 Vesivuodon `aani_puuttuu` ei siis tarkoita hiljaisuutta: vuoto on käynnissä ja päättyy vasta `POST /vesi/ohi` -kutsuun tai aikarajaan.
- **Soivaa toistoa ei lopeta mikään muu kuin `ohi`** (tai aikaraja). Saman hälytyksen pyyntö ilman avainta, puheella tai silloin, kun tiedoston luku kestää yli 1 s, jatkaa samaa äänitettä
  (`valmis: true`). Jos palon avain vaihtuu eikä uutta tiedostoa ole, `valmis` on `false`: puhe soi kierrosten välissä ja edellinen äänite jatkaa.
- Jos hälytys kuitataan, ennen kuin sen ääni alkaa, mitään ei soi: `valmis` on `false` ja kaiuttimien `syy` on `kuitattu`.
- Kun yksi palohälytys kuitataan ja toinen jatkuu, sen oma ääni vaihtuu tilalle heti ja toistuu: äänite, viimeisin puhe tai niiden puuttuessa kova merkkiääni. Puhe vaihtuu, kun lähetät uuden.
- Hetkellinen kaiutinvirhe ei lopeta toistuvaa hälytystä: sitä yritetään uudelleen 1, 2 ja 4 s päästä. Sen jälkeen odotetaan uutta pyyntöä tai kaiuttimen paluuta.
- Vesivuoto jatkuu heti, kun viimeinen palohälytys kuitataan. Kaiutin, joka palaa kesken hälytyksen, liittyy mukaan heti, eikä kuitattu ääni jatku siinä.
- Pehmeä merkkiääni soi vain äänitteen tai puheen edessä. Palo keskeyttää vesikuulutuksen, ja sen aikana `vesi` saa syyn `varattu`.
- `muu` avaimella `halytys_kuitattu` tai `halytys_ohi` soi kerran: gongi, suomi, ruotsi ja englanti. Lähetä se vasta `ohi`-kutsun jälkeen. Uusi palo- tai vesihälytys keskeyttää sen heti.
- Vesikuulutus keskeyttää tavalliset kuulutukset, ja sen aikana ne saavat syyn `varattu`.
- `halytys` (valinnainen, enintään 64 merkkiä, vain palossa): hälytyksen oma tunnus. Kuittaa samalla tunnuksella, niin vanhan hälytyksen kuittaus ei katkaise uutta.
- **Palohälytys soi aina.** Jos puhe ei kelpaa (väärä muoto, liian pitkä tai suuri), vastaus on silti 200, hälytysääni soi ja `varoitus` kertoo syyn.
  Myös väärä `Content-Type` (esim. `audio/mpeg`) tuottaa hälytysäänen, ei 415:tä. Selaimen sivulta (ingress) lomaketyypit torjutaan silti.
  Anna `laji=palo` kyselyssä, kun lähetät ääntä. Muissa lajeissa kelvoton ääni on 400.
- Katkenneeseen kaiuttimeen yritetään palossa heti uudelleen yhteyttä.

```json
{"kuulutus": {"id": "a_77e0", "laji": "palo"}, "varoitus": null,
 "kaiuttimet": [{"tunnus": "k_5d02c1aa", "nimi": "Kylpyhuoneen kaiutin", "kuuluu": true, "syy": null, "selite": null},
                {"tunnus": "k_9b2e7710", "nimi": "Eteinen", "kuuluu": false, "syy": "ei_tavoitettavissa",
                 "selite": "Ei tavoitettavissa, hälytys ei kuulu tästä kaiuttimesta."}]}
```

`syy` voi olla myös `varattu`: tärkeämpi kuulutus on käynnissä tai jono on täynnä.

Vastaus tulee, kun ääni on alkanut tai epäonnistunut, viimeistään noin 2,5 sekunnissa: käytä vähintään 5 s aikarajaa. Jos ääni ei ala, `kuuluu` on `false`
ja `syy` `aani_ei_valmis`.

**Varatie Music Assistantin kautta.** Jos oma ääni ei ala 1,7 sekunnissa tai se kaatuu, Music Assistant saa kaiuttimen käyttäjän tasolla ja mykistyksellä,
kunnes oma ääni taas alkaa. Palossa kaiuttimen taso pysyy myöhästyneen äänen ajan ylhäällä ja Music Assistantin ääni lasketaan käyttäjän tasolle;
`volume_set` tai mykistyksen poisto ottaa Music Assistantin tason käyttöön heti. Kun oma toisto on loppunut kaiuttimen virheisiin, `volume_set` samaan soittimeen avaa kaiuttimen Music Assistantille 30 sekunniksi. Lähetä se siis
aina ennen varatien puhetta. Jos oma ääni soi, Music Assistant on sen ajan hiljaa.

`kuuluu: true` tarkoittaa, että kaiutin otti ääntä vastaan tai kuulutus odottaa vuoroaan soivan kuulutuksen perässä. Bluetooth ei kerro, kuuliko sen kukaan. Vastaus on 200, vaikka osa ei kuulu:
kutsuja näyttää `kuuluu: false` -rivit. Jos yhtään kaiutinta ei ole, lista on tyhjä.

### `POST /api/v1/palo/ohi`
`{"halytys": "<tunnus>"}` → `{"palo_kaynnissa": false}`. Kun viimeinenkin hälytys on ohi, voimakkuus, mykistys ja musiikki palautuvat.
`palo_kaynnissa: true` = toinen hälytys on yhä käynnissä. Ilman tunnusta (`{}`) päättyvät kaikki hälytykset.

### `POST /api/v1/vesi/ohi`
Vesivuoto kuitattiin → `{"vesi_kaynnissa": false}`. Kuulutus katkeaa heti, ja voimakkuus, mykistys ja musiikki palautuvat. Palohälytykseen tämä ei koske.
`GET /tila` → `halytys.vesi_kaynnissa`.

🔴 Bluetooth-kaiutin ei ole palovaroitin eikä saa olla ainoa hälytin: se voi sammua, mennä lepotilaan tai katketa.
