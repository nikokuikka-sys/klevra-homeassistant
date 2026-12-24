"""🔁 Sillan tunnuksen kierto (1.81.0, HALLINTA 60; kodin luovutus erä 3 A).

Simulaatio: config entries (async_update_entry kutsuu kuuntelijaa kuten HA), Store (async_save / async_load muistissa)
ja silta (tunnus, entry, ohita_uudelleenlataus). Lisäksi __init__.py:n kytkentä tarkistetaan lähteestä, koska paketin
__init__ vaatii Home Assistantin.
"""
import asyncio
import logging
import pathlib
import types

from test_silta import _lataa

kierto = _lataa("tunnuskierto")
const = _lataa("const")
INIT = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "__init__.py").read_text()

VANHA = "klv_vanha_tunnus_1234567890abcdef"
UUSI = "klv_uusi_tunnus_ABCDEFGHIJ0123456789"


class Store:
    def __init__(self, d=None, kaatuu=False):
        self.d, self.kaatuu, self.tallennettu = d, kaatuu, []

    async def async_save(self, d):
        if self.kaatuu:
            raise OSError("levy täynnä")
        self.tallennettu.append(dict(d))
        self.d = dict(d)

    async def async_load(self):
        return self.d


class Entries:
    def __init__(self, kaatuu=False):
        self.kutsut, self.kaatuu = [], kaatuu

    def async_update_entry(self, entry, data=None, options=None):
        if self.kaatuu:
            raise RuntimeError("entry")
        self.kutsut.append(dict(data))
        entry.data = dict(data)


def _silta(entry=True, kaatuu=False):
    hass = types.SimpleNamespace(config_entries=Entries(kaatuu))
    e = types.SimpleNamespace(entry_id="e1", data={"tunnus": VANHA, "palvelin": "https://laskuposti.com"}) if entry else None
    return types.SimpleNamespace(hass=hass, tunnus=VANHA, entry=e, ohita_uudelleenlataus=False)


def aja(c):
    return asyncio.run(c)


def test_versio_60():
    assert const.HALLINTA_VERSIO >= 60   # tunnuskierto tuli 60:ssä; 61 = pilvivarmuus_avain_vaihda (LISAOSA_VERSIO julkaisussa)


def test_poimi():
    assert kierto.poimi({"uusi_tunnus": UUSI}, VANHA) == UUSI
    assert kierto.poimi({"uusi_tunnus": "  " + UUSI + "\n"}, VANHA) == UUSI
    assert kierto.poimi({"uusi_tunnus": VANHA}, VANHA) is None          # toistettu kenttä
    assert kierto.poimi({"uusi_tunnus": "lyhyt"}, VANHA) is None
    assert kierto.poimi({"uusi_tunnus": "a b c d e f g h i j k l"}, VANHA) is None
    assert kierto.poimi({"uusi_tunnus": 123}, VANHA) is None
    assert kierto.poimi({}, VANHA) is None and kierto.poimi(None, VANHA) is None
    assert kierto.TUNNUS_RE.pattern == _lataa("liitos").TUNNUS_RE.pattern


def test_kierto_jarjestys_varmuustallenne_entry_kaytto():
    s, v = _silta(), Store()
    assert aja(kierto.kierra(s, {"uusi_tunnus": UUSI, "komennot": []}, varasto=v)) is True
    assert v.tallennettu == [{"entry_id": "e1", "tunnus": UUSI}]
    assert s.hass.config_entries.kutsut == [{"tunnus": UUSI, "palvelin": "https://laskuposti.com"}]
    assert s.tunnus == UUSI and s.ohita_uudelleenlataus is True


def test_ei_kenttaa_ei_muutosta():
    s, v = _silta(), Store()
    assert aja(kierto.kierra(s, {"komennot": []}, varasto=v)) is False
    assert s.tunnus == VANHA and not v.tallennettu and not s.hass.config_entries.kutsut


def test_varmuustallenteen_virhe_pitaa_vanhan():
    s = _silta()
    assert aja(kierto.kierra(s, {"uusi_tunnus": UUSI}, varasto=Store(kaatuu=True))) is False
    assert s.tunnus == VANHA and not s.hass.config_entries.kutsut and s.ohita_uudelleenlataus is False


def test_entryn_virhe_pitaa_vanhan():
    s = _silta(kaatuu=True)
    assert aja(kierto.kierra(s, {"uusi_tunnus": UUSI}, varasto=Store())) is False
    assert s.tunnus == VANHA and s.ohita_uudelleenlataus is False


def test_yaml_asennus_ei_vaihda():
    s = _silta(entry=False)
    assert aja(kierto.kierra(s, {"uusi_tunnus": UUSI}, varasto=Store())) is False
    assert s.tunnus == VANHA


def test_tunnus_ei_lokiin(caplog):
    caplog.set_level(logging.DEBUG)
    aja(kierto.kierra(_silta(), {"uusi_tunnus": UUSI}, varasto=Store()))
    aja(kierto.kierra(_silta(kaatuu=True), {"uusi_tunnus": UUSI}, varasto=Store()))
    aja(kierto.kierra(_silta(entry=False), {"uusi_tunnus": UUSI}, varasto=Store()))
    teksti = caplog.text
    assert "vaihdettu" in teksti
    assert UUSI not in teksti and VANHA not in teksti


def test_palauta_kaynnistyksessa():
    hass = types.SimpleNamespace(config_entries=Entries())
    e = types.SimpleNamespace(entry_id="e1", data={"tunnus": VANHA})
    assert aja(kierto.palauta(hass, e, varasto=Store({"entry_id": "e1", "tunnus": UUSI}))) == UUSI
    assert e.data["tunnus"] == UUSI


def test_palauta_ei_vierasta_eika_samaa():
    hass = types.SimpleNamespace(config_entries=Entries())
    e = types.SimpleNamespace(entry_id="e1", data={"tunnus": VANHA})
    assert aja(kierto.palauta(hass, e, varasto=Store({"entry_id": "toinen", "tunnus": UUSI}))) == VANHA
    assert aja(kierto.palauta(hass, e, varasto=Store({"entry_id": "e1", "tunnus": VANHA}))) == VANHA
    assert aja(kierto.palauta(hass, e, varasto=Store({"entry_id": "e1", "tunnus": "x"}))) == VANHA
    assert aja(kierto.palauta(hass, e, varasto=Store(None))) == VANHA
    assert not hass.config_entries.kutsut


# ── Kytkentä __init__.py:ssä (lähteestä; paketti vaatii Home Assistantin) ────────

def test_kytkenta_kaikkiin_vastauksiin():
    """Pitkä kysely, heti-päivitys ja tulokset heti: jokainen vastaus käsitellään ennen komentoja."""
    assert INIT.count("await kierra_tunnus(self, data)") == 1
    osa = INIT[INIT.index("async def _kasittele"):]
    assert osa.index("await kierra_tunnus(self, data)") < osa.index('data.get("komennot")') < osa.index('data.get("hallinta")')
    for kohta in ("async def laheta_heti", "async def _laheta_kuva", "async def laheta_tulokset_heti", "async def laheta_ilmoitukset_heti", "async def _kyselysilmukka"):
        osa = INIT[INIT.index(kohta):]
        osa = osa[:osa.index("\n    async def ", 10)] if "\n    async def " in osa[10:] else osa
        assert "await self._kasittele(" in osa, kohta


def test_kaynnistys_palauttaa_ja_kytkee_entryn():
    alku = INIT[INIT.index("async def async_setup_entry"):]
    alku = alku[:alku.index("silta._tehtava")]
    assert "tunnus = await _palauta_tunnus(hass, entry)" in alku and "tunnus=tunnus," in alku
    assert "silta.entry = entry" in alku


def test_ohitus_kuluu_yhteen_paivitykseen():
    s = _silta()
    aja(kierto.kierra(s, {"uusi_tunnus": UUSI}, varasto=Store()))
    assert kierto.ohita_uudelleenlataus(s) is True       # kierron oma päivitys ohitetaan
    assert kierto.ohita_uudelleenlataus(s) is False      # seuraava asetusmuutos lataa uudelleen
    assert kierto.ohita_uudelleenlataus(None) is False


def test_kuuntelija_kayttaa_ohitusta_ennen_latausta():
    k = INIT[INIT.index("async def _asetukset_muuttuivat"):]
    k = k[:k.index("async def async_unload_entry")]
    assert "if ohita_uudelleenlataus(hass.data.get(DOMAIN, {}).get(entry.entry_id)):\n        return" in k
    assert k.index("ohita_uudelleenlataus(") < k.index("async_reload")


def test_401_vaihtuneella_tunnuksella_jatkuu_heti():
    s = INIT[INIT.index("async def aja(self)"):]
    assert "kaytetty = self.tunnus" in s
    assert s.index("if vastaus.status == 401 and kaytetty != self.tunnus:") < s.index("if vastaus.status == 401:\n")
