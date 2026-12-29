# Ajastettu musiikki ja herätys

Niko 29.12.2026 klo 10.45: «Rakenna Media mallikuvien mukaan». Koodi: `musiikkiajastus.py` (aika ja tallennusmuoto, ei Home Assistantia) ja `musiikkiajastus_ha.py` (soitto).

Ajastukset ovat kodissa (`.storage/klevra.musiikkiajastus`) ja koti soittaa ne itse, joten ne toimivat myös ilman internetiä. Spotify ei soi ilman internetiä: silloin soi Klevran oma herätysääni `heratysaani.wav`.

## Toiminnot

| Toiminto | Tiedot | Vastaus |
|---|---|---|
| `musiikkiajastus_tila` | `{}` | `{musiikkiajastus: tila}`, vain luku |
| `musiikkiajastus_tee` | `{teko, ajastus?, tulo?, id?, paalla?, pysayta?}` | sama |

`teko`: `tallenna` ja `kokeile` (`ajastus`), `paalle` (`id`, `paalla`), `poista` (`id`), `lopeta` ja `torkku` (`id` tai ilman sitä kaikki soivat).

`ajastus`: `{id, kello: "07:00", paivat: [0–6, 0 = su], lista: {uri, nimi}, sekoita, kohteet: [{id: media_player.x, taso: 1–100}], voimistuu, lopeta_min: 30 | 60 | 120 | null, vara, paalla}`. Tyhjä `paivat` = kerran, seuraavan kerran kun kello on sen verran.

`tila`: `ajastukset` (lisäksi `seuraava`, Unix-sekunnit), `soi` `[{id, kello, laji: null | musiikki | klevra, alku, loppuu, ei_vastaa}]`, `torkut` `[{id, aika}]`, `tulos` (viimeisin herätys: `syy` = null, `musiikki_ei_alkanut`, `ei_vastaa`, `myohassa`, `halytys` tai `kadonnut`), `koe` `{tila, laji, syy, palautus: ok | osittain | ohitettu}`.

## Säännöt

- **Aika** on kodin paikallinen aika. Kesäajan alkaessa puuttuva tunti soi tuntia myöhemmin. Talviajan alkaessa kaksi kertaa tuleva tunti soi vain ensimmäisellä.
- 🔴 **Kerran:** hetki merkitään ajetuksi levylle ennen soittoa. Yli 10 minuuttia myöhässä ei soiteta, vaan puhelimeen lähtee ilmoitus.
- **Uudelleenkäynnistys:** soimaan ehtinyt musiikki jatkuu Music Assistantissa ja loppuu ajallaan. Alkamatta jäänyt herätys soi, jos sen ajasta on enintään 10 minuuttia.
- **Kaksi herätystä yhtä aikaa** soivat rinnakkain eri kaiuttimissa. Jos niillä on yhteinen kaiutin, myöhempi soi molempien kaiuttimissa. Uuden herätyksen omat kaiuttimet saavat aina oman voimakkuutensa.
- **Muutettu kellonaika** on uusi herätys: samana päivänä myöhemmäksi siirretty soi. Poisto ja pois päältä vievät myös torkun.
- **Vioittunut tiedosto:** puhelimeen lähtee ilmoitus. Jos tiedostoa ei voi lukea, mitään ei tallenneta sen päälle, ja luku yritetään uudelleen joka kierroksella.
- **Musiikki ei ala 20 sekunnissa** (`vara` päällä, oletus): Klevran ääni Music Assistantin kautta jokaiseen kaiuttimeen. Kaiuttimeen, joka ei silloinkaan vastaa, suoraan Klevra Kaiuttimet -lisäosan tai Google Castin kautta. Jos mikään ei vastaa, puhelimeen lähtee ilmoitus.
- 🔴 **Palohälytys ja vesivuoto:** herätys ei ala, ja soiva herätys väistyy. Soitinta ei pysäytetä eikä voimakkuuteen kosketa, koska kaiuttimessa voi soida jo hälytys: vain jono tyhjennetään.
- 🔴 **Käyttäjän oma** pysäytys, tauko tai uusi musiikki lopettaa herätyksen. Myös huoneelle annettu komento, Music Assistantin sovellus ja kaiuttimen sammutus tunnistetaan. Kaiuttimen oma pysäytysnappi ei aina näy Music Assistantille: jos musiikki loppuu ensimmäisten 5 minuutin aikana ilman tunnistettua komentoa, Klevran ääni alkaa. Hänen säätämäänsä voimakkuutta ei muuteta.
- **Kokeilu** (20 s) palauttaa ryhmät, voimakkuudet ja jonon. Toisen sovelluksen musiikkia Klevra ei voi jatkaa: `palautus: osittain`.
- **Klevran äänen osoite** on satunnainen ja lakkaa toimimasta, kun herätys loppuu.

Kokeilematta oikeilla kaiuttimilla. Testit: `tests/test_musiikkiajastus.py` ja `tests_ha/test_musiikkiajastus_ha.py` (soittimet ovat tynkiä).

## Kun tulen kotiin ja kun lähden

Niko 29.12.2026 noin klo 13.22. Säännöt: `tulomusiikki.py`. Saapuminen: `kotipoissasaannot.py`. Soitto on sama kuin herätyksellä, mutta ilman varaääntä ja puhelinilmoitusta.

`teko`: `tulo_tallenna` (`tulo`), `tulo_paalle` (`paalla`), `lahto_tallenna` (`pysayta`), `kokeile` (`tulo`). `lopeta` tunnuksella `tulo` lopettaa vain kokeilun.

`tulo`: `{paalla, aloitus: ovi | liike | heti, tunnistin: binary_sensor.x | null, alku, loppu, kuka: [puhelimen tunnus], lista, sekoita, kohteet, nousu_s: 0 | 10 | 30 | 60, lopeta_min}`. Tyhjä `kuka` = kuka tahansa. `tila` lisäksi: `tulo`, `lahto: {pysayta}`, `tulo_tulos: {aika, laji, syy}`, `tunnistimet: [{id, nimi, huone, laji, vastaa}]`.

- **Tallennus:** sama tiedosto kuin herätyksillä. Kotona/Poissa-asetuksissa vanha Klevra tai sovellus kadottaisi kentät.
- 🔴 **Oletuksena pois**, sekä tulo että lähtö.
- 🔴 **Saapuminen** on puhelimen vaihto poissa → kotona, kuten valoissa. Kotona-nappi, uusi puhelin ja vanha tieto eivät kelpaa. Muita ei saa olla kotona, eikä kotia saa olla asetettu käsin Kotona-tilaan. Puhelimen pitää olla ollut poissa vähintään 10 minuuttia. Paluu ennen lähtöviivettä kelpaa. Kun «Kenen paluu» on rajattu, valittu kelpaa vielä 2 minuuttia sen jälkeen, kun joku muu tuli tyhjään kotiin: samassa autossa puhelimet ilmoittavat peräkkäin.
- **Ovi tai liike** 10 minuutissa saapumisesta tai enintään 2 minuuttia ennen sitä, koska puhelin voi huomata saapumisen myöhässä. Vain vaihto suljettu → auki kelpaa, ei yhteyden paluu.
- 🔴 **Yksi soitto saapumista kohti.** Odotus ei säily uudelleenkäynnistyksen yli, eikä alkamatta jäänyt musiikki ala sen jälkeen. Lähtö tai asetuksen muutos peruu odotuksen.
- **Ei ala:** hälytys (palo, vesivuoto, murto), väärä kellonaika, kaiuttimien hiljainen aika, jokin soitin soi tai televisio on päällä. Hälyttimen koodia odotetaan 10 minuutin ikkunan sisällä. Jos jokin soi oven avautuessa, tilanne katsotaan uudelleen 8 sekunnin päästä, jotta oven kuulutus ei estä musiikkia.
- **Lähtö:** kun koti siirtyy Poissa-tilaan eikä yhtään puhelinta ole kotona, soivat Music Assistantin soittimet ja kaiuttimet pysäytetään. Televisio ja kaiutin, jota ei ole jaettu Klevralle, jäävät. Kun lähtöviive on 10 minuuttia, musiikki pysähtyy sen jälkeen.

Testit: `tests/test_tulomusiikki.py` ja `tests_ha/test_tulomusiikki_ha.py`.
