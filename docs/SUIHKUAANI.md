# Kovemmalle suihkun ajaksi

Niko 29.12.2026 klo 18.29. Kaiuttimen ääni nousee, kun suihku alkaa, ja palaa itsestään. Koodi: `suihkuaani.py` (säännöt ilman Home Assistantia) ja `suihkuaani_ha.py` (anturit, saunan tila, komennot). Oletus pois, kaiutinkohtainen.

## Toiminnot

| Toiminto | Tiedot | Vastaus |
|---|---|---|
| `suihkuaani_tila` | `{}` | `{suihkuaani: tila}`, vain luku |
| `suihkuaani_tee` | `{teko: aseta \| kokeile \| palauta, id, asetukset?}` | sama |

`asetukset`: `{paalla, lisaa: 5–40, enintaan: 20–100, tunnistus: kosteus | liike, anturi: sensor.x}`. Puuttuva kenttä säilyy ennallaan. `kokeile` käyttää annettuja asetuksia tallentamatta niitä.

`tila`: `kaiuttimet` `[{id, huone, asetukset, suihku, nostettu, koe, palautuu, ennen, taso, syy, este}]` ja `anturit` `[{id, nimi, huone, kosteus, liike}]`. `este` on saunan syy juuri nyt, myös ennen suihkua. `syy` kertoo, miksi ääntä ei nostettu tai miksi se palautettiin: `sauna_paalla`, `sauna_ei_tietoa`, `huone_lampenee`, `hiljaiset_tunnit`, `halytys`, `kuulutus`, `varattu`, `mykistetty`, `musiikki_ei_soi`, `jo_kovalla`, `oma_saato`, `aika_tayttyi`, `ei_vastaa`.

## Säännöt

- **Suihku** alkaa kosteuden äkillisestä noususta: `oppiva.suihku_alkoi`, sama kuin oppivalla puhaltimella. Puhallinta ei tarvita. Kosteuden pitää nousta noin 8 %-yksikköä, tai 6, kun nousu on jatkunut yli 5 minuuttia. Harvoin ilmoittava anturi (5–15 min) huomaa hitaan pienen suihkun huonommin. «Kosteus ja liike» laskee kynnyksen noin viiteen %-yksikköön 10 minuutiksi liikkeestä. Liike yksin ei nosta ääntä. Suihku loppuu, kun kosteus on laskenut 2 %-yksikköä huipustaan tai ei ole noussut 12 minuuttiin.
- **Ääni** nousee 5 %-yksikköä kerrallaan vähintään 3 sekunnin välein, enintään arvoon `enintaan`, ja palaa samoin. Vain, kun musiikki soi. Ryhmän muut kaiuttimet eivät muutu, eikä ryhmäsoitinta voi valita.
- 🔴 **Sauna** (Nikon ehto): ääntä ei nosteta, kun sauna lämpenee, on päällä tai jäähtyy, eikä silloin, kun kodissa on sauna mutta sen tilaa ei saada luettua. Nostettu ääni palautetaan. Lähteet: puhaltimen saunatila ja kuivaus, «Milloin sauna on lämmin», kiukaan tila, Klevran saunatilan automaatiot, kiukaan kytkin, termostaatti tai teho, ja löylyhuoneen lämpö (vähintään 35 °C tai nousu 3 °C 20 minuutissa). Lisäksi kosteusanturin oman huoneen nopea lämpeneminen. Käynnistyksen jälkeen saunallisessa kodissa odotetaan 10 minuuttia, koska nousua ei vielä tiedetä.
- 🔴 **Käyttäjän oma säätö** voittaa saman suihkun loppuun asti: sovellus, ohjauspaneeli, automaatio ja kaiuttimen nappi. Napin painallus tunnistetaan tasosta, joka on pysynyt 8 sekuntia.
- 🔴 **Palohälytys ja vesivuoto** käyttävät omaa voimakkuuttaan, eikä siihen kosketa. Hälytyksen jälkeen ääni palaa tavalliseen eikä nouse enää saman suihkun aikana.
- **Ilmoitukset:** Klevra odottaa ilmoituksen loppuun. Jos soitin palauttaa ilmoituksen jälkeen nostetun tason, Klevra palauttaa tavallisen.
- **Hiljaisina tunteina** ääntä ei nosteta. **Enintään 30 minuuttia** kerrallaan.
- 🔴 **Uudelleenkäynnistys:** tavallinen voimakkuus on levyllä (`.storage/klevra.suihkuaani`) ennen ensimmäistä porrasta, ja se palautetaan käynnistyksen jälkeen. Jos tallennus ei onnistu, ääntä ei nosteta.
- **Muut toiminnot** kysyvät tavallisen tason: `palotelevisio.oma_taso` (hälytys, television palautus, herätyksen kokeilu) ja `SuihkuaaniHa.taso_ennen` (kaiuttimien mittaus). Uuden toiminnon, joka muistaa voimakkuuden ja palauttaa sen, pitää käyttää samaa.

Kokeilematta oikeilla kaiuttimilla ja oikealla suihkulla. Testit: `tests/test_suihkuaani.py` ja `tests_ha/test_suihkuaani_ha.py`.
