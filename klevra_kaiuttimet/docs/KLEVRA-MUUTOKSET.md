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
7. **Sauna.** `POST kuulutus?laji=sauna` puheen kanssa, kun kiuas alkaa lämmetä ja kun tavoite saavutetaan. Oma voimakkuus asetuksiin, oletus 45.
8. **Kokeilu.** Paloturvan testi käyttää `POST kaiuttimet/{tunnus}/kokeile`, ei palolajia.
