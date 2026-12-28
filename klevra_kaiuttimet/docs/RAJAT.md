# Rajat ja lähteet

Tarkistettu 27.12.2026. Merkintä **[todettu]** = nähty lähteessä tai ajettu testissä, **[kerrottu]** = käyttäjien tai toisen projektin havainto,
**[mitattava]** = selviää vasta oikealla laitteella.

## Montako kaiutinta yhdellä sovittimella

| Sovitin | Suositus tässä lisäosassa | Miksi |
|---|---|---|
| Raspberry Pi 4:n oma (CYW43455) | 1 | [kerrottu] Pi 4 ei pidä kahta A2DP-ääntä yhtä aikaa: [HA-foorumi](https://community.home-assistant.io/t/sendspin-bluetooth-bridge-turn-any-bt-speaker-into-an-ma-player-and-ha/993762), [PulseAudio #880](https://gitlab.freedesktop.org/pulseaudio/pulseaudio/-/issues/880), [sendspin-bt-bridge](https://trudenboy.github.io/sendspin-bt-bridge/bluetooth-adapters/) |
| USB-sovitin | 3 | [kerrottu] sama projekti suosittelee 1–3 kaiutinta sovitinta kohden, vaikka yhteyksiä mahtuu 7 |

- **Raja on ohje, ei esto.** Toinen kaiutin samaan sovittimeen vaatii painalluksen «Lisää silti», ja huomautus jää näkyviin. Jos yhteys ei synny,
  siitä tulee selvä virhe. Jos ääni myöhästyy viisi kertaa minuutissa, kaiuttimen kohdalla lukee «Ääni pätkii.»
- Kaksi kaiutinta voi olla liitettynä, vaikka vain toinen soisi. Palohälytys soi silti kaikista yhtä aikaa, joten **juuri hälytys on se hetki, jolloin Pi:n
  oma sovitin joutuu koville** [mitattava].
- **Bittinopeus:** SBC-koodekin tavallinen laatu on 328 kbit/s (44,1 kHz, joint stereo, bitpool 53) [todettu,
  [Wikipedia](https://en.wikipedia.org/wiki/SBC_(codec)), [LineageOS](https://lineageos.org/engineering/Bluetooth-SBC-XQ)]. Kolme kaiutinta on siis noin 1 Mbit/s
  ennen Bluetoothin omaa lisäkuormaa ja uudelleenlähetyksiä. Lähdettä sille, miten tarkasti radio jakaa ajan usean kaiuttimen kesken, ei löytynyt.
- **Kun radio jää jälkeen, PulseAudio heittää ääntä pois** eikä kerro siitä ohjelmille [todettu, `module-bluez5-device.c`: yli kahden lohkon viive ohitetaan].
  «Äänen kunto» päättelee takkuilun siitä, että kaiuttimen puskurissa on sovittua vähemmän ääntä. Mittarin
  tarkkuus: kohta «Äänen kunnon mittari».
- Haku ja puuttuvan kaiuttimen kutsuminen käyttävät samaa radiota kuin musiikki. Kuinka paljon ne haittaavat Pi 4:llä, on [mitattava].
- PulseAudion #880:n teksti luettiin vain hakutuloksen tiivistelmästä, koska sivu ei auennut työympäristöstä.

### Laskelma: mitä kolme kaiutinta vie

Laskettu, ei mitattu [PulseAudio 17 `a2dp-codec-sbc.c`, Bluetooth Core Specification Vol 2 Part B]. SBC, 44,1 kHz, bitpool 53: kehys 119 tavua, 344,5 kehystä sekunnissa.

- **Sarjaväylä ei ole raja.** Pi 4:n oman Bluetoothin nopeus on 3 Mbit/s (raspberrypi/linux `bcm271x-rpi-bt.dtsi`, `max-speed`). Kolme kaiutinta vie siitä noin 1,3 Mbit/s eli 42 %.
- **Radio on raja.** Osuus ajasta ilman yhtään uudelleenlähetystä:

| Yhteyden nopeus | 1 kaiutin | 3 kaiutinta |
|---|---|---|
| 3 Mbit/s (3-DH5) | 16 % | 48 % |
| 2 Mbit/s (2-DH5) | 26 % | 78 % |
| 1 Mbit/s (DH5) | 65 % | ei mahdu |

  Yhteyden nopeutta Bluetooth ei kerro. Uudelleenlähetykset, WiFi ja anturien haku tulevat tämän päälle.
- **Myös hiljainen kaiutin kuormittaa**, kunhan se on yhdistetty: PulseAudio lähettää hiljaisuutta samalla nopeudella.

### Äänen laatu laskee ruuhkassa

- PulseAudio laskee bitpoolia 5:llä joka kerta, kun radio jää yli kaksi lohkoa jälkeen, ja nostaa sitä 1:llä puolessa sekunnissa [todettu, `module-bluez5-device.c`, `a2dp-codec-sbc.c`].
  Täysi pudotus palautuu noin 25 sekunnissa, jos uusia takkuiluja ei tule. BlueZin kertoma bitpool on vain sovittu yläraja.
- PulseAudio ei kerro nykyistä bitpoolia, mutta lisäosa päättelee ylärajan lohkon pituudesta (`configured_latency`). Malli ei antanut koskaan liian pientä arviota [todettu testissä], oikea radio on [mitattava].
- **Bitpoolia ei voi säätää lisäosasta** [todettu]: PulseAudion Bluetooth-moduulissa ei ole siihen asetusta eikä komentoa.
- **Tason nosto ei auta:** pudonnut ääni ei palaa, eikä SBC:n nopeus riipu tasosta. Nosto vain leikkaisi huiput.
- **AAC ei ole käytössä**, vaikka kaiutin tukisi sitä: Home Assistantin PulseAudiossa on vain SBC.
- **Suurempi puskuri ei auta** [todettu]: PulseAudio heittää äänen pois, kun radio on yli kaksi lohkoa jäljessä, riippumatta siitä, paljonko ääntä odottaa puskurissa.
- Hiljaisia kaiuttimia ei lepuuteta (A2DP Suspend) musiikin aikana, vaikka se vapauttaisi radiota. 🔴 Herätys kutsuu BlueZin `Acquire`-metodia odottavana kutsuna (`bluez5-util.c`), ja PulseAudio seisoo,
  kunnes kaiutin vastaa. Jos yksi kaiutin ei herää, hälytys viivästyisi kaikista [todettu lähdekoodista, kesto mitattava].

### Tarkista ääni

- Yhteys mitataan ensin niin, että muut saman sovittimen kaiuttimet lepäävät noin 15 s (PulseAudion `sink suspend`), ja sitten niin, että ne saavat hiljaista ääntä.
- 🔴 Kuulutus keskeyttää testin ja herättää lepäävät kaiuttimet. Se odottaa heräämistä enintään 1 s. Tyhjällä nielulla hälytys alkoi testin aikana yhtä nopeasti kuin ilman testiä, 0,65 s
  [todettu testissä]. Oikean Bluetooth-kaiuttimen herääminen on [mitattava]: testi palauttaa sen kentässä `heratys_ms`.
- Sama riski koskee tätä testiä: jos lepäävä kaiutin ei vastaa herätykseen, muutkin ovat hetken hiljaa. Siksi testi alkaa vain asukkaan omasta valinnasta ja kestää lyhyen ajan.
- Jos lisäosa sammuu kesken testin, valvonta herättää lepäämään jääneen kaiuttimen, kun lisäosa käynnistyy.

### Puhelutila

- Kaiutin, jossa on mikrofoni, voi jäädä puhelutilaan (HFP/HSP), jossa ääni on kapea: PulseAudio odottaa musiikkikanavaa 3 s eikä vaihda sen jälkeen itse [todettu, `bluez5-util.c`, `card.c`].
- Lisäosa vaihtaa takaisin ja avaa puuttuvan musiikkikanavan (`ConnectProfile`). Puhelukanavaa ei suljeta, koska PulseAudio saa osan kaiuttimien akun prosentista siitä (`backend-native.c`).

### Signaali

- Lisäosa lukee signaalin sovittimelta HCI-komennolla Read RSSI. Arvo on ero hyvään vastaanottoalueeseen: 0 = alueella, miinus = sen alla. Ydin sallii luvun ilman lisäoikeuksia
  [todettu, Linux 6.12 `hci_sock.c`]. Salliiko lisäosan ympäristö sen Home Assistant OS:ssä, on [mitattava]. Jos ei, arvo on `null`, eikä mikään muu muutu.

### Kaksi kaiutinta samalla sovittimella, toinen kaukana

Kotihavainto 28.12.2026 (USB-sovitin, bitpool 53, versio 0.4.0): toinen kaiutin 613 takkua ja toinen 0 kymmenen soittominuutin aikana. Klo 15.45 omistaja kuuli pätkimistä, ja luvut olivat 634 ja 16.
Suuri osa ensimmäisen luvuista on todennäköisesti mittarin virhettä (seuraava kohta), mutta kuultu pätkiminen on totta. Sen syytä ei ole todennettu.

- **Kaukainen vie aikaa läheiseltä** [todettu lähdekoodista]. Linux ei aseta äänelle aikarajaa (`L2CAP_DEFAULT_FLUSH_TO 0xFFFF`, Linux 6.12 `l2cap.h`), joten paketti lähetetään uudelleen, kunnes
  se menee perille. Yhteyksillä on yhteinen määrä paikkoja sovittimen puskurissa (`hdev->acl_cnt`, `hci_core.c`). Ydin suosii yhteyttä, jolla on vähiten paketteja kesken (`hci_chan_sent`), mikä suojaa läheistä osittain.
  Miten sovittimen piiri jakaa lähetysajan, ei selviä koodista [mitattava].
- PulseAudiossa kaiuttimilla on omat säikeet ja puskurit (`module-bluez5-device.c`): kaukaisen kaiuttimen täysi puskuri ei pysäytä toista [todettu lähdekoodista].
- **Pidä hereillä ei lisää radion kuormaa musiikin aikana** [todettu lähdekoodista]. Pitoääni sekoitetaan samaan virtaan, ja PulseAudio lähettää yhtä monta yhtä pitkää SBC-pakettia, soi siinä mitä tahansa
  (`bt_process_render`, `pa_sink_render_full`). Hiljaa oleva yhdistetty kaiutin lähettää saman verran ilman pitoääntäkin (kohta Pidä hereillä).
- **Pienempi bittinopeus:** PulseAudio laskee sitä jo itse, bitpool 5 askelta jokaisesta hylätystä äänestä, ja nostaa yhdellä puolessa sekunnissa (`a2dp-codec-sbc.c`). Se palaa siis aina täyteen ja
  takkuaa uudelleen. Kokeessa (oikea PulseAudio 16.1, jäljitelty kaiutin, 45 s) pysyvä katto 35 poisti jatkuvan häiriön: 75 % paketeista katosi → sekunteja, joilta puuttui ääntä, 12 katolla 53 ja 0 katolla 35;
  ruuhka 17 → 0. Se ei auttanut 80 %:n häviöön (14 → 12, koe kuormitetulla koneella) eikä 250 ms:n katkoihin (9 → 9). Oikealla radiolla [mitattava].
  PulseAudio 17:ssä ei ole asetusta katolle. Se vaatisi muutoksen Home Assistantin ääniosaan, joten lisäosa ei voi tehdä sitä.

### Äänen kunnon mittari: mitä se näkee

Koe 28.12.2026: oikea PulseAudio 16.1 ja `module-bluez5-device`, jäljitelty BlueZ ja kaiutin. Totuus = aukot RTP-aikaleimoissa eli ääni, jonka PulseAudio heitti pois.

- **Vanha mittari (0.4.0 ja vanhemmat) erehtyi** [todettu kokeella]. Virta saa nielun kiinteän viiveen vain avautuessaan (`protocol-native.c`), mutta PulseAudio muuttaa viivettä laadun mukana. Kun virta avattiin
  laadun ollessa alhaalla, ehjä ääni näkyi takkuiluna joka sekunti (18 s / 18 s, totuus 0). Myös täyden puskurin pysyvä jälkeenjääneisyys laskettiin takuksi (21 s, totuus 0). Nyt molemmat antavat 0–1.
- **Oikeat häiriöt löytyvät yhä:** 250 ms:n katkot 9 sekunnilla → 10, 400 ms 8 → 12, häviö 75 % 12 → 8, ruuhka 17 → 15. Luku on suuntaa antava, ei tarkka.
- **Laadun putoaminen on suora näyttö hylätystä äänestä:** PulseAudio laskee bitpoolia vain silloin. Se näkyy lohkon pituudesta. Kodissa se jäi mittaamatta, koska `pulsectl` antoi taajuudeksi 0
  (viite jo vapautettuun muistiin); taajuus luetaan nyt yhteyden SBC-asetuksista.
- 🔴 **Mittari ei näe kaiuttimen sisälle.** Sovittimen puskurissa ja kaiuttimessa voi olla katko, jota PulseAudio ei huomaa. Siksi pitkään myöhässä ollut lähetys kerrotaan, vaikka ääntä ei jäänyt pois.
- USB-sovittimen signaaliluku näytetään muttei tulkita: kaiutin soi kymmenen minuuttia ilman häiriöitä luvulla −30, joten se ei todennäköisesti ole ero hyvään alueeseen.

## Milloin USB-sovitin kannattaa ostaa

**Ei ennen ensimmäistä koetta.** Yksi kaiutin toimii laitteen omalla Bluetoothilla. Osta sovitin vasta, jos jokin näistä toteutuu:

1. toinen kaiutin ei yhdisty tai ääni pätkii, kun kaiuttimet soivat yhtä aikaa
2. Bluetooth-anturien lukemat harvenevat, kun musiikki soi
3. kuuluvuus ei riitä: sovittimen voi viedä jatkojohdolla lähemmäs kaiuttimia

Lähteet ovat malleista eri mieltä:

| Malli | Kaiuttimiin (A2DP) | Home Assistantin ohje (BLE-anturit) |
|---|---|---|
| TP-Link UB500 (RTL8761B) | sendspin-bt-bridge suosittelee; [#295](https://github.com/trudenboy/sendspin-bt-bridge/issues/295): UB500 Nano toimi, **UB500 Plus ei** | «frequent connection failures with active connections» |
| ASUS USB-BT400, StarTech USBBT2EDR4 (Broadcom) | sama projekti neuvoo välttämään Broadcom BCM20702:ta | tehokkaiden listalla |

**Kytkentä ilman uudelleenkäynnistystä** [todettu lähdekoodista, ei oikealla laitteella]: UB500 on Linuxin tuettujen listassa (`btusb.c`, 2357:0604, RTL8761BUV), ja Home Assistant OS:n Pi 4 -asetuksissa on
sen ajuri ja laiteohjelmisto (`BT_HCIBTUSB_RTL`, `LINUX_FIRMWARE_RTL_87XX_BT`). BlueZ kytkee uuden sovittimen päälle (`AutoEnable`), ja PulseAudio ja lisäosa ottavat sen käyttöön `InterfacesAdded`-viestistä.

Ehdotus: **TP-Link UB500 (tavallinen tai Nano, ei Plus) vain kaiuttimille**, ja anturit jäävät Pi:n omaan Bluetoothiin. Silloin Home Assistantin BLE-varoitus ei koske antureita.
Älä ota uutta sovitinta käyttöön Home Assistantin Bluetooth-integraatiossa, vaikka se ehdottaa sitä. Kiinnitä se USB 2.0 -porttiin tai jatkojohtoon: USB 3.0
häiritsee ([Home Assistant](https://www.home-assistant.io/connectivity/bluetooth/)).

## Mitä sovittimia HAOS tukee

Lisäosa käyttää mitä tahansa sovitinta, jonka Home Assistant OS:n BlueZ näyttää. Ajuria ei voi lisätä lisäosasta. Malliluettelo on
[Home Assistantin Bluetooth-sivulla](https://www.home-assistant.io/connectivity/bluetooth/).

## Yhteiskäyttö Bluetooth-anturien kanssa

- Home Assistantin Bluetooth-integraatio tukee vain BLE-laitteita, ei perinteistä Bluetoothia, jota kaiuttimet käyttävät [todettu, sama sivu]. Ne eivät siis kilpaile samoista
  laitteista, mutta jakavat saman radion ja saman 2,4 GHz:n taajuuden.
- Hakusuodattimet ovat BlueZissa ohjelmakohtaisia, ja BlueZ yhdistää ne [todettu, [BlueZ](https://github.com/bluez/bluez/blob/master/doc/org.bluez.Adapter.rst)].
  Meidän hakumme pyytää vain perinteistä Bluetoothia (`Transport=bredr`), alkaa vain painalluksesta ja päättyy viimeistään minuutissa [todettu testissä].
- Lisäosa ei nollaa, sammuta tai nimeä sovitinta uudelleen eikä ryhdy järjestelmän paritusagentiksi [todettu testissä].
- **Home Assistantin oma haku käyttää samaa radiota** [todettu lähdekoodista 27.12.2026, vaikutus musiikkiin on mitattava]:
  - Oletustila on **Auto** versiosta 2026.6 alkaen ja sitä ennen **aktiivinen** (`homeassistant/components/bluetooth/const.py`, vertailu 2026.5.0 ja 2026.6.0).
    Jos asukas on joskus tallentanut asetuksen ilman passiivista hakua, tila pysyy aktiivisena myös uudessa versiossa (`util.py`, `resolve_scanning_mode`).
  - Aktiivinen haku pitää BlueZin `Discovering`-tilan päällä koko ajan (bleak kutsuu `StartDiscovery`), ja «Äänen kunto» näkee sen.
  - Auto kuuntelee passiivisesti ja vaihtaa aktiiviseen hetkeksi, oletuksena 10 sekunniksi viiden minuutin välein, jos jokin integraatio pyytää
    (habluetooth 7.2.1, `const.py`). **Passiivinen haku ei näy `Discovering`-tilassa** (bleak `passive_scan`, BlueZ `AdvertisementMonitor`), joten mittari ei näe sitä.
  - Ydin pyytää radiolta aktiivisessa haussa LE-kuuntelua 11,25 ms jokaisesta 11,25 ms:sta ja passiivisessa 30 ms jokaisesta 60 ms:sta
    (Linux 6.12 `hci_core.h`, `hci_core.c`). Passiivinenkaan ei siis ole ilmainen. Miten Pi 4:n piiri jakaa ajan äänen kanssa, ei selviä koodista.
  - Jos sovitin ei kuule yhtään mainosta 90 sekuntiin, habluetooth käynnistää haun uudelleen ja voi nollata sovittimen (`scanner_bleak.py`). Nollaus
    katkaisisi kaiuttimen. Onko sitä tapahtunut kotona, on [mitattava].
  - Lopettaminen: sovittimen Bluetooth-integraatio pois käytöstä. Silloin vain tämän laitteen kautta kuuluvat BLE-anturit lakkaavat päivittymästä.
    Toisen sovittimen tai Bluetooth-välittimen (ESPHome, Shelly) kautta kuuluvat jatkavat. Lisäosa ei muuta asetusta itse.
- Kuinka paljon jatkuva musiikki harventaa anturien lukemia Pi 4:llä, on [mitattava].

## Ääni

- Music Assistantin on oltava **2.11 tai uudempi** (Sendspin 1.0). Vanhempi ei hyväksy soitinta.
- Kaiuttimen oma viive on yleensä 100–300 ms, eikä kaiutin aina kerro sitä. Siksi useamman huoneen tahdistus säädetään viiveellä käsin.
- Monen kaiuttimen virta sammuu itsestään, kun ääntä ei kuulu. Pidä hereillä -asetus voi auttaa, mutta ei varmasti (alla).
- Home Assistantin PulseAudio tekee yhdistyneestä kaiuttimesta oletusulostulon (`module-switch-on-connect`,
  [plugin-audio](https://github.com/home-assistant/plugin-audio/blob/master/rootfs/etc/pulse/system.pa)). Lisäosa palauttaa aiemman oletuksen noin sekunnissa.

## Pidä hereillä

**Valinta:** jatkuva 30 Hz siniääni, tavoite −54 dBFS voimakkuuden jälkeen (0,2 % täydestä). Oletus pois, kaiutinkohtainen.

**Tavoite täyttyy vain, kun voimakkuus on vähintään 50 %.** Lisäosa rajaa korotuksen, ettei äkkiä nostettu voimakkuus tuo ääntä kuuluviin. Pienemmällä voimakkuudella taso on [todettu testissä]:

| Voimakkuus | Taso kaiuttimelle |
|---|---|
| 50–100 % | −54 dBFS |
| 35 % | −63,5 dBFS |
| 20 % | −78 dBFS |
| alle 20 % | ei kulje |

Mikä taso riittää millekin mallille, ei ole tiedossa.

| Vaihtoehto | Miksi ei tai miksi kyllä |
|---|---|
| Digitaalinen hiljaisuus | Pitää yhteyden auki, mutta moni kaiutin mittaa äänen tason ja sammuu silti [kerrottu, [SoundSlick](https://github.com/chirag9849/soundslick-keep-alive-public)] |
| Lyhyt ääni ajoittain | Purske auttanut [#636](https://github.com/trudenboy/sendspin-bt-bridge/issues/636):n kaiutinta [kerrottu] |
| 2 Hz jatkuva | Sammui #636:ssa 14 minuutissa sekä −50 että −30 dBFS:n tasolla [kerrottu]. Kaiuttimen ylipäästösuodatin voi poistaa näin matalan äänen ennen mittausta |
| **30 Hz jatkuva** | Signaali on lähempänä kaiuttimen toistoaluetta. Sama taajuus on [JBLControl](https://github.com/ffrafat/JBLControl)-ohjelmassa, mutta ajoittain [kerrottu]. Tällä tasolla 30 Hz jää ihmisen kuulokynnyksen (noin 60 dB) alle |

- 🔴 **Ei takuuta.** Yksikään lähde ei todista, että jokin ääni pitäisi kaikki mallit hereillä. Kaiutin voi myös laskea aikaa napeistaan tai viimeisestä musiikista. Pi:n ja oikean kaiuttimen koe: asetus
  päälle, tunti ilman musiikkia, sitten **Kokeile ääntä** [mitattava].
- SBC-koodaus säilyttää 30 Hz:n äänen vielä 4 näytearvon tasolla, ja hiljaisuus pysyy hiljaisuutena [todettu sbcenc- ja sbcdec-ohjelmilla].
- Voimakkuus pienentää myös pitoääntä. Alle 20 %:n voimakkuudella se ei
  enää kulje, eikä mykistettynä lainkaan. Voimakkuutta tai mykistystä ei muuteta.
- Kuulutuksen ja palovaiheen ajan pitoääni on pois, koska kuulutus nostaa voimakkuuden. Musiikin aikana se jatkuu: 440 Hz:n taso muuttui alle prosentin [todettu testissä].
- **Kuorma:** PulseAudio 0,15 % ja lisäosa 0,18 % yhdestä PC-ytimestä kaiutinta kohden, ilman Bluetoothia [todettu]. Pi 4:n luku on [mitattava].
- **Radio:** ääni kulkee jatkuvasti, enintään 328 kbit/s kaiutinta kohden, vaikka musiikki ei soi. Sama kuorma tulee jokaisesta yhdistetystä kaiuttimesta ilman pitoääntäkin, koska Home Assistantin `system.pa` ei lataa `module-suspend-on-idle`-moduulia [todettu lähdekoodista]. Pitoääni on tauolla, kun kaiutinta haetaan tai liitetään. Laitteen omalla Bluetoothilla se voi harventaa anturien lukemia [mitattava].
- **Akku:** ilman laturia kaiutin kuluu loppuun nopeammin. Bluetooth kertoo vain prosentin, usein 10 %:n askelin, eikä latausta. Siksi pitoääni on tauolla, kun akku on enintään 20 % eikä sen ole nähty nousevan
  vähintään 5 prosenttiyksikköä. Sama koskee lisäosan käynnistystä, jolloin suunta ei ole tiedossa. Kaiutin, joka ei kerro akkuaan, ei saa taukoa eikä varoitusta.
- **Uudelleen käynnistetty kaiutin** yhdistyy heti, jos se ottaa itse yhteyden viimeisimpään laitteeseen [todettu tynkäradiolla]. Muuten lisäosa yrittää itse,
  pitkän sammutuksen jälkeen enintään 5 minuutin välein. **Yhdistä nyt** yrittää heti.

## Sointi (0.4.0)

- Basso on matala hylly 120 Hz, keskiäänet huippu 1 kHz (Q 0,7) ja diskantti korkea hylly 5 kHz, enintään ±6 dB. Tasoa lasketaan ennalta käyrän huipun verran [todettu: täysi siniaalto ei leikkaudu].
- **Kuorma:** kehityskoneella noin 0,6 % yhdestä ytimestä kaiutinta kohden [todettu]. **Raspberry Pi 4:llä mittaus oikeassa kodissa on tekemättä** [mitattava]; arvio on 2–3 %.
  Suodin kytkeytyy pois, jos se vie yli 30 % äänen kestosta kuuden sekunnin ajan, tai jos puskuri tyhjenee kolmesti minuutissa ja suotimen osuus on yli 10 %.
- numpy ladataan vasta, kun ensimmäinen kaiutin saa muun kuin tasaisen soinnin. Muistia kuluu silloin noin 16 Mt lisää kehityskoneella [todettu].
- **Muun automaation kuulutus** suoraan Music Assistantin kautta kuuluu soinnin läpi kuten musiikki. Klevran omat kuulutukset eivät.
- Yhteyden katkettua sointi on vielä enintään 45 sekuntia käytössä. Jos hälytys tulee juuri silloin Music Assistantin kautta, se voi soida hiljempaa, mutta 300–4 000 Hz:n alueella enintään 6 dB [todettu laskemalla kaikki 2 197 säätöyhdistelmää].
- **Rajaus:** jos säätö vaimentaisi enemmän, liikutettu säädin pysähtyy viimeiseen sallittuun arvoon. Esimerkiksi basso +6 ja keskiäänet −6 eivät sovi yhteen. Sovellus näyttää todellisen arvon ja syyn.
