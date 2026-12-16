"""📜 LAITTEEN HISTORIA (1.48.0, korjausehdotus klevra-home #187).

[Niko 16.12.2026: «Saisitko joku laitteen historian milloin se on syttynyt ja milloin se on sammunut … ja onko se
käynnistetty kytkimestä vai liiketunnistin vai ajastus»]

Lähde on Home Assistantin oma lokikirja (logbook): se tietää jokaisen tilamuutoksen kontekstin eli sen, mikä muutoksen
aiheutti (automaatio ja sen laukaisin, palvelukutsu käyttäjältä, toinen laite). Jos lokikirjaa ei saada luettua, tilat
luetaan tallentimesta ilman syytä: aikajana on silloinkin oikea, syy vain puuttuu («tuntematon»).

`luokittele()` on puhdas ja testattu: se päättää lokikirjan rivistä lajin ja suomenkielisen selitteen.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

MAKSIMI_TUNNIT = 24 * 31
MAKSIMI_RIVIT = 300
PAALLA = {"on", "open", "playing", "heat", "cool", "heat_cool", "auto", "dry", "fan_only"}

LIIKE_SANAT = ("motion", "occupancy", "presence", "liike", "lasna", "läsnä", "pir")
KOTIPOISSA_TAPAHTUMA = "klevra_kotipoissa_toimi"   # kotipoissa.py TOIMI_TAPAHTUMA (#361)
KOTIPOISSA_VALINTA = "select.klevra_kotona_poissa"
AIKA_SANAT = ("time", "sun", "aurinko", "kello", "ajastus", "laiteajastus", "ulkovalot")


def _pieni(x):
    return str(x or "").lower()


def luokittele(rivi: dict) -> dict:
    """Lokikirjan rivi → {syy, selite}. Syy on yksi: kotipoissa, ajastus, liike, automaatio, skripti, kayttaja, klevra,
    laite, kytkin."""
    ce = _pieni(rivi.get("context_entity_id"))
    nimi = rivi.get("context_entity_id_name") or rivi.get("context_name") or rivi.get("context_entity_id") or ""
    lahde = _pieni(rivi.get("context_source")) + " " + _pieni(rivi.get("context_message"))
    if _pieni(rivi.get("context_event_type")) == KOTIPOISSA_TAPAHTUMA or ce == KOTIPOISSA_VALINTA:
        viesti = str(rivi.get("context_message") or "").strip()
        return {"syy": "kotipoissa", "selite": "Kotona/Poissa: " + viesti if viesti else "Kotona/Poissa-tila"}
    if ce.startswith("automation."):
        if any(s in lahde for s in LIIKE_SANAT) or ("binary_sensor." in lahde and "door" not in lahde):
            return {"syy": "liike", "selite": f"Liiketunnistin automaatiolla «{nimi}»"}
        if any(s in lahde for s in AIKA_SANAT) or any(s in ce for s in ("ajastus", "ulkovalot")):
            return {"syy": "ajastus", "selite": f"Ajastus «{nimi}»"}
        return {"syy": "automaatio", "selite": f"Automaatio «{nimi}»"}
    if ce.startswith("script."):
        return {"syy": "skripti", "selite": f"Skripti «{nimi}»"}
    if rivi.get("context_user_id"):
        return {"syy": "kayttaja", "selite": "Käyttäjä Home Assistantista"}
    if _pieni(rivi.get("context_event_type")) == "call_service":
        # Palvelukutsu ilman käyttäjää: Klevra (silta kutsuu ilman käyttäjää) tai jokin integraatio.
        return {"syy": "klevra", "selite": "Klevra tai integraatio"}
    if ce:
        if any(s in ce for s in LIIKE_SANAT):
            return {"syy": "liike", "selite": f"Liiketunnistin «{nimi}»"}
        return {"syy": "laite", "selite": f"Laite «{nimi}»"}
    return {"syy": "kytkin", "selite": "Laite itse: seinäkytkin, painike tai laitteen oma toiminto"}


def _aika(arvo):
    if isinstance(arvo, (int, float)):
        return datetime.fromtimestamp(arvo, tz=timezone.utc)
    if isinstance(arvo, datetime):
        return arvo if arvo.tzinfo else arvo.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(arvo))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def kokoa(eid: str, rivit: list, raja: int = MAKSIMI_RIVIT) -> dict:
    """Lokikirjan rivit → uusin ensin, vain tämän entiteetin tilamuutokset; peräkkäiset samat tilat yhdistetään."""
    tapahtumat = []
    edellinen = None
    for r in sorted((x for x in rivit if isinstance(x, dict)), key=lambda x: (_aika(x.get("when")) or datetime.min.replace(tzinfo=timezone.utc))):
        if r.get("entity_id") != eid or r.get("state") in (None, "", "unknown"):
            continue
        tila = str(r.get("state"))
        if tila == edellinen:
            continue
        edellinen = tila
        a = _aika(r.get("when"))
        if a is None:
            continue
        s = luokittele(r) if tila not in ("unavailable",) else {"syy": "yhteys", "selite": "Laite ei ollut tavoitettavissa"}
        tapahtumat.append({"aika": a.isoformat(), "tila": tila, "paalla": tila in PAALLA, **s})
    tapahtumat.reverse()
    paalle = sum(1 for t in tapahtumat if t["paalla"])
    return {"entiteetti": eid, "tapahtumat": tapahtumat[:raja], "paalle_kertaa": paalle, "katkaistu": len(tapahtumat) > raja}


def rajat(loppu: datetime, tunnit: int, jalkeen=None):
    """(alku, käytetty jalkeen). Klevra-home #416: `jalkeen` (epoch s) = sovelluksen edellinen haku → vain sen jälkeiset
    muutokset. Jakson ulkopuolinen tai kelvoton `jalkeen` ei rajaa (koko jakso, käytetty None)."""
    alku = loppu - timedelta(hours=tunnit)
    if jalkeen is None:
        return alku, None
    j = _aika(jalkeen) if isinstance(jalkeen, (int, float)) and jalkeen == jalkeen else None
    if j is None or j <= alku or j >= loppu:
        return alku, None
    return j, j.timestamp()


async def hae(hass, eid: str, tunnit: int = 48, jalkeen=None) -> dict:
    """Lue lokikirja (tai tallennin) jaksolta ja kokoa historia. `jalkeen` (#416): vain sen jälkeiset muutokset."""
    tunnit = max(1, min(int(tunnit or 48), MAKSIMI_TUNNIT))
    loppu = datetime.now(timezone.utc)
    alku, kaytetty = rajat(loppu, tunnit, jalkeen)
    from homeassistant.components.recorder import get_instance

    rec = get_instance(hass)
    rivit = None
    try:
        from homeassistant.components.logbook.helpers import async_determine_event_types
        from homeassistant.components.logbook.processor import EventProcessor

        tyypit = async_determine_event_types(hass, [eid], None)
        ep = EventProcessor(hass, tyypit, [eid], None, None, timestamp=True, include_entity_name=True)
        rivit = await rec.async_add_executor_job(ep.get_events, alku, loppu)
        lahde = "lokikirja"
    except Exception:  # noqa: BLE001 — lokikirjan sisäinen rajapinta vaihtelee versioittain
        rivit = None
    if rivit is None:
        from homeassistant.components.recorder import history

        # Alkutila vain koko jaksolle: «jälkeen»-haussa se näkyisi uutena muutoksena.
        # 🔴 HA:n järjestys: no_attributes, descending, limit, include_start_time_state. Aiempi (eid, False, None, kaytetty is None) asetti
        # limit = True (= LIMIT 1) koko jaksolle: historiassa oli yksi rivi.
        tilat = await rec.async_add_executor_job(history.state_changes_during_period, hass, alku, loppu, eid, True, False, None,
                                                 kaytetty is None)
        rivit = [{"entity_id": eid, "state": s.state, "when": s.last_changed} for s in (tilat or {}).get(eid, [])]
        lahde = "tallennin"
        tulos = kokoa(eid, rivit)
        for t in tulos["tapahtumat"]:
            if t["syy"] == "kytkin":
                t.update(syy="tuntematon", selite="Syy ei tiedossa (lokikirja ei käytössä)")
    else:
        tulos = kokoa(eid, rivit)
    return {**tulos, "tunnit": tunnit, "lahde": lahde, **({"jalkeen": kaytetty} if kaytetty is not None else {})}
