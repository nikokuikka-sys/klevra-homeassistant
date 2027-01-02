"""🌡️ Huonetermostaatin simulaation lyhyt ajo (6 vrk) ketjussa: lisäosan oikea koodi esimerkkitalon lämpömallissa. Koko kuukauden ajo ja taulukko:
`python3 tests/simu/huonetermostaatti_simu.py`. Tässä vahditaan vain se, mikä ei saa koskaan pettää: pumpun virtaus, yhtäaikaiset sulut ja jakson pituus."""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "simu"))
import huonetermostaatti_simu as S  # noqa: E402

TUNTEJA = 6 * 24


def _aja(tapa):
    with S.TH._Tyngat():          # Home Assistantin tyngät vain ajon ajaksi (muiden testien tyngät palautuvat)
        return asyncio.run(S.aja({**S.TALO, "kayra": 0.166}, tapa, TUNTEJA))


def test_suojat_pitavat_ja_ylilampo_vahenee_esimerkkitalossa():
    vapaa, ohjattu = _aja({"nimi": "vapaa"}), _aja({"nimi": "ohjaus", "ohjaus": True})
    assert vapaa["kiinni_enintaan_yhta_aikaa"] == 0 and vapaa["pienin_virta_pros"] == 100
    assert ohjattu["kiinni_enintaan_yhta_aikaa"] <= 2 and ohjattu["virtausrajan_rikkomus_min"] == 0 and ohjattu["pienin_virta_pros"] >= 70
    assert 0 < ohjattu["pisin_sulku_min"] <= 40
    assert ohjattu["ylilampo_h_per_mh"] < 0.5 * vapaa["ylilampo_h_per_mh"]
    assert all(h["kiinni_pros"] == 0 for h in ohjattu["huoneet"] if "Makuuhuone" not in h["nimi"])          # laatta, märkätila, olohuone ja käytävä eivät sulkeudu koskaan
    assert abs(ohjattu["laatan_pinta_ka"] - vapaa["laatan_pinta_ka"]) < 0.3


def test_home_assistantin_katko_ei_jata_piiria_kiinni():
    r = _aja({"nimi": "katko", "ohjaus": True, "ha_alhaalla": [(h, h + 1.5) for h in range(72, TUNTEJA, 3)]})      # katko joka kolmas tunti, 1,5 h kerrallaan: osa alkaa kesken sulun
    assert 0 < r["katkon_pisin_sulku_min"] <= 41 and r["pisin_sulku_min"] <= 41 and r["virtausrajan_rikkomus_min"] == 0
