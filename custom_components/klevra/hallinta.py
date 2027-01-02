"""
🛠 Klevra-sillan HALLINTAKANAVA. [RANTA 17.11.2026, Niko klo 14.28]

«Miten olisi mahdollisuus hallita Home Assistantia ja lisätä Klevra Homen
 kautta laitteita … ettei käyttäjän tarvitsisi mennä Home Assistant
 -ympäristöön»

Tämä moduuli tekee saman, minkä HA:n oma käyttöliittymä tekee integraation
lisäyksessä: aloittaa «config flow»:n, välittää vaiheen kentät, lähettää
käyttäjän syötteen ja palauttaa seuraavan vaiheen. Klevra piirtää kentät.

🔴 KOLME RAJAA, JA JOKAINEN ON TÄSSÄ TIEDOSTOSSA — EI PALVELIMELLA.
Palvelin voi olla väärässä tai murrettu; kotona ajettava koodi päättää.

  1. Vain `HALLINTA_TOIMINNOT`-listan nimetyt toiminnot. Ei vapaata
     palvelukutsua, ei tiedostoja, ei komentoriviä.
  2. Käyttäjän ALOITTAMA lisäys vain `HALLINTA_KATALOGI`:n integraatioille.
  3. `flow_jatka` ja `flow_peru` vain flow'lle, jonka Klevra itse aloitti tai
     jonka HA itse löysi (lähde ei ole «user»). Klevra ei voi tarttua flow'hun,
     jonka joku aloitti HA:n omassa käyttöliittymässä.

🔴 SALASANAT. Osa integraatioista (esim. ViCare) kysyy valmistajan tunnukset.
Ne kulkevat KÄYTTÄJÄN omaan Home Assistantiin, eivät Klevraan: tämä moduuli ei
tallenna syötettä mihinkään eikä palauta sitä tuloksessa. Palvelin pyyhkii
syötteen jonostaan heti kun lisäosa on noutanut sen (`haHallinta.js`).

HA:n sisäiset rajapinnat tuodaan funktioiden sisällä: näin moduulin voi
testata ilman Home Assistantia (`test/ha-hallinta-lisaosa.py`).
"""
import asyncio
import json
import logging
import re
import time

from . import autotiedot, laiterekisteri, lomakesalaus
from .laitetunnus import emo_id, laitekentta
from .const import (
    VARMUUS_VIIMEISIN,
    EHTO_KATTO,
    EHTO_LAJIT,
    PAIKKA_EHTO_TILAT,
    PAIKKA_ENTITEETTI,
    ENNUSTE_TUNNIT_MAX,
    HACS_KATALOGI,
    HACS_OMA,
    ETENEMINEN,
    OMAT_REPOT,
    OMAT_REPOT_PIENET,
    HALLINTA_KATALOGI,
    LAUKAISIN_KATTO,
    LAUKAISIN_LAJIT,
    ODOTA_MAX_S,
    HUONEEN_VALOT_OHITA_MAX,
    ODOTA_TILA_MAX_S,
    PIMEA_LUX_SIIRTO_MAX_MIN,
    PIMEA_LUX_TAVAT,
    PIMEA_LUX_VANHA_MAX_H,
    PIMEA_LUX_VANHA_OLETUS_H,
    SAA_MITTARIT,
    HALLINTA_KIELLETYT,
    LAITE_KAYTTO_SUOJATUT,
    HALLINTA_LAITE_KATTO,
    HALLINTA_TOIMINNOT,
    # 🔴 Nämä kaksi puuttuivat kun `tarkista_palvelu` siirtyi tänne
    # 19.11.2026. `python -m py_compile` hyväksyi tiedoston — nimi joka ei
    # ole olemassa on virhe vasta AJOSSA. CLAUDE.md sääntö 2: syntaksi-
    # tarkistus todistaa että tiedosto jäsentyy, ei että se toimii.
    KIELLETYT_KENTAT,
    SALLITUT,
    SOVELLUS_KATALOGI,
    MEDIA_JONO,
    MEDIA_TYYPIT,
    MEDIA_URI,
    RYHMA_MAX,
)

_LOGGER = logging.getLogger(__name__)

_MATTER_KOODI = re.compile(r"^(MT:[0-9A-Z.\-]{10,40}|[0-9]{11}|[0-9]{21})$")


# ✏️ 1.21.0 (Niko 14.12.2026, HA-aukkojen kohta 4: automaation muokkaus). Klevran lomakkeen asetukset kulkevat
# automaation KUVAUKSESSA (ei `variables`: HA tulkitsisi sen templaatiksi). Kuvaus on vapaata tekstiä, eikä Home
# Assistant tee sille mitään; Klevra lukee sen takaisin `automaatiot`-toiminnossa.
ASETUS_MERKKI = "\n\nklevra-asetukset: "
ASETUS_KATTO = 4000


def asetukset_kuvaukseen(asetukset):
    if not isinstance(asetukset, dict) or not asetukset:
        return ""
    try:
        j = json.dumps(asetukset, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return ""
    return ASETUS_MERKKI + j if len(j) <= ASETUS_KATTO and "\n" not in j else ""


def asetukset_kuvauksesta(kuvaus):
    k = str(kuvaus or "")
    i = k.find(ASETUS_MERKKI)
    if i < 0:
        return None
    try:
        d = json.loads(k[i + len(ASETUS_MERKKI):].strip())
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


_ENTITEETTI = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


#: 🧺 Kodinkoneen siirto odottaa automaatioiden uudelleenlatausta näin kauan (koneajastus_ha odottaa koko siirtoa 60 s).
KONE_LATAUS_S = 45
KONE_LATAUS_AVAIN = "klevra_kone_lataus"


def _automaatiolukko(h):
    """🔴 automations.yaml luetaan, muutetaan ja kirjoitetaan: kaksi yhtäaikaista tehtävää hävittäisi toisen muutoksen. Yksi lukko kodille."""
    import asyncio

    data = getattr(getattr(h, "hass", None), "data", None)
    if isinstance(data, dict):
        return data.setdefault("klevra_automaatiolukko", asyncio.Lock())
    if not hasattr(h, "_alukko"):
        h._alukko = asyncio.Lock()
    return h._alukko


def _yksi_kerrallaan(f):
    import functools

    @functools.wraps(f)
    async def kaare(self, *a, **k):
        async with _automaatiolukko(self):
            return await f(self, *a, **k)

    return kaare


def automaation_entiteetit(rivi, katto=40):
    """Kaikki `entity_id`-arvot automaatiosta (myös `target`-, `trigger`- ja `condition`-osista), järjestettynä."""
    loydetyt = set()

    def kay(x, syvyys=0):
        if syvyys > 12 or len(loydetyt) >= katto:
            return
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "entity_id":
                    for e in (v if isinstance(v, list) else [v]):
                        if isinstance(e, str) and _ENTITEETTI.match(e):
                            loydetyt.add(e)
                else:
                    kay(v, syvyys + 1)
        elif isinstance(x, list):
            for v in x:
                kay(v, syvyys + 1)

    kay(rivi)
    return sorted(loydetyt)[:katto]


def ha_omat_kohteet(rivit, id_kartta, etuliite="klevra_", katto=150):
    """🔀 1.57.0: Home Assistantin omien automaatioiden kohde-entiteetit, jotta Klevra Home ryhmittelee ne kuten omat sääntönsä.

    `rivit` on automations.yaml, `id_kartta` kuvaa automaation `id`:n entiteettitunnukseksi (`automation.x`). Klevran omat (`klevra_`)
    ja rivit, joille ei löydy entiteettiä, jäävät pois. Puhdas funktio: ei Home Assistantia."""
    ulos = []
    for r in rivit or []:
        if not isinstance(r, dict):
            continue
        tid = str(r.get("id") or "")
        eid = (id_kartta or {}).get(tid)
        if not tid or tid.startswith(etuliite) or not eid or not str(eid).startswith("automation."):
            continue
        ulos.append({"entity_id": str(eid), "kohteet": automaation_entiteetit(r, katto=20),
                     # 1.64.0: id, jolla `ha_automaatio_kohde` osoittaa rivin, ja voiko Klevra muokata sitä (blueprint ei)
                     "automaatio_id": tid, "muokattava": "use_blueprint" not in r})
        if len(ulos) >= katto:
            break
    return ulos


# ══ 🌅 «JÄTÄ PÄÄLLE» -IKKUNAT (1.54.1, korjausehdotus #278) ══════════════════════════════════════════════════
# Niko 16.12.2026: aamun 6–8 «Jätä päälle (ei sammuteta)» -valot sammuivat silti liiketunnistimen takia.
# Simulaatio (tests/test_liike_simulaatio.py) löysi kaksi polkua, joita sovelluksen ehdot eivät estä:
#   1. TOINEN AUTOMAATIO SAMOILLE VALOILLE: saman huoneen toisen tunnistimen läsnäolo tai normaali liikeohjaus
#      ei tiedä toisen tunnistimen ikkunasta mitään.
#   2. ODOTUS LOPPUU IKKUNAN SISÄLLÄ: liike klo 5.58 → normaali sytyttää, odottaa 3 min ja sammuttaa klo 6.01.
#      Home Assistant tarkistaa ehdot vain laukaisuhetkellä, ei odotuksen jälkeen.
# 🔴 KORJAUS AJOHETKELLÄ, EI LAUKAISUHETKELLÄ: jokaisen Klevran LIIKEautomaation sammutusaskel ikkunan laitteelle
#    kääritään `if: not time`-askeleeseen, jonka HA arvioi juuri ennen sammutusta. Käsin sammutus, käyttäjän omat
#    HA-automaatiot ja Klevran muut ajastukset («Lähden kotoa») eivät muutu.
# 🔴 IKKUNA KULKEE AUTOMAATION MUKANA (`variables.klevra_pida_paalla`), joten suojaus lasketaan joka kirjoituksessa
#    koko tiedostosta uudelleen: ikkunan poisto tai muutos purkaa vanhat suojat itsestään.
PIDA_PAALLA_MUUTTUJA = "klevra_pida_paalla"
PIDA_PAALLA_ALIAS = "klevra_pida_paalla"
#: Klevra Homen liiketunnistimen tunnukset (LiikeAsetus.swift: lv normaali, ly yö, lp läsnäolo, la aikaväli) ja
#: vanha liikevalopohja (automaatiopohjat.js: `p` + `liikevalo`).
LIIKE_ETULIITTEET = ("klevra_lv", "klevra_ly", "klevra_lp", "klevra_la", "klevra_pliikevalo")


def _liike_rivi(rivi):
    """Klevran kirjoittama liikeautomaatio: tunnuksen etuliite tai lomakkeen asetus `liike`."""
    if not isinstance(rivi, dict):
        return False
    tid = str(rivi.get("id") or "")
    if not tid.startswith("klevra_"):
        return False
    if tid.startswith(LIIKE_ETULIITTEET):
        return True
    a = asetukset_kuvauksesta(rivi.get("description"))
    return bool(a and a.get("liike") is True)


def pida_paalla_ikkunat(rivit):
    """{entiteetti: [(alku, loppu), …]} Klevran riveistä, joilla on «jätä päälle» -ikkuna."""
    ikkunat = {}
    for r in rivit or []:
        if not isinstance(r, dict) or not str(r.get("id") or "").startswith("klevra_"):
            continue
        v = (r.get("variables") or {}).get(PIDA_PAALLA_MUUTTUJA) if isinstance(r.get("variables"), dict) else None
        if not isinstance(v, dict):
            continue
        alku, loppu = str(v.get("alku") or ""), str(v.get("loppu") or "")
        if not alku or not loppu or alku == loppu:
            continue
        for e in v.get("entiteetit") or []:
            if isinstance(e, str) and _ENTITEETTI.match(e) and (alku, loppu) not in ikkunat.setdefault(e, []):
                ikkunat[e].append((alku, loppu))
    return ikkunat


def _pura_suojat(askeleet):
    """Aiemmin kääritty sammutus takaisin tavalliseksi askeleeksi (suojaus lasketaan aina alusta)."""
    ulos = []
    for a in askeleet or []:
        if isinstance(a, dict) and a.get("alias") == PIDA_PAALLA_ALIAS and isinstance(a.get("then"), list):
            ulos.extend(a["then"])
        else:
            ulos.append(a)
    return ulos


def _sammutuksen_kohteet(a):
    """Sammutusaskeleen entiteetit listana, tai None jos askel ei ole sammutus."""
    if not isinstance(a, dict):
        return None
    palvelu = a.get("service") or a.get("action")
    if not isinstance(palvelu, str) or not palvelu.endswith(".turn_off"):
        return None
    e = (a.get("target") or {}).get("entity_id") if isinstance(a.get("target"), dict) else None
    if isinstance(e, str):
        return [e]
    if isinstance(e, list) and all(isinstance(x, str) for x in e):
        return list(e)
    return None


def _suojaa_askeleet(askeleet, ikkunat):
    ulos = []
    for a in _pura_suojat(askeleet):
        kohteet = _sammutuksen_kohteet(a)
        suojattavat = [e for e in (kohteet or []) if e in ikkunat]
        if not suojattavat:
            ulos.append(a)
            continue
        vapaat = [e for e in kohteet if e not in ikkunat]
        if vapaat:
            ulos.append({**a, "target": {**a["target"], "entity_id": vapaat if len(vapaat) > 1 else vapaat[0]}})
        for e in suojattavat:
            ulos.append({
                "alias": PIDA_PAALLA_ALIAS,
                # 🔴 `not` = ei yksikään ehdoista (HA:n NOR): sammutetaan vain, kun mikään ikkuna ei ole käynnissä.
                # Aikaehto ylittää keskiyön itse, jos alku > loppu.
                "if": [{"condition": "not", "conditions": [
                    {"condition": "time", "after": al, "before": lo} for al, lo in ikkunat[e]]}],
                "then": [{**a, "target": {**a["target"], "entity_id": e}}],
            })
    return ulos


def suojaa_pida_paalla(rivit):
    """Koko automations.yaml: Klevran liikeautomaatioiden sammutukset eivät koske ikkunan laitteita ikkunan aikana.

    Käyttäjän omia rivejä ei kosketa. Idempotentti: kahdesti ajettu = kerran ajettu."""
    ikkunat = pida_paalla_ikkunat(rivit)
    ulos = []
    for r in rivit or []:
        if _liike_rivi(r) and isinstance(r.get("action"), list):
            r = {**r, "action": _suojaa_askeleet(r["action"], ikkunat)}
        ulos.append(r)
    return ulos


#: ⚡ 1.22.0: lajit, joille tehon saa antaa (sama kuin asetusten «Laitteiden tehot» -valitsin).
TEHO_DOMAINIT = ("light", "switch", "fan", "input_boolean", "media_player", "climate", "humidifier", "remote", "vacuum", "water_heater",
                 "sensor")   # 🧺 #475: kodinkoneen tila-anturi (tekstitila, ei mittari), laskenta.onko_konetila
#: Tehomuutosten kirjoitusviive: tulos lähtee palvelimelle ennen sillan uudelleenlatausta.
TEHO_VIIVE_S = 10


# 🔁 Uudelleenlataus (HALLINTA 94): sallitut tilat ja enimmäiskesto.
LATAA_UUDELLEEN_TILAT = frozenset({"setup_retry", "setup_error", "not_loaded"})
LATAA_UUDELLEEN_AIKARAJA_S = 60

# ⏱ Config flow'n vaiheen (aloitus tai lomakkeen lähetys) enimmäiskesto ennen perumista (HALLINTA 93, koti 10, 19.12.2026).
FLOW_AIKARAJA_S = 30


def _aikaraja_diagnoosi(vaihe, domain, flow):
    """🩺 Turvallinen diagnoosi aikarajasta: Klevran vaihe, domain ja flow'n vaihe (step_id) ennen kutsua. 🔴 EI syötettä, contextia
    eikä muuta flow'n dataa: lomakkeessa voi olla tunnukset."""
    return {
        "sekuntia": FLOW_AIKARAJA_S,
        "vaihe": vaihe,
        "domain": str(domain)[:60] if domain else None,
        "flow_vaihe": str((flow or {}).get("step_id"))[:60] if (flow or {}).get("step_id") else None,
    }


# 🩺 Heartbeatin käynnistymättömien entryjen enimmäismäärä (kutsun koko pysyy pienenä).
EI_KAYNNISSA_KATTO = 20


#: 🌙 Käynnissä olevat hallintatehtävät ja viimeisen valmistumisaika (autopaivitys.heti_esteet).
KESKEN = {"n": 0, "valmis": 0.0}
KAUPPA_VALI_S = 300              # lisäosien uudet versiot haetaan Päivitykset-sivulta enintään näin usein
KAUPPA_LUKU_S = 1
KAUPPA_ODOTUS_S = 4             # muut komennot voivat jonottaa tämän ajan


def hallinta_kesken(nyt: float, hiljaa_s: float = 120) -> bool:
    return KESKEN["n"] > 0 or nyt - KESKEN["valmis"] < hiljaa_s


class Hylatty(Exception):
    """Toiminto hylättiin säännön takia. Viesti on käyttäjälle näytettävä syy. `tiedot` kulkee tulokseen (1.24.0)."""

    def __init__(self, syy, tiedot=None):
        super().__init__(syy)
        self.tiedot = tiedot or {}


def _zha_kentat(tulos):
    """Lomakkeen kenttien nimet (ei arvoja eikä oletuksia) diagnostiikkaan."""
    kaavio = getattr(tulos.get("data_schema"), "schema", None) or {}
    return [str(getattr(k, "schema", k))[:40] for k in kaavio][:20]


def _zha_valinnat(tulos, kentta):
    """Lomakkeen kentän vaihtoehdot (vol.In), esim. ZHA:n porttilista."""
    kaavio = getattr(tulos.get("data_schema"), "schema", None) or {}
    for k, v in kaavio.items():
        if str(getattr(k, "schema", k)) == kentta:
            return list(getattr(v, "container", None) or [])
    return []


ZHA_VERKKO_AIKARAJA_S = 180   # 1.91.3: verkon muodostuksen (form_new_network) progress-odotuksen enimmäisaika


def _zha_tuntematon(hallinta, fid, tulos, laji, vaiheet):
    """🩺 Tuntematon ZHA-vaihe: virta perutaan ja syyn mukana kulkevat vaihe, laji, valikon valinnat ja lomakkeen
    kenttien nimet (ei arvoja), jotta seuraava HA:n muutos nähdään heti sovelluksessa (Home 1 17.12.2026)."""
    if fid:
        try:
            hallinta.async_abort(fid)
        except Exception:  # noqa: BLE001
            pass
    raise Hylatty("zha_tuntematon_vaihe", {
        "zha_vaihe": str(tulos.get("step_id") or "")[:60] or None,
        "zha_laji": str(laji)[:40],
        "zha_valinnat": [str(x)[:60] for x in list(tulos.get("menu_options") or [])][:20],
        "zha_kentat": _zha_kentat(tulos),
        "vaiheet": [str(x)[:60] for x in vaiheet][:20],
    })


def _arvo(x):
    """Enum → arvo. HA:n FlowResultType on enum vanhoissa ja uusissa versioissa."""
    return getattr(x, "value", x)


def _json_turvallinen(x):
    """Kaikki tulos menee JSONina palvelimelle. Tuntematon tyyppi → merkkijono."""
    return json.loads(json.dumps(x, default=str))


def _oletusarvo(avain):
    """voluptuous-merkin oletusarvo, tai None jos sitä ei ole.

    Merkin `default` on voluptuousissa joko kutsuttava tehdas tai UNDEFINED-
    sentinel (ei kutsuttava). Vain tehtaan tulos on oikea oletus.
    """
    tehdas = getattr(avain, "default", None)
    if not callable(tehdas):
        return None
    try:
        arvo = tehdas()
    except Exception:  # noqa: BLE001  oletus, jota ei saa laskettua, jätetään pois
        return None
    if arvo is None or type(arvo).__name__ == "Undefined":
        return None
    return arvo


def _validoijan_muoto(validoija, syvyys=0):
    """Validoijasta ne kentän tiedot, jotka Klevran lomake osaa piirtää.

    Tunnistus on ankkuroitu OMINAISUUKSIIN eikä luokkien nimiin, koska
    voluptuousia ei tuoda tänne lainkaan: `In` tunnetaan `container`-
    kentästä, HA:n selector `selector_type`-kentästä, `All`/`Any`
    `validators`-listasta.
    """
    if validoija is None or syvyys > 3:
        return {}
    ulos = {}
    osat = getattr(validoija, "validators", None)
    if isinstance(osat, (list, tuple)):
        for osa in osat:
            for k, v in _validoijan_muoto(osa, syvyys + 1).items():
                ulos.setdefault(k, v)
        return ulos
    laji = getattr(validoija, "selector_type", None)
    if isinstance(laji, str) and laji:
        ulos["selector"] = {laji: getattr(validoija, "config", None) or {}}
        return ulos
    sailio = getattr(validoija, "container", None)
    if isinstance(sailio, dict):
        ulos["options"] = [[a, b] for a, b in sailio.items()]
        return ulos
    if isinstance(sailio, (list, tuple, set, frozenset)):
        ulos["options"] = [x for x in sailio]
        return ulos
    if validoija is bool:
        return {"type": "boolean"}
    if validoija is int:
        return {"type": "integer"}
    if validoija is float:
        return {"type": "float"}
    if validoija is str:
        return {"type": "string"}
    nimi = getattr(validoija, "__name__", "")
    if nimi == "boolean":
        return {"type": "boolean"}
    if nimi in ("positive_int", "port"):
        return {"type": "integer"}
    if nimi in ("string", "url", "template"):
        return {"type": "string"}
    return ulos


def _kentat_skeemasta(skeema):
    """vol.Schema → kenttälista ILMAN voluptuous_serializea.

    🔴 Kirjoitettu 18.11.2026 (Niko, korjausehdotus #204): kodin Home
    Assistantista puuttui `voluptuous_serialize`, ja koko lisäyslomake jäi
    yhden rivin virheilmoitukseksi — laitetta ei voinut lisätä lainkaan.
    Skeema on sanakirja, jonka avaimet ovat Required/Optional-merkkejä;
    se luetaan tässä itse, jottei lomake riipu yhdestä valinnaisesta
    kirjastosta.
    """
    raaka = getattr(skeema, "schema", skeema)
    if not isinstance(raaka, dict):
        raise TypeError("skeema ei ole sanakirja (%s)" % type(raaka).__name__)
    kentat = []
    for avain, validoija in raaka.items():
        nimi = getattr(avain, "schema", avain)
        kentta = {"name": str(nimi)}
        if type(avain).__name__ == "Required":
            kentta["required"] = True
        oletus = _oletusarvo(avain)
        if oletus is not None:
            kentta["default"] = oletus
        kentta.update(_validoijan_muoto(validoija))
        kentat.append(kentta)
    if not kentat:
        raise ValueError("skeemassa ei ollut yhtään kenttää")
    return kentat


def soittolistat(vastaus, katto=200):
    """MA:n `get_library`-vastaus → [{nimi, uri, kuva}] (vain URI:lliset, katto). Puhdas funktio testiä varten."""
    ulos = []
    for i in (vastaus or {}).get("items") or []:
        if not isinstance(i, dict):
            continue
        uri = str(i.get("uri") or "")
        if not uri:
            continue
        kuva = i.get("image")
        if isinstance(kuva, dict):
            kuva = kuva.get("path") or kuva.get("url")
        ulos.append({"nimi": str(i.get("name") or uri)[:120], "uri": uri[:300],
                     **({"kuva": str(kuva)[:500]} if isinstance(kuva, str) and kuva.startswith("http") else {})})
    return ulos[:katto]


def tarkista_kentat(domain, nimi, tiedot):
    """🎵 HALLINTA 52: palvelut, joiden kaikki kentät tarkistetaan. None = kunnossa, muuten syy.

    play_media: vain Spotifyn, Music Assistantin kirjaston ja radiokanavan (tunnus) URI, ei URL-osoitteita, tunnettu tyyppi ja jonotapa.
    join: 1–RYHMA_MAX media_player-jäsentä. unjoin: ei kenttiä. Tuntematon kenttä → hylätään."""
    if domain != "media_player" or nimi not in ("play_media", "join", "unjoin"):
        return None
    t = {k: v for k, v in (tiedot or {}).items() if k not in KIELLETYT_KENTAT}
    if nimi == "play_media":
        if set(t) - {"media_content_id", "media_content_type", "enqueue"}:
            return "kentat_ei_kelpaa"
        if not isinstance(t.get("media_content_id"), str) or not re.fullmatch(MEDIA_URI, t["media_content_id"]):
            return "media_ei_kelpaa"
        if t.get("media_content_type") not in MEDIA_TYYPIT:
            return "media_ei_kelpaa"
        if "enqueue" in t and t["enqueue"] not in MEDIA_JONO:
            return "kentat_ei_kelpaa"
        return None
    if nimi == "join":
        j = t.get("group_members")
        if set(t) - {"group_members"} or not isinstance(j, list) or not 1 <= len(j) <= RYHMA_MAX:
            return "kentat_ei_kelpaa"
        if not all(isinstance(x, str) and re.fullmatch(r"media_player\.[a-z0-9_]{1,250}", x) for x in j):
            return "kentat_ei_kelpaa"
        return None
    return "kentat_ei_kelpaa" if t else None


_ENTITEETTI = re.compile(r"[a-z_]+\.[a-z0-9_]+")


def kelpaa_tunnus(entiteetti) -> bool:
    """Täsmälleen yksi entiteetti. Home Assistant hyväksyisi myös isot kirjaimet ja pilkulla erotellut tunnukset, joita tarkistukset eivät tunne."""
    return isinstance(entiteetti, str) and _ENTITEETTI.fullmatch(entiteetti) is not None


def tarkista_palvelu(entiteetti, palvelu, tiedot=None):
    """Kaksi porttia jokaiselle palvelukutsulle. (domain, nimi) tai (None, syy).

    🔴 YKSI SÄÄNTÖ, YKSI PAIKKA. Tämä oli ennen kopioituna `__init__.py`:n
    komentopolkuun. Kun automaatioiden kirjoitus tuli kolmanneksi kutsujaksi
    (19.11.2026), kaksi kopiota olisi ollut kolme — ja kolmas ajautuu
    ensimmäisenä erilleen. Nyt kaikki kolme kysyvät samalta funktiolta.

    1) Palvelu on domainin sallitulla listalla (`SALLITUT`).
    2) Palvelun domain on SAMA kuin entiteetin domain. Ilman tätä
       `climate.set_temperature` menisi water_heater-entiteetille — se vika
       oli palvelimen puolella 10.11.2026.
    """
    entiteetti = str(entiteetti or "")
    palvelu = str(palvelu or "")
    if not entiteetti or "." not in palvelu or "." not in entiteetti:
        return None, "vaillinainen_komento"
    if not kelpaa_tunnus(entiteetti):
        return None, "entiteetti_ei_kelpaa"
    domain, nimi = palvelu.split(".", 1)
    if nimi not in SALLITUT.get(domain, set()):
        return None, "palvelu_ei_sallittu"
    if entiteetti.split(".")[0] != domain:
        return None, "palvelu_ei_sovi_entiteetille"
    syy = tarkista_kentat(domain, nimi, tiedot)   # 🎵 HALLINTA 52: play_media, join, unjoin
    if syy:
        return None, syy
    return (domain, nimi), None


def puhdista_tiedot(tiedot, entiteetti):
    """Palvelukutsun kentät: kielletyt pois, entity_id aina paikallisesti."""
    puhdas = {k: v for k, v in (tiedot or {}).items() if k not in KIELLETYT_KENTAT}
    puhdas["entity_id"] = entiteetti
    return puhdas


class Hallinta:
    """Nimetyt hallintatoiminnot. Yksi instanssi per silta."""

    def __init__(self, hass, jaettu=None, rajattu=None):
        self.hass = hass
        # 🧩 1.17.0: «Jaettavat laitteet» -rajaus. Ryhmään saa vain jaettuja laitteita.
        self.jaettu = jaettu
        # 🔴 1.110.0 (Niko 19.12.2026 «vain_omistaja» omassa kodissa): silta antaa `jaettu`-funktion AINA, joten pelkkä
        # `jaettu is not None` piti jokaista kotia rajattuna ja esti laite_kaytto-, entiteetti_ota_kayttoon- ja
        # slzb_rooli_vaihda-toiminnot kaikilta. Rajaus on päällä vain, kun «Jaettavat laitteet» -suodatin on asetettu.
        self.rajattu = rajattu
        # Flow't, jotka Klevra aloitti. Vain näitä (ja HA:n löytämiä) saa jatkaa.
        self.omat_flowt = set()
        # ⚡ 1.22.0: config entry (asetetaan __init__.py:ssä; YAML-asennuksessa None) ja odottavat tehot.
        self.entry = None
        self._tehomuutokset = {}
        self._liitetytmuutokset = {}
        self._tehoajastin = None
        # ⏱ Home 1 18.12.2026 (LK Systems, jatkuva 401): milloin entry nähtiin ensimmäisen kerran tilassa setup_retry/setup_error.
        # {entry_id: (tila, aika)}. Muistissa: HA:n ConfigEntry ei kerro uudelleenyritysten alkua.
        self._ei_kaynnissa = {}

    def _ei_kaynnissa_alkaen(self, entry_id, tila, nyt=None):
        """ISO-aika, josta asti entry on ollut setup_retry/setup_error (sama tila), tai None."""
        if getattr(self, "_ei_kaynnissa", None) is None:
            self._ei_kaynnissa = {}
        if tila not in ("setup_retry", "setup_error"):
            self._ei_kaynnissa.pop(entry_id, None)
            return None
        aiempi = self._ei_kaynnissa.get(entry_id)
        if not aiempi or aiempi[0] != tila:
            from datetime import datetime, timezone

            aiempi = (tila, (nyt or datetime.now(timezone.utc)).isoformat(timespec="seconds"))
            self._ei_kaynnissa[entry_id] = aiempi
        return aiempi[1]

    def ei_kaynnissa_koonti(self):
        """🩺 Heartbeatiin (Home 1 / Niko 19.12.2026): käynnistymättömät entryt, joista palvelin voi ajaa diagnoosin itse.
        🔴 Vain domain, tila, alkaen ja iot_class: EI otsikkoa (LK:n otsikko on sähköposti), EI HA:n reason-tekstiä, EI entry_id:tä.
        Ei koskaan heitä: heartbeat lähtee aina."""
        rivit = []
        try:
            for e in self.hass.config_entries.async_entries():
                if e.domain in HALLINTA_KIELLETYT or getattr(e, "disabled_by", None):
                    continue
                tila = str(_arvo(e.state))
                alkaen = self._ei_kaynnissa_alkaen(e.entry_id, tila)
                if alkaen and len(rivit) < EI_KAYNNISSA_KATTO:
                    rivit.append({"domain": str(e.domain)[:64], "tila": tila, "alkaen": alkaen, "iot_class": self._iot_luokka_tilaan(e.domain)})
        except Exception:  # noqa: BLE001  tieto, ei edellytys
            return []
        return rivit

    # ── Pääportti ────────────────────────────────────────────────────────────

    async def suorita(self, toiminto, tiedot):
        """Suorita yksi toiminto. Palauttaa (ok, tulos). Ei koskaan heitä."""
        # 🌙 Heti-päivitys (autopaivitys.heti_esteet): käynnissä oleva tai juuri valmistunut hallintatehtävä (ZHA/Z-Wave/Thread-muodostus,
        # laiteliitos…) estää HA:n uudelleenkäynnistyksen. Päivitystoiminnot eivät laske itseään.
        laske = not str(toiminto).startswith(("itsepaivita", "autopaivitys", "nettinopeus"))   # nopeusmittaus ei ole itse oma esteensä
        if laske:
            KESKEN["n"] += 1
        try:
            return self._ilman_autoa(*await self._suorita(toiminto, tiedot))
        finally:
            if laske:
                KESKEN["n"] -= 1
                KESKEN["valmis"] = time.time()

    def _ilman_autoa(self, ok, tulos):
        """🚗 Auton rekisteri- ja valmistenumero eivät lähde kodista minkään toiminnon tuloksessa."""
        try:
            return ok, autotiedot.peita(autotiedot.peitto(self.hass), tulos)
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: tulosta ei voitu lähettää (%s)", type(e).__name__)
            return False, {"syy": "virhe"}

    async def _suorita(self, toiminto, tiedot):
        try:
            if toiminto not in HALLINTA_TOIMINNOT:
                raise Hylatty("toiminto_ei_sallittu")
            tiedot = tiedot if isinstance(tiedot, dict) else {}
            try:
                tiedot = lomakesalaus.avaa(self.hass, toiminto, tiedot)
            except lomakesalaus.EiAvaudu:
                raise Hylatty("lomake_ei_avautunut") from None
            tiedot = autotiedot.oikeat(self.hass, toiminto, tiedot)
            # 🚗📒 Ajokirjan asetus: Polestarin matkamittarin lähtevä tunnus → kodin oma. Rajaus tarkistetaan ilman muunnettua kenttää.
            tiedot, tarkistettava = autotiedot.ajokirjan_mittari(self.hass, toiminto, tiedot)
            if autotiedot.koskee(self.hass, toiminto, tarkistettava):
                raise Hylatty(autotiedot.SYY)
            f = getattr(self, "_" + toiminto)
            return True, _json_turvallinen(await f(tiedot))
        except Hylatty as e:
            # Ilman syykoodia: `viesti` näytetään sellaisenaan myös sovelluksen vanhassa versiossa (_kaynnista_uudelleen).
            return False, {**_json_turvallinen(getattr(e, "tiedot", {}) or {}), **({"syy": str(e)} if str(e) else {})}
        except Exception as e:  # noqa: BLE001
            # 🔴 Syy palautetaan käyttäjälle, ei nielaista: «ei onnistunut» ilman
            # syytä jättäisi hänet arvaamaan, ja juuri siksi hän ei mene HA:han.
            # 🚗 Virheen tekstissä voi olla auton entiteetin tunnus tai nimi: sama peitto kuin tuloksissa, myös lokiin.
            viesti = autotiedot.teksti(self.hass, e)
            _LOGGER.warning("Klevra-hallinta: %s epäonnistui: %s", toiminto, viesti)
            return False, {"syy": "virhe", "viesti": viesti[:300]}

    # ── 🔎 Laitteen haku lähiverkosta (HALLINTA 70, laitehaku.py) ────────────────────────────────────────

    async def _oma_verkko(self):
        """HA:n oma IPv4-osoite ja prefix [(ip, prefix)] oletusadapterista; [] jos adapteria ei saatu (haku ei arvaa aliverkkoa)."""
        osoitteet = []
        try:
            from homeassistant.components.network import async_get_adapters

            adapterit = [a for a in await async_get_adapters(self.hass) if a.get("enabled")]
            oletus = [a for a in adapterit if a.get("default")]
            for a in (oletus or adapterit):
                for v4 in a.get("ipv4") or []:
                    if v4.get("address"):
                        osoitteet.append((str(v4["address"]), v4.get("network_prefix") or 24))
        except Exception as e:  # noqa: BLE001  verkkoadapteria ei saatu: haku ei arvaa aliverkkoa
            _LOGGER.debug("Klevra-laitehaku: verkkoadapterit eivät auenneet: %s", e)
        return osoitteet

    async def _laitehaku(self, tiedot):
        """«Etsi lähiverkosta»: kodin oman /24-aliverkon laitteet, jotka vastaavat integraation protokollalla (Vallox: WebSocket, portti 80).
        Vain tuetut domainit (laitehaku.KOHTEET); haku tehdään vain tästä komennosta, ei taustalla."""
        from . import laitehaku

        domain = str(tiedot.get("domain") or "").strip().lower()
        if domain not in laitehaku.KOHTEET:
            raise Hylatty("laitehaku_ei_tuettu")
        osoitteet = await self._oma_verkko()
        if not osoitteet:
            raise Hylatty("verkkoa_ei_loytynyt")
        tulos = await laitehaku.hae(domain, osoitteet)
        if not tulos["aliverkot"]:
            raise Hylatty("verkko_ei_sopiva")        # ei yksityistä lähiverkkoa (esim. vain Dockerin sisäverkko)
        return {"domain": domain, **tulos}

    # ── 🔑 Sovellustunnus OAuth2-integraatiolle (HALLINTA 76, sovellustunnus.py) ───────────────────────────

    async def _sovellustunnus_aseta(self, tiedot):
        """Client ID HA:n Sovellustunnuksiin (ViCare: missing_credentials). Vain tuetut domainit; Client ID ei kokonaisena lokiin tai vastaukseen."""
        from . import sovellustunnus

        muisti = self.hass.data.setdefault("klevra_sovellustunnukset", {})
        try:
            return await sovellustunnus.aseta(self.hass, tiedot.get("domain"), tiedot.get("client_id"), muisti)
        except sovellustunnus.SovellustunnusVirhe as e:
            raise Hylatty(str(e)) from None

    # ── 🧩 Laiteryhmät (1.17.0, Niko 14.12.2026) ─────────────────────────────
    #
    # «tietyn ryhmän voi myös liittää ajastukseen … ryhmä ilta jossa on tietyt laitteet». Ryhmä on kodin oma kytkin
    # (switch.py), joten ajastukset ja vahdit ohjaavat sitä kuin mitä tahansa laitetta, myös nettikatkossa.

    def _ryhmat_olio(self):
        r = self.hass.data.get("klevra_ryhmat")
        if r is None:
            # YAML-asennuksessa ei ole config entryä eikä siis kytkinalustaa.
            raise Hylatty("ryhmat_ei_kaytossa")
        return r

    async def _ryhmat(self, _tiedot):
        return {"ryhmat": self._ryhmat_olio().lista()}

    async def _ryhma_tallenna(self, tiedot):
        from .ryhmat import RYHMA_KATTO, RyhmaVirhe, ryhma_id, tarkista

        r = self._ryhmat_olio()
        rid = ryhma_id(tiedot.get("id") or tiedot.get("nimi"))
        if not rid:
            raise Hylatty("ryhman_nimi_puuttuu")
        if rid not in r.data and len(r.data) >= RYHMA_KATTO:
            raise Hylatty("liikaa_ryhmia")
        olemassa = {s.entity_id for s in self.hass.states.async_all()}
        omat = {e.entity_id for e in r.entiteetit.values() if e.entity_id}
        try:
            nimi, jasenet = tarkista(tiedot.get("nimi"), tiedot.get("jasenet"), olemassa, omat, self.jaettu)
        except RyhmaVirhe as e:
            raise Hylatty(str(e)) from None
        e = await r.aseta(rid, nimi, jasenet)
        if "huone" in tiedot and e.entity_id:
            from homeassistant.helpers import area_registry, entity_registry

            er = entity_registry.async_get(self.hass)
            if er.async_get(e.entity_id):
                huone = str(tiedot.get("huone") or "").strip()[:60]
                alue = None
                if huone:
                    ar = area_registry.async_get(self.hass)
                    alue = (ar.async_get_area_by_name(huone) or ar.async_create(huone)).id
                er.async_update_entity(e.entity_id, area_id=alue)
        return {"ryhma": r.kuvaus(rid)}

    async def _ryhma_poista(self, tiedot):
        from .ryhmat import ryhma_id

        r = self._ryhmat_olio()
        rid = ryhma_id(tiedot.get("id"))
        if not rid or rid not in r.data:
            raise Hylatty("ryhmaa_ei_loydy")
        await r.poista(rid)
        return {"poistettu": rid}

    # ── Tila ─────────────────────────────────────────────────────────────────

    def _iot_luokka_tilaan(self, domain):
        """Integraation iot_class manifestista tai None (ladattu integraatio; ei kaada tilaa)."""
        try:
            from homeassistant.loader import async_get_loaded_integration

            from .laitetunnus import iot_luokka

            return iot_luokka(async_get_loaded_integration(self.hass, domain))
        except Exception:  # noqa: BLE001  tieto, ei edellytys
            return None

    async def _integraatio_lataa_uudelleen(self, tiedot):
        """🔁 HALLINTA 94 (koti 10, 19.12.2026): käynnistymätön entry ladataan uudelleen. Aiemmin «Yritä uudelleen» aloitti uuden
        lisäyksen, ja single_config_entry-integraatio vastasi «oli jo liitetty». Vain Klevran katalogin integraatiot, ei kiellettyjä,
        ei käytöstä poistettuja eikä jo käynnissä olevia."""
        import asyncio

        entry_id = str(tiedot.get("entry_id") or "")
        e = self.hass.config_entries.async_get_entry(entry_id) if entry_id else None
        if e is None:
            raise Hylatty("integraatio_ei_loydy")
        if e.domain in HALLINTA_KIELLETYT or e.domain not in HALLINTA_KATALOGI:
            raise Hylatty("integraatio_ei_luettelossa")
        if getattr(e, "disabled_by", None):
            raise Hylatty("integraatio_pois_kaytosta")
        tila = str(_arvo(e.state))
        if tila not in LATAA_UUDELLEEN_TILAT:
            raise Hylatty("integraatio_jo_kaynnissa" if tila == "loaded" else "integraatio_tila_ei_salli", {"tila": tila})
        try:
            ok = await asyncio.wait_for(self.hass.config_entries.async_reload(entry_id), LATAA_UUDELLEEN_AIKARAJA_S)
        except asyncio.TimeoutError as err:
            raise Hylatty("integraatio_lataus_aikaraja", {"sekuntia": LATAA_UUDELLEEN_AIKARAJA_S}) from err
        uusi = str(_arvo(e.state))
        tulos = {"entry_id": entry_id, "domain": e.domain, "ladattu": bool(ok) and uusi == "loaded", "tila": uusi}
        syy = getattr(e, "reason", None)
        if uusi != "loaded" and isinstance(syy, str) and syy.strip():
            tulos["syy"] = syy.strip()[:200]
        if uusi != "loaded":
            tulos["iot_class"] = self._iot_luokka_tilaan(e.domain)
            vahti = self.hass.data.get("klevra_ipvahti")
            if e.domain == "vallox" and vahti is not None:
                self.hass.async_create_task(vahti.hae_heti(e))   # osoite on voinut vaihtua: haku taustalla, vastaus ei odota
        return tulos

    async def _tila(self, _tiedot):
        try:
            from homeassistant.const import __version__ as ha_versio
        except Exception:  # noqa: BLE001  versio on tieto, ei edellytys
            ha_versio = None
        merkinnat = []
        for e in self.hass.config_entries.async_entries():
            if e.domain in HALLINTA_KIELLETYT:
                continue
            tila_e = str(_arvo(e.state))
            rivi = {
                "entry_id": e.entry_id,
                "domain": e.domain,
                "otsikko": str(e.title)[:80],
                "tila": tila_e,
                "poissa_kaytosta": bool(getattr(e, "disabled_by", None)),
            }
            # ☁️ HALLINTA 94 (koti 10, 19.12.2026): iot_class, koska HA:n reason on tyhjä koordinaattorin ensimmäisen päivityksen
            # epäonnistuessa (ConfigEntryNotReady() ilman viestiä) — pilvi-integraatiolle ei silloin näytetä laiteohjetta (osoite, verkko).
            if tila_e != "loaded":
                rivi["iot_class"] = self._iot_luokka_tilaan(e.domain)
            # 🔌 HALLINTA 67 (Home 1 17.12.2026, Vallox): HA luo entryn ennen latausta, ja `reason` kertoo miksi setup_error / setup_retry.
            # Vain kun entry ei ole käynnissä; teksti katkaistaan eikä sisällä muuta kuin HA:n oman syyn.
            syy = getattr(e, "reason", None)
            if tila_e != "loaded" and isinstance(syy, str) and syy.strip():
                rivi["syy"] = syy.strip()[:200]
            # ⏱ Ei käynnissä alkaen (ISO): sovellus kertoo 15 min jälkeen, että kirjautuminen tai yhteys on epäonnistunut pitkään.
            # Mitataan Klevran ensimmäisestä havainnosta (tila luetaan sovelluksesta), joten aika on enintään todellinen kesto.
            alkaen = self._ei_kaynnissa_alkaen(e.entry_id, tila_e)
            if alkaen:
                rivi["ei_kaynnissa_alkaen"] = alkaen
            merkinnat.append(rivi)
        domainit = {m["domain"] for m in merkinnat}
        komponentit = set(getattr(self.hass.config, "components", set()) or set())
        return {
            "ha_versio": ha_versio,
            "kieli": getattr(self.hass.config, "language", None),
            "supervisor": "hassio" in komponentit,
            "zigbee": "zha" in domainit,
            "matter": "matter" in domainit,
            "thread": "thread" in domainit or "otbr" in domainit,
            "integraatiot": sorted(merkinnat, key=lambda m: (m["domain"], m["otsikko"])),
            "loydettyja": len(self._loydetyt_lista()),
        }

    # ── Löydetyt ─────────────────────────────────────────────────────────────

    def _loydetyt_lista(self):
        ulos = []
        for f in self.hass.config_entries.flow.async_progress():
            konteksti = f.get("context") or {}
            lahde = konteksti.get("source")
            if lahde in (None, "user", "ignore") or f.get("handler") in HALLINTA_KIELLETYT:
                continue
            ulos.append({
                "flow_id": f.get("flow_id"),
                "domain": f.get("handler"),
                "vaihe": f.get("step_id"),
                "lahde": lahde,
                "nimi": _json_turvallinen(konteksti.get("title_placeholders") or {}),
            })
        return ulos

    async def _loydetyt(self, _tiedot):
        lista = self._loydetyt_lista()
        for x in lista:
            x["integraatio"] = await self._integraation_nimi(x["domain"])
        await self._laitenimet(lista)
        return {"loydetyt": lista}

    _LAITENIMI_AIKA_S = 600   # laitteita ei kysellä joka haulla (sovellus hakee 15 s välein)

    async def _laitenimet(self, lista):
        """🏷️ Löydetyille Shelly-laitteille `laitenimi`: laitteen oma nimi lähiverkosta (shellynimi.py). Vain luku, välimuistissa,
        virhe ei kaada hakua. Isäntä: flow'n oma host, muuten mDNS-nimi `<löydön nimi>.local`."""
        import asyncio
        import time

        from . import shellynimi as SN

        valimuisti = self.__dict__.setdefault("_laitenimi_valimuisti", {})
        nyt = time.monotonic()
        kohteet = [x for x in lista if x.get("domain") == "shelly" and x.get("flow_id")]
        if not kohteet:
            return
        try:
            import aiohttp
            from homeassistant.helpers.aiohttp_client import async_get_clientsession

            istunto = async_get_clientsession(self.hass)
        except Exception:  # noqa: BLE001 — testit ilman Home Assistantia
            return

        async def hae_json(url):
            async with istunto.get(url, timeout=aiohttp.ClientTimeout(total=3)) as r:
                if r.status != 200:
                    return None
                return await r.json(content_type=None)

        sem = asyncio.Semaphore(8)

        async def yksi(x):
            avain = x["flow_id"]
            vanha = valimuisti.get(avain)
            if vanha and nyt - vanha[0] < self._LAITENIMI_AIKA_S:
                x["laitenimi"] = vanha[1]
                return
            tehdas = (x.get("nimi") or {}).get("name") if isinstance(x.get("nimi"), dict) else None
            vuo = getattr(getattr(self.hass.config_entries.flow, "_progress", {}), "get", lambda _k: None)(avain)
            isanta = getattr(vuo, "host", None) or (f"{tehdas}.local" if isinstance(tehdas, str) and tehdas.strip() else None)
            nimi = None
            if isanta:
                async with sem:
                    nimi = await SN.hae_nimi(hae_json, str(isanta), tehdas)
            valimuisti[avain] = (nyt, nimi)
            x["laitenimi"] = nimi

        try:
            await asyncio.wait_for(asyncio.gather(*(yksi(x) for x in kohteet), return_exceptions=True), timeout=12)
        except Exception:  # noqa: BLE001 — aikaraja: loput jäävät ilman nimeä
            pass

    async def _integraation_nimi(self, domain):
        try:
            from homeassistant.loader import async_get_integration

            return (await async_get_integration(self.hass, domain)).name
        except Exception:  # noqa: BLE001  nimi on koriste; domain riittää
            return domain

    # ── Config flow ──────────────────────────────────────────────────────────

    async def _flow_aloita(self, tiedot):
        domain = str(tiedot.get("domain") or "")
        if domain not in HALLINTA_KATALOGI or domain in HALLINTA_KIELLETYT:
            raise Hylatty("integraatio_ei_luettelossa")
        import asyncio

        # ⏱ AIKARAJA myös aloitukselle (HALLINTA 93, koti 10, 19.12.2026). flow_id:tä ei aikarajalla vielä tiedetä: perutaan tämän domainin
        # käyttäjän (source user) flowt, joita ei ollut ennen kutsua — vain se, jonka tämä kutsu aloitti.
        ennen = {f.get("flow_id") for f in self.hass.config_entries.flow.async_progress()}
        try:
            tulos = await asyncio.wait_for(
                self.hass.config_entries.flow.async_init(domain, context={"source": "user"}), FLOW_AIKARAJA_S
            )
        except asyncio.TimeoutError as e:
            uudet = [
                f for f in self.hass.config_entries.flow.async_progress()
                if f.get("handler") == domain and f.get("flow_id") not in ennen
                and (f.get("context") or {}).get("source") in (None, "user")
            ]
            for f in uudet:
                try:
                    self.hass.config_entries.flow.async_abort(f.get("flow_id"))
                except Exception:  # noqa: BLE001  flow on voinut jo päättyä
                    pass
            raise Hylatty("flow_aikaraja", _aikaraja_diagnoosi("flow_aloita", domain, uudet[0] if uudet else None)) from e
        except Exception as e:  # noqa: BLE001  vain integraation puuttuminen muutetaan, muu nousee sellaisenaan
            # 🧩 Integraatiota ei ole levyllä (HACS-lataus puuttuu): HA nostaa UnknownHandlerin ilman viestiä, ja yleinen
            # käsittelijä raportoisi sen «virheenä» (koti 10, 19.12.2026: «Palvelimella tapahtui virhe»). Nimellä, jotta
            # tämä ei riipu HA:n moduulista testeissä.
            if type(e).__name__ == "UnknownHandler":
                raise Hylatty("integraatio_ei_asennettu") from e
            raise
        if tulos.get("flow_id") and _arvo(tulos.get("type")) not in ("create_entry", "abort"):
            self.omat_flowt.add(tulos["flow_id"])
        return await self._sarjoita(tulos)

    def _saako_koskea(self, flow_id):
        """Flow on Klevran oma tai HA:n itse löytämä. Muuten Hylatty.

        🔴 KAKSI ERI SYYTÄ, EI YHTÄ. [Niko 18.11.2026, ehdotus #202 / issue #206]
        Aiemmin tämä palautti `None` kolmesta eri syystä ja kutsuja käänsi
        jokaisen samaksi virheeksi: «Tätä lisäystä ei aloitettu Klevrasta, eikä
        se ole Home Assistantin löytämä laite.» Nikon kuvassa se luki löydetyn
        laitteen päällä — ja väite oli epätosi: laite OLI HA:n löytämä, mutta
        «Löydetyt laitteet» -lista oli vanha, eikä sen `flow_id` ollut enää
        käynnissä. S48: tilakoodi kertoo sen mitä tapahtui, ei sitä mikä on
        lähin olemassa oleva koodi.

          flow_id tyhjä tai ei enää käynnissä → `flow_vanhentunut` (lista vanha)
          flow käynnissä mutta HA:n oma       → `flow_ei_klevran`  (ei kosketa)
        """
        if not flow_id:
            raise Hylatty("flow_vanhentunut")
        for f in self.hass.config_entries.flow.async_progress():
            if f.get("flow_id") != flow_id:
                continue
            if f.get("handler") in HALLINTA_KIELLETYT:
                raise Hylatty("flow_ei_klevran")
            lahde = (f.get("context") or {}).get("source")
            if flow_id in self.omat_flowt or lahde not in (None, "user"):
                return f
            raise Hylatty("flow_ei_klevran")
        raise Hylatty("flow_vanhentunut")

    async def _flow_jatka(self, tiedot):
        flow_id = str(tiedot.get("flow_id") or "")
        kesken = self._saako_koskea(flow_id)
        syote = tiedot.get("syote")
        # 🔴 None on HA:ssa «näytä nykyinen vaihe». Löydetty laite avataan
        # näin: ensin None (lomake/vahvistus), sitten käyttäjän syöte.
        if syote is not None and not isinstance(syote, dict):
            raise Hylatty("syote_ei_kelpaa")
        if isinstance(syote, dict):
            syote = {str(k)[:60]: v for k, v in list(syote.items())[:40]}
            if kesken.get("handler") == autotiedot.ALUSTA:
                syote = autotiedot.lomakkeen_syote(self.hass, flow_id, syote)
        # ⏱ AIKARAJA (koti 10, 19.12.2026: LK:n myLK-kirjautuminen lomakkeen lähetyksessä roikkui, ja sovellus jäi odottamaan).
        # Integraation oma verkkokutsu voi jäädä ilman aikarajaa; flow perutaan, ettei se jää auki (single_config_entry estäisi uuden).
        import asyncio

        try:
            tulos = await asyncio.wait_for(
                self.hass.config_entries.flow.async_configure(flow_id, syote), FLOW_AIKARAJA_S
            )
        except asyncio.TimeoutError as e:
            try:
                self.hass.config_entries.flow.async_abort(flow_id)
            except Exception:  # noqa: BLE001  flow on voinut jo päättyä
                pass
            self.omat_flowt.discard(flow_id)
            raise Hylatty("flow_aikaraja", _aikaraja_diagnoosi("flow_jatka", (kesken or {}).get("handler"), kesken)) from e
        if _arvo(tulos.get("type")) in ("create_entry", "abort"):
            self.omat_flowt.discard(flow_id)
        return await self._sarjoita(tulos)

    def _lisaa_kaikki(self):
        if getattr(self, "_lk_olio", None) is None:
            from .lisaakaikki import LisaaKaikki

            # 🔴 yksi olio per HA: Hallinta-olioita on useita (silta, itsepäivitys), työn tila ei saa jakautua
            data = getattr(self.hass, "data", None)
            if isinstance(data, dict):
                self._lk_olio = data.setdefault("klevra_lisaa_kaikki", LisaaKaikki(self))
            else:
                self._lk_olio = LisaaKaikki(self)
        return self._lk_olio

    async def _loydetyt_lisaa(self, tiedot):
        """➕ HALLINTA 112: «Lisää kaikki» taustalla. {flow_idt: [...]} → työn kuvaus; tila kysytään loydetyt_lisaa_tila."""
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        return await self._lisaa_kaikki().aloita(tiedot.get("flow_idt"))

    async def _loydetyt_lisaa_tila(self, _tiedot):
        return await self._lisaa_kaikki().tila()

    async def _flow_peru(self, tiedot):
        flow_id = str(tiedot.get("flow_id") or "")
        self._saako_koskea(flow_id)
        self.hass.config_entries.flow.async_abort(flow_id)
        self.omat_flowt.discard(flow_id)
        return {"peruttu": flow_id}

    async def _kaannokset(self, domain):
        """Kenttien ja vaiheiden suomenkieliset (tai englanninkieliset) nimet."""
        try:
            from homeassistant.helpers.translation import async_get_translations

            kieli = getattr(self.hass.config, "language", None) or "en"
            k = await async_get_translations(self.hass, kieli, "config", [domain])
            if not k and kieli != "en":
                k = await async_get_translations(self.hass, "en", "config", [domain])
            return k or {}
        except Exception:  # noqa: BLE001  ilman käännöksiä näytetään kenttien nimet
            return {}

    async def _sarjoita(self, tulos):
        """FlowResult → JSON, jonka Klevra osaa piirtää lomakkeeksi."""
        tyyppi = str(_arvo(tulos.get("type")))
        domain = tulos.get("handler")
        vaihe = tulos.get("step_id")
        k = await self._kaannokset(domain) if domain else {}
        etu = f"component.{domain}.config"
        ulos = {
            "tyyppi": tyyppi,
            "flow_id": tulos.get("flow_id"),
            "domain": domain,
            "vaihe": vaihe,
            "otsikko": k.get(f"{etu}.step.{vaihe}.title") or tulos.get("title"),
            "kuvaus": k.get(f"{etu}.step.{vaihe}.description"),
            "selitteet": tulos.get("description_placeholders") or {},
            "virheet": {
                kentta: k.get(f"{etu}.error.{avain}") or avain
                for kentta, avain in (tulos.get("errors") or {}).items()
            },
        }
        if tyyppi == "abort":
            syy = tulos.get("reason")
            ulos["syy"] = syy
            ulos["syy_teksti"] = k.get(f"{etu}.abort.{syy}") or syy
        if tyyppi == "create_entry":
            # 🔴 `result` on ConfigEntry-olio ja `data` voi sisältää tunnukset.
            # Palautetaan vain otsikko — Klevra ei tarvitse muuta.
            ulos["luotu"] = str(tulos.get("title") or domain)[:80]
        # FlowResultType.EXTERNAL_STEP:n arvo on "external" (ei "external_step").
        if tyyppi in ("external", "external_step"):
            ulos["url"] = tulos.get("url")
        if tyyppi == "progress":
            ulos["edistyminen"] = tulos.get("progress_action")
        if tyyppi == "menu":
            valikko = tulos.get("menu_options") or []
            if isinstance(valikko, dict):
                ulos["valikko"] = [{"arvo": a, "nimi": n} for a, n in valikko.items()]
            else:
                ulos["valikko"] = [
                    {"arvo": a, "nimi": k.get(f"{etu}.step.{vaihe}.menu_options.{a}") or a}
                    for a in valikko
                ]
        skeema = tulos.get("data_schema")
        if skeema is not None:
            ulos["kentat"] = self._kentat(skeema, k, f"{etu}.step.{vaihe}")
        if domain == autotiedot.ALUSTA:
            ulos = autotiedot.lomake(self.hass, tulos.get("flow_id"), ulos)
        return ulos

    def _kentat(self, skeema, k, polku):
        try:
            import homeassistant.helpers.config_validation as cv
            from voluptuous_serialize import convert

            kentat = convert(skeema, custom_serializer=cv.custom_serializer)
        except Exception as e:  # noqa: BLE001
            # 🔴 `voluptuous_serialize` puuttui Nikon Home Assistantista
            # 18.11.2026 ja lomake jäi yhdeksi punaiseksi riviksi. Kirjasto on
            # mukavuus, ei ehto: skeema luetaan tarvittaessa itse.
            _LOGGER.debug("voluptuous_serialize ei käytettävissä (%s) — luetaan skeema itse", e)
            try:
                kentat = _kentat_skeemasta(skeema)
            except Exception as e2:  # noqa: BLE001
                # 🔴 Ilman kenttiä lomaketta ei voi täyttää. Kerrotaan se suoraan.
                return [{"name": "_", "virhe": f"kenttiä ei saatu luettua: {str(e2)[:120]}"}]
        for kentta in kentat:
            nimi = kentta.get("name")
            kentta["otsikko"] = k.get(f"{polku}.data.{nimi}") or nimi
            ohje = k.get(f"{polku}.data_description.{nimi}")
            if ohje:
                kentta["ohje"] = ohje
        return kentat

    # ── 🔗 Kytkimen kanavan sidonta valoon (1.18.0, Niko 14.12.2026) ────────────
    #
    # «laitteen alla … pystyisin parittamaan sille kytkimen … neljä kanavainen painike voisi valita mikä kanava
    # ohjaa». Zigbeen suora sidonta (ZDO Bind_req) valitulta kanavalta valolle: toimii myös ilman Home
    # Assistantia, eikä vie laitteita pois verkosta (ei Touchlinkiä). Säännöt: sidonta.py.

    def _zha(self):
        try:
            from homeassistant.components.zha.helpers import get_zha_gateway

            return get_zha_gateway(self.hass)
        except Exception:  # noqa: BLE001  ZHA puuttuu tai ei ole käynnissä
            raise Hylatty("zigbee_ei_kaytossa") from None

    @staticmethod
    def _zdo_tyypit():
        import zigpy.zdo.types as zdo_types

        return zdo_types

    def _zha_laite(self, gw, tunniste):
        """HA:n laite- tai entiteettitunniste → (HA-laite, ZHA-laite)."""
        from homeassistant.helpers import device_registry, entity_registry

        t = str(tunniste or "")
        dr = device_registry.async_get(self.hass)
        laite = dr.async_get(t)
        if laite is None and "." in t:
            m = entity_registry.async_get(self.hass).async_get(t)
            laite = dr.async_get(m.device_id) if m is not None and m.device_id else None
        if laite is None:
            raise Hylatty("laitetta_ei_loydy")
        ieee = next((str(i[1]) for i in laite.identifiers if i[0] == "zha"), None)
        if not ieee:
            raise Hylatty("ei_zigbee_laite")
        z = next((d for k, d in gw.devices.items() if str(k).lower() == ieee.lower()), None)
        if z is None:
            raise Hylatty("laitetta_ei_loydy")
        return laite, z

    @staticmethod
    def _klusterit(z):
        return {int(ep): {"in": list(k["in"].keys()), "out": list(k["out"].keys())}
                for ep, k in z.async_get_std_clusters().items()}

    def _sidontavarasto(self):
        if getattr(self, "_sv", None) is None:
            from homeassistant.helpers.storage import Store

            self._sv = Store(self.hass, 1, "klevra.sidonnat")
        return self._sv

    async def _sidontalista(self):
        d = await self._sidontavarasto().async_load()
        rivit = d.get("sidonnat") if isinstance(d, dict) else None
        return [r for r in (rivit or []) if isinstance(r, dict)]

    async def _kytkimet(self, _tiedot):
        """Zigbee-laitteet, joilta lähtee päälle/pois-käsky (kytkimet ja painikkeet), kanavineen."""
        from homeassistant.helpers import area_registry, device_registry

        from .sidonta import kanavat

        gw = self._zha()
        dr = device_registry.async_get(self.hass)
        alueet = {a.id: a.name for a in area_registry.async_get(self.hass).async_list_areas()}
        ulos = []
        for ieee, z in list(gw.devices.items()):
            if getattr(z, "is_coordinator", False):
                continue
            try:
                k = kanavat(self._klusterit(z))
            except Exception:  # noqa: BLE001  yksi outo laite ei kaada listaa
                continue
            if not k:
                continue
            laite = laiterekisteri.laite_tunnisteella(dr, "zha", str(ieee))
            if laite is None:
                continue
            ulos.append({
                "laite_id": laite.id,
                "nimi": str(laite.name_by_user or laite.name or "")[:80],
                "valmistaja": str(laitekentta(laite, "manufacturer") or "")[:60] or None,
                "malli": str(laitekentta(laite, "model") or "")[:60] or None,
                "huone": alueet.get(laite.area_id),
                "kanavat": k,
            })
        ulos.sort(key=lambda x: x["nimi"].lower())
        return {"kytkimet": ulos[:HALLINTA_LAITE_KATTO]}

    # ── 🔘 1.168.0: kytkinten yhteydet, painallukset ja kokeilu (kytkinyhteydet.py). Vain luku ja kuuntelu. ──

    def _kytkinkuuntelu(self):
        from . import kytkinyhteydet

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")     # painallukset kertovat, milloin kotona on oltu
        return kytkinyhteydet.hae(self.hass)

    async def _kytkin_yhteydet(self, _tiedot):
        k = self._kytkinkuuntelu()
        try:
            gw = self._zha()
        except Hylatty:
            gw = None
        return {"kytkin_yhteydet": await k.yhteydet(await self._sidontalista(), gw)}

    async def _kytkin_kokeilu(self, tiedot):
        from .kytkinyhteydet import KytkinVirhe

        try:
            laite = tiedot.get("laite_id")
            return {"kytkin_kokeilu": await self._kytkinkuuntelu().kokeile(
                str(laite) if laite else None, tiedot.get("lue_yhteydet") is True, tiedot.get("jatka"), tiedot.get("kuitattu"), tiedot.get("opeta") is True)}
        except KytkinVirhe as e:
            raise Hylatty(str(e)) from None

    @_yksi_kerrallaan
    async def _kytkin_mallit(self, tiedot):
        """{tiiviste, mallit, esikatselu?, vahvistus?}. Kartta ja sen painikkeiden säännöt vaihtuvat yhdessä tai eivät lainkaan.

        🔴 Jos uusi kartta muuttaisi sääntöä, mitään ei tapahdu ilman omistajan vahvistusta: `esikatselu` kertoo muuttuvat ja tunnuksen `vahvistus`, joka
        palautetaan sellaisenaan. Jos säännöt ehtivät muuttua välissä, tunnus ei täsmää ja omistajalta kysytään uudelleen."""
        import hashlib

        from . import kytkinkohteet as K, kytkinoppi as O
        from .kytkinkohteet_ha import hae
        from .kytkinyhteydet import KytkinVirhe

        ku = self._kytkinkuuntelu()
        try:
            opit = ku.tarkista_mallit(tiedot.get("mallit"), tiedot.get("tiiviste"))
            laitteet = self._zha_osoitteet()
            try:
                ennen = await self.hass.async_add_executor_job(self._lue_automaatiot)
            except Hylatty:
                # 🔴 Tiedosto ei ole juuri nyt lista (omistaja muokkaa sitä). Jos kodissa on opetettu kartta, siinä voi olla myös sääntöjä, joita ei nyt nähdä.
                if ku.opit:
                    raise
                ennen = []
            uudet, muuttuvat = [], []
            for r in ennen:
                if isinstance(r, dict) and str(r.get("id") or "").startswith(K.RIVI_ALKU):
                    uusi, m = O.siirra(r, lambda i: ku._oppi(laitteet[i], opit) if i in laitteet else False)
                    muuttuvat += [{"tunnus": str(r["id"])[len("klevra_"):], "nimi": str(r.get("alias") or "")[:120], "laite_id": laitteet[x["ieee"]], **{k: x[k] for k in ("painike", "tapa", "muutos")}} for x in m]
                    if uusi is None:
                        continue
                    r = uusi
                uudet.append(r)
            vahvistus = hashlib.sha256(repr([str(tiedot.get("tiiviste")), sorted((x["tunnus"], x["laite_id"], x["painike"], str(x["tapa"]), x["muutos"]) for x in muuttuvat)]).encode()).hexdigest()[:16] if muuttuvat else None
            if tiedot.get("esikatselu") is True:
                return {"kytkin_mallit": {"muuttuvat": muuttuvat, "vahvistus": vahvistus}}
            if not muuttuvat:
                return {"kytkin_mallit": {**await ku.aseta_mallit(tiedot.get("mallit"), tiedot.get("tiiviste")), "siirretty": 0}}
            if tiedot.get("vahvistus") != vahvistus:
                raise Hylatty("saannot_muuttuvat")
            k = hae(self.hass)
            if k is not None:
                await k.kokeile_lopeta()

            async def vaihda():
                try:
                    await self.hass.async_add_executor_job(self._kirjoita_automaatiot, uudet)
                    await self._lataa_automaatiot()
                    return await ku.aseta_mallit(tiedot.get("mallit"), tiedot.get("tiiviste"))
                except Exception:
                    await self.hass.async_add_executor_job(self._kirjoita_automaatiot, ennen)
                    await self._lataa_automaatiot()
                    raise

            tulos = await self._loppuun(vaihda())
            if k is not None:
                await k.siivoa(await self._kohdesaannot())
            return {"kytkin_mallit": {**tulos, "siirretty": len({x["tunnus"] for x in muuttuvat})}}
        except KytkinVirhe as e:
            raise Hylatty(str(e)) from None

    async def _loppuun(self, tyo):
        """Usean kirjoituksen vaihto, jota pyynnön peruutus ei katkaise: se valmistuu tai palautuu ennen kuin peruutus jatkuu (ja automaatiolukko vapautuu)."""
        t = self.hass.async_create_task(tyo)
        try:
            return await asyncio.shield(t)
        except asyncio.CancelledError:
            if not t.done():
                await asyncio.wait({t})
            raise

    async def _kytkin_kokeilu_tila(self, tiedot):
        from .kytkinyhteydet import KytkinVirhe

        try:
            return {"kytkin_kokeilu": await self._kytkinkuuntelu().koe(tiedot.get("id"), tiedot.get("versio"))}
        except KytkinVirhe as e:
            raise Hylatty(str(e)) from None

    # ── 🔘 Kytkimen kohteet (kytkinkohteet.py, kytkinkohteet_ha.py; 1.174.0) ──

    def _kohteet_olio(self):
        from .kytkinkohteet_ha import hae

        k = hae(self.hass)
        if k is None:
            raise Hylatty("kytkinkohteet_ei_kaytossa")
        return k

    async def _kohdesaannot(self):
        from . import kytkinkohteet as K

        return [s for s in map(K.lue, await self.hass.async_add_executor_job(self._lue_automaatiot)) if s]

    def _zha_osoitteet(self):
        from homeassistant.helpers import device_registry as dr

        return {str(i[1]).lower(): d.id for d in dr.async_get(self.hass).devices.values() for i in d.identifiers if len(i) == 2 and i[0] == "zha"}

    def _laitelaukaisin(self, ieee, laukaisin):
        """Tarjoaako ZHA-laite tämän laitelaukaisimen (type, subtype)? Ei tietoa → False: sääntö kuuntelee silloin zha_event-tapahtumaa."""
        try:
            return any(str(i).lower() == ieee and laukaisin in (getattr(z, "device_automation_triggers", None) or {}) for i, z in list(self._zha_gateway().devices.items()))
        except Exception:  # noqa: BLE001
            return False

    def _kohdesaanto(self, tiedot):
        from . import kytkinkohteet as K, kytkinoppi as O

        osoitteet = {v: k for k, v in self._zha_osoitteet().items()}
        s = K.tarkista(tiedot, lambda l: osoitteet.get(l) if isinstance(l, str) else None, lambda l, e: self._laitelaukaisin(osoitteet.get(l), e),
                        lambda l, p, t: O.laukaisin(self._kytkinkuuntelu()._oppi(l), p, t))
        t = tiedot.get("tilanteen_sisalto")
        if s["tilanne"] is not None and not isinstance(t, dict):
            raise K.KohdeVirhe("sisalto_ei_luettavissa")
        self._musiikki_jaettu(t)
        return s, t

    async def _kohde_tee(self, teko):
        from .kytkinkohteet import KohdeVirhe

        try:
            return {"kytkinkohteet": await teko(self._kohteet_olio())}
        except KohdeVirhe as e:
            raise Hylatty(str(e), e.tiedot or None) from None

    async def _saannot_ulos(self, k):
        osoitteet = self._zha_osoitteet()
        return [k.saanto_ulos(s, osoitteet) for s in await self._kohdesaannot()]

    async def _kytkinkohteet(self, tiedot):
        """{tilanteet?: [{id, nimi, toiminnot}]} → valittavat laitteet ja tilanteet sekä voimassa olevat painikkeet."""
        async def tee(k):
            from .kytkinkohteet import KYKY

            return {"tuki": KYKY, **k.luettelo(tiedot.get("tilanteet")), "saannot": await self._saannot_ulos(k)}

        return await self._kohde_tee(tee)

    async def _kytkinkohde_saannot(self, _tiedot):
        return await self._kohde_tee(lambda k: self._kohde_lista(k))

    async def _kohde_lista(self, k):
        from .kytkinkohteet import KYKY

        return {"tuki": KYKY, "saannot": await self._saannot_ulos(k)}

    @_yksi_kerrallaan
    async def _kytkinkohde_kirjoita(self, tiedot):
        """Painikkeen sääntö kodin automaatioksi. Toinen sääntö samalla painikkeella → `painike_varattu`, ellei sen tunnus ole `korvaa`-listalla."""
        return await self._kohde_tee(lambda k: self._kohde_kirjoita(k, tiedot))

    @_yksi_kerrallaan
    async def _kytkinkohde_kirjoita_monta(self, tiedot):
        """Kaukosäätimen valmis pohja: {saannot: [...], korvaa?}. Kaikki tai ei mitään: jos yksi ei onnistu, automaatiot palaavat ennalleen."""
        from . import kytkinkohteet as K

        async def tee(k):
            l = tiedot.get("saannot")
            if not isinstance(l, list) or not 1 <= len(l) <= K.MONTA or not all(isinstance(x, dict) for x in l):
                raise K.KohdeVirhe("laukaisin_ei_kelpaa")
            valmiit = [self._kohdesaanto(x) for x in l]
            laukaisimet = [x for s, _t in valmiit for x in s["laukaisimet"]]
            if any(K.sama_painike(a, b) for i, a in enumerate(laukaisimet) for b in laukaisimet[i + 1:]):
                raise K.KohdeVirhe("laukaisin_ei_kelpaa")
            for s, t in valmiit:
                k.tarkista_saanto(s, t if s["tilanne"] is not None else None)
            ennen = await self.hass.async_add_executor_job(self._lue_automaatiot)
            muisti = {n: dict(getattr(k, n)) for n in ("ajastukset", "tilanteet", "tulokset", "ennen")}      # korvattujen sääntöjen tiedot palautusta varten
            ulos = []
            try:
                for x in l:
                    ulos.append(await self._kohde_kirjoita(k, {**x, "korvaa": tiedot.get("korvaa")}))
            except Exception:
                await self.hass.async_add_executor_job(self._kirjoita_automaatiot, ennen)
                await self._lataa_automaatiot()
                for n, x in muisti.items():
                    setattr(k, n, x)
                await k.siivoa(await self._kohdesaannot())
                raise
            return {"saannot": [x["saanto"] for x in ulos], "korvattu": sorted({t for x in ulos for t in x["korvattu"]})}

        return await self._loppuun(self._kohde_tee(tee))

    async def _kohde_kirjoita(self, k, tiedot):
        from . import kytkinkohteet as K

        s, sisalto = self._kohdesaanto(tiedot)
        korvaa = [x for x in (tiedot.get("korvaa") or []) if isinstance(x, str)] if isinstance(tiedot.get("korvaa"), list) else []
        muut = [x for x in await self._kohdesaannot() if any(K.sama_painike(a, b) for a in x.get("laukaisimet") or [] for b in s["laukaisimet"])]
        muut += [x for x in await self._kohdesaannot() if x["tunnus"] == s["tunnus"] and x not in muut]
        esto = [x["tunnus"] for x in muut if x["tunnus"] not in korvaa]
        if esto:
            raise K.KohdeVirhe("painike_varattu", tunnukset=esto)
        await k.kokeile_lopeta()
        if s["tilanne"] is not None:
            await k.aseta_tilanne(s["tilanne"], sisalto)
        else:
            k.tarkista_saanto(s)
        await self._kirjoita_klevran(K.rivi(s), ["klevra_" + x["tunnus"] for x in muut])
        saannot = await self._kohdesaannot()
        await k.siivoa(saannot)
        luettu = next((x for x in saannot if x["tunnus"] == s["tunnus"]), None)
        if luettu is None or luettu["muokattu"]:
            raise K.KohdeVirhe("takaisinluku_ei_tasmaa")
        ulos = k.saanto_ulos(luettu, self._zha_osoitteet())
        if ulos["entity_id"] is None:
            raise K.KohdeVirhe("automaatio_ei_latautunut")
        return {"saanto": ulos, "korvattu": [x["tunnus"] for x in muut]}

    async def _kytkinkohde_tilanne(self, tiedot):
        """Asukas muutti tai poisti tilanteen, jota painike ajaa: {id, tilanne: {nimi, toiminnot} | null}. Kielletyn sisällön vanha versio poistuu, joten painike ei aja sitä."""
        from .kytkinkohteet import KohdeVirhe

        async def tee(k):
            if str(tiedot.get("id")) not in k.tilanteet and not any(str(s.get("tilanne")) == str(tiedot.get("id")) for s in await self._kohdesaannot()):
                return {"kaytossa": False}
            if not isinstance(tiedot.get("tilanne"), dict):
                await k.poista_tilanne(tiedot.get("id"))
                return {"kaytossa": True, "poistettu": True}
            try:
                self._musiikki_jaettu(tiedot["tilanne"])
                await k.aseta_tilanne(tiedot["id"], tiedot["tilanne"])
            except (KohdeVirhe, Hylatty):
                await k.poista_tilanne(tiedot["id"])
                raise
            return {"kaytossa": True}

        return await self._kohde_tee(tee)

    async def _kytkinkohde_kokeile(self, tiedot):
        from . import kytkinkohteet as K

        async def tee(k):
            s, sisalto = self._kohdesaanto(tiedot)
            samat = [x["tunnus"] for x in await self._kohdesaannot() if any(K.sama_painike(a, b) for a in x.get("laukaisimet") or [] for b in s["laukaisimet"])]
            return {"koe": await k.kokeile(s, sisalto, samat)}

        return await self._kohde_tee(tee)

    async def _kytkinkohde_kokeile_tila(self, _tiedot):
        async def tee(k):
            return {"koe": k.koe_ulos()}

        return await self._kohde_tee(tee)

    async def _kytkinkohde_kokeile_lopeta(self, tiedot):
        async def tee(k):
            return {"koe": await k.kokeile_lopeta(tiedot.get("id"))}

        return await self._kohde_tee(tee)

    async def _kytkin_seuranta(self, tiedot):
        if tiedot.get("tyhjenna") is True:
            return {"kytkin_seuranta": await self._kytkinkuuntelu().tyhjenna()}
        if not isinstance(tiedot.get("kaytossa"), bool):
            raise Hylatty("arvo_ei_kelpaa")
        return {"kytkin_seuranta": await self._kytkinkuuntelu().aseta(tiedot["kaytossa"])}

    async def _sidonnat(self, tiedot):
        rivit = await self._sidontalista()
        kohde = tiedot.get("kohde")
        if kohde:
            try:
                laite, _z = self._zha_laite(self._zha(), kohde)
                rivit = [r for r in rivit if r.get("kohde") == laite.id]
            except Hylatty:
                rivit = []
        return {"sidonnat": rivit}

    # ── 1.35.0: valon Zigbee-ryhmät (suoraan paritetut kytkimet) ─────────────

    def _valon_endpointit(self, kohde):
        from . import zigbee

        gw = self._zha()
        laite, z = self._zha_laite(gw, kohde)
        zd = zigbee.zigpy_laite(z)
        if zd is None:
            raise Hylatty("ryhmia_ei_voi_lukea")
        eps = {}
        for ep_id, ep in getattr(zd, "endpoints", {}).items():
            if not isinstance(ep_id, int) or ep_id == 0:
                continue
            kl = getattr(ep, "in_clusters", {}).get(zigbee.RYHMAT_KLUSTERI)
            if kl is not None:
                eps[ep_id] = kl
        if not eps:
            raise Hylatty("ei_ryhmatukea")
        ha = set()
        for g in (getattr(gw, "groups", None) or {}).keys():
            n = zigbee.kelpo_ryhma(g)
            if n is not None:
                ha.add(n)
        return laite, eps, ha

    async def _zigbee_valon_ryhmat(self, tiedot):
        """Ryhmät, joita valo kuuntelee. 🔴 Tulos avaimen `valon_ryhmat` alla (`ryhmat` on jo laiteryhmien)."""
        from . import zigbee

        laite, eps, ha = self._valon_endpointit(tiedot.get("kohde"))
        per = {}
        for ep_id, kl in eps.items():
            try:
                per[ep_id] = zigbee.jasenyydet(await kl.get_membership([]))
            except Exception as e:  # noqa: BLE001
                raise Hylatty("valo_ei_vastaa") from e
        return {"valon_ryhmat": {"laite_id": laite.id, "ryhmat": zigbee.ryhmarivit(per, ha)}}

    async def _zigbee_valon_ryhma_poista(self, tiedot):
        """Poistaa valon yhdestä Zigbee-ryhmästä (valo ei enää tottele sen ryhmän kytkintä). HA:n omaa ryhmää ei poisteta."""
        from . import zigbee

        g = zigbee.kelpo_ryhma(tiedot.get("ryhma"))
        if g is None:
            raise Hylatty("ryhma_ei_kelpaa")
        laite, eps, ha = self._valon_endpointit(tiedot.get("kohde"))
        if g in ha:
            raise Hylatty("ha_ryhma_poistetaan_ryhmista")
        ep = tiedot.get("endpoint")
        kohteet = [eps[ep]] if isinstance(ep, int) and ep in eps else list(eps.values())
        try:
            for kl in kohteet:
                await kl.remove(g)
        except Exception as e:  # noqa: BLE001
            raise Hylatty("valo_ei_vastaa") from e
        return {"valon_ryhmat": {"laite_id": laite.id, "poistettu": g}}

    async def _sido_tai_pura(self, tiedot, purku):
        from .sidonta import SidontaVirhe, onnistui, parit

        gw = self._zha()
        kytkin, zk = self._zha_laite(gw, tiedot.get("kytkin"))
        kohde, zt = self._zha_laite(gw, tiedot.get("kohde"))
        if kytkin.id == kohde.id:
            raise Hylatty("sama_laite")
        try:
            kanava = int(tiedot.get("kanava"))
            pp = parit(self._klusterit(zk), self._klusterit(zt), kanava)
        except (SidontaVirhe, TypeError, ValueError) as e:
            raise Hylatty(str(e) if isinstance(e, SidontaVirhe) else "kanava_ei_kelpaa") from None
        zdo_types = self._zdo_tyypit()
        komento = zdo_types.ZDOCmd.Unbind_req if purku else zdo_types.ZDOCmd.Bind_req
        tulokset = []
        for lahde_ep, klusteri, kohde_ep in pp:
            osoite = zdo_types.MultiAddress(addrmode=3, ieee=zt.ieee, endpoint=kohde_ep)
            try:
                v = await zk.device.zdo.request(komento, zk.ieee, lahde_ep, klusteri, osoite)
            except Exception as e:  # noqa: BLE001  nukkuva paristokytkin ei vastaa
                v = e
            tulokset.append({"klusteri": klusteri, "ok": onnistui(v, purku=purku)})
        if not any(t["ok"] for t in tulokset):
            # Paristokytkin nukkuu: käsky ei mennyt perille. Herätys napin painalluksella juuri ennen.
            raise Hylatty("kytkin_ei_vastaa")
        rivit = [r for r in await self._sidontalista()
                 if not (r.get("kytkin") == kytkin.id and r.get("kanava") == kanava and r.get("kohde") == kohde.id)]
        if not purku:
            rivit.append({"kytkin": kytkin.id, "kanava": kanava, "kohde": kohde.id,
                          "kytkin_nimi": str(kytkin.name_by_user or kytkin.name or "")[:80],
                          "kohde_nimi": str(kohde.name_by_user or kohde.name or "")[:80],
                          "klusterit": [t["klusteri"] for t in tulokset if t["ok"]]})
        await self._sidontavarasto().async_save({"sidonnat": rivit[-200:]})
        return {"kytkin": kytkin.id, "kanava": kanava, "kohde": kohde.id, "tulokset": tulokset,
                "osittain": not all(t["ok"] for t in tulokset)}

    async def _sido(self, tiedot):
        return await self._sido_tai_pura(tiedot, purku=False)

    async def _pura(self, tiedot):
        return await self._sido_tai_pura(tiedot, purku=True)

    # ── Zigbee ja Matter ─────────────────────────────────────────────────────

    async def _zigbee_liitos(self, tiedot):
        if not self.hass.config_entries.async_entries("zha"):
            raise Hylatty("zigbee_ei_kaytossa")
        try:
            s = int(tiedot.get("sekunnit") or 120)
        except (TypeError, ValueError):
            s = 120
        s = max(30, min(254, s))
        await self.hass.services.async_call("zha", "permit", {"duration": s}, blocking=True)
        # 📡 1.34.0: ohjattu liitos — ZHA:n vaiheet talteen, sovellus lukee ne `zigbee_seuranta`:lla.
        try:
            self._zigbee_kuuntele(s, jatka=bool(tiedot.get("jatka")))
        except Exception as e:  # noqa: BLE001 — seuranta on lisä: verkko on jo auki, liitos toimii ilman sitä
            _LOGGER.warning("Klevra: Zigbee-liitoksen seuranta ei käynnistynyt: %s", e)
        return {"auki_s": s}

    def _zigbee_seuranta_tila(self):
        from . import zigbee

        t = self.hass.data.get("klevra_zigbee")
        if t is None:
            t = self.hass.data["klevra_zigbee"] = {"seuranta": zigbee.ZigbeeSeuranta(), "irrota": None}
        return t

    def _zigbee_kuuntele(self, sekunnit, jatka=False):
        import time

        from homeassistant.helpers.dispatcher import async_dispatcher_connect
        from homeassistant.helpers.event import async_call_later

        from . import zigbee

        t = self._zigbee_seuranta_tila()
        seuranta = t["seuranta"]
        seuranta.aloita(sekunnit, time.time(), jatka=jatka)
        if t["irrota"]:
            t["irrota"]()
        signaali, *tyypit = zigbee.vakiot()

        def _viesti(data):
            seuranta.viesti(data, time.time(), tuple(tyypit))

        irrota_viestit = async_dispatcher_connect(self.hass, signaali, _viesti)
        irrota_ajastin = async_call_later(self.hass, sekunnit + zigbee.JALKIAIKA_S, lambda _now: _lopeta())

        def _lopeta():
            irrota_viestit()
            irrota_ajastin()
            if t["irrota"] is _lopeta:
                t["irrota"] = None

        t["irrota"] = _lopeta

    async def _zigbee_seuranta(self, _tiedot):
        """Liittyvät laitteet vaiheineen (1.34.0). Ei avaa verkkoa eikä muuta mitään."""
        import time

        from homeassistant.helpers import device_registry as dr

        rekisteri = dr.async_get(self.hass)

        def _laite_id(ieee):
            laite = laiterekisteri.laite_tunnisteella(rekisteri, "zha", ieee)
            return laite.id if laite else None

        # 🔴 Oman avaimen alla: sovelluksen tulosrakenteessa `auki` ja `zigbee` ovat jo muun tyyppisiä.
        return {"liitos_zigbee": self._zigbee_seuranta_tila()["seuranta"].julkinen(time.time(), _laite_id)}

    async def _matter_koodi(self, tiedot):
        koodi = re.sub(r"[\s\-]", "", str(tiedot.get("koodi") or "")).upper()
        if koodi.startswith("MT:"):
            koodi = str(tiedot.get("koodi")).strip().upper()
        if not _MATTER_KOODI.match(koodi):
            raise Hylatty("matter_koodi_ei_kelpaa")
        if not self.hass.config_entries.async_entries("matter"):
            raise Hylatty("matter_ei_kaytossa")
        # 🔴 SAMA KUTSU KUIN HA:N OMA `matter/commission`-websocket. Koodi on
        # kertakäyttöinen jakokoodi, jonka toinen ohjain (Homey) näyttää;
        # network_only=True = laite on jo verkossa, Bluetoothia ei tarvita.
        from homeassistant.components.matter.helpers import get_matter

        matter = get_matter(self.hass)
        try:
            await matter.matter_client.commission_with_code(koodi, network_only=True)
        except Exception as e:  # noqa: BLE001  HA:n Matter-palvelin kertoo syyn tekstinä
            teksti = str(e).lower()
            # 🛠 1.106.1: Nikon HA:n loki. Selkeät tilat yleisen epäonnistumisen tilalle (koodia ei kirjata).
            if "already commissioned" in teksti:
                raise Hylatty("matter_jo_liitetty", {"ohje": "Laite on jo liitetty tähän Matter-verkkoon (fabric). Tarkista Matter-laitteet."}) from None
            if "no commissionable device" in teksti:
                raise Hylatty("matter_ei_loydy", {"ohje": "Laitetta ei löytynyt. Laita laite pariutustilaan (jakokoodi uudelleen) ja varmista, että se on samassa verkossa."}) from None
            raise
        return {"lisatty": True}

    # ── Laitteet ja huoneet ──────────────────────────────────────────────────

    async def _laitteet(self, _tiedot):
        from homeassistant.helpers import area_registry, device_registry, entity_registry

        dr = device_registry.async_get(self.hass)
        er = entity_registry.async_get(self.hass)
        ar = area_registry.async_get(self.hass)
        alueet = {a.id: a.name for a in ar.async_list_areas()}
        maarat = {}
        for ent in er.entities.values():
            if ent.device_id:
                maarat[ent.device_id] = maarat.get(ent.device_id, 0) + 1
        domain_entrylle = {e.entry_id: e.domain for e in self.hass.config_entries.async_entries()}
        laitteet = []
        kaikki = laiterekisteri.kaikki_laitteet(self.hass, dr)
        for d in kaikki:
            domainit = sorted({domain_entrylle.get(x) for x in laiterekisteri.laitteen_entryt(d) if domain_entrylle.get(x)})
            if any(x in HALLINTA_KIELLETYT for x in domainit) and len(domainit) == 1:
                continue
            laitteet.append({
                "id": d.id,
                "nimi": str(d.name_by_user or d.name or "")[:80],
                "alkuperainen": str(d.name or "")[:80],
                "valmistaja": str(laitekentta(d, "manufacturer") or "")[:60] or None,
                "malli": str(laitekentta(d, "model") or "")[:60] or None,
                "huone": alueet.get(d.area_id),
                "integraatiot": domainit,
                "entiteetteja": maarat.get(d.id, 0),
                "palvelu": str(_arvo(laitekentta(d, "entry_type")) or "") == "service",
                # 🔌 HALLINTA 77: laite on pois käytöstä (HA:n disabled_by). Vanha lisäosa ei lähetä kenttiä.
                "poissa_kaytosta": bool(getattr(d, "disabled_by", None)),
                "poissa_syy": str(_arvo(d.disabled_by)) if getattr(d, "disabled_by", None) else None,
            })
            if len(laitteet) >= HALLINTA_LAITE_KATTO:
                break
        laitteet.sort(key=lambda x: ((x["huone"] or "~"), x["nimi"].lower()))
        return {"laitteet": laitteet, "huoneet": sorted(alueet.values()),
                "katkaistu": len(kaikki) > len(laitteet) and len(laitteet) >= HALLINTA_LAITE_KATTO}

    # ── 🔗 1.39.0: «Jaettavat laitteet» sovelluksesta ───────────────────────────
    # [Niko 15.12.2026: «miksi kaikki ei ole valittavissa … joulukuusi joka on pistorasia plugi ei näy»] Kun lisäosan
    # asetuksissa on valittu jaettavat laitteet, uusi laite ei näy Klevrassa ennen kuin se lisätään listaan
    # Home Assistantissa. Nyt lista näkyy ja sitä voi täydentää sovelluksesta. Tyhjä lista = kaikki jaetaan (ennallaan).
    async def _jaetut(self, _tiedot):
        """🔓 1.44.0 [Niko 15.12.2026: «Ota tuo ominaisuus pois joka rajoittaa!!!!»]: rajausta ei enää ole. Sovellus näkee
        «kaikki jaettu», ja vanha sovellus saa saman vastauksen kuin ennen tyhjällä rajauksella."""
        return {"jaettavat": {"rajattu": False, "jaetut": 0, "ehdokkaat": []}}

    async def _jaa(self, _tiedot):
        """🔓 1.44.0: jako on aina valmiiksi tehty. Vanha tallennettu valinta tyhjennetään, ettei se palaa näkyviin."""
        e = self._entry_olio()
        if e.options.get("entiteetit") or []:
            uusi = dict(e.options)
            uusi["entiteetit"] = []
            self.hass.loop.call_later(TEHO_VIIVE_S, lambda: self.hass.config_entries.async_update_entry(e, options=uusi))
        return {"jaettavat": {"rajattu": False, "kaikki": True, "lisatty": 0}}

    async def _nimea_laite(self, tiedot):
        from homeassistant.helpers import area_registry, device_registry

        dr = device_registry.async_get(self.hass)
        laite = self._laite_tunnisteesta(tiedot.get("laite_id"))
        # 🔵 `vain_puuttuvat` (BLU, Home 1 21.12.2026): käyttäjän oma nimi ja jo asetettu huone säilyvät; aluetta ei luoda. Ohitukset kerrotaan tuloksessa.
        vain_puuttuvat = tiedot.get("vain_puuttuvat") is True
        ohitettu = []
        muutos = {}
        if "nimi" in tiedot:
            nimi = str(tiedot.get("nimi") or "").strip()[:80]
            if vain_puuttuvat and (not nimi or str(getattr(laite, "name_by_user", None) or "").strip()):
                ohitettu.append("nimi")
            else:
                # Tyhjä nimi = palaa valmistajan nimeen.
                muutos["name_by_user"] = nimi or None
        if "huone" in tiedot:
            huone = str(tiedot.get("huone") or "").strip()[:60]
            if vain_puuttuvat:
                alue = area_registry.async_get(self.hass).async_get_area_by_name(huone) if huone else None
                if getattr(laite, "area_id", None):
                    ohitettu.append("huone")
                elif alue is None:
                    ohitettu.append("huone_ei_loydy")
                else:
                    muutos["area_id"] = alue.id
            elif huone:
                ar = area_registry.async_get(self.hass)
                alue = ar.async_get_area_by_name(huone) or ar.async_create(huone)
                muutos["area_id"] = alue.id
            else:
                muutos["area_id"] = None
        if not muutos:
            if vain_puuttuvat and ohitettu:
                return {"laite_id": laite.id, "muutettu": [], "ohitettu": ohitettu}
            raise Hylatty("ei_muutoksia")
        paivitetty = laiterekisteri.paivita_laite(dr, laite, **muutos) or laite
        self._laheta_heti_laitteista([laite.id])   # ⚡ uusi nimi/huone Klevraan heti, ei seuraavaa kierrosta (rekisterimuutos ei ole state_changed)
        tulos = {"laite_id": laite.id, "muutettu": sorted(muutos), **({"ohitettu": ohitettu} if ohitettu else {})}
        # 🏠 Tallennettu arvo mukana, jotta sovellus voi näyttää sen heti eikä odota takaisinlukua (laitteen huoneen vaihto kesti yli 15 s).
        # `ohittavia`: laitteen entiteetit, joilla on OMA huone: ne näkyvät Klevrassa omassa huoneessaan, ei laitteen uudessa.
        if "area_id" in muutos:
            ar = area_registry.async_get(self.hass)
            alue = ar.async_get_area(paivitetty.area_id) if paivitetty.area_id else None
            tulos["huone"] = alue.name if alue else None
            tulos["ohittavia"] = self._ohittavat_entiteetit(laite.id, paivitetty.area_id)
        if "name_by_user" in muutos:
            tulos["nimi"] = paivitetty.name_by_user
        return tulos

    def _ohittavat_entiteetit(self, laite_id, alue_id):
        """Montako laitteen entiteettiä on omassa huoneessa, joka eroaa laitteen huoneesta (entiteetin alue voittaa laitteen)."""
        try:
            from homeassistant.helpers import entity_registry

            reg = entity_registry.async_get(self.hass)
            return sum(1 for e in entity_registry.async_entries_for_device(reg, laite_id) if e.area_id and e.area_id != alue_id)
        except Exception:  # noqa: BLE001  diagnostiikka, ei osa tallennusta
            return 0

    def _laheta_heti_laitteista(self, laite_idt):
        """⚡ Rekisterimuutos (laitteen nimi, huone, alue) EI laukaise state_changed-tapahtumaa, joten tilatyonto ei lähetä sitä:
        sovellus näki uuden nimen tai huoneen vasta seuraavalla havaintokierroksella. Lähetetään laitteiden entiteetit heti
        (`laheta_heti`, enintään 20, taustalla). Ei kaada tehtävää."""
        try:
            from homeassistant.helpers import entity_registry

            from .const import DOMAIN

            reg = entity_registry.async_get(self.hass)
            eidit = []
            for d in laite_idt:
                eidit += [e.entity_id for e in entity_registry.async_entries_for_device(reg, d)]
            eidit = list(dict.fromkeys(eidit))[:20]
            if not eidit:
                return
            data = self.hass.data.get(DOMAIN)
            for silta in (list(data.values()) if isinstance(data, dict) else [data]):
                if hasattr(silta, "laheta_heti"):
                    self.hass.async_create_task(silta.laheta_heti(eidit))
        except Exception:  # noqa: BLE001  lähetys on kiirehdys, ei osa tehtävän tulosta
            pass

    def _alueen_laitteet(self, alue_id):
        from homeassistant.helpers import device_registry

        dr = device_registry.async_get(self.hass)
        idt = [d.id for d in laiterekisteri.kaikki_laitteet(self.hass, dr) if d.area_id == alue_id]
        # 🔴 HA 2026.12: Shellyn kanava on alilaite, jota päälaitteiden haku ei palauta. Kanava on omassa huoneessaan tai perii emon huoneen
        # (sama sääntö kuin havainnoissa, laitetunnus.laitteen_alue_id). Tästä luetaan vain, minkä laitteiden entiteetit lähetetään heti.
        try:
            for emo in list(idt):
                idt += [x.id for x in laiterekisteri.osalaitteet(self.hass, dr, emo) if not x.area_id]
            hae = getattr(device_registry, "async_entries_for_area", None)
            idt += [d.id for d in hae(dr, alue_id)] if hae is not None else []
        except Exception as e:  # noqa: BLE001 — kanavat näkyvät silloin seuraavalla havaintokierroksella kuten ennen
            _LOGGER.warning("Klevra: huoneen kanavia ei saatu (%s)", type(e).__name__)
        return list(dict.fromkeys(idt))

    # ── 🏠 Laitehallinta ja alueet (1.20.0, Niko 14.12.2026, HA-aukkojen kohta 2) ──────────

    def _laite_tunnisteesta(self, tunniste):
        """HA:n laitetunnus TAI entiteettitunnus → laiterekisterin rivi. Klevra tuntee laitteet entiteetteinä,
        joten sovelluksen ei tarvitse tietää HA:n laitetunnusta."""
        from homeassistant.helpers import device_registry, entity_registry

        t = str(tunniste or "").strip()
        dr = device_registry.async_get(self.hass)
        laite = dr.async_get(t) if t else None
        if laite is None and re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", t):
            m = entity_registry.async_get(self.hass).async_get(t)
            laite = dr.async_get(m.device_id) if m is not None and m.device_id else None
        if laite is None:
            raise Hylatty("laitetta_ei_loydy")
        return laite

    async def _poista_laite(self, tiedot):
        """Laite pois Home Assistantista sen integraation omalla poistolla (sama kuin HA:n «Poista laite»).

        🔴 Vain integraatio päättää, voiko laitteen poistaa: Zigbee (ZHA) poistaa sen verkosta, moni pilvi-integraatio
        kieltäytyy. Jos yksikään integraatio ei salli, mitään ei poisteta ja syy kerrotaan."""
        from homeassistant.helpers import device_registry
        from homeassistant.loader import async_get_integration

        laite = self._laite_tunnisteesta(tiedot.get("laite_id"))
        if laiterekisteri.on_alilaite(laite):
            raise Hylatty("laitetta_ei_voi_poistaa")   # kanava on osa laitetta (HA 2026.9+): poistetaan koko laite, ei yhtä kanavaa
        dr = device_registry.async_get(self.hass)
        domainit = []
        poistettu = False
        for entry_id in sorted(laiterekisteri.laitteen_entryt(laite)):
            entry = self.hass.config_entries.async_get_entry(entry_id)
            if entry is None:
                continue
            domainit.append(entry.domain)
            if entry.domain in HALLINTA_KIELLETYT:
                raise Hylatty("laitetta_ei_voi_poistaa")
            try:
                komponentti = (await async_get_integration(self.hass, entry.domain)).get_component()
            except Exception:  # noqa: BLE001
                continue
            poista = getattr(komponentti, "async_remove_config_entry_device", None)
            if poista is None or not await poista(self.hass, entry, laite):
                continue
            dr.async_update_device(laite.id, remove_config_entry_id=entry_id)
            poistettu = True
        if not poistettu:
            raise Hylatty("laitetta_ei_voi_poistaa")
        return {"poistettu": laite.id, "integraatiot": sorted(set(domainit))}

    async def _alueet(self, _tiedot):
        from homeassistant.helpers import area_registry, device_registry, floor_registry

        ar = area_registry.async_get(self.hass)
        fr = floor_registry.async_get(self.hass)
        dr = device_registry.async_get(self.hass)
        maarat = {}
        for d in laiterekisteri.kaikki_laitteet(self.hass, dr):
            if d.area_id:
                maarat[d.area_id] = maarat.get(d.area_id, 0) + 1
        kerrokset = {f.floor_id: f for f in fr.async_list_floors()}
        return {
            "alueet": sorted(({"id": a.id, "nimi": str(a.name)[:60],
                               "kerros": kerrokset[a.floor_id].name if a.floor_id in kerrokset else None,
                               "laitteita": maarat.get(a.id, 0)} for a in ar.async_list_areas()),
                             key=lambda x: x["nimi"].lower()),
            "kerrokset": [{"id": f.floor_id, "nimi": str(f.name)[:60], "taso": f.level}
                          for f in sorted(kerrokset.values(), key=lambda f: (f.level is None, f.level or 0, f.name))],
        }

    async def _alue_tallenna(self, tiedot):
        """Uusi alue (ei `id`) tai olemassa olevan nimen ja kerroksen muutos. Kerros luodaan nimellä tarvittaessa."""
        from homeassistant.helpers import area_registry, floor_registry

        ar = area_registry.async_get(self.hass)
        nimi = str(tiedot.get("nimi") or "").strip()[:60]
        if not nimi:
            raise Hylatty("alueen_nimi_puuttuu")
        muutos = {}
        if "kerros" in tiedot:
            k = str(tiedot.get("kerros") or "").strip()[:60]
            if k:
                fr = floor_registry.async_get(self.hass)
                kerros = fr.async_get_floor_by_name(k) or fr.async_create(k)
                muutos["floor_id"] = kerros.floor_id
            else:
                muutos["floor_id"] = None
        aid = str(tiedot.get("id") or "")
        if aid:
            if ar.async_get_area(aid) is None:
                raise Hylatty("aluetta_ei_loydy")
            muu = ar.async_get_area_by_name(nimi)
            if muu is not None and muu.id != aid:
                raise Hylatty("alue_on_jo")
            alue = ar.async_update(aid, name=nimi, **muutos)
            self._laheta_heti_laitteista(self._alueen_laitteet(aid))   # ⚡ alueen uusi nimi/kerros näkyviin heti
        else:
            if ar.async_get_area_by_name(nimi) is not None:
                raise Hylatty("alue_on_jo")
            alue = ar.async_create(nimi, **muutos)
        kerros_nimi = None
        if getattr(alue, "floor_id", None):
            try:
                f = floor_registry.async_get(self.hass).async_get_floor(alue.floor_id)
                kerros_nimi = str(f.name)[:60] if f is not None else None
            except Exception:  # noqa: BLE001
                kerros_nimi = None
        # kerros mukana: sovellus päivittää huoneen kerroksen heti tuloksesta (ei odota takaisinlukua)
        return {"alue": {"id": alue.id, "nimi": alue.name, "kerros": kerros_nimi}}

    async def _alue_poista(self, tiedot):
        from homeassistant.helpers import area_registry

        ar = area_registry.async_get(self.hass)
        aid = str(tiedot.get("id") or "")
        if not aid or ar.async_get_area(aid) is None:
            raise Hylatty("aluetta_ei_loydy")
        laitteet = self._alueen_laitteet(aid)
        ar.async_delete(aid)
        self._laheta_heti_laitteista(laitteet)   # ⚡ laitteet ilman aluetta näkyviin heti
        return {"poistettu": aid}

    # ── 🏠 Kerrokset (HALLINTA 89, Home 5): HA:n floor-rekisteri ─────────────────────────────────────────
    async def _kerros_tallenna(self, tiedot):
        """Uusi kerros (ei `id`) tai olemassa olevan nimen ja tason (`taso`, järjestys) muutos."""
        from homeassistant.helpers import floor_registry

        fr = floor_registry.async_get(self.hass)
        nimi = str(tiedot.get("nimi") or "").strip()[:60]
        if not nimi:
            raise Hylatty("kerroksen_nimi_puuttuu")
        muutos = {}
        if "taso" in tiedot:
            t = tiedot.get("taso")
            if t is not None and (isinstance(t, bool) or not isinstance(t, int)):
                raise Hylatty("taso_virheellinen")
            muutos["level"] = t
        kid = str(tiedot.get("id") or "")
        muu = fr.async_get_floor_by_name(nimi)
        if kid:
            if fr.async_get_floor(kid) is None:
                raise Hylatty("kerrosta_ei_loydy")
            if muu is not None and muu.floor_id != kid:
                raise Hylatty("kerros_on_jo")
            kerros = fr.async_update(kid, name=nimi, **muutos)
        else:
            if muu is not None:
                raise Hylatty("kerros_on_jo")
            kerros = fr.async_create(nimi, **muutos)
        return {"kerros": {"id": kerros.floor_id, "nimi": kerros.name, "taso": kerros.level}}

    async def _kerros_poista(self, tiedot):
        """Kerros pois: alueet vapautetaan kerroksesta (floor_id=None), alueita ja laitteita ei poisteta."""
        from homeassistant.helpers import area_registry, floor_registry

        fr = floor_registry.async_get(self.hass)
        ar = area_registry.async_get(self.hass)
        kid = str(tiedot.get("id") or "")
        if not kid or fr.async_get_floor(kid) is None:
            raise Hylatty("kerrosta_ei_loydy")
        vapautettu = 0
        for a in list(ar.async_list_areas()):
            if a.floor_id == kid:
                ar.async_update(a.id, floor_id=None)
                vapautettu += 1
        fr.async_delete(kid)
        return {"poistettu": kid, "vapautettu_alueita": vapautettu}

    async def _kerros_jarjesta(self, tiedot):
        """`idt`: kaikki kerrokset YLHÄÄLTÄ ALAS (sovellus lähettää listan näkyvässä järjestyksessä, ylin kerros ensin).

        HA:n `level` kasvaa ylöspäin (kellari -1, maantaso 0, yläkerta 1), joten listan ensimmäinen saa suurimman tason.
        Jos kaikilla kerroksilla on eri kokonaislukutaso, tasojen joukko säilyy ja jaetaan uudelleen (kellarin -1 ei muutu
        nollaksi). Muuten tasot annetaan 0…n-1 alimmasta ylimpään."""
        from homeassistant.helpers import floor_registry

        fr = floor_registry.async_get(self.hass)
        idt = tiedot.get("idt")
        if not isinstance(idt, list) or not idt or any(not isinstance(i, str) for i in idt) or len(set(idt)) != len(idt):
            raise Hylatty("jarjestys_virheellinen")
        if any(fr.async_get_floor(i) is None for i in idt):
            raise Hylatty("kerrosta_ei_loydy")
        if {f.floor_id for f in fr.async_list_floors()} != set(idt):
            raise Hylatty("jarjestys_vaillinainen")
        vanhat = [fr.async_get_floor(i).level for i in idt]
        if all(isinstance(t, int) and not isinstance(t, bool) for t in vanhat) and len(set(vanhat)) == len(vanhat):
            tasot = sorted(vanhat, reverse=True)
        else:
            tasot = list(range(len(idt) - 1, -1, -1))
        for i, taso in zip(idt, tasot):
            fr.async_update(i, level=taso)
        return {"jarjestys": list(idt)}

    # ── ⚡ Laitteen arvioitu teho (1.22.0, Niko 14.12.2026) ─────────────────────
    #
    # «jos ei ole energian mittausta se laskisi lampun tehosta energiankulutuksen». Laskenta on ollut sillassa
    # 1.16.0:sta (sensor.py), mutta tehon sai antaa vain Home Assistantin asetuksista. Nyt sen voi antaa sovelluksessa.
    #
    # 🔴 TALLENNUS VIIVEELLÄ. Tehot ovat integraation asetuksissa, ja asetusten muutos lataa sillan uudelleen
    # (update listener). Heti tehty muutos katkaisisi sillan ennen kuin tämän toiminnon tulos ehtii palvelimelle,
    # ja sovellus näkisi aikakatkaisun onnistuneesta tallennuksesta. Siksi muutokset kerätään ja kirjoitetaan
    # TEHO_VIIVE_S sekunnin päästä yhdellä kertaa: peräkkäiset tallennukset eivät myöskään kumoa toisiaan.

    def _entry_olio(self):
        if self.entry is None:
            raise Hylatty("tehot_ei_kaytossa")
        return self.entry

    async def _tehot(self, _tiedot):
        e = self._entry_olio()
        tehot = dict(e.options.get("tehot") or {})
        tehot.update(self._tehomuutokset)
        # 🔌 1.63.0: liitetyt kuormat (laitteen päälläoloa seuraavat nimetyt lisäkuormat).
        liitetyt = dict(e.options.get("liitetyt") or {})
        liitetyt.update(self._liitetytmuutokset)
        return {"tehot": {k: v for k, v in sorted(tehot.items()) if v is not None},
                "liitetyt": {k: v for k, v in sorted(liitetyt.items()) if v}}

    async def _teho_aseta(self, tiedot):
        from .laskenta import kelpo_liitetyt, kelpo_teho

        e = self._entry_olio()
        eid = str(tiedot.get("entity_id") or "").strip()
        if eid.split(".", 1)[0] not in TEHO_DOMAINIT:
            raise Hylatty("teho_laji_ei_kelpaa")
        if self.hass.states.get(eid) is None:
            raise Hylatty("laitetta_ei_loydy")
        if self.jaettu is not None and not self.jaettu(eid):
            raise Hylatty("laite_ei_jaettu")
        if eid.startswith("sensor."):
            from .laskenta import onko_konetila

            t = self.hass.states.get(eid)
            # 🔴 Mittarianturi (W, kWh, °C) ei ole kodinkoneen tila: sen arvoa ei tulkita käynnissä-tilaksi.
            if not onko_konetila(t.state, dict(t.attributes or {})):
                raise Hylatty("teho_laji_ei_kelpaa")
        raaka = tiedot.get("teho_w")
        w = kelpo_teho(raaka)
        if w is None and raaka not in (None, 0, 0.0, "", "0"):
            # 🔴 Kelvoton luku (negatiivinen, yli 20 kW, teksti) ei poista arviota hiljaa: se on virhe.
            raise Hylatty("teho_ei_kelpaa")
        liitetyt = None
        if "liitetyt" in tiedot:
            liitetyt = kelpo_liitetyt(tiedot.get("liitetyt") or [])
            if liitetyt is None:
                raise Hylatty("teho_liitetyt_ei_kelpaa")
            self._liitetytmuutokset[eid] = liitetyt
        self._tehomuutokset[eid] = w
        if self._tehoajastin is None:
            self._tehoajastin = self.hass.loop.call_later(TEHO_VIIVE_S, self._kirjoita_tehot)
        return {"entity_id": eid, "teho_w": w, "voimassa_s": TEHO_VIIVE_S,
                **({"liitetyt": liitetyt} if liitetyt is not None else {})}

    def _kirjoita_tehot(self):
        self._tehoajastin = None
        muutokset, self._tehomuutokset = self._tehomuutokset, {}
        liitetyt_muutokset, self._liitetytmuutokset = self._liitetytmuutokset, {}
        e = self.entry
        if e is None or not (muutokset or liitetyt_muutokset):
            return
        tehot = dict(e.options.get("tehot") or {})
        for eid, w in muutokset.items():
            if w is None:
                tehot.pop(eid, None)
            else:
                tehot[eid] = w
        liitetyt = dict(e.options.get("liitetyt") or {})
        for eid, lista in liitetyt_muutokset.items():
            if lista:
                liitetyt[eid] = lista
            else:
                liitetyt.pop(eid, None)
        uusi = dict(e.options)
        uusi["tehot"] = tehot
        uusi["liitetyt"] = liitetyt
        self.hass.config_entries.async_update_entry(e, options=uusi)

    # ── 🧖 Saunan kiuas lämpöanturin mukaan (Niko 16.12.2026) ─────────────────
    async def _kiukaat(self, _tiedot):
        from . import kiuastakautuva_ha

        e = self._entry_olio()
        kiukaat = dict(e.options.get("kiukaat") or {})
        ulos = []
        for eid, k in sorted(kiukaat.items()):
            tila = {}
            for t in self.hass.states.async_all("sensor"):
                if t.attributes.get("kiuas_tila_anturi") and t.attributes.get("lahde") == eid:
                    tila["tila_anturi"] = t.entity_id     # HALLINTA 50: saunatila laukaisee tästä
                    continue
                if t.attributes.get("kiuas") and t.attributes.get("lahde") == eid and t.attributes.get("kiuas_tila") \
                        and ("tanaan" not in tila or "energia" in t.entity_id):   # energia-anturin tänään kWh etusijalla
                    tila = {**tila, "tila": t.attributes.get("kiuas_tila"), "tanaan_kwh": t.attributes.get("tanaan_kwh"),
                            "tanaan": True}
            tila.pop("tanaan", None)
            ulos.append({"anturi": eid, **k, **tila, "takautuva": await kiuastakautuva_ha.tulos(self.hass, eid)})
        return {"kiukaat": ulos}

    async def _kiuas_aseta(self, tiedot):
        """{anturi, nimi, teho_w, asetukset}; teho_w 0 poistaa. Tallennus asetuksiin → integraatio latautuu (uusi anturi)."""
        from .laskenta import KIUKAAT_MAX, kelpo_kiuas

        e = self._entry_olio()
        eid = str(tiedot.get("anturi") or "").strip()
        t = self.hass.states.get(eid) if eid.startswith("sensor.") else None
        if t is None:
            raise Hylatty("kiuas_anturi_ei_kelpaa")
        if self.jaettu is not None and not self.jaettu(eid):
            raise Hylatty("laite_ei_jaettu")
        kiukaat = dict(e.options.get("kiukaat") or {})
        if tiedot.get("teho_w") in (0, 0.0, "0", None, ""):
            kiukaat.pop(eid, None)
            k = None
            from . import kiuastakautuva_ha

            await kiuastakautuva_ha.unohda(self.hass, eid)
        else:
            k = kelpo_kiuas({"nimi": tiedot.get("nimi"), "teho_w": tiedot.get("teho_w"), "asetukset": tiedot.get("asetukset") or {}})
            if k is None:
                raise Hylatty("kiuas_ei_kelpaa")
            if eid not in kiukaat and len(kiukaat) >= KIUKAAT_MAX:
                raise Hylatty("liikaa_kiukaita")
            kiukaat[eid] = k
        self.hass.config_entries.async_update_entry(e, options={**e.options, "kiukaat": kiukaat})
        return {"anturi": eid, "kiuas": k}

    # ── ♨️ Lämminvesivaraajan laskennallinen kulutus (Niko 18.12.2026, HALLINTA 84) ───────────
    async def _varaajat(self, _tiedot):
        """[{laite, nimi, teho_w, h_c, lammittaa?, teho_anturi?, energia_anturi?, lammittaa_anturi?, tanaan_kwh?}]"""
        e = self._entry_olio()
        ulos = []
        for eid, k in sorted((e.options.get("varaajat") or {}).items()):
            rivi = {"laite": eid, **k}
            for alusta in ("sensor", "binary_sensor"):
                for t in self.hass.states.async_all(alusta):
                    a = t.attributes
                    if not a.get("varaaja") or a.get("lahde") != eid:
                        continue
                    if a.get("varaaja_tila_anturi"):
                        rivi["lammittaa_anturi"] = t.entity_id
                        rivi["lammittaa"] = t.state == "on" if t.state in ("on", "off") else None
                    elif a.get("device_class") == "energy" or "tanaan_kwh" in a:
                        rivi["energia_anturi"] = t.entity_id
                        rivi["tanaan_kwh"] = a.get("tanaan_kwh")
                    else:
                        rivi["teho_anturi"] = t.entity_id
            ulos.append(rivi)
        return {"varaajat": ulos}

    async def _varaaja_aseta(self, tiedot):
        """{laite: water_heater.*, nimi?, teho_w?, h_c?, poista?}. Tallennus asetuksiin → integraatio latautuu (anturit).
        Puuttuva teho tai H = oletus (1 430 W, 5 °C); rajat 500–3 000 W ja 1–15 °C (laskenta.VARAAJA_RAJAT)."""
        from .laskenta import VARAAJAT_MAX, kelpo_varaaja

        e = self._entry_olio()
        eid = str(tiedot.get("laite") or "").strip()
        t = self.hass.states.get(eid) if eid.startswith("water_heater.") else None
        if t is None:
            raise Hylatty("varaaja_laite_ei_kelpaa")
        if self.jaettu is not None and not self.jaettu(eid):
            raise Hylatty("laite_ei_jaettu")
        varaajat = dict(e.options.get("varaajat") or {})
        if tiedot.get("poista") is True:
            varaajat.pop(eid, None)
            k = None
        else:
            k = kelpo_varaaja({"nimi": tiedot.get("nimi") or t.attributes.get("friendly_name"), "teho_w": tiedot.get("teho_w"),
                               "h_c": tiedot.get("h_c")})
            if k is None:
                raise Hylatty("varaaja_ei_kelpaa")
            if eid not in varaajat and len(varaajat) >= VARAAJAT_MAX:
                raise Hylatty("liikaa_varaajia")
            varaajat[eid] = k
        self.hass.config_entries.async_update_entry(e, options={**e.options, "varaajat": varaajat})
        return {"laite": eid, "varaaja": k}

    async def _kiuas_laske_takautuvasti(self, tiedot):
        """{anturi, alkaen?} → kulutus lämpöhistoriasta kiukaan energia-anturin tilastoihin (vain ennen anturin omaa
        ensimmäistä tilastotuntia; uusintaajo kirjoittaa samat tunnit). `alkaen` = epoch-sekunnit, oletus «julkaisusta»."""
        from . import kiuastakautuva_ha

        e = self._entry_olio()
        eid = str(tiedot.get("anturi") or "").strip()
        k = (e.options.get("kiukaat") or {}).get(eid)
        if k is None:
            raise Hylatty("kiuas_ei_kelpaa")
        alkaen = tiedot.get("alkaen")
        if alkaen not in (None, ""):
            try:
                alkaen = float(alkaen)
            except (TypeError, ValueError):
                raise Hylatty("alkaen_ei_kelpaa") from None
            if not alkaen > 0:
                raise Hylatty("alkaen_ei_kelpaa")
        else:
            alkaen = None
        try:
            return {"anturi": eid, "takautuva": await kiuastakautuva_ha.aja(self.hass, eid, k, alkaen)}
        except kiuastakautuva_ha.TakautuvaVirhe as v:
            raise Hylatty(str(v)) from None

    # ── 🌀 Oppiva kylpyhuoneen puhallin (1.23.0, Niko 14.12.2026) ─────────────
    #
    # Ohjaus ja oppiminen ovat puhallin.py:ssä ja oppiva.py:ssä; tämä on vain hallintakanavan portti.

    def _puhallin_olio(self):
        p = self.hass.data.get("klevra_puhaltimet")
        if p is None:
            raise Hylatty("puhaltimet_ei_kaytossa")
        return p

    async def _nettinopeus_mittaa(self, _tiedot):
        """🌐 «Mittaa nyt» (nettinopeus.py). Aloittaa mittauksen ja palaa heti; tulos lähtee lisäosan tiedoissa."""
        from .nettinopeus import AVAIN, NettinopeusVirhe

        o = self.hass.data.get(AVAIN)
        if o is None:
            raise Hylatty("nettinopeus_ei_kaytossa")
        try:
            return await o.pyyda()
        except NettinopeusVirhe as e:
            raise Hylatty(str(e), e.tiedot) from None

    async def _saunaohitukset(self, tiedot):
        """🧖 HALLINTA 132: milloin saunatila piti yhden automaation pois (vain luku)."""
        eid = str(tiedot.get("entiteetti") or "").strip()
        o = self.hass.data.get("klevra_saunaohitukset")
        if not eid.startswith("automation.") or len(eid) > 255 or o is None:
            raise Hylatty("laite_ei_kelpaa")
        if self.jaettu is not None and not self.jaettu(eid):
            raise Hylatty("laite_ei_jaettu")
        return {"saunaohitukset": o.lue(eid)}

    async def _puhaltimet(self, _tiedot):
        # 1.38.0: profiilit (Varttivahdin kylpyhuone, sauna, huippuimuri, autotalli, radon, muu) sovellukselle.
        return {"puhaltimet": self._puhallin_olio().lista(), "profiilit": self._puhallin_olio().profiilit()}

    async def _puhallin_tallenna(self, tiedot):
        from .puhallin import PuhallinVirhe

        try:
            return {"puhallin": await self._puhallin_olio().aseta(tiedot, self.jaettu)}
        except PuhallinVirhe as e:
            raise Hylatty(str(e)) from None

    async def _lahi_yhteys(self, tiedot):
        """1.50.0: lähiverkko-ohjauksen avain ja kotiverkon osoitteet sovellukselle. {uusi: true} vaihtaa avaimen."""
        from . import lahi

        a = self.hass.data.get(lahi.LAHI_AVAIN)
        if a is None:
            raise Hylatty("lahi_ei_kaytossa")
        if tiedot.get("uusi") is True:
            await a.uusi()
        return {"lahi": {"avain": a.avain, "osoitteet": await lahi.osoitteet(self.hass), "polku": lahi.POLKU,
                         "otsake": lahi.OTSAKE, "lajit": sorted(lahi.SALLITUT) + list(lahi.LISALAJIT)}}

    async def _laite_historia(self, tiedot):
        """1.48.0: laitteen päälle/pois-historia ja kunkin muutoksen syy (#187)."""
        from . import laitehistoria

        eid = str(tiedot.get("entiteetti") or "").strip()
        if not eid or "." not in eid or len(eid) > 255:
            raise Hylatty("laite_ei_kelpaa")
        if self.hass.states.get(eid) is None:
            raise Hylatty("laitetta_ei_loydy")
        try:
            tunnit = int(tiedot.get("tunnit") or 48)
        except (TypeError, ValueError):
            raise Hylatty("asetus_ei_kelpaa") from None
        return {"laite_historia": await laitehistoria.hae(self.hass, eid, tunnit, self._jalkeen(tiedot))}

    # ── 🧵 Matter-laitteen verkko (HALLINTA 80, Niko 18.12.2026: W500 «Thread, Homey Pro») ──

    async def _matter_verkko(self, tiedot):
        """Matter-laitteen verkko: tyyppi (thread/wifi/ethernet), Thread-verkon nimi ja reititysrooli. Vain luku; tyhjä, jos solmu ei kerro."""
        from .matterverkko import solmu_id_tunnisteesta, verkko_tiedot

        laite = self._laite_tunnisteesta(tiedot.get("laite_id"))
        solmu_id = solmu_id_tunnisteesta(getattr(laite, "identifiers", None))
        if solmu_id is None:
            return {"matter_verkko": {}}
        try:
            from homeassistant.components.matter.helpers import get_matter

            asiakas = get_matter(self.hass).matter_client
            solmu = next((n for n in asiakas.get_nodes() if getattr(n, "node_id", None) == solmu_id), None)
        except Exception:  # noqa: BLE001 - Matter ei käytössä tai API muuttunut: ei tietoa, ei virhettä
            return {"matter_verkko": {}}
        attribuutit = getattr(getattr(solmu, "node_data", None), "attributes", None) if solmu else None
        return {"matter_verkko": verkko_tiedot(attribuutit if isinstance(attribuutit, dict) else None)}

    # ── 🧩 Laitteen pois päältä olevat entiteetit (HALLINTA 75, Tekniset tiedot erä 3) ──

    async def _entiteetit_poissa(self, tiedot):
        """Laitteen entiteetit, jotka ovat pois päältä (HA:n entity registry `disabled_by`). Vain luku; vain integraation oma
        oletus (`integration`) voidaan ottaa käyttöön, käyttäjän tai laitteen/konfiguraation poiskytkentää ei ylikirjoiteta."""
        from homeassistant.helpers import entity_registry

        laite = self._laite_tunnisteesta(tiedot.get("laite_id"))
        er = entity_registry.async_get(self.hass)
        rivit = []
        for e in entity_registry.async_entries_for_device(er, laite.id, include_disabled_entities=True):
            syy = _arvo(e.disabled_by) if e.disabled_by else None
            if not syy:
                continue
            rivit.append({
                "entiteetti": e.entity_id,
                "nimi": str(e.name or e.original_name or e.entity_id)[:80],
                "alusta": str(e.platform or "")[:40],
                "syy": str(syy),
                "voi_ottaa_kayttoon": str(syy) == "integration",
                # Integraation oma avain (translation_key): palvelin tunnistaa anturin siitä eikä nimestä, joka on käyttäjän kielellä tai käyttäjän antama.
                # Käyttäjän nimeämänkin anturin avain säilyy; avaimeton anturi saa tyhjän, ei puuttuvaa kenttää (puuttuva = vanha lisäosa).
                "avain": str(getattr(e, "translation_key", None) or "")[:80],
            })
            if len(rivit) >= 100:
                break
        return {"entiteetit_poissa": sorted(rivit, key=lambda r: r["nimi"].lower())}

    def _koko_koti_estetty(self):
        """Koko kotiin vaikuttava toiminto estetään, kun Klevralle on jaettu vain osa laitteista («Jaettavat laitteet»)."""
        if callable(self.rajattu):
            return bool(self.rajattu())
        return self.jaettu is not None

    async def _entiteetti_ota_kayttoon(self, tiedot):
        """Ota integraation oletuksena pois päältä oleva entiteetti käyttöön (sama kuin HA:n «Ota käyttöön»). Vahvistus pakollinen:
        HA lataa integraation uudelleen noin 30 s kuluttua, jolloin laitteen muutkin entiteetit voivat hetkeksi katketa."""
        from homeassistant.helpers import entity_registry

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        if tiedot.get("vahvistettu") is not True:
            raise Hylatty("vahvistus_tarvitaan")
        eid = str(tiedot.get("entiteetti") or "").strip()
        if not re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", eid):
            raise Hylatty("laite_ei_kelpaa")
        er = entity_registry.async_get(self.hass)
        e = er.async_get(eid)
        if e is None:
            raise Hylatty("laitetta_ei_loydy")
        if not e.disabled_by:
            return {"entiteetti_ota_kayttoon": {"entiteetti": eid, "jo_kaytossa": True}}
        if str(_arvo(e.disabled_by)) != "integration":
            raise Hylatty("entiteetti_ei_integraation_poissa")
        er.async_update_entity(eid, disabled_by=None)
        return {"entiteetti_ota_kayttoon": {"entiteetti": eid, "jo_kaytossa": False}}

    # ── 🔌 Laite pois tästä paikasta (HALLINTA 77, Niko 18.12.2026: Sensibo-tili toi mökille toisen paikan laitteen «Halli») ──

    async def _tyhjat_laitteet_tila(self, _tiedot):
        """🧹 Montako tyhjää Klevran laitetta rekisterissä on (siivous.py). Vain luku."""
        from . import siivous

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        lista = siivous.tyhjat(self.hass)
        return {"tyhjat_laitteet": {"maara": len(lista), "laitteet": lista[: siivous.MAKSIMI]}}

    async def _tyhjat_laitteet_siivoa(self, tiedot):
        """🧹 Poista käyttäjän vahvistamat tyhjät laitteet. 🔴 Ei koskaan ilman vahvistusta eikä ilman luetteloa."""
        from . import siivous

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        if tiedot.get("vahvistettu") is not True:
            raise Hylatty("vahvistus_tarvitaan")
        idt = tiedot.get("laitteet")
        if not isinstance(idt, list) or not 0 < len(idt) <= siivous.MAKSIMI or not all(isinstance(i, str) and i for i in idt):
            raise Hylatty("laite_ei_kelpaa")
        return {"tyhjat_laitteet": siivous.siivoa(self.hass, idt)}

    async def _laite_kaytto(self, tiedot):
        """Laite pois käytöstä tässä Home Assistantissa (HA:n laiterekisterin `disabled_by=user`, sama kuin HA:n «Poista laite
        käytöstä») tai takaisin. Integraatiota, tiliä tai laitetta ei poisteta eikä pilveen kosketa; palautettavissa.

        🔴 Vain `integraatio`-parametrin integraation laite (muuten esim. toisen integraation laite ei katoa vahingossa), ei Klevran
        omaa eikä radioiden (ZHA, Z-Wave, Thread) laitteita: koordinaattorin kytkeminen pois katkaisi koko verkon.
        🔴 Vain käyttäjän oma poiskytkentä palautuu tällä: integraation tai konfiguraation poiskytkentää ei ylikirjoiteta.
        HA merkitsee laitteen entiteetit pois ja lataa integraation uudelleen noin 30 s kuluttua, kun laite palautetaan."""
        from homeassistant.helpers import device_registry

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        if tiedot.get("vahvistettu") is not True:
            raise Hylatty("vahvistus_tarvitaan")
        poissa = tiedot.get("poissa")
        domain = str(tiedot.get("integraatio") or "").strip()
        if not isinstance(poissa, bool) or not re.fullmatch(r"[a-z0-9_]{1,64}", domain):
            raise Hylatty("laite_ei_kelpaa")
        if domain in HALLINTA_KIELLETYT or domain in LAITE_KAYTTO_SUOJATUT:
            raise Hylatty("laite_suojattu")
        laite = self._laite_tunnisteesta(tiedot.get("laite_id"))
        domainit = {e.domain for e in (self.hass.config_entries.async_get_entry(x) for x in laiterekisteri.laitteen_entryt(laite)) if e is not None}
        if domain not in domainit:
            raise Hylatty("laite_ei_integraatiolla")
        if domainit - {domain}:
            raise Hylatty("laite_usean_integraation")
        nyt = _arvo(laite.disabled_by) if laite.disabled_by else None
        if poissa:
            if nyt is not None:
                if str(nyt) == "user":
                    return {"laite_kaytto": {"laite_id": laite.id, "poissa": True, "jo_tehty": True}}
                raise Hylatty("laite_poissa_muusta_syysta")
            muutos = device_registry.DeviceEntryDisabler.USER
        else:
            if nyt is None:
                return {"laite_kaytto": {"laite_id": laite.id, "poissa": False, "jo_tehty": True}}
            if str(nyt) != "user":
                raise Hylatty("laite_poissa_muusta_syysta")
            muutos = None
        laiterekisteri.paivita_laite(device_registry.async_get(self.hass), laite, disabled_by=muutos)
        return {"laite_kaytto": {"laite_id": laite.id, "poissa": poissa, "jo_tehty": False}}

    async def _anturi_historia(self, tiedot):
        """📈 HALLINTA 72: minkä tahansa numeerisen entiteetin historia HA:n tilastoista (klevra-home tekniset tiedot, erä 2)."""
        from . import anturihistoria

        eid = str(tiedot.get("entiteetti") or "").strip()
        if not eid or "." not in eid or len(eid) > 255:
            raise Hylatty("laite_ei_kelpaa")
        if self.hass.states.get(eid) is None:
            raise Hylatty("laitetta_ei_loydy")
        if self.jaettu is not None and not self.jaettu(eid):
            raise Hylatty("laite_ei_jaettu")
        return {"anturi_historia": await anturihistoria.hae(self.hass, eid, str(tiedot.get("jakso") or "24h"))}

    async def _lampopumppu_tiedot(self, _tiedot):
        """♨️ Lämpöpumpun viat, kulutus, hyötysuhteet ja asetukset ViCare-integraation muistissa olevasta vastauksesta (lampopumpputiedot_ha.py).
        Vain luku, ei pilvikutsua, ei tunnisteita. 🔴 Vain omistajan koko kotiin: jaetussa kodissa pumpun asetukset eivät kuulu jäsenelle."""
        from . import lampopumpputiedot_ha

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        return {"lampopumppu_tiedot": lampopumpputiedot_ha.hae(self.hass)}

    async def _ilmanvaihto_tiedot(self, _tiedot):
        """🌬 Ilmanvaihtokoneen asetukset, tila ja vikalista vallox-integraation muistissa olevasta vastauksesta (ilmanvaihtotiedot_ha.py).
        Vain luku, ei kutsua koneelle, ei tunnisteita. 🔴 Vain omistajan koko kotiin, kuten lampopumppu_tiedot."""
        from . import ilmanvaihtotiedot_ha

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        return {"ilmanvaihto_tiedot": ilmanvaihtotiedot_ha.hae(self.hass)}

    async def _seuranta_tilasto(self, tiedot):
        """📊 Lämpöpumpun ja ilmanvaihdon seurannan tuntitilasto: monta anturia yhdellä haulla (seurantatilasto.py). Vain luku tallentimesta,
        ei komentoa laitteelle. 🔴 Jakamaton ja puuttuva laite näyttävät samalta (`puuttuu`). Virheestä vain syykoodi."""
        from . import seurantatilasto as S, seurantatilasto_ha as SH

        try:
            return {"seuranta_tilasto": await SH.hae(self.hass, tiedot.get("alku"), tiedot.get("loppu"), tiedot.get("entiteetit"), time.time(),
                                                     lambda eid: self.jaettu is None or self.jaettu(eid))}
        except SH.Liikaa:
            raise Hylatty("liikaa") from None
        except (S.TilastoVirhe, SH.EiSaatavilla) as e:
            raise Hylatty(str(e)) from None
        except Exception:  # noqa: BLE001  tilastorajapinta vaihtelee Home Assistantin versioittain
            raise Hylatty("virhe") from None

    async def _ha_historia(self, tiedot):
        """🪵 HALLINTA 103 (Kehittäjäloki, Niko 20.12.2026): HA:n historia ja logbook samoille entiteeteille ja aikavälille kuin palvelimen loki.
        Vain luku, ei tallenneta. 🔴 Vain jaetut entiteetit (jaettu koti); kelvoton tai jakamaton pudotetaan, ei yhtään kelvollista → virhe."""
        from . import kehittajahistoria

        pyydetyt = kehittajahistoria.entiteetit(tiedot.get("entiteetit"))
        if not pyydetyt:
            raise Hylatty("laite_ei_kelpaa")
        sallitut = [e for e in pyydetyt if self.hass.states.get(e) is not None and (self.jaettu is None or self.jaettu(e))]
        if not sallitut:
            raise Hylatty("laitetta_ei_loydy")
        return {"ha_historia": await kehittajahistoria.hae(self.hass, sallitut, tiedot.get("alku"), tiedot.get("loppu"), tiedot.get("logbook") is not False, self.jaettu)}

    async def _vaihe_analyysi(self, tiedot):
        """🔌 Vaiheen tunnistus kytkentähypyistä (Home 1 20.12.2026): päämittarin vaihevirrat ja kodin tehoanturit HA:n tallentimesta.
        Vain lukee; ei ohjaa eikä kirjoita mitään. Vaiheanturien täytyy olla jaettuja laitteita (jaettu koti)."""
        from . import vaiheanalyysi_ha

        vaiheet = tiedot.get("vaiheet")
        if not isinstance(vaiheet, list) or len(vaiheet) != 3:
            raise Hylatty("vaiheet_ei_kelpaa")
        if self.jaettu is not None and not all(self.jaettu(str(x)) for x in vaiheet):
            raise Hylatty("laite_ei_jaettu")
        return {"vaihe_analyysi": await vaiheanalyysi_ha.hae(self.hass, tiedot)}

    async def _vaihe_koe(self, tiedot):
        """🔌 Ohjattu koe «Tunnista vaihe» (vaihekoe.py): käyttäjän valitsema laite kytketään neljä kertaa hetkeksi päälle ja pois.
        Vain omistajan koko kotiin, vain valolle tai käyttäjän merkitsemälle kytkimelle (ei ryhmälle, kieltolista päällä), yksi koe kerrallaan. Palaa heti; koe ajetaan taustalla
        ja laite palautetaan alkutilaansa aina."""
        from . import vaihekoe_ha

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        virhe, lisa = vaihekoe_ha.tarkista(self.hass, tiedot)
        if virhe:
            raise Hylatty(virhe, lisa)
        return {"vaihe_koe": await vaihekoe_ha.aloita(self.hass, tiedot, lisa)}

    async def _vaihe_koe_tila(self, tiedot):
        """Kokeen eteneminen ja tulos (vain luku)."""
        from . import vaihekoe_ha

        t = vaihekoe_ha.tila(self.hass, tiedot.get("koe_id"))
        if t is None:
            raise Hylatty("koetta_ei_loydy")
        return {"vaihe_koe": t}

    async def _vaihe_koe_keskeyta(self, tiedot):
        """Keskeyttää kokeen heti; laite palautetaan alkutilaansa."""
        from . import vaihekoe_ha

        t = vaihekoe_ha.keskeyta(self.hass, tiedot.get("koe_id"))
        if t is None:
            raise Hylatty("koetta_ei_loydy")
        return {"vaihe_koe": t}

    async def _paikka_tila_aseta(self, tiedot):
        """📍 HALLINTA 103 (Home 11 + Home 8, Niko 20.12.2026): paikan Suljettu/Käytössä-tila palvelimelta. Tallennetaan levylle ja
        noudatetaan ilman palvelinta; pienempi versio hylätään; ylläpitolämpö rajataan vähintään 5 °C:een (jäätymissuoja)."""
        from .paikkatila import PAIKKA_AVAIN, PaikkaTilaVirhe

        p = self.hass.data.get(PAIKKA_AVAIN)
        if p is None:
            raise Hylatty("paikka_tila_ei_kaytossa")
        try:
            return {"paikka_tila": await p.aseta(tiedot.get("tila"), tiedot.get("ylla_c"), tiedot.get("versio"))}
        except PaikkaTilaVirhe as e:
            raise Hylatty(str(e)) from None

    def _huonelammitys(self):
        from .huonelammitys_ha import HUONELAMMITYS_AVAIN

        o = self.hass.data.get(HUONELAMMITYS_AVAIN)
        if o is None:
            raise Hylatty("huonelammitys_ei_kaytossa")
        return o

    async def _huonelammitys_tila(self, tiedot):
        """🌡️ HALLINTA 140: huonelämmityksen näkymä. Vain luku: lämmöt HA:n tilastosta, laskenta kotona. Jaetun kodin asukas näkee vain sallitut anturit."""
        return {"huonelammitys": await self._huonelammitys().tila(tiedot, self.jaettu)}

    async def _huonelammitys_huone(self, tiedot):
        """Huoneen lattiapinta, lämmitystapa ja tavoite kodin omaan talteen. Vain omistaja. Ei kirjoita laitteelle."""
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        r = await self._huonelammitys().huone(tiedot)
        if not r.get("ok"):
            raise Hylatty(r.get("syy") or "huone_virheellinen")
        return {"huonelammitys_huone": r["huone"]}

    async def _huonelammitys_palaute(self, tiedot):
        """«Miltä tuntuu?»: palaute kodin omaan talteen. Myös jaetun kodin asukas. Ei ohjaa mitään."""
        r = await self._huonelammitys().palaute(tiedot)
        if not r.get("ok"):
            raise Hylatty(r.get("syy") or "palaute_virheellinen")
        return {"huonelammitys_palaute": {k: v for k, v in r.items() if k != "ok"}}

    async def _huonelammitys_rele(self, tiedot):
        """Shelly-releen omat asetukset, vain luku (Niko 1.1.2027: lupa lukea): mitä rele tekee sähkökatkon jälkeen ja avaako se piirin itse.
        Luetaan integraation muistissa olevasta asetuksesta; ajastukset samalla luvulla kuin `shelly_ajastukset`. Mitään ei kirjoiteta."""
        from homeassistant.helpers import entity_registry

        from . import huonelammitys as HL
        from . import shellyajastukset as SA

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        er = entity_registry.async_get(self.hass)
        r = er.async_get(str(tiedot.get("entity_id") or ""))
        if r is None or r.domain != "switch":
            raise Hylatty("laitetta_ei_loydy")
        e = self.hass.config_entries.async_get_entry(r.config_entry_id) if r.config_entry_id else None
        if e is None or e.domain != "shelly":
            raise Hylatty("ei_shelly")
        rpc = getattr(getattr(getattr(e, "runtime_data", None), "rpc", None), "device", None)
        if rpc is None:
            raise Hylatty("ei_tuettu")          # Gen1: ei samoja asetuksia
        if not getattr(rpc, "initialized", False):
            raise Hylatty("ei_yhteytta")
        m = re.search(r"-switch:(\d+)$", str(r.unique_id))
        if not m:
            raise Hylatty("ei_tuettu")
        asetus = (getattr(rpc, "config", None) or {}).get("switch:" + m[1])
        try:
            rivit = await SA.lue(rpc=rpc)
            ajastuksia = sum(1 for x in rivit if x.get("paalla") is True and x.get("kanava") in (None, int(m[1])))
        except SA.Virhe:
            ajastuksia = None               # tuntematon, ei nolla
        return {"rele": HL.releen_vikaturva(asetus if isinstance(asetus, dict) else None, ajastuksia)}

    async def _lampopiiri_aseta(self, tiedot):
        """🔥 HALLINTA 117 (Home 8, Niko 20.12.2026): paikallinen lämpöpiiri. Asetukset levylle; säätö pyörii ilman palvelinta ja nettiä.
        Toimilajia ei arvata (ilman sitä piiri ei ohjaa), sama rele vain yhdellä piirillä, jäätymissuoja 5 °C."""
        from .lampopiiri import LAMPOPIIRI_AVAIN, LampopiiriVirhe

        o = self.hass.data.get(LAMPOPIIRI_AVAIN)
        if o is None:
            raise Hylatty("lampopiiri_ei_kaytossa")
        # 🔴 Huonetermostaatti ja lämpöpiiri eivät koskaan aja samaa relettä: käytössä olevan huonetermostaatin rele ei kelpaa lämpöpiirille.
        from .huonetermostaatti import AVAIN as HT_AVAIN

        ht = self.hass.data.get(HT_AVAIN)
        if ht is not None and isinstance(tiedot, dict) and tiedot.get("kaytossa") is True and ht.varaa(tiedot.get("rele")):
            raise Hylatty("rele_varattu")
        try:
            return {"lampopiiri": await o.aseta(tiedot)}
        except LampopiiriVirhe as e:
            raise Hylatty(str(e)) from None

    # ── 🌡️ Huonetermostaatti (vaihe 2, huonetermostaatti_ha.py). Erillään vaiheen 1 käsittelijöistä, jotka eivät ohjaa mitään ──
    def _huonetermostaatti(self):
        from .huonetermostaatti import AVAIN

        o = self.hass.data.get(AVAIN)
        if o is None:
            raise Hylatty("huonetermostaatti_ei_kaytossa")
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        return o

    async def _huonelammitys_termostaatti_tila(self, tiedot):
        """🌡️ Huonetermostaatti (vaihe 2): näkymä. Vain luku: huoneet, esteet, releen vikaturva luettuna, talon pumpun suoja. Vain omistaja."""
        return {"huonetermostaatti": await self._huonetermostaatti().tila(tiedot)}

    async def _huonelammitys_termostaatti_aseta(self, tiedot):
        """Huoneen kytkentä (rele, anturi, NC/NO, käyttöön vain hyväksynnällä ja ilman esteitä) tai talon asetus. Tallentuu kotiin. Releen omia asetuksia ei kirjoiteta.
        Käytöstä poisto avaa Klevran sulkeman piirin."""
        r = await self._huonetermostaatti().aseta(tiedot)
        if not r.get("ok"):
            raise Hylatty(r.get("syy") or "asetus_virheellinen", {"esteet": r["esteet"]} if r.get("esteet") else None)
        return {"huonetermostaatti_aseta": {k: v for k, v in r.items() if k != "ok"}}

    async def _huonelammitys_termostaatti_turva(self, tiedot):
        """Releen turva-asetus (Niko 2.1.2027: lupa kirjoittaa). 🔴 Vain tästä pyynnöstä (käyttäjän painallus) ja vain huoneeseen yhdistettyyn releeseen:
        `initial_state` ja oma ajastin (`auto_on` tai `auto_off`, 40 min). Entiset arvot talteen, takaisinluku, palautus kun yhdistäminen puretaan."""
        r = await self._huonetermostaatti().turva(tiedot)
        if not r.get("ok"):
            raise Hylatty(r.get("syy") or "turva_virheellinen")
        return {"huonetermostaatti_turva": r.get("huone")}

    async def _huonelammitys_termostaatti_koe(self, tiedot):
        """«Kokeile suunta»: kääntää releen 10 minuutiksi ja palauttaa sen. 🔴 Vain tästä pyynnöstä (käyttäjän painallus); mikään kierros ei käynnistä koetta."""
        r = await self._huonetermostaatti().koe(tiedot)
        if not r.get("ok"):
            raise Hylatty(r.get("syy") or "koe_virheellinen")
        return {"huonetermostaatti_koe": r.get("koe")}

    async def _paikka_tila(self, _tiedot):
        from .paikkatila import PAIKKA_AVAIN

        p = self.hass.data.get(PAIKKA_AVAIN)
        if p is None:
            raise Hylatty("paikka_tila_ei_kaytossa")
        return {"paikka_tila": p.p.kuvaus()}

    # ── 🌬 HALLINTA 83 (Home 9, Home 1 18.12.2026): Valloxin profiili ajastimella ──
    VALLOX_PROFIILIT = ("home", "away", "boost", "fireplace", "extra", "auto")
    VALLOX_AJASTETUT = ("boost", "fireplace", "extra")
    VALLOX_EI_RAJAA_MIN = 65535   # vallox_websocket_api: «ei aikarajaa»

    async def _ilmanvaihto_profiili(self, tiedot):
        """Vaihda Valloxin profiili (kotona, poissa, tehostus, takka, extra, auto), ajastettu profiili minuuteiksi tai ilman rajaa:
        HA:n `vallox.set_profile`. 🔴 Vain vallox-integraation fan-entiteetti (rekisterin `platform`), tuntematon profiili hylätään.
        Ajastin vain tehostukselle, takalle ja extralle (`minuutit` 1–65534 TAI `ei_rajaa: true`, ei molempia); kotona, poissa ja
        auto ovat pysyviä eikä niille anneta kestoa. Vastaus kertoo, mitä pyydettiin (ei lue koneen tilaa takaisin)."""
        from homeassistant.helpers import entity_registry

        eid = str(tiedot.get("entiteetti") or "").strip()
        if not re.fullmatch(r"fan\.[a-z0-9_]{1,250}", eid):
            raise Hylatty("laite_ei_kelpaa")
        profiili = tiedot.get("profiili")
        if not isinstance(profiili, str) or profiili not in self.VALLOX_PROFIILIT:
            raise Hylatty("profiili_ei_kelpaa")
        minuutit, ei_rajaa = tiedot.get("minuutit"), tiedot.get("ei_rajaa")
        if ei_rajaa not in (None, True, False):
            raise Hylatty("kesto_ei_kelpaa")
        if minuutit is not None and (isinstance(minuutit, bool) or not isinstance(minuutit, int) or not 1 <= minuutit < self.VALLOX_EI_RAJAA_MIN):
            raise Hylatty("kesto_ei_kelpaa")
        if minuutit is not None and ei_rajaa:
            raise Hylatty("kesto_ei_kelpaa")
        if profiili in self.VALLOX_AJASTETUT:
            if minuutit is None and not ei_rajaa:
                raise Hylatty("kesto_puuttuu")
        elif minuutit is not None or ei_rajaa:
            raise Hylatty("kesto_ei_kelpaa")
        e = entity_registry.async_get(self.hass).async_get(eid)
        if e is None or self.hass.states.get(eid) is None:
            raise Hylatty("laitetta_ei_loydy")
        if str(e.platform or "") != "vallox":
            raise Hylatty("ei_vallox")
        if self.jaettu is not None and not self.jaettu(eid):
            raise Hylatty("laite_ei_jaettu")
        data = {"profile": profiili}
        if profiili in self.VALLOX_AJASTETUT:
            data["duration"] = self.VALLOX_EI_RAJAA_MIN if ei_rajaa else minuutit
        await self.hass.services.async_call("vallox", "set_profile", data, blocking=True)
        return {"ilmanvaihto_profiili": {"entiteetti": eid, "profiili": profiili,
                                         "minuutit": None if ei_rajaa else data.get("duration"), "ei_rajaa": bool(ei_rajaa)}}

    async def _talo_asetus(self, tiedot):
        """🌡 1.186.0 (Niko 31.12.2026): tuloilman tavoite, suodattimen vaihtopäivä tai käyttöveden tavoite, takaisinluku laitteelta.
        Säännöt ja rajat taloasetus.py, laitteet taloasetus_ha.py. 🔴 Vain omistajan koko kotiin, kuten ilmanvaihto_tiedot."""
        from . import taloasetus_ha
        from .taloasetus import TaloAsetusVirhe

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        try:
            return {"talo_asetus": await taloasetus_ha.hae(self.hass).aseta(tiedot)}
        except TaloAsetusVirhe as e:
            raise Hylatty(str(e), e.tiedot) from None

    async def _ehdotus_vahti(self, _tiedot):
        """🛟 Tuloilman muutoksen vuorokauden vahdin tila (taloasetus_ha.py). Vain luku. 🔴 Vain omistajan koko kotiin."""
        from . import taloasetus_ha

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        return {"ehdotus_vahti": {"vahdit": await taloasetus_ha.hae(self.hass).vahtitila()}}

    async def _kamera_kuva(self, tiedot):
        """📷 kamerat-1220 vaihe 1 (HALLINTA-numero annetaan julkaisussa): kameran tuoreimman still-kuvan pienennetty versio base64:nä. Vain luku; kuvaa ei
        tallenneta eikä lokiteta (kamerakuva.py). 🔴 Vain `camera.*`, olemassa oleva ja jaettu entiteetti."""
        from . import kamerakuva

        eid = str(tiedot.get("entiteetti") or "").strip()
        if not kamerakuva.TUNNUS.fullmatch(eid):
            raise Hylatty("laite_ei_kelpaa")
        if self.hass.states.get(eid) is None:
            raise Hylatty("laitetta_ei_loydy")
        if self.jaettu is not None and not self.jaettu(eid):
            raise Hylatty("laite_ei_jaettu")
        try:
            return {"kamera_kuva": await kamerakuva.hae(self.hass, eid, tiedot.get("leveys"))}
        except ValueError as e:   # kuvaa ei saada kelvolliseksi: syy ilman kuvaa tai entiteettiä
            raise Hylatty(str(e)) from None

    async def _media_kuva(self, tiedot):
        """🖼 HALLINTA 113 (Home 3, Niko 20.12.2026): mediasoittimen kansikuva pienennettynä base64:nä. Vain luku; kuvaa ei tallenneta eikä lokiteta
        (mediakuva.py). 🔴 Vain `media_player.*`, olemassa oleva ja jaettu entiteetti; kuva haetaan HA:n sisällä, tokenia ei välitetä ulos."""
        from . import mediakuva, radiotauko

        eid = str(tiedot.get("entiteetti") or "").strip()
        if not mediakuva.TUNNUS.fullmatch(eid):
            raise Hylatty("laite_ei_kelpaa")
        if self.hass.states.get(eid) is None:
            raise Hylatty("laitetta_ei_loydy")
        if self.jaettu is not None and not self.jaettu(eid):
            raise Hylatty("laite_ei_jaettu")
        if radiotauko.on_radio(self.hass.states.get(eid).attributes.get("media_content_id")):     # kanavan logoa ei näytetä
            raise Hylatty("ei_kuvaa")
        try:
            return {"media_kuva": await mediakuva.hae(self.hass, eid)}
        except ValueError as e:
            raise Hylatty(str(e)) from None

    async def _kamera_tapahtumat(self, tiedot):
        """📷 HALLINTA 81: kameran event-entiteetin tapahtumat (aika + laji) HA:n tallentimesta. Vain luku; ei tallenteita."""
        from . import kameratapahtumat

        eid = str(tiedot.get("entiteetti") or "").strip()
        if not re.fullmatch(r"event\.[a-z0-9_]{1,250}", eid):
            raise Hylatty("laite_ei_kelpaa")
        if self.hass.states.get(eid) is None:
            raise Hylatty("laitetta_ei_loydy")
        if self.jaettu is not None and not self.jaettu(eid):
            raise Hylatty("laite_ei_jaettu")
        return {"kamera_tapahtumat": await kameratapahtumat.hae(self.hass, eid, tiedot.get("tunnit"), tiedot.get("enintaan"))}

    @staticmethod
    def _jalkeen(tiedot):
        """Klevra-home #416: `jalkeen` (epoch s, luku) = sovelluksen edellinen haku → vain uudet. Puuttuu → None (koko jakso)."""
        j = tiedot.get("jalkeen")
        if j is None:
            return None
        if isinstance(j, bool) or not isinstance(j, (int, float)) or j != j or j in (float("inf"), float("-inf")):
            raise Hylatty("asetus_ei_kelpaa")
        return float(j)

    async def _energia_tunnit(self, tiedot):
        """1.58.0: laitteen tämän päivän kulutus tunneittain (lattialämmityksen laitenäkymä). Ei hintoja (ne tulevat Aulasta)."""
        from . import energiatunnit

        eid = str(tiedot.get("entiteetti") or "").strip()
        if not re.fullmatch(r"sensor\.[a-z0-9_]{1,250}", eid):
            raise Hylatty("laite_ei_kelpaa")
        try:
            return {"energia_tunnit": await energiatunnit.hae(self.hass, eid, self._jalkeen(tiedot))}
        except ValueError as e:
            raise Hylatty(str(e)) from None

    async def _energia_jakso(self, tiedot):
        """Kodin energiavirrat tunneittain HA:n energiapaneelin lähteistä (verkosta, verkkoon, aurinko, akku).
        Energian Lasku ja Analyysi (Niko 16.12.2026). {alku, loppu} ISO-aikoina, enintään 62 vrk. Ei hintoja (ne tulevat Aulasta)."""
        from datetime import datetime

        from . import energiajakso

        try:
            alku = datetime.fromisoformat(str(tiedot.get("alku") or ""))
            loppu = datetime.fromisoformat(str(tiedot.get("loppu") or ""))
        except ValueError:
            raise Hylatty("jakso_ei_kelpaa") from None
        if alku.tzinfo is None or loppu.tzinfo is None:
            raise Hylatty("jakso_ei_kelpaa")
        try:
            return {"energia_jakso": await energiajakso.hae(self.hass, alku, loppu)}
        except ValueError as e:
            raise Hylatty(str(e)) from None

    async def _energia_historia(self, tiedot):
        """📈 Energian tuntihistoria etänä: täsmälleen kotiverkon /historia-vastaus (lahihistoria.py), samat rajat ja yhteinen yhden haun varaus.
        Virheestä vain syykoodi: tuntikulutus tai anturin nimi ei saa päätyä lokiin."""
        from . import lahihistoria as H

        idt = tiedot.get("laitteet")
        if idt is not None and (not isinstance(idt, list) or not all(isinstance(x, str) for x in idt)):
            raise Hylatty("id")
        try:
            return {"energia_historia": await H.hae(self.hass, tiedot.get("alku"), tiedot.get("loppu"), ",".join(idt) if idt else None, time.time(),
                                                    lambda eid: self.jaettu is None or self.jaettu(eid))}
        except H.LiikaaVirhe:
            raise Hylatty("liikaa") from None
        except (H.HistoriaVirhe, H.EiSaatavilla) as e:
            raise Hylatty(str(e)) from None
        except Exception:  # noqa: BLE001  tilastorajapinta vaihtelee HA-versioittain
            raise Hylatty("virhe") from None

    # ── ⚡ HALLINTA_VERSIO 71 (Niko 18.12.2026): laske energia tehosta ja Amina S -laturin quirk ──────────────

    async def _energia_integraali(self, tiedot):
        """«Laske energia tehosta»: HA:n integraaliapuri tehoanturille, jolla ei ole kWh:ta (energiaapuri.py)."""
        from . import energiaapuri

        try:
            return {"energia_integraali": await energiaapuri.luo(self.hass, str(tiedot.get("entiteetti") or "").strip())}
        except ValueError as e:
            raise Hylatty(str(e)) from None

    async def _amina_quirk_tila(self, _tiedot):
        """Amina S: onko laitetta, virallista tukea, riittävä zhaquirks ja onko Klevran quirk jo paikallaan (aminaquirk.py)."""
        from . import aminaquirk

        return {"amina": await aminaquirk.tila(self.hass)}

    async def _amina_quirk_asenna(self, _tiedot):
        """Amina S: quirk custom_quirks_path-hakemistoon (upstream-PR #5450, Apache-2.0). Vaatii HA:n uudelleenkäynnistyksen."""
        from . import aminaquirk

        try:
            return {"amina": await aminaquirk.asenna(self.hass)}
        except aminaquirk.Ristiriita as e:
            raise Hylatty(e.syy, {"selite": e.selite}) from None

    async def _amina_quirk_poista(self, _tiedot):
        from . import aminaquirk

        return {"amina": await aminaquirk.poista_oma(self.hass)}

    async def _puhallin_historia(self, tiedot):
        """1.42.0: käyrä, käynnit ja yhteenveto jaksolle (24h, 7pv, 30pv, kk, vuosi) Home Assistantin historiasta."""
        from .puhallin import PuhallinVirhe, puhallin_id

        p = self._puhallin_olio()
        pid = puhallin_id(tiedot.get("id"))
        puh = (p.data.get(pid) or {}).get("puhallin")
        teho = (self._entry_olio().options.get("tehot") or {}).get(puh) if puh else None
        try:
            return {"puhallin_historia": await p.historia(pid, str(tiedot.get("jakso") or "24h"), teho,
                                                         kuukausi=tiedot.get("kuukausi"), vuosi=tiedot.get("vuosi"),
                                                         jalkeen=self._jalkeen(tiedot))}
        except PuhallinVirhe as e:
            raise Hylatty(str(e)) from None

    async def _puhallin_tapahtuma(self, tiedot):
        """1.42.0: tapahtuman lajin korjaus (suihku, sauna, muu, ei); «ei» jää pois opituista piikeistä."""
        from .puhallin import PuhallinVirhe, puhallin_id

        try:
            e = await self._puhallin_olio().korjaa(puhallin_id(tiedot.get("id")), tiedot.get("alku"), tiedot.get("laji"))
            return {"puhallin_tapahtuma": e}
        except PuhallinVirhe as v:
            raise Hylatty(str(v)) from None

    async def _puhallin_sauna_lopeta(self, tiedot):
        """🧖 {id} → puhaltimen saunatila päättyy heti."""
        from .puhallin import PuhallinVirhe, puhallin_id

        try:
            return {"puhallin_sauna": self._puhallin_olio().lopeta_sauna(puhallin_id(tiedot.get("id")))}
        except PuhallinVirhe as e:
            raise Hylatty(str(e)) from None

    async def _puhallin_poista(self, tiedot):
        from .puhallin import PuhallinVirhe, puhallin_id

        try:
            pid = puhallin_id(tiedot.get("id"))
            await self._puhallin_olio().poista(pid)
            return {"poistettu": pid}
        except PuhallinVirhe as e:
            raise Hylatty(str(e)) from None

    # ── 🚨 Klevran oma hälytin (1.24.0, Niko 14.12.2026) ─────────────────────
    #
    # 🔴 Koodit kulkevat tehtävän kentässä `koodi`, jonka palvelin poistaa tehtävästä heti noudon jälkeen. Tulokseen
    # ei koskaan palauteta koodia eikä tiivistettä.

    def _halytin_olio(self):
        h = self.hass.data.get("klevra_halytin")
        if h is None:
            raise Hylatty("halytin_ei_kaytossa")
        return h

    async def _halytin_tee(self, teko):
        from .halytinsaannot import HalytinVirhe

        h = self._halytin_olio()
        try:
            await teko(h)
        except HalytinVirhe as e:
            raise Hylatty(str(e), e.tiedot) from None
        return {"halytin": h.kuvaus()}

    # ── 🔥 Paloturva ja vesivuoto (1.57.0, Niko 16.12.2026) ─────────────────

    def _paloturva_olio(self):
        p = self.hass.data.get("klevra_paloturva")
        if p is None:
            raise Hylatty("paloturva_ei_kaytossa")
        return p

    async def _paloturva_tee(self, teko):
        from .paloturvasaannot import PaloVirhe

        p = self._paloturva_olio()
        try:
            tulos = await teko(p)
        except PaloVirhe as e:
            raise Hylatty(str(e)) from None
        return {**(tulos or {}), "palo": p.kuvaus()}

    async def _palo_tila(self, _tiedot):
        # 🔴 Ei odota kaiutinlisäosaa: kuittaus on samassa jonossa. Kaiuttimien tieto luetaan taustalla minuutin välein.
        return {"palo": self._paloturva_olio().kuvaus()}

    async def _palo_kuittaa(self, tiedot):
        kuka = str(tiedot.get("kuka") or "").strip()[:40] or None
        return await self._paloturva_tee(lambda p: p.kuittaa(kuka=kuka, vaara=tiedot.get("vaara") is True, halytys=tiedot.get("halytys")))

    async def _vuoto_kuittaa(self, tiedot):
        kuka = str(tiedot.get("kuka") or "").strip()[:40] or None
        return await self._paloturva_tee(lambda p: p.kuittaa_vuoto(tiedot.get("anturit"), kuka=kuka, aika=tiedot.get("aika")))

    async def _palo_asetukset(self, tiedot):
        a = tiedot.get("asetukset")
        if not isinstance(a, dict):
            raise Hylatty("asetus_ei_kelpaa")
        kuka = str(tiedot.get("kuka") or "").strip()[:40] or None
        return await self._paloturva_tee(lambda p: p.aseta(a, vahvistettu=tiedot.get("vahvistettu") is True, kuka=kuka))

    async def _palo_testaa(self, tiedot):
        return await self._paloturva_tee(lambda p: p.testaa(huone=tiedot.get("huone")))

    async def _vesi_avaa(self, tiedot):
        kuka = str(tiedot.get("kuka") or "").strip()[:40] or None
        return await self._paloturva_tee(lambda p: p.vesi(True, kuka=kuka))

    async def _vesi_sulje(self, tiedot):
        kuka = str(tiedot.get("kuka") or "").strip()[:40] or None
        return await self._paloturva_tee(lambda p: p.vesi(False, kuka=kuka))

    async def _halytin(self, _tiedot):
        return {"halytin": self._halytin_olio().kuvaus()}

    async def _halytin_viritys(self, tiedot):
        tila = str(tiedot.get("tila") or "")
        koodi = tiedot.get("koodi") if isinstance(tiedot.get("koodi"), str) else None
        if tila == "kotona":
            return await self._halytin_tee(lambda h: h.pura(koodi))
        return await self._halytin_tee(lambda h: h.virita(tila, koodi=koodi, ohita=bool(tiedot.get("ohita"))))

    async def _halytin_kayttaja(self, tiedot):
        k = tiedot.get("koodi") if isinstance(tiedot.get("koodi"), dict) else {}
        return await self._halytin_tee(lambda h: h.kayttaja(tiedot.get("nimi"), k.get("uusi"), koodi=k.get("vahvistus"), kid=tiedot.get("id")))

    async def _halytin_kayttaja_poista(self, tiedot):
        koodi = tiedot.get("koodi") if isinstance(tiedot.get("koodi"), str) else None
        return await self._halytin_tee(lambda h: h.poista_kayttaja(str(tiedot.get("id") or ""), koodi=koodi))

    async def _halytin_asetukset(self, tiedot):
        koodi = tiedot.get("koodi") if isinstance(tiedot.get("koodi"), str) else None
        return await self._halytin_tee(lambda h: h.aseta(koodi=koodi, anturit=tiedot.get("anturit"),
                                                         sireeni=tiedot.get("sireeni"), asetukset=tiedot.get("asetukset")))

    # ── 🔐 Face ID -purku (1.30.0, Niko 15.12.2026; sopimus K-20261215-faceid-purku) ──
    # Ainoa poikkeus «purku vaatii koodin» -sääntöön. Avain rekisteröidään koodilla; purku vaatii sillan antaman
    # kertakäyttöisen haasteen allekirjoituksen. Kodin tunnus allekirjoitettavassa viestissä = config entry id.

    def _koti_tunnus(self):
        return str(getattr(self.entry, "entry_id", None) or "klevra")

    async def _halytin_avain_lisaa(self, tiedot):
        koodi = tiedot.get("koodi") if isinstance(tiedot.get("koodi"), str) else None
        return await self._halytin_tee(lambda h: h.avain_lisaa(tiedot.get("laite_id"), tiedot.get("laite_nimi"),
                                                               tiedot.get("julkinen"), koodi))

    async def _halytin_avain_poista(self, tiedot):
        koodi = tiedot.get("koodi") if isinstance(tiedot.get("koodi"), str) else None
        return await self._halytin_tee(lambda h: h.avain_poista(tiedot.get("laite_id"), koodi))

    async def _halytin_avaimet(self, _tiedot):
        return {"avaimet": self._halytin_olio().h.avainluettelo()}

    async def _halytin_haaste(self, tiedot):
        from .halytinsaannot import HalytinVirhe

        try:
            return {**self._halytin_olio().haaste(tiedot.get("laite_id")), "koti": self._koti_tunnus()}
        except HalytinVirhe as e:
            raise Hylatty(str(e), e.tiedot) from None

    async def _halytin_pura_faceid(self, tiedot):
        return await self._halytin_tee(lambda h: h.pura_faceid(tiedot.get("laite_id"), tiedot.get("nonce"), tiedot.get("aika"),
                                                               tiedot.get("allekirjoitus"), self._koti_tunnus()))

    # ── 🏠 Kotona/Poissa ja läsnäolo (1.25.0, Niko 15.12.2026) ───────────────
    #
    # 🔴 Puhelin lähettää vain laite_id:n, nimen ja tilan (kotona/poissa). Ei koordinaatteja eikä sijaintia.

    def _kotipoissa_olio(self):
        k = self.hass.data.get("klevra_kotipoissa")
        if k is None:
            raise Hylatty("kotipoissa_ei_kaytossa")
        return k

    async def _kotipoissa_tee(self, teko):
        from .kotipoissasaannot import KotiPoissaVirhe
        from .poissalaitteet import LaiteVirhe

        k = self._kotipoissa_olio()
        try:
            return {"kotipoissa": await teko(k)}
        except KotiPoissaVirhe as e:
            raise Hylatty(str(e)) from None
        except LaiteVirhe as e:
            raise Hylatty(str(e), {"kohde": e.kohde} if e.kohde else None) from None

    async def _kotipoissa_kokeile(self, tiedot):
        if tiedot.get("vahvistettu") is not True:
            raise Hylatty("vahvistus_puuttuu")
        return await self._kotipoissa_tee(lambda k: k.kokeile(tiedot.get("suunta")))

    async def _kotipoissa_kokeile_lopeta(self, _tiedot):
        return await self._kotipoissa_tee(lambda k: k.kokeile_lopeta())

    async def _kotipoissa(self, _tiedot):
        return {"kotipoissa": self._kotipoissa_olio().kuvaus()}

    async def _kotipoissa_aseta(self, tiedot):
        return await self._kotipoissa_tee(lambda k: k.kasin(tiedot.get("tila"), tiedot.get("paluu_aika")))

    async def _kotipoissa_asetukset(self, tiedot):
        return await self._kotipoissa_tee(lambda k: k.aseta(tiedot.get("asetukset")))

    # ── 📍 HA:n kodin sijainti (HALLINTA 138) ─────────────────────────────────
    # 🔴 Koordinaatit eivät lähde kotoa: ei vastauksiin eikä lokiin. Alkuperäinen arvo jää lisäosan muistiin palautusta varten.

    def _sijaintimuisti(self):
        if getattr(self, "_sm", None) is None:
            from homeassistant.helpers.storage import Store

            self._sm = Store(self.hass, 1, "klevra.sijainti")
        return self._sm

    async def _vie_sijainti(self, lat, lon):
        try:
            await self.hass.services.async_call("homeassistant", "set_location", {"latitude": lat, "longitude": lon}, blocking=True)
        except Exception:  # noqa: BLE001 — virheen tekstissä voi olla koordinaatit: vain syykoodi
            raise Hylatty("sijainti_ei_asettunut") from None
        c = self.hass.config
        if abs(c.latitude - lat) > 1e-6 or abs(c.longitude - lon) > 1e-6:
            raise Hylatty("sijainti_ei_asettunut")

    async def _sijainti_aseta(self, tiedot):
        lat, lon = tiedot.get("latitude"), tiedot.get("longitude")
        luku = lambda x, raja: isinstance(x, (int, float)) and not isinstance(x, bool) and -raja <= x <= raja
        if not (luku(lat, 90) and luku(lon, 180)) or (lat == 0 and lon == 0):
            raise Hylatty("sijainti_ei_kelpaa")
        muisti = self._sijaintimuisti()
        c, tallennettu = self.hass.config, None
        if not await muisti.async_load():      # vain ENSIMMÄINEN muutos tallentaa: palautus vie aikaan ennen Klevraa
            tallennettu = (c.latitude, c.longitude)
            await muisti.async_save({"latitude": c.latitude, "longitude": c.longitude})
        try:
            await self._vie_sijainti(float(lat), float(lon))
        except Hylatty:
            # Mikään ei muuttunut → muisti pois: muuten myöhempi palautus veisi vanhentuneeseen arvoon (Home 10).
            if tallennettu == (c.latitude, c.longitude):
                await muisti.async_save({})
            raise
        return {"asetettu": True, "palautettavissa": True}

    async def _sijainti_palauta(self, _tiedot):
        muisti = self._sijaintimuisti()
        vanha = await muisti.async_load()
        if not vanha:
            raise Hylatty("sijainti_ei_palautettavaa")
        await self._vie_sijainti(float(vanha["latitude"]), float(vanha["longitude"]))
        await muisti.async_save({})           # tyhjä = ei palautettavaa (poisto ei tyhjennä olion omaa välimuistia)
        return {"asetettu": True, "palautettavissa": False}

    async def _lasnaolo(self, tiedot):
        return await self._kotipoissa_tee(lambda k: k.lasnaolo(tiedot.get("laite_id"), tiedot.get("nimi"), tiedot.get("tila"), tiedot.get("aika")))

    async def _lasnaolo_poista(self, tiedot):
        return await self._kotipoissa_tee(lambda k: k.poista(tiedot.get("laite_id")))

    # ── 🔥 Lämmityksen aikataulu kotona (1.55.0, Niko 16.12.2026, klevra-home LAMMITYS-OHJAUS.md erä B) ──
    #
    # 🔴 Palvelin lähettää aikataulun vain, kun Home ohjaa (ohjaaja=home, ei hätäseisiä, käyttäjän kytkin päällä).
    # Lisäosa ajaa sitä enintään 6 h (`voimassa_asti`) ja palauttaa laitteen talteen otettuun tilaan.

    def _lammitys_olio(self):
        o = self.hass.data.get("klevra_lammitys")
        if o is None:
            raise Hylatty("lammitys_ei_kaytossa")
        return o

    async def _lammitys_tee(self, teko):
        from .lammitysaikataulu import LammitysVirhe

        try:
            return await teko(self._lammitys_olio())
        except LammitysVirhe as e:
            raise Hylatty(str(e)) from None

    async def _lammitys_aikataulu(self, tiedot):
        return await self._lammitys_tee(lambda o: o.aseta(tiedot))

    async def _lammitys_aikataulu_poista(self, tiedot):
        return await self._lammitys_tee(lambda o: o.poista((tiedot or {}).get("entity_id")))

    async def _lammitys_aikataulu_tila(self, _tiedot):
        return self._lammitys_olio().kuvaus()

    # ── ⚡ Pörssiohjaus kotona (ominaisuus `porssi_kotona`, Niko 1.1.2027): palvelin antaa säännöt, koti laskee ja ajaa suunnitelman julkaistuista hinnoista ──
    def _porssi_olio(self):
        o = self.hass.data.get("klevra_porssi")
        if o is None:
            raise Hylatty("porssi_ei_kaytossa")
        # 🔴 `jaettu` annetaan sillalta aina, joten se ei kerro rajauksesta (1.110.0): rajaus on päällä vain, kun «Jaettavat laitteet» on asetettu.
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        return o

    async def _porssi_saannot(self, tiedot):
        """Koko kodin sääntölista kerralla. Vastaus on kuittaus: palvelin lopettaa oman ohjauksensa vain laitteelle, jonka tiiviste täsmää ja tila on ajossa."""
        from .porssiohjaus import PorssiVirhe

        try:
            return {"porssi": await self._porssi_olio().aseta(tiedot)}
        except PorssiVirhe as e:
            raise Hylatty(str(e)) from None

    async def _porssi_tila(self, tiedot):
        """Palvelimen taustakysely saa vain kuittauksen. 🔴 Auton varaus ja latausajat lähtevät vain, kun omistaja avaa näkymän (`nakyma`)."""
        if (tiedot or {}).get("nakyma") is not True:
            return {"porssi": self._porssi_olio().kuvaus(nakyma=False)}
        return {"porssi": {**self._porssi_olio().kuvaus(), "lataus": self._alylataus_kuvaus()}}

    # ── 🚗 Auton latauksen suunnitelma kotona (alylataus_koti_ha.py, Niko 1.1.2027 klo 12.56). 🔴 Ei kytketty laturiin: vain asetus ja laskenta ──
    def _alylataus_kuvaus(self):
        o = self.hass.data.get("klevra_alylataus")
        return o.kuvaus() if o is not None else []

    async def _alylataus_aseta(self, tiedot):
        from .alylataus_asetus import AsetusVirhe

        o = self.hass.data.get("klevra_alylataus")
        if o is None:
            raise Hylatty("alylataus_ei_kaytossa")
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        try:
            return {"lataus": await o.aseta(tiedot)}
        except AsetusVirhe as e:
            raise Hylatty(str(e)) from None

    # ── 🧺 Kodinkoneen kertakäynnistys halvimpaan hetkeen, laskenta kotona (koneajastus_ha.py) ──
    async def _kone_ajastus(self, tiedot):
        from .koneajastus import KoneVirhe

        o = self.hass.data.get("klevra_koneajastus")
        if o is None:
            raise Hylatty("kone_ei_kaytossa")
        eid = str((tiedot or {}).get("entiteetti") or "")
        if self.jaettu is not None and not self.jaettu(eid):
            raise Hylatty("laite_ei_jaettu")
        try:
            return {"kone_ajastus": await o.aseta(tiedot)}
        except KoneVirhe as e:
            raise Hylatty(str(e)) from None

    async def _kone_siirra(self, vanha, uusi):
        """Kodin laskeman käynnistyksen siirto. → "siirretty" | "muuttunut" | "ei_tiedossa" | "lataus_kesken". Tarkistus ja kirjoitus saman lukon sisällä.
        🔴 Käyttäjän teko Home Assistantissa voittaa: poistettua, sammutettua tai muokattua automaatiota ei kirjoiteta takaisin.
        🔴 `lataus_kesken` (Home Assistant ei vahvistanut uudelleenlatausta): ei tiedetä, kumpi hetki on ladattuna. Tiedostoon jää silloin AIKAISEMPI hetki.
        Jos kone ehtii käynnistyä, myöhempi lataus tuo enää menneen hetken, joten kone ei käynnisty toista kertaa."""
        alku = asyncio.get_running_loop().time()
        async with _automaatiolukko(self):
            return await self._kone_siirra_lukossa(vanha, uusi, alku)

    async def _kone_siirra_lukossa(self, vanha, uusi, alku):
        from .koneajastus import paketin_alku

        kesken = self.hass.data.get(KONE_LATAUS_AVAIN)
        if (kesken is not None and not kesken.done()) or asyncio.get_running_loop().time() - alku > KONE_LATAUS_S:
            return "ei_tiedossa"   # edellinen lataus on yhä auki, tai lukkoa odotettiin niin kauan, ettei kukaan enää odota siirtoa: mitään ei kirjoiteta
        tila = await self._kone_ennallaan(vanha)
        if tila != "ennallaan":
            return tila
        vanha_alku = paketin_alku(vanha)
        await self._kirjoita_klevran(self._automaatio_yaml(uusi), lataa=False)
        lataus = None
        ehti = time.time() < vanha_alku - 60   # levy saattoi odottaa: vanha hetki on ehkä jo ajettu
        if ehti:
            lataus = asyncio.ensure_future(self._lataa_automaatiot())
            valmiit, _ = await asyncio.wait({lataus}, timeout=KONE_LATAUS_S)
            if valmiit and lataus.exception() is None:
                return "siirretty"
            _LOGGER.warning("automaatioiden lataus ei vahvistunut kodinkoneen siirrossa")
        # 🔴 Latausta odotettiin jopa 45 s. Home Assistantin oma näkymä kirjoittaa tiedostoa ilman Klevran lukkoa: jos käyttäjä poisti tai muutti ajastuksen sillä välin,
        # vanhaa ei kirjoiteta takaisin (katselmus K2-B).
        tallella = await self._kone_kumpi([uusi]) == 0
        jaa = uusi
        if tallella and paketin_alku(uusi) > vanha_alku:
            await self._kirjoita_klevran(self._automaatio_yaml(vanha), lataa=False)
            jaa = vanha
        self.hass.data[KONE_LATAUS_AVAIN] = asyncio.ensure_future(self._kone_lataa_uudelleen(lataus, jaa if tallella else None))
        return "lataus_kesken" if tallella else "muuttunut"

    def _kone_ajettu(self, paketti):
        """Onko automaatio lauennut paketin hetkellä tai sen jälkeen? None = ei tiedetä (automaatio ei ole ladattuna)."""
        from datetime import datetime

        from .koneajastus import paketin_alku

        st = self._automaatio_entiteetti(self.AUTOMAATIO_ETULIITE + paketti["tunnus"])
        if st is None or st.state not in ("on", "off"):
            return None
        v = st.attributes.get("last_triggered")
        try:
            v = datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v is not None and not isinstance(v, datetime) else v
            return v is not None and v.timestamp() >= paketin_alku(paketti) - 60
        except ValueError:
            return None

    async def _kone_tarkista_kaynnistys(self, paketti, ajettu):
        """Lataus päättyi vasta, kun tiedoston hetki oli ohi: käynnistyikö kone? Jos varmasti ei, käyttäjälle kerrotaan kerran. Epävarmasta ei väitetä mitään."""
        from .koneajastus import paketin_alku

        o = self.hass.data.get("klevra_koneajastus")
        if o is None or time.time() < paketin_alku(paketti) or ajettu or self._kone_ajettu(paketti) is not False:
            return
        if await self._kone_ennallaan(paketti) == "ennallaan":   # käyttäjän poistamasta, muuttamasta tai sammuttamasta ei ilmoiteta
            o.ei_kaynnistynyt(paketti)

    async def _kone_lataa_uudelleen(self, edellinen, paketti=None):
        """Vahvistamattoman latauksen jälkeen: kun se päättyy, tiedoston nykyinen sisältö ladataan vielä kerran. 🔴 Latausta ei peruta kesken: se jättäisi
        kodin automaatioita lataamatta."""
        if edellinen is not None:
            await asyncio.wait({edellinen})
            if edellinen.exception() is not None:
                _LOGGER.debug("edellinen automaatioiden lataus päättyi virheeseen")
        ajettu = self._kone_ajettu(paketti) is True if paketti is not None else False   # ennen viimeistä latausta
        try:
            await self._lataa_automaatiot()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("automaatioiden uudelleenlataus ei onnistunut")
        if paketti is not None:
            try:
                await self._kone_tarkista_kaynnistys(paketti, ajettu)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("kodinkoneen käynnistymistä ei voitu tarkistaa")

    async def _kone_rivi(self, tunnus):
        """Ajastuksen automaatio tiedostosta tai None."""
        id_ = self.AUTOMAATIO_ETULIITE + str(tunnus)
        return next((r for r in await self.hass.async_add_executor_job(self._lue_automaatiot) if isinstance(r, dict) and r.get("id") == id_), None)

    async def _kone_kumpi(self, paketit):
        """Mikä saman tunnuksen paketeista on automaatiotiedostossa täsmälleen? → järjestysnumero tai None (poistettu, muokattu). Vain luku."""
        import yaml

        rivi = await self._kone_rivi(paketit[0]["tunnus"])
        return next((i for i, p in enumerate(paketit) if rivi == yaml.safe_load(yaml.safe_dump(self._automaatio_yaml(p), allow_unicode=True))), None)

    async def _kone_ennallaan(self, paketti):
        """Onko automaatio täsmälleen Klevran kirjoittama ja päällä? → "ennallaan" | "muuttunut" (poistettu, muokattu, sammutettu) | "ei_tiedossa". Vain luku."""
        if await self._kone_kumpi([paketti]) is None:
            return "muuttunut"
        st = self._automaatio_entiteetti(self.AUTOMAATIO_ETULIITE + paketti["tunnus"])
        if st is None or st.state not in ("on", "off"):
            return "ei_tiedossa"   # Home Assistant käynnistyy tai lataa automaatioita: ei arvata, seuraava hintapäivitys yrittää uudelleen
        return "ennallaan" if st.state == "on" else "muuttunut"

    @_yksi_kerrallaan
    async def _kone_ajastus_tila(self, tiedot):
        """Kodinkoneen voimassa oleva kertakäynnistys. Vain luku: sääntö ei raukea eikä mitään kirjoiteta. → {"kone_ajastus": {…} | None}.
        None = ajastusta ei ole: ei tehty, jo käynnistynyt, poistettu, sammutettu tai muokattu. Tuntematon tila on virhe, ei None."""
        from . import koneajastus as K

        o = self.hass.data.get("klevra_koneajastus")
        if o is None:
            raise Hylatty("kone_ei_kaytossa")
        tunnus = str((tiedot or {}).get("tunnus") or "")
        if not K.TUNNUS.match(tunnus):
            raise Hylatty("tunnus_ei_kelpaa")
        nyt, s = time.time(), o.k.a.get(tunnus)
        if s is None:   # palvelimen kirjoittama kiinteä hetki (koti ei voinut laskea): se on yhtä lailla voimassa, mutta koti ei siirrä sitä
            s = K.rivista(tunnus, await self._kone_rivi(tunnus))
        aie = o.k.aikeet.get(tunnus)
        if aie is not None and await self._kone_kumpi([K.paketti(aie)]) == 0:
            s = aie   # kirjoitus ehti tiedostoon, mutta säännön tallennus on kesken: tiedosto kertoo, milloin kone käynnistyy
        if s is None or s["alku"] <= nyt:
            return {"kone_ajastus": None}
        if self.jaettu is not None and not self.jaettu(s["entiteetti"]):
            raise Hylatty("laite_ei_jaettu")
        tila = await self._kone_ennallaan(K.paketti(s))
        if tila == "ei_tiedossa":
            raise Hylatty("ajastuksen_tila_ei_tiedossa")
        return {"kone_ajastus": K.tila(s) if tila == "ennallaan" else None}

    @_yksi_kerrallaan
    async def _kone_kirjoita(self, paketti):
        """Kodin oma kerta-automaatio: samat tarkistukset kuin palvelimen kirjoittamalla, mutta kodin sääntö ei raukea."""
        return await self._kirjoita_klevran(self._automaatio_yaml(paketti))

    async def _kone_unohda(self, tunnus):
        o = (getattr(self.hass, "data", None) or {}).get("klevra_koneajastus")
        if o is not None:
            await o.unohda(str(tunnus or ""))

    # ── 🔌 Laturin älylataus kotona (HALLINTA 82, Niko 18.12.2026, klevra-home lataus-home-1217.md §12 erä E4c) ──
    #
    # 🔴 Palvelin lähettää jaksot vain, kun Home ohjaa (ei Varttivahtia samalle laitteelle). Lisäosa ajaa niitä enintään 6 h
    # (`voimassa_asti`) ja palauttaa laturin talteen otettuun tilaan. Vain number.* (A) ja SAMAN laitteen switch.*.

    def _lataus_olio(self):
        o = self.hass.data.get("klevra_lataus")
        if o is None:
            raise Hylatty("lataus_ei_kaytossa")
        return o

    async def _lataus_tee(self, teko):
        from .lataus_aikataulu import LatausVirhe

        try:
            return await teko(self._lataus_olio())
        except LatausVirhe as e:
            raise Hylatty(str(e)) from None

    async def _lataus_aikataulu(self, tiedot):
        return await self._lataus_tee(lambda o: o.aseta(tiedot))

    async def _lataus_aikataulu_poista(self, tiedot):
        return await self._lataus_tee(lambda o: o.poista((tiedot or {}).get("virta_entity") or (tiedot or {}).get("kytkin_entity")))

    async def _lataus_aikataulu_tila(self, _tiedot):
        return self._lataus_olio().kuvaus()

    # ── 📒 Latauskirja (HALLINTA 142, latauskirja.py ja latauskirja_ha.py): laturin mittarin varttikirja kotona ──

    def _latauskirja_olio(self):
        o = self.hass.data.get("klevra_latauskirja")
        if o is None:
            raise Hylatty("latauskirja_ei_kaytossa")
        return o

    async def _latauskirja_tee(self, teko):
        from .latauskirja_ha import KirjaVirhe

        try:
            return await teko(self._latauskirja_olio())
        except KirjaVirhe as e:
            raise Hylatty(str(e)) from None

    async def _latauskirja_aseta(self, tiedot):
        """Kirjan mittarit ja sopimuksen hinnan osat. Ei komentoja laitteille. Mittarin pitää olla jaettu Klevraan."""
        for m in (tiedot or {}).get("mittarit") or []:
            eid = str((m or {}).get("entiteetti") or "")
            if self.jaettu is not None and eid and not self.jaettu(eid):
                raise Hylatty("laite_ei_jaettu")
        return {"latauskirja": await self._latauskirja_tee(lambda o: o.aseta(tiedot))}

    async def _hinnat_aseta(self, tiedot):
        """💶 Pörssihinnat kodin yhteiseen hintavarastoon (hintavarasto.py): varttihinnat snt/kWh sis. alv. Koti ei hae hintoja itse."""
        from .hintavarasto import HintaVirhe

        o = self.hass.data.get("klevra_hinnat")
        if o is None:
            raise Hylatty("hinnat_ei_kaytossa")
        try:
            return {"hinnat": await o.aseta(tiedot)}
        except HintaVirhe as e:
            raise Hylatty(str(e)) from None

    async def _ennuste_aseta(self, tiedot):
        """🔮 Ominaisuus `hintavarasto`: hintaennuste enintään 7 vrk kodin hintavarastoon, erillään julkaistuista hinnoista. Vain alustavaan suunnitelmaan."""
        from .hintavarasto import HintaVirhe

        o = self.hass.data.get("klevra_hinnat")
        if o is None:
            raise Hylatty("hinnat_ei_kaytossa")
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        try:
            return {"ennuste": await o.aseta_ennuste(tiedot)}
        except HintaVirhe as e:
            raise Hylatty(str(e)) from None

    async def _hinnat_tila(self, _tiedot):
        o = self.hass.data.get("klevra_hinnat")
        if o is None:
            raise Hylatty("hinnat_ei_kaytossa")
        return {"hinnat": o.tila()}

    async def _latauskirja_kuu(self, tiedot):
        """Kuukauden vartit, aukot ja tila. `mittarit` rajaa vastauksen; `palauta` rakentaa puuttuvan kuukauden HA:n tuntitilastoista."""
        return {"latauskirja_kuu": await self._latauskirja_tee(lambda o: o.kuu(tiedot))}

    async def _latauskirja_tuonti(self, tiedot):
        """Releen omat tunnit ajalta ennen Home Assistantia (Shelly). Vain tunnit, joilta kirjassa ei ole mitään. Ei komentoja laitteille."""
        return {"latauskirja_tuonti": await self._latauskirja_tee(lambda o: o.tuonti(tiedot))}

    async def _latauskirja_korjaus(self, tiedot):
        """Ajoneuvo tai maksaja vartille. Lisätään korjauksena; alkuperäinen rivi säilyy."""
        return {"latauskirja_korjaus": await self._latauskirja_tee(lambda o: o.korjaus(tiedot))}

    # ── 🧊 Suojatut laitteet (HALLINTA 127, suojatut.py) ──

    def _suojatut_olio(self):
        o = self.hass.data.get("klevra_suojatut")
        if o is None:
            raise Hylatty("suojatut_ei_kaytossa")
        return o

    def _tarkista_suojatut(self, rivi):
        """Automaation rivi ennen kirjoitusta: hylätään, jos se voisi katkaista suojatun laitteen virran."""
        from . import suojatut

        o = suojatut.olio(self.hass)
        if o is not None and o.laitteet and (rivi or {}).get("use_blueprint"):
            raise Hylatty(suojatut.SYY)      # valmiin pohjan sisältöä ei näe rivistä
        askeleet = (rivi or {}).get("actions") or (rivi or {}).get("action") or []
        if o is not None and o.laitteet and any(o.estetty(e, p) for p, e in suojatut.askelten_kohteet(askeleet, o._tarkenna)):
            raise Hylatty(suojatut.SYY)

    def _suojatut_valot(self, palvelu):
        from . import suojatut

        o = suojatut.olio(self.hass)
        return sorted(e for e in o._lajin_suojatut("light", palvelu)) if o is not None and o.laitteet else []

    async def _suojatut_aseta(self, tiedot):
        try:
            return await self._suojatut_olio().aseta(tiedot.get("laitteet"))
        except ValueError as e:
            raise Hylatty(str(e)) from None

    async def _suojatut_tila(self, _tiedot):
        o = self._suojatut_olio()
        return {"suojattuja": len(o.laitteet), "tunniste": o.tunniste(), "viittaukset": o.viittaukset()}

    # ── 🎬 Skenejen ajastus paikallisesti (HALLINTA 118, klevra-home tilanne-ajastus-ha-1221.md) ──
    #
    # 🔴 Kiinteät rajat skeneajastus.py:ssä: ei lukon avausta, hälyttimen purkua, oven avausta eikä lämpöpiirejä, vaikka palvelin pyytäisi.

    def _skene_olio(self):
        o = self.hass.data.get("klevra_skene_ajastus")
        if o is None:
            raise Hylatty("skene_ajastus_ei_kaytossa")
        return o

    async def _skene_tee(self, teko):
        from .skeneajastus import SkeneVirhe

        try:
            return await teko(self._skene_olio())
        except SkeneVirhe as e:
            raise Hylatty(str(e)) from None

    async def _skene_ajastus_aseta(self, tiedot):
        self._musiikit_jaettu(tiedot)
        return await self._skene_tee(lambda o: o.aseta(tiedot))

    def _musiikit_jaettu(self, tiedot):
        for t in tiedot.get("tilanteet") if isinstance(tiedot.get("tilanteet"), list) else []:
            self._musiikki_jaettu(t)

    async def _skene_ajastus_poista(self, tiedot):
        return await self._skene_tee(lambda o: o.poista(tiedot))

    async def _skene_ajastus_tila(self, _tiedot):
        return self._skene_olio().kuvaus()

    # ── 🎬 Ajastettu tilanne automaationa (HALLINTA 125, tilanneautomaatio_ha.py) ──

    async def _tilanne_ajastus_kirjoita(self, tiedot):
        self._musiikki_jaettu(tiedot)
        async with _automaatiolukko(self):
            return await self._skene_tee(lambda o: o.automaatiot.kirjoita(self, tiedot))

    async def _tilanne_ajastus_poista(self, tiedot):
        async with _automaatiolukko(self):
            return await self._skene_tee(lambda o: o.automaatiot.poista(self, tiedot))

    async def _tilanne_ajastus_sisalto(self, tiedot):
        self._musiikit_jaettu(tiedot)
        return await self._skene_tee(lambda o: o.automaatiot.sisalto(tiedot))

    async def _tilanne_ajastukset(self, _tiedot):
        o = self._skene_olio()
        await o.automaatiot.paivita()
        return o.automaatiot.lista()

    # ── ❄️ Pakkas- ja kosteusvahti automaationa (HALLINTA 126, vahtiautomaatio_ha.py) ──

    async def _vahti_tee(self, teko):
        from .vahtiautomaatio import VahtiVirhe

        o = self.hass.data.get("klevra_vahdit")
        if o is None:
            raise Hylatty("vahdit_ei_kaytossa")
        try:
            async with _automaatiolukko(self):
                return await teko(o)
        except VahtiVirhe as e:
            raise Hylatty(str(e)) from None

    async def _vahti_kirjoita(self, tiedot):
        return await self._vahti_tee(lambda o: o.kirjoita(self, tiedot))

    async def _vahti_kytke(self, tiedot):
        return await self._vahti_tee(lambda o: o.kytke(tiedot))

    async def _vahti_poista(self, tiedot):
        return await self._vahti_tee(lambda o: o.poista(self, tiedot))

    async def _vahdit(self, _tiedot):
        async def lue(o):
            await o.paivita()
            return o.lista()

        return await self._vahti_tee(lue)

    # ── ⚡ Paikallinen kuormanhallinta (HALLINTA 86, Niko 19.12.2026, klevra-home kuorma-paikallinen-1219.md) ──
    #
    # 🔴 Palvelin lähettää asetukset vain kun Home ohjaa. Lisäosa säätää laturin virtaa mittarin tilatapahtumista (kuormanhallinta.py).

    def _kuorma_olio(self):
        o = self.hass.data.get("klevra_kuorma")
        if o is None:
            raise Hylatty("kuorma_ei_kaytossa")
        return o

    async def _kuorma_tee(self, teko):
        from .kuormanhallinta import KuormaVirhe

        try:
            return await teko(self._kuorma_olio())
        except KuormaVirhe as e:
            raise Hylatty(str(e)) from None

    async def _kuorma_hallinta(self, tiedot):
        return await self._kuorma_tee(lambda o: o.aseta(tiedot))

    async def _kuorma_hallinta_poista(self, tiedot):
        return await self._kuorma_tee(lambda o: o.poista((tiedot or {}).get("virta_entity")))

    async def _kuorma_hallinta_tila(self, _tiedot):
        return self._kuorma_olio().kuvaus()

    # ── 🚗📒 Ajokirja (HALLINTA 144, ajokirja.py ja ajokirja_ha.py): matkamittarin lukemat kotona ja niistä tehty ajopäiväkirja ──
    # 🔴 Ajohistoria on arkaluonteista. Asetus, käyttöönotto ja poisto vain, kun koko koti on Klevran hallinnassa (omistajan toiminnot palvelimella).
    # Mitään ei lähetetä itse: sovellus kysyy. Ei komentoja autolle.

    def _ajokirja_olio(self):
        o = self.hass.data.get("klevra_ajokirja")
        if o is None:
            raise Hylatty("ajokirja_ei_kaytossa")
        return o

    async def _ajokirja_tee(self, teko):
        from .ajokirja_ha import KirjaVirhe

        try:
            return await teko(self._ajokirja_olio())
        except KirjaVirhe as e:
            raise Hylatty(str(e)) from None

    async def _ajokirja_aseta(self, tiedot):
        """Autot, joiden matkamittari kirjataan. Anturien pitää olla jaettu Klevraan. Ei komentoja autolle."""
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        for a in (tiedot or {}).get("autot") or []:
            for kentta in ("mittari", "sijainti"):
                eid = str((a or {}).get(kentta) or "")
                if self.jaettu is not None and eid and not self.jaettu(eid):
                    raise Hylatty("laite_ei_jaettu")
        return {"ajokirja": await self._ajokirja_tee(lambda o: o.aseta(tiedot))}

    async def _ajokirja_tila(self, tiedot):
        """Keruun tila autoittain. Ei ajoja eikä paikkoja."""
        return {"ajokirja": await self._ajokirja_tee(lambda o: o.tila(tiedot))}

    async def _ajokirja_kayttoon(self, tiedot):
        """Ajopäiväkirjan käyttöönotto (myös takautuvasti) tai lopetus. Kirja on vapaaehtoinen."""
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        return {"ajokirja_kayttoon": await self._ajokirja_tee(lambda o: o.kayttoon(tiedot))}

    async def _ajokirja_kuu(self, tiedot):
        """Kuukauden ajot, aukot ja summat. Ilman käyttöönottoa vain {kaytossa: false}."""
        return {"ajokirja_kuu": await self._ajokirja_tee(lambda o: o.kuu(tiedot))}

    async def _ajokirja_merkitse(self, tiedot):
        """Käyttäjän merkintä ajolle: työajo tai oma ajo. Lisätään kirjaan; aiempi merkintä säilyy."""
        return {"ajokirja_kuu": await self._ajokirja_tee(lambda o: o.merkitse(tiedot))}

    async def _ajokirja_lukitse(self, tiedot):
        """Kuukauden lukitus tai avaus korjattavaksi."""
        return {"ajokirja_kuu": await self._ajokirja_tee(lambda o: o.lukitse(tiedot))}

    async def _ajokirja_paivarahat(self, tiedot):
        """💶 Päivärahaehdotukset kuukauden ajoista. Vain luku."""
        return {"ajokirja_paivarahat": await self._ajokirja_tee(lambda o: o.paivarahat(tiedot))}

    async def _ajokirja_paivaraha_vastaa(self, tiedot):
        """💶 Käyttäjän vastaus päivärahaehdotukseen tai varsinaisen työpaikan merkintä. Vain omistaja."""
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        return {"ajokirja_paivarahat": await self._ajokirja_tee(lambda o: o.paivaraha_vastaa(tiedot))}

    async def _ajokirja_paikat_kielto(self, tiedot):
        """Kodin jäsen kieltää paikkojen tallennuksen autolle tai purkaa oman kieltonsa. Ei omistajan rajausta: tämä on jäsenen oma oikeus."""
        return {"ajokirja_paikat_kielto": await self._ajokirja_tee(lambda o: o.paikat_kielto(tiedot))}

    async def _ajokirja_poista(self, tiedot):
        """«Poista kertyneet»: auton lukemat pois kotoa. Käytössä oleva kirja vain erikseen vahvistettuna."""
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        return {"ajokirja_poista": await self._ajokirja_tee(lambda o: o.poista(tiedot))}

    # ── Radiot ja signaali ───────────────────────────────────────────────────
    #
    # 📡 [Niko 19.11.2026 klo 06.06: «Mistä tiedän että tuo radio antenni toimii
    #  ja löytyy? … kohta joka erottelee nämä vahvistimet ja antennit niiden
    #  tilan ja sen alla laitteiden signaali».]
    #
    # Kolme kerrosta: ANTENNI (koordinaattori) → VAHVISTIN (reititin, verkkovirta)
    # → PÄÄTELAITE (paristo). Zigbeessä nämä ovat laitteen oikea tyyppi, ei
    # arvaus — mutta vain jos ZHA:n portti saadaan auki.
    #
    # 🔴 KAKSI LÄHDETTÄ, JA KUMPI KÄYTETTIIN KERROTAAN. ZHA:n sisäinen rajapinta
    # on vaihtunut HA-versioiden välillä (hass.data["zha"] → helpers.get_zha_gateway
    # → zha-kirjasto). Jos se ei aukea, palataan laiterekisteriin — ja silloin
    # tyyppi on PÄÄTTELY, ei mittaus. Kumpikin merkitään `laatu`-kenttään, koska
    # «vahvistin» väärällä laitteella lähettää Nikon siirtämään pistorasiaa
    # turhaan.
    #
    # 🔴 PUUTTUVA SIGNAALI EI OLE NOLLA. `lqi: None` = laite ei kerro. `lqi: 0`
    # = linkki on poikki. Nämä EIVÄT saa näyttää samalta; sama sääntö kuin
    # kodinkoneissa (src/services/kodinkoneet.js).

    @staticmethod
    def _luku(x, ala, yla):
        try:
            n = int(round(float(x)))
        except Exception:  # noqa: BLE001  ei luku = ei mittausta
            return None
        return n if ala <= n <= yla else None

    @staticmethod
    def _leima(x):
        """ZHA:n `last_seen` on epoch-sekunteja tai datetime. ISO ulos, tai None."""
        if x is None:
            return None
        try:
            if hasattr(x, "isoformat"):
                return x.isoformat()
            from datetime import datetime, timezone
            return datetime.fromtimestamp(float(x), tz=timezone.utc).isoformat()
        except Exception:  # noqa: BLE001  aika on tieto, ei edellytys
            return None

    def _zha_gateway(self):
        """ZHA:n portti, tai None. Kolme tunnettua tapaa, uusin ensin."""
        try:
            from homeassistant.components.zha.helpers import get_zha_gateway
            gw = get_zha_gateway(self.hass)
            if gw is not None:
                return gw
        except Exception:  # noqa: BLE001  vanha ZHA tai ei asennettu
            pass
        try:
            data = (getattr(self.hass, "data", None) or {}).get("zha") or {}
            gw = data.get("zha_gateway") if isinstance(data, dict) else None
            if gw is not None:
                return gw
        except Exception:  # noqa: BLE001
            pass
        return None

    @staticmethod
    def _zha_tyyppi(laite):
        """koordinaattori | vahvistin | paate | None. Kysytään monta tapaa."""
        for nimi, arvo in (("is_coordinator", "koordinaattori"),
                           ("is_router", "vahvistin"),
                           ("is_end_device", "paate")):
            try:
                if getattr(laite, nimi, None):
                    return arvo
            except Exception:  # noqa: BLE001
                pass
        try:
            t = str(_arvo(getattr(laite, "device_type", None)) or "").lower()
        except Exception:  # noqa: BLE001
            return None
        if "coordinator" in t:
            return "koordinaattori"
        if "router" in t:
            return "vahvistin"
        if "end" in t:
            return "paate"
        return None

    def _radiot_zha(self, dr, alueet):
        """ZHA:n portista. Palauttaa (solmut, kartta ieee→id) tai None."""
        gw = self._zha_gateway()
        if gw is None:
            return None
        try:
            laitteet = list((getattr(gw, "devices", None) or {}).values())
        except Exception:  # noqa: BLE001
            return None
        if not laitteet:
            return None
        solmut, idlla = [], {}
        for z in laitteet:
            ieee = str(_arvo(getattr(z, "ieee", None)) or "")
            if not ieee:
                continue
            laite = None
            try:
                laite = laiterekisteri.laite_tunnisteella(dr, "zha", ieee)
            except Exception:  # noqa: BLE001  rekisteri on lisätieto, ei edellytys
                laite = None
            tyyppi = self._zha_tyyppi(z)
            s = {
                "ieee": ieee,
                "id": laite.id if laite is not None else None,
                "nimi": str((laite.name_by_user if laite is not None else None)
                            or (getattr(z, "name", None) or "")
                            or ieee)[:80],
                "huone": alueet.get(laite.area_id) if laite is not None else None,
                "valmistaja": str(getattr(z, "manufacturer", None) or "")[:60] or None,
                "malli": str(getattr(z, "model", None) or "")[:60] or None,
                "tyyppi": tyyppi or "tuntematon",
                "tyyppi_laatu": "mitattu" if tyyppi else "ei_tietoa",
                "lqi": self._luku(getattr(z, "lqi", None), 0, 255),
                "rssi": self._luku(getattr(z, "rssi", None), -128, 20),
                "saatavilla": bool(getattr(z, "available", False)) if hasattr(z, "available") else None,
                "viimeksi": self._leima(getattr(z, "last_seen", None)),
                "isanta": None,
                "lapsia": 0,
                "paristo": None,
            }
            solmut.append(s)
            idlla[ieee] = s
        # Naapurit: lapsi-suhde kertoo MINKÄ vahvistimen kautta laite tulee.
        for z in laitteet:
            emo = str(_arvo(getattr(z, "ieee", None)) or "")
            try:
                naapurit = list(getattr(z, "neighbors", None) or ())
            except Exception:  # noqa: BLE001  naapurit puuttuvat osassa versioita
                naapurit = []
            for n in naapurit:
                try:
                    suhde = str(_arvo(getattr(n, "relationship", None)) or "").lower()
                    lapsi = str(_arvo(getattr(n, "ieee", None)) or "")
                except Exception:  # noqa: BLE001
                    continue
                if "child" not in suhde or lapsi not in idlla or lapsi == emo:
                    continue
                idlla[lapsi]["isanta"] = emo
        for s in solmut:
            if s["isanta"] and s["isanta"] in idlla:
                idlla[s["isanta"]]["lapsia"] += 1
        return solmut

    def _radiot_rekisteri(self, dr, er, alueet):
        """Varatie: laiterekisteri + LQI/RSSI-entiteetit. Tyyppi on PÄÄTTELY."""
        zha_entryt = {e.entry_id for e in self.hass.config_entries.async_entries("zha")}
        if not zha_entryt:
            return []
        tilat = {}
        paristot = set()
        for ent in er.entities.values():
            if not ent.device_id:
                continue
            nimi = str(ent.entity_id or "")
            if nimi.endswith("_lqi") or nimi.endswith("_rssi"):
                tila = self.hass.states.get(nimi)
                if tila is not None:
                    tilat.setdefault(ent.device_id, {})["rssi" if nimi.endswith("_rssi") else "lqi"] = tila.state
            elif nimi.endswith("_battery") or nimi.endswith("_battery_level"):
                paristot.add(ent.device_id)
        solmut = []
        for d in laiterekisteri.kaikki_laitteet(self.hass, dr):
            if not (laiterekisteri.laitteen_entryt(d) & zha_entryt):
                continue
            mitat = tilat.get(d.id) or {}
            paristo = d.id in paristot
            solmut.append({
                "ieee": None,
                "id": d.id,
                "nimi": str(d.name_by_user or d.name or "")[:80],
                "huone": alueet.get(d.area_id),
                "valmistaja": str(laitekentta(d, "manufacturer") or "")[:60] or None,
                "malli": str(laitekentta(d, "model") or "")[:60] or None,
                # 🔴 PÄÄTTELY, EI MITTAUS. Verkkovirtalaite EI ole takuulla
                # reititin, ja siksi tyyppi jää «tuntematon» eikä «vahvistin».
                "tyyppi": "paate" if paristo else "tuntematon",
                "tyyppi_laatu": "paattely" if paristo else "ei_tietoa",
                "lqi": self._luku(mitat.get("lqi"), 0, 255),
                "rssi": self._luku(mitat.get("rssi"), -128, 20),
                "saatavilla": None,
                "viimeksi": None,
                # Rekisterin via_device osoittaa koordinaattoriin.
                "isanta": emo_id(d) or None,
                "lapsia": 0,
                "paristo": paristo,
            })
        # Koordinaattori: ZHA-laite johon muut osoittavat via_device'lla.
        osoitetut = {s["isanta"] for s in solmut if s["isanta"]}
        for s in solmut:
            if s["id"] in osoitetut:
                s["tyyppi"] = "koordinaattori"
                s["tyyppi_laatu"] = "paattely"
                s["isanta"] = None
                s["lapsia"] = sum(1 for x in solmut if x["isanta"] == s["id"])
        return solmut

    def _muut_radiot(self):
        """Thread-, Matter- ja SMLIGHT-merkinnät: oma radio ilman Zigbee-solmuja."""
        ulos = []
        for e in self.hass.config_entries.async_entries():
            if e.domain not in ("thread", "otbr", "matter", "smlight"):
                continue
            ulos.append({
                "domain": e.domain,
                "otsikko": str(e.title or "")[:80],
                "tila": str(_arvo(e.state)),
                "poissa_kaytosta": bool(getattr(e, "disabled_by", None)),
            })
        return ulos

    async def _radiot(self, _tiedot):
        from homeassistant.helpers import area_registry, device_registry, entity_registry

        dr = device_registry.async_get(self.hass)
        er = entity_registry.async_get(self.hass)
        ar = area_registry.async_get(self.hass)
        alueet = {a.id: a.name for a in ar.async_list_areas()}

        zigbee = bool(self.hass.config_entries.async_entries("zha"))
        solmut, lahde, syy = [], None, None
        if zigbee:
            try:
                solmut = self._radiot_zha(dr, alueet)
            except Exception as e:  # noqa: BLE001  portti on lisäetu, ei edellytys
                _LOGGER.debug("Klevra-radiot: ZHA-portti ei auennut: %s", e)
                solmut = None
            if solmut:
                lahde = "zha"
            else:
                solmut = self._radiot_rekisteri(dr, er, alueet)
                lahde = "rekisteri"
                syy = "zha_portti_ei_auennut"
        else:
            syy = "zigbee_ei_kaytossa"

        solmut = solmut or []
        if len(solmut) > HALLINTA_LAITE_KATTO:
            solmut = solmut[:HALLINTA_LAITE_KATTO]
        solmut.sort(key=lambda s: ({"koordinaattori": 0, "vahvistin": 1, "paate": 2}.get(s["tyyppi"], 3),
                                   (s["huone"] or "~"), s["nimi"].lower()))
        return {
            "lahde": lahde,
            "syy": syy,
            "zigbee": zigbee,
            "solmut": solmut,
            "muut": self._muut_radiot(),
        }

    # ── Automaatiot Home Assistantiin ────────────────────────────────────────
    #
    # 🏠 [Niko 19.11.2026 klo 07.31: «ohjauksissa käytetään Home Assistant …
    #  te vain hallitsette, jolloin Home Assistant toimii lähiverkossa
    #  automaattisesti eikä ole riippuvainen internetyhteydestä».]
    #
    # 🔴 TÄMÄ ON SE KOHTA JOSSA KLEVRA LAKKAA OLEMASTA PAKOLLINEN VÄLIKÄSI.
    # Klevran oma ajastin pyörii Renderissä (`src/routes/auto/alykoti.js`:
    # minuuttiajastin). Nettikatkossa se ei laukea — se on sama riippuvuus
    # kuin Shelly Cloud, vain eri pilvi. Tänne kirjoitettu automaatio ajetaan
    # Raspberryllä ja laukeaa vaikka operaattori olisi alhaalla.
    #
    # 🔴 KLEVRA KOSKEE VAIN OMIIN RIVEIHINSÄ. Jokainen kirjoitettu automaatio
    # saa tunnuksen `klevra_<tunnus>`. Luku–muokkaus–kirjoitus säilyttää
    # KAIKKI muut rivit sellaisenaan: käyttäjän omat automaatiot ovat hänen,
    # ja niiden hiljainen ylikirjoitus olisi pahin mahdollinen vika tässä
    # tiedostossa — se ei näy mistään ennen kuin jokin lakkaa toimimasta.

    AUTOMAATIO_ETULIITE = "klevra_"
    AUTOMAATIO_KATTO = 100
    VIIKONPAIVAT = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

    # ══ LAUKAISIMET, EHDOT JA ASKELEET [1.11.0] ═══════════════════════════
    # 🔴 YKSI SÄÄNTÖ KAIKILLE KOLMELLE: entiteetti tarkistetaan, luku
    # tarkistetaan rajoineen, ja tuntematon laji HYLÄTÄÄN. Hiljaa ohitettu
    # laukaisin on automaatio joka ei laukea koskaan — ja Klevrassa rivi
    # näyttäisi toimivalta. Sama ansa kuin `paivat`-kentässä: se oli hiljaa
    # ohitettu vanhassa lisäosassa, ja sunnuntain ajastus laukesi maanantaina.

    @staticmethod
    def _entiteetti(x):
        """Entiteettitunnus tai Hylatty. `domain.nimi`, sallitut merkit vain."""
        e = str(x or "").strip()
        if not re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", e):
            raise Hylatty("entiteetti_ei_kelpaa")
        return e

    @staticmethod
    def _desimaali(x, nimi="raja"):
        """Laukaisimen raja saa olla desimaali (kosteus 62,5 %). None = ei rajaa.

        🔴 `_luku` PYÖRISTÄÄ KOKONAISLUVUKSI, eikä sitä käytetä täällä.
        Lämpötilaraja -0,5 pyöristyisi nollaan, ja pakkasvahti laukeaisi
        väärässä pisteessä. Mitattu lukemalla `_luku`:n toteutus, ei oletettu.
        """
        if x is None:
            return None
        try:
            n = float(x)
        except Exception:  # noqa: BLE001
            raise Hylatty("%s_ei_luku" % nimi)
        if n != n or n in (float("inf"), float("-inf")):
            raise Hylatty("%s_ei_luku" % nimi)
        if not -100000 <= n <= 100000:
            raise Hylatty("%s_ei_jarkeva" % nimi)
        # Kokonaisluku kirjoitetaan kokonaislukuna: YAML:ssa 21 on siistimpi
        # kuin 21.0, ja ihminen lukee tiedostoa.
        return int(n) if float(n).is_integer() else n

    def _kesto(self, x):
        """Laukaisimen `for`-kesto sekunteina → HH:MM:SS, tai None."""
        s = self._luku(x, 0, ODOTA_MAX_S)
        if x is not None and s is None:
            raise Hylatty("kesto_ei_kelpaa")
        if not s:
            return None
        return "%02d:%02d:%02d" % (s // 3600, (s % 3600) // 60, s % 60)

    def _viikonpaivat(self, paivat):
        """Klevran päivänumerot (0 = sunnuntai, JS getDay) → HA:n lyhenteet."""
        if not isinstance(paivat, list) or not paivat:
            raise Hylatty("paivat_ei_kelpaa")
        try:
            numerot = sorted({int(x) for x in paivat})
        except Exception:  # noqa: BLE001
            raise Hylatty("paivat_ei_kelpaa")
        if any(n < 0 or n > 6 for n in numerot):
            raise Hylatty("paivat_ei_kelpaa")
        # 🔴 0 = SUNNUNTAI KLEVRASSA, HA:ssa viikko alkaa maanantaista.
        return [self.VIIKONPAIVAT[(n + 6) % 7] for n in numerot]

    @staticmethod
    def _kello(x, nimi="kello"):
        k = str(x or "")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", k):
            raise Hylatty("%s_ei_kelpaa" % nimi)
        return k + ":00"

    def _aurinko_siirto(self, tiedot):
        """Auringon siirto minuutteina → ±HH:MM:SS. Etumerkki aina mukaan."""
        siirto = self._luku(tiedot.get("siirto_min"), -720, 720) or 0
        # 🔴 ETUMERKKI KIRJOITETAAN AINA. HA lukee etumerkittömän arvon
        # positiivisena, joten «01:30:00» toimisi — mutta ihminen joka avaa
        # automations.yaml:n ei näe siitä kumpaan suuntaan siirto menee.
        merkki = "-" if siirto < 0 else "+"
        a = abs(int(siirto))
        return "%s%02d:%02d:00" % (merkki, a // 60, a % 60)

    def _laukaisin_yksi(self, l):
        """Yksi laukaisin → HA:n trigger-sanakirja. Hylkää tuntemattoman."""
        if not isinstance(l, dict):
            raise Hylatty("laukaisin_ei_kelpaa")
        laji = str(l.get("laji") or "")
        if laji not in LAUKAISIN_LAJIT:
            raise Hylatty("laukaisinta_ei_tueta")

        if laji == "kello":
            return {"platform": "time", "at": self._kello(l.get("kello"))}

        if laji == "aurinko":
            suunta = str(l.get("aurinko") or "")
            if suunta not in ("nousu", "lasku"):
                raise Hylatty("aurinko_ei_kelpaa")
            return {"platform": "sun",
                    "event": "sunrise" if suunta == "nousu" else "sunset",
                    "offset": self._aurinko_siirto(l)}

        if laji == "tila":
            ulos = {"platform": "state", "entity_id": self._entiteetti(l.get("id"))}
            # 🔴 `mihin` JA `mista` OVAT VALINNAISIA, MUTTA TYHJÄ MERKKIJONO EI
            # OLE SAMA KUIN PUUTTUVA. HA tulkitsee `to: ""` tilaksi, jota ei
            # ole olemassa, eikä automaatio laukeaisi koskaan.
            for avain, ha in (("mihin", "to"), ("mista", "from")):
                v = l.get(avain)
                if v is None:
                    continue
                v = str(v).strip()
                if not v:
                    raise Hylatty("%s_tyhja" % avain)
                if not re.fullmatch(r"[A-Za-z0-9_.\- ]{1,60}", v):
                    raise Hylatty("%s_ei_kelpaa" % avain)
                ulos[ha] = v
            if "to" not in ulos and "from" not in ulos:
                # Ilman kumpaakaan tämä laukeaisi jokaisesta attribuutin
                # muutoksesta — kosteusanturilla kymmeniä kertoja tunnissa.
                raise Hylatty("tilalaukaisin_ilman_rajausta")
            kesto = self._kesto(l.get("kesto_s"))
            if kesto:
                ulos["for"] = kesto
            return ulos

        if laji == "painallus":
            # 🔘 1.20.0: event-entiteetin tila on viimeisen painalluksen aikaleima, joten jokainen painallus on uusi
            # tila. Tyyppi (`event_type`, esim. «double_press») tarkistetaan ehtona: `_ehto` siirretään condition-
            # lohkoon (`_automaatio_kirjoita`), ja se sallitaan vain yksinään olevalle laukaisimelle.
            e = self._entiteetti(l.get("id"))
            if not e.startswith("event."):
                raise Hylatty("painallus_vain_eventille")
            ulos = {"platform": "state", "entity_id": e, "not_from": ["unavailable", "unknown"],
                    "not_to": ["unavailable", "unknown"]}
            tyyppi = l.get("tyyppi")
            if tyyppi is not None:
                tyyppi = str(tyyppi).strip()
                if not re.fullmatch(r"[A-Za-z0-9_.\- ]{1,60}", tyyppi):
                    raise Hylatty("painallus_ei_kelpaa")
                ulos["_ehto"] = {"condition": "state", "entity_id": e, "attribute": "event_type", "state": tyyppi}
            return ulos

        if laji == "lukuarvo":
            yli = self._desimaali(l.get("yli"), "yli")
            alle = self._desimaali(l.get("alle"), "alle")
            if yli is None and alle is None:
                raise Hylatty("lukuarvo_ilman_rajaa")
            ulos = {"platform": "numeric_state",
                    "entity_id": self._entiteetti(l.get("id"))}
            attribuutti = l.get("attribuutti")
            if attribuutti is not None:
                a = str(attribuutti).strip()
                if not re.fullmatch(r"[a-z0-9_]{1,40}", a):
                    raise Hylatty("attribuutti_ei_kelpaa")
                ulos["attribute"] = a
            if yli is not None:
                ulos["above"] = yli
            if alle is not None:
                ulos["below"] = alle
            kesto = self._kesto(l.get("kesto_s"))
            if kesto:
                ulos["for"] = kesto
            return ulos

        # aikakuvio
        minuutit = self._luku(l.get("minuutit"), 1, 60)
        if minuutit is None:
            raise Hylatty("aikakuvio_ei_kelpaa")
        return {"platform": "time_pattern", "minutes": "/%d" % minuutit}

    def _ennuste_askeleet(self, e):
        """Sääennusteen ehto → HA-askeleet. 🔴 TÄMÄN TEMPLAATIN KIRJOITTAA TÄMÄ
        FUNKTIO, EI PALVELIN.

        Palvelimelta tulee vain: sääentiteetti, mittarin AVAIN tältä listalta
        (`SAA_MITTARIT`), tuntimäärä ja luvut. Lauseke kootaan tässä. Jos
        palvelin saisi lähettää templaatin, se ajettaisiin kodissa HA:n
        oikeuksilla ja koko `SALLITUT`-lista olisi kierrettävissä yhdellä
        merkkijonolla.

        Palauttaa listan: ennusteen haku + template-ehto.
        """
        entiteetti = self._entiteetti(e.get("id"))
        if not entiteetti.startswith("weather."):
            raise Hylatty("ennuste_vaatii_saaentiteetin")
        avain = str(e.get("mittari") or "")
        if avain not in SAA_MITTARIT:
            raise Hylatty("mittaria_ei_tueta")
        kentta = SAA_MITTARIT[avain][0]
        tunnit = self._luku(e.get("tunteja"), 1, ENNUSTE_TUNNIT_MAX)
        if tunnit is None:
            raise Hylatty("tunteja_ei_kelpaa")
        alle = self._desimaali(e.get("alle"), "alle")
        yli = self._desimaali(e.get("yli"), "yli")
        if alle is None and yli is None:
            raise Hylatty("ennuste_ilman_rajaa")

        # 🔴 KOOSTETTA EI RAKENNETA MERKKIJONOYHDISTELYLLÄ KÄYTTÄJÄN DATASTA.
        # Jokainen paikka alla on tarkistettu: entiteetti vastaa tiukkaa
        # kaavaa, `kentta` tulee SAA_MITTARIT-listalta, luvut ovat lukuja ja
        # tunnit kokonaisluku väliltä 1..48.
        #
        # 🔴 `min`/`max` TYHJÄSTÄ LISTASTA KAATUU JINJASSA. Jos ennuste on
        # tyhjä (integraatio alhaalla, entiteetti juuri lisätty), `| min`
        # heittäisi, automaatio kirjaisi virheen ja käyttäjä näkisi vain
        # «automaatio ei toimi». Siksi lista otetaan muuttujaan ja tyhjä
        # tarkistetaan erikseen: tyhjä ennuste = ehto EI täyty.
        # 🔴 EI `%`-MUOTOILUA TÄSSÄ. Lauseke kootaan `replace`:lla, joten
        # aaltosulkeet ja prosentit kirjoitetaan sellaisenaan. Ensimmäinen
        # versio käytti `%%`- ja `{{{{`-pakoja ikään kuin tässä olisi
        # `%`-muotoilu — ja tuotti Jinjaa, jossa oli `{%%` ja `{{{{`.
        # Se EI ole kelvollinen templaatti: automaatio olisi kirjoittunut
        # kotiin ja kaatunut vasta ajossa, pakkasyönä. Mitattu ajamalla
        # `_automaatio_yaml` oikealla PyYAML:lla, ei lukemalla koodia.
        pohja = (
            "{% set e = ennuste.get('{ent}', {}).get('forecast', [])[:{h}] %}"
            "{% set v = e | map(attribute='{k}') | reject('none') | list %}"
            "{{ v | length > 0 and {vertailu} }}"
        )
        vertailut = []
        if alle is not None:
            vertailut.append("(v | min) < %s" % alle)
        if yli is not None:
            vertailut.append("(v | max) > %s" % yli)
        lauseke = pohja.replace("{ent}", entiteetti).replace("{h}", str(tunnit)) \
            .replace("{k}", kentta).replace("{vertailu}", " and ".join(vertailut))

        return [
            {"action": "weather.get_forecasts",
             "target": {"entity_id": entiteetti},
             "data": {"type": "hourly"},
             "response_variable": "ennuste"},
            {"condition": "template", "value_template": lauseke},
        ]

    def _ehto_yksi(self, e, valot=""):
        """Yksi ehto → HA:n condition-sanakirja, TAI lista askeleita (ennuste).

        🔴 ENNUSTE ON ASKEL, EI EHTO. `weather.get_forecasts` on palvelukutsu,
        jonka vastausta luetaan — HA:n `conditions:`-lohkossa ei voi kutsua
        palvelua. Siksi ennuste menee toimintojen ALKUUN ehtoaskeleena, ja
        `_automaatio_yaml` erottelee ne. Jos tämä olisi laitettu `conditions:`
        -lohkoon, automaatio ei olisi latautunut lainkaan.
        """
        if not isinstance(e, dict):
            raise Hylatty("ehto_ei_kelpaa")
        laji = str(e.get("laji") or "")
        if laji not in EHTO_LAJIT:
            raise Hylatty("ehtoa_ei_tueta")

        if laji == "aika":
            ulos = {"condition": "time"}
            if e.get("jalkeen") is not None:
                ulos["after"] = self._kello(e.get("jalkeen"), "jalkeen")
            if e.get("ennen") is not None:
                ulos["before"] = self._kello(e.get("ennen"), "ennen")
            if e.get("paivat") is not None:
                ulos["weekday"] = self._viikonpaivat(e.get("paivat"))
            if len(ulos) == 1:
                raise Hylatty("aikaehto_tyhja")
            return ulos

        if laji == "aurinko":
            ulos = {"condition": "sun"}
            for avain, ha in (("jalkeen", "after"), ("ennen", "before")):
                v = e.get(avain)
                if v is None:
                    continue
                if str(v) not in ("nousu", "lasku"):
                    raise Hylatty("aurinkoehto_ei_kelpaa")
                ulos[ha] = "sunrise" if str(v) == "nousu" else "sunset"
            if len(ulos) == 1:
                raise Hylatty("aurinkoehto_tyhja")
            siirto = e.get("siirto_min")
            if siirto is not None:
                # HA:n sun-ehdossa siirto koskee sitä reunaa joka on asetettu;
                # jos molemmat ovat, siirtoa ei voi kohdistaa yksikäsitteisesti.
                if "after" in ulos and "before" in ulos:
                    raise Hylatty("siirto_kahdelle_reunalle")
                ulos["after_offset" if "after" in ulos else "before_offset"] = \
                    self._aurinko_siirto(e)
            return ulos

        if laji == "tila":
            tila = str(e.get("on") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_.\- ]{1,60}", tila):
                raise Hylatty("tilaehto_ei_kelpaa")
            ulos = {"condition": "state",
                    "entity_id": self._entiteetti(e.get("id")), "state": tila}
            # 👤 `for`: tila on kestänyt näin kauan. Usean tunnistimen läsnäolossa juuri hiljentynyt tunnistin estää sammutuksen.
            kesto = self._kesto(e.get("kesto_s"))
            if kesto:
                ulos["for"] = kesto
            return ulos

        if laji == "lukuarvo":
            yli = self._desimaali(e.get("yli"), "yli")
            alle = self._desimaali(e.get("alle"), "alle")
            if yli is None and alle is None:
                raise Hylatty("lukuarvo_ilman_rajaa")
            ulos = {"condition": "numeric_state",
                    "entity_id": self._entiteetti(e.get("id"))}
            if yli is not None:
                ulos["above"] = yli
            if alle is not None:
                ulos["below"] = alle
            return ulos

        if laji == "pimea_lux":
            return self._pimea_lux(e, valot)

        if laji == "paikka":
            # 📍 Paikan tila lisäosan omasta anturista: HA:n state-ehto, joten toimii ilman palvelinta.
            # Alustamaton tila (anturi unknown) ei täsmää kumpaankaan → automaatio ei aja (fail-closed).
            tila = str(e.get("tila") or "")
            if tila not in PAIKKA_EHTO_TILAT:
                raise Hylatty("paikkaehto_ei_kelpaa")
            return {"condition": "state", "entity_id": PAIKKA_ENTITEETTI,
                    "state": "on" if tila == "suljettu" else "off"}

        return self._ennuste_askeleet(e)

    def _sytytettavat_valot(self, toiminnot):
        """Automaation sytyttämät laitteet mallin lausekkeena (tilaoliot), tai "" kun niitä ei ole. Tunnukset tarkistetaan: ei vapaata tekstiä malliin."""
        omat, alueet = [], []
        for t in toiminnot if isinstance(toiminnot, list) else []:
            if not isinstance(t, dict):
                continue
            eid = str(t.get("entity_id") or "")
            if str(t.get("palvelu") or "").endswith(".turn_on") and re.fullmatch(r"(light|switch)\.[a-z0-9][a-z0-9_]*", eid):
                omat.append("states." + eid)
            elif t.get("laji") == "huoneen_valot" and t.get("arvo") is not False:
                try:
                    kohde = self._huoneen_valot_askel({**t, "ohita": []}).get("target") or {}
                except Hylatty:
                    continue                                       # sama virhe hylkää koko tallennuksen toimintojen kohdalla
                if re.fullmatch(r"[a-z0-9_]+", str(kohde.get("area_id") or "")):
                    alueet.append("(expand(area_entities('%s')) | selectattr('domain', 'eq', 'light') | list)" % kohde["area_id"])
                elif re.fullmatch(r"[a-z0-9_]+", str(kohde.get("floor_id") or "")):
                    alueet.append("(expand(floor_areas('%s') | map('area_entities') | sum(start=[])) | selectattr('domain', 'eq', 'light') | list)" % kohde["floor_id"])
        return " + ".join((["[" + ", ".join(sorted(set(omat))) + "]"] if omat else []) + alueet)

    def _pimea_lux(self, e, valot=""):
        """«Pimeä» → yksi HA-ehto. Tapa `lux`: tuore lukema alle kynnyksen; puuttuva, ei-luku tai vanha lukema → aurinko.
        Tapa `kumpi`: tuore lukema alle kynnyksen TAI aurinko laskenut. Tapa `aurinko`: vain laskusta nousuun.

        🔴 TEMPLAATIN KIRJOITTAA TÄMÄ FUNKTIO. Palvelimelta tulee vain tapa, anturin tunnus (sensor.*) ja luvut; tunnus ja luvut
        tarkistetaan ennen kuin ne päätyvät malliin (ei vapaata tekstiä malliin).
        🔴 Siirto (siirto_min) koskee vain LASKUN reunaa (`after: sunset` + after_offset), ei nousun reunaa.
        🔴 Vanhentunut lukema EI sytytä arvauksella: Shelly BLU raportoi vain muutoksessa, joten raja on tunteja (oletus 6 h);
        `unavailable` ja `unknown` eivät ole lukuja, joten ne ovat aina «vanhoja».
        🔴 VALON PALAESSA MITATTU LUKEMA EI KERRO, ONKO HUONEESSA PIMEÄÄ (Home 1 23.12.2026, vaatehuone): paristoanturi ei raportoi
        sammutuksen jälkeen, joten kirkas lukema jäisi estämään valon tunneiksi. Lukema, joka on vanhempi kuin automaation oman valon
        sammuminen, on siksi «vanha». 🔴 Raja kuuluu mukaan (`<=`, yhden desimaalin tarkkuus kuten sovelluksessa): kynnys, joka on
        asetettu tasan nykyiseen lukemaan, ei muuten täyttyisi koskaan tasaisessa huoneessa.
        """
        tapa = str(e.get("tapa") or "lux")
        if tapa not in PIMEA_LUX_TAVAT:
            raise Hylatty("pimea_lux_tapa_ei_kelpaa")
        aurinko = {"condition": "sun", "after": "sunset", "before": "sunrise"}
        if e.get("siirto_min") is not None:
            siirto = self._luku(e.get("siirto_min"), -PIMEA_LUX_SIIRTO_MAX_MIN, PIMEA_LUX_SIIRTO_MAX_MIN)
            if siirto is None:
                raise Hylatty("siirto_ei_kelpaa")
            if siirto:
                aurinko["after_offset"] = self._aurinko_siirto({"siirto_min": siirto})
        if tapa == "aurinko":
            return aurinko

        eid = self._entiteetti(e.get("id"))
        # 🔴 Nimi alkaa kirjaimella tai numerolla: `_`-alku (esim. __class__) ei pääse malliin.
        if not re.fullmatch(r"sensor\.[a-z0-9][a-z0-9_]*", eid):
            raise Hylatty("pimea_lux_vaatii_sensorin")
        alle = self._desimaali(e.get("alle"), "alle")
        if alle is None or not 1 <= alle <= 100000:
            raise Hylatty("alle_ei_kelpaa")
        h = self._luku(e.get("vanha_h") if e.get("vanha_h") is not None else PIMEA_LUX_VANHA_OLETUS_H, 1, PIMEA_LUX_VANHA_MAX_H)
        if h is None:
            raise Hylatty("vanha_h_ei_kelpaa")
        # Jokainen paikka on tarkistettu: eid vastaa kaavaa [a-z_]+\.[a-z0-9_]+ ja alkaa sensor., alle on luku, h kokonaisluku.
        lukema = "{% set s = states." + eid + " %}"
        ikaa = "(now() - (s.last_reported or s.last_updated)).total_seconds()"
        tuore = lukema + "{{ s is not none and s.state | is_number and " + ikaa + " <= " + str(h * 3600) + \
            " and s.state | float | round(1) <= " + str(alle) + " }}"
        vanha = "s is none or not (s.state | is_number) or " + ikaa + " > " + str(h * 3600)
        if valot:
            vanha += " or (" + valot + ") | select | selectattr('state', 'eq', 'off') | selectattr('last_changed', 'ge', " \
                "(s.last_reported or s.last_updated) - timedelta(seconds=5)) | list | count > 0"
        vanha = lukema + "{{ " + vanha + " }}"
        kynnys = {"condition": "template", "value_template": tuore}
        if tapa == "kumpi":
            return {"condition": "or", "alias": "Pimeä: valoisuus alle %s lx tai aurinko laskenut" % alle,
                    "conditions": [kynnys, aurinko]}
        return {"condition": "or", "alias": "Pimeä: valoisuus alle %s lx (muuten aurinko)" % alle,
                "conditions": [kynnys, {"condition": "and", "conditions": [
                    {"condition": "template", "value_template": vanha}, aurinko]}]}

    def _askel(self, t):
        """Yksi toiminto → HA:n action-askel. Palvelukutsu tai odotus."""
        if not isinstance(t, dict):
            raise Hylatty("toiminto_ei_kelpaa")
        if str(t.get("laji") or "") == "odota":
            s = self._luku(t.get("sekuntia"), 1, ODOTA_MAX_S)
            if s is None:
                raise Hylatty("odotus_ei_kelpaa")
            return {"delay": {"hours": s // 3600, "minutes": (s % 3600) // 60,
                              "seconds": s % 60}}
        if str(t.get("laji") or "") == "odota_tila":
            # ⏳ HALLINTA 101 (Home 1, Niko jäi suihkussa pimeään): odota, kunnes liiketunnistin on `off`, enintään `enintaan_s` s,
            # ja jatka silti (`continue_on_timeout`). Sammutusviive alkaa siis vasta kun liike on loppunut, ei ensimmäisestä on-reunasta.
            # 🔴 Malli kootaan täällä: tunnus tarkistetaan (binary_sensor.*, ei alaviivalla alkavaa nimeä) ja tila on kiinteä `off`.
            if str(t.get("on") or "off") != "off":
                raise Hylatty("odota_tila_ei_kelpaa")
            eid = self._entiteetti(t.get("laite_id") or t.get("id") or t.get("entity_id"))
            if not re.fullmatch(r"binary_sensor\.[a-z0-9][a-z0-9_]*", eid):
                raise Hylatty("odota_tila_vaatii_anturin")
            s = self._luku(t.get("enintaan_s"), 1, ODOTA_TILA_MAX_S)
            if s is None:
                raise Hylatty("odotus_ei_kelpaa")
            return {"wait_template": "{{ is_state('%s', 'off') }}" % eid,
                    "timeout": {"hours": s // 3600, "minutes": (s % 3600) // 60, "seconds": s % 60},
                    "continue_on_timeout": True}
        if str(t.get("laji") or "") == "kaikki_valot_pois":
            # 💡 1.46.1 [Niko 15.12.2026: «erottele tekniikan valoista ettei mikään laite sammu»]: EI HA:n «all»-kohdetta,
            # koska se sammuttaisi myös laitteiden merkki- ja tilavalot (Shellyn LED-rengas, radioiden valot). Kohteena
            # ovat kirjoitushetken oikeat valot: light-entiteetit ilman entity_categorya (config/diagnostic = tekniikkaa),
            # piilottamattomat ja käytössä olevat. Uusi valo tulee mukaan, kun ajastus tallennetaan uudelleen.
            valot = self._oikeat_valot()
            if not valot:
                raise Hylatty("ei_valoja")
            return {"service": "light.turn_off", "target": {"entity_id": valot}, "data": {}}
        if str(t.get("laji") or "") == "huoneen_valot":
            return self._huoneen_valot_askel(t)
        if str(t.get("laji") or "") == "automaatio_kytke":
            return self._automaatio_kytke_askel(t)
        entiteetti = str(t.get("entity_id") or "")
        palvelu = str(t.get("palvelu") or "")
        # 🔴 SAMA PORTTI KUIN SUORALLA KOMENNOLLA. Automaatio on komento joka
        # ajetaan myöhemmin; sen tarkistus ei saa olla löysempi.
        pari, syy = tarkista_palvelu(entiteetti, palvelu, t.get("data"))   # 🎵 HALLINTA 52: myös kentät
        if pari is None:
            raise Hylatty(syy)
        domain, nimi_p = pari
        askel = {
            "service": "%s.%s" % (domain, nimi_p),
            "target": {"entity_id": entiteetti},
            "data": {k: v for k, v in (t.get("data") or {}).items()
                     if k not in KIELLETYT_KENTAT},
        }
        # 👤 SAMMUTUS EI JÄÄ KESKEN YHDEN LAITTEEN TAKIA (klevra-home #417, vaatehuoneen läsnäolo). HA lopettaa ajon
        # ensimmäiseen virheeseen: nukkuvan paristolaitteen kirjoitus (tunnistimen LED-asetus) kaatui, ja sen jälkeen
        # järjestyksessä olleet valot jäivät päälle. Sytytykseen ei lisätä: epäonnistunut sytytys saa näkyä virheenä.
        if nimi_p == "turn_off":
            askel["continue_on_error"] = True
        return askel

    def _automaatio_kytke_askel(self, t):
        """🏖 HALLINTA 109: askel `{laji: automaatio_kytke, tunnus, paalle}` kytkee Klevran OMAN automaation (`klevra_<tunnus>`) päälle tai pois.

        Entiteetti haetaan AJOSSA automaation `id`-attribuutista (sama kuin `id_kartta` luettelossa), joten automaation ei tarvitse olla ladattuna
        kirjoitushetkellä eikä uudelleenlataus riko kytkentää. 🔴 Vain `klevra_`-automaatiot: tunnus on validoitu ja etuliite lisätään tässä, joten
        käyttäjän omiin automaatioihin ei pääse. Tuntematon tunnus ei kaada automaatiota: askel ei tee mitään ja kirjaa syyn lokikirjaan.
        Pois kytkentä pysäyttää kytketyn automaation kesken olevat odotukset (HA:n `stop_actions`)."""
        tunnus = str(t.get("tunnus") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", tunnus):
            raise Hylatty("tunnus_ei_kelpaa")
        if not isinstance(t.get("paalle"), bool):
            raise Hylatty("paalle_ei_kelpaa")
        id_ = self.AUTOMAATIO_ETULIITE + tunnus
        # Tunnus on tarkistettu ([A-Za-z0-9_-]) ennen kuin se päätyy malliin.
        haku = "states.automation | selectattr('attributes.id', 'eq', '%s') | map(attribute='entity_id') | list" % id_
        return {"choose": [{"conditions": [{"condition": "template", "value_template": "{{ (%s) | length == 0 }}" % haku}],
                            "sequence": [{"service": "logbook.log", "data": {
                                "name": "Klevra", "domain": "automation",
                                "message": "automaatio_kytke ohitettu: automaatiota %s ei löytynyt" % id_}}]}],
                "default": [{"service": "automation.turn_on" if t["paalle"] else "automation.turn_off",
                             "target": {"entity_id": "{{ %s }}" % haku}}]}

    def _huoneen_valot_askel(self, t):
        """💡 HALLINTA 106 (Niko 20.12.2026): huoneen (HA-alue) tai kerroksen (HA-kerros) VALOT dynaamisella kohteella.

        Toiminto `{laji: huoneen_valot, huone | kerros: nimi, kyky: onoff | kirkkaus, arvo, ohita?: [light.*]}`.
        Nimi muutetaan tunnukseksi kirjoitushetkellä (area_id / floor_id), mutta kohde on HA:n alue- tai kerroskohde, joten
        huoneeseen myöhemmin lisätty valo tulee mukaan ilman uutta tallennusta. HA jättää alue- ja kerroskohteesta pois
        piilotetut ja entity_category-valot (merkkivalot), joten tekniikka ei sammu. Vain valot: palvelu on aina light.turn_*.
        `ohita` = laitteet, joita Varttivahti ohjaa (kaksoisohjaus, palvelin laskee tallennuksessa): ne jätetään pois AJON hetkellä
        ja ohitus kirjataan lokikirjaan. Fail-closed: virheellinen kohde, kyky tai ohita-lista hylätään, mitään ei arvata.
        """
        huone, kerros = str(t.get("huone") or "").strip(), str(t.get("kerros") or "").strip()
        if bool(huone) == bool(kerros):
            raise Hylatty("huone_tai_kerros_vaaditaan")        # täsmälleen toinen
        if len(huone or kerros) > 60:
            raise Hylatty("nimi_ei_kelpaa")
        kyky = str(t.get("kyky") or "")
        arvo = t.get("arvo")
        if kyky == "onoff":
            if not isinstance(arvo, bool):
                raise Hylatty("arvo_ei_kelpaa")
            palvelu, data = ("light.turn_on" if arvo else "light.turn_off"), {}
        elif kyky == "kirkkaus":
            pct = self._luku(arvo, 1, 100) if not isinstance(arvo, bool) else None
            if pct is None:
                raise Hylatty("arvo_ei_kelpaa")
            palvelu, data = "light.turn_on", {"brightness_pct": pct}
        else:
            raise Hylatty("kyky_ei_kelpaa")
        ohita = t.get("ohita") or []
        if not isinstance(ohita, list) or len(ohita) > HUONEEN_VALOT_OHITA_MAX:
            raise Hylatty("ohita_ei_kelpaa")
        ohita = sorted({str(x) for x in ohita})
        if any(not re.fullmatch(r"light\.[a-z0-9][a-z0-9_]*", x) for x in ohita):
            raise Hylatty("ohita_ei_kelpaa")

        from homeassistant.helpers import area_registry, entity_registry, floor_registry
        if huone:
            osumat = [a.id for a in area_registry.async_get(self.hass).async_list_areas() if a.name.casefold() == huone.casefold()]
            ei_loydy, monitulkintainen, avain = "huone_ei_loydy", "huone_monitulkintainen", "area_id"
        else:
            osumat = [k.floor_id for k in floor_registry.async_get(self.hass).async_list_floors() if k.name.casefold() == kerros.casefold()]
            ei_loydy, monitulkintainen, avain = "kerros_ei_loydy", "kerros_monitulkintainen", "floor_id"
        if not osumat:
            raise Hylatty(ei_loydy)
        if len(osumat) > 1:
            raise Hylatty(monitulkintainen)
        tunnus = osumat[0]
        if not re.fullmatch(r"[a-z0-9_]+", str(tunnus)):
            raise Hylatty("kohde_ei_kelpaa")                   # 🔴 tunnus menee malliin vain tarkistettuna
        askel = {"service": palvelu, "target": {avain: tunnus}, "data": data}
        if palvelu == "light.turn_off":
            askel["continue_on_error"] = True                 # sammutus ei jää kesken yhden laitteen takia (klevra-home #417)
        varttivahti = ohita
        ohita = sorted(set(ohita) | set(self._suojatut_valot(palvelu.split(".", 1)[1])))      # 🧊 HALLINTA 127
        if not ohita:
            return askel
        # Ohitus: valot luetellaan AJOSSA mallilla (dynaaminen), pois lukien ohita-lista ja rekisterin tekniikka-/piilovalot.
        er = entity_registry.async_get(self.hass)
        tekniikka = sorted(e.entity_id for e in er.entities.values()
                           if e.domain == "light" and (e.entity_category or e.hidden_by or e.disabled_by))
        pois = json.dumps(sorted(set(ohita) | set(tekniikka)))
        alueet = "area_entities('%s')" % tunnus if avain == "area_id" else "floor_areas('%s') | map('area_entities') | sum(start=[])" % tunnus
        askel["target"] = {"entity_id": "{{ %s | select('match', 'light\\.') | reject('in', %s) | list }}" % (alueet, pois)}
        if not varttivahti:
            return askel
        return {"sequence": [
            {"service": "logbook.log", "data": {
                "name": "Klevra ajastus", "domain": "light",
                "message": "Ohitettiin Varttivahdin ohjaamat valot: " + ", ".join(varttivahti)}},
            askel]}

    def _oikeat_valot(self):
        """Kodin oikeat valot: light.*, ei entity_categorya, ei piilotettu eikä pois käytöstä."""
        try:
            from homeassistant.helpers import entity_registry
            er = entity_registry.async_get(self.hass)
        except Exception:  # noqa: BLE001 — testit ja vanha HA: pelkät tilat
            er = None
        ulos = []
        for t in self.hass.states.async_all("light"):
            r = er.async_get(t.entity_id) if er is not None else None
            if r is not None and (r.entity_category or r.hidden_by or r.disabled_by):
                continue
            if t.attributes.get("entity_id"):      # HA:n valoryhmä: sen jäsenet ovat jo listalla
                continue
            ulos.append(t.entity_id)
        return sorted(set(ulos) - set(self._suojatut_valot("turn_off")))      # 🧊 HALLINTA 127

    def _automaatiotiedosto(self):
        return self.hass.config.path("automations.yaml")

    def _lue_automaatiot(self):
        """Koko automations.yaml listana. Puuttuva tiedosto = tyhjä lista."""
        import os
        polku = self._automaatiotiedosto()
        if not os.path.exists(polku):
            return []
        import yaml
        with open(polku, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if data is None:
            return []
        if not isinstance(data, list):
            # 🔴 EI YLIKIRJOITETA SITÄ MITÄ EI YMMÄRRETÄ. Jos tiedosto on
            # jotain muuta kuin lista, käyttäjä on tehnyt sille jotain —
            # silloin tästä ei kirjoiteta mitään.
            raise Hylatty("automaatiotiedosto_ei_lista")
        return data

    def _kirjoita_automaatiot(self, rivit):
        import os
        import yaml
        polku = self._automaatiotiedosto()
        vara = polku + ".klevra-vara"
        # 🔴 VARMUUSKOPIO ENNEN KIRJOITUSTA. Jos jokin menee pieleen, käyttäjän
        # omat automaatiot ovat yhä levyllä yhden nimenvaihdon päässä.
        if os.path.exists(polku):
            import shutil
            shutil.copyfile(polku, vara)
        # 🌅 1.54.1 (#278): «jätä päälle» -ikkunat lasketaan jokaisessa kirjoituksessa (kirjoitus, poisto, palautus).
        rivit = suojaa_pida_paalla(rivit)
        tmp = polku + ".klevra-tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            yaml.safe_dump(rivit, f, allow_unicode=True, sort_keys=False, default_flow_style=False)
        os.replace(tmp, polku)

    def _kellonsiirto(self, paiva, kello):
        """Kellonaika ("TT:MM") päivänä, jona kellot siirtyvät. → None = tavallinen hetki (kerran), {"eka": epoch s} = tulee kahdesti (syksy),
        {"tilalle": "TT:MM"} = ei ole olemassa (kevät), ja tilalla on ensimmäinen olemassa oleva minuutti."""
        from datetime import datetime, timedelta, timezone
        from zoneinfo import ZoneInfo

        try:
            vyohyke = ZoneInfo(str(getattr(getattr(self.hass, "config", None), "time_zone", None) or "Europe/Helsinki"))
            d = datetime.strptime(f"{paiva} {kello}", "%Y-%m-%d %H:%M")
        except Exception:  # noqa: BLE001 — tuntematon vyöhyke tai olematon päivä (30.2.): ei arvata, rivi kuten ennen
            return None
        olemassa = lambda x: x.replace(tzinfo=vyohyke).astimezone(timezone.utc).astimezone(vyohyke).replace(tzinfo=None) == x  # noqa: E731
        if not olemassa(d):
            while not olemassa(d):
                d += timedelta(minutes=1)
            return {"tilalle": d.strftime("%H:%M")}
        eka, toka = d.replace(tzinfo=vyohyke), d.replace(tzinfo=vyohyke, fold=1)
        return {"eka": eka.timestamp()} if eka.utcoffset() != toka.utcoffset() else None

    def _kerta_kellonsiirrossa(self, kertaehto, paiva, laukaisut, tiedot):
        """🕒 KERTA-AJASTUS KELLONSIIRTOPÄIVÄNÄ. Muina päivinä ja muilla kellonajoilla rivi pysyy täsmälleen ennallaan: kodin siirto vertaa sitä tiedostoon (`_kone_ennallaan`).
        · Syksy: klo 3–4 tulee kahdesti, ja Home Assistantin kellolaukaisin laukeaa molemmilla (mitattu oikealla ytimellä). Kerta on ensimmäinen kierros, ellei paketti sano
          `kierros: 1` tai ensimmäinen ole jo ohi (`nyt`). Jos laukaisimia on muitakin, ehto estää vain väärän kierroksen minuutin eikä koske niitä.
        · Kevät: klo 3–4 ei ole olemassa, eikä automaatio laukeaisi lainkaan. Tilalle tulee ensimmäinen olemassa oleva hetki (4.00)."""
        estetyt, valittu, siirtyi = [], 0, False
        for l in laukaisut:
            if l.get("platform") != "time":
                continue
            kello = str(l["at"])[:5]
            x = self._kellonsiirto(paiva, kello)
            if x is None:
                continue
            if "tilalle" in x:
                l["at"], siirtyi = self._kello(x["tilalle"]), True
                continue
            valittu = 1 if tiedot.get("kierros") == 1 or (tiedot.get("nyt") is not None and tiedot["nyt"] >= x["eka"]) else 0
            estetyt.append("%s/%d" % (kello, 1 - valittu))
        if siirtyi:   # 4.00 ja siirtynyt 3.30 samalle minuutille laukeaisivat molemmat
            laukaisut[:] = [l for i, l in enumerate(laukaisut) if l not in laukaisut[:i]]
        if not estetyt:
            return
        alku = "{{ now().strftime('%%Y-%%m-%%d') == '%s' and " % paiva
        if len(laukaisut) == 1:
            kertaehto["value_template"] = alku + "now().fold == %d }}" % valittu
        else:
            kertaehto["value_template"] = alku + "(now().strftime('%%H:%%M/') ~ now().fold) not in [%s] }}" % ", ".join("'%s'" % x for x in estetyt)

    def _automaatio_yaml(self, tiedot):
        """Klevran ajastus → Home Assistantin automaatio. Tarkistettu, ei arvattu."""
        tunnus = str(tiedot.get("tunnus") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", tunnus):
            raise Hylatty("tunnus_ei_kelpaa")
        nimi = str(tiedot.get("nimi") or "Klevra-ajastus")[:80]

        # 🔴 KERTA-AJASTUS: PÄIVÄ LUKITSEE AUTOMAATION YHTEEN VUOROKAUTEEN.
        # Home Assistantin `platform: time` laukeaa JOKA päivä. Ilman tätä
        # lukitusta «pese tänä yönä» pesisi joka yö, hiljaa, kunnes käyttäjä
        # huomaisi sen sähkölaskusta. Päivä tarkistetaan muotoa myöten, koska
        # se menee ehtolausekkeeseen: mikä tahansa muu merkki kuin numero tai
        # väliviiva hylätään ennen kuin se päätyy templaattiin.
        paiva = tiedot.get("paiva")
        kertaehto = None
        if paiva is not None:
            paiva = str(paiva).strip()
            if not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", paiva):
                raise Hylatty("paiva_ei_kelpaa")
            kertaehto = {
                "condition": "template",
                "value_template": "{{ now().strftime('%%Y-%%m-%%d') == '%s' }}" % paiva,
            }

        paivat = tiedot.get("paivat")
        # 🔴 KERTA JA TOISTO OVAT ERI ASIOITA, EIKÄ NIITÄ YHDISTETÄ. Jos sama
        # paketti kantaisi sekä päivämäärän että viikonpäivälistan, toinen
        # kertoisi «kerran» ja toinen «joka tiistai» — ja kumpi voittaa
        # selviäisi vasta siitä kumpi laukesi.
        if kertaehto is not None and paivat is not None:
            raise Hylatty("kerta_ja_toisto_yhdessa")
        if paivat is None:
            viikonpaivat = list(self.VIIKONPAIVAT)
        else:
            if not isinstance(paivat, list) or not paivat:
                raise Hylatty("paivat_ei_kelpaa")
            try:
                numerot = sorted({int(x) for x in paivat})
            except Exception:  # noqa: BLE001
                raise Hylatty("paivat_ei_kelpaa")
            if any(n < 0 or n > 6 for n in numerot):
                raise Hylatty("paivat_ei_kelpaa")
            # 🔴 0 = SUNNUNTAI KLEVRASSA (JS getDay), HA:ssa viikko alkaa
            # maanantaista. Ilman tätä siirtoa sunnuntain ajastus laukeaisi
            # maanantaina — hiljaa ja joka viikko.
            viikonpaivat = [self.VIIKONPAIVAT[(n + 6) % 7] for n in numerot]

        # ══ LAUKAISIMET ════════════════════════════════════════════════════
        # 🔴 KAKSI MUOTOA, YKSI MERKITYS. Vanha palvelin lähettää `kello` tai
        # `aurinko` suoraan paketin juuressa; 1.11.0:sta alkaen se voi lähettää
        # `laukaisimet`-listan. Vanha muoto EI poistu: lisäosa päivittyy ennen
        # palvelinta tai palvelin ennen lisäosaa — kumpi tahansa järjestys on
        # mahdollinen, eikä kodin ajastus saa kadota päivityksen takia.
        #
        # 🔴 EIKÄ NIITÄ YHDISTETÄ. Jos paketti kantaisi molemmat, kumpi voittaa
        # selviäisi vasta siitä kumpi laukesi. Sama sääntö kuin `kerta` ja
        # `toisto` yllä.
        laukaisimet_raaka = tiedot.get("laukaisimet")
        vanha_muoto = (tiedot.get("kello") is not None
                       or str(tiedot.get("aurinko") or "") in ("nousu", "lasku"))
        if laukaisimet_raaka is not None and vanha_muoto:
            raise Hylatty("kaksi_laukaisinmuotoa")

        if laukaisimet_raaka is not None:
            if not isinstance(laukaisimet_raaka, list) or not laukaisimet_raaka:
                raise Hylatty("ei_laukaisimia")
            if len(laukaisimet_raaka) > LAUKAISIN_KATTO:
                raise Hylatty("liikaa_laukaisimia")
            laukaisut = [self._laukaisin_yksi(l) for l in laukaisimet_raaka]
            painallusehdot = [t.pop("_ehto") for t in laukaisut if "_ehto" in t]
            if painallusehdot and len(laukaisut) > 1:
                # Ehto koskisi kaikkia laukaisimia: toinen laukaisin ei laukeaisi koskaan.
                raise Hylatty("painallustyyppi_vain_yksin")
        else:
            painallusehdot = []
            aurinko = str(tiedot.get("aurinko") or "")
            if aurinko in ("nousu", "lasku"):
                laukaisut = [self._laukaisin_yksi(
                    {"laji": "aurinko", "aurinko": aurinko,
                     "siirto_min": tiedot.get("siirto_min")})]
            else:
                laukaisut = [self._laukaisin_yksi(
                    {"laji": "kello", "kello": tiedot.get("kello")})]

        if kertaehto is not None:
            self._kerta_kellonsiirrossa(kertaehto, paiva, laukaisut, tiedot)

        # ══ EHDOT ══════════════════════════════════════════════════════════
        # 🔴 ENNUSTE EI MAHDU `condition:`-LOHKOON, koska se vaatii
        # palvelukutsun (`weather.get_forecasts`). Siksi ennuste-ehdot menevät
        # toimintojen ALKUUN askeleina: automaatio laukeaa, hakee ennusteen,
        # ja pysähtyy template-ehtoon jos ennuste ei täsmää. Lopputulos on sama,
        # mutta HA lataa tiedoston — `conditions:`-lohkossa se ei latautuisi.
        ehdot = []
        esiaskeleet = []
        ehdot_raaka = tiedot.get("ehdot")
        if ehdot_raaka is not None:
            if not isinstance(ehdot_raaka, list):
                raise Hylatty("ehdot_ei_lista")
            if len(ehdot_raaka) > EHTO_KATTO:
                raise Hylatty("liikaa_ehtoja")
            valot = self._sytytettavat_valot(tiedot.get("toiminnot"))
            for e in ehdot_raaka:
                tulos = self._ehto_yksi(e, valot)
                if isinstance(tulos, list):
                    esiaskeleet.extend(tulos)
                else:
                    ehdot.append(tulos)

        ehdot.extend(painallusehdot)

        # Kerta-ajastus ja viikonpäivät ovat ehtoja siinä missä muutkin.
        if kertaehto is not None:
            ehdot.insert(0, kertaehto)
        elif len(viikonpaivat) < 7:
            ehdot.insert(0, {"condition": "time", "weekday": viikonpaivat})

        # ══ TOIMINNOT ══════════════════════════════════════════════════════
        toiminnot = tiedot.get("toiminnot")
        if not isinstance(toiminnot, list) or not toiminnot:
            raise Hylatty("ei_toimintoja")
        if len(toiminnot) > 30:
            raise Hylatty("liikaa_toimintoja")
        askeleet = esiaskeleet + [self._askel(t) for t in toiminnot]
        # 🔴 PELKKÄ ODOTUS EI OLE AUTOMAATIO. Jos jokainen toiminto on `odota`,
        # kodissa olisi rivi joka laukeaa, nukkuu ja lopettaa — eikä kukaan
        # saisi tietää miksi mikään ei tapahtunut.
        if not any("service" in a for a in askeleet):
            raise Hylatty("ei_siirrettavia_toimintoja")

        # 🔴 `mode` RIIPPUU SIITÄ, ODOTTAAKO AUTOMAATIO. `single` hylkää uuden
        # laukaisun kesken odotuksen — valo jäisi palamaan, jos ovi avataan
        # uudelleen kolmen minuutin odotuksen aikana. `restart` aloittaa
        # odotuksen alusta. Oletus on `single` kuten ennen; `restart` vain kun
        # palvelin sitä pyytää, ja vain kun automaatio oikeasti odottaa.
        odottaa = any("delay" in a or "wait_template" in a for a in askeleet)
        mode = "single"
        if str(tiedot.get("uudelleen") or "") == "alusta" and odottaa:
            mode = "restart"

        # 🌅 1.54.1 (#278): «Jätä päälle» -ikkuna. Ikkuna on automaation oma aikaehto, laitteet sen sytytettävät.
        # Muiden Klevran liikeautomaatioiden sammutukset kääritään näille laitteille (`suojaa_pida_paalla`).
        muuttujat = None
        if tiedot.get("pida_paalla") is True:
            ajat = [c for c in ehdot if c.get("condition") == "time" and c.get("after") and c.get("before")]
            paalle = sorted({a["target"]["entity_id"] for a in askeleet
                             if str(a.get("service") or "").endswith(".turn_on")
                             and isinstance((a.get("target") or {}).get("entity_id"), str)})
            if len(ajat) != 1 or not paalle:
                raise Hylatty("pida_paalla_ilman_aikavalia")
            if any(str(a.get("service") or "").endswith(".turn_off") for a in askeleet):
                raise Hylatty("pida_paalla_sammuttaa_itse")
            muuttujat = {PIDA_PAALLA_MUUTTUJA: {"alku": ajat[0]["after"], "loppu": ajat[0]["before"],
                                                "entiteetit": paalle}}

        rivi = {
            "id": self.AUTOMAATIO_ETULIITE + tunnus,
            "alias": nimi,
            # 🔴 KUVAUS KERTOO OMISTAJAN. Käyttäjä, joka avaa Home Assistantin
            # automaatiolistan, näkee heti mikä rivi on Klevran kirjoittama ja
            # mikä hänen omansa.
            "description": ("Klevran kirjoittama kerta-ajastus %s. Muokkaa Klevrassa — tämä rivi korvataan." % paiva
                            if kertaehto is not None
                            else "Klevran kirjoittama. Muokkaa Klevrassa — tämä rivi korvataan.")
                           + asetukset_kuvaukseen(tiedot.get("asetukset")),
            "mode": mode,
            "trigger": laukaisut,
            "condition": ehdot,
            "action": askeleet,
        }
        if muuttujat:
            rivi["variables"] = muuttujat
        # 🏖 HALLINTA 109 (saunatilan liikevalo): `alkutila: "pois"` → automaatio kirjoitetaan sammutettuna (`initial_state: false`)
        # ja kytketään päälle vasta toisen automaation `automaatio_kytke`-askeleella. Muu arvo hylätään, ei arvata.
        alkutila = tiedot.get("alkutila")
        if alkutila is not None:
            if alkutila != "pois":
                raise Hylatty("alkutila_ei_kelpaa")
            rivi["initial_state"] = False
        return rivi

    async def _lataa_automaatiot(self):
        await self.hass.services.async_call("automation", "reload", blocking=True)

    def _kerta_paivasta(self, rivi):
        """Rivin kerta-ajastuksen päivä, tai None jos se ei ole kerta.

        🔴 EPÄVARMUUS EI POISTA. Jos ehtoa ei voi lukea, rivi ei ole
        tunnistettu kerta-ajastus — eikä sitä siivota. Väärä poisto on
        peruuttamaton; väärä säilytys on korkeintaan yksi rivi liikaa.
        """
        if not isinstance(rivi, dict):
            return None
        for ehto in (rivi.get("condition") or []):
            if not isinstance(ehto, dict):
                continue
            osuma = re.search(r"==\s*'(20\d{2}-\d{2}-\d{2})'",
                              str(ehto.get("value_template") or ""))
            if osuma:
                return osuma.group(1)
        return None

    def _siivoa_vanhentuneet(self, rivit):
        """Vanhentuneet KLEVRAN OMAT kerta-ajastukset pois. (jäljelle, siivotut)

        🔴 KOLME EHTOA, KAIKKI PAKOLLISIA: rivin tunnus alkaa `klevra_`, siitä
        on luettu kerta-ajastuksen päivä, ja se päivä on AIDOSTI ennen tätä
        päivää HA:n omassa vyöhykkeessä. Käyttäjän oma rivi, Klevran toistuva
        rivi, tämän päivän kerta ja tulevan päivän kerta eivät kuulu joukkoon.

        🔴 MIKSI TÄMÄ ON OLEMASSA: `AUTOMAATIO_KATTO` on 100. Kerta-ajastus jää
        tiedostoon päivänsä jälkeen inerttinä — se ei laukea, mutta se täyttää
        katon. Ilman siivousta käyttäjä törmäisi `liikaa_automaatioita`:an
        tietämättä miksi.

        🔴 TÄMÄ EI SAA KOSKAAN ESTÄÄ KIRJOITUSTA. Jos päivän tulkinta
        epäonnistuu, riviä ei poisteta eikä virhettä nosteta.
        """
        tanaan = self._paikallinen_paiva()
        jaljelle, siivotut = [], []
        for r in rivit:
            try:
                tid = str(r.get("id") or "") if isinstance(r, dict) else ""
                paiva = self._kerta_paivasta(r)
                if (tid.startswith(self.AUTOMAATIO_ETULIITE)
                        and paiva is not None and paiva < tanaan):
                    siivotut.append(tid[len(self.AUTOMAATIO_ETULIITE):])
                    continue
            except Exception:  # noqa: BLE001
                pass  # epävarmuus säilyttää rivin
            jaljelle.append(r)
        return jaljelle, siivotut

    @_yksi_kerrallaan
    async def _automaatio_kirjoita(self, tiedot):
        # 🕒 Palvelin lähettää pelkän kellonajan. Jos se tulee tänään kahdesti ja ensimmäinen on jo ohi, pyyntö tarkoittaa jälkimmäistä (`_kerta_kellonsiirrossa`).
        r = await self._kirjoita_klevran(self._automaatio_yaml({**tiedot, "nyt": time.time()}))
        await self._kone_unohda(tiedot.get("tunnus"))   # 🧺 yksi ohjaaja: palvelimen tai käyttäjän kirjoittama hetki voittaa kodin laskeman
        return r

    async def _kirjoita_klevran(self, uusi, pois=(), lataa=True):
        """Klevran oma automaatio tiedostoon ja lataus. `pois` = samalla poistuvat Klevran automaatiot (saman painikkeen vanhat säännöt)."""
        # 🧊 HALLINTA 127: automaatio ajetaan myöhemmin Home Assistantissa, jossa Klevra ei voi enää estää sitä. Siksi esto on kirjoituksessa.
        self._tarkista_suojatut(uusi)
        rivit = await self.hass.async_add_executor_job(self._lue_automaatiot)
        # 🔴 SIIVOUS ENNEN KATON TARKISTUSTA. Muuten sata kuollutta riviä
        # estäisi uuden kirjoittamisen, vaikka siivous teki juuri tilaa.
        rivit, siivotut = self._siivoa_vanhentuneet(rivit)
        rivit = [r for r in rivit if not (isinstance(r, dict) and r.get("id") in pois and r.get("id") != uusi["id"])]
        omat = [r for r in rivit if isinstance(r, dict)
                and str(r.get("id") or "").startswith(self.AUTOMAATIO_ETULIITE)]
        korvattu = False
        ulos = []
        # 🏖 `initial_state: false` pakottaisi PÄÄLLÄ olevan automaation pois, kun se päivitetään (esim. saunatilan liike kesken sauna):
        # päivityksessä nykyinen päällä-tila säilytetään; uusi automaatio alkaa sammutettuna.
        if "initial_state" in uusi:
            st = self._automaatio_entiteetti(uusi["id"])
            if st is not None and st.state == "on":
                uusi = {k: v for k, v in uusi.items() if k != "initial_state"}
        for r in rivit:
            if isinstance(r, dict) and r.get("id") == uusi["id"]:
                ulos.append(uusi)
                korvattu = True
            else:
                ulos.append(r)
        if not korvattu:
            if len(omat) >= self.AUTOMAATIO_KATTO:
                raise Hylatty("liikaa_automaatioita")
            ulos.append(uusi)
        await self.hass.async_add_executor_job(self._kirjoita_automaatiot, ulos)
        if lataa:
            await self._lataa_automaatiot()
        # 🔴 SIIVOTUT KERROTAAN. Hiljainen poisto on sama vika kuin hiljainen
        # ylikirjoitus: se ei näy mistään ennen kuin jotain puuttuu.
        return {"id": uusi["id"], "korvattu": korvattu, "yhteensa": len(ulos),
                "siivotut": siivotut,
                "klevran": len(omat) + (0 if korvattu else 1)}

    def _paikallinen_paiva(self, hetki=None):
        """Tämä päivä Home Assistantin omassa aikavyöhykkeessä.

        🔴 EI UTC. Kerta-ajastuksen ehto vertaa HA:n `now()`:ta, joka on
        paikallinen. Jos vanhentuminen laskettaisiin UTC:stä, Suomen talvessa
        kahden tunnin ja kesässä kolmen tunnin ikkuna vuorokauden vaihteessa
        kertoisi väärää — ja juuri siinä ikkunassa yöpesut ajastetaan.

        🔴 HETKI TULEE PARAMETRINA, KOSKA MUUTEN TÄTÄ EI VOI MITATA. Mitattu
        19.11.2026: UTC-sabotaasi EI osunut, koska vartija ajettiin klo 10
        Suomen aikaa — silloin UTC ja Suomi ovat samassa päivässä, ja väärä
        toteutus näytti oikealta. Vartija on siis vihreä väärästä syystä 22
        tuntia vuorokaudesta. Nyt vyöhyke-ero mitataan hetkellä, jossa se on
        olemassa: 00.30 Suomen aikaa on UTC:ssa edellinen päivä.
        """
        from datetime import datetime, timezone
        vyohyke = None
        try:
            nimi = getattr(getattr(self.hass, "config", None), "time_zone", None)
            if nimi:
                from zoneinfo import ZoneInfo
                vyohyke = ZoneInfo(str(nimi))
        except Exception:  # noqa: BLE001
            # Tuntematon vyöhykenimi: UTC on huonompi mutta ei väärempi kuin kaatuminen.
            vyohyke = None
        kello = hetki if hetki is not None else datetime.now(timezone.utc)
        return kello.astimezone(vyohyke or timezone.utc).strftime("%Y-%m-%d")

    async def _automaatiot(self, _tiedot):
        """Mitä Home Assistantissa on — Klevran omat eriteltynä."""
        try:
            rivit = await self.hass.async_add_executor_job(self._lue_automaatiot)
        except Hylatty:
            raise
        klevran, muut = [], 0
        for r in rivit:
            if not isinstance(r, dict):
                continue
            tid = str(r.get("id") or "")
            if tid.startswith(("klevra_tilanne_", "klevra_vahti_")):
                continue      # 🎬 HALLINTA 125 ja ❄️ 126: näkyy sovelluksessa tilanteena tai vahtina, ei toiseen kertaan automaatiolistalla
            if tid.startswith(self.AUTOMAATIO_ETULIITE):
                tila = self.hass.states.get("automation." + str(r.get("alias") or "")
                                            .lower().replace(" ", "_"))
                # 🔴 KERTA-AJASTUS KERROTAAN, JOTTA SE VOIDAAN SIIVOTA. Päivän
                # jälkeen rivi on inertti: se ei laukea, mutta se jää
                # `automations.yaml`:iin ja täyttää katon (100). Ilman tätä
                # kenttää Klevra ei voisi tietää mikä rivi on vanhentunut, ja
                # käyttäjän lista kasvaisi kuolleista automaatioista.
                # 🔴 SAMA TULKINTA KUIN SIIVOUKSESSA, yksi funktio. Kaksi
                # kopiota samasta säännöstä ajautuisi erilleen, ja silloin
                # luettelo näyttäisi eri rivejä kuin siivous poistaa.
                kerta = self._kerta_paivasta(r)
                klevran.append({
                    "id": tid,
                    "tunnus": tid[len(self.AUTOMAATIO_ETULIITE):],
                    "nimi": str(r.get("alias") or "")[:80],
                    "paalla": (tila.state == "on") if tila is not None else None,
                    "kerta_paiva": kerta,
                    "vanhentunut": (kerta is not None
                                    and kerta < self._paikallinen_paiva()),
                    # 🏠 1.19.0: automaation laitteet (laukaisimet, ehdot, toiminnot), jotta Klevra Home näyttää
                    # automaation huoneessa, jonka laitteita se koskee (Niko 14.12.2026).
                    "entiteetit": automaation_entiteetit(r),
                    # ✏️ 1.21.0: Klevran lomakkeen asetukset, jotta automaation voi avata muokattavaksi (kohta 4).
                    "asetukset": asetukset_kuvauksesta(r.get("description")),
                })
            else:
                muut += 1
        # 🔀 1.57.0: HA:n omien automaatioiden kohteet ryhmittelyä varten (vanha sovellus ohittaa kentän).
        try:
            id_kartta = {str(t.attributes.get("id")): t.entity_id for t in self.hass.states.async_all("automation")
                         if t.attributes.get("id")}
        except Exception:  # noqa: BLE001 — ilman karttaa ryhmittely jää sovelluksessa «Muut»-ryhmään
            id_kartta = {}
        ha_omat = ha_omat_kohteet(rivit, id_kartta, self.AUTOMAATIO_ETULIITE)
        # 🔴 KERROTAAN JOS LATAUS EI VOI TOIMIA. Jos `automation:` ei ole
        # mukana configuration.yaml:ssä, tiedostoon kirjoitettu rivi ei päädy
        # mihinkään — ja Klevra näyttäisi onnistuneen.
        palvelu_on = self.hass.services.has_service("automation", "reload")
        return {"klevran": klevran, "muita": muut, "ha_omat": ha_omat, "lataus_mahdollinen": bool(palvelu_on),
                "tiedosto": self._automaatiotiedosto()}

    # ── 🔀 HA:n oman automaation kohteen vaihto ja irrotus (1.64.0, #347) ─────────────────────────────────────────

    @_yksi_kerrallaan
    async def _ha_automaatio_kohde(self, tiedot):
        """{automaatio_id, vanha, uusi | poista:true, salli_tyhja?} tai {automaatio_id, palauta: <edellinen rivi>} (Kumoa).

        Vain `automations.yaml`:n rivit, joilla on `id` (UI:ssa tehdyt). Blueprint ja YAML-paketit → `ha_automaatio_ei_muokattava`.
        Palauttaa muutosta edeltävän rivin (`edellinen`), jolla sovellus tarjoaa «Kumoa». Klevran omat (`klevra_`) kulkevat omia reittejään."""
        from . import automaatiokohde as K

        tid = str(tiedot.get("automaatio_id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", tid) or tid.startswith(self.AUTOMAATIO_ETULIITE):
            raise Hylatty("ha_automaatio_ei_muokattava")
        rivit = await self.hass.async_add_executor_job(self._lue_automaatiot)
        idx = next((i for i, r in enumerate(rivit) if isinstance(r, dict) and str(r.get("id")) == tid), None)
        if idx is None:
            raise Hylatty("automaatiota_ei_loydy")
        palauta = tiedot.get("palauta")
        if palauta is not None:
            # Kumoa: edellinen rivi takaisin. Saman automaation, ja kohtuullisen kokoinen.
            if not isinstance(palauta, dict) or str(palauta.get("id")) != tid or len(json.dumps(palauta, default=str)) > 40000:
                raise Hylatty("palautus_ei_kelpaa")
            self._tarkista_suojatut(palauta)      # 🧊 HALLINTA 127
            rivit[idx] = _json_turvallinen(palauta)
            await self.hass.async_add_executor_job(self._kirjoita_automaatiot, rivit)
            await self._lataa_automaatiot()
            return {"automaatio_id": tid, "palautettu": True}
        vanha = str(tiedot.get("vanha") or "")
        uusi = str(tiedot.get("uusi") or "") or None
        poista = tiedot.get("poista") is True
        if not _ENTITEETTI.match(vanha) or (uusi is not None and not _ENTITEETTI.match(uusi)) or bool(uusi) == poista:
            raise Hylatty("kohde_ei_kelpaa")
        try:
            uusi_rivi, muutoksia, tyhjeni = K.muokkaa(rivit[idx], vanha, uusi)
        except K.EiMuokattava as e:
            raise Hylatty("ha_automaatio_ei_muokattava", {"tarkenne": str(e)}) from None
        if muutoksia == 0:
            raise Hylatty("kohde_ei_loydy")
        if tyhjeni and tiedot.get("salli_tyhja") is not True:
            raise Hylatty("ha_automaatio_tyhjenisi")
        if uusi is not None:
            self._tarkista_suojatut(uusi_rivi)      # 🧊 HALLINTA 127; laitteen irrotus sallitaan aina
        edellinen = rivit[idx]
        rivit[idx] = uusi_rivi
        await self.hass.async_add_executor_job(self._kirjoita_automaatiot, rivit)
        await self._lataa_automaatiot()
        return {"automaatio_id": tid, "muutoksia": muutoksia, "tyhjeni": tyhjeni, "edellinen": edellinen}

    def _automaatio_entiteetti(self, id_):
        """Klevran automaation entiteetti `id`-attribuutista (None jos ei ladattu)."""
        for st in self.hass.states.async_all("automation"):
            if str(st.attributes.get("id") or "") == id_:
                return st
        return None

    async def _automaatio_aja(self, tiedot):
        """🏖 HALLINTA 109: aja Klevran oma automaatio käsin (`automation.trigger`, `skip_condition: true`), esim. saunatilan alku tai loppu.

        🔴 Vain `klevra_`-automaatiot: tunnukseen lisätään etuliite, eikä HA:n oman automaation entiteettitunnus kelpaa."""
        tunnus = str(tiedot.get("tunnus") or "").strip()
        if "." in tunnus:
            raise Hylatty("ha_automaatio_ei_ajettava")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", tunnus):
            raise Hylatty("tunnus_ei_kelpaa")
        id_ = self.AUTOMAATIO_ETULIITE + tunnus
        st = self._automaatio_entiteetti(id_)
        if st is None:
            raise Hylatty("automaatiota_ei_loydy")
        from . import suojatut

        if suojatut.estaa(self.hass, st.entity_id, "trigger"):      # 🧊 HALLINTA 127
            raise Hylatty(suojatut.SYY)
        await self.hass.services.async_call("automation", "trigger",
                                            {"entity_id": st.entity_id, "skip_condition": True}, blocking=False)
        return {"id": id_, "ajettu": True}

    @_yksi_kerrallaan
    async def _automaatio_poista(self, tiedot):
        tunnus = str(tiedot.get("tunnus") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", tunnus):
            raise Hylatty("tunnus_ei_kelpaa")
        kohde = self.AUTOMAATIO_ETULIITE + tunnus
        await self._kone_unohda(tunnus)   # 🧺 poistettua ajastusta ei kirjoiteta uudelleen, kun hinnat muuttuvat
        rivit = await self.hass.async_add_executor_job(self._lue_automaatiot)
        poistetut = [r for r in rivit if isinstance(r, dict) and r.get("id") == kohde]
        jaljelle = [r for r in rivit
                    if not (isinstance(r, dict) and r.get("id") == kohde)]
        if len(jaljelle) == len(rivit):
            raise Hylatty("automaatiota_ei_loydy")
        # 🗑 1.26.0: poistettu rivi roskakoriin ENNEN poistoa, jotta sen voi palauttaa (30 vrk, enintään 50).
        await self._roskakoriin(tunnus, poistetut[0])
        await self.hass.async_add_executor_job(self._kirjoita_automaatiot, jaljelle)
        await self._lataa_automaatiot()
        return {"id": kohde, "poistettu": True, "yhteensa": len(jaljelle), "roskakoriin": True}

    # ── 🗑 HA:n oman automaation poisto (HALLINTA 55, klevra-home #464/#465) ─────────────────────────────────────
    # Niko 16.12.2026: «Minkä takia kaksi viimeistä ei voi poistaa» (Home Assistantissa tehdyt «Kytkin ala – nappi 1» ja
    # «Uusi automaatio»). Vain automations.yaml:n rivit, joilla on `id` (UI:ssa tehdyt); YAML-paketit eivät ole tiedostossa.
    # 🔴 JÄRJESTYS: rivi roskakoriin ENNEN kuin automations.yaml kirjoitetaan, ja `automation.reload` vasta onnistuneen
    # kirjoituksen jälkeen. Jos kirjoitus kaatuu, roskakori palautetaan ennalleen eikä HA:ta ladata uudelleen.

    @staticmethod
    def _ha_rk_tunnus(tid):
        """Roskakorin tunnus HA:n automaatiolle: «ha_<id>», tai tiiviste, jos id ei mahdu tunnusmuotoon.
        🔴 Ei väliviivaa: palvelimen tunnusmuoto (`TUNNUS_MUOTO`) on [A-Za-z0-9_]{1,40}, ja palautus kulkee sen kautta."""
        if re.fullmatch(r"[A-Za-z0-9_]{1,37}", tid):
            return "ha_" + tid
        import hashlib

        return "ha_" + hashlib.sha256(tid.encode("utf-8")).hexdigest()[:32]

    @_yksi_kerrallaan
    async def _ha_automaatio_poista(self, tiedot):
        """{automaatio_id} → rivi pois automations.yaml:sta, roskakoriin (palautus `automaatio_palauta` {tunnus})."""
        tid = str((tiedot or {}).get("automaatio_id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", tid) or tid.startswith(self.AUTOMAATIO_ETULIITE):
            raise Hylatty("ha_automaatio_ei_muokattava")
        rivit = await self.hass.async_add_executor_job(self._lue_automaatiot)
        osumat = [r for r in rivit if isinstance(r, dict) and str(r.get("id")) == tid]
        if not osumat:
            raise Hylatty("automaatiota_ei_loydy")
        jaljelle = [r for r in rivit if not (isinstance(r, dict) and str(r.get("id")) == tid)]
        tunnus = self._ha_rk_tunnus(tid)
        ennen = await self._roskakori()
        await self._roskakoriin(tunnus, _json_turvallinen(osumat[0]))
        try:
            await self.hass.async_add_executor_job(self._kirjoita_automaatiot, jaljelle)
        except Exception:
            await self._roskakorivarasto().async_save({"rivit": ennen})
            raise
        await self._lataa_automaatiot()
        return {"automaatio_id": tid, "poistettu": True, "roskakoriin": True, "tunnus": tunnus, "yhteensa": len(jaljelle)}

    # ── 🗑 Roskakori (1.26.0, Niko 15.12.2026) ────────────────────────────────

    def _roskakorivarasto(self):
        if getattr(self, "_rk", None) is None:
            from homeassistant.helpers.storage import Store

            self._rk = Store(self.hass, 1, "klevra.roskakori")
        return self._rk

    async def _roskakori(self):
        d = await self._roskakorivarasto().async_load()
        return list(d.get("rivit") or []) if isinstance(d, dict) else []

    async def _roskakoriin(self, tunnus, rivi):
        from datetime import datetime, timezone

        from . import roskakori as R

        rivit = R.lisaa(await self._roskakori(), tunnus, rivi, datetime.now(timezone.utc))
        await self._roskakorivarasto().async_save({"rivit": rivit})

    @staticmethod
    def _rk_tunnus(tiedot):
        tunnus = str((tiedot or {}).get("tunnus") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", tunnus):
            raise Hylatty("tunnus_ei_kelpaa")
        return tunnus

    # ── 🚶 Miksi valo ei syttynyt? (Niko 23.12.2026, liikeselvitys.py) ──
    # 🔴 VAIN LUKU: tilat, automaatioiden konfiguraatio, ajojäljet ja tunnistimen vuorokauden historia. Konfiguraatio ei lähde Klevraan.
    async def _liike_selvitys(self, tiedot):
        from . import laitehistoria
        from . import liikeselvitys as L

        eid = str((tiedot or {}).get("entiteetti") or "")
        if not re.fullmatch(r"binary_sensor\.[a-z0-9_]{1,200}", eid):
            raise Hylatty("laite_ei_kelpaa")

        def epoch(d):
            return d.timestamp() if hasattr(d, "timestamp") else laitehistoria._aika(d).timestamp() if d and laitehistoria._aika(d) else None

        def tila(e):
            t = self.hass.states.get(e)
            if t is None:
                return None
            try:
                luku = float(t.state)
            except ValueError:
                luku = None
            return {"tila": t.state, "muuttunut": epoch(t.last_changed), "luku": luku, "nimi": str(t.attributes.get("friendly_name") or e)[:80]}

        jaljet = {}
        try:
            from homeassistant.components.trace.util import async_restore_traces
            await async_restore_traces(self.hass)
            jaljet = self.hass.data.get("trace") or {}
        except Exception:  # noqa: BLE001 — trace on HA:n sisäinen: ilman sitä tulos on «ei_lauennut» tai «ei_tietoa», ei arvaus
            jaljet = None
        automaatiot = []
        try:
            from homeassistant.components.automation import DATA_COMPONENT
            entiteetit = list(self.hass.data[DATA_COMPONENT].entities)
        except Exception:  # noqa: BLE001
            raise Hylatty("automaatioita_ei_saatu") from None
        for a in entiteetit:
            config = getattr(a, "raw_config", None)
            if not config or not L.laukaisee(config, eid):
                continue
            omat = []
            kori = (jaljet or {}).get("automation.%s" % a.unique_id) or {}
            # Uudempi HA (2026.10) pitää ajot ja laukeamattomat arviot erikseen (TraceBuckets.runs): vain ajot kertovat, mitä automaatio teki.
            for j in getattr(kori, "runs", kori).values():
                d = j.as_extended_dict()
                omat.append({**{k: d.get(k) for k in ("script_execution", "error", "trace")}, "alku": epoch((d.get("timestamp") or {}).get("start"))})
            t = self.hass.states.get(a.entity_id)
            tunnus = str(a.unique_id or "")
            klevran = tunnus.startswith(self.AUTOMAATIO_ETULIITE)
            automaatiot.append({"entity_id": a.entity_id, "nimi": str(config.get("alias") or a.entity_id)[:80], "klevran": klevran,
                                "tunnus": tunnus[len(self.AUTOMAATIO_ETULIITE):] if klevran else None, "tila": t.state if t is not None else None,
                                "viimeksi": epoch(t.attributes.get("last_triggered")) if t is not None else None, "config": config, "jaljet": omat})
        liikkeet = None
        try:
            h = await laitehistoria.hae(self.hass, eid, 24)
            liikkeet = [x for x in (epoch(r.get("aika")) for r in h.get("tapahtumat") or [] if r.get("tila") == "on") if x]
        except Exception:  # noqa: BLE001 — ilman tallenninta selvitys perustuu tilaan ja ajojälkiin
            liikkeet = None
        oma = tila(eid) or {}
        ulos = L.selvita({"id": eid, "tila": oma.get("tila"), "muuttunut": oma.get("muuttunut"), "paristo": self._liike_paristo(eid)},
                         automaatiot, liikkeet, tila, time.time())
        return {"liike_selvitys": {**ulos, "jaljet_luettu": jaljet is not None}}

    def _liike_paristo(self, eid):
        """Tunnistimen laitteen paristo (%) laiterekisteristä; None = ei tietoa."""
        try:
            from homeassistant.helpers import entity_registry
            er = entity_registry.async_get(self.hass)
            oma = er.async_get(eid)
            for r in entity_registry.async_entries_for_device(er, oma.device_id) if oma and oma.device_id else []:
                t = self.hass.states.get(r.entity_id)
                if r.domain == "sensor" and t is not None and t.attributes.get("device_class") == "battery":
                    return round(float(t.state))
        except Exception:  # noqa: BLE001 — paristo on lisätieto
            return None
        return None

    # ── 🔍 HA:n automaation tiedot (1.27.0) ────────────────────────────────────
    # Niko 15.12.2026 klo 8.45: «Assistentin automaatiot ei pääse avaamaan ja näkemään mikä automaatio on kyseessä».
    # 🔴 VAIN LUKU. Konfiguraatio luetaan automaatiokomponentin entiteetistä (`raw_config`, sama lähde kuin HA:n oma
    # `automation/config`-websocket), varalla automations.yaml entiteetin tunnisteella. Raakakonfiguraatio EI lähde
    # Klevraan: vain suomenkieliset lauseet (automaatioselite.py), nimi, kuvaus ja tila.
    async def _automaatio_tiedot(self, tiedot):
        from . import automaatioselite as S

        eid = str((tiedot or {}).get("entity_id") or "")
        if not re.fullmatch(r"automation\.[a-z0-9_]{1,200}", eid):
            raise Hylatty("automaatiota_ei_loydy")
        tila = self.hass.states.get(eid)
        if tila is None:
            raise Hylatty("automaatiota_ei_loydy")
        entiteetti = None
        try:
            from homeassistant.components.automation import DATA_COMPONENT
            komponentti = self.hass.data.get(DATA_COMPONENT)
            entiteetti = komponentti.get_entity(eid) if komponentti is not None else None
        except Exception:  # noqa: BLE001 — vanha HA ilman DATA_COMPONENTia: käytetään tiedostoa
            entiteetti = None
        tunniste = getattr(entiteetti, "unique_id", None) or tila.attributes.get("id")
        try:
            rivit = await self.hass.async_add_executor_job(self._lue_automaatiot)
        except Hylatty:
            rivit = []
        tiedostossa = None
        if tunniste:
            tiedostossa = next((r for r in rivit if isinstance(r, dict) and str(r.get("id")) == str(tunniste)), None)
        config = getattr(entiteetti, "raw_config", None) or tiedostossa or {}

        def nimi(e):
            t = self.hass.states.get(str(e))
            return t.attributes.get("friendly_name") if t is not None else None

        selite = S.selita(config, nimi)
        viimeksi = tila.attributes.get("last_triggered")
        return {"automaatio": {
            "entity_id": eid,
            "nimi": str(config.get("alias") or tila.attributes.get("friendly_name") or eid)[:80],
            "kuvaus": str(config.get("description") or "")[:300],
            "tila": "on" if tila.state == "on" else "off",
            "viimeksi": viimeksi.isoformat() if hasattr(viimeksi, "isoformat") else (str(viimeksi) if viimeksi else None),
            "tapa": str(config.get("mode") or tila.attributes.get("mode") or "single"),
            "klevran": str(tunniste or "").startswith(self.AUTOMAATIO_ETULIITE),
            "laukaisimet": selite["laukaisimet"],
            "ehdot": selite["ehdot"],
            "toiminnot": selite["toiminnot"],
            "muokattavissa_ha:ssa": tiedostossa is not None,
        }}

    async def _poistetut(self, _tiedot):
        from datetime import datetime, timezone

        from . import roskakori as R

        return {"poistetut": R.listaus(await self._roskakori(), datetime.now(timezone.utc))}

    @_yksi_kerrallaan
    async def _automaatio_palauta(self, tiedot):
        from datetime import datetime, timezone

        from . import roskakori as R

        tunnus = self._rk_tunnus(tiedot)
        nyt = datetime.now(timezone.utc)
        rivi, jaljelle = R.ota(await self._roskakori(), tunnus, nyt)
        if rivi is None:
            raise Hylatty("ei_roskakorissa")
        # 🗑 HALLINTA 55: HA:n oma automaatio («ha_…») palaa omalla alkuperäisellä id:llään, eikä Klevran katto koske sitä.
        ha_oma = tunnus.startswith("ha_") and not str(rivi.get("id") or "").startswith(self.AUTOMAATIO_ETULIITE)
        if ha_oma:
            kohde = str(rivi.get("id") or "")
            if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", kohde):
                raise Hylatty("ei_roskakorissa")
        else:
            kohde = self.AUTOMAATIO_ETULIITE + tunnus
            rivi["id"] = kohde
        rivit = await self.hass.async_add_executor_job(self._lue_automaatiot)
        if any(isinstance(r, dict) and str(r.get("id")) == kohde for r in rivit):
            raise Hylatty("automaatio_on_jo")
        self._tarkista_suojatut(rivi)      # 🧊 HALLINTA 127
        rivit, _siivotut = self._siivoa_vanhentuneet(rivit)
        omat = [r for r in rivit if isinstance(r, dict)
                and str(r.get("id") or "").startswith(self.AUTOMAATIO_ETULIITE)]
        if not ha_oma and len(omat) >= self.AUTOMAATIO_KATTO:
            raise Hylatty("liikaa_automaatioita")
        await self.hass.async_add_executor_job(self._kirjoita_automaatiot, rivit + [rivi])
        await self._lataa_automaatiot()
        await self._roskakorivarasto().async_save({"rivit": jaljelle})
        return {"id": kohde, "palautettu": True}

    # ── 👤 Läsnäolon puuttuva kesto (1.170.0, Niko 28.12.2026) ───────────────────────────────────────────────────
    # 🔴 Mitään ei korjata itsestään: tarkistus vain lukee, ja korjaus sekä peruutus vaativat omistajan vahvistuksen.

    def _lasnaolovarasto(self):
        """Korjausta edeltävät rivit peruutusta varten: {rivit: {tunnus: {vanha, uusi_tunniste}}}."""
        if getattr(self, "_lk_varasto", None) is None:
            from homeassistant.helpers.storage import Store

            self._lk_varasto = Store(self.hass, 1, "klevra.lasnaolo_korjaus")
        return self._lk_varasto

    async def _lasnaolokopiot(self):
        d = await self._lasnaolovarasto().async_load()
        r = d.get("rivit") if isinstance(d, dict) else None
        return dict(r) if isinstance(r, dict) else {}

    @staticmethod
    def _lasnaolotunnus(tid):
        return str(tid)[len("klevra_"):]

    async def _lasnaolo_tarkista(self, _tiedot):
        """{} → {korjattavat: [{tunnus, tunniste, nimi, kesto_s, tunnistimet, entiteetit}], peruttavissa: [tunnus]}. Vain luku."""
        from . import lasnaolo_korjaus as L

        rivit = await self.hass.async_add_executor_job(self._lue_automaatiot)
        kopiot = await self._lasnaolokopiot()
        korjattavat, peruttavissa = [], []
        for r in rivit:
            if not isinstance(r, dict) or not str(r.get("id") or "").startswith(L.ETULIITE):
                continue
            tunnus, p = self._lasnaolotunnus(r["id"]), L.puute(r)
            if p:
                korjattavat.append({"tunnus": tunnus, "tunniste": L.tunniste(r), "nimi": str(r.get("alias") or "")[:80], **p,
                                    "entiteetit": automaation_entiteetit(r)})
            elif (kopiot.get(tunnus) or {}).get("uusi_tunniste") == L.tunniste(r):
                peruttavissa.append(tunnus)
        return {"korjattavat": korjattavat, "peruttavissa": peruttavissa}

    def _lasnaolo_ladattu(self, tunnus):
        st = self._automaatio_entiteetti(self.AUTOMAATIO_ETULIITE + tunnus)
        return st is not None and st.state != "unavailable"

    async def _lasnaolo_vie(self, rivit, vaihdot):
        """Vaihtaa rivit {tunnus: rivi}, lataa ja lukee takaisin → {tunnus: (rivi tiedostossa, latautuiko)}.

        🔴 Jos lataus kaatuu, tiedosto palaa ennalleen. Yksittäinen rivi palaa, jos Home Assistant ei enää lataa sitä."""
        ennen = {t: self._lasnaolo_ladattu(t) for t in vaihdot}
        vanhat = {self._lasnaolotunnus(r["id"]): r for r in rivit if isinstance(r, dict)
                  and self._lasnaolotunnus(r.get("id") or "") in vaihdot and str(r["id"]).startswith(self.AUTOMAATIO_ETULIITE)}

        def vaihda(lista, uudet):
            return [uudet.get(self._lasnaolotunnus(r["id"]), r) if isinstance(r, dict)
                    and str(r.get("id") or "").startswith(self.AUTOMAATIO_ETULIITE) else r for r in lista]

        uudet = vaihda(rivit, vaihdot)
        await self.hass.async_add_executor_job(self._kirjoita_automaatiot, uudet)
        try:
            await self._lataa_automaatiot()
        except Exception:
            await self.hass.async_add_executor_job(self._kirjoita_automaatiot, rivit)
            raise
        rikki = {t for t in vaihdot if ennen[t] and not self._lasnaolo_ladattu(t)}
        if rikki:
            await self.hass.async_add_executor_job(self._kirjoita_automaatiot, vaihda(uudet, {t: vanhat[t] for t in rikki}))
            await self._lataa_automaatiot()
        luettu = await self.hass.async_add_executor_job(self._lue_automaatiot)
        return {self._lasnaolotunnus(r["id"]): (r, self._lasnaolotunnus(r["id"]) not in rikki) for r in luettu
                if isinstance(r, dict) and str(r.get("id") or "").startswith(self.AUTOMAATIO_ETULIITE)
                and self._lasnaolotunnus(r["id"]) in vaihdot}

    @staticmethod
    def _lasnaolopyynto(tiedot, avain):
        """Omistajan vahvistama, ei-tyhjä luettelo. 🔴 Ilman vahvistusta tai luetteloa mitään ei kirjoiteta."""
        if tiedot.get("vahvistettu") is not True:
            raise Hylatty("vahvistus_tarvitaan")
        lista = tiedot.get(avain)
        if not isinstance(lista, list) or not 0 < len(lista) <= 100:
            raise Hylatty("lasnaolot_ei_kelpaa")
        return lista

    @_yksi_kerrallaan
    async def _lasnaolo_korjaa(self, tiedot):
        """{vahvistettu: true, korjattavat: [{tunnus, tunniste}]} → {tulokset: [{tunnus, tulos}], korjattu}.

        `tunniste` tulee tarkistuksesta: jos automaatio on muuttunut sen jälkeen, sitä ei korjata.
        Tulos: korjattu | muuttunut | ei_korjattavaa | ei_loydy | ei_latautunut | ei_vahvistunut."""
        from . import lasnaolo_korjaus as L

        pyydetyt = {}
        for k in self._lasnaolopyynto(tiedot, "korjattavat"):
            if not isinstance(k, dict) or not re.fullmatch(r"lp[A-Za-z0-9_-]{1,38}", str(k.get("tunnus") or "")) or not k.get("tunniste"):
                raise Hylatty("lasnaolot_ei_kelpaa")
            pyydetyt[k["tunnus"]] = str(k["tunniste"])
        rivit = await self.hass.async_add_executor_job(self._lue_automaatiot)
        nykyiset = {self._lasnaolotunnus(r["id"]): r for r in rivit
                    if isinstance(r, dict) and str(r.get("id") or "").startswith(L.ETULIITE)}
        tulos, vaihdot = {}, {}
        for tunnus, nahty in pyydetyt.items():
            r = nykyiset.get(tunnus)
            if r is None:
                tulos[tunnus] = "ei_loydy"
            elif L.puute(r) is None:
                tulos[tunnus] = "ei_korjattavaa"
            elif L.tunniste(r) != nahty:
                tulos[tunnus] = "muuttunut"
            else:
                vaihdot[tunnus] = L.korjaa(r)
        if vaihdot:
            varasto, ennen = self._lasnaolovarasto(), await self._lasnaolokopiot()
            # 🔴 Varmuuskopio ennen kirjoitusta: jos sitä ei voi tallentaa, kodin automaatioihin ei kosketa.
            await varasto.async_save({"rivit": {**ennen, **{t: {"vanha": nykyiset[t], "uusi_tunniste": L.tunniste(u)}
                                                             for t, u in vaihdot.items()}}})
            try:
                luettu = await self._lasnaolo_vie(rivit, vaihdot)
            except Exception:
                await varasto.async_save({"rivit": ennen})
                raise
            kopiot = dict(ennen)
            for t in vaihdot:
                r, latautui = luettu.get(t) or (None, True)
                tulos[t] = "ei_latautunut" if not latautui else "korjattu" if r is not None and L.puute(r) is None else "ei_vahvistunut"
                if tulos[t] == "korjattu":
                    kopiot[t] = {"vanha": nykyiset[t], "uusi_tunniste": L.tunniste(r)}
            await varasto.async_save({"rivit": kopiot})
        return {"tulokset": [{"tunnus": t, "tulos": tulos[t]} for t in pyydetyt],
                "korjattu": sum(1 for v in tulos.values() if v == "korjattu")}

    @_yksi_kerrallaan
    async def _lasnaolo_korjaus_peru(self, tiedot):
        """{vahvistettu: true, tunnukset: [tunnus]} → {tulokset: [{tunnus, tulos}], peruttu}.

        Palauttaa vain Klevran korjaamat rivit, joita ei ole muutettu korjauksen jälkeen. Poistettu automaatio ei palaa.
        Tulos: peruttu | muuttunut | ei_loydy | ei_peruttavaa | ei_latautunut | ei_vahvistunut."""
        from . import lasnaolo_korjaus as L

        tunnukset = list(dict.fromkeys(str(t) for t in self._lasnaolopyynto(tiedot, "tunnukset")))
        rivit = await self.hass.async_add_executor_job(self._lue_automaatiot)
        nykyiset = {self._lasnaolotunnus(r["id"]): r for r in rivit
                    if isinstance(r, dict) and str(r.get("id") or "").startswith(L.ETULIITE)}
        kopiot = await self._lasnaolokopiot()
        tulos, vaihdot = {}, {}
        for t in tunnukset:
            if t not in kopiot:
                tulos[t] = "ei_peruttavaa"
            elif t not in nykyiset:
                tulos[t] = "ei_loydy"
            elif L.tunniste(nykyiset[t]) != kopiot[t].get("uusi_tunniste"):
                tulos[t] = "muuttunut"
            else:
                vaihdot[t] = kopiot[t]["vanha"]
        if vaihdot:
            luettu = await self._lasnaolo_vie(rivit, vaihdot)
            for t in vaihdot:
                r, latautui = luettu.get(t) or (None, True)
                tulos[t] = "ei_latautunut" if not latautui else "peruttu" if r is not None and L.puute(r) is not None else "ei_vahvistunut"
            # Kopio poistuu vasta, kun peruutus on luettu takaisin tiedostosta.
            await self._lasnaolovarasto().async_save({"rivit": {t: k for t, k in kopiot.items() if tulos.get(t) != "peruttu"}})
        return {"tulokset": [{"tunnus": t, "tulos": tulos[t]} for t in tunnukset],
                "peruttu": sum(1 for v in tulos.values() if v == "peruttu")}

    async def _poistettu_poista(self, tiedot):
        from datetime import datetime, timezone

        from . import roskakori as R

        tunnus = self._rk_tunnus(tiedot)
        rivi, jaljelle = R.ota(await self._roskakori(), tunnus, datetime.now(timezone.utc))
        if rivi is None:
            raise Hylatty("ei_roskakorissa")
        await self._roskakorivarasto().async_save({"rivit": jaljelle})
        return {"poistettu": True}

    # ── Verkkoon kytketyn radion etsintä ─────────────────────────────────────
    #
    # 📡 [Niko 19.11.2026 klo 06.11: «Miten tämän pystyisi automatisoimaan että
    #  se löytää oikean osoitteen nyt se ei löydä koti verkostosta laitetta».]
    #
    # 🔴 EI VERKKOSKANNAUSTA. Osoite on jo Home Assistantissa: SMLIGHT-
    # integraatio löysi SLZB-MR2:n mDNS:llä ja TALLENSI hostin omaan
    # merkintäänsä. Skannaus olisi toinen, epävarmempi lähde samaan tietoon —
    # ja skannaus kodin verkossa on asia jota lisäosa ei tee ilman pyyntöä.
    #
    # 🔴 ZHA:N «Select a serial port» NÄYTTÄÄ VAIN USB-TIKUT. Siksi lista on
    # Nikon kuvassa tyhjä vaikka radio on verkossa ja HA puhuu sille. Tämä
    # toiminto tuottaa sen yhden rivin jota ZHA kaipaa: socket://IP:6638.

    # Verkkoradion oletusportti ja -asetukset. SMLIGHTin oma ohje (SLZB-OS):
    # Zigbee-soketti 6638, EFR32MG21 = EZSP, oletusnopeus 115200.
    RADIO_PORTTI = 6638
    RADIO_TYYPPI = "ezsp"
    RADIO_NOPEUS = 115200
    # Integraatiot joiden merkinnässä on verkkoon kytketyn Zigbee-radion host.
    RADIO_DOMAINIT = ("smlight",)

    @staticmethod
    def _host_merkinnasta(e):
        """Hostin nimi config entryn datasta. Eri integraatiot, eri avain."""
        data = dict(getattr(e, "data", None) or {})
        for avain in ("host", "ip_address", "address", "hostname"):
            arvo = str(data.get(avain) or "").strip()
            if arvo:
                return arvo[:80]
        return None

    async def _etsi_radio(self, _tiedot):
        from homeassistant.helpers import device_registry, entity_registry

        dr = device_registry.async_get(self.hass)
        er = entity_registry.async_get(self.hass)
        zha_kaytossa = bool(self.hass.config_entries.async_entries("zha"))
        loydot = []
        for e in self.hass.config_entries.async_entries():
            if e.domain not in self.RADIO_DOMAINIT:
                continue
            host = self._host_merkinnasta(e)
            # Radion omat mittaukset: laiteohjelma, radion tila, käyttöaika.
            mittaukset = []
            try:
                laitteet = laiterekisteri.laitteet_entrylle(dr, e.entry_id)
            except Exception:  # noqa: BLE001  rekisteri on lisätieto
                laitteet = []
            laite_idt = {d.id for d in laitteet}
            for ent in er.entities.values():
                if ent.device_id not in laite_idt or len(mittaukset) >= 30:
                    continue
                tila = self.hass.states.get(ent.entity_id)
                if tila is None:
                    continue
                mittaukset.append({
                    "entity_id": ent.entity_id,
                    "nimi": str((tila.attributes or {}).get("friendly_name") or ent.entity_id)[:80],
                    "arvo": str(tila.state)[:60],
                })
            loydot.append({
                "domain": e.domain,
                "entry_id": e.entry_id,
                "otsikko": str(e.title or "")[:80],
                "tila": str(_arvo(e.state)),
                "host": host,
                "laite": (str(laitteet[0].name_by_user or laitteet[0].name or "")[:80]
                          if laitteet else None),
                "malli": (str(laitekentta(laitteet[0], "model") or "")[:60] or None) if laitteet else None,
                # 🔴 EHDOTUS, EI TOTUUS. Portti ja nopeus ovat SMLIGHTin
                # oletuksia; jos käyttäjä on vaihtanut ne laitteen omalta
                # sivulta, ehdotus on väärä — siksi se on esitäyte, ei komento.
                "ehdotus": ({
                    "polku": "socket://%s:%d" % (host, self.RADIO_PORTTI),
                    "radiotyyppi": self.RADIO_TYYPPI,
                    "nopeus": self.RADIO_NOPEUS,
                } if host else None),
                "mittaukset": mittaukset,
            })
        # mDNS-löydöt joita kukaan ei ole vielä lisännyt.
        odottaa = [f for f in self._loydetyt_lista() if f.get("domain") in self.RADIO_DOMAINIT]
        return {
            "zha_kaytossa": zha_kaytossa,
            "zha_keskitin": bool(self.hass.config_entries.async_entries("zha")) and any(
                dict(getattr(e, "data", None) or {}).get("device")
                for e in self.hass.config_entries.async_entries("zha")),
            "loydot": loydot,
            "odottaa": odottaa,
            "syy": None if loydot or odottaa else "ei_verkkoradiota",
        }

    # ═══ ZIGBEE-RADION OHJATTU ASENNUS (1.14.0, HALLINTA_VERSIO 8) ═══════════
    #
    # Niko 30.11.2026 klo 16.04–16.05: SLZB-MR2 on lähiverkossa, mutta Zigbee ei
    # tunnista laitteita — «rakentaa Klevra Home asetuksiin ohjatun asennuksen
    # jotta se tunnistaa lähiverkossa tämän laitteen Home Assistant kautta ja tekee
    # sille tarvittavat asetukset automaattisesti».
    #
    # 🔴 MIKSI KAKSI PORTTIA JA TUNNISTUS, EI OLETUS. Kaksiradioisessa SLZB-MR:ssä
    # radio 1 (EFR32, EZSP) on portissa 6638 ja radio 2 (CC26xx, ZNP) portissa 7638,
    # ja kumpi tahansa voi olla Zigbee tai Thread laitteen asetuksista riippuen.
    # Yllä oleva `etsi_radio` ehdotti aina 6638 + EZSP — juuri se yhdistelmä, joka
    # Nikon laitteella ei löydä yhtään Zigbee-laitetta, jos Zigbee on radiossa 2.
    # Siksi jokainen avoin portti KYSYTÄÄN radiolta itseltään samalla tavalla kuin
    # ZHA tekee (`controller.probe`): ZNP- tai EZSP-vastaus = Zigbee-koordinaattori,
    # ei kumpaakaan = Thread tai muu (ei tarjota Zigbeeksi).
    #
    # 🔴 Käytössä olevaa porttia ei koeta: SLZB:n soketti palvelee yhtä asiakasta,
    # ja koe katkaisisi ZHA:n yhteyden kesken toiminnan.

    RADIO_PORTIT = (6638, 7638)
    RADIO_TUNNISTUS = ("znp", "ezsp")
    RADIO_NOPEUDET = (57600, 115200, 230400, 460800)

    @staticmethod
    def _host_kelpaa(host):
        """Lähiverkon osoite tai .local-nimi. Ei julkisia osoitteita: radio on kotona."""
        import ipaddress

        host = str(host or "").strip()
        if not host or len(host) > 80:
            return None
        try:
            ip = ipaddress.ip_address(host)
            return host if (ip.is_private and not ip.is_unspecified) else None
        except ValueError:
            return host if re.fullmatch(r"[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})*\.local", host) else None

    def _zha_polut(self):
        polut = []
        for e in self.hass.config_entries.async_entries("zha"):
            laite = dict(dict(getattr(e, "data", None) or {}).get("device") or {})
            if laite.get("path"):
                polut.append(str(laite["path"]))
        return polut

    async def _vanhan_kayttajat(self, polku):
        from . import laitekayttajat

        try:
            return await laitekayttajat.selvita(self.hass, polku, ohita=("zha",))
        except Exception:  # noqa: BLE001  lisätieto; kartoitus ei kaadu siihen
            return []

    def _zwave_polut(self):
        """Z-Wave JS:n käyttämät radiot (verkkoradion tcp://… tai tikun polku)."""
        from .zwave import kaytossa_polku

        return [p for p in (kaytossa_polku(e) for e in self.hass.config_entries.async_entries("zwave_js")) if p]

    def _radiohostit(self, annettu):
        """Ehdokkaat: käyttäjän antama osoite, SMLIGHT-integraatiot ja HA:n löytämät SMLIGHT-laitteet."""
        hostit = []
        if annettu:
            hostit.append(annettu)
        for e in self.hass.config_entries.async_entries():
            if e.domain in self.RADIO_DOMAINIT:
                h = self._host_kelpaa(self._host_merkinnasta(e))
                if h:
                    hostit.append(h)
        try:
            # HA:n löytämä mutta lisäämätön SMLIGHT (zeroconf): osoite on flow'n tilassa.
            for flow in list(getattr(self.hass.config_entries.flow, "_progress", {}).values()):
                if getattr(flow, "handler", None) in self.RADIO_DOMAINIT:
                    h = self._host_kelpaa(getattr(flow, "_host", None))
                    if h:
                        hostit.append(h)
        except Exception:  # noqa: BLE001  löydöt ovat lisätieto; osoitteen voi antaa itse
            pass
        return list(dict.fromkeys(hostit))[:4]

    @staticmethod
    async def _portti_auki(host, portti, aika=2.5):
        import asyncio

        try:
            _lukija, kirjoittaja = await asyncio.wait_for(asyncio.open_connection(host, portti), aika)
        except Exception:  # noqa: BLE001  kiinni tai ei vastaa = ei radiota tässä portissa
            return False
        kirjoittaja.close()
        try:
            await kirjoittaja.wait_closed()
        except Exception:  # noqa: BLE001  sulkeminen ei muuta tulosta
            pass
        return True

    @staticmethod
    def _radiotyypit():
        from zha.application.const import RadioType

        return RadioType

    async def _radiotyypit_async(self):
        """🛠 1.106.1: ZHA:n tuonti on estävä kutsu, joten se ajetaan tuonti-executorissa (HA:n varoitus «blocking call
        … import_module» tapahtumasilmukassa). Tuonnin jälkeen moduuli on välimuistissa, eikä muu koodi enää estä."""
        lataa = getattr(self.hass, "async_add_import_executor_job", None)
        if lataa is None:
            return self._radiotyypit()
        return await lataa(self._radiotyypit)

    async def _tunnista_radio(self, polku, nopeudet=(115200,)):
        """Kysyy radiolta itseltään, kuten ZHA:n automaattinen tunnistus. Palauttaa (tyyppi, nopeus) tai None.
        1.54.0: USB-tikulle kokeillaan myös 460800 (SLZB-07Mg24:n EmberZNet voi olla kummalla tahansa)."""
        import asyncio

        tyypit = await self._radiotyypit_async()
        for baud in nopeudet:
            for nimi in self.RADIO_TUNNISTUS:
                radio = tyypit[nimi]
                try:
                    tulos = await asyncio.wait_for(radio.controller.probe({"path": polku, "baudrate": baud}), 25)
                except Exception:  # noqa: BLE001  koe epäonnistui = ei tätä tyyppiä
                    tulos = False
                if tulos:
                    nopeus = tulos.get("baudrate", baud) if isinstance(tulos, dict) else baud
                    return nimi, int(nopeus or baud)
        return None

    # ═══ THREAD-RADION TUNNISTUS (Niko 18.12.2026: «tunnistaa myös tuon toisen») ═══
    # SLZB-MR2:n EFR32 (portti 6638) voi olla OpenThread RCP, ja se puhuu Spinel-protokollaa (HDLC-lite). Tunnistus kysyy
    # radiolta NCP_VERSION-ominaisuuden (PROP_VALUE_GET) universal-silabs-flasherin SpinelProtocol-toteutuksella
    # (sama kirjasto kuin HA:n homeassistant_hardware): vain luku, ei resetointia eikä flashausta.
    # 🔴 Ei arvausta: kirjasto puuttuu, ei vastausta tai versio ei ole OpenThread-merkkijono → None (rivi jää «ei_zigbee»).
    # 🔴 Kutsutaan vasta, kun ZNP/EZSP-koe epäonnistui, portti on auki eikä sitä käytä ZHA tai Z-Wave JS.
    RADIO_THREAD_NOPEUDET = (460800,)
    RADIO_UUSINTA_S = 1.0

    @staticmethod
    def _thread_versio_kelpaa(versio):
        """NCP_VERSION-merkkijono OpenThread-radiolta, esim. «SL-OPENTHREAD/2.2.2.0_GitHub-91fa1f455» (lähde: flasherin spinel.py)."""
        teksti = str(versio or "")
        return "openthread" in teksti.lower()

    async def _tunnista_thread(self, polku, nopeudet=None):
        """Palauttaa (\"thread\", nopeus, versio) tai None. Virhe, aikakatkaisu ja puuttuva kirjasto = None."""
        import asyncio

        try:
            from universal_silabs_flasher.flasher import Flasher
        except Exception:  # noqa: BLE001  kirjasto ei ole asennettu: ei arvata
            return None
        # Uusinta: SLZB palvelee yhtä asiakasta, ja edellinen koe on juuri sulkenut yhteyden samaan porttiin.
        for baud in [b for b in (nopeudet or self.RADIO_THREAD_NOPEUDET) for _ in range(2)]:
            try:
                tulos = await asyncio.wait_for(Flasher(device=polku).probe_spinel(baud), 15)
            except Exception:  # noqa: BLE001  ei Spinel-vastausta tällä nopeudella
                await asyncio.sleep(self.RADIO_UUSINTA_S)
                continue
            versio = getattr(getattr(tulos, "version", None), "orig_version", None) or str(getattr(tulos, "version", "") or "")
            if self._thread_versio_kelpaa(versio):
                return "thread", int(getattr(tulos, "baudrate", baud) or baud), str(versio)[:80]
        return None

    # ═══ USB-ZIGBEE-TIKUT (1.54.0, HALLINTA_VERSIO 32) [Niko 16.12.2026: SMLIGHT SLZB-07Mg24] ═══
    # Tikku valitaan Home Assistantin omasta sarjaporttiluettelosta (by-id-polku), vapaata polkua ei hyväksytä.
    # Käytössä olevaa porttia ei koeta (ZHA:n yhteys katkeaisi), eikä Z-Waven käyttämää.
    USB_NOPEUDET = (115200, 460800)

    async def _zigbee_usb_portit(self):
        """{by-id-polku: kuvaus} HA:n sarjaporteista. Tyhjä, jos luettelo ei ole saatavilla."""
        from . import radiovaihto

        try:
            import serial.tools.list_ports
            from homeassistant.components.usb import get_serial_by_id

            portit = await self.hass.async_add_executor_job(serial.tools.list_ports.comports)
            raaka = {get_serial_by_id(p.device): " ".join(x for x in (p.manufacturer, p.product, p.description) if x)
                     for p in portit}
        except Exception:  # noqa: BLE001  ei pyserialia / ei USB-tukea: ei tikkuja
            raaka = {}
        zwave = set()
        for e in self.hass.config_entries.async_entries("zwave_js"):
            zwave.add(str(dict(getattr(e, "data", None) or {}).get("usb_path") or ""))
        return radiovaihto.zigbee_usb(raaka, zwave)

    async def _radio_polku(self, tiedot):
        """Sovelluksen valinnasta ZHA:n polku: verkkoradio (host + portti) tai USB-tikku (polku HA:n luettelosta)."""
        tyyppi = str(tiedot.get("radiotyyppi") or "")
        nopeus = int(tiedot.get("nopeus") or 115200)
        if tyyppi not in self.RADIO_TUNNISTUS or nopeus not in self.RADIO_NOPEUDET:
            raise Hylatty("radio_tiedot_ei_kelpaa")
        polku = str(tiedot.get("polku") or "")
        if polku:
            if not polku.startswith("/dev/") or polku not in await self._zigbee_usb_portit():
                raise Hylatty("radio_tiedot_ei_kelpaa")
            return polku, tyyppi, nopeus
        host = self._host_kelpaa(str(tiedot.get("host") or ""))
        portti = int(tiedot.get("portti") or 0)
        if not host or portti not in self.RADIO_PORTIT:
            raise Hylatty("radio_tiedot_ei_kelpaa")
        # 📡 Laitteen varmistettu mDNS-nimi IP:n sijaan: polku pysyy, vaikka IP vaihtuu (radioosoite.py).
        host = await self._radioosoite().parempi(host)
        return "socket://%s:%d" % (host, portti), tyyppi, nopeus

    @staticmethod
    def _thread_rivi(rivi, t):
        """Thread-RCP: rivi pysyy `ei_zigbee` (Zigbee-ehdotukset eivät muutu), mutta `thread` kertoo sen erikseen."""
        if t:
            rivi.update(thread=True, thread_nopeus=t[1], thread_versio=t[2])

    @staticmethod
    def _mac_avain(mac):
        """MAC vertailtavaan muotoon (pienet kirjaimet, vain heksat); None, jos ei kelvollinen."""
        m = "".join(c for c in str(mac or "").lower() if c in "0123456789abcdef")
        return m if len(m) == 12 else None

    def _radio_macit(self):
        """{host: MAC} HA:n smlight-merkinnöistä ja keskeneräisistä löydöistä (unique_id on SMLIGHTilla MAC, format_mac)."""
        macit = {}
        for e in self.hass.config_entries.async_entries():
            if e.domain in self.RADIO_DOMAINIT:
                h, m = self._host_kelpaa(self._host_merkinnasta(e)), self._mac_avain(getattr(e, "unique_id", None))
                if h and m:
                    macit[h] = m
        try:
            for flow in list(getattr(self.hass.config_entries.flow, "_progress", {}).values()):
                if getattr(flow, "handler", None) in self.RADIO_DOMAINIT:
                    h, m = self._host_kelpaa(getattr(flow, "_host", None)), self._mac_avain(getattr(flow, "unique_id", None))
                    if h and m:
                        macit[h] = m
        except Exception:  # noqa: BLE001  löydöt ovat lisätieto
            pass
        return macit

    def _ilman_vanhoja_osoitteita(self, hostit, tiedot, macit):
        """Pudottaa osoitteen, joka ei vastaa /ha_info:iin ja jonka MAC löytyy toisesta, vastaavasta osoitteesta (sama laite, uusi IP)."""
        elossa = {}
        for h in hostit:
            m = self._mac_avain((tiedot.get(h) or {}).get("mac")) if tiedot.get(h) else None
            if m:
                elossa[m] = h
        return [h for h in hostit if tiedot.get(h) or macit.get(h) not in elossa]

    async def _slzb_tiedot(self, host):
        """GET /ha_info yhdelle hostille; None, jos ei SMLIGHT-laitetta tai ei vastausta."""
        from . import laitehaku

        try:
            return await laitehaku.slzb_ha_info(host)
        except Exception:  # noqa: BLE001
            return None

    async def _slzb_haku(self, tunnetut):
        """SLZB-haku oman /24-aliverkon osoitteista. Virhe ei kaada kartoitusta: palautetaan tyhjä tulos."""
        from . import laitehaku

        tyhja = {"laitteet": [], "skannattu": 0, "aliverkot": []}
        osoitteet = await self._oma_verkko()
        if not osoitteet:
            return tyhja
        try:
            return await laitehaku.hae_slzb(osoitteet, ohita=tuple(tunnetut))
        except Exception as e:  # noqa: BLE001  haku on lisä; osoitteen voi antaa itse
            _LOGGER.debug("Klevra-SLZB-haku epäonnistui: %s", e)
            return tyhja

    async def _slzb_muistiin(self, muisti, host):
        if host not in muisti:
            muisti[host] = await self._slzb_tiedot(host)
        return muisti[host]

    async def _radio_kartoita(self, tiedot):
        from . import laitehaku
        from . import thread as thread_moduuli
        from .radioosoite import on_ip

        annettu = None
        if tiedot.get("host"):
            annettu = self._host_kelpaa(tiedot.get("host"))
            if not annettu:
                raise Hylatty("radio_osoite_ei_kelpaa")
        kaytossa = self._zha_polut()
        await self._nimet_yksilolliset()
        # 🔴 Z-Wave JS:n käyttämää radiota ei koeta (Home 3 16.12.2026): SLZB palvelee yhtä asiakasta, ja Zigbee-koe
        # samaan porttiin katkaisisi Z-Wave-verkon. Rivi näkyy tilalla `zwave_kayttaa`.
        zwave_polut = self._zwave_polut()
        thread_ip = await self._thread_kaytossa()   # 🧵 OTBR:n radio: koe katkaisisi Thread-verkon
        hostit = self._radiohostit(annettu)
        # 📡 HALLINTA 78: SLZB ei aina näy HA:ssa (ei smlight-merkintää eikä zeroconf-löytöä). Kun ehdokkaita ei ole tai käyttäjä
        # painoi «Etsi lähiverkosta» (`etsi`), haetaan kodin /24-aliverkosta kertaluonteisesti (laitehaku.hae_slzb).
        haku = None
        if tiedot.get("etsi") or not hostit:
            # Haku avaa radion portit: käytössä olevat osoitteet jätetään siitä pois ja näytetään suoraan.
            varatut = [h for h in sorted({h for h, _p in [*await self._kaytossa_ip(kaytossa + zwave_polut), *thread_ip]}) if on_ip(h)]
            haku = await self._slzb_haku(list(dict.fromkeys(hostit + varatut)))
            hostit = list(dict.fromkeys(hostit + varatut + [l["host"] for l in haku["laitteet"]]))[:4]
        radiot = []
        smlight = {}
        # 🧹 Vanhat osoitteet (Niko 18.12.2026 klo 18.41): sama laite (MAC) uudessa osoitteessa → vanhaa ei näytetä. Vain kun osoitteita on 2+.
        if len(hostit) > 1:
            import asyncio

            for h_, t_ in zip(hostit, await asyncio.gather(*[self._slzb_tiedot(x) for x in hostit])):
                smlight[h_] = t_
            hostit = self._ilman_vanhoja_osoitteita(hostit, smlight, self._radio_macit())
        # 🔴 Nimi IP:ksi ennen kokeita: Spinel-kokeen yhteydelle on 1 s nimen ratkaisu mukaan lukien (flasher CONNECT_TIMEOUT), ja
        # hitaasti ratkeava .local näytti siltä, ettei radio ole Thread (Niko 23.12.2026).
        ratkaistut = await self._radioosoite()._ratkaise([h for h in hostit if not on_ip(h)]) if any(not on_ip(h) for h in hostit) else {}
        for nimi, ip in ratkaistut.items():
            if nimi in smlight:
                smlight.setdefault(ip, smlight[nimi])
        hostit = list(dict.fromkeys(ratkaistut.get(h, h) for h in hostit))
        kohteet = [h for h in hostit if on_ip(h)]
        kaytossa_ip = await self._kaytossa_ip(kaytossa, kohteet)
        zwave_ip = await self._kaytossa_ip(zwave_polut, kohteet)
        for host in hostit:
            for portti in self.RADIO_PORTIT:
                polku = "socket://%s:%d" % (host, portti)
                rivi = {"host": host, "portti": portti, "polku": polku, "radio": 1 if portti == 6638 else 2}
                if polku in kaytossa or (host, portti) in kaytossa_ip:
                    rivi.update(tila="zha_kayttaa", zigbee=True)
                elif (host, portti) in zwave_ip:
                    rivi.update(tila="zwave_kayttaa", zigbee=False)
                elif (host, portti) in thread_ip or ((await self._ip_osoite(host)), portti) in thread_ip:
                    rivi.update(tila="ei_zigbee", zigbee=False, thread=True, thread_kaytossa=True,
                                thread_nopeus=next(iter(thread_ip.values())))
                elif laitehaku.oma_otbr(await self._slzb_muistiin(smlight, host), portti):
                    # 🧵 Laitteen oma border router: radion porttiin ei oteta yhteyttä. «Ota käyttöön» liittää sen (thread._liita_oma).
                    rivi.update(tila="ei_zigbee", zigbee=False, thread=True, oma_otbr=True, thread_kaytossa=thread_moduuli.muu_otbr(self.hass))
                elif not await self._portti_auki(host, portti):
                    rivi.update(tila="ei_vastaa", zigbee=False)
                    # 🔌 HALLINTA 78: laite vastaa HTTP:llä mutta radion portti on kiinni → radion LAN-tila / socket-palvelin ei ole päällä.
                    # Piiri (CC2652P / EFR32MG21) kerrotaan, jos laite antaa sen /ha_info:ssa tunnuksitta; ei arvausta.
                    if host not in smlight:
                        smlight[host] = await self._slzb_tiedot(host)
                    t = smlight[host]
                    if not t:
                        rivi["ei_tavoitettavissa"] = True   # ei /ha_info-vastausta: vanha osoite tai laite pois päältä
                    if t:
                        rivi["laite_vastaa"] = True
                        if t.get("malli"):
                            rivi["laite_malli"] = t["malli"]
                        piiri = (t.get("piirit") or {}).get(rivi["radio"] - 1)
                        if piiri:
                            rivi["piiri"] = piiri
                else:
                    if host not in smlight:
                        smlight[host] = await self._slzb_tiedot(host)
                    rooli = laitehaku.thread_rooli(smlight[host], portti)
                    # 🧵 Laite kertoo itse radion roolin: Zigbee-koetta ei tehdä Thread-radiolle. Jos rooli on jommallakummalla
                    # radiolla mutta portti ei ole varma, kysytään ensin Spinelillä.
                    th = ("thread", self.RADIO_THREAD_NOPEUDET[0], None) if rooli else None
                    if rooli is None and 2 in ((smlight[host] or {}).get("roolit") or {}).values():
                        th = await self._tunnista_thread(polku)
                    t = None if th else await self._tunnista_radio(polku)
                    if t:
                        rivi.update(tila="zigbee", zigbee=True, radiotyyppi=t[0], nopeus=t[1])
                    else:
                        rivi.update(tila="ei_zigbee", zigbee=False)
                        self._thread_rivi(rivi, th or await self._tunnista_thread(polku))
                radiot.append(rivi)
        # 🔌 1.54.0: USB-tikut (esim. SLZB-07Mg24) samaan listaan.
        for polku, kuvaus in list((await self._zigbee_usb_portit()).items())[:4]:
            rivi = {"host": None, "portti": None, "polku": polku, "usb": True, "kuvaus": kuvaus[:120]}
            if polku in kaytossa:
                rivi.update(tila="zha_kayttaa", zigbee=True)
            else:
                t = await self._tunnista_radio(polku, self.USB_NOPEUDET)
                if t:
                    rivi.update(tila="zigbee", zigbee=True, radiotyyppi=t[0], nopeus=t[1])
                else:
                    rivi.update(tila="ei_zigbee", zigbee=False)
                    self._thread_rivi(rivi, await self._tunnista_thread(polku, self.USB_NOPEUDET))
            radiot.append(rivi)
        zigbee = [r for r in radiot if r.get("tila") == "zigbee"]
        return {
            "hostit": hostit,
            "lahiverkkohaku": haku,  # None = ei haettu; muuten {laitteet, skannattu, aliverkot}
            "radiot": radiot,
            "zha_kaytossa": bool(kaytossa),
            "zha_polut": kaytossa,
            # 🔌 Muut ZHA:n nykyisen laitteen käyttäjät (OTBR, Z-Wave JS …): varoitus ennen Zigbee-siirron vahvistusta.
            "vanhan_kayttajat": await self._vanhan_kayttajat(kaytossa[0] if kaytossa else None),
            # Yksi selvä ehdotus, jos sellainen on. Monta = käyttäjä valitsee.
            "ehdotus": zigbee[0] if len(zigbee) == 1 and not kaytossa else None,
            # 🔁 1.53.0: ZHA käyttää vanhaa radiota, ja toisella laitteella on yksi vapaa Zigbee-radio → vaihtoehdotus.
            "vaihto": self._radiovaihto_ehdotus(radiot, kaytossa),
            "syy": None if radiot else ("radio_anna_osoite" if not hostit else None),
        }

    @staticmethod
    def _radiovaihto_ehdotus(radiot, kaytossa):
        from . import radiovaihto

        return radiovaihto.ehdotus(radiot, kaytossa)

    # ═══ ZIGBEE-RADION VAIHTO (1.53.0, HALLINTA_VERSIO 31) — logiikka radiovaihto.py:ssä ═══

    async def _zha_vaihda_radio(self, tiedot):
        from . import radiovaihto

        polku, tyyppi, nopeus = await self._radio_polku(tiedot)
        await self._nimet_yksilolliset()
        kuvaus = (await self._radiotyypit_async())[tyyppi].description

        async def koe():
            t = await self._tunnista_radio(polku, (nopeus,))
            return bool(t) and t[0] == tyyppi
        try:
            return await radiovaihto.aloita(self.hass, polku, kuvaus, nopeus, self._zha_polut(), koe)
        except radiovaihto.RadioVirhe as e:
            raise Hylatty(str(e)) from None

    # ═══ 📡 RADION OSOITE PYSYY, VAIKKA IP VAIHTUU (radioosoite.py) [Niko 16.12.2026] ═══

    def _radioosoite(self):
        r = self.hass.data.get("klevra_radioosoite")
        if r is None:
            from .radioosoite import RadioOsoite

            r = self.hass.data["klevra_radioosoite"] = RadioOsoite(self.hass)
        return r

    async def _radio_osoite(self, _tiedot):
        """Zigbee- ja Z-Wave-radion polut: IP vai laitteen nimi, toimiiko, saman laitteen varmistettu mDNS-nimi."""
        ro = self._radioosoite()
        return {"radio_osoite": {**await ro.tarkista(korjaa=False), "lukitus": "kesken" if ro.lukitus_kesken() else None,
                                 "lukitustulos": ro.lukitustulos}}

    LUKITUS_ODOTUS_S = 20

    async def _radio_osoite_korjaa(self, tiedot):
        """Katkennut polku saman laitteen uuteen osoitteeseen; `nimeen: true` vaihtaa toimivankin IP:n laitteen nimeen."""
        ro = self._radioosoite()
        if tiedot.get("lukitse") is True:
            # 🔒 Yksi painallus: toimiva nimipolku saman laitteen IP:hen (radioosoite.lukitse).
            # Vaihto kestää minuutteja (verkot tarkistetaan): se jatkuu taustalla, eikä silta odota sitä.
            import asyncio

            ro.lukitustulos = None
            ajo = asyncio.ensure_future(ro.lukitse(pyydetty=True))
            await asyncio.wait({ajo}, timeout=self.LUKITUS_ODOTUS_S)
            tila = await ro.tarkista(korjaa=False)
            return {"radio_osoite": {**tila, "muutokset": ro.lukitustulos or [], "lukitus": "kesken" if ro.lukitus_kesken() else "valmis"}}
        return {"radio_osoite": await ro.tarkista(korjaa=True, ennaltaehkaisy=tiedot.get("nimeen") is True)}

    async def _kaytossa_ip(self, polut, kohteet=()):
        """Käytössä olevat (ip, portti): mDNS-nimellä käytössä oleva soketti tunnistetaan myös IP:stä (ei koeta).
        🔴 Kaksi samannimistä SLZB:tä: nimi voi ratketa toiseen laitteeseen, joten mukana on myös muistetun laitteen osoite.
        `kohteet`: IP:t, joihin ollaan koskemassa (radioosoite.kaytossa)."""
        from .radioosoite import jasenna, on_mdns

        ulos = set()
        for p in polut:
            o = jasenna(p)
            if not o:
                continue
            ulos.add((o[1], o[2]))
            if on_mdns(o[1]):
                ulos |= {(h, o[2]) for h in await self._radioosoite().kaytossa(p, kohteet)}
        return ulos

    # ═══ 🔁 PALAAMATTOMAT ZIGBEE-LAITTEET RADION VAIHDON JÄLKEEN (palaavat.py) [Niko 16.12.2026] ═══

    async def _zigbee_palaamattomat(self, tiedot):
        """Laitteet, jotka eivät ole saatavilla tai joita ei ole kuultu `alkaen` (unix-s) jälkeen."""
        from . import palaavat

        alkaen = tiedot.get("alkaen")
        try:
            alkaen = float(alkaen) if alkaen is not None else None
        except (TypeError, ValueError):
            raise Hylatty("tiedot_ei_kelpaa") from None
        laitteet = palaavat.keraa(self.hass, self._zha())
        rivit = palaavat.palaamattomat(laitteet, alkaen)
        return {"palaamattomat": rivit[:60], "yhteensa": len([l for l in laitteet if not l.get("koordinaattori")])}

    async def _zigbee_maarita_uudelleen(self, tiedot):
        """ZHA:n uudelleenhaastattelu ja -määritys yhdelle laitteelle (HA:n «Reconfigure»)."""
        from . import palaavat

        ieee = palaavat.kelpo_ieee(tiedot.get("ieee"))
        if not ieee:
            raise Hylatty("ieee_ei_kelpaa")
        return {"maaritys": await palaavat.maarita_uudelleen(self._zha(), ieee)}

    async def _zha_vaihto_tila(self, _tiedot):
        from . import radiovaihto

        return {"siirto": radiovaihto.tila(), "zha_polut": self._zha_polut()}

    async def _zha_asenna(self, tiedot):
        """Ajaa ZHA:n lisäyksen läpi annetulle radiolle: käsin syötetty polku, tyyppi, nopeus,
        suositeltu verkko. Palauttaa valmiin merkinnän tai vaiheen, jota ei osattu.

        🛠 1.85.1 (Niko 17.12.2026, Pi 4, HAOS 18.5, SLZB-07Mg24 USB → zha_tuntematon_vaihe):
        · USB-tikulle jatketaan HA:n omaa USB-löytöä (lähde «usb», vaihe «confirm»), jos sellainen on tasan yksi.
        · Käyttäjävirrassa portti valitaan HA:n omasta listasta, jolloin HA tunnistaa radiotyypin ja nopeuden itse;
          «Enter Manually» vain, jos porttia ei listassa ole.
        · Tuntematon vaihe kertoo diagnostiikan (vaihe, laji, valikon valinnat, lomakkeen kenttien nimet; ei arvoja).
        🔴 Uusi verkko tai radion omat asetukset. Ei koskaan vanhan radion nollausta, varmuuskopion palautusta eikä
        koordinaattorin IEEE:n ylikirjoitusta ilman käyttäjää: ne ovat siirron (radiovaihto.py) vaiheita."""
        import asyncio
        import os

        polku, tyyppi, nopeus = await self._radio_polku(tiedot)   # 1.54.0: myös USB-tikku
        kaytossa = self._zha_polut()
        if polku in kaytossa:
            return {"tila": "valmiina", "polku": polku}
        if kaytossa:
            # 🔴 Ei siirretä toisen radion verkkoa automaattisesti: siirto voi
            # pudottaa jo liitetyt laitteet. Päätös kuuluu käyttäjälle.
            raise Hylatty("zha_toinen_radio")
        kuvaus = (await self._radiotyypit_async())[tyyppi].description
        hallinta = self.hass.config_entries.flow
        vaiheet = []
        tulos = None
        if str(polku).startswith("/dev/"):
            try:
                loydot = [f for f in hallinta.async_progress_by_handler("zha")
                          if (f.get("context") or {}).get("source") == "usb"]
            except Exception:  # noqa: BLE001 – vanha HA ilman listaa → käyttäjävirta
                loydot = []
            if len(loydot) == 1:
                vaiheet.append("usb")
                tulos = await hallinta.async_configure(loydot[0]["flow_id"], {})
        if tulos is None:
            tulos = await hallinta.async_init("zha", context={"source": "user"})
        oikea = None
        # 🛠 1.91.3 (Home 1 pikakorjaus): progress-pollaus ei kuluta vaihelaskuria. form_new_network palauttaa progressia
        # kymmeniä kierroksia, kun verkkoa muodostetaan; ennen 16 kierroksen raja katkaisi asennuksen kesken.
        # Progress-odotuksella on oma aikaraja ja kasvava väli (1 s → 3 s).
        vaihelaskuri = 0
        odotus_alkoi = None
        odotusvali = 1.0
        while True:
            laji = str(_arvo(tulos.get("type")))
            vaihe = tulos.get("step_id")
            if laji not in ("progress", "show_progress") or not vaiheet or vaiheet[-1] != (vaihe or laji):
                vaiheet.append(vaihe or laji)   # sama progress-vaihe kirjataan vain kerran
            if laji in ("progress", "show_progress"):
                fid = tulos["flow_id"]
                nyt = time.monotonic()
                if odotus_alkoi is None:
                    odotus_alkoi = nyt
                elif nyt - odotus_alkoi > ZHA_VERKKO_AIKARAJA_S:
                    # 🔴 Keskeytetty flow perutaan ennen kuin uusi yritys on mahdollinen.
                    try:
                        hallinta.async_abort(fid)
                    except Exception:  # noqa: BLE001
                        pass
                    raise Hylatty("zha_verkon_muodostus_aikakatkaisu", {"vaiheet": vaiheet[:20], "odotus_s": int(nyt - odotus_alkoi)})
                await asyncio.sleep(odotusvali)
                odotusvali = min(3.0, odotusvali + 0.5)
                tulos = await hallinta.async_configure(fid)
                continue
            odotus_alkoi, odotusvali = None, 1.0
            vaihelaskuri += 1
            if vaihelaskuri > 16:
                break
            if laji == "create_entry":
                return {"tila": "asennettu", "polku": polku, "radiotyyppi": tyyppi, "vaiheet": vaiheet}
            if laji == "abort":
                raise Hylatty("zha_" + str(tulos.get("reason") or "keskeytyi")[:40], {"vaiheet": vaiheet})
            fid = tulos["flow_id"]
            if laji == "progress_done" or laji == "show_progress_done":
                tulos = await hallinta.async_configure(fid)
                continue
            if laji == "menu":
                valinnat = list(tulos.get("menu_options") or [])
                for toive in ("setup_strategy_recommended", "reuse_settings", "form_initial_network", "form_new_network"):
                    if toive in valinnat:
                        tulos = await hallinta.async_configure(fid, {"next_step_id": toive})
                        break
                else:
                    _zha_tuntematon(hallinta, fid, tulos, laji, vaiheet)
                continue
            if laji == "form":
                if tulos.get("errors"):
                    hallinta.async_abort(fid)
                    raise Hylatty("radio_ei_vastaa" if vaihe == "manual_port_config" else "zha_virhe",
                                  {"vaiheet": vaiheet, "zha_virheet": [str(k) for k in (tulos.get("errors") or {})][:10]})
                if vaihe == "choose_serial_port":
                    if oikea is None:
                        oikea = await self.hass.async_add_executor_job(os.path.realpath, polku)
                    portit = _zha_valinnat(tulos, "path")
                    sopiva = [p for p in portit if p != "Enter Manually" and str(p).split(" - ")[0] in (oikea, polku)]
                    tulos = await hallinta.async_configure(fid, {"path": sopiva[0] if len(sopiva) == 1 else "Enter Manually"})
                elif vaihe == "manual_pick_radio_type":
                    tulos = await hallinta.async_configure(fid, {"radio_type": kuvaus})
                elif vaihe == "manual_port_config":
                    tulos = await hallinta.async_configure(fid, {"path": polku, "baudrate": nopeus, "flow_control": "none"})
                elif vaihe in ("verify_radio", "confirm"):
                    tulos = await hallinta.async_configure(fid, {})
                else:
                    _zha_tuntematon(hallinta, fid, tulos, laji, vaiheet)
                continue
            _zha_tuntematon(hallinta, fid, tulos, laji, vaiheet)
        _zha_tuntematon(hallinta, tulos.get("flow_id"), tulos or {}, "liian_monta_vaihetta", vaiheet)

    # ═══ VAIHE 2: HACS ═══════════════════════════════════════════════════════
    #
    # 🔴 HACS:llä ei ole palvelukutsuja, vain websocket-komennot, joita sen oma
    # käyttöliittymä käyttää. Teemme saman kuin ne: `hass.data["hacs"]`,
    # `async_register_repository`, `async_download_repository`. Nämä ovat HACSin
    # sisäisiä, joten jokainen kutsu on suojattu ja virhe palautetaan sanoin.

    # 🛒 1.85.0 (HALLINTA 64, Home 1 17.12.2026): HA 2026.11:stä HACS on sisäänrakennettu integraatio `marketplace`, eikä
    # custom-HACSia voi asentaa (BLOCKED_CUSTOM_INTEGRATIONS). Marketplace EI kirjoita `hass.data["hacs"]`:aan: hallinta on
    # `config_entry.runtime_data` (MarketplaceManager, home-assistant/core components/marketplace/__init__.py). Sen rajapinta
    # on HACSin kaltainen: `repositories.get_by_full_name`, `async_register_repository`, `update_repository`,
    # `data.async_write`; lataus on `async_install_repository` (websocket/repository.py `marketplace/repository/install`).
    # Vanha HACS-polku säilyy: jos `hass.data["hacs"]` on olemassa, käytetään sitä.
    def _hacs_lahde(self):
        """(laji, olio): ("hacs", HACS) · ("marketplace", MarketplaceManager) · (None, None)."""
        hacs = (getattr(self.hass, "data", None) or {}).get("hacs")
        if hacs is not None:
            return "hacs", hacs
        try:
            ce = self.hass.config_entries
            lataa = getattr(ce, "async_loaded_entries", None)
            merkinnat = lataa("marketplace") if lataa else [e for e in ce.async_entries("marketplace")
                                                             if str(getattr(e, "state", "")).endswith("loaded")]
        except Exception:  # noqa: BLE001  ei Marketplacea (vanha HA) = ei lähdettä
            merkinnat = []
        for e in merkinnat or []:
            mp = getattr(e, "runtime_data", None)
            if mp is not None and hasattr(mp, "repositories"):
                return "marketplace", mp
        return None, None

    def _hacs(self):
        _laji, hacs = self._hacs_lahde()
        if hacs is None:
            raise Hylatty("hacs_puuttuu")
        return hacs

    @staticmethod
    def _hacs_repo(hacs, nimi):
        # 🔁 Oma repo löytyy kummallakin nimellä (siirto R7media-organisaatioon): HACS rekisteröi sen siihen nimeen, jolla se
        # lisättiin, ja päivittää nimen vasta kun se on nähnyt uudelleenohjauksen.
        nimet = OMAT_REPOT if str(nimi).lower() in OMAT_REPOT_PIENET else (nimi,)
        for n in nimet:
            try:
                r = hacs.repositories.get_by_full_name(n)
            except Exception:  # noqa: BLE001  ei löydy = None, sama kuin HACSilla
                r = None
            if r is not None:
                return r
        return None

    def _asennettu_manifestiversio(self, domain):
        """HACS ei tunne haarasta tai commitista asennetun integraation versiota: levyn manifest.json on silloin ainoa tosi lähde."""
        try:
            with open(self.hass.config.path("custom_components", domain, "manifest.json"), encoding="utf-8") as f:
                versio = json.load(f).get("version")
        except (OSError, ValueError, AttributeError):
            return None
        return versio[:40] if isinstance(versio, str) and versio.strip() else None

    async def _hacs_tila(self, _tiedot):
        laji, hacs = self._hacs_lahde()
        repot = []
        for nimi, domain in [*HACS_KATALOGI.items(), HACS_OMA]:
            r = self._hacs_repo(hacs, nimi) if hacs is not None else None
            d = getattr(r, "data", None)
            ladattu = bool(getattr(d, "installed", False))
            versio = getattr(d, "installed_version", None)
            if ladattu and not versio:
                versio = await self.hass.async_add_executor_job(self._asennettu_manifestiversio, domain)
            repot.append({
                "repo": nimi,   # sama nimi kuin pyynnön luettelossa: palvelin ja sovellus tunnistavat oman repon kummalla nimellä tahansa
                "domain": domain,
                "ladattu": ladattu,
                "versio": versio,
                "uusin": getattr(d, "last_version", None),
                # Ladattu mutta ei vielä ladattu Home Assistantiin = uudelleenkäynnistys puuttuu.
                "kaytossa": domain in set(getattr(self.hass.config, "components", set()) or set())
                or bool(self.hass.config_entries.async_entries(domain)),
            })
        tulos = {"hacs": hacs is not None, "lahde": laji, "repot": repot}
        if laji == "marketplace":
            tulos["marketplace_hyvaksytty"] = self._marketplace_hyvaksytty(hacs)
        return tulos

    @staticmethod
    def _marketplace_hyvaksytty(mp):
        """Onko joku HA:n ylläpitäjä hyväksynyt Marketplacen varoituksen. Marketplacen oma paneeli vaatii sen ennen latausta
        (`requires_accepted_warning`), joten Klevra ei ohita sitä: varoitus hyväksytään kerran HA:n Marketplace-paneelissa."""
        try:
            return bool(mp.warning_acceptances)
        except Exception:  # noqa: BLE001  ei tiedossa = ei hyväksytty
            return False

    async def _hacs_lataa(self, tiedot):
        nimi = str(tiedot.get("repo") or "")
        oma = nimi.lower() in OMAT_REPOT_PIENET
        if nimi not in HACS_KATALOGI and not oma:
            raise Hylatty("repo_ei_luettelossa")
        laji, hacs = self._hacs_lahde()
        if hacs is None:
            raise Hylatty("hacs_puuttuu")
        if laji == "marketplace":
            if getattr(getattr(hacs, "system", None), "disabled", False):
                raise Hylatty("marketplace_pois_kaytosta")
            if not self._marketplace_hyvaksytty(hacs):
                raise Hylatty("marketplace_varoitus")
        r = self._hacs_repo(hacs, nimi)
        if r is None:
            await hacs.async_register_repository(repository_full_name=nimi, category="integration")
            r = self._hacs_repo(hacs, nimi)
        if r is None:
            raise Hylatty("hacs_ei_loytanyt")
        # 🔄 1.30.1: HACSin välimuisti voi olla tuntien vanha. Haetaan julkaisut ensin, jotta latautuu uusin.
        paivita = getattr(r, "update_repository", None)
        if paivita is not None:
            try:
                await paivita(ignore_issues=True, force=True)
            except Exception:  # noqa: BLE001  lataus yrittää silti; HACS hakee itse tarvittaessa
                pass
        if laji == "marketplace":
            await self._marketplace_asenna(r)
        else:
            lataa = getattr(r, "async_download_repository", None) or getattr(r, "async_install", None)
            if lataa is None:
                raise Hylatty("hacs_versio_ei_tuettu")
            await lataa()
            try:
                await hacs.data.async_write()
            except Exception:  # noqa: BLE001  HACSin oma tallennus; lataus on jo levyllä
                pass
        d = getattr(r, "data", None)
        return {"ladattu": nimi, "domain": HACS_OMA[1] if oma else HACS_KATALOGI[nimi], "vaatii_uudelleenkaynnistyksen": True,
                "versio": getattr(d, "installed_version", None), "uusin": getattr(d, "last_version", None)}

    # ── 💧 LK-VAIHTO (HALLINTA 91, Home 1 19.12.2026, Nikon pyyntö «poistaisi vanhan ja asentaisi uuden») ────────────────────
    # Sama domain lksystems kahdesta reposta. HACSin poisto (websocket hacs/repository/remove → repository.uninstall) poistaa vain
    # custom_components/lksystems-kansion, HACSin oman store-tiedoston ja HACSin OMAN laitteen; integraation config entryä se ei koske
    # (HACSin lähde: repositories/base.py uninstall, async_remove_entity_device), joten myLK-tunnukset ja entiteetit säilyvät.
    # Marketplacen poistoa ei ole luettu lähteestä: jos repo-oliolla ei ole `uninstall`ia, hylätään ENNEN kuin mitään muutetaan.
    LK_VANHA = "angoyd/ha-lksystems"
    LK_HAARA = "R7media/klevra-lksystems"
    LK_DOMAIN = "lksystems"
    LK_VARMISTUKSIA = 3

    @staticmethod
    def _asennettu(r):
        return bool(getattr(getattr(r, "data", None), "installed", False))

    @staticmethod
    def _kopioi_kansio(lahde, kohde):
        import shutil

        shutil.copytree(lahde, kohde)

    @staticmethod
    def _palauta_kansio(varmistus, kansio):
        import shutil

        shutil.rmtree(kansio, ignore_errors=True)
        shutil.copytree(varmistus, kansio)

    @staticmethod
    def _siivoa_varmistukset(juuri, pidetaan):
        import os
        import shutil

        try:
            vanhat = sorted(n for n in os.listdir(juuri) if n.startswith("lksystems-"))
        except OSError:
            return
        for n in vanhat[:-pidetaan] if len(vanhat) > pidetaan else []:
            shutil.rmtree(os.path.join(juuri, n), ignore_errors=True)

    async def _lataa_repo(self, laji, hacs, r):
        if laji == "marketplace":
            await self._marketplace_asenna(r)
            return
        lataa = getattr(r, "async_download_repository", None) or getattr(r, "async_install", None)
        if lataa is None:
            raise Hylatty("hacs_versio_ei_tuettu")
        await lataa()

    async def _lk_vaihda(self, _tiedot):
        import os

        laji, hacs = self._hacs_lahde()
        if hacs is None:
            raise Hylatty("hacs_puuttuu")
        if laji == "marketplace":
            if getattr(getattr(hacs, "system", None), "disabled", False):
                raise Hylatty("marketplace_pois_kaytosta")
            if not self._marketplace_hyvaksytty(hacs):
                raise Hylatty("marketplace_varoitus")
        vanha = self._hacs_repo(hacs, self.LK_VANHA)
        if vanha is None or not self._asennettu(vanha):
            raise Hylatty("lk_vanha_ei_asennettu")
        haara = self._hacs_repo(hacs, self.LK_HAARA)
        if haara is not None and self._asennettu(haara):
            raise Hylatty("lk_haara_jo_asennettu")
        poista = getattr(vanha, "uninstall", None)
        if poista is None:
            raise Hylatty("lk_vaihto_ei_tuettu")
        kansio = self.hass.config.path("custom_components", self.LK_DOMAIN)
        if not os.path.isdir(kansio):
            raise Hylatty("lk_kansio_puuttuu")
        # 1) Haara tunnetuksi ENNEN poistoa: rekisteröinnin virhe ei jätä kotia ilman LK:ta.
        if haara is None:
            await hacs.async_register_repository(repository_full_name=self.LK_HAARA, category="integration")
            haara = self._hacs_repo(hacs, self.LK_HAARA)
        if haara is None:
            raise Hylatty("hacs_ei_loytanyt")
        paivita = getattr(haara, "update_repository", None)
        if paivita is not None:
            try:
                await paivita(ignore_issues=True, force=True)
            except Exception:  # noqa: BLE001  lataus yrittää silti
                pass
        # 2) Varmuuskopio (vain tiedostot; ei tunnuksia: myLK-tunnukset ovat config entryssä, eivät kansiossa).
        juuri = self.hass.config.path(".klevra_varmistus")
        varmistus = os.path.join(juuri, "lksystems-" + time.strftime("%Y%m%d-%H%M%S"))
        await self.hass.async_add_executor_job(self._kopioi_kansio, kansio, varmistus)
        # 3) Vanha pois HACSin omalla poistolla, 4) haara tilalle. 5) Mikä tahansa virhe → palautus.
        try:
            await poista()
            await self._lataa_repo(laji, hacs, haara)
            if not os.path.isfile(os.path.join(kansio, "manifest.json")):
                raise RuntimeError("haara_ei_levylla")
        except Exception as e:  # noqa: BLE001  fail-safe: koti ei jää ilman LK:ta
            _LOGGER.warning("Klevra lk_vaihda: haaran lataus epäonnistui (%s), palautetaan", type(e).__name__)
            await self.hass.async_add_executor_job(self._palauta_kansio, varmistus, kansio)
            merkinta = False
            try:
                if not self._asennettu(vanha):
                    await self._lataa_repo(laji, hacs, vanha)
                merkinta = self._asennettu(vanha)
            except Exception:  # noqa: BLE001  tiedostot on jo palautettu varmuuskopiosta
                merkinta = False
            raise Hylatty("lk_vaihto_palautettu", {"virhe": type(e).__name__, "hacs_merkinta_palautettu": merkinta,
                                                   "varmistus": os.path.basename(varmistus)}) from e
        try:
            await hacs.data.async_write()
        except Exception:  # noqa: BLE001  HACSin oma tallennus; tiedostot ovat jo levyllä
            pass
        await self.hass.async_add_executor_job(self._siivoa_varmistukset, juuri, self.LK_VARMISTUKSIA)
        d = getattr(haara, "data", None)
        return {"vaihdettu": True, "domain": self.LK_DOMAIN, "repo": self.LK_HAARA, "vaatii_uudelleenkaynnistyksen": True,
                "versio": getattr(d, "installed_version", None), "varmistus": os.path.basename(varmistus)}

    async def _lk_diagnoosi(self, _tiedot):
        """🩺 LK Systems -kirjautumisen rakenne ilman arvoja (lkdiagnoosi.py). Tunnukset luetaan kodin lksystems-entrystä eivätkä
        lähde kodista; tulos sisältää vain tilakoodit, avainten nimet ja tokenin muodon.
        Vaihe A (Home 4 18.12.2026): lisäksi 401:n problem+json (peitetty), JWT:n header/claimit ilman allekirjoitusta ja
        vertailukokeet samalla tokenilla (api-version 2, ilman User-Agentia, polku auth/user) → vain HTTP-koodit."""
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        from .lkdiagnoosi import (KOKEET, KULUTUS_BUDJETTI_S, NOVA_BUDJETTI_S, sarja_mittauksista, LK_OTSAKKEET, LK_PERUSOSOITE, NOVA_HOSTIT, NOVA_KETJU, NOVA_KOKEET, RAKENNEKOE, koe_otsakkeet, kohde_id, laajenna, merkitse_kayttajavirhe, tarkenna_tulkinta,
                                  nova_polku, rakenne_muoto, rakenne_polku, tiivista, userid_tokenista)

        merkinnat = [e for e in self.hass.config_entries.async_entries("lksystems")]
        if not merkinnat:
            raise Hylatty("lksystems_puuttuu")
        data = merkinnat[0].data or {}
        tunnus, salasana = data.get("username"), data.get("password")
        if not tunnus or not salasana:
            raise Hylatty("lksystems_tunnukset_puuttuvat")
        istunto = async_get_clientsession(self.hass)
        import aiohttp

        aika = aiohttp.ClientTimeout(total=20)
        login_status, login_data, k_status, k_data, token, kokeet = None, None, None, None, None, {}
        rakenne = None
        nova = {}
        kulutus = {}
        kayttaja_virhe, kayttaja_kesto = None, None
        vaihe, alku = "kirjautuminen", time.monotonic()
        try:
            async with istunto.post(LK_PERUSOSOITE + "auth/auth/login", json={"email": tunnus, "password": salasana},
                                    headers=LK_OTSAKKEET, timeout=aika) as r:
                login_status = r.status
                try:
                    login_data = await r.json(content_type=None)
                except Exception:  # noqa: BLE001  ei JSONia: rakenne kertoo sen (avaimet = None)
                    login_data = None
            token = login_data.get("accessToken") if isinstance(login_data, dict) else None
            if login_status == 200:
                vaihe = "kayttaja"
                otsakkeet = {**LK_OTSAKKEET, "authorization": f"Bearer {token}"}
                # LK:n käyttäjähaku voi jäädä vastaamatta, vaikka kirjautuminen toimii: se ei saa kaataa nova- ja kulutuskokeita,
                # jotka tarvitsevat vain tokenin (userid tokenin claimista).
                try:
                    async with istunto.get(LK_PERUSOSOITE + "auth/auth/user", headers=otsakkeet, timeout=aika) as r:
                        k_status = r.status
                        try:
                            k_data = await r.json(content_type=None)
                        except Exception:  # noqa: BLE001
                            k_data = None
                except (asyncio.TimeoutError, aiohttp.ClientError) as e:
                    kayttaja_virhe, kayttaja_kesto = type(e).__name__, int(time.monotonic() - alku)
                # 🔬 Vertailukokeet vain, kun käyttäjäpyyntö hylättiin: kukin kertoo, muuttaako yksi ero vastauksen.
                # Vastaamattomalle palvelimelle ei tehdä lisäkokeita samaan osoitteeseen (jokainen odottaisi oman aikarajansa).
                if k_status != 200 and token and not kayttaja_virhe:
                    for nimi, polku, muutos in KOKEET:
                        try:
                            async with istunto.get(LK_PERUSOSOITE + polku, headers=koe_otsakkeet(otsakkeet, muutos), timeout=aika) as r:
                                kokeet[nimi] = r.status
                        except Exception:  # noqa: BLE001  yksittäinen koe ei kaada diagnoosia; None = ei vastausta
                            kokeet[nimi] = None
                # 🔬 Vaihe B (Home 1 19.12.2026): kelpaako token palvelukutsuun tokenin claimin userid:llä (Klevran LK-haaran varapolku).
                uid = userid_tokenista(token) if k_status != 200 and token and not kayttaja_virhe else None
                if uid:
                    try:
                        async with istunto.get(LK_PERUSOSOITE + rakenne_polku(uid[1]), headers=otsakkeet, timeout=aika) as r:
                            kokeet[RAKENNEKOE] = r.status
                            # 🔬 Vaihe C: vastauksen muoto (ei arvoja), jotta tyhjä lista ja väärä Content-Type erottuvat.
                            try:
                                rd, ok = await r.json(content_type=None), True
                            except Exception:  # noqa: BLE001  ei JSONia
                                rd, ok = None, False
                            rakenne = rakenne_muoto(r.content_type, rd, ok)
                            rd = None
                    except Exception:  # noqa: BLE001  None = ei vastausta
                        kokeet[RAKENNEKOE] = None
                    finally:
                        uid = None
                # 🔬 Vaihe D: uuden alustan (nova) kokeet samalla tokenilla. Vain HTTP-koodit ja rakenteen muoto.
                if token:
                    vaihe = "nova"
                    nuid = userid_tokenista(token)
                    hostit, nova_aika = dict(NOVA_HOSTIT), aiohttp.ClientTimeout(total=8)
                    kohde = None
                    nova_sarja = None
                    nova_alku = time.monotonic()
                    for etuliite, koe, polku, muutos, on_rakenne in NOVA_KOKEET + NOVA_KETJU:
                        if time.monotonic() - nova_alku > NOVA_BUDJETTI_S:
                            kokeet["nova_keskeytetty"] = 1   # aikabudjetti täynnä: loput kokeet jätetty tekemättä
                            break
                        osoite, nimi = hostit[etuliite], f"{etuliite}_{koe}"
                        p = nova_polku(polku, nuid[1] if nuid else None, kohde)
                        if p is None:
                            continue
                        try:
                            async with istunto.get(osoite + p, headers=koe_otsakkeet(otsakkeet, muutos), timeout=nova_aika) as r:
                                kokeet[nimi] = r.status
                                if on_rakenne:
                                    try:
                                        rd, ok = await r.json(content_type=None), True
                                    except Exception:  # noqa: BLE001  ei JSONia
                                        rd, ok = None, False
                                    nova[nimi] = rakenne_muoto(r.content_type, rd, ok)
                                    # 🔬 Vaihe E: ensimmäinen kohdelista antaa ketjukokeiden {kohde}:n (vain polkuun).
                                    if kohde is None and r.status == 200 and koe.startswith("realestates"):
                                        kohde = kohde_id(rd)
                                    if nova_sarja is None and r.status == 200 and nimi == "novacache_kohde_measurements":
                                        nova_sarja = sarja_mittauksista(rd)
                                    rd = None
                        except Exception:  # noqa: BLE001  yksittäinen koe ei kaada diagnoosia; None = ei vastausta
                            kokeet[nimi] = None
                    kokeet["nova_kohde_id_loytyi"] = 1 if kohde else 0
                    nuid = p = kohde = None
                # 💧 Vaihe F (Home 1 21.12.2026): kulutuksen ja mittauksen MUOTO ensimmäiselle Cubic Secure -laitteelle (ei arvoja, sarjanumero vain polkuun).
                if token:
                    try:
                        kulutus = await asyncio.wait_for(
                            self._lk_kulutuskokeet(istunto, aiohttp, otsakkeet, hostit_kulutus=dict(NOVA_HOSTIT), sarja_ennalta=nova_sarja), KULUTUS_BUDJETTI_S)
                    except asyncio.TimeoutError:
                        kulutus = {"keskeytetty": True}
        except Exception as e:  # noqa: BLE001  verkkovirhe: vain luokan nimi, ei osoitetta eikä tunnuksia
            return {"lk": tarkenna_tulkinta({**laajenna(tiivista(login_status, login_data, k_status, k_data), token, k_status, k_data, kokeet),
                                             "rakenne": rakenne, "nova": nova or None, "kulutus": kulutus or None, "verkkovirhe": type(e).__name__,
                                             "verkkovirhe_vaihe": vaihe, "kesto_s": int(time.monotonic() - alku)})}
        finally:
            tunnus = salasana = None
        tulos = laajenna(tiivista(login_status, login_data, k_status, k_data), token, k_status, k_data, kokeet)
        tulos["rakenne"] = rakenne
        tulos["nova"] = nova or None
        tulos["kulutus"] = kulutus or None
        tarkenna_tulkinta(tulos)
        if kayttaja_virhe:
            merkitse_kayttajavirhe(tulos, kayttaja_virhe, kayttaja_kesto)
        token = login_data = None
        return {"lk": tulos}

    async def _lk_kulutuskokeet(self, istunto, aiohttp, otsakkeet, hostit_kulutus, sarja_ennalta=None):
        """💧 LK-kulutuksen muotokokeet (lkdiagnoosi.kulutus_kokeet): vain GET, vain muoto (kulutus_muoto). Sarjanumero luetaan kodin lksystems-
        koordinaattorista ja menee vain polkuun. Yksikin koe voi epäonnistua ilman, että muut kaatuvat."""
        import time as _t

        from .lkdiagnoosi import LK_PERUSOSOITE, NOVA_CONTROL_OSOITE, koe_otsakkeet, kulutus_kokeet, kulutus_muoto, _MYLK

        sarja = None
        try:
            for koord in (self.hass.data.get("lksystems") or {}).values():
                laitteet = ((getattr(koord, "data", None) or {}).get("cubic_devices")) or {}
                for tunniste, d in laitteet.items():
                    # Cubic Secure: mittauksessa on venttiilin tila (Detectorissa ei ole venttiiliä eikä vesimittaria).
                    mitt = d.get("last_measurement") if isinstance(d, dict) else None
                    if isinstance(tunniste, str) and tunniste and isinstance(mitt, dict) and "valveState" in mitt:
                        sarja = tunniste
                        break
                if sarja:
                    break
        except Exception:  # noqa: BLE001
            sarja = None
        if not sarja and sarja_ennalta:
            sarja = sarja_ennalta   # integraatio ei käynnissä: tunniste kohteen mittauslistasta (novacache)
        if not sarja:
            return {"sarja_puuttuu": True}
        osoitteet = {"novacache": hostit_kulutus["novacache"], "novacontrol": NOVA_CONTROL_OSOITE, "link2": LK_PERUSOSOITE}
        aika = aiohttp.ClientTimeout(total=8)
        ulos = {}
        for nimi, isanta, polku, parametrit in kulutus_kokeet(sarja, _t.time()):
            try:
                async with istunto.get(osoitteet[isanta] + polku, params=parametrit or None, headers=koe_otsakkeet(otsakkeet, _MYLK), timeout=aika) as r:
                    try:
                        rd, ok = await r.json(content_type=None), True
                    except Exception:  # noqa: BLE001  ei JSONia
                        rd, ok = None, False
                    ulos[nimi] = {"status": r.status, "muoto": kulutus_muoto(r.content_type, rd, ok)}
                    rd = None
            except Exception:  # noqa: BLE001  None = ei vastausta
                ulos[nimi] = {"status": None, "muoto": None}
        sarja = None
        return ulos

    async def _marketplace_hyvaksy(self, tiedot):
        """🛒 Marketplacen varoituksen hyväksyntä (Home 1 17.12.2026): omistaja on lukenut varoituksen kokonaan suomeksi
        sovelluksessa ja painanut erillistä «Hyväksyn»-nappia. Palvelin sallii toiminnon vain omistajalle ja Hallinnoijalle ja
        kirjaa muutoslokiin. Täällä vain kirjataan hyväksyntä HA:n omistajakäyttäjälle (sama kuin `marketplace/warning/accept`)."""
        if tiedot.get("hyvaksyn") is not True:
            raise Hylatty("hyvaksynta_puuttuu")
        laji, mp = self._hacs_lahde()
        if laji != "marketplace":
            raise Hylatty("marketplace_puuttuu")
        omistaja = await self.hass.auth.async_get_owner()
        if omistaja is None:
            raise Hylatty("omistaja_puuttuu")
        hyvaksy = getattr(mp, "async_accept_warning", None)
        if hyvaksy is None:
            raise Hylatty("hacs_versio_ei_tuettu")
        hyvaksy(omistaja.id)
        return {"hyvaksytty": self._marketplace_hyvaksytty(mp), "kayttaja": getattr(omistaja, "name", None)}

    async def _marketplace_asenna(self, r):
        """Sama kuin Marketplacen paneelin «Lataa»: `async_install_repository` (tallentaa tilan itse) ja ensimmäisen latauksen
        signaali, jolla Marketplace lisää repon päivitysentiteetin."""
        asenna = getattr(r, "async_install_repository", None)
        if asenna is None:
            raise Hylatty("hacs_versio_ei_tuettu")
        d = getattr(r, "data", None)
        oli = bool(getattr(d, "installed", False))
        try:
            await asenna()
        finally:
            if not oli and bool(getattr(getattr(r, "data", None), "installed", False)):
                try:
                    from homeassistant.components.marketplace.const import SIGNAL_REPOSITORY_INSTALLED
                    from homeassistant.helpers.dispatcher import async_dispatcher_send

                    async_dispatcher_send(self.hass, SIGNAL_REPOSITORY_INSTALLED, r)
                except Exception:  # noqa: BLE001  signaali on lisä: lataus on jo levyllä
                    pass

    # ═══ 🔄 ITSEPÄIVITYS ILMAN HACSIA (HALLINTA 65, 1.86.0; Home 1 17.12.2026). Ks. itsepaivitys.py. ═══

    def _itse_polut(self):
        from pathlib import Path

        return Path(self.hass.config.path("custom_components")), Path(self.hass.config.path(".klevra_paivitys"))

    async def _itsepaivita(self, tiedot, kaynnista=None, esteet=None):
        """{versio, sha256} → lataa Klevran julkaisun liitteen, tarkistaa, vaihtaa ja käynnistää HA:n uudelleen (5 s).

        🔴 Vuoroa odotetaan ENNEN tiedostojen vaihtoa. Vaihdetut tiedostot vanhan koodin alla ovat keskeneräinen tila, joten vaihdon jälkeen
        käynnistetään heti. Odottava päivitys ei vastaa onnistuneena: mitään ei ole vielä vaihdettu
        eikä käynnistetty. Hälytys, palo ja vuoto lykkäävät vaihtoa ilman ylärajaa."""
        from . import paivitystulos as PT

        tulokset = self._paivitystulokset()
        if not tulokset.alku(PT.ITSE, None, tiedot.get("versio"), time.time()):
            raise Hylatty("asennus_kaynnissa")
        taustalla = []
        try:
            return await self._itsepaivita_nyt(tiedot, kaynnista, esteet, tulokset, taustalla)
        finally:
            if not taustalla:
                tulokset.unohda(PT.ITSE)

    async def _itsepaivita_nyt(self, tiedot, kaynnista, esteet, tulokset, taustalla):
        from . import itsepaivitys as I
        from . import paivitysjono as J
        from . import paivitystulos as PT
        from .const import LISAOSA_VERSIO

        try:
            versio, sha = I.tarkista_pyynto(tiedot.get("versio"), tiedot.get("sha256"), LISAOSA_VERSIO)
        except I.EiKelpaa as e:
            raise Hylatty(str(e)) from None
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        try:
            data = None
            viimeinen_status = None
            # 🔁 Repon siirto: uusi osoite ensin, vanha toisena (I.urlit). Vain osoitteen 404/verkkovirhe siirtää seuraavaan;
            # paketin aitous varmistetaan SHA256:lla, ei osoitteella.
            for osoite in I.urlit(versio):
                try:
                    async with async_get_clientsession(self.hass).get(osoite, timeout=120) as r:
                        if r.status != 200:
                            viimeinen_status = r.status
                            continue
                        # Ilmoitettu koko tarkistetaan ennen lukua (raja myös luettaessa: otsake voi puuttua tai valehdella).
                        if (r.content_length or 0) > I.MAX_TAVUA:
                            raise I.EiKelpaa("paketti_liian_suuri")
                        # 🔴 Luetaan loppuun asti (I.lue_kokonaan), ei read(n): se antoi vain ensimmäisen palan (#702).
                        data = await I.lue_kokonaan(r.content)
                        break
                except (I.EiKelpaa, Hylatty):
                    raise
                except Exception:  # noqa: BLE001 – verkko: kokeillaan seuraavaa osoitetta
                    viimeinen_status = viimeinen_status or "verkko"
                    continue
            if data is None:
                _LOGGER.warning("Klevran itsepäivitys %s: paketti_ei_saatavilla (%s)", versio, viimeinen_status)
                raise Hylatty("paketti_ei_saatavilla", {"status": viimeinen_status} if isinstance(viimeinen_status, int) else None)
        except Hylatty:
            raise
        except I.EiKelpaa as e:
            _LOGGER.warning("Klevran itsepäivitys %s: %s", versio, e)
            raise Hylatty(str(e)) from None
        except Exception:  # noqa: BLE001 – verkko
            _LOGGER.warning("Klevran itsepäivitys %s: paketti_ei_saatavilla (verkko)", versio)
            raise Hylatty("paketti_ei_saatavilla") from None
        cc, tyo = self._itse_polut()

        def tee():
            I.tarkista_tiiviste(data, sha)
            uusi = I.pura(data, tyo / "uusi")
            I.tarkista_paketti(uusi, versio)
            I.tuontitesti(uusi.parent)
            return uusi

        try:
            uusi = await self.hass.async_add_executor_job(tee)
        except I.EiKelpaa as e:
            # Lokiin vain syykoodi ja versio (ei tiedostosisältöä eikä tunnuksia), jotta HA:n loki ei ole hiljaa.
            _LOGGER.warning("Klevran itsepäivitys %s hylättiin: %s", versio, e)
            raise Hylatty(str(e)) from None
        jono = J.jono(self.hass, self)

        def vaihda():
            I.kirjoita_merkki(tyo, versio, LISAOSA_VERSIO)
            I.vaihda(cc, uusi, tyo)

        async def vaihda_ja_kaynnista():
            J.varaa_kaynnistys(self.hass)                 # uusi asennus ei ala vaihdon ja käynnistyksen välissä
            try:
                await self.hass.async_add_executor_job(vaihda)
            except BaseException:
                J.varaa_kaynnistys(self.hass, False)
                raise
            # 🌙 `kaynnista`: automaattipäivityksen oma käynnistys, joka tarkistaa esteet uudelleen ennen HA:n uudelleenkäynnistystä.
            if kaynnista is not None:
                kaynnista()
                return {"kaynnistyy_s": 5}
            return self._kaynnista_heti()

        async def vuorollaan():
            alku = time.monotonic()
            try:
                async with jono.lukko:
                    while vuoro := await J.odota_vuoroa(self.hass, tulokset, PT.ITSE):
                        if not J.halytykset(self.hass, alku):
                            break
                        await J.virkista(self.hass)                 # aiemman vaihdon merkki, jos sellainen on
                        await asyncio.sleep(J.ODOTUS_VALI_S)         # varma hälytys lykkää ilman ylärajaa, ja vuoro tarkistetaan sen jälkeen uudelleen
                    if vuoro:
                        await vaihda_ja_kaynnista()
                    else:
                        _LOGGER.warning("Klevran itsepäivitystä %s ei tehty: toinen asennus on yhä kesken", versio)
            except Exception as e:  # noqa: BLE001 — vaihto palauttaa itse vanhan version (I.vaihda)
                _LOGGER.warning("Klevran itsepäivitys %s ei onnistunut (%s)", versio, type(e).__name__)
            finally:
                tulokset.unohda(PT.ITSE)

        muut = (esteet() if esteet is not None else []) + await self._muut_asennukset(tulokset, PT.ITSE)
        halyttaa = J.halytykset(self.hass)
        if not muut and not halyttaa and not jono.lukko.locked() and not J.kaynnistyy(self.hass):
            return {"paivitetty": versio, "edellinen": LISAOSA_VERSIO, **await vaihda_ja_kaynnista()}
        # Automaattipäivitys ei jää odottamaan: se yrittää seuraavalla kierroksellaan uudelleen.
        if kaynnista is not None:
            raise Hylatty("asennus_kaynnissa", {"odottaa": halyttaa + muut})
        taustalla.append(self._tausta(vuorollaan(), "klevra_itsepaivitys"))
        # Ei syykoodia, jotta sovellus näyttää viestin (kuten _kaynnista_uudelleen).
        raja, viesti = J.halytysviesti(self.hass, "Klevra päivittyy") if halyttaa else (
            J.ODOTUS_MAX_S, "Toinen päivitys on kesken. Klevra päivittyy, kun se on valmis.")
        raise Hylatty("", {"odottaa": halyttaa + muut, "odottaa_max_s": raja, "viesti": viesti})

    async def _muut_asennukset(self, tulokset, oma=None):
        from . import paivitysjono as J

        try:
            return await J.kesken(self.hass, tulokset, oma)
        except Exception as e:  # noqa: BLE001 — tarkistus ei saa estää päivitystä eikä käynnistystä
            _LOGGER.warning("Klevra: keskeneräisiä asennuksia ei voitu tarkistaa (%s)", type(e).__name__)
            return []

    def _kaynnista_heti(self):
        """Uudelleenkäynnistys 5 s kuluttua ilman jonoa: tiedostot on jo vaihdettu, ja tulos ehtii lähteä Klevraan ensin."""
        from . import paivitysjono as J

        J.varaa_kaynnistys(self.hass)
        self.hass.loop.call_later(5, lambda: self._tausta(J.kaynnista_heti(self.hass), "klevra_kaynnistys"))
        return {"kaynnistyy_s": 5}

    async def _itsepaivita_palauta(self, _tiedot):
        """Edellinen versio takaisin varakopiosta ja HA:n uudelleenkäynnistys (5 s). 🔴 Ei odota muita asennuksia: palautus korjaa vikaa."""
        from . import itsepaivitys as I

        cc, tyo = self._itse_polut()
        try:
            versio = await self.hass.async_add_executor_job(I.palauta, cc, tyo)
        except I.EiKelpaa as e:
            raise Hylatty(str(e)) from None
        await self.hass.async_add_executor_job(I.vahvista, tyo)
        return {"palautettu": versio, **self._kaynnista_heti()}

    async def _kaynnista_uudelleen(self, _tiedot):
        """🔴 VIIVEELLÄ. Tulos lähtee Klevraan ennen kuin Home Assistant sammuu;
        muuten sovellus odottaisi vastausta, jota ei koskaan tule."""
        # ⏳ Kesken oleva asennus ensin loppuun (Niko 28.12.2026): käynnistys odottaa vuoroaan ja tarkistaa tilanteen vielä juuri ennen käynnistystä.
        from . import paivitysjono as J

        tulokset = self._paivitystulokset()
        muut, halyttaa = await self._muut_asennukset(tulokset), J.halytykset(self.hass)

        def kaynnista():
            self._tausta(J.kaynnista_vuorollaan(self.hass, tulokset), "klevra_kaynnistys")

        self.hass.loop.call_later(5, kaynnista)
        if not muut and not halyttaa:
            return {"kaynnistyy_s": 5}
        # 🔴 Sovelluksen vanha versio kertoo jokaisesta onnistuneesta vastauksesta, että Home Assistant käynnistyy. Odottava käynnistys ei siksi ole
        # onnistunut vastaus. Syykoodia ei ole, jolloin sekä sovellus että selain näyttävät tämän viestin sellaisenaan.
        raja, viesti = J.halytysviesti(self.hass, "Home Assistant käynnistyy uudelleen itse") if halyttaa else (
            J.ODOTUS_MAX_S, "Toinen päivitys on kesken. Home Assistant käynnistyy uudelleen itse, kun se on valmis.")
        raise Hylatty("", {"odottaa": halyttaa + muut, "odottaa_max_s": raja, "viesti": viesti})

    # ═══ VAIHE 3: PÄIVITYKSET, SOVELLUKSET, VARMUUSKOPIOT ═══════════════════

    async def _paivitykset(self, _tiedot):
        # ⬆️ 1.71.0 (HALLINTA 48): rivit `paivitysvahti.rivi()`stä: myös prosentti, tiivistelmä, ryhmä (ha/hacs/laite),
        # laite, huone ja laitteen entiteetit (sovelluksen laitesivun linkki).
        from .paivitysvahti import levyn_versio, lue_rivit

        await self._kauppa_tuoreeksi()
        varmuus = {}
        for st in self.hass.states.async_all():
            if st.entity_id.startswith("sensor.backup_"):
                varmuus[st.entity_id[len("sensor.backup_"):]] = st.state
        levylla = await levyn_versio(self.hass)
        rivit = lue_rivit(self.hass, self._paivitystulokset(), levylla)
        rivit += self._hacs_paivitysrivit(rivit, levylla)
        from . import paivitysjono as J

        rivit = await J.oikaise(self.hass, rivit, self._paivitystulokset())
        return {"paivitykset": rivit, "varmuuskopiot": varmuus}

    async def _kauppa_tuoreeksi(self):
        """1.161.1 (Niko 27.12.2026): Supervisor hakee lisäosien uudet versiot itse vain 3 tunnin välein, joten juuri julkaistu versio ei näkynyt
        Päivitykset-sivulla. Sivun avaus hakee ne (enintään kerran 5 minuutissa); HA lukee lisäosat uudelleen haun päätteeksi ja luo uuden
        lisäosan rivin. Lista ei jää odottamaan: haku jatkuu taustalla, eikä sen virhe estä listaa."""
        if "hassio" not in set(getattr(getattr(self.hass, "config", None), "components", None) or ()):
            return
        nyt = time.monotonic()
        if nyt < getattr(self, "_kauppa_seuraava", float("-inf")):
            return
        self._kauppa_seuraava = nyt + KAUPPA_VALI_S

        async def hae():
            from . import kaiuttimet

            try:
                await kaiuttimet.hae_kauppa(self.hass)
            except Exception as e:  # noqa: BLE001 — ei nettiä tai Supervisor varattu: vanha tieto riittää
                _LOGGER.debug("Klevra: lisäosien uusia versioita ei saatu haettua (%s)", type(e).__name__)
                return
            await asyncio.sleep(KAUPPA_LUKU_S)              # HA lukee lisäosat haun jälkeen ja päivittää rivit

        await asyncio.wait({self._tausta(hae(), "klevra_kauppa")}, timeout=KAUPPA_ODOTUS_S)

    def _hacs_asennetut(self):
        """[(repo, data)] kaikista HACS-/Marketplace-repoista, jotka on ladattu. Lähde puuttuu tai muuttuu → tyhjä (ei kaada listaa)."""
        _laji, hacs = self._hacs_lahde()
        if hacs is None:
            return []
        ulos, nahty = [], set()

        def lisaa(r):
            d = getattr(r, "data", None)
            nimi = str(getattr(d, "full_name", "") or "")
            if not nimi or nimi.lower() in nahty or not bool(getattr(d, "installed", False)):
                return
            kat = getattr(d, "category", None)
            if kat is not None and str(getattr(kat, "value", kat)) != "integration":
                return
            nahty.add(nimi.lower())
            ulos.append((nimi, d))

        try:
            repot = hacs.repositories
            lista = getattr(repot, "list_downloaded", None) or getattr(repot, "list_all", None)
            for r in (lista() if callable(lista) else lista or []):
                lisaa(r)
        except Exception:  # noqa: BLE001 — luettelon haku ei onnistunut: katalogirepot haetaan nimellä alla
            pass
        for nimi in [*HACS_KATALOGI, *OMAT_REPOT]:
            try:
                lisaa(self._hacs_repo(hacs, nimi))
            except Exception:  # noqa: BLE001
                pass
        return ulos

    def hacs_versio(self, eid):
        """Asennettu versio rivin tunnuksesta `hacs:owner/repo`, tai None, kun HACS ei ole vielä käynnistynyt."""
        nimi = eid[len("hacs:"):].lower()
        return next((getattr(d, "installed_version", None) for n, d in self._hacs_asennetut() if n.lower() == nimi), None)

    def _hacs_paivitysrivit(self, olemassa, levylla=None):
        """HACS-/Marketplace-repot rivinä (`hacs:owner/repo`), vain kun update-entiteetti ei jo kata niitä. Päivitys saatavilla = versio ≠ uusin."""
        from .paivitysvahti import hacs_rivi, karsi_kaksoiset, oikaise_oma

        rivit = []
        try:
            for nimi, d in self._hacs_asennetut():
                r = hacs_rivi(nimi, getattr(d, "installed_version", None), getattr(d, "last_version", None))
                if r is None:
                    continue
                r = oikaise_oma(r, levylla=levylla)
                t = self._paivitystulokset().hae(r["entiteetti"])
                if t is not None and not (t.get("palautettu") and t["tila"] == "epaonnistui" and not r["saatavilla"]):
                    r["asennus"] = t
                    r["kaynnissa"] = t.get("tila") == "kaynnissa"
                    r["eteneminen"] = ETENEMINEN if r["kaynnissa"] else None
                rivit.append(r)
        except Exception:  # noqa: BLE001 — HACSin sisäinen rajapinta muuttui: update-entiteettirivit näkyvät silti
            return []
        rivit = karsi_kaksoiset(olemassa, rivit)
        rivit.sort(key=lambda x: (not x["saatavilla"], x["nimi"].lower()))
        return rivit

    async def _paivita_hacs(self, repo):
        """«Päivitä» HACS-/Marketplace-riville: sama lataus kuin hacs_lataa, taustalla, lopputulos riville. Vaatii HA:n uudelleenkäynnistyksen."""
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", repo):
            raise Hylatty("paivitysta_ei_loydy")
        laji, hacs = self._hacs_lahde()
        if hacs is None:
            raise Hylatty("hacs_puuttuu")
        r = self._hacs_repo(hacs, repo)
        d = getattr(r, "data", None)
        if r is None or not bool(getattr(d, "installed", False)):
            raise Hylatty("paivitysta_ei_loydy")
        from .paivitysvahti import levyn_versio, oma_ajan_tasalla, oma_puuttuu

        oma = ("hacs:" + repo, getattr(d, "installed_version", None), getattr(d, "last_version", None))
        if (str(oma[1] or "") == str(oma[2] or "") and not oma_puuttuu(*oma, await levyn_versio(self.hass))) or oma_ajan_tasalla(*oma):
            raise Hylatty("ei_paivitettavaa")
        if laji == "marketplace":
            if getattr(getattr(hacs, "system", None), "disabled", False):
                raise Hylatty("marketplace_pois_kaytosta")
            if not self._marketplace_hyvaksytty(hacs):
                raise Hylatty("marketplace_varoitus")
        eid = "hacs:" + repo
        if not self._paivitystulokset().alku(eid, getattr(d, "installed_version", None), getattr(d, "last_version", None), time.time()):
            raise Hylatty("asennus_kaynnissa")
        self._tausta(self._asenna_hacs(eid, laji, hacs, r), "klevra_paivitys")
        await asyncio.sleep(0)
        return {"aloitettu": eid, "varmuuskopio": False, "hacs": True, "vaatii_uudelleenkaynnistyksen": True}

    async def _asenna_hacs(self, eid, laji, hacs, r):
        try:
            await self._vuorollaan(eid, self._asenna_hacs_nyt, laji, hacs, r)
        except asyncio.CancelledError:                          # odotus peruttiin: tila ei jää «käynnissä»-arvoon
            if self._paivitystulokset().kaynnissa(eid):
                self._paivitystulokset().loppu(eid, False, "peruttu", time.time())
            raise

    async def _vuorollaan(self, eid, asenna, *a):
        """⏳ Asennus omalla vuorollaan (paivitysjono.py). Uudelleenkäynnistyksen vaativat menevät yksi kerrallaan ja odottavat muita."""
        from . import paivitysjono as J

        jono = J.jono(self.hass, self)

        async def aja():
            if await J.odota_vuoroa(self.hass, jono.tulokset, eid):
                await asenna(eid, *a)
            else:
                jono.tulokset.loppu(eid, False, "asennus_epaonnistui", time.time())      # sovelluksen teksti neuvoo odottamaan toista päivitystä

        if not J.kaynnistava(self.hass, eid):
            return await aja()
        if jono.lukko.locked():
            jono.tulokset.odottaa(eid, True, time.time())
        async with jono.lukko:
            await aja()

    async def _asenna_hacs_nyt(self, eid, laji, hacs, r):
        from . import paivitystulos as PT

        tulokset = self._paivitystulokset()
        try:
            paivita = getattr(r, "update_repository", None)
            if paivita is not None:
                try:
                    await asyncio.wait_for(paivita(ignore_issues=True, force=True), 60)
                except Exception:  # noqa: BLE001 — lataus yrittää silti; HACS hakee itse tarvittaessa
                    pass
            if laji == "marketplace":
                await asyncio.wait_for(self._marketplace_asenna(r), PT.AIKARAJA_S)
            else:
                lataa = getattr(r, "async_download_repository", None) or getattr(r, "async_install", None)
                if lataa is None:
                    raise Hylatty("hacs_versio_ei_tuettu")
                await asyncio.wait_for(lataa(), PT.AIKARAJA_S)
                try:
                    await hacs.data.async_write()
                except Exception:  # noqa: BLE001 — HACSin oma tallennus; lataus on jo levyllä
                    pass
            d = getattr(r, "data", None)
            asennettu = getattr(d, "installed_version", None)
            tavoite = (tulokset.hae(eid) or {}).get("tavoite")
            if tavoite is not None and str(asennettu) != str(tavoite):
                tulokset.loppu(eid, False, "versio_ei_vaihtunut", time.time(), asennettu)
            else:
                tulokset.loppu(eid, True, None, time.time(), asennettu)
        except asyncio.CancelledError:
            tulokset.loppu(eid, False, "peruttu", time.time())
            raise
        except Hylatty as e:
            tulokset.loppu(eid, False, str(e)[:60] or "asennus_epaonnistui", time.time())
        except Exception as e:  # noqa: BLE001 — syykoodi, ei poikkeuksen tekstiä
            _LOGGER.warning("Klevra: HACS-päivitys %s epäonnistui (%s)", eid, PT.syykoodi(e))
            tulokset.loppu(eid, False, PT.syykoodi(e), time.time())

    def _paivitystulokset(self):
        """Asennusten lopputulokset (Home 5: `update.install` ei ole enää «ammu ja unohda»). Yhteiset kaikille Klevra-merkinnöille."""
        from . import paivitysjono as J

        return J.jono(self.hass, self).tulokset

    def _hacsin_oma(self, eid):
        """Onko update-entiteetti HACSin luoma? True / False / None (ei tiedossa).

        🔴 KOLMIARVOINEN TARKOITUKSELLA. «Ei tiedossa» ei saa muuttua
        «ei»:ksi: väärä varmuus johtaisi juuri siihen vikaan, jota tämä
        korjaa — vaitonaisuuteen silloin kun uudelleenkäynnistys tarvitaan.
        """
        try:
            from homeassistant.helpers import entity_registry

            ent = entity_registry.async_get(self.hass).async_get(eid)
        except Exception:  # noqa: BLE001  rekisteri puuttuu → ei tiedossa
            return None
        if ent is None:
            return None
        alusta = str(getattr(ent, "platform", "") or "")
        # 🛒 1.85.0: Marketplacen (sisäänrakennettu HACS) päivitysentiteetit vaativat saman uudelleenkäynnistyksen.
        return alusta in ("hacs", "marketplace") if alusta else None

    async def _paivita(self, tiedot):
        eid = str(tiedot.get("entiteetti") or "")
        if eid.startswith("hacs:"):
            return await self._paivita_hacs(eid[5:])
        st = self.hass.states.get(eid) if eid.startswith("update.") else None
        if st is None:
            raise Hylatty("paivitysta_ei_loydy")
        from .paivitysvahti import levyn_versio, oma_ajan_tasalla, oma_puuttuu

        oma = (eid, st.attributes.get("installed_version"), st.attributes.get("latest_version"))
        if st.state != "on" and oma_puuttuu(*oma, await levyn_versio(self.hass)):
            # Palautettu edellinen versio: HACSin entiteetti hylkäisi asennuksen («ei päivitystä»), lataus repon kautta onnistuu.
            _laji, hacs = self._hacs_lahde()
            repo = next((r for r in OMAT_REPOT if hacs is not None and self._hacs_repo(hacs, r) is not None), None)
            if repo:
                return await self._paivita_hacs(repo)
        if st.state != "on" or oma_ajan_tasalla(*oma):
            raise Hylatty("ei_paivitettavaa")
        from .paivitapalatessa import estetty_paivitys

        if estetty_paivitys(self.hass, eid, st.attributes.get("latest_version")):
            raise Hylatty("versio_estetty")
        data = {"entity_id": eid}
        # 🔴 Entiteetti, joka ei tue asennusta (INSTALL = 1), ei asennu: virhe heti, ei «aloitettu». Puuttuva tieto ei estä.
        sf = st.attributes.get("supported_features")
        if sf is not None and not int(sf or 0) & 1:
            raise Hylatty("ei_asennettavissa")
        # 🔴 Varmuuskopio ennen päivitystä aina kun laite sen tukee. 1.71.0: sovellus voi kieltää sen (`varmuuskopio: false`).
        if int(st.attributes.get("supported_features") or 0) & 8 and tiedot.get("varmuuskopio") is not False:
            data["backup"] = True
        # ⬆️ Home 5: asennus taustatehtävässä `blocking=True`, ja lopputulos (onnistui / epäonnistui + syy) tallennetaan riville.
        # Aiemmin `blocking=False`: HA:n virhe nielaistiin ja sovellus näytti «onnistui», vaikka versio ei vaihtunut.
        if not self._paivitystulokset().alku(eid, st.attributes.get("installed_version"), st.attributes.get("latest_version"), time.time()):
            raise Hylatty("asennus_kaynnissa")
        self._tausta(self._asenna(eid, data), "klevra_paivitys")
        await asyncio.sleep(0)                                  # tehtävä ehtii käynnistää palvelukutsun ennen vastausta
        # 🔴 HACS-INTEGRAATIO EI OTA PÄIVITYSTÄ KÄYTTÖÖN ITSESTÄÄN.
        # [SALMI 21.11.2026, Nikon ehdotukset #210 ja #211, issuet #215 ja #216]
        # Mitattu Nikon kodista: `Päivitys · update.klevra_home · onnistui`
        # 21.11. klo 6.45, ja klo 14.16 lisäosa ilmoitti yhä version 1.4.0 —
        # julkaistu 1.11.0. HACS lataa tiedostot levylle, mutta vanha koodi jää
        # muistiin kunnes Home Assistant käynnistyy uudelleen. `hacs_lataa`
        # kertoo tämän jo; `paivita` ei kertonut, joten koti seisoi vanhalla
        # versiolla päiviä ja kaikki 1.6.0:n ja 1.7.0:n toiminnot pysyivät
        # estettyinä. «Onnistui» ilman tätä riviä oli tosi mutta harhaanjohtava.
        hacs = self._hacsin_oma(eid)
        return {"aloitettu": eid, "varmuuskopio": "backup" in data,
                "hacs": hacs, "vaatii_uudelleenkaynnistyksen": hacs is True}

    def _tausta(self, coro, nimi):
        luo = getattr(self.hass, "async_create_background_task", None)
        if luo is not None:
            return luo(coro, nimi)
        return asyncio.get_running_loop().create_task(coro)

    async def _asenna(self, eid, data, ennen=None):
        """Yksi asennus loppuun: palvelukutsu (blocking), sitten odotetaan, että asennettu versio on tavoite. Tallentaa tuloksen.

        `ennen` = viimeinen tarkistus juuri ennen komentoa (vuoron odotuksen jälkeen): syykoodi estää asennuksen.
        🔴 ONNISTUI VASTA KUN VERSIO VAIHTUI. Palvelukutsun palaaminen ei vielä todista mitään: Shelly käynnistyy OTA:n jälkeen uudelleen
        ja ilmoittaa uuden version vasta kun se on taas verkossa. Aikaraja ja virheet kirjataan syykoodina (ei poikkeuksen tekstiä)."""
        from . import paivitystulos as PT

        tulokset = self._paivitystulokset()
        try:
            await self._vuorollaan(eid, self._asenna_odota, data, tulokset, PT, ennen)
        except asyncio.CancelledError:
            # 🔴 Taustatehtävä peruttiin (HA sammuu tai integraatio ladataan uudelleen): tila ei jää «käynnissä»-arvoon.
            tulokset.loppu(eid, False, "peruttu", time.time())
            raise

    async def _asenna_vuorollaan(self, eid, data, tulokset, PT):
        """🔴 YKSI VARMUUSKOPIO KERRALLAAN (Niko 28.12.2026: kolme sovellusta peräkkäin napista, kaksi «ei onnistunut»).
        Home Assistant ottaa kopion ennen sovelluksen päivitystä ja hylkää muut päivitykset, kunnes kopio on valmis. Klevran omat
        päivitykset kulkevat siksi jonossa, ja muualta aloitettua kopiota (yöllinen varmuuskopio) odotetaan."""
        from . import paivitysjono as J

        kopiojono = J.jono(self.hass, self).kopiojono
        if kopiojono.locked():
            tulokset.odottaa(eid, True, time.time())
        async with kopiojono:
            raja = time.monotonic() + PT.KOPIO_ODOTUS_S
            while True:
                tulokset.odottaa(eid, False, time.time())
                # Kohde ehti päivittyä muualta (Home Assistantin oma näkymä, autopäivitys) jonotuksen aikana: ei uutta asennusta.
                st, tavoite = self.hass.states.get(eid), (tulokset.hae(eid) or {}).get("tavoite")
                if st is not None and tavoite is not None and str(st.attributes.get("installed_version")) == tavoite:
                    return
                try:
                    await asyncio.wait_for(self.hass.services.async_call("update", "install", dict(data), blocking=True), PT.AIKARAJA_S)
                    return
                except Exception as e:  # noqa: BLE001 — vain «kopio kesken» odotetaan, muu virhe kirjataan heti
                    if not PT.kopio_varattu(e) or time.monotonic() >= raja:
                        raise
                tulokset.odottaa(eid, True, time.time())
                await asyncio.sleep(PT.KOPIO_VALI_S)

    async def _asenna_odota(self, eid, data, tulokset, PT, ennen=None):
        tavoite = (tulokset.hae(eid) or {}).get("tavoite")
        st = self.hass.states.get(eid)
        if st is not None and tavoite is not None and str(st.attributes.get("installed_version")) == tavoite:
            tulokset.loppu(eid, True, None, time.time(), tavoite)           # päivittyi muualta, kun tämä odotti vuoroaan
            return
        from .paivitapalatessa import estetty_paivitys

        este = "versio_estetty" if estetty_paivitys(self.hass, eid, tavoite) else ennen() if ennen is not None else None
        if este:
            tulokset.loppu(eid, False, este, time.time())
            return
        try:
            if data.get("backup"):
                await self._asenna_vuorollaan(eid, data, tulokset, PT)
            else:
                await asyncio.wait_for(self.hass.services.async_call("update", "install", data, blocking=True), PT.AIKARAJA_S)
        except Exception as e:  # noqa: BLE001 — palvelukutsun virhe = epäonnistunut asennus, syy koodina
            _LOGGER.warning("Klevra: päivitys %s epäonnistui (%s)", eid, PT.syykoodi(e))
            tulokset.loppu(eid, False, PT.syykoodi(e), time.time())
            return
        odotettu, alku = 0, time.monotonic()
        while True:
            st = self.hass.states.get(eid)
            nyt = str(st.attributes.get("installed_version")) if st is not None and st.attributes.get("installed_version") is not None else None
            if tavoite is None or nyt == tavoite:
                tulokset.loppu(eid, True, None, time.time(), nyt)
                return
            kesken = st is not None and st.attributes.get("in_progress") not in (None, False) and time.monotonic() - alku < PT.AIKARAJA_S
            if odotettu >= PT.VARMISTUS_ODOTUS_S and not kesken:
                tulokset.loppu(eid, False, "versio_ei_vaihtunut", time.time(), nyt)
                return
            await asyncio.sleep(PT.VARMISTUS_VALI_S)
            # 🔴 Hidas laite (Matter, Thread) kertoo itse päivittyvänsä yhä: 3 min alkaa vasta, kun se lakkaa (Niko 26.12.2026). Yläraja AIKARAJA_S.
            odotettu = 0 if kesken else odotettu + PT.VARMISTUS_VALI_S

    def _laitteen_tilat(self, rivi):
        """Rivin laitteen muut entiteetit → [(id, tila, attribuutit)] «varattu»-sääntöä varten. Koko laite kanavineen (paivitysvaraus.laitteen_tilat):
        rivin oma lista on katkaistu 20:een eikä sisällä alalaitteita. 🔴 Virhe → tyhjä lista, jonka sääntö lukee «tila ei tiedossa» (fail-closed)."""
        from . import paivitysvaraus as V

        try:
            return V.laitteen_tilat(self.hass, rivi["entiteetti"])
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: laitteen tiloja ei saatu (%s)", type(e).__name__)
            return []

    async def _paivita_kaikki(self, tiedot):
        """⬆️ «Päivitä kaikki» (Home 1 20.12.2026): vain laiteohjelmistot, peräkkäin, yksi kerrallaan. Varatut, ohitetut ja
        asennukseen kelpaamattomat jätetään pois syykoodilla. 🔴 Fail-closed: laitteen tila tarkistetaan uudelleen juuri ennen asennusta."""
        from . import paivitystulos as PT
        from .paivitysvahti import lue_rivit

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        vanha = getattr(self, "_era", None)
        if vanha is not None and vanha.tila == "kaynnissa":
            raise Hylatty("era_kaynnissa")
        pyydetty = tiedot.get("entiteetit")
        if pyydetty is not None and (not isinstance(pyydetty, list) or len(pyydetty) > 100):
            raise Hylatty("entiteetit_ei_kelpaa")
        varatut = tiedot.get("varatut")
        if varatut is None:
            varatut = {}
        if not PT.varatut_kelpaa(varatut):
            raise Hylatty("varatut_ei_kelpaa")          # fail-closed: lukukelvoton lista ei ole «ei varattuja»
        self._era_varatut = dict(varatut)
        # 🌙 Yöpäivitys ajetaan myös ilman nettiä: se käyttää palvelimelta viimeksi saatua listaa (autopaivitys.muista_varatut).
        try:
            auto = (getattr(self.hass, "data", None) or {}).get("klevra_autopaivitys")
            if auto is not None:
                await auto.muista_varatut(varatut)
        except Exception as e:  # noqa: BLE001 — erä käyttää listaa silti
            _LOGGER.warning("Klevra: varattujen listaa ei voitu tallentaa yöpäivitykselle (%s)", type(e).__name__)
        rivit = {r["entiteetti"]: r for r in await self._kaikki_paivitysrivit()}
        kohteet, ohitetut = [], []
        for eid, r in rivit.items():
            if r.get("ryhma") not in ("laite", "hacs") or not r.get("saatavilla"):
                continue
            if pyydetty is not None and eid not in pyydetty:
                continue
            syy = self._era_ohita(r)
            if syy:
                ohitetut.append((eid, syy))
            elif len(kohteet) >= PT.ERA_MAX:
                ohitetut.append((eid, "era_taynna"))
            else:
                kohteet.append(eid)
        era = PT.Era(kohteet, ohitetut, time.time())
        self._era = era
        if kohteet:
            self._tausta(self._aja_era(era), "klevra_paivitys_era")
        return era.kuvaus()

    async def _kaikki_paivitysrivit(self):
        """update-entiteettirivit + HACS-/Marketplace-repot (sama lista kuin `paivitykset`)."""
        from .paivitysvahti import levyn_versio, lue_rivit

        levylla = await levyn_versio(self.hass)
        rivit = lue_rivit(self.hass, self._paivitystulokset(), levylla)
        return rivit + self._hacs_paivitysrivit(rivit, levylla)

    def _era_ohita(self, r):
        """Syykoodi, jos rivi ei kuulu erään; None = kelpaa."""
        if r["entiteetti"].startswith("hacs:"):     # ei laitetta: ei «varattu»-tarkistusta; ohi vain jos jo käynnissä
            return "kaynnissa" if self._paivitystulokset().kaynnissa(r["entiteetti"]) else None

        if r.get("kaynnissa") or (r.get("asennus") or {}).get("tila") == "kaynnissa" or self._paivitystulokset().kaynnissa(r["entiteetti"]):
            return "kaynnissa"
        if r.get("asennettavissa") is False:
            return "ei_asennettavissa"
        if r.get("ohitettu") and str(r.get("ohitettu")) == str(r.get("uusin")):
            return "versio_ohitettu"
        return self._varaus(r)

    def _varaus(self, r, varatut=None, yo=False):
        """🔒 YKSI TARKISTUS «Päivitä kaikki» -erälle ja yöpäivitykselle (autopaivitys.py): ohjaako Home tai Varttivahti laitetta, tai onko se käytössä?
        Syykoodi = ei päivitetä; None = vapaa. Järjestys: palvelimen lista, kodin omat ohjaukset (toimii ilman nettiä), laitteen tila kanavineen ja
        yöllä lisäksi käyttösääntö: epäselvä rele jää väliin, koska kukaan ei paina nappia (paivitysvaraus.yokielto)."""
        from . import paivitystulos as PT, paivitysvaraus as V

        try:
            syy = (self._palvelimen_varaus(r, varatut) or V.kodin_ohjaus(self.hass, lambda: self._laitteen_kaikki_entiteetit(r))
                   or PT.varattu(self._laitteen_tilat(r)))
            return syy or (V.yokielto(self.hass, r["entiteetti"]) if yo else None)
        except Exception as e:  # noqa: BLE001 — 🔴 fail-closed: tarkistus, joka ei onnistu, ei ole «vapaa»
            _LOGGER.warning("Klevra: päivityksen varausta ei voitu tarkistaa (%s)", type(e).__name__)
            return "varaus_ei_tiedossa"

    def _palvelimen_varaus(self, r, varatut=None):
        """Palvelimen `varatut` {entiteetti: syy}: Home tai Varttivahti ohjaa jotain laitteen entiteettiä → ohi, vaikka se olisi pois päältä."""
        varatut = getattr(self, "_era_varatut", None) if varatut is None else varatut
        if not varatut:
            return None
        if r["entiteetti"] in varatut:
            return varatut[r["entiteetti"]]
        entiteetit = self._laitteen_kaikki_entiteetit(r)
        if entiteetit is None:
            return "varaus_ei_tiedossa"             # fail-closed: katkaistusta listasta alalaitteen varaus jäisi näkemättä
        for e in entiteetit:
            if e in varatut:
                return varatut[e]
        return None

    def _laitteen_kaikki_entiteetit(self, r):
        """Laitteen ja sen alalaitteiden (Shellyn kanavat) kaikki entiteetit, tai None kun rekisteriä ei saada luettua.
        Rivin oma lista on katkaistu eikä sisällä alalaitteita, joten siihen ei voi pudota.
        🔴 HA 2026.12: kanava on alilaite, jota laiterekisterin päälaitteiden haku ei palauta (paivitysvaraus.laitteen_rivit, laiterekisteri.osalaitteet)."""
        from . import paivitysvaraus as V

        try:
            return [x.entity_id for x in V.laitteen_rivit(self.hass, r["entiteetti"])]
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: laitteen entiteettejä ei saatu (%s)", type(e).__name__)
            return None

    async def _aja_era(self, era):
        from . import paivitystulos as PT
        from .paivitysvahti import lue_rivit

        try:
            for eid in era.kohteet:
                era.nyt = eid
                hacs_repo = eid.startswith("hacs:")
                st = None if hacs_repo else self.hass.states.get(eid)
                rivi = next((r for r in await self._kaikki_paivitysrivit() if r["entiteetti"] == eid), None)
                syy = "paivitysta_ei_loydy" if ((st is None and not hacs_repo) or rivi is None) else self._era_ohita(rivi)
                if rivi is not None and not rivi.get("saatavilla"):
                    syy = "ei_paivitettavaa"
                if hacs_repo and syy is None:
                    try:
                        await self._paivita_hacs(eid[5:])
                    except Hylatty as e:
                        syy = str(e)
                    if syy is None:
                        while self._paivitystulokset().kaynnissa(eid):
                            await asyncio.sleep(1)
                        t = self._paivitystulokset().hae(eid) or {}
                        era.tehty.append({"entiteetti": eid, "tila": t.get("tila"), "syy": t.get("syy"), "jalkeen": t.get("jalkeen")})
                        continue
                if syy:
                    era.ohitetut.append({"entiteetti": eid, "syy": syy})
                    era.tehty.append({"entiteetti": eid, "tila": "ohitettu", "syy": syy})
                    continue
                data = {"entity_id": eid}
                if not self._paivitystulokset().alku(eid, st.attributes.get("installed_version"), st.attributes.get("latest_version"), time.time()):
                    era.tehty.append({"entiteetti": eid, "tila": "ohitettu", "syy": "kaynnissa"})
                    continue
                await self._asenna(eid, data)
                t = self._paivitystulokset().hae(eid) or {}
                era.tehty.append({"entiteetti": eid, "tila": t.get("tila"), "syy": t.get("syy"), "jalkeen": t.get("jalkeen")})
        finally:
            era.nyt = None
            era.tila = "valmis"

    async def _paivita_era_tila(self, _tiedot):
        era = getattr(self, "_era", None)
        return era.kuvaus() if era is not None else {"era": None, "tila": "ei_erää"}

    # 🌙 1.71.0 (HALLINTA 49): automaattiset päivitykset (autopaivitys.py). Ajastus on kodissa; nämä vain lukevat ja asettavat.
    def _autopaivitys_olio(self):
        a = self.hass.data.get("klevra_autopaivitys")
        if a is None:
            raise Hylatty("autopaivitys_ei_kaytossa")
        return a

    async def _autopaivitys(self, _tiedot):
        return {"autopaivitys": self._autopaivitys_olio().kuvaus()}

    async def _autopaivitys_aseta(self, tiedot):
        from .autopaivitys import AsetusVirhe

        try:
            return {"autopaivitys": await self._autopaivitys_olio().aseta(tiedot)}
        except AsetusVirhe as e:
            raise Hylatty(str(e)) from None

    async def _paivita_palatessa_kutsu(self, nimi, *a):
        from . import paivitapalatessa as PP

        p = PP.hae(self.hass)
        if p is None:
            raise Hylatty("autopaivitys_ei_kaytossa")
        if a and self.jaettu is not None and not self.jaettu(str(a[0].get("entiteetti") or "")):
            raise Hylatty("laite_ei_jaettu")
        try:
            v = await getattr(p, nimi)(*a) if a else {"tilaukset": p.kuvaus()}
            return {"tilaukset": [t for t in v["tilaukset"] if self.jaettu is None or self.jaettu(t["entiteetti"])]}
        except PP.TilausVirhe as e:
            raise Hylatty(str(e)) from None

    async def _paivita_palatessa(self, tiedot):
        return await self._paivita_palatessa_kutsu("tilaa", tiedot)

    async def _paivita_palatessa_peru(self, tiedot):
        return await self._paivita_palatessa_kutsu("peru", tiedot)

    async def _paivita_palatessa_tila(self, _tiedot):
        return await self._paivita_palatessa_kutsu("kuvaus")

    async def _paivita_ohita(self, tiedot):
        """⬆️ 1.71.0: «Ohita tämä versio» → update.skip. Vain update-entiteetti, jolla on päivitys saatavilla."""
        eid = str(tiedot.get("entiteetti") or "")
        st = self.hass.states.get(eid) if re.fullmatch(r"update\.[a-z0-9_]+", eid) else None
        if st is None:
            raise Hylatty("paivitysta_ei_loydy")
        if st.state != "on":
            raise Hylatty("ei_paivitettavaa")
        await self.hass.services.async_call("update", "skip", {"entity_id": eid}, blocking=True)
        return {"ohitettu": eid, "versio": st.attributes.get("latest_version")}

    async def _paivita_palauta(self, tiedot):
        """↩️ 1.161.0: ohituksen peruminen → update.clear_skipped. Ei asenna mitään. Vain entiteetti, jolla on ohitettu versio."""
        eid = str(tiedot.get("entiteetti") or "")
        st = self.hass.states.get(eid) if re.fullmatch(r"update\.[a-z0-9_]+", eid) else None
        if st is None:
            raise Hylatty("paivitysta_ei_loydy")
        if not st.attributes.get("skipped_version"):
            raise Hylatty("ei_ohitettua")
        await self.hass.services.async_call("update", "clear_skipped", {"entity_id": eid}, blocking=True)
        return {"palautettu": eid}

    def _sovellushallinta(self, slug):
        if "hassio" not in set(getattr(self.hass.config, "components", set()) or set()):
            raise Hylatty("ei_supervisoria")
        from homeassistant.components.hassio import AddonManager

        return AddonManager(self.hass, _LOGGER, slug, slug)

    # ── 🎵 Musiikki (HALLINTA 52, Niko 16.12.2026: Spotify-soittolista Elisa Viihde -soundbareissa) ──────────────
    async def _musiikki_soittolistat(self, tiedot):
        """Music Assistantin soittolistat (Spotify mukaan lukien) ja MA-soittimet. Ei MA:ta → {ma: false}.
        `ei_hakua` = Klevran tuki tai vieras lukee: se ei saa käynnistää hakua omistajan oikeuksilla."""
        merkinnat = [e for e in self.hass.config_entries.async_entries("music_assistant")
                     if str(_arvo(getattr(e, "state", ""))) == "loaded"]
        if not merkinnat:
            return {"ma": False, "soittolistat": [], "soittimet": []}
        from homeassistant.helpers import entity_registry

        soittimet = []
        for e in entity_registry.async_get(self.hass).entities.values():
            if e.platform != "music_assistant" or e.domain != "media_player" or e.disabled_by:
                continue
            st = self.hass.states.get(e.entity_id)
            nimi = (st.name if st is not None else None) or e.name or e.original_name or e.entity_id
            soittimet.append({"entity_id": e.entity_id, "nimi": str(nimi)[:80]})
        from . import yhdessa

        for eid, muut in (await yhdessa.hae(self.hass).ryhmaan()).items():
            for x in soittimet:
                if x["entity_id"] == eid:
                    x["ryhmaan"] = muut
        try:
            v = await self.hass.services.async_call(
                "music_assistant", "get_library",
                {"config_entry_id": merkinnat[0].entry_id, "media_type": "playlist", "limit": 200, "order_by": "name"},
                blocking=True, return_response=True)
        except Exception as e:  # noqa: BLE001  MA:n virhe näkyy syynä, ei kaada siltaa
            raise Hylatty("music_assistant_virhe", {"virhe": str(e)[:200]}) from None
        from . import listatieto, soittolistahaku

        oma, rajattu = (tiedot or {}).get("ei_hakua") is not True, self._koko_koti_estetty()
        try:
            haku = None if rajattu else await soittolistahaku.kuvaus(self.hass, avattu=oma)
        except Exception:  # noqa: BLE001 — lisätieto ei kaada listoja
            haku = None
        return {"ma": True, **await listatieto.lisaa(merkinnat[0], soittolistat(v), historia=oma and not rajattu), "soittimet": soittimet[:50], "haku": haku}

    async def _musiikki_haku(self, tiedot):
        from . import musiikkihaku

        try:
            return await musiikkihaku.hae(self.hass, tiedot)
        except musiikkihaku.HakuVirhe as e:
            raise Hylatty(str(e)) from None

    async def _musiikki_lista(self, tiedot):
        from . import musiikkihaku

        try:
            return await musiikkihaku.lista(self.hass, tiedot)
        except musiikkihaku.HakuVirhe as e:
            raise Hylatty(str(e)) from None

    async def _musiikki_jono(self, tiedot):
        from . import musiikkihaku

        try:
            return await musiikkihaku.jono(self.hass, tiedot, self.jaettu)
        except musiikkihaku.HakuVirhe as e:
            raise Hylatty(str(e)) from None

    # ── ⏰ Ajastettu musiikki ja herätys (musiikkiajastus_ha.py) ──

    async def _musiikkiajastus_tila(self, _tiedot):
        o = self.hass.data.get("klevra_musiikkiajastus")
        if o is None:
            raise Hylatty("ajastus_ei_kaytossa")
        await o.televisiot()
        return {"musiikkiajastus": self._jaetut_tunnistimet(o.kuvaus())}

    def _jaetut_tunnistimet(self, v):
        if self.jaettu is None:
            return v
        t = v["tulo"]
        if t is not None:                                          # jako on voitu poistaa tallennuksen jälkeen
            t = {**t, "tunnistin": t["tunnistin"] if t["tunnistin"] and self.jaettu(t["tunnistin"]) else None, "kohteet": [x for x in t["kohteet"] if self.jaettu(x["id"])]}
        return {**v, "tulo": t, "tunnistimet": [x for x in v["tunnistimet"] if self.jaettu(x["id"])],
                "televisiot": None if v["televisiot"] is None else [e for e in v["televisiot"] if self.jaettu(e)]}

    # ── 🕘 Ajastusten seuranta (ajastusseuranta_ha.py) ja Shellyn omat ajastukset (shellyajastukset.py) ──

    def _seuranta(self):
        o = self.hass.data.get("klevra_ajastusseuranta")
        if o is None:
            raise Hylatty("ajastusseuranta_ei_kaytossa")
        return o

    async def _ajastusseuranta_tila(self, _tiedot):
        return {"ajastusseuranta": self._seuranta().kuvaus(self.jaettu)}

    async def _ajastusseuranta_aseta(self, tiedot):
        o = self._seuranta()
        try:
            o.aseta(tiedot)
        except ValueError as e:
            raise Hylatty(str(e)) from None
        return {"ajastusseuranta": o.kuvaus(self.jaettu)}

    async def _ajastusseuranta_lopeta(self, tiedot):
        o = self._seuranta()
        if not o.lopeta_odotus(tiedot.get("id")):
            raise Hylatty("ei_odota")
        return {"ajastusseuranta": o.kuvaus(self.jaettu)}

    async def _shelly_ajastukset(self, tiedot):
        """Yhden Shellyn omat ajastukset kanavittain. Vastaamaton laite → ei_yhteytta, ei tyhjä luettelo."""
        from homeassistant.helpers import entity_registry

        from . import shellyajastukset as SA

        er = entity_registry.async_get(self.hass)
        r = er.async_get(str(tiedot.get("entity_id") or ""))
        if r is None or (self.jaettu is not None and not self.jaettu(r.entity_id)):
            raise Hylatty("laitetta_ei_loydy")
        # Kytkimestä tehty valo: laite on sen kytkimen takana.
        merkinnat = {r.config_entry_id} | ({x.config_entry_id for x in entity_registry.async_entries_for_device(er, r.device_id)} if r.device_id else set())
        e = next((x for x in map(self.hass.config_entries.async_get_entry, filter(None, merkinnat)) if x is not None and x.domain == "shelly"), None)
        if e is None:
            raise Hylatty("ei_shelly")
        data = getattr(e, "runtime_data", None)
        rpc, block = (getattr(getattr(data, k, None), "device", None) for k in ("rpc", "block"))
        if not getattr(rpc or block, "initialized", False):
            raise Hylatty("ei_yhteytta")
        try:
            rivit = await SA.lue(rpc=rpc, block=block)
        except SA.Virhe as v:
            raise Hylatty(str(v)) from None
        kanavat = {}
        for x in entity_registry.async_entries_for_config_entry(er, e.entry_id):
            m = re.search(r"-(?:(switch|light):|(relay|light)_)(\d+)$", str(x.unique_id))
            if m and x.domain in ("switch", "light") and x.entity_category is None:
                kanavat[("light" if "light" in (m[1], m[2]) else "switch", int(m[3]))] = x.entity_id
        return {"shelly_ajastukset": [{**x, "entity_id": kanavat.get((x["laji"], x["kanava"]))} for x in rivit]}

    def _musiikki_jaettu(self, tilanne):
        """🔴 Tilanteen musiikki soi vain kaiuttimissa, jotka on jaettu Klevralle."""
        from .tilannemusiikki import kaiuttimet

        if self.jaettu is not None and isinstance(tilanne, dict) and not all(self.jaettu(e) for e in kaiuttimet(tilanne.get("musiikki"))):
            raise Hylatty("laite_ei_jaettu")

    async def _tilannemusiikki(self, tiedot):
        from . import tilannemusiikki as TM
        from .musiikkiajastus import AjastusVirhe

        o, tunnus = self.hass.data.get("klevra_musiikkiajastus"), str(tiedot.get("id"))
        if o is None:
            raise Hylatty("musiikki_ei_kaytossa")
        self._musiikki_jaettu(tiedot)
        try:
            m = TM.puhdista(tiedot.get("musiikki"))
            if tiedot.get("teko") not in ("vaihda", "soita", "pysayta") or not TM.TUNNUS.fullmatch(tunnus) or m is None and tiedot["teko"] != "pysayta":
                raise AjastusVirhe("musiikki_ei_kelpaa")
            if tiedot["teko"] == "pysayta":
                tulos = "pysaytetty" if await o.tilanne_pysayta(tunnus) else "ei_soinut"
            else:
                tulos = await o.tilanne_vaihda(tunnus, m if tiedot["teko"] == "vaihda" else {**m, "uudelleen": False})
        except AjastusVirhe as e:
            raise Hylatty(str(e)) from None
        return {"tilannemusiikki": {"tulos": tulos}}

    async def _musiikkiajastus_tee(self, tiedot):
        from .musiikkiajastus import AjastusVirhe

        o = self.hass.data.get("klevra_musiikkiajastus")
        if o is None:
            raise Hylatty("ajastus_ei_kaytossa")
        for a in (tiedot.get("ajastus"), tiedot.get("tulo")):      # 🔴 aina molemmat: teko valitsee kentän vasta myöhemmin
            if self.jaettu is None or not isinstance(a, dict):
                continue
            kohteet = a.get("kohteet")
            if a.get("aloitus") in ("ovi", "liike") and not self.jaettu(str(a.get("tunnistin"))) or not all(
                    isinstance(k, dict) and self.jaettu(str(k.get("id"))) for k in (kohteet if isinstance(kohteet, list) else [])):
                raise Hylatty("laite_ei_jaettu")
        try:
            return {"musiikkiajastus": self._jaetut_tunnistimet(await o.tee(tiedot))}
        except AjastusVirhe as e:
            raise Hylatty(str(e)) from None

    # ── 🚿 Kovemmalle suihkun ajaksi (suihkuaani_ha.py) ──

    def _suihkuaani(self):
        o = self.hass.data.get("klevra_suihkuaani")
        if o is None:
            raise Hylatty("suihkuaani_ei_kaytossa")
        return o

    async def _suihkuaani_tila(self, _tiedot):
        return {"suihkuaani": self._suihkuaani().kuvaus(self.jaettu)}

    async def _suihkuaani_tee(self, tiedot):
        from .suihkuaani import SuihkuaaniVirhe

        o = self._suihkuaani()
        try:
            await o.tee(tiedot, self.jaettu)
        except SuihkuaaniVirhe as e:
            raise Hylatty(str(e)) from None
        return {"suihkuaani": o.kuvaus(self.jaettu)}

    async def _sovellukset(self, _tiedot):
        if "hassio" not in set(getattr(self.hass.config, "components", set()) or set()):
            return {"supervisor": False, "sovellukset": []}
        ulos = []
        for slug in SOVELLUS_KATALOGI:
            try:
                info = await self._sovellushallinta(slug).async_get_addon_info()
                ulos.append({"slug": slug, "tila": str(_arvo(info.state)), "versio": info.version,
                             "paivitys": bool(info.update_available)})
            except Exception as e:  # noqa: BLE001  yksi sovellus ei kaada listaa
                ulos.append({"slug": slug, "tila": "tuntematon", "virhe": str(e)[:120]})
        return {"supervisor": True, "sovellukset": ulos}

    async def _asenna_sovellus(self, tiedot):
        slug = str(tiedot.get("slug") or "")
        if slug not in SOVELLUS_KATALOGI:
            raise Hylatty("sovellus_ei_luettelossa")
        m = self._sovellushallinta(slug)
        info = await m.async_get_addon_info()
        tila = str(_arvo(info.state))
        if tila == "not_installed":
            await m.async_install_addon()
        if tila != "running":
            await m.async_start_addon()
        return {"slug": slug, "oli": tila, "kaynnissa": True}

    # ── 🛍 Sovelluskauppa (Niko 16.12.2026 ~22.20, Spotify Connect) ─────────
    # Logiikka kauppa.py:ssä; tässä vain syykoodin muunto. Asetuksia (options) ei kirjoiteta.

    async def _kauppa_tee(self, nimi, tiedot):
        from . import kauppa

        try:
            return await getattr(kauppa, nimi)(self.hass, tiedot)
        except kauppa.KauppaVirhe as e:
            raise Hylatty(str(e), e.tiedot) from None

    async def _kauppa(self, tiedot):
        return await self._kauppa_tee("kauppa", tiedot)

    async def _sovellus_tiedot(self, tiedot):
        return await self._kauppa_tee("tiedot", tiedot)

    async def _sovellus_kuvake(self, tiedot):
        return await self._kauppa_tee("kuvake", tiedot)

    async def _sovellus_asenna(self, tiedot):
        return await self._kauppa_tee("asenna", tiedot)

    async def _sovellus_kaynnista(self, tiedot):
        return await self._kauppa_tee("kaynnista", tiedot)

    async def _sovellus_pysayta(self, tiedot):
        return await self._kauppa_tee("pysayta", tiedot)

    async def _sovellus_kaynnistys_auto(self, tiedot):
        return await self._kauppa_tee("kaynnistys_auto", tiedot)

    # ── 🎵 Music Assistant -liitos (HALLINTA 57, Niko 17.12.2026 klo 7.49 «saisiko sen liitoksen toimimaan sovelluksesta
    # käsin»). Logiikka musiikki.py:ssä: liitos taustatyönä (palaa heti), tila erikseen.

    async def _musiikki_tee(self, nimi, tiedot):
        from . import kauppa, musiikki

        try:
            return await getattr(musiikki, nimi)(self.hass, tiedot)
        except (kauppa.KauppaVirhe, musiikki.MusiikkiVirhe) as e:
            raise Hylatty(str(e), e.tiedot) from None

    async def _musiikki_liita(self, tiedot):
        return await self._musiikki_tee("liita", tiedot)

    async def _musiikki_tila(self, tiedot):
        return await self._musiikki_tee("tila", tiedot)

    # ── 🎧 Spotifyn liitos (spotify.py). Avain tulee salattuna eikä koskaan palaa. ──

    async def _spotify(self, nimi, tiedot):
        from . import kauppa, spotify

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        try:
            return await getattr(spotify.hae(self.hass), nimi)(tiedot)
        except (kauppa.KauppaVirhe, spotify.SpotifyVirhe) as e:
            raise Hylatty(str(e), e.tiedot) from None

    async def _musiikki_kayttoonotto(self, tiedot):
        return await self._spotify("kayttoonotto", tiedot)

    # ── 📻 Radiokanavat (radio.py) ──

    async def _radio_aloita(self, tiedot):
        from . import kauppa, radio, spotify

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        try:
            return await radio.aloita(self.hass, tiedot)
        except (kauppa.KauppaVirhe, spotify.SpotifyVirhe) as e:
            raise Hylatty(str(e), e.tiedot) from None

    async def _radio_kanavat(self, _tiedot):
        from . import radio

        return await radio.lue(self.hass)

    async def _spotify_aloita(self, tiedot):
        return await self._spotify("aloita", tiedot)

    async def _spotify_uudelleen(self, tiedot):
        return await self._spotify("uudelleen", tiedot)

    async def _spotify_connect(self, tiedot):
        return await self._spotify("connect_lisaa", tiedot)

    async def _musiikki_synkkaa(self, tiedot):
        return await self._spotify("synkkaa", tiedot)

    async def _spotify_tila(self, tiedot):
        return await self._spotify("tila", tiedot)

    async def _spotify_jatka(self, tiedot):
        return await self._spotify("jatka", tiedot)

    async def _musiikki_kunto(self, tiedot):
        from . import soittosyy

        if tiedot.get("vahvistettu") is True and self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        return await soittosyy.kunto(self.hass, tiedot)

    async def _spotify_peru(self, tiedot):
        return await self._spotify("peru", tiedot)

    # ── 🔊 Kaiuttimet (Niko 27.12.2026) ──────────────────────────────────────
    # Logiikka kaiuttimet.py:ssä; tässä vain syykoodin muunto. Osoitteet ja avain eivät koskaan paluuarvossa.

    async def _kaiutin(self, nimi, tiedot):
        from . import kaiuttimet

        k = self.hass.data.get(kaiuttimet.AVAIN)
        if k is None:
            raise Hylatty("lisaosa_ei_vastaa", {"viesti": "Kaiuttimet eivät ole käynnistyneet Home Assistantissa.",
                                                "ohje": "Käynnistä Home Assistant uudelleen."})
        try:
            return await getattr(k, nimi)(tiedot)
        except kaiuttimet.KaiutinVirhe as e:
            raise Hylatty(str(e), e.tiedot) from None

    async def _kaiuttimet_tila(self, tiedot):
        return {"kaiuttimet_tila": await self._kaiutin("tila", tiedot)}

    async def _kaiuttimet_asenna(self, tiedot):
        if tiedot.get("vahvistettu") is not True:
            raise Hylatty("vahvista", {"viesti": "Vahvista ensin asennus."})
        return await self._kaiutin("asenna", tiedot)

    async def _kaiuttimet_asetukset(self, tiedot):
        return await self._kaiutin("aseta_asetukset", tiedot)

    # ── 🧖 Milloin sauna on lämmin (Niko 28.12.2026, saunaoppi_ha.py). Ei ohjaa kiuasta. ──
    async def _saunaoppi(self, nimi, tiedot):
        from . import saunaoppi_ha

        o = self.hass.data.get(saunaoppi_ha.AVAIN)
        if o is None:
            raise Hylatty("sauna_ei_kaynnissa", {"viesti": "Saunan seuranta ei ole käynnistynyt Home Assistantissa."})
        try:
            r = getattr(o, nimi)(tiedot)
            return r if isinstance(r, dict) else await r
        except saunaoppi_ha.SaunaVirhe as e:
            raise Hylatty(str(e), e.tiedot) from None

    async def _sauna_tila(self, tiedot):
        return await self._saunaoppi("sivu", tiedot)

    async def _sauna_aseta(self, tiedot):
        return await self._saunaoppi("aseta", tiedot)

    async def _sauna_puhuja(self, tiedot):
        return await self._saunaoppi("aseta_puhuja", tiedot)

    async def _sauna_unohda(self, tiedot):
        return await self._saunaoppi("unohda", tiedot)

    async def _sauna_kokeile(self, tiedot):
        return await self._saunaoppi("kokeile", tiedot)

    async def _kaiutin_haku(self, tiedot):
        return await self._kaiutin("haku", tiedot)

    async def _kaiutin_tehtava(self, tiedot):
        return await self._kaiutin("tehtava", tiedot)

    async def _kaiutin_liita(self, tiedot):
        return await self._kaiutin("liita", tiedot)

    async def _kaiutin_aseta(self, tiedot):
        return await self._kaiutin("aseta", tiedot)

    async def _kaiutin_ohjaa(self, tiedot):
        return await self._kaiutin("ohjaa", tiedot)

    async def _kaiutin_kokeile(self, tiedot):
        return await self._kaiutin("kokeile", tiedot)

    async def _kaiutin_kunto(self, tiedot):
        return await self._kaiutin("kunto", tiedot)

    async def _kaiutin_kunto_alusta(self, tiedot):
        return await self._kaiutin("kunto_alusta", tiedot)

    # 🔊 «Soi yhdessä muiden kanssa» (yhdessa.py)
    async def _yhdessa(self, nimi, tiedot):
        from . import yhdessa

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        try:
            return await getattr(yhdessa.hae(self.hass), nimi)(tiedot)
        except yhdessa.YhdessaVirhe as e:
            raise Hylatty(str(e), e.tiedot) from None

    # 🎯 Kaiuttimien tahdistus (tahdistus.py)
    async def _tahdistus(self, nimi, tiedot):
        from . import tahdistus, yhdessa

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        try:
            return await getattr(tahdistus.hae(self.hass), nimi)(tiedot)
        except yhdessa.YhdessaVirhe as e:
            raise Hylatty(str(e), e.tiedot) from None

    async def _kaiutin_tahdistus_tila(self, tiedot):
        return {"tahdistus": await self._tahdistus("tila", tiedot)}

    async def _kaiutin_tahdistus_aloita(self, tiedot):
        return await self._tahdistus("aloita", tiedot)

    async def _kaiutin_tahdistus_vuoro(self, tiedot):
        return await self._tahdistus("vuoro", tiedot)

    async def _kaiutin_tahdistus_tulos(self, tiedot):
        return await self._tahdistus("tulos", tiedot)

    async def _kaiutin_tahdistus_lopeta(self, tiedot):
        return await self._tahdistus("lopeta", tiedot)

    async def _kaiutin_tahdistus_kayta(self, tiedot):
        return await self._tahdistus("kayta", tiedot)

    async def _kaiutin_tahdistus_palauta(self, tiedot):
        return await self._tahdistus("palauta", tiedot)

    async def _kaiutin_tahdistus_taso(self, tiedot):
        return await self._tahdistus("taso", tiedot)

    async def _kaiutin_tahdistus_kuuntele(self, tiedot):
        return await self._tahdistus("kuuntele_kaikki", tiedot)

    async def _kaiutin_tahdistus_saada(self, tiedot):
        return await self._tahdistus("saada", tiedot)

    async def _kaiutin_tahdistus_valmis(self, tiedot):
        return await self._tahdistus("valmis", tiedot)

    async def _kaiutin_yhdessa_tila(self, tiedot):
        return {"yhdessa": await self._yhdessa("tila", tiedot)}

    async def _kaiutin_yhdessa_aseta(self, tiedot):
        return await self._yhdessa("aseta", tiedot)

    async def _kaiutin_yhdessa_viive(self, tiedot):
        return await self._yhdessa("viive", tiedot)

    async def _kaiutin_yhdessa_aani(self, tiedot):
        return await self._yhdessa("aani", tiedot)

    async def _kaiutin_yhdessa_sointi(self, tiedot):
        return await self._yhdessa("sointi", tiedot)

    async def _kaiutin_yhdista(self, tiedot):
        return await self._kaiutin("yhdista", tiedot)

    async def _kaiutin_siirra(self, tiedot):
        return await self._kaiutin("siirra", tiedot)

    async def _kaiutin_sointi(self, tiedot):
        return await self._kaiutin("sointi", tiedot)

    async def _kaiutin_katkaise(self, tiedot):
        return await self._kaiutin("katkaise", tiedot)

    async def _kaiutin_unohda(self, tiedot):
        return await self._kaiutin("unohda", tiedot)

    # ── 🌐 Etäyhteys (1.28.0, Niko 15.12.2026) ─────────────────────────────
    # Logiikka etayhteys.py:ssä; tässä vain syykoodin muunto. Token ei koskaan paluuarvoon.

    async def _etayhteys(self, nimi, tiedot):
        from . import etayhteys

        try:
            return await getattr(etayhteys, nimi)(self.hass, tiedot)
        except etayhteys.EtayhteysVirhe as e:
            raise Hylatty(str(e), getattr(e, "tiedot", None)) from e

    async def _etayhteys_kaynnista(self, tiedot):
        return await self._etayhteys("kaynnista", tiedot)

    async def _etayhteys_pura(self, tiedot):
        return await self._etayhteys("pura", tiedot)

    async def _etayhteys_tila(self, tiedot):
        return await self._etayhteys("tila", tiedot)

    # ── 📡 Z-Wave (1.31.0, Niko 15.12.2026) ──────────────────────────────────
    # Logiikka zwave.py:ssä; tässä vain syykoodin muunto. PIN ei koskaan paluuarvoon.
    # 🔴 Tulos aina avaimen `zwave` alla: sovelluksen tulosrakenteessa on jo `aloitettu`/`ladattu` eri tyyppisinä,
    # ja yksikin ristiriitainen kenttä kaataisi koko vastauksen lukemisen.

    async def _zwave(self, nimi, *args):
        from . import zwave

        try:
            return {"zwave": await getattr(zwave, nimi)(self.hass, *args)}
        except zwave.ZwaveVirhe as e:
            raise Hylatty(str(e)) from None

    # ── 🧵 Thread-radion ohjattu asennus (E1b; thread.py). Vain luku + asennus vahvistuksella. ──
    async def _thread(self, nimi, *args, **kw):
        from . import thread

        try:
            return {"thread": await getattr(thread, nimi)(self.hass, *args, **kw)}
        except thread.ThreadVirhe as e:
            raise Hylatty(str(e)) from None

    async def _portti_8123_tila(self, _tiedot):
        from . import http_tallennus, portti8123

        return {**await portti8123.selvita(self.hass), **await http_tallennus.asetuksen_tila(self.hass, http_tallennus.PORTTI)}

    async def _portti_8123_salli(self, tiedot):
        """Sallii portin 8123 välityksen: HA:n http-asetukseen luotettu välityspalvelin 127.0.0.1 (vain HA:n oma koekäyttö)."""
        from . import http_tallennus, portti8123

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        if tiedot.get("vahvistettu") is not True:
            raise Hylatty("vahvistus_tarvitaan")
        # 🔴 Este ennen kirjoitusta: turha muutos käynnistäisi Home Assistantin ja peruuntuisi viiden minuutin päästä.
        este = await portti8123.este(self.hass)
        if este:
            return {**await portti8123.selvita(self.hass), "tila": este, "uudelleenkaynnistys": False}
        try:
            tulos = await http_tallennus.salli_silmukka(self.hass)
        except http_tallennus.Ristiriita:
            raise Hylatty("http_asetus_ristiriita")
        if tulos is None:
            raise Hylatty("ha_liian_vanha")
        if tulos == "ok":
            await portti8123.kaynnista(self.hass)
        tila = await portti8123.selvita(self.hass)
        tila["uudelleenkaynnistys"] = tulos == "odottaa"
        return tila

    async def _thread_tila(self, _tiedot):
        return await self._thread("tila")

    async def _thread_kaytossa(self):
        from . import thread

        try:
            return await thread.kaytossa(self.hass)
        except thread.ThreadVirhe as e:
            raise Hylatty(str(e)) from None

    @staticmethod
    async def _ip_osoite(host):
        from . import thread

        try:
            return await thread.ratkaise_osoite(host)
        except thread.ThreadVirhe:
            return host

    async def _thread_asenna(self, tiedot):
        host = self._host_kelpaa(str(tiedot.get("host") or ""))
        if not host:
            raise Hylatty("thread_osoite_ei_kelpaa")
        # 🔴 Käytössä olevat portit (ZHA, Z-Wave JS): ei oteta. Kokeen tekee sama Spinel-tunnistus kuin kartoituksessa.
        from . import thread
        from .radioosoite import on_ip

        try:
            kohde = await thread.ratkaise_osoite(host)
        except thread.ThreadVirhe as e:
            raise Hylatty(str(e)) from None
        kaytossa = await self._kaytossa_ip(self._zha_polut() + self._zwave_polut(), [kohde])

        oma = await self._thread_kaytossa()

        async def tarkista(ip, portti):
            from . import laitehaku

            if await self._radio_varattu(ip, portti):
                raise Hylatty("thread_portti_kaytossa")
            # OTBR käyttää jo tätä radiota, tai laite kertoo itse roolin: radion porttiin ei tarvitse koskea.
            if (ip, portti) in oma or laitehaku.thread_rooli(await self._slzb_tiedot(ip), portti):
                return True
            try:
                nopeudet = (int(tiedot.get("nopeus")),)
            except (TypeError, ValueError):
                return False
            return bool(await self._tunnista_thread("socket://%s:%d" % (ip, portti), nopeudet))
        tulos = await self._thread("asenna", kohde, tiedot.get("portti"), tiedot.get("nopeus"), tiedot.get("vahvistettu"),
                                   kaytossa_portit=kaytossa, tarkista=tarkista)
        if tulos["thread"].get("tila") == "aloitettu":
            await self._radioosoite().muista_otbr(tulos["thread"]["radio"], None if on_ip(host) else host)
        return tulos

    # ── 📻 Radio-opas: SLZB-radioiden roolit ja roolin vaihto (HALLINTA 79, slzb.py) ──

    async def _slzb(self, nimi, *args, **kw):
        from . import slzb

        try:
            return {"slzb": await getattr(slzb, nimi)(self.hass, *args, **kw)}
        except slzb.SlzbVirhe as e:
            raise Hylatty(str(e)) from None

    async def _slzb_osoite(self, tiedot):
        """Yksityinen osoite (IP tai .local) → IP. ZHA:n sokettiyhteydet vertaillaan IP:llä."""
        from . import thread

        host = self._host_kelpaa(str(tiedot.get("host") or ""))
        if not host:
            raise Hylatty("slzb_osoite_ei_kelpaa")
        try:
            ip = await thread.ratkaise_osoite(host)
        except thread.ThreadVirhe:
            raise Hylatty("slzb_osoite_ei_kelpaa") from None
        # 🔴 Ratkaistunkin osoitteen on oltava yksityinen: .local-nimi ei saa johtaa julkiseen osoitteeseen.
        if not self._host_kelpaa(ip):
            raise Hylatty("slzb_osoite_ei_kelpaa")
        return ip

    def _zha_haku(self):
        """Callback: (ip, portti) → ZHA-merkintöjen tunnukset, jotka käyttävät tätä radiota."""
        async def haku(ip, portti):
            ulos = []
            for e in self.hass.config_entries.async_entries("zha"):
                laite = dict(dict(getattr(e, "data", None) or {}).get("device") or {})
                if laite.get("path") and (ip, int(portti)) in await self._kaytossa_ip([str(laite["path"])], [ip]):
                    ulos.append(e.entry_id)
            return ulos
        return haku

    async def _slzb_radiot(self, tiedot):
        ip = await self._slzb_osoite(tiedot)
        return await self._slzb("radiot", ip, zha_haku=self._zha_haku())

    async def _nimet_yksilolliset(self):
        """🔴 Kaksi SLZB:tä samalla nimellä: radioihin ei kosketa ennen kuin nimet ovat eri (radioosoite.samannimiset)."""
        from .radioosoite import jasenna, on_mdns

        nimella = [o for o in map(jasenna, self._zha_polut() + self._zwave_polut()) if o and on_mdns(o[1])]
        if nimella and await self._radioosoite().ilmoita_samannimiset():
            raise Hylatty("radio_sama_nimi")

    async def _radio_varattu(self, ip, portti):
        """🔴 Onko radio (ip, portti) Zigbeen tai Z-Waven käytössä? Nimi ja IP eivät riitä: kahdella samanmallisella SLZB:llä on sama
        oletusnimi, ja nimi voi ratketa toiseen laitteeseen. Siksi verrataan laitteen omaa MACia (/ha_info) käytössä olevan laitteen
        MACiin (radioosoite.muisti tai laite itse). Ei varmuutta → Hylatty: epäselvässä ei kosketa."""
        from .radioosoite import jasenna

        ro = self._radioosoite()

        async def mac(host):
            return self._mac_avain((await self._slzb_tiedot(host) or {}).get("mac"))
        polut = [("zha", p) for p in self._zha_polut()] + [("zwave", p) for p in self._zwave_polut()]
        await self._nimet_yksilolliset()
        for lahde, polku in polut:
            o = jasenna(polku)
            if not o or o[2] != int(portti):
                continue
            hostit = {h for h, _p in await self._kaytossa_ip([polku])}
            if ip in hostit:
                return True
            omat = {self._mac_avain(ro.muisti.get(lahde)), *[await mac(h) for h in sorted(hostit)]} - {None}
            kohde = await mac(ip)
            if not kohde or not omat:
                raise Hylatty("radio_kaytto_ei_selvilla")
            if kohde in omat:
                return True
        return False

    async def _slzb_rooli_vaihda(self, tiedot):
        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        ip = await self._slzb_osoite(tiedot)
        # 🔴 Käytössä olevaan Zigbee- tai Z-Wave-radioon ei kirjoiteta ohjelmistoa millään luvalla (Home 1, 23.12.2026).
        if tiedot.get("vahvistettu") is True and tiedot.get("radio") in (0, 1, "0", "1") \
                and await self._radio_varattu(ip, 6638 + 1000 * int(tiedot["radio"])):
            raise Hylatty("thread_portti_kaytossa")
        return await self._slzb("vaihda", ip, tiedot.get("radio"), str(tiedot.get("rooli") or ""), tiedot.get("vahvistettu"),
                                poista_zha=tiedot.get("poista_zha") is True, zha_haku=self._zha_haku(),
                                varatut=await self._kaytossa_ip(self._zwave_polut(), [ip]))

    async def _slzb_rooli_tila(self, _tiedot):
        return await self._slzb("tila")

    async def _zwave_tila(self, _tiedot):
        return await self._zwave("tila", self._zha_polut())

    async def _zwave_asenna(self, tiedot):
        polku = str(tiedot.get("polku") or "")
        from .radioosoite import jasenna

        o = jasenna(polku)
        if o and o[0] == "tcp":
            # 📡 Laitteen varmistettu mDNS-nimi IP:n sijaan (radioosoite.py).
            polku = "tcp://%s:%d" % (await self._radioosoite().parempi(o[1]), o[2])
        return await self._zwave("asenna", polku)

    async def _zwave_liitos(self, tiedot):
        return await self._zwave("liitos", str(tiedot.get("tapa") or "lisaa"), tiedot.get("qr"))

    async def _zwave_pin(self, tiedot):
        return await self._zwave("pin", tiedot.get("pin"))

    async def _zwave_lopeta(self, _tiedot):
        return await self._zwave("lopeta")

    async def _zwave_vaihda_radio(self, tiedot):
        """Z-Wave-verkko uudelle radiolle (HA:n «Migrate controller», zwave.py). Verkkoradio laitteen nimellä."""
        polku = str(tiedot.get("polku") or "")
        from .radioosoite import jasenna

        o = jasenna(polku)
        if o and o[0] == "tcp":
            polku = "tcp://%s:%d" % (await self._radioosoite().parempi(o[1]), o[2])
        return await self._zwave("vaihda_radio", polku)

    # ── ☁️ Pilvivarmuuskopio (klevra-home, Niko 17.12.2026 klo 7.35 «Hyväksyn»; pilvivarmuus.py, backup.py) ─────────────
    # HA tekee, salaa, ajastaa ja palauttaa; agentti «Klevra-pilvi» (klevra.pilvi) siirtää tiedoston R2:een.
    # 🔴 Salausavain ei lähde selväkielisenä: vain puhelimen X25519-avaimella salattuna (pilvivarmuus.salaa).

    PILVI_AGENTTI = "klevra.pilvi"

    def _varmuus_manageri(self):
        try:
            from homeassistant.components.backup.const import DATA_MANAGER
        except ImportError:
            raise Hylatty("pilvivarmuus_vaatii_ha") from None
        m = self.hass.data.get(DATA_MANAGER)
        if m is None:
            raise Hylatty("pilvivarmuus_vaatii_ha")
        return m

    def _varmuus_salasana(self, m):
        """HA:n varmuuskopioavain. Puuttuessa luodaan HA:n omaan muotoon (7 × 4 merkkiä); olemassa olevaa ei koskaan vaihdeta."""
        from . import pilvivarmuus as P

        nykyinen = m.config.data.create_backup.password
        if nykyinen:
            return nykyinen
        uusi = P.uusi_salasana()
        m.config.update(create_backup={"password": uusi})
        return uusi

    # ── 👤 Vuokralaite: HA:n käyttäjät ja laitteen kunto (kayttajat.py) [Niko 17.12.2026 ~8.15] ──────────────
    #
    # 🔴 Rajat ovat kayttajat.py:ssä ja tässä: ryhmä aina system-users, ei luontia ilman omistajaa, vaihto ja esto
    # vain Klevran luomille. Salasana ei palaa tuloksessa (suorita() palauttaa vain tämän funktion arvon).

    def _auth_provider(self):
        from homeassistant.auth.providers import homeassistant as auth_ha

        return auth_ha.async_get_provider(self.hass)

    def _kayttajavarasto(self):
        if getattr(self, "_kv", None) is None:
            from homeassistant.helpers.storage import Store

            self._kv = Store(self.hass, 1, "klevra.kayttajat")
        return self._kv

    async def _klevra_idt(self):
        d = await self._kayttajavarasto().async_load() or {}
        return [str(x) for x in d.get("idt") or [] if x]

    async def _kayttajat(self, _tiedot):
        from .kayttajat import nakyvat, rivi

        idt = await self._klevra_idt()
        return {"kayttajat": [rivi(u, idt) for u in nakyvat(await self.hass.auth.async_get_users())]}

    async def _kayttaja_luo(self, tiedot):
        from .kayttajat import RYHMA, KayttajaVirhe, nakyvat, rivi, tarkista_luonti

        auth = self.hass.auth
        idt = await self._klevra_idt()
        provider = self._auth_provider()
        olemassa = []
        for u in nakyvat(await auth.async_get_users()):
            for c in u.credentials or []:
                if c.auth_provider_type == provider.type:
                    olemassa.append((c.data or {}).get("username", ""))
        try:
            nimi, tunnus, salasana, lahi = tarkista_luonti(
                tiedot, olemassa, len(idt), await auth.async_get_owner() is not None)
        except KayttajaVirhe as e:
            raise Hylatty(str(e)) from None
        user = await auth.async_create_user(nimi, group_ids=[RYHMA], local_only=lahi)
        # Puolustus syvyydessä: HA tekee ensimmäisestä käyttäjästä omistajan. Omistaja tarkistettiin yllä, mutta
        # jos HA:n tila muuttui välissä, luotua adminia ei jätetä voimaan.
        if user.is_owner or user.is_admin:
            await auth.async_remove_user(user)
            raise Hylatty("ei_omistajaa")
        try:
            await provider.async_add_auth(tunnus, salasana)
            tunnistus = await provider.async_get_or_create_credentials({"username": tunnus})
            await auth.async_link_user(user, tunnistus)
        except Exception as e:  # noqa: BLE001
            await auth.async_remove_user(user)
            # 🔴 Viestiin vain poikkeuksen laji: HA:n virheteksti voi sisältää tunnuksen, ei koskaan salasanaa,
            # mutta lokiin ja tulokseen ei viedä mitään syötteestä peräisin olevaa.
            raise Hylatty("tunnuksen_luonti_epaonnistui", {"virhe": type(e).__name__}) from None
        await self._kayttajavarasto().async_save({"idt": idt + [user.id]})
        return {"kayttaja": rivi(user, idt + [user.id])}

    async def _klevran_kayttaja(self, tiedot):
        from .kayttajat import KayttajaVirhe, klevran_kayttaja

        try:
            kid = klevran_kayttaja(tiedot.get("kayttaja_id"), await self._klevra_idt())
        except KayttajaVirhe as e:
            raise Hylatty(str(e)) from None
        user = await self.hass.auth.async_get_user(kid)
        if user is None:
            raise Hylatty("kayttaja_ei_loydy")
        if user.is_owner or user.is_admin:
            # Varasto ei voi tehdä omistajasta tai administa vaihdettavaa, vaikka id päätyisi sinne.
            raise Hylatty("ei_klevran_kayttaja")
        return user

    async def _kayttaja_salasana(self, tiedot):
        from .kayttajat import KayttajaVirhe, tarkista_salasana

        user = await self._klevran_kayttaja(tiedot)
        try:
            salasana = tarkista_salasana(tiedot.get("salasana"))
        except KayttajaVirhe as e:
            raise Hylatty(str(e)) from None
        provider = self._auth_provider()
        tunnus = next(((c.data or {}).get("username") for c in user.credentials or []
                       if c.auth_provider_type == provider.type), None)
        if not tunnus:
            raise Hylatty("tunnus_puuttuu")
        await provider.async_change_password(tunnus, salasana)
        return {"kayttaja_id": user.id, "vaihdettu": True}

    async def _omistaja_salasana_aseta(self, tiedot):
        """🔑 HALLINTA 66: haltuunotossa merkityn omistajan uusi salasana (haltuunotto.py). Ei käyttäjän id:tä syötteessä."""
        from .haltuunotto import HaltuunottoVirhe, kayttajatunnus, kohde, merkitty_id
        from .kayttajat import KayttajaVirhe, tarkista_salasana

        try:
            salasana = tarkista_salasana(tiedot.get("salasana"))
        except KayttajaVirhe as e:
            raise Hylatty(str(e)) from None
        kid = await merkitty_id(self.hass)
        try:
            user = kohde(await self.hass.auth.async_get_user(kid) if kid else None, kid)
        except HaltuunottoVirhe as e:
            raise Hylatty(str(e)) from None
        provider = self._auth_provider()
        tunnus = kayttajatunnus(user, provider.type)
        if not tunnus:
            raise Hylatty("tunnus_puuttuu")
        await provider.async_change_password(tunnus, salasana)
        return {"vaihdettu": True, "tunnus": tunnus}

    async def _kayttaja_esta(self, tiedot):
        from .kayttajat import rivi

        user = await self._klevran_kayttaja(tiedot)
        aktiivinen = tiedot.get("aktiivinen")
        if not isinstance(aktiivinen, bool):
            raise Hylatty("aktiivinen_puuttuu")
        if aktiivinen:
            await self.hass.auth.async_activate_user(user)
        else:
            # HA kumoaa samalla käyttäjän refresh-tokenit (auth/__init__.py async_deactivate_user).
            await self.hass.auth.async_deactivate_user(user)
        return {"kayttaja": rivi(user, await self._klevra_idt())}

    def _supervisor_tiedot(self):
        if "hassio" not in set(getattr(self.hass.config, "components", set()) or set()):
            return None, None
        from homeassistant.components.hassio import get_host_info, get_os_info

        return get_host_info(self.hass), get_os_info(self.hass)

    async def _laite_kunto(self, _tiedot):
        from .kayttajat import kunto

        host, os_info = self._supervisor_tiedot()
        try:
            from homeassistant.const import __version__ as core_versio
        except Exception:  # noqa: BLE001 — testit ilman Home Assistantia
            core_versio = None
        return {"kunto": kunto(host, os_info, core_versio), "supervisor": host is not None or os_info is not None}

    async def _shelly_tuo(self, tiedot):
        """🏠 HALLINTA 85 (Shelly Cloud -apuri, Niko 19.12.2026): lisää Shellyt HA:han paikallisesti pilven kertomalla IP-osoitteella.

        {laitteet: [{id, host, nimi?, huone?}] (≤ 25), nimet: bool, luo_huoneet: bool, sijoita: bool}
        → {tulokset: [{id, tulos, syy?}], huoneita_luotu: n}. `tulos` on lisatty / jo_haessa / ei_vastaa / vaatii_tunnuksen / lisaa_kasin /
        lomake_ei_tuettu / osoite_ei_kelpaa / syy_ei_selvinnyt. Käyttää HA:n omaa shelly-lomaketta (`user` + `host`, tai uudessa HA:ssa `user`-valinta → «manual» → `user_manual` + `host`); jos ensimmäinen vaihe on
        jokin muu, laitetta ei yritetä (lomake_ei_tuettu) — ei arvata. 🔴 Osoitteet eivät mene lokiin eikä tulokseen. Käyttäjän oma nimi ja huone
        säilyvät: nimeä ei ylikirjoiteta, jos laitteella on jo name_by_user, eikä huonetta, jos alue on jo asetettu.
        """
        import asyncio

        from homeassistant.helpers import area_registry, device_registry

        from . import ipvahti
        from . import shellytuo as ST

        syote = tiedot.get("laitteet")
        if not isinstance(syote, list) or not syote:
            raise Hylatty("laitteet_puuttuvat")
        laitteet = [l for l in (ST.siisti_laite(x) for x in syote[: ST.MAKS_LAITTEITA]) if l]
        if not laitteet:
            raise Hylatty("laitteet_puuttuvat")
        nimet, luo, sijoita = bool(tiedot.get("nimet")), bool(tiedot.get("luo_huoneet")), bool(tiedot.get("sijoita"))
        entryt = self.hass.config_entries
        ar, dr = area_registry.async_get(self.hass), device_registry.async_get(self.hass)
        luotu = 0
        tulokset = []
        arp = None
        for l in laitteet:
            tulos, syy = ST.SYY_EI_SELVINNYT, None
            try:
                if not l["host"] and l["mac"]:
                    # 📌 HALLINTA 92: pilvi ei kertonut osoitetta → haetaan MAC:lla kodin ARP-taulusta (vain yksiselitteinen yksityinen osoite)
                    if arp is None:
                        arp = ipvahti.lue_arp(self._arp_teksti())
                    l["host"] = ST.osoite_macille(arp, l["mac"]) or ""
                    if not l["host"]:
                        tulokset.append({"id": l["id"], "tulos": ST.EI_OSOITETTA})
                        continue
                if not ST.yksityinen_ipv4(l["host"]):
                    tulos = ST.OSOITE_EI_KELPAA
                elif any(str((e.data or {}).get("host") or "") == l["host"] for e in entryt.async_entries("shelly")):
                    tulos = ST.JO_HAESSA
                else:
                    async def _lisaa():
                        alku = await entryt.flow.async_init("shelly", context={"source": "user"})
                        laji = ST.lomakkeen_laji(alku)
                        if laji is None:
                            if alku.get("flow_id") and _arvo(alku.get("type")) not in ("create_entry", "abort"):
                                entryt.flow.async_abort(alku["flow_id"])
                            return ST.LOMAKE_EI_TUETTU, None, None
                        flow_id = alku["flow_id"]
                        self.omat_flowt.add(flow_id)
                        try:
                            if laji == "valinta":   # uusi HA: löydettyjen laitteiden lista → «lisää käsin» (user_manual)
                                vali = await entryt.flow.async_configure(flow_id, {"device": ST.KASIN_VALINTA})
                                if ST.lomakkeen_laji(vali) != "manuaali":
                                    if _arvo(vali.get("type")) not in ("create_entry", "abort"):
                                        entryt.flow.async_abort(vali.get("flow_id") or flow_id)
                                    return ST.LOMAKE_EI_TUETTU, None, None
                            vast = await entryt.flow.async_configure(flow_id, {"host": l["host"]})
                        finally:
                            self.omat_flowt.discard(flow_id)
                        luokka, abort_syy = ST.luokittele_vastaus(vast)
                        if _arvo(vast.get("type")) == "form" and vast.get("flow_id"):
                            entryt.flow.async_abort(vast["flow_id"])   # ei jätetä roikkumaan: käyttäjä ei näe lomaketta
                        entry = vast.get("result") if luokka == ST.LISATTY else None
                        return luokka, abort_syy, getattr(entry, "entry_id", None)

                    tulos, syy, entry_id = await asyncio.wait_for(_lisaa(), timeout=40)
                    if tulos == ST.LISATTY and entry_id and (nimet or sijoita):
                        laite = None
                        for _ in range(10):   # laite ilmestyy rekisteriin, kun entry on käynnistynyt
                            laitteet_rek = device_registry.async_entries_for_config_entry(dr, entry_id)
                            if laitteet_rek:
                                laite = laitteet_rek[0]
                                break
                            await asyncio.sleep(1)
                        if laite is not None:
                            muutos = {}
                            if nimet and l["nimi"] and not laite.name_by_user:
                                muutos["name_by_user"] = l["nimi"]
                            if sijoita and l["huone"] and not laite.area_id:
                                alue = ST.etsi_alue(ar.async_list_areas(), l["huone"])
                                if alue is None and luo:
                                    alue = ar.async_create(l["huone"])
                                    luotu += 1
                                if alue is not None:
                                    muutos["area_id"] = alue.id
                            if muutos:
                                laiterekisteri.paivita_laite(dr, laite, **muutos)
            except asyncio.TimeoutError:
                tulos, syy = ST.EI_VASTAA, "aikakatkaisu"
            except Exception as virhe:  # noqa: BLE001 — yksi laite ei kaada muita; vain tyyppi kerrotaan (ei osoitetta)
                tulos, syy = ST.SYY_EI_SELVINNYT, type(virhe).__name__
            tulokset.append({"id": l["id"], "tulos": tulos, **({"syy": syy} if syy else {})})
        return {"tulokset": tulokset, "huoneita_luotu": luotu}

    @staticmethod
    def _arp_teksti():
        try:
            with open("/proc/net/arp", encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    async def _shelly_ble(self, tiedot):
        """📌 HALLINTA 95 (Shelly BLU, Niko 19.12.2026): Gen2+ Shellyn Bluetooth-skanneri päälle (`ble_scanner_mode`), yksi laite kerrallaan.

        {laitteet: [{id, mac}] (≤ 10), tila?: "auto" | "passive" (oletus auto)} → {tulokset: [{id, tulos}]}. `tulos`: asetettu / jo_asetettu (skanneri
        oli jo päällä, valintaa ei ylikirjoiteta) / ei_loydy / ei_tuettu / ei_varmistunut / syy_ei_selvinnyt. Optio asetetaan entryyn ja entry ladataan
        uudelleen; HA asentaa laitteelle skriptin (laite voi käynnistyä uudelleen). 🔴 MAC ei mene tulokseen eikä lokiin.
        """
        import asyncio

        from . import shellyble as SB
        from . import shellyip as SI

        syote = tiedot.get("laitteet")
        if not isinstance(syote, list) or not syote:
            raise Hylatty("laitteet_puuttuvat")
        laitteet = [l for l in (SB.siisti_laite(x) for x in syote[: SB.MAKS_LAITTEITA]) if l]
        if not laitteet:
            raise Hylatty("laitteet_puuttuvat")
        tila = SB.siisti_tila(tiedot.get("tila"))
        entryt = self.hass.config_entries
        tulokset = []
        for l in laitteet:
            tulos = SB.SYY_EI_SELVINNYT
            try:
                entry = SI.entry_macilla(entryt.async_entries("shelly"), l["mac"])
                data = getattr(entry, "runtime_data", None)
                if entry is None:
                    tulos = SB.EI_LOYDY
                elif getattr(getattr(data, "rpc", None), "device", None) is None or not getattr(data, "rpc_supports_scripts", False) or getattr(data, "rpc_zigbee_firmware", False):
                    tulos = SB.EI_TUETTU
                elif str((entry.options or {}).get(SB.SKANNERI_AVAIN, SB.SKANNERI_POIS)) != SB.SKANNERI_POIS:
                    tulos = SB.JO_ASETETTU
                else:
                    entryt.async_update_entry(entry, options={**dict(entry.options or {}), SB.SKANNERI_AVAIN: tila})
                    await asyncio.wait_for(entryt.async_reload(entry.entry_id), timeout=40)
                    tulos = SB.ASETETTU if _arvo(entry.state) == "loaded" else SB.EI_VARMISTUNUT
            except asyncio.TimeoutError:
                tulos = SB.EI_VARMISTUNUT
            except Exception as virhe:  # noqa: BLE001 — yksi virhe ei kaada muita; osoitetta ei kirjata
                _LOGGER.warning("shelly_ble epäonnistui (%s)", type(virhe).__name__)
            tulokset.append({"id": l["id"], "tulos": tulos})
        return {"tulokset": tulokset}

    async def _bthome_hyvaksy(self, tiedot):
        """📌 HALLINTA 95: hyväksy `bthome`-löydöt, joiden MAC on annetussa listassa (kodin Shelly Cloud -laitelista).

        {macit: [12 heksaa] (≤ 300)} → {lisatty, salattu, epaonnistui}: määrät. Muita löytöjä ei koskaan hyväksytä; salatut jäävät käyttäjälle
        (avainta ei haeta). 🔴 MAC:t eivät mene tulokseen eikä lokiin.
        """
        from . import shellyble as SB

        macit = SB.siisti_macit(tiedot.get("macit"))
        if not macit:
            raise Hylatty("macit_puuttuvat")
        huoneet = {m: n for m, n in SB.siisti_huoneet(tiedot.get("huoneet")).items() if m in macit}
        entryt = self.hass.config_entries
        lisatty = salattu = epaonnistui = 0
        muita_valmis = muita_salattu = 0
        uudet_entryt = set()   # tässä kierroksessa luodut entryt: vain niiden laitteille asetetaan huone
        for f in list(entryt.flow.async_progress()):
            if f.get("handler") != "bthome":
                continue
            if SB.flow_mac(f) not in macit:
                # 📌 Diagnostiikka (Niko 20.12.2026, BLU Motion puuttuu): HA näkee bthome-löydön, jota ei ole hyväksyntälistalla. Vain määrät, ei MAC:ia; löytöön ei kosketa.
                muu = SB.flow_laji(f)
                if muu == "valmis":
                    muita_valmis += 1
                elif muu == "salattu":
                    muita_salattu += 1
                continue
            laji = SB.flow_laji(f)
            if laji == "salattu":
                salattu += 1
            elif laji == "valmis":
                flow_id = f.get("flow_id")
                self.omat_flowt.add(flow_id)
                try:
                    vast = await entryt.flow.async_configure(flow_id, {})
                    if _arvo(vast.get("type")) == "create_entry":
                        lisatty += 1
                        uusi_id = getattr(vast.get("result"), "entry_id", None)
                        if uusi_id:
                            uudet_entryt.add(uusi_id)
                    else:
                        epaonnistui += 1
                except Exception as virhe:  # noqa: BLE001
                    epaonnistui += 1
                    _LOGGER.warning("bthome_hyvaksy epäonnistui (%s)", type(virhe).__name__)
                finally:
                    self.omat_flowt.discard(flow_id)
        tulos = {"lisatty": lisatty, "salattu": salattu, "epaonnistui": epaonnistui}
        if muita_valmis:
            tulos["muita_valmis"] = muita_valmis
        if muita_salattu:
            tulos["muita_salattu"] = muita_salattu
        if huoneet:
            # 📌 Huonealue Shelly Cloudin huoneesta (Niko 20.12.2026): vain olemassa oleva samanniminen alue ja VAIN laitteelle, jonka tämä kierros juuri loi.
            #    Aiemmin lisättyjen laitteiden huoneeseen ei koskaan kosketa (Niko: huoneet palasivat Shellyn huoneisiin; käyttäjän valintaa ei kumota).
            if lisatty and uudet_entryt:
                import asyncio

                await asyncio.sleep(SB.LAITE_ODOTUS_S)   # uusi laite ehtii rekisteriin
            tulos["alue_asetettu"], tulos["alue_ei_loydy"] = self._bthome_alueet(huoneet, uudet_entryt)
        return tulos

    def _bthome_alueet(self, huoneet, uudet_entryt):
        """bthome-entryjen laitteille, joilla ei ole aluetta, asetetaan Shelly Cloudin huoneen nimeä vastaava OLEMASSA OLEVA HA-alue. Alueita ei luoda.

        Palauttaa (asetettu, ei_loydy): määrät. Ei muuta jo asetettua aluetta. 🔴 MAC:t ja huoneiden nimet eivät mene lokiin eikä tulokseen.
        """
        from homeassistant.helpers import area_registry, device_registry

        from . import laiterekisteri as LR
        from . import shellyble as SB

        dr = device_registry.async_get(self.hass)
        ar = area_registry.async_get(self.hass)
        asetettu = ei_loydy = 0
        for entry in self.hass.config_entries.async_entries("bthome"):
            if getattr(entry, "entry_id", None) not in uudet_entryt:
                continue
            huone = huoneet.get(SB.siisti_mac(getattr(entry, "unique_id", None)))
            if not huone:
                continue
            for laite in LR.laitteet_entrylle(dr, entry.entry_id):
                if getattr(laite, "area_id", None):
                    continue
                alue = ar.async_get_area_by_name(huone)
                if alue is None:
                    ei_loydy += 1
                    continue
                laiterekisteri.paivita_laite(dr, laite, area_id=alue.id)
                asetettu += 1
                _LOGGER.info("bthome: huone asetettu uudelle laitteelle %s (alue %s)", laite.id, alue.id)   # ei MAC:ia eikä nimeä
        return asetettu, ei_loydy

    async def _shelly_kiintea_ip(self, tiedot):
        """📌 HALLINTA 90 (Shelly-apuri erä 4, Niko 19.12.2026): Gen2+ Shellyn kiinteä IP tai paluu automaattiseen osoitteeseen (shellyip.py).

        {laitteet: [{id, mac, palauta?: true | ip, netmask, gw, nameserver}] (≤ 10)} → {tulokset: [{id, tulos, syy?}]}.
        Laite löytyy HA:n shelly-entrystä MAC:lla (unique_id). Vain Gen2+ (RPC). Osoite tarkistetaan (aliverkko, ARP-varattu), asetus lähetetään,
        uusi osoite varmistetaan `Shelly.GetDeviceInfo`-kutsulla (MAC täsmää) ja vasta sitten entryn `host` vaihdetaan. Jos laite ei vastaa uudessa
        osoitteessa, yritetään palauttaa DHCP vanhassa osoitteessa. 🔴 Osoitteet ja MAC:t eivät mene lokiin eikä tulokseen.
        """
        import asyncio

        from . import ipvahti
        from . import shellyip as SI

        syote = tiedot.get("laitteet")
        if not isinstance(syote, list) or not syote:
            raise Hylatty("laitteet_puuttuvat")
        laitteet = [l for l in (SI.siisti_laite(x) for x in syote[: SI.MAKS_LAITTEITA]) if l]
        if not laitteet:
            raise Hylatty("laitteet_puuttuvat")
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        entryt = self.hass.config_entries
        istunto = async_get_clientsession(self.hass)
        arp = ipvahti.lue_arp(self._arp_teksti())
        tulokset = []
        for l in laitteet:
            tulos, syy = SI.SYY_EI_SELVINNYT, None
            try:
                shellyt = entryt.async_entries("shelly")
                entry = SI.entry_macilla(shellyt, l["mac"])
                if not l["palauta"]:
                    vika = SI.tarkista_osoitteet(l["ip"], l["netmask"], l["gw"], l["nameserver"])
                else:
                    vika = None
                data = getattr(entry, "runtime_data", None)
                rpc = getattr(getattr(data, "rpc", None), "device", None)
                if vika:
                    tulos, syy = SI.OSOITE_EI_KELPAA, vika
                elif entry is None:
                    tulos = SI.EI_LOYDY
                elif rpc is None:
                    tulos = SI.EI_TUETTU
                elif not getattr(rpc, "initialized", False):
                    tulos = SI.EI_VASTAA
                elif not l["palauta"] and (
                    any(str((e.data or {}).get("host") or "") == l["ip"] and e is not entry for e in shellyt)
                    or (arp.get(l["ip"]) not in (None, "-") and arp.get(l["ip"]) != ":".join(l["mac"][i:i + 2] for i in range(0, 12, 2)))
                ):
                    tulos = SI.VARATTU
                else:
                    vanha = str((entry.data or {}).get("host") or "")
                    try:
                        await asyncio.wait_for(rpc.call_rpc("WiFi.SetConfig", SI.sta_asetus(l)), timeout=15)
                        lahetetty = True
                    except asyncio.TimeoutError:
                        lahetetty = True   # laite voi vaihtaa osoitetta ennen vastausta: varmistus ratkaisee
                    except Exception as virhe:  # noqa: BLE001 — RpcCallError = laite hylkäsi; muu = yhteys katkesi
                        lahetetty = type(virhe).__name__ not in ("RpcCallError", "InvalidAuthError")
                        if not lahetetty:
                            tulos, syy = SI.HYLATTY, type(virhe).__name__
                    if lahetetty:
                        if l["palauta"]:
                            tulos = SI.PALAUTETTU   # uusi osoite on reitittimen antama; ipvahti löytää laitteen MAC:lla, jos osoite vaihtuu
                        else:
                            ok = False
                            for _ in range(14):
                                await asyncio.sleep(3)
                                try:
                                    async with istunto.get(f"http://{l['ip']}/rpc/Shelly.GetDeviceInfo", timeout=4) as r:
                                        tieto = await r.json(content_type=None)
                                    if "".join(c for c in str((tieto or {}).get("mac") or "").lower() if c in "0123456789abcdef") == l["mac"]:
                                        ok = True
                                        break
                                except Exception:  # noqa: BLE001 — ei vielä uudessa osoitteessa
                                    continue
                            if ok:
                                entryt.async_update_entry(entry, data={**dict(entry.data), "host": l["ip"]})
                                self.hass.async_create_task(entryt.async_reload(entry.entry_id))
                                tulos = SI.ASETETTU
                            else:
                                tulos, syy = SI.EI_VARMISTUNUT, "ei_vastaa_uudessa_osoitteessa"
                                try:   # yritetään palauttaa DHCP vanhasta osoitteesta (jos laite ei ehtinyt siirtyä)
                                    if vanha:
                                        async with istunto.post(f"http://{vanha}/rpc/WiFi.SetConfig", json=SI.sta_asetus({"palauta": True}), timeout=6):
                                            pass
                                        syy = "palautusta_yritetty"
                                except Exception:  # noqa: BLE001
                                    pass
            except Exception as virhe:  # noqa: BLE001 — yksi laite ei kaada muita; vain tyyppi kerrotaan (ei osoitetta)
                tulos, syy = SI.SYY_EI_SELVINNYT, type(virhe).__name__
            tulokset.append({"id": l["id"], "tulos": tulos, **({"syy": syy} if syy else {})})
        return {"tulokset": tulokset}

    async def _ha_liittymat(self):
        """HA:n verkkoliittymät (Supervisor network/info, vain luku) → [{osoite: "ip/etuliite", gw, dns: [..]}] tai None (ei Supervisoria / tieto puuttuu / virhe).
        Vain käytössä olevat ja yhdistetyt IPv4-liittymät, joilla on osoite ja yhdyskäytävä. Fail-closed: mikä tahansa poikkeama → None → «kysy_kasin». Ei lokiin."""
        try:
            from . import etayhteys

            info = await etayhteys._supervisor(self.hass).network.info()
            ulos = []
            for i in getattr(info, "interfaces", None) or []:
                v4 = getattr(i, "ipv4", None)
                if not (getattr(i, "enabled", False) and getattr(i, "connected", False)) or v4 is None:
                    continue
                osoitteet = list(getattr(v4, "address", None) or [])
                gw = getattr(v4, "gateway", None)
                if not osoitteet or gw is None:
                    continue
                ulos.append({"osoite": str(osoitteet[0]), "gw": str(gw), "dns": [str(n) for n in (getattr(v4, "nameservers", None) or [])]})
            return ulos or None
        except Exception:  # noqa: BLE001 — ei Supervisoria, rajapinta vaihtunut tai muu virhe: kysytään käsin
            return None

    async def _shelly_kiintea_ip_ehdotus(self, tiedot):
        """📌 HALLINTA 97 (Niko 19.12.2026, Home 1: käsin painettava, laitekohtainen vahvistus): ehdotus kiinteäksi osoitteeksi. VAIN LUKU.

        {laitteet: [{id, mac, gw?, netmask?, nameserver?}] (≤ 10)} → {tulokset: [{id, tulos, ehdotus?: {ip, netmask, gw, nameserver, lahde: ha|kayttaja}, syy?}]}.
        Laitteelta luetaan vain sen OMA osoite ja tila (`WiFi.GetStatus` sta_ip, `WiFi.GetConfig` sta.ipv4mode). Yhdyskäytävä, peite ja DNS haetaan HA:n omista
        verkkotiedoista (Supervisor network/info, vain luku); käyttäjän antama `gw` on varakeino. Epävarma tieto → tulos `kysy_kasin`. Ehdotus vain, kun laite on
        dhcp:ssä, oma osoite on yhdyskäytävän aliverkossa eikä ARP kerro osoitteen olevan toisen laitteen. Mitään ei muuteta. 🔴 MAC ei mene tulokseen eikä lokiin; osoitteet menevät vain tulokseen, jonka asukas hyväksyy ennen muutosta.
        """
        import asyncio

        from . import ipvahti
        from . import shellyip as SI

        syote = tiedot.get("laitteet")
        if not isinstance(syote, list) or not syote:
            raise Hylatty("laitteet_puuttuvat")
        pyynnot = [p for p in (SI.siisti_ehdotuspyynto(x) for x in syote[: SI.MAKS_LAITTEITA]) if p]
        if not pyynnot:
            raise Hylatty("laitteet_puuttuvat")
        arp = ipvahti.lue_arp(self._arp_teksti())
        shellyt = self.hass.config_entries.async_entries("shelly")
        liittymat = await self._ha_liittymat() if any(not p["gw"] for p in pyynnot) else None
        tulokset = []
        for p in pyynnot:
            tulos, ehdotus, syy = SI.SYY_EI_SELVINNYT, None, None
            try:
                entry = SI.entry_macilla(shellyt, p["mac"])
                data = getattr(entry, "runtime_data", None)
                rpc = getattr(getattr(data, "rpc", None), "device", None)
                if entry is None:
                    tulos = SI.EI_LOYDY
                elif rpc is None:
                    tulos = SI.EI_TUETTU
                elif not getattr(rpc, "initialized", False):
                    tulos = SI.EI_VASTAA
                else:
                    tila = await asyncio.wait_for(rpc.call_rpc("WiFi.GetStatus"), timeout=10)
                    konf = await asyncio.wait_for(rpc.call_rpc("WiFi.GetConfig"), timeout=10)
                    oma = str((tila or {}).get("sta_ip") or "").strip()
                    tulos, ehdotus, syy = SI.laske_ehdotus(tila, konf, p, arp.get(oma), liittymat)
            except asyncio.TimeoutError:
                tulos = SI.EI_VASTAA
            except Exception as virhe:  # noqa: BLE001 — yksi laite ei kaada muita; vain tyyppi kerrotaan (ei osoitetta)
                tulos, syy = SI.SYY_EI_SELVINNYT, type(virhe).__name__
            tulokset.append({"id": p["id"], "tulos": tulos, **({"ehdotus": ehdotus} if ehdotus else {}), **({"syy": syy} if syy else {})})
        return {"tulokset": tulokset}

    async def _shelly_diagnoosi(self, tiedot):
        """🩺 HALLINTA N (Home 1 antaa; Home 1 20.12.2026: Wall Display katkoo, RSSI:tä ei ollut). VAIN LUKU, Gen2+ RPC.

        {laitteet: [{id, mac}] (≤ 10)} → {tulokset: [{id, tulos, loydokset?: [{koodi, taso, arvo?}], mitattu?: {rssi, uptime}, syy?}]}.
        Luetaan `Shelly.GetStatus` ja `Shelly.GetConfig`; löydökset luokitellaan shellydiagnoosi.py:ssä. 🔴 MAC, IP, SSID ja BSSID eivät mene tulokseen
        eikä lokiin; BSSID:stä pidetään muistissa vain tiiviste («tukiasema vaihtui»). Mitään ei muuteta."""
        import asyncio

        from . import shellydiagnoosi as SD
        from . import shellyip as SI

        syote = tiedot.get("laitteet")
        if not isinstance(syote, list) or not syote:
            raise Hylatty("laitteet_puuttuvat")
        pyynnot = [p for p in (SI.siisti_ehdotuspyynto(x) for x in syote[: SD.MAKS_LAITTEITA]) if p]
        if not pyynnot:
            raise Hylatty("laitteet_puuttuvat")
        shellyt = self.hass.config_entries.async_entries("shelly")
        edelliset = self.__dict__.setdefault("_shelly_bssid_tiivisteet", {})
        tulokset = []
        for p in pyynnot:
            tulos, osat, syy = SD.SYY_EI_SELVINNYT, {}, None
            try:
                entry = SI.entry_macilla(shellyt, p["mac"])
                data = getattr(entry, "runtime_data", None)
                rpc = getattr(getattr(data, "rpc", None), "device", None)
                if entry is None:
                    tulos = SI.EI_LOYDY
                elif rpc is None:
                    tulos = SD.EI_TUETTU
                elif not getattr(rpc, "initialized", False):
                    tulos = SD.EI_VASTAA
                else:
                    tila = await asyncio.wait_for(rpc.call_rpc("Shelly.GetStatus"), timeout=10)
                    konf = await asyncio.wait_for(rpc.call_rpc("Shelly.GetConfig"), timeout=10)
                    wifi = tila.get("wifi") if isinstance(tila, dict) and isinstance(tila.get("wifi"), dict) else {}
                    # Vain muistiin analyysin ryhmäkirjaimia varten (verkko); ei tulokseen eikä lokiin.
                    self.__dict__.setdefault("_shelly_wifi", {})[p["id"]] = (wifi.get("bssid"), wifi.get("ssid"), wifi.get("sta_ip"))
                    loydokset, mitattu, uusi = SD.luokittele(tila, konf, edelliset.get(p["id"]))
                    if uusi:
                        edelliset[p["id"]] = uusi
                    versio = str((getattr(rpc, "shelly", None) or {}).get("ver") or "")
                    if re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}(-[a-z0-9]{1,12})?", versio):
                        mitattu["versio"] = versio
                    if self._shelly_paivitys_kesken(entry):
                        mitattu["paivitys_kesken"] = True
                    tulos, osat = "valmis", {"loydokset": loydokset, "mitattu": mitattu}
            except asyncio.TimeoutError:
                tulos = SD.EI_VASTAA
            except Exception as virhe:  # noqa: BLE001 — yksi laite ei kaada muita; vain tyyppi kerrotaan
                tulos, syy = SD.SYY_EI_SELVINNYT, type(virhe).__name__
            tulokset.append({"id": p["id"], "tulos": tulos, **osat, **({"syy": syy} if syy else {})})
        return {"tulokset": tulokset}

    async def _automaatio_puuttuvat(self, _tiedot):
        """Automaatiot, joiden laite tai entiteetti on poistettu. VAIN LUKU: tunniste ja lukumäärä, ei nimiä (Niko 24.12.2026).

        Pois päältä oleva entiteetti on yhä rekisterissä, joten se ei ole puuttuva. Automaatiosta, jota Home Assistant ei saanut käyntiin
        (esim. laukaisimena poistettu laite), viittaukset luetaan sen asetuksista."""
        import hashlib

        from homeassistant.helpers import device_registry, entity_registry

        def tunniste(e):
            # Sama tunniste kuin `automaatiot`-kyselyssä (automaation `id`), jotta sovellus voi avata oikean. Ilman id:tä tiiviste:
            # entiteetin nimeä ei palauteta.
            u = str(e.unique_id or "")
            return u if re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", u) else hashlib.sha256(("klevra-automaatio:" + str(u or e.entity_id)).encode()).hexdigest()[:12]

        er, dr = entity_registry.async_get(self.hass), device_registry.async_get(self.hass)

        def viittaukset(x, avain):
            """`avain`-kenttien arvot koko rakenteesta (merkkijono tai lista); mallipohjia ei tulkita."""
            if isinstance(x, dict):
                for k, v in x.items():
                    if k == avain:
                        yield from (y for y in (v if isinstance(v, list) else [v]) if isinstance(y, str) and "{" not in y)
                    else:
                        yield from viittaukset(v, avain)
            elif isinstance(x, list):
                for y in x:
                    yield from viittaukset(y, avain)

        ulos = []
        for e in list(getattr(self.hass.data.get("automation"), "entities", None) or [])[:200]:
            if self.jaettu is not None and not self.jaettu(e.entity_id):
                continue
            eidt, laitteet = set(getattr(e, "referenced_entities", None) or ()), set(getattr(e, "referenced_devices", None) or ())
            if getattr(e, "available", True) is False:
                raaka = getattr(e, "raw_config", None)
                eidt, laitteet = set(viittaukset(raaka, "entity_id")), set(viittaukset(raaka, "device_id"))
            n = sum(self.hass.states.get(x) is None and er.async_get(x) is None for x in eidt if "." in x)
            n += sum(dr.async_get(x) is None for x in laitteet)
            ulos.append({"tunniste": tunniste(e), "puuttuvia": n})
        return {"automaatiot": ulos}

    async def _shelly_analyysi(self, tiedot):
        """🔬 HALLINTA N (Home 1 antaa; Niko 20.12.2026 klo 18.31): «Analysoi» lukee myös HA:n puolen. VAIN LUKU.

        {laitteet: [{id, mac}] (≤ 5)} → {tulokset: [{id, tulos, loydokset, katkot?, rssi?, loki?}]}. Paikallinen diagnoosi (`shelly_diagnoosi`),
        laitteen entiteettien unavailable-historia 7 vrk (recorder), RSSI-sensorin historia ja HA:n lokin shelly-varoitukset luokiteltuina.
        🔴 MAC, IP, SSID ja BSSID eivät mene tulokseen eikä lokiin; lokista palautetaan vain luokkien lukumäärät. Lähde, jota ei voi lukea, kerrotaan
        löydöksenä (`historia_ei_luettavissa`, `loki_ei_luettavissa`), ei arvata."""
        import asyncio
        from datetime import datetime, timedelta, timezone

        from . import shellyanalyysi as SA
        from . import shellydiagnoosi as SD
        from . import shellyip as SI

        syote = tiedot.get("laitteet")
        if not isinstance(syote, list) or not syote:
            raise Hylatty("laitteet_puuttuvat")
        pyynnot = [p for p in (SI.siisti_ehdotuspyynto(x) for x in syote[:5]) if p]
        if not pyynnot:
            raise Hylatty("laitteet_puuttuvat")
        loppu = datetime.now(timezone.utc)
        alku = loppu - timedelta(days=SA.HISTORIA_PV)
        loki = await self._shelly_lokirivit()
        shellyt = self.hass.config_entries.async_entries("shelly")
        ajo = str(tiedot.get("ajo") or "")
        adapterit = await self._ha_verkot() if SA.AJO_MUOTO.match(ajo) else []
        ajot = self.__dict__.setdefault("_shelly_ajot", {})
        tulokset = []
        for p in pyynnot:
            self.__dict__.setdefault("_shelly_wifi", {}).pop(p["id"], None)
            paikallinen = (await self._shelly_diagnoosi({"laitteet": [p]}))["tulokset"][0]
            if paikallinen.get("tulos") != "valmis":
                rivi = {"id": p["id"], "tulos": paikallinen.get("tulos"), **({"syy": paikallinen["syy"]} if paikallinen.get("syy") else {})}
                if paikallinen.get("tulos") == SD.EI_VASTAA:
                    # Juuri pudonneen laitteen katkot ovat HA:n tietokannassa, vaikka laite ei vastaa.
                    k = await self._shelly_katkot(SI.entry_macilla(shellyt, p["mac"]), alku, loppu)
                    if k:
                        rivi["katkot"] = k
                tulokset.append(rivi)
                continue
            tilat = rssi_tilat = None
            rssi_tila = "tuntematon"   # ei väitetä «sensoria ei löydy», jos rekisteriä ei saatu luettua
            try:
                entry = SI.entry_macilla(shellyt, p["mac"])
                kohteet, rssi_eid, rssi_tila = self._shelly_entiteetit(entry)
                historia = await self._shelly_historia(kohteet + ([rssi_eid] if rssi_eid else []), alku, loppu)
                if historia is not None:
                    tilat = SA.laite_tilat({e: historia.get(e) for e in kohteet if historia.get(e)})
                    rssi_tilat = historia.get(rssi_eid) or [] if rssi_eid else None
            except Exception:  # noqa: BLE001 — lähde ei luettavissa → löydös, ei arvausta; virheen sisältöä ei palauteta
                tilat = rssi_tilat = None
            analyysi = SA.analysoi(paikallinen.get("loydokset"), tilat, rssi_tilat, rssi_tila, loki, alku, loppu)
            verkko = SA.verkko(ajot, ajo, self._shelly_wifi.pop(p["id"], None), adapterit)
            tulokset.append({"id": p["id"], "tulos": "valmis", **analyysi, "mitattu": paikallinen.get("mitattu"),
                             "itsekorjaukset": await self._shelly_vahti(SI.entry_macilla(shellyt, p["mac"])), **({"verkko": verkko} if verkko else {}),
                             "loydokset": (paikallinen.get("loydokset") or []) + analyysi["loydokset"]})
        return {"tulokset": tulokset}

    async def _shelly_katkot(self, entry, alku, loppu):
        """Vastaamattoman laitteen katkot historiasta, tai None jos niitä ei voi lukea (ei väitetä «ei katkoja»)."""
        from . import shellyanalyysi as SA

        try:
            kohteet, _, _ = self._shelly_entiteetit(entry)
            historia = await self._shelly_historia(kohteet, alku, loppu)
            tilat = SA.laite_tilat(historia or {})
        except Exception:  # noqa: BLE001
            return None
        if not tilat:
            return None
        k = SA.katkot(tilat, alku, loppu)
        k.pop("_alut", None)
        return k

    async def _shelly_vahti(self, entry):
        """Laitteen Wi-Fi-vahdin käynnistyslaskuri (KVS «klevra_vahti»), tai None. Vain luku."""
        import asyncio

        from . import shellyanalyysi as SA

        rpc = getattr(getattr(getattr(entry, "runtime_data", None), "rpc", None), "device", None)
        try:
            return SA.itsekorjaukset(await asyncio.wait_for(rpc.call_rpc("KVS.Get", {"key": "klevra_vahti"}), timeout=5))
        except Exception:  # noqa: BLE001 — avainta ei ole tai laite ei vastaa
            return None

    async def _ha_verkot(self):
        """HA-koneen IPv4-verkot [(osoite, etuliite)] osoitealueen vertailuun; ei palauteta eikä lokiteta."""
        try:
            from homeassistant.components import network

            sovittimet = await network.async_get_adapters(self.hass)
            return [(x["address"], x["network_prefix"]) for a in sovittimet if a.get("enabled") for x in a.get("ipv4") or []]
        except Exception:  # noqa: BLE001
            return []

    def _shelly_paivitys_kesken(self, entry) -> bool:
        """Kertooko Home Assistant laitteen päivityksen olevan kesken (update-entiteetin in_progress). Epäonnistunut luku = ei väitetä."""
        try:
            kohteet, _, _ = self._shelly_entiteetit(entry)
            tilat = [self.hass.states.get(e) for e in kohteet if e.startswith("update.")]
            return any(t is not None and t.attributes.get("in_progress") not in (None, False, 0) for t in tilat)
        except Exception:  # noqa: BLE001
            return False

    def _shelly_entiteetit(self, entry):
        """Shelly-entryn käytössä olevat entiteetit (≤ 30) ja RSSI-sensori: (entiteetit, rssi_entiteetti|None, «kaytossa»|«pois»|«ei_loydy»)."""
        from homeassistant.helpers import entity_registry

        er = entity_registry.async_get(self.hass)
        omat = [x for x in entity_registry.async_entries_for_config_entry(er, entry.entry_id)]
        rssi = [x for x in omat if (getattr(x, "original_device_class", None) or getattr(x, "device_class", None)) == "signal_strength"
                or str(x.entity_id).endswith(("_rssi", "_signal_strength"))]
        kaytossa = [x for x in rssi if not getattr(x, "disabled_by", None)]
        tila = "kaytossa" if kaytossa else ("pois" if rssi else "ei_loydy")
        rssi_eid = kaytossa[0].entity_id if kaytossa else None
        muut = [x.entity_id for x in omat if not getattr(x, "disabled_by", None) and x.entity_id != rssi_eid][:30]
        return muut, rssi_eid, tila

    async def _shelly_historia(self, entiteetit, alku, loppu):
        """Recorderin tilat {entiteetti: [(aika, tila)]} tai None, jos recorderia ei saada luettua."""
        if not entiteetit:
            return {}
        try:
            from homeassistant.components.recorder import get_instance, history

            raaka = await get_instance(self.hass).async_add_executor_job(
                history.get_significant_states, self.hass, alku, loppu, list(entiteetit), None, True, False, True, True)
        except Exception:  # noqa: BLE001 — recorder pois tai rajapinta muuttunut → historia_ei_luettavissa
            return None
        from . import shellyanalyysi as SA

        return {e: SA.historiarivit(v) for e, v in (raaka or {}).items()}

    async def _shelly_lokirivit(self):
        """HA:n lokitiedoston häntä (≤ 2 Mt) riveinä tai None, jos tiedostoa ei voi lukea. Riviä ei palauteta kutsujalle."""
        polku = self.hass.config.path("home-assistant.log")

        def _lue():
            with open(polku, "rb") as f:
                f.seek(0, 2)
                koko = f.tell()
                f.seek(max(0, koko - 2_000_000))
                return f.read().decode("utf-8", "replace").splitlines()

        try:
            return await self.hass.async_add_executor_job(_lue)
        except Exception:  # noqa: BLE001 — ei tiedostoa (esim. lokitus muualle) → loki_ei_luettavissa
            return None

    def _shelly_varmistukset(self):
        from .shellyyhdista import Varmistukset

        v = getattr(self, "_shelly_varm", None)
        if v is None:
            v = self._shelly_varm = Varmistukset()
        return v

    async def _shelly_yhdista(self, tiedot):
        """🔌 HALLINTA 100 (Home 5, Niko 20.12.2026, Home 1: «Yhdistä uudelleen»): lataa Shellyn entryn uudelleen ja kertoo diagnoosin.

        {mac: 12 heksaa} → {tulos: ladattu_uudelleen | ei_palannut | osoite_muuttunut | ei_vastaa | ei_shelly, entry_tila_ennen, entry_tila_jalkeen?,
        entiteetteja, saatavilla_ennen, vastaa_osoitteessa, loytyi_toisesta_osoitteesta, varmistus?}. Entry ladataan vain, kun laite vastaa
        entryn osoitteessa (MAC täsmää). Ei poistoa eikä osoitteen muutosta: jos sama MAC löytyy toisesta osoitteesta, tulos on `osoite_muuttunut`
        ja vastaus sisältää kertakäyttöisen `varmistus`-tunnisteen (10 min) `shelly_paivita_osoite`-vahvistukselle. 🔴 Osoitteet ja MAC eivät
        mene lokiin eivätkä vastaukseen; tunniste ei sisällä osoitetta. Katso docs/suunnitelmat/shelly-yhdista-1220.md.
        """
        import asyncio
        import time

        from . import ipvahti, laitehaku
        from . import shellyip as SI
        from . import shellyyhdista as SY

        mac = SY.mac12(tiedot.get("mac"))
        if not mac:
            raise Hylatty("mac_puuttuu")
        entry = SI.entry_macilla(self.hass.config_entries.async_entries("shelly"), mac)
        if entry is None:
            return {"tulos": SY.EI_SHELLY}
        if getattr(entry, "disabled_by", None):
            raise Hylatty("integraatio_pois_kaytosta")

        async def _aja():
            host = str((entry.data or {}).get("host") or "")
            ennen = str(_arvo(entry.state))
            n, sa = ipvahti.entry_mykka(self.hass, entry.entry_id)
            vastaa = bool(host) and await laitehaku.shelly_info(host) == mac
            ladattu, muualta, varmistus = False, False, None
            if vastaa:
                try:
                    await asyncio.wait_for(self.hass.config_entries.async_reload(entry.entry_id), 20)
                except asyncio.TimeoutError:
                    pass
                ladattu = str(_arvo(entry.state)) == "loaded"
            else:
                osoitteet = await ipvahti.shelly_aliverkot(self.hass)
                if osoitteet:
                    uusi = ipvahti.valitse_shelly_osoite({"mac": mac, "host": host}, await laitehaku.hae_shelly_macit(osoitteet))
                    if uusi:
                        muualta = True
                        varmistus = self._shelly_varmistukset().luo(entry.entry_id, uusi, time.time())
            ulos = {"tulos": SY.valitse_tulos(vastaa, ladattu, muualta), "entry_tila_ennen": ennen, "entry_tila_jalkeen": str(_arvo(entry.state)),
                    "entiteetteja": n, "saatavilla_ennen": sa, "vastaa_osoitteessa": bool(vastaa), "loytyi_toisesta_osoitteesta": muualta}
            if varmistus:
                ulos["varmistus"] = varmistus
            return ulos

        try:
            return await asyncio.wait_for(_aja(), 75)
        except asyncio.TimeoutError as err:
            raise Hylatty("yhdista_aikaraja") from err

    async def _shelly_paivita_osoite(self, tiedot):
        """🔌 HALLINTA 100 (Home 5, Niko 20.12.2026): vaihtaa Shellyn entryn osoitteen vain käyttäjän vahvistuksella.

        {mac, varmistus} → {tulos: osoite_paivitetty, entry_tila_jalkeen}. `varmistus` tulee `shelly_yhdista`-vastauksesta (kertakäyttöinen, sidottu
        entryyn ja löytöön, 10 min). Osoite varmistetaan vielä (`GET /shelly` kertoo saman MAC:n, yksityinen IPv4) ennen kuin entryn `host` vaihtuu.
        🔴 Osoitteet ja MAC eivät mene lokiin eivätkä vastaukseen."""
        import asyncio
        import time

        from . import laitehaku
        from . import shellyip as SI
        from . import shellytuo as ST
        from . import shellyyhdista as SY

        mac = SY.mac12(tiedot.get("mac"))
        if not mac:
            raise Hylatty("mac_puuttuu")
        entry = SI.entry_macilla(self.hass.config_entries.async_entries("shelly"), mac)
        if entry is None:
            raise Hylatty("shelly_ei_loydy")
        uusi = self._shelly_varmistukset().kayta(tiedot.get("varmistus"), entry.entry_id, time.time())
        if not uusi:
            raise Hylatty("varmistus_ei_kelpaa")
        if not ST.yksityinen_ipv4(uusi) or await laitehaku.shelly_info(uusi) != mac:
            raise Hylatty("osoite_ei_vastaa")
        self.hass.config_entries.async_update_entry(entry, data={**entry.data, "host": uusi})
        vahti = self.hass.data.get("klevra_ipvahti")
        if vahti is not None:
            vahti.kirjaukset[entry.entry_id] = {"host": uusi, "mac": mac}
            vahti.loki = (vahti.loki + [{"aika": int(time.time()), "domain": "shelly", "otsikko": str(entry.title)[:60], "tapahtuma": "osoite_paivitetty"}])[-20:]
            await vahti.tallenna()
        try:
            await asyncio.wait_for(self.hass.config_entries.async_reload(entry.entry_id), 20)
        except asyncio.TimeoutError:
            pass
        return {"tulos": "osoite_paivitetty", "entry_tila_jalkeen": str(_arvo(entry.state))}

    def _shelly_suora_rpc(self, mac):
        """Kytkimen (lähteen) RPC-yhteys HA:n Shelly-merkinnästä. Gen1 → ei_tuettu."""
        from . import shellyip as SI

        entry = SI.entry_macilla(self.hass.config_entries.async_entries("shelly"), mac)
        if entry is None:
            raise Hylatty("lahde_ei_loydy")
        data = getattr(entry, "runtime_data", None)
        rpc = getattr(getattr(data, "rpc", None), "device", None)
        if rpc is None and (getattr(getattr(data, "block", None), "device", None) is not None or (entry.data or {}).get("gen") == 1):
            raise Hylatty("ei_tuettu")
        if rpc is None or not getattr(rpc, "initialized", False):
            raise Hylatty("ei_yhteytta")
        return rpc

    async def _shelly_suora_kohde(self, p):
        """Kohteen osoite HA:n Shelly-merkinnästä; laite varmistetaan osoitteesta (`GET /shelly`): sama MAC, Gen2+, ei salasanaa."""
        from . import laitehaku
        from . import shellyip as SI
        from . import shellysuora as SS

        entry = SI.entry_macilla(self.hass.config_entries.async_entries("shelly"), p["kohde_mac"])
        if entry is None:
            raise Hylatty("kohde_ei_loydy")
        data = entry.data or {}
        host = SS.osoite(data.get("host"), data.get("port"))
        tiedot = await laitehaku.shelly_tiedot(host)
        if tiedot is None:
            raise Hylatty("ei_yhteytta")
        if tiedot["mac"] != p["kohde_mac"]:
            raise Hylatty("kohde_mac_ei_tasmaa")
        if tiedot["gen"] < 2:
            raise Hylatty("ei_tuettu")
        if tiedot["salasana"] or data.get("password"):
            raise Hylatty("kohde_salasana")
        rpc = getattr(getattr(getattr(entry, "runtime_data", None), "rpc", None), "device", None)
        if rpc is None or not getattr(rpc, "initialized", False):
            raise Hylatty("ei_yhteytta")
        if f"{p['laji']}:{p['kanava']}" not in (getattr(rpc, "config", None) or {}):
            raise Hylatty("kohde_ei_loydy")
        return host

    async def _shelly_suora(self, toimi):
        """Yksi muutos kerrallaan (myös ipvahdin osoitepäivityksen kanssa). Laitteen virheteksti ei lähde kodista."""
        import asyncio

        from . import shellysuora as SS

        lukko = self.hass.data.setdefault("klevra_shellysuora_lukko", asyncio.Lock())
        try:
            async with lukko:
                return await toimi()
        except SS.Virhe as virhe:
            raise Hylatty(str(virhe), virhe.tiedot) from None
        except Hylatty:
            raise
        except Exception as virhe:  # noqa: BLE001
            _LOGGER.warning("shelly_suora epäonnistui (%s)", type(virhe).__name__)
            raise Hylatty("ei_yhteytta") from None

    async def _shelly_suora_luo(self, tiedot):
        """🔌 Suora toiminto kytkimen tulosta valoon tai releeseen (shellysuora.py). Luodaan pois päältä."""
        from . import shellysuora as SS

        async def toimi():
            p = SS.pyynto_luo(tiedot)
            rpc = self._shelly_suora_rpc(p["lahde_mac"])
            return await SS.luo(rpc, p, await self._shelly_suora_kohde(p))

        return await self._shelly_suora(toimi)

    async def _shelly_suora_tila_aseta(self, tiedot):
        from . import shellysuora as SS

        async def toimi():
            mac, idt = SS.pyynto_idt(tiedot)
            return await SS.tila_aseta(self._shelly_suora_rpc(mac), idt, tiedot.get("paalle"))

        return await self._shelly_suora(toimi)

    async def _shelly_suora_muu_tila(self, tiedot):
        """Käyttäjän oman toiminnon päälle/pois (kaksoisohjauksen esto); ei poistoa eikä sisältömuutosta."""
        from . import shellysuora as SS

        async def toimi():
            mac, tulo, rivit = SS.pyynto_muu(tiedot)
            return await SS.muu_tila(self._shelly_suora_rpc(mac), tulo, rivit, tiedot.get("paalle"))

        return await self._shelly_suora(toimi)

    async def _shelly_tulo_kaanteinen(self, tiedot):
        """🔁 {mac, tulo, kaanteinen, ennen} → {tulos: muutettu|jo_oikein, kaanteinen}. Yksi asetus omistajan luvalla, luetaan takaisin."""
        from . import shellysuora as SS

        async def toimi():
            mac, tulo, kaanteinen, ennen = SS.pyynto_kaanteinen(tiedot)
            return await SS.tulo_kaanteinen(self._shelly_suora_rpc(mac), tulo, kaanteinen, ennen)

        return await self._shelly_suora(toimi)

    async def _shelly_suora_poista(self, tiedot):
        from . import shellysuora as SS

        async def toimi():
            mac, idt = SS.pyynto_idt(tiedot)
            return await SS.poista(self._shelly_suora_rpc(mac), idt)

        return await self._shelly_suora(toimi)

    async def _shelly_sammutusaika(self, tiedot):
        """💡 Shellyn oma sammutusaika (shellysammutus.py): lue tai aseta auto_off laitteeseen. Gen1 → ei_tuettu."""
        from . import shellysammutus as SA

        async def toimi():
            try:
                p = SA.pyynto(tiedot)
                return await SA.aja(self._shelly_suora_rpc(p["mac"]), p)
            except SA.Virhe as virhe:
                raise Hylatty(str(virhe)) from None

        return await self._shelly_suora(toimi)

    async def _shelly_asetukset(self, _tiedot):
        """🔌 HALLINTA 68: Shelly-laitteiden input-tyypit, in_mode ja laitteen omat paikalliset toiminnot (shellyasetukset.py).
        Vain luku. Nukkuvat ja alustamattomat laitteet ohitetaan syyn kanssa; yhden laitteen virhe ei kaada muita."""
        from . import shellyasetukset as SA

        laitteet, ohitetut = [], []
        for e in self.hass.config_entries.async_entries("shelly")[: SA.MAKS_LAITTEITA]:
            data = getattr(e, "runtime_data", None)
            rpc = getattr(getattr(data, "rpc", None), "device", None)
            block = getattr(getattr(data, "block", None), "device", None)
            laite = rpc or block
            if laite is None or not getattr(laite, "initialized", False):
                ohitetut.append(SA.ohitettu(e, "ei_yhteytta_tai_nukkuu"))
                continue
            try:
                shelly = getattr(laite, "shelly", None) or {}
                ip = getattr(laite, "ip_address", None)
                if rpc is not None:
                    try:
                        hookit = await rpc.call_rpc("Webhook.List")
                    except Exception:  # noqa: BLE001 — vanha firmware tai suojattu: asetukset silti
                        hookit = None
                    laitteet.append(SA.rpc_kooste(e.title, getattr(rpc, "model", None), getattr(rpc, "gen", None), shelly.get("mac"), ip,
                                                  getattr(rpc, "config", None), hookit))
                else:
                    try:
                        vastaus = await block.http_request("get", "settings/actions")
                    except Exception:  # noqa: BLE001
                        vastaus = None
                    laitteet.append(SA.block_kooste(e.title, getattr(block, "model", None), shelly.get("mac"), ip,
                                                    getattr(block, "settings", None), vastaus))
            except Exception as virhe:  # noqa: BLE001 — yksi laite ei kaada listaa
                ohitetut.append(SA.ohitettu(e, type(virhe).__name__))
        return {"laitteet": laitteet, "ohitetut": ohitetut, "shelly_integraatio": bool(self.hass.config_entries.async_entries("shelly"))}

    async def _verkko_osoitteet(self, _tiedot):
        """🌐 Kodin laitteiden verkko-osoitteet ja ristiriidat (verkkoosoitteet.py). Vain luku. Osoitteet vain tulokseen, ei lokiin; ei MACia."""
        from . import verkkoosoitteet as VO

        if self._koko_koti_estetty():
            raise Hylatty("vain_omistaja")
        try:
            return {"verkko_osoitteet": await VO.lue(self.hass, self._arp_teksti)}
        except Exception as e:  # noqa: BLE001  virheen tekstissä voi olla osoite: vain tyyppi
            raise Hylatty("osoitteita_ei_saatu") from e

    async def _shelly_tulot(self, tiedot):
        """🔗 Shelly-kytkinten yhteydet erissä, enintään 5 laitetta kerralla (shellytulot.py). Vain luku, ei herätystä, ei osoitteita."""
        from homeassistant.helpers import device_registry

        from . import shellytulot as ST

        entryt = [e for e in self.hass.config_entries.async_entries("shelly") if not getattr(e, "disabled_by", None)]
        dr = device_registry.async_get(self.hass)
        idt = {}
        for e in entryt:
            laitteet = device_registry.async_entries_for_config_entry(dr, e.entry_id)
            # Emolaite: kanavien alalaitteilla on via_device.
            emo = next((d for d in laitteet if not emo_id(d)), None) or next(iter(laitteet), None)
            idt[e.entry_id] = emo.id if emo is not None else None
        return {"shelly_tulot": await ST.lue_era(entryt, idt, tiedot)}

    # ── 🚶 Tunnistimen palautus (tunnistinpalautus.py) ──

    def _tunnistin_luku(self, tiedot):
        from . import tunnistinpalautus as TP

        eid = str(tiedot.get("entiteetti") or "")
        if not eid.startswith("binary_sensor.") or self.hass.states.get(eid) is None:
            raise Hylatty("tunnistinta_ei_loydy")
        return eid, lambda: {"tunnistin": TP.tila(self.hass, eid, self._zha_gateway(), self._leima, self._luku)}

    async def _tunnistin_tila(self, tiedot):
        return self._tunnistin_luku(tiedot)[1]()

    async def _tunnistin_kysy(self, tiedot):
        """Vastaus on tila ENNEN kyselyä: palvelin vertaa siihen, siirtyikö `kuultu`."""
        from . import tunnistinpalautus as TP

        if self.rajattu is not None and self.rajattu():
            raise Hylatty("vain_omistaja")
        eid, lue = self._tunnistin_luku(tiedot)
        ennen = lue()
        try:
            TP.kysy(self.hass, eid)
        except TP.PalautusVirhe as e:
            raise Hylatty(str(e)) from None
        return ennen

    async def _tunnistin_kaynnista(self, tiedot):
        from . import tunnistinpalautus as TP

        if self.rajattu is not None and self.rajattu():
            raise Hylatty("vain_omistaja")
        eid, lue = self._tunnistin_luku(tiedot)
        ennen = lue()
        try:
            await TP.kaynnista(self.hass, eid, tiedot.get("vahvistus"))
        except TP.PalautusVirhe as e:
            raise Hylatty(str(e)) from None
        return ennen

    async def _pilvivarmuus(self, _tiedot):
        m = self._varmuus_manageri()
        c = m.config.data
        aika = c.schedule.time
        return {
            "tuettu": True,
            "kaytossa": self.PILVI_AGENTTI in (c.create_backup.agent_ids or []),
            "kello": aika.strftime("%H:%M") if aika else None,
            "toistuvuus": str(c.schedule.recurrence),
            "avain_asetettu": bool(c.create_backup.password),
            "agentit": list(c.create_backup.agent_ids or []),
            "agentti_rekisteroity": self.PILVI_AGENTTI in getattr(m, "backup_agents", {}),
            # Viimeisin lataus-yritys lisäosan muistista (tulos, syykoodi, aika): näkyy, vaikka Klevran palvelin ei vastaisi.
            "viimeisin_yritys": (lambda y: {k: y.get(k) for k in ("tulos", "syy", "aika")} if isinstance(y, dict) else None)(self.hass.data.get(VARMUUS_VIIMEISIN)),
        }

    async def _pilvivarmuus_aseta(self, tiedot):
        from . import pilvivarmuus as P

        try:
            a = P.asetukset(tiedot)
        except P.EiKelpaa as e:
            raise Hylatty(str(e)) from None
        m = self._varmuus_manageri()
        from datetime import time as kellonaika

        from homeassistant.components.backup.config import ScheduleRecurrence
        c = m.config.data
        agentit = [x for x in (c.create_backup.agent_ids or []) if x != self.PILVI_AGENTTI]
        tunnit, minuutit = (int(x) for x in a["kello"].split(":"))
        if a["kaytossa"]:
            self._varmuus_salasana(m)
            m.config.update(
                agents={self.PILVI_AGENTTI: {"protected": True, "retention": {"copies": None, "days": None}}},
                create_backup={"agent_ids": agentit + [self.PILVI_AGENTTI], "include_database": True},
                schedule={"recurrence": ScheduleRecurrence.DAILY, "time": kellonaika(tunnit, minuutit), "days": []},
                automatic_backups_configured=True,
            )
        else:
            m.config.update(create_backup={"agent_ids": agentit},
                            **({} if agentit else {"schedule": {"recurrence": ScheduleRecurrence.NEVER, "time": None, "days": []}}))
        return {**a, **(await self._pilvivarmuus({}))}

    async def _pilvivarmuus_nyt(self, _tiedot):
        m = self._varmuus_manageri()
        if self.PILVI_AGENTTI not in getattr(m, "backup_agents", {}):
            raise Hylatty("pilvivarmuus_ei_liitetty")
        tila = getattr(m, "state", None)
        if tila is not None and str(getattr(tila, "value", tila)) != "idle":
            raise Hylatty("varmuuskopio_kesken")
        uusi = await m.async_initiate_backup(
            agent_ids=[self.PILVI_AGENTTI], include_addons=None, include_all_addons=True, include_database=True,
            include_folders=None, include_homeassistant=True, name="Klevra", password=self._varmuus_salasana(m))
        return {"aloitettu": True, "tyo": getattr(uusi, "backup_job_id", None)}

    async def _pilvivarmuus_avain(self, tiedot):
        """Avain puhelimelle kerran, salattuna puhelimen kertakäyttöisellä julkisella avaimella."""
        from . import pilvivarmuus as P

        m = self._varmuus_manageri()
        try:
            return {"avain": P.salaa(str((tiedot or {}).get("julkinen") or ""), self._varmuus_salasana(m))}
        except P.EiKelpaa as e:
            raise Hylatty(str(e)) from None

    async def _pilvivarmuus_avain_vaihda(self, tiedot):
        """🔑 Avaimen vaihto (HALLINTA 61; kodin luovutus, Home 1 17.12.2026): uusi HA:n varmuuskopioavain, jotta edellinen
        omistaja ei voi avata uusia kopioita. Vanhat kopiot jäävät vanhalle avaimelle. Uusi avain palaa vain puhelimen
        kertakäyttöisellä X25519-avaimella salattuna, eikä sitä tai vanhaa koskaan lokiin.
        🔴 Julkinen avain tarkistetaan ja salaus tehdään ENNEN vaihtoa: muuten huono pyyntö vaihtaisi avaimen, jota kukaan ei saa."""
        from . import pilvivarmuus as P

        m = self._varmuus_manageri()
        uusi = P.uusi_salasana()
        try:
            salattu = P.salaa(str((tiedot or {}).get("julkinen") or ""), uusi)
        except P.EiKelpaa as e:
            raise Hylatty(str(e)) from None
        m.config.update(create_backup={"password": uusi})
        return {"avain": salattu, "vaihdettu": True}

    async def _pilvivarmuus_siirtoavain(self, _tiedot):
        """Siirto uudelle laitteelle: tämän HA:n kertakäyttöinen julkinen avain (yksityinen vain muistissa, 15 min)."""
        import time

        from . import pilvivarmuus as P

        self._varmuus_siirto = (*P.uusi_avainpari(), time.monotonic())
        return {"julkinen": self._varmuus_siirto[1], "voimassa_s": 900}

    async def _pilvivarmuus_palauta(self, tiedot):
        """{backup_id, avain?: {julkinen, sinetti}}. Ilman avainta käytetään tämän HA:n omaa avainta (sama laite).
        HA käynnistyy palautuksen jälkeen uudelleen, joten tehtävä kuittaa aloituksen."""
        import asyncio
        import time

        from . import pilvivarmuus as P

        bid = (tiedot or {}).get("backup_id")
        if not P.tunnus_kelpaa(bid):
            raise Hylatty("varmuuskopiota_ei_loydy")
        m = self._varmuus_manageri()
        avain = (tiedot or {}).get("avain")
        if isinstance(avain, dict):
            siirto = getattr(self, "_varmuus_siirto", None)
            if not siirto or time.monotonic() - siirto[2] > 900:
                raise Hylatty("siirtoavain_vanhentunut")
            try:
                salasana = P.avaa(siirto[0], avain.get("julkinen"), avain.get("sinetti"))
            except P.EiKelpaa as e:
                raise Hylatty(str(e)) from None
            self._varmuus_siirto = None
        else:
            salasana = m.config.data.create_backup.password
            if not salasana:
                raise Hylatty("avain_puuttuu")
        if self.PILVI_AGENTTI not in getattr(m, "backup_agents", {}):
            raise Hylatty("pilvivarmuus_ei_liitetty")

        async def palauta():
            try:
                await m.async_restore_backup(bid, agent_id=self.PILVI_AGENTTI, password=salasana, restore_addons=None,
                                             restore_database=True, restore_folders=None, restore_homeassistant=True)
            except Exception as e:  # noqa: BLE001
                _LOGGER.error("Klevra-pilvi: palautus epäonnistui: %s", e)

        self.hass.async_create_task(palauta())
        await asyncio.sleep(0)
        return {"aloitettu": True, "backup_id": bid}

    async def _varmuuskopio(self, _tiedot):
        if self.hass.services.has_service("backup", "create_automatic"):
            await self.hass.services.async_call("backup", "create_automatic", {}, blocking=False)
            return {"aloitettu": "backup.create_automatic"}
        if self.hass.services.has_service("hassio", "backup_full"):
            await self.hass.services.async_call("hassio", "backup_full", {"name": "Klevra"}, blocking=False)
            return {"aloitettu": "hassio.backup_full"}
        raise Hylatty("varmuuskopio_ei_kaytossa")
