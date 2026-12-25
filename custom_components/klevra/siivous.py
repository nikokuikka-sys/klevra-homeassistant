"""🧹 Tyhjien «Klevra Home» -laitteiden siivous (HALLINTA 121, Home 1 22.12.2026).

Uudemmassa HA:ssa vanha liitostapa loi Klevran merkinnälle omia tyhjiä laitteita (korjattu 1.153.6:ssa, mutta laitteet jäivät).
Säännöt:
  · tunnistus VAIN rekisteristä, ei koskaan nimen perusteella (uudempi HA nimeää nimettömän laitteen merkinnän otsikolla)
  · laite kuuluu vain Klevran merkinnöille, eikä sillä ole yhtään entiteettiä (myös pois käytöstä olevat ovat entiteettejä)
  · ei alilaitteita eikä laitteita, jotka kulkevat sen kautta (vanhemman poisto veisi alilaitteet mukanaan)
  · ei Klevran omia keskuslaitteita (tunniste `klevra` tai palvelulaite)
  · poisto vain käyttäjän vahvistamalle luettelolle, ja ehdot tarkistetaan uudelleen juuri ennen jokaista poistoa
"""
from __future__ import annotations

from . import laiterekisteri
from .laitetunnus import emo_id, laitekentta

DOMAIN = "klevra"
MAKSIMI = 500


def tyhjat(hass) -> list[dict]:
    """[{id, nimi}] poistettavissa olevat tyhjät laitteet (molemmat merkinnät, jos niitä on kaksi)."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    rek = dr.async_get(hass)
    omat = {e.entry_id for e in hass.config_entries.async_entries(DOMAIN)}
    kaikki = laiterekisteri.kaikki_laitteet(hass, rek)
    varatut = {e.device_id for e in er.async_get(hass).entities.values() if e.device_id}
    varatut |= {emo_id(d) for d in kaikki}
    lapset = getattr(dr, "async_entries_for_parent_device", None)      # vain uudessa HA:ssa
    ulos = []
    for d in kaikki:
        entryt = laiterekisteri.laitteen_entryt(d)
        if not entryt or not entryt <= omat or d.id in varatut:
            continue
        if any(x and x[0] == DOMAIN for x in d.identifiers or ()) or laitekentta(d, "entry_type"):
            continue
        if lapset is not None and lapset(rek, d.id):
            continue
        ulos.append({"id": d.id, "nimi": str(d.name_by_user or d.name or "")[:80]})
    return ulos


def siivoa(hass, idt) -> dict:
    """Poista annetut laitteet, jos ne ovat yhä tyhjiä. Muut ohitetaan."""
    from homeassistant.helpers import device_registry as dr

    rek = dr.async_get(hass)
    pyydetyt = list(dict.fromkeys(idt))
    poistettu = 0
    for i in pyydetyt:
        if any(x["id"] == i for x in tyhjat(hass)):
            rek.async_remove_device(i)
            poistettu += 1
    return {"poistettu": poistettu, "ohitettu": len(pyydetyt) - poistettu}
