"""🏷️ Käyttäjä näkee vain Klevran, ei nimiä «Owella» tai «Aula» (Niko 28.12.2026): käännökset, lomakkeet, asetukset ja ohjeet.

Koodi, kommentit ja isäntänimet (owella.io) eivät ole käyttäjätekstiä. Tehtaan ohje (levykuva/) on vain valmistelijalle.
"""
import pathlib
import re

JUURI = pathlib.Path(__file__).resolve().parents[1]
NIMI = re.compile(r"(?<!\w)(?:Owella\w*|Aula(?:n|an|a|sta|ssa|lle|lta|lla|s)?)(?!\w)")
KANSIOT = ("custom_components/klevra", "klevra_etayhteys", "klevra_kaiuttimet")
PAATTEET = {".json", ".yaml", ".yml", ".md", ".html"}
# Lisäosavaraston julkaisija on yrityksen nimi.
POIKKEUKSET = {("repository.yaml", "maintainer: Owella")}


def _tiedostot():
    for k in KANSIOT:
        yield from (p for p in sorted((JUURI / k).rglob("*")) if p.suffix in PAATTEET)
    yield from (JUURI / n for n in ("README.md", "repository.yaml", "hacs.json"))


def _osumat():
    for p in _tiedostot():
        nimi = p.relative_to(JUURI).as_posix()
        for i, rivi in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if p.suffix in (".yaml", ".yml"):
                rivi = re.sub(r"(^|\s)#.*$", "", rivi)
            if NIMI.search(rivi):
                yield nimi, i, rivi.strip()


def test_vain_klevra_kayttajan_teksteissa():
    osumat = list(_osumat())
    assert not [o for o in osumat if (o[0], o[2]) not in POIKKEUKSET]
    assert {(o[0], o[2]) for o in osumat} == POIKKEUKSET  # turha poikkeus pois


def test_tunnistin_kumpaankin_suuntaan():
    assert all(NIMI.search(x) for x in ("Owella Hub", "Aulan hinnat", "Aula ei vastaa", "Owellan kautta"))
    assert not any(NIMI.search(x) for x in ("x-koti.owella.io", "Klevran palvelu", "aula_ei_vastaa", "Taulu", "Aulanko"))
