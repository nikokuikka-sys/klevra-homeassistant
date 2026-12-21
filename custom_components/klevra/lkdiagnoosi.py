"""🩺 LK Systems -diagnostiikka (Home 1 18.12.2026, Niko hyväksyi Klevran oman LK-integraation, vaihe 1).

Siskon Pi:ssä ha-lksystems 1.1.0: POST auth/auth/login → 200, heti GET auth/auth/user → 401, joka kerta. Epäily: login-vastauksessa
ei ole `accessToken`-kenttää (kirjasto lähettää silloin «Bearer None»), tai token on eri kentässä tai muodossa.

Tämä toiminto toistaa samat kaksi kutsua kodin omilla myLK-tunnuksilla (luetaan lksystems-config-entrystä, eivät lähde kodista)
ja palauttaa VAIN rakenteen: HTTP-tilakoodit, vastausten avainten NIMET, onko accessToken tyhjä ja onko se JWT-muotoinen.
🔴 Ei koskaan arvoja, tunnuksia, sähköpostia eikä tokeneita: tulos kulkee palvelimen kautta sovellukseen ja muutoslokiin.

Puhtaat apufunktiot testataan ilman Home Assistantia (`tests/test_lkdiagnoosi.py`).
"""
import base64
import json
import re
from urllib.parse import quote

LK_PERUSOSOITE = "https://link2.lk.nu/"
# Samat otsakkeet kuin ha-lksystems 1.1.0 (pylksystems `_get_headers`): julkinen sovellusavain, ei käyttäjän tieto.
LK_OTSAKKEET = {
    "content-type": "application/json",
    "api-version": "1",
    "Accept": "application/json, application/xml, text/plain, text/html, *.*",
    "User-Agent": "MyLk",
    "ocp-apim-subscription-key": "d2d308826cd14e7d92660b28bc7d859c",
}
AVAIN_KATTO = 30
_JWT = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*$")


def avaimet(data):
    """Vastauksen avainten nimet (ei arvoja), enintään 30, tai tyyppinimi, jos vastaus ei ole olio."""
    if isinstance(data, dict):
        return sorted(str(k)[:40] for k in list(data.keys())[:AVAIN_KATTO])
    if data is None:
        return None
    return type(data).__name__


def token_kuvaus(arvo):
    """Tokenin muoto ilman sisältöä: {tyhja, jwt, pituusluokka}."""
    if not isinstance(arvo, str) or not arvo.strip():
        return {"tyhja": True, "jwt": False, "pituus": 0}
    p = len(arvo)
    return {"tyhja": False, "jwt": bool(_JWT.match(arvo.strip())), "pituus": 0 if p == 0 else (1 if p < 100 else (2 if p < 1000 else 3))}


def tiivista(login_status, login_data, kayttaja_status, kayttaja_data):
    """Koko tulos ilman arvoja."""
    token = login_data.get("accessToken") if isinstance(login_data, dict) else None
    ulos = {
        "login_status": login_status,
        "login_avaimet": avaimet(login_data),
        "access_token": token_kuvaus(token),
        "refresh_token": token_kuvaus(login_data.get("refreshToken") if isinstance(login_data, dict) else None)["tyhja"] is False,
        "kayttaja_status": kayttaja_status,
        "kayttaja_avaimet": avaimet(kayttaja_data),
        "userid_loytyi": bool(isinstance(kayttaja_data, dict) and kayttaja_data.get("userId")),
    }
    # Tulkinta suomeksi sovellukselle (ei arvoja).
    if login_status == 401:
        ulos["tulkinta"] = "salasana_hylatty"
    elif login_status == 200 and ulos["access_token"]["tyhja"]:
        ulos["tulkinta"] = "token_puuttuu"
    elif login_status == 200 and kayttaja_status == 401:
        ulos["tulkinta"] = "token_hylatty"
    elif login_status == 200 and kayttaja_status == 200 and ulos["userid_loytyi"]:
        ulos["tulkinta"] = "toimii"
    else:
        ulos["tulkinta"] = "muu"
    return ulos


# ── Vaihe A (Home 4 18.12.2026, klevra-home docs/suunnitelmat/lk-korjaus-1218.md): MIKSI link2 hylkää tokenin ────────────────────
# Nikon tulos 200 / 401 / JWT: kirjautuminen onnistuu ja token on JWT, mutta auth/auth/user hylkää sen. Lisätään (EI tokenia, EI henkilötietoja):
#  1. 401-vastauksen problem+json: title, status, type, detail (katkaistu, sähköpostit ja GUIDit peitetty),
#  2. JWT:n header ja claimit ilman allekirjoitusta: alg, typ, iss, aud, scp/scope, azp, exp−iat sekunteina ja claimien NIMET,
#  3. vertailukokeet samalla tokenilla: api-version 2, ilman User-Agentia, polku auth/user → kunkin HTTP-koodi.
TEKSTI_KATTO = 200
ARVO_KATTO = 120
_SPOSTI = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_GUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_PITKA = re.compile(r"[A-Za-z0-9_\-.]{40,}")  # token- tai tunnistemainen merkkijono (esim. JWT:n osa) → peitetään
# Claimit, joiden ARVO kertoo syyn (palvelun osoite, kohde, oikeudet). Muista vain nimi: sub, oid, email, name ym. ovat henkilötietoa.
MYLK_TFP = "B2C_1_login_myLK_user"
ARVO_CLAIMIT = ("iss", "aud", "scp", "scope", "azp", "ver", "tfp", "typ")
# Vertailukokeet: (nimi, polku, otsakemuutos). Otsakemuutos None = otsake pois.
KOKEET = (
    ("api_versio_2", "auth/auth/user", {"api-version": "2"}),
    ("ilman_user_agent", "auth/auth/user", {"User-Agent": None}),
    ("polku_auth_user", "auth/user", {}),
)


def peita(teksti, katto=TEKSTI_KATTO):
    """Sähköpostit, GUIDit ja pitkät tunnistemaiset merkkijonot peitetään, ja teksti katkaistaan. Muu kuin teksti → None."""
    if teksti is None:
        return None
    if not isinstance(teksti, (str, int, float)):
        return type(teksti).__name__
    t = _SPOSTI.sub("<sposti>", str(teksti))
    t = _GUID.sub("<guid>", t)
    t = _PITKA.sub("<pitka>", t)
    return t[:katto]


def ongelma(data):
    """401-vastauksen problem+json (RFC 7807) ilman henkilötietoja: title, status, type, detail. Ei oliota → None."""
    if not isinstance(data, dict):
        return None
    ulos = {}
    for k in ("title", "status", "type", "detail"):
        if k in data:
            ulos[k] = data[k] if k == "status" and isinstance(data[k], int) else peita(data[k])
    # Muiden kenttien NIMET (esim. traceId, errors) – arvot voivat sisältää tunnisteita.
    muut = sorted(str(k)[:40] for k in list(data.keys())[:AVAIN_KATTO] if k not in ("title", "status", "type", "detail"))
    if muut:
        ulos["muut_avaimet"] = muut
    return ulos


def _b64json(osa):
    try:
        raaka = base64.urlsafe_b64decode(osa + "=" * (-len(osa) % 4))
        d = json.loads(raaka.decode("utf-8"))
    except Exception:  # noqa: BLE001  ei JSONia: muoto kerrotaan None:lla, ei sisältöä
        return None
    return d if isinstance(d, dict) else None


def _claim_arvo(v):
    if isinstance(v, list):
        return [peita(x, ARVO_KATTO) for x in v[:10]]
    return peita(v, ARVO_KATTO)


# ── Vaihe B (Home 1 19.12.2026, koti 10): kirjautuminen 200, auth/auth/user 401 kaikilla kokeilla. Klevran LK-haara lukee silloin
# userid:n tokenin claimista. Rakennekoe kertoo, kelpaako sama token palvelukutsuun sillä userid:llä (vain HTTP-koodi).
# Samat claimit samassa järjestyksessä kuin haaran pylksystems.
USERID_CLAIMIT = ("userId", "userid", "sub", "oid")
RAKENNEKOE = "rakenne_tokenin_userid"


def userid_tokenista(token):
    """(claimin nimi, arvo) ensimmäisestä USERID_CLAIMIT-claimista, jonka arvo on ei-tyhjä teksti; muuten None.
    🔴 Arvo on henkilötunniste: sitä käytetään vain rakennekokeen osoitteessa eikä koskaan palauteta tuloksessa."""
    if not isinstance(token, str) or not _JWT.match(token.strip()):
        return None
    c = _b64json(token.strip().split(".")[1])
    if c is None:
        return None
    for nimi in USERID_CLAIMIT:
        v = c.get(nimi)
        if isinstance(v, str) and v:
            return nimi, v
    return None


# 🔬 Vaihe C (Home 1 19.12.2026, koti 10): Klevran LK-haara 1.1.1 kirjautuu, mutta get_user_structure epäonnistuu, vaikka rakennekoe
# antoi 200. Erotellaan: (a) tyhjä lista, (b) Content-Type ei ole JSON (haaran _get käyttää tiukkaa response.json():ia →
# ContentTypeError), (c) muu. 🔴 Vain MUOTO: Content-Typen pääosa, tyyppi, pituus ja avainten NIMET. Ei arvoja.
_CT = re.compile(r"^[a-z0-9.+-]{1,40}/[a-z0-9.+-]{1,60}$")
_JSON_TIUKKA = re.compile(r"^application/(?:[\w.+-]+?\+)?json$")   # aiohttp:n response.json() hyväksyy vain nämä
_NIMI = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,39}$")


def _nimet(d):
    return sorted(k for k in list(d.keys())[:200] if isinstance(k, str) and _NIMI.match(k))[:AVAIN_KATTO]


def rakenne_muoto(content_type, data, jasennetty):
    """Rakennevastauksen muoto ilman arvoja. jasennetty = saatiinko runko JSONina (content_type=None)."""
    ct = (content_type or "").split(";")[0].strip().lower()
    ulos = {
        "content_type": (ct if _CT.match(ct) else "muu") if ct else None,
        "json_tiukka": bool(_JSON_TIUKKA.match(ct)),
        "json": bool(jasennetty),
        "tyyppi": None, "pituus": None, "avaimet": None, "tulos": None, "selite": None,
    }
    if not jasennetty:
        return ulos
    if isinstance(data, list):
        ulos["tyyppi"], ulos["pituus"] = "lista", len(data)
        if not data:
            # Koti 10 (Nikon HA-loki 19.12.): LK vastaa 200 ja tyhjällä listalla käyttäjälle, jota vanha API ei tunne. Todennäköisesti
            # tili on siirretty LK:n uudelle alustalle (viikko 50). «Rakenne 200» ei siis yksin tarkoita, että kutsu onnistui.
            ulos["tulos"] = "tyhja"
            ulos["selite"] = "tyhjä, tili siirretty uudelle alustalle?"
        if data and isinstance(data[0], dict):
            ulos["avaimet"] = _nimet(data[0])
        if data:
            ulos["tulos"] = "loytyi"
    elif isinstance(data, dict):
        ulos["tyyppi"], ulos["pituus"], ulos["avaimet"] = "olio", len(data), _nimet(data)
        ulos["tulos"] = "olio"
    else:
        ulos["tyyppi"] = "muu"
    return ulos


# 🔬 Vaihe D (Home 1 19.12.2026, koti 10): MyLK 92.7 kutsuu Nikon kaappauksen mukaan (vain CONNECT-hostit, ei sisältöä) uutta
# «nova»-hostia, ei link2.lk.nu:ta. Polkuja ei vielä tiedetä, joten kokeillaan vanhan API:n polkuja samalla B2C-tokenilla,
# pylksystemsin otsakkeilla sekä ilman APIM-avainta. 🔴 Vain HTTP-koodit ja rakenteen muoto (rakenne_muoto), ei arvoja.
# Polkulista täydennetään, kun Nikon toinen kaappaus näyttää oikeat polut. {userid} = tokenin claimin userid (koodattuna).
NOVA_HOSTIT = (
    # (nimen etuliite, perusosoite). Nikon kaappaukset 19.12.: cache-service-nova (1.) ja lk-nova-production (2., MyLK:n
    # uudelleenkäynnistyksen jälkeen, todennäköisesti varsinainen API).
    ("novacache", "https://lk-cache-service-nova-production-fqa8abb6hmfbbtew.swedencentral-01.azurewebsites.net/"),
    ("nova", "https://lk-nova-production-awf3e8dthdd6hffj.swedencentral-01.azurewebsites.net/"),
)
# (host-etuliite, nimi, polku, otsakemuutos, onko rakennekutsu). Tulosavain = f"{etuliite}_{nimi}". Otsakkeet ovat aina pylksystemsin
# otsakkeet + «authorization: Bearer <login-token>».
# Nikon SSL-purettu kaappaus 19.12. (novacache, kaikki 200): devices/device/{sarja}/title/…, cubic/secure/{sarja}/measurement/true,
# structure/realestate/{guid}/measurements/false. Vanhan API:n polut ovat samat ilman «service/»-etuliitettä, ja 1/0 → true/false.
# Siksi käyttäjän rakenteen ehdokkaat ovat users/user/{userid}/structure/false|true|1 (vanha: service/users/user/{userid}/structure/1).
# MyLK 92.7:n otsakkeet novacachessa (Nikon kaappaus): api-version 1, User-Agent MyLk, Accept: application/json, Bearer, EI APIM-avainta.
_MYLK = {"ocp-apim-subscription-key": None, "Accept": "application/json"}
# Vaihe E (Nikon kaappaus lk-nova-production purettuna, 19.12.): avauksessa GET realestate/realestates/{guid}/zones → 200, ja
# novacachen ensimmäinen kutsu on structure/realestate/{guid}/title/false. Kohteiden lista on siis todennäköisesti novassa.
# Ehdokkaat ensin. Ketju: kohdelistan 1. alkion id → {kohde}-kokeet (NOVA_KETJU). 🔴 Kohteen id:tä käytetään vain polussa.
NOVA_KOKEET = (
    ("nova", "realestates", "realestate/realestates", _MYLK, True),
    ("nova", "realestates_user", "realestate/realestates/user", _MYLK, True),
    ("nova", "users_me", "users/me", _MYLK, True),
    ("novacache", "rakenne_false", "users/user/{userid}/structure/false", _MYLK, True),
    ("novacache", "rakenne_false_apim", "users/user/{userid}/structure/false", {}, True),
    ("novacache", "rakenne_service", "service/users/user/{userid}/structure/1", _MYLK, True),
    ("novacache", "auth_user", "auth/auth/user", _MYLK, False),
    ("nova", "rakenne_false", "users/user/{userid}/structure/false", _MYLK, True),
    ("nova", "auth_user", "auth/auth/user", _MYLK, False),
)
NOVA_KETJU = (
    ("nova", "kohde_zones", "realestate/realestates/{kohde}/zones", _MYLK, True),
    ("novacache", "kohde_title", "structure/realestate/{kohde}/title/false", _MYLK, True),
    ("novacache", "kohde_measurements", "structure/realestate/{kohde}/measurements/false", _MYLK, True),
)
KOHDE_ID_AVAIMET = ("realestateId", "realEstateId", "realestateGuid", "id", "guid")
_KOHDE_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")


def tarkenna_tulkinta(ulos):
    """Koti 10 (Home 1 19.12.2026): kun vanha API hylkää käyttäjäpyynnön, mutta LK:n uusi pilvialusta (novacache) palauttaa kohteen
    samalla tokenilla, tulkinta ei ole «token hylätty» vaan «tili on uudella alustalla». Klevran LK-versio 1.2.0 osaa sen."""
    nova = ulos.get("nova") or {}
    if ulos.get("tulkinta") in ("token_hylatty", "muu") and any(
            isinstance(m, dict) and m.get("tulos") == "loytyi" for m in nova.values()):
        ulos["tulkinta"] = "uusi_alusta"
    return ulos


def merkitse_kayttajavirhe(ulos, luokka, kesto_s):
    """Käyttäjähaku jäi vastaamatta tai yhteys katkesi: kerrotaan vaihe, luokka ja kesto. Uuden alustan löytö (nova) voittaa
    tulkinnassa, koska se selittää tilanteen; muuten tulkinta nimeää käyttäjähaun eikä jää «muuksi»."""
    ulos["verkkovirhe"], ulos["verkkovirhe_vaihe"], ulos["kesto_s"] = luokka, "kayttaja", kesto_s
    if ulos.get("tulkinta") == "muu":
        ulos["tulkinta"] = "kayttaja_aikakatkaisu" if "timeout" in luokka.lower() else "kayttaja_yhteys"
    return ulos


def kohde_id(data):
    """Kohdelistan (tai olion «realestates»-listan) 1. alkion id, jos se on tunnisteen muotoinen; muuten None.
    🔴 Arvo on tunniste: vain ketjukokeen polkuun, ei koskaan tulokseen."""
    if isinstance(data, dict):
        for k in ("realestates", "realEstates", "items", "data"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return None
    for k in KOHDE_ID_AVAIMET:
        v = data[0].get(k)
        if isinstance(v, str) and _KOHDE_ID.match(v):
            return v
    return None


_SARJA = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")
SARJA_AVAIMET = ("identity", "realestateMachineId", "serialNumber")


def sarja_mittauksista(data):
    """Kohteen mittauslistasta (novacache `structure/realestate/{kohde}/measurements/false`) Cubic Securen tunniste kulutuskokeita varten,
    kun kodin LK-koordinaattorilla ei ole dataa (integraatio ei käynnissä). Vain jos kohteessa on TÄSMÄLLEEN YKSI laite, jonka
    `deviceType` on `cubicsecure`; nolla tai useampi → None (ei arvata). 🔴 Arvo on tunniste: vain kokeen polkuun, ei koskaan tulokseen."""
    if isinstance(data, dict):
        for k in ("items", "data", "devices", "measurements"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
    if not isinstance(data, list):
        return None
    loydetyt = []
    for rivi in data[:200]:
        if not isinstance(rivi, dict) or str(rivi.get("deviceType", "")).lower() != "cubicsecure":
            continue
        for k in SARJA_AVAIMET:
            v = rivi.get(k)
            if isinstance(v, str) and _SARJA.match(v):
                loydetyt.append(v)
                break
        else:
            loydetyt.append(None)
    return loydetyt[0] if len(loydetyt) == 1 else None


def nova_polku(polku, userid, kohde=None):
    """{userid} ja {kohde} korvataan koodatuilla tunnisteilla. Puuttuva tunniste → None (koetta ei tehdä)."""
    for paikka, arvo in (("{userid}", userid), ("{kohde}", kohde)):
        if paikka in polku:
            if not arvo:
                return None
            polku = polku.replace(paikka, quote(arvo, safe=""))
    return polku


def rakenne_polku(userid):
    """Sama palvelukutsu kuin pylksystemsin get_user_structure; tunniste koodataan, jotta se ei muuta polkua."""
    return f"service/users/user/{quote(userid, safe='')}/structure/1"


def jwt_kuvaus(token):
    """JWT:n header ja claimit ILMAN allekirjoitusta ja ilman henkilötietoja. Ei JWT → None.
    🔴 Allekirjoitusosaa ei lueta lainkaan, eikä tokenia tai sen osia palauteta."""
    if not isinstance(token, str) or not _JWT.match(token.strip()):
        return None
    osat = token.strip().split(".")
    h, c = _b64json(osat[0]), _b64json(osat[1])
    ulos = {"header_luettu": h is not None, "claimit_luettu": c is not None}
    if h is not None:
        ulos["alg"] = peita(h.get("alg"), 20)
        ulos["header_avaimet"] = sorted(str(k)[:40] for k in list(h.keys())[:AVAIN_KATTO])
    if c is not None:
        ulos["claim_avaimet"] = sorted(str(k)[:40] for k in list(c.keys())[:AVAIN_KATTO])
        for k in ARVO_CLAIMIT:
            if k in c:
                ulos[k] = _claim_arvo(c[k])
        uid = userid_tokenista(token)
        ulos["userid_claim"] = uid[0] if uid else None
        # 🔬 Vaihe D: MyLK 92.7:n token (Nikon kaappaus) on B2C-käyttäjävirrasta MYLK_TFP, ja siinä oid = sub. Vertailu vain totuusarvoina.
        tfp = c.get("tfp") or c.get("acr")
        ulos["tfp_mylk"] = isinstance(tfp, str) and tfp.lower() == MYLK_TFP.lower()
        ulos["oid_on_sub"] = isinstance(c.get("oid"), str) and c.get("oid") == c.get("sub")
        exp, iat = c.get("exp"), c.get("iat")
        if isinstance(exp, (int, float)) and isinstance(iat, (int, float)):
            ulos["voimassa_s"] = int(exp - iat)
    return ulos


def koe_otsakkeet(perus, muutos):
    """Vertailukokeen otsakkeet: perus + muutos, None poistaa otsakkeen (kirjainkoosta riippumatta)."""
    ulos = dict(perus)
    for k, v in muutos.items():
        for olemassa in [x for x in ulos if x.lower() == k.lower()]:
            del ulos[olemassa]
        if v is not None:
            ulos[k] = v
    return ulos


def laajenna(tulos, token, kayttaja_status, kayttaja_data, kokeet):
    """Vaihe A: problem+json (vain kun käyttäjäpyyntö ei onnistunut), JWT-kuvaus ja kokeiden tilakoodit tulokseen."""
    ulos = dict(tulos)
    if kayttaja_status is not None and kayttaja_status != 200:
        ulos["ongelma"] = ongelma(kayttaja_data)
    ulos["jwt"] = jwt_kuvaus(token)
    ulos["kokeet"] = {str(k): (v if isinstance(v, int) else None) for k, v in (kokeet or {}).items()}
    return ulos


# 💧 Vaihe F (Home 1 21.12.2026, Nikon video LK:n omasta sovelluksesta: kulutuskaavio puuttuu lisäosasta). LK:n OpenAPI-speksin (lk-device-control)
# mukaan `GET cubic/{serial}/consumption?from&to&truncate&timezone` palauttaa listan {ts, type, value}; samalla speksillä on myös
# `cubic/{serial}/measurements/aggregates`. Parametrien muodot ja `type`-arvot eivät ole speksissä, joten kokeillaan muutamaa muotoa ja
# kerrotaan VAIN muoto: tilakoodi, rivimäärä, kenttien nimet ja tyypit, `type`-kentän erilaiset nimet (enintään 10, nimen muotoiset) ja
# mittauksen avainten nimet tyyppeineen. 🔴 Ei lukuarvoja, ei aikaleimoja, ei sarjanumeroita (sarjanumero vain polkuun), ei tokeneita.
KULUTUS_TYYPPI_KATTO = 10


def _tyyppinimi(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, str):
        return "str"
    if v is None:
        return "null"
    return type(v).__name__


def kulutus_muoto(content_type, data, jasennetty):
    """Kulutus- tai mittausvastauksen muoto ilman arvoja: lista → rivimäärä, 1. rivin kenttien nimet ja tyypit, `type`-kentän
    erilaiset nimet; olio → kenttien nimet ja tyypit (mittaus). Muut kentät: vain nimet."""
    ulos = rakenne_muoto(content_type, data, jasennetty)
    ulos.pop("selite", None)
    rivi = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else (data if isinstance(data, dict) else None)
    if rivi is not None:
        ulos["kentat"] = {k: _tyyppinimi(rivi[k]) for k in _nimet(rivi)}
    if isinstance(data, list) and data and all(isinstance(x, dict) for x in data[:500]):
        tyypit = sorted({str(x["type"]) for x in data[:500] if isinstance(x.get("type"), str) and _NIMI.match(x["type"])})
        if tyypit:
            ulos["type_nimet"] = tyypit[:KULUTUS_TYYPPI_KATTO]
        ulos["value_luku"] = all(isinstance(x.get("value"), (int, float)) and not isinstance(x.get("value"), bool) for x in data[:500] if "value" in x) if any("value" in x for x in data[:500]) else None
    return ulos


def kulutus_kokeet(sarja, nyt_s):
    """Kokeiden lista: (nimi, isäntä «novacache»|«novacontrol»|«link2», polku, kyselyparametrit). Vain GET, vain luku.
    from/to eri muodoissa (ISO-päivä, epoch s, epoch ms), koska speksi antaa ne tekstinä; ikkuna 3 vrk."""
    s = quote(sarja, safe="")
    alku, loppu = int(nyt_s) - 3 * 86400, int(nyt_s)
    paiva = lambda t: __import__("datetime").datetime.utcfromtimestamp(t).strftime("%Y-%m-%d")  # noqa: E731
    tz = "Europe/Helsinki"
    return (
        ("mittaus", "novacache", f"cubic/secure/{s}/measurement/true", {}),
        ("kulutus_ilman", "novacontrol", f"cubic/{s}/consumption", {}),
        ("kulutus_iso_paiva", "novacontrol", f"cubic/{s}/consumption", {"from": paiva(alku), "to": paiva(loppu), "truncate": "day", "timezone": tz}),
        ("kulutus_epoch_s", "novacontrol", f"cubic/{s}/consumption", {"from": str(alku), "to": str(loppu), "truncate": "day", "timezone": tz}),
        ("kulutus_epoch_ms", "novacontrol", f"cubic/{s}/consumption", {"from": str(alku * 1000), "to": str(loppu * 1000), "truncate": "hour", "timezone": tz}),
        ("kulutus_link2_iso", "link2", f"control/cubic/{s}/consumption", {"from": paiva(alku), "to": paiva(loppu), "truncate": "day", "timezone": tz}),
        ("aggregaatit_novacontrol", "novacontrol", f"cubic/{s}/measurements/aggregates", {"from": str(alku * 1000), "to": str(loppu * 1000)}),
    )


#: Aikabudjetit (s): koko diagnoosin pitää valmistua ennen kuin sovellus lopettaa odotuksen. Ylittyessä loput kokeet jätetään tekemättä ja tulos kertoo sen.
NOVA_BUDJETTI_S = 40
KULUTUS_BUDJETTI_S = 30


NOVA_CONTROL_OSOITE = ("https://lk-device-control-service-nova-production-gad6c3acaxgjehb9"
                       ".swedencentral-01.azurewebsites.net/")
