"""🔄 Itsepäivitys ilman HACSia (HALLINTA 65, 1.86.0): tarkistukset, zip-slip, tuontitesti, atominen vaihto, palautus,
vahvistus ja hallintatoiminnot. Ei HA:ta: tiedostojärjestelmä on tmp_path, verkko korvataan."""
import asyncio
import hashlib
import importlib.util
import io
import json
import pathlib
import pytest
import sys
import time
import types
import zipfile

import pytest

from test_silta import hallinta

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("klevra.itsepaivitys", POLKU / "itsepaivitys.py")
I = importlib.util.module_from_spec(spec)
sys.modules["klevra.itsepaivitys"] = I
spec.loader.exec_module(I)


def paketti(versio="1.86.0", domain="klevra", lisa=None, init="X = 1\n"):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("klevra/manifest.json", json.dumps({"domain": domain, "version": versio}))
        z.writestr("klevra/__init__.py", init)
        z.writestr("klevra/const.py", "C = 1\n")
        z.writestr("klevra/hallinta.py", "H = 1\n")
        for n, d in (lisa or {}).items():
            z.writestr(n, d)
    return b.getvalue()


def sha(d):
    return hashlib.sha256(d).hexdigest()


def asennettu(cc, versio):
    k = cc / "klevra"
    k.mkdir(parents=True)
    (k / "manifest.json").write_text(json.dumps({"domain": "klevra", "version": versio}))
    (k / "__init__.py").write_text("")
    return k


def test_osoite_vain_tama_repo_ja_tagi():
    # 🔁 Repon siirto: uusi osoite ensin, vanha toisena; muuta osoitetta ei ole
    assert I.urlit("1.86.0") == [
        "https://github.com/R7media/klevra-homeassistant/releases/download/v1.86.0/klevra-1.86.0.zip",
        "https://github.com/nikokuikka-sys/klevra-homeassistant/releases/download/v1.86.0/klevra-1.86.0.zip"]
    assert I.url("1.86.0") == I.urlit("1.86.0")[0]


@pytest.mark.parametrize("versio,s,syy", [
    ("1.86", "a" * 64, "versio_ei_kelpaa"), ("1.86.0/../x", "a" * 64, "versio_ei_kelpaa"), ("main", "a" * 64, "versio_ei_kelpaa"),
    ("1.86.0", "", "tiiviste_ei_kelpaa"), ("1.86.0", "g" * 64, "tiiviste_ei_kelpaa"),
    ("1.85.1", "a" * 64, "versio_ei_uudempi"), ("1.80.0", "a" * 64, "versio_ei_uudempi")])
def test_pyynnon_tarkistus(versio, s, syy):
    with pytest.raises(I.EiKelpaa, match=syy):
        I.tarkista_pyynto(versio, s, "1.85.1")
    assert I.tarkista_pyynto("1.86.0", "A" * 64, "1.85.1") == ("1.86.0", "a" * 64)


def test_tiiviste_ja_koko():
    d = paketti()
    I.tarkista_tiiviste(d, sha(d))
    with pytest.raises(I.EiKelpaa, match="tiiviste_ei_tasmaa"):
        I.tarkista_tiiviste(d, "0" * 64)
    with pytest.raises(I.EiKelpaa, match="paketti_liian_suuri"):
        I.tarkista_tiiviste(b"x" * (I.MAX_TAVUA + 1), "0" * 64)


@pytest.mark.parametrize("nimi", ["../ulos.py", "/etc/passwd", "klevra/../../ulos", "toinen/x.py", "klevra\\..\\x"])
def test_zip_slip_ja_vieraat_polut_hylataan(tmp_path, nimi):
    with pytest.raises(I.EiKelpaa, match="paketti_ei_kelpaa"):
        I.pura(paketti(lisa={nimi: "x"}), tmp_path / "uusi")
    assert not (tmp_path / "ulos.py").exists()


def test_symlinkki_hylataan(tmp_path):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        i = zipfile.ZipInfo("klevra/linkki")
        i.external_attr = (0o120777 << 16)
        z.writestr(i, "/etc/passwd")
    with pytest.raises(I.EiKelpaa, match="paketti_ei_kelpaa"):
        I.pura(b.getvalue(), tmp_path / "uusi")


def test_paketin_manifest_ja_tuontitesti(tmp_path):
    uusi = I.pura(paketti(), tmp_path / "uusi")
    I.tarkista_paketti(uusi, "1.86.0")
    with pytest.raises(I.EiKelpaa, match="paketti_vaara_versio"):
        I.tarkista_paketti(uusi, "1.87.0")
    I.tuontitesti(uusi.parent)
    rikki = I.pura(paketti(init="def (:\n"), tmp_path / "rikki")
    with pytest.raises(I.EiKelpaa, match="tuontitesti_epaonnistui"):
        I.tuontitesti(rikki.parent)
    toinen = I.pura(paketti(domain="muu"), tmp_path / "toinen")
    with pytest.raises(I.EiKelpaa, match="paketti_vaara_versio"):
        I.tarkista_paketti(toinen, "1.86.0")


def test_vaihto_varakopio_custom_componentsin_ulkopuolelle(tmp_path):
    cc, tyo = tmp_path / "custom_components", tmp_path / ".klevra_paivitys"
    asennettu(cc, "1.85.1")
    uusi = I.pura(paketti(), tyo / "uusi")
    I.vaihda(cc, uusi, tyo)
    assert json.loads((cc / "klevra" / "manifest.json").read_text())["version"] == "1.86.0"
    assert json.loads((tyo / "vanha" / "klevra" / "manifest.json").read_text())["version"] == "1.85.1"
    # 🔴 custom_componentsissa vain klevra: HA lataisi minkä tahansa muun manifestillisen kansion (myös pisteellä alkavan)
    assert [p.name for p in cc.iterdir()] == ["klevra"]


def test_atominen_vaihto_kaytossa_linuxissa_eika_klevra_puutu(tmp_path, monkeypatch):
    cc, tyo = tmp_path / "custom_components", tmp_path / ".klevra_paivitys"
    asennettu(cc, "1.85.1")
    uusi = I.pura(paketti(), tyo / "uusi")
    kutsut, alkup = [], I.os.replace

    def seuraa(a, b):
        assert (cc / "klevra").exists()          # 🔴 klevra ei puutu yhdenkään siirron aikana
        kutsut.append((pathlib.Path(a), pathlib.Path(b)))
        return alkup(a, b)
    monkeypatch.setattr(I.os, "replace", seuraa)
    I.vaihda(cc, uusi, tyo)
    assert json.loads((cc / "klevra" / "manifest.json").read_text())["version"] == "1.86.0"
    assert json.loads((tyo / "vanha" / "klevra" / "manifest.json").read_text())["version"] == "1.85.1"
    if I._RENAMEAT2.get(I.platform.machine().lower()) and I.sys.platform.startswith("linux"):
        assert kutsut == [(uusi, tyo / "vanha" / "klevra")]   # vain varakopion siirto; itse vaihto renameat2:lla
    assert I.palauta(cc, tyo) == "1.85.1" and (cc / "klevra").exists()


def test_vaihto_ilman_atomista_tukea_varatapa(tmp_path, monkeypatch):
    monkeypatch.setattr(I, "vaihda_atomisesti", lambda a, b: False)
    cc, tyo = tmp_path / "custom_components", tmp_path / ".klevra_paivitys"
    asennettu(cc, "1.85.1")
    I.vaihda(cc, I.pura(paketti(), tyo / "uusi"), tyo)
    assert json.loads((cc / "klevra" / "manifest.json").read_text())["version"] == "1.86.0"
    assert json.loads((tyo / "vanha" / "klevra" / "manifest.json").read_text())["version"] == "1.85.1"


def test_atominen_tuntematon_alusta_ei_kaytossa(monkeypatch, tmp_path):
    monkeypatch.setattr(I.platform, "machine", lambda: "riscv64")
    assert I.vaihda_atomisesti(tmp_path, tmp_path) is False


def test_vaihto_epaonnistuu_vanha_palaa(tmp_path, monkeypatch):
    cc, tyo = tmp_path / "custom_components", tmp_path / ".klevra_paivitys"
    asennettu(cc, "1.85.1")
    uusi = I.pura(paketti(), tyo / "uusi")
    alkup = I.os.replace

    def rikki(a, b):
        if pathlib.Path(a) == uusi:
            raise OSError("levy")
        return alkup(a, b)
    monkeypatch.setattr(I.os, "replace", rikki)
    with pytest.raises(OSError):
        I.vaihda(cc, uusi, tyo)
    assert json.loads((cc / "klevra" / "manifest.json").read_text())["version"] == "1.85.1"


def test_palautus_ja_merkki(tmp_path):
    cc, tyo = tmp_path / "custom_components", tmp_path / ".klevra_paivitys"
    asennettu(cc, "1.85.1")
    I.vaihda(cc, I.pura(paketti(), tyo / "uusi"), tyo)
    I.kirjoita_merkki(tyo, "1.86.0", "1.85.1", nyt=1000)
    assert I.tuore_paivitys(tyo, "1.86.0", nyt=1000 + 60) and not I.tuore_paivitys(tyo, "1.86.0", nyt=1000 + I.TUORE_S + 1)
    assert not I.tuore_paivitys(tyo, "1.85.1", nyt=1060)
    assert I.palauta(cc, tyo) == "1.85.1"
    assert json.loads((cc / "klevra" / "manifest.json").read_text())["version"] == "1.85.1"
    assert (tyo / "hylatty" / "klevra" / "manifest.json").exists()
    assert I.vahvista(tyo) and I.lue_merkki(tyo) is None
    with pytest.raises(I.EiKelpaa, match="ei_edellista_versiota"):
        I.palauta(cc, tmp_path / "tyhja")


# ── Hallintatoiminnot ────────────────────────────────────────────────────────

class _Virta:
    """🔴 Kuten aiohttp:n StreamReader: read(n) antaa vain puskurissa olevan palan (HA:n aiohttp 3.13: 16 384 tavua),
    ei n tavua. Vanha valevastaus palautti koko paketin yhdellä read(n):llä, ja siksi #702 ei näkynyt testeissä."""
    PALA = 16384

    def __init__(self, data):
        self._d, self._i = data, 0

    async def read(self, n=-1):
        pala = self._d[self._i:self._i + min(self.PALA, len(self._d) if n < 0 else n)]
        self._i += len(pala)
        return pala

    async def iter_chunked(self, n):
        while self._i < len(self._d):
            pala = self._d[self._i:self._i + min(n, self.PALA)]
            self._i += len(pala)
            yield pala


class _Vastaus:
    def __init__(self, status, data, content_length=None):
        self.status, self.content_length = status, content_length
        self.content = _Virta(data)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def _h(tmp_path, monkeypatch, data, status=200, content_length=None):
    haetut = []

    class _Istunto:
        def get(self, url, timeout=None):
            haetut.append(url)
            return _Vastaus(status, data, content_length)
    ha = types.ModuleType("homeassistant.helpers.aiohttp_client")
    ha.async_get_clientsession = lambda hass: _Istunto()
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.aiohttp_client", ha)
    monkeypatch.setitem(sys.modules, "klevra.itsepaivitys", I)

    async def executor(f, *a):
        return f(*a)
    hass = types.SimpleNamespace(data={}, states=types.SimpleNamespace(async_all=lambda *_: []), config=types.SimpleNamespace(components=set(), path=lambda *p: str(tmp_path.joinpath(*p))),
                                 async_add_executor_job=executor)
    h = hallinta.Hallinta(hass)
    kaynnistykset = []

    def kaynnista():
        kaynnistykset.append(1)
        return {"kaynnistyy_s": 5}
    h._kaynnista_heti = kaynnista
    monkeypatch.setattr(I, "tuontitesti", lambda juuri: None)
    return h, haetut, kaynnistykset


def test_itsepaivita_lataa_vain_rakennetusta_osoitteesta_ja_kaynnistaa(tmp_path, monkeypatch):
    asennettu(tmp_path / "custom_components", hallinta.LISAOSA_VERSIO if hasattr(hallinta, "LISAOSA_VERSIO") else "1.85.1")
    d = paketti("9.0.0")
    h, haetut, k = _h(tmp_path, monkeypatch, d)
    r = asyncio.run(h._itsepaivita({"versio": "9.0.0", "sha256": sha(d), "url": "https://paha.example/x.zip"}))
    assert r["paivitetty"] == "9.0.0" and k == [1]
    assert haetut == [I.url("9.0.0")]                                      # 🔴 palvelimen url-kenttä ohitetaan (uusi osoite vastasi 200: vanhaa ei kysytä)
    assert I.lue_merkki(tmp_path / ".klevra_paivitys")["versio"] == "9.0.0"


def test_itsepaivita_lukee_paloina_tulevan_paketin_loppuun(tmp_path, monkeypatch):
    """🔴 #702 (Niko 17.12.2026): 603 kt:n paketti tulee paloina. Vain ensimmäisen palan lukeminen → tiiviste_ei_tasmaa."""
    asennettu(tmp_path / "custom_components", "1.85.1")
    d = paketti("9.0.0", lisa={"klevra/iso.bin": bytes(range(256)) * 400})   # ~100 kt pakkaamatonta → useita paloja
    assert len(d) > 3 * _Virta.PALA
    h, _, k = _h(tmp_path, monkeypatch, d)
    r = asyncio.run(h._itsepaivita({"versio": "9.0.0", "sha256": sha(d)}))
    assert r["paivitetty"] == "9.0.0" and k == [1]


def test_itsepaivita_ilmoitettu_liian_suuri_koko_hylataan_ennen_lukua(tmp_path, monkeypatch):
    asennettu(tmp_path / "custom_components", "1.85.1")
    d = paketti("9.0.0")
    h, _, k = _h(tmp_path, monkeypatch, d, content_length=I.MAX_TAVUA + 1)
    with pytest.raises(hallinta.Hylatty, match="paketti_liian_suuri"):
        asyncio.run(h._itsepaivita({"versio": "9.0.0", "sha256": sha(d)}))
    assert k == []


def test_lue_kokonaan_kokoraja():
    with pytest.raises(I.EiKelpaa, match="paketti_liian_suuri"):
        asyncio.run(I.lue_kokonaan(_Virta(b"x" * 50000), max_tavua=40000))
    assert asyncio.run(I.lue_kokonaan(_Virta(b"x" * 50000), max_tavua=50000)) == b"x" * 50000


def test_itsepaivita_vaara_tiiviste_ei_muuta_mitaan(tmp_path, monkeypatch):
    asennettu(tmp_path / "custom_components", "1.85.1")
    d = paketti("9.0.0")
    h, _, k = _h(tmp_path, monkeypatch, d)
    with pytest.raises(hallinta.Hylatty, match="tiiviste_ei_tasmaa"):
        asyncio.run(h._itsepaivita({"versio": "9.0.0", "sha256": "0" * 64}))
    assert json.loads((tmp_path / "custom_components" / "klevra" / "manifest.json").read_text())["version"] == "1.85.1" and k == []


def test_itsepaivita_palauta_toiminto(tmp_path, monkeypatch):
    cc, tyo = tmp_path / "custom_components", tmp_path / ".klevra_paivitys"
    asennettu(cc, "1.85.1")
    I.vaihda(cc, I.pura(paketti(), tyo / "uusi"), tyo)
    h, _, k = _h(tmp_path, monkeypatch, b"")
    assert asyncio.run(h._itsepaivita_palauta({}))["palautettu"] == "1.85.1" and k == [1]


def test_toiminnot_ja_versio():
    from test_silta import const
    assert const.HALLINTA_VERSIO >= 65
    assert {"itsepaivita", "itsepaivita_palauta"} <= set(const.HALLINTA_TOIMINNOT)


def test_init_vahvistaa_ja_palauttaa_vain_tuoreen_paivityksen_kaatuessa():
    s = (POLKU / "__init__.py").read_text()
    kaare = s[s.index("async def async_setup_entry(hass, entry):"):s.index("async def _async_setup_entry_sisus(hass, entry):")]
    assert "tulos = await _async_setup_entry_sisus(hass, entry)" in kaare
    assert "except (ConfigEntryNotReady, ConfigEntryAuthFailed):\n        await merkitse()\n        raise\n" in kaare           # verkko ei palauta mitään
    assert kaare.index("I.tuore_paivitys") < kaare.index("I.palauta") < kaare.index('"homeassistant", "restart"')
    assert kaare.rstrip().endswith("return tulos") and "await hass.async_add_executor_job(I.vahvista, tyo)\n    return tulos" in kaare


def _h_osoitteittain(tmp_path, monkeypatch, data, tilat):
    """Kuten _h, mutta HTTP-tila osoitteen mukaan: {osoite: status}; puuttuva = 404."""
    haetut = []

    class _Istunto:
        def get(self, url, timeout=None):
            haetut.append(url)
            st = tilat.get(url, 404)
            if st == "verkko":
                raise OSError("ei yhteyttä")
            return _Vastaus(st, data, None)
    ha = types.ModuleType("homeassistant.helpers.aiohttp_client")
    ha.async_get_clientsession = lambda hass: _Istunto()
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.aiohttp_client", ha)
    monkeypatch.setitem(sys.modules, "klevra.itsepaivitys", I)

    async def executor(f, *a):
        return f(*a)
    hass = types.SimpleNamespace(data={}, states=types.SimpleNamespace(async_all=lambda *_: []), config=types.SimpleNamespace(components=set(), path=lambda *p: str(tmp_path.joinpath(*p))),
                                 async_add_executor_job=executor)
    h = hallinta.Hallinta(hass)
    kaynnistykset = []

    def kaynnista():
        kaynnistykset.append(1)
        return {"kaynnistyy_s": 5}
    h._kaynnista_heti = kaynnista
    monkeypatch.setattr(I, "tuontitesti", lambda juuri: None)
    return h, haetut, kaynnistykset


def test_itsepaivita_uusi_osoite_404_ennen_siirtoa_vanha_toimii(tmp_path, monkeypatch):
    """🔁 Ennen repon siirtoa uusi osoite antaa 404: ladataan vanhasta."""
    asennettu(tmp_path / "custom_components", "1.85.1")
    d = paketti("9.0.0")
    u, v = I.urlit("9.0.0")
    h, haetut, k = _h_osoitteittain(tmp_path, monkeypatch, d, {v: 200})
    r = asyncio.run(h._itsepaivita({"versio": "9.0.0", "sha256": sha(d)}))
    assert r["paivitetty"] == "9.0.0" and haetut == [u, v] and k == [1]


def test_itsepaivita_verkkovirhe_uudessa_osoitteessa_kokeilee_vanhan(tmp_path, monkeypatch):
    asennettu(tmp_path / "custom_components", "1.85.1")
    d = paketti("9.0.0")
    u, v = I.urlit("9.0.0")
    h, haetut, k = _h_osoitteittain(tmp_path, monkeypatch, d, {u: "verkko", v: 200})
    r = asyncio.run(h._itsepaivita({"versio": "9.0.0", "sha256": sha(d)}))
    assert r["paivitetty"] == "9.0.0" and haetut == [u, v]


def test_itsepaivita_kumpikaan_osoite_ei_vastaa_ei_muutoksia(tmp_path, monkeypatch):
    asennettu(tmp_path / "custom_components", "1.85.1")
    d = paketti("9.0.0")
    h, haetut, k = _h_osoitteittain(tmp_path, monkeypatch, d, {})
    with pytest.raises(hallinta.Hylatty) as e:
        asyncio.run(h._itsepaivita({"versio": "9.0.0", "sha256": sha(d)}))
    assert str(e.value) == "paketti_ei_saatavilla" and e.value.tiedot == {"status": 404} and len(haetut) == 2 and k == []


def test_palautuksen_aika_alkaa_uuden_version_ensimmaisesta_kaynnistyksesta(tmp_path):
    """🔴 Home Assistant käynnistyi vasta tuntien päästä vaihdosta (este tai sähkökatko): automaattinen palautus on yhä päällä."""
    I.kirjoita_merkki(tmp_path, "9.0.0", "8.0.0", 1000)
    I.merkitse_kaynnistys(tmp_path, "8.0.0", 90000)                          # vanha koodi ladattiin uudelleen: ei vaikutusta
    assert not I.tuore_paivitys(tmp_path, "9.0.0", 90000)
    I.merkitse_kaynnistys(tmp_path, "9.0.0", 90000)
    assert I.tuore_paivitys(tmp_path, "9.0.0", 90000) and I.lue_merkki(tmp_path)["edellinen"] == "8.0.0"
    I.merkitse_kaynnistys(tmp_path, "9.0.0", 90000 + 3600)                   # vain ensimmäinen: aikaraja ei veny loputtomiin
    assert not I.tuore_paivitys(tmp_path, "9.0.0", 90000 + 3600)
    I.virkista_merkki(tmp_path, 90000 + 3600)
    I.merkitse_kaynnistys(tmp_path, "9.0.0", 90000 + 7200)
    assert not I.tuore_paivitys(tmp_path, "9.0.0", 90000 + 7200)


def test_merkin_virkistys_siirtaa_vain_ajan(tmp_path):
    """Uudelleenkäynnistys voi odottaa toista asennusta tunnin: palautuksen 30 min alkaa vasta käynnistyksestä."""
    I.virkista_merkki(tmp_path, 9000)
    assert I.lue_merkki(tmp_path) is None                                    # ei merkkiä → ei luoda sellaista
    I.kirjoita_merkki(tmp_path, "9.0.0", "8.0.0", 1000)
    assert not I.tuore_paivitys(tmp_path, "9.0.0", 1000 + 3600)
    I.virkista_merkki(tmp_path, 1000 + 3500)
    assert I.tuore_paivitys(tmp_path, "9.0.0", 1000 + 3600) and I.lue_merkki(tmp_path)["edellinen"] == "8.0.0"
