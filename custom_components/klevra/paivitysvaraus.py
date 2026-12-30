"""🔒 PÄIVITYKSEN VARAUS: laite, jota Klevra Home tai Varttivahti ohjaa, ei saa laiteohjelmistopäivitystä itsestään (30.12.2026).

Päivitys käynnistää laitteen uudelleen: rele voi vaihtaa tilaa, ja ohjauksen komento voi hukkua käynnistyksen ajaksi. Sama tarkistus «Päivitä kaikki»
-erälle ja yöpäivitykselle (`hallinta.Hallinta._varaus`); tämä moduuli lukee sille kodin tiedot:
  · `laitteen_rivit`: laitteen KAIKKI entiteetit, myös osien (Shellyn kanavat) ja käytöstä poistetut. 🔴 Päivitysrivin oma lista
    (`laitteen_entiteetit`) on katkaistu 20:een eikä sisällä kanavia, joten varausta ei saa lukea siitä.
  · `laitteen_tilat`: niiden tilat «käytössä»-sääntöä varten (paivitystulos.varattu).
  · `kodin_ohjaus`: ohjaako lisäosa itse jotain laitteen entiteettiä (lämpöpiiri, lämmityksen ja latauksen aikataulu, kuormanhallinta, laturin katkosuoja,
    oppiva puhallin). Tiedot ovat kodin levyllä, joten tämä toimii myös ilman nettiä.
  · `yokielto`: yöllä kukaan ei paina nappia, joten releen käytön on oltava selvä (paivitapalatessa.PaivitaPalatessa.yokielto).

🔴 FAIL-CLOSED: virhe nousee kutsujalle, joka ohittaa laitteen. Tyhjä vastaus ei koskaan tarkoita «vapaa», ellei tietoa oikeasti luettu.
🔴 Tämä ei ohjaa mitään: se vain lukee rekisterit, tilat ja asetukset."""
from __future__ import annotations

import re

from .paivitapalatessa import KIELLETYT_LAJIT

_ENTITEETTI = re.compile(r"[a-z_]+\.[a-z0-9_]+")

#: hass.data-avain, kenttä ja syykoodi. Syykoodit ovat samat kuin palvelimen `varatut`-listassa (klevra-home src/services/varatut.js).
OHJAAJAT = (("klevra_lampopiiri", "j", "lampopiiri"), ("klevra_lammitys", "a", "porssiohjaus"), ("klevra_lataus", "a", "alylataus"),
            ("klevra_kuorma", "k", "kuormanhallinta"), ("klevra_laturivahti", "v", "alylataus"), ("klevra_puhaltimet", "data", "puhallin"))
#: Entiteetti, joka ohjaa jotain: sellaisen laitteen käytön on oltava selvä ennen yöpäivitystä.
OHJAAVAT = frozenset({"light", "switch", "cover", "vacuum", "lawn_mower", *KIELLETYT_LAJIT})


def ohjaava(rivi) -> bool:
    """Ohjaako entiteetti kuormaa? Laitteen asetuskytkin (lapsilukko, merkkivalo) ei ohjaa."""
    return rivi.domain in OHJAAVAT and (rivi.domain not in ("light", "switch") or rivi.entity_category is None)


def laitteen_rivit(hass, eid) -> list:
    """Päivitysentiteetin laitteen ja sen osien entiteettirivit, ilman päivitysentiteettiä itseään. Tyhjä, jos entiteetillä ei ole laitetta."""
    from homeassistant.helpers import device_registry, entity_registry

    from .laiterekisteri import osalaitteet

    er, dr = entity_registry.async_get(hass), device_registry.async_get(hass)
    rek = er.async_get(eid)
    if rek is None or not rek.device_id:
        return []
    laitteet = [rek.device_id, *(d.id for d in osalaitteet(hass, dr, rek.device_id))]
    # Pois käytöstä otettukin rele on kiinni laitteessa, ja palvelimen lista voi nimetä sen.
    return [x for i in dict.fromkeys(laitteet) for x in entity_registry.async_entries_for_device(er, i, include_disabled_entities=True) if x.entity_id != eid]


def laitteen_tilat(hass, eid) -> list:
    """[(entiteetti, tila, attribuutit)] «käytössä»-sääntöä varten. Käytössä oleva entiteetti ilman tilaa on mukana tilalla None: ohjattavalla
    entiteetillä se on «tila ei tiedossa», ei «vapaa». Käytöstä poistetulla ei ole tilaa, eikä sitä odoteta."""
    tilat = []
    for x in laitteen_rivit(hass, eid):
        st = hass.states.get(x.entity_id)
        if st is not None:
            tilat.append((x.entity_id, st.state, dict(st.attributes)))
        elif x.disabled_by is None:
            tilat.append((x.entity_id, None, {}))
    return tilat


def ohjatut(hass) -> dict:
    """{entiteetti: syykoodi}: kaikki, mitä lisäosan omat ohjaukset käyttävät (rele, anturi, virran säädin). Ensimmäinen syy jää voimaan.
    Asetukset luetaan sellaisina kuin ne ovat levyllä: myös tauolla oleva tai juuri päättynyt ohjaus varaa laitteen (liika ohitus on turvallinen)."""
    ulos = {}

    def kay(x, syy, syvyys=0):
        if syvyys > 6:
            return
        if isinstance(x, dict):
            for k, v in x.items():
                kay(k, syy, syvyys + 1)
                kay(v, syy, syvyys + 1)
        elif isinstance(x, (list, tuple, set)):
            for v in x:
                kay(v, syy, syvyys + 1)
        elif isinstance(x, str) and _ENTITEETTI.fullmatch(x):
            ulos.setdefault(x, syy)

    data = getattr(hass, "data", None) or {}       # testien riisutulla Home Assistantilla ei ole dataa, eikä silloin ohjauksiakaan
    for avain, kentta, syy in OHJAAJAT:
        o = getattr(data.get(avain), kentta, None)
        if o is not None:
            kay(o.talteen() if hasattr(o, "talteen") else o, syy)
    return ulos


def kodin_ohjaus(hass, entiteetit) -> str | None:
    """Syykoodi, jos lisäosa itse ohjaa jotain näistä entiteeteistä. `entiteetit` on kutsuttava: rekisteriä ei lueta, kun kodissa ei ole ohjauksia."""
    omat = ohjatut(hass)
    if not omat:
        return None
    lista = entiteetit()
    if lista is None:
        return "varaus_ei_tiedossa"
    return next((omat[e] for e in lista if e in omat), None)


def yokielto(hass, eid) -> str | None:
    """Yöpäivitys: miksi laitetta ei päivitetä ilman ihmistä. None = saa. Sama käyttösääntö kuin tilauksella «Päivitä, kun laite palaa»."""
    from .paivitapalatessa import PaivitaPalatessa, hae

    return (hae(hass) or PaivitaPalatessa(hass)).yokielto(eid)
