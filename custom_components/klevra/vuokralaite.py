"""🏷️ VUOKRALAITTEEN TUNNISTUS HALTUUNOTOLLE (1.84.0, HALLINTA 63; versio Home 1:ltä ennen julkaisua).

[Niko 17.12.2026 Home 1:n kautta: «miten käyttöönotto toimii vuokralaitteella ensimmäisellä kerralla?»]
Vuokralaite on onboardattu tehtaalla (omistaja `klevra-yllapito`, klevra-home docs/suunnitelmat/VUOKRALAITE-PI5.md vaihe B),
ja asiakas ottaa sen käyttöön laatikon QR-koodilla (/api/kortti/lunasta). Jos asiakas avaa sovelluksessa «Ota uusi
Home Assistant -laite käyttöön», haltuunotto näkee omistajan jo luoduksi ja sanoisi «laite on jo otettu käyttöön». Tämä
kirjautumaton osoite kertoo sovellukselle, että laite on tarkoitettu lunastettavaksi QR-koodilla, jolloin sovellus ohjaa
lunastukseen.

🔴 EI SALAISUUKSIA EIKÄ TUNNISTETTA: vastaus on vain kaksi totuusarvoa. Laitetunnusta (KL…) ei kerrota, koska osoite on
   kirjautumaton ja voi näkyä myös etäyhteyden kautta; lunastus tehdään tarran koodilla, ei tunnisteella. Laitesalaisuutta
   ei lueta vastaukseen koskaan.
🔴 Luetaan pyynnön hetkellä (tiedosto voi syntyä tai kadota), executorissa, koska tiedoston luku on estävä.
"""
from .liitos import lue_laitetiedot

POLKU = "/api/klevra/laite"
NAKYMA_AVAIN = "klevra_vuokralaite_nakyma"


def tila(laitetiedot, liitetty: bool) -> dict:
    """Puhdas: vastauksen sisältö. `laitetiedot` on lue_laitetiedot()-tulos tai None."""
    return {"ok": True, "klevra_laite": True, "lunastettava": laitetiedot is not None, "lunastettu": bool(liitetty)}


def liitetty(hass, domain: str) -> bool:
    """Onko Klevra-asennus (siltatunnus) jo olemassa: laite on lunastettu ja liitetty."""
    return any((e.data or {}).get("tunnus") for e in hass.config_entries.async_entries(domain))


def rekisteroi(hass, domain: str) -> None:
    """Rekisteröi näkymän kerran per Home Assistantin käynnistys."""
    if hass.data.get(NAKYMA_AVAIN):
        return
    from homeassistant.components.http import HomeAssistantView

    class VuokralaiteNakyma(HomeAssistantView):
        url = POLKU
        name = "api:klevra:laite"
        requires_auth = False  # haltuunotto ei ole vielä kirjautunut; vastauksessa vain kaksi totuusarvoa

        async def get(self, request):
            h = request.app["hass"]
            tiedot = await h.async_add_executor_job(lue_laitetiedot)
            return self.json(tila(tiedot, liitetty(h, domain)))

    hass.http.register_view(VuokralaiteNakyma())
    hass.data[NAKYMA_AVAIN] = True
