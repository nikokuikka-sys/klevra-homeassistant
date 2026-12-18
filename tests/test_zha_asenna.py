"""ZHA:n lisäys Zigbee-radiolle (1.85.1; Niko 17.12.2026, SLZB-07Mg24 USB → zha_tuntematon_vaihe).
Valeflow toistaa HA 2026.2:n ZHA-vaiheet (components/zha/config_flow.py): choose_serial_port → (verify_radio) →
choose_setup_strategy → form_new_network (progress) → create_entry, ja USB-löydön confirm-vaiheen."""
import asyncio
import types

import pytest

from test_silta import hallinta

VOL_IN = lambda vaihtoehdot: types.SimpleNamespace(container=list(vaihtoehdot))
class AVAIN:
    """vol.Required-merkin kaltainen: nimi `schema`-kentässä, hajautettava."""

    def __init__(self, nimi):
        self.schema = nimi

    def __hash__(self):
        return hash(self.schema)
PORTTI = "/dev/ttyACM0 - SLZB-07Mg24, s/n: 1234 - SMLIGHT"


def _lomake(fid, vaihe, kentat=None, virheet=None):
    kaavio = types.SimpleNamespace(schema={AVAIN(k): v for k, v in (kentat or {}).items()}) if kentat is not None else None
    return {"type": "form", "flow_id": fid, "step_id": vaihe, "data_schema": kaavio, "errors": virheet}


class _Flow:
    """Pieni ZHA-virta. `polku`: mitä käyttäjävirta tekee. Kirjaa jokaisen syötteen."""

    def __init__(self, loydot=(), tuntematon=None, valikko=None):
        self.loki, self.perutut, self._loydot = [], [], list(loydot)
        self.tuntematon, self.valikko = tuntematon, valikko
        self.vaihe = {}

    def async_progress_by_handler(self, handler):
        assert handler == "zha"
        return [{"flow_id": f, "handler": "zha", "context": {"source": s}, "step_id": "confirm"} for f, s in self._loydot]

    async def async_init(self, handler, context=None):
        self.loki.append(("init", handler, context["source"]))
        if self.tuntematon:
            return self.tuntematon
        self.vaihe["u"] = "choose_serial_port"
        return _lomake("u", "choose_serial_port", {"path": VOL_IN([PORTTI, "Enter Manually"])})

    async def async_configure(self, fid, syote=None):
        self.loki.append((fid, self.vaihe.get(fid, "confirm"), syote))
        v = self.vaihe.get(fid, "confirm")
        if v in ("choose_serial_port", "confirm"):
            self.vaihe[fid] = "choose_setup_strategy"
            return {"type": "menu", "flow_id": fid, "step_id": "choose_setup_strategy",
                    "menu_options": self.valikko or ["setup_strategy_recommended", "setup_strategy_advanced"]}
        if v == "choose_setup_strategy":
            self.vaihe[fid] = "form_new_network"
            return {"type": "progress", "flow_id": fid, "step_id": "form_new_network"}
        if v == "form_new_network":
            self.vaihe[fid] = "valmis"
            return {"type": "progress_done", "flow_id": fid, "step_id": "form_new_network"}
        return {"type": "create_entry", "flow_id": fid}

    def async_abort(self, fid):
        self.perutut.append(fid)


def _h(flow, polku="/dev/serial/by-id/usb-SMLIGHT_SLZB-07Mg24_1234-if00-port0", kaytossa=()):
    async def toimeen(f, *a):
        return "/dev/ttyACM0" if a and "SLZB" in str(a[0]) else str(a[0])   # by-id → laitteen polku
    hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(flow=flow), async_add_executor_job=toimeen,
                                 config=types.SimpleNamespace(components=set()))
    h = hallinta.Hallinta(hass)

    async def radio_polku(_t):
        return polku, "ezsp", 115200
    h._radio_polku = radio_polku
    h._zha_polut = lambda: list(kaytossa)
    h._radiotyypit = lambda: {"ezsp": types.SimpleNamespace(description="EZSP = Silicon Labs EmberZNet protocol: Elelabs, HUSBZB-1, Telegesis")}
    return h


def _aja(h):
    return asyncio.run(h._zha_asenna({}))


@pytest.fixture(autouse=True)
def _nopea(monkeypatch):
    async def ei_odota(_s):
        return None
    monkeypatch.setattr(asyncio, "sleep", ei_odota)


def test_kayttajavirta_valitsee_portin_listasta_ja_uuden_verkon():
    f = _Flow()
    r = _aja(_h(f))
    assert r["tila"] == "asennettu"
    assert ("u", "choose_serial_port", {"path": PORTTI}) in f.loki            # 🔴 HA tunnistaa radion itse
    assert ("u", "choose_setup_strategy", {"next_step_id": "setup_strategy_recommended"}) in f.loki
    assert r["vaiheet"][:2] == ["choose_serial_port", "choose_setup_strategy"]


def test_usb_loyto_jatketaan_kun_sita_on_tasan_yksi():
    f = _Flow(loydot=[("d1", "usb")])
    r = _aja(_h(f))
    assert r["tila"] == "asennettu" and r["vaiheet"][0] == "usb"
    assert not any(x[0] == "init" for x in f.loki)
    assert f.loki[0] == ("d1", "confirm", {})


def test_kaksi_usb_loytoa_tai_ei_usb_polkua_kayttajavirta():
    f = _Flow(loydot=[("d1", "usb"), ("d2", "usb")])
    assert _aja(_h(f))["tila"] == "asennettu" and ("init", "zha", "user") in f.loki
    g = _Flow(loydot=[("d1", "usb")])
    assert _aja(_h(g, polku="socket://192.168.1.50:6638"))["tila"] == "asennettu" and ("init", "zha", "user") in g.loki


def test_portti_ei_listassa_kasin():
    f = _Flow()
    _aja(_h(f, polku="/dev/serial/by-id/toinen"))
    assert ("u", "choose_serial_port", {"path": "Enter Manually"}) in f.loki


def test_tuntematon_lomake_kertoo_vaiheen_ja_kenttien_nimet_ei_arvoja():
    f = _Flow(tuntematon=_lomake("u", "pick_firmware", {"firmware": VOL_IN(["zigbee", "thread"]), "salainen_oletus": str}))
    with pytest.raises(hallinta.Hylatty, match="zha_tuntematon_vaihe") as e:
        _aja(_h(f))
    t = e.value.tiedot
    assert t["zha_vaihe"] == "pick_firmware" and t["zha_laji"] == "form"
    assert t["zha_kentat"] == ["firmware", "salainen_oletus"] and "zigbee" not in str(t)
    assert f.perutut == ["u"]


def test_tuntematon_valikko_kertoo_valinnat_eika_valitse_vaarallista():
    f = _Flow(valikko=["choose_automatic_backup", "upload_manual_backup", "plug_in_old_radio"])
    with pytest.raises(hallinta.Hylatty, match="zha_tuntematon_vaihe") as e:
        _aja(_h(f))
    t = e.value.tiedot
    assert t["zha_vaihe"] == "choose_setup_strategy" and t["zha_laji"] == "menu"
    assert t["zha_valinnat"] == ["choose_automatic_backup", "upload_manual_backup", "plug_in_old_radio"]
    assert not any(x[2] and x[2].get("next_step_id") in ("choose_automatic_backup", "plug_in_old_radio") for x in f.loki if isinstance(x[2], dict))
    assert f.perutut == ["u"]


def test_keskeytys_ja_toinen_radio():
    f = _Flow(tuntematon={"type": "abort", "reason": "wrong_firmware_installed"})
    with pytest.raises(hallinta.Hylatty, match="zha_wrong_firmware_installed"):
        _aja(_h(f))
    with pytest.raises(hallinta.Hylatty, match="zha_toinen_radio"):
        _aja(_h(_Flow(), kaytossa=["/dev/ttyUSB9"]))


class _PitkaVerkko(_Flow):
    """form_new_network palauttaa progressia `kierroksia` kertaa ennen progress_done-vaihetta (1.91.3)."""

    def __init__(self, kierroksia, **kw):
        super().__init__(**kw)
        self.kierroksia, self.kierros = kierroksia, 0

    async def async_configure(self, fid, syote=None):
        if self.vaihe.get(fid) == "form_new_network":
            self.kierros += 1
            if self.kierros < self.kierroksia:
                self.loki.append((fid, "form_new_network", syote))
                return {"type": "progress", "flow_id": fid, "step_id": "form_new_network"}
        return await super().async_configure(fid, syote)


def test_40_progress_kierrosta_ei_kuluta_vaihelaskuria_ja_asentuu():
    f = _PitkaVerkko(40)
    r = _aja(_h(f))
    assert r["tila"] == "asennettu"
    assert f.kierros == 40 and f.perutut == []
    assert r["vaiheet"].count("form_new_network") <= 2        # sama progress kirjataan vain kerran


def test_progress_ilman_loppua_aikakatkaistaan_ja_flow_perutaan(monkeypatch):
    kello = iter(range(0, 100000, 10))                         # jokainen tarkistus +10 s
    monkeypatch.setattr(hallinta.time, "monotonic", lambda: next(kello))
    f = _PitkaVerkko(10 ** 6)
    with pytest.raises(hallinta.Hylatty, match="zha_verkon_muodostus_aikakatkaisu") as e:
        _aja(_h(f))
    assert f.perutut == ["u"]                                   # 🔴 keskeytetty flow perutaan
    assert e.value.tiedot["odotus_s"] > 180
