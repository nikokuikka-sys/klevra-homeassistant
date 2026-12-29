"""Pysyvä tieto (/data/kaiuttimet.json): kaiuttimet, nimet, voimakkuudet ja Sendspin-soittimien tunnisteet.

Kirjoitus on atominen, ja edellinen ehjä versio jää .bak-tiedostoon. Tiedosto on vain omistajan luettavissa, koska siinä on
soittimien yksityiset avaimet. Avain ei muutu nimen vaihtuessa, joten Music Assistant näkee saman soittimen.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

_LOKI = logging.getLogger(__name__)


@dataclass
class KaiutinTieto:
    tunnus: str
    osoite: str                 # Bluetooth-osoite tunnistaa laitteen; nimi ei (kaksi samanmallista)
    nimi: str
    huone: str = ""
    malli: str = ""
    sovitin_osoite: str = ""    # hci-numero voi vaihtua käynnistyksessä, sovittimen osoite ei
    voimakkuus: int = 35        # käyttäjän asettama; kuulutus ei muuta tätä
    mykistetty: bool = False
    viive_ms: int = 0
    katkaistu: bool = False     # käyttäjä katkaisi: ei yhdistetä itsestään
    basso: int = 0              # sointi, dB (sointi.py); kaikki 0 = tasainen, ääntä ei muuteta
    keski: int = 0
    diskantti: int = 0
    sointi_valinta: str = ""    # valmiin valinnan tunnus Klevran palvelimelta, "" = omat arvot
    pida_hereilla: bool = False # pitoääni, ettei kaiuttimen oma virransäästö sammuta sitä (pito.py)
    siirto_vanha: str = ""      # siirto kesken: sovitin, jolle palataan, jos lisäosa sammuu ennen kuin siirto on valmis
    identiteetti: str = field(default="", repr=False)
    paritusavain: str = field(default="", repr=False)


class Varasto:
    def __init__(self, kansio):
        self.kansio = Path(kansio)
        self.polku = self.kansio / "kaiuttimet.json"
        self.kaiuttimet: dict[str, KaiutinTieto] = {}
        self.pida_laturissa = False     # kodin yhteinen valinta: koskee kaikkia nykyisiä ja uusia kaiuttimia

    def lataa(self):
        for polku in (self.polku, self.polku.with_suffix(".bak")):
            if not polku.exists():
                continue
            try:
                raaka = json.loads(polku.read_text("utf-8"))
                tunnetut = {f.name for f in fields(KaiutinTieto)}
                self.kaiuttimet = {k["tunnus"]: KaiutinTieto(**{a: b for a, b in k.items() if a in tunnetut}) for k in raaka["kaiuttimet"]}
                self.pida_laturissa = raaka.get("pida_laturissa") is True
                return
            except (ValueError, KeyError, TypeError) as e:
                _LOKI.error("Tiedosto %s on rikki (%s), kokeillaan varakopiota.", polku.name, type(e).__name__)

    def tallenna(self):
        self.kansio.mkdir(parents=True, exist_ok=True)
        uusi = self.polku.with_suffix(".uusi")
        sisalto = json.dumps({"versio": 1, "pida_laturissa": self.pida_laturissa, "kaiuttimet": [asdict(k) for k in self.kaiuttimet.values()]}, ensure_ascii=False, indent=1)
        kahva = os.open(uusi, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(kahva, "w", encoding="utf-8") as f:
            f.write(sisalto)
            f.flush()
            os.fsync(f.fileno())
        if self.polku.exists():
            os.replace(self.polku, self.polku.with_suffix(".bak"))
        os.replace(uusi, self.polku)

    def osoitteella(self, osoite):
        return next((k for k in self.kaiuttimet.values() if k.osoite == osoite.upper()), None)
