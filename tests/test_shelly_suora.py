"""🔌 Shelly-kytkin → valo suoraan (SHELLY-KYTKIMET-SUORAAN-1222 erä 2). Simulaatio: väärä tulo, keskeytys joka vaiheessa,
osoitteen vaihtuminen, käyttäjän oma toiminto säilyy, osoitteet eivät lähde lokiin."""
import asyncio
import copy
import json
import logging
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta

const = _lataa("const")
SS = _lataa("shellysuora")
SA = _lataa("shellyasetukset")
LH = _lataa("laitehaku")
V = _lataa("ipvahti")

KYTKIN, VALO = "aaaaaaaaaaaa", "e4b3233f8960"
IP, UUSI = "192.168.7.41", "192.168.7.99"
OMA = {"id": 1, "cid": 0, "enable": True, "event": "input.button_push", "name": "Oma sääntö", "urls": ["http://192.168.7.5/rpc/Switch.Toggle?id=0"]}


class Rpc:
    """Simuloitu Gen2+ Shelly. `katkea` = monesko muuttava kutsu kaatuu; `jalkeen` = muutos ehtii tapahtua ennen virhettä."""
    initialized = True

    def __init__(self, config=None, hookit=(), tuetut=None):
        self.config = config if config is not None else {"input:0": {"type": "button"}, "input:3": {"type": "switch"}, "input:2": {"type": "analog"}}
        self.hookit = copy.deepcopy(list(hookit))
        self.seuraava = 10
        self.tuetut = tuetut if tuetut is not None else {t: {} for t in SS.KAIKKI_TAPAHTUMAT}
        self.muutokset = 0
        self.katkea = None
        self.jalkeen = False
        self.virhe = RuntimeError("yhteys katkesi 192.168.7.41")

    async def call_rpc(self, metodi, runko=None):
        if metodi == "Webhook.ListAllSupported":
            return {"types": [{k: v} for k, v in self.tuetut.items()], "total": len(self.tuetut)}
        if metodi == "Webhook.List":
            return {"hooks": copy.deepcopy(self.hookit)}
        self.muutokset += 1
        kaatuu = self.muutokset == self.katkea
        if kaatuu and not self.jalkeen:
            raise self.virhe
        if metodi == "Webhook.Create":
            self.seuraava += 1
            self.hookit.append({"id": self.seuraava, **copy.deepcopy(runko)})
            vastaus = {"id": self.seuraava}
        elif metodi == "Webhook.Update":
            next(h for h in self.hookit if h["id"] == runko["id"]).update(copy.deepcopy(runko))
            vastaus = {}
        elif metodi == "Webhook.Delete":
            self.hookit = [h for h in self.hookit if h["id"] != runko["id"]]
            vastaus = {}
        else:
            raise AssertionError(metodi)
        if kaatuu:
            raise self.virhe
        return vastaus


def _p(tulo=0, toiminto="toggle", laji="switch", kanava=0, **kw):
    return SS.pyynto_luo({"lahde": {"mac": KYTKIN, "tulo": tulo}, "kohde": {"mac": VALO, "kanava": kanava, "laji": laji}, "toiminto": toiminto, **kw})


POIS_OMA = {**OMA, "enable": False}   # käyttäjän oma, kytketty pois: ei kaksoisohjausta


def _aja(c):
    return asyncio.run(c)


def _klevran(rpc):
    return [h for h in rpc.hookit if SS.klevra_nimi(h.get("name"))]


def test_luo_pois_paalta_ja_oma_toiminto_sailyy():
    rpc = Rpc(hookit=[OMA])
    r = _aja(SS.luo(rpc, _p(), IP))
    assert r == {"tulos": "luotu", "toiminto_idt": [11], "paalla": False, "tulotyyppi": "button", "kayttajan_toimintoja": 1}
    uusi = rpc.hookit[-1]
    assert (uusi["cid"], uusi["event"], uusi["enable"], uusi["urls"]) == (0, "input.button_push", False, [f"http://{IP}/rpc/Switch.Toggle?id=0"])
    assert rpc.hookit[0] == OMA
    assert _aja(SS.luo(rpc, _p(), IP))["tulos"] == "jo_olemassa" and len(rpc.hookit) == 2


def test_keinukytkin_kaksi_toimintoa_ja_himmennin_on_light():
    rpc = Rpc()
    r = _aja(SS.luo(rpc, _p(tulo=3, toiminto="seuraa", laji="light", kanava=1), IP))
    assert r["tulotyyppi"] == "switch" and len(r["toiminto_idt"]) == 2
    assert [(h["event"], h["urls"][0]) for h in rpc.hookit] == [
        ("input.toggle_on", f"http://{IP}/rpc/Light.Set?id=1&on=true"), ("input.toggle_off", f"http://{IP}/rpc/Light.Set?id=1&on=false")]
    assert rpc.config["input:3"] == {"type": "switch"}   # tulotyyppiä ei muuteta


@pytest.mark.parametrize("tulo,toiminto,syy", [(1, "toggle", "tuloa_ei_ole"), (2, "toggle", "tapahtuma_ei_tuettu"), (0, "seuraa", "toiminto_ei_sovi")])
def test_vaara_tulo_ei_muuta_mitaan(tulo, toiminto, syy):
    rpc = Rpc(hookit=[OMA])
    with pytest.raises(SS.Virhe, match=syy):
        _aja(SS.luo(rpc, _p(tulo=tulo, toiminto=toiminto), IP))
    assert rpc.muutokset == 0


def test_pyynto_ei_hyvaksy_nimea_urlia_eika_vaaraa_tyyppia():
    for huono in ({"lahde": {"mac": KYTKIN, "tulo": "Painike 1"}}, {"lahde": {"mac": KYTKIN, "tulo": True}}, {"kohde": {"mac": "http://x", "kanava": 0, "laji": "switch"}},
                  {"toiminto": "dim"}, {"kohde": {"mac": VALO, "kanava": 0, "laji": "cover"}}):
        perus = {"lahde": {"mac": KYTKIN, "tulo": 0}, "kohde": {"mac": VALO, "kanava": 0, "laji": "switch"}, "toiminto": "toggle"}
        with pytest.raises(SS.Virhe, match="tiedot_puutteelliset"):
            SS.pyynto_luo({**perus, **huono})
    assert "url" not in json.dumps(_p(url="http://paha/"))


def test_raja_20_ja_tuki():
    taynna = [{**OMA, "id": i, "cid": 9} for i in range(1, 21)]
    rpc = Rpc(hookit=taynna)
    with pytest.raises(SS.Virhe, match="toimintoja_taynna"):
        _aja(SS.luo(rpc, _p(), IP))
    assert rpc.muutokset == 0
    _aja(SS.luo(Rpc(hookit=taynna[:19]), _p(), IP))
    with pytest.raises(SS.Virhe, match="tapahtuma_ei_tuettu"):
        _aja(SS.luo(Rpc(tuetut={"input.button_push": {}}), _p(tulo=3), IP))


@pytest.mark.parametrize("jalkeen", [False, True])
@pytest.mark.parametrize("monesko", [1, 2])
def test_keskeytys_uuden_luonnissa_ei_jata_mitaan(monesko, jalkeen):
    rpc = Rpc(hookit=[OMA])
    rpc.katkea, rpc.jalkeen = monesko, jalkeen
    with pytest.raises(RuntimeError):
        _aja(SS.luo(rpc, _p(tulo=3), IP))
    assert rpc.hookit == [OMA]


@pytest.mark.parametrize("jalkeen", [False, True])
@pytest.mark.parametrize("monesko", [1, 2])
def test_keskeytys_muutoksessa_palauttaa_entisen(monesko, jalkeen):
    rpc = Rpc(hookit=[OMA])
    idt = _aja(SS.luo(rpc, _p(tulo=3), IP))["toiminto_idt"]
    _aja(SS.tila_aseta(rpc, idt, True))
    ennen = copy.deepcopy(rpc.hookit)
    rpc.muutokset, rpc.katkea, rpc.jalkeen = 0, monesko, jalkeen
    with pytest.raises(RuntimeError):
        _aja(SS.luo(rpc, _p(tulo=3, toiminto="on"), IP))
    assert rpc.hookit == ennen


def test_peruutus_kesken_luonnin_siivoaa():
    rpc = Rpc(hookit=[OMA])
    rpc.katkea, rpc.jalkeen, rpc.virhe = 2, True, asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        _aja(SS.luo(rpc, _p(tulo=3), IP))
    assert rpc.hookit == [OMA]


def test_takaisinluku_joka_ei_tasmaa_poistaa_luodun():
    class Valehtelija(Rpc):
        async def call_rpc(self, metodi, runko=None):
            if metodi == "Webhook.Create":
                runko = {**runko, "enable": True}   # laite ei totellut
            return await super().call_rpc(metodi, runko)

    rpc = Valehtelija(hookit=[OMA])
    with pytest.raises(SS.Virhe, match="vahvistus_epaonnistui"):
        _aja(SS.luo(rpc, _p(), IP))
    assert rpc.hookit == [OMA]


def test_vain_yksi_klevran_reitti_per_tulo():
    rpc = Rpc(hookit=[OMA, {"id": 2, "cid": 0, "enable": True, "event": "input.toggle_on", "name": f"klv {VALO} 0s on", "urls": ["x"]}])
    _aja(SS.luo(rpc, _p(), IP))
    assert [h["event"] for h in _klevran(rpc)] == ["input.button_push"] and rpc.hookit[0] == OMA


def test_tila_ja_poisto_vain_klevran():
    rpc = Rpc(hookit=[POIS_OMA])
    idt = _aja(SS.luo(rpc, _p(), IP))["toiminto_idt"]
    assert _aja(SS.tila_aseta(rpc, idt, True)) == {"tulos": "paalla"} and rpc.hookit[-1]["enable"] is True
    for kutsu in (SS.tila_aseta(rpc, [1], False), SS.poista(rpc, [idt[0], 1])):
        with pytest.raises(SS.Virhe, match="ei_klevran"):
            _aja(kutsu)
    assert rpc.hookit[0] == POIS_OMA and len(rpc.hookit) == 2
    assert _aja(SS.poista(rpc, idt)) == {"tulos": "poistettu"} and rpc.hookit == [POIS_OMA]
    assert _aja(SS.poista(rpc, idt)) == {"tulos": "poistettu"}
    with pytest.raises(SS.Virhe, match="toimintoa_ei_ole"):
        _aja(SS.tila_aseta(rpc, idt, True))


@pytest.mark.parametrize("jalkeen", [False, True])
def test_keskeytys_paalle_kytkennassa_palauttaa(jalkeen):
    rpc = Rpc()
    idt = _aja(SS.luo(rpc, _p(tulo=3), IP))["toiminto_idt"]
    rpc.muutokset, rpc.katkea, rpc.jalkeen = 0, 2, jalkeen
    with pytest.raises(RuntimeError):
        _aja(SS.tila_aseta(rpc, idt, True))
    assert [h["enable"] for h in rpc.hookit] == [False, False]


def test_osoite_vain_yksityinen_ipv4():
    assert SS.osoite("10.1.2.3") == "10.1.2.3" and SS.osoite("172.20.0.5", 80) == "172.20.0.5"
    for huono in ("8.8.8.8", "127.0.0.1", "169.254.1.1", "valo.local", "fe80::1", "", None, "http://192.168.1.1"):
        with pytest.raises(SS.Virhe, match="osoite_ei_kelpaa"):
            SS.osoite(huono)
    with pytest.raises(SS.Virhe):
        SS.osoite(IP, 9000)


def test_shelly_kuvaus_salasana_ja_sukupolvi():
    assert LH.shelly_kuvaus(json.dumps({"mac": VALO, "gen": 3, "auth_en": True}).encode()) == {"mac": VALO, "gen": 3, "salasana": True}
    assert LH.shelly_kuvaus(json.dumps({"mac": VALO, "type": "SHSW-1", "auth": False}).encode()) == {"mac": VALO, "gen": 1, "salasana": False}


def test_asetukset_kertovat_idn_klevran_ja_light_komponentit():
    k = SA.rpc_kooste("Kytkin", "i4", 3, KYTKIN, IP, {"light:0": {"in_mode": "follow", "name": "H"}, "input:0": {"type": "button"}},
                      {"hooks": [{**OMA}, {"id": 2, "cid": 0, "event": "input.button_push", "name": f"klv {VALO} 0l toggle", "urls": []}]})
    assert k["kytkimet"] == [{"id": 0, "laji": "light", "in_mode": "follow", "nimi": "H"}]
    assert [(t["id"], t["klevra"]) for t in k["toiminnot"]] == [(1, None), (2, {"kohde_mac": VALO, "kanava": 0, "laji": "light", "toiminto": "toggle"})]


# ── Komennot HA:n kautta ─────────────────────────────────────────────────────────────────────────────

def _entry(mac, host, rpc, **data):
    return N(unique_id=mac.upper(), entry_id=mac, data={"host": host, **data}, disabled_by=None, state="loaded", title=mac, domain="shelly",
             runtime_data=N(rpc=N(device=rpc) if rpc else None, block=None))


def _hass(*entryt):
    return N(data={}, config_entries=N(async_entries=lambda d=None: list(entryt)))


def _ymparisto(monkeypatch, kytkin=None, valo=None, info=None, **valo_data):
    kytkin = kytkin or Rpc()
    valo = valo or Rpc(config={"switch:0": {}})
    h = hallinta.Hallinta.__new__(hallinta.Hallinta)
    h.hass = _hass(_entry(KYTKIN, "192.168.7.40", kytkin), _entry(VALO, valo_data.pop("host", IP), valo, **valo_data))
    kysytyt = []

    async def tiedot(host, *a):
        kysytyt.append(host)
        return {"mac": VALO, "gen": 3, "salasana": False} if info is None else info

    monkeypatch.setitem(__import__("sys").modules, "klevra.laitehaku", LH)
    monkeypatch.setattr(LH, "shelly_tiedot", tiedot)
    return h, kytkin, kysytyt


def _pyynto(**kohde):
    return {"lahde": {"mac": KYTKIN, "tulo": 0}, "kohde": {"mac": VALO, "kanava": 0, "laji": "switch", **kohde}, "toiminto": "toggle",
            "url": "http://8.8.8.8/", "host": "8.8.8.8"}


def test_komennot_ketjuna(monkeypatch):
    h, kytkin, kysytyt = _ymparisto(monkeypatch)
    ok, r = asyncio.run(h.suorita("shelly_suora_luo", _pyynto()))
    assert ok, r
    assert kysytyt == [IP] and kytkin.hookit[0]["urls"] == [f"http://{IP}/rpc/Switch.Toggle?id=0"]
    assert asyncio.run(h.suorita("shelly_suora_tila_aseta", {"mac": KYTKIN, "toiminto_idt": r["toiminto_idt"], "paalle": True}))[1] == {"tulos": "paalla"}
    assert asyncio.run(h.suorita("shelly_suora_poista", {"mac": KYTKIN, "toiminto_idt": r["toiminto_idt"]}))[1] == {"tulos": "poistettu"}


@pytest.mark.parametrize("kw,syy", [
    ({"info": {"mac": "bbbbbbbbbbbb", "gen": 3, "salasana": False}}, "kohde_mac_ei_tasmaa"),
    ({"info": {"mac": VALO, "gen": 1, "salasana": False}}, "ei_tuettu"),
    ({"info": {"mac": VALO, "gen": 3, "salasana": True}}, "kohde_salasana"),
    ({"password": "x"}, "kohde_salasana"),
    ({"host": "8.8.8.8"}, "osoite_ei_kelpaa"),
    ({"host": "valo.local"}, "osoite_ei_kelpaa"),
    ({"valo": Rpc(config={"switch:1": {}})}, "kohde_ei_loydy"),
])
def test_kohde_hylataan_eika_kytkimeen_kosketa(monkeypatch, kw, syy):
    h, kytkin, _ = _ymparisto(monkeypatch, **kw)
    ok, r = asyncio.run(h.suorita("shelly_suora_luo", _pyynto()))
    assert not ok and r["syy"] == syy and kytkin.muutokset == 0


def test_gen1_kytkin_ei_tuettu_ja_virhe_ei_vuoda_osoitetta(monkeypatch, caplog):
    h, _, _ = _ymparisto(monkeypatch)
    h.hass = _hass(N(unique_id=KYTKIN, data={"host": IP, "gen": 1}, runtime_data=N(rpc=None, block=N(device=object()))))
    ok, r = asyncio.run(h.suorita("shelly_suora_luo", _pyynto()))
    assert not ok and r["syy"] == "ei_tuettu"
    h, kytkin, _ = _ymparisto(monkeypatch)
    kytkin.katkea = 1
    with caplog.at_level(logging.DEBUG):
        ok, r = asyncio.run(h.suorita("shelly_suora_luo", _pyynto()))
    assert not ok and r == {"syy": "ei_yhteytta"} and "192.168" not in caplog.text


def test_toiminnot_sallittujen_listalla():
    for t in ("shelly_suora_luo", "shelly_suora_tila_aseta", "shelly_suora_muu_tila", "shelly_suora_poista"):
        assert t in const.HALLINTA_TOIMINNOT and hasattr(hallinta.Hallinta, "_" + t)


# ── Osoitteen vaihtuminen ────────────────────────────────────────────────────────────────────────────

def _vahti(monkeypatch, kytkin, valo_host, vastaa=VALO, muut=()):
    vahti = V.IpVahti.__new__(V.IpVahti)
    valo = _entry(VALO, valo_host, Rpc(config={"switch:0": {}}))
    vahti.hass = _hass(_entry(KYTKIN, "192.168.7.40", kytkin), valo, *muut)
    vahti.kirjaukset, vahti.loki, vahti.odottaa, vahti._ei_kaynnissa, vahti._haku, vahti._mykka = {VALO: {"host": IP, "mac": VALO}}, [], {}, {}, {}, {}
    tallennetut = []

    async def tallenna():
        tallennetut.append(dict(vahti.odottaa))

    async def info(host, *a):
        return vastaa

    async def aja(f, *a):
        return {}

    async def mykka(*a):
        return False

    vahti.tallenna, vahti._mykka_kasittely, vahti.hass.async_add_executor_job = tallenna, mykka, aja
    monkeypatch.setitem(__import__("sys").modules, "klevra.laitehaku", LH)
    monkeypatch.setattr(LH, "shelly_info", info)
    return vahti, valo, tallennetut


def _liitetty():
    rpc = Rpc(hookit=[POIS_OMA])
    idt = _aja(SS.luo(rpc, _p(), IP))["toiminto_idt"]
    _aja(SS.tila_aseta(rpc, idt, True))
    return rpc


def test_osoite_vaihtuu_klevran_url_paivittyy_oma_sailyy(monkeypatch, caplog):
    rpc = _liitetty()
    vahti, _, tallennetut = _vahti(monkeypatch, rpc, UUSI)
    with caplog.at_level(logging.DEBUG):
        _aja(vahti.tarkista())
    assert rpc.hookit[-1]["urls"] == [f"http://{UUSI}/rpc/Switch.Toggle?id=0"] and rpc.hookit[-1]["enable"] is True
    assert rpc.hookit[0] == POIS_OMA and vahti.odottaa == {} and tallennetut and "192.168" not in caplog.text


def test_tavoittamaton_kytkin_jaa_odottamaan_ja_paivittyy_myohemmin(monkeypatch):
    rpc = _liitetty()
    rpc.initialized = False
    vahti, _, _ = _vahti(monkeypatch, rpc, UUSI)
    _aja(vahti.tarkista())
    assert VALO in vahti.odottaa and UUSI not in rpc.hookit[-1]["urls"][0]
    rpc.initialized = True
    _aja(vahti.tarkista())
    assert UUSI in rpc.hookit[-1]["urls"][0] and vahti.odottaa == {}


def test_vaara_laite_uudessa_osoitteessa_ei_saa_urlia(monkeypatch):
    rpc = _liitetty()
    vahti, _, _ = _vahti(monkeypatch, rpc, UUSI, vastaa="bbbbbbbbbbbb")
    _aja(vahti.tarkista())
    assert IP in rpc.hookit[-1]["urls"][0] and VALO in vahti.odottaa
    vahti.odottaa[VALO] -= V.ODOTUS_MAX_S + 1
    _aja(vahti.tarkista())
    assert vahti.odottaa == {}


def test_ei_vaihdosta_ei_kutsuja(monkeypatch):
    rpc = _liitetty()
    vahti, _, _ = _vahti(monkeypatch, rpc, IP)
    ennen = rpc.muutokset
    _aja(vahti.tarkista())
    assert rpc.muutokset == ennen and vahti.odottaa == {}


@pytest.mark.parametrize("monesko,onnistuu", [(2, False), (3, True)])
def test_vanhan_reitin_sulku_ja_poisto_eivat_havita_mitaan(monesko, onnistuu):
    vanha = {"id": 2, "cid": 0, "enable": True, "event": "input.toggle_on", "name": f"klv {VALO} 0s on", "urls": ["x"]}
    rpc = Rpc(hookit=[OMA, vanha])
    rpc.katkea = monesko   # 1 = Create, 2 = vanhan sulku, 3 = vanhan poisto
    if onnistuu:
        assert _aja(SS.luo(rpc, _p(), IP))["tulos"] == "luotu"
        assert [h["enable"] for h in _klevran(rpc)] == [False, False]   # vanha jäi pois päältä, ei toista reittiä
    else:
        with pytest.raises(RuntimeError):
            _aja(SS.luo(rpc, _p(), IP))
        assert rpc.hookit == [OMA, vanha]


def test_osoitepaivitys_koskee_vain_vaihtuneen_kohteen_toimintoja():
    toinen = {"id": 2, "cid": 3, "enable": True, "event": "input.button_push", "name": "klv bbbbbbbbbbbb 0s toggle", "urls": [f"http://{IP}/rpc/Switch.Toggle?id=0"]}
    rpc = Rpc(hookit=[OMA, toinen])
    assert _aja(SS.paivita_osoite(rpc, VALO, UUSI)) == 0 and rpc.hookit == [OMA, toinen]


def test_jo_olemassa_kertoo_onko_paalla():
    rpc = Rpc()
    idt = _aja(SS.luo(rpc, _p(tulo=3), IP))["toiminto_idt"]
    assert _aja(SS.luo(rpc, _p(tulo=3), IP))["paalla"] is False
    _aja(SS.tila_aseta(rpc, idt, True))
    r = _aja(SS.luo(rpc, _p(tulo=3), IP))
    assert (r["tulos"], r["paalla"]) == ("jo_olemassa", True)
    rpc.hookit[1]["enable"] = False   # vain toinen keinukytkimen suunnista päällä ei ole «päällä»
    assert _aja(SS.luo(rpc, _p(tulo=3), IP))["paalla"] is False


def _kahdella():
    rpc = Rpc(hookit=[OMA])
    return rpc, _aja(SS.luo(rpc, _p(), IP))["toiminto_idt"]


RIVI = {1: "input.button_push"}


def test_kaksoisohjaus_hylataan_kunnes_oma_on_pois_ja_palautus_tuo_takaisin():
    rpc, idt = _kahdella()
    with pytest.raises(SS.Virhe, match="kaksoisohjaus") as e:
        _aja(SS.tila_aseta(rpc, idt, True))
    assert e.value.tiedot == {"toiminnot": [{"id": 1, "tapahtuma": "input.button_push", "klevran": False, "nimi": "Oma sääntö"}]} and rpc.hookit[-1]["enable"] is False
    assert _aja(SS.muu_tila(rpc, 0, RIVI, False)) == {"tulos": "pois"}
    assert rpc.hookit[0] == {**OMA, "enable": False}   # vain enable muuttui
    assert _aja(SS.tila_aseta(rpc, idt, True)) == {"tulos": "paalla"}
    _aja(SS.tila_aseta(rpc, idt, False))
    assert _aja(SS.muu_tila(rpc, 0, RIVI, True)) == {"tulos": "paalla"} and rpc.hookit[0] == OMA


def test_toinen_tulo_tai_tapahtuma_ei_esta():
    rpc = Rpc(hookit=[{**OMA, "cid": 3}, {**OMA, "id": 2, "event": "input.button_longpush"}, {**OMA, "id": 3, "enable": False}])
    idt = _aja(SS.luo(rpc, _p(), IP))["toiminto_idt"]
    assert _aja(SS.tila_aseta(rpc, idt, True)) == {"tulos": "paalla"}


@pytest.mark.parametrize("tulo,rivit,syy", [(1, RIVI, "toiminto_ei_tasmaa"), (0, {1: "input.toggle_on"}, "toiminto_ei_tasmaa"),
                                           (0, {99: "input.button_push"}, "toiminto_ei_tasmaa"),
                                           (0, {**RIVI, 11: "input.button_push"}, "ei_kayttajan")])
def test_muu_tila_hylkaa_ennen_muutoksia(tulo, rivit, syy):
    rpc, _ = _kahdella()
    rpc.muutokset = 0
    with pytest.raises(SS.Virhe, match=syy):
        _aja(SS.muu_tila(rpc, tulo, rivit, False))
    assert rpc.muutokset == 0


@pytest.mark.parametrize("jalkeen", [False, True])
def test_muu_tila_keskeytys_palauttaa(jalkeen):
    rpc = Rpc(hookit=[{**OMA, "event": "input.toggle_on"}, {**OMA, "id": 2, "event": "input.toggle_off"}])
    ennen = copy.deepcopy(rpc.hookit)
    rpc.katkea, rpc.jalkeen = 2, jalkeen
    with pytest.raises(RuntimeError):
        _aja(SS.muu_tila(rpc, 0, {1: "input.toggle_on", 2: "input.toggle_off"}, False))
    assert rpc.hookit == ennen


def test_muu_tila_komentona_ja_hylkayksen_tiedot(monkeypatch):
    h, kytkin, _ = _ymparisto(monkeypatch, kytkin=Rpc(hookit=[OMA]))
    idt = asyncio.run(h.suorita("shelly_suora_luo", _pyynto()))[1]["toiminto_idt"]
    ok, r = asyncio.run(h.suorita("shelly_suora_tila_aseta", {"mac": KYTKIN, "toiminto_idt": idt, "paalle": True}))
    assert not ok and r["syy"] == "kaksoisohjaus" and r["toiminnot"][0]["id"] == 1
    pyynto = {"mac": KYTKIN, "tulo": 0, "toiminnot": [{"id": 1, "tapahtuma": "input.button_push"}], "paalle": False}
    assert asyncio.run(h.suorita("shelly_suora_muu_tila", pyynto)) == (True, {"tulos": "pois"})


def test_jo_paalla_olevan_kytkeminen_uudelleen_onnistuu():
    rpc = Rpc()
    idt = _aja(SS.luo(rpc, _p(), IP))["toiminto_idt"]
    for _ in range(2):
        assert _aja(SS.tila_aseta(rpc, idt, True)) == {"tulos": "paalla"}


def test_palautus_hylataan_kun_klevran_toiminto_on_paalla():
    rpc, idt = _kahdella()
    _aja(SS.muu_tila(rpc, 0, RIVI, False))
    _aja(SS.tila_aseta(rpc, idt, True))
    rpc.muutokset = 0
    with pytest.raises(SS.Virhe, match="kaksoisohjaus") as e:
        _aja(SS.muu_tila(rpc, 0, RIVI, True))
    assert e.value.tiedot == {"toiminnot": [{"id": idt[0], "tapahtuma": "input.button_push", "klevran": True, "nimi": f"klv {VALO} 0s toggle"}]} and rpc.muutokset == 0
    assert _aja(SS.muu_tila(rpc, 0, RIVI, False)) == {"tulos": "pois"}   # pois saa aina
    _aja(SS.tila_aseta(rpc, idt, False))
    assert _aja(SS.muu_tila(rpc, 0, RIVI, True)) == {"tulos": "paalla"}


@pytest.mark.parametrize("tapahtuma", ["input.button_down", "input.button_up"])
def test_painalluksen_perhe_estaa_ja_oman_saa_pois(tapahtuma):
    rpc = Rpc(hookit=[{**OMA, "event": tapahtuma}])
    idt = _aja(SS.luo(rpc, _p(), IP))["toiminto_idt"]
    with pytest.raises(SS.Virhe, match="kaksoisohjaus") as e:
        _aja(SS.tila_aseta(rpc, idt, True))
    assert e.value.tiedot["toiminnot"] == [{"id": 1, "tapahtuma": tapahtuma, "klevran": False, "nimi": "Oma sääntö"}]
    pyynto = SS.pyynto_muu({"mac": KYTKIN, "tulo": 0, "toiminnot": [{"id": 1, "tapahtuma": tapahtuma}], "paalle": False})
    _aja(SS.muu_tila(rpc, pyynto[1], pyynto[2], False))
    assert _aja(SS.tila_aseta(rpc, idt, True)) == {"tulos": "paalla"}
    with pytest.raises(SS.Virhe, match="kaksoisohjaus"):
        _aja(SS.muu_tila(rpc, 0, {1: tapahtuma}, True))


def test_double_long_triple_eivat_esta():
    rpc = Rpc(hookit=[{**OMA, "id": i, "event": f"input.button_{t}"} for i, t in enumerate(("doublepush", "longpush", "triplepush"), 1)])
    idt = _aja(SS.luo(rpc, _p(), IP))["toiminto_idt"]
    assert _aja(SS.tila_aseta(rpc, idt, True)) == {"tulos": "paalla"}


@pytest.mark.parametrize("oma,klevran", [("input.toggle_on", "input.toggle_off"), ("input.toggle_off", "input.toggle_on")])
def test_keinukytkimen_on_ja_off_ovat_pari(oma, klevran):
    rpc = Rpc(hookit=[{**OMA, "cid": 3, "event": oma}, {"id": 2, "cid": 3, "enable": False, "event": klevran, "name": f"klv {VALO} 0s toggle", "urls": ["x"]}])
    with pytest.raises(SS.Virhe, match="kaksoisohjaus"):
        _aja(SS.tila_aseta(rpc, [2], True))
    _aja(SS.muu_tila(rpc, 3, {1: oma}, False))
    _aja(SS.tila_aseta(rpc, [2], True))
    with pytest.raises(SS.Virhe, match="kaksoisohjaus"):
        _aja(SS.muu_tila(rpc, 3, {1: oma}, True))


def test_kayttajan_omat_keskenaan_eivat_esta_palautusta():
    rpc = Rpc(hookit=[{**OMA, "enable": False}, {**OMA, "id": 2, "event": "input.button_down"}])
    assert _aja(SS.muu_tila(rpc, 0, RIVI, True)) == {"tulos": "paalla"}


def test_nimi_naytetaan_ilman_urlia():
    assert SS.naytettava_nimi("  Keittiön valo ") == "Keittiön valo" and SS.naytettava_nimi("x" * 99) == "x" * 64
    for tyhja in (None, "", "  ", 5, "http://192.168.1.5/rpc/x"):
        assert SS.naytettava_nimi(tyhja) is None
    k = SA.rpc_kooste("Kytkin", "i4", 3, KYTKIN, IP, {}, {"hooks": [OMA, {**OMA, "id": 2, "name": None}]})
    assert [t["nimi"] for t in k["toiminnot"]] == ["Oma sääntö", None]


# ── Tulon käänteisyys (Input invert, Niko 29.12.2026) ────────────────────────────────────────────────

class TuloRpc:
    def __init__(self, invert=True, tyyppi="button", katkea=None, ei_ota=False, tuore=None):
        self.config, self.initialized = {"input:0": {"type": tyyppi}, "input:1": {"type": "button"}}, True
        self.arvo, self.kirjoitukset, self.katkea, self.ei_ota, self.tuore, self.luvut = invert, [], katkea, ei_ota, tuore or tyyppi, 0

    async def call_rpc(self, metodi, runko=None):
        if metodi == "Input.GetConfig":
            self.luvut += 1
            if (self.katkea == "luku" and self.luvut == 2) or (self.katkea == "kaikki" and self.kirjoitukset):
                raise ConnectionError("192.168.7.40")
            return {"id": runko["id"], "type": self.tuore, **({"invert": self.arvo} if self.arvo is not None else {})}
        assert metodi == "Input.SetConfig"
        self.kirjoitukset.append(runko)
        if self.katkea == "palautus" and len(self.kirjoitukset) == 2:
            raise ConnectionError("192.168.7.40")
        if not self.ei_ota:
            self.arvo = runko["config"]["invert"]
        if self.katkea == "palautus" or (self.katkea == "vastaus" and len(self.kirjoitukset) == 1):
            raise ConnectionError("192.168.7.40")
        return {"restart_required": False}


def _kaanna(monkeypatch, rpc, **x):
    h, _, _ = _ymparisto(monkeypatch, kytkin=rpc)
    return asyncio.run(h.suorita("shelly_tulo_kaanteinen", {"mac": KYTKIN, "tulo": 0, "kaanteinen": False, "ennen": True, **x}))


def test_kaanteisyys_pois_vain_se_kentta(monkeypatch):
    rpc = TuloRpc()
    assert _kaanna(monkeypatch, rpc) == (True, {"tulos": "muutettu", "kaanteinen": False})
    assert rpc.kirjoitukset == [{"id": 0, "config": {"invert": False}}]
    assert _kaanna(monkeypatch, rpc) == (True, {"tulos": "jo_oikein", "kaanteinen": False}) and len(rpc.kirjoitukset) == 1
    assert _kaanna(monkeypatch, rpc, kaanteinen=True, ennen=False)[1]["kaanteinen"] is True   # peruutus


def test_kaanteisyys_hylkaa_kirjoittamatta(monkeypatch):
    for rpc, x, syy in ((TuloRpc(), {"ennen": None}, "tiedot_puutteelliset"), (TuloRpc(), {"kaanteinen": "false"}, "tiedot_puutteelliset"), (TuloRpc(), {"tulo": 7}, "tuloa_ei_ole"),
                        (TuloRpc(invert=False), {"kaanteinen": True}, "tiedot_puutteelliset"), (TuloRpc(tyyppi="switch"), {}, "vain_painonappi"), (TuloRpc(tuore="switch"), {}, "vain_painonappi"), (TuloRpc(invert=None), {}, "ei_tuettu"), (TuloRpc(tyyppi="analog"), {}, "tapahtuma_ei_tuettu")):
        ok, r = _kaanna(monkeypatch, rpc, **x)
        assert not ok and r["syy"] == syy and rpc.kirjoitukset == [], (syy, r)


def test_kaanteisyys_palautuu_virheessa(monkeypatch, caplog):
    for rpc, syy in ((TuloRpc(ei_ota=True), "vahvistus_epaonnistui"), (TuloRpc(katkea="luku"), "ei_yhteytta"), (TuloRpc(katkea="vastaus"), "ei_yhteytta")):
        with caplog.at_level(logging.DEBUG):
            ok, r = _kaanna(monkeypatch, rpc)
        assert not ok and r == {"syy": syy} and rpc.arvo is True and rpc.kirjoitukset[-1] == {"id": 0, "config": {"invert": True}}
    assert "192.168" not in caplog.text


def test_kaanteisyys_kertoo_jos_palautusta_ei_vahvistettu(monkeypatch, caplog):
    for katkea in ("kaikki", "palautus"):
        with caplog.at_level(logging.DEBUG):
            ok, r = _kaanna(monkeypatch, TuloRpc(katkea=katkea))
        assert not ok and r == {"syy": "palautus_epaonnistui", "tila": "epaselva"}, (katkea, r)
    assert "192.168" not in caplog.text


def test_kaanteisyys_sallittujen_listalla():
    assert "shelly_tulo_kaanteinen" in const.HALLINTA_TOIMINNOT
