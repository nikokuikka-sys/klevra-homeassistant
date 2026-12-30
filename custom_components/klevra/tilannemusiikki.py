"""🎵 MUSIIKKI TILANTEESSA (Niko 29.12.2026 klo 19.33). Säännöt ilman Home Assistantia; ajo: tilannemusiikki_ha.py, soitto: musiikkiajastus_ha.py.

Tilanne joko soittaa valitun listan valituissa kaiuttimissa tai pysäyttää musiikin.
🔴 Toinen painallus pysäyttää vain tämän tilanteen aloittaman musiikin. Se tunnistetaan Music Assistantin jonon riveistä, jotka vaihtuvat, kun joku aloittaa muun musiikin.
"""
from __future__ import annotations

import re

from .const import MEDIA_URI
from .musiikkiajastus import KOHTEITA_MAX, SOITIN, AjastusVirhe, _totuus, kohteet

HILJAINEN_MAX = 40                    # kaiuttimien hiljaisina tunteina enintään tämä prosentti: sama raja kuin mittausäänellä (tahdistus.py)
MUISTISSA, JONOSTA = 50, 5            # tilanteita ja jonon rivejä muistissa
TUNNUS = re.compile(r"[A-Za-z0-9_-]{1,40}")


def puhdista(m):
    """Tilanteen musiikki → tallennettava muoto, None (ei musiikkia) tai AjastusVirhe."""
    if m is None:
        return None
    if not isinstance(m, dict) or m.get("teko") not in ("soita", "pysayta"):
        raise AjastusVirhe("musiikki_ei_kelpaa")
    if m["teko"] == "pysayta":
        k = m.get("kohteet")                                       # None = kaikki kodin kaiuttimet
        if k is not None and (not isinstance(k, list) or not 1 <= len(k) <= KOHTEITA_MAX or any(not isinstance(e, str) or not SOITIN.fullmatch(e) for e in k)):
            raise AjastusVirhe("kaiuttimet_puuttuvat")
        return {"teko": "pysayta", "kohteet": sorted(set(k)) if k is not None else None}
    lista = m.get("lista") if isinstance(m.get("lista"), dict) else {}
    if not isinstance(lista.get("uri"), str) or not re.fullmatch(MEDIA_URI, lista["uri"]):
        raise AjastusVirhe("lista_ei_kelpaa")
    return {"teko": "soita", "lista": {"uri": lista["uri"], "nimi": str(lista.get("nimi") or "")[:120]}, "sekoita": _totuus(m, "sekoita", True), "kohteet": kohteet(m.get("kohteet")),
            "voimistuu": _totuus(m, "voimistuu", True), "uudelleen": _totuus(m, "uudelleen", True)}


def kaiuttimet(m):
    """Musiikin kaiuttimien tunnukset, myös tarkistamattomasta tiedosta: jaon tarkistus ei saa kaatua eikä ohittaa mitään."""
    k = m.get("kohteet") if isinstance(m, dict) else None
    return [str(x.get("id") if isinstance(x, dict) else x) for x in k] if isinstance(k, list) else []


def avain(tunnus):
    return f"*tilanne:{tunnus}"       # ei kelpaa ajastuksen tunnukseksi


def ajastukseksi(tunnus, m):
    """Sama soitto kuin herätyksellä, mutta ilman varaääntä, loppuaikaa ja puhelinilmoitusta."""
    return {"id": "tilanne", "kello": "00:00", "paivat": [], "lista": m["lista"], "sekoita": m["sekoita"], "kohteet": m["kohteet"], "voimistuu": m["voimistuu"], "lopeta_min": None,
            "vara": False, "paalla": True, "tilanne": str(tunnus)}


def lue_muisti(d):
    """Levyltä: {tilanteen tunnus: {aika, kohteet, jono, laji, syy, ei_vastaa}}. Kelvoton rivi jää pois, jolloin toinen painallus aloittaa musiikin eikä pysäytä mitään."""
    def lista(x):
        return isinstance(x, list) and all(isinstance(y, str) for y in x)
    return {k: x for k, x in d.items() if isinstance(x, dict) and TUNNUS.fullmatch(k) and isinstance(x.get("aika"), (int, float)) and all(lista(x.get(n)) for n in ("kohteet", "jono", "ei_vastaa"))} if isinstance(d, dict) else {}


def jaa_ryhma(ryhma, pois):
    """Soiva ryhmä [johtaja, jäsen…] ja hiljennettävät kaiuttimet → (tapa, hiljenevät, jatkavat). Muiden huoneiden kaiuttimet jatkavat."""
    hiljenee, jatkaa = [e for e in ryhma if e in pois], [e for e in ryhma if e not in pois]
    return ("ei" if not hiljenee else "kaikki" if not jatkaa else "siirra" if ryhma[0] in pois else "irrota"), hiljenee, jatkaa
