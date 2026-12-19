"""🩺 Käynnistymättömät integraatiot heartbeatissa (Home 1 / Niko 19.12.2026): palvelin näkee setup_retry- ja setup_error-tilat ilman,
että sovellus lukee tilaa, ja voi ajaa diagnoosin itse. Heartbeatiin vain domain, tila, alkaen ja iot_class: EI otsikkoa (LK:n otsikko
on sähköposti), EI HA:n reason-tekstiä, EI entry_id:tä."""
import pathlib
import types

from test_silta import const, hallinta

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


class _Tila:
    def __init__(self, arvo):
        self.value = arvo


def _entry(i, domain, tila, disabled=None):
    return types.SimpleNamespace(entry_id=f"e{i}", domain=domain, title="salainen@example.com", state=_Tila(tila),
                                 disabled_by=disabled, reason="Login failed for salainen@example.com")


def _hallinta(entries):
    ce = types.SimpleNamespace(async_entries=lambda *a: list(entries))
    h = hallinta.Hallinta(types.SimpleNamespace(data={}, config_entries=ce))
    h._iot_luokka_tilaan = lambda d: "cloud_polling" if d == "lksystems" else "local_polling"
    return h


def test_vain_kaynnistymattomat_ilman_henkilotietoja():
    h = _hallinta([_entry(1, "lksystems", "setup_retry"), _entry(2, "shelly", "loaded"), _entry(3, "vallox", "setup_error"),
                   _entry(4, "hassio", "setup_retry"), _entry(5, "zha", "setup_retry", disabled="user"), _entry(6, "met", "not_loaded")])
    rivit = h.ei_kaynnissa_koonti()
    assert [(r["domain"], r["tila"], r["iot_class"]) for r in rivit] == [("lksystems", "setup_retry", "cloud_polling"),
                                                                            ("vallox", "setup_error", "local_polling")]
    assert all(set(r) == {"domain", "tila", "alkaen", "iot_class"} and r["alkaen"] for r in rivit)
    teksti = repr(rivit)
    assert "salainen" not in teksti and "Login failed" not in teksti and "e1" not in teksti and "e3" not in teksti


def test_alkaen_pysyy_samana_ja_nollautuu():
    e = _entry(1, "lksystems", "setup_retry")
    h = _hallinta([e])
    eka = h.ei_kaynnissa_koonti()[0]["alkaen"]
    assert h.ei_kaynnissa_koonti()[0]["alkaen"] == eka
    e.state = _Tila("loaded")
    assert h.ei_kaynnissa_koonti() == []
    e.state = _Tila("setup_retry")
    assert h.ei_kaynnissa_koonti()[0]["alkaen"] >= eka


def test_katto_ja_virhe_ei_kaada():
    h = _hallinta([_entry(i, f"d{i}", "setup_retry") for i in range(40)])
    assert len(h.ei_kaynnissa_koonti()) == hallinta.EI_KAYNNISSA_KATTO == 20
    rikki = hallinta.Hallinta(types.SimpleNamespace(data={}, config_entries=None))
    assert rikki.ei_kaynnissa_koonti() == []


def test_heartbeat_kuljettaa_koonnin_vain_kun_sita_on():
    s = (JUURI / "__init__.py").read_text()
    f = s[s.index("def _lisaosa_tiedot("):s.index("async def async_setup_entry(")]
    assert "def _lisaosa_tiedot(hass, hallinta=None):" in f
    assert "ei = hallinta.ei_kaynnissa_koonti() if hallinta is not None else []" in f and 't["ei_kaynnissa"] = ei' in f
    assert s.count("_lisaosa_tiedot(self.hass, self.hallinta)") == 4 and "_lisaosa_tiedot(self.hass)" not in s
