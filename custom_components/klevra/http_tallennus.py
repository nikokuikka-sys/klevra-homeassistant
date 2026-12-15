"""🌐 ETÄYHTEYDEN HTTP-ASETUS HOME ASSISTANTIN UUDESSA MALLISSA (1.33.0). [Rukotie 15.12.2026, HA 2026.12.2]

Home Assistant siirsi `http:`-asetukset configuration.yaml:sta omaan tallennukseensa (Asetukset → Järjestelmä →
Verkko). YAML luetaan enää kerran (siirto), sen jälkeen se ohitetaan, ja HA näyttää korjausilmoituksen
«HTTP YAML configuration is ignored after migration». Uusi asetus otetaan käyttöön KOEKÄYTTÖNÄ (`pending`):
jos sitä ei vahvisteta (`promote`) viidessä minuutissa, HA palauttaa vanhan ja käynnistyy uudelleen.

Mitattu Rukotiessa: silta 1.28.0 kirjoitti YAML-lohkon, HA siirsi sen koekäyttöön, kukaan ei vahvistanut, ja viiden
minuutin päästä välityspalvelinasetus palautui. Tunneli nousi, mutta HA hylkäsi sen pyynnöt («Ei yhteyttä»).

Tämä moduuli:
  · `varmista(hass)`  lukee voimassa olevan (`stable`) asetuksen, lisää vain etäyhteyden tarvitsemat kentät ja tallentaa
                      sen koekäyttöön. Palauttaa "ok" (jo kunnossa), "odottaa" (tarvitaan uudelleenkäynnistys) tai None
                      (vanha HA ilman uutta mallia → käytetään YAML-polkua).
  · `vahvista(hass)`  HA:n käynnistyttyä: jos koekäytössä on täsmälleen Klevran muutos (stable + etäyhteyden kentät),
                      se vahvistetaan. 🔴 Käyttäjän omaa koekäyttöä ei koskaan vahvisteta.
  · `kunnossa(hass)`  onko käynnissä oleva asetus etäyhteydelle kelpaava.
"""
from __future__ import annotations

import ipaddress
import logging

_LOGGER = logging.getLogger(__name__)

VALIPALVELIN = "172.30.33.0/24"   # Supervisorin lisäosaverkko: tunnelin lisäosa tulee tästä
META = ("created_at", "error", "error_message")
EI_RAJAA = -1                     # HA:n NO_LOGIN_ATTEMPT_THRESHOLD


class Ristiriita(Exception):
    """Käyttäjä on itse kytkenyt X-Forwarded-For-tuen pois: ei muuteta."""


def _kauppa_hakija():
    try:
        from homeassistant.components.http.config import async_get_and_load_store
    except ImportError:
        return None
    return async_get_and_load_store


def ilman_meta(c) -> dict:
    return {k: v for k, v in dict(c or {}).items() if k not in META}


def _verkot(lista) -> list[str]:
    ulos = []
    for p in lista or []:
        try:
            ulos.append(str(ipaddress.ip_network(str(p), strict=False)))
        except ValueError:
            ulos.append(str(p))
    return ulos


def _kattaa(lista) -> bool:
    tarve = ipaddress.ip_network(VALIPALVELIN)
    for p in lista or []:
        try:
            n = ipaddress.ip_network(str(p), strict=False)
        except ValueError:
            continue
        if n.version == tarve.version and tarve.subnet_of(n):
            return True
    return False


def riittaa(conf) -> bool:
    c = dict(conf or {})
    return c.get("use_x_forwarded_for") is True and _kattaa(c.get("trusted_proxies"))


def tavoite(conf) -> dict:
    """Voimassa oleva asetus + etäyhteyden kentät. Muut kentät (portti, SSL, CORS…) säilyvät ennallaan.
    Käyttäjän oma kirjautumisraja ja IP-esto säilyvät; raja asetetaan viiteen vain, jos sitä ei ole."""
    c = ilman_meta(conf)
    if c.get("use_x_forwarded_for") is False and "use_x_forwarded_for" in dict(conf or {}) and c.get("trusted_proxies"):
        # Käyttäjä on määrittänyt välityspalvelimet mutta kytkenyt tuen pois: tietoinen valinta.
        raise Ristiriita("use_x_forwarded_for on asetettu pois")
    c["use_x_forwarded_for"] = True
    proksit = _verkot(c.get("trusted_proxies"))
    if not _kattaa(proksit):
        proksit.append(VALIPALVELIN)
    c["trusted_proxies"] = proksit
    if c.get("login_attempts_threshold") in (None, EI_RAJAA):
        c["login_attempts_threshold"] = 5
    c.setdefault("ip_ban_enabled", True)
    return c


def _vertailtava(c) -> dict:
    x = ilman_meta(c)
    if "trusted_proxies" in x:
        x["trusted_proxies"] = sorted(_verkot(x["trusted_proxies"]))
    return {k: (str(getattr(v, "value", v)) if k == "ssl_profile" else v) for k, v in x.items()}


def on_klevran_muutos(stable, pending) -> bool:
    """Onko koekäytössä täsmälleen Klevran muutos (stable + etäyhteyden kentät), ei mitään muuta."""
    if not pending:
        return False
    try:
        return _vertailtava(tavoite(stable)) == _vertailtava(pending)
    except Ristiriita:
        return False


async def varmista(hass) -> str | None:
    hae = _kauppa_hakija()
    if hae is None:
        return None
    kauppa = await hae(hass)
    if riittaa(kauppa.stable):
        return "ok"
    pending = kauppa.pending
    if pending and not pending.get("error") and on_klevran_muutos(kauppa.stable, pending):
        if str(getattr(kauppa.active_config_type, "value", kauppa.active_config_type)) == "pending":
            # Muutos on jo käytössä tällä käynnistyksellä: vahvistetaan heti, ettei HA palauta sitä.
            await kauppa.async_promote_pending()
            _LOGGER.info("Klevra-etäyhteys: http-asetus vahvistettu (oli koekäytössä)")
            return "ok"
        return "odottaa"
    uusi = tavoite(kauppa.stable)  # nostaa Ristiriita
    from homeassistant.components.http.config import HTTP_STORAGE_SCHEMA

    uusi = dict(HTTP_STORAGE_SCHEMA(uusi))
    await kauppa.async_set_pending({**uusi, "created_at": None, "error": None, "error_message": None})
    _LOGGER.info("Klevra-etäyhteys: http-asetus koekäyttöön, uudelleenkäynnistys ottaa sen käyttöön")
    return "odottaa"


async def vahvista(hass) -> bool:
    """Kutsutaan HA:n käynnistyttyä. Vahvistaa vain Klevran oman, nyt käytössä olevan ja virheettömän muutoksen."""
    hae = _kauppa_hakija()
    if hae is None:
        return False
    kauppa = await hae(hass)
    pending = kauppa.pending
    if (not pending or pending.get("error")
            or str(getattr(kauppa.active_config_type, "value", kauppa.active_config_type)) != "pending"
            or not on_klevran_muutos(kauppa.stable, pending)):
        return False
    await kauppa.async_promote_pending()
    _LOGGER.info("Klevra-etäyhteys: http-asetus vahvistettu, HA ei palauta sitä")
    return True


async def kunnossa(hass) -> bool | None:
    """Käynnissä oleva asetus kelpaa etäyhteydelle? None = vanha HA (käytä YAML-tarkistusta)."""
    hae = _kauppa_hakija()
    if hae is None:
        return None
    kauppa = await hae(hass)
    kaytossa = kauppa.pending if str(getattr(kauppa.active_config_type, "value", kauppa.active_config_type)) == "pending" else kauppa.stable
    return riittaa(kaytossa)
