"""Loki ilman tulvaa ja ilman kokonaisia Bluetooth-osoitteita."""

import logging
import re
import time

HARVA_S = 600
_OSOITE = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:_]){4}([0-9A-Fa-f]{2}[:_][0-9A-Fa-f]{2})(?![0-9A-Fa-f])")
_OSOITE_ALKU = re.compile(r"(?<=[_./])(?:[0-9A-Fa-f]{2}[:_]){4}([0-9A-Fa-f]{2}[:_][0-9A-Fa-f]{2})(?![0-9A-Fa-f])")
_viimeksi = {}


def siivoa(teksti):
    """AA:BB:CC:DD:EE:FF ja dev_AA_BB_CC_DD_EE_FF → vain neljä viimeistä merkkiä."""
    return _OSOITE.sub(r"…\1", _OSOITE_ALKU.sub(r"…\1", str(teksti)))


def harvaan(loki, taso, avain, viesti, *a, **kw):
    """Sama vika lokiin heti ja sen jälkeen enintään 10 minuutin välein. `kunnossa(avain)`, kun vika on ohi."""
    nyt = time.monotonic()
    if avain in _viimeksi and nyt - _viimeksi[avain] < HARVA_S:
        return
    _viimeksi[avain] = nyt
    loki.log(taso, viesti, *a, **kw)


def kunnossa(avain):
    _viimeksi.pop(avain, None)


class Muoto(logging.Formatter):
    """Viimeinen varmistus: osoite ei päädy lokiin edes kirjaston virheestä tai pinojäljestä."""

    def format(self, tietue):
        return siivoa(super().format(tietue))
