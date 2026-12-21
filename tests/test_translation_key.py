"""🔑 translation_key havainnoissa (Home 1 22.12.2026, ViCare-osakulutus): vain luku, entity registrystä; ei unique_id:tä."""
from pathlib import Path

JUURI = Path(__file__).resolve().parent.parent / "custom_components" / "klevra"


def _lisatiedot():
    i = (JUURI / "__init__.py").read_text()
    return i.split("def _lisatiedot(self, eid):")[1].split("def _kerros_ja_tunnisteet")[0]


def test_translation_key_lahetetaan_registrysta():
    f = _lisatiedot()
    assert 'avain = getattr(merkinta, "translation_key", None)' in f
    assert 'if isinstance(avain, str) and 0 < len(avain) <= 80:' in f
    assert 'ulos["translation_key"] = avain' in f


def test_unique_id_ei_lahde_palvelimelle():
    i = (JUURI / "__init__.py").read_text()
    kerää = i.split("def _kerää(self, vain=None):")[1].split("# ── Komennot")[0]
    assert "unique_id" not in kerää and '"unique_id"' not in _lisatiedot().replace("# 🔑", "").split("ulos[")[0]
    assert 'ulos["unique_id"]' not in _lisatiedot() and "merkinta.unique_id" not in _lisatiedot()


def test_translation_key_on_havainnoissa():
    assert "**self._lisatiedot(eid)," in (JUURI / "__init__.py").read_text()
