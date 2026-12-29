"""🔊 HÄLYTYKSEN VOIMAKKUUS JA RYHMÄT Music Assistantin soittimissa (29.12.2026). Käyttäjä: paloturva.py (palohälytys ja vesivuoto).

Kolme Music Assistant 2.11.2:n piirrettä, jotka todettiin lähdekoodista ja kokeella viidellä kaiuttimella:
1. Kuulutus ryhmän jäseneen varaa koko ryhmän lukon kuulutuksen ajaksi (announcements.py `get_group_and_player_lock`): viides kaiutin kuulutti vasta
   21 sekunnin kohdalla. Tahdistetun ryhmän johtajalle annettu kuulutus soi vain johtajassa, joten ryhmälle ei voi kuuluttaa kerralla. Siksi soitin
   irrotetaan ryhmästä ennen kuulutusta: silloin jokainen kuuluttaa heti omalla lukollaan. Johtaja jää yksin, kun jäsenet lähtevät.
   Ryhmä kootaan hälytyksen jälkeen.
2. Kuulutuksen jälkeen Music Assistant palauttaa voimakkuuden, joka soittimessa oli kuulutuksen alkaessa. Hälytyksen aikana se voi olla soittimen oma
   (soitin hiljenee) ja kuittauksen jälkeen hälytyksen (soitin jää täysille). Siksi voimakkuus tarkistetaan luvulla sekunnin välein.
3. Käynnissä olevaa kuulutusta ei voi katkaista. Siksi samaan soittimeen on kerralla enintään yksi kuulutus, eikä jonoa synny.

🔴 Oma taso on levyllä ennen kuin sitä tarvitaan: Home Assistantin käynnistys kesken hälytyksen ei jätä soitinta täysille.
🔴 Ei odota eikä nosta virhettä: hälytys on tärkeämpi. Kaikki etenee paloturvan sekuntikellosta.
"""
import logging

from .palotelevisio import oma_taso

_LOGGER = logging.getLogger(__name__)
MP = "media_player"
SAMA = 0.02                    # näin lähellä oleva luku on sama taso
VALI_S = 2                     # sama soitin saa voimakkuuskomennon enintään näin usein
YRITYKSIA = 5                  # soitin, joka ei ota hälytystasoa: uusi yritys vasta seuraavassa kuulutuksessa
VAKAA_S, VAKAA_KAYNNISTYS_S = 5, 30        # oma taso on pysynyt näin kauan. Käynnistyksen jälkeen ei tiedetä, soiko kuulutus yhä Music Assistantissa
MUU_S = 30                     # joku muu on säätänyt: hänen tasonsa jää
VANHA_S = 24 * 3600            # soitin ei ole palannut verkkoon
RYHMA_VANHA_S = 600
OMA_PAATOS = ("join", "unjoin", "play_media", "media_play", "media_play_pause", "transfer_queue", "turn_off")


def _luku(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _sama(a, b):
    return a is not None and b is not None and abs(a - b) <= SAMA


class Halytystasot:
    def __init__(self, hass, kutsu):
        self.hass, self._kutsu = hass, kutsu
        self.tasot = {}                # media_player → {"oma": 0–1 | None, "halytys": 0–1, "loppui": aika | None}
        self.ryhmat = []               # [{"jasenet": [johtaja, …], "loppui": aika | None}]
        self._seuranta = {}            # media_player → {"viimeksi", "yritykset", "oikein", "muu"}: ei levylle
        self._vakaa = VAKAA_KAYNNISTYS_S

    # ── Levy ──
    def lataa(self, d):
        d = d if isinstance(d, dict) else {}
        for e, m in (d.get("tasot") if isinstance(d.get("tasot"), dict) else {}).items():
            if isinstance(m, dict) and _luku(m.get("halytys")) is not None:
                self.tasot[str(e)] = {"oma": _luku(m.get("oma")), "halytys": m["halytys"], "loppui": _luku(m.get("loppui"))}
        for r in d.get("ryhmat") if isinstance(d.get("ryhmat"), list) else []:
            if isinstance(r, dict) and isinstance(r.get("jasenet"), list) and len(r["jasenet"]) > 1:
                self.ryhmat.append({"jasenet": [str(x) for x in r["jasenet"]], "loppui": _luku(r.get("loppui"))})

    def talteen(self):
        return {"tasot": self.tasot, "ryhmat": self.ryhmat}

    # ── Tilat ──
    def _tila(self, e):
        t = self.hass.states.get(e)
        return None if t is None or t.state in ("unavailable", "unknown") else t

    def _nyt(self, e):
        t = self._tila(e)
        return None if t is None else _luku(t.attributes.get("volume_level"))

    def _ryhma(self, e):
        t = self._tila(e)
        r = t.attributes.get("group_members") if t is not None else None
        return [x for x in r if isinstance(x, str)] if isinstance(r, (list, tuple)) else []

    def _mittaus(self):
        """Kaiuttimet, jotka ovat mittauksen istunnossa. Music Assistant pitää niitä ryhmänä, vaikka kaiutin olisi yksin."""
        t = self.hass.data.get("klevra_tahdistus")
        i = getattr(t, "istunto", None)
        return set(i["eidt"].values()) if i else set()

    def mittaus_alkamassa(self, e):
        """Mittauksen aloitus, joka on yhä matkalla: Music Assistant kokoaa vielä kaiuttimia yhteen, joten irrotus ennen sitä kumoutuisi. Muuten None."""
        tyo = getattr(self.hass.data.get("klevra_tahdistus"), "_aloitus", None)
        return tyo if tyo is not None and not tyo.done() and e in self._mittaus() else None

    # ── Hälytys alkaa tai toistuu ──
    def aseta(self, soittimet, taso):
        """Ennen kuulutusta: oma taso ja ryhmä muistiin. → soittimet, jotka irrotetaan ryhmästä."""
        self._vakaa = VAKAA_S
        for e in soittimet:
            m = self.tasot.get(e)
            if m is None:                                  # palautus kesken edellisestä hälytyksestä: oma taso on jo muistissa
                nyt = self._nyt(e)
                m = self.tasot[e] = {"oma": None if nyt is None else oma_taso(self.hass, e, nyt)}
            elif m["oma"] is None and (nyt := self._nyt(e)) is not None and not _sama(nyt, m["halytys"]):
                m["oma"] = oma_taso(self.hass, e, nyt)
            m.update(halytys=taso, loppui=None)
            self._seuranta.pop(e, None)
        for r in self.ryhmat:
            r["loppui"] = None
        try:
            return self._hajotettavat(soittimet)
        except Exception as x:  # noqa: BLE001 — kuulutus lähtee silti
            _LOGGER.warning("Klevra-paloturva: soitinryhmiä ei luettu (%s)", type(x).__name__)
            return []

    def _hajotettavat(self, soittimet):
        # Music Assistantin pysyvä ryhmä kuuluttaa itse kaikissa jäsenissään. Jäsenen irrotus sammuttaisi koko ryhmän kesken kuulutuksen.
        pysyvat = {x for t in self.hass.states.async_all(MP) if t.attributes.get("mass_player_type") == "group"
                   for x in (t.attributes.get("group_members") or [])}
        mittaus, ulos = self._mittaus(), []
        for e in soittimet:
            t = self._tila(e)
            if t is None or t.attributes.get("mass_player_type") != "player" or e in pysyvat:
                continue
            ryhma = self._ryhma(e)
            if e in mittaus:
                ulos.append(e)
            elif len(ryhma) > 1:
                # 🔴 Johtajaa ei irroteta: Music Assistant siirtäisi johtajuuden ja kokoaisi loput uudelleen kesken irrotuksen (todettu kokeella)
                if e != ryhma[0]:
                    ulos.append(e)
                if not any(set(ryhma) & set(r["jasenet"]) for r in self.ryhmat):
                    self.ryhmat.append({"jasenet": ryhma, "loppui": None})
        return ulos

    def tasolla(self, e):
        """Kertooko soitin itse olevansa hälytystasolla. Soitin, joka ei kerro voimakkuuttaan, ei pidätä puhetta."""
        nyt = self._nyt(e)
        return nyt is None or _sama(nyt, self.halytystaso(e))

    def puhui(self, e):
        self._seuranta.get(e, {}).pop("viimeksi", None)

    def halytystaso(self, e):
        m = self.tasot.get(e)
        return None if m is None else m["halytys"]

    # ── Sekuntikello ──
    def _aseta_luku(self, e, taso, nyt):
        s = self._seuranta.setdefault(e, {})
        if nyt - s.get("viimeksi", -1e9) < VALI_S:
            return False
        s["viimeksi"] = nyt
        self._kutsu(MP, "volume_set", {"entity_id": e, "volume_level": taso})
        return True

    def halytys_sekunti(self, nyt):
        """Hälytys on päällä: jokainen soitin pysyy hälytystasolla, myös kuulutuksen jälkeen."""
        for e, m in self.tasot.items():
            if m["loppui"] is not None:
                continue                                   # palo kuitattiin ja vesivuodon kuulutus ei ole vielä alkanut
            s, luku = self._seuranta.setdefault(e, {}), self._nyt(e)
            if luku is None or _sama(luku, m["halytys"]):
                s["yritykset"] = 0
            elif s.get("yritykset", 0) < YRITYKSIA and self._aseta_luku(e, m["halytys"], nyt):
                s["yritykset"] = s.get("yritykset", 0) + 1

    def loppui(self, nyt):
        """Hälytys loppui: omat tasot heti. `palautus_sekunti` tarkistaa ne, kunnes ne pysyvät."""
        self._seuranta = {}
        for e, m in list(self.tasot.items()):
            m["loppui"] = nyt
            if m["oma"] is None:
                del self.tasot[e]
            else:
                self._aseta_luku(e, m["oma"], nyt)
        for r in self.ryhmat:
            r["loppui"] = nyt

    def palautus_sekunti(self, nyt, puhuvat):
        """Ei hälytystä. `puhuvat` = soittimet, joissa kuulutus on kesken. → muuttuiko levylle tallennettava."""
        muuttui = False
        if any(x["loppui"] is None for x in (*self.tasot.values(), *self.ryhmat)):
            self.loppui(nyt)                               # hälytys päättyi, kun Home Assistant oli sammuksissa
            muuttui = True
        for e, m in list(self.tasot.items()):
            s, luku = self._seuranta.setdefault(e, {}), self._nyt(e)
            if e in puhuvat or luku is None:
                s.pop("oikein", None)
                s.pop("muu", None)
                valmis = luku is None and nyt - m["loppui"] > VANHA_S
            elif _sama(luku, m["oma"]):
                valmis = nyt - s.setdefault("oikein", nyt) >= self._vakaa
            elif _sama(luku, m["halytys"]):
                s.pop("oikein", None)
                s.pop("muu", None)
                self._aseta_luku(e, m["oma"], nyt)
                valmis = False
            else:
                s.pop("oikein", None)
                valmis = nyt - s.setdefault("muu", nyt) >= MUU_S
            if valmis:
                del self.tasot[e]
                self._seuranta.pop(e, None)
                muuttui = True
        return self._ryhmat_takaisin(nyt, puhuvat) or muuttui

    def _ryhmat_takaisin(self, nyt, puhuvat):
        jaljella = []
        for r in self.ryhmat:
            jasenet = r["jasenet"]
            if nyt - r["loppui"] > RYHMA_VANHA_S:
                continue
            if any(e in puhuvat or e in self.tasot or self._tila(e) is None for e in jasenet) or self._mittaus():
                jaljella.append(r)
                continue
            # Osa on voinut jäädä ryhmäksi (hälytyksestä pois otettu soitin): muut palaavat siihen
            nykyinen = next((x for e in jasenet if len(x := self._ryhma(e)) > 1), None) or [jasenet[0]]
            puuttuu = [e for e in jasenet if e not in nykyinen and self._tila(e).state != "off"]      # sammutettua soitinta ei käynnistetä
            if puuttuu and self._tila(nykyinen[0]) is not None and self._tila(nykyinen[0]).state != "off":
                self._kutsu(MP, "join", {"entity_id": nykyinen[0], "group_members": puuttuu})
        muuttui, self.ryhmat = len(jaljella) != len(self.ryhmat), jaljella
        return muuttui

    def kaskettiin(self, domain, palvelu, kohteet):
        """Joku käytti soitinta hälytyksen jälkeen: Klevra ei enää kokoa sen vanhaa ryhmää."""
        if self.ryhmat and domain in (MP, "music_assistant") and palvelu in OMA_PAATOS:
            self.ryhmat = [r for r in self.ryhmat if r["loppui"] is None or not set(kohteet) & set(r["jasenet"])]
