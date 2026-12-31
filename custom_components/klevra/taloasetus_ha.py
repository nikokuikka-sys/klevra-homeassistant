"""🌡 Talon laitteiden asetus, Home Assistant -kerros (`talo_asetus`, Niko 31.12.2026). Säännöt ja rajat: taloasetus.py.

Kirjoitus kulkee aina Home Assistantin omalla palvelulla (number.set_value, date.set_value, water_heater.set_temperature), ja laite tunnistetaan
rekisteristä (integraatio + translation_key), ei nimestä. Jokainen kirjoitus luetaan takaisin:
  · Vallox: integraation arvo tulee aina koneelta, joten uusi arvo entiteetissä on koneen oma vastaus. Päivitys pyydetään, odotus enintään 25 s.
  · ViCare: integraatio näyttää pyydetyn arvon heti, ja jos haku Viessmannilta epäonnistuu, arvo jää näkyviin. 🔴 Siksi vahvistus tulee vain
    kirjoituksen jälkeen haetusta vastauksesta (lampopumpputiedot_ha, ei omaa pilvikutsua). Muuten `vahvistettu: false`.
Suodattimen päivä: kone voi unohtaa päivän, jos siitä katkeaa sähkö heti kuittauksen jälkeen. 10 min kuluttua tarkistetaan, palasiko VANHA päivä,
ja se kirjoitetaan kerran uudelleen. Tarkistus on levyllä, joten se säilyy Home Assistantin uudelleenkäynnistyksen yli.
🔴 Lokiin ja vastaukseen ei mene laitetunnuksia.
"""
import asyncio
import logging
import time

from . import taloasetus as T

_LOGGER = logging.getLogger(__name__)
AVAIN = "klevra_taloasetus"
ODOTUS_S = 25                # takaisinluku enintään
VALI_S = 1
PAIVITYSVALI_S = 5           # Valloxin päivityspyyntö odotuksen aikana (integraatio yhdistää liian tiheät pyynnöt)
KIRJOITUS_S = 40             # palvelukutsun yläraja: Viessmannin pilven oma aikaraja on 31 s
ALUSSA_S = 120               # käynnistyksen jälkeen integraatiot ehtivät latautua


def hae(hass):
    """Kodin yhteinen olio: kiintiö ja suodattimen tarkistus ovat samat kaikille kutsujille."""
    o = hass.data.get(AVAIN)
    if o is None:
        o = hass.data[AVAIN] = TaloAsetukset(hass)
    return o


class TaloAsetukset:
    """Tallessa `.storage/klevra.taloasetus`: {ajat: {kohde: [epoch s]}, suodatin: {arvo, vanha, klo, yritys} | null}."""

    def __init__(self, hass):
        self.hass = hass
        self._varasto = None
        self.kiintio = T.Kiintio()
        self.odottaa = None
        self._ajastin = None
        self._lukko = asyncio.Lock()
        self._lopetettu = False

    # ── Elinkaari ──────────────────────────────────────────────────────

    async def kaynnista(self):
        """Lue talletetut ja jatka kesken jäänyttä suodattimen tarkistusta."""
        async with self._lukko:
            await self._lataa()
            self._ajasta(ALUSSA_S)

    async def _lataa(self):
        if self._varasto is not None:
            return
        from homeassistant.helpers.storage import Store

        varasto = Store(self.hass, 1, "klevra.taloasetus")
        data = await varasto.async_load()
        data = data if isinstance(data, dict) else {}
        self.kiintio, self.odottaa = T.Kiintio(data.get("ajat")), T.odottava(data.get("suodatin"))
        self._varasto = varasto

    async def tallenna(self):
        if self._varasto is not None:
            await self._varasto.async_save({"ajat": self.kiintio.ajat, "suodatin": self.odottaa})

    def lopeta(self):
        self._lopetettu = True
        self._ajastin_pois()

    # ── Pyyntö (hallinta.py) ───────────────────────────────────────────

    async def aseta(self, tiedot):
        """→ {kohde, ennen, nyt, vahvistettu, muuttui}. Hylkäys: TaloAsetusVirhe."""
        from homeassistant.util import dt as dt_util

        p = T.tarkista(tiedot, dt_util.now().date())
        async with self._lukko:
            await self._lataa()
            self._ei_paloa()
            eid = self._entiteetti(p.kohde)
            ennen = self._arvo(p.kohde, eid)
            if not T.muutetaanko(p, ennen):
                return {"kohde": p.kohde, "ennen": ennen, "nyt": ennen, "vahvistettu": True, "muuttui": False}
            self.kiintio.varaa(p, time.time())
            suodatin = p.kohde == T.SUODATIN
            if suodatin:
                self.odottaa = {"arvo": p.arvo, "vanha": ennen, "klo": int(time.time()) + T.SUODATIN_TARKISTUS_S, "yritys": 0}
            await self.tallenna()              # 🔴 levylle ennen kirjoitusta: uudelleenkäynnistys ei nollaa kiintiötä eikä unohda tarkistusta
            try:
                luettu, vahvistettu = await self._kirjoita_ja_lue(p.kohde, eid, p.arvo)
            except T.TaloAsetusVirhe:
                if suodatin:                   # käyttäjälle kerrotaan virhe: Klevra ei kirjoita päivää myöhemmin itse
                    self.odottaa = None
                    await self.tallenna()
                    self._ajasta()
                raise
            if suodatin and not vahvistettu and luettu == ennen:
                try:
                    self._ei_paloa()
                    luettu, vahvistettu = await self._kirjoita_ja_lue(p.kohde, eid, p.arvo)
                except T.TaloAsetusVirhe:      # ensimmäinen kirjoitus lähti jo: vastaus on «ei vahvistettu», ei virhe
                    pass
            if suodatin:
                self._ajasta()
            _LOGGER.info("talon asetus %s: %s", p.kohde, "vahvistettu" if vahvistettu else "ei vahvistettu")
            return {"kohde": p.kohde, "ennen": ennen, "nyt": luettu, "vahvistettu": vahvistettu, "muuttui": True}

    # ── Laite ──────────────────────────────────────────────────────────

    def _ei_paloa(self):
        d = self.hass.data
        if getattr(getattr(d.get("klevra_paloturva"), "p", None), "aktiivinen", False) or getattr(d.get("klevra_puhaltimet"), "palotauko", False):
            raise T.TaloAsetusVirhe("palohalytys")

    def _entiteetti(self, kohde):
        """Täsmälleen yhden sopivan laitteen entiteetti. ViCare tekee saman pumpun käyttövedestä entiteetin joka lämmityspiirille: ne ovat yksi laite."""
        from homeassistant.helpers import entity_registry

        k = T.KOHTEET[kohde]
        laitteet = {}
        for e in entity_registry.async_get(self.hass).entities.values():
            if str(e.platform or "") != k.alusta or e.entity_id.split(".", 1)[0] != k.domain or getattr(e, "disabled_by", None):
                continue
            if k.avain is not None and getattr(e, "translation_key", None) != k.avain:
                continue
            laitteet.setdefault(getattr(e, "device_id", None) or e.entity_id, []).append(e.entity_id)
        if not laitteet:
            raise T.TaloAsetusVirhe("laitetta_ei_loydy")
        if len(laitteet) > 1:
            raise T.TaloAsetusVirhe("useita_laitteita")
        return sorted(next(iter(laitteet.values())))[0]

    def _arvo(self, kohde, eid):
        """Kodin arvo nyt. Ei saatavilla → `laite_ei_vastaa`. Suodattimen päivä voi puuttua koneelta (None)."""
        s = self.hass.states.get(eid)
        if s is None or s.state == "unavailable":
            raise T.TaloAsetusVirhe("laite_ei_vastaa")
        if kohde == T.SUODATIN:
            return T.paiva(s.state)
        # 🔴 Rajat (55 °C ja 15–20 °C) ovat celsiusasteita. HA muuntaa komennon omaan yksikköönsä: 55 °F olisi 12,8 °C.
        yksikko = s.attributes.get("unit_of_measurement") or getattr(getattr(getattr(self.hass, "config", None), "units", None), "temperature_unit", "°C")
        if yksikko != "°C":
            raise T.TaloAsetusVirhe("yksikko_ei_tuettu")
        arvo = T.luku(s.attributes.get("temperature") if T.KOHTEET[kohde].domain == "water_heater" else s.state)
        if arvo is None:
            raise T.TaloAsetusVirhe("laite_ei_vastaa")
        return arvo

    async def _kirjoita(self, kohde, eid, arvo):
        # Palvelut kirjoitettu auki: tästä ei voi lähteä kytkin- eikä muuta komentoa (test_suojatut.py).
        kutsu, laji = self.hass.services.async_call, T.KOHTEET[kohde].domain
        try:
            if laji == "number":
                k = kutsu("number", "set_value", {"entity_id": eid, "value": arvo}, blocking=True)
            elif laji == "date":
                k = kutsu("date", "set_value", {"entity_id": eid, "date": arvo}, blocking=True)
            else:
                k = kutsu("water_heater", "set_temperature", {"entity_id": eid, "temperature": arvo}, blocking=True)
            await asyncio.wait_for(k, KIRJOITUS_S)
        except Exception as e:  # noqa: BLE001  integraation oma virhe, jossa voi olla laitteen osoite: lokiin vain laji
            _LOGGER.warning("talon asetus %s ei onnistunut: %s", kohde, type(e).__name__)
            raise T.TaloAsetusVirhe("laite_ei_vastaa") from None

    async def _kirjoita_ja_lue(self, kohde, eid, arvo):
        """→ (takaisinluettu arvo tai None, vahvistettu)."""
        alku = time.monotonic()
        await self._kirjoita(kohde, eid, arvo)
        vallox = T.KOHTEET[kohde].alusta == T.VALLOX
        odotus, pyydetty = time.monotonic(), None
        while True:
            try:
                luettu = self._arvo(kohde, eid)
            except T.TaloAsetusVirhe:
                luettu = None                   # kone irti juuri nyt: odotetaan loppuun asti
            if (luettu == arvo) if vallox else self._pilvessa(arvo, alku):
                return arvo, True
            kulunut = time.monotonic() - odotus
            if kulunut >= ODOTUS_S:
                return luettu, False
            if vallox and (pyydetty is None or kulunut - pyydetty >= PAIVITYSVALI_S):
                pyydetty = kulunut
                await self._pyyda_paivitys(eid, False)
            await asyncio.sleep(VALI_S)

    async def _pyyda_paivitys(self, eid, odota):
        try:
            await self.hass.services.async_call("homeassistant", "update_entity", {"entity_id": [eid]}, blocking=odota)
        except Exception as e:  # noqa: BLE001  integraatio päivittyy muutenkin minuutin välein
            _LOGGER.debug("päivityspyyntö ei onnistunut: %s", type(e).__name__)

    def _pilvessa(self, arvo, alku):
        """Onko Viessmannilta kirjoituksen jälkeen haetussa vastauksessa uusi arvo? Luetaan integraation muistista, ei pilvikutsua."""
        from . import lampopumpputiedot_ha

        try:
            pumput = lampopumpputiedot_ha.hae(self.hass).get("pumput") or []
        except Exception:  # noqa: BLE001  toisen integraation rakenne
            return False
        if len(pumput) != 1:
            return False
        ika = pumput[0].get("ika_s")
        return ika is not None and ika <= time.monotonic() - alku and T.luku((pumput[0].get("asetukset") or {}).get("kayttovesi_tavoite_c")) == arvo

    # ── Suodattimen päivän tarkistus 10 min kuluttua ───────────────────

    def _ajastin_pois(self):
        if self._ajastin is not None:
            self._ajastin()
            self._ajastin = None

    def _ajasta(self, vahintaan=1):
        self._ajastin_pois()
        if self.odottaa is None or self._lopetettu:
            return
        from homeassistant.helpers.event import async_call_later

        self._ajastin = async_call_later(self.hass, max(vahintaan, self.odottaa["klo"] - time.time()), self._tarkistus)

    async def _tarkistus(self, _nyt=None):
        async with self._lukko:
            o = self.odottaa
            if o is None or self._lopetettu or o["klo"] > time.time() + 5:       # uudempi kuittaus ehti väliin: sillä on oma ajastin
                return
            self._ajastin_pois()
            try:
                self._ei_paloa()
                eid = self._entiteetti(T.SUODATIN)
                await self._pyyda_paivitys(eid, True)
                if T.palautuiko_vanha(o, self._arvo(T.SUODATIN, eid)):
                    _luettu, vahvistettu = await self._kirjoita_ja_lue(T.SUODATIN, eid, o["arvo"])
                    _LOGGER.info("ilmanvaihtokone palautti vanhan suodatinpäivän, kirjoitettiin uudelleen: %s", "vahvistettu" if vahvistettu else "ei vahvistettu")
                self.odottaa = None
            except T.TaloAsetusVirhe:                                            # kone irti tai hälytys kesken
                self.odottaa = T.siirra(o, time.time())
            await self.tallenna()
            self._ajasta()
