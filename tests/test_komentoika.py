"""🔐 Avaava komento ei toteudu jälkikäteen: säännöt ilman Home Assistantia."""
import importlib.util
import pathlib

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "komentoika.py"
spec = importlib.util.spec_from_file_location("komentoika_testi", POLKU)
K = importlib.util.module_from_spec(spec)
spec.loader.exec_module(K)


def test_avaava_vanhenee_45_sekunnissa():
    for p in ("lock.unlock", "lock.open", "valve.open_valve", "alarm_control_panel.alarm_disarm"):
        assert K.vanhentunut(p, 46) is True
        assert K.vanhentunut(p, 45) is False
        assert K.vanhentunut(p, 0) is False


def test_turvaa_lisaava_ei_vanhene():
    for p in ("lock.lock", "valve.close_valve", "alarm_control_panel.alarm_arm_away", "cover.close_cover", "light.turn_off", "switch.turn_off", "light.turn_on"):
        assert K.vanhentunut(p, 14 * 60) is False


def test_oven_avaus_vain_ovelle_portille_ja_autotallille():
    for luokka in ("garage", "gate", "door"):
        assert K.vanhentunut("cover.open_cover", 60, luokka) is True
    for luokka in ("blind", "curtain", "shade", None):
        assert K.vanhentunut("cover.open_cover", 600, luokka) is False


def test_ika_jota_ei_kerrottu_ei_ole_vanha():
    for ika in (None, "60", True, float("nan")):
        assert K.vanhentunut("lock.unlock", ika) is False
