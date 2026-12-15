"""Poistettujen automaatioiden roskakori (1.26.0, Niko 15.12.2026: «poistetut että sen voisi palauttaa»).

Puhdas moduuli (ei Home Assistantia). Hallinta tallentaa tämän listan Storeen `klevra.roskakori`.
  · Rivi: {tunnus, nimi, poistettu (ISO UTC), rivi (poistettu YAML-dict sellaisenaan)}.
  · Enintään MAX riviä; yli IKA_S vanhat siivotaan aina kirjoitettaessa. Sama tunnus korvaa vanhan.
  · Listaus ei koskaan anna `rivi`-dictiä ulos: se jää kotiin.
"""
from datetime import datetime, timezone

MAX = 50
IKA_S = 30 * 86400


def _aika(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def iso(nyt):
    return nyt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def siivoa(rivit, nyt):
    """Kelvolliset, alle 30 vrk vanhat rivit, uusin ensin, enintään MAX."""
    ulos = []
    for r in rivit or []:
        if not isinstance(r, dict) or not r.get("tunnus") or not isinstance(r.get("rivi"), dict):
            continue
        t = _aika(r.get("poistettu"))
        if t is None or (nyt - t).total_seconds() > IKA_S:
            continue
        ulos.append(r)
    ulos.sort(key=lambda r: _aika(r["poistettu"]), reverse=True)
    return ulos[:MAX]


def lisaa(rivit, tunnus, rivi, nyt):
    """Poistettu rivi roskakoriin (sama tunnus korvaa vanhan)."""
    uusi = {"tunnus": str(tunnus), "nimi": str(rivi.get("alias") or tunnus)[:80], "poistettu": iso(nyt), "rivi": dict(rivi)}
    muut = [r for r in (rivit or []) if not (isinstance(r, dict) and r.get("tunnus") == str(tunnus))]
    return siivoa([uusi] + muut, nyt)


def listaus(rivit, nyt):
    """Sovellukselle: tunnus, nimi ja poistoaika. Ei rivi-dictiä."""
    return [{"tunnus": r["tunnus"], "nimi": r.get("nimi") or r["tunnus"], "poistettu": r["poistettu"]} for r in siivoa(rivit, nyt)]


def ota(rivit, tunnus, nyt):
    """(rivi-dict tai None, jäljelle jäävät rivit)."""
    kaikki = siivoa(rivit, nyt)
    osuma = next((r for r in kaikki if r["tunnus"] == str(tunnus)), None)
    return (dict(osuma["rivi"]) if osuma else None), [r for r in kaikki if r is not osuma]
