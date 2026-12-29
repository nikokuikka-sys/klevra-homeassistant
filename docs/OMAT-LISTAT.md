# Kappaleen toiminnot: suosikit ja omat soittolistat

Niko 29.12.2026 klo 10.45: «Rakenna Media mallikuvien mukaan», osa C. Koodi: `custom_components/klevra/omatlistat.py`. HALLINTA pysyy 138:ssa: palvelin tunnistaa toiminnot lisäosan versiosta.

| Toiminto | Tiedot | Vastaus |
|---|---|---|
| `musiikki_omat` | `{}` | `{ma, listat: [{uri, nimi, lahde: spotify \| ma, kuva}], suosikki, spotify: kunnossa \| uudelleen \| virhe \| null}` |
| `musiikki_omat` | `{tehtava}` | `{ma, tulos}`: kesken jääneen lisäyksen tila |
| `musiikki_omat_tee` | `{teko: suosikki, uri}` | `{tulos, spotify}` |
| `musiikki_omat_tee` | `{teko: listalle, lista, uri}` | `{tulos, tehtava?, lista, spotify}` |
| `musiikki_omat_tee` | `{teko: uusi, nimi, uri?}` | sama |

`tulos`: `lisatty`, `jo_listalla`, `ei_lisatty` (on jo listalla tai puuttuu Spotifysta), `kesken` (voi tulla ilman tehtävää, jos aika loppui listan luomisen jälkeen), `lista_tehty` (lista syntyi ilman kappaletta). Hylkäykset: `kappale_ei_kelpaa`, `nimi_ei_kelpaa`, `nimi_varattu`, `lista_ei_loydy`, `ei_kaytossa`, `musiikki_ei_valmis`, `spotify_uudelleen`, `music_assistant_virhe`, `ei_varmaa`, `tehtava_ei_kelpaa`.

- 🔴 **Spotifyyn kirjoitetaan vain kodissa, jossa Spotify-liitos on sallittu.** Muualla näkyvät vain Music Assistantin omat listat. Suosikkia ei silloin voi lisätä, jos kodissa on Spotify-lähde, koska Music Assistant veisi sen tykättyihin.
- **Oikeudet (Music Assistant 2.11.2):** `library.write`, joka integraation tunnuksella on. Spotifyn `playlist-modify-public`, `playlist-modify-private` ja `user-library-modify` kuuluvat Music Assistantin tavalliseen kirjautumiseen.
- **Uusi lista** tehdään Spotifyyn. Jos Spotify kieltäytyy, lista tehdään Music Assistantiin, ja `spotify` kertoo syyn. 🔴 Varalista tehdään vain, kun Spotify varmasti kieltäytyi. Muussa virheessä tulos on `ei_varmaa` eikä toista listaa tehdä: ensimmäinen on voinut syntyä. Jos Spotify-tilejä on monta, lista menee ensimmäiselle.
- **Tykkäyksen vienti Spotifyyn** tapahtuu Music Assistantissa taustalla, eikä se kerro epäonnistumista. Vastaus kertoo siksi lähteen tilan.
- **Kappaleiden määrää** Music Assistant ei kerro lukematta koko listaa, joten sitä ei ole vastauksessa.

## Soittojonon järjestys ja tallennus (osa D)

Koodi: `custom_components/klevra/jononmuutos.py`. Muutokset kulkevat samalla kaistalla kuin listat.

| Toiminto | Tiedot | Vastaus |
|---|---|---|
| `musiikki_jono` | `{entity_id, raja ≤ 100}` | entinen vastaus ja `varattu`: montako seuraavaa ei voi siirtää |
| `musiikki_jono_tee` | `{teko: siirra, entity_id, tunnus, jalkeen \| null}` | `{siirretty}` |
| `musiikki_jono_tee` | `{teko: tallenna, entity_id, nimi}` | kuten `uusi` ja `maara`: montako kappaletta tuli |

Omat hylkäykset: `soitin_ei_kelpaa`, `kappale_ei_jonossa`, `jo_varattu`, `jono_tyhja`, `johtaja_ei_jaettu` (jono on ryhmän, jonka pääkaiutinta ei ole jaettu Klevralle).

- **Soivaa ja jo ladattua kappaletta ei voi siirtää.** Music Assistant ohittaa sellaisen siirron ääneti, joten raja (`last_locked_index`) tarkistetaan lisäosassa.
- **Siirto kertoo kappaleen, jonka perään siirretään, ei paikan numeroa.** Kappaleen vaihtuminen raahauksen aikana ei siis siirrä väärää riviä.
- **Koko jono tallentuu, myös jo soineet.** Sama kappale tulee listalle vain kerran.

Testit: `tests_ha/test_jononmuutos_ha.py`, `tests_ha/test_omatlistat_ha.py`. Kokeiltu 29.12.2026 myös oikealla Music Assistant 2.11.2 -palvelimella omilla listoilla. Spotifylla kokeilematta.

Järjestys ja tallennus kokeiltu 29.12.2026 oikealla Music Assistant 2.11.2 -palvelimella viiden tiedoston jonolla.
