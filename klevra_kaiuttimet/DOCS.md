# Klevra Kaiuttimet

Liittää Bluetooth-kaiuttimet Home Assistantiin. Jokainen kaiutin näkyy omana soittimenaan Music Assistantissa ja Home Assistantissa.

> **Bluetooth-kaiutin ei ole palovaroitin.** Se voi sammua, mennä lepotilaan tai jäädä kuuluvuuden ulkopuolelle, eikä hälytys silloin kuulu siitä.
> Pidä aina oikeat palovaroittimet käytössä.

## Mitä tarvitset

- Home Assistant OS ja laite, jossa on Bluetooth (esimerkiksi Raspberry Pi 4)
- Music Assistant 2.11 tai uudempi samassa Home Assistantissa. Kuulutukset ja kokeiluääni toimivat ilman sitäkin.
- Bluetooth-kaiutin. Yhtä kaiutinta varten ei tarvitse ostaa mitään.

## Lisää kaiutin

1. Jos kaiutin on ollut käytössä puhelimen tai tabletin kanssa, avaa sen laitteen Bluetooth-asetukset ja valitse **Unohda** tai **Katkaise**.
2. Avaa **Kaiuttimet** Home Assistantin sivupalkista ja valitse **Lisää kaiutin**.
3. Pidä kaiuttimen Bluetooth-painiketta pohjassa, kunnes valo vilkkuu. Valitse **Valo vilkkuu, etsi kaiutin**.
4. Valitse kaiutin listalta. Kaksi samanlaista erottuu tunnisteesta, esimerkiksi `34:56`.
5. Anna nimi ja huone, ja valitse **Liitä kaiutin**.
6. Valitse **Kokeile ääntä** ja tarkista, että ääni tulee oikeasta kaiuttimesta.

Kaiutin ilmestyy Music Assistantiin itsestään noin puolessa minuutissa.

## Jos jokin ei toimi

| Mitä näet | Mitä teet |
|---|---|
| Kaiuttimia ei löytynyt | Kaiutin ei ole paritustilassa tai se on kiinni toisessa laitteessa. Aloita kohdasta 1. |
| Kaiutin on ehkä yhteydessä toiseen laitteeseen | Unohda tai katkaise kaiutin puhelimesta tai tabletista ja yritä uudelleen. |
| Ei tavoitettavissa, hälytys ei kuulu tästä kaiuttimesta | Kytke kaiuttimeen virta. Yhteys palaa itsestään, tai valitse **Yhdistä nyt**. |
| Musiikki odottaa Music Assistantia | Tarkista, että Music Assistant on käynnissä ja versio on vähintään 2.11. |
| Ääni pätkii | Tuo kaiutin lähemmäs. Jos useampi kaiutin soi yhtä aikaa, tarvitaan ehkä USB-Bluetooth-sovitin. |
| Ääni on tunkkainen, metallinen tai ilman bassoa | Avaa **Asetukset** ja **Äänen kunto**. Se kertoo, onko kaiutin puhelutilassa tai onko äänen laatu pudonnut Bluetoothin ruuhkan vuoksi. Kun olet muuttanut jotain, valitse **Aloita mittaus alusta** ja vertaa. Myös yhdistetty, hiljainen kaiutin kuormittaa Bluetoothia. |
| Kaiutin kuuluu muita jäljessä | Avaa kaiuttimen **Asetukset** ja suurenna viivettä. Muutos kuuluu noin sekunnissa. |

Laitteen omalla Bluetoothilla suositus on yksi kaiutin. Toisen voi lisätä ja kokeilla. Lähteet ja sovitinmallit: `docs/RAJAT.md`.

## Jos ääni pätkii

1. Pysäytä musiikki, avaa kaiuttimen **Asetukset** ja valitse **Tarkista ääni**. Testi kestää alle minuutin ja kertoo, mitä kannattaa tehdä.
2. Jos syy on kaiuttimien määrä, katkaise kaiuttimet, joita et käytä, tai kytke laitteeseen USB-Bluetooth-sovitin.
3. Kun toinen sovitin on kiinni, valitse **Siirrä toiselle sovittimelle**. Laita kaiutin paritustilaan vasta, kun näyttö pyytää. Nimi, huone ja asetukset säilyvät. Siirron aikana kaiuttimesta ei kuulu hälytystä.

Tarkka ohje: `docs/TESTI-USB-SOVITIN.md`.

Uusi sovitin näkyy sivulla ilman uudelleenkäynnistystä. Jos sitä ei näy minuutin kuluttua, irrota se ja kytke uudelleen.

Home Assistant voi ehdottaa uutta sovitinta omaan Bluetooth-integraatioonsa. Lisäosa ei tarvitse sitä, joten voit ohittaa ehdotuksen.

## Pidä kaiutin hereillä

Moni kaiutin sammuu itsestään, kun ääntä ei kuulu. Jos kaiutin on aina laturissa, avaa sen **Asetukset** ja valitse **Pidä hereillä laturissa**.

- Kaiutin saa jatkuvasti hyvin hiljaista ääntä, jota ei kuule. Musiikki, kuulutukset ja voimakkuus toimivat kuten ennen.
- Kaikki kaiuttimet eivät pysy hereillä tälläkään. Kokeile: odota tunti ilman musiikkia ja valitse **Kokeile ääntä**.
- Asetus ei toimi, kun kaiutin on mykistetty tai voimakkuus on alle 20 %. Alle 50 %:n voimakkuudella pitoääni on hiljaisempi, ja kaiutin voi silti sammua.
- Usean kaiuttimen pitäminen hereillä kuormittaa Bluetoothia koko ajan, ja ääni voi pätkiä.
- Lisäosa ei näe, onko kaiutin laturissa. Se varoittaa, jos akku laskee, ja pitää pitoäänen tauolla, kun akku on enintään 20 % eikä nouse. Kumpikin toimii vain, kun kaiutin kertoo akkunsa.
- Sammunut kaiutin yhdistyy itsestään, kun kytket siihen virran. Se voi kestää 5 minuuttia. **Yhdistä nyt** nopeuttaa.

## Säädä sointia

Avaa Klevra Home -sovelluksessa kaiuttimen sivu ja valitse **Sointi**. Säätö koskee vain tästä kaiuttimesta kuuluvaa musiikkia. Hälytykset ja Klevran
kuulutukset soivat ilman säätöä. Jos yhteys Klevraan katkeaa 45 sekunniksi, sointi on tauolla ja palaa itsestään.

## Home Assistantin oletusulostulo

Home Assistant valitsee juuri yhdistyneen Bluetooth-kaiuttimen oletusulostuloksi, jolloin muiden lisäosien äänet siirtyisivät siihen. Lisäosa palauttaa
aiemman oletuksen noin sekunnissa. Lisäosan kaiutinta ei siis voi pitää oletusulostulona. Soita siihen sen omalla soittimella.
Jos laitteessa ei ole muuta äänilähtöä, kaiutin jää oletukseksi.

## Asetukset

| Asetus | Merkitys |
|---|---|
| `music_assistant_osoite` | Oletus toimii, kun Music Assistant on samassa Home Assistantissa. |
| `rajapinta_avain` | Klevran integraation avain, vähintään 32 merkkiä. Tyhjänä rajapinta on kiinni ja vain tämä sivu toimii. |

## Oikeudet ja miksi

| Oikeus | Miksi |
|---|---|
| `host_dbus` | Bluetooth-haku, paritus ja yhteys kulkevat Home Assistantin oman Bluetooth-palvelun kautta. |
| `audio` | Ääni soitetaan Home Assistantin äänipalvelun kautta. |
| `host_network` | Music Assistant hyväksyy soittimen itsestään vain laitteen sisäisestä osoitteesta. Lisäosa kuuntelee vain osoitetta `172.30.32.1`, ei kotiverkkoa. |

Lisäosa ei pyydä pääsyä Supervisoriin, Home Assistantin rajapintaan, laitteisiin tai verkkoasetuksiin (`hassio_api`, `homeassistant_api`, `privileged`, `devices`).
Se ei lähetä mitään internetiin.

## Tiedot

Kaiuttimien nimet, osoitteet ja soittimien avaimet ovat lisäosan omassa `/data`-kansiossa ja Home Assistantin varmuuskopiossa.
