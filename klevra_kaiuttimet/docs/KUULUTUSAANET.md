# Valmiit kuulutusäänet

Niko 27.12.2026: kuulutukset valmiiksi viidellä kielellä ElevenLabsin äänillä. Valmis tiedosto soi ilman puhepalvelua. Jos sitä ei ole,
käytetään puhetta kuten ennen, ja jos sekään ei onnistu, lisäosan omaa merkkiääntä.

| Tiedosto | Mitä |
|---|---|
| `aanet/kuulutukset.json` | luettelo: avain, laji (palo, sauna, vesi, muu), tekstit, tiedostonimet, tekstin tiiviste, huoneet |
| `aanet/<kieli>/<avain>.wav` | ääni: mono, 16 bit, 16 kHz (32 kt/s). Kaikki kielet arviolta 20 Mt |
| `aanet/tehdyt.json` | mistä tekstistä ja äänestä tiedosto tehtiin (vain tiivisteitä) |
| `tyokalut/tee_aanet.py` | tekijätyökalu |
| `kaiuttimet/kuulutusaanet.py` | haku. Täsmälleen sama tiedosto on `custom_components/klevra/kuulutusaanet.py` (testi vertaa) |

Luettelon `tila`: `kaytossa` = kuulutetaan jo nyt · `tapahtuma` = tapahtuma on olemassa, mutta siitä tulee vain ilmoitus puhelimeen (tai ei mitään) ·
`ehdotus` = tapahtumaa ei vielä ole.

**Tila 27.12.2026: äänitiedostoja ei ole vielä tehty eikä hakua ole kytketty.** Kumpikaan ei muuta nykyistä toimintaa.

## Äänten tekeminen

1. Avain ympäristömuuttujaan `ELEVENLABS_API_KEY` (oikeudet: Text to Speech, Models, Voices). Ilman muuttujaa lähtee paikkamerkki, jonka välityspalvelin vaihtaa.
2. `tee_aanet.py --listaa-mallit` ja `--listaa-aanet`. Mallin on tuettava kaikkia viittä kieltä, tai norjalle valitaan oma malli. ElevenLabsin mallisivun mukaan
   Multilingual v2 ei tue norjaa. Työkalu tarkistaa tuen palvelusta ja pysähtyy ennen maksullista pyyntöä.
3. Näytteet: `tee_aanet.py --nayte fi --aanet A,B,C --mallit X,Y` (`--lause sauna_lammin` vaihtaa lauseen). Tiedostot tulevat kansioon `tyokalut/naytteet/`, joka ei mene repoon.
4. Valinta tiedostoon `tyokalut/aanet_asetukset.json` (malli: `aanet_asetukset.esimerkki.json`), ei repoon.
5. `--kuiva` (merkit ja hinta-arvio), sitten ajo ilman valitsinta. Keskeytynyt ajo jatkuu samasta kohdasta. Lopuksi `--tarkista`.

Tekstin muutos: muokkaa luetteloa → `--tiivisteet` → aja työkalu. Vain muuttuneet tehdään.

## Haku

```python
aani("palo_savu", "fi", ["Keittiö"])   # WAV tavuina tai None → nykyinen puhe
hae(...)                                # samat tiedostot polkuina
avain_tekstista("Sauna on lämmin")      # "sauna_lammin" tai None
```

- Huoneen pätkä on oma lauseensa («Hälytys tulee keittiöstä.») hälytyksen jälkeen, joten sama pätkä sopii savuun, häkään, kaasuun ja vesivuotoon, ja taivutus on oikein joka kielellä.
- Oma huonenimi («Makuuhuone 2») tai yli kolme huonetta → yleinen kuulutus ilman huonetta. Nimeä ei arvata.
- `palo_testi` on kooste: testin alku, palohälytys, huone, testin loppu.
- Funktiot lukevat levyä: Home Assistantissa `hass.async_add_executor_job`, lisäosassa `asyncio.to_thread`. Ne eivät nosta virhettä puuttuvasta tai rikkinäisestä tiedostosta.

## Mihin kytketään

### Tiedostojen paikka

Äänet ovat lisäosan levykuvassa. Integraatio hakee niistä kodin kielen (noin 4 Mt) kerran ja pitää ne Home Assistantin levyllä. Näin integraation paketti ei kasva 20 Mt:lla,
ja kuulutus toimii silti ilman internetiä. Kodissa ilman lisäosaa kuulutetaan puheella kuten nyt.

### Lisäosa

1. `Dockerfile`: `COPY aanet /opt/klevra/aanet` rivin `COPY kaiuttimet …` jälkeen. Moduuli löytää kansion itse.
2. `rajapinta.py`: `GET /api/v1/aanet/{polku}`: `kuulutukset.json` ja luettelossa olevat tiedostot. Vain luettelon nimet kelpaavat, ei polkua pyynnöstä. Lisäys RAJAPINTA.md:hen.
3. `palvelu.py` `kokeile`: `[MERKIT["kokeilu"]]` + `lue_wav(aani("kokeilu", kieli))`, jos se löytyy. Kieli tulee integraatiolta.
4. `POST /kuulutus` ei muutu. Lajia `vesi` rajapinta ei tunne: lähetä `laji=muu` ja `voimakkuus` erikseen, koska `muu` soi oletuksena vain 40 %:lla.

### Integraatio

1. `kaiuttimet.py` `kuuluta(...)`: uudet valinnaiset parametrit `avain=None, huoneet=()`. Rivi `aani = await self._puhe(puhe, t)` muuttuu:

   ```python
   aani = await self._valmis(avain or kuulutusaanet.avain_tekstista(t), huoneet) or await self._puhe(puhe, t)
   ```

   `_valmis` ajaa `kuulutusaanet.aani(avain, kieli, huoneet, kansio)` säikeessä alle sekunnin aikarajalla ja palauttaa virheestä None. Teksti `t` kulkee edelleen mukana.
   Myös `avain_tekstista` lukee levyä: aja se samassa säikeessä.
2. `paloturva.py` `_kuuluta_suoraan`: `avain=kuulutusaanet.PALO[self.p.laji()]`, `huoneet=self.p.huoneet()`. Testissä `avain="palo_testi"`, `huoneet=[huone]`.
   Arvot luetaan samalla hetkellä kuin `teksti`, jotta ne kertovat samasta hälytyksestä. 🔴 Avainta ei voi päätellä palotekstistä, koska siinä on kodin oma huonenimi.
3. `paloturva.py` `_soita` (muut Home Assistantin soittimet ja paneelit): jää puheelle, kunnes äänitiedosto on kokeiltu oikealla soittimella. Sen jälkeen
   `media_player.play_media` osoitteella, jonka integraatio tarjoaa. Jos tiedostoa ei ole, `tts` kuten nyt. Vasta tämä poistaa puhepalvelun tarpeen näistä soittimista.
4. `paloturva.py` `testaa` ja `kuulutus_mahdollinen`: valmis ääni riittää puhepalvelun sijaan niille kaiuttimille, joihin se soitetaan.

### 🔴 Teksti tai avain kulkee aina mukana

`kaiuttimet.py` laajentaa saunan kuulutuksen muihin kaiuttimiin **tekstin** perusteella (`kuulutuksen_tiedot` → `on_saunakuulutus`). Pelkkä äänitiedosto ei kerro tekstiä,
joten kuulutus jäisi vain siihen kaiuttimeen, johon automaatio sen lähetti. Säännöt:

1. **Automaatio kuuluttaa edelleen tekstin.** Kodin automaatiota ei muuteta tiedostoksi. Valmis ääni valitaan vasta viimeisessä vaiheessa (`kuuluta`), kun laajennus on jo tehty.
2. **Jos Klevra soittaa tiedoston soittimeen,** osoite tehdään funktiolla `kuulutusaanet.osoite(...)`: `…/fi/sauna_lammin.wav?klevra_kuulutus=sauna_lammin`.
   `kuulutuksen_tiedot` lukee avaimen ennen `media-source`-haaraa: `avain_osoitteesta(media)` → `teksti(avain, kieli)`, ja palauttaa tekstin kuten ennen.
3. **Tunnistus avaimesta ennen tekstiä.** `on_saunakuulutus` tuntee vain suomen sanat, joten «Bastun är varm» ei laajene. Ehto:
   `avain_tekstista(t) in ("sauna_lampenee", "sauna_lammin") or on_saunakuulutus(t)`.
4. **Toiston esto avaimella.** `_kerattavat` ja `_saunat` käyttävät avaimena `avain_tekstista(t) or t`, jotta sama kuulutus tekstinä ja tiedostona ei soi kahdesti.
5. Kodin oma tiedosto (`/local/sauna.mp3`) ei laajene nyt eikä jatkossa: sen sisältöä ei tiedetä.

«Sauna on lämmin, 72 astetta» ei ole luettelossa, joten se laajenee tekstin perusteella ja puhutaan puhepalvelulla.

### Kieli

Uusi asetus paloturvan asetuksiin: `kieli` (fi, sv, da, nb, en), oletus `fi` = nykyinen puhe. 🔴 Ei suoraan `hass.config.language`: se on Home Assistantin käyttöliittymän kieli
ja voi olla englanti suomenkielisessä kodissa. Sitä voi ehdottaa asetusta valittaessa. Kun kieli vaihtuu, myös puhepalvelun teksti ja `language` pitää kääntää samaan kieleen
(`teksti(avain, kieli)`), jottei varatie puhu eri kieltä.

## Kodinkoneiden kuulutukset (ehdotus)

Tapahtumat ovat laskuhelposti-palvelimella (`src/services`). Tässä erässä palvelinta ei muutettu.

| Kuulutus | Tapahtuma nyt | Kohta, johon kuulutus tulee |
|---|---|---|
| `pesukone_valmis`, `kuivausrumpu_valmis`, `astianpesukone_valmis` | On: koneen oma tila (Home Connect, ConnectLife) tai jäljellä oleva aika menee nollaan | `kodinkoneilmoitukset.js` `kasittele`, `laji === 'valmis'`, heti kaksoiskappaleen eston (`valmiit`) jälkeen |
| sama pistorasian tehosta | **Ei ole.** `kodinkoneet.js` ja `suojattuLaite.js` (`kaynti`, `KAY_W`) näyttävät vain «Käy / Ei käy» | uusi puhdas päättely, kutsu `kotiSilta.js`:ssä `kodinkoneilmoitukset`- ja `koneArvio`-kutsujen vieressä. Teho pois pitää jatkua useita minuutteja, koska pesukone pitää taukoja kesken ohjelman |
| `pyykit_pesukone`, `pyykit_kuivausrumpu` | On: luukku avaamatta 30 min valmistumisesta (`tarvitaankoMuistutus`) | `kasittele`, ajastimen haara `laji: 'muistutus'`. Vain pesukone ja kuivausrumpu. Ajastin on muistissa: palvelimen käynnistys hukkaa sen, joten toistuva muistutus tarvitsee kannan |
| `pyykit_…_ei_tietoa` | **Ei ole.** Ilman luukkutietoa ei nyt muistuteta | sama ajastin, kun `lk` puuttuu: kerran, ei toistoa |
| `vika_pesukone`, `vika_kuivausrumpu`, `vika_astianpesukone` | On: virhetila, virhekoodi, ongelma-anturi tai «odottaa toimenpidettä» | `kasittele`, `laji === 'virhe'`, koneen laji `m.laite.laji`. Teksti sanoo «vaatii huomiota», koska kaikki eivät ole vikoja |
| `vika` | On: sama, kun lajia ei tunnisteta | sama, `m.laite.laji` puuttuu |
| `vika_jaakaappi`, `vika_pakastin`, `vika_jaakaappi_pakastin` | On: pistorasia on pois tai laite ei ota tehoa | `kylmavahti.js` `kierros`, lopun `jono`-silmukka, vain kun `viesti(...)` on `kriittinen`. Laji: `alykoti_laitteet.kodinkone` |

- 🔴 **«Pakastin lämpenee» ei ole mukana.** Klevra ei mittaa kylmälaitteen lämpöä tässä vahdissa, vaan tietää vain, saako laite virtaa ja käykö se. Siksi teksti on «Pakastin ei näytä olevan päällä».
- `kylmavahti` «valvonta on poikki» (`poissa`, `koti`) ei kuuluta: silloin ei tiedetä, onko laitteessa vikaa.
- `laheta(owner, kotiId, i)` ei saa koneen lajia. Kuulutus kutsutaan `kasittele`:stä, jossa se on, eikä ilmoituksen tekstistä arvaamalla.

**Matka kotiin:** `haHallinta.js` `jonota(owner, koti, 'kuuluta', { avain, aika })`, uusi rivi `TOIMINNOT`-tauluun ja integraation `const.py`:n sallittuihin, uusi HALLINTA-versio.
Integraatio hyväksyy vain luettelon avaimen, ei vapaata tekstiä, eikä koskaan `palo`-lajia palvelimelta. Yli 5 minuuttia vanha pyyntö hylätään, jotta katkon jälkeen ei kuuluteta vanhaa.
Hiljaiset tunnit tarkistetaan kotona juuri ennen soittoa. Kodinkoneen kuulutus vaatii internetin, koska tapahtuma päätellään palvelimella. Palohälytys ja sauna toimivat ilman.

### Asetukset

Kaikki uudet kuulutukset ovat **pois**, kunnes käyttäjä valitsee ne. Nykyinen palohälytyksen ja saunan kuulutus ei muutu.

| Asetus | Arvot | Oletus |
|---|---|---|
| Kuulutus tapahtumittain: kone valmis · pyykit koneessa · laite vaatii huomiota · jääkaappi tai pakastin · vesivuoto · hälytys päättyi · palovaroittimen testi · sauna sammui | päällä / pois | pois |
| Kaiuttimet tapahtumittain | kaikki / valitut huoneet tai kaiuttimet | kaikki |
| Hiljaiset tunnit | alku–loppu tai pois | 22–8 |
| Muistutuksen väli (pyykit) | 15–120 min | 30 min |
| Muistutuksia enintään (pyykit) | 1–5 | 2 |
| Kieli | fi, sv, da, nb, en | fi |

- Hiljaiset tunnit eivät koske palohälytystä, häkää, kaasua eikä vesivuotoa. Muut jäävät yöllä kuuluttamatta, eikä niitä soiteta aamulla jälkikäteen. Ilmoitus puhelimeen tulee kuten nyt.
- Jääkaapin ja pakastimen vika yöllä: ilmoitus puhelimeen ohittaa jo nyt hiljaiset tunnit, kuulutus noudattaa niitä.
- Muistutus loppuu, kun luukku avataan tai uusi ohjelma alkaa. Ilman luukkutietoa muistutetaan kerran asetuksesta riippumatta.
- Paikka: kodin asetus palvelimella ja kopio integraatiossa, kuten `palo_asetukset`. Oletukset ovat palvelimen yörauhan mukaiset (`ilmoitusasetukset.js` `YORAUHA`).
