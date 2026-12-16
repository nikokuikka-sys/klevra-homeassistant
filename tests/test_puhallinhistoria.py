"""1.42.0: puhaltimen historia jaksoittain, ohjausloki ja tapahtumien korjaus (Niko 15.12.2026)."""
import importlib.util
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"


def _lataa(nimi):
    spec = importlib.util.spec_from_file_location(nimi + "_ph", JUURI / f"{nimi}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


H = _lataa("puhallinhistoria")
O = _lataa("oppiva")
NYT = 1_800_000_000 - (1_800_000_000 % 86400) + 12 * 3600


def test_lokerot_keskiarvo_ja_edellinen_arvo():
    rivit = [(NYT - 90000, 40.0), (NYT - 3000, 60.0), (NYT - 2900, 70.0)]
    p = H.lokeroi(rivit, NYT - 3600, NYT, 600)
    assert len(p) == 6 and p[0][1] == 40.0            # jakson alkua edeltävä arvo kantaa
    assert 65.0 in [v for _, v in p]                     # kaksi lukemaa samassa lokerossa → keskiarvo
    assert p[-1][1] == 70.0


def test_kaynnit_ja_yhteenveto():
    tilat = [(NYT - 7200, "on"), (NYT - 6600, "off"), (NYT - 1200, "on")]
    j = H.kaynnit(tilat, NYT - 3600 * 3, NYT)
    assert j == [(NYT - 7200, NYT - 6600), (NYT - 1200, NYT)]
    y = H.yhteenveto(j, teho_w=30)
    assert y["kaynnistyksia"] == 2 and y["kayntiaika_h"] == 0.5 and y["energia_kwh"] == 0.01
    # Päällä jo ennen ikkunaa: jakso alkaa ikkunan alusta.
    assert H.kaynnit([(NYT - 9000, "on"), (NYT - 100, "off")], NYT - 3600, NYT) == [(NYT - 3600, NYT - 100)]


def test_koosta_jaksot_ja_pitka_jakso_tapahtumista():
    k = H.koosta("24h", NYT, [(NYT - 50000, 40.0)], [(NYT - 50000, 22.0)], [(NYT - 600, "on")], 20, [])
    assert len(k["pisteet"]) == 144 and k["pisteet"][-1][1:] == [40.0, 22.0] and k["kaynnistyksia"] == 1
    tap = [{"alku": NYT - 5 * 86400, "loppu": NYT - 5 * 86400 + 1800, "laji": "suihku"}]
    v = H.koosta("vuosi", NYT, [], [], None, None, tap)
    assert len(v["pisteet"]) == 366 or len(v["pisteet"]) == 365
    assert v["kaynnistyksia"] == 1 and v["kayntiaika_h"] == 0.5 and v["tapahtumat"] == tap
    try:
        H.koosta("viikko", NYT, [], [], None)
        assert False
    except ValueError:
        pass


def test_korjaus_ja_ei_tapahtuma_pois_piikeista():
    o = O.Oppiva()
    for d in range(4):
        o.tapahtumat.append({"alku": NYT - d * 86400, "loppu": NYT - d * 86400 + 900, "kesto_min": 15, "laji": "suihku"})
    assert len(o.piikit(NYT + 1)) == 1
    for d in range(2):
        assert o.korjaa(NYT - d * 86400, "ei")["korjattu"] is True
    assert o.piikit(NYT + 1) == []                       # vain 2 päivää jäljellä
    assert o.korjaa(NYT - 99, "sauna") is None
    try:
        o.korjaa(NYT, "keksitty")
        assert False
    except O.AsetusVirhe:
        pass


def test_ohjausloki_ja_tarkistus_lahteessa():
    l = (JUURI / "puhallin.py").read_text()
    assert 'async_call_later(self.hass, TARKISTUS_S, lambda _n, pid=pid: self._tarkista_kay(pid))' in l
    assert 'self._kirjaa(pid, True, o.syy, "ei_kay",' in l and '"loki": list(reversed(self.loki.get(pid, [])[-30:]))' in l
    h = (JUURI / "hallinta.py").read_text()
    assert "async def _puhallin_historia" in h and "async def _puhallin_tapahtuma" in h


def test_selattu_kuukausi_ja_vuosi_seka_paivat():
    """1.51.0 (#197): kuukausi ja vuosi selattavina, loppu nykyhetkeen, tulevaisuus hylätään; päiväkohtaiset käyntiajat."""
    from datetime import datetime
    import pytest as _p
    nyt = datetime(2026, 12, 16, 12, 0).astimezone().timestamp()
    a, l = H.jakson_rajat("kk", nyt, "2026-11")
    assert a == datetime(2026, 11, 1).astimezone().timestamp() and l == datetime(2026, 12, 1).astimezone().timestamp()
    a, l = H.jakson_rajat("kk", nyt, "2026-12")
    assert l == nyt
    a, l = H.jakson_rajat("vuosi", nyt, None, 2025)
    assert a == datetime(2025, 1, 1).astimezone().timestamp() and l == datetime(2026, 1, 1).astimezone().timestamp()
    for v in (("kk", "2027-01", None), ("vuosi", None, 2027), ("kk", "x", None)):
        with _p.raises(ValueError):
            H.jakson_rajat(v[0], nyt, v[1], v[2])
    keski = datetime(2026, 11, 10, 23, 30).astimezone().timestamp()
    p = H.paivittain([(keski, keski + 3600)])
    assert p == [{"paiva": "2026-11-10", "kayntiaika_h": 0.5}, {"paiva": "2026-11-11", "kayntiaika_h": 0.5}]
    k = H.koosta("kk", nyt, [], [], [(keski - 10, "on"), (keski + 3600, "off")], rajat=H.jakson_rajat("kk", nyt, "2026-11"))
    assert k["paivat"][0]["paiva"] == "2026-11-10" and k["loppu"] == int(datetime(2026, 12, 1).astimezone().timestamp())
