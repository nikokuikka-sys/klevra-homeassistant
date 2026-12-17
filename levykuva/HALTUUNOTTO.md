# Ehdotus: uuden laitteen haltuunotto Klevra-sovelluksella

Tila: ehdotus Home 1:lle. iOS-toteutus tulee myöhemmin Home-koodareilta.

Lähtökohdat (Nikon hyväksymä tunnusmalli 16.12.2026):
- Kuvassa ei ole kiinteää tunnusta eikä salasanaa.
- Jokainen laite saa oman satunnaisen pääkäyttäjän salasanan.
- Salasana näkyy vain omistajalle sovelluksessa (Keychain).
- Klevra-avaimet ja sillan tunnus liitetään haltuunotossa. Kuvassa niitä ei ole.

Rajapinnat on tarkistettu HA Coren lähdekoodista (`components/onboarding/views.py`).
`levykuva/kokeile_ha.py` ajaa vaiheet 2–4 Actionsissa joka kuvalle.

## Vaiheet

### 1. Löytäminen lähiverkosta
- **mDNS/Bonjour:** HA ilmoittaa palvelun `_home-assistant._tcp`. TXT-tietueissa ovat
  `base_url`, `internal_url`, `version`, `uuid` ja `requires_api_password`.
  iOS: `NWBrowser(for: .bonjour(type: "_home-assistant._tcp", domain: nil))`.
  Info.plist tarvitsee avaimet `NSLocalNetworkUsageDescription` ja `NSBonjourServices`.
- Varalla `http://homeassistant.local` (portti 80) tai IP-osoitteen syöttö käsin.
- Landingpage-vaiheessa (HA Core latautuu) mDNS-ilmoitusta ei välttämättä vielä ole.
  Sovellus näyttää silloin «Laite valmistelee, 10–20 min» ja kysyy osoitetta
  `http://homeassistant.local/api/onboarding` 5 sekunnin välein.

### 2. Onko laite vapaa?
`GET /api/onboarding` (ei tunnistautumista):
- `[{"step":"user","done":false}, …]` → **vapaa**, jatka heti vaiheeseen 3.
- `user` on `done:true` → laitteella on jo omistaja. Sovellus ei yritä mitään vaan
  näyttää «Laite on jo otettu käyttöön». Jos omistaja ei ollut sovellus itse, ohje
  kehottaa kirjoittamaan kortin uudelleen.
- **302** (landingpage ohjaa osoitteeseen ilman porttia; ohjausta ei seurata), muu vastaus,
  404 tai yhteysvirhe → HA Core ei ole vielä valmis, odota.
- **Portti 80 on oletus (varmistettu oikealla Raspberryllä):** QEMU-kokeessa
  (HAOS 18.4, HA Core 2026.12.2) Core vastasi portissa 8123 jokaiseen pyyntöön
  307-ohjauksella samaan polkuun ilman porttia. Kaikki onboarding-vaiheet onnistuivat
  portissa 80, ja portin 8123 yhteys katkesi onboardingin jälkeen. Oikea Pi 4 -koe
  17.12.2026 (levykuva-v1.1.0) vahvisti tämän: konsoli näyttää «Home Assistant URL:
  http://homeassistant.local», landingpage vastaa portissa 80, ja :8123 ohjautuu porttiin 80.
  Sovellus käyttää siksi suoraan osoitetta `http://<laite>/`. Varmuuden vuoksi se seuraa
  307/308-ohjausta samaan isäntään (metodi ja runko säilyvät, URLSession tekee tämän
  oletuksena) ja jatkaa ohjauksen osoitteessa.

### 3. Omistajan luonti
- Salasana: 32 satunnaista tavua (`SecRandomCopyBytes`), base64url. Se tallennetaan
  **Keychainiin ennen pyyntöä**, avaimena laitteen `uuid` (mDNS:stä) tai osoite.
  Näin salasana ei katoa, jos sovellus kaatuu kesken.
- `POST /api/onboarding/users` (JSON, ei tunnistautumista):
  `{"name":"<omistajan nimi>","username":"<esim. etunimi pienillä>","password":"…",
    "client_id":"http://<laite>/","language":"fi"}`
- 200 → `{"auth_code":"…"}`.
- **403 «User step already done»** → joku ehti ensin. Poista salasana Keychainista ja
  näytä varoitus, eikä laitteeseen luoteta (katso Turvallisuus).

### 4. Token ja loput onboardingista
- `POST /auth/token` (form): `grant_type=authorization_code&code=<auth_code>&client_id=http://<laite>/`
  → `access_token` (30 min) ja `refresh_token`. Refresh token tallennetaan Keychainiin.
  Sovellus luo lisäksi pitkäikäisen tokenin WebSocketilla
  (`auth/long_lived_access_token`), jos sitä tarvitaan myöhemmin.
- `POST /api/onboarding/core_config` (Bearer). Sitä ennen sijainti, aikavyöhyke ja
  yksiköt (fi-FI, metrinen, EUR) asetetaan WS-komennolla `config/core/update`.
- `POST /api/onboarding/analytics` (Bearer), analytiikka pois oletuksena.
- `POST /api/onboarding/integration` (Bearer):
  `{"client_id":"http://<laite>/","redirect_uri":"http://<laite>/?auth_callback=1"}`.
  (client_id on tunniste. Koe käytti arvoa `http://<laite>:8123/`, ja vaihto onnistui portissa 80.
  Tärkeintä on käyttää samaa arvoa kaikissa kolmessa kutsussa.)

### 5. Klevra-integraatio ja silta
- Sovellus pyytää Klevra-palvelimelta **sillan tunnuksen** tälle kodille. Pyyntö tehdään
  sisäänkirjautuneena. QR-koodilla voi valita kodin tai liittää toisen omistajan tilin.
- `POST /api/config/config_entries/flow` `{"handler":"klevra"}` → lomake `user`.
- `POST /api/config/config_entries/flow/<flow_id>` `{"tunnus":"…"}` → `create_entry`.
  Tämän jälkeen integraatio ottaa yhteyden Klevraan ulospäin (pitkä kysely), eikä
  porttiohjausta tarvita.
- HACSia ei lisätä. HA 2026.11:stä alkaen se on sisäänrakennettu Marketplace-integraationa,
  ja klevra päivittää itsensä ilman sitä. Marketplace jää valinnaiseksi (OHJE.md).

### 6. Valmis
- Sovellus näyttää omistajalle tunnuksen ja salasanan (kosketus/Face ID → näytä)
  sekä HA:n osoitteen.

### Ensimmäinen oikea haltuunotto (17.12.2026 klo 15.57) ✔
(Home 8:n raportti)
- Laite ja ympäristö: Raspberry Pi 4, levykuva-v1.1.0, kotiverkko 192.168.1.0/24 (laite
  192.168.1.106). Sovellus Klevra Home build 1121 (1.45.0).
- Kulku: Liitokset → «Ota uusi Home Assistant -laite käyttöön» → paikka → löytö →
  «Ota laite käyttöön» → Valmis («Laite on käytössä ja liitetty Klevraan»).
- Osoitteeksi tallentui http://homeassistant.local (portti 80; :8123 ohjaa 307:llä, ja
  client_id lukitaan ohjauksen jälkeen, ks. vaihe 4). Käyttäjätunnus on klevra.
- Havainnot ja korjaukset (klevra-home iOS-PR #670): «Kopioi salasana» näkyy aina. Lisäksi
  .local-nimen IPv4 selvitetään haltuunoton jälkeen ja tallennetaan osoitteen rinnalle, koska
  kaikki verkot eivät välitä .local-nimiä.
- Vuokralaite (lisäosa 1.84.0): haltuunotto kysyy `GET /api/klevra/laite` ennen varattu-tilaa
  ja ohjaa lunastettavan laitteen QR-lunastukseen (klevra-home #654).

## Turvallisuus ja aikaikkuna

- **Ikkuna aukeaa**, kun HA Core vastaa ensimmäisen kerran kutsuun `/api/onboarding`
  (5–20 min virran kytkemisestä; QEMU-koe mittaa tämän). **Ikkuna sulkeutuu**
  ensimmäiseen onnistuneeseen kutsuun `POST /api/onboarding/users`. Sen jälkeen HA
  palauttaa 403, eikä toista omistajaa voi luoda onboardingin kautta.
- Ikkunan aikana kuka tahansa samassa lähiverkossa voi luoda omistajan ensin. Tavallinen
  HAOS toimii samoin. Laitekohtaista salaisuutta ei voi lisätä, koska kaikille jaetaan
  sama zip, eikä Raspberryssä ole näyttöä.
- Riskiä pienennetään näin:
  1. Sovellus kysyy tilaa 5 s välein ja tekee vaiheen 3 heti, jolloin ikkuna on
     käytännössä sekunteja.
  2. Sovellus tunnistaa, jos joku muu ehti ensin (403 ilman omaa onnistumista), eikä
     silloin liitä siltaa. Klevran avaimet eivät siis koskaan päädy vieraan luomalle
     laitteelle.
  3. Ohje neuvoo käynnistämään laitteen vain kotiverkossa.
  4. Haltuunotto tehdään vain lähiverkossa (HTTP). Salasana ei kulje Klevran
     palvelimen kautta, eikä sitä tallenneta sinne.
- Jatkokehitys (ei tässä versiossa): laitekohtainen kertakoodi voidaan tuoda, jos kortit
  kirjoitetaan tehtaalla laitekohtaisesti. Tällöin boot-osiolle kirjoitetaan
  `klevra-koodi.txt` ja tarra, ja pieni integraatio estää onboardingin ilman koodia.

## Vaihe 2: kovennettu haltuunotto esiasennetulla lisäosalla? (selvitys 16.12.2026)

Pääkoodarin ehdotuksessa laite arpoo itse salasanan ja kertakoodin, ikkuna on 30 min
ja vain lähiverkosta, yrityksille on katto, ja itse allekirjoitetun TLS:n sormenjälki on
QR:ssä. Kysymys: voiko paikallinen lisäosa (`/mnt/data/supervisor/addons/local`)
käynnistyä ennen onboardingia ilman käyttäjää?

Lähde: home-assistant/supervisor, main 16.12.2026 (`supervisor/apps/manager.py`).
Supervisor kutsuu lisäosia nyt nimellä «apps», ja `addons.json` siirretään nimelle
`apps.json`.

**Tekninen vastaus: periaatteessa kyllä, mutta vain Supervisorin sisäisiä tiedostoja
väärentämällä. Sitä ei suositella.**
- Kansioon `addons/local` laitettu lisäosa näkyy vain kaupassa («Local add-ons»).
  Supervisor ei asenna sitä itse. Asennus vaatii API-kutsun (`/store/apps/<slug>/install`)
  Supervisor-tokenilla, ja tokenia saa vain HA Core tai kirjautunut käyttäjä.
- `AppManager.boot()` käynnistää vain asennetut lisäosat (`boot: auto`). Vaiheet ovat
  initialize, system ja services, ja ne ajetaan ennen Corea. Esiasennus vaatisi kaksi asiaa:
  1. `apps.json`-tiedoston, jossa lisäosan koko sisäinen konfiguraatio on valmiina.
     Muoto on dokumentoimaton ja muuttuu, kuten addons → apps -nimeäminen tänä
     vuonna osoittaa.
  2. Kontin levykuvan valmiiksi ladattuna Dockerin data-hakemistoon (dind ja containerd
     snapshotter, samoin kuin HAOS:n `create-data-partition.sh` tekee). Puuttuvaa kuvaa
     ei rakenneta automaattisesti: `repair()` ajetaan vain käskystä (`ha supervisor repair`).
- Kovennuksen varsinainen este ei ole tekninen. **Kaikki kuvat ovat identtisiä, eikä
  Raspberryssä ole näyttöä.** Laitteen arpoma kertakoodi tai TLS-sormenjälki ei voi
  kulkea omistajalle laitteen kautta. Ilman laitekohtaista tarraa tai tehtaalla
  kirjoitettua korttia omistaja ei näe koodia. Siksi «30 min, vain lähiverkko,
  yrityskatto» on yhä «ensimmäinen lähiverkossa voittaa», vain monimutkaisemmin.

**Päätösehdotus:** voimaan jää malli, jossa sovellus ottaa laitteen heti, ja 403 ilman
omaa onnistumista tarkoittaa, että laitteeseen ei luoteta (vaiheet 1–6 yllä).
Kovennettu malli otetaan esiin, jos kortit kirjoitetaan laitekohtaisesti, jolloin
koodi ja sormenjälki menevät boot-osiolle ja tarraan. Silloinkin kevyempi tapa on
`configuration.yaml`-tiedostossa ladattava pieni integraatio, ei Supervisor-lisäosa.
