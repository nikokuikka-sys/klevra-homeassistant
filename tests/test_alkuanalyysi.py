"""1.40.0: alkuanalyysi kosteusanturin historiasta (Niko 15.12.2026)."""
import importlib.util
import pathlib

POLKU = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "oppiva.py"
spec = importlib.util.spec_from_file_location("oppiva_alku", POLKU)
O = importlib.util.module_from_spec(spec)
spec.loader.exec_module(O)
Oppiva = O.Oppiva

NYT = 1_800_000_000


def _historia(tunteja=72, perus=45.0, suihkut=(20, 44, 68)):
    """Tasainen 45 % ja suihku (nousu 25 %-yks. 15 min, lasku 40 min) annettuina tunteina."""
    rivit = []
    alku = NYT - tunteja * 3600
    for m in range(0, tunteja * 60, 5):
        t = alku + m * 60
        k = perus
        for s in suihkut:
            d = m - s * 60
            if 0 <= d < 15:
                k = perus + 25 * d / 15
            elif 15 <= d < 55:
                k = perus + 25 * (1 - (d - 15) / 40)
        rivit.append((t, k))
    return rivit


def test_perustaso_heti_eika_alustava():
    o = Oppiva({"nousu": 10})
    a = o.alusta_historiasta(_historia(), NYT)
    perus, alustava = o.perustaso(NYT)
    assert a and abs(perus - 45.0) < 0.6 and alustava is False
    assert o.kuvaus(NYT)["kaynnistysraja"] < 60  # ei 70 %:n varassa


def test_piikit_ja_ehdotus():
    o = Oppiva()
    a = o.alusta_historiasta(_historia(), NYT)
    assert a["piikkeja"] == 3
    assert 3.0 <= a["ehdotus"]["nousu"] <= 10.0 and 1.0 <= a["ehdotus"]["akillinen"] <= 4.0
    assert o.kuvaus(NYT)["alkuanalyysi"]["piikkeja"] == 3
    assert Oppiva(None, o.talteen()).alkuanalyysi["perustaso"] == a["perustaso"]


def test_liian_lyhyt_tai_opittu_ei_korvaudu():
    assert Oppiva().alusta_historiasta(_historia(tunteja=2, suihkut=()), NYT) is None
    o = Oppiva()
    o.lokerot = [[NYT - 300, 50.0]]
    o.alusta_historiasta(_historia(), NYT)
    assert o.lokerot == [[NYT - 300, 50.0]]


def test_kelvottomat_naytteet_ohitetaan():
    rivit = _historia(suihkut=()) + [(NYT - 100, 150.0), (NYT - 50, None)]
    a = Oppiva().alusta_historiasta(rivit, NYT)
    assert a["max"] <= 100


def test_tallennus_ei_odota_historiaa():
    """1.40.1: historia luetaan taustalla (Niko: «tallentaa todella hitaasti»)."""
    lahde = (pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "klevra" / "puhallin.py").read_text()
    aseta = lahde[lahde.index("    async def aseta("):lahde.index("    async def poista(")]
    assert "self.hass.async_create_task(self._alusta_historiasta(pid, kos))" in aseta
    assert "await self._alusta_historiasta" not in aseta
    assert aseta.index("await self.tallenna()") < aseta.index("async_create_task(self._alusta_historiasta")
