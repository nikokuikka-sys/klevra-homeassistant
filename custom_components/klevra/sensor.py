"""Arvioitu teho ja energia laitteille, joilla ei ole omaa mittausta (1.16.0, Niko 14.12.2026).

Käyttäjä antaa laitteelle tehon (Asetukset → Laitteet ja palvelut → Klevra Home → Määritä → Laitteiden tehot).
Silta luo kaksi anturia samaan laitteeseen:
  · «… arvioitu teho» (W): nimellisteho päällä, himmennetyllä valolla kirkkauden suhteessa, pois = 0
  · «… arvioitu energia» (kWh, total_increasing): kertyy päälläoloajasta ja säilyy uudelleenkäynnistyksen yli
Anturit näkyvät Home Assistantin energiapaneelissa ja lähtevät Klevra Homeen kuten muutkin teho- ja energia-anturit,
joten kulutus näkyy laitteella ja huoneittain. Laskenta tehdään kotona, ilman palvelinta.
"""
from datetime import timedelta
import time

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import callback
from homeassistant.helpers import entity_registry
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval

from .cubicsecure import on_paristojannite, paristo_prosentti, paristo_tunnus
from .laiteliitos import liita, lisaa_kun_lahde_on
from .laskenta import (VARAAJAT_MAX, Kiuas, Varaaja, arvioi_teho, kelpo_kiuas, kelpo_liitetyt, kelpo_teho, kelpo_varaaja,
                       kertyma_kwh, liitetty_tunnus)
from .yksimerkinta import on_omistaja

PAIVITYS = timedelta(seconds=60)


def _rekisterinimi(hass, eid):
    """Nimi rekisteristä, kun tila ei ole vielä käynnistyksessä tiedossa (muuten nimeksi tulisi tunniste)."""
    try:
        m = entity_registry.async_get(hass).async_get(eid)
        return (m.name or m.original_name) if m else None
    except Exception:  # noqa: BLE001
        return None


async def async_setup_entry(hass, entry, async_add_entities):
    tehot = {}
    for eid, w in (entry.options.get("tehot") or {}).items():
        k = kelpo_teho(w)
        if k is not None and isinstance(eid, str) and "." in eid:
            tehot[eid] = k
    luojat = []     # (lähde, funktio → anturit): anturia ei luoda, jos lähdettä ei ole
    varaajat_kaytossa = varaajat(hass, entry)
    for eid, w in tehot.items():
        if eid in varaajat_kaytossa:
            continue    # ♨️ varaajalla on oma arvio (VaraajaTeho/-Energia): toinen lähde tuplaisi kulutuksen
        luojat.append((eid, lambda eid=eid, w=w: [ArvioituTeho(hass, entry, eid, w), ArvioituEnergia(hass, entry, eid, w)]))
    # 🔌 1.63.0: liitetyt kuormat (esim. Elisa Viihde → «Televisio» 155 W): oma arvioanturipari kullekin, sama päälläolo.
    for eid, lista in (entry.options.get("liitetyt") or {}).items():
        if not isinstance(eid, str) or "." not in eid:
            continue
        for k in kelpo_liitetyt(lista) or []:
            luojat.append((eid, lambda eid=eid, k=k: [ArvioituTeho(hass, entry, eid, k["teho_w"], liitetty=k["nimi"]),
                                                      ArvioituEnergia(hass, entry, eid, k["teho_w"], liitetty=k["nimi"])]))
    # 🧖 Saunan kiuas löylyhuoneen lämpöanturin mukaan (Niko 16.12.2026): yksi tilakone, teho- ja energia-anturi.
    for eid, raaka in list((entry.options.get("kiukaat") or {}).items())[:2]:
        k = kelpo_kiuas(raaka) if isinstance(eid, str) and eid.startswith("sensor.") else None
        if k is None:
            continue
        kiuas = Kiuas(k["teho_w"], k["asetukset"])
        kiuas.alustettu = False         # KiuasEnergia alustaa tilan lämpöhistoriasta (uudelleenkäynnistys kesken saunan)
        kiuas.kuuntelijat = []          # KiuasTila päivittyy, kun energia-anturi on syöttänyt havainnon
        luojat.append((eid, lambda eid=eid, k=k, kiuas=kiuas: [KiuasTeho(hass, eid, k, kiuas), KiuasEnergia(hass, eid, k, kiuas),
                                                              KiuasTila(hass, eid, k, kiuas)]))
    # ♨️ HALLINTA 84: lämminvesivaraajan laskennallinen kulutus (water_heater.*): teho ja energia; «lämmittää» binary_sensor.py:ssä.
    for eid, k in varaajat_kaytossa.items():
        malli = varaaja_malli(hass, entry, eid, k)
        luojat.append((eid, lambda eid=eid, k=k, malli=malli: [VaraajaTeho(hass, eid, k, malli), VaraajaEnergia(hass, eid, k, malli)]))
    lisaa_kun_lahde_on(hass, entry, async_add_entities, "sensor", luojat)

    # 🎬 Ajastetut tilanteet: mitä aikaa koti ajaa (tilannesensori.py).
    skene = (getattr(hass, "data", None) or {}).get("klevra_skene_ajastus")     # skeneajastus_ha.SKENE_AVAIN
    if skene is not None:
        from .tilannesensori import ajastetut_tilanteet

        ajastetut_tilanteet(hass, entry, async_add_entities, skene)

    # 🧖 Saunan lämpeneminen ja arvio (saunaoppi_ha.py): sovellus ja ohjauspaneeli lukevat tilanteen tästä.
    if (getattr(hass, "data", None) or {}).get("klevra_saunaoppi") is not None and on_omistaja(hass, entry):
        from .saunaoppi_ha import luo_anturi

        luo_anturi(hass, entry, async_add_entities)

    # 🌡 Home Assistant -laitteen lämpötila, levy ja muisti (laiteanturit.py).
    mittari = (getattr(hass, "data", None) or {}).get("klevra_laitemittari")
    if mittari is not None and on_omistaja(hass, entry):
        from .laiteanturit import luo

        luo(entry, async_add_entities, mittari)

    # 🔋 1.83.1: CubicDetectorin paristo % ha-lksystemsin jännitteestä (cubicsecure.py), uudet laitteet rekisteristä.
    paristot = set()

    @callback
    def lisaa_paristot(_e=None):
        try:
            rek = entity_registry.async_get(hass)
        except Exception:  # noqa: BLE001 – rekisteri puuttuu (testi) tai muuttuu: arvioanturit eivät saa estyä
            return
        lisat = []
        for e in list(rek.entities.values()):
            if on_paristojannite(e.platform, e.unique_id) and e.entity_id not in paristot:
                paristot.add(e.entity_id)
                lisat.append(CubicDetectorParisto(hass, e.entity_id, paristo_tunnus(e.unique_id)))
        if lisat:
            async_add_entities(lisat)

    lisaa_paristot()
    if hasattr(hass, "bus") and hasattr(entry, "async_on_unload"):
        entry.async_on_unload(hass.bus.async_listen(entity_registry.EVENT_ENTITY_REGISTRY_UPDATED, lisaa_paristot))


class CubicDetectorParisto(SensorEntity):
    """🔋 CubicDetectorin paristo prosentteina (CR123A, 3000 mV = 100 %, 2500 mV = 0 %)."""
    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "%"

    def __init__(self, hass, lahde, tunnus):
        self.hass = hass
        self._lahde = lahde
        self._attr_unique_id = f"klevra_cubicdetector_paristo_{tunnus}"
        self._attr_name = "CubicDetector paristo"
        liita(self, hass, lahde)

    async def async_added_to_hass(self):
        @callback
        def paivita(_e):
            self.async_write_ha_state()

        self.async_on_remove(async_track_state_change_event(self.hass, [self._lahde], paivita))

    def _mv(self):
        t = self.hass.states.get(self._lahde)
        return t.state if t is not None else None

    @property
    def available(self):
        return paristo_prosentti(self._mv()) is not None

    @property
    def native_value(self):
        return paristo_prosentti(self._mv())

    @property
    def extra_state_attributes(self):
        return {"lahde": self._lahde, "jannite_mv": self._mv(), "battery_type": "CR123A", "battery_quantity": 1,
                "cubicdetector": True}


class _Pohja:
    _attr_has_entity_name = False
    _attr_should_poll = False

    def __init__(self, hass, entry, eid, nimellis_w, liitetty=None):
        self.hass = hass
        self._lahde = eid
        self._w = nimellis_w
        tila = hass.states.get(eid)
        lahdenimi = (tila.attributes.get("friendly_name") if tila else None) or _rekisterinimi(hass, eid) or eid
        # Liitetty kuorma näkyy omalla nimellään («Televisio arvioitu teho»), lähdelaite attribuutissa.
        self._nimi = liitetty or lahdenimi
        self._tunnus = eid + ("_liitetty_" + liitetty_tunnus(liitetty) if liitetty else "")
        liita(self, hass, eid)
        self._attr_extra_state_attributes = {"lahde": eid, "nimellisteho_w": nimellis_w, "arvio": True,
                                             **({"liitetty": liitetty, "lahdelaite": lahdenimi} if liitetty else {})}

    def _nyt_w(self):
        tila = self.hass.states.get(self._lahde)
        if tila is None:
            return 0.0
        # Liitetty kuorma ei himmene valon mukana: vain päällä / pois.
        kirkkaus = tila.attributes.get("brightness") if self._lahde.startswith("light.") and not self._liitetty else None
        return arvioi_teho(tila.state, self._w, kirkkaus, domain=self._lahde.split(".", 1)[0])

    @property
    def _liitetty(self):
        return self._tunnus != self._lahde



class ArvioituTeho(_Pohja, SensorEntity):
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, hass, entry, eid, nimellis_w, liitetty=None):
        super().__init__(hass, entry, eid, nimellis_w, liitetty)
        self._attr_unique_id = f"klevra_arvioitu_teho_{self._tunnus}"
        self._attr_name = f"{self._nimi} arvioitu teho"

    @property
    def native_value(self):
        return self._nyt_w()

    async def async_added_to_hass(self):
        @callback
        def muuttui(_event):
            self.async_write_ha_state()

        self.async_on_remove(async_track_state_change_event(self.hass, [self._lahde], muuttui))


class ArvioituEnergia(_Pohja, RestoreSensor):
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 3

    def __init__(self, hass, entry, eid, nimellis_w, liitetty=None):
        super().__init__(hass, entry, eid, nimellis_w, liitetty)
        self._attr_unique_id = f"klevra_arvioitu_energia_{self._tunnus}"
        self._attr_name = f"{self._nimi} arvioitu energia"
        self._kwh = 0.0
        self._viimeksi = time.monotonic()
        self._edellinen_w = 0.0

    @property
    def native_value(self):
        return round(self._kwh, 4)

    def _kerryta(self):
        """Lisää edellisen tehon energia edellisestä hetkestä tähän, ja ota uusi teho talteen."""
        nyt = time.monotonic()
        self._kwh += kertyma_kwh(self._edellinen_w, nyt - self._viimeksi)
        self._viimeksi = nyt
        self._edellinen_w = self._nyt_w()

    async def async_added_to_hass(self):
        edellinen = await self.async_get_last_sensor_data()
        if edellinen is not None and edellinen.native_value is not None:
            try:
                self._kwh = max(0.0, float(edellinen.native_value))
            except (TypeError, ValueError):
                self._kwh = 0.0
        self._viimeksi = time.monotonic()
        self._edellinen_w = self._nyt_w()

        @callback
        def muuttui(_event):
            self._kerryta()
            self.async_write_ha_state()

        @callback
        def ajastin(_hetki):
            self._kerryta()
            self.async_write_ha_state()

        self.async_on_remove(async_track_state_change_event(self.hass, [self._lahde], muuttui))
        self.async_on_remove(async_track_time_interval(self.hass, ajastin, PAIVITYS))



class _KiuasPohja:
    """🧖 Kiukaan arvio: lähde on löylyhuoneen lämpöanturi, rivi näkyy omana laitteenaan («liitetty»), ryhmä Lämmitys."""
    _attr_has_entity_name = False
    _attr_should_poll = False

    def __init__(self, hass, eid, tieto, kiuas):
        self.hass = hass
        self._lahde = eid
        self._k = kiuas
        self._nimi = tieto["nimi"]
        self._tunnus = eid + "_kiuas"
        self._tanaan = (time.strftime("%Y-%m-%d"), 0.0)
        self._perus = {"lahde": eid, "nimellisteho_w": tieto["teho_w"], "arvio": True, "liitetty": tieto["nimi"],
                       "kiuas": True, "kiuas_asetukset": tieto["asetukset"]}

    @property
    def extra_state_attributes(self):
        return {**self._perus, "kiuas_tila": self._k.tila, "tanaan_kwh": round(self._tanaan[1], 3)}


class KiuasTeho(_KiuasPohja, SensorEntity):
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, hass, eid, tieto, kiuas):
        super().__init__(hass, eid, tieto, kiuas)
        self._attr_unique_id = f"klevra_kiuas_teho_{self._tunnus}"
        self._attr_name = f"{self._nimi} arvioitu teho"

    @property
    def native_value(self):
        return self._k.teho()

    async def async_added_to_hass(self):
        @callback
        def paivita(_e):
            self.async_write_ha_state()

        self.async_on_remove(async_track_state_change_event(self.hass, [self._lahde], paivita))
        self.async_on_remove(async_track_time_interval(self.hass, paivita, PAIVITYS))


class KiuasTila(_KiuasPohja, SensorEntity):
    """🧖 Kiukaan tila omana anturina (HALLINTA 50, Niko 16.12.2026: saunatila päättyy, kun «se huomaa, että sauna on
    sammutettu»): pois / lampenee / yllapito. Home Assistantin automaatio voi laukaista suoraan tilan muutoksesta.
    Ei arvio-anturi (ei energiaa): vain tila ja lähde. Päivittyy samasta havainnosta kuin energia-anturi."""
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["pois", "lampenee", "yllapito"]
    _attr_icon = "mdi:fire"

    def __init__(self, hass, eid, tieto, kiuas):
        super().__init__(hass, eid, tieto, kiuas)
        self._attr_unique_id = f"klevra_kiuas_tila_{self._tunnus}"
        self._attr_name = f"{self._nimi} tila"

    @property
    def native_value(self):
        # Ennen alustusta tuntematon: käynnistyksessä ei raportoida «pois», joka päättäisi saunatilan kesken saunan.
        return self._k.tila if getattr(self._k, "alustettu", True) else None

    @property
    def extra_state_attributes(self):
        return {"lahde": self._lahde, "kiuas": True, "kiuas_tila_anturi": True, "liitetty": self._nimi}

    async def async_added_to_hass(self):
        @callback
        def paivita():
            if self._k.tila != self.state:
                self.async_write_ha_state()

        lista = getattr(self._k, "kuuntelijat", None)
        if lista is not None:
            lista.append(paivita)
            self.async_on_remove(lambda: lista.remove(paivita) if paivita in lista else None)


class KiuasEnergia(_KiuasPohja, RestoreSensor):
    """Energia kertyy varmistuneelta ajalta (Kiuas.kertyma, viive ~12 min): total_increasing ei koskaan laske."""
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 3

    def __init__(self, hass, eid, tieto, kiuas):
        super().__init__(hass, eid, tieto, kiuas)
        self._attr_unique_id = f"klevra_kiuas_energia_{self._tunnus}"
        self._attr_name = f"{self._nimi} arvioitu energia"
        self._kwh = 0.0

    @property
    def native_value(self):
        return round(self._kwh, 4)

    async def _alusta_historiasta(self, paivita):
        from .kiuastakautuva import tasaa
        from .laskenta import ALUSTUS_HISTORIA_S

        nyt = time.time()
        muutokset = []
        try:
            from homeassistant.components.recorder import get_instance, history
            from homeassistant.util import dt as dt_util

            d = await get_instance(self.hass).async_add_executor_job(
                history.state_changes_during_period, self.hass, dt_util.utc_from_timestamp(nyt - ALUSTUS_HISTORIA_S),
                dt_util.utc_from_timestamp(nyt), self._lahde, True, False, None, True)
            muutokset = [(st.last_changed.timestamp(), st.state) for st in (d or {}).get(self._lahde, [])]
        except Exception:  # noqa: BLE001  ei recorderia → pelkkä nykylämpö
            muutokset = []
        t = self.hass.states.get(self._lahde)
        if t is not None:
            muutokset.append((nyt, t.state))
        self._k.alusta(tasaa(muutokset, nyt - ALUSTUS_HISTORIA_S, nyt + 1), nyt)
        paivita(None)

    def _lue(self):
        t = self.hass.states.get(self._lahde)
        nyt = time.time()
        if not getattr(self._k, "alustettu", True):
            return                      # alustus historiasta kesken: ei havaintoja eikä energiaa sitä ennen
        if t is not None:
            self._k.havainto(nyt, t.state)
        lisa = self._k.kertyma(nyt)
        self._kwh += lisa
        paiva = time.strftime("%Y-%m-%d")
        self._tanaan = (paiva, (self._tanaan[1] if self._tanaan[0] == paiva else 0.0) + lisa)

    async def async_added_to_hass(self):
        edellinen = await self.async_get_last_sensor_data()
        if edellinen is not None and edellinen.native_value is not None:
            try:
                self._kwh = max(0.0, float(edellinen.native_value))
            except (TypeError, ValueError):
                self._kwh = 0.0

        @callback
        def paivita(_e):
            self._lue()
            self.async_write_ha_state()
            for f in list(getattr(self._k, "kuuntelijat", [])):
                f()

        self.async_on_remove(async_track_state_change_event(self.hass, [self._lahde], paivita))
        self.async_on_remove(async_track_time_interval(self.hass, paivita, PAIVITYS))

        # 🧖 Uudelleenkäynnistys kesken saunan (Home 1 16.12.2026): tila tunnin lämpöhistoriasta ennen ensimmäistä havaintoa.
        self.hass.async_create_task(self._alusta_historiasta(paivita))

        # Takautuva laskenta kerran kiukaan lisäyksen jälkeen (Niko 16.12.2026); tulos tallessa → ei uudelleen.
        from . import kiuastakautuva_ha

        tieto = {"nimi": self._nimi, "teho_w": self._perus["nimellisteho_w"], "asetukset": self._perus["kiuas_asetukset"]}

        @callback
        def takautuva(_nyt):
            self.hass.async_create_task(kiuastakautuva_ha.automaattisesti(self.hass, self._lahde, tieto))

        self.async_on_remove(async_call_later(self.hass, kiuastakautuva_ha.AUTOMAATTI_VIIVE, takautuva))


# ── ♨️ LÄMMINVESIVARAAJAN LASKENNALLINEN KULUTUS (Niko 18.12.2026, HALLINTA 84; tilakone laskenta.Varaaja) ─────────────────
def varaajat(hass, entry):
    """Asetuksista kelvolliset varaajat {water_heater.*: {nimi, teho_w, h_c}}, enintään VARAAJAT_MAX."""
    ulos = {}
    for eid, raaka in list((entry.options.get("varaajat") or {}).items())[:VARAAJAT_MAX]:
        k = kelpo_varaaja(raaka) if isinstance(eid, str) and eid.startswith("water_heater.") else None
        if k is not None:
            ulos[eid] = k
    return ulos


def varaaja_malli(hass, entry, eid, k):
    """Yksi tilakone varaajaa kohden, yhteinen sensor- ja binary_sensor-alustalle (hass.data, avain entry + varaaja + asetukset)."""
    kaikki = hass.data.setdefault("klevra_varaajat", {})
    avain = (getattr(entry, "entry_id", ""), eid, k["teho_w"], k["h_c"])
    malli = kaikki.get(avain)
    if malli is None:
        malli = Varaaja(k["teho_w"], k["h_c"])
        malli.kuuntelijat = []          # teho- ja «lämmittää»-anturi päivittyvät energia-anturin arviosta
        malli.palautettu = False
        kaikki[avain] = malli
    return malli


class _VaraajaPohja:
    """Lähde on varaajan water_heater-entiteetti; anturit samaan laitteeseen. `arvio` + `lahde` → jaetaan Klevraan kuten arviot,
    `laskennallinen` → laitekortti näyttää merkinnän «laskennallinen»."""
    _attr_has_entity_name = False
    _attr_should_poll = False

    def __init__(self, hass, eid, tieto, malli):
        self.hass = hass
        self._lahde = eid
        self._m = malli
        self._nimi = tieto["nimi"]
        self._tunnus = eid + "_varaaja"
        self._perus = {"lahde": eid, "nimellisteho_w": tieto["teho_w"], "arvio": True, "laskennallinen": True,
                       "varaaja": True, "hystereesi_c": tieto["h_c"]}
        if hass is not None:
            liita(self, hass, eid)

    @property
    def extra_state_attributes(self):
        return {**self._perus, "lammittaa": bool(self._m.paalla)}


class VaraajaTeho(_VaraajaPohja, SensorEntity):
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, hass, eid, tieto, malli):
        super().__init__(hass, eid, tieto, malli)
        self._attr_unique_id = f"klevra_varaaja_teho_{self._tunnus}"
        self._attr_name = f"{self._nimi} laskennallinen teho"

    @property
    def native_value(self):
        return self._m.teho()

    async def async_added_to_hass(self):
        @callback
        def paivita():
            self.async_write_ha_state()

        self._m.kuuntelijat.append(paivita)
        self.async_on_remove(lambda: self._m.kuuntelijat.remove(paivita) if paivita in self._m.kuuntelijat else None)


class VaraajaEnergia(_VaraajaPohja, RestoreSensor):
    """Energia (kWh, total_increasing) kelpaa HA:n Energia-näkymään. Arvio jokaisella lähteen tilan tai lämmön muutoksella ja
    minuutin välein (vasen summa). Uudelleenkäynnistys: kWh ja vastuksen tila palautetaan (RestoreSensor); HA:n alhaalla oloaikaa
    ei lasketa (tilakoneen `laskettu` alkaa käynnistyksestä)."""
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 3

    def __init__(self, hass, eid, tieto, malli):
        super().__init__(hass, eid, tieto, malli)
        self._attr_unique_id = f"klevra_varaaja_energia_{self._tunnus}"
        self._attr_name = f"{self._nimi} laskennallinen energia"
        self._kwh = 0.0
        self._tanaan = (time.strftime("%Y-%m-%d"), 0.0)

    @property
    def native_value(self):
        return round(self._kwh, 4)

    @property
    def extra_state_attributes(self):
        return {**super().extra_state_attributes, "tanaan_kwh": round(self._tanaan[1], 3)}

    def lue(self, nyt=None):
        """Yksi arvio lähteen nykytilasta. Erillään, jotta testi voi ajaa sen ilman Home Assistantia."""
        nyt = time.time() if nyt is None else nyt
        t = self.hass.states.get(self._lahde)
        tila = t.state if t is not None else None
        a = t.attributes if t is not None else {}
        lisa = self._m.arvioi(nyt, tila, a.get("current_temperature"), a.get("temperature"))
        self._kwh += lisa
        paiva = time.strftime("%Y-%m-%d", time.localtime(nyt))
        self._tanaan = (paiva, (self._tanaan[1] if self._tanaan[0] == paiva else 0.0) + lisa)

    async def async_added_to_hass(self):
        edellinen = await self.async_get_last_sensor_data()
        if edellinen is not None and edellinen.native_value is not None:
            try:
                self._kwh = max(0.0, float(edellinen.native_value))
            except (TypeError, ValueError):
                self._kwh = 0.0
        viimeisin = await self.async_get_last_state()
        if viimeisin is not None and not self._m.palautettu and isinstance(viimeisin.attributes.get("lammittaa"), bool):
            self._m.paalla = viimeisin.attributes["lammittaa"]      # 🔴 välialueella edellinen tila säilyy uudelleenkäynnistyksen yli
        self._m.palautettu = True

        @callback
        def paivita(_e):
            self.lue()
            self.async_write_ha_state()
            for f in list(self._m.kuuntelijat):
                f()

        self.async_on_remove(async_track_state_change_event(self.hass, [self._lahde], paivita))
        self.async_on_remove(async_track_time_interval(self.hass, paivita, PAIVITYS))
        paivita(None)
