"""🔥 Hälytyksen kuulutus Music Assistantin soitinryhmässä (29.12.2026). Malli toistaa Music Assistant 2.11.2:n piirteet, jotka todettiin oikealla
palvelimella ja viidellä koekaiuttimella: ryhmän lukko koko kuulutuksen ajan, väliaikainen taso ja kuulutuksen alkaessa ollut taso takaisin."""
import asyncio
import types

import pytest

from custom_components.klevra import halytystasot, paloturva

A, B, C, D, E_ = (f"media_player.{x}" for x in ("olohuone", "keittio", "eteinen", "kylpyhuone", "sauna"))
KAIKKI = [A, B, C, D, E_]
OMAT = {A: 0.35, B: 0.5, C: 0.3, D: 0.55, E_: 0.4}
SAVU, VUOTO = "binary_sensor.savu", "binary_sensor.vuoto"
PUHE_S = 0.06


def lista(x):
    return [x] if isinstance(x, str) else list(x)


class MA:
    """Soittimien tila Home Assistantissa ja kuulutuksen kulku kuten announcements.py."""
    def __init__(self, hass, ryhma):
        self.hass, self.ryhma, self.tasot, self.lukot = hass, list(ryhma), dict(OMAT), {}
        self.alut, self.loput, self.komennot, self.viive, self.jumissa = [], [], [], 0, set()
        self.vapaa, self.puhekutsut = asyncio.Event(), []
        self.tila = dict.fromkeys(KAIKKI, "idle")
        for e in KAIKKI:
            self.nayta(e)
        for d, p, f in (("media_player", "volume_set", self.taso), ("media_player", "unjoin", self.irti), ("media_player", "join", self.liity),
                        ("media_player", "media_stop", self.muu), ("media_player", "play_media", self.muu), ("tts", "speak", self.puhu)):
            hass.services.async_register(d, p, f)

    def nayta(self, e):
        if self.tila[e] == "unavailable":
            self.hass.states.async_set(e, "unavailable")
        else:
            self.hass.states.async_set(e, self.tila[e], {"volume_level": self.tasot[e], "mass_player_type": "player", "group_members": self.ryhma if e in self.ryhma else []})

    def aseta(self, e, taso):
        self.tasot[e] = taso
        self.nayta(e)

    async def taso(self, k):
        for e in lista(k.data["entity_id"]):
            self.komennot.append(("volume_set", e, k.data["volume_level"]))
            if self.viive:                                 # komento palaa heti, soitin kertoo uuden tason vasta myöhemmin
                self.hass.loop.call_later(self.viive, self.aseta, e, k.data["volume_level"])
            else:
                self.aseta(e, k.data["volume_level"])

    async def irti(self, k):
        self.komennot += [("unjoin", e) for e in lista(k.data["entity_id"])]
        self.ryhma = [x for x in self.ryhma if x not in lista(k.data["entity_id"])]
        if len(self.ryhma) < 2:
            self.ryhma = []
        for e in KAIKKI:
            self.nayta(e)

    async def liity(self, k):
        self.komennot.append(("join", k.data["entity_id"], list(k.data["group_members"])))
        self.ryhma = [*(self.ryhma or lista(k.data["entity_id"])), *k.data["group_members"]]
        for e in KAIKKI:
            self.nayta(e)

    async def muu(self, k):
        self.komennot.append((k.service, k.data["entity_id"]))

    async def puhu(self, k):
        self.puhekutsut += k.data["media_player_entity_id"]
        await asyncio.gather(*(self.yksi(e, k.data["message"]) for e in k.data["media_player_entity_id"]))

    async def yksi(self, e, teksti):
        if e in self.jumissa:
            await self.vapaa.wait()
        avain = "ryhmä" if e in self.ryhma else e
        async with self.lukot.setdefault(avain, asyncio.Lock()):
            ennen = self.tasot[e]
            self.alut.append((e, self.hass.loop.time(), teksti, ennen))
            self.aseta(e, min(0.75, ennen + 0.15))
            await asyncio.sleep(PUHE_S)
            self.aseta(e, ennen)
            self.loput.append((e, self.hass.loop.time()))


class Koti:
    def __init__(self, hass, monkeypatch, ryhma):
        self.hass, self.nyt = hass, 1_800_000_000.0
        monkeypatch.setattr(paloturva, "time", types.SimpleNamespace(time=lambda: self.nyt, monotonic=lambda: self.nyt))
        monkeypatch.setattr(paloturva, "async_track_time_interval", lambda *_a: (lambda: None))
        monkeypatch.setattr(paloturva, "TASO_RAJA_S", 0.2)
        monkeypatch.setattr(paloturva, "TASO_VALI_S", 0.005)
        hass.states.async_set("tts.google", "unknown")
        hass.states.async_set(SAVU, "off", {"device_class": "smoke"})
        hass.states.async_set(VUOTO, "off", {"device_class": "moisture"})
        self.ma = MA(hass, ryhma)

    async def kaynnista(self):
        self.pt = paloturva.PaloturvaHallinta(self.hass)
        await self.pt.lataa()
        self.hass.data["klevra_paloturva"] = self.pt
        self.pt.aloita()

    async def sammuta(self):
        self.pt.lopeta()

    async def sekunnit(self, n, tauko=0.0):
        for _ in range(n):
            self.nyt += 1
            self.pt._sekunti(None)
            await asyncio.sleep(tauko)

    async def halyta(self, anturi=SAVU):
        self.hass.states.async_set(anturi, "on", self.hass.states.get(anturi).attributes)
        await asyncio.sleep(0.03)

    async def hiljaa(self):
        """Kaikki kesken olevat kuulutukset loppuun."""
        await asyncio.sleep(PUHE_S * 1.8)

    async def kuittaa(self, anturi=SAVU):
        return await (self.pt.kuittaa() if anturi == SAVU else self.pt.kuittaa_vuoto([VUOTO]))


@pytest.fixture(params=[KAIKKI, []], ids=["ryhma", "erikseen"])
async def koti(hass, monkeypatch, request):
    k = Koti(hass, monkeypatch, request.param)
    await k.kaynnista()
    yield k
    k.ma.vapaa.set()
    await k.sammuta()


@pytest.mark.parametrize(("anturi", "taso"), [(SAVU, 1.0), (VUOTO, 0.8)])
async def test_kaikki_kuuluttavat_yhta_aikaa_halytystasolta_ja_palaavat(koti, anturi, taso):
    ryhma = list(koti.ma.ryhma)
    await koti.halyta(anturi)
    assert sorted(x[0] for x in koti.ma.alut) == sorted(KAIKKI), "yksikään ei odota toista"
    assert max(x[1] for x in koti.ma.alut) < min((x[1] for x in koti.ma.loput), default=1e18), "kaikki alkoivat ennen kuin ensimmäinen loppui"
    assert sorted(k[1] for k in koti.ma.komennot if k[0] == "unjoin") == sorted(ryhma[1:]), "johtajan irrotus kokoaisi loput uudelleen"
    assert {x[3] for x in koti.ma.alut} == {taso}, "puhe vasta, kun taso on asetettu: Music Assistant palauttaa tämän tason"
    await koti.sekunnit(2)
    await koti.hiljaa()
    assert set(koti.ma.tasot.values()) == {taso}, "yksikään ei hiljene kuulutuksen jälkeen"
    await koti.kuittaa(anturi)
    await koti.hiljaa()
    await koti.sekunnit(8)
    await koti.hiljaa()
    assert koti.ma.tasot == OMAT and koti.ma.ryhma == ryhma
    assert not koti.pt.tasot.tasot and not koti.pt.tasot.ryhmat
    n = len(koti.ma.komennot)
    await koti.sekunnit(60)
    assert len(koti.ma.komennot) == n, "palautettuun soittimeen ei enää kosketa"


@pytest.mark.parametrize("anturi", [SAVU, VUOTO])
async def test_kuittaus_kesken_kuulutuksen_ei_jata_ketaan_taysille(koti, anturi):
    await koti.halyta(anturi)
    assert not koti.ma.loput
    await koti.kuittaa(anturi)                             # Music Assistant palauttaa vielä hälytystason kuulutuksen lopuksi
    for _ in range(12):
        await koti.sekunnit(1, 0.02)
    await koti.hiljaa()
    await koti.sekunnit(8)
    assert koti.ma.tasot == OMAT and not koti.pt.tasot.tasot
    assert not [x for x in koti.ma.alut if "Palo" in x[2]][5:], "kuittauksen jälkeen hälytys ei enää kuulu"


async def test_puhe_odottaa_tason_vahvistusta_soittimesta(koti):
    koti.ma.viive = 0.04
    await koti.halyta()
    assert not koti.ma.alut, "komennon paluu ei riitä"
    await asyncio.sleep(0.03)
    assert len(koti.ma.alut) == 5 and {x[3] for x in koti.ma.alut} == {1.0}
    koti.ma.viive = 0
    await koti.hiljaa()


async def test_soitin_joka_ei_ota_tasoa_puhuu_silti_eika_pidata_muita(koti):
    alkup = koti.ma.aseta
    koti.ma.aseta = lambda e, taso: alkup(e, 0.2 if e == D else taso)
    await koti.halyta()
    assert sorted({x[0] for x in koti.ma.alut}) == sorted(set(KAIKKI) - {D})
    await asyncio.sleep(0.25)
    assert D in {x[0] for x in koti.ma.alut}
    n = len([k for k in koti.ma.komennot if k[1] == D])
    await koti.sekunnit(25)
    assert len([k for k in koti.ma.komennot if k[1] == D]) - n <= halytystasot.YRITYKSIA, "komentoja ei lähetetä loputtomasti"


async def test_hiljennetty_soitin_nousee_takaisin(koti):
    await koti.halyta()
    await koti.hiljaa()
    koti.ma.aseta(C, 0.3)
    await koti.sekunnit(1)
    await asyncio.sleep(0.01)
    assert koti.ma.tasot[C] == 1.0


async def test_vastaamaton_ei_esta_muiden_toistoa_eika_kerra_jonoa(koti):
    koti.ma.jumissa = {B}
    await koti.halyta()
    await koti.hiljaa()
    await koti.sekunnit(31)
    await koti.hiljaa()
    assert koti.ma.puhekutsut.count(A) == 2 and koti.ma.puhekutsut.count(B) == 1, "kesken olevan perään ei lähetetä toista"
    for _ in range(2):
        await koti.sekunnit(30)
        await koti.hiljaa()
    assert [len([x for x in koti.ma.alut if x[0] == e]) for e in KAIKKI] == [4, 0, 4, 4, 4]
    assert len(koti.pt._odottaa) <= 1


async def test_uusi_huone_kesken_kuulutuksen_kuulutetaan_heti_peraan(koti):
    await koti.halyta()
    koti.hass.states.async_set("binary_sensor.savu2", "off", {"device_class": "smoke"})
    koti.hass.states.async_set("binary_sensor.savu2", "on", {"device_class": "smoke"})
    await asyncio.sleep(0.01)
    assert len(koti.ma.alut) == 5                          # edellinen soi vielä
    await koti.hiljaa()
    assert len(koti.ma.alut) == 10 and len({x[2] for x in koti.ma.alut}) <= 2


@pytest.mark.parametrize("kuitataan", [False, True])
async def test_kaynnistys_kesken(koti, kuitataan):
    """Home Assistant käynnistyy uudelleen kesken hälytyksen tai heti kuittauksen jälkeen: oma taso ja ryhmä ovat levyllä."""
    ryhma = list(koti.ma.ryhma)
    await koti.halyta()
    if kuitataan:
        await koti.kuittaa()
        koti.ma.tasot = dict.fromkeys(KAIKKI, 1.0)         # Music Assistant palautti hälytystason, kun Home Assistant oli poissa
        koti.pt._kerran_n += 1
    await koti.sammuta()
    await koti.hiljaa()
    koti.ma.tasot = dict.fromkeys(KAIKKI, 1.0)
    koti.ma.tila = dict.fromkeys(KAIKKI, "unavailable")
    for e in KAIKKI:
        koti.ma.nayta(e)
    await koti.kaynnista()
    await koti.sekunnit(5)                                 # Music Assistant ei ole vielä yhdistänyt
    koti.ma.tila = dict.fromkeys(KAIKKI, "idle")
    for e in KAIKKI:
        koti.ma.nayta(e)
    if not kuitataan:
        assert koti.pt.p.aktiivinen
        await koti.sekunnit(31)
        await koti.hiljaa()
        assert set(koti.ma.tasot.values()) == {1.0}
        await koti.kuittaa()
    await koti.sekunnit(3)
    await koti.hiljaa()
    await koti.sekunnit(halytystasot.VAKAA_KAYNNISTYS_S + 5)
    assert koti.ma.tasot == OMAT and not koti.pt.tasot.tasot and koti.ma.ryhma == ryhma


async def test_uusi_halytys_kesken_palautuksen_muistaa_oman_tason(koti):
    await koti.halyta()
    await koti.hiljaa()
    await koti.kuittaa()
    for e in KAIKKI:
        koti.ma.aseta(e, 1.0)                              # palautus ei ole vielä mennyt perille
    koti.hass.states.async_set(SAVU, "off", {"device_class": "smoke"})
    await koti.halyta(VUOTO)
    await koti.hiljaa()
    assert {m["oma"] for m in koti.pt.tasot.tasot.values()} == set(OMAT.values())
    await koti.kuittaa(VUOTO)
    await koti.sekunnit(4, 0.02)
    await koti.hiljaa()
    await koti.sekunnit(8)
    assert koti.ma.tasot == OMAT


async def test_kayttajan_oma_taso_ja_paatos_jaavat(koti):
    await koti.halyta()
    await koti.hiljaa()
    await koti.kuittaa()
    await koti.hiljaa()
    koti.ma.aseta(A, 0.2)
    await koti.hass.services.async_call("media_player", "play_media", {"entity_id": A, "media_content_id": "x", "media_content_type": "music"}, blocking=True)
    await koti.sekunnit(halytystasot.MUU_S + 10)
    assert koti.ma.tasot == {**OMAT, A: 0.2} and not koti.pt.tasot.tasot
    assert not [k for k in koti.ma.komennot if k[0] == "join"], "käyttäjä soitti jo muuta: vanhaa ryhmää ei koota"


async def test_poissa_oleva_soitin_palautetaan_kun_se_palaa(koti):
    await koti.halyta()
    await koti.hiljaa()
    koti.ma.tasot[D], koti.ma.tila[D] = 1.0, "unavailable"
    koti.ma.nayta(D)
    await koti.kuittaa()
    await koti.hiljaa()
    await koti.sekunnit(20)
    assert list(koti.pt.tasot.tasot) == [D]
    koti.ma.tasot[D], koti.ma.tila[D] = 1.0, "idle"
    koti.ma.nayta(D)
    await koti.sekunnit(8)
    assert koti.ma.tasot == OMAT and not koti.pt.tasot.tasot


async def test_pysyvan_ryhman_jasenta_ei_irroteta(koti):
    koti.hass.states.async_set("media_player.kaikki", "playing", {"volume_level": 0.4, "mass_player_type": "group", "group_members": [A, B]})
    koti.pt.p.asetukset["kaiuttimet"] = KAIKKI
    await koti.halyta()
    assert not [k for k in koti.ma.komennot if k[0] == "unjoin" and k[1] in (A, B)]


async def test_mittauksen_jasen_irrotetaan_eika_mittauksen_ryhmaa_koota(koti):
    koti.ma.ryhma = []
    for e in KAIKKI:
        koti.ma.nayta(e)
    koti.hass.data["klevra_tahdistus"] = types.SimpleNamespace(istunto={"eidt": {"1": A, "2": B}}, taso_ennen=lambda _e, nyt: nyt)
    await koti.halyta()
    assert sorted(k[1] for k in koti.ma.komennot if k[0] == "unjoin") == sorted([A, B]) and not koti.pt.tasot.ryhmat
    koti.hass.data["klevra_tahdistus"].istunto = None


async def test_irrotus_odottaa_mittauksen_aloitusta(koti):
    """Aloitus kokoaa kaiuttimet yhteen: ennen sitä tehty irrotus kumoutuisi, ja kuulutukset jonottaisivat (todettu oikealla Music Assistantilla)."""
    aloitus = asyncio.ensure_future(asyncio.sleep(0.06))
    koti.hass.data["klevra_tahdistus"] = types.SimpleNamespace(istunto={"eidt": {"1": B, "2": C}}, _aloitus=aloitus, taso_ennen=lambda _e, nyt: nyt)
    await koti.halyta()
    assert not [k for k in koti.ma.komennot if k[0] == "unjoin" and k[1] in (B, C)] and koti.ma.tasot[B] == 1.0, "taso ei odota"
    assert B not in {x[0] for x in koti.ma.alut} and A in {x[0] for x in koti.ma.alut}
    await asyncio.sleep(0.05)
    assert {k[1] for k in koti.ma.komennot if k[0] == "unjoin"} >= {B, C} and {x[0] for x in koti.ma.alut} == set(KAIKKI)
    koti.hass.data["klevra_tahdistus"].istunto = None


async def test_tavallinen_kokeilukuulutus_ei_koske_tasoon_eika_ryhmaan(koti):
    await koti.pt.testaa()
    await asyncio.sleep(PUHE_S * 7)
    assert not koti.ma.komennot and len(koti.ma.alut) == 5 and koti.ma.tasot == OMAT
