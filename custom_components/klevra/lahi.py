"""🏠 LÄHIVERKKO-OHJAUS (1.50.0). [Niko 16.12.2026, hyväksytty: «silloin kun käyttäjä on koti verkossa ottaa yhteys
homessistattiin koti verkon kautta … kun käyttäjä ei ole kotona se ottaisi yhteyden etänä … nopeuttaisiko se ohjausta»]

Kotiverkossa sovellus lähettää yleisimmät ohjaukset (päälle/pois, kirkkaus, värilämpö, kaukosäätimen näppäin) suoraan
tähän näkymään: Home Assistant → palvelukutsu, ~0,1 s. Pilven kautta sama kestää 1–2 s (sovellus → Klevra → silta).

🔴 TURVALLISUUS
  · Oma satunnainen avain (32 tavua) otsakkeessa `X-Klevra-Lahi`; vertailu vakioajassa. Avain annetaan vain
    hallintakanavan kautta (`lahi_yhteys`), eli sille, joka saa jo ohjata kotia Klevrasta.
  · Vain sallitut lajit ja domainit. Lukot, hälyttimet, ovet ja lämmitys EIVÄT kulje tästä: niiden vahvistukset ja
    turvarajat ovat palvelimella, ja ne kulkevat aina pilven kautta.
  · Liian monta väärää avainta → näkymä lukitaan minuutiksi.
Tila ja lokit kulkevat edelleen Klevran kautta (silta lähettää havainnot kuten ennen), joten mikään ei sekoitu.
"""
from __future__ import annotations

import hmac
import secrets
import time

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
LISALAJIT = ("palo_kuittaa",)   # 1.57.0: ei entiteettiä, ks. post()
KAUKO_KOMENTO = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
VIRHEITA_KATTO = 10
LUKKO_S = 60


class LahiVirhe(Exception):
    pass


def palvelu(entity_id: str, kyky: str, arvo):
    """(domain, palvelu, data) tai LahiVirhe. Puhdas: testattavissa ilman Home Assistantia."""
    eid = str(entity_id or "")
    if "." not in eid or len(eid) > 255:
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
        self._virheita = 0
        self._lukossa_asti = 0.0

    async def lataa(self):
        d = await self._store.async_load() or {}
        self.avain = d.get("avain") or None
        if not self.avain:
            await self.uusi()

    async def uusi(self):
        self.avain = secrets.token_urlsafe(32)
        await self._store.async_save({"avain": self.avain})
        return self.avain

    def tarkista(self, annettu: str, nyt: float | None = None) -> bool:
        nyt = nyt or time.monotonic()
        if nyt < self._lukossa_asti or not self.avain:
            return False
        ok = hmac.compare_digest(str(annettu or "").encode(), self.avain.encode())
        if ok:
            self._virheita = 0
            return True
        self._virheita += 1
        if self._virheita >= VIRHEITA_KATTO:
            self._lukossa_asti = nyt + LUKKO_S
            self._virheita = 0
        return False


async def osoitteet(hass) -> list:
    """Kotiverkon osoitteet, joista sovellus kokeilee (ensin nopein). Ei koskaan ulkoista osoitetta."""
    ulos = []
    try:
        from homeassistant.helpers.network import get_url

        u = get_url(hass, allow_internal=True, allow_external=False, allow_cloud=False, prefer_external=False)
        if u:
            ulos.append(u.rstrip("/"))
    except Exception:  # noqa: BLE001
        pass
    try:
        from homeassistant.components.network import async_get_source_ip

        ip = await async_get_source_ip(hass)
        portti = getattr(getattr(hass, "http", None), "server_port", None) or 8123
        if ip:
            u = f"http://{ip}:{portti}"
            if u not in ulos:
                ulos.append(u)
    except Exception:  # noqa: BLE001
        pass
    return ulos[:3]


def rekisteroi(hass, avain: LahiAvain):
    """Rekisteröi näkymän kerran per Home Assistantin käynnistys."""
    if hass.data.get(LAHI_AVAIN + "_nakyma"):
        hass.data[LAHI_AVAIN] = avain
        return
    from homeassistant.components.http import HomeAssistantView
    from homeassistant.core import Context

    hass.data[LAHI_AVAIN] = avain

    class LahiNakyma(HomeAssistantView):
        url = POLKU
        name = "api:klevra:lahi"
        requires_auth = False  # oma avain otsakkeessa; HA:n tunnusta ei anneta puhelimelle

        async def get(self, request):
            a = request.app["hass"].data.get(LAHI_AVAIN)
            if a is None or not a.tarkista(request.headers.get(OTSAKE)):
                return self.json({"ok": False, "syy": "avain"}, status_code=401)
            from .const import LISAOSA_VERSIO

            return self.json({"ok": True, "versio": LISAOSA_VERSIO})

        async def post(self, request):
            h = request.app["hass"]
            a = h.data.get(LAHI_AVAIN)
            if a is None or not a.tarkista(request.headers.get(OTSAKE)):
                return self.json({"ok": False, "syy": "avain"}, status_code=401)
            try:
                d = await request.json()
            except ValueError:
                return self.json({"ok": False, "syy": "runko"}, status_code=400)
            if not isinstance(d, dict):
                return self.json({"ok": False, "syy": "runko"}, status_code=400)
            if d.get("kyky") == "palo_kuittaa":
                # 🔥 1.57.0: palohälytyksen kuittaus kotiverkossa toimii myös nettikatkossa. Kuittaus vain hiljentää
                # (kuulutus ja Klevran hälytys seis); se ei poista paloturvaa käytöstä eikä avaa mitään.
                pt = h.data.get("klevra_paloturva")
                if pt is None:
                    return self.json({"ok": False, "syy": "paloturva_ei_kaytossa"}, status_code=404)
                tulos = await pt.kuittaa(kuka=str(d.get("kuka") or "Klevra Home (kotiverkko)")[:40], vaara=d.get("vaara") is True)
                return self.json({"ok": True, **tulos})
            eid = str(d.get("entity_id") or "")
            try:
                dom, pal, data = palvelu(eid, str(d.get("kyky") or ""), d.get("arvo"))
            except LahiVirhe as e:
                return self.json({"ok": False, "syy": str(e)}, status_code=400)
            if h.states.get(eid) is None:
                return self.json({"ok": False, "syy": "laitetta_ei_loydy"}, status_code=404)
            try:
                await h.services.async_call(dom, pal, data, blocking=True, context=Context())
            except Exception as e:  # noqa: BLE001
                return self.json({"ok": False, "syy": "virhe", "viesti": str(e)[:200]}, status_code=502)
            t = h.states.get(eid)
            # Tila Klevraan heti, jotta sovellus (ja muut puhelimet) näkevät muutoksen ilman minuutin viivettä.
            from .const import DOMAIN

            for silta in list((h.data.get(DOMAIN) or {}).values()):
                if hasattr(silta, "laheta_heti"):
                    h.async_create_task(silta.laheta_heti([eid]))
            return self.json({"ok": True, "tila": t.state if t else None})

    hass.http.register_view(LahiNakyma())
    hass.data[LAHI_AVAIN + "_nakyma"] = True
