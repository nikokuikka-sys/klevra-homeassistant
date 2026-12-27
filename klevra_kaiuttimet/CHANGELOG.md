# Muutokset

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
