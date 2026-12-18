"""🩺 LK Systems -diagnostiikka (Home 1 18.12.2026, Niko hyväksyi Klevran oman LK-integraation, vaihe 1).

Siskon Pi:ssä ha-lksystems 1.1.0: POST auth/auth/login → 200, heti GET auth/auth/user → 401, joka kerta. Epäily: login-vastauksessa
ei ole `accessToken`-kenttää (kirjasto lähettää silloin «Bearer None»), tai token on eri kentässä tai muodossa.

Tämä toiminto toistaa samat kaksi kutsua kodin omilla myLK-tunnuksilla (luetaan lksystems-config-entrystä, eivät lähde kodista)
ja palauttaa VAIN rakenteen: HTTP-tilakoodit, vastausten avainten NIMET, onko accessToken tyhjä ja onko se JWT-muotoinen.
🔴 Ei koskaan arvoja, tunnuksia, sähköpostia eikä tokeneita: tulos kulkee palvelimen kautta sovellukseen ja muutoslokiin.

Puhtaat apufunktiot testataan ilman Home Assistantia (`tests/test_lkdiagnoosi.py`).
"""
import re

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
