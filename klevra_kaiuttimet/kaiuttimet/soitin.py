"""Sendspin-soitin: yksi kaiutinta kohden. Music Assistant näkee sen omana soittimenaan ja vie sen Home Assistantiin.

Tunnus on kaiuttimen pysyvä avain, joten uusi nimi ei luo uutta soitinta. Kun Bluetooth-kaiutin katkeaa, soitin irrotetaan
Music Assistantista: silloin Home Assistant näyttää sen «ei saatavilla» eikä soita hiljaisuuteen.
"""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import replace

from aiohttp import web
from aiosendspin.client import SendspinClient
from aiosendspin.client import client as _asiakas
from aiosendspin.client.connection import SendspinConnection
from aiosendspin.models.core import DeviceInfo
from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
from aiosendspin.models.types import AudioCodec, ClientLevelCommand, PlayerCommand, Roles
from aiosendspin.noise.keys import Identity, b64url_decode, b64url_encode, generate_psk, psk_id_for
from aiosendspin.noise.pairing_token import PSKPairingToken, encode_psk_token
from aiosendspin.noise.trust_store import FileClientPairingStore, PairingPsk

from . import VERSIO
from .verkko import tama_laite

_LOKI = logging.getLogger(__name__)

# Music Assistant parittaa samassa Home Assistant -laitteessa olevan soittimen itse: se lukee tunnisteen osoitteesta
# http://172.30.32.1:<portti>/, jonka soitin ilmoittaa tällä roolilla (music_assistant/providers/sendspin/local_pair.py).
VALMISTAJA = "Klevra Home"
PARITUSROOLI = "_ohf_local_pairing@v1"


class _Yhteys(SendspinConnection):
    """aiosendspin 14 ei osaa mainostaa sovelluskohtaista roolia, joten se lisätään tervehdykseen tässä."""

    async def _build_client_hello(self):
        viesti = await super()._build_client_hello()
        portti = getattr(self._client, "paritusportti", None)
        if portti:
            p = viesti.payload
            viesti.payload = replace(p, supported_roles=[*p.supported_roles, PARITUSROOLI],
                                     application_objects={f"{PARITUSROOLI}_support": {"port": portti}})
        return viesti


_asiakas.SendspinConnection = _Yhteys


def uusi_tunniste():
    return Identity.generate().private_b64u, b64url_encode(generate_psk())


def soitintunnus(identiteetti):
    return Identity.from_private_bytes(b64url_decode(identiteetti)).peer_id


class Soitin:
    """`tieto` = KaiutinTieto. `komento(laji, arvo)` tuo Music Assistantin voimakkuuden, mykistyksen, viiveen ja nimen."""

    def __init__(self, tieto, osoite, kansio, toistin_tehdas, komento, paritus_isanta, sallitut):
        self.tieto, self.osoite, self.kansio = tieto, osoite, kansio
        self.komento, self.paritus_isanta, self.sallitut = komento, paritus_isanta, sallitut
        self._tehdas = toistin_tehdas
        self.toistin = None
        self.asiakas = None
        self.tunnus = soitintunnus(tieto.identiteetti)
        # Näkyy Home Assistantin laiterekisterissä mallina: integraatio tunnistaa siitä, mikä media_player on tämä kaiutin.
        self.malli = f"{tieto.malli or 'Bluetooth-kaiutin'} ({tieto.tunnus})"
        self.yhdistetty = False
        self.soi = False
        self.selite = "Odottaa kaiutinta."
        self._tehtava = None
        self._nielu = None

    # ── Käynnistys ja pysäytys ──

    async def kaynnista(self, nielu):
        self._nielu = nielu
        if self.toistin:
            self.toistin.nielu = nielu
        if self._tehtava is None or self._tehtava.done():
            self._tehtava = asyncio.get_running_loop().create_task(self._pida())

    async def pysayta(self):
        t, self._tehtava = self._tehtava, None
        if t:
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
        self.yhdistetty = self.soi = False
        self.selite = "Odottaa kaiutinta."

    async def _pida(self):
        viive = 1.0
        while True:
            alku = asyncio.get_running_loop().time()
            try:
                await self._kerran()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 — Music Assistant voi olla vasta käynnistymässä
                selite = "Music Assistantiin ei saada yhteyttä. Tarkista, että se on asennettu ja käynnissä."
                _LOKI.log(logging.DEBUG if self.selite == selite else logging.INFO, "Music Assistant ei vastaa (%s): %s",
                          self.tieto.tunnus, type(e).__name__)
                self.selite = selite
            self.yhdistetty = self.soi = False
            if asyncio.get_running_loop().time() - alku > 60:
                viive = 1.0
            await asyncio.sleep(viive * random.uniform(0.8, 1.2))
            viive = min(viive * 2, 60)

    async def _kerran(self):
        varasto = await FileClientPairingStore.open(self.kansio / f"sendspin_{self.tieto.tunnus}.json")
        psk = b64url_decode(self.tieto.paritusavain)
        if (await varasto.pairing_psk()) != (uusi := PairingPsk(psk_id_for(psk), psk)):
            await varasto.set_pairing_psk(uusi)          # vain kerran: muuten muistikortille kirjoitettaisiin joka yrityksellä
        muodot = [SupportedAudioFormat(codec=AudioCodec.PCM, channels=2, sample_rate=t, bit_depth=16) for t in (48000, 44100)]
        a = SendspinClient(
            Identity.from_private_bytes(b64url_decode(self.tieto.identiteetti)), self.tieto.nimi, [Roles.PLAYER],
            pairing_store=varasto,
            device_info=DeviceInfo(product_name=self.malli, manufacturer=VALMISTAJA, software_version=VERSIO),
            player_support=ClientHelloPlayerSupport(supported_formats=muodot, buffer_capacity=2_000_000),
            output_delay_ms=self.tieto.viive_ms, required_lead_time_ms=700, min_buffer_ms=700,
            initial_volume=self.tieto.voimakkuus, initial_muted=self.tieto.mykistetty,
            state_supported_commands=[PlayerCommand.VOLUME, PlayerCommand.MUTE, PlayerCommand.SET_OUTPUT_DELAY],
            client_supported_commands=[ClientLevelCommand.SET_NAME],
        )
        self.asiakas = a
        poikki = asyncio.Event()
        self.toistin = self._tehdas(a.now_us, a.compute_play_time)
        self.toistin.nielu = self._nielu
        a.add_disconnect_listener(poikki.set)
        a.add_stream_start_listener(self._alkoi)
        a.add_stream_clear_listener(lambda m: self._koskee(m.payload.roles) and self.toistin.tyhjenna(m.payload.from_timestamp))
        a.add_stream_end_listener(self._paattyi)
        a.add_audio_chunk_listener(lambda aika, data, _muoto, _ennakko: self.toistin.lisaa(aika, data))
        a.add_server_command_listener(self._komento)
        a.add_output_delay_listener(self._viive_muuttui)
        a.add_client_name_listener(lambda nimi: self.komento("nimi", nimi))
        paritus = None
        try:
            if not await varasto.list_records():
                paritus = await self._paritustunniste(a)
            await a.connect(self.osoite)
            self.yhdistetty, self.selite = True, "Music Assistant löytyi."
            while not poikki.is_set():
                if paritus and await varasto.list_records():
                    await paritus.cleanup()
                    paritus = None
                try:
                    await asyncio.wait_for(poikki.wait(), 2)
                except TimeoutError:
                    pass
        finally:
            self.yhdistetty = self.soi = False
            self.toistin.sulje()
            self.asiakas = None
            if paritus:
                await paritus.cleanup()
            await asyncio.shield(_hiljaa(a.disconnect()))

    async def _paritustunniste(self, a):
        """Tunniste on luettavissa vain, kunnes paritus on tehty, ja vain tältä laitteelta."""
        tunniste = encode_psk_token(PSKPairingToken(a.identity.peer_id, b64url_decode(self.tieto.paritusavain)))

        async def anna(pyynto):
            if pyynto.remote not in self.sallitut and not tama_laite(pyynto.remote):
                raise web.HTTPForbidden
            return web.Response(text=tunniste)

        sovellus = web.Application()
        sovellus.router.add_get("/", anna)
        ajaja = web.AppRunner(sovellus, access_log=None)
        await ajaja.setup()
        paikka = web.TCPSite(ajaja, self.paritus_isanta, 0)
        await paikka.start()
        a.paritusportti = ajaja.addresses[0][1]
        return ajaja

    # ── Music Assistantilta ──

    @staticmethod
    def _koskee(roolit):
        return roolit is None or any(r.split("@")[0] == "player" for r in roolit)

    def _alkoi(self, viesti):
        p = viesti.payload.player
        if p is not None:
            self.soi = True
            self.toistin.aloita(p.sample_rate, p.channels)

    def _paattyi(self, roolit):
        if self._koskee(roolit):
            self.soi = False
            self.toistin.lopeta()

    def _viive_muuttui(self, ms):
        """Music Assistantin tai lisäosan sivun muutos: kirjasto on jo siirtänyt soittoajat."""
        if self.toistin:
            self.toistin.kohdista()
        self.komento("viive_ms", round(ms))

    def _komento(self, runko):
        p = runko.player
        if p is None:
            return
        if p.command is PlayerCommand.VOLUME and p.volume is not None:
            self.komento("voimakkuus", p.volume)
        elif p.command is PlayerCommand.MUTE and p.mute is not None:
            self.komento("mykistetty", p.mute)

    # ── Music Assistantille ──

    async def ilmoita(self):
        if self.yhdistetty and self.asiakas:
            await _hiljaa(self.asiakas.send_player_state(available=True, volume=self.tieto.voimakkuus, muted=self.tieto.mykistetty))

    async def nimea(self):
        if self.asiakas:
            await _hiljaa(self.asiakas.set_client_name(self.tieto.nimi))

    async def viive(self):
        if self.asiakas:
            self.asiakas.set_output_delay_ms(self.tieto.viive_ms)
            await self.ilmoita()        # kirjasto ei lähetä viivettä itse


async def _hiljaa(kutsu):
    try:
        await kutsu
    except Exception as e:  # noqa: BLE001 — yhteys saattoi katketa juuri nyt; uudelleenyhteys kertoo tilan
        _LOKI.debug("Sendspin: %s", e)
