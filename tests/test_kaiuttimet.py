"""🔊 Kaiutinlisäosa ilman Home Assistantia: osoitteiden siivous, saunan kuulutuksen tunnistus, puheen WAV ja palohälytys
lisäosan kanssa (test_palo_simulaatio.py:n koti). Aito Home Assistant: tests_ha/test_kaiuttimet_ha.py."""
import io
import json
import struct
import wave

import pytest

import test_palo_simulaatio as T
from test_silta import _lataa

K = _lataa("kaiuttimet")
OSOITE = "AA:BB:CC:12:34:56"
SAVU = "binary_sensor.keittio_savu"


# ── Puhtaat funktiot ─────────────────────────────────────────────────────

def test_osoite_ei_lahde_mistaan_kentasta():
    k = {"tunnus": "k_1", "nimi": "Kaiutin " + OSOITE, "huone": "aa-bb-cc-12-34-56", "osoite": OSOITE, "osoite_lyhyt": "34:56", "malli": "AA_BB_CC_12_34_56",
         "tila": "yhdistetty", "tila_selite": f"Yhdistetty ({OSOITE})", "sovitin": "hci0", "soitin": {"tunnus": OSOITE}, "voimakkuus": 35,
         "halytys": {"kuuluu": True, "syy": None, "selite": OSOITE}, "virhe": {"koodi": "ei_vastaa", "viesti": OSOITE + " ei vastaa", "ohje": OSOITE}}
    ulos = K.kaiutin_ulos(k)
    teksti = json.dumps(ulos).lower()
    assert "34:56" not in teksti and "12-34" not in teksti and "12_34" not in teksti and "hci0" not in teksti
    assert ulos["nimi"] == "Kaiutin" and ulos["voimakkuus"] == 35 and ulos["halytys"]["kuuluu"] is True and ulos["virhe"]["viesti"] == "ei vastaa"
    assert K.teksti("Klo 12:30, 45 %") == "Klo 12:30, 45 %"


def test_samannimiset_erottuvat_numerolla():
    r = K.erottele([{"nimi": "Koe", "erottelu": None}, {"nimi": "Muu", "erottelu": None}, {"nimi": "koe", "erottelu": None}])
    assert [x["erottelu"] for x in r] == ["1", None, "2"]


@pytest.mark.parametrize("t", ["Sauna lämpenee", "Sauna on lämmin", "Sauna on lämmin, 72 astetta", "Kiuas on lämmennyt", "SAUNA ON VALMIS"])
def test_saunan_kuulutus_tunnistetaan(t):
    assert K.on_saunakuulutus(t)


@pytest.mark.parametrize("t", ["Palohälytys! Sauna: savua havaittu. Valmistaudu poistumaan.", "Häkä! Sauna ei ole valmis", "Joku on ovella", "Saunan ovi on auki", "Olohuone on lämmin", "", None])
def test_muu_kuulutus_ei_ole_saunan(t):
    assert not K.on_saunakuulutus(t)


def test_kuulutuksen_teksti_ja_kohteet():
    f = K.kuulutuksen_tiedot
    assert f("tts", "speak", {"entity_id": "tts.koe", "media_player_entity_id": ["media_player.a"], "message": "Sauna"}) == ("Sauna", ["media_player.a"])
    assert f("tts", "google_translate_say", {"entity_id": "media_player.a", "message": "Sauna"}) == ("Sauna", ["media_player.a"])
    assert f("media_player", "play_media", {"entity_id": "media_player.a", "media_content_id": "media-source://tts/koe?message=Sauna+on+l%C3%A4mmin&language=fi"}) \
        == ("Sauna on lämmin", ["media_player.a"])
    assert f("media_player", "play_media", {"entity_id": "media_player.a", "media_content_id": "http://koti/sauna.mp3?message=Sauna"})[0] is None
    # Ilmoitus puhelimeen ei ole kuulutus.
    assert f("notify", "mobile_app_x", {"message": "Sauna on lämmin"}) == (None, [])


def _wav(rate=24000, kanavat=1, leveys=2, s=0.1):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(kanavat); w.setsampwidth(leveys); w.setframerate(rate)
        w.writeframes(b"\1\0" * int(rate * s * kanavat * leveys / 2))
    return b.getvalue()


def test_putkeen_kirjoitettu_wav_korjataan():
    hyva = _wav()
    i = hyva.index(b"data")
    rikki = hyva[:4] + struct.pack("<I", 0xFFFFFFFF) + hyva[8:i + 4] + struct.pack("<I", 0xFFFFFFFF) + hyva[i + 8:]
    with wave.open(io.BytesIO(K.wav_kuntoon(rikki))) as w:
        assert (w.getnframes(), w.getframerate(), w.getnchannels()) == (2400, 24000, 1)
    with wave.open(io.BytesIO(K.wav_kuntoon(_wav(rate=8000, s=61)))) as w:
        assert w.getnframes() == 60 * 8000


@pytest.mark.parametrize("data", [b"", b"ID3 mp3", _wav(rate=96000), _wav(leveys=1), _wav()[:30]])
def test_kelvoton_aani_hylataan(data):
    assert K.wav_kuntoon(data) is None


# ── Palohälytys ──────────────────────────────────────────────────────────

class Lisaosa:
    """Kaiuttimet-olion tilalla: kylpyhuoneen kaiutin on myös Music Assistantin soitin `media_player.olohuone`."""

    kaytossa = True

    def __init__(self, kuuluu=("k_1", "k_2"), virhe=None, omat=None, kesken=None, syy="ei_tavoitettavissa", varoitus=None):
        self.tunnetut = [{"tunnus": "k_1", "nimi": "Olohuone", "kuuluu": True, "selite": None}, {"tunnus": "k_2", "nimi": "Kylpyhuone", "kuuluu": True, "selite": None}]
        self.tulos = {t: None if t in kuuluu else syy for t in ("k_1", "k_2")}
        self.virhe, self._omat, self.kesken, self.varoitus = virhe, omat, kesken, varoitus
        self.kutsut = []

    def omat(self):
        if isinstance(self._omat, Exception):
            raise self._omat
        return {"media_player.olohuone": "k_1"} if self._omat is None else self._omat

    async def kuuluta(self, laji, t, puhe=None, voimakkuus=None, vain=None, jatkuu=lambda: True):
        if self.kesken == "ennen":
            await self.kuittaa()
        if not jatkuu():
            return {}
        self.kutsut.append((laji, t, voimakkuus))
        if self.kesken == "aikana":
            await self.kuittaa()
        if self.virhe:
            raise self.virhe
        return self.tulos

    async def palo_ohi(self, jatkuu=lambda: True):
        if jatkuu():
            self.kutsut.append("ohi")


def palo(lisaosa, **koti):
    hass, pt = T.koti(**koti)
    hass.data["klevra_kaiuttimet"] = lisaosa
    lisaosa.kuittaa = lambda: pt.kuittaa(kuka="Koe")
    hass.aseta(SAVU, "on")
    T.aja(hass)
    return hass, pt


def kohteet(hass):
    return [sorted(k[2]["media_player_entity_id"]) for k in T.kutsut(hass, "tts", "speak")]


def tasot(hass):
    return [e for k in T.kutsut(hass, "media_player", "volume_set") for e in ([k[2]["entity_id"]] if isinstance(k[2]["entity_id"], str) else k[2]["entity_id"])]


def test_palo_kuuluu_kaikista_eika_mistaan_kahdesti():
    l = Lisaosa()
    hass, _pt = palo(l)
    assert l.kutsut == [("palo", "Palohälytys! Keittiö: savua havaittu. Poistu asunnosta.", 100)]
    assert kohteet(hass) == [["media_player.keittio"]]
    assert "media_player.olohuone" not in tasot(hass)      # voimakkuutta ei nosteta kahdesta paikasta


@pytest.mark.parametrize("virhe", [K.EiVastaa("x"), TimeoutError(), RuntimeError("rikki")])
def test_lisaosan_virhe_nykyinen_kuulutus_kaikkiin(virhe):
    hass, pt = palo(Lisaosa(virhe=virhe))
    assert kohteet(hass) == [["media_player.keittio"], ["media_player.olohuone"]]
    assert "rikki" not in json.dumps(pt.viimeisin_virhe)


def test_kaiutin_jota_lisaosa_ei_tavoita_saa_kuulutuksen_home_assistantista():
    hass, _pt = palo(Lisaosa(kuuluu=["k_2"]))
    assert kohteet(hass) == [["media_player.keittio"], ["media_player.olohuone"]]


def test_tunnistusvirhe_ei_esta_kuulutusta():
    hass, _pt = palo(Lisaosa(omat=RuntimeError()))
    assert kohteet(hass) == [["media_player.keittio", "media_player.olohuone"]]


def test_tunnistamaton_klevran_kaiutin_vain_yhta_reittia():
    tuntematon = {"media_player.olohuone": None}
    assert kohteet(palo(Lisaosa(omat=tuntematon))[0]) == [["media_player.keittio"]]
    assert kohteet(palo(Lisaosa(omat=tuntematon, kuuluu=["k_2"]))[0]) == [["media_player.keittio"]]
    # Lisäosa ei soittanut mistään: hiljaisuus olisi pahempi.
    for l in (Lisaosa(omat=tuntematon, kuuluu=[]), Lisaosa(omat=tuntematon, virhe=K.EiVastaa("x"))):
        assert kohteet(palo(l)[0]) == [["media_player.keittio"], ["media_player.olohuone"]]


def test_varattu_kaiutin_ei_saa_toista_kuulutusta():
    assert kohteet(palo(Lisaosa(kuuluu=["k_2"], syy="varattu"))[0]) == [["media_player.keittio"]]


def test_kelvoton_puhe_nakyy_huomautuksena():
    assert palo(Lisaosa(varoitus="Ääni ei kelpaa."))[1].viimeisin_virhe["viesti"] == "Hälytysääni soi, mutta puhe ei kelvannut."
    assert palo(Lisaosa())[1].viimeisin_virhe is None


def test_muut_kaiuttimet_eivat_odota_lisaosaa():
    """Nykyinen kuulutus lähtee ennen kuin lisäosaa edes kutsutaan."""
    hass, pt = T.koti()
    jarjestys = []

    class L(Lisaosa):
        async def kuuluta(self, *a, **k):
            jarjestys.append(kohteet(hass))
            return await super().kuuluta(*a, **k)
    hass.data["klevra_kaiuttimet"] = L()
    hass.aseta(SAVU, "on")
    T.aja(hass)
    assert jarjestys == [[["media_player.keittio"]]]


def test_ilman_muita_kaiuttimia_ja_puhetta_lisaosa_soi_silti():
    l = Lisaosa()
    hass, pt = palo(l, kaiuttimet=False)
    assert [k[0] for k in l.kutsut] == ["palo"] and kohteet(hass) == []
    k = pt.kuvaus()
    assert k["kuulutus_mahdollinen"] is True and k["kuulutus_syy"] is None and [x["nimi"] for x in k["suorat_kaiuttimet"]] == ["Olohuone", "Kylpyhuone"]


def test_kuittaus_palauttaa_lisaosan_eika_pysayta_sen_musiikkia():
    l = Lisaosa()
    hass, pt = palo(l)
    T.aja(hass, pt.kuittaa())
    assert l.kutsut[-1] == "ohi"
    assert T.kutsut(hass, "media_player", "media_stop")[0][2]["entity_id"] == ["media_player.keittio"]


def test_varatien_kaiutin_pysaytetaan_ja_voimakkuus_palaa():
    hass, pt = palo(Lisaosa(kuuluu=[]))
    T.aja(hass, pt.kuittaa())
    assert "media_player.olohuone" in T.kutsut(hass, "media_player", "media_stop")[0][2]["entity_id"]
    assert ("media_player", "volume_set", {"entity_id": "media_player.olohuone", "volume_level": 0.3}) in hass.services.kutsut


def test_kuittaus_puheen_teon_aikana_ei_soita_enaa():
    l = Lisaosa(kesken="ennen")
    hass, _pt = palo(l)
    assert l.kutsut == ["ohi"] and kohteet(hass) == [["media_player.keittio"]]


def test_kuittaus_lahetyksen_aikana_perutaan_uudelleen():
    l = Lisaosa(kesken="aikana", virhe=K.EiVastaa("x"))
    hass, _pt = palo(l)
    assert l.kutsut[0][0] == "palo" and l.kutsut.count("ohi") == 2 and kohteet(hass) == [["media_player.keittio"]]


def test_testi_kuuluu_myos_lisaosasta_ilman_halytysaanta():
    l = Lisaosa()
    hass, pt = T.koti()
    hass.data["klevra_kaiuttimet"] = l
    T.aja(hass, pt.testaa("Keittiö"))
    assert l.kutsut[0][0] == "muu" and l.kutsut[0][2] is None and kohteet(hass) == [["media_player.keittio"]]


def test_testi_onnistuu_pelkilla_lisaosan_kaiuttimilla():
    l = Lisaosa()
    hass, pt = T.koti(kaiuttimet=False)
    hass.data["klevra_kaiuttimet"] = l
    T.aja(hass, pt.testaa("Keittiö"))
    assert [k[0] for k in l.kutsut] == ["muu"]
    l.tunnetut = []
    with pytest.raises(Exception, match="ei_kaiuttimia"):
        T.aja(hass, pt.testaa("Keittiö"))


def test_kaista_ei_jonota_asennuksia():
    R = _lataa("rinnakkain")
    f = lambda t: R.Tehtavajako.kaista({"toiminto": t})
    assert f("kaiuttimet_tila") == f("kaiutin_tehtava") == "luku"
    assert f("kaiutin_ohjaa") == f("kaiutin_liita") == f("kaiuttimet_asenna") == "kaiuttimet"
