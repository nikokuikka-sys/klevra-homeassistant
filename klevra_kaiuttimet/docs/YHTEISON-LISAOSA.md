# Yhteisön lisäosa: miten se toimii, mitä siinä on ollut vikana ja mitä Klevra tekee toisin

Kohde: [trudenboy/sendspin-bt-bridge](https://github.com/trudenboy/sendspin-bt-bridge), MIT, versio 3.5.1 (18.12.2026). Luettu 27.12.2026: `CHANGELOG.md`, lisäosan
`config.yaml`, `Dockerfile` ja alla mainitut issuet. Issue-luettelosta näkyi 25 uusinta 157:stä, joten tämä ei ole täydellinen vikalista.
Keskustelupalstan sivut eivät auenneet työympäristöstä.

Sarake «Klevra» kertoo, miten totesimme asian: **testi** = automaattinen testi ilman Bluetooth-radiota, **rakenne** = seuraa ratkaisusta, **avoin** = ei ratkaistu tai vaatii oikean laitteen.

## Rakenne

- Sama ketju kuin Klevralla: Music Assistant → Sendspin-soitin → PulseAudio → BlueZ → kaiutin. Se todistaa, että ketju toimii Home Assistant OS:ssä.
- Toimii neljässä ympäristössä (HAOS, Docker, LXC, Raspberry Pi OS), ja mukana on Vue-käyttöliittymä, oma Home Assistant -integraatio, MQTT, MCP ja 11 kieltä.
- Versiosta 2.77.0 se keskustelee BlueZin kanssa suoraan; sitä ennen se ajoi `bluetoothctl`-ohjelmaa.
- Oikeudet: `host_network`, `host_dbus`, `audio`, `hassio_api`, `homeassistant_api`, `auth_api`, `NET_ADMIN`, `NET_RAW`, `/dev/bus/usb`, MQTT ja MCP-löytö.

## Mikä siinä on hyvää

Laaja laitekokemus, nopeat korjaukset (moni alla olevista on jo korjattu), 24-bittinen ääni ja levynkannet. Klevrassa näitä kahta viimeistä ei ole.

## Raportoidut viat ja Klevran ratkaisu

| Vika | Tila siellä | Klevra |
|---|---|---|
| Kuulutuksen viimeinen sana leikkautuu ([#616](https://github.com/trudenboy/sendspin-bt-bridge/issues/616)) | korjattu 2.77.1 | Loppu soitetaan, vaikka palvelin lopettaa virran hieman etuajassa. **testi** |
| Tauko hiljentää vasta 5–30 s päästä ([#464](https://github.com/trudenboy/sendspin-bt-bridge/issues/464)) | korjattu | Hiljenee alle sekunnissa. **testi** |
| Kaiuttimen omat napit eivät siirrä Music Assistantin liukua (CHANGELOG 2.76.4) | korjattu | Muutos kulkee molempiin suuntiin. **testi** |
| Paritus kaatuu virheeseen `AuthenticationFailed` ([#471](https://github.com/trudenboy/sendspin-bt-bridge/issues/471)) | korjattu | Oma paritusagentti, joka hyväksyy vain juuri liitettävän kaiuttimen. **testi**, **avoin** eri kaiutinmalleilla |
| Itsestään palannut kaiutin aiheuttaa silmukan, joka syö muistin ([#470](https://github.com/trudenboy/sendspin-bt-bridge/issues/470)) | korjattu | Yksi valvontakierros sekunnissa, yritysten väli harvenee 5 s → 5 min, musiikkijonolla on katto. **testi** |
| Kaiutin palaa, mutta jää mykäksi ([#460](https://github.com/trudenboy/sendspin-bt-bridge/issues/460)) | korjattu | Sama kierros käynnistää soittimen aina, kun ääni on valmis. **testi** |
| Käynnistys vie tietokoneen oletusäänilähdön ([#595](https://github.com/trudenboy/sendspin-bt-bridge/issues/595)) | korjattu | Aiempi oletus palautetaan. **testi** |
| Katkenneen kaiuttimen ääni voi siirtyä toiseen lähtöön ([vianetsintäsivu](https://trudenboy.github.io/sendspin-bt-bridge/troubleshooting/)) | ohje | Virtaa ei saa siirtää, joten kylpyhuoneen ääni ei kuulu eteisestä. **testi** |
| Kaiutin yhdistyy, mutta ääntä ei tarjota ([#631](https://github.com/trudenboy/sendspin-bt-bridge/issues/631), [#414](https://github.com/trudenboy/sendspin-bt-bridge/issues/414)) | #631 avoin | Selvä virhe eikä kaiutin jää listalle toimivana. **testi**; itse vika on BlueZin tai kaiuttimen, joten **avoin** |
| Kaiutin sammuu noin 14–17 min hiljaisuuden jälkeen, pitoääni ei auta ([#636](https://github.com/trudenboy/sendspin-bt-bridge/issues/636)) | avoin | Emme lupaa estää sitä. Tila näyttää heti, ettei hälytys kuulu. **testi** (tila), **avoin** (sammuminen) |
| Sammutettu soundbar käynnistyy itsestään ([#618](https://github.com/trudenboy/sendspin-bt-bridge/issues/618)) | korjattu | Emme lähetä ääntä ilman uutta toistoa, mutta yhteysyritys voi herättää joitakin malleja. **Katkaise** lopettaa yritykset. **avoin** |
| Vapautettu kaiutin väitetään irronneeksi, vaikka se on yhä kiinni ([#630](https://github.com/trudenboy/sendspin-bt-bridge/issues/630)) | korjattu | Tila luetaan aina BlueZista, ei omasta oletuksesta. **rakenne** |
| Kirjautuminen kaatuu, kun Home Assistantin portti on vaihdettu ([#624](https://github.com/trudenboy/sendspin-bt-bridge/issues/624)) | korjattu | Omaa kirjautumista ei ole: sivu näkyy vain Home Assistantin kautta. **rakenne** |
| Asetusten tallennus peruu integraation avaimet (CHANGELOG 2.76.5) | korjattu | Avain on lisäosan asetus, eikä sivu kirjoita asetuksia. **rakenne** |
| Turhat verkko-oikeudet pakollisia ([#607](https://github.com/trudenboy/sendspin-bt-bridge/issues/607)) | korjattu Dockerissa, HA-lisäosassa yhä | Kolme oikeutta: `host_dbus`, `audio`, `host_network`. **testi** |
| Kaksi siltaa sotkee saman kaiuttimen MQTT:ssä ([#637](https://github.com/trudenboy/sendspin-bt-bridge/issues/637)) | avoin | MQTT:tä ei käytetä. **rakenne** |
| Asetuksen muutos palauttaa virheen 404 tai 500 ([#644](https://github.com/trudenboy/sendspin-bt-bridge/issues/644), [#647](https://github.com/trudenboy/sendspin-bt-bridge/issues/647)) | avoin | Nimi, voimakkuus ja viive muuttuvat lennossa samaan soittimeen. **testi** |
| EDIFIER- ja Sony-kaiutin ei liity ([#599](https://github.com/trudenboy/sendspin-bt-bridge/issues/599), [#639](https://github.com/trudenboy/sendspin-bt-bridge/issues/639)) | avoin | Emme tiedä, onko meillä sama vika. **avoin** |

## Mitä Klevrassa on lisäksi

- Palohälytys ja saunan ilmoitukset suoraan kaiuttimeen ilman Music Assistantia, myös mykistettynä.
- Katkennut kaiutin näkyy aina tekstillä «Ei tavoitettavissa, hälytys ei kuulu tästä kaiuttimesta.»
- Virheet kertovat, mitä tehdä. BlueZin koodi on vain lokissa.

## Mitä Klevrassa on vähemmän

- Kokemus oikeista kaiuttimista: ei vielä yhtään. Yhteisön versiota on korjattu kuukausia eri laitteilla.
- 24-bittinen ääni, levynkannet, kaiuttimen toistopainikkeet, muut ympäristöt kuin Home Assistant OS.

Molempia ei kannata ajaa yhtä aikaa: ne yrittäisivät yhdistää samaan kaiuttimeen.
