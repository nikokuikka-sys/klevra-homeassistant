"""🔌 PORTTI 8123 RINNALLE (Niko 21.12.2026 klo 16.41: «Saisiko rinnalle toisen portin»).

Home Assistant OS vastaa nykyään vain portissa 80, mutta kolmannen osapuolen laitteet (Shelly Wall Display) ja sovellukset
osaavat vain 8123:n. Tämä moduuli kuuntelee 8123:a ja välittää liikenteen Coren OIKEAAN porttiin (`hass.http.server_port`, ei kovakoodattu).

🔴 EI RAAKA TCP-VÄLITYS. Coren silmissä kaikki yhteydet tulisivat 127.0.0.1:stä: kirjautumisten IP-esto (5 yritystä) lukitsisi koko kodin
   yhden vieraan yrityksellä. Siksi jokaisen pyynnön otsakkeet kirjoitetaan uusiksi: asiakkaan oma X-Forwarded-For/Forwarded/X-Real-IP
   POISTETAAN ja tilalle asetetaan todellinen asiakas-IP (ei liitetä, jolloin asiakas ei voi väärentää osoitettaan).
   Core uskoo otsakkeen vain, jos 127.0.0.1 on `trusted_proxies`issa ja `use_x_forwarded_for` on päällä (`http_tallennus.riittaa_silmukka`).
   Ilman sitä välitystä EI käynnistetä (tila `tarvitsee_valipalvelimen`).
🔴 EI UUSIA PALVELUITA: sama Core, sama kirjautuminen (Core tarkistaa sen itse); proksi ei lue, tallenna eikä lokita sisältöä.
   Vain http (ei SSL: jos Core käyttää SSL:ää, ei käynnistetä). Ei kuunnella, jos 8123 on varattu tai Core jo kuuntelee 8123:ssa.
Vastaussuunta välitetään sellaisenaan (WebSocket, SSE ja pitkät lataukset toimivat); pyyntösuunta jäsennetään otsakkeiden verran
(Content-Length ja chunked etenevät sellaisinaan; Upgrade-pyynnön jälkeen kaikki sellaisenaan).
"""
from __future__ import annotations

import asyncio
import logging

_LOGGER = logging.getLogger(__name__)

PORTTI = 8123
OTSAKKEET_ENINTAAN = 65536
PALA = 65536
YHTEYKSIA_ENINTAAN = 256
#: Otsakkeet, jotka välittäjä omistaa: asiakkaan antamia ei uskota eikä välitetä.
OMAT = frozenset({"x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-forwarded-port", "forwarded", "x-real-ip"})


def paata(*, ha_portti, ssl: bool, luotettu: bool | None, vapaa: bool | None = None) -> str:
    """Käynnistetäänkö välitys? Palauttaa tilan: kaynnissa (sallittu) | ei_tarvita | ei_ssl | tarvitsee_valipalvelimen | varattu | ei_tietoa."""
    if not isinstance(ha_portti, int) or isinstance(ha_portti, bool):
        return "ei_tietoa"
    if ha_portti == PORTTI:
        return "ei_tarvita"
    if ssl:
        return "ei_ssl"
    if luotettu is not True:
        return "tarvitsee_valipalvelimen"
    if vapaa is False:
        return "varattu"
    return "kaynnissa"


class Virheellinen(Exception):
    """Pyyntö ei kelpaa välitettäväksi (smuggling-yritys tai rikkinäinen otsake): yhteys suljetaan."""


def kirjoita_otsakkeet(paa: bytes, asiakas_ip: str) -> tuple[bytes, dict]:
    """Pyynnön alkurivi + otsakkeet → (uudet otsakkeet tavuina, tiedot: upgrade, chunked, pituus).
    Poistaa välittäjän omat otsakkeet ja asettaa X-Forwarded-For/Proto/Host. Hylkää epäselvät kehykset (CL+TE, tuplat, ei-numeerinen CL)."""
    rivit = paa.split(b"\r\n")
    if rivit and rivit[-1] == b"":
        rivit = rivit[:-1]
    while rivit and rivit[-1] == b"":
        rivit.pop()
    if not rivit or len(rivit[0].split(b" ")) < 3:
        raise Virheellinen("alkurivi")
    ulos = [rivit[0]]
    pituudet, te, host, ylos, yhteys = [], [], None, False, ""
    for r in rivit[1:]:
        if b":" not in r or r[:1] in (b" ", b"\t"):
            raise Virheellinen("otsake")
        nimi, arvo = r.split(b":", 1)
        n = nimi.strip().lower().decode("latin-1")
        a = arvo.strip().decode("latin-1")
        if nimi != nimi.strip() or not n:
            raise Virheellinen("otsakkeen nimi")
        if n in OMAT:
            continue
        if n == "content-length":
            pituudet.append(a)
        elif n == "transfer-encoding":
            te.append(a.lower())
        elif n == "host":
            host = a
        elif n == "upgrade":
            ylos = True
        elif n == "connection":
            yhteys += "," + a.lower()
        ulos.append(nimi.strip() + b": " + arvo.strip())
    if len(pituudet) > 1 or (te and pituudet) or len(te) > 1:
        raise Virheellinen("kehys")
    pituus = None
    if pituudet:
        if not pituudet[0].isdigit():
            raise Virheellinen("content-length")
        pituus = int(pituudet[0])
    chunked = False
    if te:
        if te[0] != "chunked":
            raise Virheellinen("transfer-encoding")
        chunked = True
    ulos.append(b"X-Forwarded-For: " + asiakas_ip.encode("latin-1", "replace"))
    ulos.append(b"X-Forwarded-Proto: http")
    if host:
        ulos.append(b"X-Forwarded-Host: " + host.encode("latin-1", "replace"))
    upgrade = ylos and "upgrade" in yhteys
    return b"\r\n".join(ulos) + b"\r\n\r\n", {"upgrade": upgrade, "chunked": chunked, "pituus": pituus}


async def _siirra(lukija, kirjoittaja, n: int) -> None:
    while n > 0:
        pala = await lukija.read(min(n, PALA))
        if not pala:
            raise asyncio.IncompleteReadError(b"", n)
        kirjoittaja.write(pala)
        await kirjoittaja.drain()
        n -= len(pala)


async def _siirra_chunked(lukija, kirjoittaja) -> None:
    while True:
        rivi = await lukija.readuntil(b"\r\n")
        try:
            koko = int(rivi.split(b";", 1)[0].strip(), 16)
        except ValueError as e:
            raise Virheellinen("chunk") from e
        if koko < 0:
            raise Virheellinen("chunk")
        kirjoittaja.write(rivi)
        if koko == 0:
            while True:   # trailerit tyhjään riviin asti
                t = await lukija.readuntil(b"\r\n")
                kirjoittaja.write(t)
                if t == b"\r\n":
                    await kirjoittaja.drain()
                    return
        await kirjoittaja.drain()
        await _siirra(lukija, kirjoittaja, koko + 2)


async def _raaka(lukija, kirjoittaja) -> None:
    while True:
        pala = await lukija.read(PALA)
        if not pala:
            return
        kirjoittaja.write(pala)
        await kirjoittaja.drain()


async def _pyynnot(asiakas_l, ylos_k, asiakas_ip: str) -> None:
    """Asiakas → Core: jokaisen pyynnön otsakkeet kirjoitetaan uusiksi, runko etenee sellaisenaan."""
    while True:
        try:
            paa = await asiakas_l.readuntil(b"\r\n\r\n")
        except asyncio.IncompleteReadError:
            return
        except asyncio.LimitOverrunError:
            return
        if len(paa) > OTSAKKEET_ENINTAAN:
            return
        try:
            uusi, t = kirjoita_otsakkeet(paa, asiakas_ip)
        except Virheellinen:
            return
        ylos_k.write(uusi)
        await ylos_k.drain()
        if t["upgrade"]:
            await _raaka(asiakas_l, ylos_k)
            return
        if t["chunked"]:
            await _siirra_chunked(asiakas_l, ylos_k)
        elif t["pituus"]:
            await _siirra(asiakas_l, ylos_k, t["pituus"])


class Portti8123:
    """Kuuntelee 8123:a ja välittää Coren oikeaan porttiin. `tila` kertoo, miksi ei käynnissä."""

    def __init__(self, ha_portti: int, *, kuuntele_portti: int = PORTTI, osoite: str = "0.0.0.0"):
        self.ha_portti = ha_portti
        self.portti = kuuntele_portti
        self.osoite = osoite
        self.tila = "pysaytetty"
        self._palvelin = None
        self._yhteydet: set = set()

    async def kaynnista(self) -> str:
        try:
            self._palvelin = await asyncio.start_server(self._asiakas, self.osoite, self.portti, limit=OTSAKKEET_ENINTAAN)
        except OSError:
            self.tila = "varattu"
            return self.tila
        self.tila = "kaynnissa"
        return self.tila

    async def pysayta(self) -> None:
        if self._palvelin is not None:
            self._palvelin.close()
            for t in list(self._yhteydet):
                t.cancel()
            await self._palvelin.wait_closed()
            self._palvelin = None
        self.tila = "pysaytetty"

    @property
    def yhteyksia(self) -> int:
        return len(self._yhteydet)

    async def _asiakas(self, lukija, kirjoittaja) -> None:
        tehtava = asyncio.current_task()
        if len(self._yhteydet) >= YHTEYKSIA_ENINTAAN:
            kirjoittaja.close()
            return
        self._yhteydet.add(tehtava)
        ylos_k = None
        try:
            peer = kirjoittaja.get_extra_info("peername")
            ip = str(peer[0]) if peer else "0.0.0.0"
            ylos_l, ylos_k = await asyncio.open_connection("127.0.0.1", self.ha_portti)
            pyynnot = asyncio.ensure_future(_pyynnot(lukija, ylos_k, ip))
            vastaus = asyncio.ensure_future(_raaka(ylos_l, kirjoittaja))
            await asyncio.wait({pyynnot, vastaus}, return_when=asyncio.FIRST_COMPLETED)
            for t in (pyynnot, vastaus):
                t.cancel()
        except (OSError, asyncio.CancelledError, asyncio.IncompleteReadError):
            pass
        except Exception as e:  # noqa: BLE001  yksi yhteys ei kaada muuta
            _LOGGER.debug("Klevra portti 8123: yhteys päättyi: %s", type(e).__name__)
        finally:
            self._yhteydet.discard(tehtava)
            for k in (kirjoittaja, ylos_k):
                if k is not None:
                    try:
                        k.close()
                    except Exception:  # noqa: BLE001
                        pass


AVAIN = "klevra_portti8123"


def _ha_portti(hass):
    http = getattr(hass, "http", None)
    portti = getattr(http, "server_port", None)
    return portti if isinstance(portti, int) and not isinstance(portti, bool) else None


def _ssl(hass) -> bool:
    return bool(getattr(getattr(hass, "http", None), "ssl_certificate", None))


async def selvita(hass) -> dict:
    """Nykytila ilman sivuvaikutuksia: {tila, portti, ha_portti, luotettu, yhteyksia}."""
    from . import http_tallennus

    try:
        luotettu = await http_tallennus.silmukka_kunnossa(hass)
    except Exception:  # noqa: BLE001  tila ei saa kaatua
        luotettu = None
    valipalvelin = hass.data.get(AVAIN)
    ha_portti = _ha_portti(hass)
    if valipalvelin is not None:
        tila = "kaynnissa"
    else:
        tila = paata(ha_portti=ha_portti, ssl=_ssl(hass), luotettu=luotettu)
        if tila == "kaynnissa":
            tila = hass.data.get(AVAIN + "_tila") or "pysahtynyt"
    return {"tila": tila, "portti": PORTTI, "ha_portti": ha_portti, "luotettu": luotettu,
            "yhteyksia": valipalvelin.yhteyksia if valipalvelin is not None else 0}


async def este(hass) -> str | None:
    """Miksi välitystä ei voisi käynnistää, vaikka 127.0.0.1 olisi luotettu? None = ei estettä. Portti kokeillaan avaamalla ja sulkemalla se."""
    if hass.data.get(AVAIN) is not None:
        return None
    ha_portti, ssl = _ha_portti(hass), _ssl(hass)
    tila = paata(ha_portti=ha_portti, ssl=ssl, luotettu=True)
    if tila == "kaynnissa":
        koe = Portti8123(ha_portti)
        vapaa = await koe.kaynnista() == "kaynnissa"
        await koe.pysayta()
        tila = paata(ha_portti=ha_portti, ssl=ssl, luotettu=True, vapaa=vapaa)
    return None if tila == "kaynnissa" else tila


async def kaynnista(hass) -> str:
    """Käynnistää välityksen, jos päätös on kaynnissa ja portti on vapaa. Palauttaa tilan."""
    if hass.data.get(AVAIN) is not None:
        return "kaynnissa"
    tiedot = await selvita(hass)
    if tiedot["tila"] != "pysahtynyt":
        return tiedot["tila"]
    valipalvelin = Portti8123(tiedot["ha_portti"])
    tulos = await valipalvelin.kaynnista()
    hass.data[AVAIN + "_tila"] = None if tulos == "kaynnissa" else tulos
    if tulos == "kaynnissa":
        hass.data[AVAIN] = valipalvelin
    return tulos


async def pysayta(hass) -> None:
    valipalvelin = hass.data.pop(AVAIN, None)
    if valipalvelin is not None:
        await valipalvelin.pysayta()
