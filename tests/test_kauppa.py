"""🛍 Sovelluskauppa (Niko 17.12.2026 klo 00.05: «Pystyykö näitä sovelluksia selaamaan myös Klevra-sovelluksen kautta?»).
Supervisor korvataan testiasiakkaalla; aiohasupervisorin mallit kevyillä kopioilla."""
import asyncio
import sys
import types

from test_silta import _lataa, hallinta

K = _lataa("kauppa")

# aiohasupervisor.models: vain AddonBoot ja AddonsOptions (oikeassa HA:ssa kirjasto on aina mukana).
# 🔴 Muut testit (test_etayhteys.py) korvaavat saman moduulin keruuvaiheessa: nimet lisätään ajon aikana, ei korvata.
def _mallit():
    sys.modules.setdefault("aiohasupervisor", types.ModuleType("aiohasupervisor"))
    m = sys.modules.setdefault("aiohasupervisor.models", types.ModuleType("aiohasupervisor.models"))
    m.AddonBoot = types.SimpleNamespace(AUTO="auto", MANUAL="manual")
    m.AddonsOptions = lambda **kw: dict(kw)


def lisa(slug, repo, nimi, kuvaus="", asennettu=False, **x):
    return {"slug": slug, "repository": repo, "name": nimi, "description": kuvaus, "installed": asennettu, "version": x.get("version"),
            "version_latest": x.get("uusin", "1.0"), "icon": True, "advanced": False, "available": True,
            "update_available": x.get("paivitys", False), "rating": x.get("rating", 5), "long_description": x.get("readme"),
            "ingress": x.get("ingress", False), "full_access": False, "signed": False, "url": "https://example.invalid"}


KAUPPA = [
    lisa("core_mosquitto", "core", "Mosquitto broker", "MQTT", asennettu=True, version="6.4"),
    lisa("core_samba", "core", "Samba share"),
    lisa("core_letsencrypt", "core", "Let's Encrypt"),
    lisa("a0d7b954_spotify", "a0d7b954", "Spotify Connect", "Spotify Connect -kaiutin", rating=3, readme="# Spotify\n\n![kuva](x.png)\n\nKäyttö"),
    lisa("d5369777_music_assistant", "d5369777", "Music Assistant", "Musiikki", rating=5),
    lisa("f00baa12_music_assistant", "f00baa12", "Music Assistant (kopio)", "Väärennös", rating=1),
    lisa("klevra", "local", "Klevra"),
]


class Asiakas:
    def __init__(self):
        self.kutsut = []
        self.asennetut = {"core_mosquitto": "started"}
        c = self

        class Store:
            async def addons_list(self):
                return [dict(a, installed=a["slug"] in c.asennetut) for a in KAUPPA]

            async def repositories_list(self):
                return [{"slug": "core", "name": "Official add-ons", "url": "https://github.com/home-assistant/addons"},
                        {"slug": "a0d7b954", "name": "Home Assistant Community Add-ons", "url": "https://github.com/hassio-addons/repository"},
                        {"slug": "d5369777", "name": "Music Assistant", "url": "https://github.com/music-assistant/home-assistant-addon/"},
                        {"slug": "f00baa12", "name": "Joku muu", "url": "https://github.com/joku/music_assistant"}]

            async def addon_info(self, slug):
                a = next(x for x in KAUPPA if x["slug"] == slug)
                return dict(a, installed=slug in c.asennetut)

            async def install_addon(self, slug):
                c.kutsut.append(("asenna", slug)); c.asennetut[slug] = "stopped"

        class Addons:
            async def list(self):
                return [{"slug": s, "state": t} for s, t in c.asennetut.items()]

            async def addon_info(self, slug):
                return {"slug": slug, "state": c.asennetut[slug], "boot": "auto", "watchdog": True, "options": {"logins": [], "anonymous": False}}

            async def start_addon(self, slug):
                c.kutsut.append(("kaynnista", slug)); c.asennetut[slug] = "started"

            async def stop_addon(self, slug):
                c.kutsut.append(("pysayta", slug)); c.asennetut[slug] = "stopped"

            async def set_addon_options(self, slug, o):
                c.kutsut.append(("asetus", slug, o))

        self.store, self.addons = Store(), Addons()


def aja(f, tiedot, c):
    _mallit()
    return asyncio.run(getattr(K, f)(None, tiedot, c=c))


def test_ryhmat_haku_ja_jarjestys():
    c = Asiakas()
    t = aja("kauppa", {}, c)
    assert t["yhteensa"] == 6 and "klevra" not in [r["slug"] for r in t["kauppa"]]        # oma silta ei näy
    slugit = [r["slug"] for r in t["kauppa"]]
    assert slugit[0] == "core_mosquitto"                                                          # asennetut ensin
    r = {x["slug"]: x for x in t["kauppa"]}
    assert r["core_samba"]["ryhma"] == "suositellut" and r["core_letsencrypt"]["ryhma"] == "viralliset"
    assert r["a0d7b954_spotify"]["ryhma"] == "yhteiso" and r["a0d7b954_spotify"]["repo_nimi"] == "Home Assistant Community Add-ons"
    assert r["core_mosquitto"]["tila"] == "started" and r["core_samba"]["tila"] is None
    assert [x["slug"] for x in aja("kauppa", {"haku": "SPOTIFY"}, c)["kauppa"]] == ["a0d7b954_spotify"]
    assert [x["slug"] for x in aja("kauppa", {"ryhma": "asennetut"}, c)["kauppa"]] == ["core_mosquitto"]
    assert [x["slug"] for x in aja("kauppa", {"ryhma": "yhteiso"}, c)["kauppa"]] == ["f00baa12_music_assistant", "a0d7b954_spotify"]


def test_yhteison_sovellus_vain_vahvistettuna():
    c = Asiakas()
    try:
        aja("asenna", {"slug": "a0d7b954_spotify"}, c)
        assert False
    except K.KauppaVirhe as e:
        assert str(e) == "vahvistus_tarvitaan" and e.tiedot["luokitus"] == 3
    for huono in ("kyllä", 1, "true"):
        try:
            aja("asenna", {"slug": "a0d7b954_spotify", "vahvistettu": huono}, c)
            assert False
        except K.KauppaVirhe:
            pass
    assert c.kutsut == []
    t = aja("asenna", {"slug": "a0d7b954_spotify", "vahvistettu": True}, c)["sovellus"]
    assert t["asennettiin"] and c.kutsut[0] == ("asenna", "a0d7b954_spotify") and c.kutsut[-1] == ("kaynnista", "a0d7b954_spotify")
    assert ("asetus", "a0d7b954_spotify", {"boot": "auto"}) in c.kutsut


def test_viralliset_ja_suositellut_suoraan():
    c = Asiakas()
    assert aja("asenna", {"slug": "core_letsencrypt"}, c)["sovellus"]["asennettiin"] and aja("asenna", {"slug": "core_samba"}, c)["sovellus"]["asennettiin"]


def test_tiedot_readme_ja_luokitus():
    t = aja("tiedot", {"slug": "a0d7b954_spotify"}, Asiakas())["sovellus"]
    assert t["luokitus"] == 3 and t["ryhma"] == "yhteiso" and "![" not in t["readme"] and t["readme"].startswith("# Spotify")
    assert t["asetukset_url"] == "/hassio/addon/a0d7b954_spotify/config"
    m = aja("tiedot", {"slug": "core_mosquitto"}, Asiakas())["sovellus"]
    assert m["tila"] == "started" and m["automaattinen"] is True and m["asetukset"] == ["anonymous", "logins"]
    pitka = K.tiivista("a\n\n" + "x" * 5000)
    assert len(pitka) <= K.README_MAX + 3 and pitka.endswith("…")


def test_kaynnistys_vain_asennetulle_ja_slug_tarkistetaan():
    c = Asiakas()
    assert aja("pysayta", {"slug": "core_mosquitto"}, c)["sovellus"]["tila"] == "stopped"
    assert aja("kaynnistys_auto", {"slug": "core_mosquitto", "auto": False}, c)["sovellus"]["automaattinen"] is False
    assert ("asetus", "core_mosquitto", {"boot": "manual"}) in c.kutsut
    for f, t, syy in (("kaynnista", {"slug": "core_samba"}, "sovellus_ei_asennettu"), ("kaynnista", {"slug": "../x"}, "sovellus_ei_kelpaa"),
                      ("kaynnista", {"slug": "klevra"}, "sovellus_ei_kelpaa"), ("kaynnistys_auto", {"slug": "core_mosquitto", "auto": "joo"}, "asetus_ei_kelpaa")):
        try:
            aja(f, t, c)
            assert False, (f, t)
        except K.KauppaVirhe as e:
            assert str(e) == syy


def test_hallinta_muuntaa_syyn():
    from test_silta import const

    assert {"kauppa", "sovellus_tiedot", "sovellus_asenna", "sovellus_kaynnista", "sovellus_pysayta", "sovellus_kaynnistys_auto"} <= set(const.HALLINTA_TOIMINNOT)
    assert const.HALLINTA_VERSIO >= 51
    h = hallinta.Hallinta(types.SimpleNamespace(config=types.SimpleNamespace(components=set())))
    ok, t = asyncio.run(h.suorita("kauppa", {}))
    assert not ok and t["syy"] == "ei_supervisoria"


def test_music_assistant_suositeltu_vain_oikeasta_reposta():
    """⭐ Niko 17.12.2026: Music Assistant Klevran suosittelemaksi. Sama nimi vieraasta reposta on yhteisön sovellus."""
    c = Asiakas()
    r = {x["slug"]: x for x in aja("kauppa", {}, c)["kauppa"]}
    assert r["d5369777_music_assistant"]["ryhma"] == "suositellut" and r["f00baa12_music_assistant"]["ryhma"] == "yhteiso"
    assert aja("asenna", {"slug": "d5369777_music_assistant"}, c)["sovellus"]["asennettiin"]      # suoraan, ilman vahvistusta
    try:
        aja("asenna", {"slug": "f00baa12_music_assistant"}, c)
        assert False
    except K.KauppaVirhe as e:
        assert str(e) == "vahvistus_tarvitaan"
    assert aja("tiedot", {"slug": "d5369777_music_assistant"}, c)["sovellus"]["ryhma"] == "suositellut"
