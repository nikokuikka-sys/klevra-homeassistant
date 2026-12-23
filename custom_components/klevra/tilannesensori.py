"""🎬 Ajastetut tilanteet Home Assistantissa (Niko 23.12.2026: aika oli muutettu sovelluksessa, mutta koti ajoi vanhaa eikä sitä nähnyt mistään).
Anturit lukevat suoraan sitä joukkoa, jota koti ajaa (skeneajastus.py), eivätkä palvelimen tietoa. Vain luku."""
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import callback
from homeassistant.helpers import entity_registry
from homeassistant.util import dt as dt_util

from .skeneajastus import hetki_teksti

SKENE_ALKU = "klevra_tilanteen_ajastus_"


def ajastetut_tilanteet(hass, entry, async_add_entities, skene):
    """🎬 Anturi jokaiselle tilanteelle, jonka ajastus on TÄSSÄ KODISSA: Home Assistantista näkee, mitä aikaa koti ajaa (Niko 23.12.2026).
    Uusi tilanne saa anturin heti. Poistuneen anturi näyttää «tuntematon», ja se siivotaan seuraavassa käynnistyksessä (nimi ei katoa hetkellisessä poistossa)."""
    luodut = {}
    try:
        rek = entity_registry.async_get(hass)
        nyt = {SKENE_ALKU + str(t["id"]) for t in skene.ajastetut()} | {SKENE_ALKU + i for i in skene.a.sisallot}
        for e in entity_registry.async_entries_for_config_entry(rek, entry.entry_id):
            if e.domain == "sensor" and str(e.unique_id).startswith(SKENE_ALKU) and e.unique_id not in nyt:
                rek.async_remove(e.entity_id)
    except Exception:  # noqa: BLE001 – rekisteri puuttuu (testi): anturit syntyvät silti
        pass

    @callback
    def paivita():
        uudet = []
        for t in skene.ajastetut():
            if str(t["id"]) not in luodut:
                luodut[str(t["id"])] = TilanteenAjastus(skene, t)
                uudet.append(luodut[str(t["id"])])
        if uudet:
            async_add_entities(uudet)
        for a in luodut.values():
            if a not in uudet:
                a.paivita()

    paivita()
    skene.kuuntelijat.append(paivita)
    if hasattr(entry, "async_on_unload"):
        entry.async_on_unload(lambda: skene.kuuntelijat.remove(paivita) if paivita in skene.kuuntelijat else None)


class TilanteenAjastus(SensorEntity):
    """🎬 Tilanteen seuraava ajo kodissa. Vain luku: ajastus muutetaan Klevra Home -sovelluksessa."""
    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, skene, t):
        self._skene, self._id = skene, t["id"]
        self._nimi = t["nimi"] or f"Tilanne {t['id']}"
        self._attr_unique_id = SKENE_ALKU + str(t["id"])
        self._arvo, self._tiedot = self._laske()

    @property
    def name(self):
        return f"{self._nimi} ajastus"

    @property
    def native_value(self):
        return self._arvo

    @property
    def extra_state_attributes(self):
        return self._tiedot

    def _laske(self):
        s = self._skene
        t = next((x for x in s.ajastetut() if str(x["id"]) == str(self._id)), None)
        v = s.a.viimeisin(self._id) or {}
        viime = {"viimeisin_ajo": v.get("aika") or v.get("paiva"), "viimeisin_hetki": v.get("hetki"), "viimeisin_tulos": v.get("tulos"),
                 "viimeisin_syy": v.get("syy")}
        if t is None:
            return None, {"klevra_ajastus": True, "kodissa": False, **viime}
        self._nimi = t["nimi"] or self._nimi
        paalla = t.get("paalla") is not False
        alku, loppu = s.a.seuraava(t, dt_util.now(), s.aurinko, s.sijainti()) if paalla and t["alku"] else (None, None)
        p = ("su", "ma", "ti", "ke", "to", "pe", "la")
        return alku, {"klevra_ajastus": True, "kodissa": True, "paalla": paalla, "automaatio": t.get("entity_id"), "aika": hetki_teksti(t["alku"]), "lopetus": hetki_teksti(t["loppu"]),
                      "paivat": ", ".join(p[d] for d in sorted(t["paivat"], key=lambda d: (d - 1) % 7)),
                      "seuraava_lopetus": loppu.isoformat(timespec="minutes") if loppu else None, **viime}

    @callback
    def paivita(self):
        uusi = self._laske()
        if uusi == (self._arvo, self._tiedot):
            return
        self._arvo, self._tiedot = uusi
        if getattr(self, "hass", None) is not None and self.entity_id:
            self.async_write_ha_state()
