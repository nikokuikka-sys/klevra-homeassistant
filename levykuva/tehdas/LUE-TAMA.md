# Vuokralaitteen valmistelu («tehdas»)

Niko 17.12.2026: vuokralaitteen pilotti (Raspberry Pi 5 + NVMe). Suunnitelma: klevra-home `docs/suunnitelmat/VUOKRALAITE-PI5.md` kohta 2.

| Vaihe | Missä | Skripti |
|---|---|---|
| 0. Erä | palvelimen ympäristö (kanta) | `tyokalut/korttiprovisio.mjs --vain-tarra --montako N` (laskuhelposti/klevra-home). Laitesalaisuus syntyy siellä, ja Klevraan jää vain tiiviste. Laitetiedostot `{laite, salaisuus, palvelin}` eräkansioon (yksi `.json` per laite) ja QR-tarrat tulostukseen. |
| A. Kuva NVMe:lle | Pi 5, käynnistetty tehdas-SD:ltä (Raspberry Pi OS Lite), root | `sudo python3 -I tehdas_kirjoita.py --kuva <zip> --sha256 <levykuva/versiot.env> --era <kansio> --eeprom` |
| B. Onboarding | valmistelukone, **eristetty** valmisteluverkko | `python3 -I tehdas_onboarding.py --osoite http://homeassistant.local:8123 --laite KL…` |

- **A** tarkistaa kohteen (vain `/dev/nvmeXnY`, ei käynnistyslevy, ei liitettynä) ja kuvan SHA256:n ennen kirjoitusta, lukee kuvan takaisin ja kirjoittaa `klevra-laite.json`:n data-osiolle debugfs:llä (600, root). Käytetty erätiedosto ylikirjoitetaan ja poistetaan, ja `kaytetyt.log` saa rivin. `--kuiva` tarkistaa kirjoittamatta.
- **B** vie `klevra-yllapito`-salasanan Aulan avainvarastoon **ennen** onboardingia. 🔴 Aulan rajapinta on vielä sopimatta (owella-io `docs/kanava/K-20261217-klevra-home-vuokralaite-avainvarasto.md`), joten B pysähtyy nyt koodilla 4 ennen onboardingia.
- Paluukoodit (B): 2 aikaraja, 3 omistaja jo olemassa, 4 Aula, 5 joku ehti ensin (verkko ei ole eristetty), 6 HA:n virhe.
- Testit: `tests/test_tehdas.py` (simulaatio ilman Raspberryä ja rootia: ext4-kuva + vale-HA).
- (O) Ei vielä kokeiltu oikealla Raspberryllä: EEPROM, `partprobe`/`sfdisk` NVMe:llä ja HAOS:n ensikäynnistys NVMe:ltä (vaihe 0, Nikon laitteet).
