# Klevra Home — Home Assistant -integraatio

Yhdistä Home Assistant **Klevra Homeen** ilman pilvipalvelua.
Ei Nabu Casaa, ei porttiohjausta, ei VPN:ää.

---

## Miten tämä toimii

Home Assistant on kotonasi, reitittimen takana. Klevra on internetissä.

**Klevra ei voi soittaa kotiisi** — se vaatisi porttiohjauksen tai VPN:n, ja molemmat
avaavat kotiverkkoosi reiän.

Siksi suunta on käännetty: **Home Assistant lähettää tiedot ulospäin**, samoin kuin
selain avaa sivun. Kotiverkkoosi ei avata mitään.

```
   KOTI                              INTERNET
 ┌─────────────────┐               ┌──────────────┐
 │ Home Assistant  │  ──────────▶  │    Klevra    │
 │                 │  ◀──────────  │              │
 └─────────────────┘  sama pyyntö  └──────────────┘
   ei avattuja portteja
```

🔴 **Nuoli osoittaa takaisin, ja se on tämän integraation koko pointti.**
Home Assistant lähettää tilat ja **jää odottamaan samaan pyyntöön** 55 sekunniksi.
Kun painat Klevrassa nappia, odottava pyyntö vastaa **samalla hetkellä** — ei
seuraavalla kierroksella. Lampun sytyttäminen kestää alle sekunnin, ei puolta
minuuttia.

---

## Mitä tämä tuo Klevraan

| | |
|---|---|
| **Laitteet huoneineen** | Huone luetaan Home Assistantin rekisteristä, jota sen oma rajapinta ei edes näytä |
| **Laitteiden kyvyt** | Himmennys, värilämpötila, väri, tavoitelämpötila, lukko, kaihtimen asento, puhaltimen nopeus |
| **Säätöluvut ja valinnat** | Esim. sähköauton laturin latausvirta (6–16 A) ja sen tila — **rajat tulevat laitteelta**, ei arvauksesta |
| **Painikkeet** | Shellyn ja muiden laitteiden toiminnot |
| **Mittaukset** | Lämpötila, kosteus, teho, energia, ovet ja liike |

Asetus- ja diagnostiikkaentiteetit (signaalin voimakkuus, laiteohjelman versio,
uudelleenkäynnistysviive) **jätetään pois** — muuten yksi Shelly täyttäisi laitelistan
kymmenellä rivillä joita ei ohjata.

---

## Laitteiden lisäys Klevrasta (1.2.0)

Versiosta 1.2.0 alkaen laitteita voi lisätä ja hallita Klevra-sovelluksesta
(**Kodin asetukset → 🛠 Lisää laitteita**) avaamatta Home Assistantia:

- **Löydetyt laitteet** — Home Assistantin itse löytämät (esim. Shelly) yhdellä painalluksella
- **Lisää integraatio** — tarkistetusta luettelosta (Shelly, Zigbee, Matter, Vallox, ViCare …);
  Home Assistantin kysymät kentät täytetään Klevrassa
- **Zigbee-pariliitos** (vaatii Zigbee-radion) ja **Matter-laite jakokoodilla**
- **Zigbee-radion ohjattu asennus (1.14.0):** lähiverkon SLZB-radio löytyy, kummaltakin radiolta kysytään onko se Zigbee, ja Zigbee (ZHA) otetaan käyttöön ilman Home Assistantin näkymää
- **Laitteiden nimet ja huoneet**

**1.3.0** lisää: **HACS-lataus** tarkistetusta listasta (Hisense/ConnectLife-kodinkoneet),
Home Assistantin **uudelleenkäynnistys**, **päivitykset** (`update.install`, varmuuskopio ensin
kun tuettu), **varmuuskopio nyt** ja Home Assistantin omat **sovellukset** (Matter Server,
Mosquitto, OpenThread Border Router).

Päivitykset kulkevat jonossa: Home Assistantin uudelleenkäynnistys ja sen vaativat asennukset odottavat, kunnes muut asennukset ja
varmuuskopiot ovat valmiit (enintään tunnin). Jos Home Assistant käynnistyy silti kesken asennuksen, Klevra selvittää käynnistyksen jälkeen,
valmistuiko asennus, jatkuuko se vai keskeytyikö se.
Klevran oma päivitys odottaa vuoroaan ennen tiedostojen vaihtoa ja käynnistää Home Assistantin heti sen jälkeen. Edellisen version palautus
ei odota muita asennuksia. Hälytyksen, palon ja vuodon aikana odottava päivitys tai käynnistys lykkääntyy, kunnes
hälytys on kuitattu. Paloturvan ohitetut anturit (esim. sadeanturi) eivät estä. Jos paloturva ei ole käytössä, päällä oleva palo- tai
vuotoanturi lykkää enintään tunnin.

Nettiyhteyden nopeusmittaus ei ala hälytyksen, palon, vuodon, asennuksen tai varmuuskopion aikana, ja alkava hälytys lopettaa sen
heti. Viritetty hälytin ja sauna eivät estä mittausta.

Rajat ovat tässä lisäosassa, eivät palvelimella: vain nimetyt toiminnot
(`hallinta.py`), käyttäjän aloittama lisäys vain luettelon integraatioille, eikä
Klevra koske lisäykseen, joka aloitettiin Home Assistantin omassa näkymässä.
Valmistajan tunnukset kulkevat suoraan Home Assistantiin — Klevra ei tallenna niitä.

## Uutta 1.63.0: liitetyt kuormat

- Laitteen tehoon voi liittää enintään neljä nimettyä lisäkuormaa, jotka seuraavat saman laitteen päälläoloa. Esimerkiksi
  Elisa Viihde 15 W, johon on liitetty «Televisio» 155 W. Jokaiselle tulee oma arvioitu teho- ja energia-anturi
  («Televisio arvioitu teho»), ja Klevran Energia näyttää ne erikseen «arvio»-merkinnällä. Televisio on päällä myös
  tauolla, valmiustilassa ei.
- `teho_aseta` hyväksyy kentän `liitetyt: [{nimi, teho_w}]`, ja `tehot` palauttaa myös liitetyt.

## Uutta 1.65.2: mediasoittimen arvio myös valikossa (idle)

- Arvioitu teho laskee media_playerin idle-tilan päällä olevaksi (esim. Elisa Viihde valikossa), kuten palvelin (korjausehdotus #404).

## Uutta 1.65.1: kulutus näkyy jo kuluvalta tunnilta

- `energia_tunnit` lisää kuluvan tunnin Home Assistantin 5 minuutin tilastoista, kun tuntitilastoa ei vielä ole (korjausehdotus #392: lattialämmitys lämmitti, mutta kulutus näytti nollaa).

## Uutta 1.65.0: muutokset Klevraan heti

- Ohjattavan laitteen (termostaatti, valo, kytkin, kaihdin, lukko…) tila tai tavoite lähtee Klevraan heti, kun se muuttuu Home Assistantissa. Ennen muutos näkyi sovelluksessa 5–10 s viiveellä.
- Rajattu: anturit eivät työnnä, muutokset kootaan 0,5 s, enintään yksi työntö kahdessa sekunnissa ja 20 laitetta kerralla.
- Laitteen päivän kulutus (`energia_tunnit`) sisältää kuluvan tunnin 5 minuutin tilastoista, joten lämmityksen alkaessa kulutus näkyy heti eikä vasta tasatunnin jälkeen (korjausehdotus #392).

## Uutta 1.64.4: palovaroittimen testi kuuluu

- Z-Wave- ja Zigbee-palovaroittimen testinappi («Smoke alarm test») tunnistetaan: Paloturva kirjaa «testi vastaanotettu», päivittää «viimeksi kuultu» -tiedon ja lähettää tavallisen ilmoituksen, mutta ei käynnistä hälytysketjua. Oikea savu hälyttää aina.
- `zwave_js_notification` (Notification CC, savu/häkä/lämpö) kuunnellaan myös laitteille, joilla ei ole smoke-anturia.

## Uutta 1.64.3: Z-Wave-ohjaimen tila ja jumiutuneen liitoksen pysäytys

- `zwave_tila` kertoo ohjaimen taajuusalueen (oltava Europe), tilan (valmis / ei vastaa / jumissa), firmwaren ja SDK:n.
- `zwave_lopeta` pysäyttää myös muualla aloitetun tai jumiin jääneen lisäyksen tai poiston; tuplapyyntö palauttaa käynnissä olevan liitoksen (korjausehdotukset #374–#377).

## Uutta 1.64.2: Kotona/Poissa näkyy laitteen historiassa

- Kotona/Poissa-toiminnot (esim. Poissa → valot pois) saavat oman kontekstin ja lokikirjarivin, joten laitteen historia kertoo «Kotona/Poissa: Poissa» eikä «Klevra tai integraatio» (korjausehdotus #361).

## Uutta 1.64.1: laitteen tunnus hakua varten

- Havainnot kertovat laitteen MAC- tai Bluetooth-osoitteen (muuten Zigbee-IEEE) ja integraation, joten sovelluksen haku löytää laitteen myös MAC-osoitteella (esim. «ad:fc»).

## Uutta 1.62.0: palaamattomat Zigbee-laitteet radion vaihdon jälkeen

- `zigbee_palaamattomat` listaa laitteet, jotka eivät ole saatavilla tai joita ei ole kuultu siirron valmistumisen
  jälkeen. Mukana on laji (valo, verkkovirta, paristo), jotta sovellus osaa neuvoa oikein.
- `zigbee_maarita_uudelleen` käyttää ZHA:n omaa uudelleenhaastattelua ja -määritystä (sama kuin HA:n «Reconfigure»)
  ja kertoo, vastasiko laite. Laitetta ei poisteta eikä nollata.

## Uutta 1.61.1: vanhan radiolaitteen muut käyttäjät

- **Ennen radion vaihtoa** Klevra kertoo, mitkä muut sovellukset käyttävät samaa vanhaa laitetta (esim. OpenThread
  Border Router saman SLZB:n Thread-radiolla), jotta niitä ei katkaista huomaamatta. `radio_kartoita` ja `zwave_tila`
  palauttavat kentän `vanhan_kayttajat`. Vain luku: mitään ei muuteta eikä porttia koeta.

## Uutta 1.61.0: Z-Wave-radion vaihto ja eteneminen

- **Z-Wave-radion vaihto** (`zwave_vaihda_radio`) käyttää Home Assistantin omaa ohjaimen siirtoa. Ensin otetaan
  varmuuskopio vanhalta radiolta, sitten uusi radio otetaan käyttöön ja varmuuskopio palautetaan siihen. Laitteet säilyvät
  verkossa. Jos vanha radio ei vastaa, siitä kerrotaan heti. Varmuuskopio jää Home Assistantin config-kansioon.
- **Z-Wave-asennuksen eteneminen** näkyy vaiheittain (radio vastaa → sovellus → käynnistys → verkon luonti → valmis),
  ja valmis tarkoittaa, että ohjain vastaa.
- Radioiden haku ei enää koeta Z-Wave JS:n käyttämää porttia.

## Uutta: radion osoite pysyy, vaikka IP vaihtuu

- Verkkoon kytketyn Zigbee- tai Z-Wave-radion (esim. SMLIGHT SLZB-MRW10U) polku voidaan vaihtaa laitteen nimeen
  (`socket://slzb-mrw10u.local:7638`). Nimi otetaan käyttöön vain, jos se ratkeaa samaan laitteeseen.
- Jos reititin antaa radiolle uuden IP:n, Klevra korjaa ZHA:n ja Z-Wave JS:n polun saman laitteen uuteen osoitteeseen
  (tarkistus kerran tunnissa ja Home Assistantin käynnistyessä). Toiseen laitteeseen ei vaihdeta koskaan.
- Uudet asennukset (Zigbee-radio, radion vaihto, Z-Wave) käyttävät laitteen nimeä IP:n sijaan, kun nimi on varmistettu.

## Uutta 1.57.0: paloturva ja vesivuoto

- **Palohälytys**, kun mikä tahansa palo-, kaasu- tai häkävaroitin laukeaa (laiteluokka smoke, gas tai carbon_monoxide):
  kaiuttimet kuuluttavat «Palohälytys! Keittiö: savua havaittu. Poistu asunnosta.» 30 sekunnin välein täysillä,
  kaikki valot syttyvät 100 %:iin, ilmanvaihto ja oppivat puhaltimet pysähtyvät ja puhelimiin tulee kriittinen
  ilmoitus (myös Home Assistantin Companion-sovellukseen varakanavana). **Etuovea ei avata automaattisesti.**
- **Kuittaus** Klevra Homesta, kotiverkosta (toimii nettikatkossa), palvelulla `klevra.palo_kuittaa` tai tapahtumalla
  `klevra_palo_kuittaa`: Klevran hälytys loppuu heti, vaikka varoitin vielä soisi. Jos varoittimessa on oma hiljennys
  (nappi, sireeni tai kytkin), sitä käytetään. Testinappia ei koskaan paineta. Laitetta ei tarvitse nollata.
- Kuitattu varoitin ei laukaise uudelleen saman tapahtuman aikana, mutta savu toisessa huoneessa laukaisee.
  Kun savu poistuu, ilmanvaihto palautuu itsestään.
- **Vesivuoto**: jos kodissa on vesiventtiili (`valve.*` tai venttiiliksi nimetty kytkin), vesi suljetaan vuodosta
  automaattisesti ja avataan vain käyttäjän luvalla. Kaasuventtiiliin ei kosketa.
- Kaikki ajetaan kotona: toimii myös ilman internetiä. Jokaisen toimen saa pois asetuksista.

## Uutta 1.27.0: Home Assistantin automaatiot luettavina

- Klevra Home avaa Home Assistantissa tehdyn automaation ja näyttää sen laukaisimet, ehdot ja toiminnot suomeksi
  (esim. «Kun Eteisen liike muuttuu tilaan päällä», «Sytytä Eteisen katto»). Vain luku: automaatiota ei muuteta,
  eikä sen raakakonfiguraatio lähde Klevraan.

## Uutta 1.26.0: poistettujen automaatioiden roskakori

- Klevrasta poistettu automaatio menee roskakoriin (`klevra.roskakori`, 30 vrk, enintään 50), ja sen voi palauttaa samalla tunnuksella.
- Uudet hallintatoiminnot: `poistetut`, `automaatio_palauta` ja `poistettu_poista` (HALLINTA_VERSIO 16). Automaation YAML ei lähde kodista, vaan listaan tulee vain nimi ja poistoaika.

## Uutta 1.25.0: Kotona/Poissa ja läsnäolo

- Klevra Home -puhelin ilmoittaa saapumisen ja lähdön paikkaan. Puhelin valvoo paikan ympärille piirrettyä aluetta, eikä sijaintia lähetetä eikä tallenneta: kotiin tulee vain «kotona» tai «poissa».
- Jokaisesta puhelimesta tulee `device_tracker.klevra_<id>` (home/not_home). Sen voi liittää Home Assistantin henkilöön ja käyttää omissa automaatioissa.
- Paikan tila näkyy valintana `select.klevra_kotona_poissa`:
  - Kotona, kun joku on paikalla.
  - Poissa, kun viimeinenkin on lähtenyt ja lähtöviive on kulunut.
  - Tilan voi asettaa myös käsin, ja käsin asetettu tila pysyy, kunnes jonkun tila seuraavan kerran vaihtuu.
- Poissa-tilassa koti tekee valintojen mukaan seuraavat asiat: sammuttaa valot, laskee termostaatit poissaololämpöön, virittää Klevran hälyttimen Poissa-tilaan ja esilämmittää ennen paluuaikaa. Kotona-tilaan palatessa lämmitys palautuu.
- Toiminta tapahtuu kotona, joten se toimii myös palvelinkatkon aikana. Jokaisesta tilan muutoksesta tulee tapahtuma `klevra_kotipoissa`.

## Uutta 1.24.1

- Hälytin: väärä koodi virittäessä tallennetaan heti, joten Home Assistantin uudelleenkäynnistys ei nollaa väärien yritysten laskuria.

## Uutta 1.24.0: Klevran oma hälytin

- **Tilat:** Kotona (pois päältä), Kuorisuoja (ovi- ja ikkuna-anturit) ja Poissa (kaikki anturit, myös liike).
- **Käyttäjät ja koodit:** jokaisella oma 4–8-numeroinen koodi. Koodi tallennetaan kotiin vain tiivisteenä.
  - Purku vaatii koodin, ja loki kertoo, kuka viritti tai purki.
  - Viisi väärää koodia lukitsee hälyttimen viideksi minuutiksi.
- **Viiveet:** poistumisviive ja ovien sisääntuloviive (oletus 30 s). Liike hälyttää heti.
- **Hälytys:** sireeni (enintään asetettu aika), Home Assistantin ilmoitus ja ilmoitus Klevra Home -sovellukseen.
- Näkyy Home Assistantissa hälytinpaneelina «Klevra hälytin».
- Asetukset tehdään Klevra Home -sovelluksessa. Toimii kotona myös nettikatkossa.
- Ei sertifioitu murtohälytin.

## Uutta 1.23.0: oppiva kylpyhuoneen puhallin

- Puhallin oppii kylpyhuoneen tavallisen kosteuden (perustaso) ja käynnistyy, kun:
  - kosteus nousee selvästi sen yli, tai
  - kosteus nousee äkillisesti (esim. suihku alkaa).
- Puhallin sammuu, kun kosteus on laskenut lähtötasolle ja lasku on tasaantunut. Enimmäisajan jälkeen se pitää tauon.
- Sauna: valinnainen lämpöanturi. Saunan aikana puhallin odottaa, ja sen jälkeen se kuivaa tilan.
- Toistuvat suihku- ja saunahetket opitaan vuorokaudenajan mukaan.
- Kaikki toimii kotona, myös nettikatkossa. Jokainen anturin muutos arvioidaan heti.
- Home Assistantiin päivittyvät `sensor.klevra_puhallin_<id>_perustaso` ja `_tila`.
- Puhaltimen asetukset tehdään Klevra Home -sovelluksessa (Ulkovalaistus → Puhaltimet).

## Uutta 1.22.0

- **Lampun teho sovelluksesta.** Laitteelle, jolla ei ole omaa energiamittausta, voi antaa tehon (W) Klevra Home -sovelluksessa. Silta laskee arvioidun tehon ja energian päälläoloajasta, kuten 1.16.0:sta lähtien. Ennen tämä onnistui vain Home Assistantin asetuksista (Määritä → Laitteiden tehot).
  - Teho 0 poistaa arvion.
  - Tallennus tulee voimaan noin 10 sekunnissa, kun silta latautuu uudelleen.

## Uutta 1.21.0: automaatioiden muokkaus

- Klevran kirjoittamat automaatiot voi avata Klevra Homessa muokattavaksi: lomakkeen asetukset tallennetaan automaation kuvaukseen (`klevra-asetukset:`), ja Klevra lukee ne takaisin. Home Assistant ei tee kuvaukselle mitään.

## Uutta 1.20.0: laitehallinta, huoneet, henkilöt ja painikkeet

- **Laitteen nimi, huone ja poisto Klevra Homesta** kaikille laitteille. Poisto tehdään laitteen integraation omalla poistolla (esim. Zigbee-laite poistuu verkosta); jos integraatio ei salli poistoa, mitään ei poisteta.
- **Huoneet ja kerrokset:** luonti, nimen ja kerroksen muutos sekä poisto (Home Assistantin alueet).
- **Lähetetään myös:** henkilöt (kotona/poissa), apurit (input_number, input_select, input_button), ajastimet, Home Assistantin omat automaatiot (käytössä/pois ja ajo) ja painikkeiden event-entiteetit.
- 🔒 **Sijainti ei lähde kotoa:** GPS-koordinaatit (latitude, longitude, tarkkuus, korkeus, suunta, nopeus) riisutaan kaikilta entiteeteiltä ennen lähetystä. Klevra näkee vain «kotona/poissa».
- **Laukaisin «painallus»:** automaatio käynnistyy painikkeen painalluksesta, valinnaisesti tietystä tyypistä (esim. tuplapainallus).

## Uutta 1.19.0: automaatiot huoneittain

- Klevran automaatioiden luettelo kertoo nyt myös, mitä laitteita kukin automaatio koskee. Klevra Home näyttää automaation Automaatiot-välilehdellä ja jokaisessa huoneessa, jonka laitteita se ohjaa tai jonka anturista se käynnistyy.

## Uutta 1.18.0: kytkimen kanava suoraan valoon

- **Kytkin valon alle Klevra Homesta:** valitse valo (esim. kattovalaisin), sitten Zigbee-kytkin ja sen kanava (4-kanavaisessa painikkeessa 1–4). Klevra tekee Zigbeen suoran sidonnan (Bind): kanavan päälle/pois ja himmennys menevät suoraan valolle.
- Sidonta toimii myös, kun Home Assistant on pois päältä, ja molemmat laitteet pysyvät Home Assistantissa (ei Touchlinkiä). Muut kanavat jäävät vapaiksi automaatioille.
- Vaatii ZHA:n (Zigbee Home Automation). Paristokytkin nukkuu: paina sen painiketta juuri ennen sidontaa.

## Uutta 1.17.0: laiteryhmät

- **Ryhmät Klevra Homesta:** esimerkiksi «Ilta» = terassin, pihan ja pihatien valot. Ryhmä näkyy Home Assistantissa kytkimenä (`switch.ilta`): päälle/pois ohjaa kaikkia jäseniä, ja tila on «päällä», kun yksikin jäsen on päällä.
- Ryhmän voi valita mihin tahansa Klevran ajastukseen tai vahtiin kuten yksittäisen laitteen. Ajastus ajetaan kotona myös nettikatkossa, ja jäsenten muutos ei vaadi ajastusten uudelleentekoa.
- Jäseniksi kelpaavat valot, kytkimet, puhaltimet ja input_boolean-apurit (enintään 20, ryhmiä enintään 30). Jos olet rajannut jaettavat laitteet, ryhmään voi valita vain jaettuja laitteita; ryhmä itse jaetaan aina.
- Ryhmät tallentuvat Home Assistantiin (`.storage/klevra.ryhmat`) ja säilyvät uudelleenkäynnistyksen yli.

## Uutta 1.16.0: kulutusarvio laitteille ilman energiamittausta

- **Laitteiden tehot:** Asetukset → Laitteet ja palvelut → Klevra Home → **Määritä → Laitteiden tehot**. Valitse laite (valo, pistorasia, puhallin…) ja anna sen teho watteina. Teho 0 poistaa arvion.
- Silta luo laitteelle kaksi anturia: **arvioitu teho** (W; himmennetty valo kirkkauden suhteessa, pois = 0) ja **arvioitu energia** (kWh, kertyy päälläoloajasta ja säilyy uudelleenkäynnistyksen yli). Ne näkyvät Home Assistantin energiapaneelissa ja Klevra Homessa laitteen ja huoneen kulutuksena.
- Tuntematon tila (ei tavoitettavissa) lasketaan 0 W:ksi: kulutusta ei keksitä.

## Uutta 1.15.0 (sillan uusi versio, erä 1)

- **Uudet laitelajit:** skenet ja skriptit (käynnistys), robotti-imurit, venttiilit, ilmankostuttimet, sireenit ja ruohonleikkurit. Klevra Home näyttää ne, kun palvelin tukee niitä. Vanha palvelin ohittaa ne.
- **Kerrokset ja tunnisteet:** huoneen kerros ja laitteen tunnisteet (labels) kulkevat Klevraan, joten näkymän voi ryhmitellä kerroksittain.
- **Jaettavat laitteet:** Asetukset → Laitteet ja palvelut → Klevra Home → **Määritä**. Valitse laitteet, jotka näkyvät Klevrassa. Tyhjä valinta = kaikki tuetut laitteet, kuten ennen. Valitsematonta laitetta ei lähetetä eikä ohjata.
- **Yksikkötestit** (`tests/`, GitHub Actions «Testit»).

## Asennus

### 1. Lisää tietovarasto Marketplaceen (entinen HACS)

**Home Assistant 2026.11 tai uudempi:** HACS on sisäänrakennettu nimellä **Marketplace**
(erillistä HACSia ei asenneta, ja vanha `custom_components/hacs` estetään). Avaa
**Marketplace → ⋮ → Mukautetut tietovarastot**. Valikon nimet voivat vaihdella versioittain.

**Vanhempi Home Assistant:** **HACS → Integraatiot → ⋮ → Mukautetut tietovarastot**.

Klevra Home -levykuvassa (Raspberry Pi) lisäosa on valmiiksi asennettuna, eikä tätä vaihetta tarvita.

| | |
|---|---|
| Tietovarasto | tämän repon osoite |
| Luokka | Integration |

🔴 **Repon on oltava JULKINEN.** Marketplace/HACS ei näe yksityisiä repoja: se hakee tiedot
`api.github.com`-rajapinnasta, joka vastaa yksityiselle repolle **404** silloinkin kun
olet itse sen omistaja. Virhe näyttää tältä:

```
GitHub returned 404 for https://api.github.com/repos/<omistaja>/<repo>
```

Se ei tarkoita että osoite olisi väärin — se tarkoittaa että repo on yksityinen.

### 2. Asenna

Etsi **Klevra Home** → **Lataa** → käynnistä Home Assistant uudelleen.

### 3. Yhdistä

**Asetukset → Laitteet ja palvelut → Lisää integraatio → Klevra Home**

Liitä siltatunnus. Löydät sen sovelluksesta:
**Kodin asetukset → 🏠 Home Assistant**. Samalta sivulta saat palvelimen osoitteen
valmiina.

Tunnus tarkistetaan heti: jos se on väärä, se kerrotaan dialogissa — ei tuntia
myöhemmin lokissa.

### 🪪 Vaihtoehto: liittyminen ilman tätä dialogia (1.4.0)

Klevra HUB -laite liittyy **itse**, eikä kukaan avaa Home Assistantia. Ketju on:
QR-koodi Klevra-sovelluksessa → Klevran palvelu → laite saa siltatunnuksen → tämä
integraatio huomaa sen ≤ 10 s ja luo asennuksen itse.

Kortille kirjoitetaan tämä kansio ja `configuration.yaml`:iin **yksi rivi**:

```yaml
klevra:
```

Rivi on tyhjä tarkoituksella: tunnusta ei ole olemassa kortin kirjoitushetkellä.
Tunnus luetaan ympäristömuuttujasta `KLEVRA_TUNNUS` tai tiedostosta
`/config/klevra-liitos.json` (myös `/share/klevra/liitos.json`,
`/data/klevra-liitos.json`), ja se **pyyhitään levyltä** heti kun asennus on
syntynyt. Tunnusta ei kirjoiteta lokiin.

Koko ketju, kortin rakenne ja mikä siitä on vielä tekemättä:
[`doc/KLEVRA-HUB-KORTTI.md`](https://github.com/nikokuikka-sys/laskuhelposti/blob/main/doc/KLEVRA-HUB-KORTTI.md).

---

## Tämä ei korvaa Ohjaamo-integraatiota

Klevra ja Ohjaamo ovat eri tuotteita, ja niillä on **omat integraationsa, omat
tunnuksensa ja omat palvelimensa**. Ne voivat olla asennettuina yhtä aikaa samaan
Home Assistantiin eivätkä häiritse toisiaan.

| | Ohjaamo | Klevra Home |
|---|---|---|
| Integraation tunnus | `ohjaamo` | `klevra` |
| Otsake | `X-Ohjaamo-Silta` | `X-Klevra-Silta` |
| Attribuutit | ei lähetetä | lähetetään |
| Komennot | neljä avainta | palvelu + tiedot, domainkohtainen lista |
| Kysely | 30 s kiinteä | pitkä kysely, vastaus heti |

---

## Turvallisuus

**Mitä tämä lähettää:** entiteettien tilat, nimet, huoneet ja attribuutit —
vain niistä laitelajeista jotka Klevra osaa näyttää. Ei kuvia, ei soittolistoja,
ei pääsytokeneita.

**Mitä tämä suorittaa:** vain palvelukutsuja, jotka ovat integraation omalla
**domainkohtaisella sallitulla listalla** (`const.py`). Vapaa palvelukutsu olisi
etäkomentorivi kodissa — `shell_command` ja `hassio.host_reboot` ovat myös
palveluita. Lisäksi:

- palvelun domainin on vastattava entiteetin domainia, joten
  `climate.set_temperature` ei voi osua vedenlämmittimeen
- `entity_id` asetetaan **paikallisesti** komennon entiteetistä, joten yksi komento
  ei voi osua koko kotiin (`entity_id: all`)
- `device_id`, `area_id` ja `label_id` eivät kulje palvelimelta läpi

**Tunnuksen voi perua milloin tahansa** sovelluksesta. Perumisen jälkeen lisäosa saa
401:n, lopettaa lähettämisen ja kertoo lokissa mistä uusi tunnus haetaan.

---

## Vianetsintä

| Oire | Syy |
|---|---|
| `GitHub returned 404` HACSissa | repo on yksityinen — ks. yllä |
| «Tunnus ei kelvannut» | tunnus kopioitui vajaana, tai se on peruttu sovelluksesta |
| «Palvelin ei vastannut» | palvelimen osoite väärin; kopioi se sovelluksen sivulta |
| Laitteet näkyvät mutta eivät ohjaudu | käytössä on **vain luku -testitunnus**, joka ei saa komentoja |
| Laite näkyy lukemana jota ei voi ohjata | laite ei kerro kykyjään; katso sen attribuutit Home Assistantin kehittäjätyökaluista |

---

## Klevra Home Pi -levykuva (Raspberry Pi 5 / 4)

*Home Assistant valmiiksi asennettuna.*

Valmis muistikorttikuva: Home Assistant OS, jossa tämä integraatio on valmiina
(HACS on HA 2026.11:stä alkaen sisäänrakennettu nimellä Marketplace).
Kuvassa ei ole tunnusta eikä salasanaa, vaan Klevra-sovellus ottaa laitteen haltuun lähiverkossa.
Kuvat ovat ladattavissa GitHub-julkaisusta `levykuva-v…` zip-muodossa.

- Asennusohje: [levykuva/OHJE.md](levykuva/OHJE.md)
- Selvitys ja tila: [levykuva/TILANNE.md](levykuva/TILANNE.md)
- Haltuunotto sovelluksella: [levykuva/HALTUUNOTTO.md](levykuva/HALTUUNOTTO.md)
- Rakennus ja QEMU-koe: `.github/workflows/levykuva.yml`
