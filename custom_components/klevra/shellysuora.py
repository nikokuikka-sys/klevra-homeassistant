"""🔌 Shelly-kytkin → Shelly-valo tai -rele suoraan kotiverkossa (suunnitelma klevra-home SHELLY-KYTKIMET-SUORAAN-1222, erä 2).

Kytkimen (lähde) omaan tuloon luodaan Webhook, joka kutsuu kohteen paikallista RPC:tä. Toimii ilman nettiä ja ilman HA:ta.
Säännöt:
  · vain Klevran nimeämiin toimintoihin kosketaan (`klv <kohdemac> <kanava><s|l> <toiminto>`); käyttäjän omat jäävät ennalleen
  · uusi tai muutettu toiminto on aina pois päältä; päälle erillisellä kutsulla, ja jokainen muutos luetaan takaisin
  · keskeytys tai virhe palauttaa edellisen tilan (kesken jäänyt uusi toiminto on pois päältä eikä siis ohjaa mitään)
  · laitteen pilviyhteyteen ja tulotyyppiin ei kosketa; tulon käänteisyys muuttuu vain omalla kutsullaan (tulo_kaanteinen)
  · kohteen osoite tulee HA:n Shelly-merkinnästä (vain yksityinen IPv4), ei koskaan sovellukselta; osoitteita ei lokiteta
Puhdas moduuli: ei Home Assistant -tuontia. `rpc` = olio, jolla on `call_rpc(metodi, runko)` ja `config`."""
from __future__ import annotations

import asyncio
import ipaddress
import re

KATTO = 20
AIKARAJA = 15
LAJIT = {"switch": ("s", "Switch"), "light": ("l", "Light")}
TOIMINNOT = ("toggle", "on", "off", "seuraa")
TAPAHTUMAT = {"button": ("input.button_push",), "switch": ("input.toggle_on", "input.toggle_off")}
KAIKKI_TAPAHTUMAT = tuple(t for r in TAPAHTUMAT.values() for t in r)
# Sama painallus: button_down/up laukeavat samasta painalluksesta kuin button_push, keinukytkimen on/off on yksi kytkin.
# double/long/triple ovat eri painalluksia eivätkä ole mukana.
_PERHEET = (("input.button_push", "input.button_down", "input.button_up"), ("input.toggle_on", "input.toggle_off"))
PERHETAPAHTUMAT = tuple(t for r in _PERHEET for t in r)
_NIMI = re.compile(r"^klv ([0-9a-f]{12}) (\d{1,2})([sl]) (toggle|on|off|seuraa)$")
_MAC = re.compile(r"^[0-9a-f]{12}$")
_VERKOT = tuple(ipaddress.ip_network(v) for v in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


class Virhe(Exception):
    """Hylkäys; viesti = syykoodi, `tiedot` = lisätiedot vastaukseen (ei osoitteita)."""

    def __init__(self, syy, tiedot=None):
        super().__init__(syy)
        self.tiedot = tiedot or {}


def _kokonaisluku(arvo, maksimi=15) -> int:
    if isinstance(arvo, bool) or not isinstance(arvo, int) or not 0 <= arvo <= maksimi:
        raise Virhe("tiedot_puutteelliset")
    return arvo


def _mac(arvo) -> str:
    if not isinstance(arvo, str) or not _MAC.match(arvo):
        raise Virhe("tiedot_puutteelliset")
    return arvo


def pyynto_luo(tiedot) -> dict:
    """Sovelluksen/palvelimen pyyntö tarkistettuna. Muita kenttiä (esim. URL tai IP) ei lueta."""
    l, k = (tiedot or {}).get("lahde"), (tiedot or {}).get("kohde")
    if not isinstance(l, dict) or not isinstance(k, dict):
        raise Virhe("tiedot_puutteelliset")
    laji, toiminto = k.get("laji"), tiedot.get("toiminto")
    if laji not in LAJIT or toiminto not in TOIMINNOT:
        raise Virhe("tiedot_puutteelliset")
    return {"lahde_mac": _mac(l.get("mac")), "tulo": _kokonaisluku(l.get("tulo")), "kohde_mac": _mac(k.get("mac")),
            "kanava": _kokonaisluku(k.get("kanava")), "laji": laji, "toiminto": toiminto}


def pyynto_idt(tiedot) -> tuple:
    mac, idt = _mac((tiedot or {}).get("mac")), (tiedot or {}).get("toiminto_idt")
    if not isinstance(idt, list) or not 1 <= len(idt) <= KATTO:
        raise Virhe("tiedot_puutteelliset")
    return mac, [_kokonaisluku(i, 1_000_000) for i in idt]


def osoite(host, portti=None) -> str:
    """Vain kodin yksityinen IPv4 ja oletusportti."""
    try:
        ip = ipaddress.IPv4Address(str(host or ""))
    except ValueError:
        raise Virhe("osoite_ei_kelpaa") from None
    if not any(ip in v for v in _VERKOT) or portti not in (None, 80):
        raise Virhe("osoite_ei_kelpaa")
    return str(ip)


def klevra_nimi(nimi) -> dict | None:
    m = _NIMI.match(nimi) if isinstance(nimi, str) else None
    if not m:
        return None
    return {"kohde_mac": m[1], "kanava": int(m[2]), "laji": "switch" if m[3] == "s" else "light", "toiminto": m[4]}


def nimi_(kohde_mac, kanava, laji, toiminto) -> str:
    return f"klv {kohde_mac} {kanava}{LAJIT[laji][0]} {toiminto}"


def url_(host, kanava, laji, toiminto, tapahtuma) -> str:
    perus = f"http://{host}/rpc/{LAJIT[laji][1]}."
    if toiminto == "toggle":
        return f"{perus}Toggle?id={kanava}"
    paalle = tapahtuma == "input.toggle_on" if toiminto == "seuraa" else toiminto == "on"
    return f"{perus}Set?id={kanava}&on={'true' if paalle else 'false'}"


async def _kutsu(rpc, metodi, runko=None):
    kutsu = rpc.call_rpc(metodi) if runko is None else rpc.call_rpc(metodi, runko)
    return await asyncio.wait_for(kutsu, AIKARAJA)


async def lista(rpc) -> list:
    vastaus = await _kutsu(rpc, "Webhook.List")
    rivit = vastaus.get("hooks") if isinstance(vastaus, dict) else None
    if not isinstance(rivit, list):
        raise Virhe("ei_yhteytta")
    return [h for h in rivit if isinstance(h, dict)]


async def tuetut_tapahtumat(rpc) -> set:
    """ListAllSupported (FW 2.0+, sivutettu), muuten vanha ListSupported (`types`-olio tai `hook_types`-lista)."""
    nimet: set = set()

    def poimi(vastaus):
        v = vastaus if isinstance(vastaus, dict) else {}
        t = v.get("types", v.get("hook_types"))
        uudet = set()
        for rivi in (t if isinstance(t, list) else [t]):
            if isinstance(rivi, dict):
                uudet.update(str(a) for a in rivi)
            elif isinstance(rivi, str):
                uudet.add(rivi)
        return uudet

    try:
        siirtyma = 0
        for _ in range(10):
            v = await _kutsu(rpc, "Webhook.ListAllSupported", {"offset": siirtyma})
            sivu = poimi(v)
            nimet |= sivu
            siirtyma += len(sivu)
            if not sivu or siirtyma >= int((v or {}).get("total") or 0):
                break
    except Exception:  # noqa: BLE001 — vanha firmware
        nimet = set()
    return nimet or poimi(await _kutsu(rpc, "Webhook.ListSupported"))


def tulotyyppi(rpc, tulo) -> str:
    osa = (getattr(rpc, "config", None) or {}).get(f"input:{tulo}")
    if not isinstance(osa, dict):
        raise Virhe("tuloa_ei_ole")
    if osa.get("type") not in TAPAHTUMAT:
        raise Virhe("tapahtuma_ei_tuettu")
    return osa["type"]


async def _palauta_ennalleen(rpc, ennen, omat_nimet, tulo):
    """Poistaa tämän kutsun luomat (myös ne, joiden vastaus katosi) ja palauttaa muutetut. Parhaansa mukaan: uudet ovat joka tapauksessa pois."""
    try:
        nyt = await lista(rpc)
    except Exception:  # noqa: BLE001
        return
    vanhat = {h.get("id"): h for h in ennen}
    for h in nyt:
        try:
            v = vanhat.get(h.get("id"))
            if v is None:
                if h.get("name") in omat_nimet and h.get("cid") == tulo:
                    await _kutsu(rpc, "Webhook.Delete", {"id": h["id"]})
            elif klevra_nimi(v.get("name")) and any(h.get(a) != v.get(a) for a in ("name", "urls", "enable")):
                await _kutsu(rpc, "Webhook.Update", {"id": v["id"], "name": v.get("name"), "urls": v.get("urls"), "enable": bool(v.get("enable"))})
        except Exception:  # noqa: BLE001
            continue


async def luo(rpc, p, host) -> dict:
    """p = pyynto_luo(), host = kohteen tarkistettu osoite. Luo tai muuttaa; tulos on pois päältä (paitsi jos mikään ei muuttunut)."""
    tulo, kanava, laji, toiminto = p["tulo"], p["kanava"], p["laji"], p["toiminto"]
    tyyppi = tulotyyppi(rpc, tulo)
    if toiminto == "seuraa" and tyyppi != "switch":
        raise Virhe("toiminto_ei_sovi")
    tapahtumat = TAPAHTUMAT[tyyppi]
    tuetut = await tuetut_tapahtumat(rpc)
    if any(t not in tuetut for t in tapahtumat):
        raise Virhe("tapahtuma_ei_tuettu")
    ennen = await lista(rpc)
    tulon = [h for h in ennen if h.get("cid") == tulo and h.get("event") in KAIKKI_TAPAHTUMAT]
    omat = [h for h in tulon if klevra_nimi(h.get("name"))]
    nimi = nimi_(p["kohde_mac"], kanava, laji, toiminto)
    halutut = {t: [url_(host, kanava, laji, toiminto, t)] for t in tapahtumat}
    kaytetyt = {t: next((h for h in omat if h.get("event") == t), None) for t in tapahtumat}
    ylimaaraiset = [h for h in omat if all(h is not k for k in kaytetyt.values())]
    if len(ennen) + sum(1 for h in kaytetyt.values() if h is None) > KATTO:
        raise Virhe("toimintoja_taynna")
    muuttumaton = not ylimaaraiset and all(h is not None and h.get("name") == nimi and h.get("urls") == halutut[t] for t, h in kaytetyt.items())
    tulos = {"tulotyyppi": tyyppi, "kayttajan_toimintoja": len(tulon) - len(omat)}
    if muuttumaton:
        return {"tulos": "jo_olemassa", "toiminto_idt": [kaytetyt[t]["id"] for t in tapahtumat],
                "paalla": all(kaytetyt[t].get("enable") is True for t in tapahtumat), **tulos}
    idt = []
    try:
        for t in tapahtumat:
            h = kaytetyt[t]
            runko = {"name": nimi, "urls": halutut[t], "enable": False}
            if h is None:
                v = await _kutsu(rpc, "Webhook.Create", {"cid": tulo, "event": t, **runko})
                idt.append(v["id"])
            else:
                await _kutsu(rpc, "Webhook.Update", {"id": h["id"], **runko})
                idt.append(h["id"])
        luettu = {h.get("id"): h for h in await lista(rpc)}
        for t, i in zip(tapahtumat, idt):
            h = luettu.get(i) or {}
            if (h.get("cid"), h.get("event"), h.get("name"), h.get("urls"), h.get("enable")) != (tulo, t, nimi, halutut[t], False):
                raise Virhe("vahvistus_epaonnistui")
        # Vanhat Klevran reitit samalta tulolta ensin pois päältä (palautettavissa), poisto vasta onnistumisen jälkeen.
        for h in ylimaaraiset:
            await _kutsu(rpc, "Webhook.Update", {"id": h["id"], "enable": False})
    except BaseException:
        await _palauta_ennalleen(rpc, ennen, {nimi}, tulo)
        raise
    for h in ylimaaraiset:
        try:
            await _kutsu(rpc, "Webhook.Delete", {"id": h["id"]})
        except Exception:  # noqa: BLE001 — jää pois päältä, siivotaan seuraavalla kerralla
            continue
    return {"tulos": "luotu", "toiminto_idt": idt, "paalla": False, **tulos}


async def tila_aseta(rpc, idt, paalle) -> dict:
    if not isinstance(paalle, bool):
        raise Virhe("tiedot_puutteelliset")
    ennen = {h.get("id"): h for h in await lista(rpc)}
    if any(i not in ennen for i in idt):
        raise Virhe("toimintoa_ei_ole")
    if any(not klevra_nimi(ennen[i].get("name")) for i in idt):
        raise Virhe("ei_klevran")
    if paalle:
        _esta_kaksoisohjaus(ennen, idt)
    await _aseta_enable(rpc, ennen, idt, paalle)
    return {"tulos": "paalla" if paalle else "pois"}


def naytettava_nimi(nimi) -> str | None:
    """Toiminnon nimi käyttäjälle näytettäväksi ennen lupaa. Ei koskaan URL:ia (ei myöskään nimeksi kirjoitettuna)."""
    if not isinstance(nimi, str) or not nimi.strip() or "://" in nimi:
        return None
    return nimi.strip()[:64]


def _painallus(h):
    tapahtuma = h.get("event")
    return h.get("cid"), next((r for r in _PERHEET if tapahtuma in r), tapahtuma)


def _esta_kaksoisohjaus(hookit, idt, vain_klevran=False):
    """Sama painallus ei saa kulkea kahta reittiä: toinen päällä oleva toiminto samalla tulolla ja samassa tapahtumaperheessä → hylkäys.
    `vain_klevran`: käyttäjän oman palautus estyy vain Klevran toiminnosta (omat keskenään ovat käyttäjän asia)."""
    omat = {_painallus(hookit[i]) for i in idt}
    muut = [{"id": h.get("id"), "tapahtuma": h.get("event"), "klevran": klevra_nimi(h.get("name")) is not None, "nimi": naytettava_nimi(h.get("name"))}
            for i, h in hookit.items() if i not in idt and h.get("enable") is True and _painallus(h) in omat
            and (not vain_klevran or klevra_nimi(h.get("name")))]
    if muut:
        raise Virhe("kaksoisohjaus", {"toiminnot": muut})


def pyynto_muu(tiedot) -> tuple:
    """{mac, tulo, toiminnot: [{id, tapahtuma}], paalle} → (mac, tulo, {id: tapahtuma})."""
    mac, rivit = _mac((tiedot or {}).get("mac")), (tiedot or {}).get("toiminnot")
    if not isinstance(rivit, list) or not 1 <= len(rivit) <= KATTO or not all(isinstance(r, dict) for r in rivit):
        raise Virhe("tiedot_puutteelliset")
    if any(r.get("tapahtuma") not in PERHETAPAHTUMAT for r in rivit):
        raise Virhe("tiedot_puutteelliset")
    return mac, _kokonaisluku(tiedot.get("tulo")), {_kokonaisluku(r.get("id"), 1_000_000): r["tapahtuma"] for r in rivit}


async def muu_tila(rpc, tulo, rivit, paalle) -> dict:
    """Käyttäjän OMAN toiminnon päälle/pois hänen luvallaan. Vain `enable`; id, tulo ja tapahtuma pitää täsmätä luettuun."""
    if not isinstance(paalle, bool):
        raise Virhe("tiedot_puutteelliset")
    ennen = {h.get("id"): h for h in await lista(rpc)}
    if any(i not in ennen or ennen[i].get("cid") != tulo or ennen[i].get("event") != t for i, t in rivit.items()):
        raise Virhe("toiminto_ei_tasmaa")
    if any(klevra_nimi(ennen[i].get("name")) for i in rivit):
        raise Virhe("ei_kayttajan")
    if paalle:
        _esta_kaksoisohjaus(ennen, list(rivit), vain_klevran=True)
    await _aseta_enable(rpc, ennen, list(rivit), paalle)
    return {"tulos": "paalla" if paalle else "pois"}


async def _aseta_enable(rpc, ennen, idt, paalle):
    """Vain `enable`, takaisinluku; virheessä entiset tilat takaisin."""
    try:
        for i in idt:
            await _kutsu(rpc, "Webhook.Update", {"id": i, "enable": paalle})
        luettu = {h.get("id"): h for h in await lista(rpc)}
        if any((luettu.get(i) or {}).get("enable") is not paalle for i in idt):
            raise Virhe("vahvistus_epaonnistui")
    except BaseException:
        for i in idt:
            try:
                await _kutsu(rpc, "Webhook.Update", {"id": i, "enable": bool(ennen[i].get("enable"))})
            except Exception:  # noqa: BLE001
                continue
        raise


async def poista(rpc, idt) -> dict:
    """Jo poistettu ei ole virhe (keskeytynyt poisto voidaan toistaa)."""
    ennen = {h.get("id"): h for h in await lista(rpc)}
    if any(i in ennen and not klevra_nimi(ennen[i].get("name")) for i in idt):
        raise Virhe("ei_klevran")
    for i in idt:
        if i in ennen:
            await _kutsu(rpc, "Webhook.Delete", {"id": i})
    if any(h.get("id") in idt for h in await lista(rpc)):
        raise Virhe("vahvistus_epaonnistui")
    return {"tulos": "poistettu"}


async def paivita_osoite(rpc, kohde_mac, host) -> int:
    """Kohteen osoite vaihtui: Klevran toimintojen URL:t ajan tasalle, päälle/pois-tila säilyy. Palauttaa muutettujen määrän."""
    muutettu = {}
    for h in await lista(rpc):
        k = klevra_nimi(h.get("name"))
        if not k or k["kohde_mac"] != kohde_mac or h.get("event") not in KAIKKI_TAPAHTUMAT:
            continue
        uudet = [url_(host, k["kanava"], k["laji"], k["toiminto"], h["event"])]
        if h.get("urls") != uudet:
            await _kutsu(rpc, "Webhook.Update", {"id": h["id"], "urls": uudet, "enable": bool(h.get("enable"))})
            muutettu[h["id"]] = uudet
    if muutettu:
        luettu = {h.get("id"): h.get("urls") for h in await lista(rpc)}
        if any(luettu.get(i) != u for i, u in muutettu.items()):
            raise Virhe("vahvistus_epaonnistui")
    return len(muutettu)


def pyynto_kaanteinen(tiedot) -> tuple:
    """{mac, tulo, kaanteinen, ennen} → (mac, tulo, kaanteinen, ennen). `ennen` = arvo, jonka omistaja näki hyväksyessään;
    arvoja on kaksi, joten sen on oltava uuden vastakohta. Jos laitteessa on jo uusi arvo, vastaus on jo_oikein."""
    t = tiedot or {}
    if not isinstance(t.get("kaanteinen"), bool) or not isinstance(t.get("ennen"), bool) or t["ennen"] == t["kaanteinen"]:
        raise Virhe("tiedot_puutteelliset")
    return _mac(t.get("mac")), _kokonaisluku(t.get("tulo")), t["kaanteinen"], t["ennen"]


async def _tulon_kaanteinen(rpc, tulo) -> bool:
    """Tuore arvo laitteelta: HA:n muistissa oleva asetus voi olla vanha. Vain painonappi: kytkintyyppisen tulon käännös vaihtaa tulon
    tilan ja voisi sytyttää tai sammuttaa valon."""
    v = await _kutsu(rpc, "Input.GetConfig", {"id": tulo})
    if not isinstance(v, dict) or not isinstance(v.get("invert"), bool):
        raise Virhe("ei_tuettu")
    if v.get("type") != "button":
        raise Virhe("vain_painonappi")
    return v["invert"]


async def _palauta_kaanteinen(rpc, tulo, vanha) -> bool:
    """Vanha arvo takaisin ja luettu laitteelta. False = laitteen arvosta ei ole varmuutta."""
    try:
        await _kutsu(rpc, "Input.SetConfig", {"id": tulo, "config": {"invert": vanha}})
    except Exception:  # noqa: BLE001 — vastaus voi kadota, vaikka kirjoitus onnistui: luku ratkaisee
        pass
    try:
        return await _tulon_kaanteinen(rpc, tulo) is vanha
    except Exception:  # noqa: BLE001
        return False


async def tulo_kaanteinen(rpc, tulo, kaanteinen, ennen) -> dict:
    """🔁 Tulon asetus «käänteinen» (Input invert, Niko 29.12.2026): vain tämä yksi kenttä, omistajan luvalla. Käännetty painonappi näyttää olevan
    aina pohjassa, joten jokainen lyhyt painallus kuuluu pitkänä. Tulotyyppi, nimi ja toiminnot säilyvät. Asetus luetaan takaisin, ja virhe palauttaa entisen."""
    tulotyyppi(rpc, tulo)
    nyt = await _tulon_kaanteinen(rpc, tulo)
    if nyt == kaanteinen:
        return {"tulos": "jo_oikein", "kaanteinen": nyt}
    try:
        await _kutsu(rpc, "Input.SetConfig", {"id": tulo, "config": {"invert": kaanteinen}})
        if await _tulon_kaanteinen(rpc, tulo) is not kaanteinen:
            raise Virhe("vahvistus_epaonnistui")
    except BaseException as e:
        if not await _palauta_kaanteinen(rpc, tulo, nyt) and isinstance(e, Exception):
            raise Virhe("palautus_epaonnistui", {"tila": "epaselva"}) from e
        raise
    return {"tulos": "muutettu", "kaanteinen": kaanteinen}
