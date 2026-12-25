"""🌡 Home Assistant -laitteen kunto (Niko 25.12.2026: «lisäosa käynnistää aina oletuksena tämän ja seuraa näitä lukemia»).

Kerran minuutissa ytimen omista tiedostoista: suorittimen lämpötila, virran riittävyys, kuumuushidastus, malli, muisti, levy, kuormitus ja käynnistysaika.
Käyttäjä ei ota mitään käyttöön. 🔴 Vain nämä luvut: ei nimiä, osoitteita, sarjanumeroa eikä prosesseja. Puuttuva lukema jää pois, eikä virhe näy sillassa.
Lukeminen on säikeessä. Palvelimelle vain muutos tai VALI_S:n välein, olemassa olevan kutsun mukana. Palvelin voi pysäyttää mittarit (`mittarit_pois`).
"""
from __future__ import annotations

from collections import deque
import os
from pathlib import Path
import re
import shutil
import threading
import time

AVAIN = "klevra_laitemittari"
LUKUVALI_S = 60
VALI_S = 300
VRK_S = 86400
LOKERO_S = 600
#: Näin suuri muutos lähtee heti; pienempi seuraavan VALI_S:n mukana.
KYNNYS = {"lampo_c": 2.0, "muisti_pros": 10, "levy_vapaa_pros": 2}
HETI = ("alijannite", "alijannite_ollut", "hidastettu", "hidastettu_ollut", "malli", "levy_tyyppi", "kaynnistyi", "ha_kaynnistyi", "pysahdyksia_h", "verkko_katkot_vrk", "virtaohjaus")
_MALLI = re.compile(r"^(Raspberry Pi [A-Za-z0-9 +]{1,30}?)(?: Rev [\w.]+)?$")


def _teksti(p) -> str:
    try:
        return Path(p).read_text(encoding="utf-8", errors="replace").strip("\0\n ")
    except OSError:
        return ""


def _luku(teksti, kanta=10):
    try:
        return int(teksti, kanta)
    except ValueError:
        return None


def malli(juuri="/"):
    """Tunnettu Raspberry Pi ilman versionumeroa tai None. Sarjanumeroa ei lueta talteen."""
    j = Path(juuri)
    ehdokkaat = [_teksti(j / "proc/device-tree/model")]
    ehdokkaat += [r.partition(":")[2].strip() for r in _teksti(j / "proc/cpuinfo").splitlines() if r.startswith("Model")]
    return next((m.group(1).strip() for m in map(_MALLI.match, ehdokkaat) if m), None)


def _lampo(j):
    for z in sorted((j / "class/thermal").glob("thermal_zone*")):
        laji = _teksti(z / "type")
        if "cpu" in laji or laji == "x86_pkg_temp":
            c = _luku(_teksti(z / "temp"))
            if c is not None and 0 < c < 150000:
                return {"lampo_c": round(c / 1000, 1)}
    return {}


def _virta(j):
    # firmwaren bitit: 0 alijännite nyt, 2 hidastettu nyt, 3 lämpöraja nyt; 16, 18 ja 19 samat käynnistyksen jälkeen
    b = _luku(_teksti(j / "devices/platform/soc/soc:firmware/get_throttled"), 16)
    if b is not None:
        return {"alijannite": bool(b & 1), "alijannite_ollut": bool(b & 1 << 16), "hidastettu": bool(b & 0b1100), "hidastettu_ollut": bool(b & 0b11 << 18)}
    for h in (j / "class/hwmon").glob("hwmon*"):
        a = _teksti(h / "in0_lcrit_alarm") if _teksti(h / "name") == "rpi_volt" else ""
        if a in ("0", "1"):
            return {"alijannite": a == "1"}
    return {}


def _muisti(j):
    r = dict(x.split(":", 1) for x in _teksti(j / "meminfo").splitlines() if ":" in x)
    kaikki, vapaa = (_luku((r.get(n) or "").replace("kB", "").strip()) for n in ("MemTotal", "MemAvailable"))
    return {"muisti_pros": round(100 * (kaikki - vapaa) / kaikki), "muisti_gt": round(kaikki * 1024 / 1e9, 1)} if kaikki and vapaa is not None and 0 <= vapaa <= kaikki else {}


def _kuorma(j):
    try:
        return {"kuorma_5min": round(float(_teksti(j / "loadavg").split()[1]) / (os.cpu_count() or 1), 2)}
    except (IndexError, ValueError):
        return {}


def _prosessori(j):
    """Suorittimen kertymä (työ, kaikki). Käyttöprosentti on kahden luvun erotus (Laitemittari.kierros)."""
    osat = [_luku(x) for x in next((r for r in _teksti(j / "stat").splitlines() if r.startswith("cpu ")), "").split()[1:9]]
    if len(osat) < 5 or None in osat:
        return {}
    return {"_suoritin": (sum(osat) - osat[3] - osat[4], sum(osat))}      # 3 = lepo, 4 = levyn odotus


def _kaynnistyi(j):
    b = next((_luku(r[6:].strip()) for r in _teksti(j / "stat").splitlines() if r.startswith("btime ")), None)
    return {"kaynnistyi": round(b / 60) * 60} if b else {}       # kellon säätö heiluttaa sekunteja


def _levy(kansio):
    d = shutil.disk_usage(kansio)
    return {"levy_vapaa_pros": round(100 * d.free / d.total), "levy_vapaa_gt": round(d.free / 1e9, 1)} if d.total else {}


def _levytyyppi(juuri, kansio):
    """sd, emmc, nvme tai usb. Muu tai epäselvä jää pois. Levyn nimeä tai sarjanumeroa ei lueta."""
    paras = ("", "")
    for r in _teksti(juuri / "proc/self/mountinfo").splitlines():
        alku, _, loppu = r.partition(" - ")
        o, l = alku.split(), loppu.split()
        if len(o) > 4 and len(l) > 1 and (str(kansio) + "/").startswith(o[4].rstrip("/") + "/") and len(o[4]) >= len(paras[0]):
            paras = (o[4], l[1])
    m = re.match(r"^/dev/(mmcblk\d+|nvme\d+n\d+|sd[a-z]+)", paras[1])
    if not m:
        return {}
    levy = m.group(1)
    if levy.startswith("nvme"):
        return {"levy_tyyppi": "nvme"}
    if levy.startswith("mmcblk"):
        laji = {"SD": "sd", "MMC": "emmc"}.get(_teksti(juuri / "sys/class/block" / levy / "device/type"))
    else:
        laji = "usb" if "/usb" in os.path.realpath(juuri / "sys/class/block" / levy) else None
    return {"levy_tyyppi": laji} if laji else {}


def lue(kansio=None, juuri="/"):
    """Kaikki lukemat, jotka tämä laite kertoo. Ajetaan säikeessä. Yhden virhe ei vie muita."""
    j, t = Path(juuri), {}
    for f, x in ((_lampo, j / "sys"), (_virta, j / "sys"), (_muisti, j / "proc"), (_kuorma, j / "proc"), (_prosessori, j / "proc"), (_kaynnistyi, j / "proc"), (_levy, kansio),
                 (lambda k: _levytyyppi(j, k), kansio)):
        try:
            if x is not None:
                t.update(f(x))
        except Exception:  # noqa: BLE001, S112 — lukema puuttuu
            continue
    m = malli(juuri)
    return {**t, "malli": m} if m else t


_lukko = threading.Lock()


def lue_yksin(kansio=None):
    """Yksi luku kerrallaan koko prosessissa: jumiutunut levy varaa enintään yhden säikeen. Edellinen kesken → None."""
    if not _lukko.acquire(blocking=False):
        return None
    try:
        return lue(kansio)
    finally:
        _lukko.release()


class Laitemittari:
    """Yksi koko Home Assistantille. `ajo` = säikeessä ajava kutsu."""

    def __init__(self, ajo, kansio=None, ha_kaynnistyi=None, lue=lue_yksin, aika=time.time):
        self._ajo, self._kansio, self._ha, self._lue, self._aika = ajo, kansio, ha_kaynnistyi, lue, aika
        self.pois = False
        self.arvot = {}
        self.kuuntelijat = []
        self._alku, self._lokerot, self._suoritin = None, deque(), None
        self._lahetetty = {}        # silta → (aika, sisältö)
        self._purut = []

    def lopeta(self):
        for p in self._purut:
            p()
        self._purut = []

    async def kierros(self, _nyt=None):
        if self.pois:
            return
        t = await self._ajo(self._lue, self._kansio)
        if self.pois or t is None:
            return
        nyt = self._aika()
        vanha, self._suoritin = self._suoritin, t.pop("_suoritin", None)
        if vanha and self._suoritin and self._suoritin[1] > vanha[1]:
            t["prosessori_pros"] = min(100, max(0, round(100 * (self._suoritin[0] - vanha[0]) / (self._suoritin[1] - vanha[1]))))
        if "lampo_c" in t:
            self._alku = self._alku or nyt
            lokero = nyt // LOKERO_S
            if self._lokerot and self._lokerot[-1][0] == lokero:
                self._lokerot[-1][1] = max(self._lokerot[-1][1], t["lampo_c"])
            else:
                self._lokerot.append([lokero, t["lampo_c"]])
            while (self._lokerot[0][0] + 1) * LOKERO_S <= nyt - VRK_S:
                self._lokerot.popleft()
            t["lampo_vrk_max_c"] = max(c for _, c in self._lokerot)
            t["vrk_alku"] = int(max(self._alku, nyt - VRK_S))
        if self._ha:
            t["ha_kaynnistyi"] = int(self._ha)
        self.arvot = {**t, "luettu": int(nyt)}
        self._kerro()

    def _kerro(self):
        for k in list(self.kuuntelijat):
            k()

    def aseta_pois(self, pois):
        """Palvelimen pysäytys jokaisesta vastauksesta. Puuttuva kenttä = päällä."""
        if pois == self.pois:
            return
        self.pois = pois
        if pois:
            self.arvot, self._lahetetty, self._alku, self._suoritin = {}, {}, None, None
            self._lokerot.clear()
            self._kerro()

    # ── Palvelimelle ──
    @staticmethod
    def _merkki(s):
        h = s.get("hairiot") or []
        return [(s.get("laite") or {}).get(k) for k in HETI] + [sorted((k, v) for k, v in (s.get("linkki") or {}).items() if k not in ("vialliset", "virheet")), h[-1] if h else None]

    def lahteva(self, silta, yhteys=None):
        """Yhteysmittarin ja laitteen luvut tälle sillalle, tai None: mikään olennainen ei muuttunut eikä VALI_S ole kulunut."""
        if self.pois:
            return None
        y = dict(yhteys or {})
        laite = {**self.arvot, **y.pop("laite", {})}
        s = {**y, **({"laite": laite} if laite else {})}
        if not s:
            return None
        nyt = self._aika()
        aika, vanha = self._lahetetty.get(silta, (None, None))
        if vanha is not None and nyt - aika < VALI_S and self._merkki(s) == self._merkki(vanha):
            v = vanha.get("laite") or {}
            if all((k in laite) == (k in v) and abs(laite.get(k, 0) - v.get(k, 0)) < raja for k, raja in KYNNYS.items()):
                return None
        self._lahetetty[silta] = (nyt, s)
        return s

    def unohda(self, silta):
        """Kutsu ei mennyt perille: samat luvut lähtevät seuraavan mukana."""
        self._lahetetty.pop(silta, None)


async def kaynnista(hass, ha_kaynnistyi):
    """Aina päällä. Ensimmäinen luku heti taustalla, sitten kerran minuutissa."""
    from datetime import timedelta

    from homeassistant.helpers.event import async_track_time_interval

    vanha = hass.data.get(AVAIN)
    if vanha is not None:
        vanha.lopeta()
    m = hass.data[AVAIN] = Laitemittari(hass.async_add_executor_job, hass.config.config_dir, ha_kaynnistyi)

    async def kierros(_nyt=None):
        try:
            await m.kierros()
        except Exception:  # noqa: BLE001 — mittaus on lisä
            m.arvot = {}

    m._purut.append(async_track_time_interval(hass, kierros, timedelta(seconds=LUKUVALI_S)))
    t = hass.async_create_background_task(kierros(), "klevra-laitemittari")
    m._purut.append(t.cancel)
    return m
