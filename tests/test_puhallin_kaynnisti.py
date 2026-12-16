"""Kuka käynnisti puhaltimen: HA:n tilamuutoksen konteksti [Home 1 / Niko 16.12.2026: Varttivahti voi käynnistää saman laitteen ja kumota sammutuksen]."""
import asyncio
import types

from test_puhallin_pysaytys import P, _uusi, _KIRJAT


def _tila(state, user_id=None, parent_id=None):
    return types.SimpleNamespace(state=state, context=types.SimpleNamespace(user_id=user_id, parent_id=parent_id))


def test_alkupera_kolme_luokkaa_ja_tuntematon():
    assert "ulkopuolelta" in P.alkupera(_tila("on"))
    assert "automaatio" in P.alkupera(_tila("on", parent_id="abc"))
    assert "käyttäjä" in P.alkupera(_tila("on", user_id="u1"))
    assert P.alkupera(types.SimpleNamespace(state="on")) == "tuntematon lähde"
    # käyttäjä voittaa automaation (käyttäjän käynnistämä automaatio on silti käyttäjän toimi)
    assert "käyttäjä" in P.alkupera(_tila("on", user_id="u1", parent_id="abc"))


def test_havaittu_kasin_kirjaa_alkuperan_lokiin_ja_kuvaukseen():
    h, p = _uusi()
    p.oppivat["kylpy"] = types.SimpleNamespace(tila="odottaa", syy="kasin_paalle", kasin_kaynnissa=lambda t: True)
    p._paivita_anturit = lambda pid: None
    p._kasin("kylpy", _tila("off"), _tila("on"))
    rivi = p.loki["kylpy"][-1]
    assert rivi["tulos"] == "havaittu" and "ulkopuolelta" in rivi["viesti"]
    assert "ulkopuolelta" in p._kaynnisti["kylpy"]["teksti"]


def test_automaation_kaynnistys_nakyy_automaationa():
    h, p = _uusi()
    p.oppivat["kylpy"] = types.SimpleNamespace(tila="odottaa", syy="kasin_paalle", kasin_kaynnissa=lambda t: True)
    p._paivita_anturit = lambda pid: None
    p._kasin("kylpy", _tila("off"), _tila("on", parent_id="x1"))
    assert "automaatio" in p.loki["kylpy"][-1]["viesti"]


def test_kuvaus_nayttaa_kaynnistajan_vain_kasin_kaynnin_aikana():
    src = (P.__file__ and open(P.__file__).read())
    assert '"kaynnisti": (self._kaynnisti.get(pid) or {}).get("teksti") if k.get("syy") == "kasin_paalle" and k.get("tila") in ("kay", "kuivaus") else None' in src
