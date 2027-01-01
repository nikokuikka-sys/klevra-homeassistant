"""⚡ Pörssiohjaus kotona oikealla HA-ytimellä (ominaisuus `porssi_kotona`): säännöt levyltä, suunnitelma kodin hinnoista, komennot HA:n omilla palveluilla.
Palvelin ei ole mukana: testissä ei ole yhtään verkkokutsua."""
import time
from datetime import date

from homeassistant.core import ServiceCall

from custom_components.klevra import porssiohjaus as P
from custom_components.klevra.lammitysaikataulu_ha import LAMMITYS_AVAIN, LammitysHallinta
from custom_components.klevra.porssiohjaus_ha import HINNAT_AVAIN, PorssiHallinta

H = 3600
EID = "climate.olohuone"
T0 = P.paivan_alku(date(2026, 12, 15))
SAANTO = {"entity_id": EID, "kh": "home_abc", "tiiviste": "t1234567", "perus_c": 21, "min_c": 18, "max_c": 24}


class Hinnat:
    """Sama rajapinta kuin hintavarasto_ha.HintaHallinta: vali, tila, asti, lisaa_kuuntelija."""

    def __init__(self, tunteja):
        self.h = {T0 + i * H + k * 900: [3.0, 9.0, 6.0, 14.0][(i % 24) // 6] for i in range(tunteja) for k in range(4)}
        self.kuuntelijat = []

    def vali(self, alku, loppu):
        a = int(alku) // 900 * 900
        return [(t, self.h.get(t)) for t in range(a, int(loppu), 900)]

    def tila(self, nyt=None):
        return {"haettu": T0 + 14 * H}

    def asti(self, nyt=None):
        return max(self.h) + 900

    def lisaa_kuuntelija(self, fn):
        self.kuuntelijat.append(fn)
        return lambda: self.kuuntelijat.remove(fn)


async def _koti(hass, tunteja=48):
    komennot = []

    async def aseta(kutsu: ServiceCall):
        komennot.append(kutsu.data["temperature"])
        hass.states.async_set(EID, "heat", {**hass.states.get(EID).attributes, "temperature": kutsu.data["temperature"]})

    hass.services.async_register("climate", "set_temperature", aseta)
    hass.states.async_set(EID, "heat", {"temperature": 20.5, "min_temp": 5, "max_temp": 35, "hvac_modes": ["off", "heat"]})
    hass.data[HINNAT_AVAIN] = Hinnat(tunteja)
    lam = LammitysHallinta(hass)
    await lam.lataa()
    hass.data[LAMMITYS_AVAIN] = lam
    p = PorssiHallinta(hass)
    await p.lataa()
    return lam, p, komennot


async def test_saannot_kotiin_suunnitelma_koko_jaksolle_ja_kuittaus(hass, freezer):
    freezer.move_to("2026-12-15T12:02:00+00:00")                           # klo 14.02 Suomen aikaa
    lam, p, komennot = await _koti(hass)
    assert komennot == [] and p.kuvaus()["saannot"] == []                  # ilman sääntöjä ei tehdä mitään
    k = await p.aseta({"versio": 1, "saannot": [SAANTO]})
    assert komennot == [21.0] and "sitova" not in k["saannot"][0] and "hinnat" not in k   # kuittaus on kevyt, näkymä pyydetään erikseen
    k = p.kuvaus()
    sitova = k["saannot"][0].pop("sitova")
    assert len(sitova) == 34 and sitova[0]["alku"] == T0 + 14 * H and sitova[0]["tavoite"] == 21.0      # kuluva tunti ja kaikki julkaistut
    assert [h["ennuste"] for h in k["hinnat"]] == [False] * 34 and k["hinnat"][0] == {"alku": T0 + 14 * H, "snt": 6.0, "ennuste": False}
    assert k["saannot"] == [{"entity_id": EID, "tiiviste": "t1234567", "tila": "ajossa", "syy": None, "asti": T0 + 48 * H, "aika": k["saannot"][0]["aika"]}]
    assert k["hinnat_asti"] == T0 + 48 * H and lam.a.a[EID]["voimassa_asti"] == T0 + 48 * H and len(lam.a.a[EID]["jaksot"]) == 34
    assert len(hass.data[HINNAT_AVAIN].kuuntelijat) == 1                   # uusi hinta käynnistää laskennan heti

    # Home Assistant käynnistyy uudelleen: säännöt ja aikataulu tulevat levyltä, palvelinta ei tarvita
    p.lopeta(), lam.lopeta()
    freezer.move_to("2026-12-15T16:05:00+00:00")                           # klo 18.05: kallis tunti
    lam2 = LammitysHallinta(hass)
    await lam2.lataa()
    hass.data[LAMMITYS_AVAIN] = lam2
    p2 = PorssiHallinta(hass)
    await p2.lataa()
    assert list(p2.p.saannot) == [EID] and komennot[-1] == 20.0

    # Hinnat loppuvat eikä uusia tule: laite takaisin omaan asetukseensa
    freezer.move_to("2026-12-16T22:01:00+00:00")
    await p2.aja()
    assert komennot[-1] == 20.5 and EID not in lam2.a.a and p2.kuvaus()["saannot"][0]["syy"] == "ei_hintoja"
    p2.lopeta(), lam2.lopeta()


async def test_oikea_hintavarasto_ja_ennuste_nakyy_vain_alustavana(hass, freezer):
    """Oikea HintaHallinta: julkaistut hinnat ohjaavat, ennuste näkyy kuittauksessa arviona eikä pidennä sitovaa aikataulua."""
    from custom_components.klevra.hintavarasto_ha import HintaHallinta

    freezer.move_to("2026-12-15T12:02:00+00:00")
    lam, p, komennot = await _koti(hass, tunteja=24)
    vale = hass.data[HINNAT_AVAIN]
    h = HintaHallinta(hass)
    await h.lataa()
    hass.data[HINNAT_AVAIN] = h
    p.lopeta()
    p = PorssiHallinta(hass)
    await p.lataa()                                                        # rekisteröi kuuntelijan oikeaan varastoon
    await p.aseta({"versio": 1, "saannot": [SAANTO]})
    assert komennot == [] and p.kuvaus()["saannot"][0]["syy"] == "ei_hintoja"
    await h.aseta({"hinnat": [[t, x] for t, x in sorted(vale.h.items())], "haettu": int(time.time())})
    assert komennot == [21.0] and lam.a.a[EID]["voimassa_asti"] == T0 + 24 * H      # uusi hinta käynnisti laskennan heti, ilman palvelinta
    r = await h.aseta_ennuste({"tunnit": [[T0 + i * H, float((i * 5) % 17)] for i in range(20, 24 * 7)], "haettu": int(time.time()), "versio": 1})
    assert r["tunteja"] == 24 * 6 and r["vanhentunut"] is False
    k = p.kuvaus()
    assert lam.a.a[EID]["voimassa_asti"] == T0 + 24 * H and komennot == [21.0]       # 🔴 ennuste ei pidennä sitovaa aikataulua eikä lähetä komentoja
    assert k["ennuste"]["tunteja"] == 24 * 6 and k["saannot"][0]["alustava"][0]["alku"] == T0 + 24 * H and all(x["ennuste"] for x in k["saannot"][0]["alustava"])
    assert len(k["saannot"][0]["alustava"]) <= 24 and h.hinta(T0 + 30 * H) is None
    p.lopeta(), lam.lopeta()


async def test_palautus_palvelimelle_ja_ilman_hintavarastoa_ei_ohjata(hass, freezer):
    freezer.move_to("2026-12-15T12:02:00+00:00")
    lam, p, komennot = await _koti(hass)
    await p.aseta({"versio": 1, "saannot": [SAANTO]})
    k = await p.aseta({"versio": 2, "saannot": [], "palvelin_jatkaa": [EID]})   # palvelin ottaa ohjauksen takaisin
    assert k["saannot"] == [] and lam.a.a[EID]["voimassa_asti"] <= time.time() + 6 * H and komennot == [21.0]   # ei palautusta väliin
    del hass.data[HINNAT_AVAIN]
    await lam.poista(EID)
    await p.aseta({"versio": 3, "saannot": [SAANTO]})
    assert EID not in lam.a.a and p.kuvaus()["saannot"][0]["syy"] == "ei_hintoja" and p.kuvaus()["hinnat_asti"] is None
    p.lopeta(), lam.lopeta()


async def test_kayttajan_sammutus_poistaa_aikataulun_ja_palauttaa_laitteen_heti(hass, freezer):
    """Katselmus 1.1.2027 (Ö2): ilman `palvelin_jatkaa`-merkintää mitään ei jää 6 tunniksi, eikä 5 min kierros tee aikataulua uudestaan."""
    freezer.move_to("2026-12-15T12:02:00+00:00")
    lam, p, komennot = await _koti(hass)
    await p.aseta({"versio": 1, "saannot": [SAANTO]})
    assert komennot == [21.0]
    k = await p.aseta({"versio": 2, "saannot": [], "palvelin_jatkaa": []})
    assert k["saannot"] == [] and EID not in lam.a.a and komennot == [21.0, 20.5]
    freezer.move_to("2026-12-15T12:08:00+00:00")
    await p.aja()
    await lam._aja()
    assert EID not in lam.a.a and komennot == [21.0, 20.5]
    p.lopeta(), lam.lopeta()
