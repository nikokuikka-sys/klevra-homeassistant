# Kovemmalle suihkun ajaksi

Niko 29.12.2026 klo 18.29. Kaiuttimen ääni nousee, kun suihku alkaa, ja palaa itsestään. Koodi: `suihkuaani.py` (säännöt ilman Home Assistantia) ja `suihkuaani_ha.py` (anturit, saunan tila, komennot). Oletus pois, kaiutinkohtainen.

## Toiminnot

| Toiminto | Tiedot | Vastaus |
|---|---|---|
| `suihkuaani_tila` | `{}` | `{suihkuaani: tila}`, vain luku |
| `suihkuaani_tee` | `{teko: aseta \| kokeile \| palauta, id, asetukset?}` tai `{teko: sauna, sauna, omistaja}` | sama |

`asetukset`: `{paalla, lisaa: 5–40, enintaan: 20–100, tunnistus: kosteus | liike, anturi: sensor.x}`. Puuttuva kenttä säilyy ennallaan. `kokeile` käyttää annettuja asetuksia tallentamatta niitä.

`tila`: `kaiuttimet` `[{id, huone, asetukset, suihku, nostettu, koe, palautuu, ennen, taso, syy, este}]` ja `anturit` `[{id, nimi, huone, kosteus, liike}]`. `sauna` `{valinta, laite, mittarit: [{id, nimi, huone, lampo}]}`: asukkaan valinta, juuri nyt estävä laite ja kodin lämpömittarit. `este` on saunan syy juuri nyt, myös ennen suihkua. `syy` kertoo, miksi ääntä ei nostettu tai miksi se palautettiin: `sauna_paalla`, `sauna_ei_tietoa`, `sauna_seurataan` (3 tuntia ei ole vielä kulunut), `sauna_ei_mittaria`, `sauna_kysymatta`, `sauna_mittari_harva`, `huone_lampenee`, `hiljaiset_tunnit`, `halytys`, `kuulutus`, `varattu`, `mykistetty`, `musiikki_ei_soi`, `jo_kovalla`, `oma_saato`, `aika_tayttyi`, `ei_vastaa`.

## Palvelimen kytkin

Jokainen palvelimen vastaus kertoo kentällä `suihkuaani: true`, että toiminto on tässä kodissa käytössä (KLEVRA_SUIHKUAANI ja KLEVRA_SUIHKUAANI_KODIT). Sama reitti kuin `radio` ja `spotify_liitos`. 🔴 Puuttuva kenttä = pois: suihkuja ei seurata, ja nostettu ääni palaa portaittain. Asukkaan asetukset säilyvät ja palaavat voimaan, kun kytkin avataan uudelleen. Viimeisin tieto on levyllä, joten nettikatko tai Home Assistantin käynnistys ei muuta toimintoa.

## Säännöt

- **Suihku** alkaa kosteuden äkillisestä noususta: `oppiva.suihku_alkoi`, sama kuin oppivalla puhaltimella. Puhallinta ei tarvita. Kosteuden pitää nousta noin 8 %-yksikköä, tai 6, kun nousu on jatkunut yli 5 minuuttia. Harvoin ilmoittava anturi (5–15 min) huomaa hitaan pienen suihkun huonommin. «Kosteus ja liike» laskee kynnyksen noin viiteen %-yksikköön 10 minuutiksi liikkeestä. Liike yksin ei nosta ääntä. Suihku loppuu, kun kosteus on laskenut 2 %-yksikköä huipustaan tai ei ole noussut 12 minuuttiin.
- **Ääni** nousee 5 %-yksikköä kerrallaan vähintään 3 sekunnin välein, enintään arvoon `enintaan`, ja palaa samoin. Vain, kun musiikki soi. Ryhmän muut kaiuttimet eivät muutu, eikä ryhmäsoitinta voi valita.
- 🔴 **Sauna** (Nikon ehto): ääntä ei nosteta, kun sauna lämpenee, on päällä tai jäähtyy, eikä silloin, kun kodissa on sauna mutta sen tilaa ei saada luettua. Nostettu ääni palautetaan.
  - *Päällä:* puhaltimen saunatila ja kuivaus, «Milloin sauna on lämmin», kiukaan tila, Klevran saunatilan automaatiot, kiukaan kytkin, termostaatti tai teho, ja löylyhuoneen lämpö (vähintään 35 °C tai nousu 3 °C 20 minuutissa).
  - *Jälkeen:* 🔴 esto kestää aina 3 tuntia viimeisestä «päällä»-tiedosta. 20 minuuttia riittää vain, kun asukas on itse valinnut saunan lämpömittarin ja sama mittari on ollut tämän lämmityksen aikana vähintään 35 °C ja näyttää nyt alle 35 °C lukemalla, joka on enintään 15 minuuttia vanha.
  - 🔴 *Omistajan vastaus* (koordinaattorin päätös 29.12.2026): sovellus kysyy «Onko kodissa sauna?», kun toiminto otetaan käyttöön. Ilman vastausta toiminto ei mene päälle (`sauna_kysymatta`), eikä ääntä nosteta, vaikka vanha asetus olisi päällä. `suihkuaani_tee`, `teko: sauna`, `sauna: on | ei_saunaa | sensor.x`. Palvelin tarkistaa omistajan ja lähettää `omistaja: true`; ilman sitä lisäosa hylkää muutoksen (`vain_omistaja`).
  - *«On»:* ääni saa nousta vain, kun kiukaan teho, termostaatti tai Klevran kiuastieto näyttää kylmää, tai kun löylyhuoneen lämpömittari on valittu. Muuten `sauna_ei_mittaria`. Nimestä arvattu mittari, «Sauna»-termostaatti ja kiukaan kytkin voivat vain estää: koti, jossa on vain kiukaan kytkin, tarvitsee löylyhuoneen lämpömittarin, ja sovellus neuvoo valitsemaan sen.
  - *«Ei saunaa»:* saunan nimiset laitteet eivät estä. Asukkaan itse ottama saunatoiminto (puhallin, «Milloin sauna on lämmin», kiuas, saunatila) ja valittu kuuma mittari estävät silti, ja 3 tuntia sen jälkeen.
  - *Lähde katoaa:* 3 tunnin esto jatkuu, vaikka viimeinen «päällä»-tieto katoaa («Lopeta sauna», kuivauksen loppu, poistettu laite).
  - *Katko:* Home Assistantin käynnistys, Klevran uudelleenlataus, yli 5 minuutin tauko seurannassa, ja valitun mittarin tai kiukaan katko aloittavat 3 tunnin eston alusta. Mitään ei muisteta käynnistyksen yli. 🔴 Rajaus: «ei saunaa» -kodissa käynnistys unohtaa myös juuri päättyneen oman saunatoiminnon, joten esto ei jatku.
  - *Ei saada luettua:* laite ilman lukemaa estää, kunnes se palaa tai asukas valitsee mittarin. Kun mittari on valittu, muiden puuttuvat lukemat eivät estä.
  - *Harva mittari:* valittu mittari, joka ei ole ilmoittanut 60 minuuttiin, estää syyllä `sauna_mittari_harva`. Se ei aloita estoa alusta: uusi lukema vapauttaa heti.
  - *Ei kelpaa tiedoksi:* kiukaan valo, tuuletin, lukitus, höyrystin tai tuoksu, saunan lattialämmitys ja pois oleva saunatilan valitsin.
  - Lisäksi kosteusanturin oman huoneen nopea lämpeneminen: 3 °C 20 minuutissa, tai 6 °C kodissa, jossa ei ole saunaa. Ei koske kotia, jossa valittu saunan mittari näyttää viileää.
- 🔴 **Käyttäjän oma säätö** voittaa saman suihkun loppuun asti: sovellus, ohjauspaneeli, automaatio ja kaiuttimen nappi. Napin painallus tunnistetaan tasosta, joka on pysynyt 8 sekuntia.
- 🔴 **Palohälytys ja vesivuoto** käyttävät omaa voimakkuuttaan, eikä siihen kosketa. Hälytyksen jälkeen ääni palaa tavalliseen eikä nouse enää saman suihkun aikana.
- **Ilmoitukset:** Klevra odottaa ilmoituksen loppuun. Jos soitin palauttaa ilmoituksen jälkeen nostetun tason, Klevra palauttaa tavallisen.
- **Hiljaisina tunteina** ääntä ei nosteta. **Enintään 30 minuuttia** kerrallaan.
- 🔴 **Uudelleenkäynnistys:** tavallinen voimakkuus on levyllä (`.storage/klevra.suihkuaani`) ennen ensimmäistä porrasta, ja se palautetaan käynnistyksen jälkeen. Jos tallennus ei onnistu, ääntä ei nosteta.
- **Muut toiminnot** kysyvät tavallisen tason: `palotelevisio.oma_taso` (hälytys, television palautus, herätyksen kokeilu) ja `SuihkuaaniHa.taso_ennen` (kaiuttimien mittaus). Uuden toiminnon, joka muistaa voimakkuuden ja palauttaa sen, pitää käyttää samaa.

Kokeilematta oikeilla kaiuttimilla ja oikealla suihkulla. Testit: `tests/test_suihkuaani.py` ja `tests_ha/test_suihkuaani_ha.py`.
