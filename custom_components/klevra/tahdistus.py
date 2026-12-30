"""🎯 Kaiuttimien tahdistus puhelimen mikrofonilla (Niko 28.12.2026 klo 16.41: «Rakenna tahdistus mallikuvien mukaan»).

Puhelin kuuntelee kaiuttimia vuorotellen ja kertoo, paljonko kukin soi muita myöhemmin. Mittausääni ja mykistys ovat Music Assistantin
(2.11) omaa kalibrointia (`sendspin/calibration/*`): se ryhmittää kaiuttimet, nollaa viiveet mittauksen ajaksi, soittaa äänen tasan kerran
sekunnissa samaa reittiä kuin musiikin ja palauttaa lopuksi mykistykset, ryhmät, viiveet ja musiikin. Klevra lisää tähän:

🔴 Hälytys ja jokainen kuulutus keskeyttävät mittauksen heti: ensin mykistys pois kaikilta, sitten istunto kiinni.
🔴 Puhelin ei ole kuulunut 30 sekuntiin → kaikki palautetaan ilman puhelinta. Music Assistantin oma raja olisi kolme minuuttia.
🔴 Keskeytynyt Home Assistant: istunto ja voimakkuudet ovat levyllä ennen muutosta, ja käynnistys palauttaa ne.
🔴 Viiveet muuttuvat vain erillisellä pyynnöllä mittauksen jälkeen, kaikki tai ei mitään. Entiset arvot ovat levyllä.
🔴 Music Assistant ei ota mittaukseen ryhmän johtajaa, jolla on jäseniä ja musiikki soi tai on tauolla (models/player_state.py `_can_group_with`).
Siksi johtaja otetaan viimeisenä, ja jos ryhmään jää joku mittauksen ulkopuolelta, johtajan musiikki pysäytetään mittauksen ajaksi.
🔴 Ääntä ei tule tänne: puhelimesta tulevat vain laite, ero ja hajonta.

«Kuuntele ja hienosäädä» (Niko 29.12.2026 klo 19.20) on sama istunto, mutta kaikki kaiuttimet kuuluvat yhtä aikaa ja viiveet ovat voimassa:
🔴 Vaihetta edeltävät viiveet luetaan ja kirjataan levylle (`korjattava`) ennen istuntoa. Music Assistant palauttaa vain nollaamansa viiveet, joten
säädetty nolla jäisi muuten voimaan. Vain «Valmis» vaihtaa palautettavaksi uudet arvot; jokainen muu loppu palauttaa vanhat.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import secrets
import time

from . import yhdessa
from .kaiuttimet import teksti
from .yhdessa import KOE_RAJA_S, VIIVE, VIIVE_MAX_MS, YhdessaVirhe, cast_laite, on_cast, ulostulot

_LOGGER = logging.getLogger(__name__)

AVAIN = "klevra_tahdistus"
PUHELIN_RAJA_S = 30                # näin kauan puhelin saa olla vaiti
KESTO_RAJA_S = 900
VAHTI_VALI_S = 1
SYKE_VALI_S = 5                    # Music Assistantille: istunto on yhä elossa
MA_POISSA_S = 15
ALOITUS_RAJA_S = 60
VUORO_RAJA_S = 15
LOPETUS_RAJA_S = 20
LOPETUS_YRITYKSIA = 9              # × 20 s: sen jälkeen Music Assistant on lopettanut istunnon itse
PALAUTUS_VALI_S = 20
PALAUTUS_VALI_MAX_S = 300
TASO_MAX = 40                      # mittausääni alkaa enintään tästä. Varovainen valinta, ei mittaustulos
TASO_PORTAAT = (TASO_MAX, 55, 70)  # «Kovempi mittausääni» ja heikko kuuluvuus: porras kerrallaan. 🔴 Viimeinen on katto, hiljaisena aikana ensimmäinen
ASKELEET = (5, 20)                 # hienosäädön askel millisekunteina
MUSIIKKI_IKA_S = 1800              # näin vanha merkintä ei enää käynnistä musiikkia
MUSIIKKI_LUKUJA = 3
MUSIIKKI_YRITYKSIA = 5             # Music Assistantin hylkäyksiä, ennen kuin luovutaan
JONO_TYHJA = 8                     # music_assistant_models.errors.QueueEmpty
LAITTEITA_MAX = 8
ERO_MAX_MS = 500                   # ääni toistuu sekunnin välein: suurempi ero sekoittuisi seuraavaan ääneen
HAJONTA_MAX_MS = 20
EI_KORJATA_MS = 10                 # mittaustarkkuuden sisällä
NOUSU_MAX_MS = 1000
TULOS_IKA_S = 3600
MITTAUKSIA = 20
MITTAUS_IKA_S = 7 * 86400

VIRHEET = {
    "epaonnistui": ("Mittaus ei onnistunut.", "Yritä hetken päästä uudelleen."),
    "kuulutus": ("Kuulutus keskeytti mittauksen.", "Yritä hetken päästä uudelleen."),
    "halytys": ("Hälytys keskeytti mittauksen.", "Kaiuttimet ovat taas käytössä. Aloita alusta, kun hälytys on ohi."),
    "palohalytys": ("Palohälytys on käynnissä.", "Mittaus on lopetettu. Yritä uudelleen, kun hälytys on ohi."),
    "puhelin_katosi": ("Puhelimeen ei saatu yhteyttä 30 sekuntiin.", "Kaiuttimet palautettiin ennalleen. Aloita alusta."),
    "aika_loppui": ("Mittaus kesti liian kauan.", "Kaiuttimet palautettiin ennalleen. Aloita alusta."),
    "katkesi": ("Mittausääni katkesi.", "Kaiuttimet palautettiin ennalleen. Aloita alusta."),
    "kaynnissa": ("Mittaus on jo käynnissä.", "Lopeta se ensin tai odota hetki."),
    "vahvista": ("Vahvista ensin mittaus.", "Musiikki pysähtyy mittauksen ajaksi."),
    "hiljaista": ("Nyt on hiljainen aika.", "Vahvista, että mittausääni saa soida."),
    "mykistetty": ("Kaiutin on mykistetty tai sen äänenvoimakkuus on 0.", "Nosta äänenvoimakkuutta ja yritä uudelleen."),
    "ei_yhteytta": ("Kaiutin ei ole yhteydessä.", "Tarkista, että siinä on virta, ja yritä uudelleen."),
    "ei_yhdessa": ("Laite ei soi samassa ryhmässä muiden kanssa.", "Ota ensin käyttöön «Soi yhdessä muiden kanssa»."),
    "ei_istuntoa": ("Mittaus ei ole enää käynnissä.", "Aloita mittaus uudelleen."),
    "epavarma": ("Tulos vaihteli liikaa.", "Mittaa uudelleen lähempänä kaiuttimia ja hiljaisessa huoneessa."),
    "ei_tulosta": ("Tulosta ei ole tai se on vanhentunut.", "Mittaa uudelleen."),
    "ei_entisia": ("Entisiä viiveitä ei ole tallessa.", None),
    "ei_muuttunut": ("Viiveitä ei saatu muutettua.", "Entiset viiveet ovat voimassa. Yritä uudelleen."),
    "kaiutin_esti": ("Kaiutin ei päässyt mukaan mittaukseen.", "Poista se valinnasta ja mittaa muut kaiuttimet."),
    "tallennus_kesken": ("Osa viiveistä on vielä tallentamatta.", "Klevra tallentaa ne itse, kun kaiutin vastaa."),
    "ei_saadettavissa": ("Näiden kaiuttimien viivettä ei voi säätää.", "Tarkista, että kaiuttimissa on virta, ja yritä uudelleen."),
    "raja": ("Viivettä ei voi muuttaa enempää.", "Säädä toista kaiutinta toiseen suuntaan."),
    "ei_vastannut": ("Laite ei vastannut mittauksen aloitukseen.", "Mittaa muut kaiuttimet tai yritä uudelleen."),
    "palautus_kesken": ("Osa viiveistä jäi muuttamatta.", "Klevra palauttaa entiset viiveet itse."),
}


class TahdistusVirhe(YhdessaVirhe):
    """Sama muoto kuin yhteissoiton virheellä, omat tekstit ensin."""

    def __init__(self, koodi):
        super().__init__(koodi, *(VIRHEET.get(koodi) or yhdessa.VIRHEET[koodi]))


ESTON_OHJE = {                      # Music Assistantin kieltäytymisen syy → mitä käyttäjä tekee
    "ryhman_johtaja": "Pysäytä musiikki ja yritä uudelleen, tai poista kaiutin valinnasta ja mittaa muut.",
    "mykistetty": "Nosta sen äänenvoimakkuutta ja yritä uudelleen, tai poista se valinnasta ja mittaa muut.",
    "ei_yhteytta": "Tarkista, että siinä on virta, tai poista se valinnasta ja mittaa muut.",
}

ESTON_SELITE = {                    # sama syy yhden kaiuttimen kohdalle, kun muut jatkavat
    "ryhman_johtaja": "Kaiutin johtaa soivaa ryhmää.", "mykistetty": VIRHEET["mykistetty"][0], "ei_yhteytta": VIRHEET["ei_yhteytta"][0],
    "ei_vaimennu": "Kaiutinta ei saatu hiljaiseksi muiden mittauksen ajaksi.", "ei_kelpaa": "Kaiutin ei tue mittausta.", "yhteys_vaihtuu": "Kaiuttimen yhteys oli juuri vaihtumassa.",
}
# Music Assistantin kieltäytyminen, joka ei koske nimettyä kaiutinta: (viesti, ohje)
YLEINEN_SYY = {
    "ryhman_johtaja": ("Yksi kaiuttimista johtaa soivaa ryhmää.", "Pysäytä musiikki ja yritä uudelleen."),
    "ei_vaimennu": ("Yhtä kaiuttimista ei saatu hiljaiseksi.", "Mittaa kaiuttimet kaksi kerrallaan. Näin näet, mikä niistä estää mittauksen."),
    "mykistetty": ("Yksi kaiuttimista on mykistetty tai sen äänenvoimakkuus on 0.", "Nosta äänenvoimakkuutta ja yritä uudelleen."),
    "ei_kelpaa": ("Yksi kaiuttimista ei tue mittausta.", "Mittaa kaiuttimet kaksi kerrallaan. Näin näet, mikä niistä estää mittauksen."),
    "yhteys_vaihtuu": ("Yhden kaiuttimen yhteys oli juuri vaihtumassa.", "Odota minuutti ja yritä uudelleen."),
    "ei_yhteytta": ("Yhteen kaiuttimista ei saatu yhteyttä.", "Tarkista, että kaikissa valituissa kaiuttimissa on virta."),
    "varattu": ("Yksi kaiuttimista soittaa juuri nyt.", "Pysäytä musiikki ja yritä uudelleen."),
    "istunto": ("Music Assistantissa on jo toinen mittaus käynnissä.", "Lopeta se tai odota muutama minuutti ja yritä uudelleen."),
}
MITTAAMATTA = ("ei_kuulu", "vaihtelee", "muuttui")     # puhelimen syyt kaiuttimelle, jonka tulos ei kelpaa

# ── Puhtaat funktiot ─────────────────────────────────────────────────────

def johtajat(soittimet):
    """{pid: [jäsenet]} soittimista, joiden ryhmä soi tai on tauolla. Pysähtyneen ryhmän johtajan Music Assistant ottaa mittaukseen."""
    ulos = {}
    for pid, p in soittimet.items():
        jasenet = [x for x in p.get("group_members") or [] if x != pid]
        if jasenet and p.get("playback_state") in ("playing", "paused"):
            ulos[pid] = jasenet
    return ulos


def yleinen_syy(tekninen, klevran_oma):
    """(viesti, ohje) virheelle, jonka estävää kaiutinta ei tunneta. Tuntemattomasta näkyy virhekoodi: tyyppi ja numero, ei virheen tekstiä (siinä voi olla nimi)."""
    if tekninen["tunnus"] in YLEINEN_SYY:
        return YLEINEN_SYY[tekninen["tunnus"]]
    koodi = " ".join(str(x) for x in (tekninen["tyyppi"], tekninen["error_code"]) if x is not None)
    if klevran_oma:
        viesti = "Mittaus pysähtyi Klevran omaan virheeseen."
    elif tekninen["komento"] == "sendspin/calibration/start_session":
        viesti = "Music Assistant ei aloittanut mittausta."
    else:
        viesti = "Music Assistant hylkäsi mittauksen komennon."
    return viesti, f"Yritä uudelleen. Jos sama toistuu, ilmoita virhekoodi: {koodi}."


def estajat(virhe, soittimet):
    """Soittimet, joista Music Assistantin virhe kertoo: komennon soitin, tunnus tai nimi virheen tekstissä. Tyhjä = ei tiedossa."""
    if virhe.ma_soitin in soittimet:
        return [virhe.ma_soitin]
    t = virhe.ma_teksti
    osumat = [pid for pid in soittimet if pid in t]
    if osumat:
        return osumat
    # Pisin nimi ensin ja pois tekstistä: «Sauna» ei osu nimeen «Sauna 2»
    for pid, nimi in sorted(((pid, str(p.get("name") or "")) for pid, p in soittimet.items()), key=lambda x: -len(x[1])):
        if nimi and re.search(rf"(?<!\w){re.escape(nimi)}(?!\w)", t):
            osumat.append(pid)
            if not any(p.get("name") == nimi for x, p in soittimet.items() if x not in osumat):
                t = t.replace(nimi, " ")
    return osumat


def _luku(x, alin, ylin):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and alin <= x <= ylin


def laske(erot, vanhat, saadettavat):
    """(uudet, jaljella): uusi viive ja nykyinen myöhästyminen millisekunteina.

    Mittaus tehdään viive nollassa. Vertailukohta on laite, joka soi nyt eniten edellä: sen viive ei muutu, ja muut aikaistetaan sen tahtiin (suurempi
    viive aikaistaa). Alle EI_KORJATA_MS:n ero on mittaustarkkuuden sisällä, joten sitä ei korjata.
    Laite, jonka viivettä ei voi säätää täältä, soi mittauksessa jo omalla viiveellään: sille luku on lisäys."""
    nyt = {k: v - ((vanhat.get(k) or 0) if k in saadettavat else 0) for k, v in erot.items()}
    eka = min(nyt.values())
    jaljella = {k: round(v - eka) for k, v in nyt.items()}
    korjaus = {k: v if v >= EI_KORJATA_MS else 0 for k, v in jaljella.items()}
    uudet = {k: (vanhat.get(k) or 0) + korjaus[k] if k in saadettavat else korjaus[k] for k in erot}
    if any(vanhat.get(k) is None for k in saadettavat) or max(uudet.values()) > NOUSU_MAX_MS:
        alin = min(erot.values())                          # lähtöarvoa ei tiedetä tai toistuvat mittaukset nostivat kaikkia: alusta, aikaisin saa nollan
        uudet = {k: round(v - alin) for k, v in erot.items()}
    return uudet, jaljella


def siirra(viiveet, pid, muutos_ms):
    """(uudet, nosto): yhden kaiuttimen viivettä muutetaan. Suurempi viive = ääni kuuluu aikaisemmin.

    Nollassa olevaa ei voi myöhästää enempää: silloin muita aikaistetaan puuttuva määrä (`nosto`), ja kaiuttimien ero muuttuu juuri pyydetyn verran."""
    uusi = viiveet[pid] + muutos_ms
    nosto = max(0, -uusi)
    return {k: max(0, uusi) if k == pid else v + nosto for k, v in viiveet.items()}, nosto


def tasaa(viiveet, nosto):
    """Yhteinen nosto pois niin pitkälle kuin mahdollista: kaiuttimien keskinäinen ero ei muutu, mutta ne pysyvät tahdissa valitsemattomien kanssa."""
    pois = min(nosto, *viiveet.values()) if viiveet else 0
    return {k: v - pois for k, v in viiveet.items()}


def viiveen_kesto(laji, heti, ero_ms):
    """(sekuntia, hidas): milloin viiveen muutos kuuluu. Paneeli kuroo pienen muutoksen 4 ms sekunnissa ja hyppää yli 40 ms:n (SoitinYdin.java)."""
    if laji == "paneeli":
        return (1 + ero_ms / 4 if ero_ms <= 40 else 2), False
    if laji == "klevra" and not heti:
        return 1 + ero_ms / 2, True
    return 1, False


def vaihtelu(mittaukset, joukko):
    """Saman kaiutinjoukon mittaukset rinnakkain: muuttuuko ero uuden yhteyden jälkeen. Vertailukohta on joukon ensimmäinen."""
    joukko = sorted(joukko)
    samat = [m["erot"] for m in mittaukset if sorted(m["erot"]) == joukko]
    if len(joukko) < 2 or not samat:
        return None
    rivit = {}
    for k in joukko[1:]:
        erot = [round(m[k] - m[joukko[0]]) for m in samat]
        rivit[k] = {"erot": erot, "vaihtelu_ms": max(erot) - min(erot)}
    return {"vertailu": joukko[0], "maara": len(samat), "rivit": rivit}


class Tahdistus:
    def __init__(self, hass, varasto=None, kello=time.monotonic, aika=time.time):
        self.hass, self._varasto, self._kello, self._aika = hass, varasto, kello, aika
        self._muisti = None          # {"istunto": [pid], "tasot": {pid: ennen}, "asetetut": {pid: [Klevran asettamat tasot]}, "korjattava": {pid: ms}, "musiikki": {pid: {aika, jasenet}}, "tulos", "entiset", "mittaukset"}
        self.istunto = None          # {id, pidt, eidt: {pid: eid}, tila: aloittaa|valmis|lopettaa, kuuluu, vuoro, saadettavat, alkoi, puhelin, ma}
        self.loppu = None            # {istunto, syy, virhe}
        self.muutos = None           # {laji: kayta|palauta, tila: kaynnissa|valmis|virhe, virhe}
        self._aloitus = self._ajo = self._muutosajo = self._palauttaja = None
        self._pyynto = None          # syy, johon istunto lopetetaan
        self._ennen = {}             # {eid: voimakkuus 1–100} juuri ennen istuntoa
        self._lukko = asyncio.Lock()

    # ── Muisti ──

    async def _lue(self):
        if self._muisti is None:
            if self._varasto is None:
                from homeassistant.helpers.storage import Store

                self._varasto = Store(self.hass, 1, "klevra.tahdistus")
            d = await self._varasto.async_load()
            d = d if isinstance(d, dict) else {}

            def luvut(x):
                return {str(k): v for k, v in x.items() if _luku(v, 0, VIIVE_MAX_MS)} if isinstance(x, dict) else {}
            e = d.get("entiset")
            self._muisti = {"istunto": [str(x) for x in d.get("istunto") or []], "tasot": luvut(d.get("tasot")),
                            "asetetut": {str(k): [x for x in v if _luku(x, 1, 100)] for k, v in d["asetetut"].items() if isinstance(v, list)} if isinstance(d.get("asetetut"), dict) else {},
                            "korjattava": luvut(d.get("korjattava")),
                            "musiikki": {str(k): {"aika": v["aika"], "jasenet": [str(x) for x in v.get("jasenet") or []]} for k, v in d["musiikki"].items()
                                         if isinstance(v, dict) and _luku(v.get("aika"), 0, 1e12)} if isinstance(d.get("musiikki"), dict) else {},
                            "tulos": d.get("tulos") if isinstance(d.get("tulos"), dict) else None,
                            "entiset": {"aika": e.get("aika"), "viiveet": luvut(e.get("viiveet"))} if isinstance(e, dict) and e.get("viiveet") else None,
                            "mittaukset": [m for m in d.get("mittaukset") or [] if isinstance(m, dict) and isinstance(m.get("erot"), dict)]}
        return self._muisti

    async def _kirjaa(self, **m):
        self._muisti.update(m)
        await self._varasto.async_save(self._muisti)

    # ── Tila ──

    @property
    def _y(self):
        return yhdessa.hae(self.hass)

    def kesken(self):
        """Istunto tai viiveiden muutos on kesken: muu Klevra ei koske näihin soittimiin."""
        return self.istunto is not None or self._muutosajo is not None and not self._muutosajo.done()

    async def tila(self, tiedot):
        """Sovellus lukee tätä muutaman sekunnin välein. Istunnon tunnus kertoo samalla, että puhelin on yhä mukana."""
        self._puhelin_kuuluu(tiedot)
        await self._lue()
        try:
            async with asyncio.timeout(yhdessa.LUKU_RAJA_S):
                kaikki, valmiit = await self._soittimet()
        except TimeoutError:
            raise TahdistusVirhe("ma_ei_vastaa") from None
        lajit = self._lajit()
        rivit = [r for p in kaikki if (r := self._rivi(p, valmiit, lajit)) is not None]
        i, m = self.istunto, self._muisti
        return {"soittimet": sorted(rivit, key=lambda r: (r["nimi"].lower(), r["media_player"])),
                "istunto": {"id": i["id"], "tila": i["tila"], "kuuluu": i["eidt"].get(i["kuuluu"]), "vuoro": i["vuoro"], "soittimet": [i["eidt"][x] for x in i["pidt"]],
                            "laji": i["laji"], "pois": [_ilman_pid(x) for x in i["pois"]], "taso": i["tasot"].get(i["kuuluu"]),
                            **({"viiveet": self._viiveet_ulos(i)} if i["laji"] == "hienosaato" and i["tila"] == "valmis" else {})} if i else None,
                "loppu": dict(self.loppu) if self.loppu else None, "muutos": dict(self.muutos) if self.muutos else None,
                "tulos": self._tulos_ulos(m["tulos"]), "entiset": self._entiset_ulos(m["entiset"]), "vaihtelu": self._vaihtelu_ulos()}

    def _puhelin_kuuluu(self, tiedot):
        i = self.istunto
        if i is not None and tiedot.get("istunto") == i["id"]:
            i["puhelin"] = self._kello()

    async def _soittimet(self):
        """(kaikki soittimet, {pid: rivi} niistä, joilla mittauksen voi tehdä)."""
        valmiit = {str(r.get("player_id")): r for r in await self._y._ma("sendspin/calibration/eligible_players") or [] if isinstance(r, dict)}
        return await self._y.soittimet(), valmiit

    def _lajit(self):
        """({media_player: laji}, kuuluuko viiveen muutos Klevran kaiuttimessa heti). Lisätieto: virhe ei estä mittausta."""
        from .kaiuttimet import AVAIN as KAIUTTIMET

        k = self.hass.data.get(KAIUTTIMET)
        try:
            return ({**dict.fromkeys(k.omat(), "klevra"), **{p["media_player"]: "paneeli" for p in k.paneelit() or []}}, k.viive_heti) if k is not None else ({}, False)
        except Exception as e:  # noqa: BLE001
            _LOGGER.debug("Klevra: kaiuttimien lajia ei luettu (%s)", type(e).__name__)
            return {}, False

    def _rivi(self, p, valmiit, lajit=({}, False)):
        pid = p["player_id"]
        eid, cast, r = self._y.entiteetti(pid), cast_laite(p), valmiit.get(pid)
        if eid is None or not cast and sendspin(p) is None or p.get("type") not in (None, "player", "stereo_pair"):
            return None
        if cast and self._y._tv_kiinni(self._y.sama_laite(p)):
            tila = "tv_kiinni"
        elif cast and not on_cast(p) or p.get("available") is False:
            tila = "ei_yhteytta"
        elif r is None:
            tila = "ei_yhdessa" if cast else "ei_yhteytta"
        else:
            # Istunnon oma mykistys ei ole käyttäjän mykistys
            tila = "mykistetty" if r.get("silent") is True and not (self.istunto and self.istunto.get("oma") and pid in self.istunto["pidt"]) else "valmis"
        return {"media_player": eid, "nimi": teksti(p.get("name"), 60) or "Kaiutin", "tila": tila, "cast": cast, "soi": p.get("playback_state") == "playing",
                "laji": "boksi" if cast else lajit[0].get(eid, "muu")}

    def _eid(self, pid):
        return self._y.entiteetti(pid)

    def _tulos_ulos(self, t):
        if not t or not 0 <= self._aika() - t["aika"] <= TULOS_IKA_S:
            return None
        rivit = [{**{k: v for k, v in r.items() if k != "pid"}, "media_player": eid} for r in t["rivit"] if (eid := self._eid(r["pid"]))]
        return {"istunto": t["istunto"], "aika": int(t["aika"]), "tahdissa": t["tahdissa"], "kaytossa": t["kaytossa"], "rivit": rivit,
                "mittaamatta": [{**{k: v for k, v in r.items() if k != "pid"}, "media_player": eid} for r in t.get("mittaamatta") or [] if (eid := self._eid(r["pid"]))]}

    def _entiset_ulos(self, e):
        rivit = [{"media_player": eid, "viive_ms": ms} for pid, ms in (e or {"viiveet": {}})["viiveet"].items() if (eid := self._eid(pid))]
        return {"aika": int(e["aika"]), "rivit": rivit} if rivit else None

    def _vaihtelu_ulos(self):
        m = self._muisti["mittaukset"]
        v = vaihtelu(m, m[-1]["erot"]) if m else None
        eka = self._eid(v["vertailu"]) if v else None
        if eka is None:
            return None
        rivit = [{"media_player": eid, **r} for pid, r in v["rivit"].items() if (eid := self._eid(pid))]
        return {"maara": v["maara"], "vertailu": eka, "rivit": rivit}

    # ── Istunto ──

    async def aloita(self, tiedot):
        """{media_playerit, vahvistettu, hiljainen_ok?, uusi_vertailu?, jatka_muilla?} → {istunto}. Eteneminen: `tila().istunto`.

        `jatka_muilla`: kaiutin, joka ei pääse mukaan, jää pois nimineen ja syineen (`istunto.pois`), ja vähintään kaksi muuta jatkaa."""
        return await self._varaa(tiedot, "mittaus")

    async def kuuntele_kaikki(self, tiedot):
        """Sama pyyntö kuin aloita → {istunto}: mittausääni kaikista valituista yhtä aikaa nykyisillä viiveillä, viiveet säädettävissä (saada, valmis)."""
        return await self._varaa(tiedot, "hienosaato")

    async def _varaa(self, tiedot, laji):
        eidt = tiedot.get("media_playerit")
        if not isinstance(eidt, list) or not 2 <= len(eidt) <= LAITTEITA_MAX or not all(isinstance(e, str) for e in eidt) or len(set(eidt)) != len(eidt):
            raise TahdistusVirhe("vaara_pyynto")
        if tiedot.get("vahvistettu") is not True:
            raise TahdistusVirhe("vahvista")
        if self.kesken() or self._y.kesken():
            raise TahdistusVirhe("kaynnissa")
        self._esteet()
        if self._hiljaista() and tiedot.get("hiljainen_ok") is not True:
            raise TahdistusVirhe("hiljaista")
        pidt = {self._y._pid({"media_player": e}): e for e in eidt}
        nyt = self._kello()
        # Varattu ennen ensimmäistä odotusta: kaksi puhelinta ei saa aloittaa yhtä aikaa
        i = self.istunto = {"id": secrets.token_hex(8), "pidt": list(pidt), "eidt": pidt, "tila": "aloittaa", "kuuluu": None, "vuoro": 0,
                            "saadettavat": [], "alkoi": nyt, "puhelin": nyt, "ma": nyt, **self._uusi(laji), "jatka": tiedot.get("jatka_muilla") is True}
        self._pyynto, self.loppu, self._ennen = None, None, {}
        try:
            await self._lue()
            if self._palautettavaa():
                await self._palauta_kerran()
                # Kesken jäänyt viive ei estä: tv-boksi ottaa sen vastaan vasta, kun istunto avaa sen, ja istunnon loppu kirjoittaa sen
                if self._muisti["istunto"] or self._muisti["tasot"]:
                    raise TahdistusVirhe("kaynnissa")
            kaikki, valmiit = await self._soittimet()
            rivit = {p["player_id"]: (p, r) for p in kaikki if p["player_id"] in pidt and (r := self._rivi(p, valmiit))}
            huonot = {pid: rivit[pid][1]["tila"] if pid in rivit else "ei_loydy" for pid in pidt if pid not in rivit or rivit[pid][1]["tila"] != "valmis"}
            if huonot:
                nimet = {p["player_id"]: p for p in kaikki}
                self._jata_pois(i, huonot, nimet)
                if not i["jatka"] or len(i["pidt"]) < 2:
                    # oma teksti tilalle: ei_yhteytta, ei_yhdessa, mykistetty, tv_kiinni, ei_loydy
                    raise estyi(i["pois"])
            if tiedot.get("uusi_vertailu") is True:
                await self._kirjaa(mittaukset=[])
        except BaseException:
            self.istunto = None
            raise
        self._ajo = self.hass.async_create_background_task(self._aja(i, {pid: p for pid, (p, _) in rivit.items() if pid in i["pidt"]}), "klevra_tahdistus")
        return {"istunto": i["id"]}

    @staticmethod
    def _uusi(laji):
        """Istunnon omat tiedot: pois jääneet, nostetut voimakkuudet ja hienosäädön viiveet."""
        return {"laji": laji, "jatka": False, "pois": [], "vaiti": [], "tasot": {}, "alku": {}, "viiveet": {}, "nosto": 0, "muuttuu": {}, "tallenna": False, "viiveet_uudet": {}}

    def _jata_pois(self, i, syyt, soittimet):
        for pid, syy in syyt.items():
            i["pois"].append({"pid": pid, "media_player": i["eidt"][pid], "nimi": teksti((soittimet.get(pid) or {}).get("name"), 60) or "Kaiutin", "syy": syy, "selite": selite(syy)})
        i["pidt"] = [pid for pid in i["pidt"] if pid not in syyt]

    def _esteet(self):
        from . import soittovuoro

        if self._y._palo():
            raise TahdistusVirhe("palohalytys")
        if soittovuoro.hae(self.hass).este():
            raise TahdistusVirhe("kuulutus")

    def _hiljaista(self):
        from .kaiuttimet import AVAIN as KAIUTTIMET

        k = self.hass.data.get(KAIUTTIMET)
        return k is not None and k._hiljaista()

    async def _aja(self, i, soittimet):
        """Istunto alusta loppuun. Kaikki palautukset kulkevat tätä kautta, myös virheen ja perutun työn jälkeen."""
        syy, virhe, i["oma"], esto = "epaonnistui", None, True, None
        try:
            if i["laji"] == "hienosaato" and (syy := await self._viiveet_talteen(i, soittimet)):
                return
            if (syy := self._keskeytys(i)) is not None:    # 🔴 hälytys on voinut jo nostaa äänen: sen taso ei ole kaiuttimen oma
                return
            # 🚿 Suihkun ajaksi nostettu ääni ei ole kaiuttimen oma taso (suihkuaani_ha.py). Ei odotuksia tarkistuksen ja tasojen välissä.
            suihku, nostetut = self.hass.data.get("klevra_suihkuaani"), {pid: p.get("volume_level") for pid, p in soittimet.items()}
            if suihku is not None:
                soittimet = {pid: {**p, "volume_level": round(suihku.taso_ennen(i["eidt"][pid], p["volume_level"] / 100) * 100)} if _luku(p.get("volume_level"), 1, 100) else p
                             for pid, p in soittimet.items()}
            tasot = {pid: p["volume_level"] for pid, p in soittimet.items() if _luku(p.get("volume_level"), TASO_MAX + 1, 100)}
            self._ennen = {i["eidt"][pid]: p["volume_level"] for pid, p in soittimet.items() if _luku(p.get("volume_level"), 1, 100)}
            await self._kirjaa(istunto=i["pidt"], tasot={**tasot, **self._muisti["tasot"]}, asetetut={**self._muisti["asetetut"], **{pid: [TASO_MAX] for pid in tasot}})     # 🔴 levylle ennen muutosta
            for pid, p in soittimet.items():               # suihkun nostama hiljainen kaiutin tavalliselle tasolleen: yli TASO_MAX:n tasot ovat mittauksen muistissa
                if pid not in tasot and p.get("volume_level") != nostetut[pid] and (syy := await self._aseta_taso(i, pid, p["volume_level"])) is not None:
                    return
            for pid in tasot:
                if (syy := await self._aseta_taso(i, pid, TASO_MAX)) is not None:
                    return
            if suihku is not None:                         # 🔴 vasta nyt: jos komento jäi väliin, suihkuääni palauttaa tason itse
                await suihku.luovuta(set(i["eidt"].values()))
            syy = await self._kaynnista_kaikki(i, soittimet) or i["laji"] == "hienosaato" and await self._kaikki_kuuluviin(i) or None
            if syy is None:
                i["tila"] = "valmis"
                syy = await self._valvo(i)
        except YhdessaVirhe as e:
            syy, esto = self._pyynto or str(e), e          # hälytys on syy, vaikka se näkyi komennon virheenä
            _LOGGER.warning("Klevra: kaiuttimien mittaus ei alkanut (%s, %s)", syy, e.tekninen)       # ilman nimiä: tekninen on vain tunnuksia
        except asyncio.CancelledError:
            syy = "sammui"
            raise
        except Exception as e:  # noqa: BLE001 — sovellus saa aina vastauksen; virheen tekstissä voi olla soittimen nimi
            syy, esto = self._pyynto or "epaonnistui", e   # `syy` on tässä jo None hälytystarkistuksen jäljiltä
            _LOGGER.warning("Klevra: kaiuttimien mittaus ei onnistunut (%s)", type(e).__name__)
        finally:
            i["tila"] = "lopettaa"
            koodi = None if syy in ("valmis", "lopetettu") else syy
            if syy != "sammui":                            # Home Assistant sammuu: palautus on levyllä ja jatkuu käynnistyksessä
                if koodi:                                  # 🔴 ääni takaisin ennen istunnon lopetusta, joka voi jonottaa aloituksen perässä
                    await self._mykistykset_pois(i)
                    if self._aloitus is not None and not self._aloitus.done():
                        self.hass.async_create_background_task(self._aanet_takaisin(i), "klevra_tahdistus_keskeytys")
                    self.hass.async_create_background_task(self._halytystaso(i), "klevra_tahdistus_halytystaso")
                await self._sulje()
                if syy == "valmis" and i["tallenna"]:
                    await self._muista_viiveet(i["viiveet_uudet"])
                if koodi:
                    virhe = self._virhe_ulos(koodi, esto, soittimet, i["vaiti"])
                elif i["tallenna"] and self._muisti["korjattava"]:
                    virhe = {"koodi": "tallennus_kesken", **TahdistusVirhe("tallennus_kesken").tiedot}
                if i.get("mittaus"):
                    await self._laske(i)
            self.loppu = {"istunto": i["id"], "syy": syy, "virhe": virhe, "laji": i["laji"], "pois": [_ilman_pid(x) for x in i["pois"]]}
            self.istunto = None

    async def _aseta_taso(self, i, pid, taso):
        """🔴 Tarkistus juuri ennen komentoa: hälytys käyttää samaa voimakkuutta. Syy, jos ei saa koskea."""
        if (syy := self._keskeytys(i)) is not None:
            return syy
        await self._y._ma("players/cmd/volume_set", player_id=pid, volume_level=taso)
        return None

    async def _halytystaso(self, i):
        """🔴 Komento ehti lähteä juuri ennen hälytystä: hälytyksen oma taso takaisin, kun mittaus ei enää lähetä mitään."""
        async with self._lukko:
            pass
        await self._halytystaso_eideille(list(i["eidt"].values()))

    async def _halytystaso_eideille(self, eidt):
        pt = self.hass.data.get("klevra_paloturva")
        try:
            if pt is not None:
                await pt.tasot_uudelleen(eidt)
        except Exception as e:  # noqa: BLE001 — hälytys asettaa tason joka toistolla itsekin
            _LOGGER.warning("Klevra: hälytyksen voimakkuutta ei saatu takaisin (%s)", type(e).__name__)

    async def _muista_viiveet(self, uudet):
        """Valmis: uusi arvo talteen, vaikka kaiuttimen viivettä ei tarvinnut enää muuttaa."""
        kaikki = {p["player_id"]: p for p in await self._soittimet_tai_ei()}
        for pid, ms in uudet.items():
            if pid not in self._muisti["korjattava"] and pid in kaikki and cast_laite(kaikki[pid]):
                await self._y._lue()
                await self._y._muista_viive(pid, ms)

    async def _soittimet_tai_ei(self):
        try:
            return await self._y.soittimet()
        except YhdessaVirhe:
            return []

    def _virhe_ulos(self, koodi, esto, soittimet, vaiti=()):
        """Sovellukselle: viesti nimineen, estäneet kaiuttimet ja Music Assistantin syy ilman nimiä."""
        t = VIRHEET.get(koodi) or yhdessa.VIRHEET.get(koodi)
        if not t:
            return None
        ulos = {"koodi": koodi, "viesti": t[0], "ohje": t[1]}
        if koodi == "ei_vastannut" and vaiti:
            nimet = ", ".join(teksti(soittimet[pid].get("name"), 60) or "Kaiutin" for pid in vaiti)
            ulos = {**ulos, "viesti": f"{nimet} {'eivät vastanneet' if len(vaiti) > 1 else 'ei vastannut'} mittauksen aloitukseen.", "estaneet": [e for pid in vaiti if (e := self._eid(pid))]}
        if isinstance(esto, YhdessaVirhe):
            tekninen = esto.tekninen
            estaneet = estajat(esto, soittimet) if koodi == "epaonnistui" and tekninen else []
            if estaneet:
                nimet = ", ".join(teksti(soittimet[pid].get("name"), 60) or "Kaiutin" for pid in estaneet)
                paate = "eivät päässeet" if len(estaneet) > 1 else "ei päässyt"
                ulos = {"koodi": "kaiutin_esti", "viesti": f"{nimet} {paate} mukaan mittaukseen.", "ohje": ESTON_OHJE.get(tekninen["tunnus"], VIRHEET["kaiutin_esti"][1]),
                        "estaneet": [e for pid in estaneet if (e := self._eid(pid))]}
            elif koodi == "epaonnistui" and tekninen:
                ulos["viesti"], ulos["ohje"] = yleinen_syy(tekninen, False)
        else:
            tekninen = {"komento": None, "tyyppi": type(esto).__name__, "error_code": None, "tunnus": None} if esto is not None else None
            if koodi == "epaonnistui" and tekninen:
                ulos["viesti"], ulos["ohje"] = yleinen_syy(tekninen, True)
        return {**ulos, "tekninen": tekninen} if tekninen else ulos

    async def _kaynnista_kaikki(self, i, soittimet):
        """Istunto käyntiin. `jatka`: estävä kaiutin jää pois ja muut yrittävät uudelleen, kun jäljellä on vähintään kaksi."""
        while True:
            virhe, estaneet = None, {}
            try:
                if (syy := await self._kaynnista(i, soittimet)) is None:
                    return None
                estaneet = dict.fromkeys(i["vaiti"], syy)
            except YhdessaVirhe as e:
                virhe, syy = e, str(e)
                estaneet = self._estaneet(e, soittimet)
            if not self._voi_jatkaa(i, estaneet):
                if virhe is not None:
                    raise virhe
                return syy
            _LOGGER.info("Klevra: mittaus jatkuu ilman estänyttä kaiutinta (%s)", ", ".join(sorted(set(estaneet.values()))))
            self._jata_pois(i, estaneet, soittimet)
            i["vaiti"] = []
            if not await self._ma_kiinni():
                return "katkesi"
            if (syy := self._keskeytys(i)) is not None:
                return syy
            await self._tuoreet(i, soittimet)
            await self._kirjaa(istunto=i["pidt"])

    @staticmethod
    def _estaneet(e, soittimet):
        return dict.fromkeys(estajat(e, soittimet), e.tekninen["tunnus"] or "muu") if str(e) == "epaonnistui" and e.tekninen else {}

    @staticmethod
    def _voi_jatkaa(i, estaneet):
        return bool(i["jatka"] and estaneet and len(set(i["pidt"]) - set(estaneet)) >= 2)

    async def _tuoreet(self, i, soittimet):
        """Soittimien tila on voinut muuttua äskeisessä istunnossa: ryhmän johtaja luetaan uudelleen."""
        nyt = {p["player_id"]: p for p in await self._y.soittimet() if p["player_id"] in i["pidt"]}
        if set(nyt) != set(i["pidt"]):
            raise TahdistusVirhe("ei_yhteytta")
        soittimet.clear()
        soittimet.update(nyt)

    async def _kaynnista(self, i, soittimet):
        """None = mittausääni soi ja kaikki ovat hiljaa. Muuten syy. Mukana ovat `soittimet`: hienosäätö avaa tv-boksin ensin yksin."""
        pidt = [pid for pid in i["pidt"] if pid in soittimet]
        johtaa = johtajat(soittimet)
        # Vain jos ryhmään jää joku mittauksen ulkopuolelta: muuten kaikki jäsenet lähtevät ennen johtajaa
        seis = [pid for pid, jasenet in johtaa.items() if not set(jasenet) <= set(soittimet)]
        # Näiden musiikkia Music Assistant ei jatka itse: pysäytetty johtaja ja Music Assistantin oma ryhmäsoitin
        jatkuu = {}
        for pid, p in soittimet.items():
            if p.get("playback_state") == "playing" and (pid in seis or p.get("active_group")):
                m = jatkuu.setdefault(p.get("active_group") or pid, {"aika": self._aika(), "jasenet": []})
                m["jasenet"] = sorted({*m["jasenet"], pid, *(p.get("group_members") or [])})
        if jatkuu:
            await self._kirjaa(musiikki={**self._muisti["musiikki"], **jatkuu})     # 🔴 levylle ennen pysäytystä
        for pid in seis:
            if (syy := self._keskeytys(i)) is not None:    # 🔴 pysäytys katkaisisi kuulutuksen
                return syy
            await self._y._ma("players/cmd/stop", player_id=pid)
        # Johtaja jäsentensä jälkeen. Tv-boksi viimeisenä: sen kieltäytyminen ei ehdi pitää muita mykkinä
        jarjestys = sorted(pidt, key=lambda pid: (pid in johtaa, cast_laite(soittimet[pid])))
        if (syy := self._keskeytys(i)) is not None:        # 🔴 aloitusta ei voi perua, ja se mykistää kaiuttimet
            return syy
        aloitus = self._aloitus = asyncio.ensure_future(self._y._ma("sendspin/calibration/start_session", ALOITUS_RAJA_S, player_ids=jarjestys, force=True))
        alku, cast = self._kello(), any(cast_laite(p) for p in soittimet.values())
        while not aloitus.done():
            if (syy := self._keskeytys(i)) is not None:
                return syy
            if cast and self._kello() - alku >= KOE_RAJA_S:
                # 🔴 Vastaamaton boksi: Music Assistant estäisi sen pysyvästi 30 s:n kohdalla
                omat = {self._eid(pid): pid for pid in pidt}
                i["vaiti"] = [omat[e] for e in await self._y.vahdi(omat.__contains__, omat.__contains__) or [] if e in omat]
                return "ei_vastannut"
            await asyncio.wait({aloitus}, timeout=VAHTI_VALI_S)
        aloitus.result()
        rivit = {str(r.get("player_id")): r for r in await self._y._ma("sendspin/calibration/eligible_players") or []}
        i["saadettavat"] = [pid for pid in pidt if (rivit.get(pid) or {}).get("adjustable") is True]
        i["ma"] = self._kello()
        return None

    def _keskeytys(self, i):
        from . import soittovuoro

        nyt = self._kello()
        if self._pyynto:
            return self._pyynto
        if self._y._palo():
            return "palohalytys"
        if soittovuoro.hae(self.hass).este():
            return "kuulutus"
        if nyt - i["puhelin"] > PUHELIN_RAJA_S:
            return "puhelin_katosi"
        return "aika_loppui" if nyt - i["alkoi"] > KESTO_RAJA_S else None

    async def _valvo(self, i):
        syke = self._kello()
        while (syy := self._keskeytys(i)) is None:
            await asyncio.sleep(VAHTI_VALI_S)
            if self._kello() - syke < SYKE_VALI_S:
                continue
            syke = self._kello()
            try:
                s = await self._y._ma("sendspin/calibration/keep_alive", yhdessa.LOPETUS_RAJA_S)
                if isinstance(s, dict) and s.get("streaming") is False:
                    return "katkesi"
                i["ma"] = self._kello()
                await self._hiljenna(i)
            except YhdessaVirhe as e:
                if str(e) == "epaonnistui" or self._kello() - i["ma"] > MA_POISSA_S:
                    return "katkesi"
        return syy

    async def _hiljenna(self, i):
        """Hiljainen aika alkoi kesken istunnon: nostettu mittausääni takaisin ensimmäiselle portaalle."""
        if not self._hiljaista() or all(x <= TASO_MAX for x in i["tasot"].values()):
            return
        async with self._lukko:
            # Mittauksessa vain se, jonka vuoro on: muut ovat hiljaa, ja `vuoro` rajaa niiden tason
            for pid, taso in [(pid, t) for pid, t in i["tasot"].items() if i["laji"] == "hienosaato" or pid == i["kuuluu"]]:
                if taso > TASO_MAX:
                    if await self._aseta_oma(i, pid, TASO_MAX) is not None:
                        return
                    i["tasot"][pid] = TASO_MAX

    async def _aseta_oma(self, i, pid, taso):
        """Taso ensin levylle: palautus tunnistaa siitä Klevran asettaman tason käyttäjän omasta."""
        omat = self._muisti["asetetut"].get(pid) or []
        if taso not in omat:
            await self._kirjaa(asetetut={**self._muisti["asetetut"], pid: [*omat, taso]})
        return await self._aseta_taso(i, pid, taso)

    def keskeyta(self, syy="kuulutus"):
        """🔴 Hälytys tai kuulutus alkaa juuri nyt. Ei odota mitään: mykistykset puretaan omassa työssään, ja istunto sulkeutuu perässä."""
        if self.istunto is None or self.istunto["tila"] == "lopettaa":
            return
        self._pyynto = self._pyynto or syy
        self.hass.async_create_background_task(self._aanet_takaisin(self.istunto), "klevra_tahdistus_keskeytys")

    async def _mykistykset_pois(self, i):
        await asyncio.gather(*(self._y._ma("players/cmd/volume_mute", yhdessa.LOPETUS_RAJA_S, player_id=pid, muted=False) for pid in i["pidt"]), return_exceptions=True)

    async def _aanet_takaisin(self, i):
        """Mykistys pois kaikilta heti. Istunnon lopetus voi jonottaa aloituksen perässä, ja aloitus mykistää vielä jäseniä, joten sitä toistetaan."""
        while True:
            await self._mykistykset_pois(i)
            if self._aloitus is None or self._aloitus.done():
                return
            await asyncio.sleep(VAHTI_VALI_S)

    async def lopeta(self, tiedot):
        i = self._oma(tiedot)
        self._pyynto = self._pyynto or "lopetettu"
        return {"lopetettu": i["id"]}

    def _oma(self, tiedot, tila=None):
        i = self.istunto
        if i is None or tiedot.get("istunto") != i["id"] or self._pyynto or tila and i["tila"] != tila:
            raise TahdistusVirhe("ei_istuntoa")
        i["puhelin"] = self._kello()
        return i

    def _yha(self, i):
        """Lukkoa odottaessa istunto on voinut loppua tai hälytys alkaa."""
        if self.istunto is not i or self._pyynto or i["tila"] != "valmis":
            raise TahdistusVirhe("ei_istuntoa")

    async def vuoro(self, tiedot):
        """{istunto, media_player} → {vuoro, kuuluu}: vain tämä kaiutin kuuluu, muiden musiikki on mykkänä."""
        i = self._oma(tiedot, "valmis")
        if i["laji"] != "mittaus":
            raise TahdistusVirhe("vaara_pyynto")           # hienosäädössä kaikki kuuluvat
        pid = next((p for p, e in i["eidt"].items() if e == tiedot.get("media_player")), None)
        if pid is None:
            raise TahdistusVirhe("vaara_pyynto")
        async with self._lukko:
            self._yha(i)
            i["kuuluu"] = None
            await self._y._ma("sendspin/calibration/solo_player", VUORO_RAJA_S, player_id=pid)
            if self._pyynto or self.istunto is not i:      # hälytys alkoi vuoron vaihtuessa: vaihto mykisti muut uudelleen
                if self.istunto is i:
                    await self._aanet_takaisin(i)
                raise TahdistusVirhe("ei_istuntoa")
            if pid in i["tasot"]:                          # ilman omaa mykistystä Music Assistant palauttaa tason, joka oli ennen nostoa
                if self._hiljaista():
                    i["tasot"][pid] = min(i["tasot"][pid], TASO_MAX)
                if await self._aseta_oma(i, pid, i["tasot"][pid]) is not None:
                    raise TahdistusVirhe("ei_istuntoa")
            i["kuuluu"], i["vuoro"], i["puhelin"] = pid, i["vuoro"] + 1, self._kello()
        return {"vuoro": i["vuoro"], "kuuluu": i["eidt"][pid]}

    async def taso(self, tiedot):
        """{istunto, media_player?} → {taso, katossa}: mittausääni yhtä porrasta kovemmaksi. Hienosäädössä ilman kaiutinta = kaikki."""
        i = self._oma(tiedot, "valmis")
        eid = tiedot.get("media_player")
        pidt = [p for p in i["pidt"] if eid in (None, i["eidt"][p])] if i["laji"] == "hienosaato" else [p for p in (i["kuuluu"],) if p and i["eidt"][p] == eid]
        if not pidt:
            raise TahdistusVirhe("vaara_pyynto")
        async with self._lukko:
            self._yha(i)
            katto, nyt = TASO_PORTAAT[0 if self._hiljaista() else -1], {}
            for pid in pidt:
                ennen = self._ennen.get(i["eidt"][pid])
                if ennen is None:
                    continue                               # nykyistä tasoa ei tiedetä: sitä ei voisi palauttaa
                nyt[pid] = i["tasot"].get(pid) or min(ennen, TASO_MAX)
                uusi = next((x for x in TASO_PORTAAT if nyt[pid] < x <= katto), None)
                if uusi is None:
                    continue
                await self._kirjaa(tasot={pid: ennen, **self._muisti["tasot"]})     # 🔴 levylle ennen muutosta, myös hiljaisempi taso
                self._yha(i)
                if await self._aseta_oma(i, pid, uusi) is not None:
                    raise TahdistusVirhe("ei_istuntoa")
                nyt[pid] = i["tasot"][pid] = uusi
        return {"taso": min(nyt.values(), default=None), "katossa": all(x >= katto for x in nyt.values())}

    async def tulos(self, tiedot):
        """{istunto, mittaukset: [{media_player, ero_ms, hajonta_ms}], mittaamatta?: [{media_player, syy, muutos_ms?}]} → {istunto}.

        Istunto päättyy, musiikki palaa, ja ehdotus näkyy tilassa `tulos`. Jokainen kaiutin on jommassakummassa listassa: sen, jonka tulos ei
        kelvannut, viive ei muutu, ja muut säädetään silti."""
        i, rivit, ilman = self._oma(tiedot, "valmis"), tiedot.get("mittaukset"), tiedot.get("mittaamatta") or []
        if i["laji"] != "mittaus" or not isinstance(rivit, list) or not all(isinstance(r, dict) and _luku(r.get("ero_ms"), -ERO_MAX_MS, ERO_MAX_MS) and _luku(r.get("hajonta_ms"), 0, 1000) for r in rivit):
            raise TahdistusVirhe("vaara_pyynto")
        if not isinstance(ilman, list) or not all(isinstance(r, dict) and r.get("syy") in MITTAAMATTA and (r.get("muutos_ms") is None or _luku(r["muutos_ms"], -1000, 1000)) for r in ilman):
            raise TahdistusVirhe("vaara_pyynto")
        saadut, muut = {r.get("media_player"): r for r in rivit}, {r.get("media_player"): r for r in ilman}
        eidt = {i["eidt"][pid]: pid for pid in i["pidt"]}
        if len(saadut) != len(rivit) or len(muut) != len(ilman) or set(saadut) & set(muut) or set(saadut) | set(muut) != set(eidt) or len(saadut) < 2:
            raise TahdistusVirhe("vaara_pyynto")           # unohtunut kaiutin jäisi väärään kohtaan kenenkään huomaamatta
        if any(r["hajonta_ms"] > HAJONTA_MAX_MS for r in rivit):
            raise TahdistusVirhe("epavarma")
        i["mittaus"] = {pid: (float(saadut[e]["ero_ms"]), round(saadut[e]["hajonta_ms"])) for e, pid in eidt.items() if e in saadut}
        i["mittaamatta"] = [*({"pid": x["pid"], "syy": x["syy"], "muutos_ms": None} for x in i["pois"]),
                            *({"pid": eidt[e], "syy": r["syy"], "muutos_ms": None if r.get("muutos_ms") is None else round(r["muutos_ms"])} for e, r in muut.items())]
        self._pyynto = "valmis"
        return {"istunto": i["id"]}

    # ── Kuuntele ja hienosäädä ──

    async def _viiveet_talteen(self, i, soittimet):
        """Nykyiset viiveet muistiin ja levylle ennen istuntoa, joka nollaa ne. Syy, jos ei onnistu.

        Tv-boksi kertoo viiveensä vain, kun sen Sendspin-sovellus on auki: lyhyt äänetön istunto avaa sen ensin."""
        async def lue():
            for pid in i["pidt"]:
                if pid not in i["alku"]:
                    kesken = self._muisti["korjattava"].get(pid)      # viime kerralta tallentamatta: tämä on oikea arvo
                    v = (None, kesken) if kesken is not None else await self._viive(pid)
                    if v is not None:
                        i["alku"][pid] = v[1]
        await lue()
        while kiinni := {pid: p for pid, p in soittimet.items() if pid not in i["alku"] and on_cast(p)}:
            virhe, syy = None, None
            await self._kirjaa(istunto=list(kiinni))
            try:
                syy = await self._kaynnista(i, kiinni)
            except YhdessaVirhe as e:
                virhe, syy = e, str(e)
            finally:
                await self._sulje()
            if (keskeytys := self._keskeytys(i)) is not None:
                return keskeytys
            if self._muisti["istunto"]:
                syy = syy or "katkesi"
            elif syy is None:
                await lue()
                await self._tuoreet(i, soittimet)
                break
            elif self._voi_jatkaa(i, estaneet := self._estaneet(virhe, kiinni) if virhe else dict.fromkeys(i["vaiti"], syy)):
                self._jata_pois(i, estaneet, soittimet)     # vastaamaton boksi pois, muut jatkavat
                i["vaiti"] = []
                await self._tuoreet(i, soittimet)
                continue
            if virhe is not None:
                raise virhe
            return syy
        if not i["alku"]:
            return "ei_saadettavissa"
        await self._kirjaa(korjattava={**self._muisti["korjattava"], **i["alku"]})
        return None

    async def _kaikki_kuuluviin(self, i):
        """Viiveet voimaan ja mykistys pois kaikilta. None = kaikki kuuluvat."""
        for pid in i["saadettavat"]:
            if pid in i["alku"]:
                i["viiveet"][pid] = 0
        if not i["viiveet"]:
            return "ei_saadettavissa"
        i["alku"] = {pid: ms for pid, ms in i["alku"].items() if pid in i["viiveet"]}
        await self._viiveet_istuntoon(i, i["alku"])
        await self._mykistykset_pois(i)
        for p in await self._y.soittimet():
            pid = p["player_id"]
            if pid in i["pidt"] and p.get("volume_level") == 0 and (ennen := self._ennen.get(i["eidt"][pid])):     # laite, jolla ei ole omaa mykistystä
                if (syy := await self._aseta_taso(i, pid, min(ennen, TASO_MAX))) is not None:
                    return syy
        i["muuttuu"] = {}
        return self._keskeytys(i)

    async def _viiveet_istuntoon(self, i, uudet):
        """Kaikki tai ei mitään. 🔴 Levyllä ovat koko ajan vaihetta edeltävät arvot."""
        vanhat, lajit = dict(i["viiveet"]), self._lajit()
        muuttuvat = [pid for pid, ms in uudet.items() if vanhat[pid] != ms]
        try:
            for pid in muuttuvat:
                if self._pyynto:
                    raise TahdistusVirhe("ei_istuntoa")
                await self._viive_istuntoon(pid, uudet[pid])
                i["viiveet"][pid] = uudet[pid]
                s, hidas = viiveen_kesto(lajit[0].get(i["eidt"][pid]), lajit[1], abs(uudet[pid] - vanhat[pid]))
                i["muuttuu"][pid] = (self._kello() + s, hidas)
        except YhdessaVirhe as e:
            if self._pyynto:
                raise TahdistusVirhe("ei_istuntoa") from None      # istunnon loppu palauttaa kaikki
            try:
                for pid in muuttuvat:
                    await self._viive_istuntoon(pid, vanhat[pid])
                    i["viiveet"][pid] = vanhat[pid]
            except YhdessaVirhe:
                self._pyynto = "katkesi"                   # mitä kaiuttimissa on, ei tiedetä: istunto kiinni ja levyltä takaisin
            raise TahdistusVirhe("ei_muuttunut") from e

    async def _viive_istuntoon(self, pid, ms):
        v = await self._viive(pid)
        if v is None:
            raise TahdistusVirhe("ei_yhteytta")
        if v[1] != ms:
            await self._tallenna_viive(pid, v[0], ms)

    def _viiveet_ulos(self, i):
        nyt = self._kello()
        ulos = []
        for pid in i["pidt"]:
            saa = pid in i["viiveet"]
            loppu, hidas = i["muuttuu"].get(pid, (nyt, False))
            jaljella = max(0, math.ceil(loppu - nyt))
            ulos.append({"media_player": i["eidt"][pid], "saadettava": saa, "viive_ms": i["viiveet"].get(pid), "muutos_ms": i["viiveet"][pid] - i["alku"][pid] if saa else None,
                         "muuttuu_s": jaljella, "hidas": hidas and jaljella > 0})
        return ulos

    def _hienosaato(self, tiedot):
        i = self._oma(tiedot, "valmis")
        if i["laji"] != "hienosaato":
            raise TahdistusVirhe("vaara_pyynto")
        return i

    async def saada(self, tiedot):
        """{istunto, media_player, suunta: aikaisemmaksi|myohemmaksi, askel_ms: 5|20} tai {istunto, peru: true} → {viiveet}. Kuuluu heti, tallentuu vasta «Valmis»-napista."""
        i = self._hienosaato(tiedot)
        peru, suunta, askel = tiedot.get("peru") is True, tiedot.get("suunta"), tiedot.get("askel_ms")
        pid = next((p for p in i["viiveet"] if i["eidt"][p] == tiedot.get("media_player")), None)
        if not peru and (pid is None or suunta not in ("aikaisemmaksi", "myohemmaksi") or isinstance(askel, bool) or askel not in ASKELEET):
            raise TahdistusVirhe("vaara_pyynto")
        async with self._lukko:
            self._yha(i)
            uudet, nosto = (dict(i["alku"]), 0) if peru else siirra(i["viiveet"], pid, askel if suunta == "aikaisemmaksi" else -askel)
            if max(uudet.values()) > VIIVE_MAX_MS:
                raise TahdistusVirhe("raja")
            await self._viiveet_istuntoon(i, uudet)
            i["nosto"] = 0 if peru else i["nosto"] + nosto
            i["puhelin"] = self._kello()
        return {"viiveet": self._viiveet_ulos(i)}

    async def valmis(self, tiedot):
        """{istunto} → {istunto}: säädetyt viiveet jäävät voimaan, ja musiikki, ryhmät ja voimakkuudet palaavat."""
        i = self._hienosaato(tiedot)
        async with self._lukko:                            # kesken oleva säätö ensin loppuun
            self._yha(i)
            uudet = tasaa(i["viiveet"], i["nosto"])
            if uudet != i["alku"]:
                i["tallenna"], i["viiveet_uudet"] = True, uudet
            self._pyynto = "valmis"
            if i["tallenna"]:                              # 🔴 levyllä ennen vastausta: vasta nyt palautettavat viiveet vaihtuvat uusiin
                await self._kirjaa(korjattava={**self._muisti["korjattava"], **uudet}, entiset={"aika": self._aika(), "viiveet": dict(i["alku"])}, tulos=None)
        return {"istunto": i["id"]}

    async def _laske(self, i):
        erot = {pid: e for pid, (e, _) in i["mittaus"].items()}
        nyt = self._aika()
        vanhat = {}
        for pid in erot:
            if self._muisti["istunto"]:
                vanhat[pid] = None                         # istunto ei sulkeutunut: viive näkyy yhä nollana
                continue
            try:
                v = await self._viive(pid)
                vanhat[pid] = v[1] if v else self._y._muisti["viive"].get(pid) if self._y._muisti else None
            except YhdessaVirhe:
                vanhat[pid] = None
        saadettavat = set(i["saadettavat"]) & set(erot)
        uudet, jaljella = laske(erot, vanhat, saadettavat)
        rivit = [{"pid": pid, "vanha_ms": vanhat[pid] if pid in saadettavat else None, "uusi_ms": uudet[pid], "myohassa_ms": jaljella[pid],
                  "hajonta_ms": i["mittaus"][pid][1], "tapa": "itse" if pid in saadettavat else "kasin"} for pid in erot]
        tunnettu = all(vanhat[pid] is not None for pid in saadettavat)
        await self._kirjaa(tulos={"istunto": i["id"], "aika": nyt, "kaytossa": False, "tahdissa": tunnettu and max(jaljella.values()) < EI_KORJATA_MS, "rivit": rivit,
                                  "mittaamatta": i["mittaamatta"]},
                           mittaukset=[*(m for m in self._muisti["mittaukset"] if 0 <= nyt - m["aika"] < MITTAUS_IKA_S), {"aika": nyt, "erot": erot}][-MITTAUKSIA:])

    # ── Palautus ──

    async def _sulje(self):
        """Istunto kiinni ja voimakkuudet takaisin. Ei onnistu → taustatyö jatkaa, ja merkintä on levyllä."""
        await self._palauta_kerran()
        if self._palautettavaa():
            self._jatka_palautusta()

    def _palautettavaa(self):
        return self._estaa() or bool(self._muisti["musiikki"])

    def _estaa(self):
        """Keskeneräinen palautus, jonka päälle ei saa aloittaa. Odottava musiikki ei estä: sen kaiutin voi olla poissa verkosta."""
        return bool(self._muisti["istunto"] or self._muisti["tasot"] or self._muisti["korjattava"])

    async def _ma_kiinni(self):
        """Music Assistantin istunto kiinni. False = se ei vastannut."""
        if self._muisti["istunto"]:
            if self._aloitus is not None and not self._aloitus.done():
                await asyncio.wait({self._aloitus}, timeout=ALOITUS_RAJA_S)
            if self._aloitus is not None and self._aloitus.done() and not self._aloitus.cancelled():
                self._aloitus.exception()                  # luettu: muuten Home Assistantin lokiin tulee turha virhe
            self._aloitus = None
            eidt = [e for pid in self._muisti["istunto"] if (e := self._eid(pid))]
            try:
                await self._y._ma("sendspin/calibration/stop_session", LOPETUS_RAJA_S)
                await self._kirjaa(istunto=[])
            except YhdessaVirhe:
                return False
            finally:                                       # 🔴 laitteen, jolla ei ole omaa mykistystä, Music Assistant palauttaa tasolle ennen istuntoa
                await self._halytystaso_eideille(eidt)
        return True

    async def _palauta_kerran(self):
        if not await self._ma_kiinni():
            return
        async with self._lukko:                            # kesken ollut säätö tai nosto ei ehdi palautuksen jälkeen
            pass
        if self._y._palo() or self._vesivuoto():
            return                                         # 🔴 hälytys käyttää voimakkuutta: vasta sen jälkeen
        await self._tasot_takaisin()
        await self._musiikki_takaisin()
        if self._muisti["korjattava"]:
            await self._korjaa()

    def _vesivuoto(self):
        try:
            pt = self.hass.data.get("klevra_paloturva")
            return pt is not None and bool(pt.p.vuodot)
        except Exception:  # noqa: BLE001 — tila epäselvä: voimakkuuteen ei kosketa
            return True

    def taso_ennen(self, eid, nyt):
        """Soittimen oma voimakkuus (0–1), kun `nyt` on mittauksen asettama: 0 (mykistys ilman laitteen omaa mykistystä) tai jokin TASO_PORTAAT."""
        if self._muisti is None or not (self.istunto or self._estaa()) or round(nyt * 100) not in (0, *TASO_PORTAAT):
            return nyt
        ennen = self._ennen.get(eid) or next((v for pid, v in self._muisti["tasot"].items() if self._eid(pid) == eid), None)
        return ennen / 100 if ennen else nyt

    async def _tasot_takaisin(self):
        if not self._muisti["tasot"]:
            return
        try:
            kaikki = {p["player_id"]: p for p in await self._y.soittimet()}
        except YhdessaVirhe:
            return
        for pid, ennen in list(self._muisti["tasot"].items()):
            if self._y._palo() or self._vesivuoto():
                break                                      # 🔴 hälytys alkoi kesken palautuksen: loput sen jälkeen
            p = kaikki.get(pid)
            if p is None or p.get("available") is False:
                continue                                   # palautetaan, kun kaiutin on taas yhteydessä
            try:
                if p.get("volume_level") in (0, *(self._muisti["asetetut"].get(pid) or TASO_PORTAAT)):   # joku muu on säätänyt → hänen arvonsa jää
                    await self._y._ma("players/cmd/volume_set", player_id=pid, volume_level=int(ennen))
                await self._kirjaa(tasot={k: v for k, v in self._muisti["tasot"].items() if k != pid}, asetetut={k: v for k, v in self._muisti["asetetut"].items() if k != pid})
            except YhdessaVirhe:
                continue
        if self._y._palo() or self._vesivuoto():
            await self._halytystaso_eideille([e for pid in kaikki if (e := self._eid(pid))])

    async def _musiikki_takaisin(self):
        """Mittauksen ajaksi pysäytetty ryhmä jatkaa samasta kohdasta. Music Assistant on koonnut ryhmän jo istunnon lopetuksessa."""
        if not self._muisti["musiikki"]:
            return
        # Ryhmäsoitin näyttää soivan vielä hetken istunnon lopetuksen jälkeen, ja jäsen voi olla hetken poissa: yksi luku ei riitä
        for kerta in range(MUSIIKKI_LUKUJA):
            if kerta:
                await asyncio.sleep(VAHTI_VALI_S)
            try:
                kaikki = {p["player_id"]: p for p in await self._y.soittimet()}
            except YhdessaVirhe:
                return
            for pid, m in list(self._muisti["musiikki"].items()):
                if self._y._palo() or self._vesivuoto():
                    return                                 # 🔴 hälytys alkoi kesken palautuksen
                if not await self._jatka_musiikkia(pid, m, kaikki, kerta == MUSIIKKI_LUKUJA - 1):
                    await self._kirjaa(musiikki={k: x for k, x in self._muisti["musiikki"].items() if k != pid})
            if not self._muisti["musiikki"]:
                return

    async def _jatka_musiikkia(self, pid, m, kaikki, viimeinen):
        """Jääkö merkintä vielä odottamaan."""
        def paikalla(x):
            return x in kaikki and kaikki[x].get("available") is not False
        if not 0 <= self._aika() - m["aika"] <= MUSIIKKI_IKA_S:
            return False
        if not paikalla(pid):
            return True
        tila = kaikki[pid].get("playback_state")
        if tila == "playing":
            return not viimeinen
        if tila == "paused":
            return False                                   # käyttäjä soitti ja pani tauolle mittauksen aikana
        if not viimeinen and not all(paikalla(x) for x in m["jasenet"]):
            return True                                    # Music Assistant kokoaisi ryhmän ilman poissa olevaa
        try:
            await self._y._ma("players/cmd/resume", player_id=pid)
        except YhdessaVirhe as e:
            m["hylatty"] = m.get("hylatty", 0) + (str(e) == "epaonnistui")
            return (e.tekninen or {}).get("error_code") != JONO_TYHJA and m["hylatty"] < MUSIIKKI_YRITYKSIA
        return False

    def _jatka_palautusta(self):
        if self._palauttaja is None or self._palauttaja.done():
            self._palauttaja = self.hass.async_create_background_task(self._palauta_taustalla(), "klevra_tahdistus_palautus")

    async def _palauta_taustalla(self):
        vali, n = PALAUTUS_VALI_S, 0
        while self._palautettavaa():
            await asyncio.sleep(vali)
            if self.kesken():
                continue
            await self._palauta_kerran()
            n += 1
            if self._muisti["istunto"] and n >= LOPETUS_YRITYKSIA:
                await self._kirjaa(istunto=[])             # Music Assistant on lopettanut istunnon itse
            vali = min(vali * 2, PALAUTUS_VALI_MAX_S)

    async def kaynnistys(self):
        """Home Assistant käynnistyi kesken mittauksen: kaikki takaisin ilman puhelinta. Ilman keskeneräistä ei yhtään kutsua."""
        await self._lue()
        if self._palautettavaa():
            await self._sulje()

    # ── Viiveet ──

    async def _viive(self, pid):
        """(asetuksen avain, viive) tai None, kun viivettä ei voi säätää nyt."""
        p = await self._y._soitin(pid)
        s = sendspin(p) if p else None
        if s is None:
            return None
        arvot = (await self._y._ma("config/players/get", player_id=pid) or {}).get("values") or {}
        for avain in (f"{s['output_protocol_id']}||protocol||{VIIVE}", VIIVE):
            r = arvot.get(avain)
            if isinstance(r, dict):
                ms = r.get("default_value") if r.get("value") is None else r.get("value")
                if _luku(ms, 0, VIIVE_MAX_MS):
                    return avain, int(ms)
        return None

    async def kayta(self, tiedot):
        """{istunto} → {aloitettu}: mittauksen ehdottamat viiveet käyttöön."""
        await self._lue()
        t = self._muisti["tulos"]
        if not t or t["istunto"] != tiedot.get("istunto") or t["kaytossa"] or not 0 <= self._aika() - t["aika"] <= TULOS_IKA_S:
            raise TahdistusVirhe("ei_tulosta")
        return self._muuta("kayta", {r["pid"]: r["uusi_ms"] for r in t["rivit"] if r["tapa"] == "itse"})

    async def palauta(self, _tiedot=None):
        """{} → {aloitettu}: viiveet, jotka olivat ennen viimeistä tahdistusta."""
        await self._lue()
        e = self._muisti["entiset"]
        if not e:
            raise TahdistusVirhe("ei_entisia")
        return self._muuta("palauta", dict(e["viiveet"]))

    def _muuta(self, laji, arvot):
        if self.kesken() or self._y.kesken():
            raise TahdistusVirhe("kaynnissa")
        self._esteet()
        self.muutos = {"laji": laji, "tila": "kaynnissa", "virhe": None}
        self._muutosajo = self.hass.async_create_background_task(self._muutostyo(laji, arvot), "klevra_tahdistus_viiveet")
        return {"aloitettu": True}

    async def _muutostyo(self, laji, arvot):
        koodi = None
        try:
            vanhat = await self._aseta(arvot)
            t = self._muisti["tulos"]
            await self._kirjaa(entiset={"aika": self._aika(), "viiveet": vanhat} if laji == "kayta" else None,
                               tulos={**t, "kaytossa": True} if t and laji == "kayta" else None)
        except YhdessaVirhe as e:
            koodi = str(e)
        except Exception as e:  # noqa: BLE001 — sovellus saa aina vastauksen
            _LOGGER.warning("Klevra: kaiuttimien viiveitä ei saatu muutettua (%s)", type(e).__name__)
            koodi = "ei_muuttunut"
        self.muutos = {"laji": laji, "tila": "virhe" if koodi else "valmis", "virhe": {"koodi": koodi, **TahdistusVirhe(koodi).tiedot} if koodi else None}

    async def _aseta(self, arvot):
        """Kaikki tai ei mitään. Palauttaa entiset viiveet. 🔴 Ne luetaan jokaiselta ennen ensimmäistä muutosta."""
        if self._palautettavaa():
            await self._palauta_kerran()                   # keskeneräinen istunto näyttäisi entiset viiveet nollina
            if self._estaa():
                raise TahdistusVirhe("palautus_kesken")
        nyt = {pid: await self._viive(pid) for pid in arvot}
        if any(v is None for v in nyt.values()):
            await self._yhteys_auki([pid for pid, v in nyt.items() if v is None])
            nyt = {pid: v or await self._viive(pid) for pid, v in nyt.items()}
        if any(v is None for v in nyt.values()):
            raise TahdistusVirhe("ei_yhteytta")
        vanhat = {pid: v[1] for pid, v in nyt.items()}
        await self._kirjaa(korjattava=vanhat)              # Home Assistant voi sammua puolivälissä
        try:
            for pid, ms in arvot.items():
                if vanhat[pid] != ms:
                    await self._aseta_yksi(pid, nyt[pid][0], ms)
        except YhdessaVirhe:
            await self._korjaa()
            raise TahdistusVirhe("palautus_kesken" if self._muisti["korjattava"] else "ei_muuttunut") from None
        await self._kirjaa(korjattava={})
        return vanhat

    async def _tallenna_viive(self, pid, avain, ms):
        await self._y._ma("config/players/save", player_id=pid, values={avain: ms})
        v = await self._viive(pid)
        if v is None or v[1] != ms:
            raise TahdistusVirhe("ei_muuttunut")

    async def _aseta_yksi(self, pid, avain, ms):
        await self._tallenna_viive(pid, avain, ms)
        p = await self._y._soitin(pid)
        if p is not None and cast_laite(p):
            await self._y._lue()
            await self._y._muista_viive(pid, ms)

    async def _korjaa(self):
        """Keskeytynyt muutos: entiset viiveet takaisin niille, jotka vastaavat. Loput jäävät levylle ja yritetään uudelleen."""
        for pid, ms in list(self._muisti["korjattava"].items()):
            try:
                v = await self._viive(pid)
                if v is None:
                    continue
                if v[1] != ms:
                    await self._aseta_yksi(pid, v[0], ms)
                await self._kirjaa(korjattava={k: x for k, x in self._muisti["korjattava"].items() if k != pid})
            except YhdessaVirhe:
                continue
        if self._muisti["korjattava"]:
            self._jatka_palautusta()

    async def _yhteys_auki(self, pidt):
        """Tv-boksi ottaa viiveen vastaan vain, kun sen Sendspin-sovellus on auki. Lyhyt istunto avaa sen, ja sovellus jää hetkeksi auki."""
        kaikki, valmiit = await self._soittimet()
        soittimet = {p["player_id"]: p for p in kaikki if p["player_id"] in pidt and on_cast(p) and p["player_id"] in valmiit}
        if set(soittimet) != set(pidt):
            raise TahdistusVirhe("ei_yhteytta")
        for p in soittimet.values():
            self._y._esteet(p)
        nyt = self._kello()
        i = self.istunto = {"id": "", "pidt": list(pidt), "eidt": {}, "tila": "aloittaa", "kuuluu": None, "vuoro": 0, "saadettavat": [], "alkoi": nyt, "puhelin": nyt, "ma": nyt, **self._uusi("mittaus")}
        self._pyynto = None
        try:
            await self._kirjaa(istunto=i["pidt"])
            syy = await self._kaynnista(i, soittimet)
        finally:
            i["tila"] = "lopettaa"
            await self._sulje()
            self.istunto = None
        if syy:
            raise TahdistusVirhe(syy if syy in yhdessa.VIRHEET or syy in VIRHEET else "ei_muuttunut")

    # ── Hälytykset ──

    def kuuntele(self):
        """Palohälytys, vesivuoto, murtohälytys ja jokainen kuulutus keskeyttävät mittauksen. Palauttaa lopetuksen."""
        from homeassistant.core import callback

        from .soittovuoro import on_kuulutus

        @callback
        def halytys(_t):
            self.keskeyta("palohalytys" if _t.event_type == "klevra_palohalytys" else "halytys")

        @callback
        def kutsu(t):
            if self.istunto is not None and on_kuulutus(t.data.get("domain"), t.data.get("service"), t.data.get("service_data")):
                self.keskeyta("kuulutus")

        pois = [*(self.hass.bus.async_listen(n, halytys) for n in ("klevra_palohalytys", "klevra_vesivuoto", "klevra_halytys")), self.hass.bus.async_listen("call_service", kutsu)]

        def lopeta():
            for f in pois:
                f()
        return lopeta


def selite(syy):
    return ESTON_SELITE.get(syy) or (VIRHEET.get(syy) or yhdessa.VIRHEET.get(syy) or VIRHEET["kaiutin_esti"])[0]


def _ilman_pid(x):
    return {k: v for k, v in x.items() if k != "pid"}


def estyi(pois):
    """Yksikään mittaus ei alkanut: ensimmäisen syy, ja kaikkien estäneiden nimi ja syy."""
    e = TahdistusVirhe(pois[0]["syy"])
    e.tiedot["viesti"] = " ".join(f"{x['nimi']}: {x['selite']}" for x in pois)
    e.tiedot["estaneet"] = [_ilman_pid(x) for x in pois]
    return e


def sendspin(p):
    """Soittimen Sendspin-ulostulo tai None. Klevran kaiuttimella ja ohjauspaneelilla se on oma, tv-boksilla Castin päällä."""
    if cast_laite(p):
        return ulostulot(p)[1]
    return next((o for o in p.get("output_protocols") or [] if isinstance(o, dict) and o.get("protocol_domain") == yhdessa.SENDSPIN), None)


def hae(hass):
    if hass.data.get(AVAIN) is None:
        hass.data[AVAIN] = Tahdistus(hass)
    return hass.data[AVAIN]


def keskeyta(hass, syy="kuulutus"):
    """Kuulutuksen lähettäjille (kaiuttimet.py). 🔴 Ei koskaan virhettä eikä odotusta: kuulutus menee edelle."""
    try:
        t = hass.data.get(AVAIN)
        if t is not None:
            t.keskeyta(syy)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: mittausta ei saatu keskeytettyä (%s)", type(e).__name__)
