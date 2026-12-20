"""➕ «Lisää kaikki» taustalla (Home 10, Niko 20.12.2026: 48 Shellyä, sivu ei saa jäädä auki).

Sovellus antaa löytöjen flow_idt; lisäosa käy ne läpi yksi kerrallaan HA:n config flow'lla ja tallentaa jokaisen tilan:
  odottaa → lisatty | kysyy (lomake, vaatii käyttäjän) | ei_lisatty (abort tai virhe, syy) | ei_enaa (löytö poistui) | ohitettu.
Tila tallennetaan levylle (Store). HA:n käynnistyessä kesken jäänyt työ jatkuu jäljellä olevista:
löytö tunnistetaan avaimella (domain + nimi), koska flow_id vaihtuu käynnistyksessä. Jo lisätty laite ei tuplaannu:
HA keskeyttää löydön (already_configured), ja valmiiksi merkittyjä ei ajeta uudelleen.
🔴 Ei uudelleenkirjautumisia eikä lomakkeita: kysyvä flow jätetään auki käyttäjälle."""
import asyncio
import json
import time

from .const import HALLINTA_KIELLETYT

VARASTO = "klevra.lisaa_kaikki"
KOHTEITA_MAX = 200
LOPPUTILAT = ("lisatty", "kysyy", "ei_lisatty", "ei_enaa", "ohitettu")
KAYNNISTYS_ODOTUS_S = 60     # käynnistyksen jälkeen löydöt ehtivät ilmestyä ennen jatkoa


def avain(domain, nimi):
    return f"{domain}|{json.dumps(nimi or {}, sort_keys=True, ensure_ascii=False)}"[:200]


class Tyo:
    def __init__(self, tunnus, alku, kohteet, tila="kaynnissa", loppu=None):
        self.tunnus, self.alku, self.kohteet, self.tila, self.loppu = tunnus, alku, kohteet, tila, loppu

    def tiivistelma(self):
        n = {t: 0 for t in LOPPUTILAT}
        n["odottaa"] = 0
        for k in self.kohteet:
            n[k["tila"]] = n.get(k["tila"], 0) + 1
        return n

    def kuvaus(self):
        nyt = next((k["avain"] for k in self.kohteet if k["tila"] == "kasittelyssa"), None)
        return {
            "tyo": self.tunnus, "tila": self.tila, "alku": self.alku, "loppu": self.loppu, "yhteensa": len(self.kohteet),
            "luvut": self.tiivistelma(), "nyt": nyt,
            "kohteet": [{"avain": k["avain"], "domain": k["domain"], "nimi": k["nimi"], "tila": k["tila"], "syy": k.get("syy")}
                        for k in self.kohteet],
        }

    def tallenne(self):
        return {"tunnus": self.tunnus, "alku": self.alku, "tila": self.tila, "loppu": self.loppu, "kohteet": self.kohteet}


class LisaaKaikki:
    def __init__(self, hallinta):
        self.h = hallinta
        self.tyo = None
        self._ajaa = False
        self._ladattu = False
        self._varasto_olio = None

    def _varasto(self):
        if self._varasto_olio is None:
            from homeassistant.helpers.storage import Store

            self._varasto_olio = Store(self.h.hass, 1, VARASTO)
        return self._varasto_olio

    async def _lataa(self):
        if self._ladattu:
            return
        self._ladattu = True
        try:
            d = await self._varasto().async_load()
        except Exception:  # noqa: BLE001  rikkinäinen tallenne ei estä uutta työtä
            d = None
        if isinstance(d, dict) and isinstance(d.get("kohteet"), list):
            self.tyo = Tyo(d.get("tunnus"), d.get("alku"), [k for k in d["kohteet"] if isinstance(k, dict) and k.get("avain")],
                           d.get("tila") or "valmis", d.get("loppu"))

    async def _tallenna(self):
        try:
            await self._varasto().async_save(self.tyo.tallenne())
        except Exception:  # noqa: BLE001
            pass

    # ── toiminnot ─────────────────────────────────────────────────────────

    async def aloita(self, flow_idt):
        from .hallinta import Hylatty

        await self._lataa()
        if self.tyo is not None and self.tyo.tila == "kaynnissa":
            raise Hylatty("lisays_kaynnissa")
        if not isinstance(flow_idt, list) or not flow_idt or len(flow_idt) > KOHTEITA_MAX:
            raise Hylatty("lisattavat_ei_kelpaa")
        nyt = {f["flow_id"]: f for f in self.h._loydetyt_lista()}
        kohteet, nahty = [], set()
        for fid in flow_idt:
            f = nyt.get(str(fid))
            if f is None:
                continue          # vanhentunut: ei kuulu työhön
            a = avain(f["domain"], f.get("nimi"))
            if a in nahty:
                continue
            nahty.add(a)
            k = {"avain": a, "domain": f["domain"], "nimi": f.get("nimi") or {}, "flow_id": f["flow_id"], "tila": "odottaa"}
            if f.get("lahde") == "reauth":      # 🔴 uudelleenkirjautumiset kysyvät tunnuksia: ei taustalla
                k["tila"], k["syy"] = "ohitettu", "kirjautuminen"
            kohteet.append(k)
        if not kohteet:
            raise Hylatty("flow_vanhentunut")
        self.tyo = Tyo(f"t{int(time.time())}", time.time(), kohteet)
        await self._tallenna()
        self._kaynnista()
        return self.tyo.kuvaus()

    async def tila(self):
        await self._lataa()
        if self.tyo is None:
            return {"tyo": None, "tila": "ei_tyota"}
        return self.tyo.kuvaus()

    async def jatka_kaynnistyksessa(self):
        """HA käynnistyi: kesken jäänyt työ jatkuu jäljellä olevista."""
        await asyncio.sleep(KAYNNISTYS_ODOTUS_S)
        await self._lataa()
        if self.tyo is not None and self.tyo.tila == "kaynnissa" and not self._ajaa:
            for k in self.tyo.kohteet:
                if k["tila"] == "kasittelyssa":
                    k["tila"] = "odottaa"      # keskeytyi kesken: yritetään uudelleen, HA estää tuplan (already_configured)
            self._kaynnista()

    def _kaynnista(self):
        if self._ajaa:
            return
        self._ajaa = True
        self.h._tausta(self._aja(), "klevra_lisaa_kaikki")

    # ── ajo ───────────────────────────────────────────────────────────────

    def _flow_kohteelle(self, k):
        """Käynnissä oleva löytö: ensin sama flow_id, muuten sama avain (flow_id vaihtui käynnistyksessä)."""
        lista = self.h._loydetyt_lista()
        for f in lista:
            if f["flow_id"] == k.get("flow_id"):
                return f
        for f in lista:
            if avain(f["domain"], f.get("nimi")) == k["avain"]:
                return f
        return None

    async def _aja(self):
        try:
            for k in self.tyo.kohteet:
                if k["tila"] != "odottaa":
                    continue
                k["tila"] = "kasittelyssa"
                await self._tallenna()
                try:
                    await self._yksi(k)
                except asyncio.CancelledError:
                    k["tila"] = "odottaa"       # peruttu (HA sammuu): jatkuu käynnistyksessä
                    raise
                except Exception as e:  # noqa: BLE001
                    k["tila"], k["syy"] = "ei_lisatty", type(e).__name__[:40]
                await self._tallenna()
            self.tyo.tila, self.tyo.loppu = "valmis", time.time()
            await self._tallenna()
        finally:
            self._ajaa = False

    async def _yksi(self, k):
        from .hallinta import Hylatty

        f = self._flow_kohteelle(k)
        if f is None:
            k["tila"], k["syy"] = "ei_enaa", "loyto_poistui"     # jo lisätty tai laite poistui verkosta
            return
        if f["domain"] in HALLINTA_KIELLETYT:
            k["tila"], k["syy"] = "ohitettu", "flow_ei_klevran"
            return
        k["flow_id"] = f["flow_id"]
        try:
            tulos = await self.h._flow_jatka({"flow_id": f["flow_id"], "syote": None})
            if tulos.get("tyyppi") == "form" and not tulos.get("kentat"):
                tulos = await self.h._flow_jatka({"flow_id": f["flow_id"], "syote": {}})
        except Hylatty as e:
            k["tila"], k["syy"] = "ei_lisatty", str(e)[:60]
            return
        t = tulos.get("tyyppi")
        if t == "create_entry":
            k["tila"] = "lisatty"
        elif t == "form":
            k["tila"] = "kysyy"              # lomake jää auki käyttäjälle
        else:
            k["tila"], k["syy"] = "ei_lisatty", str(tulos.get("syy") or t)[:60]
