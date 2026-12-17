"""👤 Vuokralaite: HA:n käyttäjät (kayttajat.py + hallinta). [Niko 17.12.2026 ~8.15]

Simulaatio jäljittelee Home Assistantin auth-kerrosta lähteen mukaan (homeassistant 2026.2.3):
- `async_create_user`: ensimmäisestä ei-järjestelmäkäyttäjästä tulee omistaja (`_user_should_be_owner`)
- `is_admin` = omistaja tai aktiivinen ja ryhmässä system-admin
- `async_deactivate_user`: omistajaa ei voi estää (ValueError), refresh-tokenit kumotaan
- providerin `add_auth`: sama tunnus kahdesti → virhe
"""
import asyncio
import types

import pytest

from test_silta import _lataa, hallinta

const = _lataa("const")
kayttajat = _lataa("kayttajat")

SALASANA = "Oikein-Pitka-Salasana-42"


class Ryhma:
    def __init__(self, gid):
        self.id = gid


class Tunnistus:
    def __init__(self, tunnus):
        self.auth_provider_type = "homeassistant"
        self.data = {"username": tunnus}


class Kayttaja:
    def __init__(self, uid, nimi, ryhmat, omistaja=False, jarjestelma=False, lahi=False):
        self.id, self.name = uid, nimi
        self.groups = [Ryhma(g) for g in ryhmat]
        self.is_owner, self.system_generated, self.local_only = omistaja, jarjestelma, lahi
        self.is_active = True
        self.credentials = []
        self.refresh_tokens = {"t1": object()}

    @property
    def is_admin(self):
        return self.is_owner or (self.is_active and any(g.id == "system-admin" for g in self.groups))


class Auth:
    def __init__(self, kayttajat_):
        self.k = {u.id: u for u in kayttajat_}
        self.loki = []

    async def async_get_users(self):
        return list(self.k.values())

    async def async_get_user(self, uid):
        return self.k.get(uid)

    async def async_get_owner(self):
        return next((u for u in self.k.values() if u.is_owner), None)

    async def async_create_user(self, nimi, *, group_ids=None, local_only=None):
        omistaja = not any(not u.system_generated for u in self.k.values())
        u = Kayttaja(f"u{len(self.k) + 1}", nimi, group_ids or [], omistaja=omistaja, lahi=bool(local_only))
        self.k[u.id] = u
        self.loki.append(("luo", nimi, tuple(group_ids or [])))
        return u

    async def async_remove_user(self, u):
        self.k.pop(u.id, None)
        self.loki.append(("poista", u.id))

    async def async_link_user(self, u, tunnistus):
        u.credentials.append(tunnistus)

    async def async_activate_user(self, u):
        u.is_active = True

    async def async_deactivate_user(self, u):
        if u.is_owner:
            raise ValueError("Unable to deactivate the owner")
        u.is_active = False
        u.refresh_tokens.clear()


class Provider:
    type = "homeassistant"

    def __init__(self, kaatuu=False):
        self.salasanat, self.kaatuu = {}, kaatuu

    async def async_add_auth(self, tunnus, salasana):
        if self.kaatuu or tunnus in self.salasanat:
            raise RuntimeError("Username already exists")
        self.salasanat[tunnus] = salasana

    async def async_get_or_create_credentials(self, d):
        return Tunnistus(d["username"])

    async def async_change_password(self, tunnus, salasana):
        self.salasanat[tunnus] = salasana


class Store:
    def __init__(self, d=None):
        self.d = d

    async def async_load(self):
        return self.d

    async def async_save(self, d):
        self.d = d


def _koti(omistaja=True, provider=None, idt=None, muut=()):
    jasenet = [Kayttaja("sv", "Supervisor", ["system-admin"], jarjestelma=True)]
    if omistaja:
        o = Kayttaja("own", "Klevra ylläpito", ["system-admin"], omistaja=True)
        o.credentials.append(Tunnistus("klevra-yllapito"))
        jasenet.append(o)
    jasenet.extend(muut)
    hass = types.SimpleNamespace(auth=Auth(jasenet), config=types.SimpleNamespace(components=set()))
    h = hallinta.Hallinta(hass)
    p = provider or Provider()
    st = Store({"idt": list(idt)} if idt is not None else None)
    h._auth_provider = lambda: p
    h._kayttajavarasto = lambda: st
    return h, hass.auth, p, st


def aja(h, toiminto, tiedot=None):
    return asyncio.run(h.suorita(toiminto, tiedot or {}))


def luo(h, **kw):
    return aja(h, "kayttaja_luo", {"nimi": "Maija Meikäläinen", "tunnus": "maija", "salasana": SALASANA, **kw})


# ── Toimintolista ────────────────────────────────────────────────────────────

def test_toiminnot_listalla():
    for t in ("kayttajat", "kayttaja_luo", "kayttaja_salasana", "kayttaja_esta", "laite_kunto"):
        assert t in const.HALLINTA_TOIMINNOT, t
        assert hasattr(hallinta.Hallinta, "_" + t), t


# ── Luonti ───────────────────────────────────────────────────────────────────

def test_luonti_tekee_rajatun_kayttajan_ilman_salasanaa_tulokseen():
    h, auth, p, st = _koti()
    ok, tulos = luo(h)
    assert ok, tulos
    k = tulos["kayttaja"]
    assert k["ryhmat"] == ["system-users"] and k["admin"] is False and k["omistaja"] is False
    assert k["tunnus"] == "maija" and k["klevra_luoma"] is True
    assert p.salasanat["maija"] == SALASANA
    assert SALASANA not in repr(tulos)
    assert st.d == {"idt": [k["id"]]}
    assert ("luo", "Maija Meikäläinen", ("system-users",)) in auth.loki


def test_ryhmaa_ei_voi_valita():
    for avain in ("ryhma", "group_ids", "admin"):
        h, auth, _, _ = _koti()
        ok, tulos = luo(h, **{avain: ["system-admin"] if avain != "admin" else True})
        assert not ok and tulos["syy"] == "ryhma_ei_valittavissa", avain
        assert not [x for x in auth.loki if x[0] == "luo"]


def test_ei_luontia_ilman_omistajaa():
    """Ilman omistajaa HA tekisi luodusta käyttäjästä omistajan (admin)."""
    h, auth, _, st = _koti(omistaja=False)
    ok, tulos = luo(h)
    assert not ok and tulos["syy"] == "ei_omistajaa"
    assert not [x for x in auth.loki if x[0] == "luo"] and st.d is None


def test_omistajaksi_paatynyt_poistetaan_heti():
    """Puolustus syvyydessä: omistaja katoaa tarkistuksen ja luonnin välissä → luotu admin poistetaan."""
    h, auth, _, st = _koti()
    alkuperainen = auth.async_get_owner

    async def omistaja_ensin_sitten_ei():
        o = await alkuperainen()
        if o:
            del auth.k[o.id]
        return o

    auth.async_get_owner = omistaja_ensin_sitten_ei
    ok, tulos = luo(h)
    assert not ok and tulos["syy"] == "ei_omistajaa"
    assert not any(u.is_owner for u in auth.k.values())
    assert st.d is None


@pytest.mark.parametrize("tunnus,syy", [
    ("Maija", "tunnus_virheellinen"), ("ma", "tunnus_virheellinen"), ("maija meik", "tunnus_virheellinen"),
    ("klevra-yllapito", "tunnus_varattu"), ("admin", "tunnus_varattu"), ("x" * 33, "tunnus_virheellinen"),
])
def test_tunnuksen_rajat(tunnus, syy):
    h, _, _, _ = _koti()
    ok, tulos = luo(h, tunnus=tunnus)
    assert not ok and tulos["syy"] == syy


def test_tunnus_kaytossa():
    m = Kayttaja("m1", "Matti", ["system-users"])
    m.credentials.append(Tunnistus("maija"))
    h, _, _, _ = _koti(muut=[m])
    ok, tulos = luo(h)
    assert not ok and tulos["syy"] == "tunnus_kaytossa"


def test_salasanan_rajat():
    h, _, _, _ = _koti()
    assert luo(h, salasana="lyhyt")[1]["syy"] == "salasana_liian_lyhyt"
    assert luo(h, salasana=None)[1]["syy"] == "salasana_virheellinen"
    assert luo(h, salasana="Pitka-salasana\n12")[1]["syy"] == "salasana_virheellinen"


def test_katto():
    h, _, _, _ = _koti(idt=[f"x{i}" for i in range(kayttajat.KATTO)])
    ok, tulos = luo(h)
    assert not ok and tulos["syy"] == "liikaa_kayttajia"


def test_tunnuksen_luonnin_virhe_peruu_kayttajan():
    h, auth, _, st = _koti(provider=Provider(kaatuu=True))
    ok, tulos = luo(h)
    assert not ok and tulos["syy"] == "tunnuksen_luonti_epaonnistui"
    assert tulos["virhe"] == "RuntimeError"
    assert [u.id for u in auth.k.values() if not u.system_generated] == ["own"]
    assert st.d is None
    assert SALASANA not in repr(tulos)


def test_vain_lahiverkko():
    h, _, _, _ = _koti()
    ok, tulos = luo(h, vain_lahiverkko=True)
    assert ok and tulos["kayttaja"]["vain_lahiverkko"] is True


# ── Luettelo ─────────────────────────────────────────────────────────────────

def test_luettelo_ilman_jarjestelmakayttajia_ja_merkinnalla():
    h, _, _, _ = _koti()
    ok, tulos = luo(h)
    ok, tulos = aja(h, "kayttajat")
    assert ok
    rivit = {r["tunnus"]: r for r in tulos["kayttajat"]}
    assert set(rivit) == {"klevra-yllapito", "maija"}
    assert rivit["klevra-yllapito"]["omistaja"] and not rivit["klevra-yllapito"]["klevra_luoma"]
    assert rivit["maija"]["klevra_luoma"]


# ── Salasanan vaihto ja esto: vain Klevran luomat ────────────────────────────

def test_salasanan_vaihto_klevran_kayttajalle():
    h, _, p, _ = _koti()
    kid = luo(h)[1]["kayttaja"]["id"]
    ok, tulos = aja(h, "kayttaja_salasana", {"kayttaja_id": kid, "salasana": "Uusi-Pitka-Salasana-1"})
    assert ok and tulos == {"kayttaja_id": kid, "vaihdettu": True}
    assert p.salasanat["maija"] == "Uusi-Pitka-Salasana-1"


def test_omistajan_salasanaa_ei_vaihdeta():
    h, _, p, _ = _koti()
    ok, tulos = aja(h, "kayttaja_salasana", {"kayttaja_id": "own", "salasana": "Uusi-Pitka-Salasana-1"})
    assert not ok and tulos["syy"] == "ei_klevran_kayttaja"
    assert "klevra-yllapito" not in p.salasanat


def test_varastoon_eksynyt_omistaja_ei_kelpaa():
    """Vaikka omistajan id päätyisi varastoon, vaihto ja esto hylätään (tarkistus HA:n tilasta)."""
    h, _, _, _ = _koti(idt=["own"])
    assert aja(h, "kayttaja_salasana", {"kayttaja_id": "own", "salasana": "Uusi-Pitka-Salasana-1"})[1]["syy"] == "ei_klevran_kayttaja"
    assert aja(h, "kayttaja_esta", {"kayttaja_id": "own", "aktiivinen": False})[1]["syy"] == "ei_klevran_kayttaja"


def test_kasin_luotua_ei_vaihdeta():
    m = Kayttaja("m1", "Matti", ["system-users"])
    m.credentials.append(Tunnistus("matti"))
    h, _, _, _ = _koti(muut=[m])
    ok, tulos = aja(h, "kayttaja_esta", {"kayttaja_id": "m1", "aktiivinen": False})
    assert not ok and tulos["syy"] == "ei_klevran_kayttaja" and m.is_active


def test_esto_kumoaa_tokenit_ja_palautus():
    h, auth, _, _ = _koti()
    kid = luo(h)[1]["kayttaja"]["id"]
    u = auth.k[kid]
    ok, tulos = aja(h, "kayttaja_esta", {"kayttaja_id": kid, "aktiivinen": False})
    assert ok and tulos["kayttaja"]["aktiivinen"] is False and u.refresh_tokens == {}
    ok, tulos = aja(h, "kayttaja_esta", {"kayttaja_id": kid, "aktiivinen": True})
    assert ok and tulos["kayttaja"]["aktiivinen"] is True


def test_esto_vaatii_totuusarvon():
    h, _, _, _ = _koti()
    kid = luo(h)[1]["kayttaja"]["id"]
    assert aja(h, "kayttaja_esta", {"kayttaja_id": kid, "aktiivinen": "false"})[1]["syy"] == "aktiivinen_puuttuu"


def test_tuntematon_kayttaja():
    h, _, _, _ = _koti(idt=["kadonnut"])
    assert aja(h, "kayttaja_esta", {"kayttaja_id": "kadonnut", "aktiivinen": False})[1]["syy"] == "kayttaja_ei_loydy"
    assert aja(h, "kayttaja_esta", {"aktiivinen": False})[1]["syy"] == "kayttaja_puuttuu"


# ── Laitteen kunto ───────────────────────────────────────────────────────────

def test_kunto_supervisorin_tiedoista():
    k = kayttajat.kunto(
        {"disk_total": 234.2, "disk_used": 11.7, "disk_life_time": 3, "boot_timestamp": 1734400000,
         "operating_system": "Home Assistant OS 18.5"},
        {"board": "rpi5-64", "version": "18.5", "version_latest": "18.6", "data_disk": "/dev/nvme0n1"}, "2026.12.2")
    assert k["lauta"] == "rpi5-64" and k["levy_laji"] == "nvme" and k["levy_kaytto_pros"] == 5.0
    assert k["levy_kuluma"] == 3 and k["core_versio"] == "2026.12.2" and k["os_uusin"] == "18.6"


def test_kunto_ei_arvaa_puuttuvaa():
    k = kayttajat.kunto(None, {"data_disk": "BJTD4R-0x1234"})
    assert k["levy_laji"] is None and k["levy_gt"] is None and k["levy_kaytto_pros"] is None
    assert kayttajat.kunto({}, {"data_disk": "/dev/mmcblk0"})["levy_laji"] == "sd"


def test_laite_kunto_ilman_supervisoria():
    h, _, _, _ = _koti()
    ok, tulos = aja(h, "laite_kunto")
    assert ok and tulos["supervisor"] is False and tulos["kunto"]["lauta"] is None
