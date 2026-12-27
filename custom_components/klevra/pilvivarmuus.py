"""☁️ PILVIVARMUUSKOPIO (klevra-home, Niko 17.12.2026 klo 7.35, hyväksytty kysymyksestä: «Hyväksyn»).

Malli Homeyn Cloud Backups: varmuuskopio automaattisesti joka yö, palautus ja siirto toiselle laitteelle.

Rakenne:
  · Lisäosa rekisteröi Home Assistantiin oman varmuuskopioagentin «Klevra-pilvi» (backup.py, HA:n BackupAgent, HA 2025.1+).
    HA tekee varmuuskopion ja salaa sen omalla avaimellaan (agentin `protected`), ajastaa sen (automaattinen
    varmuuskopio) ja palauttaa sen omalla reitillään. Klevra-pilven kopiot näkyvät myös HA:n Varmuuskopiot-sivulla.
  · Tiedosto kulkee suoraan HA → Cloudflare R2 8 MiB:n osina allekirjoitetuilla osoitteilla (Aula, varastot.md v1.5).
    Klevran palvelin pyytää osoitteet ja rajaa polun kotiin; tiedosto ei kulje palvelimen kautta.
  · Säilytys 7 yötä + 4 viikkoa: HA:n oma säilytys ei koske agenttia (agentin retention «ei rajaa»), ja `karsi()`
    päättää poistettavat jokaisen uuden kopion jälkeen.
  · Salausavain puhelimeen salattuna: puhelin antaa kertakäyttöisen X25519-julkisen avaimen, ja `salaa()` salaa HA:n
    varmuuskopioavaimen sillä (X25519 → HKDF-SHA256 → AES-GCM, CryptoKitin `AES.GCM.SealedBox.combined`). Palvelin ja
    tehtävän tulos näkevät vain salatun tekstin. Siirrossa uudelle laitteelle sama toiseen suuntaan (`avaa()`).

Tämä moduuli on puhdas (ei Home Assistantia): testattu tests/test_pilvivarmuus.py.
"""
from __future__ import annotations

import asyncio
import base64
import re
from datetime import datetime, timedelta, timezone

AGENTTI_ID = "pilvi"                    # agent_id = "klevra.pilvi"
AGENTTI_NIMI = "Klevra-pilvi"
OSAN_KOKO = 8 * 1024 * 1024             # Aulan osalataus: osat täsmälleen 8 MiB, viimeistä lukuun ottamatta
ENIMMAISKOKO = 2 * 1024 ** 3            # Aulan osalatauksen katto (2 Gt)
OSIA_KERRALLA = 10                      # osoitteita pyydetään kerralla (Aula: enintään 100)
OLETUS_KELLO = "03:30"
OLETUS_YOT = 3                          # Niko 17.12.2026 ~8.45: 3 yötä + 2 viikkoa, kiintiö 2 Gt / koti (palvelin karsii)
OLETUS_VIIKOT = 2
YOT_RAJAT = (1, 30)
VIIKOT_RAJAT = (0, 12)
HKDF_INFO = b"klevra-varmuusavain-v1"
_KELLO = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_TUNNUS = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")


class EiKelpaa(ValueError):
    """Asetus tai syöte ei kelpaa (syy on Hylatty-koodi)."""


# ── Asetukset ──────────────────────────────────────────────────────────────

def asetukset(tiedot: dict) -> dict:
    """Sovelluksen asetukset → tarkistettu {kaytossa, kello, yot, viikot}. Puuttuva kenttä = oletus."""
    kello = str(tiedot.get("kello") or OLETUS_KELLO)
    if not _KELLO.match(kello):
        raise EiKelpaa("kello_ei_kelpaa")
    try:
        yot = int(tiedot.get("yot", OLETUS_YOT))
        viikot = int(tiedot.get("viikot", OLETUS_VIIKOT))
    except (TypeError, ValueError):
        raise EiKelpaa("sailytys_ei_kelpaa") from None
    if not (YOT_RAJAT[0] <= yot <= YOT_RAJAT[1]) or not (VIIKOT_RAJAT[0] <= viikot <= VIIKOT_RAJAT[1]):
        raise EiKelpaa("sailytys_ei_kelpaa")
    return {"kaytossa": tiedot.get("kaytossa") is not False, "kello": kello, "yot": yot, "viikot": viikot}


def tunnus_kelpaa(backup_id) -> bool:
    return isinstance(backup_id, str) and bool(_TUNNUS.match(backup_id)) and ".." not in backup_id


# ── Säilytys: 7 yötä + 4 viikkoa ──────────────────────────────────────────

def _aika(s):
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def karsi(kopiot: list, yot: int = OLETUS_YOT, viikot: int = OLETUS_VIIKOT, nyt: datetime | None = None) -> list:
    """Poistettavien kopioiden tunnukset. `kopiot`: [{backup_id, date}].

    Säilytetään: uusin kopio kultakin `yot` viimeisimmältä päivältä, ja lisäksi uusin kopio kultakin `viikot`
    viimeisimmältä ISO-viikolta (päivien ulkopuolelta). 🔴 Varmuuden vuoksi uusinta kopiota ei koskaan poisteta, eikä
    kopiota, jonka aikaa ei voi lukea (väärä poisto on peruuttamaton; väärä säilytys on korkeintaan yksi kopio liikaa).
    Päivät ja viikot paikallisessa ajassa ei tarvita: raja on UTC-päivä, mikä siirtää rajaa enintään kolme tuntia."""
    nyt = nyt or datetime.now(timezone.utc)
    luetut = [(k, _aika(k.get("date"))) for k in kopiot if isinstance(k, dict) and k.get("backup_id")]
    tunnetut = sorted(((k, a) for k, a in luetut if a is not None), key=lambda x: x[1], reverse=True)
    if not tunnetut:
        return []
    pidetaan = {tunnetut[0][0]["backup_id"]}
    paivat, viikkoja = {}, {}
    raja_paiva = (nyt - timedelta(days=yot)).date()
    for k, a in tunnetut:
        p = a.date()
        if p > raja_paiva and p not in paivat:
            paivat[p] = k["backup_id"]
    pidetaan |= set(paivat.values())
    for k, a in tunnetut:
        if k["backup_id"] in pidetaan:
            continue
        v = a.isocalendar()[:2]
        if v not in viikkoja and len(viikkoja) < viikot and a >= nyt - timedelta(weeks=viikot + 1):
            viikkoja[v] = k["backup_id"]
    pidetaan |= set(viikkoja.values())
    return [k["backup_id"] for k, a in tunnetut if k["backup_id"] not in pidetaan]


# ── Osalataus ─────────────────────────────────────────────────────────────

def osia(koko: int, osan_koko: int = OSAN_KOKO) -> int:
    if not isinstance(koko, int) or koko <= 0:
        raise EiKelpaa("koko_ei_kelpaa")
    if koko > ENIMMAISKOKO:
        raise EiKelpaa("varmuuskopio_liian_suuri")
    return -(-koko // osan_koko)


async def paloittele(virta, osan_koko: int = OSAN_KOKO):
    """Tavuvirta → täsmälleen `osan_koko`-kokoiset osat (viimeinen lyhyempi). Asynkroninen generaattori."""
    puskuri = bytearray()
    async for pala in virta:
        puskuri += pala
        while len(puskuri) >= osan_koko:
            yield bytes(puskuri[:osan_koko])
            del puskuri[:osan_koko]
    if puskuri:
        yield bytes(puskuri)


# ── Avain puhelimeen ja takaisin (X25519 + HKDF-SHA256 + AES-GCM) ─────────

def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _unb64(s, pituus=None) -> bytes:
    try:
        b = base64.b64decode(str(s), validate=True)
    except (ValueError, TypeError):
        raise EiKelpaa("avain_ei_kelpaa") from None
    if pituus is not None and len(b) != pituus:
        raise EiKelpaa("avain_ei_kelpaa")
    return b


def _avain(oma_yksityinen, toisen_julkinen: bytes, suola: bytes, info: bytes = HKDF_INFO) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    jaettu = oma_yksityinen.exchange(X25519PublicKey.from_public_bytes(toisen_julkinen))
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=suola, info=info).derive(jaettu)


def salaa(vastaanottajan_julkinen_b64: str, selko: str) -> dict:
    """Salaa `selko` vastaanottajan X25519-julkisella avaimella. → {julkinen, suola, sinetti} (base64).

    `sinetti` = nonce (12) + salattu + tunniste (16), sama kuin CryptoKitin `AES.GCM.SealedBox.combined`.
    Avain: HKDF-SHA256(jaettu salaisuus, suola = lähettäjän julkinen + vastaanottajan julkinen, info = HKDF_INFO)."""
    import os

    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    vastaanottaja = _unb64(vastaanottajan_julkinen_b64, 32)
    oma = X25519PrivateKey.generate()
    oma_julkinen = oma.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    suola = oma_julkinen + vastaanottaja
    nonce = os.urandom(12)
    sinetti = nonce + AESGCM(_avain(oma, vastaanottaja, suola)).encrypt(nonce, selko.encode("utf-8"), None)
    return {"julkinen": _b64(oma_julkinen), "suola": _b64(suola), "sinetti": _b64(sinetti)}


def avaa(oma_yksityinen, lahettajan_julkinen_b64: str, sinetti_b64: str, info: bytes = HKDF_INFO) -> str:
    """Puhelimen salaama avain auki lisäosan kertakäyttöisellä yksityisellä avaimella. `info` erottaa käyttötarkoitukset toisistaan."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    lahettaja = _unb64(lahettajan_julkinen_b64, 32)
    sinetti = _unb64(sinetti_b64)
    if len(sinetti) < 12 + 16 + 1:
        raise EiKelpaa("avain_ei_kelpaa")
    oma_julkinen = oma_yksityinen.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    try:
        selko = AESGCM(_avain(oma_yksityinen, lahettaja, lahettaja + oma_julkinen, info)).decrypt(sinetti[:12], sinetti[12:], None)
    except InvalidTag:
        raise EiKelpaa("avain_ei_kelpaa") from None
    return selko.decode("utf-8")


def uusi_salasana() -> str:
    """HA:n varmuuskopioavain HA:n omaan muotoon: 7 × 4 merkkiä väliviivoin (ei sekoittuvia 0/O, 1/I)."""
    import secrets

    aakkoset = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(aakkoset) for _ in range(4)) for _ in range(7))


def uusi_avainpari():
    """Kertakäyttöinen X25519-pari siirtoa varten: (yksityinen, julkinen_b64)."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    y = X25519PrivateKey.generate()
    return y, _b64(y.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))


# ── Tila sovellukselle ────────────────────────────────────────────────────

def kuvaus(kopio: dict) -> dict:
    """Agentin kopio (AgentBackup.as_dict) → sovelluksen rivi. Ei sisältöä, vain kuvaus."""
    return {
        "backup_id": str(kopio.get("backup_id") or ""),
        "nimi": str(kopio.get("name") or "")[:120],
        "aika": kopio.get("date"),
        "koko": int(kopio.get("size") or 0),
        "ha_versio": kopio.get("homeassistant_version"),
        "salattu": bool(kopio.get("protected")),
    }


_SYY = re.compile(r"[^a-z0-9_]+")


def syy_kelpaa(koodi) -> bool:
    """Palvelimen hyväksymä muoto (pilvivarmuus.js SYY_KOODI)."""
    return isinstance(koodi, str) and re.fullmatch(r"[a-z0-9_]{1,40}", koodi) is not None


def syykoodi(virhe: BaseException) -> str:
    """Epäonnistuneen latauksen syy lyhyenä koodina Klevran palvelimelle (Niko 20.12.2026: «yön yritys epäonnistui, syytä ei näy»).

    Vain koodi: ei viestiä, osoitetta eikä avainta. Palvelin hyväksyy vain ^[a-z0-9_]{1,40}$.
    """
    if isinstance(virhe, asyncio.CancelledError):
        return "keskeytetty"
    if isinstance(virhe, asyncio.TimeoutError):
        return "aikakatkaisu"
    viesti = str(virhe)
    if viesti.startswith("Klevra-pilvi: "):
        koodi = _SYY.sub("_", viesti[len("Klevra-pilvi: "):].lower()).strip("_")[:40]
        return koodi or "palvelin_hylkasi"
    if viesti.startswith("Osa ") and viesti.endswith("ei mennyt perille"):
        return "osa_ei_mennyt_perille"
    if viesti.startswith("Klevran palvelin ei vastannut"):
        return "palvelin_ei_vastannut"
    if viesti.startswith("Klevra ei ole liitetty"):
        return "ei_liitetty"
    if isinstance(virhe, EiKelpaa) and syy_kelpaa(str(virhe)):
        return str(virhe)   # esim. varmuuskopio_liian_suuri, koko_ei_kelpaa
    # aiohttp:n ClientError (ServerDisconnectedError, ClientPayloadError, …) ei ole OSError: tunnistus luokkaketjusta, ettei tämä moduuli tuo aiohttp:ia.
    if isinstance(virhe, OSError) or any(c.__name__ == "ClientError" for c in type(virhe).__mro__):
        return "yhteys_katkesi"
    return "tuntematon_virhe"


def tila(kopiot: list, asetus: dict, nyt: datetime | None = None) -> dict:
    """Viimeisin kopio, määrä, yhteiskoko ja «myöhässä» (> 48 h, kun käytössä)."""
    nyt = nyt or datetime.now(timezone.utc)
    rivit = sorted((kuvaus(k) for k in kopiot if isinstance(k, dict)), key=lambda r: _aika(r["aika"]) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    viimeisin = rivit[0] if rivit else None
    va = _aika(viimeisin["aika"]) if viimeisin else None
    return {
        "kopiot": rivit,
        "viimeisin": viimeisin,
        "yhteensa_tavua": sum(r["koko"] for r in rivit),
        "myohassa": bool(asetus.get("kaytossa")) and (va is None or nyt - va > timedelta(hours=48)),
    }
