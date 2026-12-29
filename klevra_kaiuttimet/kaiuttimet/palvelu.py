"""Kaiuttimien hallinta: liittää BlueZin, äänen, soittimet ja kuulutukset yhteen."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import statistics
import time
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import VERSIO, kuulutusaanet, radio, sointi, tarkistus
from .aani import AaniVirhe, Ohjaus, Virta
from .bluez import OSOITE, Bluetooth
from .kunto import VAHINTAAN_S, Laatu, Mittari, Suoritin, havainnot, lisatiedot, neuvo, teksti, wifi_kaytossa
from .kuulutus import LAJIT, LIUKU_ALAS_S, MERKIT, PALO_PITO_S, PITO_MIN_S, YOLLA, Kuulutus, Kuuluttaja, hiljaisuus, oletustaso
from .loki import harvaan, kunnossa
from .pito import SELITE, Akkuvahti, Pito, heikko, kuuluu_kaiuttimeen
from .soitin import VALMISTAJA, Soitin, uusi_tunniste
from .toisto import Toistin
from .varasto import KaiutinTieto, Varasto
from .virheet import Virhe

_LOKI = logging.getLogger(__name__)
PUHELU = re.compile(r"headset|handsfree|hfp|hsp", re.I)      # nielun nimi, kun kaiutin on puheluprofiilissa

YRITYSVALIT = (5, 10, 20, 40, 80, 160, 300)     # sekuntia; viimeinen toistuu
TIHEAT_YRITYKSET = 3                             # näin monta kertaa puuttuvaa kutsutaan tavalliseen tahtiin myös musiikin aikana
SOITON_AIKANA_S = 300                           # toisen kaiuttimen soidessa puuttuvaa kutsutaan enintään näin usein: kutsu vie radion sekunneiksi
AANI_ODOTUS_S = 20
SIIRTOHAKU_S = 90                               # siirron haku: käyttäjä painaa Bluetooth-painiketta vasta haun alettua
KATKO_S = 10                                    # näin kauan vanhan yhteyden katkeamista odotetaan ennen siirron hakua
PARITUSOHJE = "Pidä nyt kaiuttimen Bluetooth-painiketta pohjassa, kunnes valo vilkkuu. Jos valo jo vilkkuu, odota hetki."
LUKU_RAJA_S = 1                                 # valmiin kuulutuksen luku levyltä: hälytysääni ei odota tätä pidempään
KAIKKI = "kaikki"                               # kokeilun kohde
SOITTOVIRHEET = ("musiikki_ei_soi", "aani_patkii")      # voivat olla totta, vaikka kaiutin on yhdistetty; muut virheet eivät
KUORMATAUKO_S = 600                             # näin kauan yhteinen pitoääni väistää pätkinyttä musiikkia
ALKU_ODOTUS_S = 2.5                             # näin kauan kuulutuksen vastaus odottaa, että ääni alkaa. Tavallinen kuulutus lisäksi musiikin liu'un ajan
VAPAUTUS_KATTO_S = 1.5                          # sen jälkeen vastaus odottaa enintään tämän, että Music Assistant on saanut kaiuttimen (tason palautus enintään 1 s)
AVAUSVALIT = (1, 2, 5, 10, 30)                  # Bluetooth-palvelun uudelleenavaus
SIGNAALI_VALI_S = 5
SIGNAALI_TAUKO_S = 300                          # näin kauan ei kysytä uudelleen, kun sovitin tai lupa ei anna lukea signaalia
HERATYS_KATTO_S = 1.0                           # kuulutus odottaa testissä lepuutettua kaiutinta enintään tämän
TEHTAVA_SAILYY_S = 600
SUOSITUS = {"uart": 1, "usb": 3}                # samanaikaisia kaiuttimia sovitinta kohden, lähteet docs/RAJAT.md
EI_KUULU = {"ei_tavoitettavissa": "Ei tavoitettavissa, hälytys ei kuulu tästä kaiuttimesta.",
            "katkaistu": "Katkaistu, hälytys ei kuulu tästä kaiuttimesta.",
            "aani_ei_valmis": "Ääni ei ole valmis, hälytys ei kuulu tästä kaiuttimesta."}


@dataclass
class Asetukset:
    data: Path = Path("/data")
    ma_osoite: str = "ws://172.30.32.1:8927/sendspin"
    avain: str = ""
    isanta: str = "172.30.32.1"
    portti: int = 8747
    ingress: tuple = ("172.30.32.2",)
    sisaverkko: str = "172.30.32.0/23"
    omat: tuple = ("172.30.32.1",)              # Music Assistant isännän verkossa
    sys: Path = Path("/sys/class/bluetooth")


@dataclass
class Tehtava:
    laji: str
    vaihe: str
    selite: str
    id: str = field(default_factory=lambda: "t_" + secrets.token_hex(4))
    tila: str = "kaynnissa"
    jaljella_s: int | None = None
    tulos: dict | None = None
    virhe: dict | None = None
    valmis_klo: float = 0
    ajo: asyncio.Task | None = field(default=None, repr=False)

    def json(self):
        return {k: getattr(self, k) for k in ("id", "laji", "tila", "vaihe", "selite", "jaljella_s", "tulos", "virhe")}


class Kaiutin:
    def __init__(self, tieto, palvelu):
        self.tieto, self.p = tieto, palvelu
        self.nielu = None
        self.yhdistaa = False
        self.siirtyy = False            # siirto toiselle sovittimelle on kesken: katko on tahallinen
        self.virhe = None
        self.kerta = 0
        self.yritetty = None            # monotoninen aika edellisestä omasta yrityksestä
        self.nielutieto = {}
        self.mittari = Mittari()        # säilyy, vaikka yhteys Music Assistantiin alkaisi alusta
        self.seuraava = None            # monotoninen aika seuraavaan yritykseen
        self.lukko = asyncio.Lock()
        self.vaimennus = 1.0
        self.tasoversio = 0             # kasvaa, kun me itse muutamme tasoa
        self.luettu = None
        self.palautus_kesken = False    # käyttäjän taso ei ole vielä palautunut: kaiuttimesta luettu taso on meidän omamme
        self.signaalit = deque(maxlen=12)   # (dB hyvästä alueesta, linkin laatu) viimeisen minuutin ajalta
        self.laatu = Laatu()
        self.testimittarit = ()             # «Tarkista ääni» mittaa omiin mittareihinsa
        self.heratys = (0, 0.0)         # lepäämään jääneen kaiuttimen herätykset, seuraava yritys
        self.a2dp = (0, 0.0)            # ääniprofiilin vaihdon yritykset, seuraava yritys
        a = palvelu.asetukset
        self.sointi = sointi.Sointi(self._sointieste)
        self.rajattu_asti = 0.0         # näin kauan kerrotaan, että viimeisin säätö rajautui
        self.soitin = Soitin(tieto, a.ma_osoite, a.data, self._uusi_toistin,
                             self._maalta, a.isanta, a.omat)
        self.pito = Pito(tieto.tunnus, palvelu.virta)
        self.akkuvahti = Akkuvahti(palvelu.varasto.pida_laturissa)
        self.kuorma_asti = 0.0          # yhteinen pitoääni väistää saman sovittimen pätkivää musiikkia
        self.kuuluttaja = Kuuluttaja(tieto.tunnus, lambda: self.nielu, self._aseta, self.palauta_taso, self._musiikki, palvelu.virta)

    def _uusi_toistin(self, nyt, aika):
        t = Toistin(self.tieto.tunnus, nyt, aika, self.p.virta, self.mittari, self.sointi, lambda: self.laatu.viite)
        t.vaimennus = self.vaimennus    # kesken palohälytyksen yhdistyvä soitin aloittaa hiljaa
        return t

    # ── Tila ──

    @property
    def bluetooth(self):
        return bool(self.p.bt.laite(self.tieto.osoite, self.tieto.sovitin_osoite)[1].get("Connected"))

    @property
    def tila(self):
        if self.bluetooth and self.nielu:
            return "yhdistetty"
        if self.tieto.katkaistu:
            return "katkaistu"
        return "yhdistaa" if self.yhdistaa or self.bluetooth else "ei_tavoitettavissa"

    def halytys(self):
        t = self.tila
        syy = None if t == "yhdistetty" else "katkaistu" if t == "katkaistu" else "aani_ei_valmis" if self.bluetooth else "ei_tavoitettavissa"
        return {"kuuluu": syy is None, "syy": syy, "selite": EI_KUULU[syy] if syy else "Hälytys kuuluu tästä kaiuttimesta."}

    def aseta_virhe(self, v):
        self.virhe = {**v.json(), "aika": int(time.time())}

    def json(self):
        t, k = self.tieto, self.p.bt
        polku, d = k.laite(t.osoite, t.sovitin_osoite)
        tila = self.tila
        odottaa = tila == "ei_tavoitettavissa" and self.seuraava is not None
        harvennus = self.p._harvennus_s(self) if odottaa else 0
        return {
            "tunnus": t.tunnus, "nimi": t.nimi, "huone": t.huone, "osoite": t.osoite, "osoite_lyhyt": t.osoite[-5:], "malli": t.malli,
            "sovitin": polku.split("/")[-2] if polku else None, "sovitin_nimi": self.p.sovitin_nimi(polku.split("/")[-2]) if polku else None, "tila": tila,
            "tila_selite": {"yhdistetty": "Yhdistetty", "yhdistaa": "Yhdistetään…", "katkaistu": "Katkaistu",
                            "ei_tavoitettavissa": "Ei tavoitettavissa"}[tila],
            "pida_hereilla": t.pida_hereilla, "hereilla": self.hereilla(), "sointi": self.sointi_json(),
            "soi": self.soitin.soi, "voimakkuus": t.voimakkuus, "mykistetty": t.mykistetty, "viive_ms": t.viive_ms,
            "akku": k.akku(t.osoite) if d.get("Connected") else None,
            "soitin": {"yhdistetty": self.soitin.yhdistetty, "tunnus": self.soitin.tunnus, "valmistaja": VALMISTAJA, "malli": self.soitin.malli},
            "aani": self.soitin.toistin.mittaus() if self.soitin.toistin else None,
            "halytys": self.halytys(), "virhe": self.virhe,
            "uusi_yritys_s": max(0, round(max(harvennus, self.seuraava - time.monotonic()))) if odottaa else None,
            "odottaa_musiikkia": harvennus > 0, "yhteys": self.yhteys(),
            "bluetooth": self.mitattu() if tila == "yhdistetty" else None,
        }

    def signaali(self):
        """(dB, laatu): viimeisen minuutin mediaani, koska yksittäinen lukema heiluu. (None, None) = ei tiedossa."""
        def m(i):
            return round(statistics.median(a)) if (a := [x[i] for x in self.signaalit if x[i] is not None]) else None
        return m(0), m(1)

    def yhteys(self):
        """Yhteyden laatu Klevralle: hyvä, heikko tai huono, ja neuvo. None = ei yhteydessä."""
        if self.tila != "yhdistetty":
            return None
        db, laatu = self.signaali()
        katkoja, soitto = self.mittari.viime("radio")
        return {**radio.yhteys(radio.tulkittava(db, self.vayla()), katkoja, soitto, self.p.yhdistetty_maara(self.tieto.sovitin_osoite), self.laatu.alhaalla_min()), "signaali_db": db, "linkin_laatu": laatu, "katkoja_min": katkoja}

    def mitattu(self):
        """Radion ja profiilin luvut koneluettavina, myös silloin, kun musiikki ei soi. None = ei tiedossa."""
        siirto, n, sov = self.p.bt.siirto(self.tieto.osoite), self.nielutieto, self.tieto.sovitin_osoite
        db, laatu = self.signaali()
        return {"profiili": n.get("profiili"), "puhelutila": bool(self.nielu and PUHELU.search(self.nielu)), "koodekki": n.get("koodekki") or siirto.get("koodekki"),
                "bitpool": siirto.get("bitpool"), "bitpool_alaraja": siirto.get("bitpool_alaraja"), **self.laatu.tila(), "signaali_db": db, "linkin_laatu": laatu,
                "yhdistetty": self.p.yhdistetty_maara(sov), "lahetys_kbit": self.p.lahetys.get(sov)}

    def kunto(self):
        """Äänen kunto selkokielellä ja kopioitavana tekstinä, ilman osoitteita ja nimiä."""
        p, n, t = self.p, self.nielutieto, self.soitin.toistin
        sov = self.tieto.sovitin_osoite
        s = next((x for x in p.sovittimet() if x["osoite"] == sov), {})
        m, mitattu = self.mittari.yhteenveto(), t.mittaus() if t else {}
        y = {"taajuus": t.muoto[0] if t and t.muoto else None, "nielun_taajuus": p.bt.siirto(self.tieto.osoite).get("taajuus") or n.get("taajuus"), **self.mitattu(),
             "vayla": s.get("vayla"), "vapaa_sovitin": self._vapaa_sovitin(),
             "yhdistetty": s.get("yhdistetty", 0), "wifi": wifi_kaytossa(), "voimakkuus": self.tieto.voimakkuus,
             "viiveen_vaihtelu_ms": mitattu.get("viiveen_vaihtelu_ms"), "nopeus_ppm": mitattu.get("nopeus_ppm"), "naapuri_pros": p.naapurin_hairiot(self)}
        h, ohje = havainnot(m, y), neuvo(m, y)
        nyt, ennen = {**self.mittari.mittaus(), "sovitin": self.sovittimen_nimi(), "syy": self.mittari.syy}, self.mittari.edellinen
        # Neuvo on myös havainnoissa, jotta vanha sovellus näyttää sen. Uusi jättää saman rivin pois havainnoista.
        rivit = h[:1] + ([("od", ohje)] if ohje else []) + h[1:]
        return {"havainnot": [{"taso": a, "teksti": b} for a, b in rivit], "neuvo": ohje, "lisatiedot": [{"otsikko": a, "teksti": b} for a, b in lisatiedot(m, y)],
                "mittaus": nyt, "edellinen": ennen, "luvut": {**m, **y, "vuorokausi": self.mittari.vuorokausi()},
                "teksti": teksti(VERSIO, m, y, h, ohje, nyt, ennen)}

    def _vapaa_sovitin(self):
        """Toinen sovitin, jolla on tilaa suosituksen mukaan, tai None. Ei ehdoteta paikkaa, jossa edellinen mittaus oli nykyistä huonompi."""
        nyt, ennen = self.mittari.mittaus(), self.mittari.edellinen
        for s in self.p.sovittimet():
            if s["paalla"] and s["osoite"] != self.tieto.sovitin_osoite and s["lisatty"] < s["suositus"]:
                if not (ennen and ennen["sovitin"] == s["nimike"] and ennen["hairio_pros"] >= (nyt["hairio_pros"] or 0)):
                    return s["nimike"]
        return None

    def _sovitintunnus(self):
        return next((x["tunnus"] for x in self.p.bt.sovittimet() if x["osoite"] == self.tieto.sovitin_osoite), None)

    def vayla(self):
        s = self._sovitintunnus()
        return self.p.vayla(s) if s else None

    def sovittimen_nimi(self):
        """«USB-sovitin» tai «Laitteen oma Bluetooth», ei osoitetta. None = sovitin ei ole nyt paikalla."""
        s = self._sovitintunnus()
        return self.p.sovitin_nimi(s) if s else None

    def aloita_mittaus_alusta(self, syy, sovitin):
        """🔴 Vain mittarin luvut. Soitin, nielu, pitoääni ja kuuluttaja jäävät rauhaan: musiikki ja hälytys eivät katkea."""
        self.mittari.aloita_alusta(syy, sovitin)
        self.laatu.aloita_alusta()

    # ── Sointi ──

    def _sointieste(self):
        """🔴 Miksi musiikkivirta soi nyt ilman sointia: se voi olla hälytyksen varatie. Kutsutaan äänisäikeestä, vain lukua."""
        if self.p.palo_asti or self.p.vesi_asti or self.kuuluttaja.palo or self.kuuluttaja.vesi:
            return "halytys"
        if self.kuuluttaja.vapaana or self.kuuluttaja.virhe is not None:      # kuulutukset tulevat nyt Music Assistantin kautta
            return "kuulutus"
        return None if self.p.integraatio_tavoittaa() else "yhteys"

    def _sointiarvot(self):
        """Tallennetut arvot, tai tasainen, jos tiedostossa on jotain muuta. 🔴 Sama arvo soi ja näytetään."""
        a = tuple(getattr(self.tieto, n) for n in sointi.KENTAT)
        return sointi.rajaa(a) if all(type(x) is int and abs(x) <= sointi.RAJA_DB for x in a) else (0, 0, 0)

    async def lataa_sointi(self):
        a = self._sointiarvot()
        self.sointi.aseta(a, await asyncio.to_thread(sointi.Sointi.valmistele, a) if any(a) else None)

    def sointi_json(self):
        """None = tämä laite ei tue sointia."""
        if not sointi.tuettu():
            return None
        t = self.sointi.tila
        rajattu = t in ("paalla", "pois") and time.monotonic() < self.rajattu_asti
        return {**dict(zip(sointi.KENTAT, self._sointiarvot())), "valinta": self.tieto.sointi_valinta or None, "tila": t, "selite": sointi.RAJATTU if rajattu else sointi.SELITE[t],
                "raja": sointi.RAJA_DB}

    # ── Pitoääni ──

    @property
    def pidetaan(self):
        """Kodin yhteinen «Pidä kaiuttimet päällä laturissa» tai tämän kaiuttimen oma asetus."""
        return self.tieto.pida_hereilla or self.p.varasto.pida_laturissa

    def _vaistaa(self):
        """Yhteinen valinta kuormittaa kaikkia sovittimia. 🔴 Soiva musiikki on tärkeämpi: hiljaisten kaiuttimien pitoääni väistää, jos se pätkii."""
        if self.tieto.pida_hereilla or not self.p.varasto.pida_laturissa or self.soitin.soi:
            return False
        nyt = time.monotonic()
        for k in self.p.kaiuttimet.values():
            t = k.soitin.toistin
            if k is not self and k.tieto.sovitin_osoite == self.tieto.sovitin_osoite and k.soitin.soi and t is not None and t.patkii():
                self.kuorma_asti = nyt + KUORMATAUKO_S
                break
        return nyt < self.kuorma_asti

    def pida(self, voimakkuus=None):
        """Pitoääni päälle tai pois nykytilan mukaan. Kutsutaan sekunnin välein ja aina ennen tason muutosta."""
        t = self.tieto
        # 🔴 Ei puhelutilassa: pitoääni pitäisi puhelukanavan auki juuri, kun kaiutinta vaihdetaan musiikkitilaan.
        soi = self.pidetaan and not t.katkaistu and self.nielu and not PUHELU.search(self.nielu) and self.vaimennus >= 1 and not self.kuuluttaja.varattu and not self.p._hakee()
        soi = soi and not self.akkuvahti.tauko and not self._vaistaa()
        self.pito.aseta(self.nielu if soi else None, t.voimakkuus if voimakkuus is None else voimakkuus)

    def hereilla(self):
        t, syy = self.tieto, None
        if not self.pidetaan:
            tila = "pois"
        elif not self.nielu or t.katkaistu:
            tila = "odottaa"
        elif self.kuuluttaja.varattu:
            tila = "tauko"
        elif self.p._hakee():
            tila, syy = "tauko", "radio"
        elif self._vaistaa():
            tila, syy = "tauko", "kuorma"
        elif self.akkuvahti.tauko:
            tila, syy = "tauko", "akku"
        elif t.mykistetty:
            tila = "mykistetty"
        elif not self.pito.soi:
            tila = "odottaa"
        else:
            tila = "paalla" if kuuluu_kaiuttimeen(t.voimakkuus) else "hiljaa"
            syy = "heikko" if tila == "paalla" and heikko(t.voimakkuus) else None
        return {"tila": tila, "selite": SELITE[syy or tila], "huomautus": self.p.pitokuorma(self), "varoitus": self.akkuvahti.varoitus() if self.pidetaan and self.bluetooth else None,
                "laturissa": self.akkuvahti.laturissa if self.bluetooth else None, "kodin_valinta": self.p.varasto.pida_laturissa}

    # ── Voimakkuus ──

    def _musiikki(self, kerroin, taso=None, liuku_s=0.0):
        """Musiikin taso kuulutuksen aikana. Kuulutus nostaa koko kaiuttimen voimakkuuden, joten musiikkia lasketaan saman
        verran (PulseAudion voimakkuus on kuutiollinen), ja mykistetyn kaiuttimen musiikki pysyy mykkänä.

        → True, kun musiikki soi ja liukuu, joten kuulutus odottaa liu'un ajan."""
        if taso is not None:
            kerroin = 0.0 if self.tieto.mykistetty else kerroin * min(1.0, self.tieto.voimakkuus / taso) ** 3
        self.vaimennus = kerroin
        t = self.soitin.toistin
        liukuu = bool(t and liuku_s and kerroin and self.soitin.soi and not self.tieto.mykistetty)
        if t:
            t.liu_uta(kerroin, liuku_s) if liukuu else t.aseta_vaimennus(kerroin)
        self.pida()                     # kuulutus nostaa voimakkuuden: pitoääni pois sitä ennen
        return liukuu

    async def _aseta(self, voimakkuus, mykistetty):
        if not self.nielu:
            raise AaniVirhe("kaiutin ei ole yhteydessä")
        self.tasoversio += 1
        self.pida(voimakkuus)
        await self.p.ohjaus.aseta(self.nielu, voimakkuus, mykistetty)

    async def palauta_taso(self):
        if self.nielu:
            uudelleen, self.palautus_kesken = self.palautus_kesken, True
            await self._aseta(self.tieto.voimakkuus, self.tieto.mykistetty)
            self.palautus_kesken = False
            if self.kuuluttaja.tasolla or uudelleen and not self.kuuluttaja.varattu:     # palon taso oli pidetty ylhäällä tai palautus epäonnistui: musiikin vaimennus pois vasta tason jälkeen
                self.kuuluttaja.tasolla = False
                self._musiikki(1.0)

    def _maalta(self, laji, arvo):
        """Music Assistantin muutos. Nimi, voimakkuus ja viive kulkevat molempiin suuntiin."""
        if laji == "nimi":
            arvo = " ".join(str(arvo).split())[:40]
            if not arvo:
                return
        muuttui = getattr(self.tieto, laji) != arvo
        setattr(self.tieto, laji, arvo)
        if laji == "voimakkuus":
            self.kuuluttaja.ma_pyysi()        # myös sama taso uudelleen on merkki varatiestä
        if not muuttui:
            return
        self.p.tausta(self._otettu(laji))

    async def _otettu(self, laji):
        self.p.tallenna_pian()
        if laji in ("voimakkuus", "mykistetty"):
            if not self.kuuluttaja.varattu:
                try:
                    await self.palauta_taso()
                except AaniVirhe as e:
                    _LOKI.info("Voimakkuutta ei voitu asettaa (%s): %s", self.tieto.tunnus, e)
            await self.soitin.ilmoita()


class Palvelu:
    def __init__(self, asetukset, bluetooth=None, ohjaus=None, virta=Virta):
        self.asetukset = asetukset
        self.varasto = Varasto(asetukset.data)
        self.bt = bluetooth or Bluetooth()
        self.bt.muutos = self._bt_muutos
        self.ohjaus = ohjaus or Ohjaus()
        self.virta = virta
        self.kaiuttimet: dict[str, Kaiutin] = {}
        self.tehtavat: dict[str, Tehtava] = {}
        self._loytosovitin = {}              # viimeisen haun kaiuttimet: osoite → sovittimen osoite. Liitos käyttää samaa
        self._musiikkiavaus = None           # musiikkikanavan avaus taustalla
        self.radio = asyncio.Lock()        # yksi haku, paritus tai yhdistäminen kerrallaan
        self.vedet = {}                    # vesikuulutuksen pyyntö → aika, johon asti se saa toistua, vaikka Home Assistant katoaisi
        self.palot = {}                    # hälytyksen tunnus (tai "") → monotoninen aika, johon asti se pidetään
        self._suoritin = Suoritin()
        self._avaus = (0, 0.0)             # epäonnistuneet avaukset, seuraava yritys
        self._palokuulutus = None
        self._palotieto = {}               # hälytyksen tunnus → (avain, huoneet): puhe tulee samasta hälytyksestä ilman niitä
        self._paloaani = {}                # hälytyksen tunnus → (avain, äänet, voimakkuus): sen oma ääni, kun toinen hälytys kuitataan
        self._luupit = {}                  # "palo" ja "vesi" → (avain, toistuva kuulutus), kunnes hälytys päättyy
        self._taustat = set()
        self._heraa = asyncio.Event()
        self._tallennus = None
        self.testit = []                   # «Tarkista ääni» -testin toistimet
        self.lepaavat = set()              # testin ajaksi lepuutetut kaiuttimet: ne on aina herätettävä
        self.lue_radio = radio.lue
        self._integraatio = None           # milloin Klevran integraatio viimeksi kävi; None = ei vielä
        self.lahetys = {}                  # sovittimen osoite → kbit/s sovittimelle
        self._laskuri = {}                 # sovittimen osoite → (hetki, tavuja)
        self._signaali = (0.0, None)       # seuraava luku, käynnissä oleva tehtävä

    @property
    def palo_asti(self):
        return max(self.palot.values(), default=0.0)

    @property
    def vesi_asti(self):
        return max(self.vedet.values(), default=0.0)

    def tallenna_pian(self):
        """Liukusäädin lähettää kymmeniä muutoksia: kirjoita muistikortille kerran, kun ne ovat tauonneet."""
        if self._tallennus:
            self._tallennus.cancel()
        self._tallennus = asyncio.get_running_loop().call_later(2, self._tallenna_nyt)

    def _tallenna_nyt(self):
        if self._tallennus:
            self._tallennus.cancel()
            self._tallennus = None
            self.varasto.tallenna()

    def tausta(self, kutsu):
        t = asyncio.get_running_loop().create_task(kutsu)
        self._taustat.add(t)

        def valmis(x):
            self._taustat.discard(x)
            if not x.cancelled() and x.exception():
                _LOKI.error("Taustatehtävä kaatui", exc_info=x.exception())
        t.add_done_callback(valmis)
        return t

    # ── Yhteys integraatioon ──

    def integraatio_kavi(self):
        """Klevran integraatio otti yhteyttä oikealla avaimella."""
        self._integraatio = time.monotonic()

    def integraatio_tavoittaa(self):
        return self._integraatio is not None and time.monotonic() - self._integraatio < sointi.YHTEYS_S

    async def _lataa_soinnit(self):
        for k in list(self.kaiuttimet.values()):
            try:
                await k.lataa_sointi()
            except Exception as e:  # noqa: BLE001 — kaiutin soi silloin tasaisena
                _LOKI.error("Kaiuttimen %s sointia ei saatu käyttöön: %s", k.tieto.tunnus, type(e).__name__)

    # ── Elinkaari ──

    async def kaynnista(self):
        self.varasto.lataa()
        for tieto in self.varasto.kaiuttimet.values():
            self.kaiuttimet[tieto.tunnus] = Kaiutin(tieto, self)
        await self._avaa_bluetooth()
        self.tausta(self._lataa_soinnit())          # taustalla: hälytys ei odota
        self.tausta(self._valvo())

    async def _avaa_bluetooth(self):
        try:
            await self.bt.avaa()
            if self.bt.auki:
                kunnossa("bluetooth")
                self._avaus = (0, 0.0)
                await self._siivoa_siirrot()
                return
            syy = "BlueZ ei kerro yhtään laitetta"
        except Exception as e:  # noqa: BLE001 — sivu toimii ja kertoo syyn, vaikka Bluetooth puuttuu
            syy = e
        harvaan(_LOKI, logging.WARNING, "bluetooth", "Bluetooth ei ole käytettävissä: %s", syy)
        n = self._avaus[0]
        self._avaus = (n + 1, time.monotonic() + AVAUSVALIT[min(n, len(AVAUSVALIT) - 1)])

    async def sulje(self):
        for t in list(self._taustat):
            t.cancel()
        await asyncio.gather(*self._taustat, return_exceptions=True)
        await self.herata()
        self._tallenna_nyt()
        for k in self.kaiuttimet.values():
            k.kuuluttaja.palo = False          # taso palautuu ennen sammumista
            await k.kuuluttaja.pysayta()
            await k.soitin.pysayta()
            k.pito.aseta(None, 0)              # viimeisenä: kuulutuksen tai soittimen tason muutos käynnistäisi sen uudelleen
        await self.bt.sulje()
        await self.ohjaus.sulje()

    async def _valvo(self):
        """Sekunnin välein: ääni valmiiksi, uudelleenyhteydet, kaiuttimen omat voimakkuusnapit ja palovaiheen aikaraja."""
        while True:
            try:
                # 🔴 Aikarajat ensin: alempana tullut virhe ei saa jättää hälytystä soimaan.
                if self.vesi_asti and time.monotonic() > self.vesi_asti:
                    self.vesi_ohi()
                for tunnus in [t for t, asti in self.palot.items() if time.monotonic() > asti]:
                    await self.palo_ohi(tunnus)
                if not self.bt.auki and time.monotonic() >= self._avaus[1]:
                    await self.bt.sulje()
                    await self._avaa_bluetooth()
                await self._tahdista()
                self._mittaa()
                self._lue_signaalit()
                if self.lepaavat and not self._testaa():
                    await self.herata()
                kunnossa("aani")
                self._siivoa()
            except AaniVirhe as e:
                harvaan(_LOKI, logging.WARNING, "aani", "Home Assistantin ääni ei vastaa: %s", e)      # koskee kaikkia: nielujen luku epäonnistui
                for k in self.kaiuttimet.values():
                    await self._irrota(k)
                await asyncio.sleep(3)
            except Exception:  # noqa: BLE001 — valvonta ei saa kuolla yhteen virheeseen
                harvaan(_LOKI, logging.ERROR, "valvonta", "Valvontakierros epäonnistui", exc_info=True)
                await asyncio.sleep(3)
            self._heraa.clear()
            try:
                await asyncio.wait_for(self._heraa.wait(), 1.0)
            except TimeoutError:
                pass

    def _hakee(self):
        """Käyttäjän haku, liittäminen, siirto tai testi on kesken: se tarvitsee radion. Taustan uudelleenyhteys ei ole mukana, koska poissa oleva
        kaiutin katkaisisi muuten muiden pitoäänen muutaman minuutin välein."""
        return self._kay("haku", "liita", "siirra", "tarkistus")

    def _kay(self, *lajit):
        return any(t.tila == "kaynnissa" and t.laji in lajit for t in self.tehtavat.values())

    def _testaa(self):
        return self._kay("tarkistus")

    def _soi_muualla(self, k):
        """Soiko musiikki toisesta kaiuttimesta, joka käyttää samaa radiota."""
        return any(x is not k and x.tieto.sovitin_osoite == k.tieto.sovitin_osoite and x.soitin.toistin is not None and x.soitin.toistin.kaynnissa
                   for x in self.kaiuttimet.values())

    def naapurin_hairiot(self, k):
        """Saman sovittimen eniten takkuavan toisen kaiuttimen häiriöt prosentteina sen omasta soittoajasta. None = ei ole tai ei mitattu."""
        t = [x.mittari.mittaus() for x in self.kaiuttimet.values() if x is not k and x.bluetooth and x.tieto.sovitin_osoite == k.tieto.sovitin_osoite]
        return max((x["hairio_pros"] for x in t if x["soitto_s"] >= VAHINTAAN_S), default=None)

    def _mittaa(self):
        suoritin, oma = self._suoritin.lue(), self._kay("haku", "liita", "siirra")
        for k in self.kaiuttimet.values():
            sov = k.tieto.sovitin_osoite
            k.mittari.tilanne(suoritin, haku=oma, haku_muu=not oma and self.bt.haku_kay(sov), muita=self._soi_muualla(k),
                              yhdistys=any(x is not k and x.yhdistaa and x.tieto.sovitin_osoite == sov for x in self.kaiuttimet.values()))

    # ── Signaali ──

    def yhdistetty_maara(self, sovitin_osoite):
        return sum(1 for k in self.kaiuttimet.values() if k.tieto.sovitin_osoite == sovitin_osoite and k.bluetooth)

    def _lue_signaalit(self):
        """Signaalit taustalla: valvontakierros ei odota radiota. Vain lukua, eikä onnistuminen vaikuta mihinkään muuhun."""
        aika, ajo = self._signaali
        if time.monotonic() < aika or (ajo and not ajo.done()):
            return
        ryhmat = {}
        for k in self.kaiuttimet.values():
            if k.bluetooth:
                ryhmat.setdefault(k.tieto.sovitin_osoite, []).append(k)
            else:
                k.signaalit.clear()
        if ryhmat:
            self._signaali = (time.monotonic() + SIGNAALI_VALI_S, self.tausta(self._signaalikierros(ryhmat)))

    async def _signaalikierros(self, ryhmat):
        tunnukset = {s["osoite"]: s["tunnus"] for s in self.bt.sovittimet()}
        for sov, ks in ryhmat.items():
            if sov not in tunnukset:
                continue
            try:
                v = await asyncio.to_thread(self.lue_radio, tunnukset[sov], [k.tieto.osoite for k in ks])
            except (OSError, ValueError) as e:
                harvaan(_LOKI, logging.INFO, "signaali", "Bluetooth-signaalia ei voi lukea: %s", e)
                self._signaali = (time.monotonic() + SIGNAALI_TAUKO_S, None)
                self.lahetys.pop(sov, None)
                for k in ks:
                    k.signaalit.clear()
                continue
            for k in ks:
                if (s := v["signaalit"].get(k.tieto.osoite)) is not None:
                    k.signaalit.append(s)
            ennen = self._laskuri.get(sov)
            self._laskuri[sov] = (v["aika"], v["lahetetty"])
            if ennen and v["aika"] > ennen[0]:
                self.lahetys[sov] = round(((v["lahetetty"] - ennen[1]) & 0xFFFFFFFF) * 8 / 1000 / (v["aika"] - ennen[0]))

    async def _tahdista(self):
        if not self.kaiuttimet:
            return
        versiot = {t: k.tasoversio for t, k in self.kaiuttimet.items()}
        nielut = await self.ohjaus.nielut([k.tieto.osoite for k in self.kaiuttimet.values()])

        async def yksi(t, k):
            try:
                await self._tahdista_yksi(k, nielut.get(k.tieto.osoite) if k.bluetooth else None, versiot.get(t))
                if k.nielu:
                    kunnossa(t)
            except AaniVirhe as e:
                harvaan(_LOKI, logging.WARNING, t, "Kaiuttimen %s ääni ei vastaa: %s", t, e)
                await self._irrota(k)
            except Exception:  # noqa: BLE001 — yhden kaiuttimen virhe ei saa koskea muita
                harvaan(_LOKI, logging.ERROR, t, "Kaiuttimen %s valvonta epäonnistui", t, exc_info=True)
        await asyncio.gather(*(yksi(t, k) for t, k in list(self.kaiuttimet.items())))

    async def _tahdista_yksi(self, k, n, versio):
        if n is not None and k.bluetooth and PUHELU.search(n["nimi"]):
            await self._musiikkiprofiili(k)            # puheluprofiilin nielu on olemassa, mutta musiikki ei kuulu siitä kunnolla tai ollenkaan
        elif n is not None:
            k.a2dp = (0, 0.0)
        if n is not None:
            siirto = self.bt.siirto(k.tieto.osoite)
            if k.laatu.lue(n.get("lohko_us") if (n.get("profiili") or "a2dp").startswith("a2dp") else None, siirto.get("taajuus") or n.get("taajuus"), siirto.get("bitpool")):
                k.mittari.laske("radio")
                for m in k.testimittarit:
                    m.laske("radio")
        if n is None:
            await self._irrota(k)
            self._aikatauluta(k)
            if not k.bluetooth:
                k.a2dp = (0, 0.0)
            else:
                await self._musiikkiprofiili(k)
            return
        if not n.get("lepaa"):
            k.heratys = (0, 0.0)
        elif k.tieto.tunnus not in self.lepaavat and time.monotonic() >= k.heratys[1]:
            # Lisäosa sammui kesken testin, tai kaiutin sulki äänikanavan itse: hälytys ei kuuluisi siitä.
            # 🔴 1, 2, 4 … 60 s välein: PulseAudio odottaa kaiuttimen vastausta pysähtyneenä, ja silloin muutkin kaiuttimet ovat hiljaa.
            k.heratys = (k.heratys[0] + 1, time.monotonic() + min(60, 2 ** k.heratys[0]))
            try:
                await self.ohjaus.lepuuta(n["nimi"], False)
            except AaniVirhe as e:
                harvaan(_LOKI, logging.WARNING, "heratys", "Kaiutin ei herännyt: %s", e)
        if k.nielu != n["nimi"]:
            k.nielu, k.virhe, k.kerta, k.seuraava, k.yritetty = n["nimi"], None, 0, None, None
            _LOKI.info("Kaiutin %s on valmis.", k.tieto.tunnus)
            if self.palo_asti and self._palokuulutus:
                k.kuuluttaja.lisaa(self._palokuulutus)     # palohälytys on käynnissä: kaiutin mukaan heti
            elif vesi := self._vesiluuppi(k):
                k.kuuluttaja.lisaa(vesi)
            elif not k.kuuluttaja.varattu:
                await k.palauta_taso()
        elif k.kuuluttaja.varattu or k.kuuluttaja.tasolla or versio != k.tasoversio:
            n = None                                       # luettu taso on meidän omamme (kuulutus), ei käyttäjän
        elif k.palautus_kesken:
            n = None
            await k.kuuluttaja.uusi_palautus()
        elif (n["voimakkuus"], n["mykistetty"]) != (k.tieto.voimakkuus, k.tieto.mykistetty):
            # Kaiuttimen omat napit. Kaksi samaa lukemaa peräkkäin, ettei oma muutos kesken matkan näytä käyttäjän muutokselta.
            if k.luettu == n:
                k.tieto.voimakkuus, k.tieto.mykistetty = n["voimakkuus"], n["mykistetty"]
                self.varasto.tallenna()
                await k.soitin.ilmoita()
        if (k.virhe or {}).get("koodi") not in SOITTOVIRHEET:
            k.virhe = None                                 # yhteys ja ääni ovat kunnossa: myöhässä päättynyt yritys ei jätä vanhaa virhettä riville
        k.luettu = n
        k.nielutieto = n or k.nielutieto
        k.akkuvahti.lue(self.bt.akku(k.tieto.osoite))      # ennen pitoääntä: vähissä oleva akku ei saa edes hetken pitoa
        k.pida()
        await k.soitin.kaynnista(k.nielu)
        t, oli = k.soitin.toistin, (k.virhe or {}).get("koodi")
        uusi = None if t is None else "musiikki_ei_soi" if t.virhe else "aani_patkii" if t.patkii() else None
        if uusi and uusi != oli:
            k.aseta_virhe(Virhe(uusi))
        elif not uusi and oli in SOITTOVIRHEET:
            k.virhe = None

    async def _musiikkiprofiili(self, k):
        if time.monotonic() >= k.a2dp[1]:              # 1, 2, 4 … 60 s välein, ei joka sekunti
            k.a2dp = (k.a2dp[0] + 1, time.monotonic() + min(60, 2 ** k.a2dp[0]))
            if await self.ohjaus.varmista_a2dp(k.tieto.osoite) is False and k.a2dp[0] > 1 and not self.radio.locked() and not self.palo_asti:
                self._musiikkiavaus = self.tausta(self._avaa_musiikki(k))     # ensimmäinen kerta odottaa: kanava voi vielä olla aukeamassa itsestään

    async def _avaa_musiikki(self, k):
        async with self.radio:
            await self.bt.avaa_musiikki(k.tieto.osoite, k.tieto.sovitin_osoite)

    async def _irrota(self, k):
        if k.nielu is not None:
            _LOKI.warning("Kaiutin %s ei ole enää käytettävissä.", k.tieto.tunnus)
            k.nielu = None
            k.laatu.nollaa()                   # uusi yhteys alkaa taas sovitusta laadusta
            if not k.tieto.katkaistu and not k.siirtyy:
                k.aseta_virhe(Virhe("aani_ei_valmis" if k.bluetooth else "ei_vastaa"))
                k.mittari.katkesi()
        k.pito.aseta(None, 0)
        if k.soitin._tehtava is not None:
            await k.soitin.pysayta()

    def _aikatauluta(self, k):
        nyt = time.monotonic()
        if k.tieto.katkaistu or k.yhdistaa or k.bluetooth or not self.bt.auki:
            return
        if k.seuraava is None:
            k.seuraava = nyt + (YRITYSVALIT[min(k.kerta, len(YRITYSVALIT) - 1)] if k.kerta or k.virhe else 0)
        elif nyt >= k.seuraava and not self.radio.locked():
            # Kutsu kaiuttimelle, joka ei vastaa, vie radion noin viideksi sekunniksi ja katkoo toisen kaiuttimen musiikin.
            # Ensimmäiset yritykset tehdään silti tavalliseen tahtiin (kaiutin käynnistyy tai käväisi poissa), ja palohälytys ohittaa rajan.
            if self._harvennus_s(k):
                return
            k.seuraava, k.yritetty = None, nyt
            k.kerta += 1
            self.tausta(self._yrita(k))

    def _harvennus_s(self, k):
        """Montako sekuntia yhdistäminen odottaa siksi, että musiikki soi toisesta kaiuttimesta. 0 = ei odota."""
        if k.kerta < TIHEAT_YRITYKSET or not k.yritetty or self.palo_asti or not self._soi_muualla(k):
            return 0
        return max(0, k.yritetty + SOITON_AIKANA_S - time.monotonic())

    async def _yrita(self, k):
        try:
            await self._yhdista(k)
        except Virhe as v:
            k.aseta_virhe(v)

    async def _yhdista(self, k):
        k.yhdistaa = True
        try:
            async with self.radio:
                await self.bt.yhdista(k.tieto.osoite, k.tieto.sovitin_osoite)
            await self._odota_aani(k)
        finally:
            k.yhdistaa = False

    async def _odota_aani(self, k):
        loppu, uusinnat = time.monotonic() + AANI_ODOTUS_S, 2
        while time.monotonic() < loppu:
            self._heraa.set()
            if k.nielu:
                return
            if not k.bluetooth:
                if not uusinnat:
                    raise Virhe("yhteys_katkesi")
                uusinnat -= 1                       # moni kaiutin katkaisee kerran heti parituksen jälkeen
                await asyncio.sleep(1)
                async with self.radio:
                    await self.bt.yhdista(k.tieto.osoite, k.tieto.sovitin_osoite)
                loppu = time.monotonic() + AANI_ODOTUS_S
            await asyncio.sleep(0.3)
        raise Virhe("aani_ei_valmis")

    def _bt_muutos(self, osoite, muutokset):
        if "Connected" in muutokset and self.varasto.osoitteella(str(osoite)):
            self._heraa.set()

    # ── Tehtävät ──

    def _siivoa(self):
        raja = time.monotonic() - TEHTAVA_SAILYY_S
        for i in [i for i, t in self.tehtavat.items() if t.valmis_klo and t.valmis_klo < raja]:
            del self.tehtavat[i]

    def _tehtava(self, laji, vaihe, selite, tyo):
        t = Tehtava(laji, vaihe, selite)

        async def aja():
            try:
                await tyo(t)
                t.tila, t.vaihe = "valmis", "valmis"
            except asyncio.CancelledError:
                t.tila, t.vaihe, t.selite = "peruttu", "peruttu", "Peruttu."
            except Virhe as v:
                t.tila, t.virhe, t.selite = "virhe", v.json(), v.viesti
            except AaniVirhe:
                v = Virhe("aani_ei_valmis")
                t.tila, t.virhe, t.selite = "virhe", v.json(), v.viesti
            except Exception:  # noqa: BLE001
                _LOKI.exception("Tehtävä %s kaatui", laji)
                v = Virhe("sisainen")
                t.tila, t.virhe, t.selite = "virhe", v.json(), v.viesti
            finally:
                t.valmis_klo = time.monotonic()
                self._pida()
        self.tehtavat[t.id] = t
        self._pida()
        t.ajo = self.tausta(aja())
        return t

    def tehtava(self, tid):
        if tid not in self.tehtavat:
            raise Virhe("ei_loydy", "Tehtävää ei löydy. Aloita uudelleen.")
        return self.tehtavat[tid]

    def _pida(self):
        for k in self.kaiuttimet.values():
            k.pida()

    def pitokuorma(self, k):
        """Kerrotaan asetuksen kohdalla jo ennen kuin sen laittaa päälle."""
        n = sum(1 for x in self.varasto.kaiuttimet.values() if (x.pida_hereilla or self.varasto.pida_laturissa) and not x.katkaistu and x.tunnus != k.tieto.tunnus and x.sovitin_osoite == k.tieto.sovitin_osoite)
        if not n:
            return None
        return (f"Samalla Bluetooth-sovittimella pidetään hereillä jo {'yhtä muuta kaiutinta' if n == 1 else f'{n} muuta kaiutinta'}. "
                "Jokainen kuormittaa Bluetoothia koko ajan, joten ääni voi pätkiä.")

    def _vapaa(self):
        if self.palo_asti:
            raise Virhe("kaynnissa", "Palohälytys on käynnissä. Yritä sen jälkeen.")
        if self._hakee():
            raise Virhe("kaynnissa")

    async def peru(self, tid):
        t = self.tehtava(tid)
        if t.tila == "kaynnissa":
            t.ajo.cancel()
            await asyncio.gather(t.ajo, return_exceptions=True)
            if t.tila == "kaynnissa":     # peruttiin ennen kuin ajo ehti alkaa
                t.tila, t.vaihe, t.selite, t.valmis_klo = "peruttu", "peruttu", "Peruttu.", time.monotonic()
        return t

    # ── Haku ja liittäminen ──

    def hae(self, kesto_s=30, sovitin=None):
        self._vapaa()
        sovitin = self.bt.sovitin(sovitin or self.oletussovitin())["osoite"]
        self._loytosovitin = {}
        soi = any(k.soitin.toistin is not None and k.soitin.toistin.kaynnissa for k in self.kaiuttimet.values())

        async def tyo(t):
            def tulos(lista, jaljella):
                t.jaljella_s = jaljella
                self._loytosovitin.update({x["osoite"].upper(): sovitin for x in lista})
                t.tulos = {"loydetyt": [{**x, "lisatty": self.varasto.osoitteella(x["osoite"]) is not None} for x in lista]}
            async with self.radio:
                tulos(await self.bt.hae(kesto_s, tulos, sovitin), 0)
            n = len(t.tulos["loydetyt"])
            t.selite = "Kaiuttimia ei löytynyt." if not n else f"Löytyi {n} kaiutin{'ta' if n > 1 else ''}."
        return self._tehtava("haku", "haetaan", "Etsitään kaiuttimia…" + (" Musiikki voi pätkiä haun aikana." if soi else ""), tyo)

    def vayla(self, tunnus):
        try:
            polku = os.path.realpath(self.asetukset.sys / tunnus)
        except OSError:
            return None
        return "usb" if "/usb" in polku else "uart" if "tty" in polku or "serial" in polku or "uart" in polku else None

    def sovitin_nimi(self, tunnus):
        """«USB-sovitin» tai «Laitteen oma Bluetooth». Numero mukaan vain, jos samanlaisia on useita."""
        nimet = {s["tunnus"]: {"usb": "USB-sovitin", "uart": "Laitteen oma Bluetooth"}.get(self.vayla(s["tunnus"]), "Bluetooth-sovitin") for s in self.bt.sovittimet()}
        nimi = nimet.get(tunnus, "Bluetooth-sovitin")
        return f"{nimi} {tunnus}" if list(nimet.values()).count(nimi) > 1 else nimi

    def oletussovitin(self):
        """Sovitin, kun käyttäjä ei valitse: päällä oleva, jolla on tilaa, USB ensin. Täysi vasta viimeisenä. None = yksikään ei ole päällä."""
        paalla = [s for s in self.sovittimet() if s["paalla"]]
        return min(paalla, key=lambda s: (s["lisatty"] >= s["suositus"], s["vayla"] != "usb"))["osoite"] if paalla else None

    def sovittimet(self):
        ulos = []
        for s in self.bt.sovittimet():
            vayla = self.vayla(s["tunnus"])
            suositus = SUOSITUS.get(vayla, 1)
            omat = sum(1 for k in self.varasto.kaiuttimet.values() if k.sovitin_osoite == s["osoite"])
            huomautus = None
            if not s["paalla"]:
                huomautus = "Bluetooth on pois päältä."
            elif omat > suositus:
                huomautus = (f"Tällä sovittimella on {omat} kaiutinta, suositus on {suositus}. Ääni voi pätkiä, kun ne soivat yhtä aikaa. "
                             + ("Siirrä osa toiselle sovittimelle, jos näin käy." if len(self.bt.sovittimet()) > 1 else "Lisää USB-Bluetooth-sovitin, jos näin käy."))
            ulos.append({"tunnus": s["tunnus"], "osoite": s["osoite"], "nimi": s["nimi"], "nimike": self.sovitin_nimi(s["tunnus"]), "paalla": s["paalla"], "vayla": vayla,
                         "yhdistetty": s["yhdistetty"], "lisatty": omat, "suositus": suositus, "huomautus": huomautus})
        return ulos

    def liita(self, osoite, nimi, huone="", ylita_suositus=False, sovitin=None):
        osoite = str(osoite or "").upper()
        if not OSOITE.match(osoite):
            raise Virhe("vaara_pyynto", "Kaiuttimen osoite puuttuu tai ei kelpaa.")
        self._vapaa()
        if self.varasto.osoitteella(osoite):
            raise Virhe("on_jo")
        polku, d = self.bt.laite(osoite, self.bt.sovitin(sovitin)["osoite"] if sovitin else self._loytosovitin.get(osoite) or self.oletussovitin())
        if not polku:
            if not self.bt.auki:
                raise Virhe("bluetooth_ei_vastaa")
            raise Virhe("ei_loydy", "Kaiutinta ei löydy enää. Hae uudelleen.")
        tunnus = polku.split("/")[-2]
        s = next((x for x in self.sovittimet() if x["tunnus"] == tunnus), None)
        if s and s["lisatty"] >= s["suositus"] and not ylita_suositus:
            raise Virhe("sovitin_taynna")

        async def tyo(t):
            oli_paritettu = bool(d.get("Paired"))
            identiteetti, avain = uusi_tunniste()
            tieto = KaiutinTieto(tunnus="k_" + secrets.token_hex(4), osoite=osoite, nimi=nimi, huone=huone, malli=str(d.get("Name") or ""),
                                 sovitin_osoite=s["osoite"] if s else "", identiteetti=identiteetti, paritusavain=avain)
            k = Kaiutin(tieto, self)
            try:
                async with self.radio:
                    await self.bt.parita(osoite, tieto.sovitin_osoite)
                    t.vaihe, t.selite = "yhteys", "Yhdistetään kaiuttimeen…"
                    k.yhdistaa = True
                    await self.bt.yhdista(osoite, tieto.sovitin_osoite)
                t.vaihe, t.selite = "aani", "Valmistellaan ääntä…"
                self.kaiuttimet[tieto.tunnus] = k
                await self._odota_aani(k)
                k.yhdistaa = False
                self.varasto.kaiuttimet[tieto.tunnus] = tieto
                self.varasto.tallenna()
            except BaseException:
                self.kaiuttimet.pop(tieto.tunnus, None)
                self.varasto.kaiuttimet.pop(tieto.tunnus, None)
                await asyncio.shield(self._peru_liitos(k, oli_paritettu))
                raise
            t.tulos = {"kaiutin": k.json()}
            t.selite = f"Kaiutin on valmis. Sovitin: {t.tulos['kaiutin']['sovitin_nimi']}."
        return self._tehtava("liita", "paritus", "Liitetään kaiutinta…", tyo)

    # ── Siirto toiselle sovittimelle ──

    def siirra(self, tunnus, sovitin, ylita_suositus=False):
        """Paritus uudelleen toiselle sovittimelle. Nimi, huone, asetukset ja soitin säilyvät, ja vanha paritus poistetaan vasta, kun ääni toimii.

        🔴 Vanha yhteys katkaistaan ennen hakua: yhdistetty kaiutin ei yleensä vastaa hakuun (oikea koti 28.12.2026). Haun ajaksi estetään
        myös kaiuttimen oma yhteydenotto vanhaan sovittimeen, koska silloin se katoaisi hausta uudelleen."""
        k = self.kaiutin(tunnus)
        self._vapaa()
        if self.vesi_asti > time.monotonic():       # 🔴 siirto vaientaisi vesihälytyksen
            raise Virhe("kaynnissa", "Vesihälytys on käynnissä. Kuittaa se ja siirrä kaiutin sen jälkeen.")
        uusi, vanha, osoite = self.bt.sovitin(sovitin)["osoite"], k.tieto.sovitin_osoite, k.tieto.osoite
        vanhan_nimi = k.sovittimen_nimi()
        if uusi == vanha:
            raise Virhe("sama_sovitin")
        s = next(x for x in self.sovittimet() if x["osoite"] == uusi)
        if s["lisatty"] >= s["suositus"] and not ylita_suositus:
            raise Virhe("sovitin_taynna")

        async def tyo(t):
            oli_paritettu = bool((self.bt.sovittimella(osoite, uusi) or {}).get("Paired"))
            k.yhdistaa = k.siirtyy = True           # valvonta ei saa kutsua kaiutinta takaisin vanhalle kesken siirron
            paritetaan = valmis = False
            mukana = {uusi, vanha} & {x["osoite"] for x in self.bt.sovittimet()}

            def uudella(*vaaditaan):
                # 🔴 laite() palauttaa kaiuttimen toiselta sovittimelta, jos uusi on irronnut. Silloin siirto näyttäisi onnistuvan
                # vanhan kautta, ja ainoa toimiva paritus poistettaisiin.
                d = self.bt.sovittimella(osoite, uusi)
                if not d or not all(d.get(x) for x in vaaditaan):
                    raise Virhe("ei_vastaa")
            try:
                k.tieto.siirto_vanha = vanha
                self.varasto.tallenna()             # sähkökatko kesken siirron: käynnistys palauttaa entiselle
                async with self.radio:
                    await k.kuuluttaja.pysayta()
                    await self._katkaise_siirtoa_varten(k, vanha)
                    await self.bt.esta(osoite, uusi, False)
                    # Vaihe «haku» vasta nyt: ohje näkyy, kun kaiutin on todella irti. Moni kaiutin poistuu paritustilasta katkaisussa.
                    t.vaihe, t.selite, t.jaljella_s = "haku", PARITUSOHJE, SIIRTOHAKU_S
                    loytyi = []

                    def tulos(lista, jaljella):
                        t.jaljella_s = jaljella
                        if not mukana <= {x["osoite"] for x in self.bt.sovittimet()}:
                            raise Virhe("ei_sovitinta", "Bluetooth-sovitin irtosi kesken siirron.")
                        if (self.bt.sovittimella(osoite, vanha) or {}).get("Connected"):
                            self.tausta(self.bt.katkaise(osoite, vanha))      # esto ei toiminut: kaiutin palasi itse vanhalle
                        loytyi[:] = [x for x in lista if x["osoite"].upper() == osoite]
                        return bool(loytyi)
                    tulos(await self.bt.hae(SIIRTOHAKU_S, tulos, uusi), None)
                    if not loytyi:
                        raise Virhe("ei_loytynyt")
                    paritetaan = True
                    t.vaihe, t.selite, t.jaljella_s = "paritus", "Kaiutin löytyi. Liitetään se uudelle sovittimelle…", None
                    uudella()
                    await self.bt.parita(osoite, uusi)
                    uudella()
                    k.tieto.sovitin_osoite = uusi
                    t.vaihe, t.selite = "yhteys", "Yhdistetään kaiuttimeen…"
                    await self.bt.yhdista(osoite, uusi)
                t.vaihe, t.selite = "aani", "Valmistellaan ääntä…"
                await self._odota_aani(k)
                uudella("Paired", "Connected")
                k.tieto.katkaistu, k.tieto.siirto_vanha, valmis = False, "", True
                k.aloita_mittaus_alusta("sovitin", vanhan_nimi)
                self.varasto.tallenna()
            finally:
                try:
                    if not valmis:
                        k.tieto.sovitin_osoite = vanha
                        k.kerta, k.seuraava = 0, time.monotonic()      # takaisin entiselle heti
                        t.jaljella_s = None
                        await asyncio.shield(self._peru_siirto(k, vanha, uusi, oli_paritettu, paritetaan))
                finally:                            # toinenkaan peruutus ei saa jättää kaiutinta valvonnan ulkopuolelle
                    k.yhdistaa = k.siirtyy = False
                    self._heraa.set()
            k.signaalit.clear()
            if vanha and self.bt.sovittimella(osoite, vanha):
                async with self.radio:
                    await self.bt.esta(osoite, vanha, False)       # esto ei saa jäädä sovittimen muistiin parituksen poistuttua
                    if self.bt.sovittimella(osoite, uusi):     # lukkoa odottaessa uusi sovitin on voinut irrota
                        await self.bt.poista(osoite, vanha)
            t.tulos = {"kaiutin": k.json()}
            t.selite = f"Kaiutin on siirretty. Sovitin: {t.tulos['kaiutin']['sovitin_nimi']}."
        return self._tehtava("siirra", "katkaistaan", "Katkaistaan nykyinen yhteys. Älä paina vielä mitään.", tyo)

    def _keskeyta_siirto(self):
        """🔴 Hälytys alkoi: siirron takia irti oleva kaiutin palaa entiselle. Alkanut paritus on nopein tie takaisin ääneen."""
        for t in self.tehtavat.values():
            if t.tila == "kaynnissa" and t.laji == "siirra" and t.vaihe in ("katkaistaan", "haku"):
                t.ajo.cancel()

    async def _katkaise_siirtoa_varten(self, k, vanha):
        """Katkaise ja estä paluu, ja odota, että katko on voimassa. Paritus jää vanhalle sovittimelle."""
        loppu = time.monotonic() + KATKO_S
        while True:
            await self.bt.katkaise(k.tieto.osoite, vanha)
            await self.bt.esta(k.tieto.osoite, vanha, True)
            if not (self.bt.sovittimella(k.tieto.osoite, vanha) or {}).get("Connected"):
                break
            if time.monotonic() >= loppu:
                raise Virhe("ei_vastaa", "Kaiuttimen nykyinen yhteys ei katkennut. Kaiutinta ei siirretty.")
            await asyncio.sleep(0.5)
        await self._irrota(k)
        k.virhe = None

    async def _peru_siirto(self, k, vanha, uusi, oli_paritettu, paritetaan):
        await self.bt.esta(k.tieto.osoite, vanha, False)
        if paritetaan or not k.bluetooth:           # peruttiin ennen katkoa: kaiutin soi yhä, eikä sitä vaienneta
            await self._irrota(k)
        k.virhe = None
        if paritetaan and self.bt.sovittimella(k.tieto.osoite, uusi):         # ilman tarkistusta poistuisi vanha paritus
            await (self.bt.katkaise if oli_paritettu else self.bt.poista)(k.tieto.osoite, uusi)
        k.tieto.siirto_vanha = ""
        self.varasto.tallenna()

    async def _siivoa_siirrot(self):
        """Lisäosa sammui kesken siirron: kaiutin palaa entiselle sovittimelle, ja keskeneräinen paritus uudelta poistetaan."""
        for k in list(self.kaiuttimet.values()):
            t = k.tieto
            if not t.siirto_vanha or k.siirtyy:
                continue
            _LOKI.warning("Kaiuttimen %s siirto jäi kesken. Palataan entiselle sovittimelle.", t.tunnus)
            t.sovitin_osoite = t.siirto_vanha
            await self.bt.esta(t.osoite, t.sovitin_osoite, False)
            if (self.bt.sovittimella(t.osoite, t.sovitin_osoite) or {}).get("Paired"):      # 🔴 ainoaa paritusta ei poisteta
                for s in self.bt.sovittimet():
                    if s["osoite"] != t.sovitin_osoite and self.bt.sovittimella(t.osoite, s["osoite"]):
                        await self.bt.poista(t.osoite, s["osoite"])
            t.siirto_vanha = ""
            self.varasto.tallenna()

    # ── Tarkista ääni ──

    def tarkista(self, tunnus):
        k = self.kaiutin(tunnus)
        self._vapaa()
        if k.tila != "yhdistetty":
            raise Virhe("ei_yhteytta")
        if k.tieto.mykistetty:
            raise Virhe("vaara_pyynto", "Kaiutin on mykistetty. Poista mykistys ja kokeile uudelleen.", http=409)
        ryhma = [x for x in self.kaiuttimet.values() if x.tieto.sovitin_osoite == k.tieto.sovitin_osoite]
        if any(x.kuuluttaja.varattu for x in ryhma):
            raise Virhe("kaynnissa", "Kaiuttimessa on kuulutus käynnissä.")
        if any(x.soitin.toistin is not None and x.soitin.toistin.kaynnissa for x in ryhma):
            raise Virhe("musiikki_soi")

        async def tyo(t):
            async with self.radio:                  # puuttuvan kaiuttimen kutsuminen veisi radion ja pilaisi mittauksen
                t.tulos = {"tarkistus": await tarkistus.aja(self, k, t)}
            t.selite = "Tarkistus on valmis."
        return self._tehtava("tarkistus", "yksin", "Soitetaan testiääntä. Muut saman sovittimen kaiuttimet ovat hetken tauolla…", tyo)

    async def lepuuta(self, ks):
        for k in ks:
            self.lepaavat.add(k.tieto.tunnus)       # ennen kutsua: peruutus kesken ei saa jättää kaiutinta lepäämään
            await self.ohjaus.lepuuta(k.nielu, True)

    async def herata(self):
        async def yksi(t):
            k = self.kaiuttimet.get(t)
            if k and k.nielu:                       # yhteyden katkettua uusi nielu on aina hereillä
                await self.ohjaus.lepuuta(k.nielu, False)
            self.lepaavat.discard(t)
        for v in await asyncio.gather(*(yksi(t) for t in list(self.lepaavat)), return_exceptions=True):
            if isinstance(v, Exception):
                harvaan(_LOKI, logging.WARNING, "heratys", "Kaiutin ei herännyt testin jälkeen: %s", v)

    async def _keskeyta_testi(self):
        """🔴 Kuulutus ei saa odottaa testiä: lepäävä kaiutin ei toista mitään."""
        for t in self.tehtavat.values():
            if t.tila == "kaynnissa" and t.laji == "tarkistus":
                t.ajo.cancel()
        for t in self.testit:
            t.aseta_vaimennus(0.0)
            t.sulje()
        if self.lepaavat:
            await asyncio.wait([self.tausta(self.herata())], timeout=HERATYS_KATTO_S)

    async def _peru_liitos(self, k, oli_paritettu):
        await k.kuuluttaja.pysayta()
        await k.soitin.pysayta()
        if oli_paritettu:
            await self.bt.katkaise(k.tieto.osoite, k.tieto.sovitin_osoite)
        else:
            await self.bt.poista(k.tieto.osoite, k.tieto.sovitin_osoite)

    # ── Kaiuttimen toimet ──

    def kaiutin(self, tunnus):
        if tunnus not in self.varasto.kaiuttimet:
            raise Virhe("ei_loydy")
        return self.kaiuttimet[tunnus]

    async def aseta_yhteiset(self, pida_laturissa):
        """Kodin yhteinen valinta kaikkiin kaiuttimiin, myös myöhemmin lisättäviin."""
        if self.varasto.pida_laturissa != pida_laturissa:
            self.varasto.pida_laturissa = pida_laturissa
            self.varasto.tallenna()
            for k in self.kaiuttimet.values():
                k.akkuvahti, k.kuorma_asti = Akkuvahti(pida_laturissa), 0.0
                if k.bluetooth:
                    k.akkuvahti.lue(self.bt.akku(k.tieto.osoite))
                k.pida()
        return {"pida_laturissa": self.varasto.pida_laturissa}

    async def muuta(self, tunnus, muutokset):
        k = self.kaiutin(tunnus)
        for a, b in muutokset.items():
            setattr(k.tieto, a, b)
        self.varasto.tallenna()
        if "pida_hereilla" in muutokset:
            k.akkuvahti = Akkuvahti(self.varasto.pida_laturissa)
            if k.bluetooth:
                k.akkuvahti.lue(self.bt.akku(k.tieto.osoite))
            k.pida()
        if "nimi" in muutokset:
            await k.soitin.nimea()
        if "viive_ms" in muutokset:
            await k.soitin.viive()
        if "voimakkuus" in muutokset or "mykistetty" in muutokset:
            if not k.kuuluttaja.varattu:
                try:
                    await k.palauta_taso()
                except AaniVirhe as e:
                    _LOKI.info("Voimakkuutta ei voitu asettaa: %s", e)
            await k.soitin.ilmoita()
        return k

    async def saada_sointi(self, tunnus, arvot, valinta=""):
        """Tallenna sointi. Musiikki ei katkea, ja muut kaiuttimet eivät muutu. Liian vaimentava säätö rajataan, ja vastaus kertoo todelliset arvot."""
        k = self.kaiutin(tunnus)
        if any(arvot) and not await asyncio.to_thread(sointi.lataa):
            raise Virhe("sointi_ei_toimi")
        sallitut = await asyncio.to_thread(sointi.rajaa, arvot, k._sointiarvot())
        rajattu = sallitut != tuple(arvot)
        k.rajattu_asti = time.monotonic() + sointi.RAJATTU_S if rajattu else 0.0
        for n, x in zip(sointi.KENTAT, sallitut):
            setattr(k.tieto, n, x)
        k.tieto.sointi_valinta = "" if rajattu else valinta       # valmiin valinnan nimi vain sen omille arvoille
        self.tallenna_pian()
        await k.lataa_sointi()
        return k

    def vertaa_sointia(self, tunnus, ennen):
        k = self.kaiutin(tunnus)
        k.sointi.vertaa(ennen)
        return k

    def yhdista(self, tunnus):
        k = self.kaiutin(tunnus)
        k.tieto.katkaistu = False
        self.varasto.tallenna()

        async def tyo(t):
            k.kerta, k.seuraava = 0, None
            try:
                await self._yhdista(k)
            except Virhe as v:
                k.aseta_virhe(v)
                raise
            t.selite, t.tulos = "Yhdistetty.", {"kaiutin": k.json()}
        return self._tehtava("yhdista", "yhteys", "Yhdistetään kaiuttimeen…", tyo)

    async def katkaise(self, tunnus):
        k = self.kaiutin(tunnus)
        k.tieto.katkaistu = True
        k.virhe = k.seuraava = None
        self.varasto.tallenna()
        await k.kuuluttaja.pysayta()
        await self._irrota(k)
        await self.bt.katkaise(k.tieto.osoite, k.tieto.sovitin_osoite)
        return k

    async def unohda(self, tunnus):
        k = self.kaiutin(tunnus)
        del self.kaiuttimet[tunnus]
        del self.varasto.kaiuttimet[tunnus]
        self.varasto.tallenna()
        await k.kuuluttaja.pysayta()
        await k.soitin.pysayta()
        k.pito.aseta(None, 0)              # kaiutin on jo pois valvonnasta, joten mikään muu ei lopeta säiettä
        await self.bt.poista(k.tieto.osoite, k.tieto.sovitin_osoite)
        (self.asetukset.data / f"sendspin_{tunnus}.json").unlink(missing_ok=True)

    def kokeile(self, tunnus):
        k = self.kaiutin(tunnus)
        if k.tila != "yhdistetty":
            raise Virhe("ei_yhteytta")
        if k.tieto.mykistetty:
            raise Virhe("vaara_pyynto", "Kaiutin on mykistetty. Poista mykistys ja kokeile uudelleen.", http=409)
        if self._testaa():
            raise Virhe("kaynnissa")
        if k.kuuluttaja.lisaa(Kuulutus("kokeilu", None, [MERKIT["kokeilu"]])) is None:
            raise Virhe("kaynnissa", "Kaiuttimessa on kuulutus käynnissä.")
        return k

    @staticmethod
    async def _valmis(avain, kieli, huoneet=()):
        """Valmis kuulutus levyltä tai None."""
        if not avain:
            return None
        try:
            if kuulutusaanet.laji(avain) in kuulutusaanet.SARJAT:             # merkkiääni ja kolme kieltä samassa äänessä
                return await asyncio.wait_for(asyncio.to_thread(kuulutusaanet.sarja, avain, huoneet), LUKU_RAJA_S)
            return await asyncio.wait_for(asyncio.to_thread(kuulutusaanet.aani, avain, kieli, huoneet), LUKU_RAJA_S)
        except Exception as e:  # noqa: BLE001 — puhepalvelu tai merkkiääni on parempi kuin virhe
            _LOKI.warning("Kuulutuksen %s ääntä ei voitu lukea (%s)", avain, type(e).__name__)
            return None

    async def kuuntele(self, kohde, avain, kieli, puhe=None):
        """Kuulutus kuunneltavaksi samalla merkkiäänellä ja tasolla kuin oikeassa. `puhe` soi, jos valmista ääntä ei ole.

        🔴 Ei koskaan palohälytyksenä: tavallinen laji ja voimakkuus, ei palovaihetta. Mykistettyä kaiutinta ei avata."""
        osat = kuulutusaanet.kokeilun_osat(avain)
        if osat is None or kuulutusaanet.kieli_koodi(kieli) is None:
            raise Virhe("vaara_pyynto", "Kuulutusta ei ole luettelossa.")
        if self.palo_asti:
            raise Virhe("kaynnissa", "Palohälytys on käynnissä. Yritä sen jälkeen.")
        if self._testaa():
            raise Virhe("kaynnissa")
        ks = [self.kaiuttimet[t] for t in self.varasto.kaiuttimet] if kohde == KAIKKI else [self.kaiutin(kohde)]
        if not ks:
            raise Virhe("ei_loydy", "Yhtään kaiutinta ei ole lisätty.")
        aanet = [await self._valmis(a, kieli) for a in osat]
        valmis = None not in aanet
        if not valmis and puhe is None:
            raise Virhe("aani_puuttuu")
        oma = kuulutusaanet.laji(avain)
        laji, harjoitus = "sauna" if oma == "sauna" else "muu", oma in kuulutusaanet.KRIITTISET
        # Sarjan alussa on jo oma merkkiäänensä. Hälytystä ennen soi koekäytön kuulutus.
        alku = [] if valmis and oma in kuulutusaanet.SARJAT else [MERKIT[laji if oma not in kuulutusaanet.SARJAT else "rauhallinen"]]
        kuulutus = Kuulutus(laji, oletustaso(laji), alku + (aanet if valmis else [puhe]))

        def este(k):
            if k.tieto.mykistetty:
                return "mykistetty", "Kaiutin on mykistetty."
            if k.kuuluttaja.varattu:
                return "varattu", "Kaiuttimessa on kuulutus käynnissä."
            return None
        rivit = await self._soita(ks, kuulutus, este)
        if not any(r["kuuluu"] for r in rivit):
            syy = next((r["syy"] for r in rivit if r["syy"] in ("varattu", "mykistetty", "aani_ei_valmis")), "ei_yhteytta")
            raise Virhe("kaynnissa", "Kaiuttimessa on kuulutus käynnissä.") if syy == "varattu" else Virhe(syy)
        return {"kokeilu": {"aani": avain, "kieli": kuulutusaanet.kieli_koodi(kieli), "soi": "valmis" if valmis else "puhe", "harjoitus": harjoitus,
                            "kesto_s": round(sum(a.kesto_s for a in kuulutus.aanet), 1), "kaiuttimet": rivit}}

    # ── Kuulutukset ──

    @staticmethod
    def _pito(vali_s, palo=False):
        # 🔴 Palo soi Home Assistantin uudelleenkäynnistyksen yli (Niko 28.12.2026). Vesivuodolla on lyhyt raja.
        return PALO_PITO_S if palo or vali_s is None else max(PITO_MIN_S, 2 * vali_s + 30)

    async def kuuluta(self, laji, voimakkuus=None, tunnukset=None, aani=None, vali_s=None, halytys="", avain=None, kieli="fi", huoneet=(), avaimet=()):
        """`avain` = valmis kuulutus luettelosta. Se soi `aani`-äänen sijaan, jos tiedosto on.

        `avaimet` = monta valmista kuulutusta peräkkäin yhdellä merkkiäänellä. Jos yksikin puuttuu, soi `aani`. Vain tavallisissa kuulutuksissa."""
        if laji not in LAJIT:
            raise Virhe("vaara_pyynto", "Kuulutuksen laji on palo, vesi, sauna tai muu.")
        palo = laji == "palo"
        kaikki = [self.kaiuttimet[t] for t in self.varasto.kaiuttimet]
        if tunnukset is not None and not palo:
            kaikki = [self.kaiutin(t) for t in dict.fromkeys(tunnukset)]
        if avain and (kuulutusaanet.laji(avain) == "palo") != palo:
            if not palo:                       # hälytyksen kuulutus soi vain hälytyksessä
                raise Virhe("vaara_pyynto", "Kuulutus ei sovi tähän lajiin.")
            avain = None                       # hälytysääni soi silti
        if avain and (kuulutusaanet.laji(avain) == "vesi") != (laji == "vesi") and not palo:
            raise Virhe("vaara_pyynto", "Kuulutus ei sovi tähän lajiin.")
        # 🔴 Hälytys kirjataan ennen tiedoston lukua, ja `voimassa` katsotaan juuri ennen soittoa: lukemisen aikana tullut kuittaus voittaa.
        voimassa = None
        if palo:
            # Musiikki ei saa palata kuulutusten välissä: pito kestää yhden väliin jääneenkin kuulutuksen yli.
            self.palot[halytys] = time.monotonic() + self._pito(vali_s, palo=True)
            if avain:
                self._palotieto[halytys] = (avain, huoneet)
            else:
                avain, huoneet = self._palotieto.get(halytys, (None, huoneet))

            def voimassa():
                return halytys in self.palot
            for t in self.tehtavat.values():
                if t.tila == "kaynnissa" and t.laji == "haku":
                    t.ajo.cancel()             # haku vie radiolta aikaa
            self._keskeyta_siirto()
            if self._musiikkiavaus is not None:
                self._musiikkiavaus.cancel()           # puuttuva kaiutin tarvitsee radion heti, ja puhelutilassakin oleva kaiutin toistaa hälytyksen
        elif laji == "vesi":
            # Jokainen pyyntö pitää vaihetta itse: yhden virhe ei päätä toisen hälytystä.
            oma, nyt = object(), time.monotonic()
            self.vedet = {p: asti for p, asti in self.vedet.items() if asti > nyt} | {oma: nyt + self._pito(vali_s)}
            self._keskeyta_siirto()

            def voimassa():
                return oma in self.vedet
        if avaimet:
            if laji not in YOLLA or any(kuulutusaanet.laji(a) not in YOLLA for a in avaimet):
                raise Virhe("vaara_pyynto", "Kuulutukset eivät sovi tähän lajiin.")
            osat = [await self._valmis(a, kieli) for a in avaimet]
            if None in osat and aani is None:
                raise Virhe("aani_puuttuu")
            kuulutus = Kuulutus(laji, voimakkuus or oletustaso(laji), [MERKIT[laji], *([aani] if None in osat else osat)], kohteet=None if tunnukset is None else frozenset(tunnukset))
            return {"kuulutus": {"id": kuulutus.id, "laji": laji}, "valmis": None not in osat, "kaiuttimet": await self._soita(kaikki, kuulutus)}
        valmis = await self._valmis(avain, kieli, huoneet)
        yhtena = valmis is not None and kuulutusaanet.laji(avain) in kuulutusaanet.SARJAT          # merkkiääni on jo äänitteessä
        kriittinen = laji in kuulutusaanet.KRIITTISET
        toisto = yhtena and kriittinen
        puuttuu = avain and valmis is None and aani is None
        luupin_avain, luuppi = self._luupit.get(laji, (None, None)) if voimassa and voimassa() else (None, None)
        puheluuppi = luuppi is not None and luupin_avain is None          # äänitettä ei ole: puhe tai merkkiääni toistuu
        if luuppi is not None and not toisto and not (puheluuppi and aani is not None) and (avain in (None, luupin_avain) or aani is None):
            # 🔴 Pyyntö ilman äänitettä ei lopeta soivaa hälytystä. Eri hälytyksen puhe pyydetään (`valmis` epätosi), ja se soi luupin välissä.
            kuulutus, valmis_ = luuppi, avain in (None, luupin_avain) and not puheluuppi
            if palo and aani is not None and halytys not in self._paloaani:
                self._paloaani[halytys] = (None, [MERKIT["palo"], aani], voimakkuus)
        elif puuttuu and not kriittinen:
            raise Virhe("aani_puuttuu")
        else:
            merkki = f"{laji}_yksin" if kriittinen and valmis is None and aani is None else laji
            aanet = [valmis] if yhtena else [MERKIT[merkki]] + [a for a in (valmis or aani,) if a]
            if palo and voimassa() and merkki == laji:
                self._paloaani[halytys] = (avain if yhtena else None, aanet, voimakkuus)
            if kriittinen and not toisto and (luuppi is None or puheluuppi):
                # 🔴 Ilman äänitettä toistuu puhe, ja ilman puhetta lisäosan oma kova merkkiääni. Se ei tarvitse nettiä eikä uusia pyyntöjä.
                aanet, toisto = [*aanet, hiljaisuus(kuulutusaanet.KIERROSTAUKO_S)], True
            kuulutus, valmis_ = Kuulutus(laji, voimakkuus or oletustaso(laji), aanet, toisto=toisto, halytys=halytys,
                                         kohteet=None if tunnukset is None or palo else frozenset(tunnukset)), valmis is not None
        rivit = await self._soita(kaikki, kuulutus, voimassa=voimassa, avain=avain if yhtena else None)
        if puuttuu and laji == "vesi" and (luuppi is None or puheluuppi) and voimassa():
            raise Virhe("aani_puuttuu")        # merkkiääni tai aiempi puhe toistuu jo. Virhe pyytää lähettäjältä puheen.
        return {"kuulutus": {"id": kuulutus.id, "laji": laji}, "valmis": valmis_ and (voimassa is None or voimassa()), "kaiuttimet": rivit}

    @staticmethod
    def _musiikin_yli(k, kuulutus):
        """Tavallinen kuulutus ei jää hiljaisemmaksi kuin kaiuttimessa soiva musiikki. Hälytysten tasoon tämä ei koske."""
        t = k.tieto
        if kuulutus.laji not in YOLLA or not kuulutus.voimakkuus or not k.soitin.soi or t.mykistetty or t.voimakkuus <= kuulutus.voimakkuus:
            return kuulutus
        return replace(kuulutus, voimakkuus=t.voimakkuus)

    async def _soita(self, ks, kuulutus, este=None, voimassa=None, avain=None):
        """Kuulutus kaiuttimiin → rivi jokaisesta. `este(kaiutin)` → (syy, selite) tai None. `voimassa()` epätosi = hälytys ehdittiin päättää."""
        palo = kuulutus.laji == "palo"
        await self._keskeyta_testi()
        # Tästä jonoon lisäämiseen ei odoteta mitään, joten kuittaus ei pääse väliin.
        if voimassa is not None and not voimassa():
            return [{"tunnus": k.tieto.tunnus, "nimi": k.tieto.nimi, "kuuluu": False, "syy": "kuitattu", "selite": "Hälytys on jo kuitattu."} for k in ks]
        if palo and kuulutus.toisto and kuulutus.halytys not in self.palot:
            kuulutus = self._luupit.get("palo", (None, None))[1] or self._oma_palo()       # luupin hälytys kuitattiin juuri
        if kuulutus.toisto and kuulutus is not self._luupit.get(kuulutus.laji, (None, None))[1]:
            self._luupit[kuulutus.laji] = (avain, kuulutus)
        if palo:
            self._palokuulutus = self._luupit.get("palo", (None, kuulutus))[1]
        rivit, odottavat = [], []
        for k in ks:
            h = k.halytys()
            if not h["kuuluu"]:
                if palo and not k.tieto.katkaistu and not k.yhdistaa:
                    k.kerta, k.seuraava = 0, time.monotonic()
                    self._heraa.set()
            elif este is not None and (e := este(k)):
                h = {"kuuluu": False, "syy": e[0], "selite": e[1]}
            else:
                soi_jo = k.kuuluttaja.soi and (kuulutus.laji not in kuulutusaanet.KRIITTISET or k.kuuluttaja.nyt.laji == kuulutus.laji)
                alkava = k.kuuluttaja.alkamassa(kuulutus.laji) if kuulutus.laji in kuulutusaanet.KRIITTISET else None
                alku = k.kuuluttaja.lisaa(self._musiikin_yli(k, kuulutus))
                if alku is not None and alkava is not None:
                    alku = alkava              # toistuvan hälytyksen kierros alkaa juuri: oma vuoro tulisi vasta sen jälkeen
                if alku is None:
                    h = {"kuuluu": False, "syy": "varattu", "selite": "Kaiuttimessa on tärkeämpi kuulutus käynnissä."}
                else:
                    odottavat.append((len(rivit), alku, soi_jo, k.kuuluttaja))
            rivit.append({"tunnus": k.tieto.tunnus, "nimi": k.tieto.nimi, "kuuluu": h["kuuluu"], "syy": h["syy"],
                          "selite": None if h["kuuluu"] else h["selite"]})
        if odottavat:
            # Vastaa vasta, kun tiedetään, alkoiko ääni. Vuoroaan odottava kuulutus lasketaan kuuluvaksi, jos edellinen jo soi.
            uudet = [(a, kuuluttaja) for _i, a, soi_jo, kuuluttaja in odottavat if not soi_jo]
            if uudet:
                await asyncio.wait([a for a, _k in uudet], timeout=ALKU_ODOTUS_S + (0 if kuulutus.laji in kuulutusaanet.KRIITTISET else LIUKU_ALAS_S))
                # 🔴 «Ei kuulu» käynnistää varatien, joten Music Assistant saa kaiuttimen aina ennen vastausta.
                if kesken := [asyncio.ensure_future(kuuluttaja.vapautettu(a)) for a, kuuluttaja in uudet if not a.done()]:
                    for t in (await asyncio.wait(kesken, timeout=VAPAUTUS_KATTO_S))[1]:
                        t.cancel()
            for i, alku, soi_jo, _k in odottavat:
                if not (alku.result() if alku.done() else soi_jo):
                    rivit[i].update(kuuluu=False, syy="aani_ei_valmis", selite=EI_KUULU["aani_ei_valmis"])
        return rivit

    def vesi_ohi(self):
        """Vuoto kuitattiin: vesikuulutus katkeaa heti."""
        self.vedet = {}
        self._luupit.pop("vesi", None)
        for k in self.kaiuttimet.values():
            k.kuuluttaja.vesi_ohi()

    def _vesiluuppi(self, k):
        """Voimassa olevan vesivuodon toistuva kuulutus, jos se kuuluu kaiuttimeen `k` ja kaiutin on valmis. Muuten None."""
        v = self._luupit.get("vesi", (None, None))[1] if self.vesi_asti > time.monotonic() else None
        return v if v is not None and (v.kohteet is None or k.tieto.tunnus in v.kohteet) and k.halytys()["kuuluu"] else None

    def _oma_palo(self):
        """Voimassa olevan hälytyksen oma toistuva ääni: äänite, puhe tai ilman niitä kova merkkiääni."""
        halytys = max(self.palot, key=self.palot.get)
        avain, aanet, voimakkuus = self._paloaani.get(halytys, (None, [MERKIT["palo_yksin"]], None))
        if avain is None:
            aanet = [*aanet, hiljaisuus(kuulutusaanet.KIERROSTAUKO_S)]
        kuulutus = Kuulutus("palo", voimakkuus or LAJIT["palo"], aanet, toisto=True, halytys=halytys)
        self._luupit["palo"], self._palokuulutus = (avain, kuulutus), kuulutus
        return kuulutus

    def _vaihda_palo(self, halytys):
        """🔴 Kuitatun hälytyksen ääni vaihtuu yhä jatkuvan ääneen, ei hiljaisuuteen eikä väärään huoneeseen."""
        kuulutus, heti = self._palokuulutus, False
        if kuulutus is None or kuulutus.halytys == halytys:
            kuulutus, heti = self._oma_palo(), True
        for k in self.kaiuttimet.values():
            # Myös kaiutin, joka ei ole juuri nyt valmis: siihen jäänyt kuitattu ääni jatkuisi, kun se palaa.
            k.kuuluttaja.palo_vaihda(halytys, kuulutus, heti and k.halytys()["kuuluu"])

    async def palo_ohi(self, halytys=None):
        """Päätä yksi hälytys, tai kaikki, jos tunnusta ei anneta. Vanhan hälytyksen kuittaus ei koske uutta."""
        if halytys is None:
            self.palot = {}
            self._palotieto, self._paloaani = {}, {}
        else:
            self.palot.pop(halytys, None)
            self._palotieto.pop(halytys, None)
            self._paloaani.pop(halytys, None)
        if self.palot:
            self._vaihda_palo(halytys)
            return
        self._palokuulutus = None
        self._luupit.pop("palo", None)
        # Palo keskeytti vuodon kuulutuksen: se jatkuu heti, ei vasta seuraavasta pyynnöstä.
        await asyncio.gather(*[k.kuuluttaja.palo_ohi(self._vesiluuppi(k)) for k in self.kaiuttimet.values()])

    # ── Yhteenveto ──

    def tila(self):
        ks = [self.kaiuttimet[t] for t in self.varasto.kaiuttimet]
        ei = [k.tieto.tunnus for k in ks if not k.halytys()["kuuluu"]]
        yhdistetyt = [k for k in ks if k.tila == "yhdistetty"]
        ma = [k for k in yhdistetyt if k.soitin.yhdistetty]
        if not yhdistetyt:
            musiikki = {"tila": "ei_kaiuttimia", "selite": "Yhtään kaiutinta ei ole yhteydessä."}
        elif len(ma) == len(yhdistetyt):
            musiikki = {"tila": "yhdistetty", "selite": "Music Assistant löytyi."}
        else:
            musiikki = {"tila": "osittain" if ma else "ei_loydy", "selite": next(k for k in yhdistetyt if k not in ma).soitin.selite}
        haku = next((t.id for t in self.tehtavat.values() if t.laji == "haku" and t.tila == "kaynnissa"), None)
        bt_virhe = None
        try:
            self.bt.sovitin()
        except Virhe as v:
            bt_virhe = v.json()
        return {"versio": VERSIO, "rajapinta": 1, "asetukset": {"pida_laturissa": self.varasto.pida_laturissa}, "sovittimet": self.sovittimet(), "bluetooth_virhe": bt_virhe, "oletussovitin": next((s["tunnus"] for s in self.sovittimet() if s["osoite"] == self.oletussovitin()), None), "musiikki": musiikki,
                "kaiuttimet": [k.json() for k in ks], "haku": haku,
                "halytys": {"kaikki_kuuluvat": bool(ks) and not ei, "ei_kuulu": ei, "palo_kaynnissa": bool(self.palo_asti), "vesi_kaynnissa": bool(self.vesi_asti)}}
