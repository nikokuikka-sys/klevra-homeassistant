"""⚡ «LASKE ENERGIA TEHOSTA» (HALLINTA_VERSIO 71) [Niko 18.12.2026 Home 1:n kautta: integraaliapuri yhdellä napilla,
«ei tarvitse avata HA:ta»].

Laite, jolla on tehoanturi (W/kW) mutta ei energiaa (kWh), näkyy Klevran Energiassa vain hetkellisenä tehona: Klevra ei
tarkoituksella laske kulutusta pelkästä tehosta palvelimella (energiakooste). Home Assistantin oma integraaliapuri
(Riemannin summa, integraatio `integration`) tekee tehosta kWh-anturin kotona, jolloin Klevra näkee sen tavallisena
energiamittarina. Esimerkki: Amina S -laturi ennen quirkia (vain «Total power»).

  · Vain teho-anturille (device_class power tai yksikkö W/kW/MW).
  · Sama lähde kahdesti → palautetaan olemassa oleva apuri (ei toista kWh-anturia, joka tekisi kulutuksesta epäselvän).
  · 🔴 Laitteella on jo energia-anturi (rekisterissä, myös tavoittamaton) → «on_jo_energia», apuria ei luoda. Klevra
    jonottaa tämän automaattisesti (Niko 18.12.2026 klo 8.5x), eikä palvelin näe kodin rekisteriä: tarkistus on täällä.
  · Apuri saa lähteen alueen (huone), jotta kulutus kohdistuu samaan huoneeseen.
  · Menetelmä «left» (askelfunktio): sopii tehoon, joka vaihtuu portaittain (laturi, lämmitin), eikä yliarvioi
    sammumisen hetkellä kuten puolisuunnikas. Tarkkuus 3 desimaalia, kWh, aikayksikkö tunti.
"""
from __future__ import annotations

import re

TEHO_YKSIKOT = {"W", "kW", "MW"}
ENERGIA_YKSIKOT = {"Wh", "kWh", "MWh"}
NIMI_PAATE = " energia (Klevra)"


def on_teho(attribuutit: dict | None) -> bool:
    a = attribuutit or {}
    return str(a.get("device_class") or "") == "power" or str(a.get("unit_of_measurement") or "").strip() in TEHO_YKSIKOT


def on_energia_merkinta(e) -> bool:
    """Entiteettirekisterin rivi on energia-anturi (device_class energy tai yksikkö Wh/kWh/MWh)."""
    if getattr(e, "domain", None) != "sensor":
        return False
    luokka = getattr(e, "device_class", None) or getattr(e, "original_device_class", None)
    return str(luokka or "") == "energy" or str(getattr(e, "unit_of_measurement", None) or "").strip() in ENERGIA_YKSIKOT


def apurin_nimi(lahteen_nimi: str | None, entity_id: str) -> str:
    """«Sähköauton laturi Total power» → «Sähköauton laturi Total power energia (Klevra)» (≤ 80 merkkiä)."""
    perus = (lahteen_nimi or entity_id.split(".", 1)[-1].replace("_", " ")).strip()
    return (perus[: 80 - len(NIMI_PAATE)] + NIMI_PAATE).strip()


def syote(nimi: str, lahde: str) -> dict:
    """Integraaliapurin lomake (HA:n `integration`-config flow, käyttäjän vaihe)."""
    return {"name": nimi, "source": lahde, "method": "left", "round": 3, "unit_prefix": "k", "unit_time": "h"}


def olemassa(merkinnat: list, lahde: str):
    """Onko lähteelle jo integraaliapuri (config entryn options tai data `source`)? Palauttaa entryn tai None."""
    for e in merkinnat or []:
        for d in (getattr(e, "options", None) or {}, getattr(e, "data", None) or {}):
            if d.get("source") == lahde:
                return e
    return None


async def luo(hass, entity_id: str) -> dict:
    """Luo integraaliapuri tehoanturille. Palauttaa {entiteetti, uusi}."""
    if not re.fullmatch(r"sensor\.[a-z0-9_]{1,250}", entity_id or ""):
        raise ValueError("laite_ei_kelpaa")
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    tila = hass.states.get(entity_id)
    if tila is None:
        raise ValueError("laitetta_ei_loydy")
    if not on_teho(tila.attributes):
        raise ValueError("ei_tehoanturi")
    entreg = er.async_get(hass)

    def apurin_entiteetti(entry_id):
        return next((x.entity_id for x in er.async_entries_for_config_entry(entreg, entry_id)), None)

    vanha = olemassa(hass.config_entries.async_entries("integration"), entity_id)
    if vanha is not None:
        return {"entiteetti": apurin_entiteetti(vanha.entry_id), "uusi": False}

    lahde_rek = entreg.async_get(entity_id)
    if lahde_rek and lahde_rek.device_id:
        if any(x.entity_id != entity_id and on_energia_merkinta(x) for x in er.async_entries_for_device(entreg, lahde_rek.device_id)):
            raise ValueError("on_jo_energia")

    nimi = apurin_nimi(tila.attributes.get("friendly_name"), entity_id)
    flow = await hass.config_entries.flow.async_init("integration", context={"source": "user"})
    tulos = await hass.config_entries.flow.async_configure(flow["flow_id"], syote(nimi, entity_id))
    if tulos.get("type") != "create_entry":
        raise ValueError("apurin_luonti_epaonnistui")
    entry_id = tulos["result"].entry_id
    uusi_id = apurin_entiteetti(entry_id)
    # Sama alue kuin lähteellä (entiteetin oma alue tai sen laitteen alue), jotta kulutus kohdistuu samaan huoneeseen.
    alue = lahde_rek.area_id if lahde_rek else None
    if alue is None and lahde_rek and lahde_rek.device_id:
        laite = dr.async_get(hass).async_get(lahde_rek.device_id)
        alue = laite.area_id if laite else None
    if uusi_id and alue:
        entreg.async_update_entity(uusi_id, area_id=alue)
    return {"entiteetti": uusi_id, "uusi": True, "alue": alue}
