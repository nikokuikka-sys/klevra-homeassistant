"""🪵 HALLINTA 103 ha_historia (Kehittäjäloki, Niko 20.12.2026): puhtaat osat, rekisteröinti ja rajat."""
import importlib.util
import pathlib
from datetime import datetime, timezone

JUURI = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra"
spec = importlib.util.spec_from_file_location("kehittajahistoria", JUURI / "kehittajahistoria.py")
K = importlib.util.module_from_spec(spec)
spec.loader.exec_module(K)
NYT = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
T0 = NYT.timestamp()


def test_entiteetit_kelvolliset_uniikit_ja_enintaan_50():
    assert K.entiteetit(["light.a", "light.a", "Light.B", "x", "", None, 5, "binary_sensor.liike_1"]) == ["light.a", "binary_sensor.liike_1"]
    assert len(K.entiteetit([f"sensor.e{i}" for i in range(80)])) == 50 and K.entiteetit("light.a") == [] and K.entiteetit(None) == []


def test_aikavali_rajataan_sailytykseen_ja_14_vrk_ja_kerrotaan():
    a, l, rajattu, pv = K.rajaa(T0 - 20 * 86400, T0, NYT, 10)
    assert rajattu and pv == 10.0 and abs(a.timestamp() - (T0 - 10 * 86400)) < 1 and l.timestamp() == T0
    a, l, rajattu, _ = K.rajaa(T0 - 20 * 86400, T0, NYT, 30)
    assert rajattu and abs(l.timestamp() - a.timestamp() - 14 * 86400) < 1
    a, l, rajattu, _ = K.rajaa(T0 - 3600, T0, NYT, 10)
    assert not rajattu and l.timestamp() - a.timestamp() == 3600


def test_kelvoton_vali_on_24h_ja_tulevaisuus_rajataan_nykyhetkeen():
    a, l, _, pv = K.rajaa("roska", None, NYT, None)
    assert l.timestamp() == T0 and l.timestamp() - a.timestamp() == 86400 and pv == 10.0
    a, l, _, _ = K.rajaa(T0 + 100, T0 + 7200, NYT, 10)
    assert l.timestamp() == T0 and a < l
    assert K.rajaa(T0 - 100, T0, NYT, True)[3] == 10.0 and K.rajaa(T0 - 100, T0, NYT, -3)[3] == 10.0


def test_koko_vali_sailytyksen_ulkopuolella_ei_anna_tyhjaa_valia():
    a, l, rajattu, _ = K.rajaa(T0 - 40 * 86400, T0 - 30 * 86400, NYT, 10)
    assert rajattu and a < l


def test_historia_poistaa_perakkaiset_samat_ja_pitaa_unavailable():
    raaka = {"binary_sensor.liike": [{"state": "off", "last_changed": T0}, {"state": "off", "last_changed": T0 + 5},
                                      {"state": "on", "last_changed": T0 + 10}, {"state": "unavailable", "last_changed": T0 + 20}, {"state": "", "last_changed": T0 + 30}],
             "light.a": [{"state": "on", "last_changed": datetime.fromtimestamp(T0 + 12, timezone.utc)}]}
    h = K.koosta_historia(raaka)
    assert [(r["e"], r["tila"]) for r in h] == [("binary_sensor.liike", "off"), ("binary_sensor.liike", "on"), ("light.a", "on"), ("binary_sensor.liike", "unavailable")]
    assert h[0]["t"] == T0 and h == sorted(h, key=lambda r: (r["t"], r["e"]))


def test_historia_lukee_myos_state_oliot():
    class S:
        def __init__(self, s, t): self.state, self.last_changed = s, t
    h = K.koosta_historia({"switch.x": [S("off", NYT), S("on", NYT.replace(minute=5))]})
    assert [r["tila"] for r in h] == ["off", "on"]


def test_logbook_kuka_palvelu_automaatio_kayttaja_eika_tunnistetta():
    rivit = [{"when": T0, "name": "Eteinen", "message": "turned on", "entity_id": "light.a", "context_domain": "light", "context_service": "turn_on", "context_user_id": "abc123"},
             {"when": T0 + 1, "name": "Eteinen", "message": "turned off", "entity_id": "light.a", "context_entity_id": "automation.yo"},
             {"when": T0 + 2, "name": "Eteinen", "message": "x", "entity_id": "light.a", "context_user_id": "abc123"},
             {"when": T0 + 3, "message": "y", "entity_id": "light.a"}, {"message": "ei aikaa"}]
    k = K.koosta_logbook(rivit)
    assert [r["kuka"] for r in k] == ["light.turn_on", "automation.yo", "kayttaja", None] and len(k) == 4
    assert "abc123" not in repr(k)


def test_tekija_jota_ei_ole_jaettu_on_muu():
    rivit = [{"when": T0, "entity_id": "light.a", "context_entity_id": "lock.salainen"}, {"when": T0 + 1, "entity_id": "light.a", "context_entity_id": "light.a"}]
    k = K.koosta_logbook(rivit, lambda e: e == "light.a")
    assert [r["kuka"] for r in k] == ["muu", "light.a"] and "salainen" not in repr(k)


def test_katkaisu_pitaa_uusimmat():
    r, kats = K.katkaise(list(range(10)), 4)
    assert r == [6, 7, 8, 9] and kats is True and K.katkaise([1, 2], 4) == ([1, 2], False)


def test_rekisteroity_lukutoiminnoksi_ja_versio_103():
    const = (JUURI / "const.py").read_text(encoding="utf-8")
    hallinta = (JUURI / "hallinta.py").read_text(encoding="utf-8")
    rinnakkain = (JUURI / "rinnakkain.py").read_text(encoding="utf-8")
    import re as _re
    assert '"ha_historia",' in const and int(_re.search(r"^HALLINTA_VERSIO = (\d+)", const, _re.M).group(1)) >= 103
    lohko = rinnakkain[rinnakkain.index("LUKUTOIMINNOT = frozenset({"):]
    assert '"ha_historia"' in lohko.split("})")[0]
    assert "async def _ha_historia" in hallinta
    metodi = hallinta.split("async def _ha_historia")[1].split("    async def ")[0]
    assert "self.jaettu(e)" in metodi and "Hylatty" in metodi   # jakamaton entiteetti ei pääse historiaan


def test_ei_tallennusta_eika_lokia_modulissa():
    lahde = (JUURI / "kehittajahistoria.py").read_text(encoding="utf-8")
    koodi = "\n".join(r for r in lahde.splitlines() if not r.lstrip().startswith("#"))
    assert "open(" not in koodi and "_LOGGER" not in koodi and "logging" not in koodi and "write" not in koodi
