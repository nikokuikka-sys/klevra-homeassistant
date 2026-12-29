"""⏰ Ajastettu musiikki: aika, kesä- ja talviaika, kerran, myöhästyminen ja uudelleenkäynnistys."""
import json
import pathlib
import sys
import types
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
if "klevra_ajastus" not in sys.modules:
    p = types.ModuleType("klevra_ajastus")
    p.__path__ = [str(JUURI)]
    sys.modules["klevra_ajastus"] = p
from klevra_ajastus import musiikkiajastus as M  # noqa: E402

VV = ZoneInfo("Europe/Helsinki")
L = "library://playlist/1"


def a(**k):
    return {"id": "a1", "kello": "07:00", "paivat": [1, 2, 3, 4, 5], "lista": {"uri": L, "nimi": "Aamu"}, "kohteet": [{"id": "media_player.mh", "taso": 40}], **k}


def aika(*x):
    return datetime(*x, tzinfo=VV)


def aja(m, nyt):
    """Uudelleenkäynnistys jokaisen kierroksen välissä: tila kulkee levyn kautta."""
    e = m.erat(nyt)
    return e, M.Musiikkiajastus(json.loads(json.dumps(m.talteen())))


def test_soi_arkena_kerran_ja_vain_oikeina_paivina():
    m, soi = M.Musiikkiajastus(), []
    t = aika(2026, 12, 28, 6, 0)                    # maanantai
    m.aseta(a(), t)
    m.erat(t)
    while t < aika(2027, 1, 4, 6, 0):
        t += timedelta(minutes=7)
        e, m = aja(m, t)
        soi += [t.date().isoformat()] * len(e)
    assert soi == ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"]


@pytest.mark.parametrize("kello,paiva,utc", [
    ("07:00", (2027, 3, 27), "05:00"), ("07:00", (2027, 3, 28), "04:00"), ("07:00", (2027, 10, 30), "04:00"), ("07:00", (2027, 10, 31), "05:00"),
    ("03:30", (2027, 3, 28), "01:30"),               # puuttuva tunti: soi klo 4.30
    ("03:30", (2027, 10, 31), "00:30"),              # kaksi kertaa: vain ensimmäisellä
])
def test_kesa_ja_talviaika(kello, paiva, utc):
    m, t, soi = M.Musiikkiajastus(), aika(*paiva), []
    t = datetime.fromtimestamp(t.timestamp(), timezone.utc)
    m.aseta(a(kello=kello, paivat=list(range(7))), t.astimezone(VV))
    m.erat(t.astimezone(VV))
    for _ in range(12 * 60 * 2):
        t += timedelta(seconds=30)
        if m.erat(t.astimezone(VV)):
            soi.append(t.strftime("%H:%M"))
    assert soi == [utc]


def test_kerran_soi_seuraavan_kerran_ja_sammuu():
    m = M.Musiikkiajastus()
    t = aika(2026, 12, 29, 8, 0)
    m.aseta(a(paivat=[]), t)
    assert m.seuraava(m.ajastukset["a1"], t) == aika(2026, 12, 30, 7, 0)
    m.erat(t)
    e, m = aja(m, aika(2026, 12, 30, 7, 0, 5))
    assert len(e) == 1 and m.ajastukset["a1"]["paalla"] is False and m.herate(aika(2026, 12, 30, 7, 0, 6)) is None
    m.paalle("a1", True, aika(2026, 12, 30, 7, 1))
    assert m.seuraava(m.ajastukset["a1"], aika(2026, 12, 30, 7, 1)) == aika(2026, 12, 31, 7, 0)


@pytest.mark.parametrize("myohassa_s,soi", [(5, 1), (599, 1), (601, 0), (86400 + 60, 0)])
def test_katkon_jalkeen_enintaan_10_min_myohassa(myohassa_s, soi):
    m = M.Musiikkiajastus()
    m.aseta(a(paivat=[]), aika(2026, 12, 28, 22, 0))
    m.erat(aika(2026, 12, 28, 22, 0))
    m = M.Musiikkiajastus(m.talteen())
    nyt = aika(2026, 12, 29, 7, 0) + timedelta(seconds=myohassa_s)
    e, m = aja(m, nyt)
    assert len(e) == soi and not m.erat(nyt + timedelta(seconds=1))
    assert [x["syy"] for x in m.ilmoitettavat(nyt.timestamp())] == ([] if soi else ["myohassa"])
    assert m.ilmoitettavat(nyt.timestamp() + M.ILMOITUS_S) == []


def test_juuri_mennytta_aikaa_ei_soiteta_tallennettaessa():
    m, t = M.Musiikkiajastus(), aika(2026, 12, 29, 7, 3)
    m.erat(aika(2026, 12, 29, 6, 59))
    m.aseta(a(), t)
    assert m.erat(t + timedelta(seconds=1)) == [] and m.seuraava(m.ajastukset["a1"], t) == aika(2026, 12, 30, 7, 0)


def test_kello_taaksepain_ei_soita_toista_kertaa():
    m, t = M.Musiikkiajastus(), aika(2026, 12, 29, 6, 59)
    m.aseta(a(), t)
    m.erat(t)
    assert len(m.erat(t + timedelta(minutes=2))) == 1
    m.erat(t)                                         # aikapalvelin siirsi kellon taakse
    assert m.erat(t + timedelta(minutes=2)) == []


def test_pois_oleva_ja_poistettu_eivat_soi():
    m, t = M.Musiikkiajastus(), aika(2026, 12, 29, 6, 0)
    m.aseta(a(paalla=False), t)
    m.erat(t)
    assert m.herate(t) is None and m.erat(aika(2026, 12, 29, 7, 0, 1)) == []
    m.poista("a1")
    with pytest.raises(M.AjastusVirhe):
        m.poista("a1")


def test_torkku_sailyy_ja_soi_kerran():
    m, t = M.Musiikkiajastus(), aika(2026, 12, 29, 7, 1)
    m.erat(t)
    m.torkut = {"a1": {"aika": t.timestamp() + M.TORKKU_S, "ajastus": M.puhdista(a())}}
    m = M.Musiikkiajastus(json.loads(json.dumps(m.talteen())))
    assert m.herate(t) == t.timestamp() + 540 and m.erat(t + timedelta(seconds=539)) == []
    e, m = aja(m, t + timedelta(seconds=541))
    assert len(e) == 1 and m.torkut == {}


@pytest.mark.parametrize("muutos,syy", [
    ({"id": "a b"}, "ajastus_ei_kelpaa"), ({"kello": "24:00"}, "kello_ei_kelpaa"), ({"kello": "7:00"}, "kello_ei_kelpaa"), ({"paivat": [7]}, "paivat_ei_kelpaa"), ({"paivat": [True]}, "paivat_ei_kelpaa"),
    ({"lista": {"uri": "http://10.0.0.1/a.mp3"}}, "lista_ei_kelpaa"), ({"lista": None}, "lista_ei_kelpaa"), ({"kohteet": []}, "kaiuttimet_puuttuvat"),
    ({"kohteet": [{"id": "light.x", "taso": 10}]}, "ajastus_ei_kelpaa"), ({"kohteet": [{"id": "media_player.x", "taso": 0}]}, "ajastus_ei_kelpaa"),
    ({"kohteet": [{"id": "media_player.x", "taso": 101}]}, "ajastus_ei_kelpaa"), ({"lopeta_min": 45}, "ajastus_ei_kelpaa"), ({"voimistuu": 1}, "ajastus_ei_kelpaa")])
def test_kelvoton_hylataan(muutos, syy):
    with pytest.raises(M.AjastusVirhe) as e:
        M.puhdista(a(**muutos))
    assert str(e.value) == syy


def test_ajastuksia_on_rajallisesti_ja_rikkinainen_levy_ei_kaada():
    m, t = M.Musiikkiajastus({"ajastukset": [{"id": 1}, None], "torkut": {"a1": {"aika": 1}}, "kesken": "x", "viimeksi": True}), aika(2026, 12, 29, 7, 0)
    assert m.ajastukset == {} and m.torkut == {} and m.kesken == {} and m.viimeksi is None
    for i in range(M.AJASTUKSIA_MAX):
        m.aseta(a(id=f"x{i}"), t)
    with pytest.raises(M.AjastusVirhe):
        m.aseta(a(), t)
    m.aseta(a(id="x0", kello="08:00"), t)


def test_voimistuu_hiljaisesta_tayteen():
    assert [M.taso_nyt(50, s) for s in (0, 150, 299, 300, 900)] == [10, 30, 49, 50, 50] and M.taso_nyt(1, 0) == 1


def test_samana_paivana_siirretty_soi():
    """a1260 29.12.2026: klo 7.00 soinut ja klo 14.00:een siirretty herätys ei soinut koskaan."""
    for paivat in ([], [2]):
        m, t = M.Musiikkiajastus(), aika(2026, 12, 29, 6, 0)
        m.erat(t)
        m.aseta(a(paivat=paivat), t)
        assert len(m.erat(aika(2026, 12, 29, 7, 0))) == 1
        t = aika(2026, 12, 29, 8, 0)
        m.aseta(a(paivat=paivat, kello="14:00"), t)
        assert m.seuraava(m.ajastukset["a1"], t) == aika(2026, 12, 29, 14, 0) and len(m.erat(aika(2026, 12, 29, 14, 0))) == 1


def test_poisto_ja_pois_vievat_torkun():
    for teko in (lambda m: m.poista("a1"), lambda m: m.paalle("a1", False, aika(2026, 12, 29, 8, 0))):
        m = M.Musiikkiajastus()
        m.aseta(a(), aika(2026, 12, 29, 6, 0))
        m.torkut = {"a1": {"aika": 1.0, "ajastus": M.puhdista(a())}, "a2": {"aika": 1.0, "ajastus": M.puhdista(a())}}
        teko(m)
        assert list(m.torkut) == ["a2"]


def test_kerran_soiva_pitkan_katkon_jalkeen():
    m = M.Musiikkiajastus()
    m.erat(aika(2026, 12, 29, 6, 0))
    m.aseta(a(paivat=[]), aika(2026, 12, 29, 6, 0))
    assert m.erat(aika(2027, 1, 5, 12, 0)) == [] and m.ajastukset["a1"]["paalla"] is False and [x["syy"] for x in m.ilmoitukset] == ["myohassa"]


def test_yhdistys():
    x, y = a(kohteet=[{"id": "media_player.a", "taso": 1}]), a(kohteet=[{"id": "media_player.a", "taso": 9}, {"id": "media_player.b", "taso": 5}])
    assert M.yhteisia(x, y) and not M.yhteisia(x, a(kohteet=[{"id": "media_player.c", "taso": 1}]))
    assert M.yhdista(x, y)["kohteet"] == [{"id": "media_player.a", "taso": 1}, {"id": "media_player.b", "taso": 5}]
