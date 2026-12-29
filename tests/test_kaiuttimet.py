"""🔊 Kaiutinlisäosa ilman Home Assistantia: osoitteiden siivous, saunan kuulutuksen tunnistus, puheen WAV ja palohälytys
lisäosan kanssa (test_palo_simulaatio.py:n koti). Aito Home Assistant: tests_ha/test_kaiuttimet_ha.py."""
import asyncio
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
    assert ulos["sovitin"] == 0 and K.kaiutin_ulos({**k, "sovitin": OSOITE})["sovitin"] is None
    assert ulos["nimi"] == "Kaiutin" and ulos["voimakkuus"] == 35 and ulos["halytys"]["kuuluu"] is True and ulos["virhe"]["viesti"] == "ei vastaa"
    assert K.teksti("Klo 12:30, 45 %") == "Klo 12:30, 45 %"


def test_sovittimet_lajilla_ja_maarilla_ilman_osoitetta():
    s = {"osoite": OSOITE, "nimi": "kodin-oma-nimi", "paalla": True, "yhdistetty": 1, "huomautus": None}
    ulos = K.sovittimet_ulos([{**s, "tunnus": "hci1", "vayla": "usb", "lisatty": 0, "suositus": 3}, {**s, "tunnus": "hci0", "vayla": "uart", "lisatty": 2, "suositus": 1}])
    assert ulos == [{"nro": 0, "laji": "oma", "nimi": "Laitteen oma Bluetooth", "paalla": True, "lisatty": 2, "suositus": 1, "yhdistetty": 1},
                    {"nro": 1, "laji": "usb", "nimi": "USB-sovitin", "paalla": True, "lisatty": 0, "suositus": 3, "yhdistetty": 1}]
    kaksi = K.sovittimet_ulos([{"tunnus": "hci2", "vayla": "usb"}, {"tunnus": "hci10", "vayla": "usb"}, {"tunnus": "hci1", "vayla": None}, {"tunnus": OSOITE}, {}])
    assert [(x["nro"], x["laji"], x["nimi"], x["paalla"]) for x in kaksi] == [
        (1, "muu", "Bluetooth-sovitin", False), (2, "usb", "USB-sovitin 1", False), (10, "usb", "USB-sovitin 2", False)]


@pytest.mark.parametrize("versio,osaa", [("0.2.2", True), ("0.3.1", True), ("0.10.0", True), ("1.0.0", True), ("0.2.1", False), ("0.1.9", False), (None, False), ("dev", False)])
def test_siirto_vain_lisaosalla_joka_tuntee_sen(versio, osaa):
    assert K.osaa_siirtaa(versio) is osaa


def test_pida_hereilla_ulos_siivottuna():
    h = {"tila": "paalla", "selite": f"Pitoääni on päällä {OSOITE}.", "huomautus": "Kuormittaa.", "uusi": 1,
         "varoitus": {"koodi": "akku_laskee", "viesti": "Akku laskee.", "ohje": "Tarkista laturi.", "osoite": OSOITE}}
    ulos = K.kaiutin_ulos({"tunnus": "k_1", "pida_hereilla": True, "hereilla": h})
    assert ulos["pida_hereilla"] is True
    assert ulos["hereilla"] == {"tila": "paalla", "selite": "Pitoääni on päällä .", "huomautus": "Kuormittaa.",
                                "varoitus": {"koodi": "akku_laskee", "viesti": "Akku laskee.", "ohje": "Tarkista laturi."}}
    pois = K.kaiutin_ulos({"tunnus": "k_1", "pida_hereilla": False, "hereilla": {"tila": "pois", "selite": None, "huomautus": None, "varoitus": None}})
    assert pois["pida_hereilla"] is False and pois["hereilla"] == {"tila": "pois", "selite": None, "huomautus": None, "varoitus": None}


@pytest.mark.parametrize("k", [{}, {"pida_hereilla": None}, {"pida_hereilla": "true", "hereilla": {"tila": "paalla"}}, {"hereilla": {"tila": "paalla"}}])
def test_vanhan_lisaosan_kaiuttimessa_ei_ole_hereilla_kenttia(k):
    assert not {"pida_hereilla", "hereilla"} & set(K.kaiutin_ulos({"tunnus": "k_1", **k})), "sovellus näyttäisi asetuksen, joka ei toimi"


def test_samannimiset_erottuvat_numerolla():
    r = K.erottele([{"nimi": "Koe", "erottelu": None}, {"nimi": "Muu", "erottelu": None}, {"nimi": "koe", "erottelu": None}])
    assert [x["erottelu"] for x in r] == ["1", None, "2"]


@pytest.mark.parametrize("t", ["Sauna lämpenee", "Sauna on lämmin", "Sauna on lämmin, 72 astetta", "Kiuas on lämmennyt", "SAUNA ON NYT LÄMMIN!", "Hei. Saunan lämmitys on alkanut.",
                               "Sauna on nyt 70 astetta ja lämpenee", "Sauna: lämpenee", "Sauna on kohta lämmin. Pyyhkeet ovat kuivurissa.", "Onko nälkä? Sauna on lämmin."])
def test_saunan_kuulutus_tunnistetaan(t):
    assert K.on_saunakuulutus(t)


@pytest.mark.parametrize("t", ["Palohälytys! Sauna: savua havaittu. Valmistaudu poistumaan.", "Häkä! Sauna ei ole valmis", "Joku on ovella", "Saunan ovi on auki", "Saunan siivous on valmis", "Sauna ei lämpene", "Sauna ei ole lämmin", "Laita se saunaan kuivumaan",
                               "Onko sauna lämmin?", "Sauna lämpenee?", "Kun sauna on lämmin, sammuta valot", "Sauna on valmis", "Saunassa on savua, kiuas palaa",
                               "Olohuone on lämmin", "", None])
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
    """Kaiuttimet-olion tilalla: k_1 on myös Music Assistantin soitin `media_player.olohuone`, k_2 vain lisäosassa."""

    kaytossa = True

    def __init__(self, kuuluu=("k_1", "k_2"), virhe=None, omat=None, kesken=None, syy="ei_tavoitettavissa", varoitus=None, puhe=b"WAV", virheita=99, viive=0):
        self.tunnetut = [{"tunnus": "k_1", "nimi": "Olohuone", "kuuluu": True, "selite": None}, {"tunnus": "k_2", "nimi": "Kylpyhuone", "kuuluu": True, "selite": None}]
        self.tulos = {t: None if t in kuuluu else syy for t in ("k_1", "k_2")}
        self.virhe, self._omat, self.kesken, self.varoitus = virhe, omat, kesken, varoitus
        self._puhe, self.virheita, self.viive, self.vastaa = puhe, virheita, viive, True
        self.kutsut, self.tiedot, self.valmis, self.tapahtumat, self.ei_lajit = [], [], False, [], ()

    def omat(self):
        if isinstance(self._omat, Exception):
            raise self._omat
        return {"media_player.olohuone": "k_1"} if self._omat is None else self._omat

    def suorat(self):
        return self.tunnetut

    async def paivita(self):
        self.kutsut.append("tila")
        return self.vastaa

    async def puhe(self, puhe, t, raja):
        if self.kesken == "puhe":
            await asyncio.sleep(0.05)
            await self.kuittaa()
        return self._puhe

    async def kuuluta(self, laji, t, puhe=None, avain=None, huoneet=(), voimakkuus=None):
        self.kutsut.append((laji, t))
        self.tiedot.append({"avain": avain, "huoneet": huoneet, "voimakkuus": voimakkuus})
        return await self._vastaus()

    async def laheta(self, laji, aani=None, **tiedot):
        if laji in self.ei_lajit or (laji == "vesi" and aani is None and not self.valmis):
            self.kutsut.append((laji, "ei"))
            raise K.EiVastaa("409")
        self.kutsut.append((laji, aani))
        self.tiedot.append(tiedot)
        return await self._vastaus()

    async def _vastaus(self):
        await asyncio.sleep(self.viive)
        if self.kesken == "aikana":
            await self.kuittaa()
        if self.virhe and self.virheita:
            self.virheita -= 1
            raise self.virhe
        t = K.Tulos(self.tulos)
        t.valmis = self.valmis
        return t

    def ilmoita_tapahtuma(self, avain, huoneet=(), viive_s=0):
        self.tapahtumat.append((avain, list(huoneet)))

    async def palo_ohi(self, halytys, jatkuu=lambda: True):
        if jatkuu():
            self.kutsut.append(("ohi", halytys))

    async def vesi_ohi(self, jatkuu=lambda: True):
        if jatkuu():
            self.kutsut.append(("vesi_ohi",))


@pytest.fixture(autouse=True)
def nopeasti(monkeypatch):
    monkeypatch.setattr(T.P, "SUORA_VALI_S", 0)


HILJAA, PUHUU = ("palo", None), ("palo", b"WAV")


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
    # Hälytysääni heti, puhe perään.
    assert l.kutsut == [HILJAA, PUHUU]
    pohja = {"voimakkuus": 100, "halytys": str(int(T.Kello.t)), "vali_s": 30}
    # Avain myös puheen mukana: lisäosa soittaa niistä vain toisen.
    assert l.tiedot == [{**pohja, "avain": "palo_savu", "huoneet": _pt.p.huoneet()}] * 2
    assert kohteet(hass) == [["media_player.keittio"]]
    assert "media_player.olohuone" not in tasot(hass)      # voimakkuutta ei nosteta kahdesta paikasta


@pytest.mark.parametrize("virhe", [K.EiVastaa("x"), TimeoutError(), RuntimeError("rikki")])
def test_lisaosan_virhe_nykyinen_kuulutus_kaikkiin(virhe):
    l = Lisaosa(virhe=virhe)
    hass, pt = palo(l)
    assert l.kutsut == [HILJAA] * 3              # k_2 on vain lisäosassa: kaksi uusintaa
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
        async def laheta(self, *a, **k):
            jarjestys.append(kohteet(hass))
            return await super().laheta(*a, **k)
    hass.data["klevra_kaiuttimet"] = L()
    hass.aseta(SAVU, "on")
    T.aja(hass)
    assert jarjestys == [[["media_player.keittio"]]] * 2


def test_ilman_muita_kaiuttimia_ja_puhetta_lisaosa_soi_silti():
    l = Lisaosa()
    hass, pt = palo(l, kaiuttimet=False)
    assert l.kutsut[0] == HILJAA and kohteet(hass) == []
    k = pt.kuvaus()
    assert k["kuulutus_mahdollinen"] is True and k["kuulutus_syy"] is None and [x["nimi"] for x in k["suorat_kaiuttimet"]] == ["Olohuone", "Kylpyhuone"]


def test_kuittaus_palauttaa_lisaosan_eika_pysayta_sen_musiikkia():
    l = Lisaosa()
    hass, pt = palo(l)
    T.aja(hass, pt.kuittaa())
    assert l.kutsut[-2] == ("ohi", str(int(T.Kello.t))) and l.kutsut[-1] == ("muu", T.P.KERRAN["halytys_kuitattu"])
    assert T.kutsut(hass, "media_player", "media_stop")[0][2]["entity_id"] == ["media_player.keittio"]


def test_varatien_kaiutin_pysaytetaan_ja_voimakkuus_palaa():
    hass, pt = palo(Lisaosa(kuuluu=[]))
    T.aja(hass, pt.kuittaa())
    assert "media_player.olohuone" in T.kutsut(hass, "media_player", "media_stop")[0][2]["entity_id"]
    assert ("media_player", "volume_set", {"entity_id": "media_player.olohuone", "volume_level": 0.3}) in hass.services.kutsut


def test_kuittaus_puheen_teon_aikana_ei_soita_puhetta():
    l = Lisaosa(kesken="puhe")
    hass, _pt = palo(l)
    assert PUHUU not in l.kutsut and "ohi" in [k[0] for k in l.kutsut] and kohteet(hass) == [["media_player.keittio"]] * 2       # toinen on «kuitattu»
    assert l.kutsut.index(("muu", T.P.KERRAN["halytys_kuitattu"])) > [k[0] for k in l.kutsut].index("ohi")


def test_kuittaus_lahetyksen_aikana_perutaan_uudelleen():
    l = Lisaosa(kesken="aikana", virhe=K.EiVastaa("x"))
    hass, _pt = palo(l)
    assert l.kutsut[0] == HILJAA and [k[0] for k in l.kutsut].count("ohi") == 2
    assert kohteet(hass) == [["media_player.keittio"], ["media_player.keittio"], ["media_player.olohuone"]]       # palo, sitten «kuitattu», jota lisäosa ei soittanut
    assert [k[2]["message"] for k in T.kutsut(hass, "tts", "speak")][1:] == [T.P.KERRAN["halytys_kuitattu"]] * 2


def test_hidas_lisaosa_varatie_alkaa_ennen_vastausta(monkeypatch):
    monkeypatch.setattr(T.P, "SUORA_VARA_S", 0.02)
    hass, _pt = palo(Lisaosa(viive=0.2))
    assert kohteet(hass) == [["media_player.keittio"], ["media_player.olohuone"]]      # kerran, vaikka lisäosa soi lopulta
    hass, _pt = palo(Lisaosa(viive=0.2, kuuluu=["k_2"]))
    assert kohteet(hass) == [["media_player.keittio"], ["media_player.olohuone"]]
    hass, _pt = palo(Lisaosa(viive=0))
    assert kohteet(hass) == [["media_player.keittio"]]


def test_heti_kuitattu_halytys_ei_soi_kaiuttimista():
    l = Lisaosa()
    hass, pt = T.koti()
    hass.data["klevra_kaiuttimet"] = l
    hass.aseta(SAVU, "on")
    T.aja(hass, pt.kuittaa())
    assert HILJAA not in l.kutsut


def toisto(hass):
    n = len(hass.services.kutsut)
    T.Kello.t += 31
    hass.data["klevra_paloturva"]._sekunti(None)
    T.aja(hass)
    kutsut, hass.services.kutsut = hass.services.kutsut, hass.services.kutsut[n:]
    ulos = kohteet(hass)
    hass.services.kutsut = kutsut
    return ulos


def test_toisto_lahtee_puheen_kanssa_kerralla():
    l = Lisaosa()
    hass, _pt = palo(l)
    l.kutsut.clear()
    toisto(hass)
    assert l.kutsut == [PUHUU]


def test_aanitetty_palokuulutus_korvaa_puheen():
    l = Lisaosa()
    l.valmis = True
    hass, _pt = palo(l)
    assert l.kutsut == [HILJAA] and kohteet(hass) == [["media_player.keittio"]]
    l.kutsut.clear()
    toisto(hass)
    assert l.kutsut == [HILJAA] and l.tiedot[-1]["avain"] == "palo_savu"
    # Tiedosto katosi: puhe tulee taas perään.
    l.valmis = False
    l.kutsut.clear()
    toisto(hass)
    assert l.kutsut == [HILJAA, PUHUU]


def test_tapahtumat_lahtevat_lisaosalle_mutta_eivat_esta_ilmoitusta():
    l = Lisaosa()
    hass, pt = T.koti()
    hass.data["klevra_kaiuttimet"] = l
    testi = {"aihe": "palo_testi", "otsikko": "x", "teksti": "y", "kriittinen": False}
    pt._ilmoita(testi, pt.p.asetukset)
    assert l.tapahtumat == [("palovaroitin_testi", [])]
    l.ilmoita_tapahtuma = None                       # rikki: ilmoitus tehdään silti
    n = len(pt.ilmoitukset)
    pt._ilmoita(testi, pt.p.asetukset)
    assert len(pt.ilmoitukset) == n + 1


VUOTO = "binary_sensor.kph_vuoto"


def vesi(lisaosa, **koti):
    hass, pt = T.koti(venttiili=False, **koti)
    hass.data["klevra_kaiuttimet"] = lisaosa
    lisaosa.kuittaa = lambda: pt.kuittaa_vuoto([VUOTO])
    hass.aseta(VUOTO, "on")
    T.aja(hass)
    return hass, pt


@pytest.mark.parametrize("tunti,taso", [(6, 60), (7, 70), (21, 70), (22, 60)])
def test_vesivuoto_lisaosan_aanitteena_ja_kuittaus_hiljentaa_ennen_kuulutusta(monkeypatch, tunti, taso):
    monkeypatch.setattr(T.P, "_tunti", lambda: tunti)
    l = Lisaosa(); l.valmis = True
    hass, pt = vesi(l)
    assert l.kutsut == [("vesi", None)] and l.tiedot == [{"avain": "vesivuoto", "huoneet": ["Kylpyhuone"], "voimakkuus": 80, "vali_s": 30}]
    assert kohteet(hass) == [["media_player.keittio"]] and "media_player.olohuone" not in tasot(hass)
    T.sekunnit(hass, pt, 30)
    assert l.kutsut == [("vesi", None)] * 2
    l.kutsut.clear()
    T.aja(hass, pt.kuittaa_vuoto([VUOTO]))
    assert l.kutsut == [("vesi_ohi",), ("muu", T.P.KERRAN["halytys_kuitattu"])] and l.tiedot[-1]["avain"] == "halytys_kuitattu" and l.tiedot[-1]["voimakkuus"] == taso


def test_vesivuoto_puheella_kun_aanite_tai_laji_puuttuu():
    l = Lisaosa()
    assert kohteet(vesi(l)[0]) == [["media_player.keittio"]] and l.kutsut == [("vesi", "ei"), ("vesi", b"WAV")]
    l = Lisaosa(); l.ei_lajit = ("vesi",)                          # lisäosa ennen versiota 0.3.0
    assert kohteet(vesi(l)[0]) == [["media_player.keittio"]] and l.kutsut == [("vesi", "ei")] * 2 + [("muu", b"WAV")]
    l = Lisaosa(); l.ei_lajit = ("vesi", "muu")                    # lisäosa ei vastaa: Home Assistant kuuluttaa
    assert kohteet(vesi(l)[0]) == [["media_player.keittio"], ["media_player.olohuone"]]


def test_vesivuodon_kuittaus_lahetyksen_aikana_perutaan():
    l = Lisaosa(kesken="aikana"); l.valmis = True
    hass, _pt = vesi(l)
    assert l.kutsut.count(("vesi_ohi",)) == 2 and kohteet(hass)[0] == ["media_player.keittio"]
    assert "vesivuoto" not in str([k[2]["message"] for k in T.kutsut(hass, "tts", "speak")][1:])


def test_palo_kesken_vesikuulutuksen_lahetyksen():
    l = Lisaosa()
    hass, pt = T.koti(venttiili=False)
    hass.data["klevra_kaiuttimet"] = l
    vanha = l.laheta

    async def laheta(laji, aani=None, **tiedot):
        if laji == "vesi":
            hass.aseta(SAVU, "on")                    # palo syttyy, kun vesikuulutus on matkalla
        return await vanha(laji, aani, **tiedot)
    l.laheta = laheta
    hass.aseta(VUOTO, "on")
    T.aja(hass)
    assert pt.p.aktiivinen and pt.p.vuodot
    assert ("vesi", b"WAV") not in l.kutsut and ("vesi_ohi",) in l.kutsut


def test_uusi_halytys_peruu_kuittauksen_kuulutuksen():
    l = Lisaosa()
    hass, pt = palo(l)
    l.kutsut.clear()

    async def ohi(*_a, **_k):
        l.kutsut.append("ohi")
        hass.aseta("binary_sensor.makuuhuone_savu", "on")          # uusi hälytys ehtii väliin
    l.palo_ohi = ohi
    T.aja(hass, pt.kuittaa())
    assert pt.p.aktiivinen and T.P.KERRAN["halytys_kuitattu"] not in [k[1] for k in l.kutsut if len(k) > 1] and T.P.KERRAN["halytys_kuitattu"] not in T.kuulutukset(hass)


def test_kadonnut_vastaus_seuraava_kuulutus_myos_lisaosalle():
    """Lisäosa voi soittaa, vaikka vastaus katosi. Pelkkä varatie jäisi silloin mykäksi sen pitäessä kaiutinta."""
    molemmat = {"media_player.olohuone": "k_1", "media_player.keittio": "k_2"}
    l = Lisaosa(virhe=K.EiVastaa("x"), omat=molemmat)
    hass, _pt = palo(l)
    assert l.kutsut == [HILJAA] and kohteet(hass) == [sorted(molemmat)]      # muu reitti on: ei uusintoja
    l.kutsut.clear()
    assert toisto(hass) == [sorted(molemmat)] and l.kutsut == [HILJAA]       # varatie JA lisäosa, joka ei vieläkään vastaa
    l.virhe = None
    l.kutsut.clear()
    assert toisto(hass) == [sorted(molemmat)] and l.kutsut == [HILJAA, PUHUU]
    l.kutsut.clear()
    assert toisto(hass) == [] and l.kutsut == [PUHUU]                        # vastaus tuli: taas vain yksi reitti


def test_varatie_lahtee_ennen_lisaosan_vastausta():
    molemmat = {"media_player.olohuone": "k_1", "media_player.keittio": "k_2"}
    l = Lisaosa(virhe=K.EiVastaa("x"), omat=molemmat)
    hass, pt = palo(l)
    n, nahty, oikea = len(kohteet(hass)), [], l.laheta

    async def laheta(*a, **k):
        # Varatien tehtävä on jo luotu, kun lisäosaa kutsutaan.
        nahty.append(len([c for c in hass.tehtavat if c.__name__ == "_taso_ja_puhe"]))
        return await oikea(*a, **k)
    l.laheta = laheta
    toisto(hass)
    assert nahty == [1] and len(kohteet(hass)) == n + 1


def test_varatien_puhe_odottaa_voimakkuutta(monkeypatch):
    async def aja(koti, hidas, ensin=True):
        hass, pt = koti
        pt.p.aktiivinen = True
        jarjestys = []

        async def kutsu(domain, palvelu, data, blocking=False, context=None):
            if palvelu == "volume_set":
                await asyncio.sleep(hidas)
            jarjestys.append(palvelu)
        hass.services.async_call = kutsu
        pt._soita(["media_player.olohuone"], ("speak", "tts.x"), "Palo", False, taso_ensin=ensin)
        await asyncio.gather(*[hass.tehtavat.pop(0) for _ in list(hass.tehtavat)])
        return jarjestys
    assert asyncio.run(aja(T.koti(), 0.05)) == ["volume_set", "speak"]
    assert asyncio.run(aja(T.koti(), 0.05, ensin=False)) == ["speak", "volume_set"]      # muut kaiuttimet kuten ennen, ei odotusta
    monkeypatch.setattr(T.P, "TASO_RAJA_S", 0.02)
    assert asyncio.run(aja(T.koti(), 5)) == ["speak"]                                  # jumiutunut säätö ei estä puhetta


def test_kuitattu_halytys_ei_puhu_varatieta():
    hass, pt = T.koti()
    pt.p.aktiivinen = False
    asyncio.run(pt._taso_ja_puhe(("media_player", "volume_set", {"entity_id": [], "volume_level": 1}), ("tts", "speak", {})))
    assert [k[1] for k in hass.services.kutsut] == ["volume_set"]


def test_virheen_jalkeen_vain_lisaosan_kaiutinta_yritetaan_silti():
    l = Lisaosa(virhe=K.EiVastaa("x"))
    hass, _pt = palo(l)
    l.virhe = None
    l.kutsut.clear()
    assert toisto(hass) == [["media_player.keittio"], ["media_player.olohuone"]] and l.kutsut == [HILJAA, PUHUU]
    assert toisto(hass) == [["media_player.keittio"]]


def test_uusinta_onnistuu():
    l = Lisaosa(virhe=K.EiVastaa("x"), virheita=1)
    hass, _pt = palo(l)
    assert l.kutsut == [HILJAA, HILJAA, PUHUU]


def test_ilman_puhetta_halytysaani_riittaa():
    l = Lisaosa(puhe=None)
    hass, _pt = palo(l)
    assert l.kutsut == [HILJAA] and kohteet(hass) == [["media_player.keittio"]]


def test_testi_kuuluu_myos_lisaosasta_ilman_halytysaanta():
    l = Lisaosa()
    hass, pt = T.koti()
    hass.data["klevra_kaiuttimet"] = l
    T.aja(hass, pt.testaa("Keittiö"))
    assert [k[0] for k in l.kutsut if k != "tila"] == ["muu"] and kohteet(hass) == [["media_player.keittio"]]


def test_testi_onnistuu_pelkilla_lisaosan_kaiuttimilla():
    l = Lisaosa()
    hass, pt = T.koti(kaiuttimet=False)
    hass.data["klevra_kaiuttimet"] = l
    T.aja(hass, pt.testaa("Keittiö"))
    assert [k[0] for k in l.kutsut] == ["muu"]      # ei odota lisäosan tilaa: kuittaus on samassa jonossa
    l.tunnetut = [{**x, "kuuluu": False} for x in l.tunnetut]
    with pytest.raises(Exception, match="ei_kaiuttimia"):
        T.aja(hass, pt.testaa("Keittiö"))


def test_siirto_on_muutos_kaiuttimien_omalla_kaistalla():
    R = _lataa("rinnakkain")
    kaista = getattr(R, "Rinnakkain", None) or next(v for v in vars(R).values() if hasattr(v, "kaista"))
    assert kaista.kaista({"toiminto": "kaiutin_siirra"}) == "kaiuttimet"
    assert kaista.kaista({"toiminto": "kaiutin_kunto_alusta"}) == "kaiuttimet"


def test_kaista_ei_jonota_asennuksia():
    R = _lataa("rinnakkain")
    f = lambda t: R.Tehtavajako.kaista({"toiminto": t})
    assert f("kaiuttimet_tila") == f("kaiutin_tehtava") == f("kaiutin_kunto") == f("kaiutin_yhdessa_tila") == f("kaiutin_tahdistus_tila") == "luku"
    assert f("kaiutin_yhdessa_aseta") == f("kaiutin_yhdessa_aani") == f("kaiutin_yhdessa_sointi") == f("kaiutin_yhdessa_viive") == f("kaiutin_tahdistus_aloita") == f("kaiutin_tahdistus_kayta") == f("kaiutin_ohjaa") == f("kaiutin_liita") == f("kaiuttimet_asenna") == f("kaiuttimet_asetukset") == "kaiuttimet"


@pytest.mark.parametrize("nyt,alku,loppu,odotus", [("23:00", "23:00", "07:00", True), ("06:59", "23:00", "07:00", True), ("07:00", "23:00", "07:00", False), ("22:59", "23:00", "07:00", False),
                                                  ("13:00", "12:00", "14:00", True), ("14:00", "12:00", "14:00", False), ("11:59", "12:00", "14:00", False), ("12:00", "12:00", "12:00", False)])
def test_hiljaiset_tunnit(nyt, alku, loppu, odotus):
    assert K.hiljaista(nyt, alku, loppu) is odotus


@pytest.mark.parametrize("tila,kaiuttimia,m,odotus", [
    ("asennus_kaynnissa", [], None, "asennus_kesken"), ("lisaosa_puuttuu", [], None, "asenna"), ("lisaosa_pois", [], None, "asenna"), ("yhdistettava", [], None, "asenna"),
    ("lisaosa_vanha", [], None, "asenna"), ("ei_sovitinta", [1], {"vaihe": "valmis"}, "korjaa"), ("lisaosa_ei_vastaa", [], None, "korjaa"),
    ("kunnossa", [], {"vaihe": "valmis"}, "liita_kaiutin"), ("kunnossa", [1], None, None),
    ("kunnossa", [1], {"vaihe": "asentamatta"}, "musiikki_liita"), ("kunnossa", [1], {"vaihe": "asennetaan", "tyo": True}, "musiikki_kesken"),
    ("kunnossa", [1], {"vaihe": "integraatio", "odottaa_syy": None}, "musiikki_liita"), ("kunnossa", [1], {"vaihe": "integraatio", "odottaa_syy": "ma_onboarding"}, "musiikki_kayttoonotto"),
    ("kunnossa", [1], {"vaihe": "integraatio", "odottaa_syy": "ma_kirjautuminen"}, "musiikki_kirjautuminen"), ("kunnossa", [1], {"vaihe": "spotify", "odottaa_syy": "spotify"}, "spotify"),
    ("kunnossa", [1], {"vaihe": "valmis", "ma": {"versio": "2.10.4"}}, "musiikki_paivita"), ("kunnossa", [1], {"vaihe": "valmis", "ma": {"versio": "2.11.0b3"}}, "valmis"),
    ("kunnossa", [1], {"vaihe": "valmis", "ma": {"versio": "0.0.0"}}, "valmis"), ("kunnossa", [1], {"vaihe": "valmis", "ma": {"versio": None}}, "valmis"), ("kunnossa", [1], {"vaihe": "uusi"}, None)])
def test_kayttoonoton_seuraava_vaihe(tila, kaiuttimia, m, odotus):
    assert K.seuraava_vaihe(tila, kaiuttimia, m) == odotus
