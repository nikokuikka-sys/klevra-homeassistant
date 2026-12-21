"""🩺 LK-diagnostiikka: vain rakenne, ei arvoja (Home 1 18.12.2026)."""
import importlib.util
import json
import re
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
    i = h.index("async def _lk_diagnoosi"); f = h[i:h.index("async def _marketplace_hyvaksy")]
    assert 'return {"lk": tulos}' in f and "tulos = laajenna(tiivista(" in f and "tunnus = salasana = None" in f and "_LOGGER" not in f
    # 🔴 Kokeet vain hylätyllä tokenilla, ja jokainen koe on KOKEET-listassa (ei vapaita osoitteita).
    assert "if k_status != 200 and token and not kayttaja_virhe:" in f and "for nimi, polku, muutos in KOKEET:" in f


# ── Vaihe A (Home 4 18.12.2026): problem+json, JWT ilman allekirjoitusta, vertailukokeet ──────────────────────────────
import base64 as _b64


def _osa(d):
    return _b64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


ALLEKIRJOITUS = "SalainenAllekirjoitus_ZZZ-999xyz"
GUID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
OIKEA_JWT = ".".join([
    _osa({"alg": "RS256", "typ": "JWT", "kid": "avain1"}),
    _osa({"iss": "https://lkb2c.b2clogin.com/tfp/x/v2.0/", "aud": GUID, "scp": "user.read", "azp": "mylk-app",
          "exp": 1766050000, "iat": 1766046400, "sub": "henkilo-tunniste-42", "email": "salainen@example.com", "name": "Matti Meikäläinen"}),
    ALLEKIRJOITUS,
])


def test_jwt_kuvaus_kertoo_syyn_ilman_henkilotietoja():
    j = D.jwt_kuvaus(OIKEA_JWT)
    assert j["alg"] == "RS256" and j["iss"].startswith("https://lkb2c") and j["scp"] == "user.read" and j["azp"] == "mylk-app"
    assert j["aud"] == "<guid>" and j["voimassa_s"] == 3600
    assert {"sub", "email", "name", "exp", "iat"} <= set(j["claim_avaimet"]) and j["header_avaimet"] == ["alg", "kid", "typ"]
    teksti = json.dumps(j, ensure_ascii=False)
    assert "henkilo-tunniste-42" not in teksti and "salainen@example.com" not in teksti and "Meikäläinen" not in teksti
    assert D.jwt_kuvaus("ei-jwt") is None and D.jwt_kuvaus(None) is None
    assert D.jwt_kuvaus("a.b.c") == {"header_luettu": False, "claimit_luettu": False}


def test_ongelma_peittaa_ja_katkaisee():
    o = D.ongelma({"type": "https://tools.ietf.org/html/rfc7235#section-3.1", "title": "Unauthorized", "status": 401,
                   "detail": f"User salainen@example.com {GUID} not allowed " + "sana " * 80, "traceId": "00-abc-def-01"})
    assert o["title"] == "Unauthorized" and o["status"] == 401 and o["muut_avaimet"] == ["traceId"]
    assert "salainen" not in o["detail"] and GUID not in o["detail"] and "<sposti>" in o["detail"] and "<guid>" in o["detail"]
    assert len(o["detail"]) == D.TEKSTI_KATTO and "00-abc-def-01" not in json.dumps(o)
    assert D.ongelma(None) is None and D.ongelma("teksti") is None


def test_koe_otsakkeet():
    perus = {"api-version": "1", "User-Agent": "MyLk", "authorization": "Bearer x"}
    assert D.koe_otsakkeet(perus, {"api-version": "2"})["api-version"] == "2"
    assert "User-Agent" not in D.koe_otsakkeet(perus, {"user-agent": None}) and perus["User-Agent"] == "MyLk"
    assert [k[0] for k in D.KOKEET] == ["api_versio_2", "ilman_user_agent", "polku_auth_user"]


def test_token_ei_koskaan_tuloksessa():
    """🔴 Vartija: tunnetun JWT:n allekirjoitusosa (eikä token) ei esiinny tuloksessa missään muodossa."""
    login = {"accessToken": OIKEA_JWT, "refreshToken": "refresh-salaisuus"}
    k401 = {"title": "Unauthorized", "status": 401, "detail": "Bearer " + OIKEA_JWT}
    t = D.laajenna(D.tiivista(200, login, 401, k401), OIKEA_JWT, 401, k401, {"api_versio_2": 401, "ilman_user_agent": 401, "polku_auth_user": 404})
    teksti = json.dumps(t, ensure_ascii=False)
    assert ALLEKIRJOITUS not in teksti and OIKEA_JWT not in teksti and OIKEA_JWT.split(".")[1] not in teksti
    assert not any(osa in teksti for osa in OIKEA_JWT.split("."))  # yksikään tokenin osa (myös header) ei kulje detailin mukana
    assert "refresh-salaisuus" not in teksti and "salainen@example.com" not in teksti
    assert t["kokeet"] == {"api_versio_2": 401, "ilman_user_agent": 401, "polku_auth_user": 404} and t["ongelma"]["status"] == 401
    assert t["jwt"]["alg"] == "RS256" and t["tulkinta"] == "token_hylatty"
    # Onnistunut käyttäjäpyyntö: ei ongelma-kenttää.
    assert "ongelma" not in D.laajenna(D.tiivista(200, login, 200, {"userId": "u"}), OIKEA_JWT, 200, {"userId": "u"}, {})


# ── Vaihe B (Home 1 19.12.2026, koti 10): userid tokenista → rakennekoe ─────────────────────────────────────────────
# Kirjautuminen 200, auth/auth/user 401 kaikilla kokeilla. Kelpaako sama token palvelukutsuun, kun userid luetaan tokenin claimista
# (Klevran LK-haaran varapolku)? Tulokseen vain claimin NIMI ja HTTP-koodi; ei useridiä, claimin arvoa eikä tokenia.

def test_userid_tokenista_jarjestys_ja_kelpaamattomat():
    assert D.USERID_CLAIMIT == ("userId", "userid", "sub", "oid")
    assert D.userid_tokenista(OIKEA_JWT) == ("sub", "henkilo-tunniste-42")
    kaksi = ".".join([_osa({"alg": "RS256"}), _osa({"oid": "o-1", "userId": "u-1"}), "x"])
    assert D.userid_tokenista(kaksi) == ("userId", "u-1")
    for huono in (None, "", "ei-jwt", "a.!!!.c", ".".join([_osa({}), _osa({"sub": ""}), "x"]),
                  ".".join([_osa({}), _osa({"sub": 42}), "x"]), ".".join([_osa({}), _b64.urlsafe_b64encode(b"[1]").decode(), "x"])):
        assert D.userid_tokenista(huono) is None


def test_jwt_kuvaus_kertoo_userid_claimin_nimen_ei_arvoa():
    j = D.jwt_kuvaus(OIKEA_JWT)
    assert j["userid_claim"] == "sub" and "henkilo-tunniste-42" not in json.dumps(j)
    ilman = ".".join([_osa({"alg": "RS256"}), _osa({"name": "x"}), "x"])
    assert D.jwt_kuvaus(ilman)["userid_claim"] is None


def test_rakennekoe_polku_ja_nimi():
    assert D.RAKENNEKOE == "rakenne_tokenin_userid"
    assert D.rakenne_polku("abc-123") == "service/users/user/abc-123/structure/1"
    # Tunnisteen erikoismerkit eivät muuta polkua (ei ../ eikä kyselyä).
    assert D.rakenne_polku("../x?y=1") == "service/users/user/..%2Fx%3Fy%3D1/structure/1"


def test_rakennekoe_hallinnassa_ilman_arvoja():
    h = (JUURI / "hallinta.py").read_text()
    i = h.index("async def _lk_diagnoosi"); f = h[i:h.index("async def _marketplace_hyvaksy")]
    # 🔴 Koe vain hylätyllä käyttäjäpyynnöllä ja vain, kun tokenissa on userid-claim; tulokseen vain HTTP-koodi.
    assert "uid = userid_tokenista(token) if k_status != 200 and token and not kayttaja_virhe else None" in f
    assert "rakenne_polku(uid[1])" in f and "kokeet[RAKENNEKOE] = r.status" in f and "uid = None" in f
    k = D.laajenna(D.tiivista(200, {"accessToken": OIKEA_JWT}, 401, None), OIKEA_JWT, 401, None, {D.RAKENNEKOE: 200})
    assert k["kokeet"][D.RAKENNEKOE] == 200 and "henkilo-tunniste-42" not in json.dumps(k)


# ── Vaihe C (koti 10, 19.12.2026): rakennevastauksen muoto ilman arvoja ─────────────────────────────────────────────────────
def test_rakenne_muoto_lista_ja_avainten_nimet_ilman_arvoja():
    data = [{"realestateId": "salainen-1", "name": "Koti niko@example.com", "machines": [], "niko@example.com": 1, "a b": 2}]
    m = D.rakenne_muoto("application/json; charset=utf-8", data, True)
    assert m == {"content_type": "application/json", "json_tiukka": True, "json": True, "tyyppi": "lista", "pituus": 1,
                 "avaimet": ["machines", "name", "realestateId"], "tulos": "loytyi", "selite": None}
    teksti = json.dumps(m)
    assert "salainen-1" not in teksti and "@" not in teksti and "Koti" not in teksti


def test_rakenne_muoto_erottaa_tyhjan_listan_ja_vaaran_content_typen():
    tyhja = D.rakenne_muoto("application/json", [], True)
    assert tyhja["pituus"] == 0 and tyhja["tulos"] == "tyhja" and tyhja["selite"] == "tyhjä, tili siirretty uudelle alustalle?"
    assert D.rakenne_muoto("application/json", {}, True)["tulos"] == "olio"
    assert D.rakenne_muoto(None, None, False)["tulos"] is None
    t = D.rakenne_muoto("text/plain", [{"a": 1}], True)
    assert t["json_tiukka"] is False and t["json"] is True and t["content_type"] == "text/plain" and t["tyyppi"] == "lista"
    assert D.rakenne_muoto("application/problem+json", {"x": 1}, True)["json_tiukka"] is True
    assert D.rakenne_muoto("application/jsonx", {}, True)["json_tiukka"] is False


def test_rakenne_muoto_ei_jsonia_eika_content_typea():
    m = D.rakenne_muoto(None, None, False)
    assert m["content_type"] is None and m["json"] is False and m["tyyppi"] is None and m["avaimet"] is None
    assert D.rakenne_muoto("Text/HTML;x=y@z", "<html>", False)["content_type"] == "text/html"
    assert D.rakenne_muoto("ei kelpaa@x/y", None, False)["content_type"] == "muu"
    assert D.rakenne_muoto("application/json", "teksti", True)["tyyppi"] == "muu"


def test_rakennekoe_kirjaa_muodon_ja_hylkaa_rungon():
    f = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "hallinta.py").read_text(encoding="utf-8")
    assert "rd, ok = await r.json(content_type=None), True" in f
    assert "rakenne = rakenne_muoto(r.content_type, rd, ok)" in f and "rd = None" in f
    assert 'tulos["rakenne"] = rakenne' in f and '"rakenne": rakenne, "nova": nova or None, "kulutus": kulutus or None, "verkkovirhe"' in f


# ── Vaihe D (koti 10, 19.12.2026): uuden alustan (nova) kokeet ─────────────────────────────────────────────────────────────
def test_nova_kokeet_ja_polku():
    assert [h[0] for h in D.NOVA_HOSTIT] == ["novacache", "nova"]
    assert D.NOVA_HOSTIT[0][1].startswith("https://lk-cache-service-nova-production-")
    assert D.NOVA_HOSTIT[1][1].startswith("https://lk-nova-production-")
    assert all(o.startswith("https://") and o.endswith(".swedencentral-01.azurewebsites.net/") for _, o in D.NOVA_HOSTIT)
    hostit = dict(D.NOVA_HOSTIT)
    nimet = [f"{e}_{k}" for e, k, _, _, _ in D.NOVA_KOKEET + D.NOVA_KETJU]
    assert len(nimet) == len(set(nimet)) and all(re.match(r"^\w{1,40}$", n) for n in nimet)
    assert all(e in hostit for e, *_ in D.NOVA_KOKEET) and {e for e, *_ in D.NOVA_KOKEET} == set(hostit)
    mylk = {"ocp-apim-subscription-key": None, "Accept": "application/json"}
    assert ("novacache", "rakenne_false", "users/user/{userid}/structure/false", mylk, True) in D.NOVA_KOKEET
    assert ("novacache", "rakenne_false_apim", "users/user/{userid}/structure/false", {}, True) in D.NOVA_KOKEET
    o = D.koe_otsakkeet(D.LK_OTSAKKEET, mylk)
    assert o["Accept"] == "application/json" and o["api-version"] == "1" and o["User-Agent"] == "MyLk"
    assert "ocp-apim-subscription-key" not in {k.lower() for k in o}
    assert D.nova_polku("auth/auth/user", None) == "auth/auth/user"
    assert D.nova_polku("realestate/realestates/{kohde}/zones", "u", None) is None
    assert D.nova_polku("realestate/realestates/{kohde}/zones", None, "a/b") == "realestate/realestates/a%2Fb/zones"
    assert D.nova_polku("service/users/user/{userid}/structure/1", None) is None
    assert D.nova_polku("service/users/user/{userid}/structure/1", "a/b?c") == "service/users/user/a%2Fb%3Fc/structure/1"
    o = D.koe_otsakkeet(D.LK_OTSAKKEET, {"ocp-apim-subscription-key": None})
    assert "ocp-apim-subscription-key" not in {k.lower() for k in o}


def test_nova_kokeet_kirjaavat_vain_koodit_ja_muodon():
    f = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "hallinta.py").read_text(encoding="utf-8")
    i = f.index("# 🔬 Vaihe D: uuden alustan (nova) kokeet")
    lohko = f[i:f.index("nuid = p = kohde = None", i)]
    assert "kokeet[nimi] = r.status" in lohko and "nova[nimi] = rakenne_muoto(r.content_type, rd, ok)" in lohko and "rd = None" in lohko
    assert "for etuliite, koe, polku, muutos, on_rakenne in NOVA_KOKEET + NOVA_KETJU:" in lohko and "timeout=nova_aika" in lohko
    assert 'osoite, nimi = hostit[etuliite], f"{etuliite}_{koe}"' in lohko and "istunto.get(osoite + p," in lohko
    assert "await r.text()" not in lohko and "await r.read()" not in lohko and "_LOGGER" not in lohko
    assert 'tulos["nova"] = nova or None' in f


def _jwt(claimit):
    import base64 as b
    osa = lambda d: b.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{osa({'alg': 'RS256'})}.{osa(claimit)}.allekirjoitus"


def test_tfp_ja_oid_vertailu_vain_totuusarvoina():
    mylk = D.jwt_kuvaus(_jwt({"tfp": "B2C_1_login_myLK_user", "oid": "g-1", "sub": "g-1", "exp": 3600, "iat": 0}))
    assert mylk["tfp_mylk"] is True and mylk["oid_on_sub"] is True
    link2 = D.jwt_kuvaus(_jwt({"tfp": "B2C_1_muu", "sub": "g-1", "exp": 3600, "iat": 0}))
    assert link2["tfp_mylk"] is False and link2["oid_on_sub"] is False
    assert D.jwt_kuvaus(_jwt({"oid": "a", "sub": "b"}))["oid_on_sub"] is False
    assert "g-1" not in json.dumps({k: v for k, v in mylk.items() if k in ("tfp_mylk", "oid_on_sub")})


# ── Vaihe E (koti 10, 19.12.2026): kohdelista novasta ja ketjukokeet ────────────────────────────────────────────────────────
def test_kohdelista_ensin_ja_ketju():
    assert D.NOVA_KOKEET[0][:3] == ("nova", "realestates", "realestate/realestates")
    assert ("nova", "kohde_zones", "realestate/realestates/{kohde}/zones") == D.NOVA_KETJU[0][:3]
    assert all("{kohde}" in k[2] for k in D.NOVA_KETJU) and not any("{kohde}" in k[2] for k in D.NOVA_KOKEET)


def test_kohde_id_vain_tunnisteen_muotoinen():
    g = "0f8e2a1c-1111-2222-3333-444455556666"
    assert D.kohde_id([{"realestateId": g, "name": "Koti"}]) == g
    assert D.kohde_id({"realestates": [{"id": g}]}) == g
    assert D.kohde_id([{"id": "x@y.fi"}]) is None and D.kohde_id([{"id": "../x"}]) is None
    assert D.kohde_id([]) is None and D.kohde_id(None) is None and D.kohde_id([{"name": "a"}]) is None


def test_ketju_ei_palauta_kohteen_idta():
    f = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "hallinta.py").read_text(encoding="utf-8")
    i = f.index("# 🔬 Vaihe D: uuden alustan (nova) kokeet")
    lohko = f[i:f.index("nuid = p = kohde = None", i) + 30]
    assert 'if kohde is None and r.status == 200 and koe.startswith("realestates"):' in lohko and "kohde = kohde_id(rd)" in lohko
    assert 'kokeet["nova_kohde_id_loytyi"] = 1 if kohde else 0' in lohko and "nuid = p = kohde = None" in lohko
    assert "nova[nimi] = kohde" not in lohko and "kokeet[nimi] = kohde" not in lohko


# ── Koti 10 (19.12.2026): uusi alusta tulkintana ─────────────────────────────────────────────────────────────────────────────
def test_tulkinta_uusi_alusta_kun_novacache_loytaa_kohteen():
    loytyi = {"novacache_rakenne_false": {"tulos": "loytyi", "pituus": 1}, "nova_auth_user": None}
    assert D.tarkenna_tulkinta({"tulkinta": "token_hylatty", "nova": loytyi})["tulkinta"] == "uusi_alusta"
    assert D.tarkenna_tulkinta({"tulkinta": "token_hylatty", "nova": {"x": {"tulos": "tyhja"}}})["tulkinta"] == "token_hylatty"
    assert D.tarkenna_tulkinta({"tulkinta": "token_hylatty", "nova": None})["tulkinta"] == "token_hylatty"
    assert D.tarkenna_tulkinta({"tulkinta": "salasana_hylatty", "nova": loytyi})["tulkinta"] == "salasana_hylatty"
    assert D.tarkenna_tulkinta({"tulkinta": "toimii", "nova": loytyi})["tulkinta"] == "toimii"


def test_tulkinta_tarkennetaan_molemmissa_paluissa():
    f = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "hallinta.py").read_text(encoding="utf-8")
    assert 'return {"lk": tarkenna_tulkinta({**laajenna(' in f
    assert 'tulos["nova"] = nova or None\n        tulos["kulutus"] = kulutus or None\n        tarkenna_tulkinta(tulos)' in f


# ── 💧 Vaihe F: kulutuksen ja mittauksen muoto ilman arvoja ──
def test_kulutus_muoto_ei_arvoja_vain_nimet_ja_tyypit():
    rivit = [{"ts": 1766300000123, "type": "consumption", "value": 123.456}, {"ts": 1766303600123, "type": "consumption", "value": 7}]
    m = D.kulutus_muoto("application/json", rivit, True)
    assert m["pituus"] == 2 and m["kentat"] == {"ts": "int", "type": "str", "value": "float"} and m["type_nimet"] == ["consumption"] and m["value_luku"] is True
    s = json.dumps(m)
    assert "123.456" not in s and "1766300000123" not in s


def test_kulutus_muoto_tyhja_ja_olio_ja_epailyttava_type():
    assert D.kulutus_muoto("application/json", [], True)["tulos"] == "tyhja"
    o = D.kulutus_muoto("application/json", {"volumeTotal": 5, "valveState": "open", "leak": {"a": 1}}, True)
    assert o["tyyppi"] == "olio" and o["kentat"] == {"leak": "dict", "valveState": "str", "volumeTotal": "int"}
    m = D.kulutus_muoto("application/json", [{"type": "salainen@example.com", "value": 1}, {"type": "Hour", "value": "x"}], True)
    assert m["type_nimet"] == ["Hour"] and m["value_luku"] is False        # sähköpostimuotoinen tyyppi ei pääse tulokseen


def test_kulutus_kokeet_vain_get_polut_ja_sarja_koodattu():
    ko = D.kulutus_kokeet("AB/12 3", 1766300000)
    nimet = [k[0] for k in ko]
    assert nimet[0] == "mittaus" and "kulutus_iso_paiva" in nimet and "kulutus_epoch_s" in nimet and "kulutus_epoch_ms" in nimet
    assert all("AB%2F12%203" in k[2] and "AB/12" not in k[2] for k in ko)
    assert all(k[1] in ("novacache", "novacontrol", "link2") for k in ko)
    iso = next(k for k in ko if k[0] == "kulutus_iso_paiva")[3]
    assert iso["from"] < iso["to"] and re.fullmatch(r"\d{4}-\d{2}-\d{2}", iso["from"])
    s = next(k for k in ko if k[0] == "kulutus_epoch_s")[3]
    assert int(s["to"]) - int(s["from"]) == 3 * 86400


def test_kulutuskokeet_hallinnassa_ei_palauta_sarjaa_ja_lukee_koordinaattorista():
    h = (JUURI / "hallinta.py").read_text()
    a = h.index("async def _lk_kulutuskokeet")
    runko = h[a:h.index("\n    async def ", a + 10)]
    assert '"valveState" in mitt' in runko and "ulos[nimi] = {\"status\": r.status, \"muoto\": kulutus_muoto(" in runko and "sarja = None\n        return ulos" in runko
    assert "ulos[nimi] = {\"status\": None, \"muoto\": None}" in runko
    assert 'tulos["kulutus"] = kulutus or None' in h and "self._lk_kulutuskokeet(istunto, aiohttp, otsakkeet" in h


def test_sarja_mittauksista_kun_koordinaattorilla_ei_dataa():
    """Niko 21.12.2026 klo 21.35: LK-integraatio ei käynnissä → koordinaattorilla ei cubic_devices → «sarjanumero puuttuu», vaikka novacachen
    measurements-lista löytää laitteen. Sarja (kentät identity/measurements/deviceType…) poimitaan listasta; arvo vain polkuun, ei tulokseen."""
    L = D
    arc = {"identity": "ARC-1", "deviceType": "arc", "measurements": {"battery": 90}}
    cs = {"identity": "CS-001", "deviceType": "cubicsecure", "measurements": {"valveState": "open", "waterPressure": 4}}
    assert L.sarja_mittauksista([arc, cs]) == "CS-001"                   # yksi cubicsecure → sen tunniste
    assert L.sarja_mittauksista({"items": [arc, cs]}) == "CS-001"        # lista olion sisällä
    assert L.sarja_mittauksista([arc]) is None                           # väärä tyyppi → ei arvata
    assert L.sarja_mittauksista([]) is None and L.sarja_mittauksista(None) is None and L.sarja_mittauksista("x") is None
    assert L.sarja_mittauksista([cs, dict(cs, identity="CS-002")]) is None   # kaksi cubicsecurea → ei yksiselitteinen
    assert L.sarja_mittauksista([dict(cs, identity="väärä/polku?x")]) is None   # ei tunnisteen muotoinen → ei polkuun
    assert L.sarja_mittauksista([{"deviceType": "cubicsecure", "realestateMachineId": "M-9"}]) == "M-9"


def test_hallinta_kayttaa_mittauksista_poimittua_sarjaa():
    h = (JUURI / "hallinta.py").read_text()
    a = h.index("async def _lk_diagnoosi")
    runko = h[a:h.index("\n    async def ", a + 10)]
    assert 'sarja_mittauksista(rd)' in runko and 'sarja_ennalta=nova_sarja' in runko
    k = h[h.index("async def _lk_kulutuskokeet"):]
    k = k[:k.index("\n    async def ", 10)]
    assert "sarja_ennalta=None" in k and "if not sarja and sarja_ennalta:" in k


def test_verkkovirhe_kertoo_vaiheen_ja_keston():
    """Niko 21.12.2026 klo 19.29: «LK:n palveluun ei saatu yhteyttä» ilman syytä. Tulos kertoo virheen luokan, vaiheen ja keston (ei osoitetta, ei tokenia)."""
    h = (JUURI / "hallinta.py").read_text()
    a = h.index("async def _lk_diagnoosi")
    runko = h[a:h.index("\n    async def ", a + 10)]
    assert 'vaihe, alku = "kirjautuminen", time.monotonic()' in runko
    assert '"verkkovirhe": type(e).__name__' in runko and '"verkkovirhe_vaihe": vaihe, "kesto_s": int(time.monotonic() - alku)' in runko
    assert 'vaihe = "kayttaja"' in runko and 'vaihe = "nova"' in runko


def test_kayttajahaun_aikakatkaisu_saa_oman_tulkinnan():
    """Niko 21.12.2026 klo 22.01: kirjautuminen 200, käyttäjähaku TimeoutError 27 s → tulos ei ollut tunnettu tilanne."""
    t = D.merkitse_kayttajavirhe({"tulkinta": "muu"}, "TimeoutError", 27)
    assert t == {"tulkinta": "kayttaja_aikakatkaisu", "verkkovirhe": "TimeoutError", "verkkovirhe_vaihe": "kayttaja", "kesto_s": 27}
    assert D.merkitse_kayttajavirhe({"tulkinta": "muu"}, "ClientConnectionError", 3)["tulkinta"] == "kayttaja_yhteys"
    assert D.merkitse_kayttajavirhe({"tulkinta": "uusi_alusta"}, "TimeoutError", 27)["tulkinta"] == "uusi_alusta"


def test_kayttajahaun_aikakatkaisu_ei_kaada_muita_kokeita():
    h = (JUURI / "hallinta.py").read_text()
    a = h.index("async def _lk_diagnoosi")
    runko = h[a:h.index("\n    async def ", a + 10)]
    assert "except (asyncio.TimeoutError, aiohttp.ClientError) as e:\n                    kayttaja_virhe" in runko
    assert "if k_status != 200 and token and not kayttaja_virhe:" in runko
    assert "if k_status != 200 and token and not kayttaja_virhe else None" in runko
    assert "merkitse_kayttajavirhe(tulos, kayttaja_virhe, kayttaja_kesto)" in runko
