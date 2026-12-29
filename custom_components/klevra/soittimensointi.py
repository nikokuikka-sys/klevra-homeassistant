"""🎚️ Basso, keskiäänet ja diskantti Music Assistantin omilla suotimilla: Google Cast -laitteet, esimerkiksi tv-boksi (Niko 29.12.2026).

Käyrä, arvot ja rajat ovat samat kuin Klevran kaiuttimilla (klevra_kaiuttimet/kaiuttimet/sointi.py, vartija tests/test_soittimensointi.py).
Koskee vain Music Assistantin soittamaa ääntä, ei television omia ohjelmia.

🔴 Kuulutuksen keskitaso ei muutu, mutta yksi taajuus voi vaimentua enintään 4,4 dB (4000 Hz; hyväksytty 29.12.2026). Music Assistant sekoittaa kuulutuksen soivaan musiikkiin ennen suotimia, joten säätö koskee myös sitä,
eikä säätöä voi ottaa kuulutuksen ajaksi pois: muutos aloittaisi toiston uudelleen. Siksi kokonaistaso korjataan niin, että hälytysten ja puheen alueen
keskimääräinen taso ei muutu. Palohälytyksessä ja vesivuodossa säätö otetaan pois (yhdessa.py). Rajoitin estää korostetun äänen leikkautumisen.
"""
from __future__ import annotations

import cmath
import math
import re

SOINTI = ("basso", "keski", "diskantti")
SOINTI_RAJA = 6
VALINTA = re.compile(r"^[a-z0-9_]{1,30}$")
KUULUTUSALUE = (300, 4000)         # Hz: hälytysten merkkiäänet ja puhe
KATTO_DB = -1.0
_KAISTAT = (("low_shelf", 120.0, math.sqrt(0.5)), ("peak", 1000.0, 0.7), ("high_shelf", 5000.0, math.sqrt(0.5)))


def kelpaa(arvot):
    return all(type(x) is int and abs(x) <= SOINTI_RAJA for x in arvot)


def _kaista_db(laji, hz0, q, db, hz, taajuus=48000):
    """Yhden kaistan vahvistus, sama laskenta kuin Music Assistantin helpers/dsp.py:ssä."""
    a, w = 10 ** (db / 40), 2 * math.pi * hz0 / taajuus
    k, alfa, z = math.cos(w), math.sin(w) / (2 * q), cmath.exp(-2j * math.pi * hz / taajuus)
    if laji == "peak":
        b, n = (1 + alfa * a, -2 * k, 1 - alfa * a), (1 + alfa / a, -2 * k, 1 - alfa / a)
    else:
        s, r = 1 if laji == "low_shelf" else -1, 2 * math.sqrt(a) * alfa
        b = (a * ((a + 1) - s * (a - 1) * k + r), s * 2 * a * ((a - 1) - s * (a + 1) * k), a * ((a + 1) - s * (a - 1) * k - r))
        n = ((a + 1) + s * (a - 1) * k + r, -s * 2 * ((a - 1) + s * (a + 1) * k), (a + 1) + s * (a - 1) * k - r)
    return 20 * math.log10(abs((b[0] + b[1] * z + b[2] * z * z) / (n[0] + n[1] * z + n[2] * z * z)))


def vahvistus_db(arvot, hz):
    return sum(_kaista_db(*k, db, hz) for k, db in zip(_KAISTAT, arvot) if db)


def tasokorjaus_db(arvot):
    """Vahvistus, jolla kuulutusalueen keskimääräinen teho pysyy ennallaan."""
    a, b = KUULUTUSALUE
    return round(-10 * math.log10(sum(10 ** (vahvistus_db(arvot, a * (b / a) ** (i / 48)) / 10) for i in range(49)) / 49), 2)


def suotimet(arvot):
    """Music Assistantin suotimet soinnille. Tasainen → []."""
    if not any(arvot):
        return []
    return [{"type": "parametric_eq", "enabled": True, "preamp": tasokorjaus_db(arvot), "per_channel_preamp": {},
             "bands": [{"frequency": hz, "q": round(q, 6), "gain": float(db), "type": laji, "enabled": True, "channel": "ALL"} for (laji, hz, q), db in zip(_KAISTAT, arvot)]},
            {"type": "safety_limiter", "enabled": True, "ceiling": KATTO_DB}]


def vaimennin(db):
    """Klevran äänenvoimakkuus suotimena. Music Assistantin lähtötaso (`output_gain`) lakkaa vaikuttamasta versiossa 2.12, mutta tämä toimii myös 2.11:ssä.
    Tuhannesosa on tunniste: käyttäjän tai Music Assistantin oma vahvistus (esimerkiksi 0 dB) ei mene sekaisin Klevran suotimen kanssa."""
    return {"type": "gain", "enabled": True, "gain": round(max(-59.999, min(59.999, db - 0.001)), 3)}


def _sama(oma, luettu):
    """Onko Music Assistantista luettu suodin se, jonka Klevra tallensi. Music Assistantin lisäämät kentät eivät haittaa."""
    if isinstance(oma, dict):
        return isinstance(luettu, dict) and all(k in luettu and _sama(v, luettu[k]) for k, v in oma.items())
    if isinstance(oma, list):
        return isinstance(luettu, list) and len(oma) == len(luettu) and all(_sama(a, b) for a, b in zip(oma, luettu))
    if isinstance(oma, float):
        return isinstance(luettu, (int, float)) and not isinstance(luettu, bool) and abs(oma - luettu) < 1e-6
    return oma == luettu


def ilman(luetut, omat):
    """(muut suotimet, montako Klevran suodinta löytyi). Käyttäjän omat suotimet ja niiden järjestys säilyvät."""
    muut, jaljella = [], list(omat)
    for f in luetut or []:
        i = next((n for n, o in enumerate(jaljella) if _sama(o, f)), None)
        if i is None:
            muut.append(f)
        else:
            del jaljella[i]
    return muut, len(omat) - len(jaljella)
