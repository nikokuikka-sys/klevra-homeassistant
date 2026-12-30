"""🩺 Shelly-laitediagnoosi (HALLINTA N, Home 1 antaa numeron; Home 1 20.12.2026: Nikon Wall Display katkoo verkkoyhteyttä, RSSI:tä ei ollut missään).

Puhdas moduuli (ei Home Assistant -tuontia): Gen2+ RPC:n `Shelly.GetStatus`, `Shelly.GetConfig` ja `Shelly.GetDeviceInfo` -vastaukset → luokitellut löydökset.
VAIN LUKU. 🔴 Ei MAC-, IP- eikä SSID-tietoa tulokseen eikä lokiin: BSSID on MAC-osoite, joten siitä pidetään muistissa vain katkaistu tiiviste, jolla
nähdään «tukiasema vaihtui» (totuusarvo); itse osoitetta ei säilytetä eikä palauteta. Signaalin rajat: alle −67 dBm huomio, alle −70 heikko (Home 1 24.12.2026);
muut porrastukset ja kynnykset ovat arvauksia (⚠️ TARKISTETTAVAT)."""
from __future__ import annotations

import hashlib

RAJA_HUOMIO_DBM = -67         # Home 1 24.12.2026: alle tämän huomio; samat rajat kaikkialla
RAJA_SIGNAALI_DBM = -70       # alle tämän heikko
RAJA_ASKETTAIN_S = 600        # ⚠️ arvaus: alle 10 min käynnissä = käynnistyi äsken
MAKS_LAITTEITA = 10

# tasot
OK, HUOM, VIKA, INFO = "ok", "huom", "vika", "info"

# löydöskoodit (palvelin kääntää suomeksi ja linkittää UKK-riviin)
SIGNAALI_OK = "signaali_ok"
SIGNAALI_HEIKKO = "signaali_heikko"
SIGNAALI_TUNTEMATON = "signaali_tuntematon"
WIFI_EI_YHTEYTTA = "wifi_ei_yhteytta"
PILVI_EI_YHTEYTTA = "pilvi_ei_yhteytta"
PILVI_POIS = "pilvi_pois"
PAIVITYS_SAATAVILLA = "paivitys_saatavilla"
KAYNNISTYI_ASKETTAIN = "kaynnistyi_askettain"
UUDELLEENKAYNNISTYS_TARVITAAN = "uudelleenkaynnistys_tarvitaan"
TUKIASEMA_VAIHTUI = "tukiasema_vaihtui"

EI_TUETTU = "ei_tuettu"
EI_VASTAA = "ei_vastaa"
SYY_EI_SELVINNYT = "syy_ei_selvinnyt"
# Miksi laite ei vastannut: eri syy vaatii eri korjauksen (koti B, 25.12.2026).
SYY_YHTEYS_POIKKI = "yhteys_poikki"          # Home Assistantilla ei ole yhteyttä laitteeseen
SYY_VASTAUS_HIDAS = "vastaus_hidas"          # yhteys on auki, mutta tila ei tullut 10 sekunnissa
SYY_ASETUKSET_HIDAS = "asetukset_hidas"      # tila ja signaali saatiin, asetuksia ei


def bssid_tiiviste(bssid) -> str | None:
    """BSSID → lyhyt tiiviste vertailua varten (ei palauteta, ei lokiteta). Tyhjä/virheellinen → None."""
    t = "".join(c for c in str(bssid or "").lower() if c in "0123456789abcdef")
    if len(t) != 12:
        return None
    return hashlib.sha256(("klevra-bssid:" + t).encode()).hexdigest()[:16]


def _luku(x):
    """Kokonaisluku tai None (totuusarvo ei ole luku)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    return int(x)


def luokittele(tila, konf, edellinen_tiiviste=None):
    """(GetStatus, GetConfig, edellinen BSSID-tiiviste) → (löydökset, mitattu, uusi_tiiviste).

    löydökset: [{koodi, taso, arvo?}] – arvo vain luku (dBm, sekuntia) tai ohjelmistoversio. mitattu: {rssi?, uptime?}.
    Fail-closed: tuntematon kenttä ei tuota «kunnossa»-löydöstä, vaan puuttuu tai on `signaali_tuntematon`."""
    tila = tila if isinstance(tila, dict) else {}
    konf = konf if isinstance(konf, dict) else {}
    wifi = tila.get("wifi") if isinstance(tila.get("wifi"), dict) else {}
    pilvi = tila.get("cloud") if isinstance(tila.get("cloud"), dict) else {}
    jarj = tila.get("sys") if isinstance(tila.get("sys"), dict) else {}
    pilvi_konf = konf.get("cloud") if isinstance(konf.get("cloud"), dict) else {}
    loydokset, mitattu = [], {}

    def lisaa(koodi, taso, arvo=None):
        loydokset.append({"koodi": koodi, "taso": taso, **({"arvo": arvo} if arvo is not None else {})})

    rssi = _luku(wifi.get("rssi"))
    if str(wifi.get("status") or "").lower() not in ("", "got ip") and wifi.get("status") is not None:
        lisaa(WIFI_EI_YHTEYTTA, VIKA)
    elif rssi is None or rssi >= 0:
        lisaa(SIGNAALI_TUNTEMATON, INFO)
    else:
        mitattu["rssi"] = rssi
        if rssi < RAJA_HUOMIO_DBM:
            lisaa(SIGNAALI_HEIKKO, VIKA if rssi < RAJA_SIGNAALI_DBM else HUOM, rssi)
        else:
            lisaa(SIGNAALI_OK, OK, rssi)

    uusi = bssid_tiiviste(wifi.get("bssid"))
    if uusi and edellinen_tiiviste and uusi != edellinen_tiiviste:
        lisaa(TUKIASEMA_VAIHTUI, HUOM)

    if pilvi_konf.get("enable") is False:
        lisaa(PILVI_POIS, INFO)
    elif pilvi_konf.get("enable") is True and pilvi.get("connected") is False:
        lisaa(PILVI_EI_YHTEYTTA, HUOM)

    paivitykset = jarj.get("available_updates") if isinstance(jarj.get("available_updates"), dict) else {}
    vakaa = paivitykset.get("stable") if isinstance(paivitykset.get("stable"), dict) else {}
    versio = str(vakaa.get("version") or "")[:20]
    if versio:
        lisaa(PAIVITYS_SAATAVILLA, HUOM, versio)

    # Kunto-diagnoosi: muisti, käynnistyksen syy ja ECO-tila (vain luku; puuttuva kenttä jää pois, ei arvata).
    for kentta, avain in (("ram_free", "ram_vapaa"), ("ram_min_free", "ram_min"), ("reset_reason", "kaynnistys_syy")):
        arvo = _luku(jarj.get(kentta))
        if arvo is not None and 0 <= arvo < 10**9:
            mitattu[avain] = arvo
    lammot = [o["temperature"].get("tC") for k, o in tila.items() if str(k).startswith(("switch:", "light:", "input:", "temperature:"))
              and isinstance(o, dict) and isinstance(o.get("temperature"), dict)]
    lammot = [x for x in lammot if isinstance(x, (int, float)) and not isinstance(x, bool) and -60 < x < 200]
    if lammot:
        mitattu["lampo_c"] = round(max(lammot))

    # Vain kun laite itse kertoo ylikuumenemisen; muuten kenttä puuttuu (ei «ei ylikuumene»).
    if any(isinstance(o, dict) and isinstance(o.get("errors"), list) and any(str(e).startswith("overtemp") for e in o["errors"]) for o in tila.values()):
        mitattu["ylikuuma"] = True

    laite_konf = (konf.get("sys") or {}).get("device") if isinstance(konf.get("sys"), dict) else None
    if isinstance(laite_konf, dict) and isinstance(laite_konf.get("eco_mode"), bool):
        mitattu["eco"] = laite_konf["eco_mode"]

    kaynnissa = _luku(jarj.get("uptime"))
    if kaynnissa is not None and kaynnissa >= 0:
        mitattu["uptime"] = kaynnissa
        if kaynnissa < RAJA_ASKETTAIN_S:
            lisaa(KAYNNISTYI_ASKETTAIN, HUOM, kaynnissa)
    if jarj.get("restart_required") is True:
        lisaa(UUDELLEENKAYNNISTYS_TARVITAAN, HUOM)
    return loydokset, mitattu, uusi or edellinen_tiiviste
