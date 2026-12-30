"""Pytest-lisäke uudelle Home Assistantille: `python -m pytest tests_ha/test_http_vahvistus_ha.py -p tests_ha.ha_uusi -c tests_ha/pytest.ini`.

pytest-homeassistant-custom-component ei ole vielä julkaissut versiota HA 2026.12:lle, joten uusin versio ajetaan uudemman HA:n päällä.
1. HA ladataan ennen muita lisäkkeitä (se korvaa httpx:n omalla versiollaan). 2. Lisäke tuo loggerista nimen, jota HA:ssa ei enää ole.
Koko tests_ha ei vielä mene läpi 2026.12:lla (lisäke ja zha-riippuvuudet ovat vanhempaa versiota), joten CI ajaa vain http-asetuksen ja päivityksen varauksen testit.
🔴 Ilman http-asetuksen uutta mallia ajo päättyy virheeseen: testit eivät saa ohittua hiljaa."""
import homeassistant  # noqa: F401, I001
import homeassistant.components.logger as _logger
from homeassistant.components.http.config import HTTPConfigStore  # noqa: F401

if not hasattr(_logger, "_clear_logger_overwrites"):
    _logger._clear_logger_overwrites = lambda *_a: None

# 3. Lisäke korvaa jokaisessa testissä nimen habluetooth.util.recover_adapter, jota uudemmassa habluetoothissa (10.x) ei enää ole: ilman nimeä
# jokainen testi kaatui jo alustukseen (AttributeError). HA 2026.12.3 itse vaatii version 7.2.1, jossa nimi on; silloin tähän ei kosketa.
try:
    import habluetooth.util as _hb

    if not hasattr(_hb, "recover_adapter"):
        _hb.recover_adapter = None
except ImportError:
    pass
