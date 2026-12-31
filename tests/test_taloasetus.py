"""🌡 Talon laitteiden asetus (`talo_asetus`, 1.186.0): rajat, käyttäjän näkemä arvo, palohälytys, kiintiö, takaisinluku ja suodattimen tarkistus.
Laitteet ovat keksittyjä. Aito vallox-integraatio: tests_ha/test_taloasetus_ha.py."""
import asyncio
import json
import sys
import types
from datetime import date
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
