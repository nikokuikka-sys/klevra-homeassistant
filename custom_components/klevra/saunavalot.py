"""🧖 Saunatilan valot: mitä alkuautomaatio sytytti ja miten ne palautetaan. Ilman Home Assistantin tuonteja, jotta säännöt testataan ilman sitä."""
import logging

_LOGGER = logging.getLogger(__name__)


def _lista(x):
    return x if isinstance(x, list) else ([] if x is None else [x])


def sauna_valot(conf):
    """Alkuautomaation sytyttämät valot ja kytkimet."""
    ulos = []
    for a in _lista(conf.get("actions") or conf.get("action")):
        if isinstance(a, dict) and (a.get("service") or a.get("action")) in ("light.turn_on", "switch.turn_on"):
            ulos += [e for e in _lista((a.get("target") or {}).get("entity_id") or (a.get("data") or {}).get("entity_id")) if isinstance(e, str)]
    return ulos


def sauna_asetukset(conf):
    """{valo: data} alkuautomaation sytytyksistä."""
    ulos = {}
    for a in _lista(conf.get("actions") or conf.get("action")):
        if isinstance(a, dict) and (a.get("service") or a.get("action")) in ("light.turn_on", "switch.turn_on"):
            for e in _lista((a.get("target") or {}).get("entity_id") or (a.get("data") or {}).get("entity_id")):
                if isinstance(e, str):
                    ulos[e] = a.get("data") or {}
    return ulos


async def palauta_valo(hass, eid, data, aiempi):
    """Saunatilan valo takaisin tilaan ennen saunaa (poistettu valo ja käsin lopetus). 🔴 Ilman muistia tai käsin säädettyyn ei kosketa."""
    from . import suojatut

    tila = hass.states.get(eid)
    if tila is None or aiempi is None or tila.state != "on":
        return
    pct, nyt_k = (data or {}).get("brightness_pct"), tila.attributes.get("brightness")
    if pct is not None and nyt_k is not None and abs(nyt_k - pct * 255 / 100) > 13:
        return                                           # asukas on säätänyt
    domain = eid.split(".", 1)[0]
    try:
        if aiempi["tila"] == "off":
            await suojatut.kutsu(hass, domain, "turn_off", {"entity_id": eid}, blocking=False)
        elif aiempi.get("kirkkaus") is not None and domain == "light":
            await suojatut.kutsu(hass, domain, "turn_on", {"entity_id": eid, "brightness": aiempi["kirkkaus"]}, blocking=False)
    except Exception:  # noqa: BLE001
        _LOGGER.warning("saunatilan valoa ei saatu palautettua")
