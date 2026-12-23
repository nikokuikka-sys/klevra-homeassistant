"""⚡ PISTORASIAN TILA SÄHKÖKATKON JÄLKEEN (Niko 23.12.2026: jääkaapin pistorasian pitää kytkeytyä päälle, kun sähkö palaa).

`kaynnistystila {entiteetti}` vain lukee. `{entiteetti, aseta: true}` kirjoittaa AINOASTAAN arvon «päälle» ja vain laitteeseen, jonka asukas
on merkinnyt kodinkoneeksi tai energiamittariksi (suojatut.py). Muuta asetusta ei kirjoiteta, eikä mitään muuteta itsestään.
  · Shelly Gen2+: `Switch.GetConfig` / `SetConfig`, avain `initial_state` (off | on | restore_last | match_input). Gen1 → ei_tuettu.
  · Zigbee (ZHA, Zigbee2MQTT), Matter ja Tuya: saman laitteen valintaentiteetti (`start_up_on_off`, `power_on_behavior`, `relay_status` …).
🔴 Kanavaa ei arvata: jos laitteella on monta valintaa eikä oikeaa tiedetä → ei_tunnistu. Tuntematon arvo on tuntematon, ei «päälle»."""
from __future__ import annotations

import asyncio
import re

from .suojatut import SUOJATUT_AVAIN

PAALLE, POIS, ENTINEN, KYTKIN, TUNTEMATON = "paalle", "pois", "entinen", "kytkin", "tuntematon"
SHELLY = {"on": PAALLE, "off": POIS, "restore_last": ENTINEN, "match_input": KYTKIN}
VALINNAT = {"on": PAALLE, "poweron": PAALLE, "off": POIS, "poweroff": POIS, "toggle": "vaihto",
            "previous": ENTINEN, "previousvalue": ENTINEN, "previousstate": ENTINEN, "last": ENTINEN, "laststate": ENTINEN,
            "memory": ENTINEN, "restore": ENTINEN}
AVAIN = re.compile(r"start_?up_?on_?off|power_on_(behaviou?r|state)|power_outage_memory|relay_status", re.I)
ENTITEETTI = re.compile(r"(switch|light)\.[a-z0-9_]{1,214}")
SHELLY_KANAVA = re.compile(r"^([0-9A-Fa-f]{12})-switch:(\d{1,2})$")
AIKARAJA, ODOTUS_S = 15, 10


class Virhe(Exception):
    """Hylkäys; viesti = syykoodi."""


def pyynto(tiedot):
    t = tiedot if isinstance(tiedot, dict) else {}
    e, aseta = t.get("entiteetti"), t.get("aseta", False)
    if not isinstance(e, str) or not ENTITEETTI.fullmatch(e) or type(aseta) is not bool:
        raise Virhe("kaynnistystila_ei_kelpaa")
    return e, aseta


def tulkitse(arvo):
    """Valinnan arvo → tila. Puhdas."""
    return VALINNAT.get(re.sub(r"[^a-z]", "", str(arvo or "").lower()), TUNTEMATON)


def valitse(kytkimen_tunnus, ehdokkaat):
    """Oikea valinta saman laitteen ehdokkaista [(entiteetti, unique_id)]. Monta → vain, jos täsmälleen yksi alkaa kytkimen omalla tunnuksella (ZHA). Puhdas."""
    if len(ehdokkaat) <= 1:
        return ehdokkaat[0][0] if ehdokkaat else None
    omat = [e for e, u in ehdokkaat if kytkimen_tunnus and str(u).startswith(f"{kytkimen_tunnus}-")]
    if len(omat) != 1:
        raise Virhe("ei_tunnistu")
    return omat[0]


async def shelly(rpc, kanava, aseta):
    """Lue tai aseta Shellyn `initial_state`."""
    async def kutsu(metodi, runko):
        return await asyncio.wait_for(rpc.call_rpc(metodi, runko), AIKARAJA) or {}

    ennen = SHELLY.get((await kutsu("Switch.GetConfig", {"id": kanava})).get("initial_state"), TUNTEMATON)
    if not aseta or ennen == PAALLE:
        return {"tulos": "luettu", "tila": ennen}
    await kutsu("Switch.SetConfig", {"id": kanava, "config": {"initial_state": "on"}})
    if (await kutsu("Switch.GetConfig", {"id": kanava})).get("initial_state") != "on":
        raise Virhe("ei_vahvistunut")
    return {"tulos": "asetettu", "tila": PAALLE}


async def valinta(hass, eid, aseta):
    """Lue tai aseta Zigbeen, Matterin tai Tuyan valintaentiteetti."""
    s = hass.states.get(eid)
    if s is None or s.state == "unavailable":
        raise Virhe("ei_yhteytta")
    ennen = tulkitse(s.state)
    if not aseta or ennen == PAALLE:
        return {"tulos": "luettu", "tila": ennen}
    arvo = next((o for o in s.attributes.get("options") or [] if tulkitse(o) == PAALLE), None)
    if arvo is None:
        raise Virhe("ei_tuettu")
    await hass.services.async_call("select", "select_option", {"entity_id": eid, "option": arvo}, blocking=True)
    for _ in range(ODOTUS_S * 2):
        s = hass.states.get(eid)
        if s is not None and s.state == arvo:
            return {"tulos": "asetettu", "tila": PAALLE}
        await asyncio.sleep(0.5)
    raise Virhe("ei_vahvistunut")


async def aja(hass, tiedot, shelly_rpc):
    """`shelly_rpc(mac)` = RPC-yhteys HA:n Shelly-merkinnästä."""
    from homeassistant.helpers import entity_registry as er

    eid, aseta = pyynto(tiedot)
    if aseta and eid not in getattr(hass.data.get(SUOJATUT_AVAIN), "laitteet", {}):
        raise Virhe("vain_suojatulle")
    r = er.async_get(hass)
    rivi = r.async_get(eid)
    if rivi is None or not rivi.device_id:
        raise Virhe("ei_tuettu")
    osat = er.async_entries_for_device(r, rivi.device_id)
    # Kytkin voi näkyä valona (switch_as_x): silloin rele on saman laitteen ainoa Shelly-kytkin.
    releet = [rivi] if rivi.platform == "shelly" else [x for x in osat if x.platform == "shelly" and x.domain == "switch"]
    if releet:
        if len(releet) > 1:
            raise Virhe("ei_tunnistu")
        m = SHELLY_KANAVA.match(str(releet[0].unique_id))
        if m is None:
            raise Virhe("ei_tuettu")
        return await shelly(shelly_rpc(m[1].lower()), int(m[2]), aseta)
    kohde = valitse(rivi.unique_id, [(x.entity_id, x.unique_id) for x in osat if x.domain == "select" and not x.disabled_by
                                     and (AVAIN.search(str(x.translation_key or "")) or AVAIN.search(str(x.unique_id)))])
    if kohde is None:
        raise Virhe("ei_tuettu")
    return await valinta(hass, kohde, aseta)
