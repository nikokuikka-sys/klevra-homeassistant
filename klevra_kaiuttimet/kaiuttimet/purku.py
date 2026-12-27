"""Pakatun äänen (Ogg Vorbis) luku libsndfilella.

PulseAudion asiakaskirjasto (libpulse → libpulsecommon) on linkitetty siihen, joten se on kuvassa aina, kun lisäosa ylipäätään soittaa.
🔴 Sitä ei siksi luetella Dockerfilessa: väärä paketin nimi estäisi kuvan rakentamisen jokaisessa kodissa. Jos kirjasto tai sen Ogg-tuki puuttuu,
`toimii` on epätosi, valmiita ääniä ei tarjota ja kuulutus puhutaan."""

from __future__ import annotations

import ctypes as c
import ctypes.util
import logging

from .kuulutus import KESTO_MAX_S, Aani

_LUKU = 0x10          # SFM_READ
_PALA = 32768         # kehystä kerralla
_MUOTOJA, _MUOTO, _OGG = 0x1030, 0x1031, 0x200000        # SFC_GET_FORMAT_MAJOR_COUNT, SFC_GET_FORMAT_MAJOR, SF_FORMAT_OGG
_LOKI = logging.getLogger(__name__)


class _Tiedot(c.Structure):
    """SF_INFO"""
    _fields_ = [("kehyksia", c.c_int64), ("taajuus", c.c_int), ("kanavat", c.c_int), ("muoto", c.c_int), ("osia", c.c_int), ("haettava", c.c_int)]


class _Muoto(c.Structure):
    """SF_FORMAT_INFO"""
    _fields_ = [("muoto", c.c_int), ("nimi", c.c_char_p), ("paate", c.c_char_p)]


_kirjasto = None
_toimii = None


def _sf():
    global _kirjasto
    if _kirjasto is None:
        k = c.CDLL(ctypes.util.find_library("sndfile") or "libsndfile.so.1")
        k.sf_open.restype, k.sf_open.argtypes = c.c_void_p, [c.c_char_p, c.c_int, c.POINTER(_Tiedot)]
        k.sf_readf_short.restype, k.sf_readf_short.argtypes = c.c_int64, [c.c_void_p, c.POINTER(c.c_short), c.c_int64]
        k.sf_close.restype, k.sf_close.argtypes = c.c_int, [c.c_void_p]
        k.sf_command.restype, k.sf_command.argtypes = c.c_int, [c.c_void_p, c.c_int, c.c_void_p, c.c_int]
        _kirjasto = k
    return _kirjasto


def toimii():
    """Voiko tämä laite lukea valmiita ääniä. Selvitetään kerran, ei nosta virhettä."""
    global _toimii
    if _toimii is None:
        try:
            sf, n, on = _sf(), c.c_int(), False
            sf.sf_command(None, _MUOTOJA, c.byref(n), c.sizeof(n))
            for i in range(n.value):
                m = _Muoto(muoto=i)
                on = on or (sf.sf_command(None, _MUOTO, c.byref(m), c.sizeof(m)) == 0 and m.muoto == _OGG)
            _toimii = on
        except (OSError, AttributeError):
            _toimii = False
        if not _toimii:
            _LOKI.warning("Valmiita kuulutuksia ei voi lukea tällä laitteella. Kuulutukset puhutaan.")
    return _toimii


def lue_aani(polku):
    """Tiedosto → 16-bittinen ääni. Nostaa OSErrorin, jos kirjasto puuttuu tai tiedosto ei kelpaa."""
    sf, t = _sf(), _Tiedot()
    k = sf.sf_open(str(polku).encode(), _LUKU, c.byref(t))
    if not k:
        raise OSError("ääntä ei voitu avata")
    try:
        if t.kanavat not in (1, 2) or not 8000 <= t.taajuus <= 48000:
            raise OSError("äänen muoto ei kelpaa")
        data, puskuri, katto = bytearray(), (c.c_short * (_PALA * t.kanavat))(), KESTO_MAX_S * t.taajuus * t.kanavat * 2
        while (n := sf.sf_readf_short(k, puskuri, _PALA)) > 0:
            data += memoryview(puskuri).cast("B")[:n * t.kanavat * 2]
            if len(data) > katto:
                raise OSError("ääni on liian pitkä")
        if not data:
            raise OSError("ääni on tyhjä")
        return Aani(t.taajuus, t.kanavat, bytes(data))
    finally:
        sf.sf_close(k)
