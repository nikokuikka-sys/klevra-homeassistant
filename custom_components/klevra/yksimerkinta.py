"""Yksi Home Assistant, yhdet hallinnat, vaikka Klevra-merkintöjä olisi kaksi [Home 1 / Home 4 22.12.2026].

Havainto simulaatiosta (tests_ha/): jokainen merkintä loi omat puhallin-, kuorma-, lämmitys-, lataus-, skene-, paloturva- ym.
hallintansa samoihin hass.data-avaimiin. Ensimmäiset jäivät orvoiksi, mutta niiden ajastimet jatkoivat vanhalla tilalla: puhallin
käynnistyi palotauon aikana, poistamisen jälkeen ja muutetun tauon ohi. Yhden merkinnän poisto vei toisen käyttämät hallinnat.

  • OMISTAJA = merkintä, joka käynnistää yhteiset hallinnat ja niiden entiteetit. Yksi per HA. Muut merkinnät ajavat vain oman siltansa.
  • Kun omistaja puretaan, toinen ladattu merkintä ladataan uudelleen ja se saa hallinnat (tila luetaan varastosta).
  • Vain yksi silta ohjaa kerrallaan (`lepaa`). Lepäävä kysyy palvelimelta vain, kelpaako sen tunnus, eikä ota vastaan komentoja.
  • Kun toinen merkintä toimii, lepäävästä tulee ilmoitus HA:n korjauksiin.
🔴 Mitään merkintää ei poisteta automaattisesti, eikä tunnusta kirjoiteta lokiin tai ilmoitukseen.
"""
import logging

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
OMISTAJA = "klevra_omistaja"
VANHA_PAATE = " (vanha tunnus)"
LEPO_PAATE = " (ei käytössä)"
VAIHTO_S = 5       # merkinnän uudelleenlataus kestää hetken: lepäävä ei ota vuoroa sen aikana
ILMOITUS = "kaksoismerkinta"

# Purkujärjestys: kuormanhallinta ennen latausta (se irrottaa rajauksensa latauksen aikataulusta).
HALLINNAT = ("klevra_yhteysvahti", "klevra_halytin", "klevra_radioosoite", "klevra_paivitysvahti", "klevra_ipvahti", "klevra_autopaivitys", "klevra_paivita_palatessa", "klevra_paloturva",
             "klevra_kotipoissa", "klevra_paikka_tila", "klevra_lampopiiri", "klevra_huonelammitys", "klevra_lammitys", "klevra_porssi", "klevra_koneajastus", "klevra_alylataus", "klevra_laturivahti", "klevra_laitemittari", "klevra_kuorma", "klevra_lataus",
             "klevra_nettinopeus", "klevra_skene_ajastus", "klevra_puhaltimet", "klevra_kaiuttimet", "klevra_musiikkiajastus", "klevra_suihkuaani", "klevra_taloasetus")
EI_TALLENNETA = ("klevra_radioosoite", "klevra_paivita_palatessa", "klevra_paivitysvahti", "klevra_ipvahti", "klevra_laturivahti", "klevra_laitemittari", "klevra_yhteysvahti", "klevra_nettinopeus", "klevra_kaiuttimet", "klevra_musiikkiajastus", "klevra_suihkuaani", "klevra_taloasetus")     # kuten ennenkin: tallentavat itse muutoksen yhteydessä


def ota_omistus(hass, entry):
    """True, jos tämä merkintä käynnistää yhteiset hallinnat. Ei odotuksia: kaksi samaan aikaan käynnistyvää ei voi saada molemmat."""
    return hass.data.setdefault(OMISTAJA, entry.entry_id) == entry.entry_id


def omistaa(hass, entry):
    """Purussa: vain varma omistaja pysäyttää yhteiset hallinnat."""
    return hass.data.get(OMISTAJA) == entry.entry_id


def on_omistaja(hass, entry):
    """Alustoille (switch, select, …): luodaanko yhteiset entiteetit tälle merkinnälle."""
    omistaja = hass.data.get(OMISTAJA)
    return omistaja is None or omistaja == getattr(entry, "entry_id", None)


async def pura_hallinnat(hass):
    """Pysäytä ja tallenna yhteiset hallinnat. Yhden virhe ei jätä muita käyntiin."""
    hass.data.pop("klevra_ryhmat", None)
    # Portin 8123 välitys tässä eikä merkinnän purkukutsuissa: HA ajaa ne vasta luovutuksen jälkeen, jolloin ne sammuttaisivat uuden.
    try:
        from . import portti8123

        await portti8123.pysayta(hass)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: portin 8123 välityksen pysäytys ei onnistunut (%s)", type(e).__name__)
    # 🧾 Kotiloki: kuuntelijat ja ajastin pois ja puskuri levylle. Valinta ja puskuri säilyvät: uudelleenlataus jatkaa keruuta.
    try:
        from . import kotiloki_ha

        await kotiloki_ha.pura(hass)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: kotilokin pysäytys ei onnistunut (%s)", type(e).__name__)
    for avain in HALLINNAT:
        o = hass.data.get(avain)
        if o is None:
            continue
        try:
            if avain not in EI_TALLENNETA:
                await o.tallenna()
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: hallinnan %s tallennus ei onnistunut (%s)", avain, type(e).__name__)
        try:
            if hasattr(o, "lopeta"):
                o.lopeta()
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Klevra: hallinnan %s pysäytys ei onnistunut (%s)", avain, type(e).__name__)
        hass.data.pop(avain, None)
    # Viimeisenä, koska yhteyden sulkeminen voi kestää muutaman sekunnin: palovahti ja muut on silloin jo pysäytetty ja tallennettu.
    try:
        from . import soittosyy

        await soittosyy.pysayta(hass)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: soiton seurannan pysäytys ei onnistunut (%s)", type(e).__name__)
    try:
        from . import spotify

        hass.data.pop("klevra_radio_sallittu", None)     # radio.py: sama sääntö kuin Spotifyn kytkimellä
        await spotify.pysayta(hass)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Klevra: Spotifyn liitoksen pysäytys ei onnistunut (%s)", type(e).__name__)


def sillat(hass):
    d = hass.data.get(DOMAIN)
    return d if isinstance(d, dict) else {}


def seuraaja(hass, entry):
    """Ladattu toinen merkintä, joka saa hallinnat. Ensisijaisesti sellainen, jonka tunnus kelpaa."""
    from homeassistant.config_entries import ConfigEntryState

    ehdokkaat = [e for e in hass.config_entries.async_entries(DOMAIN)
                 if e.entry_id != entry.entry_id and e.state is ConfigEntryState.LOADED]
    s = sillat(hass)
    ehdokkaat.sort(key=lambda e: {True: 0, None: 1, False: 2}[getattr(s.get(e.entry_id), "tunnus_kelpaa", None)])
    return ehdokkaat[0] if ehdokkaat else None


def vapauta(hass):
    """Omistus vapaaksi. Vasta entiteettien purun jälkeen: aiemmin toinen merkintä loisi samat entiteetit rinnalle."""
    hass.data.pop(OMISTAJA, None)


async def luovuta(hass, entry):
    """Omistaja on purettu: seuraava merkintä ladataan uudelleen omistajaksi. Kutsutaan entiteettien purun jälkeen mutta ennen kuin HA
    siivoaa poistetun merkinnän rekisteristä, jotta entiteettien nimet ja huoneet siirtyvät mukana."""
    uusi = seuraaja(hass, entry)
    if uusi is not None:
        _LOGGER.info("Klevra: yhteiset hallinnat siirtyvät toiselle Klevra-merkinnälle")
        try:
            await hass.config_entries.async_reload(uusi.entry_id)
        except Exception as e:  # noqa: BLE001 — toinenkin merkintä on juuri purkautumassa: se saa omistuksen käynnistyessään
            _LOGGER.debug("Klevra: toista merkintää ei voitu ladata uudelleen (%s)", type(e).__name__)


# ── Vain yksi silta ohjaa ────────────────────────────────────────────────────
#
# Kaksi voimassa olevaa tunnusta (esim. kaksi kotia) toisi saman laitteen kahden palvelinkodin ohjaukseen. Aktiivinen on merkintä,
# jonka tunnus ei ole saanut 401:tä; useasta viimeksi lisätty. Valinta riippuu vain tallennetusta luontiajasta ja 401:stä, joten se
# on sama joka käynnistyksessä. Verkkovirhe ei vaihda aktiivista.

def ikajarjestys(entry):
    """HA < 2024.7 ei tunne luontiaikaa: silloin entry_id (ULID) ratkaisee, ja sekin on aikajärjestyksessä."""
    aika = getattr(entry, "created_at", None)
    return (aika.timestamp() if aika is not None else 0.0, entry.entry_id)


def _aktiivinen_id(hass):
    from homeassistant.config_entries import ConfigEntryState as T
    from homeassistant.core import CoreState

    tilat = {T.LOADED, T.SETUP_IN_PROGRESS}
    if hass.state in (CoreState.not_running, CoreState.starting):
        tilat.add(T.NOT_LOADED)     # HA käynnistyy (is_running on tosi jo starting-tilassa): toinen merkintä on tulossa, sitä odotetaan
    s = sillat(hass)
    ehdokkaat = [e for e in hass.config_entries.async_entries(DOMAIN) if not e.disabled_by and e.state in tilat]
    if not ehdokkaat:
        return None
    return max(ehdokkaat, key=lambda e: (getattr(s.get(e.entry_id), "tunnus_kelpaa", None) is not False, ikajarjestys(e))).entry_id


def lepaa(hass, silta):
    """True, jos toinen merkintä ohjaa. YAML-asennuksella ei ole merkintää, joten se ei lepää."""
    entry = getattr(silta, "entry", None)
    if entry is None:
        return False
    valittu = _aktiivinen_id(hass)
    return valittu is not None and valittu != entry.entry_id


def aktiiviset_sillat(hass):
    """Sillat, jotka saavat lähettää ja ohjata (enintään yksi merkintä)."""
    return [s for s in sillat(hass).values() if not lepaa(hass, s)]


def heraa(hass):
    """Tilanne muuttui (401, poisto, uusi merkintä): lepäävät sillat tarkistavat heti, onko vuoro niiden."""
    for s in sillat(hass).values():
        tapahtuma = getattr(s, "heratys", None)
        if tapahtuma is not None:
            tapahtuma.set()


def perusnimi(nimi):
    return (nimi or "Klevra Home").removesuffix(VANHA_PAATE).removesuffix(LEPO_PAATE)


def _nimea(hass, silta, entry, paate):
    """Merkinnän nimen pääte, jotta käyttäjä erottaa kaksi samannimistä. Ei lataa siltaa uudelleen."""
    nimi = perusnimi(entry.title) + paate
    if nimi == entry.title:
        return
    silta.ohita_uudelleenlataus = True
    if not hass.config_entries.async_update_entry(entry, title=nimi) or not entry.update_listeners:
        silta.ohita_uudelleenlataus = False


def paivita_ilmoitukset(hass):
    """Korjaukset-lista, kun jokin toinen merkintä toimii: 401-merkintä tai toimiva mutta lepäävä. Muuten ilmoitus poistuu."""
    try:
        from homeassistant.helpers import issue_registry as ir

        kaikki = sillat(hass)
        toimiva = any(getattr(s, "tunnus_kelpaa", None) is True and not lepaa(hass, s) for s in kaikki.values())
        for eid, silta in kaikki.items():
            entry = getattr(silta, "entry", None)
            if entry is None:
                continue
            avain, paate = None, ""
            if toimiva and silta.tunnus_kelpaa is False:
                avain, paate = ILMOITUS, VANHA_PAATE
            elif toimiva and silta.tunnus_kelpaa is True and lepaa(hass, silta):
                avain, paate = ILMOITUS + "_lepaa", LEPO_PAATE
            _nimea(hass, silta, entry, paate)
            if avain:
                ir.async_create_issue(hass, DOMAIN, f"{ILMOITUS}_{eid}", is_fixable=False, severity=ir.IssueSeverity.WARNING,
                                      translation_key=avain, translation_placeholders={"nimi": entry.title})
            else:
                ir.async_delete_issue(hass, DOMAIN, f"{ILMOITUS}_{eid}")
    except Exception as e:  # noqa: BLE001 — ilmoitus ei saa kaataa siltaa
        _LOGGER.warning("Klevra: kaksoismerkinnän ilmoitusta ei voitu päivittää (%s)", type(e).__name__)


def poista_ilmoitus(hass, entry):
    try:
        from homeassistant.helpers import issue_registry as ir

        ir.async_delete_issue(hass, DOMAIN, f"{ILMOITUS}_{entry.entry_id}")
    except Exception as e:  # noqa: BLE001
        _LOGGER.debug("Klevra: ilmoitusta ei voitu poistaa (%s)", type(e).__name__)
    paivita_ilmoitukset(hass)
    heraa(hass)


def liitoksen_tila(hass):
    """Kortin vahdille: «ei» (ei merkintää), «hylatty» (kaikki käytössä olevat saavat 401), muuten «kunnossa». Käyttäjän käytöstä
    poistama merkintä on «kunnossa»: siihen ei kosketa eikä sen rinnalle tehdä uutta."""
    merkinnat = hass.config_entries.async_entries(DOMAIN)
    if not merkinnat:
        return "ei"
    kaytossa = [e for e in merkinnat if not e.disabled_by]
    s = sillat(hass)
    if kaytossa and all(getattr(s.get(e.entry_id), "tunnus_kelpaa", None) is False for e in kaytossa):
        return "hylatty"
    return "kunnossa"


def tunnettu(hass, tunnus):
    """Onko tunnus jo jossakin merkinnässä (myös kelpaamattomana)."""
    return any(e.data.get("tunnus") == tunnus for e in hass.config_entries.async_entries(DOMAIN))
