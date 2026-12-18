"""🔑 SOVELLUSTUNNUS (application_credentials) OAuth2-integraatioille [Niko 18.12.2026: ViCare «missing_credentials», vaihtoehto A; HALLINTA 76].

ViCare (ja vastaavat OAuth2-integraatiot) keskeytyvät `missing_credentials`-virheeseen, kun HA:n Sovellustunnukset on tyhjä. Klevra syöttää
Client ID:n puhelimesta ilman, että käyttäjän pitää avata HA:ta: `sovellustunnus_aseta {domain, client_id}`.

🔴 Rajat: vain `KOHTEET`-taulukon integraatiot (nyt vicare). Vain Client ID: ViCare käyttää PKCE:tä eikä secretiä, joten secret on tyhjä
(`KOHTEET[...]["secret"]` = False; jos integraatio vaatisi secretin, riviä ei lisätä ennen kuin sen käsittely on päätetty). Client ID ei ole
salaisuus, mutta ei kokonaisena lokiin eikä vastaukseen: vastaus kertoo vain neljä viimeistä merkkiä. Sama domain + sama tunnus on idempotentti.
Puhtaat funktiot (`kohde`, `tarkista_client_id`, `maski`) ovat testattavissa ilman Home Assistantia.
"""
from __future__ import annotations

import re

# domain → { nimi, secret: vaaditaanko Client Secret (False = tyhjä) }
KOHTEET = {
    "vicare": {"nimi": "ViCare", "secret": False},
}

_CLIENT_ID = re.compile(r"^[A-Za-z0-9._~\-]{8,128}$")


class SovellustunnusVirhe(Exception):
    """Syykoodi on viesti (sovellus näyttää sen suomeksi)."""


def kohde(domain):
    d = str(domain or "").strip().lower()
    if d not in KOHTEET:
        raise SovellustunnusVirhe("sovellustunnus_ei_tuettu")
    return d


def tarkista_client_id(arvo):
    """Client ID siistittynä tai SovellustunnusVirhe. Ei välilyöntejä, ei lainausmerkkejä, 8–128 merkkiä."""
    if not isinstance(arvo, str):
        raise SovellustunnusVirhe("client_id_puuttuu")
    a = arvo.strip()
    if not a:
        raise SovellustunnusVirhe("client_id_puuttuu")
    if not _CLIENT_ID.match(a):
        raise SovellustunnusVirhe("client_id_virheellinen")
    return a


def maski(client_id):
    """Vain neljä viimeistä merkkiä (vastaukseen ja lokiin)."""
    c = str(client_id or "")
    return "…" + c[-4:] if len(c) >= 8 else ""


async def aseta(hass, domain, client_id, varasto):
    """Lisää tunnuksen HA:n Sovellustunnuksiin. `varasto`: {domain: client_id} Klevran muistista (idempotenssi, vain muistiin kirjattu).

    Palauttaa {domain, client_id_loppu, lisatty}; lisatty=False = sama tunnus oli jo lisätty."""
    d = kohde(domain)
    c = tarkista_client_id(client_id)
    if varasto.get(d) == c:
        return {"domain": d, "client_id_loppu": maski(c), "lisatty": False}
    from homeassistant.components.application_credentials import ClientCredential, async_import_client_credential
    from homeassistant.setup import async_setup_component

    if not await async_setup_component(hass, "application_credentials", {}):
        raise SovellustunnusVirhe("sovellustunnukset_ei_kaytossa")
    await async_import_client_credential(hass, d, ClientCredential(c, "", name="Klevra Home"))
    varasto[d] = c
    return {"domain": d, "client_id_loppu": maski(c), "lisatty": True}
