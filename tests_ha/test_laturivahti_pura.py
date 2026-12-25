"""🛟 Laturin katkosuoja pysähtyy, kun Klevra poistetaan käytöstä: ajastin ei jää käyntiin (75 tests_ha-virheen syy 25.12.2026)."""
from conftest import UUSI
from test_kaksi_merkintaa import kaynnista


async def test_katkosuoja_pysahtyy_merkinnan_purussa(hass, palvelin, koti):
    e, = await kaynnista(hass, UUSI)
    vahti = hass.data["klevra_laturivahti"]
    assert len(vahti._purut) == 1
    await hass.config_entries.async_unload(e.entry_id)
    await hass.async_block_till_done()
    assert "klevra_laturivahti" not in hass.data and vahti._purut == []
