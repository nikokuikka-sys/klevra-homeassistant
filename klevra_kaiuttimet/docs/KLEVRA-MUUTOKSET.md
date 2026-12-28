# Mitä Klevran integraatioon pitää muuttaa

Integraatiota (`custom_components/klevra`) ei ole muutettu tässä työssä. Rivinumerot ovat versiosta 1.160.4.

## Miksi

`paloturva.py` kuuluttaa nyt `volume_set`- ja `tts.speak`-kutsuilla. Lisäosan soittimet ovat sille kelvollisia kohteita, kun Music Assistantin
integraatio on käytössä: `media_player`, jossa on `volume_set`, `volume_mute` ja kuulutustoisto. Kuitenkin:

| Nykyinen toiminta | Seuraus |
|---|---|
| `paloturvasaannot.py` `valitse_kaiuttimet`: `unavailable`- ja `unknown`-kaiuttimet jäävät pois | katkennut kaiutin putoaa hälytyksestä hiljaa |
| `paloturva.py` `_kuuluta`: `volume_set` ja `tts.speak` lähtevät erillisinä tehtävinä | puhe voi alkaa ennen kuin taso on noussut |
| Mykistystä ei avata itse | Music Assistant avaa sen kuulutuksen ajaksi, muut soittimet eivät |
| Music Assistant rajaa kuulutuksen voimakkuuden, oletuksena enintään 75 % (`announcements.py`, `get_announcement_volume`); raja koskee myös pyydettyä tasoa | palokuulutus ei soi täysillä |
| Kuulutus tarvitsee Music Assistantin ja puhepalvelun | jos kumpi tahansa on alhaalla, hälytystä ei kuulu |
| Saunan kuulutusta («sauna lämpenee», «sauna on lämmin») ei löytynyt integraatiosta | se pitää lisätä |

## Muutokset

1. **Avain ja löytäminen.** Arvo `rajapinta_avain` (vähintään 32 merkkiä), aseta se Supervisorin kautta ja käynnistä lisäosa uudelleen, samoin kuin
   etäyhteyden token. Kutsu `http://172.30.32.1:8747/api/v1/…`.
2. **Palohälytys.** Tee puhe WAV-tiedostoksi ja lähetä `POST kuulutus?laji=palo`. Jos puhetta ei saada parissa sekunnissa, lähetä
   `{"laji": "palo"}` heti ilman ääntä. Toista asetuksen `kuulutus_vali_s` välein ja lähetä se
   kentässä `vali_s`, jotta musiikki ei palaa kuulutusten välissä. Anna jokaiselle hälytykselle oma `halytys`-tunnus ja lähetä kuittauksessa ja
   hälytyksen päättyessä `POST palo/ohi` samalla tunnuksella.
3. **Ei kahta kertaa.** Jätä lisäosan soittimet pois tavallisesta kuulutuksesta. Tunnista ne laiterekisteristä: `manufacturer` = `soitin.valmistaja` ja
   `model` = `soitin.malli`. Nimi tai `unique_id` ei kelpaa (RAJAPINTA.md).
4. **Varatie.** Jos lisäosa ei vastaa 5 sekunnissa, käytä soittimiin vanhaa tapaa. Sama niille kaiuttimille, joiden `kuuluu` on `false` syystä `aani_ei_valmis`. Silloin kaksi ääntä on parempi kuin ei yhtään.
5. **Ei hiljaista pudotusta.** Palauta `palo_tila`-vastauksessa jokaiselle kaiuttimelle `kuuluu` ja `selite`, myös `unavailable`-soittimille, ja näytä
   sovelluksessa «Ei tavoitettavissa, hälytys ei kuulu tästä kaiuttimesta.»
6. **Muut kaiuttimet:** odota `volume_set` valmiiksi (enintään 2 s) ennen puhetta ja avaa mykistys.
7. **Sauna.** `POST kuulutus?laji=sauna` puheen kanssa, kun kiuas alkaa lämmetä ja kun tavoite saavutetaan. Oma voimakkuus asetuksiin, oletus 70 ja kello 22–07 45.
8. **Kokeilu.** Paloturvan testi käyttää `POST kaiuttimet/{tunnus}/kokeile`, ei palolajia.

## Pidä hereillä (lisäosa 0.2.0)

Lisäosa on valmis. Ketjun muut osat pudottavat uudet kentät pois, kunnes nämä on tehty:

1. **Integraatio** (`custom_components/klevra/kaiuttimet.py`): kaiuttimen siivoukseen `pida_hereilla` ja `hereilla: {tila, selite, huomautus, varoitus: {koodi, viesti, ohje} | null}`.
   Jätä kentät pois, jos lisäosa ei anna niitä. `aseta`-metodin kenttiin `pida_hereilla` (vain `true` tai `false`), ja `const.py`:n kuvaukseen
   `kaiutin_aseta {tunnus, nimi?, huone?, viive_ms?, pida_hereilla?}`.
2. **Palvelin** (laskuhelposti `src/services/kaiuttimet.js`): samat kentät kaiuttimen siivoukseen. `PATCH /api/koti/kaiuttimet/{tunnus}` hyväksyy totuusarvon `pida_hereilla`,
   sama oikeus kuin viiveellä (omistaja ja Hallinnoija). Uusi integraation versio porttiin: vanha integraatio ohittaa kentän hiljaa. Kuvaus `doc/KAIUTTIMET-RAJAPINTA.md`.
3. **iOS** (`KaiuttimetMalli.swift`): `pida_hereilla: Bool?` ja `hereilla: {tila, selite, huomautus, varoitus}?`, sekä `Muutos.pida_hereilla: Bool?`. Kaiuttimen asetuksiin kytkin **Pidä hereillä laturissa**
   vain, kun `pida_hereilla` ei ole `nil`. Kytkimen alla `hereilla.selite` ja `hereilla.huomautus` (myös kun kytkin on pois), ja kaiuttimen kohdalla `hereilla.varoitus`. Kun `akku` on `nil`:
   «Kaiutin ei kerro akkuaan, joten Klevra ei voi varoittaa sen tyhjenemisestä.» Kuvakkeen ⓘ teksti: sama kuin lisäosan sivulla (`sivu/index.html`, `hereilla`).

## Yhteyden laatu (lisäosa 0.2.1)

1. **Integraatio**: kaiuttimen siivoukseen `yhteys` ja `bluetooth` (kentät `RAJAPINTA.md`:ssä). Vain nimetyt kentät ja vain luvut, totuusarvot ja tunnetut tekstit. Niissä ei ole osoitetta, nimeä eikä huonetta.
   Jätä pois, jos lisäosa ei anna niitä.
2. **Palvelin**: samat kentät kaiuttimen siivoukseen.
3. **iOS**: kaiuttimen kohdalla `yhteys.selite`, kun `yhteys.taso` on `heikko` tai `huono`. `bluetooth` on vianetsintään, ei asukkaalle.

## Tarkista ääni ja siirto (lisäosa 0.2.2)

1. **Integraatio ja palvelin**: `siirra` on valmis (Klevra 1.168.5). Välitä vielä `tarkista` sekä sen tehtävän tila ja `tulos.tarkistus`.
2. **iOS**: **Tarkista ääni** kaiuttimen asetuksiin. Näytä `selite` ja `teko`. **Siirrä toiselle sovittimelle** vain, kun `sovittimet`-listassa on useampi kuin yksi.

## Laturivalinta ja kuulutukset muista laitteista (lisäosa 0.5.0, Klevra 1.170.0)

1. **Integraatio**: valmis. `kaiuttimet_asetukset` vie kentän `hereilla_laturissa` lisäosan osoitteeseen `POST asetukset {pida_laturissa}`. Kuulutukset televisiosta ja paneelista soittaa `kuulutussoittimet.py`,
   ja äänen se hakee osoitteesta `GET aanet/aani?avaimet=…`. Lisäosa ei anna hälytysääniä tätä kautta.
2. **Palvelin**: laturivalinnan totuus on palvelimella (`src/services/kaiutinasetukset.js`), koska myös ohjauspaneeli lukee sen. Koti saa saman arvon.
