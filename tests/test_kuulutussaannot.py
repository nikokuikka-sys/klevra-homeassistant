"""📢 Kuulutussäännöt (kattokaiutinsuunnitelma, vaihe 2 runko): vain valekutsuja ja puhdasta laskentaa."""
from test_silta import _lataa

K = _lataa("kuulutussaannot")
VY = {"alakerta": {"huoneet": ["Olohuone", "Keittiö"], "rele": "switch.vahv_ala"}, "sauna": {"huoneet": ["Sauna"], "rele": "switch.vahv_sauna"},
      "yla": {"huoneet": ["Makuuhuone"], "soitin": "media_player.yla"}}


def test_toistot_asetuksista_ja_rajattu():
    assert K.toistosuunnitelma("sauna_lampoa", {"sauna_lampoa": {"toistot": 3, "vali_s": 20}}) == [0, 20, 40]
    assert K.toistosuunnitelma("ovikello") == [0]                                   # oletus 1
    assert len(K.toistosuunnitelma("ovikello", {"ovikello": {"toistot": 99}})) == K.TOISTO_MAX
    assert len(K.toistosuunnitelma("palo", {"palo": {"toistot": 99}})) == K.PALO_TOISTO_MAX
    assert K.toistosuunnitelma("oma", {"oma": {"toistot": "x", "vali_s": -4}}) == [0]
    assert K.toistosuunnitelma("sauna_lampoa", {"sauna_lampoa": {"toistot": 2, "vali_s": 1}}) == [0, K.VALI_MIN_S]


def test_hiljainen_aika_oletuksena_pois_ja_palo_ohittaa():
    yo = {"paalla": True, "alku": 22 * 60, "loppu": 7 * 60}
    assert K.hiljainen_aika("sauna_lampoa", 23 * 60) is False                      # ei asetusta = pois
    assert K.hiljainen_aika("sauna_lampoa", 23 * 60, {"alku": 22 * 60, "loppu": 7 * 60}) is False   # paalla puuttuu
    assert K.hiljainen_aika("sauna_lampoa", 23 * 60, yo) is True
    assert K.hiljainen_aika("ovikello", 3 * 60, yo) is True                          # yön yli
    assert K.hiljainen_aika("ovikello", 12 * 60, yo) is False
    assert K.hiljainen_aika("palo", 23 * 60, yo) is False                            # palo ei koskaan hiljene


def test_kohteet_vyohykkeet():
    assert K.kohteet(VY, ["sauna"]) == ["sauna"]
    assert K.kohteet(VY, ["sauna", "tuntematon"]) == ["sauna"]
    assert K.kohteet(VY, None, koko_talo=True) == ["alakerta", "sauna", "yla"]
    assert K.kohteet(VY, ["sauna"], laji="palo") == ["alakerta", "sauna", "yla"]     # palo: kaikki
    assert K.kohteet(VY, []) == []
    assert K.vyohyke_huoneelle(VY, "Sauna") == "sauna" and K.vyohyke_huoneelle(VY, "Ullakko") is None


def test_vaimennus_palauttaa_taso_ja_jatkaa_vain_jos_soi():
    a = {"kuulutus_taso": 0.6, "musiikki_vaimennettu": 0.2}
    s = K.vaimennus({"entity_id": "media_player.x", "tila": "playing", "volume_level": 0.7}, a)
    assert s["alku"][0] == ("volume_set", {"entity_id": "media_player.x", "volume_level": 0.2})
    assert ("volume_set_kuulutus", {"entity_id": "media_player.x", "volume_level": 0.6}) in s["alku"]
    assert s["loppu"] == [("volume_set", {"entity_id": "media_player.x", "volume_level": 0.7}), ("media_play", {"entity_id": "media_player.x"})]
    p = K.vaimennus({"entity_id": "media_player.x", "tila": "idle", "volume_level": 0.4}, a)
    assert all(x[0] != "media_play" for x in p["loppu"]) and p["alku"][0][0] == "volume_set_kuulutus"   # ei vaimennusta, ei jatkoa
    assert p["loppu"] == [("volume_set", {"entity_id": "media_player.x", "volume_level": 0.4})]            # taso silti takaisin
    assert K.vaimennus({"entity_id": "m", "tila": "idle", "volume_level": 0.4}, {"kuulutus_taso": 5})["alku"][0][1]["volume_level"] == K.TASO_KATTO
    u = K.vaimennus({"entity_id": "m", "tila": "playing", "volume_level": None}, a)
    assert u["alku"] == [] and u["loppu"] == [("media_play", {"entity_id": "m"})]                          # taso tuntematon: ei arvata


def test_vaimennus_ei_nosta_musiikkia():
    s = K.vaimennus({"entity_id": "m", "tila": "playing", "volume_level": 0.1}, {"kuulutus_taso": 0.5, "musiikki_vaimennettu": 0.2})
    assert s["alku"][0][1]["volume_level"] == 0.1                                                          # ei nosta hiljaista musiikkia


def test_rele_suunnitelma():
    r = K.rele_suunnitelma(["alakerta", "sauna", "yla"], VY, {"switch.vahv_ala": "off", "switch.vahv_sauna": "on"}, "ovikello")
    assert r == {"paalle": ["switch.vahv_ala"], "takaisin_pois": ["switch.vahv_ala"]}                      # sauna jo päällä: ei sammuteta
    assert K.rele_suunnitelma(["alakerta"], VY, {"switch.vahv_ala": "off"}, "ovikello", musiikki_soi=["alakerta"])["takaisin_pois"] == []
    p = K.rele_suunnitelma(["alakerta"], VY, {"switch.vahv_ala": "off"}, "palo")
    assert p == {"paalle": ["switch.vahv_ala"], "takaisin_pois": []}                                         # palo jättää päälle
    e = K.rele_suunnitelma(["sauna"], VY, {"switch.vahv_sauna": "unavailable"}, "palo")
    assert e["paalle"] == ["switch.vahv_sauna"]                                                              # ei vastaa → yritetään silti
    assert K.rele_suunnitelma(["sauna"], VY, {}, "ovikello")["paalle"] == ["switch.vahv_sauna"]


def test_aanitteen_valinta_ja_puutteet():
    t = {("Olohuone", "fi"): "a.mp3", (None, "fi"): "yl_fi.mp3", (None, "sv"): "yl_sv.mp3", ("Olohuone", "sv"): "a_sv.mp3"}
    assert K.aanite("Olohuone", "sv", t) == "a_sv.mp3"
    assert K.aanite("Keittiö", "sv", t) == "yl_sv.mp3"                       # huone puuttuu → kielen yleistiedosto
    assert K.aanite("Keittiö", "en", t) == "yl_fi.mp3"                       # en puuttuu → suomi
    assert K.aanite("Keittiö", "xx", t) == "yl_fi.mp3"                       # tuntematon kieli → fi
    assert K.aanite("Keittiö", "fi", {}) is None                              # ei mitään → kutsuja: sireeni + push
    assert K.puuttuvat_aanitteet(["Olohuone", "Keittiö"], ["fi", "sv"], t) == [("Keittiö", "fi"), ("Keittiö", "sv")]
