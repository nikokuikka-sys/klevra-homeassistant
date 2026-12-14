"""Laiteryhmät (1.17.0, Niko 14.12.2026).

«laitteita voi laittaa ryhmään ja tietyn ryhmän voi myös liittää ajastukseen yksittäisten laitteiden lisäksi
… ulkovalot … ryhmä ilta jossa on tietyt laitteet»

Ryhmä on Home Assistantissa oma kytkin (`switch.<nimi>`, switch.py). Päälle/pois ohjaa kaikkia jäseniä, ja tila on
«päällä», kun yksikin jäsen on päällä. Koska ryhmä on tavallinen entiteetti, se näkyy Klevra Homessa laitteena ja
kelpaa jokaiseen ajastukseen ja vahtiin, ja ajastus ajetaan kotona myös nettikatkossa. Jäsenmuutos ei vaadi
ajastusten uudelleenkirjoitusta: ajastus ohjaa ryhmää, ryhmä jäseniään.

Tämä moduuli on puhdas (ei Home Assistantia), jotta säännöt voidaan testata ilman sitä.
"""
import re

#: Jäsenten lajit: vain päälle/pois-ohjattavat. Ryhmä ryhmässä ei kelpaa (kehä).
JASEN_DOMAINIT = ("light", "switch", "fan", "input_boolean")
RYHMA_KATTO = 30
JASEN_KATTO = 20
NIMI_KATTO = 40


class RyhmaVirhe(ValueError):
    """Syykoodi, joka palautetaan sovellukselle sellaisenaan."""


def ryhma_id(nimi):
    """Pysyvä tunniste nimestä: «Ilta» → `ilta`, «Yö ulko» → `yo_ulko`."""
    t = str(nimi or "").strip().lower()
    t = t.replace("ä", "a").replace("ö", "o").replace("å", "a")
    t = re.sub(r"[^a-z0-9]+", "_", t).strip("_")
    return t[:30]


def tarkista(nimi, jasenet, olemassa, ryhmat_entiteetit=(), jaettu=None):
    """Tarkista ryhmä. Palauttaa (nimi, jasenet) siistittynä tai heittää RyhmaVirhe(syy).

    olemassa:           Home Assistantissa nyt olevat entiteetit (joukko)
    ryhmat_entiteetit:  Klevran omat ryhmäkytkimet (ei sisäkkäisiä ryhmiä)
    jaettu:             valinnainen funktio eid → bool (käyttäjän «Jaettavat laitteet» -rajaus)
    """
    n = str(nimi or "").strip()[:NIMI_KATTO]
    if not n or not ryhma_id(n):
        raise RyhmaVirhe("ryhman_nimi_puuttuu")
    if not isinstance(jasenet, (list, tuple)):
        raise RyhmaVirhe("jasenet_puuttuvat")
    siistit = []
    for j in jasenet:
        e = str(j or "").strip()
        if not e or e in siistit:
            continue
        if e.split(".", 1)[0] not in JASEN_DOMAINIT:
            raise RyhmaVirhe("jasen_ei_kelpaa")
        if e in ryhmat_entiteetit:
            raise RyhmaVirhe("ryhma_ryhmassa")
        if e not in olemassa:
            raise RyhmaVirhe("jasenta_ei_loydy")
        if jaettu is not None and not jaettu(e):
            raise RyhmaVirhe("jasen_ei_jaettu")
        siistit.append(e)
    if not siistit:
        raise RyhmaVirhe("jasenet_puuttuvat")
    if len(siistit) > JASEN_KATTO:
        raise RyhmaVirhe("liikaa_jasenia")
    return n, siistit


def onko_paalla(tilat):
    """Ryhmän tila jäsenten tiloista: päällä, jos yksikin on päällä. None, jos yhtään tilaa ei tiedetä."""
    tunnetut = [t for t in tilat if t not in (None, "unknown", "unavailable")]
    if not tunnetut:
        return None
    return any(t == "on" for t in tunnetut)
