"""🌡 Talon laitteiden asetus (`talo_asetus`, 1.186.0): rajat, käyttäjän näkemä arvo, palohälytys, kiintiö, takaisinluku ja suodattimen tarkistus.
Laitteet ovat keksittyjä. Aito vallox-integraatio: tests_ha/test_taloasetus_ha.py."""
import asyncio
import json
import sys
import types
from datetime import date
from pathlib import Path
from types import SimpleNamespace as N

import pytest

from test_silta import _lataa, hallinta

const = _lataa("const")
T = _lataa("taloasetus")
H = _lataa("taloasetus_ha")
TANAAN = date(2026, 12, 31)
KOTI, VESI, SUOD = "number.iv_koti", "water_heater.vesi_0", "date.iv_suodatin"


# ── Puhtaat säännöt ──

def _hylkaa(koodi, **t):
    with pytest.raises(T.TaloAsetusVirhe) as e:
        T.tarkista(t, TANAAN)
    assert str(e.value) == koodi, t


@pytest.mark.parametrize("kohde", ["iv_tuloilma_koti", "iv_tuloilma_poissa", "iv_tuloilma_tehostus"])
def test_tuloilman_rajat(kohde):
    for a in (15, 20):
        assert T.tarkista({"kohde": kohde, "arvo": a, "nyt": 23.0}, TANAAN) == (kohde, a, 23, False)
    for a in (14, 21, 23):
        _hylkaa("arvo_ei_kelpaa", kohde=kohde, arvo=a, nyt=18)
    for a in (10, 25):
        assert T.tarkista({"kohde": kohde, "arvo": a, "nyt": 18, "palautus": True}, TANAAN).arvo == a
    for a in (9, 26):
        _hylkaa("arvo_ei_kelpaa", kohde=kohde, arvo=a, nyt=18, palautus=True)


def test_kayttovesi_ei_koskaan_alle_55():
    for palautus in (None, False, True):
        for a in (55, 60):
            assert T.tarkista({"kohde": "lp_kayttovesi", "arvo": a, "nyt": 58, "palautus": palautus}, TANAAN).arvo == a
        for a in (54, 50, 10, 61, 0, -55):
            _hylkaa("arvo_ei_kelpaa", kohde="lp_kayttovesi", arvo=a, nyt=58, palautus=palautus)


def test_kelvottomat_pyynnot():
    for a in (None, "18", 18.5, 18.0, True, [18], float("nan")):
        _hylkaa("arvo_ei_kelpaa", kohde="iv_tuloilma_koti", arvo=a, nyt=23)
    for n in (None, "23", True, float("nan"), float("inf")):
        _hylkaa("arvo_ei_kelpaa", kohde="iv_tuloilma_koti", arvo=18, nyt=n)
    for p in (1, 0, "true"):
        _hylkaa("arvo_ei_kelpaa", kohde="iv_tuloilma_koti", arvo=24, nyt=23, palautus=p)
    for k in (None, "", "iv_nopeus", "lp_vastus", ["lp_kayttovesi"], 5):
        _hylkaa("kohde_ei_kelpaa", kohde=k, arvo=55, nyt=58)
    with pytest.raises(T.TaloAsetusVirhe):
        T.tarkista(None, TANAAN)


def test_suodattimen_paiva():
    ok = lambda a, **k: T.tarkista({"kohde": T.SUODATIN, "arvo": a, **k}, TANAAN).arvo
    assert ok("2026-12-31") == "2026-12-31" and ok("2026-12-01") == "2026-12-01" and ok("2026-12-31", nyt="2026-08-01") == "2026-12-31"
    for a in ("2027-01-01", "2026-11-30", "2026-12-32", "20261231", "31.12.2026", "2026-12-31T00:00", None, 20261231):
        _hylkaa("arvo_ei_kelpaa", kohde=T.SUODATIN, arvo=a)
    _hylkaa("arvo_ei_kelpaa", kohde=T.SUODATIN, arvo="2026-12-31", nyt="eilen")


def test_kiintio_24_h():
    p, k = T.Pyynto("iv_tuloilma_koti", 18, 23, False), T.Kiintio()
    for i in range(4):
        k.varaa(p, 1000 + i)
    with pytest.raises(T.TaloAsetusVirhe, match="raja_taynna"):
        k.varaa(p, 2000)
    k.varaa(p._replace(kohde="lp_kayttovesi"), 2000)                          # oma kiintiö kohdetta kohden
    k.varaa(p._replace(palautus=True), 2000)
    for _ in range(9):
        k.varaa(p._replace(kohde=T.SUODATIN, arvo="2026-12-31"), 2000)
    assert len(k.ajat["iv_tuloilma_koti"]) == 4 and T.SUODATIN not in k.ajat
    k = T.Kiintio(json.loads(json.dumps(k.ajat)))                              # levyn kautta
    with pytest.raises(T.TaloAsetusVirhe, match="raja_taynna"):
        k.varaa(p, 2000)
    k.varaa(p, 1000 + T.JAKSO_S)                                               # vanhin poistui ikkunasta
    k = T.Kiintio({"iv_tuloilma_koti": [10**10] * 9, "muu": [1], "lp_kayttovesi": "x"})
    k.varaa(p, 2000)                                                           # väärässä ollut kello ei estä pysyvästi
    assert set(k.ajat) == {"iv_tuloilma_koti"}


# ── Home Assistant -kerros tyngillä ──

class Koti:
    """Keksitty koti: `kone` = arvot laitteella, tilat päivittyvät vasta päivityspyynnöstä (kuten integraation haku)."""

    def __init__(self):
        self.kone = {KOTI: 23, SUOD: "2026-08-01", VESI: 60}
        self.tilat = {e: N(state=str(a) if e != VESI else "on", attributes={"temperature": a} if e == VESI else {}) for e, a in self.kone.items()}
        self.kirjoitukset, self.kutsut, self.levy, self.ajastimet, self.data = [], [], [None], [], {}
        self.hylkaa, self.virhe, self.kello = 0, None, 1_800_000_000.0         # hylkaa = montako kirjoitusta kone unohtaa heti
        self.pilvi = None                                                      # (haettu kellonaikana, arvo)
        self.hass = N(data=self.data, states=N(get=self.tilat.get), services=N(async_call=self.kutsu))

    async def kutsu(self, domain, palvelu, d, blocking=False):
        self.kutsut.append(f"{domain}.{palvelu}")
        if palvelu == "update_entity":
            for e in d["entity_id"]:
                if self.tilat[e].state != "unavailable":
                    self.tilat[e].state = str(self.kone[e])
            return
        assert blocking is True
        if self.virhe:
            raise self.virhe
        eid = d["entity_id"]
        arvo = next(v for k, v in d.items() if k != "entity_id")
        self.kirjoitukset.append((f"{domain}.{palvelu}", eid, arvo))
        if eid == VESI:
            self.tilat[VESI].attributes["temperature"] = arvo                  # ViCare näyttää pyydetyn arvon heti
        if self.hylkaa:
            self.hylkaa -= 1
        else:
            self.kone[eid] = arvo


def _r(eid, platform="vallox", avain=None, laite="l1", pois=None):
    return N(entity_id=eid, platform=platform, translation_key=avain, device_id=laite, disabled_by=pois)


RIVIT = [_r(KOTI, avain="supply_air_target_home"), _r("number.iv_poissa", avain="supply_air_target_away"), _r(SUOD, avain="filter_change_date"),
         _r(VESI, "vicare", "domestic_hot_water", "p1"), _r("water_heater.vesi_1", "vicare", "domestic_hot_water", "p1"),
         _r("number.vesi", "vicare", "dhw_temperature", "p1"), _r("number.muu", "mqtt", "supply_air_target_home", "x")]


@pytest.fixture
def koti(monkeypatch):
    k = Koti()
    k.rivit = list(RIVIT)

    class Store:
        def __init__(self, *_a, **_k):
            pass

        async def async_load(self):
            return json.loads(k.levy[0]) if k.levy[0] else None

        async def async_save(self, d):
            k.levy[0] = json.dumps(d)

    def moduuli(nimi, **kw):
        m = types.ModuleType(nimi)
        m.__dict__.update(kw)
        monkeypatch.setitem(sys.modules, nimi, m)
        return m

    def myohemmin(_h, viive, kutsu):
        rivi = [viive, kutsu]
        k.ajastimet.append(rivi)
        return lambda: k.ajastimet.remove(rivi) if rivi in k.ajastimet else None

    er = moduuli("homeassistant.helpers.entity_registry", async_get=lambda _h: N(entities={r.entity_id: r for r in k.rivit}))
    moduuli("homeassistant")
    moduuli("homeassistant.helpers", entity_registry=er)
    moduuli("homeassistant.helpers.storage", Store=Store)
    moduuli("homeassistant.helpers.event", async_call_later=myohemmin)
    dt = moduuli("homeassistant.util.dt", now=lambda: N(date=lambda: TANAAN))
    moduuli("homeassistant.util", dt=dt)
    lp = _lataa("lampopumpputiedot_ha")
    monkeypatch.setattr(lp, "hae", lambda _h: {"pumput": [] if k.pilvi is None else [{"ika_s": int(k.kello - k.pilvi[0]), "asetukset": {"kayttovesi_tavoite_c": k.pilvi[1]}}]})
    monkeypatch.setattr(sys.modules["klevra"], "lampopumpputiedot_ha", lp, raising=False)

    async def nuku(s):
        k.kello += s

    monkeypatch.setattr(H, "time", N(time=lambda: k.kello, monotonic=lambda: k.kello))
    monkeypatch.setattr(H, "asyncio", N(sleep=nuku, wait_for=asyncio.wait_for, Lock=asyncio.Lock))
    for nimi, m in (("taloasetus", T), ("taloasetus_ha", H)):
        monkeypatch.setitem(sys.modules, f"klevra.{nimi}", m)
        monkeypatch.setattr(sys.modules["klevra"], nimi, m, raising=False)
    k.h = hallinta.Hallinta(k.hass)
    k.aja = lambda **t: asyncio.run(k.h.suorita("talo_asetus", t))
    return k


def _ok(v):
    assert v[0] is True, v
    return v[1]["talo_asetus"]


def test_tuloilma_kirjoitetaan_ja_luetaan_takaisin(koti):
    r = _ok(koti.aja(kohde="iv_tuloilma_koti", arvo=18, nyt=23))
    assert r == {"kohde": "iv_tuloilma_koti", "ennen": 23, "nyt": 18, "vahvistettu": True, "muuttui": True}
    assert koti.kirjoitukset == [("number.set_value", KOTI, 18)] and "homeassistant.update_entity" in koti.kutsut


def test_takaisinluku_kertoo_jos_kone_ei_ottanut_arvoa(koti):
    koti.hylkaa = 1
    alku = koti.kello
    r = _ok(koti.aja(kohde="iv_tuloilma_koti", arvo=18, nyt=23))
    assert r["vahvistettu"] is False and r["nyt"] == 23 and r["muuttui"] is True
    assert 25 <= koti.kello - alku <= 27 and len(koti.kirjoitukset) == 1        # tuloilmaa ei kirjoiteta uudelleen


def test_nyt_vertailu_ja_sama_arvo(koti):
    assert koti.aja(kohde="iv_tuloilma_koti", arvo=18, nyt=22) == (False, {"syy": "arvo_muuttunut", "nyt": 23})
    assert _ok(koti.aja(kohde="iv_tuloilma_koti", arvo=23, nyt=23, palautus=True)) == {"kohde": "iv_tuloilma_koti", "ennen": 23, "nyt": 23, "vahvistettu": True, "muuttui": False}
    assert koti.aja(kohde=T.SUODATIN, arvo="2026-12-31", nyt="2026-07-01") == (False, {"syy": "arvo_muuttunut", "nyt": "2026-08-01"})
    assert koti.kirjoitukset == [] and koti.levy[0] is None and koti.ajastimet == []


def test_fahrenheit_koti_hylataan_koska_55_f_olisi_alle_13_astetta(koti):
    koti.hass.config = N(units=N(temperature_unit="°F"))
    for t in ({"kohde": "lp_kayttovesi", "arvo": 55, "nyt": 60}, {"kohde": "iv_tuloilma_koti", "arvo": 18, "nyt": 23}):
        assert koti.aja(**t) == (False, {"syy": "yksikko_ei_tuettu"})
    koti.hass.config = N(units=N(temperature_unit="°C"))
    koti.tilat[KOTI].attributes["unit_of_measurement"] = "°F"               # vain tämän anturin yksikkö vaihdettu
    assert koti.aja(kohde="iv_tuloilma_koti", arvo=18, nyt=23) == (False, {"syy": "yksikko_ei_tuettu"}) and koti.kirjoitukset == []


def test_palohalytys_estaa(koti):
    for d in ({"klevra_paloturva": N(p=N(aktiivinen=True))}, {"klevra_puhaltimet": N(palotauko=True)}):
        koti.data.update(d)
        for t in ({"kohde": "iv_tuloilma_koti", "arvo": 18, "nyt": 23}, {"kohde": T.SUODATIN, "arvo": "2026-12-31"}, {"kohde": "lp_kayttovesi", "arvo": 55, "nyt": 60},
                  {"kohde": "iv_tuloilma_koti", "arvo": 24, "nyt": 23, "palautus": True}):
            assert koti.aja(**t) == (False, {"syy": "palohalytys"})
        for a in d:
            koti.data.pop(a)
    assert koti.kirjoitukset == []


def test_laitteen_tunnistus(koti):
    pyynto = {"kohde": "iv_tuloilma_koti", "arvo": 18, "nyt": 23}
    koti.rivit = [r for r in RIVIT if r.entity_id != KOTI]                      # mqtt:n samanniminen ja saman koneen muu profiili eivät kelpaa
    assert koti.aja(**pyynto)[1]["syy"] == "laitetta_ei_loydy"
    koti.rivit.append(_r(KOTI, avain="supply_air_target_home", pois="user"))
    assert koti.aja(**pyynto)[1]["syy"] == "laitetta_ei_loydy"
    koti.rivit = [*RIVIT, _r("number.toinen", avain="supply_air_target_home", laite="l2")]
    assert koti.aja(**pyynto)[1]["syy"] == "useita_laitteita"
    koti.rivit = list(RIVIT)
    for tila in ("unavailable", "unknown"):
        koti.tilat[KOTI].state = tila
        assert koti.aja(**pyynto)[1]["syy"] == "laite_ei_vastaa"
    koti.tilat.pop(KOTI)
    assert koti.aja(**pyynto)[1]["syy"] == "laite_ei_vastaa" and koti.kirjoitukset == []


def test_kayttovesi_vahvistuu_vain_pilven_tuoreesta_vastauksesta(koti):
    koti.pilvi = (koti.kello - 30, 55)                                           # vanha vastaus ei todista mitään
    r = _ok(koti.aja(kohde="lp_kayttovesi", arvo=55, nyt=60))
    assert r == {"kohde": "lp_kayttovesi", "ennen": 60, "nyt": 55, "vahvistettu": False, "muuttui": True}
    assert koti.kirjoitukset == [("water_heater.set_temperature", VESI, 55)] and "homeassistant.update_entity" not in koti.kutsut   # ei omaa pilvikutsua
    koti.pilvi = (koti.kello + 3, 58)
    assert _ok(koti.aja(kohde="lp_kayttovesi", arvo=57, nyt=55))["vahvistettu"] is False
    koti.pilvi = (koti.kello + 3, 56)
    assert _ok(koti.aja(kohde="lp_kayttovesi", arvo=56, nyt=57))["vahvistettu"] is True
    koti.kirjoitukset.clear()
    assert koti.aja(kohde="lp_kayttovesi", arvo=54, nyt=56, palautus=True)[1]["syy"] == "arvo_ei_kelpaa" and koti.kirjoitukset == []


def test_kiintio_sailyy_uudelleenkaynnistyksen_yli(koti):
    for a, n in ((18, 23), (19, 18), (18, 19), (17, 18)):
        _ok(koti.aja(kohde="iv_tuloilma_koti", arvo=a, nyt=n))
    koti.data.clear()                                                            # Home Assistant käynnistyi uudelleen
    assert koti.aja(kohde="iv_tuloilma_koti", arvo=18, nyt=17)[1]["syy"] == "raja_taynna" and len(koti.kirjoitukset) == 4
    assert _ok(koti.aja(kohde="iv_tuloilma_koti", arvo=23, nyt=17, palautus=True))["vahvistettu"] is True
    koti.kello += T.JAKSO_S
    assert _ok(koti.aja(kohde="iv_tuloilma_koti", arvo=18, nyt=23))["muuttui"] is True


def test_integraation_virhe_ei_vuoda_osoitetta(koti, caplog):
    koti.virhe = RuntimeError("ws://192.0.2.7 ei vastaa")
    assert koti.aja(kohde="iv_tuloilma_koti", arvo=18, nyt=23) == (False, {"syy": "laite_ei_vastaa"})
    assert koti.aja(kohde=T.SUODATIN, arvo="2026-12-31") == (False, {"syy": "laite_ei_vastaa"})
    assert "192.0.2.7" not in caplog.text and KOTI not in caplog.text
    assert koti.ajastimet == [] and json.loads(koti.levy[0])["suodatin"] is None  # virhe kerrottiin: päivää ei kirjoiteta myöhemmin itsestään


def test_vain_omistaja_ja_luettelot(koti):
    koti.h.jaettu = lambda _e: True
    assert koti.aja(kohde="iv_tuloilma_koti", arvo=18, nyt=23) == (False, {"syy": "vain_omistaja"}) and koti.kirjoitukset == []
    R = _lataa("rinnakkain")
    assert "talo_asetus" in const.HALLINTA_TOIMINNOT and R.Tehtavajako.kaista({"toiminto": "talo_asetus"}) == "talo" and const.HALLINTA_VERSIO == 138
    asyncio.run(R.Tehtavajako(None, None, lambda c: c.close() or asyncio.ensure_future(asyncio.sleep(0))).jaa([{"toiminto": "talo_asetus"}]))   # kaistalla on jono
    Y = _lataa("yksimerkinta")
    assert H.AVAIN in Y.HALLINNAT and H.AVAIN in Y.EI_TALLENNETA


# ── Suodattimen päivä ──

def _tarkistus(koti):
    ((viive, kutsu),) = koti.ajastimet
    koti.ajastimet.clear()
    koti.kello += viive
    asyncio.run(kutsu(None))
    return viive


def _suodatin(koti):
    return [a for _p, e, a in koti.kirjoitukset if e == SUOD]


def test_suodatin_kirjoitetaan_kerran_uudelleen_jos_paiva_on_vanha(koti):
    koti.hylkaa = 1
    assert _ok(koti.aja(kohde=T.SUODATIN, arvo="2026-12-31"))["vahvistettu"] is True and len(_suodatin(koti)) == 2
    koti.kone[SUOD], koti.tilat[SUOD].state, koti.hylkaa = "2026-08-01", "2026-08-01", 9
    r = _ok(koti.aja(kohde=T.SUODATIN, arvo="2026-12-31"))
    assert r["vahvistettu"] is False and r["nyt"] == "2026-08-01" and len(_suodatin(koti)) == 4   # ei kolmatta yritystä


def test_vanha_paiva_palaa_sahkokatkon_jalkeen(koti):
    _ok(koti.aja(kohde=T.SUODATIN, arvo="2026-12-31"))
    koti.kone[SUOD] = "2026-08-01"                                               # kone unohti päivän; Home Assistant näyttää vielä uutta
    assert 590 <= _tarkistus(koti) <= 600
    assert _suodatin(koti) == ["2026-12-31"] * 2 and koti.kone[SUOD] == "2026-12-31"
    assert koti.ajastimet == [] and json.loads(koti.levy[0])["suodatin"] is None  # vain kerran


@pytest.mark.parametrize("paiva", ["2026-12-31", "2026-12-20"])
def test_tarkistus_ei_koske_oikeaan_eika_kayttajan_omaan_paivaan(koti, paiva):
    _ok(koti.aja(kohde=T.SUODATIN, arvo="2026-12-31"))
    koti.kone[SUOD] = paiva
    _tarkistus(koti)
    assert _suodatin(koti) == ["2026-12-31"] and koti.kone[SUOD] == paiva and koti.ajastimet == []


def test_tarkistus_odottaa_kun_kone_on_irti_tai_palo_kesken(koti):
    _ok(koti.aja(kohde=T.SUODATIN, arvo="2026-12-31"))
    koti.kone[SUOD] = "2026-08-01"
    koti.tilat[SUOD].state = "unavailable"
    _tarkistus(koti)
    koti.tilat[SUOD].state = "2026-08-01"
    koti.data["klevra_paloturva"] = N(p=N(aktiivinen=True))
    _tarkistus(koti)
    assert len(_suodatin(koti)) == 1
    koti.data.pop("klevra_paloturva")
    _tarkistus(koti)
    assert len(_suodatin(koti)) == 2 and koti.ajastimet == []
    koti.kone[SUOD] = koti.tilat[SUOD].state = "2026-08-01"
    _ok(koti.aja(kohde=T.SUODATIN, arvo="2026-12-31"))
    koti.tilat[SUOD].state = "unavailable"
    for _ in range(T.SUODATIN_YRITYKSIA):
        _tarkistus(koti)
    assert koti.ajastimet == []                                                  # ei yritetä loputtomiin


def test_tarkistus_jatkuu_uudelleenkaynnistyksen_jalkeen(koti):
    _ok(koti.aja(kohde=T.SUODATIN, arvo="2026-12-31"))
    koti.data.pop(H.AVAIN).lopeta()
    assert koti.ajastimet == []
    koti.kone[SUOD] = "2026-08-01"
    koti.kello += 3600
    asyncio.run(H.hae(koti.hass).kaynnista())
    assert _tarkistus(koti) == H.ALUSSA_S and koti.kone[SUOD] == "2026-12-31"


# ── 🛟 Vuorokauden vahti (ehdotus_vahti) ──

HUONE, TULO, KOSTEUS = "sensor.iv_poisto", "sensor.iv_tulo", "sensor.iv_kosteus"
VAHTI = {"kohde": "iv_tuloilma_koti", "arvo": 18, "nyt": 23, "vahti": 41}


@pytest.mark.parametrize("c", json.loads((Path(__file__).parent / "aineisto" / "ehdotus_vahti.json").read_text()), ids=lambda c: c["nimi"])
def test_vahdin_saannot_samat_kuin_palvelimella(c):
    tila, syy, _ennen, _nyt = T.vahti(c["aika"], c["nyt"], c["arvo"], c["tunnit"], c["pumppu_vika"])
    assert (tila, syy) == (c["tila"], c["syy"])


def test_vain_tuloilman_muutosta_vahditaan():
    assert T.vahdittava(VAHTI) == 41
    for muu in ({"palautus": True}, {"kohde": "lp_kayttovesi"}, {"kohde": T.SUODATIN}, {"vahti": True}, {"vahti": 0}, {"vahti": "41"}, {"vahti": None}):
        assert T.vahdittava({**VAHTI, **muu}) is None
    assert T.vahdit_levylta({"iv_tuloilma_koti": {"id": 1}, "x": {}, "iv_tuloilma_poissa": 5}) == {} == T.vahdit_levylta("rikki")


@pytest.fixture
def vahtikoti(koti, monkeypatch):
    """Muutos on tehty tunnin viidennellä minuutilla. `mittaa(h, **arvot)` = tilaston tunnit muutoksen jälkeen."""
    koti.kello = 1_800_000_300.0
    koti.rivit = [*RIVIT, _r("sensor.muu", avain="extract_air", laite="l9"), _r(HUONE, avain="extract_air"), _r(TULO, avain="supply_air"), _r(KOSTEUS)]
    koti.tilat.update({HUONE: N(state="21.8", attributes={}), TULO: N(state="18.1", attributes={}), KOSTEUS: N(state="32", attributes={"device_class": "humidity"})})
    koti.tunnit, koti.tilastovirhe = {}, False

    def mittaa(alku, loppu, huone=21.8, tulo=18.1, kosteus=32):
        for h in range(alku, loppu):
            koti.tunnit[1_800_000_000 + h * 3600] = {HUONE: huone, TULO: tulo, KOSTEUS: kosteus}

    async def tyo(funktio, *a):
        return funktio(*a)

    def tilasto(_h, alku, _loppu, tunnukset, jakso, _yks, tyypit):
        assert jakso == "hour" and tyypit == {"mean"} and tunnukset == {HUONE, TULO, KOSTEUS}
        if koti.tilastovirhe:
            raise RuntimeError("tietokanta 192.0.2.7")
        return {e: [{"start": float(t), "mean": r[e]} for t, r in sorted(koti.tunnit.items()) if alku.timestamp() <= t < koti.kello - 3600 and r[e] is not None] for e in tunnukset}

    for nimi, kw in (("homeassistant.components", {}), ("homeassistant.components.recorder", {"get_instance": lambda _h: N(async_add_executor_job=tyo)}),
                     ("homeassistant.components.recorder.statistics", {"statistics_during_period": tilasto})):
        m = types.ModuleType(nimi)
        m.__dict__.update(kw)
        monkeypatch.setitem(sys.modules, nimi, m)
    mittaa(-24, 1, tulo=22.9)
    koti.mittaa = mittaa

    def eteenpain(h):
        """Aja ajastimet, kunnes `h` tuntia on kulunut muutoksesta."""
        loppu = 1_800_000_300 + h * 3600
        while koti.ajastimet and koti.kello + koti.ajastimet[0][0] <= loppu:
            viive, kutsu = koti.ajastimet.pop(0)
            koti.kello += viive
            asyncio.run(kutsu(None))
        koti.kello = float(max(loppu, koti.kello))

    koti.eteenpain = eteenpain
    koti.vahti = lambda: asyncio.run(koti.h.suorita("ehdotus_vahti", {}))[1]["ehdotus_vahti"]["vahdit"]
    return koti


def test_vahti_palauttaa_kun_huone_viilenee_ja_jatkuu_kaynnistyksen_yli(vahtikoti):
    k = vahtikoti
    assert _ok(k.aja(**VAHTI))["vahti"] is True and [v["tila"] for v in k.vahti()] == ["kaynnissa"]
    k.mittaa(1, 30, huone=19.6)
    k.eteenpain(2)
    assert k.kone[KOTI] == 18
    k.data.clear()                                            # Home Assistant käynnistyi uudelleen
    k.ajastimet.clear()
    asyncio.run(H.hae(k.hass).kaynnista())
    k.eteenpain(6)
    assert k.kirjoitukset == [("number.set_value", KOTI, 18), ("number.set_value", KOTI, 23)] and k.ajastimet == []
    (v,) = k.vahti()
    assert (v["id"], v["tila"], v["syy"], v["ennen_c"], v["nyt_c"], v["huone_c"]) == (41, "palautettu", "viileni", 21.8, 19.6, 21.8)
    assert KOTI not in json.dumps(v) and HUONE not in json.dumps(v)


def test_vahti_paattyy_kunnossa_eika_koske_enaa(vahtikoti):
    k = vahtikoti
    _ok(k.aja(**VAHTI))
    k.mittaa(1, 25)
    k.mittaa(25, 60, huone=18)
    k.eteenpain(50)
    assert k.vahti()[0]["tila"] == "kunnossa" and k.vahti()[0]["tunteja"] == 24 and k.kone[KOTI] == 18 and len(k.kirjoitukset) == 1


def test_omistajan_oma_muutos_voittaa(vahtikoti):
    k = vahtikoti
    _ok(k.aja(**VAHTI))
    k.mittaa(1, 30, huone=19)
    k.kone[KOTI] = 20
    k.tilat[KOTI].state = "20"
    k.eteenpain(10)
    assert k.vahti()[0]["tila"] == "oma_muutos" and len(k.kirjoitukset) == 1


def test_omistajan_palautus_paattaa_vahdin(vahtikoti):
    k = vahtikoti
    _ok(k.aja(**VAHTI))
    _ok(k.aja(kohde="iv_tuloilma_koti", arvo=23, nyt=18, palautus=True))
    _ok(k.aja(kohde="iv_tuloilma_koti", arvo=18, nyt=23))             # omistaja vaihtoi takaisin itse, ei uutta vahtia
    k.mittaa(1, 30, huone=19)
    k.eteenpain(10)
    assert k.vahti()[0]["tila"] == "oma_muutos" and len(k.kirjoitukset) == 3


def test_palo_ja_yhteyskatko_odotetaan_mutta_ei_loputtomiin(vahtikoti):
    k = vahtikoti
    _ok(k.aja(**VAHTI))
    k.mittaa(1, 100, huone=19)
    k.data["klevra_paloturva"] = N(p=N(aktiivinen=True))
    k.eteenpain(8)
    assert k.kone[KOTI] == 18 and k.vahti()[0]["tila"] == "kaynnissa"
    k.data.pop("klevra_paloturva")
    k.tilat[KOTI].state = "unavailable"
    k.eteenpain(10)
    assert len(k.kirjoitukset) == 1
    k.tilat[KOTI].state = "18"
    k.eteenpain(12)
    assert k.kone[KOTI] == 23 and k.vahti()[0]["tila"] == "palautettu"


def test_kone_poissa_kolme_vuorokautta(vahtikoti):
    k = vahtikoti
    _ok(k.aja(**VAHTI))
    k.tilat[KOTI].state = "unavailable"
    k.eteenpain(80)
    assert k.vahti()[0]["tila"] == "ei_tietoa" and k.ajastimet == [] and len(k.kirjoitukset) == 1


def test_myohassa_palaava_koti_ei_palauta(vahtikoti):
    k = vahtikoti
    _ok(k.aja(**VAHTI))
    k.mittaa(1, 40, huone=19)
    k.tilat[KOTI].state = "unavailable"
    k.eteenpain(30)
    k.tilat[KOTI].state = "18"
    k.eteenpain(33)
    assert k.vahti()[0]["tila"] == "ei_tietoa" and k.kone[KOTI] == 18


def test_palautus_ei_onnistu_kolme_yritysta(vahtikoti):
    k = vahtikoti
    _ok(k.aja(**VAHTI))
    k.mittaa(1, 30, huone=19)
    k.hylkaa = 99
    k.eteenpain(20)
    assert k.vahti()[0]["tila"] == "ei_palautunut" and len(k.kirjoitukset) == 4 and k.ajastimet == []


def test_tilaston_virhe_ei_palauta_eika_vuoda(vahtikoti, caplog):
    k = vahtikoti
    _ok(k.aja(**VAHTI))
    k.tilastovirhe = True
    k.eteenpain(26)
    assert k.vahti()[0]["tila"] == "ei_tietoa" and len(k.kirjoitukset) == 1 and "192.0.2.7" not in caplog.text


def test_pumppuvika_vain_jos_se_tuli_muutoksen_jalkeen(vahtikoti, monkeypatch):
    k = vahtikoti
    vika = [True]
    monkeypatch.setattr(H.TaloAsetukset, "_pumppu_vialla", lambda _s: vika[0])
    _ok(k.aja(**VAHTI))
    k.mittaa(1, 30)
    k.eteenpain(3)
    assert k.kone[KOTI] == 18                                  # vika oli jo ennen muutosta
    k.data.clear()
    k.levy[0], k.kone[KOTI], k.tilat[KOTI].state, vika[0] = None, 23, "23", False
    k.ajastimet.clear()
    k.kello = 1_800_000_300.0
    _ok(k.aja(**VAHTI))
    vika[0] = True
    k.eteenpain(3)
    assert k.kone[KOTI] == 23 and k.vahti()[0]["syy"] == "pumppu_vika"


def test_pumpun_hairiolukko_luetaan_tuoreesta_tiedosta(koti, monkeypatch):
    lp = sys.modules["klevra"].lampopumpputiedot_ha
    o = H.hae(koti.hass)
    for pumput, odotus in (([], None), ([{"tilat": {"lukko_hairio": True}}], True), ([{"tilat": {"lukko_hairio": False}}], False), ([{"tilat": {"lukko_hairio": True}, "vanha": True}], None), ([{"tilat": {}}], None)):
        monkeypatch.setattr(lp, "hae", lambda _h, p=pumput: {"pumput": p})
        assert o._pumppu_vialla() is odotus


def test_ilman_vahtia_ja_virheessa_ei_vahdita(vahtikoti):
    k = vahtikoti
    r = _ok(k.aja(kohde="iv_tuloilma_koti", arvo=18, nyt=23))
    assert "vahti" not in r and k.vahti() == [] and k.ajastimet == []
    k.virhe = RuntimeError("x")
    assert k.aja(**{**VAHTI, "arvo": 17, "nyt": 18})[0] is False and k.vahti() == [] and json.loads(k.levy[0])["vahdit"] == {}


def test_ehdotus_vahti_luettelot_ja_vain_omistaja(koti):
    assert "ehdotus_vahti" in const.OMINAISUUDET and "ehdotus_vahti" in const.HALLINTA_TOIMINNOT and const.HALLINTA_VERSIO == 138
    assert "ehdotus_vahti" in _lataa("rinnakkain").LUKUTOIMINNOT
    koti.h.jaettu = lambda _e: True
    assert asyncio.run(koti.h.suorita("ehdotus_vahti", {})) == (False, {"syy": "vain_omistaja"})


@pytest.mark.parametrize("monesko", [1, 3])
def test_palautus_vahvistuu_myohassa(vahtikoti, monesko):
    """Kone ottaa palautuksen, mutta vahvistus tulee vasta odotuksen (25 s) jälkeen: tila on palautettu eikä oma_muutos."""
    k = vahtikoti
    _ok(k.aja(**VAHTI))
    k.mittaa(1, 30, huone=19)
    k.hylkaa = 99
    h = 3
    while len(k.kirjoitukset) < 1 + monesko and h < 12:
        h += 1
        k.eteenpain(h)
    assert k.vahti()[0]["tila"] == "kaynnissa" and k.kone[KOTI] == 18
    k.kone[KOTI], k.tilat[KOTI].state = 23, "23"             # kone otti arvon juuri odotuksen jälkeen
    k.eteenpain(h + 2)
    (v,) = k.vahti()
    assert (v["tila"], v["syy"]) == ("palautettu", "viileni") and len(k.kirjoitukset) == 1 + monesko and k.ajastimet == []


def test_omistajan_arvo_ei_ole_palautus(vahtikoti):
    """Ilman omaa palautusyritystä sama arvo kuin ennen on omistajan valinta; yrityksen jälkeen muu arvo on omistajan valinta."""
    k = vahtikoti
    _ok(k.aja(**VAHTI))
    k.mittaa(1, 30)
    k.kone[KOTI], k.tilat[KOTI].state = 23, "23"
    k.eteenpain(2)
    assert k.vahti()[0]["tila"] == "oma_muutos"
    k.data.clear()
    k.levy[0], k.kone[KOTI], k.tilat[KOTI].state, k.kello = None, 23, "23", 1_800_000_300.0
    k.ajastimet.clear()
    _ok(k.aja(**VAHTI))
    k.mittaa(1, 30, huone=19)
    k.hylkaa = 99
    k.eteenpain(5)
    k.kone[KOTI], k.tilat[KOTI].state = 20, "20"
    k.eteenpain(7)
    assert k.vahti()[0]["tila"] == "oma_muutos"
