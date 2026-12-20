"""📍 Paikan Suljettu/Käytössä -tila lisäosassa (Home 11 + Home 8, Niko 20.12.2026; klevra-home docs/suunnitelmat/paikkaprofiili-lahto-1220.md).

Suljettu paikka omistaa lämmön: Kotona/Poissa ei koske termostaatteihin, kun paikka on suljettu. Tila tallennetaan levylle ja sitä
noudatetaan ilman palvelinta. Palvelin lähettää tilan (HALLINTA paikka_tila_aseta) jokaisen Sulje/Avaa-ajon jälkeen; pienempi
`versio` hylätään (vanha viesti ei kumoa uudempaa). Jäätymissuoja ei poistu koskaan: ylläpitolämpö rajataan vähintään 5 °C:een.
Puhdas logiikka (ei HA-riippuvuutta); HA-kääre `PaikkaTilaHallinta` alla."""
from __future__ import annotations

PAIKKA_AVAIN = "klevra_paikka_tila"
TILAT = ("kaytossa", "suljettu")
JAATYMISRAJA_C = 5.0      # huoneilman alaraja; ei koskaan alle (Niko 20.12.2026)
YLARAJA_C = 30.0


class PaikkaTilaVirhe(ValueError):
    pass


def rajaa_ylla(arvo):
    """Ylläpitolämpö °C: None jää None; muuten rajataan [5, 30]. Epäkelpo arvo hylätään."""
    if arvo is None:
        return None
    if isinstance(arvo, bool) or not isinstance(arvo, (int, float)) or arvo != arvo:
        raise PaikkaTilaVirhe("ylla_c_ei_kelpaa")
    return float(min(max(arvo, JAATYMISRAJA_C), YLARAJA_C))


class PaikkaTila:
    def __init__(self, data=None):
        d = data if isinstance(data, dict) else {}
        self.tila = d.get("tila") if d.get("tila") in TILAT else "kaytossa"
        v = d.get("versio")
        self.versio = v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0
        try:
            self.ylla_c = rajaa_ylla(d.get("ylla_c"))
        except PaikkaTilaVirhe:
            self.ylla_c = None
        self.alustettu = self.versio > 0   # false = palvelin ei ole vielä kertonut tilaa → palvelin lähettää uudelleen

    def talteen(self):
        return {"tila": self.tila, "ylla_c": self.ylla_c, "versio": self.versio}

    def suljettu(self):
        return self.tila == "suljettu"

    def lampo_varattu(self):
        """Kotona/Poissa ei saa koskea lämpöön (suljettu paikka omistaa sen)."""
        return self.tila == "suljettu"

    def aseta(self, tila, ylla_c, versio):
        """Palauttaa {hyvaksytty, syy?}. Pienempi versio hylätään; sama versio hyväksytään (uudelleenlähetys on idempotentti)."""
        if tila not in TILAT:
            raise PaikkaTilaVirhe("tila_ei_kelpaa")
        if isinstance(versio, bool) or not isinstance(versio, int) or versio < 1:
            raise PaikkaTilaVirhe("versio_ei_kelpaa")
        ylla = rajaa_ylla(ylla_c)
        if versio < self.versio:
            return {"hyvaksytty": False, "syy": "vanha_versio"}
        self.tila, self.ylla_c, self.versio, self.alustettu = tila, (ylla if tila == "suljettu" else None), versio, True
        return {"hyvaksytty": True}

    def kuvaus(self):
        return {"tila": self.tila, "ylla_c": self.ylla_c, "versio": self.versio, "alustettu": self.alustettu,
                "jaatymisraja_c": JAATYMISRAJA_C}


class PaikkaTilaHallinta:
    """HA-kääre: tallennus levylle (Store) ja välitys HALLINTA-käsittelijälle."""

    def __init__(self, hass):
        from homeassistant.helpers.storage import Store

        self.hass = hass
        self._varasto = Store(hass, 1, "klevra.paikka_tila")
        self.p = PaikkaTila()
        self.kuuntelijat = []   # binary_sensor.klevra_paikka_suljettu päivittyy, kun tila muuttuu

    async def lataa(self):
        self.p = PaikkaTila(await self._varasto.async_load())

    async def tallenna(self):
        await self._varasto.async_save(self.p.talteen())

    async def aseta(self, tila, ylla_c, versio):
        tulos = self.p.aseta(tila, ylla_c, versio)
        if tulos["hyvaksytty"]:
            await self.tallenna()
            for k in list(self.kuuntelijat):
                k()
        return {**tulos, **self.p.kuvaus()}

    def lampo_varattu(self):
        return self.p.lampo_varattu()


__all__ = ["PAIKKA_AVAIN", "TILAT", "PaikkaTila", "PaikkaTilaHallinta", "PaikkaTilaVirhe", "rajaa_ylla"]
