# Muutokset

## 0.5.1 (29.12.2026)

- **Viiveen säätö kuuluu heti**, noin sekunnissa. Ennen muutos kuroutui hitaasti: 60 millisekunnin säätö vei yli puoli minuuttia, joten korvalla säätäminen ei onnistunut. Sama koskee tahdistuksen «Ota käyttöön» -nappia.
  Muutoksen kohdalla musiikissa on lyhyt häivytetty siirtymä. Kellojen oma ero kurotaan yhä huomaamatta.

## 0.5.0 (28.12.2026)

- **Pidä kaiuttimet päällä laturissa**: yksi valinta koskee kodin kaikkia kaiuttimia, myös myöhemmin lisättyjä. Kaiutin tulkitaan olevan laturissa, kun akku pysyy täynnä tai nousee.
  Pitoääni taukoaa, kun akku laskee 5 prosenttiyksikköä, ja jatkuu, kun se nousee. Kaiutinkohtainen Pidä hereillä säilyy ennallaan.
- Jos samalla Bluetooth-sovittimella soiva musiikki alkaa pätkiä, muiden kaiuttimien pitoääni taukoaa 10 minuutiksi.
- Ilmoitukset saadaan soimaan myös televisiosta ja ohjauspaneelista, kun ne valitaan Klevra Home -sovelluksessa (vaatii Klevran 1.170.0).
- **Musiikki hiljenee pehmeästi** tavallisen kuulutuksen ajaksi: 0,6 sekunnissa ennen puhetta ja takaisin 1,5 sekunnissa sen jälkeen. Musiikki jää kuulumaan taustalle. Palo- ja vesihälytys hiljentävät musiikin heti kuten ennen.
- Jos kaiutin herää hitaasti, musiikkireitti vapautuu aina ennen kuin Klevra kuuluttaa sen kautta. Kuulutus ei jää mykäksi.
- Monta kuulutusta soi peräkkäin yhdellä merkkiäänellä.
- Uusia kuulutuksia: sähkön hinta ja saunan lämpenemisen aika-arviot. Niiden äänitteet tulevat myöhemmin, ja siihen asti ne puhuu kodin puhepalvelu. Jos puhepalvelua ei ole, kuulutus jää pois ja syy näkyy Home Assistantin lokissa.

## 0.4.1 (28.12.2026)

- **Äänen kunto** alkaa alusta, kun kaiuttimen sovitin vaihtuu. Sen voi aloittaa myös napista «Aloita mittaus alusta». Musiikki ja hälytykset eivät katkea.
- Sivu näyttää, mistä hetkestä mittaus alkaa, ja edellisen tuloksen vertailuun: häiriöt ennen ja nyt, sovitin kummallekin. Edellinen tulos häviää, kun lisäosa käynnistyy uudelleen.
- Häiriöt kerrotaan osuutena soittoajasta.
- Yksi tärkein neuvo ensin, muut kohdassa **Lisätietoja**. USB-sovittimella neuvo puhuu sovittimesta eikä Home Assistant -laitteesta.
- Jos toinen saman sovittimen kaiutin takkuaa selvästi enemmän, se kerrotaan. Jos toisella sovittimella on tilaa, neuvo ehdottaa siirtoa sinne.
- **Mittarin virhe korjattu:** ehjä ääni saattoi näkyä takkuiluna joka sekunti, kun musiikki oli alkanut huonolla hetkellä. Nyt takkuiluksi lasketaan se, että lähetys juuttuu tai ääntä jää pois.
  Jos lähetys on pitkään myöhässä mutta ääntä ei jää pois, se kerrotaan erikseen.
- Äänen laadun putoamista ei kodeissa mitattu lainkaan. Nyt se mitataan.
- USB-sovittimen signaalilukua ei enää tulkita heikoksi signaaliksi, koska luvun asteikkoa ei tunneta.

## 0.4.0 (28.12.2026)

- Uusi **Sointi**: jokaisen kaiuttimen bassoa, keskiääniä ja diskanttia voi säätää erikseen Klevra Home -sovelluksesta. Muut kaiuttimet eivät muutu.
- Kun jotain aluetta nostetaan, musiikin tasoa lasketaan saman verran, jotta ääni ei säröydy.
- Hälytykset, kuulutukset ja pitoääni soivat ilman säätöä. Palo- ja vesihälytyksen aikana sointi on kokonaan pois, samoin kun yhteys Klevraan on ollut poikki 45 sekuntia.
- Säädöt eivät voi yhdessä vaimentaa puheen ja hälytysten aluetta yli 6 desibeliä. Säädin pysähtyy silloin viimeiseen sallittuun arvoon, ja sovellus kertoo syyn.
- Tasainen sointi ei muuta ääntä eikä kuormita laitetta.
- **Tavalliset kuulutukset kuuluvat selvemmin**: saunan, kodinkoneiden ja muiden kuulutusten taso on päivällä 70 % (ennen 40–45 %). Kello 22–07 taso on entinen. Kuulutus ei ole hiljaisempi kuin kaiuttimessa soiva musiikki, ja musiikin taso palautuu kuulutuksen jälkeen. Palo- ja vesihälytys ennallaan.
- Jos kaiuttimen voimakkuuden palautus kuulutuksen jälkeen ei onnistu heti, sitä yritetään sekunnin välein ja musiikki pysyy hiljaisella. Kuulutuksen taso ei enää voi jäädä kaiuttimen omaksi tasoksi.
- Jos kodin laite ei ehdi laskea sointia, se kytkeytyy pois ja sovellus kertoo sen. Musiikki ei katkea.

## 0.3.2 (28.12.2026)

- Korjattu **Siirrä toiselle sovittimelle**: yhdistetty kaiutin ei yleensä näy haussa, joten siirto saattoi päättyä tekstiin «Kaiutinta ei löytynyt uudella sovittimella». Nyt nykyinen yhteys katkaistaan ennen hakua.
- Lisäosa kertoo, milloin Bluetooth-painiketta painetaan. Haku kestää enintään 90 sekuntia, ja jäljellä oleva aika näkyy.
- Kaiutin ei pääse palaamaan entiselle sovittimelle kesken siirron. Jos siirto ei onnistu, perutaan tai lisäosa sammuu sen aikana, kaiutin yhdistyy takaisin entiselle itsestään.
- Palo- ja vesihälytys keskeyttävät siirron haun, ja hälytys soi heti, kun kaiutin on yhdistynyt takaisin. Siirtoa ei voi aloittaa hälytyksen aikana.
- Kaiuttimen asetuksissa lukee, kummalla sovittimella se on: **USB-sovitin** vai **Laitteen oma Bluetooth**.
- Uusi kaiutin liitetään itsestään USB-sovittimeen, kun siinä on tilaa, ja muuten laitteen omaan Bluetoothiin. Tulos kertoo, kummalle se liitettiin.

## 0.3.1 (28.12.2026)

- Palohälytys soi enintään 10,5 minuuttia, vaikka Home Assistant ei vastaa. Aiemmin raja oli noin 90 sekuntia, ja kaiuttimet saattoivat hiljentyä Home Assistantin käynnistyessä uudelleen. Kuittaus katkaisee äänen edelleen heti.

## 0.3.0 (27.12.2026)

- Valmiit kuulutukset äänitiedostoina: palohälytys, sauna, kodinkoneet ja muut. Kun tiedosto on olemassa, kuulutus alkaa heti ilman puhepalvelua.
- Palo-, häkä-, kaasu- ja vesivuotohälytys soi suomeksi, ruotsiksi ja englanniksi peräkkäin ja toistuu, kunnes hälytys kuitataan. Kuittaus katkaisee sen heti.
- Vesivuodolla on oma merkkiäänensä ja voimakkuutensa (80 %). Palohälytys keskeyttää sen. Merkkiäänet ovat uudet: pehmeät ja puhetta hiljaisemmat. Palohälytyksessä on evakuointimerkin rytmi.
- Hälytys toistuu kuittaukseen myös ilman äänitettä ja nettiä: ensin lisäosan oma kova merkkiääni, sitten kodin puhepalvelun puhe, kun se on valmis.
  Jos Home Assistant lakkaa vastaamasta, ääni loppuu aikarajaan.
- Jos kaksi palohälytystä on päällä ja toinen kuitataan, jatkuvan hälytyksen ääni kuuluu heti. Vesivuodon kuulutus jatkuu heti palohälytyksen kuittauksen jälkeen. Hetkellinen kaiutinvirhe ei lopeta toistuvaa hälytystä.
- Kaikkien äänitteiden ei tarvitse olla mukana. Puuttuvat puhutaan kodin puhepalvelulla.
- Kuulutukset voi kuunnella yhdestä tai kaikista kaiuttimista. Hälytyksen kuuntelu alkaa aina kuulutuksella «Tämä on kuulutusten koekäyttö».
- Korjattu: kaiuttimen rivillä saattoi lukea yhtä aikaa «Yhdistetty» ja «Kaiutin ei vastaa».

## 0.2.2 (27.12.2026)

- Uusi **Tarkista ääni**: kaiutin soittaa testiääntä ensin yksin ja sitten niin, että muut saman Bluetooth-sovittimen kaiuttimet ovat mukana. Tulos kertoo, onko syy paikassa vai kaiuttimien määrässä.
- Uusi **Siirrä toiselle sovittimelle**, kun laitteessa on kaksi Bluetooth-sovitinta. Nimi, huone ja asetukset säilyvät.
- Palohälytys ei odota toisen kaiuttimen musiikkikanavan avausta.

## 0.2.1 (27.12.2026)

- Puhelutilaan jäänyt kaiutin pääsee varmemmin takaisin musiikkitilaan: lisäosa avaa puuttuvan musiikkikanavan itse.
- «Äänen kunto» kertoo, jos äänen laatu on pudonnut, koska Bluetooth ei ehdi lähettää, ja kuinka hyvä signaali on.
- Rajapinnassa uudet kentät `yhteys` ja `bluetooth`.
- Pidä hereillä menee tauolle, kun akku on enintään 20 % eikä nouse, jotta kaiutin ei tyhjene.
- Tekstit kertovat, että pitoääni on hiljaisempi alle 50 %:n voimakkuudella ja ettei se pidä kaikkia kaiuttimia hereillä.

## 0.2.0 (27.12.2026)

- Uusi asetus **Pidä hereillä laturissa** jokaiselle kaiuttimelle. Kaiutin saa jatkuvasti hyvin hiljaista ääntä, jota ei kuule, jotta sen oma
  virransäästö ei sammuttaisi sitä. Oletuksena pois. Kaikki kaiuttimet eivät pysy hereillä tälläkään.
- Varoitus, jos kaiuttimen akku laskee, vaikka se pidetään hereillä.
- Korjaus: palohälytyksen voimakkuus ei käy enää käyttäjän tasolla, kun kaiutin alkaa soida myöhässä.
- Pitoääni väistää, kun kaiutin on puhelutilassa, jotta vaihto musiikkitilaan onnistuu.

## 0.1.5 (27.12.2026)

- Uusi: kaiuttimen asetuksissa «Äänen kunto». Se kertoo selkokielellä, mitä musiikin aikana mitattiin: takkuiliko Bluetooth, ehtikö laite syöttää ääntä
  ja tuliko musiikki ajoissa. Tiedot voi kopioida, eikä niissä ole kaiuttimen nimeä, huonetta eikä osoitetta.
- Mittaus näkee nyt myös Bluetooth-yhteyden takkuilun. Aiemmat luvut näyttivät hyvää, vaikka ääntä katosi matkalla.
- Korjattu: tahdistus saattoi napsahtaa hiljaa muutaman kerran minuutissa, kun toiston nopeus palasi tavalliseksi.
- Kun musiikki soi, puuttuvaan toiseen kaiuttimeen yritetään yhdistää kolme kertaa tavalliseen tahtiin ja sen jälkeen viiden minuutin välein,
  koska yritys voi katkoa musiikkia. Sivu kertoo odotuksen, «Yhdistä nyt» ei odota, ja palohälytys yhdistää aina heti.
- «Äänen kunto» kertoo, jos jokin muu ohjelma, yleensä Home Assistantin oma Bluetooth-integraatio, hakee laitteita samalla radiolla koko ajan,
  ja mitä voi kokeilla. Lisäosa ei muuta Home Assistantin asetuksia.
- Korjattu: heti alussa peruttu kaiuttimen haku saattoi jäädä käyntiin ja häiritä musiikkia. Lopetus odottaa nyt, että haku on ehtinyt alkaa.
- Kaiuttimen haku kertoo, että musiikki voi pätkiä haun aikana.

## 0.1.4 (27.12.2026)

- Korjattu: musiikki rutisi. Lisäosa tahdisti ääntä poistamalla ja lisäämällä yksittäisiä näytteitä jopa 50 kertaa sekunnissa, ja se kuului rutinana.
  Nyt tahti pidetään muuttamalla toiston nopeutta huomaamattomasti, enintään 0,2 prosenttia.
- Musiikin puskuri on pidempi, joten Bluetooth-yhteyden pieni takkuilu ei enää katkaise ääntä.
- Kaksi kaiutinta pysyy tarkemmin samassa tahdissa.
- Musiikki vaimenee kuulutuksen ja palohälytyksen alta yhtä nopeasti kuin ennenkin.
- Kaiutin, jossa on mikrofoni, vaihdetaan musiikkitilaan myös silloin, kun se on jäänyt puhelutilaan. Aiemmin se näkyi yhdistettynä, vaikka musiikki ei kuulunut.
- Jos musiikkia ei voida soittaa, kaiuttimen kohdalla lukee siitä ilmoitus ja syy näkyy lokissa.
- Kaiuttimen tilassa ja lokissa näkyy, miten toisto sujuu: hypyt, puskurin tyhjenemiset ja viiveen vaihtelu.

Raspberry Pi 4:n oma Bluetooth ei välttämättä jaksa kahta kaiutinta yhtä aikaa. Jos yksi kaiutin soi puhtaasti ja kaksi pätkii, syy on radiossa,
ja kaksi kaiutinta tarvitsee USB-Bluetooth-sovittimen.

## 0.1.3 (27.12.2026)

- Korjattu: kaiuttimen liittäminen päättyi virheeseen «Kaiutin on ehkä yhteydessä toiseen laitteeseen», vaikka kaiutin hyväksyi liittämisen. Ääniyhteys avataan nyt aina parituksen jälkeen.
- Jos kaiutin katkaisee yhteyden heti liittämisen jälkeen, lisäosa yrittää uudelleen itse.

## 0.1.2 (27.12.2026)

- Klevra Home saa yhteyden kaiuttimiin heti asennuksen jälkeen. Aiemmin asennus päättyi tekstiin «asennettiin, mutta se ei vastaa».
- Sama korjaus koskee kaiuttimen liittämistä Music Assistantiin.

## 0.1.1 (27.12.2026)

- Jos palohälytys ei ala soida kaiuttimesta suoraan, Music Assistant saa kaiuttimen heti käyttöönsä. Klevran varalla oleva kuulutus kuuluu silloin,
  eikä jää mykäksi.
- Sama koskee kuulutusta, jonka Klevra lähettää Music Assistantin kautta kahden palokuulutuksen välissä.

## 0.1.0 (27.12.2026)

Ensimmäinen kokeiluversio.

- Bluetooth-kaiuttimen haku, liittäminen ja nimeäminen selaimessa tai puhelimessa.
- Jokainen kaiutin näkyy Music Assistantissa ja Home Assistantissa omana soittimenaan.
- Voimakkuus, mykistys, viive, akku ja kokeiluääni.
- Palohälytys, saunan ilmoitukset ja muut kuulutukset suoraan kaiuttimiin, myös mykistettynä ja musiikin aikana.
- Katkennut kaiutin näkyy aina ja yhdistyy itsestään uudelleen.
