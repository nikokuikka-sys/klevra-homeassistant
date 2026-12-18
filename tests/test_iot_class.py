"""🌐 Havainnoissa integraation iot_class (Niko 18.12.2026: laitesivun «Ohjaus»: paikallinen vai pilvi). Ei uutta HALLINTA-numeroa."""
import pathlib
import types

from test_silta import _lataa

lt = _lataa("laitetunnus")
INIT = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text()


def test_iot_luokka_vain_tunnetut():
    assert lt.iot_luokka(types.SimpleNamespace(iot_class="local_push")) == "local_push"
    assert lt.iot_luokka(types.SimpleNamespace(iot_class="cloud_polling")) == "cloud_polling"
    assert lt.iot_luokka(types.SimpleNamespace(iot_class="jotain_muuta")) is None
    assert lt.iot_luokka(types.SimpleNamespace()) is None
    assert lt.iot_luokka(None) is None


def test_kentta_havainnoissa_ja_valimuisti():
    assert '"iot_class": self._iot_luokka(integraatio),' in INIT
    i = INIT.index("def _iot_luokka(self, domain):")
    runko = INIT[i:INIT.index("def _kerros_ja_tunnisteet")]
    assert "async_get_loaded_integration(self.hass, domain)" in runko and "muisti[domain] = arvo" in runko
    # 🔴 lataamaton integraatio (käynnistys) ei jää välimuistiin Noneksi
    assert runko.index("return None", runko.index("except Exception")) < runko.index("muisti[domain] = arvo")
