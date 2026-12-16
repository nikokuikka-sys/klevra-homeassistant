"""🗑 HALLINTA 55 (klevra-home #464/#465, Niko 16.12.2026: «Minkä takia kaksi viimeistä ei voi poistaa»):
Home Assistantissa tehty automaatio pois automations.yaml:sta roskakoriin ja takaisin alkuperäisellä id:llä.
Simulaatio: automations.yaml, roskakorin Store ja `automation.reload` muistissa, tapahtumien järjestys kirjattuna."""
import asyncio
import re
import types

import pytest

from test_silta import _lataa, hallinta

const = _lataa("const")


class Store:
    def __init__(self, loki):
        self.d, self.loki = None, loki

    async def async_load(self):
        return self.d

    async def async_save(self, d):
        self.loki.append(("roskakori", len(d.get("rivit") or [])))
        self.d = d


def _koti(rivit, kirjoitus_kaatuu=False):
    loki = []

    async def ajo(f, *a):
        return f(*a)

    hass = types.SimpleNamespace(config=types.SimpleNamespace(components=set()), async_add_executor_job=ajo)
    h = hallinta.Hallinta(hass)
    tila = {"rivit": [dict(r) for r in rivit]}
    store = Store(loki)

    def lue():
        loki.append(("luku",))
        return [dict(r) for r in tila["rivit"]]

    def kirjoita(uudet):
        if kirjoitus_kaatuu:
            raise OSError("levy täynnä")
        loki.append(("kirjoitus", len(uudet)))
        tila["rivit"] = [dict(r) for r in uudet]

    async def lataa():
        loki.append(("reload",))

    h._lue_automaatiot = lue
    h._kirjoita_automaatiot = kirjoita
    h._lataa_automaatiot = lataa
    h._roskakorivarasto = lambda: store
    return h, tila, store, loki


HA = {"id": "1702934823456", "alias": "Kytkin ala – nappi 1", "triggers": [], "actions": []}
OMA = {"id": "klevra_pvalo1", "alias": "Valo", "triggers": [], "actions": []}
MUU = {"id": "1700000000001", "alias": "Uusi automaatio"}


def test_versio_ja_toiminto_luettelossa():
    assert const.HALLINTA_VERSIO >= 55 and "ha_automaatio_poista" in const.HALLINTA_TOIMINNOT


def test_poisto_roskakoriin_ennen_kirjoitusta_ja_reload_viimeisena():
    h, tila, store, loki = _koti([OMA, HA, MUU])
    v = asyncio.run(h._ha_automaatio_poista({"automaatio_id": HA["id"]}))
    assert v["poistettu"] and v["roskakoriin"] and v["tunnus"] == "ha_1702934823456" and v["yhteensa"] == 2
    assert [r["id"] for r in tila["rivit"]] == [OMA["id"], MUU["id"]]
    lajit = [x[0] for x in loki]
    assert lajit.index("roskakori") < lajit.index("kirjoitus") < lajit.index("reload")
    assert store.d["rivit"][0]["rivi"]["id"] == HA["id"] and store.d["rivit"][0]["nimi"] == HA["alias"]


def test_kirjoitus_kaatuu_roskakori_ennalleen_eika_reloadia():
    h, tila, store, loki = _koti([HA], kirjoitus_kaatuu=True)
    with pytest.raises(OSError):
        asyncio.run(h._ha_automaatio_poista({"automaatio_id": HA["id"]}))
    assert ("reload",) not in loki and store.d == {"rivit": []} and tila["rivit"][0]["id"] == HA["id"]


def test_palautus_alkuperaisella_idlla():
    h, tila, store, loki = _koti([OMA, HA])
    asyncio.run(h._ha_automaatio_poista({"automaatio_id": HA["id"]}))
    v = asyncio.run(h._automaatio_palauta({"tunnus": "ha_1702934823456"}))
    assert v["palautettu"] and v["id"] == HA["id"]
    assert [r["id"] for r in tila["rivit"]] == [OMA["id"], HA["id"]]
    assert not (store.d or {}).get("rivit")
    with pytest.raises(hallinta.Hylatty, match="ei_roskakorissa"):
        asyncio.run(h._automaatio_palauta({"tunnus": "ha_1702934823456"}))


def test_klevran_palautus_ennallaan():
    h, tila, store, loki = _koti([OMA])
    asyncio.run(h._automaatio_poista({"tunnus": "pvalo1"}))
    v = asyncio.run(h._automaatio_palauta({"tunnus": "pvalo1"}))
    assert v["id"] == "klevra_pvalo1" and tila["rivit"][0]["id"] == "klevra_pvalo1"


def test_pitka_id_tiivisteena_ja_palautuu():
    pitka = {"id": "a.b:" + "x" * 60, "alias": "Pitkä"}
    h, tila, store, loki = _koti([pitka])
    v = asyncio.run(h._ha_automaatio_poista({"automaatio_id": pitka["id"]}))
    assert v["tunnus"].startswith("ha_") and len(v["tunnus"]) <= 40
    asyncio.run(h._automaatio_palauta({"tunnus": v["tunnus"]}))
    assert tila["rivit"][0]["id"] == pitka["id"]


@pytest.mark.parametrize("tid,syy", [
    ("klevra_pvalo1", "ha_automaatio_ei_muokattava"),   # Klevran omat kulkevat automaatio_poista-reittiä
    ("../x y", "ha_automaatio_ei_muokattava"),
    ("", "ha_automaatio_ei_muokattava"),
    ("999", "automaatiota_ei_loydy"),
])
def test_hylkaykset_eivat_koske_tiedostoon(tid, syy):
    h, tila, store, loki = _koti([OMA, HA])
    with pytest.raises(hallinta.Hylatty, match=syy):
        asyncio.run(h._ha_automaatio_poista({"automaatio_id": tid}))
    assert not any(x[0] in ("kirjoitus", "reload", "roskakori") for x in loki) and len(tila["rivit"]) == 2


def test_palautus_ei_ylikirjoita_samaa_idta():
    h, tila, store, loki = _koti([HA])
    asyncio.run(h._ha_automaatio_poista({"automaatio_id": HA["id"]}))
    tila["rivit"].append(dict(HA))     # käyttäjä teki HA:ssa saman id:n uudelleen
    with pytest.raises(hallinta.Hylatty, match="automaatio_on_jo"):
        asyncio.run(h._automaatio_palauta({"tunnus": "ha_1702934823456"}))


@pytest.mark.parametrize("tid", ["1702934823456", "a-b-c", "a.b:" + "x" * 60, "x" * 37, "x" * 38])
def test_tunnus_kelpaa_palvelimen_tunnusmuotoon(tid):
    """🔴 Palautus kulkee palvelimen kautta (`TUNNUS_MUOTO` = [A-Za-z0-9_]{1,40}): väliviiva tai pituus hylättäisiin siellä."""
    assert re.fullmatch(r"[A-Za-z0-9_]{1,40}", hallinta.Hallinta._ha_rk_tunnus(tid))
