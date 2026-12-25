"""🧩 HACS-/Marketplace-repot Päivitykset-osioon (Home 5, Niko 20.12.2026 klo 14.20: Marketplace näytti LK Systemsille
«261cd8e asennettu, 17a77bf saatavilla», mutta Klevran Päivitykset-osiossa ei ollut riviä).

Rivi luetaan repo-datasta, ei update-entiteetistä: entiteetti voi puuttua tai olla pois käytöstä."""
import asyncio
import types

import pytest

from test_silta import _lataa, hallinta

PV = _lataa("paivitysvahti")
PT = _lataa("paivitystulos")
LK = "R7media/klevra-lksystems"
A = "261cd8e" + "a" * 33        # 40 merkkiä
B = "17a77bf" + "b" * 33


class Tila:
    def __init__(self, eid, state, **a):
        self.entity_id, self.state, self.attributes = eid, state, a


class Repo:
    def __init__(self, nimi, asennettu=A, uusin=B, installed=True, kategoria="integration", virhe=None):
        self.data = types.SimpleNamespace(full_name=nimi, installed=installed, installed_version=asennettu, last_version=uusin,
                                          category=kategoria)
        self.kutsut, self.virhe = [], virhe

    async def update_repository(self, **kw):
        self.kutsut.append("paivita")

    async def async_install_repository(self):
        self.kutsut.append("asenna")
        if self.virhe:
            raise self.virhe
        self.data.installed_version = self.data.last_version


class Repot:
    def __init__(self, *r):
        self.r = {x.data.full_name.lower(): x for x in r}

    def list_downloaded(self):
        return list(self.r.values())

    def get_by_full_name(self, n):
        return self.r.get(str(n).lower())


def _koti(*repot, entiteetit=(), hyvaksytty=True):
    s = {t.entity_id: t for t in entiteetit}
    mp = types.SimpleNamespace(repositories=Repot(*repot), warning_acceptances=["x"] if hyvaksytty else [], system=types.SimpleNamespace(disabled=False))
    hass = types.SimpleNamespace(states=types.SimpleNamespace(get=s.get, async_all=lambda d=None: list(s.values())),
                                 data={}, config=types.SimpleNamespace(components=set()))
    h = hallinta.Hallinta(hass)
    h._hacs_lahde = lambda: ("marketplace", mp)
    return h


def test_lyhyt_versio_vain_commitille():
    assert PV.lyhyt_versio(A) == "261cd8e" and PV.lyhyt_versio("1.2.3") == "1.2.3" and PV.lyhyt_versio("") is None and PV.lyhyt_versio(None) is None


def test_rivi_puhdas():
    r = PV.hacs_rivi(LK, A, B)
    assert r["entiteetti"] == "hacs:" + LK and r["versio"] == "261cd8e" and r["uusin"] == "17a77bf"
    assert r["saatavilla"] is True and r["ryhma"] == "hacs" and r["asennettavissa"] is True and r["vaatii_uudelleenkaynnistyksen"] is True
    assert PV.hacs_rivi(LK, A, A)["saatavilla"] is False
    assert PV.hacs_rivi(LK, None, B) is None and PV.hacs_rivi(LK, A, None) is None and PV.hacs_rivi("ilman_vinoviivaa", A, B) is None


def test_paivitykset_nayttaa_repon_ilman_update_entiteettia():
    h = _koti(Repo(LK))
    r = asyncio.run(h._paivitykset({}))["paivitykset"]
    assert [x["entiteetti"] for x in r] == ["hacs:" + LK] and r[0]["versio"] == "261cd8e" and r[0]["uusin"] == "17a77bf"


def test_asentamaton_tai_muu_kategoria_ei_riviksi():
    h = _koti(Repo(LK, installed=False), Repo("a/teema", kategoria="theme"))
    assert asyncio.run(h._paivitykset({}))["paivitykset"] == []


def test_karsi_kaksoiset_nimella():
    olemassa = [{"entiteetti": "update.klevra_lksystems_update", "nimi": "klevra-lksystems update", "ryhma": "hacs"}]
    assert PV.karsi_kaksoiset(olemassa, [PV.hacs_rivi(LK, A, B)]) == []
    assert len(PV.karsi_kaksoiset([{"entiteetti": "update.muu", "nimi": "Muu", "ryhma": "hacs"}], [PV.hacs_rivi(LK, A, B)])) == 1
    assert len(PV.karsi_kaksoiset([{"entiteetti": "update.x_klevra_lksystems", "nimi": "Shelly", "ryhma": "laite"}], [PV.hacs_rivi(LK, A, B)])) == 1


async def _valmis(h, eid):
    for _ in range(2000):
        if not h._paivitystulokset().kaynnissa(eid):
            return h._paivitystulokset().hae(eid)
        await asyncio.sleep(0.001)
    raise AssertionError("ei valmistunut")


def test_paivita_asentaa_ja_kertoo_uudelleenkaynnistyksen():
    repo = Repo(LK)
    h = _koti(repo)

    async def aja():
        v = await h._paivita({"entiteetti": "hacs:" + LK})
        return v, await _valmis(h, "hacs:" + LK)

    v, t = asyncio.run(aja())
    assert v["aloitettu"] == "hacs:" + LK and v["vaatii_uudelleenkaynnistyksen"] is True
    assert repo.kutsut == ["paivita", "asenna"] and t["tila"] == "onnistui" and t["jalkeen"] == B


def test_paivita_epaonnistuu_syykoodilla_eika_nielaise_virhetta():
    repo = Repo(LK, virhe=TimeoutError("x"))
    h = _koti(repo)

    async def aja():
        await h._paivita({"entiteetti": "hacs:" + LK})
        return await _valmis(h, "hacs:" + LK)

    t = asyncio.run(aja())
    assert t["tila"] == "epaonnistui" and t["syy"] == "aikaraja"


def test_paivita_hylkaa_huonot():
    h = _koti(Repo(LK), Repo("a/ajan_tasalla", A, A), Repo("b/ei_ladattu", installed=False))
    for eid, syy in (("hacs:../etc", "paivitysta_ei_loydy"), ("hacs:./b", "paivitysta_ei_loydy"), ("hacs:a/..", "paivitysta_ei_loydy"), ("hacs:x/y", "paivitysta_ei_loydy"), ("hacs:a/ajan_tasalla", "ei_paivitettavaa"),
                     ("hacs:b/ei_ladattu", "paivitysta_ei_loydy")):
        with pytest.raises(hallinta.Hylatty) as e:
            asyncio.run(h._paivita({"entiteetti": eid}))
        assert str(e.value) == syy


def test_marketplace_varoitus_hyvaksyttava_ensin():
    h = _koti(Repo(LK), hyvaksytty=False)
    with pytest.raises(hallinta.Hylatty) as e:
        asyncio.run(h._paivita({"entiteetti": "hacs:" + LK}))
    assert str(e.value) == "marketplace_varoitus"


def test_toinen_asennus_samalle_ei_kaynnisty():
    h = _koti(Repo(LK))

    async def aja():
        h._paivitystulokset().alku("hacs:" + LK, A, B, 0)    # asennus on jo käynnissä
        with pytest.raises(hallinta.Hylatty) as e:
            await h._paivita({"entiteetti": "hacs:" + LK})
        return str(e.value)

    assert asyncio.run(aja()) == "asennus_kaynnissa"


def test_paivita_kaikki_ottaa_hacs_rivit_mukaan():
    repo = Repo(LK)
    h = _koti(repo)
    h._koko_koti_estetty = lambda: False

    async def aja():
        v = await h._paivita_kaikki({})
        for _ in range(3000):
            if (await h._paivita_era_tila({}))["tila"] == "valmis":
                break
            await asyncio.sleep(0.001)
        return v, await h._paivita_era_tila({})

    v, e = asyncio.run(aja())
    assert v["kohteita"] == 1 and e["tila"] == "valmis"
    assert e["tulokset"][0]["entiteetti"] == "hacs:" + LK and e["tulokset"][0]["tila"] == "onnistui" and repo.kutsut == ["paivita", "asenna"]


OMA = "nikokuikka-sys/klevra-homeassistant"


@pytest.mark.parametrize("tiedot", [{}, {"entiteetit": ["hacs:" + OMA, "update.klevra_home", "hacs:" + LK]}])
def test_paivita_kaikki_ei_ota_lisaosan_omaa_rivia(tiedot):
    """🔴 Vanha sovellus lähettää erän ilman luetteloa. HACS muistaa itsepäivittyneen lisäosan vanhan version (1.112.0 → 1.160.0, 25.12.2026)."""
    lk, oma = Repo(LK), Repo(OMA, "v1.112.0", "v1.160.0")
    asennettu = []
    h = _koti(lk, oma, entiteetit=(Tila("update.klevra_home", "on", installed_version="v1.112.0", latest_version="v1.160.0", supported_features=1),))
    h._koko_koti_estetty = lambda: False

    async def palvelu(*a, **k):
        asennettu.append(a)
    h.hass.services = types.SimpleNamespace(async_call=palvelu, has_service=lambda *_a: True, async_services=lambda: {})

    async def aja():
        v = await h._paivita_kaikki(tiedot)
        for _ in range(3000):
            if (await h._paivita_era_tila({}))["tila"] == "valmis":
                break
            await asyncio.sleep(0.001)
        return v, await h._paivita_era_tila({})

    v, e = asyncio.run(aja())
    assert v["kohteita"] == 1 and [t["entiteetti"] for t in e["tulokset"]] == ["hacs:" + LK]
    assert lk.kutsut == ["paivita", "asenna"] and oma.kutsut == [] and asennettu == []


@pytest.mark.parametrize("eid,oma", [
    ("update.klevra_home", True), ("update.klevra_home_update", True), ("update.klevra_home_2", True), ("hacs:" + OMA, True),
    ("hacs:r7media/Klevra-HomeAssistant", True), ("update.klevra_etayhteys_update", False), ("update.klevra_home_paneeli", False),
    ("hacs:" + LK, False), ("hacs:joku/klevra-homeassistant", False), ("", False), (None, False)])
def test_oma_rivi_vain_omille_tunnisteille(eid, oma):
    assert PV.oma_rivi(eid) is oma
