"""Ääni Home Assistantin PulseAudioon (hassio_audio).

Ohjaus (voimakkuus, mykistys, nielut) tehdään pulsectl-kirjastolla. Virta on oma ohut kerros libpulsen päällä, koska
tarvitaan kaksi asiaa, joita valmiit kirjastot eivät anna: viiveen mittaus tahdistukseen ja DONT_MOVE, jolloin katkenneen
kaiuttimen ääni ei siirry toisen huoneen kaiuttimeen.
"""

from __future__ import annotations

import asyncio
import ctypes as c
import ctypes.util
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import pulsectl

from .loki import harvaan, kunnossa

_LOKI = logging.getLogger(__name__)

_S16LE = 3
_LIPUT = 0x2 | 0x8 | 0x200 | 0x2000   # INTERPOLATE_TIMING, AUTO_TIMING_UPDATE, DONT_MOVE, ADJUST_LATENCY
_SAADETTAVA = 0x400                   # VARIABLE_RATE: PulseAudio muuntaa taajuuden, joten nopeutta voi säätää ilman napsahdusta
_VALMIS_YHTEYS, _VALMIS_VIRTA = 4, 2
OHJAUS_RAJA_S = 3
MITTAUSVALI_S = 0.05


class AaniVirhe(Exception):
    """Ääniyhteys puuttuu tai katkesi."""


class _Muoto(c.Structure):
    _fields_ = [("format", c.c_int), ("rate", c.c_uint32), ("channels", c.c_uint8)]


class _Puskuri(c.Structure):
    _fields_ = [(n, c.c_uint32) for n in ("maxlength", "tlength", "prebuf", "minreq", "fragsize")]


class _Ajoitus(c.Structure):
    """pa_timing_info"""
    _fields_ = [("s", c.c_long), ("us", c.c_long), ("kellot_samat", c.c_int), ("nielu_us", c.c_uint64), ("lahde_us", c.c_uint64),
                ("matka_us", c.c_uint64), ("soi", c.c_int), ("kirjoitus_epavarma", c.c_int), ("kirjoitettu", c.c_int64),
                ("luku_epavarma", c.c_int), ("luettu", c.c_int64), ("nielu_sovittu_us", c.c_uint64)]


_kirjasto = None


def _pa():
    global _kirjasto
    if _kirjasto is None:
        k = c.CDLL(ctypes.util.find_library("pulse") or "libpulse.so.0")
        p, i, s, z, u32 = c.c_void_p, c.c_int, c.c_char_p, c.c_size_t, c.c_uint32
        for nimi, tulos, args in (
            ("pa_mainloop_new", p, []), ("pa_mainloop_free", None, [p]), ("pa_mainloop_get_api", p, [p]),
            ("pa_mainloop_iterate", i, [p, i, p]), ("pa_context_new", p, [p, s]), ("pa_context_connect", i, [p, s, i, p]),
            ("pa_context_get_state", i, [p]), ("pa_context_disconnect", None, [p]), ("pa_context_unref", None, [p]),
            ("pa_proplist_new", p, []), ("pa_proplist_sets", i, [p, s, s]), ("pa_proplist_free", None, [p]),
            ("pa_stream_new_with_proplist", p, [p, s, c.POINTER(_Muoto), p, p]),
            ("pa_stream_connect_playback", i, [p, s, c.POINTER(_Puskuri), i, p, p]),
            ("pa_stream_get_state", i, [p]), ("pa_stream_writable_size", z, [p]),
            ("pa_stream_write", i, [p, c.c_char_p, z, p, c.c_int64, i]),
            ("pa_stream_get_buffer_attr", c.POINTER(_Puskuri), [p]), ("pa_stream_update_sample_rate", p, [p, u32, p, p]),
            ("pa_stream_get_timing_info", c.POINTER(_Ajoitus), [p]), ("pa_stream_update_timing_info", p, [p, p, p]),
            ("pa_operation_unref", None, [p]),
            ("pa_stream_get_latency", i, [p, c.POINTER(c.c_uint64), c.POINTER(i)]),
            ("pa_stream_disconnect", i, [p]), ("pa_stream_unref", None, [p]), ("pa_usec_to_bytes", z, [c.c_uint64, c.POINTER(_Muoto)]),
        ):
            f = getattr(k, nimi)
            f.restype, f.argtypes = tulos, args
        _kirjasto = k
    return _kirjasto


class Virta:
    """Yksi 16-bittinen toistovirta yhteen nieluun. Yhtä oliota käyttää vain yksi säie."""

    def __init__(self, nielu, taajuus, kanavat, nimi, puskuri_ms=120, pyynto_ms=None, saadettava=False):
        self.kehys = 2 * kanavat
        self.taajuus = taajuus
        pa = self._k = _pa()
        self._silmukka = pa.pa_mainloop_new()
        self._yhteys = self._virta = None
        self._pyydetty, self._mitattu = 0.0, None
        self._pyynto_tahtiin = self.mitattu_tahtiin = True
        self.nielu_us = None            # ääntä kaiuttimen puskurissa viimeisimmässä mittauksessa
        self.vajaus_us = None           # paljonko kaiuttimen omassa puskurissa on sovittua vähemmän ääntä (radio jäljessä)
        try:
            self._yhteys = pa.pa_context_new(pa.pa_mainloop_get_api(self._silmukka), b"Klevra Kaiuttimet")
            if pa.pa_context_connect(self._yhteys, None, 1, None) < 0:   # 1 = ei käynnistetä omaa palvelinta
                raise AaniVirhe("PulseAudio ei vastaa")
            self._odota(pa.pa_context_get_state, self._yhteys, _VALMIS_YHTEYS, "PulseAudio ei vastaa")
            muoto = _Muoto(_S16LE, taajuus, kanavat)
            tavoite = pa.pa_usec_to_bytes(puskuri_ms * 1000, c.byref(muoto))
            pyynto = pa.pa_usec_to_bytes(pyynto_ms * 1000, c.byref(muoto)) if pyynto_ms else tavoite // 6
            puskuri = _Puskuri(0xFFFFFFFF, tavoite, 0, pyynto, 0xFFFFFFFF)
            tiedot = pa.pa_proplist_new()
            pa.pa_proplist_sets(tiedot, b"media.role", b"music")
            self._virta = pa.pa_stream_new_with_proplist(self._yhteys, nimi.encode(), c.byref(muoto), None, tiedot)
            pa.pa_proplist_free(tiedot)
            if not self._virta or pa.pa_stream_connect_playback(self._virta, nielu.encode(), c.byref(puskuri), _LIPUT | (_SAADETTAVA if saadettava else 0), None, None) < 0:
                raise AaniVirhe("virtaa ei saatu auki")
            self._odota(pa.pa_stream_get_state, self._virta, _VALMIS_VIRTA, "kaiuttimen ääntä ei löydy")
            saatu = pa.pa_stream_get_buffer_attr(self._virta)
            self.tavoite = saatu.contents.tlength if saatu else tavoite      # PulseAudio vähentää tästä kaiuttimen oman puskurin
        except BaseException:
            self.sulje()
            raise

    def _odota(self, lue, olio, valmis, viesti, aikaraja=5):
        loppu = time.monotonic() + aikaraja
        while (tila := lue(olio)) != valmis:
            if tila > valmis or time.monotonic() > loppu:
                raise AaniVirhe(viesti)
            self._kierros()
            time.sleep(0.002)

    def _kierros(self):
        while self._k.pa_mainloop_iterate(self._silmukka, 0, None) > 0:
            pass

    def vapaata(self):
        """Montako tavua mahtuu nyt. Nostaa virheen, jos kaiutin katkesi."""
        self._kierros()
        if self._k.pa_stream_get_state(self._virta) != _VALMIS_VIRTA:
            raise AaniVirhe("kaiutin katkesi")
        n = self._k.pa_stream_writable_size(self._virta)
        return 0 if n == c.c_size_t(-1).value else n - n % self.kehys

    def viive_us(self):
        """Aika siihen, kun nyt kirjoitettava näyte kuuluu, tai None, jos mittausta ei vielä ole."""
        us, neg = c.c_uint64(), c.c_int()
        if self._k.pa_stream_get_latency(self._virta, c.byref(us), c.byref(neg)) < 0:
            return None
        return -us.value if neg.value else us.value

    def uusi_viive_us(self, tahtiin=True):
        """Sama kuin viive_us, mutta vain kun PulseAudiolta on tullut uusi mittaus, muuten None.

        pa_stream_get_latency laskee koko virran iän nykyisellä taajuudella, joten nopeuden säätö vääristäisi sen:
        minuutin soiton jälkeen 0,1 % säätö näyttäisi 60 ms:n erolta.

        `tahtiin` = pyydettävä mittaus kelpaa tahdistukseen. `mitattu_tahtiin` kertoo saman mittauksesta, joka nyt palautettiin."""
        k, nyt = self._k, time.monotonic()
        tulos, self.mitattu_tahtiin = self._lue_viive(), self._pyynto_tahtiin
        # Radion mittaus ei saa viedä tahdistuksen vuoroa: harvaan lukevalla kaiuttimella soitto ei muuten alkaisi koskaan.
        if nyt - self._pyydetty > MITTAUSVALI_S or (tahtiin and not self._pyynto_tahtiin):
            self._pyydetty, self._pyynto_tahtiin = nyt, tahtiin
            if o := k.pa_stream_update_timing_info(self._virta, None, None):
                k.pa_operation_unref(o)
        return tulos

    def _lue_viive(self):
        k = self._k
        t = k.pa_stream_get_timing_info(self._virta)
        if not t:
            return None
        t = t.contents
        leima = t.s * 1_000_000 + t.us
        ika = time.time_ns() // 1000 - leima
        if leima == self._mitattu or not t.soi or t.kirjoitus_epavarma or t.luku_epavarma or not 0 <= ika < 1_000_000:
            return None
        self._mitattu, self.nielu_us, self.vajaus_us = leima, t.nielu_us, t.nielu_sovittu_us - t.nielu_us
        return (t.kirjoitettu - t.luettu) * 1_000_000 // (self.kehys * self.taajuus) + t.nielu_us - ika

    def kirjoita(self, data):
        if data and self._k.pa_stream_write(self._virta, bytes(data), len(data), None, 0, 0) < 0:
            raise AaniVirhe("kirjoitus ei onnistunut")

    def korvaa(self, data):
        """Kirjoita viimeksi kirjoitetut tavut uudelleen. Jo soinut osa ohitetaan, eikä aikajana siirry."""
        if data and self._k.pa_stream_write(self._virta, bytes(data), len(data), None, -len(data), 0) < 0:
            raise AaniVirhe("kirjoitus ei onnistunut")

    def nopeudeksi(self, taajuus):
        """Soita virta tällä taajuudella. Palauttaa False, jos PulseAudio ei salli sitä."""
        o = self._k.pa_stream_update_sample_rate(self._virta, taajuus, None, None)
        if not o:
            return False
        self._k.pa_operation_unref(o)
        self.taajuus = taajuus
        return True

    def sulje(self):
        k = self._k
        if self._virta:
            k.pa_stream_disconnect(self._virta)
            k.pa_stream_unref(self._virta)
            self._virta = None
        if self._yhteys:
            k.pa_context_disconnect(self._yhteys)
            k.pa_context_unref(self._yhteys)
            self._yhteys = None
        if self._silmukka:
            k.pa_mainloop_free(self._silmukka)
            self._silmukka = None


class _Tyosaie:
    """Yksi säie ja yhteys, koska pulsectl ei ole säieturvallinen."""

    def __init__(self):
        self.saie = ThreadPoolExecutor(1, thread_name_prefix="pulse")
        self.pulse = None
        self.kesken = None          # aikarajan ylittänyt kutsu, joka on yhä säikeessä

    def aja(self, f, *a):
        try:
            if self.pulse is None:
                p = pulsectl.Pulse("Klevra Kaiuttimet ohjaus", connect=False)
                p.connect(autospawn=False)      # ei timeout=: pulsectl odottaisi sen aina täyteen. Raja on _aja-metodissa.
                self.pulse = p
            return f(self.pulse, *a)
        except pulsectl.PulseIndexError:
            raise AaniVirhe("kaiuttimen ääntä ei löydy") from None
        except (pulsectl.PulseError, pulsectl.PulseLoopStop, OSError) as e:
            self.sulje()
            raise AaniVirhe(str(e) or type(e).__name__) from None

    def sulje(self):
        vanha, self.pulse = self.pulse, None
        if vanha is not None:
            try:
                vanha.close()
            except Exception:  # noqa: BLE001
                pass


class Ohjaus:
    """Nielut ja voimakkuudet. Jokaisella kaiuttimella on oma säie ja aikaraja, joten jumiutunut kaiutin ei pysäytä muita.
    Jumiutuneeseen säikeeseen ei jonoteta uusia kutsuja eikä sen tilalle luoda uutta: säikeitä on enintään yksi kaiutinta kohden."""

    def __init__(self):
        self._saikeet = {}
        self._aiempi_oletus = None

    async def _aja(self, kohde, f, *a):
        t = self._saikeet.get(kohde)
        if t is None:
            t = self._saikeet[kohde] = _Tyosaie()
        if t.kesken is not None and not t.kesken.done():
            raise AaniVirhe("ääni ei vastaa")
        t.kesken = None
        tyo = t.saie.submit(t.aja, f, *a)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(tyo), OHJAUS_RAJA_S)
        except (TimeoutError, asyncio.CancelledError) as e:
            if not tyo.cancel() and not tyo.done():
                t.kesken = tyo
            if isinstance(e, asyncio.CancelledError):
                raise
            raise AaniVirhe("ääni ei vastannut ajoissa") from None

    async def nielut(self, omat=()):
        """{Bluetooth-osoite: {nimi, voimakkuus, mykistetty}}. `omat` = osoitteet, jotka eivät saa olla järjestelmän oletusulostulo."""
        def lue(p):
            ulos, kaikki = {}, p.sink_list()
            for s in kaikki:
                osoite = _osoite(s)
                if osoite:
                    ulos[osoite] = {"nimi": s.name, "voimakkuus": round(s.volume.value_flat * 100), "mykistetty": bool(s.mute),
                                    # pulsectl antaa viitteen muistiin, jonka PulseAudio on jo vapauttanut: kodissa arvo on 0
                                    "taajuus": (s.sample_spec.rate if hasattr(s, "sample_spec") else 0) or None,
                                    "profiili": s.proplist.get("bluetooth.protocol"), "koodekki": s.proplist.get("bluetooth.codec"),
                                    "lohko_us": getattr(s, "configured_latency", None),
                                    "lepaa": getattr(s, "state", None) == "suspended"}
            try:
                self._palauta_oletus(p, kaikki, {ulos[o]["nimi"] for o in omat if o in ulos})
                kunnossa("oletus")
            except pulsectl.PulseError as e:       # sivuasia: ei saa irrottaa kaiuttimia
                harvaan(_LOKI, logging.WARNING, "oletus", "Oletusulostuloa ei voitu palauttaa: %s", e)
            return ulos
        return await self._aja(None, lue)

    def _palauta_oletus(self, p, kaikki, omat):
        """Home Assistantin PulseAudio tekee juuri yhdistyneestä kaiuttimesta oletusulostulon (module-switch-on-connect).
        Silloin muiden lisäosien äänet siirtyisivät siihen, joten aiempi oletus palautetaan."""
        nyt = p.server_info().default_sink_name
        if nyt not in omat:
            self._aiempi_oletus = nyt
            return
        muut = {s.name: s for s in kaikki if s.name not in omat}
        uusi = muut.get(self._aiempi_oletus) or next((s for s in muut.values() if _osoite(s) is None), None)
        if uusi is not None:
            p.sink_default_set(uusi)
            _LOKI.info("Oletusulostulo palautettu: %s", uusi.name)

    async def aseta(self, nielu, voimakkuus=None, mykistetty=None):
        def tee(p):
            s = p.get_sink_by_name(nielu)
            if voimakkuus is not None:
                p.volume_set_all_chans(s, max(0, min(100, voimakkuus)) / 100)
            if mykistetty is not None:
                p.mute(s, mykistetty)
        await self._aja(nielu, tee)

    async def lepuuta(self, nielu, lepo):
        """Lopeta tai jatka äänen lähetystä kaiuttimeen. Lepäävä kaiutin on yhdistetty, mutta ei kuormita radiota."""
        def tee(p):
            p.sink_suspend(p.get_sink_by_name(nielu).index, lepo)
        await self._aja(nielu, tee)

    async def varmista_a2dp(self, osoite):
        """Kaiutin, jossa on mikrofoni, voi jäädä puheluprofiiliin. Vaihda musiikkiprofiiliin, jos sellainen on tarjolla.

        False = kortti on olemassa, mutta musiikkikanava ei ole auki, joten PulseAudio ei voi vaihtaa siihen."""
        def tee(p):
            tulos = None
            for kortti in p.card_list():
                if osoite.replace(":", "_") not in kortti.name and kortti.proplist.get("device.string", "").upper() != osoite:
                    continue
                nyt = kortti.profile_active.name if kortti.profile_active else ""
                if nyt.startswith("a2dp"):
                    return True
                profiili = next((x for x in kortti.profile_list if x.name.replace("-", "_").startswith("a2dp_sink") and getattr(x, "available", 1)), None)
                if profiili:
                    p.card_profile_set(kortti, profiili)
                    return True
                tulos = False
            return tulos
        return await self._aja(osoite, tee)

    async def sulje(self):
        saikeet, self._saikeet = self._saikeet, {}
        for t in saikeet.values():
            t.saie.submit(t.sulje)
            t.saie.shutdown(wait=False)


def _osoite(s):
    if not s.name.startswith("bluez_"):
        return None
    osa = s.name.split(".", 1)[-1][:17].replace("_", ":").upper()
    return osa if osa.count(":") == 5 else s.proplist.get("device.string", "").upper() or None
