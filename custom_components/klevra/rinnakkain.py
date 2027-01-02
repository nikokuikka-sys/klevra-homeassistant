"""⚡ LUKUTOIMINNOT RINNAKKAIN, TULOS HETI (klevra-home #569/#570, Niko 17.12.2026: «Lataa hitaasti, onko mahdollista tehdä
lataukset taustalle? Olen kysynyt monta kertaa»).

Ennen pääsilmukka ajoi palvelimen antamat tehtävät PERÄKKÄIN (`await self._aja_hallinta` yksi kerrallaan), ja tulokset lähtivät
vasta seuraavalla havaintokutsulla, kun koko erä oli valmis. Kun näkymä pyysi samalla kertaa puhaltimen historian, laitehistorian ja
energian tunnit, hitain HA:n recorder-kysely piti kaikkia jonossa, ja sovelluksen 30 s aikaraja ehti täyttyä (kuva 656-1).

Nyt:
  · LUKUTOIMINNOT (historiat, tilastot, kaupan luku) ajetaan taustalla rinnakkain (enintään LUKU_RINNAKKAIN kerrallaan), ja
    jokaisen tulos lähetetään palvelimelle heti omalla kutsullaan (`laheta`), ei koko erän jälkeen.
  · Muuttavat toiminnot ajetaan kuten ennen: järjestyksessä, pääsilmukassa.
Palvelin hyväksyy tulokset mistä tahansa havaintokutsusta ja ohittaa jo valmiin tehtävän toisen tuloksen (tila='lahetetty'-ehto),
joten sama tulos kahdesti ei haittaa.

⏱ 1.91.2 (Home 1 18.12.2026, Nikon kehittäjätila: nouto-p95 30–38 s): muuttavat toiminnot ajettiin pääsilmukassa ja silmukka
ODOTTI ne, joten hidas tehtävä (zwave_tila 31 s, etayhteys_kaynnista 58 s, hacs_tila 29 s) pysäytti koko noudon, ja sillä välin
jonoon tullut palo_tila odotti. Nyt EI MIKÄÄN tehtävä pidä pääsilmukkaa: muut kuin lukutoiminnot menevät kahteen taustakaistaan,
joissa kummassakin yksi kerrallaan ja järjestys säilyy:
  · TURVA: paloturva, hälytin ja Kotona/Poissa (luvut ja kiireelliset muutokset: kuittaus, viritys, purku). Ei koskaan muun
    muuttavan tehtävän takana.
  · NOPEA (⚡ Home 1 20.12.2026: laitteen nimeäminen ja huoneen vaihto kestivät ~minuutin, koska ne jonottivat YLEISEN kaistan
    hitaiden tehtävien perässä: hacs_tila 29 s, etayhteys 58 s): rekisterimuutokset nimeäminen ja alueet. Vain millisekunnin
    rekisterikirjoituksia, joten oma kaista (järjestys säilyy) ja mikään hidas tehtävä ei ole niiden edessä.
  · TALO (1.186.0): talo_asetus. Laitteen takaisinluku kestää enintään 25 s (suodattimen päivä 2 × 25 s), joten oma kaista.
  · YLEINEN: kaikki muut muuttavat (päivitykset, asennukset, etäyhteys, uudelleenkäynnistys …).
Jokaisen tulos lähtee heti (`laheta`), ja pääsilmukka palaa saman tien pitkään kyselyyn.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque

#: Vain lukevat ja mahdollisesti hitaat (HA:n recorder, tilastot, Supervisorin kauppa). Muuttavat EIVÄT kuulu tänne.
LUKUTOIMINNOT = frozenset({
    "puhallin_historia", "laite_historia", "liike_selvitys", "anturi_historia", "ha_historia", "kotiloki", "vaihe_analyysi", "paikka_tila", "energia_tunnit", "energia_jakso", "latauskirja_kuu", "hinnat_tila",
    "kone_ajastus_tila", "ajokirja_kuu", "ajokirja_tila", "ajokirja_paivarahat",
    "energia_historia", "lampopumppu_tiedot", "seuranta_tilasto", "ilmanvaihto_tiedot", "huonelammitys_tila", "huonelammitys_rele",
    "musiikki_soittolistat", "musiikki_haku", "musiikki_jono", "musiikki_lista", "musiikkiajastus_tila", "suihkuaani_tila", "ajastusseuranta_tila", "ehdotus_vahti", "shelly_ajastukset", "musiikki_tila", "kauppa", "sovellus_tiedot", "sovellus_kuvake",
    # 🔗 Enintään 5 Shellyä ja 8 s laitetta kohden: ei muiden eteen.
    "shelly_tulot",
    "tunnistin_tila",
    # 🔊 Kaiutinlisäosan tila ja haun eteneminen: sovellus kysyy niitä muutaman sekunnin välein.
    "sauna_tila", "kaiuttimet_tila", "kaiutin_tehtava", "kaiutin_kunto", "kaiutin_yhdessa_tila", "kaiutin_tahdistus_tila",
    # 🔘 Kytkinkokeilu odottaa painallusta enintään 5 s: ei muiden eteen.
    "kytkin_yhteydet", "kytkin_kokeilu", "kytkin_kokeilu_tila", "kytkinkohteet", "kytkinkohde_saannot", "kytkinkohde_kokeile_tila",
    # 🌐 Kysyy jokaiselta Shellyltä ja voi hakea kadonnutta laitetta noin minuutin.
    "verkko_osoitteet",
    "spotify_tila", "musiikki_kunto", "radio_kanavat",
    # 🩺 LK-diagnoosi: pelkkiä GET-kokeita LK:n pilveen (kesto jopa minuutteja). Yleisellä kaistalla se esti kaiken muun ja jonotti itsekin (Niko 21.12.2026, build 1213).
    "lk_diagnoosi",
    # 👤 Lukee vain automations.yaml:n: kortti ei odota hitaiden tehtävien perässä.
    "lasnaolo_tarkista",
})
#: Montako lukua yhtä aikaa (HA:n executor-säikeet ja recorder-tietokanta).
LUKU_RINNAKKAIN = 3
TEHTAVIA_ENINTAAN = 10
#: Sisäinen aikaleima tehtävässä (ei lähde palvelimelle: tulos rakennetaan erikseen).
JAETTU_AVAIN = "_jaettu"
#: 🚨 Turvallisuuskaista: näillä etuliitteillä alkavat toiminnot (palo_tila, palo_kuittaa, halytin, halytin_viritys, kotipoissa …).
TURVA_ETULIITTEET = ("palo_", "vuoto_kuittaa", "halytin", "kotipoissa")
#: ⚡ Nopea kaista: pelkät rekisterikirjoitukset (laitteen nimi/huone, alueet ja kerrokset). Ei hitaita tehtäviä, ei poistoja laitteista.
#: 🔴 `alueet` (pelkkä rekisterin luku) on samalla kaistalla: sovelluksen takaisinluku tallennuksen jälkeen jonottaisi muuten yleisellä kaistalla
#: hitaiden tehtävien perässä (Niko 21.12.2026, build 1201: huoneen kerroksen vaihto näkyi vasta ~minuutin päästä), ja nopealla kaistalla se
#: ajetaan tallennuksen JÄLKEEN samassa järjestyksessä.
#: 🔴 `tila` (asennetut integraatiot) ja `laitteet` (laiterekisteri) ovat samoin pelkkiä rekisterilukuja: sovelluksen «Lisää integraatio» -sivu
#: päättelee niistä, onko integraatio jo asennettu. Yleisellä kaistalla ne jonottivat hitaiden tehtävien perässä (hacs_tila 29 s, etayhteys 58 s),
#: 20 s aikaraja ylittyi ja asennettu LK Systems näytti «Vaatii HACS-latauksen…» (Niko 21.12.2026, build 1209).
NOPEAT_TOIMINNOT = frozenset({"nimea_laite", "alue_tallenna", "alue_poista", "kerros_tallenna", "alueet", "tila", "laitteet",
                               "nettinopeus_mittaa",   # vain aloittaa mittauksen
                               "tunnistin_kysy", "tunnistin_kaynnista"})   # asukas kävelee juuri nyt tunnistimen edessä: ei hitaiden perään


class Tehtavajako:
    """Jakaa palvelimen tehtävät: lukutoiminnot taustalle rinnakkain (tulos heti), muut järjestyksessä.

    `aja(tehtava)`: suorittaa ja jättää tuloksen lähtemään (Klevrasilta._aja_hallinta).
    `laheta()`: lähettää odottavat tulokset heti (Klevrasilta.laheta_tulokset_heti).
    `luo(coro)`: luo taustatehtävän (hass.async_create_background_task).
    """

    def __init__(self, aja, laheta, luo, raja: int = LUKU_RINNAKKAIN):
        self._aja = aja
        self._laheta = laheta
        self._luo = luo
        self._raja = asyncio.Semaphore(max(1, int(raja)))
        self.kesken: set = set()
        self._jonot = {"turva": deque(), "nopea": deque(), "yleinen": deque(), "kaiuttimet": deque(), "spotify": deque(), "heratys": deque(), "talo": deque()}
        self._tyontekijat: dict = {}

    @staticmethod
    def onluku(tehtava) -> bool:
        return isinstance(tehtava, dict) and str(tehtava.get("toiminto") or "") in LUKUTOIMINNOT

    @classmethod
    def kaista(cls, tehtava) -> str:
        """«luku» (rinnakkain), «turva» (paloturva, hälytin, Kotona/Poissa), «nopea» (nimeäminen ja alueet) tai «yleinen» (muut, järjestyksessä)."""
        if cls.onluku(tehtava):
            return "luku"
        t = str(tehtava.get("toiminto") or "") if isinstance(tehtava, dict) else ""
        if t.startswith(TURVA_ETULIITTEET):
            return "turva"
        # 🔊 Kaiutinlisäosan pyynnöt (enintään muutama sekunti) omassa järjestyksessään: eivät jonota asennuksia eivätkä pidätä muita.
        if t.startswith("kaiutin_") or t in ("kaiuttimet_asenna", "kaiuttimet_asetukset", "sauna_aseta", "sauna_puhuja", "sauna_unohda", "sauna_kokeile"):
            return "kaiuttimet"
        if t.startswith("spotify_") or t in ("musiikki_kayttoonotto", "radio_aloita"):      # vahvistus vanhenee: ei hitaiden tehtävien perään
            return "spotify"
        if t in ("musiikkiajastus_tee", "suihkuaani_tee", "tilannemusiikki"):      # ⏰ «Lopeta» ja «Torkku» heti: herätys soi; 🚿 «Palauta tavallinen ääni»
            return "heratys"
        if t == "talo_asetus":      # 🌡 takaisinluku kestää enintään 25 s: ei pidätä muita eikä jonota asennuksia
            return "talo"
        return "nopea" if t in NOPEAT_TOIMINNOT else "yleinen"

    async def jaa(self, tehtavat) -> None:
        """🔴 Ei odota yhtäkään tehtävää: pääsilmukka palaa heti pitkään kyselyyn (⏱ 1.91.2)."""
        for tehtava in (tehtavat or [])[:TEHTAVIA_ENINTAAN]:
            if isinstance(tehtava, dict):
                tehtava[JAETTU_AVAIN] = time.monotonic()   # jonotus_ms: jaosta ajon alkuun (Home 1 21.12.2026, suoritus-mittaus)
            k = self.kaista(tehtava)
            if k == "luku":
                self._seuraa(self._luo(self._luku(tehtava)))
            else:
                self._jonot[k].append(tehtava)
                tyo = self._tyontekijat.get(k)
                # Työntekijä päättyy samalla askeleella, kun sen jono tyhjeni (ei awaitia tarkistuksen ja paluun välissä),
                # joten done() kertoo luotettavasti, tarvitaanko uusi.
                if tyo is None or tyo.done():
                    self._tyontekijat[k] = self._seuraa(self._luo(self._tyontekija(k)))

    def _seuraa(self, t):
        self.kesken.add(t)
        t.add_done_callback(self.kesken.discard)
        return t

    async def _tyontekija(self, kaista: str) -> None:
        jono = self._jonot[kaista]
        while jono:
            tehtava = jono.popleft()
            try:
                await self._aja(tehtava)
            except Exception:  # noqa: BLE001 — yksi tehtävä ei saa pysäyttää kaistaa (aja kirjaa tuloksen itse)
                pass
            # 📦 Kaista ei odota tuloksen lähetystä: hidas yhteys ei siirrä seuraavaa palo- tai hälytintehtävää (24.12.2026).
            self._seuraa(self._luo(self._laheta()))

    async def _luku(self, tehtava) -> None:
        async with self._raja:
            await self._aja(tehtava)
        await self._laheta()
