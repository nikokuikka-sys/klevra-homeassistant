"""📏 Missä kodin yhteys katkeaa? (Home 1 ja Home 10 25.12.2026, koti B)

Palvelin näkee vain, että koti hiljeni. Tämä mittaa kodin päässä neljä asiaa, jotka erottavat syyt toisistaan:
  · vaihe, jossa pyyntö epäonnistui tai viipyi: nimi (DNS), yhdistäminen vai vastauksen odotus
  · palvelimen syke avoimessa kyselyssä: kuinka kauan oli hiljaa, ja vastasiko reititin sillä välin
  · Home Assistantin oma pysähdys: tapahtumasilmukka ei päässyt ajoon
  · verkkokortti: montako kertaa linkki on katkennut, nopeus ja vialliset kehykset
  · laite: suorittimen lämpötila, alijännite ja kuumuuden takia hidastettu suoritin (Raspberry), vain jos ydin kertoo ne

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


def lue_laite(juuri: str = "/"):
    """Suorittimen lämpötila (°C) ja Raspberryn virran tila ytimen omista tiedostoista. Ei uutta oikeutta eikä käskyä laitteelle. Puuttuva tieto jää pois."""
    j, t = Path(juuri) / "sys", {}

    def teksti(p):
        try:
            return p.read_text(encoding="ascii").strip()
        except (OSError, ValueError):
            return ""

    for z in sorted((j / "class/thermal").glob("thermal_zone*")):
        laji = teksti(z / "type")
        if "cpu" in laji or laji == "x86_pkg_temp":
            try:
                c = int(teksti(z / "temp")) / 1000
            except ValueError:
                continue
            if 0 < c < 150:
                t["lampo_c"] = round(c, 1)
                break
    try:        # firmwaren bitit: 0 alijännite nyt, 2 hidastettu nyt, 3 lämpöraja nyt; 16, 18 ja 19 samat käynnistyksen jälkeen
        b = int(teksti(j / "devices/platform/soc/soc:firmware/get_throttled"), 16)
    except ValueError:
        for h in (j / "class/hwmon").glob("hwmon*"):
            a = teksti(h / "in0_lcrit_alarm") if teksti(h / "name") == "rpi_volt" else ""
            if a in ("0", "1"):
                t["alijannite"] = a == "1"
        return t
    return {**t, "alijannite": bool(b & 1), "alijannite_ollut": bool(b & 1 << 16), "hidastettu": bool(b & 0b1100), "hidastettu_ollut": bool(b & 0b11 << 18)}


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
    def __init__(self, ajo=None, linkki=lue_linkki, vastaa=reititin_vastaa, kello=time.monotonic, aika=time.time, laite=lue_laite):
        self._ajo, self._lue, self._vastaa, self._kello, self._aika = ajo or asyncio.to_thread, linkki, vastaa, kello, aika
        self.hairiot = deque(maxlen=ENINTAAN)
        self.linkki, self._reititin = {}, None
        self._lue_laite, self._laite, self._lammot = laite, {}, deque(maxlen=90)      # lämpötilat tunnin ajalta (luku kerran minuutissa)
        self._viimeksi = None       # kyselyn viimeisin merkki; None = kysely ei ole auki tai palvelin ei sykkinyt
        self._sykkii = False
        self._hiljaa = None
        self._linkki_luettu = None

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
        self.hairiot.append({"t": int(self._aika()), "laji": laji, "kesto_s": round(kesto, 1), **muu})

    async def _paivita_linkki(self):
        self._linkki_luettu = self._kello()
        self.linkki, self._reititin = await self._ajo(self._lue)
        self._laite = await self._ajo(self._lue_laite)
        if "lampo_c" in self._laite:
            self._lammot.append((self._aika(), self._laite["lampo_c"]))

    async def kierros(self, viive=0.0):
        """Kerran sekunnissa. `viive` = paljonko herätys myöhästyi (Home Assistantin pysähdys)."""
        nyt = self._kello()
        if viive >= PYSAHDYS_S:
            self._lisaa("pysahdys", viive)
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

    async def seuraa(self):
        while True:
            a = self._kello()
            await asyncio.sleep(1)
            try:
                await self.kierros(max(0.0, self._kello() - a - 1))
            except Exception:  # noqa: BLE001 — mittaus on lisä
                self._hiljaa = None

    def tiedot(self):
        """Palvelimelle: verkkokortin ja laitteen luvut ja viimeisimmät häiriöt tunnin ajalta."""
        raja = self._aika() - SAILYY_S
        lammot = [c for t, c in self._lammot if t > raja]
        laite = {**self._laite, **({"lampo_max_c": max(lammot)} if lammot else {})}
        return {"linkki": {k: v for k, v in self.linkki.items() if v is not None}, **({"laite": laite} if laite else {}), "hairiot": [h for h in self.hairiot if h["t"] > raja][-LAHTEE:]}
