"""🏠 Shelly Cloud -apuri (HALLINTA 85): shelly_tuo lisää laitteet paikallisesti pilven IP-osoitteella.
Vartijat: vain yksityinen IPv4, lomake `user`+`host` (muuten ei yritetä), jo HA:ssa, ei_vastaa, tunnus vaaditaan, nimi/huone säilyvät,
samannimistä aluetta ei luoda uudelleen, osoite ei vuoda tulokseen eikä lokiin."""
import asyncio
import logging
import sys
import types
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta

const = _lataa("const")
ST = _lataa("shellytuo")

IP = "192.168.7.41"


class Avain:
    def __init__(self, nimi):
        self.schema = nimi


def _lomake(host=True, step="user", kentta=None):
    skeema = N(schema={Avain(kentta): str} if kentta else ({Avain("host"): str} if host else {Avain("muu"): str}))
    return {"type": "form", "step_id": step, "flow_id": "f1", "data_schema": skeema}


class Alueet:
    def __init__(self, olemassa=()):
        self.lista = [N(id=f"a{i}", name=n) for i, n in enumerate(olemassa)]
        self.luodut = []

    def async_list_areas(self):
        return list(self.lista)

    def async_create(self, nimi):
        a = N(id=f"uusi_{nimi}", name=nimi)
        self.lista.append(a)
        self.luodut.append(nimi)
        return a


class Laitteet:
    def __init__(self, laite):
        self.laite = laite
        self.paivitykset = []

    def async_update_device(self, id_, **muutos):
        self.paivitykset.append((id_, muutos))


def _ymparisto(monkeypatch, alueet, laitteet, rekisterilaitteet):
    am, dm = types.ModuleType("homeassistant.helpers.area_registry"), types.ModuleType("homeassistant.helpers.device_registry")
    am.async_get = lambda _h: alueet
    dm.async_get = lambda _h: laitteet
    dm.async_entries_for_config_entry = lambda _r, _e: rekisterilaitteet
    apu = types.ModuleType("homeassistant.helpers")
    apu.area_registry, apu.device_registry = am, dm
    for n, m in (("homeassistant", types.ModuleType("homeassistant")), ("homeassistant.helpers", apu),
                 ("homeassistant.helpers.area_registry", am), ("homeassistant.helpers.device_registry", dm)):
        monkeypatch.setitem(sys.modules, n, m)


def _h(alku, vastaus=None, entryt=(), nuku=None):
    kutsut = {"init": 0, "conf": [], "abort": []}

    async def init(domain, context=None):
        kutsut["init"] += 1
        assert domain == "shelly" and context == {"source": "user"}
        return alku

    jono = list(vastaus) if isinstance(vastaus, list) else None

    async def conf(flow_id, syote):
        kutsut["conf"].append((flow_id, syote))
        return jono.pop(0) if jono is not None else vastaus

    flow = N(async_init=init, async_configure=conf, async_abort=lambda f: kutsut["abort"].append(f))
    ce = N(flow=flow, async_entries=lambda d: list(entryt))
    h = hallinta.Hallinta(N(config_entries=ce))
    return h, kutsut


def _aja(h, tiedot):
    return asyncio.run(h._shelly_tuo(tiedot))


def _syote(**kw):
    return {"laitteet": [{"id": "abc", "host": IP, "nimi": "Kattovalo", "huone": "Sauna"}], "nimet": True, "luo_huoneet": True, "sijoita": True, **kw}


def test_lisays_nimi_ja_uusi_huone(monkeypatch):
    laite = N(id="d1", name_by_user=None, area_id=None)
    alueet, laitteet = Alueet(), Laitteet(laite)
    _ymparisto(monkeypatch, alueet, laitteet, [laite])
    h, k = _h(_lomake(), {"type": "create_entry", "result": N(entry_id="e1")})
    r = _aja(h, _syote())
    assert r["tulokset"] == [{"id": "abc", "tulos": "lisatty"}] and r["huoneita_luotu"] == 1 and alueet.luodut == ["Sauna"]
    assert k["conf"] == [("f1", {"host": IP})] and laitteet.paivitykset == [("d1", {"name_by_user": "Kattovalo", "area_id": "uusi_Sauna"})]
    assert h.omat_flowt == set()


def test_samannimista_aluetta_ei_luoda_uudelleen_kirjainkoosta_riippumatta(monkeypatch):
    laite = N(id="d1", name_by_user=None, area_id=None)
    alueet, laitteet = Alueet(["  sauna "]), Laitteet(laite)
    _ymparisto(monkeypatch, alueet, laitteet, [laite])
    h, _ = _h(_lomake(), {"type": "create_entry", "result": N(entry_id="e1")})
    r = _aja(h, _syote())
    assert alueet.luodut == [] and r["huoneita_luotu"] == 0 and laitteet.paivitykset[0][1]["area_id"] == "a0"


def test_huonetta_ei_luoda_ilman_rastia_eika_sijoiteta_puuttuvaan(monkeypatch):
    laite = N(id="d1", name_by_user=None, area_id=None)
    alueet, laitteet = Alueet(), Laitteet(laite)
    _ymparisto(monkeypatch, alueet, laitteet, [laite])
    h, _ = _h(_lomake(), {"type": "create_entry", "result": N(entry_id="e1")})
    _aja(h, _syote(luo_huoneet=False))
    assert alueet.luodut == [] and laitteet.paivitykset == [("d1", {"name_by_user": "Kattovalo"})]


def test_kayttajan_oma_nimi_ja_huone_sailyvat(monkeypatch):
    laite = N(id="d1", name_by_user="Oma", area_id="x")
    alueet, laitteet = Alueet(), Laitteet(laite)
    _ymparisto(monkeypatch, alueet, laitteet, [laite])
    h, _ = _h(_lomake(), {"type": "create_entry", "result": N(entry_id="e1")})
    _aja(h, _syote())
    assert laitteet.paivitykset == [] and alueet.luodut == []


def test_ilman_nimi_ja_sijoitusrasteja_ei_kosketa_rekisteria(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    h, _ = _h(_lomake(), {"type": "create_entry", "result": N(entry_id="e1")})
    r = _aja(h, _syote(nimet=False, sijoita=False))
    assert r["tulokset"][0]["tulos"] == "lisatty"


def test_jo_haessa_host_ei_aloita_flowta(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    h, k = _h(_lomake(), None, entryt=[N(data={"host": IP})])
    assert _aja(h, _syote())["tulokset"][0]["tulos"] == "jo_haessa" and k["init"] == 0


@pytest.mark.parametrize("vastaus,odotettu", [
    ({"type": "abort", "reason": "already_configured"}, "jo_haessa"),
    ({"type": "form", "step_id": "user", "flow_id": "f1", "errors": {"base": "cannot_connect"}}, "ei_vastaa"),
    ({"type": "abort", "reason": "cannot_connect"}, "ei_vastaa"),
    ({"type": "form", "step_id": "credentials", "flow_id": "f1"}, "vaatii_tunnuksen"),
    ({"type": "form", "step_id": "joku_muu", "flow_id": "f1"}, "lisaa_kasin"),
    ({"type": "abort", "reason": "outo"}, "syy_ei_selvinnyt"),
])
def test_vastausluokat(monkeypatch, vastaus, odotettu):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    h, k = _h(_lomake(), vastaus)
    assert _aja(h, _syote())["tulokset"][0]["tulos"] == odotettu
    if vastaus["type"] == "form":
        assert k["abort"] == ["f1"]   # lomake ei jää roikkumaan


def test_lomake_joka_ei_ole_user_host_ei_yriteta(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    for alku in (_lomake(host=False), _lomake(step="muu")):
        h, k = _h(alku, {"type": "create_entry"})
        r = _aja(h, _syote())
        assert r["tulokset"][0]["tulos"] == "lomake_ei_tuettu" and k["conf"] == [] and k["abort"] == ["f1"]


@pytest.mark.parametrize("host", ["8.8.8.8", "127.0.0.1", "ei-ip", "", "192.168.1.300", "shelly.local"])
def test_vain_yksityinen_ipv4(monkeypatch, host):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    h, k = _h(_lomake(), {"type": "create_entry"})
    assert _aja(h, _syote(laitteet=[{"id": "x", "host": host}]))["tulokset"][0]["tulos"] == "osoite_ei_kelpaa" and k["init"] == 0


def test_yksi_virhe_ei_kaada_muita_ja_osoite_ei_vuoda(monkeypatch, caplog):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    h, k = _h(_lomake(), {"type": "abort", "reason": "already_configured"})
    ensin = {"first": True}
    alkuperainen = h.hass.config_entries.flow.async_init

    async def hajoaa(domain, context=None):
        if ensin.pop("first", False):
            raise RuntimeError(f"yhteys {IP} katkesi")
        return await alkuperainen(domain, context=context)

    h.hass.config_entries.flow.async_init = hajoaa
    with caplog.at_level(logging.DEBUG):
        r = _aja(h, {"laitteet": [{"id": "a", "host": IP}, {"id": "b", "host": "192.168.7.42"}]})
    assert [x["tulos"] for x in r["tulokset"]] == ["syy_ei_selvinnyt", "jo_haessa"]
    assert IP not in str(r) and IP not in caplog.text and "192.168.7.42" not in str(r)
    assert r["tulokset"][0]["syy"] == "RuntimeError"


def test_syote_rajat(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    h, _ = _h(_lomake(), {"type": "abort", "reason": "already_configured"})
    for huono in ({}, {"laitteet": []}, {"laitteet": "x"}, {"laitteet": [{"host": IP}]}):
        with pytest.raises(hallinta.Hylatty, match="laitteet_puuttuvat"):
            _aja(h, huono)
    h, k = _h(_lomake(), {"type": "abort", "reason": "already_configured"})
    r = _aja(h, {"laitteet": [{"id": str(i), "host": f"10.0.0.{i + 1}"} for i in range(40)]})
    assert len(r["tulokset"]) == 25


def test_rekisterointi_ja_versio():
    assert "shelly_tuo" in const.HALLINTA_TOIMINNOT and const.HALLINTA_VERSIO >= 85
    assert hasattr(hallinta.Hallinta, "_shelly_tuo")


def test_uusi_ha_valintalomake_kayttaa_kasinvalintaa_ja_user_manual_vaihetta(monkeypatch):
    """Nikon 12.16-videon virhe: HA:n `user`-vaihe on laitevalinta (kenttä `device`), ei `host`. «manual» → `user_manual` → host."""
    laite = N(id="d1", name_by_user=None, area_id=None)
    _ymparisto(monkeypatch, Alueet(), Laitteet(laite), [laite])
    h, k = _h(_lomake(kentta="device"), [_lomake(kentta="host", step="user_manual"), {"type": "create_entry", "result": N(entry_id="e1")}])
    r = _aja(h, _syote())
    assert r["tulokset"] == [{"id": "abc", "tulos": "lisatty"}]
    assert k["conf"] == [("f1", {"device": "manual"}), ("f1", {"host": IP})] and h.omat_flowt == set()


def test_user_manual_suoraan_ensimmaisena_vaiheena(monkeypatch):
    """Ei löydettyjä laitteita: HA menee suoraan `user_manual`-vaiheeseen."""
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    h, k = _h(_lomake(kentta="host", step="user_manual"), {"type": "create_entry", "result": N(entry_id="e1")})
    assert _aja(h, _syote(nimet=False, sijoita=False))["tulokset"][0]["tulos"] == "lisatty" and k["conf"] == [("f1", {"host": IP})]


def test_valinnan_jalkeen_outo_vaihe_ei_yriteta_ja_flow_suljetaan(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    h, k = _h(_lomake(kentta="device"), [_lomake(host=False, step="muu")])
    r = _aja(h, _syote())
    assert r["tulokset"][0]["tulos"] == "lomake_ei_tuettu" and k["conf"] == [("f1", {"device": "manual"})] and k["abort"] == ["f1"] and h.omat_flowt == set()


def test_hallinnan_valintalomake_ilman_host_kenttaa_ei_ole_vanha_host_lomake():
    assert ST.lomakkeen_laji(_lomake(kentta="device")) == "valinta"
    assert ST.lomakkeen_laji(_lomake()) == "host" and ST.lomakkeen_laji(_lomake(kentta="host", step="user_manual")) == "manuaali"
    assert ST.lomakkeen_laji(_lomake(host=False)) is None and ST.lomakkeen_laji(_lomake(step="credentials")) is None
    assert ST.lomakkeen_laji({"type": "abort"}) is None and ST.lomakkeen_laji({"type": "form", "step_id": "user"}) is None


def test_discovery_kaynnissa_kertoo_syyn_eika_arvaa():
    assert ST.luokittele_vastaus({"type": "abort", "reason": "already_in_progress"}) == ("jo_loydetty", "already_in_progress")


# ── 📌 HALLINTA 92: osoite ARP-taulusta MAC:lla, kun pilvi ei kertonut osoitetta ──
ARP_TEKSTI = (
    "IP address       HW type     Flags       HW address            Mask     Device\n"
    f"{IP}    0x1         0x2         e4:b3:23:3f:89:60     *        eth0\n"
    "192.168.7.99     0x1         0x2         aa:aa:aa:aa:aa:aa     *        eth0\n"
)


def _arp(monkeypatch, teksti=ARP_TEKSTI):
    monkeypatch.setattr(hallinta.Hallinta, "_arp_teksti", staticmethod(lambda: teksti))


def _mac_syote(mac="E4B3233F8960", **kw):
    return {"laitteet": [{"id": "abc", "mac": mac, "nimi": "Kattovalo"}], "nimet": False, "luo_huoneet": False, "sijoita": False, **kw}


def test_ilman_osoitetta_haetaan_osoite_arpista_macilla(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    _arp(monkeypatch)
    h, k = _h(_lomake(), {"type": "create_entry", "result": N(entry_id="e1")})
    r = _aja(h, _mac_syote())
    assert r["tulokset"] == [{"id": "abc", "tulos": "lisatty"}] and k["conf"] == [("f1", {"host": IP})]


def test_mac_ei_loydy_arpista_ei_yriteta_eika_arvata(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    _arp(monkeypatch)
    h, k = _h(_lomake(), None)
    r = _aja(h, _mac_syote("112233445566"))
    assert r["tulokset"] == [{"id": "abc", "tulos": "ei_osoitetta"}] and k["init"] == 0


def test_kaksi_osoitetta_samalle_macille_ei_kelpaa(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    _arp(monkeypatch, ARP_TEKSTI + "192.168.7.50     0x1         0x2         e4:b3:23:3f:89:60     *        eth0\n")
    h, k = _h(_lomake(), None)
    assert _aja(h, _mac_syote())["tulokset"][0]["tulos"] == "ei_osoitetta" and k["init"] == 0


def test_julkinen_osoite_arpista_ei_kelpaa(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    _arp(monkeypatch, "IP address HW type Flags HW address Mask Device\n8.8.8.8 0x1 0x2 e4:b3:23:3f:89:60 * eth0\n")
    h, k = _h(_lomake(), None)
    assert _aja(h, _mac_syote())["tulokset"][0]["tulos"] == "ei_osoitetta" and k["init"] == 0


def test_annettu_osoite_voittaa_arpin_eika_arpia_lueta(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    luettu = []
    monkeypatch.setattr(hallinta.Hallinta, "_arp_teksti", staticmethod(lambda: luettu.append(1) or ARP_TEKSTI))
    h, k = _h(_lomake(), {"type": "create_entry", "result": N(entry_id="e1")})
    _aja(h, {"laitteet": [{"id": "abc", "host": "192.168.7.77", "mac": "E4B3233F8960"}], "nimet": False, "luo_huoneet": False, "sijoita": False})
    assert k["conf"] == [("f1", {"host": "192.168.7.77"})] and luettu == []


def test_huono_mac_ei_kelpaa_ja_osoite_ei_vuoda_tulokseen(monkeypatch):
    _ymparisto(monkeypatch, Alueet(), Laitteet(None), [])
    _arp(monkeypatch)
    h, _k = _h(_lomake(), None)
    r = _aja(h, _mac_syote("e4b3"))
    assert r["tulokset"] == [{"id": "abc", "tulos": "osoite_ei_kelpaa"}]   # ei osoitetta eikä kelvollista MAC:ia → kuten ennen
    r2 = _aja(*_h2(monkeypatch))
    assert IP not in str(r2) and "e4b3233f8960" not in str(r2).lower()


def _h2(monkeypatch):
    _arp(monkeypatch)
    h, _k = _h(_lomake(), {"type": "create_entry", "result": N(entry_id="e1")})
    return h, _mac_syote()
