# Kolmansien osapuolten ohjelmistot

Lisäosan koodi on kirjoitettu Klevralle. Muiden projektien koodia ei ole kopioitu. Yhteisön
[sendspin-bt-bridge](https://github.com/trudenboy/sendspin-bt-bridge) (MIT, © 2026 Mikhail Nevskiy, © 2026 Loryan Strant) oli vertailukohta,
mutta siitä ei ole otettu tiedostoja eikä koodin osia.

Kuvaan asennetaan alla olevat paketit muuttamattomina. Python-pakettien lisenssitekstit tulevat paketin mukana (`*.dist-info`).

| Paketti | Lisenssi |
|---|---|
| aiosendspin | Apache-2.0 |
| aiohappyeyeballs | PSF-2.0 |
| aiohttp | Apache-2.0 ja MIT |
| aiosignal | Apache-2.0 |
| attrs | MIT |
| cffi | MIT-0 |
| cpace | Apache-2.0 |
| cryptography | Apache-2.0 tai BSD-3-Clause |
| dbus-fast | MIT |
| frozenlist | Apache-2.0 |
| idna | BSD-3-Clause |
| ifaddr | MIT |
| mashumaro | Apache-2.0 |
| multidict | Apache-2.0 |
| noiseprotocol | MIT |
| numpy | BSD-3-Clause, osat 0BSD, MIT, Zlib ja CC0-1.0 |
| propcache | Apache-2.0 |
| pulsectl | MIT |
| pycparser | BSD-3-Clause |
| typing_extensions | PSF-2.0 |
| yarl | Apache-2.0 |
| zeroconf | LGPL-2.1-or-later |
| libpulse (Alpine-paketti) | LGPL-2.1-or-later |
| libsndfile (Alpine-paketti) | LGPL-2.1-or-later |
| libogg, libvorbis (Alpine-paketit) | BSD-3-Clause |

`zeroconf`, `libpulse` ja `libsndfile` ovat erillisiä, muuttamattomia kirjastoja, jotka käyttäjä voi vaihtaa kuvassa toiseen versioon. Lähdekoodi:
<https://github.com/python-zeroconf/python-zeroconf>, <https://github.com/libsndfile/libsndfile> ja <https://gitlab.freedesktop.org/pulseaudio/pulseaudio>.
Pohjakuva on Home Assistantin `base-python` (<https://github.com/home-assistant/docker-base>, Apache-2.0), jossa on Alpine Linux ja Python.
