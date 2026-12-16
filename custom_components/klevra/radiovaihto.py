"""🔁 ZIGBEE-RADION VAIHTO (1.53.0, HALLINTA_VERSIO 31). [Niko 16.12.2026: «vaihdan tänään tämän kyseisen laitteen
(SMLIGHT SLZB-MRW10U) ja toivoisin sen automaattisen tunnistamisen kun se liitetään verkkoon jotta se osaa korvata
vanhan zigbee verkkoon asennetun laitteen»]

Ajetaan Home Assistantin OMA radion siirto (ZHA → Configure → «Migrate to a new adapter») sovelluksesta:

  1. ZHA ottaa käynnissä olevasta verkosta tuoreen varmuuskopion (verkkoavain, PAN ID, kanava, laskurit, laitteet)
     ja pysäyttää itsensä.
  2. Uusi radio valitaan: `socket://<uusi SLZB>:<portti>`. Tyypin (ZNP/EZSP) ZHA tunnistaa itse kysymällä radiolta.
  3. Suositeltu siirto: uusin varmuuskopio palautetaan uudelle radiolle, ja VANHA RADIO NOLLATAAN, jotta kaksi
     koordinaattoria ei kilpaile samasta verkosta.
  4. EFR32-radiolle (EZSP) koordinaattorin IEEE-osoite kirjoitetaan kerran. Ilman sitä laitteet eivät seuraa uutta
     radiota, joten se hyväksytään (sama kuin HA:n oletus «Overwrite IEEE» = päällä).
  5. ZHA käynnistyy uudella radiolla. Laitteet seuraavat ilman uudelleenparitusta (paristolaitteet heräävät omaan
     tahtiinsa, joskus vasta painalluksella).

🔴 VANHA RADIO PITÄÄ OLLA VERKOSSA SIIRRON AJAN. Varmuuskopio otetaan siitä, ja se nollataan lopuksi. Jos vanha ei
   vastaa nollaukseen, siirto jatkuu (HA:n «skip reset»), ja tulos kertoo `vanha_nollaamatta`, jolloin vanha laite
   irrotetaan verkosta ennen kuin se käynnistyy uudelleen.
🔴 VAIN TOINEN LAITE. Saman SLZB:n toiselle radiolle ei siirretä: nollaus osuisi samaan laitteeseen.
🔴 Ajetaan taustalla, koska siirto kestää 1–3 minuuttia; eteneminen `tila()`:ssa.
"""
from __future__ import annotations

import asyncio
import time

DOMAIN_ZHA = "zha"
VAIHEITA_ENINTAAN = 40           # lomakkeet ja valikot (edistymisaskeleita ei lasketa)
AIKA_S = 600                     # koko siirron katto
ODOTUS_S = 1.0


class RadioVirhe(Exception):
    """Syykoodi käyttäjälle (palvelin muuntaa sanoiksi)."""


_tila: dict = {"vaihe": "ei_aloitettu"}
_tehtava: asyncio.Task | None = None


def _arvo(x):
    return getattr(x, "value", x)


def host_polusta(polku: str | None) -> str | None:
    """socket://192.168.1.20:6638 → 192.168.1.20."""
    p = str(polku or "")
    if not p.startswith("socket://"):
        return None
    loppu = p[len("socket://"):]
    return loppu.rsplit(":", 1)[0] if ":" in loppu else loppu


# 🔌 1.54.0: USB-tikun nimi, josta Zigbee-radion tunnistaa (SMLIGHT SLZB-07/-07Mg24, Sonoff, HA Connect ZBT, CP210x ym.).
USB_SANAT = ("slzb", "zigbee", "sonoff", "skyconnect", "zbt", "efr32", "cc2652", "cc2531", "conbee", "ember", "cp210", "smlight")
USB_EI = ("z-wave", "zwave", "zooz", "aeotec z-stick")


def zigbee_usb(portit: dict, zwave: set) -> dict:
    """Todennäköiset Zigbee-tikut HA:n sarjaporteista (by-id-polku → kuvaus). Z-Wave-tikut ja Z-Waven käyttämät
    portit jätetään pois, koska koe avaisi niiden sarjaportin."""
    ulos = {}
    for polku, kuvaus in portit.items():
        s = (str(polku) + " " + str(kuvaus)).lower()
        if not str(polku).startswith("/dev/") or polku in zwave or any(x in s for x in USB_EI):
            continue
        if any(x in s for x in USB_SANAT):
            ulos[str(polku)] = str(kuvaus or "")
    return ulos


def tila() -> dict:
    return dict(_tila)


def ehdotus(radiot: list[dict], zha_polut: list[str]) -> dict | None:
    """Kartoituksen tuloksesta vaihtoehdotus: ZHA käyttää radiota, ja TOISELLA laitteella on täsmälleen yksi
    vapaa Zigbee-radio (esim. juuri verkkoon kytketty SLZB-MRW10U). Muuten None: käyttäjä valitsee."""
    if not zha_polut:
        return None
    vanhat = {host_polusta(p) for p in zha_polut}
    uudet = [r for r in radiot if r.get("tila") == "zigbee" and r.get("host") not in vanhat]
    return uudet[0] if len(uudet) == 1 else None


async def _aja(hass, polku: str, kuvaus: str, nopeus: int) -> dict:
    merkinnat = [e for e in hass.config_entries.async_entries(DOMAIN_ZHA) if getattr(e, "source", "") != "ignore"]
    if len(merkinnat) != 1:
        raise RadioVirhe("zha_ei_verkkoa")
    e = merkinnat[0]
    hallinta = hass.config_entries.options
    tulos = await hallinta.async_init(e.entry_id)
    vaiheet: list[str] = []
    vanha_nollaamatta = False
    alku = time.monotonic()
    lomakkeita = 0
    while True:
        if time.monotonic() - alku > AIKA_S:
            raise RadioVirhe("radio_vaihto_aikaraja")
        laji = str(_arvo(tulos.get("type")))
        vaihe = tulos.get("step_id")
        if not vaiheet or vaiheet[-1] != (vaihe or laji):
            vaiheet.append(vaihe or laji)
            _tila.update(vaihe=vaihe or laji, vaiheet=list(vaiheet))
        if laji == "abort":
            syy = str(tulos.get("reason") or "keskeytyi")
            if syy == "reconfigure_successful":
                return {"vaiheet": vaiheet, "vanha_nollaamatta": vanha_nollaamatta}
            raise RadioVirhe("zha_" + syy[:40])
        if laji == "create_entry":
            return {"vaiheet": vaiheet, "vanha_nollaamatta": vanha_nollaamatta}
        fid = tulos["flow_id"]
        if laji in ("progress", "show_progress"):
            await asyncio.sleep(ODOTUS_S)
            tulos = await hallinta.async_configure(fid)
            continue
        if laji in ("progress_done", "show_progress_done"):
            tulos = await hallinta.async_configure(fid)
            continue
        lomakkeita += 1
        if lomakkeita > VAIHEITA_ENINTAAN:
            hallinta.async_abort(fid)
            raise RadioVirhe("zha_tuntematon_vaihe")
        if laji == "menu":
            valinnat = list(tulos.get("menu_options") or [])
            valinta = None
            if vaihe == "plug_in_old_radio" and "skip_reset_old_radio" in valinnat:
                # Vanha ei vastannut nollaukseen: jatketaan, ja käyttäjälle kerrotaan, että vanha irrotetaan.
                vanha_nollaamatta = True
                valinta = "skip_reset_old_radio"
            else:
                for toive in ("intent_migrate", "migration_strategy_recommended"):
                    if toive in valinnat:
                        valinta = toive
                        break
            if valinta is None:
                hallinta.async_abort(fid)
                raise RadioVirhe("zha_tuntematon_vaihe")
            tulos = await hallinta.async_configure(fid, {"next_step_id": valinta})
            continue
        if laji == "form":
            if tulos.get("errors"):
                hallinta.async_abort(fid)
                raise RadioVirhe("radio_ei_vastaa" if vaihe == "manual_port_config" else "zha_virhe")
            if vaihe == "init":
                tulos = await hallinta.async_configure(fid, {})
            elif vaihe == "choose_serial_port":
                tulos = await hallinta.async_configure(fid, {"path": polku})
            elif vaihe == "manual_pick_radio_type":
                tulos = await hallinta.async_configure(fid, {"radio_type": kuvaus})
            elif vaihe == "manual_port_config":
                tulos = await hallinta.async_configure(fid, {"path": polku, "baudrate": nopeus, "flow_control": "none"})
            elif vaihe == "verify_radio":
                tulos = await hallinta.async_configure(fid, {})
            elif vaihe == "confirm_ezsp_ieee_overwrite":
                tulos = await hallinta.async_configure(fid, {"overwrite_coordinator_ieee": True})
            elif vaihe == "plug_in_new_radio":
                hallinta.async_abort(fid)
                raise RadioVirhe("radio_uusi_ei_vastaa")
            else:
                hallinta.async_abort(fid)
                raise RadioVirhe("zha_tuntematon_vaihe")
            continue
        hallinta.async_abort(fid)
        raise RadioVirhe("zha_tuntematon_vaihe")


async def aloita(hass, polku: str, kuvaus: str, nopeus: int, zha_polut: list[str]) -> dict:
    """Tarkistaa ja käynnistää siirron taustalle. Palauttaa heti; eteneminen `tila()`:ssa."""
    global _tehtava
    if _tehtava is not None and not _tehtava.done():
        raise RadioVirhe("radio_vaihto_kaynnissa")
    if not zha_polut:
        raise RadioVirhe("zha_ei_verkkoa")
    if polku in zha_polut:
        return {"tila": "valmiina", "polku": polku}
    uusi_host = host_polusta(polku)   # USB-tikulla None: eri laite kuin verkkoradio aina
    if uusi_host is not None and uusi_host in {host_polusta(p) for p in zha_polut}:
        raise RadioVirhe("radio_sama_laite")
    _tila.clear()
    _tila.update(vaihe="aloitettu", polku=polku, vanha=zha_polut[0], alkoi=int(time.time()))

    async def _taustalla():
        try:
            tulos = await _aja(hass, polku, kuvaus, nopeus)
            _tila.update(vaihe="valmis", valmis=True, **tulos)
        except RadioVirhe as e:
            _tila.update(vaihe="virhe", virhe=str(e))
        except Exception:  # noqa: BLE001  HA:n sisäinen virhe: syykoodi, ei pinoa sovellukseen
            _tila.update(vaihe="virhe", virhe="zha_virhe")

    _tehtava = hass.async_create_task(_taustalla())
    return {"tila": "aloitettu", "polku": polku, "vanha": zha_polut[0]}
