# Ajastusten seuranta (lisäosa 1.176.0)

Kertoo, syttyivätkö ja sammuivatko valot Klevran ajastuksen mukaan. Säännöt: `ajastusseuranta.py`, HA-kerros: `ajastusseuranta_ha.py`.

- Seurataan Klevran automaatioita, joiden jokainen laukaisin on kellonaika tai aurinko. Tilanteet (`klevra_tilanne_`) ja vahdit (`klevra_vahti_`) eivät kuulu tähän.
- Kohteet luetaan automaation omista kutsuista. Laitteilta ei kysytä mitään.
- Valo = `light.*`, tai kytkin, jonka nimi kertoo valosta tai jonka käyttäjä on asettanut valoksi. Aina kielletyt nimet (kiuas, lukko, laturi, lämmitys …) eivät ole valoja.
- Historia: 8 päivää, enintään 1500 riviä, säilyy uudelleenkäynnistyksen yli. Uusi tai muutettu ajastus: seuranta alkaa tallennuksesta.

## Toiminnot

| Toiminto | Tiedot | Vastaus |
|---|---|---|
| `ajastusseuranta_tila` | – | `{ajastusseuranta: {tuki, alkaen, nyt, uusinta, rivit, kesken, ajastukset}}` |
| `ajastusseuranta_aseta` | `{lupa_s: 0–93600, valot: [entiteetti]}` | sama |
| `ajastusseuranta_lopeta` | `{id}` | sama, tai `ei_odota` |
| `shelly_ajastukset` | `{entity_id}` | `{shelly_ajastukset: [{id, paalla, aika, laji, kanava, suunta, entity_id}]}` tai `ei_yhteytta`, `ei_shelly`, `laitetta_ei_loydy` |

Ajastus: `{tunnus, nimi, ehdollinen, paalla, alkaen, laitteet}`. `paalla` on tosi vain, kun automaatio on ladattu ja päällä. `alkaen` on hetki, josta ajastus on ollut nykyisessä muodossaan: muutettu ajastus saa uuden hetken.

Rivi: `{id, tunnus, nimi, laite, laite_nimi, suunta: on|off, aika, tulos, syy, hetki, yrityksia, oma, jo, viimeksi, odottaa}`. Ajat ovat sekunteja (epoch).

| `tulos` | Merkitys |
|---|---|
| `ajallaan` | tila vaihtui minuutin sisällä |
| `myohassa` | vaihtui 1–5 minuutissa. Jos `yrityksia` > 0, ei ole varmaa, tuliko muutos Klevran yrityksestä |
| `uudella` | vaihtui Klevran uudella yrityksellä |
| `tekematta` | `syy`: `poissa_verkosta`, `ei_vastannut`, `laite_puuttuu`, `ei_kaynnistynyt`, `ajo_keskeytyi`, `ha_poissa` |
| `muutettu` | joku tai jokin muu ohjasi valoa ennen kuin se ehti vaihtua. Ei vika |
| `ei_tiedossa` | Home Assistant käynnistyi kesken (`ha_kaynnistyi`). Ei onnistuminen eikä vika |

`oma` = muutos tuli varmasti Klevran komennosta. `jo` = valo oli jo oikeassa tilassa. Ehdollinen ajastus ei saa tulosta `ei_kaynnistynyt`.

## Uusi yritys

Oletuksena pois. Palvelin antaa luvan (`lupa_s`, enintään 26 h), ja lupa vanhenee itsestään. Yritykset 20, 80 ja 200 sekuntia ajastuksesta, vain samalle valolle ja samalla
komennolla. Ei, jos joku on koskenut valoon (myös «sammuta kaikki» ja kohde, jota ei osata lukea), jos ajastus on poistettu, kytketty pois tai muutettu, jos laite on kielletty tai suojattu, tai palohälytyksen ja vesivuodon aikana. Verkosta kadonnut valo sytytetään kerran sen
palatessa, jos saman valon ajastettu sammutus on vielä edessä. Odotus ei säily uudelleenkäynnistyksen yli, koska silloin ei tiedetä, onko valoon koskettu.

## Shellyn omat ajastukset

Vain luku, yksi laite kerrallaan. Vastaamaton laite on virhe, ei tyhjä luettelo. `aika: null` = ajastusta ei osattu lukea. `osa_paivista` (Gen1) = ajastus ei ole joka päivä,
mutta Shellyn ohje ei kerro, mikä viikonpäivä numero 0 on.
