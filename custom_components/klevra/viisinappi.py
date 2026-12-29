"""🎛️ IKEA TRÅDFRI -kaukosäädin E1524/E1810: viisi painiketta yhdessä Zigbee-kanavassa (Niko 29.12.2026 klo 10.44).

Kanava ei erota painikkeita, joten painike päätellään komennosta ja sen argumenteista. Arvot: zha-quirks 0.0.157, `zhaquirks/ikea/fivebtnremote.py`
(`device_automation_triggers`); testi tests_ha/test_viisinappi_ha.py vertaa ne asennettuun pakettiin. Puhdas.
Painike saa oman numeron Zigbee-kanavien (1–240) yläpuolelta: historia, oppiminen ja kartta erottavat painikkeet samoin kuin kanavat."""
from __future__ import annotations

MALLI = "TRADFRI remote control"
KANAVA = 1                                        # laitteen ainoa oikea kanava
PAINIKKEET = ("keski", "ylos", "alas", "vasen", "oikea")
NUMERO = {p: 241 + i for i, p in enumerate(PAINIKKEET)}
NIMI = {n: p for p, n in NUMERO.items()}
#: Valoon sidottu kaukosäädin lähettää valolle nämä. Vasen ja oikea eivät ohjaa sidottua valoa.
SIDOTTAVAT = tuple(NUMERO[p] for p in ("keski", "ylos", "alas"))

#: (painike, tapa) → (type, subtype, komento, klusteri, params)
ELEET = {
    ("keski", "lyhyt"): ("remote_button_short_press", "turn_on", "toggle", 6, {}),
    ("keski", "pitka"): ("remote_button_long_press", "turn_on", "release", 5, {"param1": 0}),
    ("ylos", "lyhyt"): ("remote_button_short_press", "dim_up", "step_with_on_off", 8, {"step_mode": 0}),
    ("ylos", "pitka"): ("remote_button_long_press", "dim_up", "move_with_on_off", 8, {"move_mode": 0}),
    ("ylos", "vapautus"): ("remote_button_long_release", "dim_up", "stop_with_on_off", 8, {}),
    ("alas", "lyhyt"): ("remote_button_short_press", "dim_down", "step", 8, {"step_mode": 1}),
    ("alas", "pitka"): ("remote_button_long_press", "dim_down", "move", 8, {"move_mode": 1}),
    ("alas", "vapautus"): ("remote_button_long_release", "dim_down", "stop", 8, {}),
    ("vasen", "lyhyt"): ("remote_button_short_press", "left", "press", 5, {"param1": 257, "param2": 13, "param3": 0}),
    ("vasen", "pitka"): ("remote_button_long_press", "left", "hold", 5, {"param1": 3329, "param2": 0}),
    ("oikea", "lyhyt"): ("remote_button_short_press", "right", "press", 5, {"param1": 256, "param2": 13, "param3": 0}),
    ("oikea", "pitka"): ("remote_button_long_press", "right", "hold", 5, {"param1": 3328, "param2": 0}),
}


def onko(malli) -> bool:
    return str(malli or "").strip().casefold() == MALLI.casefold()


def tunnista(data):
    """zha_event → (painike, tapa) tai None. Tuntematonta komentoa tai argumenttia ei arvata painikkeeksi."""
    if not isinstance(data, dict) or not isinstance(data.get("command"), str):
        return None
    p = data.get("params") if isinstance(data.get("params"), dict) else {}
    for avain, (_ty, _su, komento, klusteri, params) in ELEET.items():
        if data["command"] == komento and data.get("cluster_id") in (None, klusteri) and all(k in p and p[k] == v for k, v in params.items()):
            return avain
    return None


def laukaisin(painike, tapa):
    """Laitelaukaisimen (type, subtype) tai None."""
    e = ELEET.get((painike, tapa))
    return e[:2] if e and tapa != "vapautus" else None


def tapahtuma(ieee, painike, tapa):
    """Automaation event_data, kun laite ei tarjoa laitelaukaisinta."""
    _ty, _su, komento, klusteri, params = ELEET[(painike, tapa)]
    return {"device_ieee": ieee, "endpoint_id": KANAVA, "cluster_id": klusteri, "command": komento, **({"params": dict(params)} if params else {})}


def laukaisimesta(tyyppi, alatyyppi):
    """Laitelaukaisin → (painike, tapa) tai None."""
    return next((a for a, e in ELEET.items() if e[:2] == (tyyppi, alatyyppi)), None)
