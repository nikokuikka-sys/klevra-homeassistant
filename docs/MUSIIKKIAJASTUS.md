# Ajastettu musiikki ja herätys

Niko 29.12.2026 klo 10.45: «Rakenna Media mallikuvien mukaan». Koodi: `musiikkiajastus.py` (aika ja tallennusmuoto, ei Home Assistantia) ja `musiikkiajastus_ha.py` (soitto).

Ajastukset ovat kodissa (`.storage/klevra.musiikkiajastus`) ja koti soittaa ne itse, joten ne toimivat myös ilman internetiä. Spotify ei soi ilman internetiä: silloin soi Klevran oma herätysääni `heratysaani.wav`.

## Toiminnot

| Toiminto | Tiedot | Vastaus |
|---|---|---|
| `musiikkiajastus_tila` | `{}` | `{musiikkiajastus: tila}`, vain luku |
| `musiikkiajastus_tee` | `{teko, ajastus?, id?, paalla?}` | sama |

`teko`: `tallenna` ja `kokeile` (`ajastus`), `paalle` (`id`, `paalla`), `poista` (`id`), `lopeta`, `torkku`.

`ajastus`: `{id, kello: "07:00", paivat: [0–6, 0 = su], lista: {uri, nimi}, sekoita, kohteet: [{id: media_player.x, taso: 1–100}], voimistuu, lopeta_min: 30 | 60 | 120 | null, vara, paalla}`. Tyhjä `paivat` = kerran, seuraavan kerran kun kello on sen verran.

`tila`: `ajastukset` (lisäksi `seuraava`, Unix-sekunnit), `soi` `{id, laji: null | musiikki | klevra, alku, loppuu, ei_vastaa}`, `torkku` `{id, aika}`, `tulos` (viimeisin herätys: `syy` = null, `musiikki_ei_alkanut`, `ei_vastaa`, `myohassa` tai `halytys`), `koe` `{tila, laji, syy, palautus: ok | osittain | ohitettu}`.

## Säännöt

- **Aika** on kodin paikallinen aika. Kesäajan alkaessa puuttuva tunti soi tuntia myöhemmin. Talviajan alkaessa kaksi kertaa tuleva tunti soi vain ensimmäisellä.
- 🔴 **Kerran:** hetki merkitään ajetuksi levylle ennen soittoa. Yli 10 minuuttia myöhässä ei soiteta, vaan puhelimeen lähtee ilmoitus.
- **Uudelleenkäynnistys:** soimaan ehtinyt musiikki jatkuu Music Assistantissa ja loppuu ajallaan. Alkamatta jäänyt herätys soi, jos sen ajasta on enintään 10 minuuttia.
- **Musiikki ei ala 20 sekunnissa** (`vara` päällä, oletus): Klevran ääni Music Assistantin kautta jokaiseen kaiuttimeen. Kaiuttimeen, joka ei silloinkaan vastaa, suoraan Klevra Kaiuttimet -lisäosan tai Google Castin kautta. Jos mikään ei vastaa, puhelimeen lähtee ilmoitus.
- 🔴 **Palohälytys ja vesivuoto:** herätys ei ala, ja soiva herätys väistyy. Soitinta ei pysäytetä eikä voimakkuuteen kosketa, koska kaiuttimessa voi soida jo hälytys: vain jono tyhjennetään.
- 🔴 **Käyttäjän oma** pysäytys, tauko tai uusi musiikki lopettaa herätyksen. Hänen säätämäänsä voimakkuutta ei muuteta.
- **Kokeilu** (20 s) palauttaa ryhmät, voimakkuudet ja jonon. Toisen sovelluksen musiikkia Klevra ei voi jatkaa: `palautus: osittain`.
- **Klevran äänen osoite** on satunnainen ja lakkaa toimimasta, kun herätys loppuu.

Kokeilematta oikeilla kaiuttimilla. Testit: `tests/test_musiikkiajastus.py` ja `tests_ha/test_musiikkiajastus_ha.py` (soittimet ovat tynkiä).
