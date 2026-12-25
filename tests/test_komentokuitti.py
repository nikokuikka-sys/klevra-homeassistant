"""📬 Komento täsmälleen kerran: toistunut tunnus, viivästynyt vanha komento ja kuitit."""
import importlib.util
import pathlib
import re
import types

_J = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
_s = importlib.util.spec_from_file_location("komentokuitti", _J / "komentokuitti.py")
K = importlib.util.module_from_spec(_s)
_s.loader.exec_module(K)
INIT = (_J / "__init__.py").read_text(encoding="utf-8")


def k(tunnus, palvelu="switch.turn_on", jarj=1, entiteetti="switch.rele"):
    return {"tunnus": tunnus, "palvelu": palvelu, "jarj": jarj, "entiteetti": entiteetti}


def test_sama_tunnus_ajetaan_kerran():
    m = K.Komentomuisti()
    assert [m.ajetaanko(k("1-1")), m.ajetaanko(k("1-1")), m.ajetaanko(k("1-2", jarj=2))] == [True, False, True]


def test_viivastynyt_vanha_ei_kumoa_uudempaa():
    m = K.Komentomuisti()
    assert m.ajetaanko(k("2-9", "switch.turn_off", 9))
    assert not m.ajetaanko(k("1-5", "switch.turn_on", 5))
    assert m.ajetaanko(k("3-5", "switch.turn_on", 5, "switch.toinen"))
    assert m.ajetaanko(k("4-5", "climate.set_temperature", 5, "climate.sali")) and m.ajetaanko(k("5-4", "climate.set_hvac_mode", 4, "climate.sali"))
    assert m.ajetaanko(k("6-9", "lock.lock", 9, "lock.ovi")) and not m.ajetaanko(k("7-8", "lock.unlock", 8, "lock.ovi"))
    assert m.ajetaanko(k("8-9", "cover.close_cover", 9, "cover.x")) and not m.ajetaanko(k("9-8", "cover.open_cover", 8, "cover.x"))


def test_vanha_palvelin_kuten_ennen():
    m = K.Komentomuisti()
    vanha = {"palvelu": "switch.toggle", "entiteetti": "switch.rele", "tiedot": {}}
    assert m.ajetaanko(vanha) and m.ajetaanko(vanha)
    q = K.Kuitit()
    q.lisaa(vanha)
    assert q.ota() == []


def test_arka_komento_ei_aja_myohassa():
    t = [100.0]
    m = K.Matka(kello=lambda: t[0])
    palvelin = 1_800_000_000.0                                    # eri kello kuin kodissa
    assert m.viive({"aika_ms": palvelin * 1000}) == 0
    t[0] += 60
    assert abs(m.viive({"aika_ms": (palvelin + 59.5) * 1000}) - 0.5) < 0.01
    t[0] += 60
    v = m.viive({"aika_ms": (palvelin + 95) * 1000})              # vastaus viipyi 25 s
    assert abs(v - 25) < 0.01
    ovi, valo = {**k("1-1", "lock.unlock"), "arka": True}, k("1-2")
    assert K.liian_myohassa(ovi, v) and not K.liian_myohassa(ovi, 0.5) and not K.liian_myohassa(valo, v)
    assert m.viive({}) == 0 and m.viive({"aika_ms": "x"}) == 0    # vanha palvelin


def test_kuitti_lahtee_kunnes_palvelin_vastasi():
    q = K.Kuitit()
    for i in range(K.KUITTEJA + 5):
        q.lisaa(k(f"{i}-1"))
    era = q.ota()
    assert len(era) == K.KUITTEJA and q.ota() == era
    q.perilla(era)
    assert q.ota() == [f"{i}-1" for i in range(K.KUITTEJA, K.KUITTEJA + 5)]


def test_muisti_on_rajattu_ja_yhteinen():
    hass = types.SimpleNamespace(data={})
    m = K.muisti(hass)
    assert K.muisti(hass) is m and re.fullmatch(r"[0-9a-f]{32}", m.istunto) and K.Komentomuisti().istunto != m.istunto
    for i in range(K.MUISTI + 50):
        m.ajetaanko(k(f"{i}-1", entiteetti=f"switch.x{i}"))
    assert len(m._nahdyt) == K.MUISTI and len(m._uusin) == K.MUISTI


def test_silta_kuittaa_ja_kysyy_muistilta():
    osa = INIT[INIT.index("async def _kasittele"):][:1300]
    assert osa.index("self._kuitit.lisaa(komento)") < osa.index(".ajetaanko(komento)") < osa.index("self._aja_komento(komento)")
    assert INIT.count("await self._aja_komento(") == 1
    assert osa.index("viive = self._matka.viive(data)") < osa.index("komentokuitti.liian_myohassa(komento, viive)") < osa.index("elif komentokuitti.muisti")
    posti = INIT[INIT.index("async def _posti"):INIT.index("async def _kasittele")]
    assert '"komento_kuitit": kuitit' in posti and re.search(r"if vastaus\.status == 200:[^\n]*\n\s+self\._kuitit\.perilla\(kuitit\)", posti)
    assert 't["komentokuitti"] = komentokuitti.muisti(hass).istunto' in INIT
