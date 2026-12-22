"""🔐 Seinätaulun vain luku -avain: allekirjoitus, kertakäyttö, aikaikkuna, mitätöinti (Home 10, 22.12.2026). Ilman Home Assistantia."""
import asyncio
import base64
import hashlib
import hmac
import pathlib

import pytest
from test_silta import _lataa, const

L = _lataa("laiteavain")
NYT = 1_800_000_000
POLKU = "/api/klevra/lahi/historia?alku=1&loppu=2&id=sensor.a%2Csensor.b"


@pytest.fixture
def A():
    return L.Laiteavaimet()


def luo(a, laite="taulu-1"):
    return asyncio.run(a.luo(laite, NYT))


def pyynto(r, polku=POLKU, aika=NYT, kerta="a" * 32, metodi="GET", avain=None):
    """Taulun puoli omalla laskennalla (ei lisäosan funktiolla): avaimena puretut 32 tavua."""
    k = base64.b64decode(r["avain"]) if avain is None else avain
    al = hmac.new(k, f"{metodi}\n{polku}\n{aika}\n{kerta}".encode(), hashlib.sha256).hexdigest()
    return {"X-Klevra-Laite": r["avain_id"], "X-Klevra-Aika": str(aika), "X-Klevra-Kerta": kerta, "X-Klevra-Allekirjoitus": al}


def test_oikea_pyynto_ja_vastauksen_allekirjoitus(A):
    r = luo(A)
    t, syy = A.tarkista(pyynto(r), "GET", POLKU, NYT)
    assert syy is None and t.laite == "taulu-1"
    runko = '{"nimi":"Olohuone ä"}'.encode()
    assert t.vastaus(runko) == hmac.new(base64.b64decode(r["avain"]), b"a" * 32 + b"\n" + runko, hashlib.sha256).hexdigest()


def test_vaarennetty_tai_muutettu_pyynto_hylataan(A):
    r, toinen = luo(A), luo(A, "taulu-2")
    assert A.tarkista(pyynto(r), "GET", POLKU + "&id=x", NYT) == (None, "avain")              # polku tai kysely muutettu
    assert A.tarkista(pyynto(r) | {"X-Klevra-Aika": str(NYT + 1)}, "GET", POLKU, NYT) == (None, "avain")
    assert A.tarkista(pyynto(r) | {"X-Klevra-Kerta": "b" * 32}, "GET", POLKU, NYT) == (None, "avain")
    assert A.tarkista(pyynto(r) | {"X-Klevra-Laite": toinen["avain_id"]}, "GET", POLKU, NYT) == (None, "avain")
    assert A.tarkista(pyynto(r, avain=bytes(32)) | {"X-Klevra-Laite": "olematon"}, "GET", POLKU, NYT) == (None, "avain")   # tuntemattomalle ei nolla-avainta
    assert A.tarkista(pyynto(r, avain=r["avain"].encode()), "GET", POLKU, NYT) == (None, "avain")   # base64-teksti ei ole avain
    assert A.tarkista({}, "GET", POLKU, NYT) == (None, "avain")
    for kerta in ("A" * 32, "a" * 31, "", "a" * 32 + "\n"):
        assert A.tarkista(pyynto(r, kerta=kerta), "GET", POLKU, NYT) == (None, "avain")


def test_vain_get_vaikka_allekirjoitus_olisi_oikea(A):
    r = luo(A)
    for m in ("POST", "PUT", "DELETE", "HEAD"):
        assert A.tarkista(pyynto(r, metodi=m), m, POLKU, NYT) == (None, "avain")


def test_sama_pyynto_vain_kerran_ja_aikaikkuna(A):
    r = luo(A)
    assert A.tarkista(pyynto(r), "GET", POLKU, NYT)[1] is None
    assert A.tarkista(pyynto(r), "GET", POLKU, NYT + 120) == (None, "kerta")                 # toisto koko aikaikkunassa
    assert A.tarkista(pyynto(r), "GET", POLKU, NYT + 121) == (None, "aika")
    assert A.tarkista(pyynto(r, kerta="b" * 32, aika=NYT + 121), "GET", POLKU, NYT) == (None, "aika")
    assert A.tarkista(pyynto(r, kerta="c" * 32, aika=NYT + 120), "GET", POLKU, NYT)[1] is None
    assert A.tarkista(pyynto(r, kerta="c" * 32, aika=NYT + 120), "GET", POLKU, NYT + 240) == (None, "kerta")   # tulevan ajan toisto
    # väärä avain ei saa tietää kellosta
    assert A.tarkista(pyynto(r, aika=1, avain=bytes(32)), "GET", POLKU, NYT) == (None, "avain")


def test_kertoja_ei_unohdeta_vaan_pyynnot_torjutaan(A, monkeypatch):
    monkeypatch.setattr(L, "KERTOJA_MAX", 3)
    r = luo(A)
    k = [f"{i:032x}" for i in range(5)]
    assert [A.tarkista(pyynto(r, kerta=x), "GET", POLKU, NYT)[1] for x in k] == [None, None, None, "liikaa", "liikaa"]
    assert A.tarkista(pyynto(r, kerta=k[0]), "GET", POLKU, NYT) == (None, "kerta")
    assert A.tarkista(pyynto(r, kerta=k[4], aika=NYT + 200), "GET", POLKU, NYT + 200)[1] is None      # vanhat vapautuvat


def test_vaarat_yritykset_eivat_sulje_taulua_pois(A):
    r = luo(A)
    for i in range(200):
        assert A.tarkista(pyynto(r, avain=bytes(32), kerta=f"{i:032x}"), "GET", POLKU, NYT)[1] == "avain"
    assert A.tarkista(pyynto(r), "GET", POLKU, NYT)[1] is None


def test_uusi_avain_ja_poisto_mitatoivat_vanhan(A):
    vanha, muu = luo(A), luo(A, "taulu-2")
    uusi = luo(A)
    assert uusi["avain"] != vanha["avain"] and uusi["avain_id"] != vanha["avain_id"] and len(base64.b64decode(uusi["avain"])) == 32
    assert A.tarkista(pyynto(vanha), "GET", POLKU, NYT) == (None, "avain")
    assert A.tarkista(pyynto(uusi), "GET", POLKU, NYT)[1] is None
    assert asyncio.run(A.poista("taulu-1")) is True and asyncio.run(A.poista("taulu-1")) is False
    assert A.tarkista(pyynto(uusi, kerta="d" * 32), "GET", POLKU, NYT) == (None, "avain")
    assert A.tarkista(pyynto(muu), "GET", POLKU, NYT)[1] is None                              # toisen taulun avain ennallaan


def test_laitteen_tunnus_ja_maara(A):
    for x in ("", "A", "taulu 1", "a" * 41, "a/b", None, 5, ["a"], "a\n"):
        with pytest.raises(L.LaiteVirhe, match="laite_ei_kelpaa"):
            luo(A, x)
        with pytest.raises(L.LaiteVirhe, match="laite_ei_kelpaa"):
            asyncio.run(A.poista(x))
    for i in range(L.LAITTEITA_MAX):
        luo(A, f"t{i}")
    with pytest.raises(L.LaiteVirhe, match="laitteita_liikaa"):
        luo(A, "viela-yksi")
    luo(A, "t0")   # olemassa olevan vaihto onnistuu


def test_omat_toiminnot_ei_yhteisen_avaimen_kentta():
    """Vanha lisäosa ohittaisi tuntemattoman kentän `lahi_yhteys`-toiminnossa ja antaisi ohjaavan avaimen."""
    juuri = pathlib.Path(__file__).parent.parent / "custom_components/klevra"
    assert {"lahi_laiteavain", "lahi_laiteavain_poista"} <= set(const.SALLITUT_HALLINTA if hasattr(const, "SALLITUT_HALLINTA") else (juuri / "const.py").read_text().split('"'))
    h = (juuri / "hallinta.py").read_text()
    yhteys = h[h.index("async def _lahi_yhteys"):h.index("async def _lahi_laiteavain")]
    assert "vain_luku" not in yhteys and '"laite"' not in yhteys
    assert "_LOGGER" not in (juuri / "laiteavain.py").read_text()                             # avainta ei lokiin
