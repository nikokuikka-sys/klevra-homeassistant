"""Luvaton kutsu ei pääse läpi. Lähettäjän osoite valitaan oikeasti (127.0.0.x), ei otsakkeella."""

import aiohttp
import pytest
from conftest import AVAIN, Talo, vapaa_portti


@pytest.fixture
async def suljettu(tmp_path, bluez):
    # Ingress on 127.0.0.2, sisäverkko 127.0.0.0/30, muut (127.0.0.9) ovat kotiverkkoa.
    t = await Talo(tmp_path / "data", f"ws://127.0.0.1:{vapaa_portti()}/sendspin", ingress=("127.0.0.2",)).auki()
    yield t
    await t.kiinni()


async def pyyda(t, lahde, polku="/api/v1/tila", tapa="GET", **kw):
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(local_addr=(lahde, 0))) as s, s.request(tapa, t.osoite + polku, **kw) as v:
        return v.status, await v.text()


BEARER = {"Authorization": f"Bearer {AVAIN}"}


@pytest.mark.parametrize("lahde,otsakkeet,odotus", [
    ("127.0.0.2", {}, 200), ("127.0.0.1", BEARER, 200),
    ("127.0.0.1", {}, 401), ("127.0.0.1", {"Authorization": "Bearer vaara"}, 401), ("127.0.0.1", {"Authorization": "Bearer ä"}, 401),
    ("127.0.0.9", BEARER, 403), ("127.0.0.9", {**BEARER, "X-Forwarded-For": "127.0.0.2", "X-Ingress-Path": "/x"}, 403),
])
async def test_kuka_paasee(suljettu, lahde, otsakkeet, odotus):
    koodi, runko = await pyyda(suljettu, lahde, headers=otsakkeet)
    assert koodi == odotus
    if odotus != 200:
        assert "ei_lupaa" in runko and "kaiuttimet" not in runko


async def test_tyhja_tai_lyhyt_avain_sulkee_rajapinnan(suljettu):
    for avain in ("", "lyhyt"):
        suljettu.asetukset.avain = avain
        assert (await pyyda(suljettu, "127.0.0.1", headers={"Authorization": f"Bearer {avain}"}))[0] == 401
        assert (await pyyda(suljettu, "127.0.0.1"))[0] == 401


async def test_avain_ei_avaa_sivua(suljettu):
    assert (await pyyda(suljettu, "127.0.0.1", "/", headers=BEARER))[0] == 403
    assert (await pyyda(suljettu, "127.0.0.2", "/"))[0] == 200


async def test_vieraan_sivun_lomake_ei_kelpaa(suljettu):
    for tyyppi in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
        koodi, _ = await pyyda(suljettu, "127.0.0.2", "/api/v1/kuulutus", "POST", data='{"laji":"palo"}', headers={"Content-Type": tyyppi})
        assert koodi == 415
    assert not suljettu.p.palo_asti


async def test_virheet_ovat_suomea_ja_jsonia(suljettu):
    json_ = {"Content-Type": "application/json"}
    for polku, tapa, data, odotus in (("/api/v1/eiole", "GET", None, 404), ("/api/v1/tila", "DELETE", "{}", 405),
                                      ("/api/v1/haku", "POST", "{", 400), ("/api/v1/haku", "POST", '{"kesto_s": 999}', 400),
                                      ("/api/v1/haku", "POST", '{"a":"' + "x" * 70000 + '"}', 413),
                                      ("/api/v1/kaiuttimet", "POST", '{"osoite":"../x","nimi":"A"}', 400)):
        koodi, runko = await pyyda(suljettu, "127.0.0.2", polku, tapa, data=data, headers=json_)
        assert (koodi, '"virhe"' in runko) == (odotus, True), polku


async def test_saman_laitteen_kotiverkon_osoite_kelpaa_vain_avaimella(suljettu, monkeypatch):
    """Docker vaihtaa Home Assistantin pyynnön lähettäjäksi laitteen oman osoitteen (Niko 27.12.2026)."""
    from kaiuttimet import verkko
    monkeypatch.setattr(verkko, "omat_osoitteet", lambda: {"127.0.0.9"})
    assert (await pyyda(suljettu, "127.0.0.9", headers=BEARER))[0] == 200
    assert (await pyyda(suljettu, "127.0.0.9"))[0] == 401
    assert (await pyyda(suljettu, "127.0.0.9", "/", headers=BEARER))[0] == 403      # sivu vain Home Assistantin kautta
    assert (await pyyda(suljettu, "127.0.0.10", headers=BEARER))[0] == 403          # toinen laite kotiverkossa


def test_omat_osoitteet_luetaan_laitteelta(monkeypatch):
    from types import SimpleNamespace as N

    from kaiuttimet import verkko
    ip = lambda a, v4=True: N(ip=a, is_IPv4=v4)
    monkeypatch.setattr(verkko.ifaddr, "get_adapters", lambda: [N(ips=[ip("127.0.0.1")]), N(ips=[ip("198.51.100.5"), ip(("fe80::1", 0, 2), False)])])
    assert verkko.omat_osoitteet() == {"198.51.100.5"}
    assert verkko.tama_laite("198.51.100.5") and not verkko.tama_laite("198.51.100.6") and not verkko.tama_laite(None)
