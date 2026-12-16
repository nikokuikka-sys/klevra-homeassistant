# Klevra Home OS: lisenssit ja alkuperä

Klevra Home OS (pohjana Home Assistant OS) on muokattu jakelu Home Assistant OS:n
virallisesta levykuvasta. Klevra Home OS ei ole Home Assistantin tai Open Home
Foundationin virallinen tuote. Home Assistant on Open Home Foundationin tavaramerkki.

## Osat

| Osa | Lisenssi | Lähde |
|---|---|---|
| Home Assistant OS (kaikki järjestelmäosiot) | Apache License 2.0, sisältää myös GPL-osia (Linux, Buildroot) | https://github.com/home-assistant/operating-system |
| HACS | MIT, `LICENSE` hakemistossa `custom_components/hacs` | https://github.com/hacs/integration |
| Klevra Home -integraatio | ks. repo | https://github.com/nikokuikka-sys/klevra-homeassistant |

Versiot ja SHA256-tiivisteet ovat tiedostossa `levykuva/versiot.env` sen tagin kohdalla,
josta julkaisu on tehty.

## Muutokset alkuperäiseen kuvaan (Apache 2.0, kohta 4b)

Ainoastaan data-osiota (GPT-nimi `hassos-data`) on muutettu:
1. Kuvaa on kasvatettu, ja data-osio ja sen ext4-tiedostojärjestelmä on venytetty
   kuvan loppuun.
2. Hakemistoon `supervisor/homeassistant/custom_components/` on lisätty
   `klevra` ja `hacs`.

Boot-, kernel-, system-, bootstate- ja overlay-osiot ovat tavu tavulta alkuperäiset.
Niiden lisenssi- ja NOTICE-tiedostot säilyvät sellaisinaan. Lähdekoodi on saatavilla
yllä olevista lähteistä samalla versionumerolla. Muutokset tekevä skripti on
`levykuva/esitayta.sh`.

Julkaisun liitteenä on HAOS:n lisenssiteksti `LICENSE-HAOS.txt`. HAOS-repossa ei ole
NOTICE-tiedostoa, joten sitä ei voi liittää.

Apache License 2.0: https://www.apache.org/licenses/LICENSE-2.0
