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
"""
from __future__ import annotations

import asyncio
import logging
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
TASO_MAX = 40                      # mittausääni ei soi tätä kovempaa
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

# ── Puhtaat funktiot ─────────────────────────────────────────────────────

def johtajat(soittimet):
    """{pid: [jäsenet]} soittimista, joiden ryhmä soi tai on tauolla. Pysähtyneen ryhmän johtajan Music Assistant ottaa mittaukseen."""
    ulos = {}
    for pid, p in soittimet.items():
        jasenet = [x for x in p.get("group_members") or [] if x != pid]
        if jasenet and p.get("playback_state") in ("playing", "paused"):
            ulos[pid] = jasenet
    return ulos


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
        self._muisti = None          # {"istunto": [pid], "tasot": {pid: ennen}, "korjattava": {pid: ms}, "musiikki": {pid: {aika, jasenet}}, "tulos", "entiset", "mittaukset"}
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
            self._muisti = {"istunto": [str(x) for x in d.get("istunto") or []], "tasot": luvut(d.get("tasot")), "korjattava": luvut(d.get("korjattava")),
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
        rivit = [r for p in kaikki if (r := self._rivi(p, valmiit)) is not None]
        i, m = self.istunto, self._muisti
        return {"soittimet": sorted(rivit, key=lambda r: (r["nimi"].lower(), r["media_player"])),
                "istunto": {"id": i["id"], "tila": i["tila"], "kuuluu": i["eidt"].get(i["kuuluu"]), "vuoro": i["vuoro"], "soittimet": [i["eidt"][x] for x in i["pidt"]]} if i else None,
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

    def _rivi(self, p, valmiit):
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
        return {"media_player": eid, "nimi": teksti(p.get("name"), 60) or "Kaiutin", "tila": tila, "cast": cast, "soi": p.get("playback_state") == "playing"}

    def _eid(self, pid):
        return self._y.entiteetti(pid)

    def _tulos_ulos(self, t):
        if not t or not 0 <= self._aika() - t["aika"] <= TULOS_IKA_S:
            return None
        rivit = [{**{k: v for k, v in r.items() if k != "pid"}, "media_player": eid} for r in t["rivit"] if (eid := self._eid(r["pid"]))]
        return {"istunto": t["istunto"], "aika": int(t["aika"]), "tahdissa": t["tahdissa"], "kaytossa": t["kaytossa"], "rivit": rivit}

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
        """{media_playerit, vahvistettu, hiljainen_ok?, uusi_vertailu?} → {istunto}. Eteneminen: `tila().istunto`."""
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
                            "saadettavat": [], "alkoi": nyt, "puhelin": nyt, "ma": nyt}
        self._pyynto, self.loppu, self._ennen = None, None, {}
        try:
            await self._lue()
            if self._palautettavaa():
                await self._palauta_kerran()
                if self._estaa():
                    raise TahdistusVirhe("kaynnissa")
            kaikki, valmiit = await self._soittimet()
            rivit = {p["player_id"]: (p, r) for p in kaikki if p["player_id"] in pidt and (r := self._rivi(p, valmiit))}
            for pid in pidt:
                if pid not in rivit:
                    raise TahdistusVirhe("ei_loydy")
                if rivit[pid][1]["tila"] != "valmis":
                    # oma teksti tilalle; ei_yhteytta, ei_yhdessa, mykistetty, tv_kiinni
                    raise TahdistusVirhe(rivit[pid][1]["tila"])
            if tiedot.get("uusi_vertailu") is True:
                await self._kirjaa(mittaukset=[])
        except BaseException:
            self.istunto = None
            raise
        self._ajo = self.hass.async_create_background_task(self._aja(i, {pid: p for pid, (p, _) in rivit.items()}), "klevra_tahdistus")
        return {"istunto": i["id"]}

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
            # 🚿 Suihkun ajaksi nostettu ääni ei ole kaiuttimen oma taso (suihkuaani_ha.py)
            suihku = self.hass.data.get("klevra_suihkuaani")
            if suihku is not None:
                soittimet = {pid: {**p, "volume_level": round(suihku.taso_ennen(i["eidt"][pid], p["volume_level"] / 100) * 100)} if _luku(p.get("volume_level"), 1, 100) else p
                             for pid, p in soittimet.items()}
            tasot = {pid: p["volume_level"] for pid, p in soittimet.items() if _luku(p.get("volume_level"), TASO_MAX + 1, 100)}
            self._ennen = {i["eidt"][pid]: p["volume_level"] for pid, p in soittimet.items() if _luku(p.get("volume_level"), 1, 100)}
            await self._kirjaa(istunto=i["pidt"], tasot={**tasot, **self._muisti["tasot"]})     # 🔴 levylle ennen muutosta
            if suihku is not None:
                await suihku.luovuta(set(i["eidt"].values()))
            for pid in tasot:
                await self._y._ma("players/cmd/volume_set", player_id=pid, volume_level=TASO_MAX)
            syy = await self._kaynnista(i, soittimet) or await self._valvo(i)
        except YhdessaVirhe as e:
            syy, esto = str(e), e
            _LOGGER.warning("Klevra: kaiuttimien mittaus ei alkanut (%s, %s)", syy, e.tekninen)       # ilman nimiä: tekninen on vain tunnuksia
        except asyncio.CancelledError:
            syy = "sammui"
            raise
        except Exception as e:  # noqa: BLE001 — sovellus saa aina vastauksen; virheen tekstissä voi olla soittimen nimi
            esto = e
            _LOGGER.warning("Klevra: kaiuttimien mittaus ei onnistunut (%s)", type(e).__name__)
        finally:
            i["tila"] = "lopettaa"
            koodi = None if syy in ("valmis", "lopetettu") else syy
            if syy != "sammui":                            # Home Assistant sammuu: palautus on levyllä ja jatkuu käynnistyksessä
                if koodi:                                  # 🔴 ääni takaisin ennen istunnon lopetusta, joka voi jonottaa aloituksen perässä
                    await self._mykistykset_pois(i)
                    if self._aloitus is not None and not self._aloitus.done():
                        self.hass.async_create_background_task(self._aanet_takaisin(i), "klevra_tahdistus_keskeytys")
                await self._sulje()
                if koodi:
                    virhe = self._virhe_ulos(koodi, esto, soittimet)
                if i.get("mittaus"):
                    await self._laske(i)
            self.loppu = {"istunto": i["id"], "syy": syy, "virhe": virhe}
            self.istunto = None

    def _virhe_ulos(self, koodi, esto, soittimet):
        """Sovellukselle: viesti nimineen, estäneet kaiuttimet ja Music Assistantin syy ilman nimiä."""
        t = VIRHEET.get(koodi) or yhdessa.VIRHEET.get(koodi)
        if not t:
            return None
        ulos = {"koodi": koodi, "viesti": t[0], "ohje": t[1]}
        if isinstance(esto, YhdessaVirhe):
            tekninen = esto.tekninen
            estaneet = estajat(esto, soittimet) if koodi == "epaonnistui" and tekninen else []
            if estaneet:
                nimet = ", ".join(teksti(soittimet[pid].get("name"), 60) or "Kaiutin" for pid in estaneet)
                paate = "eivät päässeet" if len(estaneet) > 1 else "ei päässyt"
                ulos = {"koodi": "kaiutin_esti", "viesti": f"{nimet} {paate} mukaan mittaukseen.", "ohje": ESTON_OHJE.get(tekninen["tunnus"], VIRHEET["kaiutin_esti"][1]),
                        "estaneet": [e for pid in estaneet if (e := self._eid(pid))]}
        else:
            tekninen = {"komento": None, "tyyppi": type(esto).__name__, "error_code": None, "tunnus": None} if esto is not None else None
        return {**ulos, "tekninen": tekninen} if tekninen else ulos

    async def _kaynnista(self, i, soittimet):
        """None = mittausääni soi ja kaikki ovat hiljaa. Muuten syy."""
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
            await self._y._ma("players/cmd/stop", player_id=pid)
        # Johtaja jäsentensä jälkeen. Tv-boksi viimeisenä: sen kieltäytyminen ei ehdi pitää muita mykkinä
        jarjestys = sorted(i["pidt"], key=lambda pid: (pid in johtaa, cast_laite(soittimet[pid])))
        aloitus = self._aloitus = asyncio.ensure_future(self._y._ma("sendspin/calibration/start_session", ALOITUS_RAJA_S, player_ids=jarjestys, force=True))
        alku, cast = self._kello(), any(cast_laite(p) for p in soittimet.values())
        while not aloitus.done():
            if (syy := self._keskeytys(i)) is not None:
                return syy
            if cast and self._kello() - alku >= KOE_RAJA_S:
                # 🔴 Vastaamaton boksi: Music Assistant estäisi sen pysyvästi 30 s:n kohdalla
                omat = {self._eid(pid) for pid in i["pidt"]}
                await self._y.vahdi(omat.__contains__, omat.__contains__)
                return "ei_vastannut"
            await asyncio.wait({aloitus}, timeout=VAHTI_VALI_S)
        aloitus.result()
        rivit = {str(r.get("player_id")): r for r in await self._y._ma("sendspin/calibration/eligible_players") or []}
        i["saadettavat"] = [pid for pid in i["pidt"] if (rivit.get(pid) or {}).get("adjustable") is True]
        i["ma"], i["tila"] = self._kello(), "valmis"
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
            except YhdessaVirhe as e:
                if str(e) == "epaonnistui" or self._kello() - i["ma"] > MA_POISSA_S:
                    return "katkesi"
        return syy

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

    async def vuoro(self, tiedot):
        """{istunto, media_player} → {vuoro, kuuluu}: vain tämä kaiutin kuuluu, muiden musiikki on mykkänä."""
        i = self._oma(tiedot, "valmis")
        pid = next((p for p, e in i["eidt"].items() if e == tiedot.get("media_player")), None)
        if pid is None:
            raise TahdistusVirhe("vaara_pyynto")
        async with self._lukko:
            i["kuuluu"] = None
            await self._y._ma("sendspin/calibration/solo_player", VUORO_RAJA_S, player_id=pid)
            if self._pyynto or self.istunto is not i:      # hälytys alkoi vuoron vaihtuessa: vaihto mykisti muut uudelleen
                if self.istunto is i:
                    await self._aanet_takaisin(i)
                raise TahdistusVirhe("ei_istuntoa")
            i["kuuluu"], i["vuoro"], i["puhelin"] = pid, i["vuoro"] + 1, self._kello()
        return {"vuoro": i["vuoro"], "kuuluu": i["eidt"][pid]}

    async def tulos(self, tiedot):
        """{istunto, mittaukset: [{media_player, ero_ms, hajonta_ms}]} → {istunto}. Istunto päättyy, musiikki palaa, ja ehdotus näkyy tilassa `tulos`."""
        i, rivit = self._oma(tiedot, "valmis"), tiedot.get("mittaukset")
        if not isinstance(rivit, list) or not all(isinstance(r, dict) and _luku(r.get("ero_ms"), -ERO_MAX_MS, ERO_MAX_MS) and _luku(r.get("hajonta_ms"), 0, 1000) for r in rivit):
            raise TahdistusVirhe("vaara_pyynto")
        saadut = {r.get("media_player"): r for r in rivit}
        if len(saadut) != len(rivit) or set(saadut) != set(i["eidt"].values()):
            raise TahdistusVirhe("vaara_pyynto")           # osajoukon korjaus siirtäisi loput väärään kohtaan
        if any(r["hajonta_ms"] > HAJONTA_MAX_MS for r in rivit):
            raise TahdistusVirhe("epavarma")
        i["mittaus"] = {pid: (float(saadut[e]["ero_ms"]), round(saadut[e]["hajonta_ms"])) for pid, e in i["eidt"].items()}
        self._pyynto = "valmis"
        return {"istunto": i["id"]}

    async def _laske(self, i):
        erot = {pid: e for pid, (e, _) in i["mittaus"].items()}
        nyt = self._aika()
        vanhat = {}
        for pid in i["pidt"]:
            if self._muisti["istunto"]:
                vanhat[pid] = None                         # istunto ei sulkeutunut: viive näkyy yhä nollana
                continue
            try:
                v = await self._viive(pid)
                vanhat[pid] = v[1] if v else self._y._muisti["viive"].get(pid) if self._y._muisti else None
            except YhdessaVirhe:
                vanhat[pid] = None
        saadettavat = set(i["saadettavat"])
        uudet, jaljella = laske(erot, vanhat, saadettavat)
        rivit = [{"pid": pid, "vanha_ms": vanhat[pid] if pid in saadettavat else None, "uusi_ms": uudet[pid], "myohassa_ms": jaljella[pid],
                  "hajonta_ms": i["mittaus"][pid][1], "tapa": "itse" if pid in saadettavat else "kasin"} for pid in i["pidt"]]
        tunnettu = all(vanhat[pid] is not None for pid in saadettavat)
        await self._kirjaa(tulos={"istunto": i["id"], "aika": nyt, "kaytossa": False, "tahdissa": tunnettu and max(jaljella.values()) < EI_KORJATA_MS, "rivit": rivit},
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

    async def _palauta_kerran(self):
        if self._muisti["istunto"]:
            if self._aloitus is not None and not self._aloitus.done():
                await asyncio.wait({self._aloitus}, timeout=ALOITUS_RAJA_S)
            if self._aloitus is not None and self._aloitus.done() and not self._aloitus.cancelled():
                self._aloitus.exception()                  # luettu: muuten Home Assistantin lokiin tulee turha virhe
            self._aloitus = None
            try:
                await self._y._ma("sendspin/calibration/stop_session", LOPETUS_RAJA_S)
                await self._kirjaa(istunto=[])
            except YhdessaVirhe:
                return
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
        """Soittimen oma voimakkuus (0–1), kun `nyt` on mittauksen asettama: 0 (mykistys ilman laitteen omaa mykistystä) tai TASO_MAX."""
        if self._muisti is None or not (self.istunto or self._estaa()) or round(nyt * 100) not in (0, TASO_MAX):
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
            p = kaikki.get(pid)
            if p is None or p.get("available") is False:
                continue                                   # palautetaan, kun kaiutin on taas yhteydessä
            try:
                if p.get("volume_level") in (TASO_MAX, 0):   # joku muu on säätänyt → hänen arvonsa jää
                    await self._y._ma("players/cmd/volume_set", player_id=pid, volume_level=int(ennen))
                await self._kirjaa(tasot={k: v for k, v in self._muisti["tasot"].items() if k != pid})
            except YhdessaVirhe:
                continue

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

    async def _aseta_yksi(self, pid, avain, ms):
        await self._y._ma("config/players/save", player_id=pid, values={avain: ms})
        v = await self._viive(pid)
        if v is None or v[1] != ms:
            raise TahdistusVirhe("ei_muuttunut")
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
        i = self.istunto = {"id": "", "pidt": list(pidt), "eidt": {}, "tila": "aloittaa", "kuuluu": None, "vuoro": 0, "saadettavat": [], "alkoi": nyt, "puhelin": nyt, "ma": nyt}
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
