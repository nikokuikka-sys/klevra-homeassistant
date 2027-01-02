"""🧩 Nimetyt ominaisuudet (`const.OMINAISUUDET`, 1.187.0): nimen saa ilmoittaa vain, jos toiminto on oikeasti tässä julkaisussa.

Palvelin avaa toiminnon nimestä, ei HALLINTA-numerosta. Nimi ilman toteutusta avaisi palvelimella toiminnon, jota koti ei osaa.
Jokaisella nimellä on tässä todiste. Uusi nimi ilman todistetta punertaa, ja niin punertaa myös todiste, jonka toteutus on poistettu."""
import importlib.util
import pathlib
import re

import yaml

import test_silta as S

POLKU = S.POLKU
const = S.const
HALLINTA = (POLKU / "hallinta.py").read_text(encoding="utf-8")


def _lahde(nimi):
    return (POLKU / nimi).read_text(encoding="utf-8")


def _toiminnot(*nimet):
    """Jokainen toiminto on lisäosan luettelossa JA sillä on käsittelijä hallinta.py:ssä."""
    return all(n in const.HALLINTA_TOIMINNOT and re.search(rf"^\s+(async )?def _{n}\(", HALLINTA, re.M) for n in nimet)


def _moduuli(nimi):
    spec = importlib.util.spec_from_file_location(f"omin_{nimi}", POLKU / f"{nimi}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _polestar():
    a = _moduuli("autotiedot")
    return (len(a.AVAIMET) == 6 and a.PEITE and a.SYY == "auto_vain_nahtavilla" and const.HACS_KATALOGI.get("kildahldev/unofficial-polestar-api") == "polestar"
            and "polestar" in const.HALLINTA_KATALOGI)


def _starlink():
    s = _moduuli("starlink")
    return ("starlink" in const.HALLINTA_KATALOGI and s.SIJAINTILAJIT == {"device_tracker"} and {"switch", "button"} <= s.OHJAUSLAJIT
            and "starlink.piilossa(hass, eid)" in _lahde("vainha.py") and "starlink.on_ohjaus(self.hass, entiteetti)" in _lahde("__init__.py")
            and "starlink.ilman_ohjausta(hass, data, domain)" in _lahde("suojatut.py") and "starlink.lomake(ulos" in HALLINTA
            and "starlink.ohjaukset(self.hass)" in _lahde("suojatut.py") and "starlink.koskee(self.hass, tiedot)" in HALLINTA
            and "starlink.on_ohjaus(h, eid)" in _lahde("lahi.py"))


def _nettiyhteys():
    n, k = _moduuli("nettiyhteys"), _moduuli("yhteysketju")
    return ("upnp" in const.HALLINTA_KATALOGI and n.osoite("uuid:x_ip") and not n.osoite("uuid:x_wan_status") and k.LAHTEET == ("antenni", "reititin")
            and "nettiyhteys.piilossa(hass, eid)" in _lahde("vainha.py") and "nettiyhteys.koskee(self.hass, tiedot)" in HALLINTA
            and 't["yhteysketju"] = ketju' in _lahde("__init__.py") and "nettiyhteys.lomake(ulos" in HALLINTA)


TODISTEET = {
    "huonelammitys": lambda: _toiminnot("huonelammitys_tila", "huonelammitys_rele", "huonelammitys_huone", "huonelammitys_palaute"),
    "kuorma_katko": lambda: ("def palvelin_kuultu" in _lahde("kuormanhallinta.py") and "def _katko" in _lahde("kuormanhallinta.py")
                             and "kuorma_pois" in yaml.safe_load(_lahde("services.yaml")) and "kuorma.palvelin_kuultu()" in _lahde("__init__.py")),
    "kuorma_kello": lambda: 'self.a[virta_eid]["kello_epaselva"] = True' in _lahde("kuormanhallinta.py"),
    "vahti_viat": lambda: "def viat(" in _lahde("vahtiautomaatio.py") and '"viat": viat(' in _lahde("vahtiautomaatio_ha.py"),
    "latauskirja": lambda: _toiminnot("latauskirja_kuu", "latauskirja_aseta", "latauskirja_korjaus", "latauskirja_tuonti") and (POLKU / "latauskirja.py").exists(),
    "hintavarasto": lambda: _toiminnot("hinnat_aseta", "hinnat_tila", "ennuste_aseta") and (POLKU / "hintavarasto.py").exists(),
    "porssi_kotona": lambda: _toiminnot("porssi_saannot", "porssi_tila") and (POLKU / "porssiohjaus.py").exists() and (POLKU / "porssiohjaus_ha.py").exists(),
    "alylataus_kotona": lambda: (_toiminnot("alylataus_aseta", "porssi_tila") and '"lataus": self._alylataus_kuvaus()' in HALLINTA
                                 and (POLKU / "alylataus_asetus.py").exists()),
    "kone_kotona": lambda: _toiminnot("kone_ajastus", "kone_ajastus_tila") and (POLKU / "koneajastus.py").exists(),
    "polestar": _polestar,
    "starlink": _starlink,
    "nettiyhteys": _nettiyhteys,
    "laiteavain": lambda: (_toiminnot("lahi_laiteavain", "lahi_laiteavain_poista") and "LA.O_LAITE in request.headers" in _lahde("lahi.py")
                           and "hass.data[LAITEAVAIMET] = laiteavaimet" in _lahde("__init__.py") and 'request.query.get("luvut") == "1"' in _lahde("lahi.py")),
    "kotiloki": lambda: (_toiminnot("kotiloki") and "async def _kotiloki" in HALLINTA and "await kotiloki_ha.vastaus(self.hass, data, getattr(getattr(self, \"entry\", None), \"entry_id\", None))" in _lahde("__init__.py")
                         and (POLKU / "kotiloki.py").exists() and (POLKU / "kotiloki_ha.py").exists()),
    "ehdotus_vahti": lambda: (_toiminnot("ehdotus_vahti", "talo_asetus") and "def vahtitila" in _lahde("taloasetus_ha.py")
                              and (POLKU.parents[1] / "tests" / "aineisto" / "ehdotus_vahti.json").exists()),
    "ajokirja": lambda: (_toiminnot("ajokirja_aseta", "ajokirja_tila", "ajokirja_kayttoon", "ajokirja_kuu", "ajokirja_merkitse", "ajokirja_lukitse", "ajokirja_poista",
                                    "ajokirja_paikat_kielto") and (POLKU / "ajokirja.py").exists() and (POLKU / "ajokirja_ha.py").exists()),
    "ajokirja_paivaraha": lambda: _toiminnot("ajokirja_paivarahat", "ajokirja_paivaraha_vastaa") and (POLKU / "paivaraha.py").exists() and "ajokirja" in const.OMINAISUUDET,
    "vaihekoe": lambda: (_toiminnot("vaihe_koe", "vaihe_koe_tila", "vaihe_koe_keskeyta") and (POLKU / "vaihekoe.py").exists() and (POLKU / "vaihekoe_ha.py").exists()
                         and "vaihekoe_ha.palauta_kesken(hass)" in _lahde("__init__.py")),
}


def test_jokaisella_nimella_on_todiste_ja_se_pitaa():
    assert len(set(const.OMINAISUUDET)) == len(const.OMINAISUUDET)
    assert all(re.fullmatch(r"[a-z0-9_]{1,40}", n) for n in const.OMINAISUUDET)          # palvelin hyväksyy vain tämän muodon
    ilman = [n for n in const.OMINAISUUDET if n not in TODISTEET]
    assert ilman == [], f"nimi ilman todistetta: {ilman}"
    vaarat = [n for n in const.OMINAISUUDET if not TODISTEET[n]()]
    assert vaarat == [], f"nimi ilmoitetaan, mutta toiminto puuttuu: {vaarat}"


def test_julkaistut_nimet_eivat_katoa():
    """Nimeä ei poisteta: palvelin pitäisi kotia vanhana ja sulkisi toiminnon."""
    assert {"huonelammitys", "kuorma_katko", "kuorma_kello", "vahti_viat", "latauskirja", "hintavarasto", "polestar", "porssi_kotona", "alylataus_kotona", "kone_kotona", "vaihekoe", "ajokirja", "ajokirja_paivaraha", "ehdotus_vahti"} <= set(const.OMINAISUUDET)


def test_hallinta_numero_ei_nouse_ennen_kuin_139_on_julkaistu():
    assert const.HALLINTA_VERSIO == 138
    assert "kaynnistystila" not in const.HALLINTA_TOIMINNOT and "shelly_verkkokartta" not in const.HALLINTA_TOIMINNOT


def test_todiste_punertaa_kun_toiminto_puuttuu():
    assert _toiminnot("latauskirja_kuu") and not _toiminnot("latauskirja_kuu", "ei_ole_olemassa")


def test_kone_kotona_vasta_kun_siirto_on_rajattu():
    """1.188.0 jätti nimen pois (katselmuksen K1). 1.189.0:ssa siirto tehdään vain ennallaan olevaan automaatioon ja käyttäjän luvalla: nimen todiste
    vaatii ne testit, jotka vahtivat korjausta."""
    testit = (POLKU.parents[1] / "tests" / "test_koneajastus.py").read_text(encoding="utf-8")
    assert "kone_kotona" in const.OMINAISUUDET
    for nimi in ("test_hallinta_siirto_vain_ennallaan_olevaan_automaatioon", "test_ilman_lupaa_hetki_ei_siirry_ja_enimmaissiirto_rajaa", "test_kerros_kayttajan_muutos_raukaisee_saannon"):
        assert f"def {nimi}(" in testit, nimi
