# Klevra Home etäyhteys

Tämä lisäosa avaa Home Assistantiin etäyhteyden Cloudflaren tunnelilla. Kotiverkkoon ei avata portteja.

Klevra Home asentaa, asettaa ja käynnistää lisäosan itse, kun otat etäyhteyden käyttöön sovelluksessa
(Lisää → Etäyhteys). Osoite on muotoa `https://<tunnus>-koti.owella.io`. Laita se Home Assistant -sovelluksen
kohtaan «Ulkoinen URL» ja kirjaudu Home Assistantin omilla tunnuksilla.

Suositus: ota Home Assistantin profiilista käyttöön kaksivaiheinen tunnistus. Viiden väärän kirjautumisen
jälkeen Home Assistant estää yrittäjän osoitteen.

Etäyhteyden saa pois sovelluksesta, jolloin tunneli puretaan heti.
