"""🩺 LK-diagnostiikka: vain rakenne, ei arvoja (Home 1 18.12.2026)."""
import importlib.util
import json
import pathlib

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("lkdiagnoosi", JUURI / "lkdiagnoosi.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.abc_DEF-123"
SALAISET = ["salainen@example.com", JWT, "refresh-salaisuus", "user-123"]


def test_token_puuttuu():
    t = D.tiivista(200, {"refreshToken": "refresh-salaisuus", "message": "ok"}, 401, {"error": "x"})
    assert t["tulkinta"] == "token_puuttuu" and t["access_token"]["tyhja"] is True and t["refresh_token"] is True
    assert t["login_avaimet"] == ["message", "refreshToken"] and t["kayttaja_status"] == 401


def test_toimii_ja_token_hylatty_ja_salasana():
    ok = D.tiivista(200, {"accessToken": JWT, "refreshToken": "refresh-salaisuus"}, 200, {"userId": "user-123", "email": "salainen@example.com"})
    assert ok["tulkinta"] == "toimii" and ok["access_token"] == {"tyhja": False, "jwt": True, "pituus": 1} and ok["userid_loytyi"]
    assert D.tiivista(200, {"accessToken": JWT}, 401, None)["tulkinta"] == "token_hylatty"
    assert D.tiivista(401, {"error": "x"}, None, None)["tulkinta"] == "salasana_hylatty"
    assert D.tiivista(200, {"accessToken": "ei-jwt"}, 401, None)["access_token"]["jwt"] is False


def test_ei_koskaan_arvoja():
    t = D.tiivista(200, {"accessToken": JWT, "refreshToken": "refresh-salaisuus", "email": "salainen@example.com"},
                   200, {"userId": "user-123", "email": "salainen@example.com"})
    teksti = json.dumps(t)
    assert not any(s in teksti for s in SALAISET)


def test_toiminto_luettelossa_ja_tunnukset_eivat_lahde():
    konst = (JUURI / "const.py").read_text(); h = (JUURI / "hallinta.py").read_text()
    assert '"lk_diagnoosi",' in konst
    i = h.index("async def _lk_diagnoosi"); f = h[i:i + 3000]
    assert 'return {"lk": tiivista(' in f and "tunnus = salasana = None" in f and "_LOGGER" not in f
