"""🔁 integraatio_lataa_uudelleen (HALLINTA 94, koti 10 19.12.2026): LK:n entry jäi setup_retry-tilaan, ja sovelluksen «Yritä uudelleen»
aloitti uuden lisäyksen → «oli jo liitetty». Nyt käynnistymätön entry ladataan uudelleen. Lisäksi tila kertoo iot_classin, koska HA:n
reason on tyhjä koordinaattorin ensimmäisen päivityksen epäonnistuessa."""
import asyncio
import types

from test_silta import const, hallinta


class _Tila:
    def __init__(self, arvo):
        self.value = arvo


def _hallinta(tila="setup_retry", domain="lksystems", disabled=None, uusi="loaded", reason=None, viive=0):
    e = types.SimpleNamespace(entry_id="e1", domain=domain, title="LK", state=_Tila(tila), disabled_by=disabled, reason=reason)
    ladatut = []

    async def reload(entry_id):
        ladatut.append(entry_id)
        await asyncio.sleep(viive)
        e.state = _Tila(uusi)
        return uusi == "loaded"

    ce = types.SimpleNamespace(async_get_entry=lambda i: e if i == "e1" else None, async_reload=reload, async_entries=lambda *a: [e])
    hass = types.SimpleNamespace(data={}, config_entries=ce)
    h = hallinta.Hallinta(hass)
    h._iot_luokka_tilaan = lambda d: "cloud_polling" if d == "lksystems" else None
    return h, ladatut


def aja(h, tiedot):
    return asyncio.run(h.suorita("integraatio_lataa_uudelleen", tiedot))


def test_setup_retry_ladataan_uudelleen():
    h, ladatut = _hallinta()
    ok, t = aja(h, {"entry_id": "e1"})
    assert ok and t["ladattu"] is True and t["tila"] == "loaded" and ladatut == ["e1"]


def test_yha_kaynnistymaton_kertoo_tilan_syyn_ja_iot_classin():
    h, _ = _hallinta(uusi="setup_retry", reason="Login failed")
    ok, t = aja(h, {"entry_id": "e1"})
    assert ok and t["ladattu"] is False and t["tila"] == "setup_retry" and t["syy"] == "Login failed" and t["iot_class"] == "cloud_polling"


def test_kaynnissa_oleva_kielletty_tuntematon_ja_pois_kaytosta_hylataan():
    for kwargs, syy in [({"tila": "loaded"}, "integraatio_jo_kaynnissa"), ({"domain": "hassio"}, "integraatio_ei_luettelossa"),
                        ({"domain": "jokin_muu"}, "integraatio_ei_luettelossa"), ({"disabled": "user"}, "integraatio_pois_kaytosta"),
                        ({"tila": "setup_in_progress"}, "integraatio_tila_ei_salli")]:
        h, ladatut = _hallinta(**kwargs)
        ok, t = aja(h, {"entry_id": "e1"})
        assert not ok and t["syy"] == syy and ladatut == [], (kwargs, t)
    h, ladatut = _hallinta()
    ok, t = aja(h, {"entry_id": "ei-ole"})
    assert not ok and t["syy"] == "integraatio_ei_loydy" and ladatut == []


def test_roikkuva_lataus_katkeaa(monkeypatch):
    monkeypatch.setattr(hallinta, "LATAA_UUDELLEEN_AIKARAJA_S", 0.05)
    h, _ = _hallinta(viive=3600)
    ok, t = aja(h, {"entry_id": "e1"})
    assert not ok and t["syy"] == "integraatio_lataus_aikaraja"


def test_toiminto_sallittu():
    assert "integraatio_lataa_uudelleen" in const.HALLINTA_TOIMINNOT


def test_tila_kertoo_iot_classin_vain_kaynnistymattomalle():
    h, _ = _hallinta(uusi="loaded")
    e2 = types.SimpleNamespace(entry_id="e2", domain="shelly", title="S", state=_Tila("loaded"), disabled_by=None, reason=None)
    lk = h.hass.config_entries.async_entries()[0]
    h.hass.config_entries.async_entries = lambda *a: [lk, e2]
    h._ei_kaynnissa_alkaen = lambda *a: None
    h.hass.config = types.SimpleNamespace(components=set(), language="fi")
    h.hass.config_entries.flow = types.SimpleNamespace(async_progress=lambda *a, **k: [])
    ok, t = asyncio.run(h.suorita("tila", {}))
    assert ok, t
    rivit = {r["entry_id"]: r for r in t["integraatiot"]}
    assert rivit["e1"]["iot_class"] == "cloud_polling" and "iot_class" not in rivit["e2"]
