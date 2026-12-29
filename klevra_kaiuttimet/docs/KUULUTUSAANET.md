# Valmiit kuulutusäänet

Niko 27.12.2026: kuulutukset valmiiksi viidellä kielellä ElevenLabsin äänillä. Valmis tiedosto soi ilman puhepalvelua. Jos sitä ei ole,
käytetään puhetta kuten ennen, ja jos sekään ei onnistu, lisäosan omaa merkkiääntä.

| Tiedosto | Mitä |
|---|---|
| `aanet/kuulutukset.json` | luettelo: avain, laji (palo, sauna, vesi, muu), tekstit, tiedostonimet, tekstin tiiviste, huoneet |
| `aanet/<kieli>/<avain>.ogg` | ääni: Ogg Vorbis, 44,1 kHz mono, laatu 6 (noin 10 kt/s). Kaikki kielet arviolta 6 Mt |
| `aanet/tehdyt.json` | mistä tekstistä ja äänestä tiedosto tehtiin (vain tiivisteitä) |
| `tyokalut/tee_aanet.py` | tekijätyökalu |
| `kaiuttimet/kuulutusaanet.py`, `kaiuttimet/purku.py` | haku ja pakatun äänen luku. Vain lisäosassa: integraatio lähettää avaimen, ei ääntä |

Luettelon `tila`: `kaytossa` = kuulutetaan jo nyt · `tapahtuma` = tapahtuma on olemassa, mutta siitä tulee vain ilmoitus puhelimeen (tai ei mitään) ·
`ehdotus` = tapahtumaa ei vielä ole.

**Tila 27.12.2026: äänitiedostoja ei ole vielä tehty.** Kaikki muu on kytketty. Kun tiedostot tulevat levykuvaan, ne otetaan käyttöön itsestään.

## Miksi 44,1 kHz ja Ogg Vorbis

- 16 kHz:n tiedostossa kaikki yli 8 kHz puuttuu, ja s-äänet kuulostavat musiikkikaiuttimesta puhelimelta. 44,1 kHz riittää koko kuuloalueelle.
- WAV veisi 88 kt sekunnissa: noin 50 Mt repossa ja levykuvassa. FLAC olisi noin puolet siitä. Vorbis laadulla 6 on noin 10 kt sekunnissa, eikä puheessa kuule eroa.
- Lisäosa lukee sen libsndfilella, johon PulseAudion asiakaskirjasto on linkitetty. Uutta pakettia ei tule kuvaan eikä Dockerfileen, joten kuvan rakentaminen ei voi kaatua siihen.
  Jos kirjasto tai sen Ogg-tuki puuttuu, kuulutus puhutaan, luettelossa `valmis` on `false` ja lokissa on yksi varoitus.
- Muut soittimet eivät saa näitä tiedostoja, joten muodon tarvitsee sopia vain lisäosalle.

## Äänet palvelimelta (tavallinen tapa)

Laskuhelposti tekee äänet ElevenLabsilla (sen repo: `doc/KUULUTUSAANET-PALVELIN.md`). Kun Niko on valinnut äänen ja luettelossa on `"vaihe": 2`:

1. `tee_aanet.py --palvelimelta <laskuhelposti>/src/data/kuulutusaanet.json` hakee mp3:t osoitteesta `laskuposti.com/aanet/kuulutus/<tiiviste>.mp3`, tasaa äänekkyyden ja tekee Ogg-tiedostot ja `tehdyt.json`:n.
   Avainta ei tarvita, eikä haku maksa. Keskeytynyt haku jatkuu, ja vain muuttuneet haetaan.
2. `tee_aanet.py --tarkista`, sitten tiedostot repoon.
3. Kaikkien äänten ei tarvitse olla valmiina. Puuttuvat luetellaan, mutta ne eivät ole virhe: lisäosa puhuu ne kodin puhepalvelulla, kunnes tiedosto tulee.

🔴 Tekstien on oltava samat kummassakin luettelossa. Työkalu vertaa ne ennen hakua, ja kummankin repon testissä on sama tiiviste (`tekstien_tiiviste`): muuta teksti ja tiiviste kumpaankin samalla kertaa.

## Äänten tekeminen itse (varatapa, maksullinen)

1. Avain ympäristömuuttujaan `ELEVENLABS_API_KEY` (oikeudet: Text to Speech, Models, Voices). Ilman muuttujaa lähtee paikkamerkki, jonka välityspalvelin vaihtaa.
2. `tee_aanet.py --listaa-mallit` ja `--listaa-aanet`. Mallin on tuettava kaikkia viittä kieltä, tai norjalle valitaan oma malli. ElevenLabsin mallisivun mukaan
   Multilingual v2 ei tue norjaa. Työkalu tarkistaa tuen palvelusta ja pysähtyy ennen maksullista pyyntöä.
3. Näytteet: `tee_aanet.py --nayte fi --aanet A,B,C --mallit X,Y` (`--lause sauna_lammin` vaihtaa lauseen). Tiedostot tulevat kansioon `tyokalut/naytteet/`, joka ei mene repoon.
4. Valinta tiedostoon `tyokalut/aanet_asetukset.json` (malli: `aanet_asetukset.esimerkki.json`), ei repoon.
5. Palvelun ääni pyydetään muodossa `mp3_44100_128`, joka toimii kaikissa tilauksissa. Pro-tilauksessa `--haku pcm_44100` on häviötön.
6. `--kuiva` (merkit ja hinta-arvio), sitten ajo ilman valitsinta. Keskeytynyt ajo jatkuu samasta kohdasta. Lopuksi `--tarkista`.

Tekstin muutos: muokkaa luetteloa → `--tiivisteet` → aja työkalu. Vain muuttuneet tehdään.

## Haku

```python
aani("palo_savu", "fi", ["Keittiö"])   # ääni tai None → puhepalvelu
luettelo_ulos("fi")                     # rivit sovelluksen Kuulutukset-sivulle
kokeilun_osat("palo_savu")              # ["koekaytto", "palo_savu", "testi_loppu"]
```

- Huoneen pätkä on oma lauseensa («Hälytys tulee keittiöstä.») hälytyksen jälkeen, joten sama pätkä sopii kaikkiin hälytyksiin, ja taivutus on oikein joka kielellä.
- Oma huonenimi («Makuuhuone 2») tai yli kolme huonetta → yleinen kuulutus ilman huonetta. Nimeä ei arvata.
- `palo_testi` on kooste: testin alku, palohälytys, huone, testin loppu.
- Funktiot lukevat levyä: kutsu säikeestä. Ne eivät nosta virhettä puuttuvasta tai rikkinäisestä tiedostosta.

## Kytkentä

Integraatio lähettää lisäosalle **avaimen**, ja lisäosa soittaa oman tiedostonsa. Ääntä ei kopioida Home Assistantiin, joten hälytys ei odota siirtoa eikä puheen tekoa.

| Kuulutus | Miten | Jos tiedosto puuttuu |
|---|---|---|
| Palohälytys | `paloturva.py` lähettää avaimen ja huoneet ensimmäisen hälytysäänen mukana | hälytysääni soi heti ja puhe perään kuten ennen (`valmis: false`) |
| Palohälytyksen testi | `palo_testi` ja huone | puhe kuten ennen |
| Sauna | kodin automaatio puhuu edelleen tekstin. Jos teksti on täsmälleen luettelossa, soi valmis ääni | puhe kuten ennen |
| Kuuntelu (Kuulutukset-sivu) | `POST …/kokeile` ja `aani` | puhe, ja vastaus kertoo sen |
| Valinnaiset tapahtumat (oletus pois) | `asetukset.tapahtumat` integraatiossa | puhe |

- **Kriittiset** (laji `palo` ja `vesi`): merkkiääni, palossa `evac`, sitten fi, sv ja en huoneineen yhtenä äänenä (`kuulutusaanet.sarja`), toistuu kuittaukseen asti.
  Suomen puuttuessa puhutaan, muun kielen puuttuessa soivat loput. Merkkiäänet lasketaan koodissa (`kuulutus._merkki`), samat kuin laskuhelpostin `tyokalut/evakuointiaani.mjs`.
- **Rauhalliset** (`halytys_kuitattu`, `halytys_ohi`, `koekaytto`): gongi ja fi, sv, en kerran. `koekaytto` soi ennen hälytyksen kuuntelua ja palohälytyksen testiä.
- `hissi` on luettelossa, mutta sitä ei soiteta: Klevra ei tiedä, missä kodeissa on hissi.
- 🔴 Automaatio kuuluttaa edelleen tekstin. Pelkkä tiedosto ei kertoisi saunasta, eikä kuulutus laajenisi muihin kaiuttimiin.
- «Sauna on lämmin, 72 astetta» ei ole luettelossa, joten se puhutaan.
- Muut Home Assistantin soittimet ja ohjauspaneelit käyttävät edelleen puhepalvelua.
- Tavallisten kuulutusten kieli on kodin asetus `kuulutuskieli` (integraatio 1.170.0, `kaiuttimet_asetukset`; fi, sv, da, nb, en, oletus fi). Sovelluksessa ei ole vielä valintaa. Home Assistantin omaa kieltä ei käytetä. Kriittiset hälytykset soivat aina suomeksi, ruotsiksi ja englanniksi. Kodin oman automaation saunalause toistetaan suomeksi.

## Kodinkoneiden kuulutukset

Tapahtumat ovat laskuhelposti-palvelimella (`src/services`). Taulukon «Ei ole» -rivejä ei ole tehty.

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

**Matka kotiin:** palvelin lähettää saman `kaiutin_kokeile`-tehtävän, jossa on `tapahtuma: true`. Integraatio soittaa vain, jos avain on kodin asetuksessa `tapahtumat`, eikä
koskaan palohälytystä. Hiljaiset tunnit tarkistetaan kotona juuri ennen soittoa. Jos koti ei ole yhteydessä, kuulutusta ei jonoteta: vanhaa ei kuuluteta katkon jälkeen.

### Asetukset

Kaikki uudet kuulutukset ovat **pois**, kunnes käyttäjä valitsee ne. Nykyinen palohälytyksen ja saunan kuulutus ei muutu.

Tehty: tapahtumien valinta (`tapahtumat`) ja yhteiset hiljaiset tunnit. Muut rivit ovat ehdotuksia.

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
