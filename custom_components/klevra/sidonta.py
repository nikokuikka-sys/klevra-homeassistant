"""Kytkimen kanavan sidonta valoon (1.18.0, Niko 14.12.2026).

«laitteen alla … pystyisin parittamaan sille kytkimen … jos on neljä kanavainen painike voisi valita mikä kanava ohjaa ja
painike 1 ohjaa valoa päälle ja pois»

Sidonta on Zigbeen oma suora yhteys (ZDO Bind_req): kytkimen valittu kanava (endpoint) lähettää On/Off- ja
himmennyskäskynsä suoraan valolle. Se toimii myös, kun Home Assistant on pois päältä, ja molemmat laitteet pysyvät
Home Assistantissa (toisin kuin Touchlink, joka vie himmentimen pois verkosta). Vapaat kanavat jäävät automaatioille.

Tämä moduuli on puhdas (ei Home Assistantia eikä zigpyä), jotta valintasääntö voidaan testata ilman niitä.
"""

#: Sidottavat klusterit: päälle/pois ja himmennys. Muita (esim. värit, scenet) ei sidota kytkimeltä.
ONOFF = 0x0006
TASO = 0x0008
SIDOTTAVAT = (ONOFF, TASO)


class SidontaVirhe(ValueError):
    """Syykoodi, joka palautetaan sovellukselle sellaisenaan."""


def kanavat(lahde):
    """Kytkimen kanavat: endpointit, joilta lähtee On/Off-käsky (out-klusteri 0x0006). Järjestyksessä 1, 2, 3, 4…

    lahde: {endpoint: {"in": iterable[klusteri], "out": iterable[klusteri]}}
    """
    return sorted(ep for ep, k in lahde.items() if ONOFF in set(k.get("out") or ()))


def parit(lahde, kohde, kanava):
    """Sidottavat parit (lähde-endpoint, klusteri, kohde-endpoint) valitulle kanavalle.

    Vain valittu kanava sidotaan: neljän kanavan kytkimen muut kanavat jäävät vapaiksi. Kohteen endpoint on
    ensimmäinen, joka ottaa klusterin vastaan (in). Heittää SidontaVirhe(syy), jos sidottavaa ei ole.
    """
    try:
        kanava = int(kanava)
    except (TypeError, ValueError):
        raise SidontaVirhe("kanava_ei_kelpaa") from None
    if kanava not in kanavat(lahde):
        raise SidontaVirhe("kanava_ei_kelpaa")
    ulos = set(lahde[kanava].get("out") or ())
    tulos = []
    for klusteri in SIDOTTAVAT:
        if klusteri not in ulos:
            continue
        kohde_ep = next((ep for ep in sorted(kohde) if klusteri in set(kohde[ep].get("in") or ())), None)
        if kohde_ep is not None:
            tulos.append((kanava, klusteri, kohde_ep))
    if not any(k == ONOFF for _, k, _ in tulos):
        # Kohde ei ota vastaan päälle/pois-käskyä (esim. anturi): sidonta ei tekisi mitään.
        raise SidontaVirhe("kohde_ei_ohjattava")
    return tulos


def onnistui(vastaus, purku=False):
    """ZDO Bind_rsp / Unbind_rsp -> onnistuiko. Vastaus on lista, jonka ensimmäinen on tila (0 = SUCCESS).

    Purussa «NO_ENTRY» (0x88, sidontaa ei ollut) on sama kuin onnistunut: lopputulos on, ettei sidontaa ole.
    """
    if isinstance(vastaus, BaseException) or not isinstance(vastaus, (list, tuple)) or not vastaus:
        return False
    tila = vastaus[0]
    nimi = getattr(tila, "name", None)
    try:
        arvo = int(tila)
    except (TypeError, ValueError):
        arvo = None
    if nimi == "SUCCESS" or arvo == 0:
        return True
    return bool(purku and (nimi == "NO_ENTRY" or arvo == 0x88))
