# Kotiloki: kodin vianhakutieto (2.1.2027)

Koodi: `custom_components/klevra/kotiloki.py` (säännöt ja suljettu muoto) ja `kotiloki_ha.py` (Home Assistant -kerros). Testit: `tests/test_kotiloki.py`.

**Oletuksena pois.** Keruu käynnistyy vain, kun palvelin välittää kodin omistajan valinnan sillan vastauksessa (`kotiloki: true`). Nimenomainen `false` pysäyttää keruun ja poistaa puskurin heti. Jos kenttää ei tule lainkaan (vanha palvelin, häiriö), keruu pysähtyy 10 minuutissa ja puskuri poistetaan vuorokauden kuluttua.

## Mitä kerätään

| Laji | Sisältö |
|---|---|
| `loki` | Home Assistantin järjestelmäloki luokiteltuna: integraatio (vain Home Assistantin tuntema domain, muuten «muu»), luokka suljetusta luettelosta, taso, tunti, määrä, ensimmäinen ja viimeinen kellonaika |
| `ha` | Home Assistantin käynnistykset ja pysähdykset (tallentimen `recorder_runs`) |
| `laite` | sallitun laitteen yhteyden katoaminen ja paluu: laitteen rekisteritunniste, luokka (paikallinen, pilvi, radio, muu) |
| `kuorma` | kuormanhallinnan päätös muutoskohdissa tiiviinä: syy, raja, laturin oma lukema, päämittari, muu koti, rajaava vaihe; asetettu virta vain kun se eroaa rajasta, kytkin vain kun se on pois, palvelimen tila vain kun palvelin ei kuulu, lukeman ikä vain kun se on vähintään 30 s. Vilkas säätö yhdistyy samaan riviin (`n`, `ala_a`–`yla_a`): laturi tekee viikossa enintään 708 riviä |
| `ohjaaja` | kuormanhallinnan asetusten tulo kotiin ja lähtö syineen; tulorivillä pääsulake, vara ja katto |
| `komento` | **vain laturin virta ja laturin kytkin** ajalla (kuormanhallinta, latausaikataulu ja palvelimen ohjaus): arvo, tulos, laturin rekisteritunniste. Kaikista muista sillan kautta tulleista komennoista (valo, kytkin, lämpö, media, lukko, kamera) jää vain **epäonnistuneiden tuntisumma** ilman laitetta, lajia ja tarkkaa aikaa; onnistunutta ei kirjata lainkaan |
| `hallinta` | **vain suljetun luettelon tekniset tehtävät** (`HALLINTA_KIRJATAAN`: kuormanhallinta, latausaikataulu, älylataus, pörssisäännöt, lisäosan itsepäivitys): nimi, tulos, kesto. Lukutehtävistä (`kuorma_hallinta_tila`, `lataus_aikataulu_tila`, `porssi_tila`) vain epäonnistuneet, koska onnistunut kertoisi, milloin sovellus avattiin. Mistään muusta tehtävästä ei kirjata mitään. Uusi hallintatoiminto on oletuksena pois |
| `lataus`, `porssi` | latausaikataulun ja pörssiohjauksen muutos: jaksojen, sääntöjen ja toimien määrä |
| `yhteys`, `netti` | yhteys Klevran palvelimeen sekä antennin ja reitittimen yhteys: katkon alku, loppu ja kesto |
| `antenni` | Starlinkin viive ja pakettihävikki luokkina, tilaliput (este, kuumuus, päivitys ja muut) ja uudelleenkäynnistys |
| `keruu` | keruun omat merkinnät (alkoi, loki ei luettavissa, levy täynnä, puskuri vioittunut, lokia ohitettu) |

## Mitä ei kerätä koskaan

Raakaa lokiriviä, viestiä tai poikkeustekstiä. Nimiä, huoneita, entiteettien tunnuksia, sähköpostia, MAC- tai IP-osoitteita, Wi-Fi-verkon nimeä, tunnuksia tai sijaintia. Liikettä, läsnäoloa, ovia, lukkoja, hälytintä, kameroita, puhelimia tai mediaa: niiden laitteita ei seurata lainkaan (sama salliva luettelo kuin palvelimen katkoselvityksessä). Hälyttimen, läsnäolon, kameran, median, kaiuttimien tai käyttäjien hallintatehtävistä ja käyttäjän antamista komennoista ei jää nimeä, aikaa eikä laitetta: ne kertoisivat, mitä kotona tehdään ja milloin.

Kaksi lukkoa: tapahtuma tehdään suljetuista arvoista, ja `puhdas()` päästää puskuriin, levylle ja tulokseen vain luettelon `KENTAT` kentät luettelon muodossa.

## Puskuri ja kello

Rengaspuskuri `.storage/klevra_kotiloki.json`: enintään 7 vuorokautta ja 450 kt, vanhin pois. Jokaisella lajilla on oma kiintiö (`KIINTIOT`: kuorma 180 kt, loki 70 kt, laite 45 kt, …), joten vilkas kuormanhallinta pudottaa vain omia vanhimpia rivejään eikä katkoja. Levylle kirjoitetaan kolmen tunnin välein, katkon tai käynnistyksen jälkeen jo puolen tunnin päästä, vain muuttuneena ja yhteensä enintään 5 Mt vuorokaudessa; pysäytys ja sammutus kirjoittavat aina. Lokitiedostosta luetaan kerralla enintään 2 Mt jatkokohdasta. Levyn täyttyminen ei pysäytä keruuta.

Keruu kuuluu sille Home Assistantin merkinnälle, jonka vastaus sen kytki. Jos palvelin hylkää sen tunnuksen (401: paikka poistettu tai tunnus vaihdettu) tai merkintä poistetaan Home Assistantista, keruu loppuu ja tiedosto poistetaan. Toisen Klevra-merkinnän vastaus samassa Home Assistantissa ei pysäytä eikä poista, paitsi jos keruun kytkenyttä merkintää ei enää ole Home Assistantissa: poistetun merkinnän tunnus ei estä sammutusta.

Tapahtuman tunniste on `<sarja>-<käynnistyskerta>-<numero>`. Sarja on satunnainen ja vaihtuu aina, kun puskuri alkaa tyhjästä (uusi valinta, vioittunut tiedosto): palvelimen vanhat rivit eivät ylikirjoitu.

Sillan käynnistys odottaa puskurin avausta ja käynnistyskirjoitusta enintään 10 sekuntia (`KAYNNISTYS_S`); jumiin jäävällä levyllä työ jatkuu taustalla, eikä siihen asti kerätä eikä lähetetä mitään.

**Sähkökatko.** Uusi käynnistyskerta kirjoitetaan levylle joka käynnistyksessä heti, kun puskuri avataan, ja ennen sitä mitään ei lähetetä (`levylla`; jos levy ei ota kirjoitusta vastaan, sitä yritetään joka minuutti ja vastaus on tyhjä `odottaa_levya: true`). Näin sama käynnistyskerran numero ei toistu, eivätkä katkon jälkeiset rivit osu palvelimella oleviin tunnisteisiin. Vastauksessa on käynnistyskerta (`kerta`), ja palvelin lähettää sen takaisin `kohta`n kanssa. Jos pyynnön `kerta` on toinen tai puuttuu, `kohta` rajataan levyltä ladattuun muutosnumeroon: muutosnumerot, joita ei ehditty kirjoittaa ennen katkoa, annetaan katkon jälkeen uusille riveille, joten tämän käynnistyskerran jokainen rivi lähtee. Rivit, jotka syntyivät ennen katkoa eikä niitä ehditty kirjoittaa eikä hakea, menetetään; katko ja käynnistys kirjoitetaan siksi jo puolen tunnin päästä.

Tapahtumasilmukassa ei tehdä raskasta työtä: lokin luku, luokittelu ja tuntisummaus sekä puskurin luku ja kirjoitus ajetaan säikeessä, ja summarivi löytyy hakemistosta avaimella (15 000 lokiosumaa: silmukassa alle 50 ms, testattu).

Kodin kello voi olla väärässä sähkökatkon jälkeen. Tapahtumassa on seinäkello, laitteen tasainen laskuri ja käynnistyskerran numero; oikea aika lasketaan palvelimen kellosta, kun se on kuultu saman käynnistyskerran aikana. Muuten aika on merkitty varmistamattomaksi (`kello: "laite"`).

## Luku

Hallintatoiminto `kotiloki {sarja?, kohta?, kerta?, tavua?}` palauttaa yhden sivun (vain luku): rivit, jotka ovat muuttuneet palvelimen viimeksi näkemän kohdan jälkeen, enintään 200 kt tapahtumia (koko vastaus alle 250 kt; palvelimen tuloskatto on 300 kt). `jatkuu: true` = pyydä seuraava sivu palautetusta `kohta`sta. Eri `sarja` = puskuri on alkanut alusta, ja rivit tulevat alusta. Mitään ei lähetetä palvelimelle itsestään.

## Varmistettu oikealla Home Assistant -ytimellä (tests_ha/test_kotiloki_ha.py, Home Assistant 2026.2.3)

- Tallentimen `recorder_runs`: käynnistys, pysähdys ja väärin päättynyt ajo (sarake `closed_incorrect`).
- `system_log`-muistin luku, kun lokitiedostoa ei ole: luokat ja määrät oikein, sama merkintä ei kertaudu.
- Oikeat laite- ja entiteettirekisterit: sallittu laite seurataan, lukkoa ja puhelinta ei.
- Starlink-integraation tunnisteet `<antennin id>_<key>`: avaimet `ping`, `ping_drop_rate`, `last_boot_time`, `connection`, `currently_obstructed`, `thermal_throttle`, `update`, `motors_stuck`, `mast_near_vertical`, `slow_ethernet`, `heating`, `roaming`, `power_save_idle` ja kytkin `stowed`. Testi lukee avaimet asennetun Home Assistantin lähteestä ja kaatuu, jos ne muuttuvat. `azimuth`, `elevation`, `unexpected_location` ja `device_location` jätetään lukematta.
- Uudelleenkäynnistys ilman palvelinta jatkaa keruuta samalla sarjalla, merkinnän purku ja uudelleenlataus eivät jätä kuuntelijoita, hylätty tunnus lopettaa keruun ja poistaa tiedoston, ja Klevran poisto Home Assistantista poistaa tiedoston.

## Varmistamatta

- Oikea koti ja oikea Starlink-antenni: tunnisteet on tarkistettu lähteestä, ei laitteelta. Uudemman Home Assistantin (2026.12) lähdettä ei ollut testiympäristössä.
- Vanhan Home Assistantin lokitiedoston luku on testattu vain puhtaan osan läpi (tests/test_kotiloki.py).

- Kyselysilmukan 401-haaran kutsu on vahdittu lähteestä (tests/test_kotiloki.py), ei ajettu oikeaa silmukkaa vasten.
- Levyn vuorokausibudjetti on muistissa: Home Assistantin uudelleenkäynnistys nollaa sen, ja jokainen pysäytys kirjoittaa kerran.
