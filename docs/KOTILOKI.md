# Kotiloki: kodin vianhakutieto (Niko 2.1.2027)

Koodi: `custom_components/klevra/kotiloki.py` (säännöt ja suljettu muoto) ja `kotiloki_ha.py` (Home Assistant -kerros). Testit: `tests/test_kotiloki.py`.

**Oletuksena pois.** Keruu käynnistyy vain, kun palvelin välittää kodin omistajan valinnan sillan vastauksessa (`kotiloki: true`). Nimenomainen `false` pysäyttää keruun ja poistaa puskurin heti. Jos kenttää ei tule lainkaan (vanha palvelin, häiriö), keruu pysähtyy 10 minuutissa ja puskuri poistetaan vuorokauden kuluttua.

## Mitä kerätään

| Laji | Sisältö |
|---|---|
| `loki` | Home Assistantin järjestelmäloki luokiteltuna: integraatio (vain Home Assistantin tuntema domain, muuten «muu»), luokka suljetusta luettelosta, taso, tunti, määrä, ensimmäinen ja viimeinen kellonaika |
| `ha` | Home Assistantin käynnistykset ja pysähdykset (tallentimen `recorder_runs`) |
| `laite` | sallitun laitteen yhteyden katoaminen ja paluu: laitteen rekisteritunniste, luokka (paikallinen, pilvi, radio, muu) |
| `kuorma` | kuormanhallinnan päätös muutoskohdissa: syy, raja, asetettu virta, kytkin, laturin oma lukema, päämittari, muu koti, vapaa virta, rajaava vaihe, lukeman ikä, palvelimen tila |
| `ohjaaja` | kuormanhallinnan asetusten tulo kotiin ja lähtö syineen |
| `komento`, `hallinta`, `lataus`, `porssi` | Klevran lähettämän komennon laji ja tulos, hallintatehtävän nimi ja tulos, latausaikataulun ja pörssiohjauksen muutos |
| `yhteys`, `netti` | yhteys Klevran palvelimeen sekä antennin ja reitittimen yhteys: katkon alku, loppu ja kesto |
| `antenni` | Starlinkin viive ja pakettihävikki luokkina, tilaliput (este, kuumuus, päivitys ja muut) ja uudelleenkäynnistys |
| `keruu` | keruun omat merkinnät (alkoi, loki ei luettavissa, levy täynnä, puskuri vioittunut, lokia ohitettu) |

## Mitä ei kerätä koskaan

Raakaa lokiriviä, viestiä tai poikkeustekstiä. Nimiä, huoneita, entiteettien tunnuksia, sähköpostia, MAC- tai IP-osoitteita, Wi-Fi-verkon nimeä, tunnuksia tai sijaintia. Liikettä, läsnäoloa, ovia, lukkoja, hälytintä, kameroita, puhelimia tai mediaa: niiden laitteita ei seurata lainkaan (sama salliva luettelo kuin palvelimen katkoselvityksessä).

Kaksi lukkoa: tapahtuma tehdään suljetuista arvoista, ja `puhdas()` päästää puskuriin, levylle ja tulokseen vain luettelon `KENTAT` kentät luettelon muodossa.

## Puskuri ja kello

Rengaspuskuri `.storage/klevra_kotiloki.json`: enintään 7 vuorokautta ja 1 Mt, vanhin pois. Levylle kirjoitetaan enintään puolen tunnin välein ja vain muuttuneena. Lokitiedostosta luetaan kerralla enintään 2 Mt jatkokohdasta. Levyn täyttyminen ei pysäytä keruuta.

Kodin kello voi olla väärässä sähkökatkon jälkeen. Tapahtumassa on seinäkello, laitteen tasainen laskuri ja käynnistyskerran numero; oikea aika lasketaan palvelimen kellosta, kun se on kuultu saman käynnistyskerran aikana. Muuten aika on merkitty varmistamattomaksi (`kello: "laite"`).

## Luku

Hallintatoiminto `kotiloki {alku?, loppu?}` palauttaa tapahtumat aikajärjestyksessä (vain luku). Mitään ei lähetetä palvelimelle itsestään.

## Varmistamatta oikeassa kodissa

- Starlink-integraation tunnisteiden loput (`_ping`, `_ping_drop_rate`, `_last_boot_time` ja tilaliput) on kirjoitettu integraation lähdekoodin muistikuvan mukaan.
- Uusissa Home Assistant OS -versioissa lokitiedostoa ei välttämättä ole; silloin luetaan `system_log`-integraation muistia (enintään sen säilyttämät merkinnät). Tila näkyy tuloksen kentässä `loki`.
- `recorder_runs`-kysely ja `system_log`-muistin luku on testattu vain puhtaan osan läpi, ei oikeaa Home Assistantia vasten.
