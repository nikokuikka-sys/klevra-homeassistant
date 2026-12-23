"""🧵 THREAD YHDELLÄ NAPILLA (Home 10, Niko 23.12.2026, päätös A): SMLIGHTin U-mallin oma Thread-reititin käyttöön ilman OTBR-sovellusta.

Vaiheet: SLZB-OS:n vakaa päivitys (HA:n smlight-integraation päivitysentiteetti) → radion Thread-ohjelmisto → radion tila «Thread+OTBR running
on device» → border router vastaa. Loput (HA:n otbr-integraatio, ensisijainen verkko, Matter Server) tekee thread.py.

Lähteet (luettu 23.12.2026): smlight.tech/support/manuals/books/slzb-os (Radios and modes, Thread Border Router, API v3, SLZB-OS 3.4.7 and older),
pysmlight (const.ZB_TYPES, models.Info ja Sensors) ja HA:n smlight/update.py.
  · Ohjelmisto alle 3.5.0: tilan vaihtoon ei ole dokumentoitua kutsua. 🔴 Klevra ei käytä laitteen sivun sisäisiä osoitteita (päätös A): käyttäjä
    vaihtaa tilan laitteen omalla sivulla, ja Klevra huomaa sen ja jatkaa.
  · 3.5.0 (vakaa) alkaen: `POST /api/v3/radios/<n>/mode {"mode": "thread_br"}`. Beta (.dev) ohjataan aina käyttäjän tehtäväksi.
  · Texas Instrumentsin radio (CC…) tarvitsee Thread-ohjelmiston 20260304 tai uudemman.
  · Laitteessa ei voi olla yhtä aikaa Zigbee Hub ja oma Thread-reititin: hub sammuisi, joten silloin ei tehdä mitään.
🔴 Suunnitelma näytetään ja vahvistetaan ennen kuin mitään tehdään. Zigbeen tai Z-Waven käyttämään radioon ei kosketa, ja jo käytössä olevaa
   Threadia ei muuteta. Jokainen vaihe tarkistaa ensin, onko se tehty: uusi painallus jatkaa siitä, mihin edellinen jäi.
🔴 Laite tunnistetaan MACista myös uudelleenkäynnistyksen jälkeen: jos IP vaihtui, jatketaan samalla laitteella eikä sillä, joka sai osoitteen.
"""
from __future__ import annotations

import asyncio
import json
import re
import time

from . import slzb

OS_VAHINTAAN = (3, 4, 7)                      # tästä alkaen valmistajan ohje kuvaa laitteen oman Thread-reitittimen
OS_API3 = (3, 5, 0)
TI_VAHINTAAN = 20260304
TYYPPI_HUB = 4
TYYPIT_ZWAVE = (5, 6, 7)
PAIVITYS_AIKA_S = 900
RADIO_AIKA_S = 420
KAYTTAJA_AIKA_S = 1800
REITITIN_AIKA_S = 180
ENTITEETTI_AIKA_S = 60
ODOTUS_S = 5
KOODI = re.compile(r"[a-z0-9_]{1,40}")


class PutkiVirhe(Exception):
    """Syykoodi (`thread_*` tai `slzb_*`), jonka palvelin selittää suomeksi."""


def versio(teksti):
    """«v3.2.6.dev3» → ((3, 2, 6), True). Tuntematon → ((0, 0, 0), False)."""
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)(.*)$", str(teksti or "").strip(), re.I)
    return (tuple(int(x) for x in m.groups()[:3]), "dev" in m.group(4).lower()) if m else ((0, 0, 0), False)


def oma_reititin_tuettu(info):
    """Osaako malli toimia itse Thread-reitittimenä: U-mallit ja SLZB-Ultima. SLZB-U2L:ssä ei ole omaa radiota."""
    malli = str(info.get("model") or "").upper()
    if "U2L" in malli:
        return False
    return malli.endswith("U") or "ULTIMA" in malli


def _mac(info):
    m = re.sub(r"[^0-9a-f]", "", str(info.get("MAC") or "").lower())
    return m if len(m) == 12 else None


def _luku(x):
    m = re.match(r"\d{8}", str(x or ""))
    return int(m.group(0)) if m else 0


def _rivi(info, idx):
    return next((r for r in slzb.radiot_infosta(info) if r["idx"] == idx), None)


def _ti(rivi):
    return str(rivi.get("piiri") or "").upper().startswith("CC")


def radio_kelpaa(rivi):
    """Onko radiossa Thread-ohjelmisto, jolla laitteen oma reititin toimii?"""
    return rivi["rooli"] in ("thread", "otbr") and not (_ti(rivi) and _luku(rivi.get("versio")) < TI_VAHINTAAN)


async def lue(ip):
    try:
        return await slzb.lue_info(ip)
    except slzb.SlzbVirhe as e:
        raise PutkiVirhe(str(e)) from None


async def yhteydessa(ip, idx):
    """Käyttääkö jokin ohjelma radiota verkon yli (Zigbee2MQTT, toinen Home Assistant)? None = laite ei kerro. Oma koe voi vielä näkyä hetken."""
    from . import laitehaku

    kentta = "socket%s_uptime" % ("" if idx == 0 else idx + 1)
    for kerta in range(2):
        t = await laitehaku.slzb_ha_sensors(ip)
        if t is None:
            return None
        if not t.get(kentta):
            return False
        if not kerta:
            await asyncio.sleep(ODOTUS_S)
    return True


def _paivitysentiteetti(hass, mac):
    from homeassistant.helpers import entity_registry

    er = entity_registry.async_get(hass)
    tunnus = ":".join(mac[i:i + 2] for i in range(0, 12, 2)) + "-core_update"
    return er.async_get_entity_id("update", "smlight", tunnus)


def _uusin(hass, entiteetti):
    s = hass.states.get(entiteetti) if entiteetti else None
    return str(s.attributes.get("latest_version") or "") if s is not None else ""


async def _katalogi(hass, info, idx):
    try:
        return slzb.tarjolla(await slzb.lue_katalogi(hass, str(info.get("model") or ""), idx)).get("thread")
    except slzb.SlzbVirhe as e:
        raise PutkiVirhe(str(e)) from None


def _tila_automaattinen(info):
    os_, beta = versio(info.get("sw_version"))
    return os_ >= OS_API3 and not beta


def ohje(info, ip, idx):
    """Käyttäjän tehtävä vaihe laitteen omalla sivulla. `ohje`: «mode» = 3.4.x:n Mode-sivu, «radiot» = 3.5.0:n uusi käyttöliittymä."""
    return {"sivu": "http://%s/mode" % ip, "ohje": "radiot" if versio(info.get("sw_version"))[0] >= OS_API3 else "mode",
            "radio": idx + 1, "piiri": (_rivi(info, idx) or {}).get("piiri")}


async def esteet(hass, info, ip, idx, varattu=None):
    """🔴 Kaikki syyt olla koskematta laitteeseen. Ajetaan suunnitelmassa JA juuri ennen jokaista kirjoitusta: vaiheet kestävät minuutteja, ja sillä
    välin esimerkiksi Zigbee2MQTT voi ottaa radion takaisin (pääkoodari 23.12.2026: radion kirjoitus pyyhkisi sen verkon). Epäselvä = este."""
    from . import thread

    if hass.config_entries.async_entries(thread.DOMAIN_OTBR):
        raise PutkiVirhe("thread_jo_kaytossa")
    rivi = _rivi(info, idx)
    if rivi is None:
        raise PutkiVirhe("slzb_radio_ei_kelpaa")
    if varattu is not None and await varattu(ip, slzb.PORTTI_ALKU + 1000 * idx):
        raise PutkiVirhe("thread_portti_kaytossa")
    rivit = slzb.radiot_infosta(info)
    if any(r["tyyppi"] == TYYPPI_HUB for r in rivit):
        raise PutkiVirhe("thread_slzb_zigbee_hub")
    if any(r["tyyppi"] == 8 for r in rivit if r["idx"] != idx):
        raise PutkiVirhe("thread_slzb_toinen_radio_thread")
    if rivi["tyyppi"] in TYYPIT_ZWAVE or rivi["rooli"] == "tuntematon":
        raise PutkiVirhe("thread_radio_ei_sovellu")
    if rivi["rooli"] != "otbr":
        kaytto = await yhteydessa(ip, idx)
        if kaytto is None:
            raise PutkiVirhe("radio_kaytto_ei_selvilla")
        if kaytto:
            raise PutkiVirhe("thread_radio_yhteydessa")


async def suunnitelma(hass, ip, portti, varattu=None, toinen_kaytossa=None):
    """Mitä tehdään, ennen kuin mitään tehdään. Vain luku. `varattu(ip, portti)` → Zigbeen tai Z-Waven käytössä.
    Palauttaa {tila: valmis|tehtavissa|este, syy?, laitteen_oma, vaiheet, toinen_radio, …}. Ei MACia eikä sarjanumeroa."""
    from . import thread

    idx = (int(portti) - slzb.PORTTI_ALKU) // 1000
    ulos = {"tila": "este", "syy": None, "laitteen_oma": False, "vaiheet": [], "toinen_radio": None, "radio": idx + 1}
    if hass.config_entries.async_entries(thread.DOMAIN_OTBR):
        return {**ulos, "tila": "valmis"}                # 🔴 jo käytössä olevaa Threadia ei muuteta
    try:
        info = await lue(ip)
        rivi = _rivi(info, idx)
        ulos["malli"] = str(info.get("model") or "")[:40]
        ulos["laitteen_oma"] = oma_reititin_tuettu(info)
        await esteet(hass, info, ip, idx, varattu)
        muut = [r for r in slzb.radiot_infosta(info) if r["idx"] != idx]
        vaiheet = []
        os_, beta = versio(info.get("sw_version"))
        if ulos["laitteen_oma"] and rivi["rooli"] != "otbr" and os_ < OS_VAHINTAAN:
            ent = _paivitysentiteetti(hass, _mac(info) or "0" * 12)
            uusi = _uusin(hass, ent)
            if uusi and versio(uusi)[1]:
                raise PutkiVirhe("thread_slzb_beetakanava")      # 🔴 beetaa ei asenneta
            vaiheet.append({"avain": "ohjelmisto", "nyt": str(info.get("sw_version") or "")[:20], "uusi": uusi[:20] or None,
                            "lisaa_integraatio": ent is None})
        if not radio_kelpaa(rivi):
            f = await _katalogi(hass, info, idx)
            if f is None:
                raise PutkiVirhe("slzb_rooli_ei_tarjolla")
            if ulos["laitteen_oma"] and _ti(rivi) and _luku(f["versio"]) < TI_VAHINTAAN:
                raise PutkiVirhe("thread_radio_liian_vanha")
            vaiheet.append({"avain": "radio", "nyt": rivi["rooli"], "uusi": str(f["versio"])[:20]})
        if ulos["laitteen_oma"]:
            if rivi["rooli"] != "otbr":
                vaiheet.append({"avain": "tila", "tapa": "automaattinen" if _tila_automaattinen(info) else "kayttaja", **ohje(info, ip, idx)})
        else:
            vaiheet.append({"avain": "sovellus"})
        vaiheet.append({"avain": "liitos"})
        if not hass.config_entries.async_entries(thread.DOMAIN_MATTER):
            vaiheet.append({"avain": "matter"})
        # Laite käynnistyy uudelleen: sen toisen radion verkko katkeaa hetkeksi. Siitä varoitetaan ennen vahvistusta.
        if muut and any(v["avain"] in ("ohjelmisto", "radio", "tila") for v in vaiheet):
            ulos["toinen_radio"] = (await toinen_kaytossa(ip, muut[0]["portti"]) if toinen_kaytossa else None) or \
                ("zwave" if muut[0]["tyyppi"] in TYYPIT_ZWAVE else "zigbee" if muut[0]["rooli"] == "zigbee" else "muu")
        return {**ulos, "tila": "tehtavissa", "vaiheet": vaiheet}
    except PutkiVirhe as e:
        return {**ulos, "syy": str(e)}


async def _v3(hass, ip, polku, runko):
    """Dokumentoitu API v3 (SLZB-OS 3.5.0 alkaen). → (tila, virhekoodi). JSON-runko kelpaa muutoksen tunnisteeksi ilman X-SLZB-UI-otsaketta."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    try:
        async with async_get_clientsession(hass).post("http://%s/api/v3/%s" % (ip, polku), json=runko, timeout=30, allow_redirects=False) as r:
            try:
                koodi = str(((json.loads(await r.text(encoding="utf-8")) or {}).get("error") or {}).get("code") or "")
            except Exception:  # noqa: BLE001  virheen koodi on lisätieto, tila riittää
                koodi = ""
            return r.status, koodi if KOODI.fullmatch(koodi) else ""
    except Exception as e:  # noqa: BLE001
        raise PutkiVirhe("slzb_ei_vastaa") from e


class Putki:
    """Yksi ajo yhdelle laitteelle. `etsi(mac)` → laitteen nykyinen IP, jos se vaihtui."""

    def __init__(self, hass, ip, portti, etsi=None, varattu=None, toinen_kaytossa=None):
        self.hass, self.ip, self.portti = hass, ip, int(portti)
        self.idx = (self.portti - slzb.PORTTI_ALKU) // 1000
        self.nopeus = None
        self.mac = None
        self.muista = None                             # kutsutaan, kun reititin on liitetty: osoitteen seuranta oppii laitteen
        self._etsi, self._varattu, self._toinen = etsi, varattu, toinen_kaytossa

    async def _info(self):
        """Saman laitteen tiedot, tai None, jos se ei juuri nyt vastaa. Kirjautumisvaatimus on virhe heti."""
        try:
            info = await lue(self.ip)
            if _mac(info) == self.mac:
                return info
        except PutkiVirhe as e:
            if str(e) == "slzb_vaatii_tunnuksen":
                raise
        uusi = await self._etsi(self.mac) if self._etsi else None
        if uusi and uusi != self.ip:
            try:
                info = await lue(uusi)
            except PutkiVirhe:
                return None
            if _mac(info) == self.mac:
                self.ip = uusi
                return info
        return None

    async def _odota(self, a, ehto, aika, syy):
        loppu = time.monotonic() + aika
        while True:
            info = await self._info()
            if info is not None and ehto(info):
                return info
            if time.monotonic() >= loppu:
                raise PutkiVirhe(syy)
            a["paivitetty"] = int(time.time())
            await asyncio.sleep(ODOTUS_S)

    async def _varmista(self):
        """Juuri ennen kirjoitusta: sama laite (MAC) ja kaikki esteet uudelleen."""
        info = await self._info()
        if info is None:
            raise PutkiVirhe("slzb_ei_vastaa")
        await esteet(self.hass, info, self.ip, self.idx, self._varattu)

    async def _ohjelmisto(self, a, info):
        """SLZB-OS:n vakaa versio HA:n oman smlight-integraation päivitysentiteetillä. Integraatio lisätään, jos se puuttuu."""
        hass = self.hass
        ent = _paivitysentiteetti(hass, self.mac)
        if ent is None:
            t = await hass.config_entries.flow.async_init("smlight", context={"source": "user"}, data={"host": self.ip})
            if str(getattr(t.get("type"), "value", t.get("type"))) == "form":
                hass.config_entries.flow.async_abort(t["flow_id"])
                raise PutkiVirhe("slzb_vaatii_tunnuksen" if t.get("step_id") == "auth" else "slzb_ei_vastaa")
        loppu = time.monotonic() + ENTITEETTI_AIKA_S
        while not _uusin(hass, ent := ent or _paivitysentiteetti(hass, self.mac)):
            if time.monotonic() >= loppu:
                raise PutkiVirhe("thread_slzb_paivitys_ei_tarjolla")
            await asyncio.sleep(ODOTUS_S)
        uusi, beta = versio(_uusin(hass, ent))
        if beta:
            raise PutkiVirhe("thread_slzb_beetakanava")
        if uusi < OS_VAHINTAAN:
            raise PutkiVirhe("thread_slzb_paivitys_ei_tarjolla")
        await self._varmista()
        # Ei odoteta kutsun valmistumista: entiteetti odottaa laitteen ilmoitusta ilman aikarajaa. Tulos luetaan laitteelta itseltään.
        await hass.services.async_call("update", "install", {"entity_id": ent}, blocking=False)

        def valmis(i):
            r = _rivi(i, self.idx)                     # heti käynnistyttyään laite ei vielä tunne radioitaan
            return versio(i.get("sw_version"))[0] >= uusi and bool(r) and r["rooli"] != "tuntematon"
        return await self._odota(a, valmis, PAIVITYS_AIKA_S, "thread_slzb_paivitys_ei_valmistunut")

    async def _radio(self, a, info):
        f = await _katalogi(self.hass, info, self.idx)
        if f is None:
            raise PutkiVirhe("slzb_rooli_ei_tarjolla")
        if oma_reititin_tuettu(info) and _ti(_rivi(info, self.idx)) and _luku(f["versio"]) < TI_VAHINTAAN:
            raise PutkiVirhe("thread_radio_liian_vanha")
        await self._varmista()
        try:
            if not await slzb.kirjoita_radio(self.hass, self.ip, info, f, self.idx):
                raise PutkiVirhe("slzb_flash_hylatty")
        except slzb.SlzbVirhe as e:
            raise PutkiVirhe(str(e)) from None
        self.nopeus = f["baud"]

        def valmis(i):
            r = _rivi(i, self.idx)
            return bool(r) and radio_kelpaa(r) and (not _luku(f["versio"]) or _luku(r.get("versio")) == _luku(f["versio"]))
        return await self._odota(a, valmis, RADIO_AIKA_S, "slzb_rooli_ei_vahvistunut")

    def _otbr_paalla(self, info):
        """Radio on Thread-reitittimenä. 🔴 Väärä radio sanotaan heti: siinä voi olla Zigbee- tai Z-Wave-verkko."""
        rivit = slzb.radiot_infosta(info)
        if any(r["tyyppi"] == 8 for r in rivit if r["idx"] != self.idx):
            raise PutkiVirhe("thread_tila_vaaralla_radiolla")
        return any(r["tyyppi"] == 8 for r in rivit if r["idx"] == self.idx)

    async def _tila(self, a, info):
        if _tila_automaattinen(info):
            await self._varmista()
            tila, koodi = await _v3(self.hass, self.ip, "radios/%d/mode" % (self.idx + 1), {"mode": "thread_br"})
            if tila == 200:
                return await self._odota(a, self._otbr_paalla, RADIO_AIKA_S, "thread_tila_vaihtamatta")
            if tila == 401:
                raise PutkiVirhe("slzb_vaatii_tunnuksen")
            if tila == 409:
                raise PutkiVirhe({"firmware_too_old": "thread_radio_liian_vanha", "needs_firmware": "thread_radio_liian_vanha",
                                  "update_running": "thread_slzb_varattu"}.get(koodi, "thread_slzb_tila_ei_vaihdu"))
        # Ei dokumentoitua kutsua tässä versiossa: käyttäjä vaihtaa tilan laitteen sivulla ja Klevra odottaa. Uusi painallus jatkaa tästä.
        a["kayttaja"] = {**ohje(info, self.ip, self.idx), "paattyy": int(time.time()) + KAYTTAJA_AIKA_S}
        try:
            return await self._odota(a, self._otbr_paalla, KAYTTAJA_AIKA_S, "thread_tila_vaihtamatta")
        finally:
            a.pop("kayttaja", None)

    async def aja(self, a, merkitse):
        """Laitteen vaiheet. Palauttaa border routerin osoitteen, tai None, kun malli tarvitsee OTBR-sovelluksen."""
        from . import thread

        info = await lue(self.ip)
        self.mac = _mac(info)
        if self.mac is None:
            raise PutkiVirhe("slzb_ei_tunnistettu")
        s = await suunnitelma(self.hass, self.ip, self.portti, self._varattu, self._toinen)
        if s["syy"]:
            raise PutkiVirhe(s["syy"])
        vaiheet = {v["avain"] for v in s["vaiheet"]}
        if "ohjelmisto" in vaiheet:
            merkitse(a, "laite_ohjelmisto")
            info = await self._ohjelmisto(a, info)
        rivi = _rivi(info, self.idx)
        if rivi is None:
            raise PutkiVirhe("slzb_radio_ei_kelpaa")
        if not radio_kelpaa(rivi):
            merkitse(a, "laite_radio")
            info = await self._radio(a, info)
        if not s["laitteen_oma"]:
            return None
        if not self._otbr_paalla(info):
            merkitse(a, "laite_tila")
            await self._tila(a, info)
        merkitse(a, "laite_reititin")
        loppu = time.monotonic() + REITITIN_AIKA_S
        while True:
            await self._info()                         # osoite voi vaihtua myös tässä uudelleenkäynnistyksessä
            url = await thread.oma_otbr(self.hass, self.ip)
            if url and await thread.otbr_rooli(self.hass, url) in ("leader", "router", "child"):
                return url
            if time.monotonic() >= loppu:
                if url:
                    return url                         # reititin vastaa, mutta verkkoa ei vielä ole: HA:n integraatio tekee sen
                raise PutkiVirhe("thread_oma_otbr_ei_vastaa")
            a["paivitetty"] = int(time.time())
            await asyncio.sleep(ODOTUS_S)
