"""Pilvivarmuuskopio ohjaavan sillan tunnuksella oikealla HA-ytimellä (Home 1 22.12.2026, #286 + #287)."""
import pytest
from conftest import KOLMAS, UUSI
from test_molemmat_voimassa import kaksi

import custom_components.klevra.backup as B
import custom_components.klevra.yksimerkinta as Y


@pytest.mark.parametrize("uusin_ensin", [False, True])
async def test_kopio_kayttaa_ohjaavaa_siltaa(hass, uusin_ensin, monkeypatch, request):
    monkeypatch.setattr(Y, "VAIHTO_S", 0)
    await kaksi(hass, uusin_ensin)
    kaytetyt = []

    async def kutsu(self, s, toiminto, uusinta, runko):
        kaytetyt.append(s.tunnus)
        return {"ok": True}

    monkeypatch.setattr(B.Palvelin, "_kutsu_sillalla", kutsu)
    await B.Palvelin(hass).kutsu("lista")
    assert kaytetyt == [UUSI]
    assert [s.tunnus for s in Y.sillat(hass).values() if Y.lepaa(hass, s)] == [KOLMAS]
