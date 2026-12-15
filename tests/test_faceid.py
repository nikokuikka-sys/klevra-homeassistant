"""Hälyttimen purku iPhonen Face ID:llä (1.30.0). Sopimus owella-io docs/kanava/K-20261215-faceid-purku.md, ehdot (a)–(e).
Ilman Home Assistantia; avaimet ovat oikeita P-256-avaimia (cryptography), kuten Secure Enclave tuottaa."""
import base64
import importlib.util
import pathlib

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "halytinsaannot.py"
spec = importlib.util.spec_from_file_location("halytinsaannot_faceid", POLKU)
H = importlib.util.module_from_spec(spec)
spec.loader.exec_module(H)

T = 1_765_000_000
KOTI = "entry123"
LID = "6F1C2A3B-0000-4000-8000-000000000001"


def avainpari():
    yks = ec.generate_private_key(ec.SECP256R1())
    jul = yks.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return yks, base64.b64encode(jul).decode()


def allekirjoita(yks, nonce, aika, koti=KOTI, toiminto="pura"):
    return base64.b64encode(yks.sign(H.Halytin.viesti(koti, toiminto, nonce, aika), ec.ECDSA(hashes.SHA256()))).decode()


def viritetty():
    h = H.Halytin()
    h.lisaa_kayttaja("Niko", "1234", T)
    h.aseta(T, koodi="1234", anturit=[{"entity": "binary_sensor.etuovi", "laji": "ovi"}], sireeni="siren.piha")
    h.virita("poissa", T); h.aika(T + 31)
    return h


def test_a_avain_vain_oikealla_koodilla():
    h = viritetty(); yks, jul = avainpari()
    with pytest.raises(H.HalytinVirhe):
        h.lisaa_avain(LID, "Nikon iPhone", jul, None, T + 40)
    with pytest.raises(H.HalytinVirhe) as e:
        h.lisaa_avain(LID, "Nikon iPhone", jul, "9999", T + 41)
    assert str(e.value) == "koodi_vaara" and h.avaimet == {}
    assert h.lisaa_avain(LID, "Nikon iPhone", jul, "1234", T + 42) == LID
    assert h.avainluettelo() == [{"laite_id": LID, "nimi": "Nikon iPhone", "lisatty": T + 42}]
    assert "julkinen" not in str(h.kuvaus(T + 43)) and jul not in str(h.kuvaus(T + 43))


def test_kelvoton_avain_ja_laite_hylataan():
    h = viritetty()
    for lid, jul in [(LID, "ei-base64!"), (LID, base64.b64encode(b"\x04" + b"\x00" * 64).decode()), ("../x", avainpari()[1])]:
        with pytest.raises(H.HalytinVirhe):
            h.lisaa_avain(lid, "x", jul, "1234", T + 40)
    assert h.avaimet == {}


def test_onnistunut_purku_ja_loki_laitteen_nimella():
    h = viritetty(); yks, jul = avainpari()
    h.lisaa_avain(LID, "Nikon iPhone", jul, "1234", T + 40)
    n = h.haaste(LID, T + 50)["nonce"]
    h.pura_faceid(LID, n, T + 51, allekirjoita(yks, n, T + 51), KOTI, T + 52)
    assert h.tila == "kotona" and h.loki[-1]["teko"] == "purku" and h.loki[-1]["kuka"] == "Face ID: Nikon iPhone"


@pytest.mark.parametrize("muutos", ["uudelleenlahetys", "vanha_haaste", "vaara_aika", "toinen_koti", "toinen_toiminto",
                                    "vaara_avain", "toisen_laitteen_haaste", "keksitty_nonce"])
def test_b_hylkaykset(muutos):
    h = viritetty(); yks, jul = avainpari(); toinen, jul2 = avainpari()
    h.lisaa_avain(LID, "A", jul, "1234", T + 40)
    lid2 = LID[:-1] + "2"
    h.lisaa_avain(lid2, "B", jul2, "1234", T + 40)
    n = h.haaste(LID, T + 50)["nonce"]
    args = dict(laite_id=LID, nonce=n, aika=T + 51, allekirjoitus=allekirjoita(yks, n, T + 51), koti=KOTI, nyt=T + 52)
    if muutos == "uudelleenlahetys":
        h.pura_faceid(**args); h.virita("poissa", T + 60); h.aika(T + 91)
        args["nyt"] = T + 92
    elif muutos == "vanha_haaste":
        args["nyt"] = T + 50 + H.HAASTE_S + 1
    elif muutos == "vaara_aika":
        args["aika"] = T + 500; args["allekirjoitus"] = allekirjoita(yks, n, T + 500)
    elif muutos == "toinen_koti":
        args["allekirjoitus"] = allekirjoita(yks, n, T + 51, koti="toinen")
    elif muutos == "toinen_toiminto":
        args["allekirjoitus"] = allekirjoita(yks, n, T + 51, toiminto="viritys")
    elif muutos == "vaara_avain":
        args["allekirjoitus"] = allekirjoita(toinen, n, T + 51)
    elif muutos == "toisen_laitteen_haaste":
        n2 = h.haaste(lid2, T + 50)["nonce"]
        args.update(nonce=n2, allekirjoitus=allekirjoita(yks, n2, T + 51))
    elif muutos == "keksitty_nonce":
        args.update(nonce="00" * 32, allekirjoitus=allekirjoita(yks, "00" * 32, T + 51))
    with pytest.raises(H.HalytinVirhe):
        h.pura_faceid(**args)
    assert h.tila == "poissa"


def test_d_yhteinen_lukko_koodien_kanssa():
    h = viritetty(); yks, jul = avainpari(); toinen, _ = avainpari()
    h.lisaa_avain(LID, "A", jul, "1234", T + 40)
    for i in range(2):
        with pytest.raises(H.HalytinVirhe):
            h.pura("0000", T + 50 + i)
    for i in range(2):
        n = h.haaste(LID, T + 60 + i)["nonce"]
        with pytest.raises(H.HalytinVirhe):
            h.pura_faceid(LID, n, T + 60 + i, allekirjoita(toinen, n, T + 60 + i), KOTI, T + 60 + i)
    n = h.haaste(LID, T + 70)["nonce"]
    with pytest.raises(H.HalytinVirhe) as e:
        h.pura_faceid(LID, n, T + 70, allekirjoita(toinen, n, T + 70), KOTI, T + 70)
    assert str(e.value) == "halytin_lukittu"
    with pytest.raises(H.HalytinVirhe) as e:
        h.haaste(LID, T + 71)
    assert str(e.value) == "halytin_lukittu"


def test_avain_poistuu_koodilla_ja_sailyy_talteen():
    h = viritetty(); _, jul = avainpari()
    h.lisaa_avain(LID, "A", jul, "1234", T + 40)
    h2 = H.Halytin(h.talteen())
    assert h2.avainluettelo()[0]["laite_id"] == LID and h2.haasteet == {}
    with pytest.raises(H.HalytinVirhe):
        h2.poista_avain(LID, T + 50, koodi="9999")
    h2.poista_avain(LID, T + 51, koodi="1234")
    assert h2.avaimet == {} and h2.loki[-1]["teko"] == "avain_poistettu"
