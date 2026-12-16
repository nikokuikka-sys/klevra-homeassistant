"""📜 Lokikirjan kuvaukset Klevran omille tapahtumille (korjausehdotus klevra-home #361).

`klevra_kotipoissa_toimi` laukaistaan ennen Kotona/Poissa-tilan palvelukutsuja samalla kontekstilla (kotipoissa.py),
joten HA:n lokikirja näyttää valon sammuttajaksi «Kotona/Poissa: Poissa – valot pois».
"""
from .kotipoissa import TOIMI_TAPAHTUMA, VALINTA_ID

DOMAIN = "klevra"


def kuvaa_kotipoissa(tapahtuma):
    data = tapahtuma.data or {}
    return {"name": "Kotona/Poissa", "message": str(data.get("viesti") or data.get("tila") or ""),
            "entity_id": data.get("entity_id") or VALINTA_ID}


def async_describe_events(hass, async_describe_event):
    """HA kutsuu tätä, kun lokikirja latautuu."""
    async_describe_event(DOMAIN, TOIMI_TAPAHTUMA, kuvaa_kotipoissa)
