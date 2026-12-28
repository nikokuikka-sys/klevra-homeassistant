# Testi: USB-Bluetooth-sovitin kaiuttimille

Kesto noin 30 minuuttia. Tarvitset TP-Link UB500 -sovittimen (ei Plus-mallia) ja lyhyen USB-jatkojohdon. Lisäosan version on oltava vähintään 0.2.2.

Siirron aikana siirrettävästä kaiuttimesta ei kuulu palohälytystä. Tee testi, kun olet kotona.

## 1. Mittaa ennen

1. Pysäytä musiikki.
2. Avaa Home Assistantissa **Kaiuttimet**.
3. Avaa kaiuttimen **Asetukset** ja valitse **Tarkista ääni** ja **Aloita**. Odota alle minuutti.
4. Valitse **Kopioi tulos** ja liitä teksti muistiinpanoon. Kirjoita viereen, mikä kaiutin se oli: tekstissä ei ole nimeä.
5. Tee sama muille kaiuttimille.

## 2. Kytke sovitin

1. Kytke jatkojohto Raspberry Pi 4:n **mustaan** USB-porttiin (USB 2.0). Sininen portti (USB 3.0) voi häiritä Bluetoothia.
2. Kytke sovitin jatkojohdon päähän ja vie se kauemmas laitteesta. Älä käynnistä laitetta uudelleen.
3. Odota minuutti. Kaiuttimen asetuksiin tulee nappi **Siirrä toiselle sovittimelle**.
4. Jos nappia ei tule, irrota sovitin ja kytke se uudelleen. Jos sitä ei vieläkään näy, lopeta testi tähän ja kerro siitä.
5. Jos Home Assistant ehdottaa uutta Bluetooth-sovitinta, valitse **Ohita**.

## 3. Siirrä kaiuttimet yksi kerrallaan

Aloita kaiuttimesta, josta kuuntelet musiikkia eniten.

1. Tuo kaiutin samaan huoneeseen sovittimen kanssa.
2. Avaa kaiuttimen **Asetukset** ja valitse **Siirrä toiselle sovittimelle**.
3. Valitse **Siirrä kaiutin**. Lisäosa katkaisee ensin nykyisen yhteyden.
4. Kun näyttö pyytää, pidä kaiuttimen Bluetooth-painiketta pohjassa, kunnes valo vilkkuu. Odota tekstiä **Kaiutin on siirretty**.
5. Valitse **Valmis** ja sitten **Kokeile ääntä**.
6. Siirrä seuraava kaiutin. Uusi sovitin sopii enintään kolmelle.

Jos siirto ei onnistu, kaiutin palaa entiselle sovittimelle itsestään. Yritä kerran uudelleen.

## 4. Mittaa jälkeen

1. Vie kaiuttimet omille paikoilleen.
2. Tee **Tarkista ääni** ja **Kopioi tulos** jokaiselle, kuten kohdassa 1.
3. Soita samaa kappaletta 5 minuuttia. Kirjoita ylös, pätkiikö se.
4. Avaa soittaneen kaiuttimen **Äänen kunto** ja valitse **Kopioi tiedot**.
5. Lähetä kaikki kopioidut tekstit.

## Mitä tulos kertoo

| Ennen | Jälkeen | Tulkinta |
|---|---|---|
| Pätkii | Ehjä | Pi:n oma Bluetooth ei riittänyt. Jätä kaiuttimet uudelle sovittimelle. |
| Pätkii | Pätkii vain yhdessä muiden kanssa | Uudellakin sovittimella on liikaa kaiuttimia. Siirrä yksi takaisin samalla napilla. |
| Pätkii | Pätkii myös yksin | Syy on paikassa tai häiriössä, ei sovittimessa. Kokeile kaiutinta lähempänä. |
| Ehjä | Ehjä, mutta musiikki kuulostaa huonolta | Bluetooth ei ole syy. Soita sama kappale puhelimesta samaan kaiuttimeen. |
