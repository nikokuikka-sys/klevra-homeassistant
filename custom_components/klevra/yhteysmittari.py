"""📏 Missä kodin yhteys katkeaa? (Home 1 ja Home 10 25.12.2026, koti B)

Palvelin näkee vain, että koti hiljeni. Tämä mittaa kodin päässä neljä asiaa, jotka erottavat syyt toisistaan:
  · vaihe, jossa pyyntö epäonnistui tai viipyi: nimi (DNS), yhdistäminen vai vastauksen odotus
  · palvelimen syke avoimessa kyselyssä: kuinka kauan oli hiljaa, ja vastasiko reititin sillä välin
  · Home Assistantin oma pysähdys: tapahtumasilmukka ei päässyt ajoon
  · verkkokortti: montako kertaa linkki on katkennut, nopeus ja vialliset kehykset

🔴 Vain lukuja ja lajeja. Ei osoitteita, nimiä, laitteita eikä lokia. Mittaus ei muuta yhteyttä eikä yritä mitään uudelleen: virhe mittauksessa ei saa näkyä sillassa.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from pathlib import Path

HILJAA_S = 8.0          # palvelimen syke tulee 2–3 s välein
PYSAHDYS_S = 2.0
HIDAS_S = 2.0
LINKKI_VALI_S = 60.0
ENINTAAN = 20
LAHTEE = 10
SAILYY_S = 3600
#: Home Assistantin käynnistys tukkii silmukkaa aina hetken: nämä pysähdykset lasketaan erikseen.
KAYNNISTYS_S = 300.0
SYITA = 5
LYONTI_S = 0.5
_PROSESSI = time.monotonic()        # moduuli ladataan kerran, joten Klevran uudelleenlataus ei nollaa tätä


def reitti(teksti: str):
    """/proc/net/route → (verkkokortti, reitittimen osoite) tai (None, None). Puhdas."""
    for r in teksti.splitlines()[1:]:
        o = r.split()
        if len(o) > 3 and o[1] == "00000000" and int(o[3], 16) & 2:
            return o[0], ".".join(str(int(o[2][i:i + 2], 16)) for i in (6, 4, 2, 0))
    return None, None


def lue_linkki(juuri: str = "/"):
    """Verkkokortin laskurit ja reitittimen osoite (osoite vain tähän prosessiin). Puuttuva tieto = None."""
    j = Path(juuri)
    try:
        kortti, ip = reitti((j / "proc/net/route").read_text(encoding="ascii"))
    except (OSError, ValueError):
        return {}, None
    if not kortti:
        return {}, None

    def luku(nimi):
        try:
            return int((j / "sys/class/net" / kortti / nimi).read_text(encoding="ascii"))
        except (OSError, ValueError):
            return None

    try:
        duplex = (j / "sys/class/net" / kortti / "duplex").read_text(encoding="ascii").strip()
    except OSError:
        duplex = None
    nopeus = luku("speed")
    return {"langaton": (j / "sys/class/net" / kortti / "wireless").exists(), "vaihdot": luku("carrier_changes"), "nopeus": nopeus if nopeus and nopeus > 0 else None,
            "duplex": duplex if duplex in ("full", "half") else None, "vialliset": luku("statistics/rx_crc_errors"), "virheet": luku("statistics/rx_errors")}, ip


async def reititin_vastaa(ip, aikaraja=1.0):
    """Yhteys reitittimeen. Torjuttu yhteys on vastaus: laite on olemassa. None = reitittimen osoitetta ei tiedetä."""
    if not ip:
        return None
    try:
        _, k = await asyncio.wait_for(asyncio.open_connection(ip, 80), aikaraja)
        k.close()
        return True
    except ConnectionRefusedError:
        return True
    except (OSError, asyncio.TimeoutError):
        return False


class VastausVirhe(ValueError):
    """Palvelin tai välityspalvelin vastasi muuta kuin JSONia."""


class Yhteysmittari:
    def __init__(self, ajo=None, linkki=lue_linkki, vastaa=reititin_vastaa, kello=time.monotonic, aika=time.time, alku=None, vahti=None):
        self._alku = _PROSESSI if alku is None else alku
        self.vahti = vahti
        self._lyonti, self._tukos, self._ajastin = None, 0.0, None
        self._ajo, self._lue, self._vastaa, self._kello, self._aika = ajo or asyncio.to_thread, linkki, vastaa, kello, aika
        self.hairiot = deque(maxlen=ENINTAAN)
        self.linkki, self._reititin = {}, None
        self.pois = False
        self._pysahdykset, self._vaihdot = deque(maxlen=1000), deque(maxlen=1000)
        self._viimeksi = None       # kyselyn viimeisin merkki; None = kysely ei ole auki tai palvelin ei sykkinyt
        self._sykkii = False
        self._hiljaa = None
        self._linkki_luettu = None

    def aseta_pois(self, pois):
        self.pois = pois
        if self.vahti is not None:
            self.vahti.pois = pois

    # ── Kysely ──
    def merkki(self):
        self._viimeksi = self._kello()

    def valmis(self):
        self._viimeksi = None

    async def lue(self, vastaus) -> bytes:
        """Vastauksen runko pala palalta, jotta syke nähdään. Virhe nousee kutsujalle samana kuin ilman mittausta."""
        osat = []
        try:
            async for osa in vastaus.content.iter_any():
                if osat:
                    self._sykkii = True
                    self.merkki()
                osat.append(osa)
        finally:
            self.valmis()
        return b"".join(osat)

    async def json(self, vastaus):
        import json

        if not hasattr(vastaus, "content"):
            return await vastaus.json()
        runko = await self.lue(vastaus)
        try:
            return json.loads(runko)
        except ValueError:      # myös kelvoton UTF-8. Lokiin HTTP-koodi ja syy, ei rungon sisältöä
            syy = "vastaus on tyhjä" if not runko.strip() else "vastaus ei ole JSONia"
            raise VastausVirhe(f"HTTP {getattr(vastaus, 'status', '?')}, {syy}") from None

    # ── Pyynnön vaiheet ──
    def jaljita(self):
        """aiohttp:n TraceConfig: epäonnistuneen tai hitaan pyynnön vaihe."""
        import aiohttp

        t = aiohttp.TraceConfig()

        def hetki(nimi):
            async def merkitse(_s, c, _p):
                setattr(c, nimi, self._kello())
            return merkitse

        for tapahtuma, nimi in ((t.on_request_start, "alku"), (t.on_dns_resolvehost_start, "nimi0"), (t.on_dns_resolvehost_end, "nimi1"),
                                (t.on_connection_create_start, "yht0"), (t.on_connection_create_end, "yht1")):
            tapahtuma.append(hetki(nimi))

        async def loppu(_s, c, _p):
            for vaihe, a, b in (("nimi", "nimi0", "nimi1"), ("yhdistaminen", "yht0", "yht1")):
                if hasattr(c, a) and hasattr(c, b) and getattr(c, b) - getattr(c, a) >= HIDAS_S:
                    self._lisaa("hidas", getattr(c, b) - getattr(c, a), vaihe=vaihe)
                    return

        async def virhe(_s, c, p):
            if isinstance(p.exception, asyncio.CancelledError):
                return
            vaihe = "nimi" if hasattr(c, "nimi0") and not hasattr(c, "nimi1") else "yhdistaminen" if hasattr(c, "yht0") and not hasattr(c, "yht1") else "vastaus"
            self._lisaa("virhe", self._kello() - getattr(c, "alku", self._kello()), vaihe=vaihe, aikaraja=isinstance(p.exception, asyncio.TimeoutError))

        t.on_request_end.append(loppu)
        t.on_request_exception.append(virhe)
        return t

    # ── Tausta ──
    def _lisaa(self, laji, kesto, **muu):
        if self.pois:
            return
        self.hairiot.append({"t": int(self._aika()), "laji": laji, "kesto_s": round(kesto, 1), **muu})

    async def _paivita_linkki(self):
        self._linkki_luettu = self._kello()
        ennen = self.linkki.get("vaihdot")
        self.linkki, self._reititin = await self._ajo(self._lue)
        nyt = self.linkki.get("vaihdot")
        if ennen is not None and nyt is not None and nyt > ennen:
            self._vaihdot.append((self._aika(), nyt - ennen))

    async def kierros(self, viive=0.0):
        """Kerran sekunnissa. `viive` = paljonko herätys myöhästyi (Home Assistantin pysähdys)."""
        if self.pois:
            self.hairiot.clear()
            self._pysahdykset.clear()
            self._hiljaa = None
            return
        nyt = self._kello()
        syy = self.vahti.ota() if self.vahti is not None else None
        if viive >= PYSAHDYS_S:
            alussa = nyt - viive - self._alku < KAYNNISTYS_S
            self._lisaa("pysahdys", viive, **({"kaynnistys": True} if alussa else {}), **({"syy": syy} if syy else {}))
            self._pysahdykset.append((self._aika(), viive, alussa, syy))
        if self._linkki_luettu is None or nyt - self._linkki_luettu >= LINKKI_VALI_S:
            await self._paivita_linkki()
        hiljaa = nyt - self._viimeksi if self._sykkii and self._viimeksi is not None else 0
        h = self._hiljaa
        if h is None and hiljaa >= HILJAA_S:
            h = self._hiljaa = {"alku": self._viimeksi, "reititin": None, "pysahdys": 0.0, "vaihdot": self.linkki.get("vaihdot"), "loppu": nyt}
        if h is None:
            return
        h["pysahdys"] = max(h["pysahdys"], viive)
        if self._viimeksi == h["alku"]:
            h["loppu"] = nyt
            v = await self._vastaa(self._reititin)
            h["reititin"] = v if h["reititin"] is None else h["reititin"] and v is not False      # yksikin vastaamaton koe jää näkyviin
            return
        self._hiljaa = None
        await self._paivita_linkki()
        ennen, jalkeen = h["vaihdot"], self.linkki.get("vaihdot")
        self._lisaa("hiljaa", h["loppu"] - h["alku"], reititin=h["reititin"], pysahdys_s=round(h["pysahdys"], 1), linkki_katkesi=None if ennen is None or jalkeen is None else jalkeen > ennen)

    def _lyo(self, silmukka):
        """Oma syke silmukasta. `kierros` voi odottaa verkkoa: sen aikana alkanut pysähdys näkyy tästä (`_tukos`)."""
        nyt = self._kello()
        if self._lyonti is not None:
            self._tukos = max(self._tukos, nyt - self._lyonti - LYONTI_S)
        self._lyonti = nyt
        self.vahti.syke()
        self._ajastin = silmukka.call_later(LYONTI_S, self._lyo, silmukka)

    async def seuraa(self):
        if self.vahti is None:
            from .pysahdysvahti import Pysahdysvahti

            self.vahti = Pysahdysvahti()
            self.vahti.pois = self.pois
        self.vahti.kaynnista()
        self._lyonti, self._tukos = None, 0.0      # tauko käynnistysten välissä ei ole pysähdys
        self._lyo(asyncio.get_running_loop())
        try:
            while True:
                a = self._kello()
                await asyncio.sleep(1)
                viive, self._tukos = max(self._kello() - a - 1, self._tukos, 0.0), 0.0
                try:
                    await self.kierros(viive)
                except Exception:  # noqa: BLE001 — mittaus on lisä
                    self._hiljaa = None
        finally:
            self._ajastin.cancel()
            self.vahti.lopeta()

    @staticmethod
    def _syyt(pysahdykset):
        """Vuorokauden pysähdykset tekijän mukaan, eniten aikaa vienyt ensin."""
        ryhmat = {}
        for t, kesto, _, syy in pysahdykset:
            a = tuple((syy or {}).get(k) for k in ("integraatio", "moduuli", "funktio", "laji", "saie"))
            r = ryhmat.setdefault(a, {"kpl": 0, "yht_s": 0.0, "pisin_s": 0.0, "viimeksi": 0})
            r["kpl"], r["yht_s"], r["pisin_s"], r["viimeksi"] = r["kpl"] + 1, r["yht_s"] + kesto, max(r["pisin_s"], kesto), int(t)
        ulos = sorted(ryhmat.items(), key=lambda x: -x[1]["yht_s"])[:SYITA]
        return [{**{k: v for k, v in zip(("integraatio", "moduuli", "funktio", "laji", "saie"), a, strict=True) if v}, **r, "yht_s": round(r["yht_s"], 1), "pisin_s": round(r["pisin_s"], 1)} for a, r in ulos]

    def tiedot(self):
        """Palvelimelle: verkkokortin luvut, Home Assistantin pysähdykset ja viimeisimmät häiriöt tunnin ajalta."""
        raja = self._aika() - SAILYY_S
        for jono in (self._pysahdykset, self._vaihdot):
            while jono and jono[0][0] <= self._aika() - 86400:
                jono.popleft()
        kaikki = [x for x in self._pysahdykset if not x[2]]
        p = [x[1] for x in kaikki if x[0] > raja]
        laite = {"pysahdyksia_h": len(p), "pysahdyksia_vrk": len(kaikki), **({"pysahdys_pisin_s": round(max(p), 1)} if p else {}),
                 **({"pysahdyksia_alussa": n} if (n := len(self._pysahdykset) - len(kaikki)) else {})}
        if self.linkki.get("vaihdot") is not None:       # katkeaminen ja palautuminen ovat kaksi muutosta
            laite["verkko_katkot_vrk"] = (sum(n for _, n in self._vaihdot) + 1) // 2
        return {"linkki": {k: v for k, v in self.linkki.items() if v is not None}, "laite": laite, **({"syyt": syyt} if (syyt := self._syyt(kaikki)) else {}), "hairiot": [h for h in self.hairiot if h["t"] > raja][-LAHTEE:]}
