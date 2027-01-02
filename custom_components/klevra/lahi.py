"""🏠 LÄHIVERKKO-OHJAUS (1.50.0). [Niko 16.12.2026, hyväksytty: «silloin kun käyttäjä on koti verkossa ottaa yhteys
homessistattiin koti verkon kautta … kun käyttäjä ei ole kotona se ottaisi yhteyden etänä … nopeuttaisiko se ohjausta»]

Kotiverkossa sovellus lähettää yleisimmät ohjaukset (päälle/pois, kirkkaus, värilämpö, kaukosäätimen näppäin) suoraan
tähän näkymään: Home Assistant → palvelukutsu, ~0,1 s. Pilven kautta sama kestää 1–2 s (sovellus → Klevra → silta).

🔴 TURVALLISUUS
  · Oma satunnainen avain (32 tavua) otsakkeessa `X-Klevra-Lahi`; vertailu vakioajassa. Avain annetaan vain
    hallintakanavan kautta (`lahi_yhteys`), eli sille, joka saa jo ohjata kotia Klevrasta.
  · Vain sallitut lajit ja domainit. Lukot, hälyttimet, ovet ja lämmitys EIVÄT kulje tästä: niiden vahvistukset ja
    turvarajat ovat palvelimella, ja ne kulkevat aina pilven kautta.
  · Liian monta väärää avainta → lähettäjä lukitaan minuutiksi. Laskenta on lähettäjäkohtainen: toisen laitteen virheet eivät
    lukitse muiden ohjausta.
  · Näkymä on kotiverkkoa varten. Etäyhteyden lisäosan kautta tuleva pyyntö saa aina 404 (`etapyynto`): sovellus käyttää
    näkymää vain kotiverkon osoitteilla.
Tila ja lokit kulkevat edelleen Klevran kautta (silta lähettää havainnot kuten ennen), joten mikään ei sekoitu.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import re
import secrets
import time
from datetime import datetime, timezone

try:
    from .mittayksikko import energia_kerroin, teho_kerroin
except ImportError:   # testit tuovat moduulin ilman pakettia: sama tiedosto polusta
    import importlib.util as _iu
    import pathlib as _pl

    _ms = _iu.spec_from_file_location("klevra_mittayksikko", _pl.Path(__file__).with_name("mittayksikko.py"))
    _mm = _iu.module_from_spec(_ms)
    _ms.loader.exec_module(_mm)
    energia_kerroin, teho_kerroin = _mm.energia_kerroin, _mm.teho_kerroin

LAHI_AVAIN = "klevra_lahi"
POLKU = "/api/klevra/lahi"
OTSAKE = "X-Klevra-Lahi"

SALLITUT = {
    "onoff": ("light", "switch", "fan", "input_boolean"),
    "kirkkaus": ("light",),
    "varilampo": ("light",),
    "kaukokomento": ("remote",),
    # 🎵 HALLINTA 115 (Home 3, Niko 20.12.2026): median toisto ja ääni kotiverkossa. TIUKASTI: ei turn_on / turn_off / play_media / join,
    # koska ne voivat herättää television tai muuttaa ryhmiä. Vain alla olevat arvot (ks. palvelu()).
    "media_toisto": ("media_player",),
    "media_aani": ("media_player",),
}
MEDIA_TOISTO = {"toista": "media_play", "tauko": "media_pause", "edellinen": "media_previous_track", "seuraava": "media_next_track"}
LISALAJIT = ("palo_kuittaa", "vuoto_kuittaa")   # 1.57.0 ja HALLINTA 131: ei entiteettiä, ks. post()
KAUKO_KOMENTO = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
VIRHEITA_KATTO = 10
LUKKO_S = 60
#: Montako lähettäjää muistetaan kerrallaan. Täyttyessä vanhin, joka ei ole lukossa, poistuu.
LAHTEITA_MAX = 256
#: Home Assistant OS:n lisäosaverkko (Supervisor). Etäyhteyden lisäosa soittaa Coreen tästä verkosta.
LISAOSAVERKKO = "172.30.32.0/23"
ETAOTSAKKEET = ("cf-ray", "cf-connecting-ip")


def etapyynto(vertainen, otsakkeet) -> bool:
    """Tuliko pyyntö etäyhteyden lisäosan kautta? `vertainen` = yhteyden toisen pään osoite (ei otsakkeesta luettu).
    Etäotsakkeisiin luotetaan vain, kun yhteys tulee lisäosaverkosta: kotiverkon laite ei voi esiintyä etäpyyntönä eikä
    etäpyyntö kotiverkon laitteena. Puhdas."""
    from ipaddress import ip_address, ip_network

    try:
        osoite = ip_address(str(vertainen or "").split("%")[0])
    except ValueError:
        return False
    # Kaksoispinossa IPv4-yhteys näkyy muodossa ::ffff:172.30.x.x: sama lisäosaverkko, eri kirjoitusasu.
    osoite = getattr(osoite, "ipv4_mapped", None) or osoite
    if osoite.version != 4 or osoite not in ip_network(LISAOSAVERKKO):
        return False
    nimet = {str(k).lower() for k in (otsakkeet or {})}
    return any(o in nimet for o in ETAOTSAKKEET)


def _vertainen(request):
    """Yhteyden toisen pään osoite suoraan yhteydestä. None = ei tiedossa (testit)."""
    try:
        p = request.transport.get_extra_info("peername") if request.transport else None
    except Exception:  # noqa: BLE001
        p = None
    return p[0] if p else None


def _lahde(request):
    """Virhelaskennan avain: lähettäjän osoite (Home Assistantin tarkistama `remote`, varalla yhteyden osoite)."""
    raaka = str(getattr(request, "remote", None) or _vertainen(request) or "")
    try:
        from ipaddress import ip_address

        o = ip_address(raaka.split("%")[0])
        return str(getattr(o, "ipv4_mapped", None) or o)      # ::ffff:192.168.1.5 ja 192.168.1.5 ovat sama lähettäjä
    except ValueError:
        return raaka

# 📡 HALLINTA 116 (Home 2, Niko 20.12.2026: «kotiverkossa Klevra Home ottaa AINA yhteyden suoraan Home Assistantiin»): tilojen luku.
# Vain luku. Vain nämä domainit; lukot, hälyttimet, ovet, kansi ja lämmitys pysyvät palvelimen kautta (Nikon sääntö).
TILA_DOMAINIT = ("light", "switch", "fan", "input_boolean", "remote", "media_player")
TILAT_TUKI = 1                      # `tilat: 1` versiovastauksessa (sovellus kutsuu /tilat vain, kun se on)
HISTORIA_TUKI = 1                   # `historia: 1` versiovastauksessa (sovellus kutsuu /historia vain, kun se on; lahihistoria.py)
LUVUT_TUKI = 1                      # `luvut: 1` versiovastauksessa: /tilat?luvut=1 antaa myös anturien lukemat (seinänäyttö 2.1.2027)
TILAT_KOKO_MAX = 256 * 1024         # vastauksen koko; ylitys → katkaistu
TILAT_MAARA_MAX = 1500
TILAT_ID_MAX = 100
TILAT_TAHTI = 10                    # pyyntöä sekunnissa per avain
ID_MUOTO = re.compile(r"[a-z0-9_]{1,40}\.[a-z0-9_]{1,214}")


AANI_ODOTUS_S = 1.2                 # sovellus odottaa vastausta 2,5 s


async def toteutunut_aani(hass, eid, pyydetty):
    """Laitteen kertoma taso (0–100) äänenvoimakkuuden pyynnön jälkeen, tai None, jos sitä ei voi verrata: laite ei soi tai ei kerro tasoa.
    🔴 Lukittu boksi kertoo pyydetyn tason, vaikka kuuluva ääni ei muutu (yhdessa.py `aani_lukittu`)."""
    loppu = time.monotonic() + AANI_ODOTUS_S
    while True:
        t = hass.states.get(eid)
        v = t.attributes.get("volume_level") if t is not None and t.state == "playing" else None
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            return None
        if abs(v - pyydetty) < 0.015 or time.monotonic() >= loppu:
            return round(v * 100)
        await asyncio.sleep(0.1)


def _aika(x):
    return x.isoformat(timespec="seconds") if hasattr(x, "isoformat") else None


def tila_rivi(t):
    """Yhden entiteetin tila (puhdas). Ei nimiä, osoitteita, MAC:ia eikä kuvia. None, jos domain ei ole sallittu."""
    eid = str(getattr(t, "entity_id", "") or "")
    dom = eid.split(".", 1)[0]
    if dom not in TILA_DOMAINIT:
        return None
    tila = str(getattr(t, "state", "") or "")[:40]
    r = {"tila": tila}
    a = getattr(t, "attributes", None) or {}
    if dom == "light" and tila == "on":
        b = a.get("brightness")
        if isinstance(b, (int, float)) and not isinstance(b, bool) and b == b and 0 <= b <= 255:
            r["kirkkaus"] = round(b / 255 * 100)
        k = a.get("color_temp_kelvin")
        if isinstance(k, (int, float)) and not isinstance(k, bool) and k == k and 0 < k < 100000:
            r["lampo_k"] = round(k)
        c = a.get("rgb_color")
        if isinstance(c, (list, tuple)) and len(c) == 3 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 255 for v in c):
            r["rgb"] = [int(v) for v in c]
    m = _aika(getattr(t, "last_changed", None))
    if m:
        r["muutettu"] = m
    return r


#: 📟 Seinänäytön koti- ja energianäkymän lukemat (Niko 2.1.2027: «sen pitäisi hakea ne kodin Home Assistant»). Vain ne neljä suuretta, jotka näyttö
#: saa jo palvelimelta samalla nimellä (alykoti.js `mittaukset`), ja vain pyynnöllä `?luvut=1`: puhelimen vastaus ei muutu eikä kasva.
LUKU_LAJIT = {"temperature": "lampotila", "humidity": "kosteus", "power": "teho_w", "energy": "energia_kwh"}


def luku_rivi(t):
    """Anturin lukema (puhdas): {laji, arvo, muutettu}. None, jos entiteetti ei ole anturi, suure ei ole listalla tai tila ei ole äärellinen luku
    (unavailable ja unknown eivät ole lukemia). Teho watteina ja energia kilowattitunteina samalla säännöllä kuin palvelimella; tuntematon yksikkö → ei riviä.
    Ei nimiä, yksiköitä eikä muita attribuutteja."""
    eid = str(getattr(t, "entity_id", "") or "")
    if eid.split(".", 1)[0] != "sensor":
        return None
    a = getattr(t, "attributes", None) or {}
    yks = a.get("unit_of_measurement")
    dc = str(a.get("device_class") or "")
    if not dc:      # tuodulta anturilta luokka usein puuttuu: yksikkö ratkaisee, kuten palvelimella (mW ja mWh eivät ole kodin kulutusta)
        dc = "energy" if (energia_kerroin(yks) or 0) >= 0.001 else "power" if (teho_kerroin(yks) or 0) >= 1 else ""
    laji = LUKU_LAJIT.get(dc)
    if laji is None:
        return None
    try:
        x = float(str(getattr(t, "state", "")))
    except ValueError:
        return None
    if x != x or x in (float("inf"), float("-inf")):
        return None
    kerroin = teho_kerroin(yks) if dc == "power" else energia_kerroin(yks) if dc == "energy" else 1.0
    if kerroin is None:
        return None
    r = {"laji": laji, "arvo": round(x * kerroin, 6)}
    m = _aika(getattr(t, "last_changed", None))
    if m:
        r["muutettu"] = m
    return r


def tilat_id(raaka):
    """`?id=a,b,c` → lista tai LahiVirhe('id'). None = ei rajausta. Sallimattomat domainit eivät kaada pyyntöä, mutta eivät tule vastaukseen."""
    if raaka is None:
        return None
    osat = [x.strip() for x in str(raaka).split(",")]
    if not raaka.strip() or len(osat) > TILAT_ID_MAX or any(not ID_MUOTO.fullmatch(x) for x in osat):
        raise LahiVirhe("id")
    return osat


def tilat(tilat_lista, koko_max=TILAT_KOKO_MAX, maara_max=TILAT_MAARA_MAX, luku=None):
    """(sanakirja, katkaistu). Lisäys loppuu, kun koko tai määrä ylittyisi. `luku(t)` → saako anturin lukeman antaa (None = ei lukemia lainkaan)."""
    ulos, koko, katkaistu = {}, 512, False
    for t in tilat_lista:
        r = tila_rivi(t)
        if r is None and luku is not None and luku(t):
            r = luku_rivi(t)
        if r is None:
            continue
        osa = len(json.dumps({t.entity_id: r}, ensure_ascii=False)) + 2
        if len(ulos) >= maara_max or koko + osa > koko_max:
            katkaistu = True
            break
        ulos[t.entity_id] = r
        koko += osa
    return ulos, katkaistu


class LahiVirhe(Exception):
    pass


def palvelu(entity_id: str, kyky: str, arvo):
    """(domain, palvelu, data) tai LahiVirhe. Puhdas: testattavissa ilman Home Assistantia."""
    eid = str(entity_id or "")
    if len(eid) > 255 or re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", eid) is None:
        raise LahiVirhe("laite_ei_kelpaa")
    dom = eid.split(".", 1)[0]
    if kyky not in SALLITUT or dom not in SALLITUT[kyky]:
        raise LahiVirhe("ei_lahiverkossa")
    if kyky == "onoff":
        if arvo == "vaihda":
            return dom, "toggle", {"entity_id": eid}
        paalle = arvo is True or arvo == "paalla"
        return dom, "turn_on" if paalle else "turn_off", {"entity_id": eid}
    if kyky == "kirkkaus":
        try:
            p = round(float(arvo))
        except (TypeError, ValueError):
            raise LahiVirhe("arvo_rajojen_ulkopuolella") from None
        if not 1 <= p <= 100:
            raise LahiVirhe("arvo_rajojen_ulkopuolella")
        return "light", "turn_on", {"entity_id": eid, "brightness_pct": p}
    if kyky == "varilampo":
        try:
            k = round(float(arvo))
        except (TypeError, ValueError):
            raise LahiVirhe("arvo_rajojen_ulkopuolella") from None
        if not 1000 <= k <= 10000:
            raise LahiVirhe("arvo_rajojen_ulkopuolella")
        return "light", "turn_on", {"entity_id": eid, "color_temp_kelvin": k}
    if kyky == "media_toisto":
        pal = MEDIA_TOISTO.get(arvo) if isinstance(arvo, str) else None
        if pal is None:
            raise LahiVirhe("arvo_rajojen_ulkopuolella")
        return "media_player", pal, {"entity_id": eid}
    if kyky == "media_aani":
        if arvo in ("mykista", "aanet") and isinstance(arvo, str):
            return "media_player", "volume_mute", {"entity_id": eid, "is_volume_muted": arvo == "mykista"}
        # kokonaisluku 0–100 (totuusarvo, teksti ja murtoluku hylätään)
        if isinstance(arvo, bool) or not isinstance(arvo, (int, float)) or arvo != arvo or arvo != int(arvo) or not 0 <= arvo <= 100:
            raise LahiVirhe("arvo_rajojen_ulkopuolella")
        return "media_player", "volume_set", {"entity_id": eid, "volume_level": int(arvo) / 100}
    komento = str(arvo or "").upper()
    if not komento or len(komento) > 40 or not set(komento) <= KAUKO_KOMENTO:
        raise LahiVirhe("arvo_rajojen_ulkopuolella")
    return "remote", "send_command", {"entity_id": eid, "command": komento}


class LahiAvain:
    """Avain säilyy uudelleenkäynnistysten yli (Store). `uusi()` vaihtaa sen (vanhat puhelimet putoavat pilveen)."""

    def __init__(self, hass):
        from homeassistant.helpers.storage import Store

        self.hass = hass
        self._store = Store(hass, 1, "klevra.lahi")
        self.avain = None
        self._lahteet = {}
        self._tahti = []

    async def lataa(self):
        d = await self._store.async_load() or {}
        self.avain = d.get("avain") or None
        if not self.avain:
            await self.uusi()

    async def uusi(self):
        self.avain = secrets.token_urlsafe(32)
        await self._store.async_save({"avain": self.avain})
        return self.avain

    def tarkista(self, annettu: str, nyt: float | None = None, lahde: str = "") -> bool:
        """Avaimen tarkistus. Virheet ja lukko lasketaan lähettäjää (`lahde`) kohden."""
        nyt = nyt or time.monotonic()
        lahteet = self.__dict__.setdefault("_lahteet", {})
        lahde = str(lahde or "")[:64]
        tila = lahteet.get(lahde)
        if not self.avain or (tila and nyt < tila[1]):
            return False
        ok = hmac.compare_digest(str(annettu or "").encode(), self.avain.encode())
        if ok:
            lahteet.pop(lahde, None)
            return True
        virheita = (tila[0] if tila else 0) + 1
        if tila is None and len(lahteet) >= LAHTEITA_MAX:
            _karsi(lahteet, nyt)
        lahteet[lahde] = [0, nyt + LUKKO_S, nyt] if virheita >= VIRHEITA_KATTO else [virheita, 0.0, nyt]
        return False


def _karsi(lahteet: dict, nyt: float) -> None:
    """Tilaa uudelle lähettäjälle: ensin vanhentuneet lukot ja vanhin lukitsematon, ja vasta jos kaikki ovat lukossa, vanhin niistä."""
    for k in [k for k, v in lahteet.items() if v[1] and nyt >= v[1]]:
        del lahteet[k]
    if len(lahteet) < LAHTEITA_MAX:
        return
    auki = [k for k, v in lahteet.items() if not v[1]]
    del lahteet[min(auki or lahteet, key=lambda k: lahteet[k][2])]


def _tahti_ok(avain, nyt=None) -> bool:
    """Enintään TILAT_TAHTI pyyntöä sekunnissa per avain (liukuva ikkuna). Lista muutetaan paikallaan: laiteavaimen lista on sen oma."""
    nyt = time.monotonic() if nyt is None else nyt
    if not hasattr(avain, "_tahti"):
        avain._tahti = []
    lista = avain._tahti
    lista[:] = [x for x in lista if nyt - x < 1.0]
    if len(lista) >= TILAT_TAHTI:
        return False
    lista.append(nyt)
    return True


OSOITTEITA_ENINTAAN = 3
#: Home Assistant OS:n sisäiset verkot: puhelin ei tavoita niitä.
_SISAISET_SOVITTIMET = ("lo", "docker", "hassio", "veth", "br-")


def nykyiset_ipt(sovittimet, lahde=None) -> list:
    """Yksityiset IPv4-osoitteet, joilla kotiverkosta pääsee nyt: `lahde` (oletusreitin osoite) ensin. `sovittimet` = [(nimi, osoite)]. Puhdas."""
    from ipaddress import ip_address

    ulos = []
    for nimi, o in sovittimet:
        try:
            a = ip_address(str(o))
        except ValueError:
            continue
        if a.version != 4 or not a.is_private or a.is_loopback or a.is_link_local or str(nimi).startswith(_SISAISET_SOVITTIMET) or str(a) in ulos:
            continue
        ulos.insert(0, str(a)) if str(a) == lahde else ulos.append(str(a))
    return ulos


def _lue_verkko():
    """Verkkosovittimien osoitteet juuri nyt. 🔴 HA:n `async_get_adapters` muistaa käynnistyshetken, joten reitittimen vaihdon tai uuden osoitteen jälkeen se antaa
    vanhan osoitteen, kunnes HA käynnistetään uudelleen. UDP-yhteyden avaus ei lähetä mitään: se kertoo vain, mistä osoitteesta liikenne lähtisi."""
    import socket

    import ifaddr

    lahde = None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 80))
            lahde = s.getsockname()[0]
        except OSError:
            pass
    return [(a.name, ip.ip) for a in ifaddr.get_adapters() for ip in a.ips if isinstance(ip.ip, str)], lahde


async def osoitteet(hass) -> list:
    """Kotiverkon osoitteet, joista sovellus kokeilee kaikkia rinnakkain. Nykyiset verkkosovittimien osoitteet ensin, sitten käyttäjän asettama sisäinen osoite.
    HA:n käynnistyshetken osoite vain, jos nykyisiä ei saada. Ei koskaan ulkoista osoitetta eikä osoitteita lokiin."""
    portti = getattr(getattr(hass, "http", None), "server_port", None) or 8123
    try:
        ulos = [f"http://{ip}:{portti}" for ip in nykyiset_ipt(*await hass.async_add_executor_job(_lue_verkko))]
    except Exception:  # noqa: BLE001 — HA:n oma tieto varalla
        ulos = []
    if ulos and not getattr(hass.config, "internal_url", None):
        return ulos[:OSOITTEITA_ENINTAAN]
    ulos = ulos[:OSOITTEITA_ENINTAAN - 1]      # tila sisäiselle osoitteelle
    try:
        from homeassistant.helpers.network import get_url

        u = get_url(hass, allow_internal=True, allow_external=False, allow_cloud=False, prefer_external=False)
        if u and u.rstrip("/") not in ulos:
            ulos.append(u.rstrip("/"))
    except Exception:  # noqa: BLE001
        pass
    if not ulos:
        try:
            from homeassistant.components.network import async_get_source_ip

            ip = await async_get_source_ip(hass)
            if ip:
                ulos.append(f"http://{ip}:{portti}")
        except Exception:  # noqa: BLE001
            pass
    return ulos


def rekisteroi(hass, avain: LahiAvain):
    """Rekisteröi näkymän kerran per Home Assistantin käynnistys."""
    if hass.data.get(LAHI_AVAIN + "_nakyma"):
        hass.data[LAHI_AVAIN] = avain
        return
    from homeassistant.components.http import HomeAssistantView
    from functools import wraps

    from . import laiteavain as LA

    hass.data[LAHI_AVAIN] = avain

    def vain_luku(kasittele):
        """GET kodin yhteisellä avaimella (puhelin) tai laitteen allekirjoituksella (seinätaulu, laiteavain.py). Laitteen vastaus allekirjoitetaan."""
        @wraps(kasittele)
        async def get(self, request):
            if etapyynto(_vertainen(request), request.headers):     # etäyhteyden kautta ei vastata kummallakaan avaimella
                return self.json({"ok": False}, status_code=404)
            h = request.app["hass"]
            if LA.O_LAITE in request.headers:
                laitteet = h.data.get(LA.LAITEAVAIMET)
                t, syy = laitteet.tarkista(request.headers, request.method, request.raw_path) if laitteet else (None, "avain")
                if t is None:
                    return self.json({"ok": False, "syy": syy, **({"nyt": int(time.time())} if syy == "aika" else {})}, status_code=429 if syy == "liikaa" else 401)
                vastaus = await kasittele(self, request, h, t)
                vastaus.headers[LA.O_VASTAUS] = t.vastaus(vastaus.body)
                return vastaus
            a = h.data.get(LAHI_AVAIN)
            if a is None or not a.tarkista(request.headers.get(OTSAKE), lahde=_lahde(request)):
                return self.json({"ok": False, "syy": "avain"}, status_code=401)
            return await kasittele(self, request, h, a)
        return get

    class LahiNakyma(HomeAssistantView):
        url = POLKU
        name = "api:klevra:lahi"
        requires_auth = False  # oma avain otsakkeessa; HA:n tunnusta ei anneta puhelimelle

        @vain_luku
        async def get(self, request, h, a):
            if isinstance(a, LA.Tunnistettu) and not _tahti_ok(a):
                return self.json({"ok": False, "syy": "liikaa"}, status_code=429)
            from .const import LISAOSA_VERSIO

            return self.json({"ok": True, "versio": LISAOSA_VERSIO, "tilat": TILAT_TUKI, "historia": HISTORIA_TUKI, "laiteavain": LA.LAITEAVAIN_TUKI, "luvut": LUVUT_TUKI})

        async def post(self, request):
            if etapyynto(_vertainen(request), request.headers):
                return self.json({"ok": False}, status_code=404)
            h = request.app["hass"]
            if LA.O_LAITE in request.headers:   # 🔴 laitekohtainen avain on vain lukua varten
                return self.json({"ok": False, "syy": "vain_luku"}, status_code=403)
            a = h.data.get(LAHI_AVAIN)
            if a is None or not a.tarkista(request.headers.get(OTSAKE), lahde=_lahde(request)):
                return self.json({"ok": False, "syy": "avain"}, status_code=401)
            try:
                d = await request.json()
            except ValueError:
                return self.json({"ok": False, "syy": "runko"}, status_code=400)
            if not isinstance(d, dict):
                return self.json({"ok": False, "syy": "runko"}, status_code=400)
            if d.get("kyky") in LISALAJIT:
                # 🔥 1.57.0: palohälytyksen kuittaus kotiverkossa toimii myös nettikatkossa. Kuittaus vain hiljentää
                # (kuulutus ja Klevran hälytys seis); se ei poista paloturvaa käytöstä eikä avaa mitään.
                pt = h.data.get("klevra_paloturva")
                if pt is None:
                    return self.json({"ok": False, "syy": "paloturva_ei_kaytossa"}, status_code=404)
                kuka = str(d.get("kuka") or "Klevra Home (kotiverkko)")[:40]
                if d.get("kyky") == "vuoto_kuittaa":
                    return self.json({"ok": True, **await pt.kuittaa_vuoto(d.get("anturit"), kuka=kuka, aika=d.get("aika"))})
                tulos = await pt.kuittaa(kuka=kuka, vaara=d.get("vaara") is True, halytys=d.get("halytys"))
                return self.json({"ok": True, **tulos})
            eid = str(d.get("entity_id") or "")
            try:
                dom, pal, data = palvelu(eid, str(d.get("kyky") or ""), d.get("arvo"))
            except LahiVirhe as e:
                return self.json({"ok": False, "syy": str(e)}, status_code=400)
            if h.states.get(eid) is None:
                return self.json({"ok": False, "syy": "laitetta_ei_loydy"}, status_code=404)
            from . import autotiedot, komentokonteksti, suojatut

            if autotiedot.on_auton(h, eid):      # 🚗 auto on vain nähtävillä
                return self.json({"ok": False, "syy": autotiedot.SYY}, status_code=409)
            from . import starlink

            if starlink.on_ohjaus(h, eid) or starlink.piilossa(h, eid):      # 🛰 antennia ei ohjata Klevrasta
                return self.json({"ok": False, "syy": starlink.SYY}, status_code=409)
            if suojatut.estaa(h, eid, pal):      # 🧊 HALLINTA 127: kodinkoneen virtaa ei katkaista myöskään kotiverkossa
                return self.json({"ok": False, "syy": suojatut.SYY}, status_code=409)
            if dom == "media_player":
                from . import soittosyy, soittovuoro

                # 🔴 Sama este kuin palvelimen kautta (`_aja_komento`): musiikki ei jatku palohälytyksen aikana. Tauko ja voimakkuus toimivat aina.
                if pal in ("media_play", "media_next_track", "media_previous_track") and soittovuoro.hae(h).este() == "palohalytys":
                    return self.json({"ok": False, "syy": "palohalytys"}, status_code=409)
                soittosyy.muu_komento(h, eid, pal)           # oma pysäytys ei ole soiton vika
            try:
                await h.services.async_call(dom, pal, data, blocking=True, context=komentokonteksti.uusi(h))
            except Exception as e:  # noqa: BLE001
                return self.json({"ok": False, "syy": "virhe", "viesti": str(e)[:200]}, status_code=502)
            t = h.states.get(eid)
            # Tila Klevraan heti, jotta sovellus (ja muut puhelimet) näkevät muutoksen ilman minuutin viivettä.
            from .const import DOMAIN

            for silta in list((h.data.get(DOMAIN) or {}).values()):
                if hasattr(silta, "laheta_heti"):
                    h.async_create_task(silta.laheta_heti([eid]))
            vastaus = {"ok": True, "tila": t.state if t else None}
            if pal == "volume_set":
                vastaus["aani"] = await toteutunut_aani(h, eid, data["volume_level"])
            return self.json(vastaus)

    class LahiTilatNakyma(HomeAssistantView):
        """📡 HALLINTA 116: tilojen luku kotiverkossa. Sama avain ja otsake kuin POSTissa. Vain luku, vain sallitut domainit."""
        url = POLKU + "/tilat"
        name = "api:klevra:lahi:tilat"
        requires_auth = False

        @vain_luku
        async def get(self, request, h, a):
            if not _tahti_ok(a):
                return self.json({"ok": False, "syy": "liikaa"}, status_code=429)
            try:
                idt = tilat_id(request.query.get("id"))
            except LahiVirhe:
                return self.json({"ok": False, "syy": "id"}, status_code=400)
            luvut = request.query.get("luvut") == "1"
            if idt is None:
                lista = h.states.async_all(list(TILA_DOMAINIT) + (["sensor"] if luvut else []))
            else:
                lista = [t for t in (h.states.get(e) for e in idt) if t is not None]
            from . import autotiedot, starlink
            from .const import DOMAIN

            # 📟 Lukema vain anturista, joka on jaettu Klevraan: näyttö ei saa kotiverkosta mitään, mitä se ei saa palvelimelta. Ei siltaa → ei lukemia.
            sillat = [s for s in (h.data.get(DOMAIN) or {}).values() if hasattr(s, "_jaettu")]

            def saa_luvun(t):
                return bool(sillat) and all(s._jaettu(t.entity_id) for s in sillat) and not starlink.piilossa(h, t.entity_id)

            sanakirja, katkaistu = tilat([t for t in lista if not autotiedot.on_auton(h, t.entity_id)], luku=saa_luvun if luvut else None)
            from .const import LISAOSA_VERSIO

            return self.json({"ok": True, "versio": LISAOSA_VERSIO, "aika": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "tilat": sanakirja, "katkaistu": katkaistu})

    class LahiHistoriaNakyma(HomeAssistantView):
        """📈 Energian tuntihistoria kotiverkossa (lahihistoria.py). Vain luku; sama avain, otsake ja tahtiraja kuin /tilat."""
        url = POLKU + "/historia"
        name = "api:klevra:lahi:historia"
        requires_auth = False

        @vain_luku
        async def get(self, request, h, a):
            if not _tahti_ok(a):
                return self.json({"ok": False, "syy": "liikaa"}, status_code=429)
            from . import lahihistoria as H
            from .const import DOMAIN, LISAOSA_VERSIO

            q = request.query
            sillat = [s for s in (h.data.get(DOMAIN) or {}).values() if hasattr(s, "_jaettu")]
            try:
                d = await H.hae(h, q.get("alku"), q.get("loppu"), q.get("id"), time.time(),
                                lambda eid: bool(sillat) and all(s._jaettu(eid) for s in sillat))
            except H.HistoriaVirhe as e:
                return self.json({"ok": False, "syy": str(e)}, status_code=400)
            except H.LiikaaVirhe:
                return self.json({"ok": False, "syy": "liikaa"}, status_code=429)
            except H.EiSaatavilla as e:
                return self.json({"ok": False, "syy": str(e)}, status_code=503)
            except Exception as e:  # noqa: BLE001  tilastorajapinta vaihtelee HA-versioittain: vain luokan nimi, ei sisältöä
                return self.json({"ok": False, "syy": "virhe", "viesti": type(e).__name__}, status_code=503)
            return self.json({"ok": True, "versio": LISAOSA_VERSIO, **d})

    hass.http.register_view(LahiNakyma())
    hass.http.register_view(LahiTilatNakyma())
    hass.http.register_view(LahiHistoriaNakyma())
    hass.data[LAHI_AVAIN + "_nakyma"] = True
