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
- Varalla `http://homeassistant.local:8123` tai IP-osoitteen syöttö käsin.
- Landingpage-vaiheessa (HA Core latautuu) mDNS-ilmoitusta ei välttämättä vielä ole.
  Sovellus näyttää silloin «Laite valmistelee, 10–20 min» ja kysyy osoitetta
  `http://homeassistant.local:8123/api/onboarding` 5 sekunnin välein.

### 2. Onko laite vapaa?
`GET /api/onboarding` (ei tunnistautumista):
- `[{"step":"user","done":false}, …]` → **vapaa**, jatka heti vaiheeseen 3.
- `user` on `done:true` → laitteella on jo omistaja. Sovellus ei yritä mitään vaan
  näyttää «Laite on jo otettu käyttöön». Jos omistaja ei ollut sovellus itse, ohje
  kehottaa kirjoittamaan kortin uudelleen.
- Muu vastaus, 404 tai yhteysvirhe → HA Core ei ole vielä valmis, odota.

### 3. Omistajan luonti
- Salasana: 32 satunnaista tavua (`SecRandomCopyBytes`), base64url. Se tallennetaan
  **Keychainiin ennen pyyntöä**, avaimena laitteen `uuid` (mDNS:stä) tai osoite.
  Näin salasana ei katoa, jos sovellus kaatuu kesken.
- `POST /api/onboarding/users` (JSON, ei tunnistautumista):
  `{"name":"<omistajan nimi>","username":"<esim. etunimi pienillä>","password":"…",
    "client_id":"http://<laite>:8123/","language":"fi"}`
- 200 → `{"auth_code":"…"}`.
- **403 «User step already done»** → joku ehti ensin. Poista salasana Keychainista ja
  näytä varoitus, eikä laitteeseen luoteta (katso Turvallisuus).

### 4. Token ja loput onboardingista
- `POST /auth/token` (form): `grant_type=authorization_code&code=<auth_code>&client_id=http://<laite>:8123/`
  → `access_token` (30 min) ja `refresh_token`. Refresh token tallennetaan Keychainiin.
  Sovellus luo lisäksi pitkäikäisen tokenin WebSocketilla
  (`auth/long_lived_access_token`), jos sitä tarvitaan myöhemmin.
- `POST /api/onboarding/core_config` (Bearer). Sitä ennen sijainti, aikavyöhyke ja
  yksiköt (fi-FI, metrinen, EUR) asetetaan WS-komennolla `config/core/update`.
- `POST /api/onboarding/analytics` (Bearer), analytiikka pois oletuksena.
- `POST /api/onboarding/integration` (Bearer):
  `{"client_id":"http://<laite>:8123/","redirect_uri":"http://<laite>:8123/?auth_callback=1"}`.

### 5. Klevra-integraatio ja silta
- Sovellus pyytää Klevra-palvelimelta **sillan tunnuksen** tälle kodille. Pyyntö tehdään
  sisäänkirjautuneena. QR-koodilla voi valita kodin tai liittää toisen omistajan tilin.
- `POST /api/config/config_entries/flow` `{"handler":"klevra"}` → lomake `user`.
- `POST /api/config/config_entries/flow/<flow_id>` `{"tunnus":"…"}` → `create_entry`.
  Tämän jälkeen integraatio ottaa yhteyden Klevraan ulospäin (pitkä kysely), eikä
  porttiohjausta tarvita.
- HACSia ei lisätä, koska klevra päivittää itsensä. HACS jää valinnaiseksi (OHJE.md).

### 6. Valmis
- Sovellus näyttää omistajalle tunnuksen ja salasanan (kosketus/Face ID → näytä)
  sekä HA:n osoitteen.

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
