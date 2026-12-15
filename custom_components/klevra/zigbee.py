"""Ohjattu Zigbee-liitos (1.34.0, Niko 15.12.2026: «zigbee pari liitoksesta … että se oikeasti hakee ja näyttää ja ohjatusti»).

Home Assistantin oma «Lisää laite» näyttää jokaisen liittyvän laitteen vaiheittain: «Laite löydetty» → «Haastattelun
aloittaminen» → «Laite on käyttövalmis». Tiedot tulevat ZHA:n dispatcher-viesteistä (`zha_gateway_message`), joita
HA:n websocket `zha/devices/permit` välittää selaimelle. Klevra kuuntelee samoja viestejä liitoksen ajan ja kokoaa
niistä tilan, jonka sovellus lukee `zigbee_seuranta`-toiminnolla.

🔴 Vaihe ei koskaan palaa taaksepäin: myöhässä saapuva «liittyi» ei peitä jo valmista laitetta.
🔴 Puhdas osa (`ZigbeeSeuranta`) ilman Home Assistantia: `tests/test_zigbee.py`.
"""
from __future__ import annotations

import re

# ZHA:n vakiot (zha.application.const). Luetaan ajossa; nämä ovat varalla, jos tuonti ei onnistu.
GW_MSG = "zha_gateway_message"
TYYPPI_LIITTYI = "device_joined"
TYYPPI_RAAKA = "raw_device_initialized"
TYYPPI_VALMIS = "device_fully_initialized"

VAIHEET = ("liittyi", "haastatellaan", "valmis")
_VAIHE = {TYYPPI_LIITTYI: "liittyi", TYYPPI_RAAKA: "haastatellaan", TYYPPI_VALMIS: "valmis"}
KATTO = 30                    # enintään näin monta laitetta yhdessä liitoksessa
JALKIAIKA_S = 120             # kuunnellaan vielä verkon sulkeuduttua (haastattelu voi kestää)
_IEEE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){7}$")
_TUNTEMATON = {"", "unknown", "unk_manufacturer", "unk_model", "none"}


def _teksti(v, pituus=80):
    if v is None:
        return None
    s = str(v).strip()
    return s[:pituus] if s and s.lower() not in _TUNTEMATON else None


def vakiot():
    """ZHA:n todelliset vakiot, jos kirjasto on saatavilla."""
    try:
        from zha.application import const as c  # type: ignore
        return (getattr(c, "ZHA_GW_MSG", GW_MSG), getattr(c, "ZHA_GW_MSG_DEVICE_JOINED", TYYPPI_LIITTYI),
                getattr(c, "ZHA_GW_MSG_RAW_INIT", TYYPPI_RAAKA), getattr(c, "ZHA_GW_MSG_DEVICE_FULL_INIT", TYYPPI_VALMIS))
    except Exception:  # noqa: BLE001 — vanha tai puuttuva kirjasto: varavakiot
        return GW_MSG, TYYPPI_LIITTYI, TYYPPI_RAAKA, TYYPPI_VALMIS


class ZigbeeSeuranta:
    """Yhden liitoskerran laitteet ja niiden vaiheet."""

    def __init__(self):
        self.asti = 0.0
        self.alkoi = 0.0
        self.laitteet: dict[str, dict] = {}

    def aloita(self, sekunnit: int, nyt: float, jatka: bool = False) -> None:
        """Uusi liitos. `jatka` säilyttää edellisen kerran laitteet («Jatka hakua»)."""
        if not jatka:
            self.laitteet = {}
            self.alkoi = nyt
        self.asti = nyt + sekunnit

    def kuuntelee(self, nyt: float) -> bool:
        return self.asti > 0 and nyt < self.asti + JALKIAIKA_S

    def viesti(self, data, nyt: float, tyypit=(TYYPPI_LIITTYI, TYYPPI_RAAKA, TYYPPI_VALMIS)) -> bool:
        """ZHA:n viesti → tila. Palauttaa True, jos jokin muuttui."""
        if not isinstance(data, dict) or not self.kuuntelee(nyt):
            return False
        tyyppi = data.get("type")
        if tyyppi not in tyypit:
            return False
        vaihe = VAIHEET[tyypit.index(tyyppi)]
        info = data.get("device_info")
        if not isinstance(info, dict):
            return False
        ieee = str(info.get("ieee") or "").lower()
        if not _IEEE.match(ieee):
            return False
        rivi = self.laitteet.get(ieee)
        if rivi is None:
            if len(self.laitteet) >= KATTO:
                return False
            rivi = self.laitteet[ieee] = {"ieee": ieee, "vaihe": vaihe, "nahty": nyt}
        elif VAIHEET.index(vaihe) < VAIHEET.index(rivi["vaihe"]):
            return False
        rivi["vaihe"] = vaihe
        rivi["paivitetty"] = nyt
        for avain, kentta in (("valmistaja", "manufacturer"), ("malli", "model")):
            arvo = _teksti(info.get(kentta))
            if arvo:
                rivi[avain] = arvo
        nimi = _teksti(info.get("user_given_name")) or None
        if nimi:
            rivi["nimi"] = nimi
        reg = _teksti(info.get("device_reg_id"), 64)
        if reg:
            rivi["laite_id"] = reg
        return True

    def julkinen(self, nyt: float, laite_id=None) -> dict:
        """Sovellukselle: auki, jäljellä, laitteet uusin ensin. `laite_id(ieee)` täydentää rekisterin tunnuksen."""
        rivit = []
        for r in sorted(self.laitteet.values(), key=lambda x: x.get("nahty", 0), reverse=True):
            ulos = {k: r[k] for k in ("ieee", "vaihe", "valmistaja", "malli", "nimi", "laite_id") if k in r}
            if "laite_id" not in ulos and laite_id is not None:
                tunnus = laite_id(r["ieee"])
                if tunnus:
                    ulos["laite_id"] = tunnus
            ulos["sekuntia"] = max(0, int(nyt - r.get("nahty", nyt)))
            rivit.append(ulos)
        return {"auki": nyt < self.asti, "jaljella_s": max(0, int(self.asti - nyt)), "liittyvat": rivit}
