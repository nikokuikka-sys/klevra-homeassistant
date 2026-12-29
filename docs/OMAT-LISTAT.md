# Kappaleen toiminnot: suosikit ja omat soittolistat

Niko 29.12.2026 klo 10.45: «Rakenna Media mallikuvien mukaan», osa C. Koodi: `custom_components/klevra/omatlistat.py`. HALLINTA pysyy 138:ssa: palvelin tunnistaa toiminnot lisäosan versiosta.

| Toiminto | Tiedot | Vastaus |
|---|---|---|
| `musiikki_omat` | `{}` | `{ma, listat: [{uri, nimi, lahde: spotify \| ma, kuva}], suosikki, spotify: kunnossa \| uudelleen \| virhe \| null}` |
| `musiikki_omat` | `{tehtava}` | `{ma, tulos}`: kesken jääneen lisäyksen tila |
| `musiikki_omat_tee` | `{teko: suosikki, uri}` | `{tulos, spotify}` |
| `musiikki_omat_tee` | `{teko: listalle, lista, uri}` | `{tulos, tehtava?, lista, spotify}` |
| `musiikki_omat_tee` | `{teko: uusi, nimi, uri?}` | sama |

`tulos`: `lisatty`, `jo_listalla`, `ei_lisatty` (on jo listalla tai puuttuu Spotifysta), `kesken`, `lista_tehty` (lista syntyi ilman kappaletta). Hylkäykset: `kappale_ei_kelpaa`, `nimi_ei_kelpaa`, `nimi_varattu`, `lista_ei_loydy`, `ei_kaytossa`, `musiikki_ei_valmis`, `spotify_uudelleen`, `music_assistant_virhe`, `ei_varmaa`, `tehtava_ei_kelpaa`.

- 🔴 **Spotifyyn kirjoitetaan vain kodissa, jossa Spotify-liitos on sallittu.** Muualla näkyvät vain Music Assistantin omat listat. Suosikkia ei silloin voi lisätä, jos kodissa on Spotify-lähde, koska Music Assistant veisi sen tykättyihin.
- **Oikeudet (Music Assistant 2.11.2):** `library.write`, joka integraation tunnuksella on. Spotifyn `playlist-modify-public`, `playlist-modify-private` ja `user-library-modify` kuuluvat Music Assistantin tavalliseen kirjautumiseen.
- **Uusi lista** tehdään Spotifyyn. Jos Spotify kieltäytyy, lista tehdään Music Assistantiin, ja `spotify` kertoo syyn. 🔴 Varalista tehdään vain, kun Spotify varmasti kieltäytyi. Muussa virheessä tulos on `ei_varmaa` eikä toista listaa tehdä: ensimmäinen on voinut syntyä. Jos Spotify-tilejä on monta, lista menee ensimmäiselle.
- **Tykkäyksen vienti Spotifyyn** tapahtuu Music Assistantissa taustalla, eikä se kerro epäonnistumista. Vastaus kertoo siksi lähteen tilan.
- **Kappaleiden määrää** Music Assistant ei kerro lukematta koko listaa, joten sitä ei ole vastauksessa.

Testit: `tests_ha/test_omatlistat_ha.py`. Kokeiltu 29.12.2026 myös oikealla Music Assistant 2.11.2 -palvelimella omilla listoilla. Spotifylla kokeilematta.
