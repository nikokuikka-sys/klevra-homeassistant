"""🔑 HALTUUNOTON OMISTAJA JA SEN SALASANAN PALAUTUS (1.87.0, HALLINTA 66; versio Home 1:ltä ennen julkaisua).

[Niko 17.12.2026, build 1121: haltuunotossa kopioitu salasana ei kelvannut (kilpatilanne sovelluksessa, korjattu
 klevra-home #672). Home 1: palautus sovelluksesta, mutta VAIN käyttäjälle, jonka sovellus loi haltuunotossa.]

Kaksi osaa:
 1. MERKINTÄ: POST /api/klevra/haltuunotto. 🔴 Vaatii HA:n oman tunnistautumisen (requires_auth), ja merkityksi tulee AINA
    kutsuja itse, ei rungosta luettu id. Kutsujan on oltava aktiivinen omistaja. Käytännössä sen voi tehdä vain puhelin, jolla on
    haltuunotossa saatu omistajan token (lähiverkossa). Klevran palvelin ei voi merkitä ketään.
    Jos merkitty käyttäjä on jo olemassa ja on eri, merkintää ei vaihdeta (409).
 2. TOIMINTO `omistaja_salasana_aseta {salasana}`: asettaa uuden salasanan VAIN merkitylle käyttäjälle. Toiminto ei ota
    käyttäjän id:tä, joten palvelin ei voi valita kohdetta. Ilman merkintää → `haltuunotto_ei_merkitty`.
🔴 Salasana ei palaa tulokseen eikä mene lokiin. Sovellus tallentaa sen avainnippuun ennen pyyntöä.
"""

POLKU = "/api/klevra/haltuunotto"
VARASTO = "klevra.haltuunotto"
NAKYMA_AVAIN = "klevra_haltuunotto_nakyma"


class HaltuunottoVirhe(Exception):
    pass


def voi_merkita(kutsuja, nykyinen_id, nykyinen_olemassa: bool) -> str:
    """Puhdas päätös merkinnästä. Palauttaa "merkitse" / "sama" tai nostaa HaltuunottoVirheen syykoodilla."""
    if kutsuja is None or getattr(kutsuja, "system_generated", False):
        raise HaltuunottoVirhe("ei_kayttajaa")
    if not getattr(kutsuja, "is_owner", False) or not getattr(kutsuja, "is_active", False):
        raise HaltuunottoVirhe("ei_omistaja")
    if nykyinen_id and nykyinen_id == kutsuja.id:
        return "sama"
    if nykyinen_id and nykyinen_olemassa:
        raise HaltuunottoVirhe("jo_merkitty")
    return "merkitse"


def kohde(user, merkitty_id):
    """Puhdas tarkistus salasanan vaihdon kohteelle. Palauttaa käyttäjän tai nostaa HaltuunottoVirheen."""
    if not merkitty_id:
        raise HaltuunottoVirhe("haltuunotto_ei_merkitty")
    if user is None or user.id != merkitty_id:
        raise HaltuunottoVirhe("kayttaja_ei_loydy")
    if not getattr(user, "is_owner", False) or getattr(user, "system_generated", False):
        raise HaltuunottoVirhe("ei_haltuunoton_omistaja")
    return user


def kayttajatunnus(user, provider_tyyppi: str):
    """Käyttäjän tunnus annetulla tunnistautujalla (homeassistant) tai None."""
    for c in getattr(user, "credentials", None) or []:
        if c.auth_provider_type == provider_tyyppi:
            return (c.data or {}).get("username")
    return None


def varasto(hass):
    from homeassistant.helpers.storage import Store

    return Store(hass, 1, VARASTO)


async def merkitty_id(hass):
    d = await varasto(hass).async_load() or {}
    return str(d.get("kayttaja_id") or "") or None


def rekisteroi(hass) -> None:
    """Rekisteröi merkintänäkymän kerran per käynnistys."""
    if hass.data.get(NAKYMA_AVAIN):
        return
    from homeassistant.components.http import HomeAssistantView

    class HaltuunottoNakyma(HomeAssistantView):
        url = POLKU
        name = "api:klevra:haltuunotto"
        requires_auth = True  # 🔴 HA:n oma tunnistautuminen: merkitään kutsuja, ei rungon id:tä

        async def post(self, request):
            h = request.app["hass"]
            kutsuja = request.get("hass_user")
            nykyinen = await merkitty_id(h)
            olemassa = bool(nykyinen) and (await h.auth.async_get_user(nykyinen)) is not None
            try:
                paatos = voi_merkita(kutsuja, nykyinen, olemassa)
            except HaltuunottoVirhe as e:
                return self.json({"ok": False, "syy": str(e)}, status_code=409 if str(e) == "jo_merkitty" else 403)
            if paatos == "merkitse":
                await varasto(h).async_save({"kayttaja_id": kutsuja.id})
            return self.json({"ok": True, "merkitty": True})

    hass.http.register_view(HaltuunottoNakyma())
    hass.data[NAKYMA_AVAIN] = True
