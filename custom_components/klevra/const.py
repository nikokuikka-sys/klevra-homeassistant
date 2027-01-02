"""Klevra-sillan vakiot. Yksi lähde, jotta __init__ ja config_flow eivät eriydy."""

DOMAIN = "klevra"
# 🌐 1.91.4 (Niko 18.12.2026, domainsiirto): uudet asennukset api.klevra.io:hon. Sama palvelin kuin laskuposti.com, joten
# jo tallennettu Palvelin-kenttä toimii ennallaan eikä sitä muuteta.
OLETUS_PALVELIN = "https://api.klevra.io"

# Kysely- ja tarkistusreitit palvelimella. Nämä vastaavat src/routes/auto/silta.js:ää
# ja test/silta-sopimus.mjs vahtii, että ne pysyvät samoina molemmissa päissä.
POLKU_HAVAINNOT = "/api/silta/havainnot"
POLKU_TILA = "/api/silta/tila"
OTSAKE = "X-Klevra-Silta"
VARMUUS_VIIMEISIN = "klevra_varmuus_viimeisin"   # hass.data: pilvivarmuuden viimeisin lataus-yritys {tulos, syy, aika} (backup.py kirjoittaa, hallinta.py lukee)

# 🔴 PITKÄ KYSELY: kysely odottaa palvelimella, ja vastaus tulee heti kun komento
# saapuu. [Niko 13.11.2026: «lähettää aina signaalin ja kun vastaus tulee niin se
# tulee heti takaisin».] Jos palvelin ei tue odotusta, se vastaa heti ja väli
# putoaa takaisin OLETUS_VALIin — toiminta ei riko vanhaa palvelinta.
ODOTUS_S = 55
OLETUS_VALI = 5
VIRHE_KATTO_S = 300

# Attribuuttien katto per entiteetti. Ilman kattoa yksi kamera tai mediasoitin voi
# lähettää kymmeniä kilotavuja (soittolistat, lähdelistat) joka kierroksella.
ATTR_MERKKI_KATTO = 250
ATTR_MAARA_KATTO = 40

# 🔴 MITÄ LÄHETETÄÄN. Tyhjä suodatin = kaikki OHJATTAVAT ja MITTAAVAT domainit.
# Nämä valittiin siitä mitä Klevra Home osaa näyttää ja ohjata (src/services/alykoti.js
# TUETUT_DOMAINIT) — ei sen perusteella mitä Home Assistantissa sattuu olemaan.
KIINNOSTAVAT = (
    "sensor.",
    "binary_sensor.",
    "switch.",
    "light.",
    "climate.",
    "water_heater.",
    "number.",
    "select.",
    "button.",
    "fan.",
    "cover.",
    "lock.",
    "alarm_control_panel.",
    "camera.",
    "media_player.",
    # 📺 KAUKOSÄÄDIN [SALMI 18.11.2026, korjausehdotus #206]. Nikon Home
    # Assistantiin tekemä «Elisa Viihde» -kaukosäädin ei tullut Klevraan,
    # koska `remote.` puuttui tästä listasta. Mitattu, ei arvattu.
    "remote.",
    "input_boolean.",
    # 🌤 SÄÄENTITEETTI [SALMI 20.11.2026, Niko klo 09.10: «joka haetaan sää
    # tiedoistajen muutos siellä voisi olla jos ennustetaan lunta tai
    # vesisadetta tai tulee pakkasta»]. Ennustepohjat (pakkasvahdin ennakointi)
    # tarvitsevat sääentiteetin tunnuksen, ja käyttäjän on voitava VALITA se.
    # 🔴 Ilman tätä riviä pohjassa olisi valintalista ilman yhtään
    # vaihtoehtoa — nappi, joka ei tee mitä lupaa. Mitattu lukemalla
    # `valvontaAnturit`, ei oletettu.
    "weather.",
    # 🏠 SILLAN UUSI VERSIO, ERÄ 1 [Klevra Home -koodari 14.12.2026, Niko: «Klevra Home on Home
    # Assistantin etäohjauspaneeli … pystyy ohjaamaan kaikkia liitettyjä laitteita»]. Uudet lajit
    # (`docs/JARJESTELMAKUVAUS.md` klevra-home). Palvelin ohittaa lajit, joita se ei vielä tunne
    # (`alykoti.js` TUETUT_DOMAINIT), joten vanha palvelin ei rikkoudu.
    "scene.",
    "script.",
    "vacuum.",
    "valve.",
    "humidifier.",
    "siren.",
    "lawn_mower.",
    # ── 1.20.0 (Niko 14.12.2026, HA-aukkojen kohta 3): henkilöt, apurit, ajastimet, HA:n omat automaatiot, painikkeet ──
    "person.",
    "input_number.",
    "input_select.",
    "input_button.",
    "timer.",
    "automation.",
    "event.",
)

# 🔴 KOMENTOJEN SALLITUT PALVELUT, domainkohtaisesti.
#
# Vanha lisäosa (ha-komponentti/) sallii neljä avainta: tila, tavoite_c, kirkkaus,
# arvo. Se tarkoittaa, että värin, lukon, hälyttimen, kaihtimen, puhaltimen
# nopeuden tai laturin virran säätäminen EI mene läpi lainkaan — ja juuri niitä
# Niko pyysi 13.11. klo 20.46 («mahdollisimman laaja rajapinta»).
#
# Tässä on laaja mutta EI vapaa lista. Vapaa `hass.services.async_call` olisi
# yhtä kuin etäkomentorivi kodissa: `shell_command`, `hassio.host_reboot` ja
# `persistent_notification` ovat kaikki palveluita. Lista on domainkohtainen,
# jotta väärä pari (esim. climate.set_temperature water_heater-entiteetille)
# ei pääse läpi — se vika oli palvelimen puolella 10.11.2026.
SALLITUT = {
    "light": {"turn_on", "turn_off", "toggle"},
    "switch": {"turn_on", "turn_off", "toggle"},
    "input_boolean": {"turn_on", "turn_off", "toggle"},
    "fan": {"turn_on", "turn_off", "toggle", "set_percentage", "oscillate", "set_preset_mode"},
    "climate": {"set_temperature", "set_hvac_mode", "set_preset_mode", "set_fan_mode", "turn_on", "turn_off"},
    "water_heater": {"set_temperature", "set_operation_mode", "turn_on", "turn_off"},
    "cover": {"open_cover", "close_cover", "stop_cover", "set_cover_position", "set_cover_tilt_position"},
    "lock": {"lock", "unlock"},
    "alarm_control_panel": {"alarm_arm_away", "alarm_arm_home", "alarm_arm_night", "alarm_disarm"},
    "number": {"set_value"},
    "select": {"select_option"},
    "button": {"press"},
    "media_player": {
        "turn_on", "turn_off", "volume_up", "volume_down", "volume_set", "volume_mute",
        "media_play", "media_pause", "media_play_pause", "media_stop",
        "media_next_track", "media_previous_track", "select_source",
        # 🎵 HALLINTA 52 (Music Assistant): soittolistan toisto ja soittimien ryhmitys. Kentät rajataan
        # (`MEDIA_KENTAT`, hallinta.tarkista_kentat): vain Spotify- ja MA-kirjaston URIt, ei vapaita URL-osoitteita.
        "play_media", "join", "unjoin",
    },
    # Kaukosäädin: Elisa Viihde, Apple TV, Android TV. Vain napin painallus.
    "remote": {"send_command", "turn_on", "turn_off"},
    # ── Erä 1 (14.12.2026): skenet, skriptit, imurit, venttiilit, kostuttimet, sireenit, leikkurit ──
    # Skripti ja skene ovat käyttäjän omia HA:ssa: Klevra vain käynnistää ne, ei kirjoita niitä.
    "scene": {"turn_on"},
    "script": {"turn_on", "turn_off"},
    "vacuum": {"start", "pause", "stop", "return_to_base", "locate", "clean_spot", "set_fan_speed"},
    "valve": {"open_valve", "close_valve", "stop_valve", "set_valve_position"},
    "humidifier": {"turn_on", "turn_off", "toggle", "set_humidity", "set_mode"},
    "siren": {"turn_on", "turn_off", "toggle"},
    "lawn_mower": {"start_mowing", "pause", "dock"},
    # ── 1.20.0: käyttäjän omat apurit ja HA:n omat automaatiot (käytössä/pois ja ajo käsin) ──
    "input_number": {"set_value"},
    "input_select": {"select_option"},
    "input_button": {"press"},
    "timer": {"start", "pause", "cancel"},
    "automation": {"turn_on", "turn_off", "trigger"},
}

# 🔴 SIJAINTI EI LÄHDE KOTOA. [1.20.0] Henkilön ja laitteen GPS-koordinaatit ovat Home Assistantin attribuutteja; Klevra
# tarvitsee vain tiedon «kotona/poissa» (tila). Nämä riisutaan jokaiselta entiteetiltä ennen lähetystä.
SIJAINTI_ATTR = frozenset({"latitude", "longitude", "gps_accuracy", "altitude", "course", "speed", "vertical_accuracy"})

# 🔴 Nämä kenttänimet EI koskaan välitetä palvelukutsuun, vaikka palvelin ne
# lähettäisi. `entity_id` asetetaan aina paikallisesti komennon entiteetistä,
# jottei yksi komento voi osua koko kotiin (`entity_id: all`).
KIELLETYT_KENTAT = {"entity_id", "device_id", "area_id", "label_id"}

# 🎵 HALLINTA 52: palvelut, joiden KAIKKI kentät tarkistetaan (muut kentät → hylätään). Ilman tätä play_media
# soittaisi minkä tahansa URL-osoitteen kodin kaiuttimista, ja join liittäisi minkä tahansa entiteetin.
MEDIA_URI = r"^(spotify:(playlist|album|track|artist):[A-Za-z0-9]{10,40}|spotify://(playlist|album|track|artist)/[A-Za-z0-9]{10,40}|library://(playlist|album|track|artist|radio)/[A-Za-z0-9_-]{1,64}|radiobrowser://radio/[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12})$"
MEDIA_TYYPIT = ("music", "playlist", "album", "track", "artist")
MEDIA_JONO = ("play", "replace", "next", "add")
RYHMA_MAX = 10

# ═══════════════════════════════════════════════════════════════════════════
# 🛠 HALLINTAKANAVA [RANTA 17.11.2026, Niko klo 14.28]
#
# «päästään siirtämään kaikki laitteet pois homey ja siirtämään ne home
#  assistant kautta ohjattavaksi» — ilman että käyttäjä menee Home
# Assistantin omaan käyttöliittymään.
#
# 🔴 ERI KANAVA KUIN LAITEKOMENNOT. `SALLITUT` yllä on laitteen ohjausta
# (valo päälle). Tämä on Home Assistantin RAKENTEEN muuttamista (integraatio
# lisätään, laite nimetään). Ne pidetään erillään, jotta laitekomennon
# sallittu lista ei koskaan laajene «hallinnan nimissä».
#
# 🔴 NIMETYT TOIMINNOT, EI VAPAATA KUTSUA. Jokainen alla oleva on yksi
# Python-funktio `hallinta.py`:ssa. Palvelin ei voi pyytää mitään muuta.
# ── klevra-home #416 (Niko 16.12.2026: «lataisi vain uusimmat»): laite_historia, puhallin_historia ja energia_tunnit
#    hyväksyvät `jalkeen` (epoch s) → vain sen jälkeiset; vastaus kertoo käytetyn rajan (`jalkeen` / `alkaen_tunti`).
#    Vanha lisäosa ohittaa kentän ja palauttaa koko jakson, joten sovellus yhdistää vain rajan saatuaan.
#    🔴 VERSIONUMERO (LISAOSA_VERSIO / HALLINTA_VERSIO) ANNETAAN HOME 1:LTÄ ENNEN YHDISTÄMISTÄ.
# ── 1.71.0 (HALLINTA 48, Niko 16.12.2026 klo 22.35 «tunnistaa myös päivitykset ja tarjota niitä»): `paivitykset`-rivillä
#    prosentti, tiivistelmä, ryhmä, laite, huone ja laitteen entiteetit; `paivita_ohita`; `paivita` {varmuuskopio: false};
#    ilmoitus uudesta päivityksestä kerran per versio (paivitysvahti.py, silta: laji «paivitys»).
# ── 1.71.0 (HALLINTA 49, Niko 16.12.2026 klo 22.40 «sallia automaattiset päivitykset … käynnistyisi uudelleen»):
#    autopaivitys.py: ryhmät (Klevra, laitteet, sovellukset, HA), yöikkuna, esteet, odotus, yksi kerrallaan, loki.
# ── 🛍 1.73.0 (HALLINTA 51): sovelluskauppa (kauppa.py) [Niko 16.12.2026 ~22.20, Spotify Connect]:
#    kauppa, sovellus_tiedot, sovellus_kuvake, sovellus_asenna (yhteisö vain vahvistettuna), sovellus_kaynnista/_pysayta/_kaynnistys_auto.
# ── 🎵 1.74.0, HALLINTA 52 (Niko 16.12.2026, hyväksytty kysymyksestä: «Spotify-soittolista Elisa Viihde -soundbarissa»): Music Assistant
#    kaupan suosittelemana (kauppa.SUOSITELLUT + SUOSITELLUT_VARASTOT), integraatio `music_assistant` katalogiin,
#    media_player.play_media (vain Spotify- ja MA-kirjaston URIt), join/unjoin ja `musiikki_soittolistat`.
#    🔴 Numero Home 1:ltä ennen yhdistämistä (51 = sovelluskauppa).
# ── 1.75.0 (HALLINTA_VERSIO 54): teho_aseta hyväksyy kodinkoneen tila-anturin (sensor.*, #475) ──
# ── 🗑 HALLINTA 55 (klevra-home #464/#465, Niko 16.12.2026: «Minkä takia kaksi viimeistä ei voi poistaa»): `ha_automaatio_poista`
#    {automaatio_id} → Home Assistantissa tehty automaatio pois automations.yaml:sta roskakoriin («ha_<id>»); `automaatio_palauta`
#    palauttaa sen alkuperäisellä id:llä. Numero Home 1:ltä (55, koska 54 julkaistiin ensin versiossa 1.75.0).
# ── ☁️ HALLINTA 56 (klevra-home, Niko 17.12.2026 klo 7.35 «Hyväksyn»; Home 1 varasi 56 / 1.77.0): pilvivarmuuskopio.
#    backup.py = HA:n varmuuskopioagentti «Klevra-pilvi» (HA 2025.1+), pilvivarmuus.py = säilytys 7+4, avaimen X25519-salaus.
#    Toiminnot pilvivarmuus, _aseta, _nyt, _avain, _siirtoavain, _palauta.
# ── 🎵 HALLINTA 57 (Niko 17.12.2026 klo 7.49, video: «saisiko sen liitoksen toimimaan sovelluksesta käsin»): `musiikki_liita`
#    (taustatyö: varasto 300 s aikarajalla, asennus, käynnistys, integraation lisäys HA:n omasta löydöstä) ja `musiikki_tila`.
#    Numero Home 1:ltä (56 = pilvivarmuus); LISAOSA_VERSIO annetaan julkaisussa (1.78.0).
# ── 🔥 HALLINTA 59 (Niko 17.12.2026: «käsin tehty muutos keskeyttää pörssiohjauksen 2 tunniksi, minkä jälkeen ohjaus jatkuu»): lammitys_aikataulu tunnistaa käsin-muutoksen
#    (laite noudatti komentoa ja poikkeaa siitä myöhemmin) → tauko 2 h, käsin asetettua tilaa ei palauteta; `lammitys_aikataulu_tila` kertoo `tauko_asti` ja `tauko_syy`.
#    Ei uusia toimintoja. Numero Home 1:ltä (58 = vuokralaite); LISAOSA_VERSIO 1.80.0.
# ── 🔁 1.81.0 (HALLINTA 60, Home 3:n kodin luovutus erä 3 A, Home 1 17.12.2026 klo 11.38): sillan tunnuksen kierto.
#    Synkronointivastauksen `uusi_tunnus` → varmuustallenne + config entry → käyttöön (tunnuskierto.py). Ei uutta
#    hallintatoimintoa: palvelin tunnistaa tuen `lisaosa.hallinta >= 60` -kentästä. Tunnus ei koskaan lokiin.
# ── 🔑 HALLINTA 61 (Home 1 17.12.2026 klo 11.55, kodin luovutuksen turvahuomio; Home 1 varasi 61 / 1.82.0): pilvivarmuus_avain_vaihda
#    {julkinen} → uusi HA:n varmuuskopioavain, palautuu puhelimen X25519-avaimella salattuna. Vanhat kopiot vanhalle avaimelle.
#    LISAOSA_VERSIO annetaan julkaisussa. Avain ei koskaan lokiin.
# ── 🔄 HALLINTA 65 (Home 1 17.12.2026, levykuvan laitteet eivät päivity Marketplacella; 1.86.0): itsepaivita {versio, sha256}
#    lataa Klevran julkaisun liitteen (vain tämä repo, vain tagi, tiiviste pakollinen) ja vaihtaa integraation; itsepaivita_palauta
#    palauttaa edellisen. Varakopio /config/.klevra_paivitys (EI custom_componentsissa: HA lataisi sen). 1.100.0.
# ── 🔌 HALLINTA 68 (Home 1 18.12.2026, varattu Home 8:lle): shelly_asetukset – Shelly-laitteiden input-tyypit, in_mode ja laitteen omat
#    paikalliset toiminnot (Webhook.List / Gen1 actions) vain luettavaksi. URL:stä vain isäntä, metodi ja id/on/turn. 1.100.0.
# ── 📈 HALLINTA 72 (Home 6, Home 1 18.12.2026 klo 8.55: 70 Home 2, 71 Home 7, 72 tämä): anturi_historia – minkä tahansa numeerisen
#    entiteetin historia HA:n tallentimesta (tilastot mean/min/max tai change, muuten tilamuutokset). Havainnoissa `piilotettu`
#    (hidden_by) sekä laitteen `laite_versio` ja `laite_hw` laiterekisteristä. 1.100.0.
# ── 🔌 HALLINTA 77 (Home 10, Home 1 18.12.2026, 1.99.0): laite_kaytto – laite pois käytöstä tässä HA:ssa (disabled_by=user) ja
#    takaisin, vain pyydetyn integraation yksittäinen laite, radiot ja Klevra suojattu; `laitteet`-riveille poissa_kaytosta/poissa_syy.
# ── 📡 HALLINTA 78 (Home 9, Home 1 18.12.2026, SLZB-MR2 mökillä ei löytynyt): radio_kartoita hakee SMLIGHT SLZB:n kodin /24-aliverkosta
#    (laitehaku.hae_slzb: portit 6638/7638 auki + GET /ha_info kertoo mallin «SLZB…»), kun ehdokkaita ei ole tai `etsi: true`;
#    vastauksessa `lahiverkkohaku` {laitteet, skannattu, aliverkot} (None = ei haettu). Ei uutta toimintoa. 1.100.0.
#    1.101.0 (Home 9, Home 1 18.12.2026): radio_kartoita pudottaa vanhan osoitteen, kun sama MAC (/ha_info vs. HA:n unique_id)
#    vastaa uudesta osoitteesta; muille vastaamattomille ei_tavoitettavissa: true. Ei uutta toimintoa, HALLINTA pysyy 78:ssa.
#    1.102.0 / HALLINTA 79 (Home 10, Home 1 18.12.2026): Radio-opas – slzb_radiot, slzb_rooli_vaihda (vain vahvistettuna, ZHA-radio
#    vain poista_zha:llä, firmware vain SMLIGHTin katalogista), slzb_rooli_tila.
#    1.103.0 (HALLINTA 79, ei uutta numeroa; Niko 18.12.2026): etäyhteyden osoite voi olla myös <tunnus>-koti.klevra.io (owella.io rinnalla).
#    1.104.0 / HALLINTA 80 (Home 2, Home 1 18.12.2026): matter_verkko – Matter-solmun verkko (Thread-verkon nimi, tyyppi, rooli), vain luku.
#    1.105.0 / HALLINTA 81 (Home 9 + Home 8, Home 1 18.12.2026): kamera_tapahtumat – event-entiteetin tapahtumat (aika + laji) HA:n tallentimesta, vain luku;
#    loydetyt: Shellyn oma laitenimi lähiverkosta (`laitenimi`, ei omaa numeroa). Numero 81 (ei 82): 81 jäi käyttämättä, ei aukkoa.
#    1.106.0 / HALLINTA 82 (Home 7, Home 1 18.12.2026): lataus_aikataulu – HA-laturin (EVE01) älylataus paikallisesti ≤ 6 h, palautus ja käsin-ohitus.
# ── 1.112.0 (HALLINTA 86, ei uusia toimintoja; Home 7 #174, Home 1 19.12.2026): repon siirron valmistelu – oma repo tunnistetaan
#    sekä nimellä R7media/klevra-homeassistant että nikokuikka-sys/klevra-homeassistant; itsepäivitys uudesta osoitteesta ensin.
#    1.113.0 / HALLINTA 87 (Home 4, Home 1 19.12.2026): ei uusia toimintoja; HACS_KATALOGI + R7media/klevra-lksystems
#    (Klevran LK-haara, domain lksystems). Palvelin tarjoaa haaraa vasta tästä versiosta, vanhemmille angoyd/ha-lksystems.
#    1.114.0 / HALLINTA 87 (Home 8 #178, Home 1 19.12.2026): ei uusia toimintoja; shelly_tuo tukee HA:n uutta Shelly-lomaketta
#    (user-valinta → manual → user_manual + host) ja palauttaa jo_loydetty, kun HA:lla on jo löydetty flow samalle laitteelle.
#    1.115.0 / HALLINTA 89 (Home 5 #180 + Home 4, Home 1 19.12.2026): kerros_tallenna, kerros_poista, kerros_jarjesta (HA:n
#    floor-rekisteri, ylin kerros saa suurimman tason); flow_aloita: puuttuva integraatio → integraatio_ei_asennettu. 88 on varattu
#    Home 8:n Gen2-kiinteälle IP:lle (ei vielä julkaistu), joten numero hyppää 87 → 89 tarkoituksella.
#    1.116.0 / HALLINTA 90 (Home 8 #181 + Home 7 #182, Home 1 19.12.2026): shelly_kiintea_ip (Gen2+ kiinteä osoite ja paluu
#    DHCP:hen, varmistus uudesta osoitteesta); amina_quirk_tila.kaytossa (HA käynnistynyt quirkin asennuksen jälkeen).
#    1.117.0 / HALLINTA 91 (Home 4, Home 1 19.12.2026): lk_vaihda – vanha LK Systems (angoyd) vaihdetaan Klevran haaraan
#    (R7media/klevra-lksystems) varmuuskopioineen; virheessä palautus. Niko hyväksyi haaran käyttöönoton 19.12.2026.
#    1.118.0 / HALLINTA 92 (Home 8 #186, Home 1 19.12.2026): shelly_tuo – osoite kodin ARP-taulusta MAC:lla, kun Shelly Cloud
#    ei kertonut osoitetta; vain yksiselitteinen yksityinen osoite, muuten ei_osoitetta (ei arvata).
#    1.119.0 / HALLINTA 93 (Home 4 #188, Home 1 19.12.2026): flow_aloita ja flow_jatka 30 s aikaraja; ylityksessä flow
#    perutaan ja tulee flow_aikaraja (diagnoosi ilman syötettä). Niko: LK-lisäys jäi «Lähetetään Home Assistantille…».
#    1.120.0 / HALLINTA 94 (Home 4 #191, Home 1 19.12.2026): integraatio_lataa_uudelleen (vain Klevran luettelon entry,
#    tilat setup_retry/setup_error/not_loaded) ja iot_class käynnistymättömien entryjen tilaan.
# ── 1.121.0 (HALLINTA_VERSIO 94, ei uusia toimintoja): lk_diagnoosi vaihe B ──
#    userid-claimin nimi ja rakennekoe tokenin userid:llä (#193). Ei arvoja tulokseen.
# ── 1.122.0 / HALLINTA_VERSIO 95: shelly_ble ja bthome_hyvaksy – Shellyn BLU-yhdyskäytävä ja BTHome-laitteiden hyväksyntä (Home 8, #190) ──
# ── 1.123.0 (HALLINTA_VERSIO 95, ei uusia toimintoja): heartbeat ei_kaynnissa – käynnistymättömät integraatiot automaattista diagnoosia varten (Home 4, #195) ──
# ── 1.124.0 (HALLINTA_VERSIO 95, ei uusia toimintoja): välitön autopäivitys (itsepaivitys.heti) ja yöpäivityksen HACS-restartin esteiden uusintatarkistus (Home 9, #197) ──
# 1.151.0 / HALLINTA_VERSIO 117 (Home 8): lampopiiri_aseta – paikallinen lämpöpiiri (rele + lämpöanturi, NC/NO, hystereesi, vähimmäisajat, jäätymissuoja 5 °C, anturivika → ylläpitosykli 15 min päällä / 45 min pois + ilmoitus), toimii ilman nettiä.
# 1.153.0 / HALLINTA_VERSIO 119 (Home 10 #267, Niko 21.12.2026): portti_8123_tila ja portti_8123_salli – portti 8123 rinnalle HA:n oikean portin viereen (HTTP-tietoinen välitys, oikea asiakas-IP X-Forwarded-Forissa; vain kun 127.0.0.1 on luotettu välityspalvelin).
# 1.153.6 / HALLINTA_VERSIO 120 (Home 8 #283): shelly_suora_luo, _tila_aseta, _muu_tila, _poista – Shelly-kytkin ohjaa Shelly-valoa suoraan kotiverkossa.
# 1.153.7 / HALLINTA_VERSIO 121 (Home 10 #292): tyhjat_laitteet_tila ja tyhjat_laitteet_siivoa – vain omistajan vahvistuksella.
# 1.153.7 / HALLINTA_VERSIO 121 (Home 8 #293): shelly_sammutusaika – Shellyn oma auto_off (valo sammuu ilman verkkoa ja HA:ta).
# HALLINTA_VERSIO 125 (Home 10, Niko 23.12.2026 klo 8.15): tilanne_ajastus_kirjoita, tilanne_ajastus_poista, tilanne_ajastus_sisalto, tilanne_ajastukset – ajastettu
#    tilanne on Home Assistantin oma automaatio, joka kutsuu palvelua klevra.aja_tilanne. 122–124 on varattu muille (Home 1).
# HALLINTA_VERSIO 126 (Home 10, Home 1 varasi 23.12.2026): vahti_kirjoita, vahti_kytke, vahti_poista, vahdit – palvelimen pakkas- ja kosteusvahti
#    on Home Assistantin oma automaatio, joka toimii ilman nettiä ja lisäosaa.
# HALLINTA_VERSIO 131 (Home 10 #325, julkaisu 24.12.2026): palo_kuittaa hyväksyy `halytys`-kentän ja vuoto_kuittaa.
# HALLINTA_VERSIO 132 (Home 9 #329, sama julkaisu): saunaohitukset – milloin saunatila piti automaation pois.
#    🔴 129 (käynnistystila, #318) ja 130 (automaatioiden tauko, #323) EIVÄT ole tässä julkaisussa: Home 1 antoi niille uudet numerot 133 ja 134,
#    ja palvelimen käynnistystilan portti nostetaan 133:een ennen julkaisua.
# HALLINTA_VERSIO 136 (Home 9, 24.12.2026, «Shellyjen kunto»; julkaisu ja versionumero Home 1:llä): shelly_analyysi {…, ajo?: 8 heksaa} → laitteelle
# verkko {lahetin, nimi, alue, sarja} (kirjaimet saman ajon ajan, ei osoitteita), itsekorjaukset {maara} (vahdin KVS-laskuri); ei_vastaa-laitteelle katkot (auki).
# HALLINTA_VERSIO 137 (Klevra Care / Home 9, 24.12.2026): automaatio_puuttuvat – rikkinäisten automaatioiden tunniste ja puuttuvien laitteiden määrä.
# HALLINTA_VERSIO 138 (Home 9, Home 1 varasi 24.12.2026): sijainti_aseta {latitude, longitude} ja sijainti_palauta {} → {asetettu, palautettavissa}.
#    Koordinaatteja ei palauteta eikä lokiteta; alkuperäinen sijainti jää kotiin talteen.
# Nopeusmittaus (nettinopeus_mittaa ja lisäosan tietojen `nettinopeus`) ei nosta numeroa: palvelin tunnistaa sen lisäosan versiosta (1.160.3).
#    🔴 Numerot 139 (kaynnistystila, laiteanturit) ja 141 (shelly_verkkokartta) ovat yhä julkaisematta. Suurempi numero
#    avaisi ne palvelimella ja sovelluksessa, vaikka koti ei osaa niitä.
#    HALLINTA_VERSIO 140 (Niko 1.1.2027, varattu): huonelammitys_tila, _rele, _huone ja _palaute – huonelämmityksen vaihe 1, näyttö ja palaute, ei ohjausta.
#    🔴 Numeroa EI nosteta: 139 on vielä julkaisematta, ja suurempi numero avaisi sen.
#    HALLINTA 141 on varattu kahdesti (shelly_verkkokartta ja kuormanhallinnan katko, 1.1.2027). Numero ei siksi kerro, kumpi on mukana.
# 🧩 OMINAISUUDET (1.187.0): lisäosa kertoo NIMILLÄ, mitä se osaa (`lisaosa.ominaisuudet` jokaisessa sillan kutsussa). Numero on kumulatiivinen: 141 väittäisi
#    myös, että 139 ja 140 ovat mukana. Nimi väittää vain itsensä. Uusi palvelimen portti tehdään nimestä; numero 138 pysyy, kunnes 139:n toiminnot on julkaistu.
#    Nimi lisätään tähän vasta, kun toiminto on tässä julkaisussa ja testattu. Nimeä ei poisteta eikä sen merkitystä muuteta.
HALLINTA_VERSIO = 138
OMINAISUUDET = (
    "huonelammitys",    # huonelammitys_tila, _rele, _huone, _palaute: näyttö ja palaute, ei ohjausta (varattu numero 140)
    "kuorma_katko",     # kuormanhallinnan asetukset eivät vanhene, kun palvelimesta ei kuulu; palvelun klevra.kuorma_pois (varattu numero 141)
    "kuorma_kello",     # kuorma_hallinta hyväksytään, vaikka laitteen kello on edellä (`kello_epaselva`)
    "vahti_viat",       # vahtilistan `viat`: laite, joka ei ole säännön mukaisessa tilassa tai ei vastaa
    # ── 1.188.0 ──
    "latauskirja",      # latauskirja_kuu, _aseta, _korjaus, _tuonti: laturin mittarin varttikirja kotona, ei ohjausta (varattu numero 142)
    "hintavarasto",     # hinnat_aseta, hinnat_tila, ennuste_aseta: pörssin varttihinnat ja ennuste kodin omassa varastossa (ennuste erillään julkaistuista)
    "polestar",         # auton kuusi tietoa peitettyinä, ei ohjausta; integraatio HACS_KATALOGIssa (autotiedot.py)
    "porssi_kotona",    # porssi_saannot, porssi_tila: lämmityksen ja käyttöveden pörssiohjaus lasketaan ja ajetaan kotona
    "alylataus_kotona", # alylataus_aseta ja porssi_tilan `lataus`: auton latauksen asetus ja laskenta. 🔴 EI ohjaa laturia
    # ── 1.189.0 ──
    "kone_kotona",      # kone_ajastus: kodinkoneen kertakäynnistyksen hetki lasketaan kotona; siirto vain ennallaan olevaan automaatioon ja käyttäjän luvalla
    "ehdotus_vahti",    # talo_asetus `vahti`: koti seuraa tuloilman muutosta vuorokauden ja palauttaa entisen asetuksen itse; toiminto ehdotus_vahti kertoo tilan
    "vaihekoe",         # vaihe_koe, _tila, _keskeyta: ohjattu koe «Tunnista vaihe» (vaihekoe.py); palvelimella lisäksi oma lippunsa
    "ajokirja_paivaraha",   # ajokirja_paivarahat, ajokirja_paivaraha_vastaa: päivärahaehdotus ajokirjan ajoista (paivaraha.py)
    "ajokirja",         # ajokirja_aseta, _tila, _kayttoon, _kuu, _merkitse, _lukitse, _poista, _paikat_kielto: matkamittarin lukemat kotona (varattu numero 144)
    # ── seuraava julkaisu ──
    "starlink",         # Starlink HALLINTA_KATALOGIssa: lomakkeen ohje, sijainti jää kotiin, antennin kytkimiä ja nappia ei ohjata (starlink.py)
    "kotiloki",         # toiminto kotiloki ja sillan vastauksen `kotiloki`: kodin vianhakutieto suljetussa muodossa, oletus pois (kotiloki.py).
    "laiteavain",       # lahi_laiteavain, lahi_laiteavain_poista: seinänäytön oma vain luku -avain kotiverkkoon; /lahi/tilat?luvut=1 (laiteavain.py, lahi.py)
    "nettiyhteys",      # upnp HALLINTA_KATALOGIssa: julkinen IP-osoite jää kotiin (nettiyhteys.py); katkot kirjataan kotona ja kerrotaan kentässä `yhteysketju` (yhteysketju.py)
)
HUONEEN_VALOT_OHITA_MAX = 50   # huoneen_valot: Varttivahdin ohitettavien valojen enimmäismäärä
# 1.125.0 (Home 4 #200): LK-diagnoosi vaihe D, rakenteen muoto ja nova-alustan kokeet (vain HTTP-koodit ja muoto).
# 1.126.0 (Home 4 #202): LK-diagnoosi, nova-kohdelista ja ketju kohteeseen (vain HTTP-koodit ja muoto).
# 1.127.0 (Home 4 #204, #205; Home 2 #206): LK-tulkinta uusi_alusta, venttiilin tuntematon tila ja kuittaamaton sulku, HA:n vanhentuvat laiterekisterikentät.
# 1.128.0 / HALLINTA_VERSIO 97 (Home 8 #208): shelly_kiintea_ip_ehdotus – kiinteän IP:n ehdotus laitteen omista tiedoista ja HA:n verkkotiedoista (vain luku). 96 jää käyttämättä.
# 1.129.0 / HALLINTA_VERSIO 97, ei uusia toimintoja (Home 8 #211): bthome_hyvaksy asettaa laitteelle samannimisen olemassa olevan HA-alueen Shelly Cloudin huoneesta (ei luo, ei ylikirjoita).
# 1.130.0 / HALLINTA_VERSIO 97, ei uusia toimintoja (Home 8 #213, Home 2 #214): bthome_hyvaksy laskee listan ulkopuoliset löydöt (vain määrät); nimeämis- ja aluekomennot omalla nopealla kaistalla ja heti-lähetys rekisterimuutoksen jälkeen.
# 1.130.1 / HALLINTA_VERSIO 97, ei uusia toimintoja (Home 8 #217): bthome_hyvaksy asettaa alueen vain samassa kierroksessa luodulle laitteelle, ei koskaan kumoa käyttäjän valintaa; asetus lokiin.
# 1.131.0 / HALLINTA_VERSIO 98 (Home 10 #216): kamera_kuva – kameran tilannekuva pyynnöstä (vain luku, ei tallenneta eikä lokiteta).
# 1.132.0 / HALLINTA_VERSIO 99 (Home 11 #220): vaihe_analyysi – laitteiden vaiheen tunnistus päämittarin vaihevirroista HA:n tallentimesta (vain luku).
# 1.133.0 / HALLINTA_VERSIO 100 (Home 5 #222): shelly_yhdista ja shelly_paivita_osoite (vahvistuksella) – jumiutuneen Shelly-yhteyden palautus; ipvahti tunnistaa loaded-tilaan jääneen entryn.
# 1.134.0 / HALLINTA_VERSIO 101 (Home 5 #224, Home 3): ehtolaji pimea_lux (lux | aurinko | kumpi, siirtymä laskuun), illuminance-anturien ja sun.sun:n jako; askel odota_tila – liikeohjauksen sammutusviive alkaa vasta, kun anturi on off (enintään 2 h).
# 1.134.1 / HALLINTA_VERSIO 101, ei uusia toimintoja (Home 10 #227): pilvivarmuuskopion perutun latauksen syykoodi palvelimelle.
# 1.134.2 / HALLINTA_VERSIO 101, ei uusia toimintoja (Home 7 #226, nouto-hanta-1219 V3): ensimmäisen yhteysvirheen jälkeen uusi yritys 1 s päästä (ennen 10 s); toisesta virheestä eksponentiaalinen tauko kuten ennen.
# 1.135.0 / HALLINTA_VERSIO 102 (Home 5 #228): päivityksen asennus odottaa tuloksen (syykoodit), rivillä asennettavissa ja asennus-tila; paivita_kaikki (peräkkäin, varatut ohitetaan fail-closed) ja paivita_era_tila.
# 1.136.0 / HALLINTA_VERSIO 103 (Home 9 #231): ha_historia – HA:n historia ja logbook kehittäjälokin vertailuun (vain muistiin, aikaväli rajataan recorderin säilytykseen).
# 1.137.0 / HALLINTA_VERSIO 104 (Home 11 #230): paikka_tila_aseta ja paikka_tila – suljettu paikka omistaa lämmön (Sulje/Avaa mökki), Kotona/Poissa ei koske termostaatteihin suljetussa paikassa.
# 1.137.1 / HALLINTA_VERSIO 104, ei uusia toimintoja (Home 5 #236, Home 6): lämminvesivaraajalle ei yleistä tehot-arviota, kun laskennallinen kulutus on käytössä; water_heaterin eco/electric ei ole «päällä».
# 1.137.2 / HALLINTA_VERSIO 104, ei uusia toimintoja (Home 7 #238): liike-, läsnäolo- ja occupancy-binary_sensorit kulkevat tilatyönnössä heti (sovelluksen välitön päivitys).
# 1.138.0 / HALLINTA_VERSIO 105 (Home 5 #240): päivitykset sisältää myös asennetut HACS/Marketplace-integraatiot (hacs:owner/repo, commit-versiot), paivita ja paivita_kaikki asentavat ne.
# 1.139.0 / HALLINTA_VERSIO 106 (Home 10 + Home 3): automaation toiminto {laji: huoneen_valot, huone|kerros, kyky onoff|kirkkaus, arvo, ohita?} – valot HA-alueen tai -kerroksen dynaamisella kohteella; Varttivahdin laitteet ohitetaan ajossa ja kirjataan lokikirjaan.
# 1.140.0 / HALLINTA_VERSIO 107 (Home 7): kytkinlaturin älylataus – lataus_aikataulu tyyppi "kytkin" ilman virta_entityä, jaksot ≥ 15 min, vaihtoväli ≥ 15 min, tuntematon tila → ei komentoja.
# 1.141.0 / HALLINTA_VERSIO 108 (Home 10, Home 1 20.12.2026): Musiikki-kortti ei jää jumiin – musiikki_tila kertoo tyo_alku, tyo_ika_s, vaihe_ika_s ja odottaa; integraation latausodotus 3 min (musiikki_integraatio_odottaa); taustatyön aikaraja 10 min samassa vaiheessa (musiikki_aikaraja, uusi yritys sallittu).
# 1.142.0 / HALLINTA_VERSIO 109 (Home 10, saunatilan liikevalo): paketin `alkutila: "pois"` (initial_state false), askel `automaatio_kytke {tunnus, paalle}` ja toiminto `automaatio_aja {tunnus}` – vain klevra_-automaatiot.
# 1.143.0 / HALLINTA_VERSIO 110 (Home 8): shelly_diagnoosi {laitteet[≤10]: {id, mac}} – vain luku: signaali (−60 dBm), pilvi, päivitys, käynnistys, tukiasema; ei MAC/IP/SSID/BSSID.
# 1.144.0 / HALLINTA_VERSIO 111 (Home 8): shelly_analyysi {laitteet[≤5]: {id, mac}} – vain luku: diagnoosi + HA-historia 7 vrk (katkot, RSSI-sensori) + HA-lokin luokat + yhdistävät löydökset; ei MAC/IP/SSID/BSSID.
# 1.145.0 / HALLINTA_VERSIO 112 (Home 10, Niko 20.12.2026): loydetyt_lisaa {flow_idt} ja loydetyt_lisaa_tila – «Lisää kaikki» taustalla, tila levylle, jatkuu käynnistyksen jälkeen jäljellä olevista ilman tuplia.
# 1.148.0 / HALLINTA_VERSIO 114 (Home 11): ehtolaji `paikka` {tila: suljettu|kaytossa} ja anturi binary_sensor.klevra_paikka_suljettu (toimii ilman palvelinta). 
# 1.146.0 (HALLINTA_VERSIO 112, ei uusia toimintoja): musiikki_tila.flow/ma/odottaa_syy – MA-käyttöönoton diagnostiikka (Home 10, #251)
# 1.147.0 / HALLINTA_VERSIO 113 (Home 10, Home 3, Niko 20.12.2026): media_kuva – soittimen kansikuva pienennettynä (≤ 150 kt, ei tallenneta) ja havaintoon media_duration, media_position, media_position_updated_at, app_name, media_album_name, kuva, kuva_v.
# 1.149.0 / HALLINTA_VERSIO 115 (Home 10, Home 3, Niko 20.12.2026): lähiverkko-ohjaus mediasoittimelle – lajit media_toisto (toista, tauko, edellinen, seuraava) ja media_aani (0–100, mykista, aanet); ei virtaa, play_media- eikä join-palveluja.
# 1.150.0 / HALLINTA_VERSIO 116 (Home 10, Home 2, Niko 20.12.2026): GET /api/klevra/lahi/tilat – lähiverkon tilojen luku samalla avaimella ja otsakkeella kuin POST; vain light, switch, fan, input_boolean, remote ja media_player; ?id=-rajaus, 256 kt:n katkaisu, `tilat: 1` versiovastaukseen.
# 1.152.0 / HALLINTA_VERSIO 118 (Home 10, Home 11, Niko 20.12.2026): skene_ajastus_aseta, skene_ajastus_poista, skene_ajastus_tila – tilanteiden (skenejen) ajastus paikallisesti: kello tai aurinko, viikonpäivät, loppu, yön yli, myöhästyneet >10 min vain kirjataan; ei lukon avausta, hälyttimen purkua eikä lämpöpiirejä.
# 1.152.1 (Home 10, Niko 21.12.2026, build 1201): `alueet` nopealle kaistalle ja alue_tallenna palauttaa kerroksen – huoneen kerroksen vaihto näkyy heti. Ei uutta HALLINTA-numeroa.
# 1.152.2 (Home 10, Niko 21.12.2026): hallintatehtävän tulokseen kesto_ms ja jonotus_ms (vain luvut) – noutoviiveen ja suorituksen erottelu. Ei uutta HALLINTA-numeroa.
# 1.152.3 (Home 8, Niko 21.12.2026): alalaite (via_device) perii emolaitteen alueen, kun omaa ei ole. Ei uutta HALLINTA-numeroa.
# 1.152.4 (Home 10, Niko 21.12.2026): lk_diagnoosi kertoo LK-kulutuksen ja mittauksen muodon (lk.kulutus, vain nimet ja tyypit). Ei uutta HALLINTA-numeroa.
# 1.152.5 (Home 10, Niko 21.12.2026): nimea_laite palauttaa huone, nimi ja ohittavia (laitteen huoneen vaihto näkyy sovelluksessa heti). Ei uutta HALLINTA-numeroa.
# 1.152.6 (Home 8, Niko 21.12.2026): nimea_laite vain_puuttuvat – Shelly BLU -anturit saavat Shelly Cloudin nimen ja huoneen; oma nimi ja asetettu huone säilyvät, aluetta ei luoda. Ei uutta HALLINTA-numeroa.
# 1.152.7 (Home 8, Niko 21.12.2026): havaintoon isanta_laite_id (via_device) – Shellyn kanava-alalaitteet ryhmitellään emolaitteen alle. Ei uutta HALLINTA-numeroa.
# 1.152.8 (Home 8, Niko 21.12.2026): havaintoon kanavanimi – Shellyn kanava-alalaitteen nimi laitteen omasta configista (paikallinen). Ei uutta HALLINTA-numeroa.
# 1.152.9 (Home 10, Niko 21.12.2026): tila ja laitteet nopealle kaistalle (asennettujen integraatioiden luku ei jää hitaiden tehtävien taakse). Ei uutta HALLINTA-numeroa.
# 1.153.0 (Home 10, Niko 21.12.2026): portti 8123 rinnalle (Shelly Wall Display), HALLINTA 119.
# 1.153.1 (Home 10 #270, Niko 21.12.2026): LK-diagnoosi rinnakkaiselle lukukaistalle + aikabudjetit (nova 40 s, kulutus 30 s); HACS-versio manifestista (#268); levykuvan :8123-tekstit (#269). Ei uutta HALLINTA-numeroa.
# 1.153.2 (Home 10 #272, Niko 21.12.2026): LK-diagnoosin verkkovirheeseen vaihe (kirjautuminen/kayttaja/nova) ja kesto_s. Ei uutta HALLINTA-numeroa.
# 1.153.3 (Home 10 #274, Niko 21.12.2026 klo 21.35): LK-diagnoosi poimii Cubic Securen tunnisteen kohteen mittauslistasta (vain yksi cubicsecure), kun integraatio ei ole käynnissä; arvo vain polkuun. Ei uutta HALLINTA-numeroa.
# 1.153.4 (Home 10 #277, Home 8 #276, Niko 21.12.2026 klo 22.06): LK-diagnoosin käyttäjähaun aikakatkaisu ei enää kaada nova- ja kulutuskokeita; Shelly-kanavan emo päätellään laitteen tunnisteesta, kun via_device puuttuu (uusi havainto kanava_nro). Ei uutta HALLINTA-numeroa.
# 1.153.5 (Home 1 #280, Home 3/Home 10 #279, Niko 21.12.2026 klo 23.04): puhaltimen hiljainen aika HA:n aikavyöhykkeellä, käsin sammutus pitää kunnes kosteus palautuu tai nousee äkillisesti; aikavyöhyke lisäosan tiedoissa; virhetauon tiheämmät portaat. Ei uutta HALLINTA-numeroa.
# 1.153.6 (Niko 22.12.2026): kaksi Klevra-merkintää → yhdet hallinnat ja yksi ohjaava silta (Home 4 #287); pilvivarmuuden uusinnat ja syykoodit (Home 5 #286), kopio ohjaavan sillan tunnuksella; johdannaisanturit lähdelaitteelle (Home 10 #288); puhallin: uusi suihku katkaisee tauon (#285); Easee ja Zaptec sallittu (#284); ViCaren translation_key (#282); vuoden historia kuukausittain.
# 1.153.7 (22.12.2026): tyhjien «Klevra Home» -laitteiden siivous omistajan vahvistuksella (Home 10 #292); Shellyn oma sammutusaika (Home 8 #293).
# 1.153.8 (Home 7 #299, 22.12.2026): lopetetun lämpöpiirin lämmitys kytketään pois palvelimen luvalla (Varttivahti ei ohjaa) ja tila luetaan takaisin.
# 1.153.9 (Home 5 #295, 22.12.2026): «Päivitä kaikki» ohittaa palvelimen varatut (Homen tai Varttivahdin ohjaamat) laitteet.
# 1.155.0 / HALLINTA_VERSIO 125 (Home 10 #312, Home 7 #313, Niko 23.12.2026): ajastettu tilanne on Home Assistantin oma automaatio; liike_selvitys kertoo, miksi valo ei syttynyt (HALLINTA 124).
# 1.156.0 / HALLINTA_VERSIO 126 (Home 10 #315): pakkas- ja kosteusvahti Home Assistantin automaatioina; ajastuksen alku («alkoi») ja kodin kello listassa,
# jotta palvelin tietää varmasti, onko epävarma hetki ajettu.
# 1.157.0 / HALLINTA_VERSIO 128: energian tuntihistoria suoraan Home Assistantista kotiverkossa ja sillan kautta (Home 10 #303, #305); suojattujen laitteiden
# virtaa ei katkaista kotonakaan (HALLINTA 127, #316).
# 1.157.1 (Home 10, Niko 23.12.2026): Thread-asennus valitsee olemassa olevan sarjaportin, jatkaa keskeneräisestä, kertoo vaiheen ja syyn ja valitsee
# ensisijaisen verkon; OTBR:n radiota ei koeta, ja vahti pysäyttää OTBR:n Zigbeen tai Z-Waven radiosta; käytössä olevaan radioon ei kirjoiteta (MAC);
# radion vaihto vaatii tuoreen varmuuskopion ja vastaavan uuden radion; ilmoitus kahdesta samannimisestä SLZB:stä. Ei uutta HALLINTA-numeroa.
# 1.157.2 (Home 10, Niko 23.12.2026): Zigbeen ja Z-Waven nimipolku lukitaan saman laitteen IP:hen (MAC, avoin yhteys, oikea verkko) ja seuraa MACia;
# varoitus, kun Z-Wave on väärässä ohjaimessa tai poikki; Thread-radio tunnistetaan laitteen roolista (#319). Ei uutta HALLINTA-numeroa.
# 1.157.3 (Home 10, Home 1 23.12.2026): radion lukitus yritetään ensimmäisen tunnin 5 min välein ja kerralla 10 min; Thread-asennus tarjoaa vain koneen
# omat vapaat sarjaportit, käyttää laitteen omaa OTBR:ää ja kertoo oman syyn, kun koneessa ei ole sarjaporttia. Ei uutta HALLINTA-numeroa.
# 1.158.0 (Niko 24.12.2026): kuormanhallinnan poisto ja vanheneminen eivät nosta laturin virtaa sokkona (#327); käsin käynnistetty puhallin saa käydä
# hiljaisena aikana 30 min, sovelluksen komennot tunnistetaan ja odotukset kirjataan (#328); palokuittaus vain nähdylle hälytykselle ja vuodon kuittaus
# (#325); anturihistorian 30 vrk tunneittain (#326); saunatilan keskeyttämät automaatiot kirjataan (#329).
# 1.158.1 (Niko 24.12.2026): Shellyjen katko- ja signaalihistoria luetaan oikein; ennen analyysi näytti aina «0 katkoa» (#336). Vain luku, ei uusia toimintoja.
# 1.159.0 (Niko 24.12.2026, HALLINTA 137): kyselyt, tulokset ja hälytysilmoitukset eivät jää hiljaa olleelle yhteydelle (noin 25 s aukot);
# säätimen, kuten laturin virran, muutos työnnetään heti; Shellyn verkkokirjaimet ja vahtilaskuri; rikkinäisten automaatioiden luku
# 1.160.0 (Niko 25.12.2026, HALLINTA 138): laitteen mittarit aina päällä (lämpötila, virta, muisti, levy, kuormitus; kolme diagnostiikka-anturia, #350);
# yhteysmittari: missä vaiheessa kodin yhteys katkeaa (#348); yhteysvahti: uusi versio ilman yhteyttä palvelimeen palauttaa edellisen kerran;
# elonmerkki pitää hiljaisen kyselyn auki; laturin katkosuoja, joka toimii vain palvelimen luvalla (#349: pysähtyy purussa); lähiosoitteet luetaan verkkosovittimista
# juuri nyt (#347); kodin sijainnin asetus ja palautus; lämmitysaikataulu ei kumoa käsin tehtyä muutosta; Shellyn sammutusaika ei ylikirjoita muualla
# muutettua; päivityksen epäonnistumisen syy; varmuuskopion syy «varmuuskopio_kesken».
# 1.160.1 (Niko 25.12.2026, HALLINTA 138 ennallaan): koko kodin kuvan keräys ei pysäytä Home Assistantia, kun kodissa on monikanavaisia Shellyjä (HA 2026.11+;
# koti B: 20–40 s pysähdys jokaisella keräyksellä); mittari kertoo, mikä integraatio pysäytti Home Assistantin, ja käynnistyksen pysähdykset erikseen.
# 1.160.2 (Niko 26.12.2026, HALLINTA 138 ennallaan): monikanavaisen Shellyn kanavan nimi ja huone tallentuvat (HA 2026.12: alilaitteella oma tallennustapa).
# 1.160.3 (Niko 26.12.2026, HALLINTA 138 ennallaan): internetin nopeusmittaus kodin laitteesta (nettinopeus.py): lataus, lähetys ja viive joka yö klo 3–5,
# omistajan lisäaikoina ja napista. Ei mittaa ennen palvelimen asetuksia.
# 1.160.4 (Niko 26.12.2026, HALLINTA 138 ennallaan): «Lue kytkinten yhteydet» lukee myös Shellyt (shelly_tulot, vain luku, 5 kerrallaan), ohitettu päivitys
# takaisin (paivita_palauta) ja hidas laitepäivitys odotetaan loppuun. Palvelin tunnistaa nämä lisäosan versiosta, ei HALLINTA-numerosta.
# 1.161.0 (Niko 27.12.2026, HALLINTA 138 ennallaan): Bluetooth-kaiuttimet sovelluksesta (kaiuttimet.py, lisäosa «Klevra Kaiuttimet»): asennus,
# haku, liittäminen, nimi, voimakkuus, kokeiluääni ja unohtaminen. Palohälytys kuuluu suoraan näistä kaiuttimista, ja saunan «lämpenee» ja «lämmin»
# myös niistä kaiuttimista, joihin kodin automaatio ei kuuluta. Palvelin tunnistaa nämä integraation versiosta.
# 1.161.1 (Niko 27.12.2026, HALLINTA 138 ennallaan): kaiuttimien «Yhdistä» päivittää Klevra Kaiuttimet -lisäosan, johon ei saada yhteyttä, ja
# Päivitykset-sivun avaus hakee lisäosien uudet versiot (enintään kerran 5 minuutissa).
# 1.162.0 (Niko 27.12.2026, HALLINTA 138 ennallaan): musiikki vaihtuu ja siirtyy huoneesta toiseen, vaikka Spotify soi jo toisaalla; kappaleiden haku
# ja jono (musiikki_haku, musiikki_jono); saunatilan lopetus käsin päättää myös puhaltimen odotuksen (puhallin_sauna_lopeta); viritys ei nollaa kesken
# olevaa hälytystä; palohälytyksen varatie kaiuttimiin. 🔴 Palvelin ja sovellus tunnistavat nämä lisäosan versiosta: numero 139 avaisi julkaisemattomia.
# 1.163.0 (Niko 27.12.2026, HALLINTA 138 ennallaan): kappaleen valinta soittolistalta, albumilta ja jonosta (musiikki_lista, soittovuoro.valinta), sekoitus
# listan käynnistyksessä, ja «seuraava» ei peru soittoa, joka on vasta alkamassa. Palvelin ja sovellus tunnistavat nämä lisäosan versiosta.
# 1.164.0 (Niko 27.12.2026, HALLINTA 138 ennallaan): kaiuttimen asetus «Pidä hereillä laturissa» (Klevra Kaiuttimet 0.2.0): kentät pida_hereilla ja
# hereilla kaiuttimen tietoihin, ja pida_hereilla toimintoon kaiutin_aseta. Äänen kunto (kaiutin_kunto, Klevra Kaiuttimet 0.1.5). Palvelin ja sovellus tunnistavat tämän lisäosan versiosta.
# Kappaleen valinta Home Assistantissa, joka ei tunne kenttiä start_item ja shuffle: tuloksen syy on `ha_vanha`, ja listan toisto
# alusta toimii silti (start_item tuli versioon 2026.11 ja shuffle versioon 2026.12).
# 1.165.0 (Niko 27.12.2026, HALLINTA 138 ennallaan): Spotifyn liittäminen sovelluksesta ja lähteen uudelleenmääritys (spotify.py), Klevran kaiuttimet
# Spotify-sovelluksen laitelistaan (spotify_connect), miksi musiikki ei soi (soittosyy.py, tulos samassa rivissä kuin soittovuoro) ja musiikki_kunto.
# Liitos toimii vain, kun palvelimen kytkin on päällä kodissa. Palvelin tunnistaa nämä lisäosan versiosta.
# 1.166.0 (Niko 27.12.2026, HALLINTA 138 ennallaan): «Soi yhdessä muiden kanssa» (yhdessa.py): Google Cast -laite samaan ryhmään Klevran kaiuttimien
# kanssa, viiveen säätö ja saman laitteen toiset soitinrivit. Palvelin ja sovellus tunnistavat tämän lisäosan versiosta.
# 1.167.0 (Niko 27.12.2026, HALLINTA 138 ennallaan): äänitetyt kuulutukset kuunneltavaksi (kaiutin_kokeile: aani, luettelo), saunan ja palohälytyksen
# äänitetty kuulutus puheen sijaan, valinnaiset tapahtumat (kaiuttimet_asetukset: tapahtumat, oletus pois) ja Bluetoothin luvut Klevran selvityksiin
# (kaiutin_kunto: kaikki, bluetoothkunto.py). Ilman tiedostoja puhuu kodin puhepalvelu kuten ennen. Palvelin tunnistaa nämä lisäosan versiosta.
# 1.167.0 (Niko 27.12.2026, HALLINTA 138 ennallaan): 🔴 palohälytys ja vesivuoto toistuvat, kunnes ne kuitataan. Varoittimen palautuminen ei enää lopeta
# hälytystä. Vesivuoto kuulutetaan aina, palo ohittaa sen. Kuittauksesta kuulutetaan kerran «kuitattu» ja kerran «ohi». Uudet kentät: palo.normaalit,
# vuotoanturit[].kuivunut ja odottaa_kuittausta, vuoto_odottaa_kuittausta.
# 1.168.0 (Niko 27.12.2026, HALLINTA 138 ennallaan): kytkinten yhteydet ja painallukset (kytkinyhteydet.py): mikä kytkin ohjaa mitäkin (automaatiot,
# sidonnat, ryhmät), painalluksista opittu yhteys, «Paina nyt kytkintä» -kokeilu ja seurannan kytkin. Vain luku ja kuuntelu. Palvelin tunnistaa nämä versiosta.
# 1.168.1 (Niko 28.12.2026, HALLINTA 138 ennallaan): sovellusten päivitykset jonossa, yksi varmuuskopio kerrallaan.
# 1.168.2 (Niko 28.12.2026, HALLINTA 138 ennallaan): kytkinkokeilu kertoo myös toisen kytkimen painalluksen, ja epäselvä painallus ei ole enää vika.
# 1.168.3 (Niko 28.12.2026, HALLINTA 138 ennallaan): siirtynyt Shelly löytyy myös viereiseltä osoitealueelta.
# 1.168.5 (Niko 28.12.2026, HALLINTA 138 ennallaan): kaiutin toiselle Bluetooth-sovittimelle sovelluksesta (kaiutin_siirra), sovittimet kaiuttimien
# tilaan ilman osoitteita (sovittimet, siirto, kaiuttimen sovitin), ja Shelly-asetusten ehdot kaksoisohjaukselle. Palvelin tunnistaa nämä versiosta.
# 1.169.0 (Niko 28.12.2026, HALLINTA 138 ennallaan): sovittimen valinta kaiutinta lisättäessä (kaiutin_haku ja kaiutin_liita: sovitin) ja jo lisätyn
# kaiuttimen tunnistus haussa. Palvelin tunnistaa nämä versiosta.
# 1.169.0 (Niko 28.12.2026, HALLINTA 138 ennallaan): kaiuttimen sointi (kaiutin_sointi; basso, keskiäänet, diskantti) ja sointi kaiuttimen tietoihin.
# Kenttä puuttuu, kun Klevra Kaiuttimet on vanhempi kuin 0.4.0: palvelin ja sovellus tunnistavat kyvyn kentästä.
# 1.169.0 (Niko 28.12.2026, HALLINTA 138 ennallaan): yhteissoitto jatkuu muissa, kun tv-boksi lähtee ryhmästä (ryhmavahti.py), Klevran oma
# äänenvoimakkuus Cast-laitteelle, jonka oma ääni on lukittu (kaiutin_yhdessa_aani), ja kotiverkon äänenvoimakkuuden vastaus kertoo laitteen tason (lahi.py).
# Yhteissoiton kytkin poistaa Music Assistantin pysyvän eston (tila pois + katkennut), poissa oleva boksi on ei_vastaa, ja vastaamaton liitos perutaan ajoissa.
# Verkosta hetkeksi kadonnut kaiutin palaa ryhmään itse (ei tv-boksi), ja musiikki_soittolistat kertoo, ketkä voivat soida yhdessä (soittimet[].ryhmaan).
# 1.169.0 (Niko 28.12.2026 klo 15.15): poistetun kaiuttimen soitin pois myös Music Assistantista (kaiutinsiivous.py).
# 1.169.1 (Niko 28.12.2026, HALLINTA 138 ennallaan): äänen kunnon mittaus alusta (kaiutin_kunto_alusta), mittauksen alku, vertailu edelliseen, yksi
# neuvo ja lisätiedot. Kentät puuttuvat, kun Klevra Kaiuttimet on vanhempi kuin 0.4.1: palvelin ja sovellus tunnistavat kyvyn kentästä `mittaus`.
# 1.170.0 (Niko 28.12.2026, HALLINTA 138 ennallaan): tavalliset ilmoitukset myös muihin Music Assistantin soittimiin (televisio, ohjauspaneeli), oletus pois
# (kuulutussoittimet.py; kaiuttimet_tila: kuulutussoittimet, kaiuttimet_asetukset: soittimet, kuulutustaso, katselun_aikana, hereilla_laturissa),
# palohälytys ja vesivuoto saavat käynnistää valitun television ja palauttavat sen (palotelevisio.py; palo_asetukset: televisiot, kaiuttimet_pois),
# sähkön hinnan kuulutukset ja kerran soiva tapahtuma (kaiutin_kokeile: lisa, tunniste). Klevra Kaiuttimet 0.5.0.
# 1.170.0 (Niko 28.12.2026, HALLINTA 138 ennallaan): jumiin jääneen liiketunnistimen palautus (tunnistin_tila, tunnistin_kysy, tunnistin_kaynnista; tunnistinpalautus.py).
# 1.170.0 (Niko 28.12.2026, HALLINTA 138 ennallaan; versionumero nostetaan julkaisussa): läsnäolon tilaehdon kesto (`kesto_s` → `for`), usea
# tunnistin, ja vanhojen läsnäolojen puuttuva kesto: lasnaolo_tarkista (vain luku), lasnaolo_korjaa ja lasnaolo_korjaus_peru (omistajan vahvistus).
# 1.170.0 (Niko 28.12.2026 klo 16.41, HALLINTA 138 ennallaan): kaiuttimien tahdistus puhelimen mikrofonilla (tahdistus.py, kaiutin_tahdistus_*). Mittausääni ja
# mykistys ovat Music Assistant 2.11:n omia, joten Klevra Kaiuttimet -lisäosa ei muutu.
# 1.171.0 (Niko 28.12.2026, HALLINTA 138 ennallaan): päivitykset jonossa ja kesken jääneen asennuksen selvitys (paivitysjono.py), nopeusmittauksen tarkka
# este (`este`), ja hälytys lopettaa mittauksen (viritetty hälytin ja sauna eivät estä sitä), kadonnut
# saunan anturi ei pidä saunatilaa päällä, Kotona/Poissa kertoo edellisen vaihtonsa.
# 1.172.0 (Niko 28.12.2026 klo 23.39, HALLINTA 138 ennallaan; 1.171.0 on päivitysjonon ja nopeusmittauksen): Kotona/Poissa-laitteet (poissalaitteet.py):
# mitä sammuu, jää päälle ja syttyy, «Kokeile» ja palautus, kuvauksen laitteet_tuki, siirtyma ja kokeilu; läsnäolon tapahtuma-aika ja lasnaolo_poista;
# kielletyt laitteet yhteisestä sanalistasta (poissalaitteet-sanat.json) ja käyttäjän valoiksi merkitsemät kytkimet (`valoksi`);
# henkilön seuraajan tunnus (`source`) ei lähde, kun lähteen laji on mukana.
# 1.173.0 (Niko 29.12.2026 klo 9.31, HALLINTA 138 ennallaan): ohjauspaneeli tunnistetaan soittimen pysyvästä tunnuksesta eikä nimestä (kaiuttimet_tila: paneelit),
# paneelin viive (paneelit[].viive_ms, kaiutin_yhdessa_viive) ja sointi Google Cast -laitteille Music Assistantin suotimilla (kaiutin_yhdessa_sointi).
# Boksin vaimennus siirtyy kerran lähtötasosta suotimeksi: Music Assistant 2.12 ei enää käytä lähtötasoa. Sointi ja vaimennus pois myös vesivuodon ajaksi.
# 1.174.0 (Niko 29.12.2026 klo 10.0x, HALLINTA 138 ennallaan; 1.173.0 on ohjauspaneelin ja soiton): kytkimen kohteet (kytkinkohteet.py): painike ohjaa valoa,
#   pistorasiaa, puhallinta tai tilannetta kodin omalla automaatiolla, sammutus itsestään ja kokeilu. Palvelin tunnistaa kyvyn vastauksen kentästä `tuki`.
#   IKEA TRÅDFRI E1524/E1810 (klo 10.44, viisinappi.py): viisi painiketta yhdestä kanavasta komennon ja argumenttien mukaan, himmennys portaittain.
# 1.174.0 (Niko 29.12.2026): boksin sammutus kaukosäätimestä ei hiljennä muita kaiuttimia, ja soittolistat haetaan Spotifysta avattaessa (omistaja voi ottaa haun pois).
# 1.174.0 (Niko 29.12.2026 klo 9.58): «Päivitä, kun laite palaa» (paivitapalatessa.py): omistajan kertatilaus Shellylle,
# joka putoaa verkosta. paivita_palatessa, paivita_palatessa_peru ja paivita_palatessa_tila.
# 1.175.0 (Niko 29.12.2026 klo 11.27, HALLINTA 138 ennallaan): kytkimen kohteena huoneen valot, kaukosäätimen pitkä painallus
#   liu’uttaa kirkkautta vapautukseen asti, tilannepainikkeen toinen painallus palauttaa edellisen tilan (valinta) ja monta painiketta kerralla (kytkinkohde_kirjoita_monta). `tuki` 2.
#   + ajastettu musiikki ja herätys (musiikkiajastus_ha.py, Niko 29.12.2026 klo 10.45)
# 1.176.0 (Niko 29.12.2026 klo 16.11, HALLINTA 138 ennallaan): opetettu kytkinmalli (kytkinoppi.py): painike tunnistetaan omistajan opettamasta laukaisimesta,
#   kytkin_kokeilu {opeta} kertoo valitun kytkimen raakalaukaisimen, kytkin_mallit tallentaa kartan kotiin, kytkin_yhteydet kertoo valmistajan.
#   Uudelleenopetus siirtää painikkeen säännöt vain omistajan vahvistuksella (kytkin_mallit {esikatselu} → muuttuvat ja vahvistus).
# 1.176.0 (Niko 29.12.2026 klo 16.40, HALLINTA 138 ennallaan): ajastusten seuranta (ajastusseuranta.py): syttyivätkö ja sammuivatko valot ajallaan. Uusi yritys vain palvelimen
#    määräaikaisella luvalla, oletuksena pois. Shellyn omat ajastukset (shellyajastukset.py) vain luettavissa.
# 1.176.0 (Niko 29.12.2026, HALLINTA 138 ennallaan): Shellyn tulon käänteisyys luetaan, ja se muutetaan vain omistajan luvalla (shelly_tulo_kaanteinen).
# 1.176.0 (Niko 29.12.2026, HALLINTA 138 ennallaan): soittolistojen tiedot Media-sivulle (listatieto.py). Kaiuttimien tahdistus toimii myös, kun kaiuttimet soivat jo ryhmässä,
#   ja mittauksen estävä kaiutin nimetään.
# 1.176.0 (Niko 29.12.2026 klo 18.05, HALLINTA 138 ennallaan): oppivan puhaltimen oma komento odottaa laitteen vahvistusta (puhallin.py `_odottaa`), joten oma sammutus ei
# kirjaudu käsin tehdyksi eikä käynnistä uutta käyntiä.
# 1.176.0 (Niko 29.12.2026 klo 18.27, HALLINTA 138 ennallaan): äkillinen kosteuden nousu tunnistetaan jyrkkyydestä ja koosta (oppiva.py `suihku_alkoi`), ei Kosteusrajasta.
# Harvoin ilmoittava anturi kelpaa. Uusi huomio `nousu_ohitettu` kertoo, miksi nousu ei käynnistänyt puhallinta.
# 1.177.0 (Niko 29.12.2026 klo 19.20, HALLINTA 138 ennallaan): kaiuttimien tahdistus jatkuu ilman estävää tai epävarmaa kaiutinta, mittausääntä voi nostaa portaittain,
#   ja «Kuuntele ja hienosäädä» soittaa mittausäänen kaikista yhtä aikaa ja muuttaa viivettä 5 tai 20 ms kerrallaan.
#   Hälytys tarkistetaan ennen jokaista voimakkuus-, pysäytys- ja aloituskomentoa (aukko versioissa 1.175.0 ja 1.176.0).
# 1.177.0 (Niko 29.12.2026 klo 18.29, HALLINTA 138 ennallaan): kaiuttimen ääni nousee suihkun ajaksi ja palaa (suihkuaani.py). Oletus pois. Sauna estää noston.
# 1.177.1 (29.12.2026, HALLINTA 138 ennallaan): palohälytyksen ja vesivuodon kuulutus alkaa Music Assistantin ryhmässä kaikissa soittimissa yhtä aikaa,
#   yksikään ei hiljene kesken hälytyksen eikä jää täysille kuittauksen jälkeen, ei myöskään käynnistyksen yli (halytystasot.py). Vika oli vanhempi kuin 1.175.0.
#   Music Assistantin tallennettu ryhmä, joka soi, kuuluttaa itse kaikissa jäsenissään. Palo ohittaa vesivuodon tekstin.
# 1.178.0 (Niko 29.12.2026, HALLINTA 138 ennallaan): «Sammuta kaikki valot»: huone, huoneet tai koko koti. Sama painallus palauttaa vain ne valot, jotka paloivat.
#   Liukuvasti himmenevä valo ei syty uudelleen, kun se sammutetaan kesken liukuman. Energia-apuria ei luoda, jos emolaite mittaa jo saman kanavan (energiaapuri.py).
# 1.179.0 (Niko 29.12.2026 klo 19.33, HALLINTA 138 ennallaan): tilanne, kotiintulo ja lähtö voivat soittaa soittolistan tai pysäyttää musiikin. Toinen painallus pysäyttää
#   vain tilanteen oman musiikin. «Pysäytä myös musiikki» on valintana «Sammuta kaikki valot» -painikkeessa, oletus pois. Hälytys menee aina musiikin edelle.
# 1.180.0 (Niko 30.12.2026 klo 8.23, HALLINTA 138 ennallaan): uudet soittolistat tulevat Spotifysta, kun listat avataan, enintään 5 minuutin välein (ennen puolen tunnin:
# ohjauspaneelin luku esti sovelluksen haun). Epäonnistunut haku saa alkaa uudelleen minuutin päästä, ja `haku.itse_syy` kertoo, miksi haku ei ala itsestään.
#   Kaiuttimien mittaus kertoo syyn, vaikka estävää kaiutinta ei tunneta. Klevran oma virhe mittauksen aloituksessa jäi ennen kokonaan kertomatta.
#   Bluetooth-anturi, jota kukaan ei kuule (Niko 30.12.2026, anturituoreus.py): oppiva puhallin ja suihkuääni eivät seuraa yli 15 minuuttia vanhaa eivätkä
#   uudelleenkäynnistyksen palauttamaa lukemaa. `puhaltimet` → `anturi` {tila: kuuluu|odotetaan|ei_kuulu, viimeksi}, tilassa odottaa `syy` anturi_ei_kuulu ja `kosteus` null.
#   Havainnossa `kuultu` {ika_s, palautettu} lämpö- ja kosteuslähettimen kaikille entiteeteille; ikä myös kentässä raportoitu_ika_s.
# Klo 9.50: tilannepainike vaihtaa aina jotain näkyvää (tilannevaihto.py). Valot jo tilanteen mukaiset → ne sammuvat. Muisti säilyy, kunnes palautus onnistui. Säännön `tulos.vaikutus`: tilanne | palautus | sammutus | ei_vastannut | kokeilu.
# 1.181.0 (30.12.2026, HALLINTA 138 ennallaan): asukkaan kaiutinryhmä muodostuu itsestään uudelleen, kun kaiutin, Music Assistant tai koko laite
#          on käynnistynyt uudelleen (ryhmamuisti.py). Soitto ei ala, eikä erilleen jätettyihin kaiuttimiin tai tv-bokseihin kosketa.
#   Tilanteen ensimmäinenkään ajo painikkeesta ei sammuta eikä himmennä palavia valoja, kun palo-, vuoto- tai murtohälytys on päällä (syy halytys_valot).
#   Spotifyn laitelistassa näkyy pelkkä kaiuttimen nimi. Vaihtuu, kun kaiuttimet lisätään: tallennus katkaisisi Spotify-soiton, joten sitä ei tehdä itsestään.
# 1.182.0 (30.12.2026, HALLINTA 138 ennallaan): laiteohjelmiston päivitys («Päivitä kaikki» ja yöpäivitys) jättää väliin laitteet, joita lämmitys, lataus,
#          kuormanhallinta tai puhallin ohjaa tai jotka ovat käytössä, myös monikanavaisen laitteen kanavan perusteella ja ilman nettiä (paivitysvaraus.py).
#          Yöllä päivittyvät anturit ja valot; rele, jonka käyttöä ei tiedetä, odottaa omistajan omaa päivitystä. `autopaivitys` → `ohitetut` [{entiteetti, nimi, versio, syy, aika}].
#   Poissa-tilan lämmönpudotus pysyy, kunnes koti palaa: pörssiohjauksen aikataulu odottaa (lammitysaikataulu.py «Pito»), ja paluu jatkaa sitä yhdellä komennolla.
#   Suljettu paikka samoin. Lämmitys pysyy päällä, ja Poissa-lämpö tulee voimaan. `lammitys_aikataulu_tila` → `pito` {syy: poissa|suljettu, alkaen, virhe?}.
#   Saman laitteen komennot toteutuvat antojärjestyksessä; lukon, venttiilin, hälyttimen ja ovien avaaminen vain tuoreena (komentoika.py).
#   Huoneen nimen vaihto näkyy heti myös monikanavaisen laitteen kanavilla.
#   Tilannepainikkeen toinen painallus sammuttaa tai palauttaa valot aina näkyvästi, myös kun yksi valo on himmennetty (tilannevaihto.py).
# 1.183.0 (31.12.2026, HALLINTA 138 ennallaan, palvelin tunnistaa uudet toiminnot lisäosan versiosta). Kolme uutta lukutehtävää, vain omistajalle, ei komentoja laitteisiin:
#          `lampopumppu_tiedot` (ViCaren muistissa oleva vastaus: kulutus, vastus, häiriölukko, asetukset), `ilmanvaihto_tiedot` (Valloxin asetukset, suodatin ja viat)
#          ja `seuranta_tilasto` (tuntitilasto usealle anturille yhdellä haulla).
#   Ajastettu tilanne tarkistaa tuloksen laitteesta: vaiti jäänyt valo saa käskyn kerran uudelleen, ja yhteydettömänä ollut, kun se palaa (enintään 3 min).
#   Voimassa olevan tilanteen poikkeamat ja niiden syy (`poikkeamat`): liiketunnistin, muu automaatio tai käyttäjä.
#   `entiteetit_poissa` → `avain` (integraation translation_key).
# 1.184.0 (31.12.2026, HALLINTA 138 ennallaan). Klevra päivittyy itse 10 min odotuksen jälkeen, kun HACS tarjoaa vanhaa versiota.
# Käytössä olevaa versiota ei asenneta uudelleen, eikä palautettua versiota asenneta HACSin kautta.
# 1.185.0 (31.12.2026, HALLINTA 138 ennallaan). Vallox löytyy itsestään, kun sen IP-osoite vaihtuu: kone tunnistetaan omasta
# tunnisteestaan, haku kattaa kodin /22-verkon ja toimii myös, kun integraatio jäi ladatuksi. «Käynnistä uudelleen» hakee heti, kun integraatio ei ole käynnissä.
# 1.186.0 (31.12.2026, HALLINTA 138 ennallaan, palvelin tunnistaa toiminnon lisäosan versiosta). `talo_asetus` (vain omistaja): Valloxin tuloilman tavoite
# (Kotona, Poissa, Tehostus), suodattimen vaihtopäivä ja ViCaren käyttöveden tavoite (55–60 °C). Kirjoitus luetaan takaisin laitteelta, enintään
# 4 muutosta vuorokaudessa kohdetta kohden. Jos kone palauttaa vanhan suodatinpäivän (sähkö katkesi heti kuittauksen jälkeen), se kirjoitetaan uudelleen 10 min kuluttua.
# 1.193.0 (2.1.2027, HALLINTA 138 ennallaan, uusi nimi `ominaisuudet`-luettelossa: kotiloki).
#   · Kotiloki (kotiloki.py): kodin vianhakutieto suljetussa muodossa. Oletus pois; keruu alkaa vain omistajan valinnalla ja loppuu, kun valinta poistuu.
#     Lokista vain integraatio, luokka ja määrä; latauksen ohjaus, katkot ja käynnistykset kellonaikoineen. Ei nimiä, osoitteita eikä läsnäolosta kertovaa.
#   · Puskuri enintään 7 vrk ja 450 kt levyllä, haku sivuittain. Uusi käynnistyskerta kirjoitetaan levylle ennen kuin mitään lähetetään (sähkökatko).
# 1.192.0 (2.1.2027, HALLINTA 138 ennallaan, uudet nimet `ominaisuudet`-luettelossa: starlink, nettiyhteys).
#   · Starlink ja reitittimen nettiyhteys (Home Assistantin omat integraatiot starlink ja upnp) lisättävien luettelossa.
#     Antennin sijainti ja kodin julkinen IP-osoite eivät lähde kodista. Antennin pysäköintiä ja uudelleenkäynnistystä Klevra ei ohjaa mitään kautta.
#   · Katkojen kirja: antennin ja reitittimen katkot sekä kodin laitteen virran katkeaminen kirjataan kotona ja kerrotaan, kun yhteys palaa.
# 1.191.0 (1.1.2027, HALLINTA 138 ja ominaisuudet ennallaan).
#   · Kuormanhallinta ja kiuas: tehon yksikkö luetaan kirjoitustavasta riippumatta, ja tuntematon yksikkö pitää laturin pienimmässä virrassa. Tehoksi kelpaa vain teho ja vaihevirraksi vain virta.
#   · Kerta-ajastukset kellonsiirtopäivänä: syksyllä klo 3–4 ajastettu laukeaa kerran, ei kahdesti. Keväällä klo 3.00–3.59 ajastettu siirtyy klo 4.00:aan, ei jää laukeamatta.
# 1.190.0 (1.1.2027, HALLINTA 138 ja ominaisuudet ennallaan).
#   · Ohjattu koe: palohälytyksen jälkeen kytketään päälle vain valo; muusta laitteesta kerrotaan käyttäjälle. Home Assistantin katko kuluttaa merkinnän ikää.
#   · Kodinkoneen ajastus: käyttäjän poistama tai muuttama ajastus ei palaa, vaikka automaatioiden lataus jumittaisi, ja käynnistymättä jääneestä koneesta kerrotaan.
# 1.189.0 (1.1.2027, HALLINTA 138 ennallaan, uudet nimet `ominaisuudet`-luettelossa: kone_kotona, ehdotus_vahti, vaihekoe, ajokirja, ajokirja_paivaraha).
#   · Kodinkoneen ajastus kotona: käynnistyshetki siirtyy halvempaan vain käyttäjän luvalla ja vain automaatioon, jota ei ole muutettu.
#   · Käyttövesi: tavoite laitteen omaan maksimiin, alle 55 °C:n varaajaa ei ohjata, ja syy kerrotaan.
#   · Ajokirja kotona: matkamittarin lukemista ajot, työajojen merkintä ja päivärahaehdotus. Oletuksena pois, auton omistaja ottaa käyttöön.
#   · Ehdotuksen vahti: kun tuloilman tavoitetta muutetaan ehdotuksesta, koti seuraa vuorokauden ja palauttaa entisen asetuksen itse, jos huoneet viilenevät.
#   · Ohjattu koe «Tunnista vaihe» (vaihekoe): vain käyttäjän painalluksesta, vain valolle tai itse merkitylle pistorasialle. Kieltolistalla myös hautomakone, verkkolevy ja puhelin.
# 1.188.0 (1.1.2027, HALLINTA 138 ennallaan, uudet nimet `ominaisuudet`-luettelossa: latauskirja, hintavarasto, polestar, porssi_kotona, alylataus_kotona).
#   · Latauskirja: laturin mittarin varttikirja kotona, myös takautuvasti Home Assistantin tuntitilastoista ja releen omista tunneista.
#   · Hintavarasto: pörssin varttihinnat kotona latauskirjalle, pörssiohjaukselle ja älylataukselle.
#   · Polestar Home Assistantin kautta: kuusi lataustietoa vain nähtäväksi. Rekisteri- ja valmistenumero jäävät kotiin, eikä autoa ohjata Klevrasta.
#     Lähtevä tunnus ja nimi muodostetaan kotona itse, joten rekisterinumero ei lähde, vaikka sitä ei tiedettäisi. Virheilmoitukset kulkevat saman peiton läpi.
#   · Lisäyslomakkeiden kentät kulkevat kotiin lomakeavaimella.
#   · Pörssiohjaus kotona: lämmityksen ja käyttöveden jaksot lasketaan ja ajetaan kodin hintavarastosta; hintaennuste vain alustavaan suunnitelmaan.
#     Auton latauksen suunnitelma lasketaan kotona, eikä se ohjaa laturia. Kodinkoneen ajastus kotona ei ole vielä käytössä (nimeä `kone_kotona` ei ilmoiteta).
#   · Kuormanhallinta: kasvava paluuviive. Jos lataus pysähtyy heti oman paluun jälkeen, seuraava paluu on 5, 10, 20 ja enintään 30 minuutin päästä.
#   · Käyttövesi: aikataulu ei sammuta varaajaa. Pois-tunneilla ja valmiudessa pidetään 55 °C. Käyttäjän itse sammuttamaan varaajaan ei kosketa.
# 1.187.0 (1.1.2027, HALLINTA 138 ennallaan, palvelin tunnistaa uudet toiminnot nimistä `ominaisuudet`).
#   · Kuormanhallinta: asetukset eivät vanhene, kun palvelimesta ei kuulu (Niko 1.1.2027: ohjaus kotona). Palvelimen palattua ne vanhenevat kuten ennen,
#     ellei se uusi niitä viidessä minuutissa. Kotona asetukset saa pois palvelulla `klevra.kuorma_pois`. Laitteen edellä oleva kello ei enää hylkää asetuksia.
#     Hylätty tunnus (paikka poistettu) ei ole katko: asetukset vanhenevat tunnissa. Väärällä kellolla alkanut käsin-tauko päättyy.
#   · Lähirajapinta: väärien avainten laskenta on lähettäjäkohtainen, ja näkymä vastaa vain kotiverkon pyyntöihin (myös ::ffff:-muotoinen osoite).
#   · Kuormanhallinta: vienti verkkoon ei ole mittarivika. Pelkällä kokonaisteholla laturi pysyy pienimmällä virralla, jos koti voi syöttää verkkoon.
#   · Kuormanhallinta: laturi, joka ei lataa, ei ole mittausvika, vaikka sen viimeinen nolla on vanha. Virta pysyy pienimpänä, kunnes laturi raportoi.
#   · Vahdit: lista kertoo laitteen, joka ei totellut automaatiota tai ei vastaa (`viat`).
#   · Huonelämmitys, vaihe 1: huoneiden lämmöt ja palaute «Miltä tuntuu?». Näyttää ja ehdottaa, ei ohjaa yhtään laitetta.
LISAOSA_VERSIO = "1.193.0"
#    HALLINTA 82 (Home 7, Home 1 18.12.2026; versionumero annetaan julkaisussa): lataus_aikataulu – laturin älylataus kotona
#    (Shelly EVE01 HA:n kautta): virtaraja (number.*, A) ja latauskytkin (switch.*, SAMA laite) jaksoittain, enintään 6 h, palautus ja käsin-ohitus 2 h.
#    HALLINTA 83 (Home 9, Home 1 18.12.2026; versionumero annetaan julkaisussa): ilmanvaihto_profiili – Valloxin profiili ajastimella (vallox.set_profile).
#    1.111.0 / HALLINTA 86 (Home 11, Home 1 19.12.2026): kuorma_hallinta – paikallinen kuormanhallinta (pääsulake) mittarin
#    tilatapahtumista, lukema > 60 s → minimi, aikataulun virta katto, yksi ohjaaja (lisaosa.kuorma-sydän), palautus ja käsin-ohitus 2 h.
#    HALLINTA 90 (Home 8, Home 1 19.12.2026; versionumero annetaan julkaisussa): shelly_kiintea_ip – Gen2+ Shellyn kiinteä IP (WiFi.SetConfig) ja palautus DHCP:hen.
#    HALLINTA 85 (Home 8, Home 1 19.12.2026; versionumero annetaan julkaisussa): shelly_tuo – Shellyt HA:han paikallisesti pilven IP-osoitteella,
#    nimet ja huoneet (samannimistä aluetta ei luoda uudelleen), tulos laitteittain.
#    HALLINTA 84 (Home 4, Home 1 18.12.2026; versionumero annetaan julkaisussa): varaajat, varaaja_aseta – lämminvesivaraajan laskennallinen
#    kulutus (water_heater.*: current_temperature + temperature → vastus päällä/pois hystereesillä; teho, energia, lämmittää).
HALLINTA_TOIMINNOT = (
    # ── 🧊 HALLINTA 127 (Home 7, Niko 23.12.2026: jääkaapin virta ei saa katketa; versionumero annetaan julkaisussa), suojatut.py ──
    "suojatut_aseta",           # {laitteet[≤200]: {id, laji: kodinkone|energiamittari}} (koko luettelo) → {suojattuja, tunniste, viittaukset[≤100]: {laji, id, nimi, laite, varma, tunnus?}}
    "suojatut_tila",            # vain luku: {suojattuja, tunniste, viittaukset}
    "skene_ajastus_aseta",      # 🎬 HALLINTA 118 (klevra-home tilanne-ajastus-ha-1221.md): {versio, tilanteet[≤100]: {id, nimi, paivat[0=su..6=la], alku{laji: kello|aurinko}, loppu?, toiminnot[], lopeta_toiminnot[], ohita[]}} → {versio, voimassa, sijainti_asetettu, kuittaukset}
    "skene_ajastus_poista",     # {versio}: kaikki tilanteet pois
    "tilanne_ajastus_kirjoita",  # {id, nimi, paivat, alku, loppu?, toiminnot, lopeta_toiminnot, ohita, paalla, odotettu?, korvaa_muokattu?} → takaisin luettu
    "tilanne_ajastus_poista",    # {id} → automaatio ja laitteet pois
    "tilanne_ajastus_sisalto",   # {tilanteet:[{id, nimi, toiminnot, lopeta_toiminnot, ohita}]} → vain laitteet, ei aikaa
    "tilanne_ajastukset",        # vain luku: Home Assistantissa olevat ajastetut tilanteet
    "vahti_kirjoita",           # {id, nimi, saannot[≤6]: {anturi, alle, yli, suunta: ala|yla, laitteet[≤10]}, paalla, odotettu?, korvaa_muokattu?, aja_heti?} → {vahti: takaisin luettu}
    "vahti_kytke",              # {id, paalla} → {vahti}; rajoihin ei kosketa
    "vahti_poista",             # {id} → automaatiot pois
    "vahdit",                   # vain luku: Home Assistantissa olevat vahdit
    "skene_ajastus_tila",       # vain luku: {versio, voimassa, sijainti_asetettu, kuittaukset[≤50]}
    # ── 🔌 HALLINTA 119 / 1.153.0: portti 8123 rinnalle (Home 10, Niko 21.12.2026) ──
    "portti_8123_tila",         # vain luku: {tila: kaynnissa|ei_tarvita|ei_ssl|tarvitsee_valipalvelimen|varattu|pysahtynyt|ei_tietoa, portti, ha_portti, luotettu, yhteyksia}
    "portti_8123_salli",        # {vahvistettu: true}: lisää 127.0.0.1 luotetuksi välityspalvelimeksi (HA:n koekäyttö); uudelleenkäynnistys ottaa käyttöön → {tila, uudelleenkaynnistys}
    # ── 📌 HALLINTA 90 (Home 8, Niko 19.12.2026 Shelly-apuri erä 4; versionumero annetaan julkaisussa) ──
    # ── 📡 HALLINTA 95 (Home 8, Niko 19.12.2026 Shelly BLU; versionumero annetaan julkaisussa) ──
    "shelly_ble",               # {laitteet[≤10]: {id, mac}, tila?: auto|passive} → {tulokset: [{id, tulos}]}; Shelly-entryn ble_scanner_mode päälle (ei ylikirjoita käyttäjän valintaa), reload
    "bthome_hyvaksy",           # {macit[≤300]: 12 heksaa} → {lisatty, salattu, epaonnistui}; vain MAC-listan bthome-löydöt, salatut jäävät käyttäjälle
    # ── 📌 HALLINTA 97 (Home 8, Niko 19.12.2026 käsin painettava kiinteä IP; versionumero annetaan julkaisussa) ──
    "shelly_kiintea_ip_ehdotus",  # {laitteet[≤10]: {id, mac, gw, netmask?, nameserver?}} → {tulokset: [{id, tulos: ehdotus|jo_kiintea|ei_samassa_verkossa|ei_osoitetta|ei_varma|varattu|…, ehdotus?: {ip, netmask, gw, nameserver}}]}; VAIN LUKU (WiFi.GetStatus, WiFi.GetConfig), laitteeseen ei kosketa
    "shelly_kiintea_ip",        # {laitteet[≤10]: {id, mac, palauta?: true | ip, netmask, gw, nameserver}} → {tulokset: [{id, tulos, syy?}]}; Gen2+ WiFi.SetConfig sta.ipv4mode static/dhcp, vahvistus uudesta osoitteesta, palautus virheessä
    # ── ⚡ HALLINTA 86 (Home 11, Niko 19.12.2026 paikallinen kuormanhallinta; versionumero annetaan julkaisussa) ──
    "kuorma_hallinta",          # {virta_entity: number.*, kytkin_entity: switch.* (sama laite), kh, versio, voimassa_asti (≤ 24 h), asetukset: {mittari_vaiheet: [sensor.* ×3] TAI mittari_teho: sensor.*, laturi_vaiheet_a: [sensor.*, laturin vaiheiden verran] TAI laturi_teho: sensor.*, laturin_vaiheet: [1..3], paasulake_a (pakollinen), marginaali_a, jannite_v, min_a, max_a, nosto_askel_a}}: säätää laturin virtaa paikallisesti mittarin tilatapahtumista; lukema > 60 s → minimi
    "kuorma_hallinta_poista",   # {virta_entity?}: kuormanhallinta pois ja laturi takaisin talteen otettuun tilaan
    "kuorma_hallinta_tila",     # {hallinnat: [{virta_entity, kytkin_entity, kh, versio, voimassa_asti, tila, muu_a, vapaa_a, tavoite_a, rajaava_vaihe, mittari_ika_s, paasulake_a, marginaali_a, viimeisin_virhe?, tauko_asti?}]}
    # ── 🏠 HALLINTA 85 (Home 8, Niko 19.12.2026 Shelly Cloud -apuri) ──
    # 📌 HALLINTA 92 (Home 8, Home 1 19.12.2026; versionumero annetaan julkaisussa): shelly_tuo ottaa laitteelle `mac` ilman `host`-osoitetta ja hakee yksiselitteisen osoitteen kodin ARP-taulusta (muuten tulos ei_osoitetta).
    "shelly_tuo",               # {laitteet[≤25]: {id, host (yksityinen IPv4), nimi?, huone?}, nimet, luo_huoneet, sijoita} → {tulokset: [{id, tulos, syy?}], huoneita_luotu}; HA:n shelly-lomake `user`+`host`
    # ── 🔌 HALLINTA 100 (Home 5, Niko 20.12.2026, Home 1 hyväksyi; versionumero annetaan julkaisussa): Shellyn «Yhdistä uudelleen» ──
    "shelly_yhdista",           # {mac} → {tulos: ladattu_uudelleen|ei_palannut|osoite_muuttunut|ei_vastaa|ei_shelly, entry_tila_ennen, entry_tila_jalkeen, entiteetteja, saatavilla_ennen, vastaa_osoitteessa, loytyi_toisesta_osoitteesta, varmistus?}; entry ladataan uudelleen vain kun laite vastaa; osoitetta ei muuteta
    "shelly_paivita_osoite",    # {mac, varmistus (shelly_yhdista-vastauksesta, kertakäyttöinen 10 min)} → {tulos: osoite_paivitetty, entry_tila_jalkeen}; Hylatty(varmistus_ei_kelpaa, osoite_ei_vastaa, shelly_ei_loydy)
    # ── ♨️ HALLINTA 84 (Home 4, Niko 18.12.2026 lämminvesivaraaja) ──
    "varaajat",                 # [{laite: water_heater.*, nimi, teho_w, h_c, lammittaa, teho_anturi, energia_anturi, lammittaa_anturi, tanaan_kwh}]
    "varaaja_aseta",            # {laite: water_heater.*, nimi?, teho_w? 500–3000 (oletus 1430), h_c? 1–15 (oletus 5), poista?}
    # ── 🌬 HALLINTA 83 (Home 9, Home 1 18.12.2026 ilmanvaihtonäkymä) ──
    "ilmanvaihto_profiili",     # {entiteetti: fan.* (vallox), profiili: home|away|boost|fireplace|extra|auto, minuutit 1–65534 TAI ei_rajaa: true (vain boost/fireplace/extra)} → vallox.set_profile
    # ── 🌡 1.186.0 (Niko 31.12.2026): talon laitteiden asetus napista tai ehdotuksesta (taloasetus.py). Ei nosta HALLINTA-numeroa ──
    "talo_asetus",              # {kohde: iv_tuloilma_koti|iv_tuloilma_poissa|iv_tuloilma_tehostus|iv_suodatin_vaihdettu|lp_kayttovesi, arvo: °C (tuloilma 15–20, palautus 10–25; käyttövesi 55–60) | VVVV-KK-PP (≤ 30 vrk taakse), nyt: arvo jonka käyttäjä näki (suodattimelle ei pakollinen), palautus?} → {kohde, ennen, nyt (null = laite ei vastannut takaisinlukuun), vahvistettu, muuttui}; Hylatty(kohde_ei_kelpaa, arvo_ei_kelpaa, arvo_muuttunut {nyt}, laitetta_ei_loydy, useita_laitteita, laite_ei_vastaa, palohalytys, raja_taynna, vain_omistaja)
    "ehdotus_vahti",            # {} → {ehdotus_vahti: {vahdit: [{id, kohde, tila: kaynnissa|kunnossa|palautettu|oma_muutos|ei_tietoa|ei_palautunut, syy, ennen_c, nyt_c, tunteja, huone_c}]}}; vain luku
    # ── 🔌 HALLINTA 82 (Home 7, Niko 18.12.2026 Shelly EVE01) ──
    "lataus_aikataulu",         # 🔌 kytkinlaturi (Home 1 20.12.2026, versio annetaan julkaisussa: 1.140.0 / HALLINTA 107): {tyyppi: "kytkin", kytkin_entity, kh, versio, voimassa_asti, jaksot[]: {alku, loppu}, min_vaihto_s? (≥ 900)} ilman virta_entity:ä – vain on/off, jakso ja tauko ≥ 15 min, tuntematon tila → ei komentoja. Muuten: {virta_entity: number.*, kytkin_entity: switch.* (sama laite), kh, versio, voimassa_asti, jaksot[≤24]: {alku, loppu, ampeerit}}: ajetaan voimassa_asti (≤ 6 h) asti, sitten palautus
    "lataus_aikataulu_poista",  # {virta_entity? | kytkin_entity?}: aikataulu pois ja laturi takaisin talteen otettuun tilaan (kytkinlaturi: kytkimen tunnuksella)
    "lataus_aikataulu_tila",    # {aikataulut: [{virta_entity, kytkin_entity, kh, versio, voimassa_asti, nyt, viimeisin_virhe?, tauko_asti?}]}
    # ── 📒 HALLINTA 142 (varattu, Niko 1.1.2027): latauskirja – laturin mittarin varttikirja kotona (latauskirja.py). Numero nostetaan julkaisussa ──
    "latauskirja_aseta",        # {mittarit: [{tunnus, entiteetti: sensor.* (kWh|Wh), nimi?}], sopimus?: {moodi spot|kiintea, laskutus vartti|tunti, marg, siirto, siirto_yo?, yo_alku?, yo_loppu?, vero, kiintea?, alv?}, historia?: [{tunnus, nimi, sopimus?}] (Shellyn pilven mittari, jota ei ole HA:ssa)} snt/kWh sis. alv
    "hinnat_aseta",             # 💶 kodin yhteinen hintavarasto: {hinnat: [[vartin alku epoch s, snt/kWh sis. alv], …], haettu?, lahde?} → {uusia, ristiriitoja, hintoja, asti, …}; jo tallessa oleva hinta ei muutu
    "hinnat_tila",              # vain luku: {hintoja, ensimmainen, viimeinen, asti, haettu, lahde, ristiriitoja}
    "latauskirja_kuu",          # {kuukausi: YYYY-MM, mittarit?: [tunnus], palauta?: true} → {vartit [{t, m, kwh, la, ll, tark, h, eur}], aukot, tila kesken|alustava|valmis, puuttuu_tunteja, lukittu, versio, tarkiste}
    "latauskirja_tuonti",       # {kuukausi, mittari, lahde: shelly_pilvi|shelly_csv, tunnit: [[tunnin alku epoch s, kWh]], muut?: [saman paikan muut mittarit]} → {tuotu, ohitettu, kwh}; vain tunnit, joilta kirjassa ei ole mitään
    "latauskirja_korjaus",      # {t, mittari, kentta: ajoneuvo|maksaja, arvo, syy?} → korjaus-tietue; alkuperäinen vartti säilyy
    # ── 📷 HALLINTA 81 (Home 9, Niko 18.12.2026 Ring; 1.105.0) ──
    "kamera_kuva",  # {entiteetti: camera.*, leveys 160–1280 (oletus 640)} → {kamera_kuva: {tyyppi, kuva_base64 ≤ 400 kt, ...}}; vain luku, kuvaa ei tallenneta (kamerakuva.py; HALLINTA 98)
    "media_kuva",  # HALLINTA 113: {entiteetti: media_player.*} → {media_kuva: {tyyppi, kuva_base64 ≤ 150 kt, leveys ≤ 400}}; vain luku, kuvaa ei tallenneta (mediakuva.py)
    "kamera_tapahtumat",  # {entiteetti: event.*, tunnit ≤168, enintaan ≤100} → {tapahtumat: [{t, tyyppi}]} HA:n tallentimesta (kameratapahtumat.py), vain luku
    # ── 🧵 HALLINTA 80 (Home 2, Home 1 18.12.2026, W500 «Thread, Homey Pro»; numero annetaan julkaisussa) ──
    "matter_verkko",  # {laite_id}: Matter-laitteen verkko {tyyppi, verkko_nimi, rooli} solmun omista attribuuteista (vain luku, matterverkko.py)
    # ── 📻 HALLINTA 79 (Home 10, Niko 18.12.2026 Radio-opas; numero annetaan julkaisussa) ──
    "slzb_radiot",       # {host}: SLZB-radiot ([{idx, piiri, rooli, versio, portti, zha, tarjolla}]), vain luku
    "slzb_rooli_vaihda",  # {host, radio, rooli: zigbee|thread, vahvistettu: true, poista_zha?}: flash laitteen API:lla (vain katalogin tuotantofirmware)
    "slzb_rooli_tila",   # {vaihto: {vaihe, nro, virhe, huomio, …}}
    # ── 🔌 HALLINTA 77 (Home 10, Niko 18.12.2026 Sensibo: toisen paikan laite pois listasta; numero annetaan julkaisussa) ──
    "laite_kaytto",  # {laite_id, integraatio, poissa: bool, vahvistettu: true}: laiterekisterin disabled_by=user ↔ None; ei poistoa, ei tilin muutoksia
    # ── 🔑 HALLINTA 76 (Home 1 18.12.2026, ViCare OAuth vaihtoehto A; numero annetaan julkaisussa) ──
    "sovellustunnus_aseta",  # {domain: "vicare", client_id}: Client ID HA:n Sovellustunnuksiin (secret tyhjä, PKCE); idempotentti (sovellustunnus.py)
    # ── HALLINTA 75 (Home 6, Tekniset tiedot erä 3, Niko 18.12.2026 Vallox; numero annetaan julkaisussa) ──
    "entiteetit_poissa",       # {laite_id} → laitteen pois päältä olevat entiteetit [{entiteetti, nimi, alusta, syy, voi_ottaa_kayttoon}] (vain luku)
    "entiteetti_ota_kayttoon",  # {entiteetti, vahvistettu: true}: disabled_by=integration → None (HA lataa integraation uudelleen itse)
    # ── Thread-radion ohjattu asennus (E1b, HALLINTA 74; versionumero annetaan julkaisussa) ──
    "thread_tila",     # asennuksen vaihe + onko otbr/matter-integraatio käytössä (thread.py)
    "thread_asenna",   # {host, portti, nopeus, vahvistettu}: OTBR + Matter Server, vain radion asetukset (thread.py)
    # ── laitehaku (HALLINTA 70, Home 1 18.12.2026: Vallox lähiverkosta ilman IP-osoitetta; versionumero annetaan julkaisussa) ──
    "laitehaku",       # {domain: "vallox"}: kodin /24-aliverkko, portti 80 + WebSocket-kättely → [{host, varmistettu}] (laitehaku.py)
    "tila",            # HA-versio, integraatiot, Zigbee/Matter valmiina?
    "loydetyt",        # HA:n itse löytämät laitteet (zeroconf, dhcp, ssdp…)
    "flow_aloita",     # aloita integraation lisäys (vain KATALOGI)
    "flow_jatka",      # lähetä vaiheen kentät / valitse valikosta
    "flow_peru",       # keskeytä lisäys
    "loydetyt_lisaa",      # HALLINTA 112 (Home 1 antoi): {flow_idt} → taustatyö lisää löydöt yksi kerrallaan (ei lomakkeita, ei uudelleenkirjautumisia)
    "loydetyt_lisaa_tila", # HALLINTA 112 (Home 1 antoi): työn tila: kohteittain lisatty/kysyy/ei_lisatty/ei_enaa/ohitettu
    "zigbee_liitos",   # avaa Zigbee-pariliitos (zha.permit) 30–254 s
    "matter_koodi",    # lisää Matter-laite jakokoodilla (esim. Homeysta)
    "laitteet",        # laiterekisteri + alueet
    "nimea_laite",     # laitteen nimi ja huone
    # ── 1.3.0 (HALLINTA_VERSIO 2): vaiheet 2 ja 3 ──
    "hacs_tila",       # HACS asennettu? luettelon repojen tila
    "hacs_lataa",      # lataa luettelon repo HACSista (vaatii uudelleenkäynnistyksen)
    "itsepaivita",          # {versio, sha256} → Klevran julkaisun liite, tarkistus, vaihto, uudelleenkäynnistys (HALLINTA 65)
    "itsepaivita_palauta",  # edellinen versio takaisin varakopiosta (HALLINTA 65)
    "kaynnista_uudelleen",  # Home Assistantin uudelleenkäynnistys (viiveellä)
    "paivitykset",     # update-entiteetit + varmuuskopioiden tila
    "paivita",         # update.install yhdelle update-entiteetille
    "paivita_ohita",   # 1.71.0 (HALLINTA 48): update.skip «Ohita tämä versio»
    "paivita_palauta", # 1.160.4: update.clear_skipped, ohituksen peruminen
    # ⬆️ Päivitysten lopputulos ja erä (Home 5, Home 1 20.12.2026; HALLINTA-numero annetaan julkaisussa, tämä PR ei nosta versioita)
    "paivita_kaikki",    # {entiteetit?, varatut?: {entiteetti: syy}} → laiteohjelmistorivit peräkkäin, varatut ohitetaan (fail-closed; myös palvelimen ohjaamat laitteet); vastaus {era, kohteita, ohitetut}
    "paivita_era_tila",  # erän edistyminen ja kunkin laitteen lopputulos
    "autopaivitys",        # 1.71.0 (HALLINTA 49): automaattisten päivitysten asetukset, loki ja esteet
    "autopaivitys_aseta",  # 1.71.0 (HALLINTA 49): ryhmät, ajoikkuna ja odotus (päivää)
    "paivita_palatessa",       # 1.174.0: {entiteetti, vahvistettu} → kertatilaus: Shelly päivitetään, kun se palaa verkkoon (paivitapalatessa.py)
    "paivita_palatessa_peru",  # 1.174.0: {entiteetti}
    "paivita_palatessa_tila",  # 1.174.0: {tilaukset}
    "sovellukset",     # luettelon sovellusten (entiset lisäosat) tila
    "asenna_sovellus", # asenna ja käynnistä luettelon sovellus
    "varmuuskopio",    # luo varmuuskopio nyt
    # ── 1.6.0 (HALLINTA_VERSIO 3): radiot, signaali ja verkkoradion etsintä ──
    "radiot",          # antenni → vahvistimet → päätelaitteet, LQI/RSSI
    "etsi_radio",      # verkkoon kytketty Zigbee-radio ja sen socket-osoite
    # ── 1.7.0 (HALLINTA_VERSIO 4): automaatiot Home Assistantiin ──
    # 🔴 Tänne kirjoitettu ajastus ajetaan RASPBERRYLLÄ: se laukeaa vaikka
    # internetyhteys olisi poikki. Klevran oma ajastin pyörii Renderissä.
    "automaatiot",         # mitä HA:ssa on — Klevran omat eriteltynä
    "automaatio_kirjoita", # Klevran ajastus → HA:n automations.yaml
    "automaatio_poista",   # Klevran oma rivi pois (ei koske muihin)
    "automaatio_aja",      # HALLINTA 109: {tunnus} Klevran oma automaatio käsin (automation.trigger, skip_condition); vain klevra_
    "shelly_diagnoosi",    # HALLINTA 110: {laitteet[≤10]: {id, mac}} → {tulokset: [{id, tulos, loydokset, mitattu}]}; vain luku, ei osoitteita
    "automaatio_puuttuvat",  # HALLINTA 137: {} → {automaatiot[≤200]: {tunniste, puuttuvia}}; vain luku, ei nimiä eikä entiteettejä
    "shelly_analyysi",     # HALLINTA 111: {laitteet[≤5]: {id, mac}, ajo?} → {tulokset: [{id, tulos, loydokset, katkot, rssi, loki, mitattu, verkko?, itsekorjaukset?}]}; vain luku: diagnoosi + HA-historia 7 vrk + lokin luokat
    "ha_automaatio_kohde", # 1.64.0: {automaatio_id, vanha, uusi | poista, salli_tyhja?} HA:n oman automaation kohde vaihtoon/pois; {palauta} = Kumoa
    # ── 1.14.0 (HALLINTA_VERSIO 8): Zigbee-radion ohjattu asennus [Niko 30.11.2026] ──
    "radio_kartoita",  # lähiverkon SLZB: kumpi radio on Zigbee (kysytään radiolta)
    "zha_asenna",      # ZHA tunnistetulle radiolle ilman HA:n näkymää
    # ── 1.17.0 (HALLINTA_VERSIO 9): laiteryhmät [Niko 14.12.2026] ──
    "ryhmat",          # kodin ryhmät jäsenineen
    "ryhma_tallenna",  # uusi ryhmä tai nimen/jäsenten muutos (switch.<nimi>)
    "ryhma_poista",    # ryhmä pois (jäsenet jäävät)
    # ── 1.18.0 (HALLINTA_VERSIO 10): kytkimen kanavan sidonta valoon [Niko 14.12.2026] ──
    "kytkimet",        # Zigbee-kytkimet ja -painikkeet kanavineen
    "sidonnat",        # Klevrasta tehdyt sidonnat (valinnaisesti yhden kohteen)
    "sido",            # kytkimen kanava → valo (Zigbee Bind_req, toimii ilman HA:ta)
    "pura",            # sidonta pois (Unbind_req)
    # ── 1.20.0 (HALLINTA_VERSIO 11): laitehallinta ja huoneet [Niko 14.12.2026, HA-aukkojen kohta 2] ──
    "poista_laite",    # laite pois Home Assistantista (integraation oma poisto, esim. Zigbee-verkosta)
    "alueet",          # alueet (huoneet) ja kerrokset
    "alue_tallenna",   # uusi alue tai nimen/kerroksen muutos
    "alue_poista",     # alue pois (laitteet jäävät ilman aluetta)
    # ── 🏠 HALLINTA 89 (Home 5, Home 1 19.12.2026: kerrosten hallinta; numero ja versio nostetaan julkaisussa) ──
    "kerros_tallenna",  # {id?, nimi, taso?}: uusi kerros tai nimen/tason muutos (HA:n floor-rekisteri)
    "kerros_poista",    # {id}: kerros pois, alueet vapautuvat kerroksesta eikä huoneita poisteta
    "kerros_jarjesta",  # {idt: [...]}: kaikki kerrokset ylhäältä alas; ylin saa suurimman tason (HA:n level kasvaa ylöspäin)
    # ── 1.22.0 (HALLINTA_VERSIO 12): laitteen arvioitu teho sovelluksesta [Niko 14.12.2026] ──
    "tehot",           # laitteet, joille on annettu teho (arvioitu energia, sensor.py)
    "teho_aseta",      # yhden laitteen teho W; 0 poistaa arvioinnin
    "kiukaat",         # 🧖 saunan kiukaat (lämpöanturin mukaan arvioitu kulutus): asetukset, tila, tänään kWh
    "kiuas_aseta",     # {anturi, nimi, teho_w, asetukset}; teho 0 poistaa
    "kiuas_laske_takautuvasti",  # {anturi, alkaen?} → kulutus lämpöhistoriasta energia-anturin tilastoihin (HALLINTA 47)
    # ── 1.98.0 (HALLINTA_VERSIO 75→76): sovellustunnus_aseta – OAuth2-integraation Client ID (application_credentials, ViCare; Home 2, #145) ──
    # ── 1.97.0 (HALLINTA_VERSIO 74→75): entiteetit_poissa ja entiteetti_ota_kayttoon – laitteen pois päältä olevat entiteetit (Home 6, #143) ──
    # ── 1.96.0 (HALLINTA_VERSIO 73→74): Thread-radion tunnistus (Spinel) ja ohjattu asennus thread_tila/thread_asenna – OTBR verkkoradioon (Home 10, #140) ──
    # ── 1.95.0 (HALLINTA_VERSIO 72→73): IP-vaihdon seuranta – sama MAC uudessa osoitteessa → integraation host vaihtuu itsestään (Home 2, #135) ──
    # ── 1.94.0 (HALLINTA_VERSIO 71→72): anturi_historia – numeerisen entiteetin historia HA:n tilastoista, piilotettu/laite_versio havainnoissa (Home 6, #133) ──
    # ── 1.93.0 (HALLINTA_VERSIO 70→71): energia_integraali (laske energia tehosta) + Amina S -laturin quirk (Home 7, #132) ──
    # ── 1.92.0 (HALLINTA_VERSIO 69→70): laitehaku – laitteen haku lähiverkosta (Vallox ilman IP-osoitetta; Home 2, #131) ──
    # ── 1.91.5 (HALLINTA_VERSIO 69, ei uutta numeroa): lk_diagnoosi → ongelma (401:n problem+json peitettynä), jwt (claimit ilman allekirjoitusta), kokeet (api-version 2, ilman User-Agentia, auth/user); LK-korjaus vaihe A (Home 4) ──
    # ── 1.91.4 (HALLINTA_VERSIO 69, ei uutta numeroa): oletuspalvelin https://api.klevra.io (domainsiirto, vanha laskuposti.com toimii rinnalla) ──
    # ── 1.91.2 (HALLINTA_VERSIO 69, ei uutta numeroa): tehtävät taustakaistoissa (turva: palo/hälytin/Kotona-Poissa; yleinen), pääsilmukka ei odota; zwave_tila-vaiheiden aikaraja 5 s (klevra-home: nouto-p95 30–38 s) ──
    # ── 1.91.1 (HALLINTA_VERSIO 69, ei uutta numeroa): havainnoissa integraation iot_class (laitteen Ohjaus-kortti: paikallinen vai pilvi) ──
    # ── 1.91.0 (HALLINTA_VERSIO 68→69): lk_diagnoosi – myLK-kirjautumisen diagnoosi (vain tilakoodit ja kenttien nimet; Niko 18.12.2026, oma LK-integraatio vaihe 1) ──
    # ── 1.90.1 (HALLINTA_VERSIO 68, ei uutta numeroa): tila kertoo integraation ei_kaynnissa_alkaen (setup_retry/setup_error), jotta sovellus voi sanoa «ei ole käynnistynyt N minuuttiin» (LK #162) ──
    # ── 1.90.0 (HALLINTA_VERSIO 67→68): shelly_asetukset – Shellyjen mallit, inputit, in_mode ja paikalliset toiminnot vain lukuna (Shelly-kytkinten paikallistus, Niko 18.12.2026) ──
    # ── 1.89.0 (HALLINTA_VERSIO 67, ei uutta numeroa): yön automaattinen itsepäivitys ilman update.klevra_home-entiteettiä (palvelin antaa version ja tiivisteen havaintovastauksessa) ──
    # ── 1.88.3 (HALLINTA_VERSIO 67, ei uutta numeroa): sama sisältö kuin 1.88.2, jonka julkaisu jäi GitHubin virheen 500 vuoksi keskeneräiseksi luonnokseksi ──
    # ── 1.88.2 (HALLINTA_VERSIO 67, ei uutta numeroa): havainnoissa laite_nimi_oma (name_by_user asetettu), jotta Shelly Cloudin nimi ei yliaja HA:ssa annettua nimeä (klevra-home, Shelly-nimet) ──
    # ── 1.88.1 (HALLINTA_VERSIO 67, ei uutta numeroa): itsepäivitys lukee paketin loppuun (iter_chunked) ja kirjaa hylkäyksen syyn lokiin (klevra-home #702) ──
    # ── 1.88.0 (HALLINTA_VERSIO 66→67): omistaja_salasana_aseta – haltuunotossa merkityn omistajan uusi salasana; merkintä POST /api/klevra/haltuunotto HA-tunnistautuneena (haltuunotto.py) [Niko 17.12.2026] ──
    # ── 1.87.0 (HALLINTA_VERSIO 67): ei uusia toimintoja; tila → integraatiot-listaan syy (ConfigEntry.reason), kun integraatio ei ole käynnissä [Niko 17.12.2026, Vallox] ──
    # ── 1.86.1 (HALLINTA_VERSIO 65): ei uusia toimintoja; itsepäivityksen vaihto atomisesti renameat2 RENAME_EXCHANGE [Home 1 17.12.2026] ──
    # ── 1.86.0 (HALLINTA_VERSIO 65): itsepaivita ja itsepaivita_palauta – oma itsepäivitys GitHub-julkaisun liitteestä SHA256-tarkistuksella, ei HACSia [Niko 17.12.2026] ──
    # ── 1.85.1 (HALLINTA_VERSIO 64): ei uusia toimintoja; ZHA-asennus: HA:n oma porttilista, USB-löydön jatko, zha_tuntematon_vaihe palauttaa vaiheen tiedot [Niko 17.12.2026, SLZB-07Mg24 Pi 4] ──
    # ── 1.85.0 (HALLINTA_VERSIO 64): marketplace_hyvaksy (Marketplacen varoitus omistajalle sovelluksen hyväksynnästä); hacs_lataa ja hacs_tila HA:n sisäänrakennetulla Marketplacella (HA 2026.11+, config_entry.runtime_data), vanha HACS-polku säilyy; syyt marketplace_varoitus ja marketplace_pois_kaytosta [Home 1 17.12.2026] ──
    # ── 1.84.0 (HALLINTA_VERSIO 63): ei uusia toimintoja; kirjautumaton GET /api/klevra/laite (vuokralaite.py): {lunastettava, lunastettu} haltuunotolle, ei tunnistetta eikä salaisuutta [Niko 17.12.2026] ──
    # ── HALLINTA_VERSIO 62 (versio Home 1:ltä): ei uusia toimintoja; HACS_KATALOGI + angoyd/ha-lksystems (lksystems), binary_sensor «CubicSecure vuoto» (cubicsecure.py) [Niko 17.12.2026, CubicSecure suunnitelma b] ──
    # ── 1.83.1 (HALLINTA_VERSIO 62): ei uusia toimintoja; CubicDetector: vuotoanturin nimi ja paristoanturi % (CR123A) [Niko 17.12.2026] ──
    # ── 1.83.0 (HALLINTA_VERSIO 62): ei uusia toimintoja; CubicSecure (LK Systems / myLK) HACS-katalogiin ja vuotoanturi binary_sensor (moisture) [Niko 17.12.2026] ──
    # ── 1.82.0 (HALLINTA_VERSIO 61): pilvivarmuus_avain_vaihda (uusi salausavain kodin luovutuksen jälkeen) [Niko 17.12.2026] ──
    # ── 1.81.0 (HALLINTA_VERSIO 60): ei uusia toimintoja; sillan tunnuksen kierto (uusi_tunnus synkronointivastauksessa, kodin luovutus) [Niko 17.12.2026] ──
    # ── 1.80.2 (HALLINTA_VERSIO 59): ei uusia toimintoja; lukutoiminnot rinnakkain (enintään 3) ja tulos heti omalla kutsullaan (historiat nopeammin, #569) ──
    # ── 1.80.1 (HALLINTA_VERSIO 59): ei uusia toimintoja; lammitys_aikataulu_tila → laite_c ja laite_tavoite_c (tarkastus), pilvivarmuuden oletussäilytys 3 yötä + 2 viikkoa (#107) ──
    # ── 1.80.0 (HALLINTA_VERSIO 59): ei uusia toimintoja; lämmityksen käsin-ohitus 2 h (lammitys_aikataulu_tila → tauko_asti, tauko_syy) ja aikaleima-attribuutit ISO-tekstinä (#104) [Niko 17.12.2026] ──
    # ── 1.79.0 (HALLINTA_VERSIO 58): vuokralaitteen HA-käyttäjät (kayttajat, kayttaja_luo/_salasana/_esta) ja laite_kunto [Niko 17.12.2026] ──
    # ── 1.78.0 (HALLINTA_VERSIO 57): Music Assistant -liitos taustalla (musiikki_liita, musiikki_tila; varasto 300 s, integraatio automaattisesti) [Niko 17.12.2026] ──
    # ── 1.77.0 (HALLINTA_VERSIO 56): pilvivarmuuskopio «Klevra-pilvi» (HA:n varmuuskopioagentti, yöajo, säilytys 7+4, palautus ja siirto) [Niko 17.12.2026] ──
    # ── 1.73.1 (HALLINTA_VERSIO 51): ei uusia toimintoja; puhaltimen käsin-käynnistyksen lähde (kaynnisti: HA-käyttäjä / automaatio / HA:n ulkopuolelta) ──
    # ── 1.72.4 (HALLINTA_VERSIO 50): ei uusia toimintoja; epäonnistuneen sammutuksen jälkeen ei uutta käsin-hoitoa 60 min, kuvaukseen «sammuu» (miksi ei sammuteta nyt) ──
    # ── 1.72.3 (HALLINTA_VERSIO 50): ei uusia toimintoja; puhaltimen sammutus tarkistetaan 2 min päästä (ei_pysahtynyt, yksi uusintayritys) ──
    # ── 1.72.2 (HALLINTA_VERSIO 50): ei uusia toimintoja; kiukaan tila alustetaan lämpöhistoriasta käynnistyksessä (saunatila ei pääty uudelleenkäynnistykseen) ──
    # ── 1.72.1 (HALLINTA_VERSIO 50): ei uusia toimintoja; historiahaun argumentit HA:n järjestyksessä (limit=True → yksi rivi: suorat käyrät, sulkematon käynti, tyhjä liikehistoria) ──
    # ── 1.72.0 (HALLINTA_VERSIO 50): ei uusia toimintoja; kiukaan tila omana anturina `sensor.<kiuas>_tila` (pois/lampenee/yllapito) ja `kiukaat` → tila_anturi [Niko 16.12.2026, saunatila kiukaan mukaan] ──
    # ── 1.23.0 (HALLINTA_VERSIO 13): oppiva kylpyhuoneen puhallin kotona [Niko 14.12.2026] ──
    "puhaltimet",        # oppivat puhaltimet: tila, perustaso, opitut piikit, tapahtumat
    "puhallin_tallenna", # uusi tai muutettu (puhallin, kosteusanturi, saunan lämpöanturi, asetukset)
    "puhallin_poista",   # pois (Klevran käynnistämä puhallin sammutetaan)
    # ── 1.24.0 (HALLINTA_VERSIO 14): Klevran oma hälytin [Niko 14.12.2026] ──
    "halytin",                 # tila, anturit, sireeni, käyttäjien nimet, loki (ei koodeja)
    "halytin_viritys",         # Kotona (purku, koodi) / Kuorisuoja / Poissa; auki oleva anturi ohitetaan vain pyynnöstä
    "halytin_kayttaja",        # käyttäjä ja koodi (tiivisteenä); muutos vaatii olemassa olevan koodin
    "halytin_kayttaja_poista", # käyttäjä pois (koodilla)
    "halytin_asetukset",       # anturit (ovi/ikkuna/liike), sireeni, viiveet (koodilla)
    # ── 1.25.0 (HALLINTA_VERSIO 15): Kotona/Poissa ja läsnäolo [Niko 15.12.2026] ──
    "kotipoissa",              # paikan tila, jäsenet (puhelimet), asetukset, viimeisin toimenpide
    "kotipoissa_aseta",        # käsin Kotona/Poissa (+ paluuaika); väistyy jäsenen seuraavasta muutoksesta
    "kotipoissa_asetukset",    # lähtöviive, valot, poissaololämpö, termostaatit, hälytin, esilämmitys; 1.172.0: sammutus, paalla, ei_muutu, paalla_pimealla, tulo
    "kotipoissa_kokeile",      # 1.172.0: {suunta: lahto|tulo, vahvistettu: true} → tallennetut asetukset minuutiksi, sitten entinen tila takaisin
    "kotipoissa_kokeile_lopeta",  # 1.172.0: {} → palautus heti
    "lasnaolo",                # puhelimen ilmoitus kotona/poissa (laite_id, nimi; ei sijaintia)
    "lasnaolo_poista",         # 1.172.0: {laite_id} → puhelin pois jäsenistä (ei toimia); palvelin tunnistaa kyvyn kuvauksesta (laitteet_tuki)
    "sijainti_aseta",          # HALLINTA 138: {latitude, longitude} → HA:n kodin sijainti (omistajan vahvistus sovelluksessa)
    "sijainti_palauta",        # HALLINTA 138: {} → alkuperäinen sijainti takaisin
    # ── 1.26.0 (HALLINTA_VERSIO 16): poistettujen automaatioiden roskakori [Niko 15.12.2026] ──
    "poistetut",               # roskakorin rivit (tunnus, nimi, poistoaika; ei YAML:ia)
    "automaatio_palauta",      # poistettu automaatio takaisin samalla tunnuksella
    "poistettu_poista",        # rivi roskakorista pysyvästi
    # ── 👤 1.170.0: läsnäolon puuttuva kesto (Niko 28.12.2026); palvelin tunnistaa kyvyn versiosta ──
    "lasnaolo_tarkista",       # {} → korjattavat ja peruttavissa; vain luku
    "lasnaolo_korjaa",         # {vahvistettu, korjattavat[≤100]: {tunnus, tunniste}}; vain omistajan vahvistuksella
    "lasnaolo_korjaus_peru",   # {vahvistettu, tunnukset[≤100]}: vain muuttumattomat korjatut rivit ennalleen
    "ha_automaatio_poista",    # HALLINTA 55: HA:n oma automaatio (automations.yaml, id) roskakoriin; palautus automaatio_palauta
    # ── ☁️ Pilvivarmuuskopio (HALLINTA 56; klevra-home, Niko 17.12.2026 klo 7.35) ──
    "pilvivarmuus",             # tila: käytössä, kellonaika, avain asetettu, agentti rekisteröity
    "pilvivarmuus_aseta",       # {kaytossa, kello, yot, viikot} → HA:n automaattinen varmuuskopio + agentti klevra.pilvi
    "pilvivarmuus_nyt",         # varmuuskopio heti Klevra-pilveen
    "pilvivarmuus_avain",       # {julkinen} → HA:n avain puhelimen X25519-avaimella salattuna
    "pilvivarmuus_siirtoavain", # tämän HA:n kertakäyttöinen julkinen avain siirtoa varten (15 min)
    "pilvivarmuus_palauta",     # {backup_id, avain?} → HA:n palautus Klevra-pilvestä
    # ── HALLINTA 61: avaimen vaihto (kodin luovutus) ──
    "pilvivarmuus_avain_vaihda",  # {julkinen} → UUSI HA:n avain puhelimen X25519-avaimella salattuna
    # ── 🛒 HALLINTA 64: Marketplacen varoituksen hyväksyntä sovelluksesta (Home 1 17.12.2026, hyväksytty) ──
    #    Vain omistajan/Hallinnoijan pyynnöstä (palvelin tarkistaa roolin ja kirjaa muutoslokiin); kirjataan HA:n omistajakäyttäjälle.
    "marketplace_hyvaksy",     # {hyvaksyn: true} → Marketplacen varoitus hyväksytty omistajan HA-käyttäjälle
    # ── 🩺 HALLINTA 69: LK Systems -diagnostiikka (Home 1 18.12.2026, Klevran oma LK-integraatio, vaihe 1) ──
    # ── 💧 HALLINTA 91 (Home 4, Home 1 19.12.2026; versionumero annetaan julkaisussa): LK Systems angoyd → Klevran haara ──
    #    Vain omistajan painalluksesta vahvistuksen jälkeen. Varmuuskopio, HACSin oma poisto (vain tiedostot, config entry säilyy),
    #    haaran lataus; epäonnistuessa palautus varmuuskopiosta ja angoydin HACS-merkintä. Uudelleenkäynnistys erikseen.
    "lk_vaihda",               # → {vaihdettu, vaatii_uudelleenkaynnistyksen, varmistus} | Hylatty(lk_vanha_ei_asennettu, lk_haara_jo_asennettu, lk_vaihto_ei_tuettu, lk_vaihto_palautettu…)
    # ── 🔁 HALLINTA 94 (Home 4, koti 10 19.12.2026; versionumero annetaan julkaisussa): käynnistymättömän entryn uudelleenlataus ──
    "integraatio_lataa_uudelleen",  # {entry_id} → {ladattu, tila, syy?, iot_class?} | Hylatty(integraatio_ei_loydy, integraatio_jo_kaynnissa…)
    "lk_diagnoosi",            # → {lk: {login_status, login_avaimet, access_token{tyhja,jwt,pituus}, kayttaja_status, tulkinta…,
    #                              ongelma{title,status,type,detail}, jwt{alg,iss,aud,scp,azp,voimassa_s,claim_avaimet,userid_claim}, kokeet{…, rakenne_tokenin_userid: HTTP}}} EI tokenia, EI henkilötietoja
    # ── 👤 Vuokralaite: HA:n käyttäjät ja laitteen kunto (HALLINTA 58; Niko 17.12.2026 ~8.15) ──
    #    kayttajat.py. Luotava käyttäjä on AINA system-users; vaihto ja esto vain Klevran luomille; ei salasanoja tulokseen.
    "kayttajat",               # HA:n käyttäjät (ei järjestelmäkäyttäjiä), klevra_luoma-merkintä; ei tokeneita
    "kayttaja_luo",            # {nimi, tunnus, salasana, vain_lahiverkko?} → rajattu käyttäjä (system-users)
    "kayttaja_salasana",       # {kayttaja_id, salasana} → vain Klevran luoma käyttäjä
    # ── 🔑 HALLINTA 66: haltuunoton omistajan salasana (haltuunotto.py; Home 1 17.12.2026) ──
    "omistaja_salasana_aseta", # {salasana} → VAIN haltuunotossa merkitty omistaja (merkintä HA-tunnistautuneella pyynnöllä)
    "kayttaja_esta",           # {kayttaja_id, aktiivinen} → esto (tokenit kumotaan) tai palautus; vain Klevran luoma
    "laite_kunto",             # lauta, OS/Core-versio, levy (laji, koko, käyttö, kuluma), käynnistysaika; vain luku
    # ── 1.27.0 (HALLINTA_VERSIO 17): Home Assistantin automaation tiedot luettavina [Niko 15.12.2026] ──
    "automaatio_tiedot",       # laukaisimet, ehdot ja toiminnot suomeksi (automaatioselite.py); vain luku
    "liike_selvitys",          # {entiteetti} → miksi liike ei sytyttänyt valoa: ajojäljet, ehdot ja automaation tila (liikeselvitys.py); vain luku
    # ── 1.28.0 (HALLINTA_VERSIO 18): etäyhteys Cloudflaren tunnelilla [Niko 15.12.2026] ──
    "etayhteys_kaynnista",     # http-asetus (varmuuskopio + tarkistus), token Aulalta koodilla, lisäosa käyntiin
    "etayhteys_pura",          # lisäosa seis ja token pois (tunnelin poistaa Aula)
    "etayhteys_tila",          # http-asetus kunnossa?, http_vaihe (odottaa_vahvistusta, peruuntunut…), lisäosan tila; ei tokenia
    # ── 1.30.0 (HALLINTA_VERSIO 19): hälyttimen purku iPhonen Face ID:llä [Niko 15.12.2026] ──
    "halytin_avain_lisaa",     # laitteen julkinen avain, vain oikealla hälytinkoodilla
    "halytin_avain_poista",    # avaimen poisto koodilla
    "halytin_avaimet",         # luettelo (laite, nimi, aika), ei avaimia
    "halytin_haaste",          # kertakäyttöinen nonce 60 s
    "halytin_pura_faceid",     # allekirjoitettu haaste → purku; virheet samaan 5 yrityksen lukkoon
    # ── 1.31.0 (HALLINTA_VERSIO 20): Z-Wave [Niko 15.12.2026] (zwave.py) ──
    "zwave_tila",              # tikut, Z-Wave JS -sovellus, ohjain, asennuksen ja liitoksen vaihe
    "zwave_asenna",            # valittu USB-tikku → HA:n oma Z-Wave JS -lisäys (taustalla)
    "zwave_liitos",            # lisäys (valinnainen QR) tai poisto; pysähtyy 240 s jälkeen
    "zwave_pin",               # S2-laitteen PIN (5 numeroa); ei tallenneta
    "zwave_lopeta",            # lisäys tai poisto seis
    # ── 1.32.0 (HALLINTA_VERSIO 21): ei uusia toimintoja; `zwave_asenna` hyväksyy verkkoradion tcp://osoite:portti ──
    # ── 1.34.0 (HALLINTA_VERSIO 22): ohjattu Zigbee-liitos [Niko 15.12.2026] (zigbee.py) ──
    "zigbee_seuranta",         # liittyvät laitteet vaiheittain: liittyi → haastatellaan → valmis
    # ── 1.38.0 (HALLINTA_VERSIO 24): puhaltimen profiilit [Niko 15.12.2026] — ei uusia toimintoja: `puhallin_tallenna`
    #    hyväksyy asetuksissa `profiili` ja radonille tyhjän kosteusanturin; `puhaltimet` palauttaa myös `profiilit`. ──
    # ── 1.35.0 (HALLINTA_VERSIO 23): suoraan paritetun kytkimen irrotus valosta [Niko 15.12.2026] (zigbee.py) ──
    "zigbee_valon_ryhmat",     # valon Zigbee-ryhmät (Groups-klusteri), HA:n omat merkitty
    "zigbee_valon_ryhma_poista",
    # ── 1.52.0 (HALLINTA_VERSIO 30): puhaltimen asetus perus_min — käyttäjän alaraja tavalliselle kosteudelle ──
    # ── 1.51.1 (HALLINTA_VERSIO 30): heti-päivitys merkitään `osittainen: true` (palvelin ei siivoa sen perusteella) ──
    # ── 1.51.0 (HALLINTA_VERSIO 30): puhallin_historia hyväksyy kuukausi «YYYY-MM» ja vuosi (selaus) ja palauttaa kk- ja
    #    vuosijaksolle paivat [{paiva, kayntiaika_h}] (korjausehdotus #197, Varttivahdin malli) ──
    # ── 1.50.1 (HALLINTA_VERSIO 30): lähiverkko-ohjauksen jälkeen tila Klevraan heti (laheta_heti) ──
    # ── 1.50.0 (HALLINTA_VERSIO 30): lähiverkko-ohjaus [Niko 16.12.2026, hyväksytty] — kotiverkossa sovellus ohjaa
    #    suoraan /api/klevra/lahi (oma avain); pilvi jää varalle ja kaikelle muulle ──
    "lahi_yhteys",         # {uusi?: bool} → {avain, osoitteet, polku, otsake, lajit}
    "lahi_laiteavain",         # {laite} → {avain_id, avain, osoitteet, polku, vain_luku}: seinätaulun oma vain luku -avain (palvelimen portti: ominaisuus `laiteavain`)
    "lahi_laiteavain_poista",  # {laite} → {poistettu}
    # ── 1.53.0 (HALLINTA_VERSIO 31): Zigbee-radion vaihto [Niko 16.12.2026: SLZB-MR2 → SLZB-MRW10U] (radiovaihto.py) ──
    #    `radio_kartoita` palauttaa myös `vaihto` (toisen laitteen vapaa Zigbee-radio, kun ZHA käyttää vanhaa) ──
    "zha_vaihda_radio",    # {host, portti, radiotyyppi, nopeus} → HA:n oma siirto taustalla (varmuuskopio → uusi, vanha nollataan)
    # ── 1.54.0 (HALLINTA_VERSIO 32): USB-Zigbee-tikut [Niko 16.12.2026: SLZB-07Mg24] — ei uusia toimintoja:
    #    `radio_kartoita` listaa myös USB-tikut (usb: true, polku), `zha_asenna` ja `zha_vaihda_radio` hyväksyvät
    #    `polku`-kentän HA:n sarjaporttiluettelosta ──
    "zha_vaihto_tila",     # {siirto: {...}} siirron eteneminen: vaihe, vaiheet, valmis, virhe, vanha_nollaamatta
    # ── 1.59.1 (HALLINTA_VERSIO 37): ei uusia toimintoja; vesi_avaa hylkää (vuoto_aktiivinen), kun vuotoanturi on märkä ──
    # ── (versio Home 1:ltä): radion osoite pysyy, vaikka IP vaihtuu [Niko 16.12.2026] (radioosoite.py) ──
    #    radio_kartoita, zha_asenna, zha_vaihda_radio ja zwave_asenna käyttävät laitteen varmistettua mDNS-nimeä IP:n sijaan
    # ── 1.60.0 (HALLINTA_VERSIO 38): radion osoite pysyy, vaikka IP muuttuu [Niko 16.12.2026] (mDNS-nimi, saman laitteen korjaus) ──
    "radio_osoite",        # ZHA- ja Z-Wave-polut: IP vai nimi, toimiiko, laite, varmistettu mDNS-nimi
    "radio_osoite_korjaa", # {nimeen?} katkennut polku saman laitteen uuteen osoitteeseen; nimeen: toimiva IP → nimi
    # ── 1.61.0 (HALLINTA_VERSIO 39): Z-Wave-radion vaihto [Niko 16.12.2026] (zwave.py) ──
    "zwave_vaihda_radio",  # {polku} HA:n «Migrate controller»: NVM-varmuuskopio vanhalta → palautus uudelle (taustalla)
    # ── 1.68.0 (HALLINTA_VERSIO 45): ei uusia toimintoja; laite_historia, puhallin_historia ja energia_tunnit hyväksyvät `jalkeen` (vain uudet, #416) ──
    # ── 1.67.0 (HALLINTA_VERSIO 44): saunan kiukaan arvioitu kulutus lämpöanturin mukaan [Niko 16.12.2026] (kiukaat, kiuas_aseta) ──
    # ── 1.66.2 (HALLINTA_VERSIO 43): ei uusia toimintoja; automaatioiden turn_off-askeleet continue_on_error (#417) ──
    # ── 1.66.1 (HALLINTA_VERSIO 43): ei uusia toimintoja; löylyhuoneen nopea lämpeneminen aloittaa saunatilan, sauna päättyy vasta selvästi jäähtyneenä [Niko 16.12.2026, #414] ──
    # ── 1.66.0 (HALLINTA_VERSIO 43): oppivan puhaltimen löylyhuoneen oma anturi `sauna_lampo` [Niko 16.12.2026, #412] — ei uusia toimintoja ──
    # ── HALLINTA_VERSIO 40 (versio sovitaan julkaisussa): palaamattomat Zigbee-laitteet radion vaihdon jälkeen (palaavat.py) ──
    "zigbee_palaamattomat",     # {alkaen?} ei saatavilla tai ei kuultu siirron jälkeen; laji (valo/verkkovirta/paristo)
    "zigbee_maarita_uudelleen", # {ieee} ZHA:n uudelleenhaastattelu ja -määritys (HA:n «Reconfigure»); onnistuiko
    # ── 1.63.0 (HALLINTA_VERSIO 41): liitetyt kuormat [Niko 16.12.2026: Elisa Viihde + televisio] — ei uusia toimintoja:
    #    `teho_aseta` hyväksyy `liitetyt: [{nimi ≤ 40, teho_w}] ≤ 4`, `tehot` palauttaa myös `liitetyt` ──
    # ── 1.59.0 (HALLINTA_VERSIO 37): paloturva ja vesivuoto [Niko 16.12.2026, hyväksytyt oletukset] (paloturva.py) ──
    "palo_tila",       # hälytyksen tila, varoittimet (tila, paristo, hiljennyskyky), vuotoanturit, venttiili, kaiuttimet, lukot
    "palo_kuittaa",    # {vaara?, kuka?, halytys?} Klevran hälytys seis heti + varoittimen oma hiljennys, jos laitteessa on sellainen
                       #   131: `halytys` = palo.alkoi (s). Eri hälytystä ei kuitata: kuitattu false, syy eri_halytys | halytys_ohi
    "vuoto_kuittaa",   # 131: {anturit: [märät, jotka käyttäjä näki], aika? (1.167.0: rivin aika, muu vuoto → eri_halytys ja ajat {anturi: nykyinen aika}), kuka?} ääni ja toistuvat ilmoitukset pois; ei venttiiliä eikä vuotolukkoa
    "palo_asetukset",  # {asetukset: {kuulutus, valot, ilmanvaihto, ilmoitus, ha_ilmoitus, sireeni, vesi_sulku, kaiuttimet, venttiili, ohitetut, kuulutus_vali_s, aanenvoimakkuus, kaiuttimet_pois, televisiot (1.170.0)}, vahvistettu? (1.167.0: pois kesken hälytyksen, vain kun kaikki hälyttäjät ovat tavoittamattomia)}
    "palo_testaa",     # {huone?} testikuulutus kaiuttimiin ilman hälytystä
    "vesi_avaa",       # vesiventtiili auki (vuodon jälkeen)
    "vesi_sulje",      # vesiventtiili kiinni käsin
    # ── 1.58.0 (HALLINTA_VERSIO 36): laitteen päivän kulutus tunneittain [Niko 16.12.2026: lattialämmityksen laitenäkymä] ──
    "energia_tunnit",      # {entiteetti, jalkeen?} energia- (kWh/Wh) tai teho-anturi (W/kW) → tunnit [{tunti, kwh}], yhteensa, laji (HA:n tilastot)
    # ── HALLINTA_VERSIO 71 (versio julkaisussa, Home 1): laske energia tehosta + Amina S -laturin quirk [Niko 18.12.2026] ──
    "energia_integraali",  # {entiteetti} tehoanturi (W/kW) → HA:n integraaliapuri (kWh), sama alue; olemassa oleva palautetaan
    "amina_quirk_tila",    # → {laitteet, upstream, zhaquirks, versio_riittaa, asennettu, lahde}
    "amina_quirk_asenna",  # quirk (zigpy/zha-device-handlers PR #5450) custom_quirks_path-hakemistoon; uudelleenkäynnistys tarvitaan
    "amina_quirk_poista",  # Klevran quirk-tiedosto pois (esim. kun virallinen tuki on HA:ssa)
    # ── 1.69.0 (HALLINTA_VERSIO 46): kodin energiavirrat Lasku- ja Analyysi-osioon [Niko 16.12.2026] (energiajakso.py) ──
    "energia_jakso",       # {alku, loppu} ISO, ≤ 62 vrk → lahteet {rooli: [tilasto]}, tunnit [{tunti, verkosta, verkkoon, aurinko, akku_purku, akku_lataus}] (HA:n energiapaneeli)
    # ── Etähistoria (klevra-home energiahistoria-suoraan-1222.md; HALLINTA 128): sama vastaus kuin kotiverkon /historia ──
    "energia_historia",    # {alku, loppu: epoch s, laitteet?: [sensor.*] ≤ 20} → lahihistoria.hae:n vastaus; palvelin välittää sen muistin kautta eikä tallenna
    # ── 1.70.0 (HALLINTA_VERSIO 47): kiukaan kulutus takautuvasti lämpöhistoriasta [Niko 16.12.2026] (kiuas_laske_takautuvasti; kiukaat → takautuva) ──
    # ── 1.57.0 (HALLINTA_VERSIO 35): ei uusia toimintoja; `automaatiot` kertoo myös HA:n omien automaatioiden kohde-entiteetit (`ha_omat`), jotta sovellus ryhmittelee ne ──
    # ── 1.56.0 (HALLINTA_VERSIO 34): ei uusia toimintoja; halytin_asetukset hyväksyy anturilajit lasirikko (kuoren anturi) ja vuoto (24 h -vahti: kriittinen ilmoitus kaikissa tiloissa, sireeni vain viritettynä) ──
    # ── 1.55.0 (HALLINTA_VERSIO 33): lämmityksen aikataulu kotona [Niko 16.12.2026, klevra-home docs/suunnitelmat/LAMMITYS-OHJAUS.md erä B] ──
    "lammitys_aikataulu",         # {entity_id, kh, versio, voimassa_asti, jaksot[≤24]}: tilat lammitys/valmius/pois (climate), kayttovesi/pois (water_heater); ajetaan voimassa_asti (≤ 6 h) asti, sitten palautus
    "lammitys_aikataulu_poista",  # {entity_id?}: aikataulu pois ja laite takaisin talteen otettuun tilaan
    "lammitys_aikataulu_tila",    # {aikataulut: [{entity_id, kh, versio, voimassa_asti, nyt, viimeisin_virhe?, tauko_asti?, tauko_syy?, pito?: {syy: poissa|suljettu, alkaen}}]}; pito = aikataulu odottaa (Poissa tai suljettu paikka), ei komentoja
    # ── ⚡ Pörssiohjaus kotona (porssiohjaus.py; portti nimestä `porssi_kotona`, ei HALLINTA-numerosta) ──
    "porssi_saannot",             # {versio, saannot[≤40]: {entity_id, kh, tiiviste, perus_c, min_c?, max_c?, nosto_c?, lasku_c?, lasku_max_h?, halpa_raja_snt?, kallis_raja_snt?, ohita_asti?}} → {porssi: kuittaus}; tyhjä lista palauttaa ohjauksen palvelimelle
    "ennuste_aseta",              # 🔮 {tunnit: [[tunnin alku epoch s, snt sis. alv], …≤194], haettu, versio} → {ennuste: {tunteja, asti, haettu, ika_s, versio, vanhentunut}}; korvaa koko ennusteen, ei koskaan hinta()/vali()-vastauksiin
    "alylataus_aseta",            # 🚗 {tunnus, akku_kwh, nakyma? yo|viikko, tavoite_pros?, pienin_aamu_pros?, ajo_kwh_pv?, valmis_klo?, teho_kw?, katto_kw?, soc_anturi?, varaus_pros?+varaus_aika?} | {tunnus, poista: true} → {lataus: [suunnitelma]}; ei ohjaa laturia
    "kone_ajastus",               # 🧺 {tunnus k…, entiteetti button.*, kesto_min, maaraaika? epoch s, siirto_max_min? (puuttuu = 0 = ei siirretä), siirto_maaraaikaan? true, nimi?} → {kone_ajastus: {alku, loppu, kello, paiva, keskihinta_snt, takaraja}}; virhe ei_hintoja → palvelin ajastaa kuten ennen
    "kone_ajastus_tila",          # 🧺 {tunnus} → {kone_ajastus: null | {tunnus, kello, paiva, voi_siirtya, siirto_max_min, maaraaika epoch s|null, siirto: null | {vanha, uusi, snt}}}; vain luku
    "porssi_tila",                # → {porssi: {versio, nyt, hinnat_asti, saannot: [{entity_id, tiiviste, tila ajossa|odottaa|virhe, syy?, asti?, aika}]}}
    # ── 1.49.0 (HALLINTA_VERSIO 29): ei uusia toimintoja; puhaltimen perustaso 7 vrk:n mediaani ja sammutus heti perustason +
    #    marginaalin alla (Varttivahdin tapa, korjausehdotus #197 «yrittää liian kuivaksi»); tasanne 15 min ──
    # ── 1.48.0 (HALLINTA_VERSIO 29): laitteen historia, korjausehdotus #187 [Niko 16.12.2026 «milloin se on syttynyt ja
    #    milloin se on sammunut … onko se käynnistetty kytkimestä vai liiketunnistin vai ajastus»] ──
    "laite_historia",      # {entiteetti, tunnit ≤ 744, jalkeen?} → tapahtumat uusin ensin: aika, tila, syy, selite (lokikirjasta)
    # ── HALLINTA 72 (Home 6, klevra-home docs/suunnitelmat/tekniset-tiedot.md erä 2; numero Home 1:ltä 18.12.2026) ──
    "anturi_historia",     # {entiteetti, jakso 24h|7pv|30pv|30pvt|365pv} → {laji kertyva|mittaus|tila, yksikko, pisteet ≤ 500 (30pvt: tunnit, ≤ 750)} HA:n tilastoista
    "lampopumppu_tiedot",  # {} → {pumput: [{viestit, summat_kwh, sarjat_kwh, mittarit, tilat, asetukset, piirit, kasikaytto, ika_s}]} ViCare-integraation muistista; vain luku, ei pilvikutsua, vain omistaja. Ei nosta HALLINTA-numeroa (139 ja 141 julkaisematta): palvelin tunnistaa lisäosan versiosta
    "seuranta_tilasto",    # {alku, loppu: epoch s (≤ 8 vrk), entiteetit: [sensor.*|binary_sensor.*] ≤ 30} → {alku, loppu, askel_s, valmis_asti, sarjat: {eid: {laji mittaus, ka} | {laji kertyva, muutos, tila} | {laji tila, tilat, tunnettu}}, puuttuu}; valmiit tunnit HA:n tilastoista ja tilahistoriasta, vain luku (seurantatilasto.py). Ei nosta HALLINTA-numeroa: palvelin tunnistaa lisäosan versiosta
    "ilmanvaihto_tiedot",  # {} → {muoto: 1, koneet: [{laite, vastaa, tavoite_koti_c, tavoite_poissa_c, tavoite_tehostus_c, nopeus_koti, nopeus_poissa, nopeus_tehostus, suodatin_vaihdettu, suodatin_vaihto, ohitus_lukittu, profiili, kennon_tila, viat, puhaltimet_rpm, co2, hyotysuhde}]} vallox-integraation muistista (ilmanvaihtotiedot.py); vain luku, ei kutsua koneelle, vain omistaja. Ei nosta HALLINTA-numeroa: palvelin tunnistaa lisäosan versiosta
    # ── 🪵 HALLINTA 103 (Home 9, Kehittäjäloki, Niko 20.12.2026; numero Home 1:ltä) ──
    "kotiloki",            # {sarja?, kohta?, kerta?, tavua?} → {paalla, sarja, kerta, kohta, jatkuu, tapahtumat [{l, t, id, …}], riveja, tavua, vanhin, kello_varmistettu}; vain luku; keruu pois → {paalla: false}. Suljettu muoto: kotiloki.py KENTAT
    "ha_historia",         # {entiteetit[≤50], alku, loppu (ISO tai epoch; ≤14 vrk ja tallentimen säilytyksen sisällä), logbook?: false} → {historia [{e,t,tila}], logbook [{e,t,viesti,nimi,kuka}] | null, sailytys_pv, rajattu}; vain luku, ei tallenneta (kehittajahistoria.py)
    "paikka_tila_aseta",   # {tila: suljettu|kaytossa, ylla_c: °C|null (rajataan ≥ 5), versio ≥ 1} → {hyvaksytty, tila, ylla_c, versio, alustettu}; HALLINTA 104; suljettu paikka omistaa lämmön
    "paikka_tila",         # {} → {tila, ylla_c, versio, alustettu} (vain luku; palvelin lukee ja lähettää uudelleen, jos ei alustettu)
    "lampopiiri_aseta",    # {id, rele (switch.*), anturi (sensor.*), toimilaji nc|no, kaytossa, tila, tavoite_c (5–35), hystereesi_c, min_paalla_s, min_pois_s, vika {anturi_vanhenee_s, tila pois|sykli, sykli_paalla_s, sykli_pois_s}} tai {id, poista: true}; lisäksi lopetukset? [{rele, vapaa true|false|null}]: vapautuvan releen lämmitys pois vain luvalla true, vastaus `lopetukset` {rele: valmis|kesken|odottaa_lupaa}; HALLINTA 117
    "vaihe_analyysi",      # {vaiheet: [L1, L2, L3 (sensor.*, A tai W)], paivia ≤ 10, poissulje?, akku?, tuotanto?} → {versio: 2, laitteet, kuormitus, paivat, ehdotukset} (vain luku; HALLINTA 99, tulos versio 2)
    # ── Ohjattu koe «Tunnista vaihe» (vaihekoe.py). 🔴 EI nosta HALLINTA_VERSIOta: palvelin tunnistaa kokeen nimestä «vaihekoe» (OMINAISUUDET).
    #    Koe ajetaan kotona: laite palautetaan ilman palvelintakin ──
    "vaihe_koe",           # {entiteetti (switch.*|light.*|input_boolean.*), vaiheet, koe_id, paalla_vahvistettu?, akku?, tuotanto?} → {koe_id, tila: kaynnissa, kesto_s}; palaa heti, laite palautetaan aina
    "vaihe_koe_tila",      # {koe_id} → {tila, kerta, portaat, tulos, palautettu, syy} (vain luku)
    "vaihe_koe_keskeyta",  # {koe_id} → sama; koe loppuu seuraavalla sekunnilla ja laite palautetaan
    # ── 1.47.0 (HALLINTA_VERSIO 28): puhaltimen hiljainen aika (hiljainen_alku/_loppu minuutteina), korjausehdotus #179 ──
    # ── 1.46.1 (HALLINTA_VERSIO 28): kaikki_valot_pois kohdistuu vain oikeisiin valoihin (ei entity_categorya, ei
    #    piilotettuja, ei valoryhmiä) — ei HA:n «all» (sammuttaisi laitteiden merkkivalot) [Niko «erottele tekniikan valoista»] ──
    # ── 1.46.0 (HALLINTA_VERSIO 28): automaation toiminto {laji: kaikki_valot_pois} → light.turn_off entity_id all ──
    # ── 1.45.0 (HALLINTA_VERSIO 27): puhallin erottaa suihkun tilan yleisestä kosteudesta: käynnistys perustason yli vain
    #    tuoreesta noususta (45 min), tasanteella sammutus «ei_laske» ja este-taso, ettei sama taso käynnistä uudelleen ──
    # ── 1.44.0 (HALLINTA_VERSIO 27): «Jaettavat laitteet» -rajaus poistettu [Niko 15.12.2026 «Ota tuo ominaisuus pois joka
    #    rajoittaa»]: kaikki tuetut laitteet jaetaan aina; `jaetut` = kaikki jaettu, `jaa` tyhjentää vanhan valinnan ──
    # ── 1.43.0 (HALLINTA_VERSIO 27): ei uusia toimintoja; käsin tai muualta käynnistetty puhallin otetaan hoitoon ja
    #    sammutetaan kuivana (`kasin_sammutus`, `kasin_min_min`); jo käyvä puhallin siirtyy Klevran omistukseen ──
    # ── 1.42.0 (HALLINTA_VERSIO 27): puhaltimen historia ja tapahtumien korjaus [Niko 15.12.2026 «Varttivahti näyttää hyvin
    #    historia tiedon … pitemmältäkin ajalta»]; kuvaukseen ohjausloki (ok / virhe / ei_kay -hälytys) ──
    "puhallin_historia",   # {id, jakso: 24h|7pv|30pv|kk|vuosi, jalkeen?} → pisteet, käynnit, yhteenveto, tapahtumat
    "puhallin_tapahtuma",  # {id, alku, laji: suihku|sauna|muu|ei} → lajin korjaus (oppiminen)
    # ── 1.162.0 (HALLINTA_VERSIO 139): asukas lopettaa puhaltimen saunatilan, jäähtymistä ei odoteta [Niko 27.12.2026] ──
    "puhallin_sauna_lopeta",  # {id}
    # ── 1.41.0 (HALLINTA_VERSIO 26): ei uusia toimintoja; puhaltimen kuvaukseen käyrä (24 h), puhallin_tila, ohjausvirhe;
    #    epäonnistunut päällekytkentä uusitaan minuutin välein; sauna tunnistetaan huoneen lämmönnoususta (lampo_nousu) ──
    # ── 1.40.1 (HALLINTA_VERSIO 26): ei uusia toimintoja; puhaltimen historia luetaan taustalla (tallennus nopea) ──
    # ── 1.40.0 (HALLINTA_VERSIO 26): `jaa` hyväksyy {kaikki: true} (rajaus pois); uusi oppiva puhallin alustetaan anturin 72 h historiasta
    #    (perustaso heti, suihkupiikit, ehdotus `alkuanalyysi`) [Niko 15.12.2026 «rakentaa jo alkuun profiilin»] ──
    # ── 1.39.0 (HALLINTA_VERSIO 25): «Jaettavat laitteet» sovelluksesta [Niko 15.12.2026: «miksi joulukuusi ei näy»] ──
    "jaetut",          # rajaus päällä? jaetut ja ehdokkaat (laitteet, joita Klevra ei näe)
    "jaa",             # lisää (tai poista) laitteita jaettaviin; silta latautuu uudelleen  # valo pois yhdestä ryhmästä; HA:n omaa ryhmää ei
    # ── 🛍 Sovelluskauppa (HALLINTA 51) [Niko 16.12.2026 ~22.20] ──
    "kauppa",                    # Supervisorin kaupan sovellukset {haku?, ryhma?}
    "sovellus_tiedot",           # {slug}: README tiivistettynä, luokitus, tila, automaattinen käynnistys
    "sovellus_kuvake",           # {slug}: kuvake base64 (≤ 60 kt)
    "sovellus_asenna",           # {slug, vahvistettu?}: yhteisön sovellus vain vahvistettuna
    "sovellus_kaynnista",        # {slug}
    "sovellus_pysayta",          # {slug}
    "sovellus_kaynnistys_auto",  # {slug, auto}
    # ── HALLINTA 52: musiikki (Music Assistant) ──
    "musiikki_soittolistat",  # MA:n soittolistat {nimi, uri, kuva} ja MA-soittimet {entity_id, nimi}; ei MA → ma: false
    "musiikki_haku",          # {haku, raja}: kappaleet, artistit, albumit, listat ja radiot (musiikkihaku.py)
    "musiikki_jono",          # {entity_id}: nyt soiva ja seuraavat 20
    "musiikki_lista",         # {uri, alku, raja}: soittolistan tai albumin kappaleet sivuittain
    # ── ⏰ Ajastettu musiikki ja herätys (Niko 29.12.2026, musiikkiajastus.py, docs/MUSIIKKIAJASTUS.md) ──
    "musiikkiajastus_tila",   # {} → {musiikkiajastus: {ajastukset, soi, torkut, tulos, koe, tulo, lahto, tulo_tulos, tunnistimet}}; vain luku
    "ajastusseuranta_tila",   # {} → {ajastusseuranta: {tuki, alkaen, uusinta, rivit, kesken, ajastukset}}: syttyivätkö valot ajallaan (1.176.0, docs/AJASTUSSEURANTA.md)
    "ajastusseuranta_aseta",  # {lupa_s, valot}: uuden yrityksen lupa vanhenee itsestään, 0 = pois
    "ajastusseuranta_lopeta", # {id}: palaavaa valoa ei enää sytytetä
    "shelly_ajastukset",      # {entity_id}: yhden Shellyn omat ajastukset (vain luku)
    "tilannemusiikki",        # {teko: vaihda|soita|pysayta, id, musiikki} → {tulos: soi|pysaytetty|ei_soinut}; tilanteen musiikki sovelluksen napista (1.179.0)
    "musiikkiajastus_tee",    # {teko: tallenna|paalle|poista|kokeile|lopeta|torkku|tulo_tallenna|tulo_paalle|lahto_tallenna, ajastus?, tulo?, id?, paalla?, pysayta?} → sama vastaus
    # ── 🚿 Kovemmalle suihkun ajaksi (Niko 29.12.2026 klo 18.29, suihkuaani.py, docs/SUIHKUAANI.md) ──
    "suihkuaani_tila",        # {} → {suihkuaani: {kaiuttimet, anturit}}; vain luku
    "suihkuaani_tee",         # {teko: aseta|kokeile|palauta, id, asetukset?} tai {teko: sauna, sauna, omistaja} → sama vastaus
    # ── 🎵 HALLINTA 57: Music Assistant -liitos sovelluksesta (taustatyö + tila) ──
    "musiikki_liita",         # käynnistää liitoksen taustalle (varasto, asennus, käynnistys, integraatio) ja palaa heti
    # ── 🎧 Spotifyn liitos (Niko 27.12.2026, spotify.py, docs/SPOTIFY-LIITOS.md). Kytkimen takana, oletus pois. ──
    "musiikki_kayttoonotto",  # {vahvistettu, vahvistettu_aika} → {kayttoonotto: valmis|jo_valmis}
    "spotify_aloita",         # {vahvistettu, vahvistettu_aika} → {spotify: tila}
    "spotify_uudelleen",      # {vahvistettu, vahvistettu_aika, vahvistus_id} → {spotify: tila}; olemassa oleva lähde uudelleen Soloistilla
    "spotify_connect",        # {vahvistettu, vahvistettu_aika, vahvistus_id} → {spotify: tila}; Klevran kaiuttimet Spotify-sovelluksen laitelistaan
    "musiikki_synkkaa",       # {vahvistettu, vahvistettu_aika, vahvistus_id, itse?} → {soittolistahaku: {aloitettu, haku}}; Spotifyn soittolistat heti, enintään kerran 5 minuutissa
    "spotify_tila",           # {} → {spotify: tila}; vain luku
    "spotify_jatka",          # {liitos, lupa: true} | {liitos, syote: {julkinen, sinetti}} → {spotify: tila}; avain vain salattuna
    "spotify_peru",           # {liitos} → {spotify: tila}
    # ── 📻 Radiokanavat (Niko 28.12.2026, radio.py, docs/RADIO.md). Käyttöönotto kytkimen takana, oletus pois. ──
    "radio_aloita",           # {vahvistettu, vahvistettu_aika, vahvistus_id} → {radio: {tila, lisatty}}; lisää vain RadioBrowser-lähteen
    "radio_kanavat",          # {} → {radio: {ma, tila, kanavat, viimeksi}}; vain luku, ei logoja
    "musiikki_kunto",         # {} | {vahvistettu, vahvistettu_aika, vahvistus_id} → {musiikki_kunto}; vain luku, moottori vain vahvistettuna (soittosyy.py)
    "musiikki_tila",          # vaihe, viimeisin virhe, asennettu/tila, integraatio, MA:n käyttöönotto, Spotify
    # ── 🔌 HALLINTA 68 (Home 1 18.12.2026): Shelly-kytkinten paikallistaminen, lähtötieto (shellyasetukset.py) ──
    "shelly_asetukset",       # malli, input-tyypit, in_mode, laitteen paikalliset toiminnot (isäntä+metodi); vain luku, ei salaisuuksia
    "shelly_tulot",           # {alku, maara ≤ 5} → tulot, in_mode ja suorat toiminnot laitetunnuksin; ei nimiä, IP:tä, MACia eikä salaisuuksia; nukkuvat ohitetaan
    # ── 🔌 Shelly-kytkin → valo suoraan (suunnitelma SHELLY-KYTKIMET-SUORAAN-1222 erä 2, shellysuora.py): vain Klevran nimeämät toiminnot ──
    "shelly_suora_luo",         # {lahde:{mac,tulo}, kohde:{mac,kanava,laji: switch|light}, toiminto: toggle|on|off|seuraa} → {tulos: luotu|jo_olemassa, toiminto_idt, paalla, tulotyyppi, kayttajan_toimintoja}; uusi/muutettu pois päältä
    "shelly_suora_tila_aseta",  # {mac, toiminto_idt, paalle} → {tulos: paalla|pois}; luetaan takaisin
    "shelly_suora_muu_tila",    # {mac, tulo, toiminnot:[{id, tapahtuma}], paalle} → {tulos: paalla|pois}; VAIN käyttäjän oman toiminnon enable, käyttäjän luvalla
    "shelly_sammutusaika",      # {mac, kanava, sekunnit?: 0 = pois | 30..86400} → {tulos: luettu|asetettu, paalla, sekunnit, in_mode}; ilman sekunteja vain luku
    "shelly_suora_poista",      # {mac, toiminto_idt} → {tulos: poistettu}
    "shelly_tulo_kaanteinen",   # {mac, tulo, kaanteinen, ennen} → {tulos: muutettu|jo_oikein, kaanteinen}; vain Input invert, omistajan luvalla, luetaan takaisin (lisäosa 1.176.0)
    # ── 🧹 Tyhjien laitteiden siivous (HALLINTA 121, siivous.py): vain Klevran merkintöjen laitteet ilman yhtään entiteettiä ──
    "tyhjat_laitteet_tila",     # → {tyhjat_laitteet: {maara, laitteet:[{id, nimi}]}}; vain luku
    "tyhjat_laitteet_siivoa",   # {laitteet:[id], vahvistettu:true} → {tyhjat_laitteet: {poistettu, ohitettu}}; ehdot tarkistetaan uudelleen
    # ── 🧖 HALLINTA 132 (Home 9, Niko 24.12.2026; numero Home 1:ltä; 129–131 muilla, HALLINTA_VERSIO nostetaan julkaisussa) ──
    # ── 🌐 lisäosa 1.160.3 (26.12.2026, HALLINTA 138 ennallaan): internetin nopeusmittaus ──
    "nettinopeus_mittaa",  # {} → {aloitettu}; tulos lisäosan tiedoissa (nettinopeus.py), asetukset havaintovastauksessa
    # ── 🔊 Kaiuttimet (Niko 27.12.2026, kaiuttimet.py; HALLINTA 138 ennallaan, palvelin tunnistaa integraation versiosta 1.161.0). Ei Bluetooth-osoitteita. ──
    "kaiuttimet_tila",     # {} → {kaiuttimet_tila: {tila, kaiuttimet, halytys, …}}; vain luku
    "kaiuttimet_asenna",   # {vahvistettu: true} → {aloitettu}; asennus, päivitys, käynnistys ja avain taustalla
    "kaiuttimet_asetukset",  # {sauna_kaikkiin?, hiljaiset?: {alku, loppu}|null, tapahtumat?: [avain], 1.170.0: kuulutuskieli?: fi|sv|da|nb|en, kuulutustaso?: 10–100|null, soittimet?: {tunnus|media_player: {kuulutukset?, ero?: −20…20}}, katselun_aikana?, hereilla_laturissa?} → {asetukset}
    # ── 🧖 Milloin sauna on lämmin (Niko 28.12.2026, saunaoppi_ha.py; HALLINTA 138 ennallaan, palvelin tunnistaa versiosta 1.171.0). Ei ohjaa kiuasta. ──
    "sauna_tila",          # {} → {sauna: {asetukset, nyt, mittarit, automaatiot, kerrat, vuorot, ehdotus}}; vain luku
    # ── 🚗📒 HALLINTA 144 (varattu, Niko 1.1.2027): ajokirja – auton matkamittarin lukemat kotona ja niistä tehty ajopäiväkirja (ajokirja.py). Numero nostetaan julkaisussa ──
    "ajokirja_aseta",           # {autot: [{tunnus, mittari: sensor.* (km|mi|m), sijainti?: device_tracker.*, nimi?, keruu?: true, paikat?: true}]} → {autot}; vain omistaja; ei komentoja autolle
    "ajokirja_tila",            # {} → {autot: [{tunnus, nimi, keruu, paikat, kertynyt_alkaen, kuukausia, lukema_km, lukema_aika, kirja_alkaen, sailytys_kk}]}; ei ajoja eikä paikkoja
    "ajokirja_kayttoon",        # {auto, alkaen: YYYY-MM} | {auto, pois: true} → {auto, kirja_alkaen}; vain omistaja; kirja on vapaaehtoinen, takautuva alku sallittu
    "ajokirja_kuu",             # {auto, kuukausi: YYYY-MM} → {kaytossa, ajot [{id, t0, t1, km, la, ll, tyyppi, lahto?, maaranpaa?, tarkoitus?, taydennetty?}], aukot, km {tyo, oma, merkitsematta, aukko, yhteensa}, lukittu, versio, tarkiste}; ilman kirjaa vain {kaytossa: false}
    "ajokirja_merkitse",        # {auto, kuukausi, ajo, tyyppi: tyo|oma, tarkoitus?, lahto?, maaranpaa?, reitti?, muu_kuljettaja?} → kuun vastaus; aiempi merkintä säilyy; oman ajon paikat poistetaan
    "ajokirja_lukitse",         # {auto, kuukausi} | {auto, kuukausi, avaa: true} → kuun vastaus; lukko vaatii päättyneen kuukauden ja jokaisen ajon merkittynä
    "ajokirja_paikat_kielto",   # {auto, antaja: hex 16–64, kielto: bool} | {auto, antaja, kysy: true} (vain kysely) → {auto, paikat, oma_kielto}; kodin jäsen kieltää paikkojen tallennuksen; vain sama antaja voi purkaa oman kieltonsa
    "ajokirja_paivarahat",      # 💶 {auto, kuukausi} → {matkat [{id, t0, t1, km, ylaraja_km, lahto, paluu, ehdotus, vastaus}], yhteensa_eur, tyopaikka, paikat}; ominaisuus ajokirja_paivaraha; ehdotus, ei päätös
    "ajokirja_paivaraha_vastaa",  # 💶 {auto, kuukausi, matka, tyomatka, kohde?, ateriat?, etaisyys?} | {auto, kuukausi, tyopaikka: nimi|null} → kuukauden päivärahat; vain omistaja
    "ajokirja_poista",          # {auto, kirja?: true} → {poistettu}; «Poista kertyneet»; vain omistaja; käytössä oleva kirja poistuu vain, kun kirja: true
    "sauna_aseta",         # {paalla?, anturi?, tavoite?: 50–90, kuulutukset?: {alku?, yleensa?, viisi?, yksi?, lammin?}} → {sauna}
    "sauna_puhuja",        # {puhuja: klevra|koti, vahvistettu?} → {sauna}; klevra kytkee kodin oman puhuvan automaation pois, koti palauttaa sen
    "sauna_unohda",        # {vahvistettu: true} → {sauna}; opitut kerrat pois
    "sauna_kokeile",       # {} → {kuului}
    "kaiutin_haku",        # {kesto_s?, sovitin?: nro} → {tehtava}; sovitin 1.169.0
    "kaiutin_tehtava",     # {id, peru?} → {tehtava}
    "kaiutin_liita",       # {loyto, nimi, huone, sovitin?: nro, ylita_suositus?} → {tehtava}
    "kaiutin_aseta",       # {tunnus, nimi?, huone?, viive_ms?, pida_hereilla?: true|false} → {kaiutin}
    "kaiutin_ohjaa",       # {tunnus, voimakkuus?, mykistetty?} → {kaiutin}
    "kaiutin_kokeile",     # {tunnus} → {kaiutin}; {luettelo: true, kieli?} → {kuulutukset}; {tunnus|"kaikki", aani, kieli?} → {kokeilu}; {aani, tapahtuma: true, lisa?, tunniste?} → {tapahtuma}; {media_player, aani, kieli?} → {kokeilu: {soittimet}} (1.170.0)
    "kaiutin_yhdessa_tila",   # {} → {yhdessa: {soittimet: [{media_player, nimi, tila: paalla|pois|ei_tue|ei_tarjolla|ei_vastaa, soi, kaytossa, ryhmassa, viive_ms,
                              # sama_laite, katkennut: esto poistuu kytkimestä, uudelleen: ei_tue voi kokeilla uudelleen, tv_kiinni,
                              # aani: {paalla, taso}, aani_lukittu: true|false|null, pudonnut}], tyo}}; vain luku
    "kaiutin_yhdessa_aseta",  # {media_player, paalla, vahvistettu} → {aloitettu}; koe taustalla, epäonnistunut palautetaan
    "kaiutin_yhdessa_viive",  # {media_player, viive_ms: 0–5000} → {viive_ms}
    "kaiutin_yhdessa_aani",   # {media_player, paalla: bool} tai {media_player, taso: 0–100} → {aani: {paalla, taso}}; Music Assistantin vaimennus
    "kaiutin_yhdessa_sointi", # {media_player, basso, keski, diskantti: −6…6, valinta?} → {sointi: {basso, keski, diskantti, valinta, tila: pois|paalla|halytys, selite, raja}} (1.173.0)
    # ── 🎯 Tahdistus puhelimen mikrofonilla (1.170.0, tahdistus.py). Ääntä ei tule kotiin: vain laite, ero ja hajonta. ──
    "kaiutin_tahdistus_tila",    # {istunto?} → {tahdistus: {soittimet, istunto, loppu, muutos, tulos, entiset, vaihtelu}}; istunto kertoo, että puhelin on mukana
    "kaiutin_tahdistus_aloita",  # {media_playerit: 2–8, vahvistettu, hiljainen_ok?, uusi_vertailu?, jatka_muilla?} → {istunto}; jatka_muilla: estävä kaiutin jää pois (istunto.pois) (1.177.0)
    "kaiutin_tahdistus_vuoro",   # {istunto, media_player} → {vuoro, kuuluu}
    "kaiutin_tahdistus_tulos",   # {istunto, mittaukset: [{media_player, ero_ms, hajonta_ms}], mittaamatta?: [{media_player, syy: ei_kuulu|vaihtelee|muuttui, muutos_ms?}]} → {istunto}
    "kaiutin_tahdistus_taso",    # {istunto, media_player?} → {taso, katossa}; mittausääni portaan kovemmaksi, katto 70, hiljaisena aikana 40 (1.177.0)
    "kaiutin_tahdistus_kuuntele",  # kuten aloita → {istunto}; mittausääni kaikista yhtä aikaa, viiveet voimassa (1.177.0)
    "kaiutin_tahdistus_saada",   # {istunto, media_player, suunta: aikaisemmaksi|myohemmaksi, askel_ms: 5|20} tai {istunto, peru: true} → {viiveet} (1.177.0)
    "kaiutin_tahdistus_valmis",  # {istunto} → {istunto}; säädetyt viiveet jäävät, muu palautetaan (1.177.0)
    "kaiutin_tahdistus_lopeta",  # {istunto} → {lopetettu}
    "kaiutin_tahdistus_kayta",   # {istunto} → {aloitettu}; viiveet käyttöön, kaikki tai ei mitään
    "kaiutin_tahdistus_palauta",  # {} → {aloitettu}; viiveet ennen tahdistusta
    # ── 🔘 Kytkinten yhteydet ja painallukset (1.168.0, kytkinyhteydet.py). Vain luku ja kuuntelu; painallukset enintään 7 vrk ja vain omistajalle. ──
    "kytkin_yhteydet",        # {} → {kytkin_yhteydet: {kuuntelu, kytkimet, ryhmat, automaatiot, painallukset}}
    "kytkin_kokeilu",         # {laite_id?, lue_yhteydet?, jatka?: id, kuitattu?: versio} → {kytkin_kokeilu}: 60 s kuuntelu; lue_yhteydet lukee valitun kytkimen taulukon sen painalluksesta;
                              # jatka antaa samalle kokeilulle 60 s lisää (yhteensä enintään 16 min), kuitattu = versio, jonka palvelin on saanut
    "kytkinkohteet",          # {tilanteet?} → {kytkinkohteet: {tuki, kohteet, tilanteet, saannot}} (vain luku, 1.174.0)
    "kytkinkohde_saannot",    # {} → pelkät säännöt (vain luku)
    "kytkinkohde_kirjoita",   # {nimi, laukaisimet: [{laite_id, kanava, komento, teko}], kohde | tilanne + tilanteen_sisalto, sammuu_min?, kosteus_jatkaa?, korvaa?}
    "kytkinkohde_kirjoita_monta",  # {saannot: [sama kuin kirjoita, 1–8], korvaa?}: kaikki tai ei mitään (1.175.0)
    "kytkinkohde_tilanne",    # {id, tilanne | null}: tilanteen uusi sisältö, jos jokin painike ajaa sitä
    "kytkinkohde_kokeile",    # sama kuin kirjoita: minuutin kokeilu, laite palaa entiseen tilaansa
    "kytkinkohde_kokeile_tila",
    "kytkinkohde_kokeile_lopeta",
    "kytkin_kokeilu_tila",    # {id, versio?} → {kytkin_kokeilu}; sama versio odottaa uutta painallusta enintään 5 s
    "kytkin_mallit",          # {tiiviste, mallit: [{avain, painikkeet: [{paikka, laukaisimet}]}], esikatselu?, vahvistus?} → {kytkin_mallit}: opetettujen kytkinten painikkeet kodin muistiin, ei ohjausta (1.176.0)
    "kytkin_seuranta",        # {kaytossa} → {kytkin_seuranta}; pois poistaa kertyneet painallukset
    # ── 🌐 Verkko-osoitteet (verkkoosoitteet.py). Vain luku ja vain omistajalle; ei MAC-osoitteita. ──
    "verkko_osoitteet",       # {} → {verkko_osoitteet: {alueet, haku, laitteet: [{laite_id, nimi, huone, ip, uusi_ip, kiintea, wifi, rssi, vastaa, ha_alue, ongelmat}]}}
    "kaiutin_kunto",       # {tunnus} → {kunto: {havainnot: [{taso: ei|od|ok, teksti}], teksti}}; {kaikki: true} → {bluetooth} ilman osoitteita ja nimiä; vain luku
    "kaiutin_yhdista",     # {tunnus} → {tehtava}
    "kaiutin_siirra",      # {tunnus, sovitin: nro, ylita_suositus?} → {tehtava}; toiselle Bluetooth-sovittimelle (1.168.5, Klevra Kaiuttimet 0.2.2)
    "kaiutin_kunto_alusta",  # {tunnus} → {kunto}; mittaus alkaa alusta, ääni ei katkea (1.169.1, Klevra Kaiuttimet 0.4.1)
    "kaiutin_sointi",      # {tunnus, basso, keski, diskantti: −6…6, valinta?} tai {tunnus, vertaa: ennen|nyt} → {kaiutin}; vain musiikki (1.169.0, Klevra Kaiuttimet 0.4.0)
    "kaiutin_katkaise",    # {tunnus} → {kaiutin}
    "kaiutin_unohda",      # {tunnus, vahvistus: true} → {poistettu}. Myös tilan `jaaneet`-rivin tunnus
    # ── 🚶 Tunnistimen palautus (tunnistinpalautus.py, 1.170.0). Kaikki: {entiteetti: binary_sensor.*} → {tunnistin: {tila, muuttunut, kuultu, lqi, paristo, esto, kaynnistyy, muut}} ──
    "tunnistin_tila",         # vain luku
    "tunnistin_kysy",         # pyytää tilan taustalla; vastaus on tila ennen kyselyä
    "tunnistin_kaynnista",    # {vahvistus: true}; vain Shelly, ei suojattua laitetta; vastaus on tila ennen käynnistystä
    "saunaohitukset",      # {entiteetti: automation.*} → {saunaohitukset [{alku, loppu|null}]} uusin ensin, ≤20; vain luku
    # ── 🌡️ Huonelämmitys, vaihe 1 (huonelammitys.py, HALLINTA 140 varattu). EI OHJAA: kaksi lukua ja kaksi kirjoitusta vain lisäosan omaan talteen ──
    "huonelammitys_tila",     # {huoneet [{huone, anturi, laitteet}], ilmanvaihto?} → näkymä: huoneet, kuumat/kylmät tunnit 7 vrk, ehdotettu tavoite, ehdotukset; ohjaus_kaytossa aina false
    "huonelammitys_rele",     # {entity_id: switch.*} → {rele: {initial_state, auto_on, auto_on_delay_s, auto_off, ajastuksia, vikaturva_nc, toinen_ohjaaja}}; vain luku Shellyn omista asetuksista
    "huonelammitys_huone",    # {huone, lattia?, lammitystapa?, tavoite_c?, vanha_nimi?} → {ok, huone}; vain omistaja; tallentuu kotiin, ei laitteelle
    "huonelammitys_palaute",  # {huone, laji kylma|sopiva|kuuma|lattia_kylma, antaja, aika?} → {ok, jo?, kuittaus {koodi, ohjaa: false}}; yli 2 min vanha aika → palaute_vanhentunut; myös jaetun kodin asukas
)

# ══ 1.11.0 (HALLINTA_VERSIO 7): LAUKAISIMET, EHDOT JA SÄÄENNUSTE ══════════
# [Niko 20.11.2026 klo 09.10: «mahdollisimman monipuolisia automaatio
#  vaihtoehtoja mitkä pystyvät triggeröimään toiminnan kuten kellonaika
#  auringonnousu ja lasku … jos ennustetaan lunta tai vesisadetta tai tulee
#  pakkasta se voisi ennakoida esimerkiksi pakkas vahdin»]
#
# 🔴 UUSI TOIMINTO EI LISÄTTY. Nämä ovat `automaatio_kirjoita`:n kenttiä, ei
# uusia hallintatoimintoja: sama portti, sama tarkistus, sama katto. Yksi
# toiminto joka osaa enemmän on turvallisempi kuin viisi uutta toimintoa.
#
# 🔴 VALKOINEN LISTA, EI VAPAA MUOTO. Palvelin saa pyytää vain näitä lajeja.
# Tuntematon laji hylätään — ei ohiteta hiljaa: hiljaa ohitettu laukaisin
# tarkoittaisi automaatiota, joka ei laukea koskaan, ja käyttäjä näkisi sen
# rivin Klevrassa toimivana.
LAUKAISIN_LAJIT = (
    "kello",      # time — kellonaika
    "aurinko",    # sun — auringonnousu/lasku ± siirto
    "tila",       # state — laitteen tila vaihtui (ovi auki, läsnäolo)
    "painallus",  # 1.20.0: event-entiteetti (painike, kaukosäädin): jokainen painallus, valinnaisesti tietty tyyppi
    "lukuarvo",   # numeric_state — mittari ylitti/alitti rajan
    "aikakuvio",  # time_pattern — joka N minuutti (sääennusteen tarkistus)
)

EHTO_LAJIT = (
    "aika",       # time — kellonaikaväli ja/tai viikonpäivät
    "aurinko",    # sun — ennen/jälkeen nousun tai laskun
    "tila",       # state — laite on tietyssä tilassa
    "lukuarvo",   # numeric_state — mittari rajojen sisällä
    "ennuste",    # 🔴 sääennuste: rakennetaan TÄÄLLÄ nimetyistä paloista
    "pimea_lux",  # HALLINTA 101: «pimeä» valoisuusanturin (lux), auringon tai kummankin mukaan
    "paikka",     # HALLINTA 114: paikka on suljettu / käytössä (binary_sensor.klevra_paikka_suljettu, toimii ilman palvelinta)
)

PAIKKA_ENTITEETTI = "binary_sensor.klevra_paikka_suljettu"
PAIKKA_EHTO_TILAT = ("suljettu", "kaytossa")

# 🌙 HALLINTA 101 / 1.134.0 (Home 3 → Home 5, Home 1 hyväksyi 20.12.2026, spec klevra-home docs/suunnitelmat/lisaosa-pimea-lux.md):
# ehtolaji `pimea_lux` ja `sun.sun` (vain next_setting, next_rising) sekä illuminance-anturit jaetaan automaattisesti.
# 🔴 HALLINTA_VERSIO/LISAOSA_VERSIO annetaan julkaisussa (Home 1): tämä PR ei nosta niitä.
ODOTA_TILA_MAX_S = 7200   # odota_tila: enintään 2 h (HALLINTA 101)
PIMEA_LUX_TAVAT = ("lux", "aurinko", "kumpi")
PIMEA_LUX_VANHA_OLETUS_H = 6
PIMEA_LUX_VANHA_MAX_H = 168
PIMEA_LUX_SIIRTO_MAX_MIN = 180
SUN_ENTITEETTI = "sun.sun"
SUN_ATTRIBUUTIT = ("next_setting", "next_rising")

# 🔴 SÄÄENNUSTE ON AINOA TEMPLAATTI, JA SEN KIRJOITTAA TÄMÄ TIEDOSTO.
# Home Assistantin ennuste saadaan vain `weather.get_forecasts`-kutsulla,
# jonka vastausta luetaan Jinja-templaatilla. Palvelin EI saa lähettää
# templaattia: se ajetaan kodissa HA:n oikeuksilla, ja yksi merkkijono
# kiertäisi koko SALLITUT-listan. Siksi palvelin lähettää vain mittarin
# nimen tältä listalta sekä luvut, ja lisäosa kirjoittaa lausekkeen.
SAA_MITTARIT = {
    # avain → (ennusteen kenttä, suomenkielinen nimi)
    "lampotila": ("temperature", "lämpötila"),
    "sade_mm": ("precipitation", "sademäärä"),
    "sade_tod": ("precipitation_probability", "sateen todennäköisyys"),
    "tuuli": ("wind_speed", "tuulen nopeus"),
}

# Ennusteen ikkuna tunneissa: 1–48. Pidempi ei ole ennuste vaan arvaus.
ENNUSTE_TUNNIT_MAX = 48
# Laukaisimia ja ehtoja per automaatio. Katto laskee, ei nouse.
LAUKAISIN_KATTO = 5
EHTO_KATTO = 5
# `odota`-askeleen pituus sekunteina: enintään 6 tuntia.
ODOTA_MAX_S = 6 * 3600

# 🔴 TARKISTETTU LUETTELO. Käyttäjän ALOITTAMA lisäys on mahdollinen vain
# näille. HA:n ITSE LÖYTÄMÄT laitteet saa vahvistaa riippumatta tästä
# listasta — ne HA on jo tunnistanut, ja «Lisää» on sama yksi painallus kuin
# HA:n omassa käyttöliittymässä. `test/ha-hallinta.mjs` vaatii, että
# palvelimen luettelo (src/services/haHallinta.js) on sama kuin tämä.
HALLINTA_KATALOGI = (
    "shelly", "zha", "matter", "thread", "esphome", "mqtt",
    # 🪪 1.4.0: lähiverkkoon kytketty radio (SMLIGHT SLZB, PoE). Ilman tätä
    # katalogi ohjasi vain USB-tikkuun. [Niko 18.11.2026: SLZB-MR2]
    "smlight",
    "vallox", "vicare", "mill", "nibe_heatpump",
    "hue", "tuya", "sonos", "cast", "apple_tv", "androidtv_remote",
    # 🎵 HALLINTA 52: Music Assistant (yleensä HA löytää sen itse, kun sovellus on asennettu).
    "music_assistant",
    "samsungtv", "webostv", "met", "nordpool", "easee", "zaptec",
    # ☀️⚡ 1.36.0 [Niko 15.12.2026: «aurinko invertterit sekä muut sähköauton lataus sekä sensibo»]: HA:n omat.
    "sensibo",
    "fronius", "solaredge", "sma", "enphase_envoy", "goodwe", "growatt_server", "solax",
    "wallbox", "tesla_wall_connector", "ohme",
    # HACSista ladattavat (HACS_KATALOGI): lisättävissä vasta latauksen jälkeen.
    "connectlife", "hisense_ac_plugin", "huawei_solar", "ocpp",
    # 💧 HALLINTA 62: LK / Quandify CubicSecure myLK-pilven kautta (HACS angoyd/ha-lksystems) [Niko 17.12.2026].
    "lksystems",
    # 🚗 Polestar 2, 3 ja 4 (HACS kildahldev/unofficial-polestar-api): Klevraan vain lataustiedot, ei ohjausta (autotiedot.py).
    "polestar",
    # 🛰 Starlink (Home Assistantin oma, paikallinen): vain luku. Sijainti ei lähde kodista eikä antennia ohjata Klevrasta (starlink.py).
    "starlink",
    # 🌐 Nettiyhteys reitittimestä (Home Assistantin oma UPnP/IGD, esim. TP-Link Deco): ulkoyhteyden tila ja nopeus. Julkinen IP-osoite ei lähde kodista (nettiyhteys.py).
    "upnp",
)

# 🔴 HACS: VAIN NÄMÄ REPOT. HACS-integraatiot ovat yhteisön koodia, jota Home
# Assistant -projekti ei tarkista. Siksi luettelo on lyhyt ja jokainen rivi on
# valittu käsin: repo → integraation domain. [Niko 17.11.2026: Hisense-koneet]
# 🔄 1.30.1: Klevran oma lisäosa etäpäivitykseen (Niko 15.12.2026: Rukotien etäpäivitys jäi «Repo ei ole Klevran
# tarkistetussa luettelossa» -virheeseen). Ei HACS_KATALOGIssa, jottei se näy «Lisää integraatio» -listassa:
# vain `hacs_lataa` ja `hacs_tila` hyväksyvät sen.
HACS_OMA = ("nikokuikka-sys/klevra-homeassistant", "klevra")
# 🔁 Repon siirto R7media-organisaatioon (Niko 19.12.2026, valmistelu): kaikki hyväksyvät SEKÄ vanhan ETTÄ uuden nimen. GitHub-nimet ovat
# kirjainkoosta riippumattomia, joten vertailu tehdään pienillä kirjaimilla. Uusi nimi ensin; vanha jää, kunnes siirto on vahvistettu.
OMAT_REPOT = ("R7media/klevra-homeassistant", "nikokuikka-sys/klevra-homeassistant")
OMAT_REPOT_PIENET = tuple(r.lower() for r in OMAT_REPOT)

HACS_KATALOGI = {
    "oyvindwe/connectlife-ha": "connectlife",
    "Connectlife-LLC/HomeAssistantPlugin": "hisense_ac_plugin",
    # ☀️ 1.36.0: Huawei SUN2000 -invertterit ja LUNA-akut (Modbus, paikallinen). Laajasti käytetty yhteisöintegraatio.
    "wlcrs/huawei_solar": "huawei_solar",
    # ⚡ 1.36.0: OCPP — useimmat latauslaitteet (ABB, Alfen, Wallbox, Etrel …) paikallisesti ilman valmistajan pilveä.
    "lbbrhzn/ocpp": "ocpp",
    # ⚡ Easee ja Zaptec (Home 7, TARKISTETTAVAT 791, 22.12.2026): EIVÄT ole HA coressa (manifest 404). Molemmat HACS-oletusvalikoimassa
    # (hacs/default), manifestin domain ja config_flow tarkistettu repoista. Palvelin tarjoaa vasta, kun kodin HALLINTA on tarpeeksi uusi.
    "nordicopen/easee_hass": "easee",
    "custom-components/zaptec": "zaptec",
    # 💧 HALLINTA 62 [Niko 17.12.2026, suunnitelma b]: LK Systems / myLK (CubicSecure-vesivuotoventtiili, Arc). MIT,
    # HACS-oletusvalikoima, pilvi (myLK). Klevra ei kysele pilveä itse: binary_sensor.py tekee vuodosta vuotoanturin.
    "angoyd/ha-lksystems": "lksystems",
    # 💧 HALLINTA 87 (Home 4, Home 1 19.12.2026): Klevran LK-haara (R7media/klevra-lksystems, MIT, upstreamin pohjalta). Sama
    # domain lksystems kuin angoyd: palvelin tarjoaa HALLINTA 87:stä alkaen haaraa ja vanhemmille angoydia. Angoyd jää, jotta
    # jo asennetut päivittyvät ja vanhan palvelimen pyynnöt toimivat.
    "R7media/klevra-lksystems": "lksystems",
    # 🚗 Polestar (MIT, epävirallinen yhteisöintegraatio): manifestin domain ja config_flow tarkistettu reposta 1.1.2027.
    "kildahldev/unofficial-polestar-api": "polestar",
}

# 🔴 SOVELLUKSET (Supervisor-lisäosat): vain Home Assistantin omat (core_*).
# Ne ovat edellytyksiä radioille, eivät mitä tahansa ohjelmia kotikoneelle.
SOVELLUS_KATALOGI = (
    "core_matter_server",
    "core_mosquitto",
    "core_openthread_border_router",
)

# Nämä EIVÄT koskaan kelpaa flow-kohteiksi, eivät löydettyinäkään: oma
# siltamme (ettei Klevra voi katkaista itseään) ja Supervisorin sisäiset.
HALLINTA_KIELLETYT = ("klevra", "hassio", "homeassistant", "backup", "cloud")
# 🔌 HALLINTA 77: integraatiot, joiden laitteita `laite_kaytto` ei kytke pois (radiot: koordinaattorin kytkeminen katkaisisi verkon).
LAITE_KAYTTO_SUOJATUT = ("zha", "zwave_js", "otbr", "thread", "matter", "mqtt", "esphome")

# Tuloksen katto. Yksi laiterekisteri voi olla satoja laitteita.
HALLINTA_LAITE_KATTO = 500

# Päivitysrivin teksti, kun asennuksen edistyminen ei ole tiedossa: laitteessa rakennettava sovellus ilmoittaa 0 % koko ajan (Niko 28.12.2026).
ETENEMINEN = "Asennetaan, tämä voi kestää useita minuutteja"
