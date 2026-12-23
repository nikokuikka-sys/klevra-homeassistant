"""🔒 Radion lukitus IP:hen kahdella samanmallisella SLZB:llä (1.157.2, Nikon koti 23.12.2026).

Simuloitu koti: kaksi laitetta (MAC, nimi, radiot, avoimet yhteydet), mDNS, ZHA ja Z-Wave JS. Verkko latautuu vain oikealla laitteella,
ja ZHA/Z-Wave yhdistyvät siihen laitteeseen, johon polku juuri silloin johtaa. Oikeisiin laitteisiin ei kosketa.
"""
import asyncio
import sys
import types

import pytest
from test_radioosoite import R, Hass, Merkinta, Varasto

NIMI = "slzb-mrw10u.local"
VANHA, UUSI = "aabbcc000001", "aabbcc000002"
KOTI_ID, TYHJA_ID = "4000000001", "3000000002"


class Koti(Hass):
    def __init__(self, nimi=NIMI, kaksi=True):
        self.zha = Merkinta("zha", {"device": {"path": "socket://%s:7638" % nimi}})
        self.zw = Merkinta("zwave_js", {"socket_path": "tcp://%s:6638" % nimi}, unique_id=KOTI_ID)
        self.sm = [Merkinta("smlight", {"host": "10.0.0.5"}, unique_id="aa:bb:cc:00:00:01")]
        if kaksi:
            self.sm.append(Merkinta("smlight", {"host": "10.0.0.6"}, unique_id="aa:bb:cc:00:00:02"))
        super().__init__([self.zha, self.zw, *self.sm])
        self.laitteet = {"10.0.0.5": {"mac": VANHA, "nimi": "slzb-mrw10u"}}
        if kaksi:
            self.laitteet["10.0.0.6"] = {"mac": UUSI, "nimi": "slzb-thread"}
        self.dns, self.kiinni, self.ilmoitukset, self.home_id, self.rikki = {NIMI: ["10.0.0.5"]}, {}, [], None, None
        self.services = types.SimpleNamespace(async_call=self._call)
        self.data = {}
        for e in (self.zha, self.zw):
            self._yhdista(e)

    async def _call(self, _d, palvelu, tiedot):
        self.ilmoitukset.append((palvelu, tiedot["notification_id"]))

    def polku(self, e):
        return e.data["device"]["path"] if e.domain == "zha" else e.data["socket_path"]

    def _yhdista(self, e):
        _k, host, portti = R.jasenna(self.polku(e))
        ip = self.dns.get(host, [None])[0] if R.on_mdns(host) else host
        mac = (self.laitteet.get(ip) or {}).get("mac")
        self.kiinni = {k: v for k, v in self.kiinni.items() if k != e.domain}
        if mac:
            self.kiinni[e.domain] = (ip, portti)
        if e.domain == "zha":                                       # ZHA ei lataudu väärään verkkoon
            e.state.value = "loaded" if mac == VANHA and self.rikki != "zha" else "setup_retry"
        else:                                                       # Z-Wave JS latautuu myös tyhjään ohjaimeen
            e.state.value = "loaded" if mac else "setup_retry"
            self.home_id = KOTI_ID if mac == VANHA and self.rikki != "zwave" else TYHJA_ID

    async def async_reload(self, eid):
        self.lataukset.append(eid)
        self._yhdista(next(e for e in self.m if e.entry_id == eid))


def _ro(koti, monkeypatch):
    Varasto.levy = {}
    monkeypatch.setattr(R, "LUKITUS_AIKA_S", 0)
    monkeypatch.setattr(R, "LUKITUS_VALI_S", 0)
    from klevra import zwave

    monkeypatch.setattr(zwave, "_ohjain", lambda h: types.SimpleNamespace(home_id=h.home_id, nodes={i: 1 for i in range(5 if h.home_id == KOTI_ID else 1)}))
    r = R.RadioOsoite(koti)

    async def osoitteet(nimet):
        return {n: list(koti.dns[n]) for n in nimet if koti.dns.get(n)}

    async def info(ip):
        x = koti.laitteet.get(ip)
        return {"mac": x["mac"], "nimi": x["nimi"]} if x else None

    async def macit(o):
        return {ip: x["mac"] for ip, x in koti.laitteet.items() if ip in o}

    async def vastaa(ip, _p, aika=2.5):
        return ip in koti.laitteet

    async def soketit(ip):
        return {p: (99 if (ip, p) in koti.kiinni.values() else 0) for p in (6638, 7638)}

    async def kaikki(n):
        return list(koti.dns.get(n, []))
    r._osoitteet, r._ha_info, r._macit, r._vastaa, r._soketit, r._kaikki_osoitteet = osoitteet, info, macit, vastaa, soketit, kaikki
    r._kunnossa = {"zha": -1e9, "zwave": -1e9}                      # verkot ovat olleet kauan kunnossa
    alku = r._verkko_oikea

    def oikea(lahde, entry):                                        # ZHA:n laitteet: aito kutsu testataan tests_ha:ssa
        return entry.state.value == "loaded" if lahde == "zha" else alku(lahde, entry)
    r._verkko_oikea = oikea
    return r


def _polut(k):
    return k.polku(k.zha), k.polku(k.zw)


LUKITTU = ("socket://10.0.0.5:7638", "tcp://10.0.0.5:6638")
NIMELLA = ("socket://%s:7638" % NIMI, "tcp://%s:6638" % NIMI)


def test_lukitus_zwave_ensin_ja_muisti_puhdistuu(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)
    r.muisti, r.muistipolut = {"zha": "aa:bb:cc:00:00:02", "zwave": "aa:bb:cc:00:00:02"}, dict(zip(("zha", "zwave"), NIMELLA))   # väärin opittu
    rivit = asyncio.run(r.lukitse())
    assert [(x["lahde"], x["ok"]) for x in rivit] == [("zwave", True), ("zha", True)] and _polut(k) == LUKITTU
    assert r.muisti == {"zha": "aa:bb:cc:00:00:01", "zwave": "aa:bb:cc:00:00:01"} and k.lataukset == ["zwave_js1", "zha1"]
    assert Varasto.levy["klevra.radioosoite"]["lukitut"]["zwave"] == {"polku": LUKITTU[1], "mac": VANHA, "nimi": NIMI}
    assert asyncio.run(r.lukitse()) == [] and len(k.lataukset) == 2          # lukittua ei kosketa uudelleen


def test_uusi_samanniminen_laite_ei_muuta_lukittua(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)
    asyncio.run(r.lukitse())
    k.laitteet["10.0.0.6"]["nimi"], k.dns[NIMI] = "slzb-mrw10u", ["10.0.0.6"]
    for e in (k.zha, k.zw):
        k._yhdista(e)                                                        # HA:n täyskäynnistys
    asyncio.run(r._tunneittain())
    asyncio.run(r.tarkista(korjaa=True, ennaltaehkaisy=True))                # vanha nappi «laitteen nimeen»
    assert _polut(k) == LUKITTU and k.zha.state.value == "loaded" and k.home_id == KOTI_ID


def test_ip_vaihtuu_polku_seuraa_macia_eika_palaa_nimeen(monkeypatch):
    for smlight_ajan_tasalla in (True, False):
        k = Koti()
        r = _ro(k, monkeypatch)
        asyncio.run(r.lukitse())
        k.laitteet = {"10.0.0.9": k.laitteet["10.0.0.5"], "10.0.0.5": k.laitteet["10.0.0.6"]}      # uusi laite sai vanhan IP:n
        k.dns[NIMI] = ["10.0.0.9"]
        if smlight_ajan_tasalla:
            k.sm[0].data["host"], k.sm[1].data["host"] = "10.0.0.9", "10.0.0.5"
        for e in (k.zha, k.zw):
            k._yhdista(e)
        assert k.home_id == TYHJA_ID
        asyncio.run(r._vahdi())                                              # 2 min vahti, ei tunnin odotusta
        assert _polut(k) == ("socket://10.0.0.9:7638", "tcp://10.0.0.9:6638") and k.home_id == KOTI_ID
        assert r.lukitut["zha"]["polku"] == "socket://10.0.0.9:7638"


def test_ip_vaihtuu_laitetta_ei_loydy_ei_menna_vaaraan(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)
    asyncio.run(r.lukitse())
    k.laitteet = {"10.0.0.6": k.laitteet["10.0.0.6"]}
    k.dns[NIMI] = ["10.0.0.6"]
    for e in (k.zha, k.zw):
        k._yhdista(e)
    asyncio.run(r._tunneittain())
    assert _polut(k) == LUKITTU


@pytest.mark.parametrize("muutos,syy", [
    (lambda k: k.dns.update({NIMI: ["10.0.0.6"]}), "radio_sama_nimi"),                               # nimi vie uuteen, vaikka vanha käyttää sitä
    (lambda k: k.dns.update({NIMI: ["10.0.0.5", "10.0.0.6"]}), "radio_sama_nimi"),
    (lambda k: k.laitteet["10.0.0.6"].update(nimi="slzb-mrw10u"), "radio_sama_nimi"),
    (lambda k: k.dns.clear(), "lukitus_laite_ei_selvilla"),
    (lambda k: k.kiinni.clear(), "lukitus_yhteys_ei_selvilla"),
])
def test_ei_lukita_ilman_varmuutta(monkeypatch, muutos, syy):
    k = Koti()
    r = _ro(k, monkeypatch)
    muutos(k)
    rivit = asyncio.run(r.lukitse(pyydetty=True))
    assert [x["syy"] for x in rivit] == [syy, syy] and _polut(k) == NIMELLA and k.lataukset == []


def test_vaarassa_verkossa_ei_lukita_vaan_korjataan_muistista(monkeypatch):
    """17.34: ZHA ja Z-Wave JS ovat uudessa laitteessa. Lukitus kieltäytyy; muistetun laitteen osoite tunnetaan, joten polku palaa siihen."""
    k = Koti()
    r = _ro(k, monkeypatch)
    r.muisti, r.muistipolut = {"zha": "aa:bb:cc:00:00:01", "zwave": "aa:bb:cc:00:00:01"}, dict(zip(("zha", "zwave"), NIMELLA))
    k.dns[NIMI] = ["10.0.0.6"]
    for e in (k.zha, k.zw):
        k._yhdista(e)
    assert {x["syy"] for x in asyncio.run(r.lukitse(pyydetty=True))} == {"radio_sama_nimi"} and k.lataukset == []
    asyncio.run(r.tarkista(korjaa=True))
    assert _polut(k) == LUKITTU and k.home_id == KOTI_ID and k.zha.state.value == "loaded"


def test_vaaraan_verkkoon_ladattua_zwavea_ei_lukita(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)
    k.home_id, k.zha.state.value = TYHJA_ID, "setup_retry"
    assert {x["syy"] for x in asyncio.run(r.lukitse(pyydetty=True))} == {"lukitus_verkko_ei_toimi"} and k.lataukset == []


def test_epaonnistunut_vaihto_perutaan_eika_toiseen_kosketa(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)
    alku = k._yhdista

    def yhdista(e):
        k.rikki = "zwave" if k.polku(k.zw).startswith("tcp://10.") else None
        alku(e)
    k._yhdista = yhdista
    rivit = asyncio.run(r.lukitse())
    assert [(x["lahde"], x["syy"]) for x in rivit] == [("zwave", "lukitus_peruttu")] and _polut(k) == NIMELLA
    assert k.home_id == KOTI_ID and k.lataukset == ["zwave_js1", "zwave_js1"] and r.lukitut == {}
    assert asyncio.run(r.lukitse())[0]["lahde"] == "zha" and len(k.lataukset) == 3        # itsestään ei yritetä samaa uudelleen


def test_yhden_laitteen_kotia_ei_katkaista_itsestaan(monkeypatch):
    k = Koti(kaksi=False)
    r = _ro(k, monkeypatch)
    assert asyncio.run(r.lukitse()) == [] and k.lataukset == []
    assert all(x["ok"] for x in asyncio.run(r.lukitse(pyydetty=True))) and _polut(k) == LUKITTU


def test_kayttajan_vaihtama_polku_vapautuu_lukosta(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)
    asyncio.run(r.lukitse())
    k.zha.data = {"device": {"path": "/dev/serial/by-id/usb-uusi"}}
    asyncio.run(r.tarkista(korjaa=True))
    assert set(r.lukitut) == {"zwave"}


def test_zwave_varoitus_heti_vaarasta_ohjaimesta_ja_10_min_katkoksesta(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)
    asyncio.run(r._vahdi_zwave())
    assert k.ilmoitukset == []
    k.home_id = TYHJA_ID
    asyncio.run(r._vahdi_zwave())
    asyncio.run(r._vahdi_zwave())
    assert k.ilmoitukset == [("create", "klevra_zwave_yhteys")]
    k.home_id = KOTI_ID
    asyncio.run(r._vahdi_zwave())
    assert k.ilmoitukset[-1] == ("dismiss", "klevra_zwave_yhteys")
    k.zw.state.value = "setup_retry"
    asyncio.run(r._vahdi_zwave())
    assert len(k.ilmoitukset) == 2                                           # lyhyt katkos (uudelleenkäynnistys) ei ilmoita
    r._zwave_vika = (r._zwave_vika[0], r._zwave_vika[1] - 601, None)
    asyncio.run(r._vahdi_zwave())
    assert k.ilmoitukset[-1] == ("create", "klevra_zwave_yhteys") and len(k.ilmoitukset) == 3


def test_toiminto_palaa_heti_ja_vaihto_jatkuu_taustalla(monkeypatch):
    from test_silta import hallinta

    k = Koti()
    r = _ro(k, monkeypatch)
    h = hallinta.Hallinta(k)
    h._radioosoite = lambda: r
    h.LUKITUS_ODOTUS_S = 0.01
    portti = asyncio.Event()
    alku = k.async_reload

    async def hidas(eid):
        await portti.wait()
        await alku(eid)
    k.async_reload = hidas

    async def aja():
        a = (await h._radio_osoite_korjaa({"lukitse": True}))["radio_osoite"]
        b = (await h._radio_osoite({}))["radio_osoite"]
        portti.set()
        await r._lukitus
        await asyncio.sleep(0)
        return a, b, (await h._radio_osoite({}))["radio_osoite"]
    a, b, c = asyncio.run(aja())
    assert a["lukitus"] == b["lukitus"] == "kesken" and a["muutokset"] == []
    assert c["lukitus"] is None and [x["ok"] for x in c["lukitustulos"]] == [True, True] and _polut(k) == LUKITTU


def _paivitys(koti, monkeypatch, vaara=True):
    """Uusi versio käynnistyy: vanhan version tallennus {"muisti"} ilman polkuja, mahdollisesti väärä MAC. Verkoista ei tiedetä mitään."""
    r = _ro(koti, monkeypatch)
    r._kunnossa = {}
    uid = "aa:bb:cc:00:00:0%d" % (2 if vaara else 1)
    Varasto.levy = {"klevra.radioosoite": {"muisti": {"zha": uid, "zwave": uid}}}
    asyncio.run(r.lataa())
    return r


def _kierros(r):
    asyncio.run(r._tunneittain())
    asyncio.run(r._vahdi())
    asyncio.run(r._vahdi_lukitus())


def test_paivitys_rikkinaisessa_tilassa_ei_kosketa_polkuun(monkeypatch):
    rikki = {
        "molemmat uudessa": lambda k: k.dns.update({NIMI: ["10.0.0.6"]}),
        "nimi ei ratkea": lambda k: k.dns.clear(),
        "vanha irti": lambda k: k.laitteet.pop("10.0.0.5"),
        "ei tunnisteta": lambda k: [x.update(mac=None) for x in k.laitteet.values()],
    }
    for nimi, riko in rikki.items():
        for vaara in (True, False):
            k = Koti()
            riko(k)
            r = _paivitys(k, monkeypatch, vaara)
            for e in (k.zha, k.zw):
                k._yhdista(e)
            r._kunnossa = {}
            for _ in range(3):
                _kierros(r)
                r._korjattu = float("-inf")
            assert _polut(k) == NIMELLA and k.lataukset == [], (nimi, vaara)


def test_vaara_muisti_vanhasta_versiosta_ei_siirra_katkennutta_polkua(monkeypatch):
    """Vanha versio oli oppinut uuden laitteen. Zigbee on juuri nyt poikki, mutta oikeassa laitteessa: polku ei saa siirtyä uuteen."""
    k = Koti()
    k.rikki = "zha"
    r = _paivitys(k, monkeypatch)
    k._yhdista(k.zha)
    asyncio.run(r._tunneittain())
    assert k.polku(k.zha) == NIMELLA[0]
    k.rikki = None
    k._yhdista(k.zha)
    asyncio.run(r._tunneittain())
    assert r.muisti == {"zha": "aa:bb:cc:00:00:01", "zwave": "aa:bb:cc:00:00:01"}      # opittu uudelleen toimivasta verkosta


def test_paivitys_kesken_zhan_latauksen(monkeypatch):
    k = Koti()
    r = _paivitys(k, monkeypatch)
    r.muisti, r.muistipolut = {"zha": "aa:bb:cc:00:00:01"}, {"zha": NIMELLA[0]}
    k.dns[NIMI] = ["10.0.0.6"]                                               # olisi korjattavaa, mutta ZHA latautuu yhä
    for tila in ("setup_in_progress", "not_loaded"):
        k.zha.state.value = tila
        r._korjattu = float("-inf")
        _kierros(r)
        assert k.polku(k.zha) == NIMELLA[0] and "zha1" not in k.lataukset


def test_lukitus_vasta_5_min_kunnossa_ja_katkos_nollaa_ajan(monkeypatch):
    k = Koti()
    r = _paivitys(k, monkeypatch)
    _kierros(r)
    assert _polut(k) == NIMELLA and set(r._kunnossa) == {"zha", "zwave"}
    r._kunnossa = {n: t - 299 for n, t in r._kunnossa.items()}
    k.zha.state.value = "setup_retry"
    asyncio.run(r._vahdi())
    assert set(r._kunnossa) == {"zwave"}
    k.zha.state.value = "loaded"
    asyncio.run(r._vahdi())
    r._kunnossa["zwave"] -= 2
    asyncio.run(r.lukitse())
    assert _polut(k) == (NIMELLA[0], LUKITTU[1])                             # Zigbeen aika alkoi alusta


def test_opitaan_vain_laite_jossa_yhteys_on_auki(monkeypatch):
    k = Koti()
    r = _paivitys(k, monkeypatch)
    k.dns[NIMI] = ["10.0.0.6"]                                               # nimi hyppäsi, vanha yhteys on yhä auki ja verkko toimii
    asyncio.run(r.tarkista(korjaa=True))
    assert r.muistipolut == {} and _polut(k) == NIMELLA


@pytest.mark.parametrize("jarjestys", [(0, 1, 2), (2, 1, 0), (1, 2, 0)])
def test_koti_17_47_kolme_smlight_merkintaa_kaksi_samalla_otsikolla(monkeypatch, jarjestys):
    """Vanha MR2 (poissa), uusi (irti, laitenimi «Thread») ja käytössä oleva, joista kahdella on otsikko SLZB-MRW10U. Otsikko, malli ja
    mDNS-ehdokas ovat samat: vain laitteen oma MAC ja avoin yhteys ratkaisevat."""
    k = Koti()
    for e in k.sm:
        e.title = "SLZB-MRW10U"
    mr2 = Merkinta("smlight", {"host": "10.0.0.3"}, unique_id="aa:bb:cc:00:00:03", title="SLZB-MR2", tila="setup_retry")
    merkinnat = [mr2, k.sm[1], k.sm[0]]
    k.m = [k.zha, k.zw, *[merkinnat[i] for i in jarjestys]]
    k.sm[1].state.value = "setup_retry"
    uusi = k.laitteet.pop("10.0.0.6")                                        # irti
    r = _paivitys(k, monkeypatch)
    aito = r._laitteet
    r._laitteet = lambda: [{**l, "mdns": [NIMI] if "mrw10u" in l["nimi"].lower() else ["slzb-mr2.local"]} for l in aito()]
    _kierros(r)
    r._kunnossa = {n: -1e9 for n in ("zha", "zwave")}
    rivit = asyncio.run(r.lukitse())
    assert [x["ok"] for x in rivit] == [True, True] and _polut(k) == LUKITTU
    assert set(r.muisti.values()) == {"aa:bb:cc:00:00:01"} and {v["mac"] for v in r.lukitut.values()} == {VANHA}
    # Uusi palaa samalla nimellä ja nimi ratkeaa siihen: täyskäynnistys ja tunnit kuluvat, polut pysyvät.
    k.laitteet["10.0.0.6"], k.dns[NIMI] = {**uusi, "nimi": "slzb-mrw10u"}, ["10.0.0.6"]
    for e in (k.zha, k.zw):
        k._yhdista(e)
    for _ in range(3):
        _kierros(r)
    assert _polut(k) == LUKITTU and k.home_id == KOTI_ID and len(k.lataukset) == 2


def test_vanha_firmware_ei_kerro_yhteyksia_ei_lukita(monkeypatch):
    from klevra import laitehaku

    for vastaus in (None, {}, {"uptime": 5}, {"socket_uptime": 0, "socket2_uptime": None}):
        k = Koti()
        r = _ro(k, monkeypatch)

        async def sensorit(_ip, v=vastaus):
            return v
        monkeypatch.setattr(laitehaku, "slzb_ha_sensors", sensorit)
        del r._soketit                                                       # aito luku
        assert {x["syy"] for x in asyncio.run(r.lukitse(pyydetty=True))} == {"lukitus_yhteys_ei_selvilla"} and _polut(k) == NIMELLA


@pytest.mark.parametrize("polku", ["socket://slzb-mr2.local:7638", "socket://10.0.0.5:7638"])
def test_koti_b_yksi_radio_pysyy_ennallaan(monkeypatch, polku):
    """Yhden SLZB:n koti saa version automaattisesti: päivitys, tunnit ja katkos eivät muuta polkua, ja IP:n vaihtuminen korjataan kuten ennen."""
    k = Koti(kaksi=False)
    k.dns, k.laitteet["10.0.0.5"]["nimi"] = {"slzb-mr2.local": ["10.0.0.5"]}, "slzb-mr2"
    k.zha.data = {"device": {"path": polku}}
    k.m = [k.zha, *k.sm]                                                     # vain Zigbee
    k._yhdista(k.zha)
    r = _paivitys(k, monkeypatch, vaara=False)
    _kierros(r)
    r._kunnossa = {"zha": -1e9}
    _kierros(r)
    assert k.zha.data["device"]["path"] == polku and k.lataukset == [] and k.ilmoitukset == []
    laite = k.laitteet.pop("10.0.0.5")                                       # sähkökatko
    k._yhdista(k.zha)
    _kierros(r)
    assert k.zha.data["device"]["path"] == polku
    k.laitteet["10.0.0.9"], k.dns["slzb-mr2.local"], k.sm[0].data["host"] = laite, ["10.0.0.9"], "10.0.0.9"
    k._yhdista(k.zha)
    _kierros(r)
    assert k.zha.state.value == "loaded" and k.zha.data["device"]["path"] == polku.replace("10.0.0.5", "10.0.0.9")


# ── HA sammuu kesken vaihdon ──
class Sammui(BaseException):
    """HA:n prosessi loppuu: mikään siivous ei ehdi ajaa."""


def _sammuta(k, monkeypatch, milloin):
    r = _ro(k, monkeypatch)
    alku = k.async_reload

    async def lataa(eid):
        if milloin == "ennen latausta":
            raise Sammui
        await alku(eid)
        raise Sammui
    k.async_reload = lataa
    with pytest.raises(Sammui):
        asyncio.run(r._lukitse(False))
    k.async_reload = alku
    levy = {n: dict(v) for n, v in Varasto.levy.items()}
    uusi = _ro(k, monkeypatch)                                               # uusi käynnistys samalta levyltä
    Varasto.levy = levy
    asyncio.run(uusi.lataa())
    k._yhdista(k.zw)
    return uusi


@pytest.mark.parametrize("milloin", ["ennen latausta", "latauksen jälkeen"])
def test_ha_sammuu_kesken_lukituksen_ja_jatkuu(monkeypatch, milloin):
    k = Koti()
    r = _sammuta(k, monkeypatch, milloin)
    assert r.kesken["zwave"] == {"vanha": NIMELLA[1], "uusi": LUKITTU[1], "mac": VANHA, "nimi": NIMI} and "zha" not in r.kesken
    asyncio.run(r.lukitse())
    assert _polut(k) == LUKITTU and r.kesken == {} and set(r.lukitut) == {"zha", "zwave"} and Varasto.levy["klevra.radioosoite"]["kesken"] == {}


def test_kesken_jaanyt_ja_nimi_vie_vaaraan_ei_palata_nimeen(monkeypatch):
    """Sähkökatko kesken vaihdon, ja uusi laite palaa samalla nimellä. Verkko käynnistyy hitaasti: silti pysytään oikeassa laitteessa."""
    k = Koti()
    r = _sammuta(k, monkeypatch, "latauksen jälkeen")
    k.dns[NIMI], k.laitteet["10.0.0.6"]["nimi"], k.zw.state.value = ["10.0.0.6"], "slzb-mrw10u", "setup_retry"
    asyncio.run(r.lukitse())
    assert k.polku(k.zw) == LUKITTU[1] and r.lukitut["zwave"]["mac"] == VANHA


def test_kesken_jaanyt_laite_poissa_odotetaan(monkeypatch):
    k = Koti()
    r = _sammuta(k, monkeypatch, "latauksen jälkeen")
    laite = k.laitteet.pop("10.0.0.5")
    k._yhdista(k.zw)
    asyncio.run(r.lukitse())
    assert k.polku(k.zw) == LUKITTU[1] and "zwave" in r.kesken and "zwave" not in r.lukitut
    k.laitteet["10.0.0.5"] = laite
    k.zw.state.value = "setup_in_progress"
    asyncio.run(r.lukitse())
    assert "zwave" in r.kesken                                               # latautuvaan ei kosketa
    k._yhdista(k.zw)
    asyncio.run(r.lukitse())
    assert r.lukitut["zwave"]["mac"] == VANHA


def test_kesken_jaanyt_ja_osoite_vaihtui_katkon_aikana(monkeypatch):
    """Pääkoodarin huomio 23.12.2026: lukitus jäi kuolleeseen IP:hen. Kahden minuutin vahti korjaa sen, ei vasta tunnin ajo."""
    k = Koti()
    r = _sammuta(k, monkeypatch, "latauksen jälkeen")
    k.laitteet["10.0.0.44"], k.dns[NIMI] = k.laitteet.pop("10.0.0.5"), ["10.0.0.44"]
    k.sm[0].data = {"host": "10.0.0.44"}
    k._yhdista(k.zw)
    assert k.zw.state.value == "setup_retry"
    k.laitteet["10.0.0.5"] = {"mac": "aabbcc000077", "nimi": "slzb-muu"}      # vanhan osoitteen sai toinen laite
    k.laitteet["10.0.0.44"]["mac"], oikea = UUSI, k.laitteet["10.0.0.44"]["mac"]
    r._korjattu = float("-inf")
    asyncio.run(r._vahdi())
    assert k.polku(k.zw) == LUKITTU[1] and "zwave" in r.kesken                # MAC ei täsmää: ei siirretä
    k.laitteet["10.0.0.44"]["mac"] = oikea
    asyncio.run(r._vahdi())
    assert k.polku(k.zw) == LUKITTU[1]                                       # enintään 10 min välein
    r._korjattu = float("-inf")
    asyncio.run(r._vahdi())
    assert k.polku(k.zw) == LUKITTU[1].replace("10.0.0.5", "10.0.0.44") and r.lukitut["zwave"]["mac"] == VANHA and r.kesken == {}

def test_epaonnistunut_palautus_yritetaan_uudelleen(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)
    k.rikki, vaihto = "zwave", r._paivita_zwave

    async def paivita(e, vanha, uusi):
        if uusi == NIMELLA[1] and k.rikki:
            raise RuntimeError("supervisor")
        await vaihto(e, vanha, uusi)
        k.home_id = TYHJA_ID if k.rikki else KOTI_ID
    r._paivita_zwave = paivita
    k.home_id = KOTI_ID
    rivit = asyncio.run(r.lukitse())
    assert rivit[0]["syy"] == "lukitus_peruttu" and rivit[0]["palautus"] == "RuntimeError" and r.kesken["zwave"]["peru"] is True
    assert k.polku(k.zw) == LUKITTU[1]
    k.rikki = None
    asyncio.run(r.lukitse())
    assert k.polku(k.zw) == NIMELLA[1] and r.kesken == {} and r.lukitus_ei == {"zwave": NIMELLA[1]}


def test_lopetus_peruu_kesken_olevan_lukituksen(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)

    async def aja():
        async def jumi(_eid):
            await asyncio.Event().wait()
        k.async_reload = jumi
        ajo = asyncio.ensure_future(r.lukitse())
        while not r.kesken:
            await asyncio.sleep(0)
        r.lopeta()
        valmiit, _kesken = await asyncio.wait({ajo}, timeout=2)
        assert valmiit and ajo.cancelled()
        return r._lukitus.cancelled()
    assert asyncio.run(aja()) is True and not r.lukitus_kesken()
    assert "zwave" in Varasto.levy["klevra.radioosoite"]["kesken"]


def _ajastin(monkeypatch, r):
    """Kaappaa `async_call_later`: [(viive, kutsu, peruttu)]."""
    ajat = []

    def myohemmin(_h, s, kutsu):
        rivi = [s, kutsu, False]
        ajat.append(rivi)
        return lambda: rivi.__setitem__(2, True)
    ev = types.ModuleType("homeassistant.helpers.event")
    ev.async_call_later, ev.async_track_time_interval = myohemmin, lambda *_a: (lambda: None)
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.event", ev)
    r.kaynnista()
    return ajat


def test_uusinta_5_min_valein_kunnes_molemmat_lukittu(monkeypatch):
    """Hitaasti valmistuva verkko ei odota tuntia (Nikon koti 23.12.2026)."""
    k = Koti()
    r = _ro(k, monkeypatch)
    ajat = _ajastin(monkeypatch, r)
    assert [a[0] for a in ajat] == [600]
    r._kunnossa = {}                                                         # 10 min kohdalla verkko ei ole ollut 5 min kunnossa
    asyncio.run(ajat[0][1]())
    assert _polut(k) == NIMELLA and [a[0] for a in ajat] == [600, 300]
    r._kunnossa = {"zwave": -1e9}                                            # Z-Wave valmis, Zigbee ei vielä
    asyncio.run(ajat[1][1]())
    assert _polut(k) == (NIMELLA[0], LUKITTU[1]) and len(ajat) == 3
    r._kunnossa = {"zwave": -1e9, "zha": -1e9}
    asyncio.run(ajat[2][1]())
    assert _polut(k) == LUKITTU and len(ajat) == 3                           # valmis: ei uusintaa


def test_uusinta_loppuu_tunnin_kohdalla_ja_jatkuu_virheen_yli(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)
    ajat = _ajastin(monkeypatch, r)

    async def kaatuu():
        raise OSError("verkko")
    r.syotteet = kaatuu
    i = 0
    while i < len(ajat):
        asyncio.run(ajat[i][1]())
        i += 1
    assert sum(a[0] for a in ajat) == 3600 and len(ajat) == 11


def test_pysyva_este_ei_uusi(monkeypatch):
    k = Koti(kaksi=False)                                                    # yksi SLZB: nimi ei voi johtaa väärään
    r = _ro(k, monkeypatch)
    ajat = _ajastin(monkeypatch, r)
    asyncio.run(ajat[0][1]())
    assert _polut(k) == NIMELLA and len(ajat) == 1
    k = Koti()                                                               # peruttu vaihto: verkkoihin ei kosketa tiheästi
    k.rikki = "zwave"
    r = _ro(k, monkeypatch)
    ajat = _ajastin(monkeypatch, r)
    alku = k._yhdista

    def yhdista(e):
        alku(e)
        if e is k.zw and k.polku(e) == NIMELLA[1]:
            k.home_id = KOTI_ID
    k._yhdista = yhdista
    yhdista(k.zw)
    asyncio.run(ajat[0][1]())
    assert r.lukitus_ei == {"zwave": NIMELLA[1]} and _polut(k) == NIMELLA and len(ajat) == 1


def test_lopetus_peruu_uusinnan(monkeypatch):
    k = Koti()
    r = _ro(k, monkeypatch)
    ajat = _ajastin(monkeypatch, r)
    r._kunnossa = {}
    asyncio.run(ajat[0][1]())
    r.lopeta()
    assert ajat[1][2] is True
    asyncio.run(ajat[1][1]())                                                # jo alkanut ajo ei ajasta uutta lopetuksen jälkeen
    assert len(ajat) == 2
