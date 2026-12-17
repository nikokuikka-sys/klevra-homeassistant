"""🕘 Attribuuttien muunto: aikaleimat ISO-tekstinä (Automaatiot → Historia), muu ennallaan."""
from datetime import date, datetime, timezone

from test_silta import _lataa

A = _lataa("attribuutit")


def test_aikaleima_iso_tekstina():
    assert A.arvo(datetime(2026, 12, 17, 5, 31, tzinfo=timezone.utc), 255) == "2026-12-17T05:31:00+00:00"
    assert A.arvo(date(2026, 12, 17), 255) == "2026-12-17"


def test_ennallaan_ja_katkaisu():
    assert A.arvo(3, 10) == 3 and A.arvo(None, 10) is None and A.arvo(True, 10) is True
    assert A.arvo("x" * 20, 5) == "xxxxx"
    assert A.arvo(["heat", "off", {"a": 1}], 10) == ["heat", "off"]
    assert A.arvo([{"a": 1}], 10) is A.PUUTTUU and A.arvo({"a": 1}, 10) is A.PUUTTUU
