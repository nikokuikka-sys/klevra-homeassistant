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
  · 🔴 Monikanavainen laite (Shellyn kanava on alalaite): mittari voi olla myös EMOLLA. Sama kanava tai sen vaiheiden summa →
    «on_jo_energia»; toinen kanava, toinen vaihe tai palautettu energia ei estä; jos mittarin kohde ei selviä →
    «epaselva_emon_mittari», eikä apuria luoda (`emon_mittari`).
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


#: Shellyn unique_id: «<mac>-<osa>-<suure>», osa «switch:0» (Gen2+) tai «relay_0» (Gen1). Vaihe on suureen alussa («a_act_power»).
_SHELLY = re.compile(r"(?P<mac>[^-]+)-(?P<laji>[a-z]+\d?[a-z]*)[:_](?P<nro>\d+)-(?P<suure>[A-Za-z0-9_]+)")
_VAIHE = re.compile(r"([abc])_")
_PALAUTUS = re.compile(r"(^|_)ret(_|$)|return", re.I)


def kohde(rivi):
    """Mitä Shellyn anturi mittaa: (mac, laji, numero, vaihe tai None). None, jos ei selviä. Puhdas."""
    m = _SHELLY.fullmatch(str(getattr(rivi, "unique_id", None) or "")) if getattr(rivi, "platform", None) == "shelly" else None
    if m is None:
        return None
    vaihe = _VAIHE.match(m["suure"])
    # Shelly pitää tehon ja energian eri osissa («em:0» ja «emdata:0», «em1:0» ja «em1data:0»): sama mittaus.
    return m["mac"].lower(), {"emdata": "em", "em1data": "em1"}.get(m["laji"], m["laji"]), int(m["nro"]), vaihe[1] if vaihe else None


def on_palautus(rivi) -> bool:
    """Palautettu (tuotettu) energia ei ole kulutusmittari."""
    return bool(_PALAUTUS.search(str(getattr(rivi, "translation_key", None) or ""))
                or (kohde(rivi) and _PALAUTUS.search(str(rivi.unique_id).rsplit("-", 1)[-1])))


def emon_mittari(lahde, mittarit) -> str | None:
    """Estääkö emolaitteen kWh-mittari kanavan apurin? Palauttaa syykoodin tai None. Puhdas."""
    oma, epaselva = kohde(lahde), False
    for m in mittarit:
        if on_palautus(m):
            continue
        sen = kohde(m)
        if oma is None or sen is None or oma[:2] != sen[:2]:
            epaselva = True                      # toinen integraatio, toinen osa (esim. päämittari ja rele) tai tuntematon muoto
        elif oma[2] != sen[2]:
            continue                             # toinen kanava
        elif sen[3] is None or sen[3] == oma[3]:
            return "on_jo_energia"               # sama kanava, sama vaihe tai vaiheiden summa
        elif oma[3] is None:
            epaselva = True                      # lähde on kokonaisteho, mittari vain yksi vaihe
    return "epaselva_emon_mittari" if epaselva else None


def _alkuperainen(hass, entreg, rivi):
    """Apurin (integraali, utility_meter…) rivi → sen lähdeanturin rivi. Muu rivi sellaisenaan."""
    for _ in range(3):
        merkinta = hass.config_entries.async_get_entry(rivi.config_entry_id) if rivi.config_entry_id else None
        lahde = entreg.async_get(str((merkinta.options or {}).get("source") or "")) if merkinta else None
        if lahde is None:
            break
        rivi = lahde
    return rivi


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
        laite = dr.async_get(hass).async_get(lahde_rek.device_id)
        if laite is not None:
            from .laitetunnus import emo_id, laitekentta

            # Kanava on emon alilaite. Laite, jolla on oma yhteys (esim. Bluetooth-termostaatti Shellyn takana), on erillinen laite.
            emo = None if laitekentta(laite, "connections") else emo_id(laite)
            mittarit = [x for x in er.async_entries_for_device(entreg, emo) if on_energia_merkinta(x)] if emo else []
            syy = emon_mittari(lahde_rek, [_alkuperainen(hass, entreg, x) for x in mittarit])
            if syy:
                raise ValueError(syy)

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
