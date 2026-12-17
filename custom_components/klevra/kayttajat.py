"""👤 HOME ASSISTANTIN KÄYTTÄJÄT VUOKRALAITTEELLA (HALLINTA ?, numero Home 1:ltä) [Niko 17.12.2026 klo ~8.15: vuokralaitteen
pilotti hyväksytty; klevra-home docs/suunnitelmat/VUOKRALAITE-PI5.md kohta 3]

Vuokralaitteessa Klevra hallinnoi omistajatunnusta (`klevra-yllapito`), ja asiakkaalle luodaan automaattisesti RAJATTU
Home Assistant -tunnus HA Companionia varten. Tämä moduuli on puhdas: tarkistukset ja rivien muoto. HA:n kutsut
tekee `hallinta.py` (sama jako kuin muissa moduuleissa, jotta testit toimivat ilman Home Assistantia).

Lähde (tarkistettu 17.12.2026, homeassistant 2026.2.3): `auth/__init__.py` async_create_user / async_activate_user /
async_deactivate_user, `auth/providers/homeassistant.py` async_add_auth / async_change_password /
async_get_or_create_credentials, `components/config/auth_provider_homeassistant.py` (sama ketju kuin HA:n
käyttöliittymän «Lisää käyttäjä»).

🔴 RAJAT, JOTKA TARKISTETAAN KOTONA (palvelin voi olla väärässä tai murrettu)
  1. Luotava käyttäjä on AINA ryhmässä `system-users`. Ryhmää ei voi antaa parametrina.
  2. Käyttäjää ei luoda, jos HA:lla ei vielä ole omistajaa: HA tekisi ensimmäisestä käyttäjästä omistajan (admin).
  3. Salasanan vaihto ja esto koskevat VAIN Klevran itse luomia käyttäjiä (`klevra.kayttajat`-varasto), ei koskaan
     omistajaa eikä HA:ssa käsin luotuja.
  4. Salasana ei palaa tuloksessa eikä päädy lokiin, eikä sitä tallenneta mihinkään muualle kuin HA:n omaan
     tunnusvarastoon (tiiviste).
"""
from __future__ import annotations

import re

RYHMA = "system-users"
ADMIN_RYHMA = "system-admin"
KATTO = 10
SALASANA_MIN = 12
SALASANA_MAX = 256
NIMI_MAX = 60
TUNNUS_RE = re.compile(r"^[a-z0-9._-]{3,32}$")
# Varatut tunnukset: omistaja ja HA:n järjestelmäkäyttäjien nimet eivät saa sekoittua asiakkaan tunnukseen.
VARATUT = frozenset({"klevra-yllapito", "klevra", "admin", "root", "supervisor", "homeassistant", "hassio", "owner"})


class KayttajaVirhe(Exception):
    """Syykoodi hallinnalle (sama tapa kuin Hylatty)."""


def siisti_nimi(x) -> str:
    """Näyttönimi: ohjausmerkit pois, välit tiivistetään, enintään NIMI_MAX merkkiä."""
    s = re.sub(r"[\x00-\x1f\x7f]", "", str(x or ""))
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        raise KayttajaVirhe("nimi_puuttuu")
    return s[:NIMI_MAX]


def tarkista_tunnus(x, olemassa=()) -> str:
    """Kirjautumistunnus: pienet kirjaimet, numerot, «._-», 3–32 merkkiä. HA vaatii normalisoidun muodon
    (strip + casefold), joten väärää kirjainkokoa ei korjata hiljaa vaan hylätään."""
    t = str(x or "")
    if not TUNNUS_RE.match(t):
        raise KayttajaVirhe("tunnus_virheellinen")
    if t in VARATUT:
        raise KayttajaVirhe("tunnus_varattu")
    if t in {str(o).strip().casefold() for o in olemassa}:
        raise KayttajaVirhe("tunnus_kaytossa")
    return t


def tarkista_salasana(x) -> str:
    if not isinstance(x, str) or not (SALASANA_MIN <= len(x) <= SALASANA_MAX):
        raise KayttajaVirhe("salasana_liian_lyhyt" if isinstance(x, str) and len(x) < SALASANA_MIN else "salasana_virheellinen")
    if any(ord(c) < 32 for c in x):
        raise KayttajaVirhe("salasana_virheellinen")
    return x


def tarkista_luonti(tiedot, olemassa_tunnukset, klevra_maara, omistaja_olemassa):
    """Luonnin kaikki tarkistukset ennen yhtäkään HA:n kutsua. Palauttaa (nimi, tunnus, salasana, vain_lahiverkko)."""
    if not omistaja_olemassa:
        raise KayttajaVirhe("ei_omistajaa")
    if klevra_maara >= KATTO:
        raise KayttajaVirhe("liikaa_kayttajia")
    if "ryhma" in tiedot or "group_ids" in tiedot or "admin" in tiedot:
        # Ei hiljaista ohitusta: pyyntö, joka yrittää valita ryhmän, on virhe palvelimella.
        raise KayttajaVirhe("ryhma_ei_valittavissa")
    nimi = siisti_nimi(tiedot.get("nimi"))
    tunnus = tarkista_tunnus(tiedot.get("tunnus"), olemassa_tunnukset)
    salasana = tarkista_salasana(tiedot.get("salasana"))
    return nimi, tunnus, salasana, tiedot.get("vain_lahiverkko") is True


def klevran_kayttaja(kayttaja_id, klevra_idt) -> str:
    """Salasanan vaihdon ja eston portti: vain Klevran luoma käyttäjä."""
    k = str(kayttaja_id or "")
    if not k:
        raise KayttajaVirhe("kayttaja_puuttuu")
    if k not in set(klevra_idt or ()):
        raise KayttajaVirhe("ei_klevran_kayttaja")
    return k


def rivi(user, klevra_idt, provider_tyyppi="homeassistant") -> dict:
    """Käyttäjä tulokseen. Ei tokeneita, tunnisteita eikä salasanoja."""
    tunnus = None
    for c in getattr(user, "credentials", None) or []:
        if getattr(c, "auth_provider_type", None) == provider_tyyppi:
            tunnus = (getattr(c, "data", None) or {}).get("username")
            break
    ryhmat = sorted(getattr(g, "id", str(g)) for g in (getattr(user, "groups", None) or []))
    return {
        "id": user.id,
        "nimi": user.name,
        "tunnus": tunnus,
        "ryhmat": ryhmat,
        "admin": ADMIN_RYHMA in ryhmat or bool(getattr(user, "is_owner", False)),
        "omistaja": bool(getattr(user, "is_owner", False)),
        "aktiivinen": bool(getattr(user, "is_active", False)),
        "vain_lahiverkko": bool(getattr(user, "local_only", False)),
        "klevra_luoma": user.id in set(klevra_idt or ()),
    }


def nakyvat(kayttajat) -> list:
    """Järjestelmäkäyttäjät (Supervisor, lisäosat, Home Assistant Content) pois."""
    return [u for u in kayttajat or [] if not getattr(u, "system_generated", False)]


# ── 🩺 Laitteen kunto (Supervisorin välimuistitiedoista; vain luku) ──────────────

def kunto(host, os_info, core_versio=None) -> dict:
    """Supervisorin `host/info` ja `os/info` → tiivis kunto. Puuttuva tieto = None (ei arvata)."""
    h, o = host or {}, os_info or {}

    def luku(x):
        return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None

    levy = o.get("data_disk") or None
    yhteensa, kaytetty = luku(h.get("disk_total")), luku(h.get("disk_used"))
    return {
        "lauta": o.get("board"),
        "os_versio": o.get("version"),
        "os_uusin": o.get("version_latest"),
        "core_versio": core_versio,
        "levy": levy,
        # (O) Supervisorin `data_disk` on levyn tunniste, ei aina laitepolku. Laji päätellään vain, jos tunnisteessa
        # näkyy nvme/mmcblk/sd; muuten None. Varmistetaan oikealla Raspberryllä (vuokralaitteen vaihe 0).
        "levy_laji": ("nvme" if levy and "nvme" in str(levy) else "sd" if levy and "mmcblk" in str(levy)
                      else "usb" if levy and str(levy).startswith(("/dev/sd", "sd")) else None),
        "levy_gt": yhteensa,
        "levy_kaytetty_gt": kaytetty,
        "levy_kaytto_pros": round(100 * kaytetty / yhteensa, 1) if yhteensa and kaytetty is not None else None,
        "levy_kuluma": luku(h.get("disk_life_time")),
        "kaynnistetty": h.get("boot_timestamp"),
        "kayttojarjestelma": h.get("operating_system"),
    }
