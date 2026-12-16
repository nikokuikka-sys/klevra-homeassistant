"""🔀 HA:n oman automaation kohteen vaihto ja irrotus (1.64.0, HALLINTA_VERSIO 42) [Niko 16.12.2026, korjausehdotus #347].

Puhdas moduuli: ei Home Assistantia. Kävelee automaation rivin (`automations.yaml`) ja vaihtaa tai poistaa yhden `entity_id`:n.
🔴 TURVALLISUUS: jos entiteetin poisto jättäisi toimen ilman kohdetta, KOKO TOIMI (tai laukaisin / ehto) poistetaan, ei pelkkää kohdetta.
Palvelukutsu ilman `target`-kohdetta voi koskea KAIKKIA saman domainin entiteettejä (esim. `light.turn_off`), joten tyhjäksi jäänyttä
kohdetta ei koskaan jätetä paikalleen. Juuritasolta ei poisteta mitään: se on virhe (`ha_automaatio_ei_muokattava`).
"""
import copy

ENTITEETTI = "entity_id"
OSIOT = ("trigger", "triggers", "condition", "conditions", "action", "actions", "sequence", "then", "else", "choose", "default", "repeat")
KATTO = 200   # enintään näin monta solmua yhden rivin kävelyssä (suojaa kehältä ja valtavilta riveiltä)


class EiMuokattava(Exception):
    """Rivi ei ole turvallisesti muokattavissa (blueprint, juuritason kohde, liian suuri)."""


def _kay(x, vanha, uusi, tila):
    """Palauttaa (uusi_arvo, poista_tama). `tila` = {"muutoksia": int, "solmuja": int}."""
    tila["solmuja"] += 1
    if tila["solmuja"] > KATTO * 50:
        raise EiMuokattava("liian_suuri")
    if isinstance(x, list):
        ulos = []
        for i in x:
            v, poista = _kay(i, vanha, uusi, tila)
            if poista:
                tila["muutoksia"] += 1
                tila["poistoja"] += 1
                continue
            ulos.append(v)
        return ulos, False
    if isinstance(x, dict):
        ulos = {}
        poista_tama = False
        for k, v in x.items():
            if k == ENTITEETTI:
                if isinstance(v, str) and v == vanha:
                    if uusi:
                        ulos[k] = uusi
                        tila["muutoksia"] += 1
                    else:
                        tila["muutoksia"] += 1
                        poista_tama = True
                elif isinstance(v, list) and any(isinstance(e, str) and e == vanha for e in v):
                    lista, nahty = [], set()
                    for e in v:
                        if isinstance(e, str) and e == vanha:
                            if not uusi:
                                continue
                            e = uusi
                        if e in nahty:
                            continue
                        nahty.add(e)
                        lista.append(e)
                    tila["muutoksia"] += 1
                    if lista:
                        ulos[k] = lista
                    else:
                        poista_tama = True
                else:
                    ulos[k] = v
                continue
            uv, poista = _kay(v, vanha, uusi, tila)
            if poista:
                # Lapsisolmu (esim. `target`) halusi poistua: koko tämä solmu (esim. toimi) poistuu, jotta kohteeton kutsu ei jää.
                poista_tama = True
            else:
                ulos[k] = uv
        return ulos, poista_tama
    return x, False


def muokkaa(rivi, vanha, uusi=None):
    """Vaihtaa (uusi annettu) tai poistaa (uusi tyhjä) entiteetin `vanha` rivillä.

    Palauttaa (uusi_rivi, muutoksia, tyhjeni). `tyhjeni`: laukaisimet tai toimet loppuivat (automaatio ei enää tee mitään järkevää).
    Heittää EiMuokattava: blueprint, juuritason kohde tai ei löydy ei-lupaa (kutsuja kertoo syyn)."""
    if not isinstance(rivi, dict):
        raise EiMuokattava("ei_rivi")
    if "use_blueprint" in rivi:
        raise EiMuokattava("blueprint")
    if not isinstance(vanha, str) or "." not in vanha:
        raise EiMuokattava("vanha_ei_kelpaa")
    if uusi is not None and (not isinstance(uusi, str) or "." not in uusi):
        raise EiMuokattava("uusi_ei_kelpaa")
    tila = {"muutoksia": 0, "solmuja": 0, "poistoja": 0}
    kopio = copy.deepcopy(rivi)
    ulos, poista_juuri = _kay(kopio, vanha, uusi or None, tila)
    if poista_juuri:
        raise EiMuokattava("juuritaso")
    tyhjeni = False
    for avain in ("trigger", "triggers", "action", "actions"):
        if avain in rivi and isinstance(rivi.get(avain), list) and rivi[avain] and not ulos.get(avain):
            tyhjeni = True
    return ulos, tila["muutoksia"], tyhjeni
