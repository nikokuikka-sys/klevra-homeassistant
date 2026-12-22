"""
Klevran asennusdialogi (Config Flow).

Asennus on: Asetukset → Laitteet ja palvelut → Lisää integraatio → Klevra Home
→ liitä siltatunnus. Tiedostoja ei kopioida eikä configuration.yaml:ia muokata.

🔴 TUNNUS TARKISTETAAN HETI. Jos tunnus on väärä, se kerrotaan dialogissa — ei
tuntia myöhemmin lokissa. Tarkistus käyttää samaa `GET /api/silta/tila`-reittiä
jonka palvelin tarjoaa, eikä omaa tarkistusreittiä: yksi reitti vähemmän
rikkoutuvaa pintaa.
"""
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN, KIINNOSTAVAT, OLETUS_PALVELIN, OTSAKE, POLKU_TILA
from .laskenta import kelpo_teho
from .tunnuskierto import unohda
from .yksimerkinta import VANHA_PAATE


class KlevraConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Asennus käyttöliittymästä."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return KlevraOptionsFlow(config_entry)

    async def async_step_user(self, user_input=None):
        virheet = {}

        if user_input is not None:
            tunnus = user_input["tunnus"].strip()
            palvelin = user_input.get("palvelin", OLETUS_PALVELIN).rstrip("/")

            tulos = await self._tarkista(palvelin, tunnus)
            if tulos.get("ok"):
                return await self._liita(palvelin, tunnus)
            virheet["base"] = tulos.get("syy") or "yhteysvirhe"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("tunnus"): str,
                    vol.Optional("palvelin", default=OLETUS_PALVELIN): str,
                }
            ),
            errors=virheet,
        )

    async def async_step_import(self, user_input=None):
        """🪪 LIITOS KORTILTA (liitos.py). Ei lomaketta, ei kirjautumista.

        Sama tarkistus kuin käyttöliittymän polulla: väärä tunnus ei saa jäädä
        asennukseksi, joka näyttää olevansa kunnossa. Jos tarkistus ei mene
        läpi, tämä keskeytyy ja `liitos.vahdi` yrittää uudelleen — palvelin voi
        olla alhaalla juuri sillä sekunnilla kun kortti käynnistyy.
        """
        d = user_input or {}
        tunnus = str(d.get("tunnus") or "").strip()
        palvelin = str(d.get("palvelin") or OLETUS_PALVELIN).rstrip("/")
        if not tunnus:
            return self.async_abort(reason="tunnus_puuttuu")

        tulos = await self._tarkista(palvelin, tunnus)
        if not tulos.get("ok"):
            return self.async_abort(reason=tulos.get("syy") or "yhteysvirhe")
        return await self._liita(palvelin, tunnus)

    async def _liita(self, palvelin, tunnus):
        """🔁 Uusi tunnus on tarkistettu. Yhdessä Home Assistantissa on yksi Klevra-merkintä [Home 1 22.12.2026]:

          sama tunnus jo merkinnässä      → keskeytys (muuten data lähtisi tuplana)
          ei merkintää                    → uusi merkintä
          vanha tunnus saa 401            → sama merkintä päivitetään uuteen tunnukseen, asetukset säilyvät
          vanha tunnus toimii             → selvä keskeytys: toimivaa liitosta ei vaihdeta hiljaa toiseen kotiin
          vanhaa ei voitu tarkistaa       → keskeytys, koska se voi olla toimiva
        """
        kaikki = self._async_current_entries(include_ignore=False)
        if any(e.data.get("tunnus") == tunnus for e in kaikki):
            return self.async_abort(reason="already_configured")
        await self.async_set_unique_id(tunnus[:16])
        merkinnat = [e for e in kaikki if not e.disabled_by]
        if not merkinnat:
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title="Klevra Home", data={"tunnus": tunnus, "palvelin": palvelin})
        syyt = []
        for e in merkinnat:
            t = await self._tarkista(str(e.data.get("palvelin") or OLETUS_PALVELIN).rstrip("/"), str(e.data.get("tunnus") or ""))
            syyt.append("toimii" if t.get("ok") else t.get("syy"))
        if "toimii" in syyt:
            return self.async_abort(reason="vanha_tunnus_toimii")
        if any(s != "tunnus_ei_kelpaa" for s in syyt):
            return self.async_abort(reason="vanhaa_ei_voitu_tarkistaa")
        entry = merkinnat[0]
        await unohda(self.hass, entry)
        self.hass.config_entries.async_update_entry(
            entry, unique_id=tunnus[:16], title=(entry.title or "Klevra Home").removesuffix(VANHA_PAATE),
            data={**entry.data, "tunnus": tunnus, "palvelin": palvelin})
        if not entry.update_listeners:      # ei ladattu: kuuntelija ei käynnistä siltaa uudella tunnuksella
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason="tunnus_paivitetty")

    async def _tarkista(self, palvelin, tunnus):
        """Varmista että tunnus kelpaa ennen kuin integraatio luodaan."""
        try:
            istunto = async_get_clientsession(self.hass)
            vastaus = await istunto.get(
                f"{palvelin}{POLKU_TILA}",
                headers={OTSAKE: tunnus},
                timeout=15,
            )
            if vastaus.status == 401:
                return {"ok": False, "syy": "tunnus_ei_kelpaa"}
            if vastaus.status != 200:
                return {"ok": False, "syy": "palvelin_ei_vastaa"}
            return await vastaus.json()
        except Exception:  # noqa: BLE001
            return {"ok": False, "syy": "yhteysvirhe"}


class KlevraOptionsFlow(config_entries.OptionsFlow):
    """🏠 «Jaettavat laitteet» [erä 1, 14.12.2026]: käyttäjä valitsee HA:ssa, mitkä laitteet
    lähtevät Klevra Homeen. Tyhjä valinta = kaikki tuetut laitteet (kuten ennen).

    🔴 RAJAUS TEHDÄÄN KOTONA. Palvelin ei näe valitsematonta laitetta lainkaan, eikä sitä voi
    ohjata Klevrasta (komento hylätään, jos entiteetti ei ole valittujen joukossa).
    """

    def __init__(self, config_entry):
        # Oma kenttä: `self.config_entry`-asetus on vanhentunut uusissa HA-versioissa, mutta vanhat tarvitsevat argumentin.
        self._entry = config_entry

    async def async_step_init(self, user_input=None):
        """⚡ 1.16.0: valikko «Jaettavat laitteet» tai «Laitteiden tehot»."""
        # 🔓 1.44.0: «Jaettavat laitteet» poistettu valikosta: kaikki laitteet jaetaan aina.
        return self.async_show_menu(step_id="init", menu_options=["tehot"])

    def _tallenna(self, **muutos):
        """Säilytä toisen valikon asetukset: jaettavat laitteet ja tehot ovat samassa options-oliossa."""
        uusi = dict(self._entry.options)
        uusi.update(muutos)
        return self.async_create_entry(title="", data=uusi)

    async def async_step_laitteet(self, user_input=None):
        if user_input is not None:
            return self._tallenna(entiteetit=list(user_input.get("entiteetit") or []))
        lajit = sorted({k.rstrip(".") for k in KIINNOSTAVAT})
        nykyiset = list(self._entry.options.get("entiteetit") or [])
        return self.async_show_form(
            step_id="laitteet",
            data_schema=vol.Schema(
                {
                    vol.Optional("entiteetit", default=nykyiset): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain=lajit, multiple=True)
                    ),
                }
            ),
        )

    async def async_step_tehot(self, user_input=None):
        """⚡ Laitteen teho (W). Arvo 0 poistaa laitteen arvioinnin. Yksi laite kerrallaan, muut säilyvät."""
        tehot = dict(self._entry.options.get("tehot") or {})
        if user_input is not None:
            eid = str(user_input.get("laite") or "")
            w = kelpo_teho(user_input.get("teho_w"))
            if eid:
                if w is None:
                    tehot.pop(eid, None)
                else:
                    tehot[eid] = w
            return self._tallenna(tehot=tehot)
        nykyiset = ", ".join(f"{e}: {w:g} W" for e, w in sorted(tehot.items())) or "ei vielä yhtään"
        return self.async_show_form(
            step_id="tehot",
            data_schema=vol.Schema(
                {
                    vol.Required("laite"): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain=["light", "switch", "fan", "input_boolean", "media_player", "climate", "humidifier", "remote", "vacuum", "water_heater"])
                    ),
                    vol.Required("teho_w", default=0): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0, max=20000, step=0.5, unit_of_measurement="W", mode="box")
                    ),
                }
            ),
            description_placeholders={"nykyiset": nykyiset},
        )
