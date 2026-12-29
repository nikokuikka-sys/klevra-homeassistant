"""🎉 SOITTOJONON JÄRJESTYS JA TALLENNUS (Niko 29.12.2026: «Rakenna Media mallikuvien mukaan», osa D).

`musiikki_jono_tee` {teko: "siirra", entity_id, tunnus, jalkeen: tunnus|null} → {siirretty}
  Kappale siirtyy kappaleen `jalkeen` perään, tai null = heti ensimmäiseksi, johon voi siirtää. Tunnukset ovat jonon rivien omia,
  joten kappaleen vaihtuminen kesken raahauksen ei siirrä väärää riviä.
`musiikki_jono_tee` {teko: "tallenna", entity_id, nimi} → {tulos, maara|null, spotify, lista, tehtava?}: jono uudeksi soittolistaksi (omatlistat.py:n säännöt).
  `maara` = montako kappaletta listalle tuli. Listalle ei tule kappaletta kahdesti, eikä Spotifyyn sellaista, jota siellä ei ole.

🔴 Soiva ja seuraavaksi varattu kappale eivät siirry: soitin on jo ladannut ne. Music Assistant (2.11.2) ohittaa sellaisen siirron ääneti,
   joten raja tarkistetaan täällä ja kerrotaan syynä `jo_varattu`.
"""
from __future__ import annotations

import re

from . import omatlistat as O
from .musiikkihaku import HakuVirhe

JONO_ENINTAAN = 500
TUNNUS = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def lukittu(q):
    """Viimeinen jonon paikka, jota ei voi siirtää. -1 = kaiken voi. Vanha Music Assistant ei kerro rajaa: silloin soittimen lataama kappale."""
    if "last_locked_index" in q:
        i = q["last_locked_index"]
    else:
        i = max((x for x in (q.get("current_index"), q.get("index_in_buffer")) if isinstance(x, int)), default=None)
    return i if isinstance(i, int) else -1


def siirto(rivit, alku, tunnus, jalkeen, raja):
    """Montako paikkaa kappale siirtyy. `rivit` = jonon tunnukset paikasta `alku` alkaen."""
    if tunnus not in rivit or (jalkeen is not None and jalkeen not in rivit):
        raise HakuVirhe("kappale_ei_jonossa")
    mista = alku + rivit.index(tunnus)
    if mista <= raja:
        raise HakuVirhe("jo_varattu")
    if jalkeen is None:
        return raja + 1 - mista
    kohta = alku + rivit.index(jalkeen)
    mihin = kohta if kohta > mista else kohta + 1 if kohta < mista else mista
    if mihin <= raja:
        raise HakuVirhe("jo_varattu")
    return mihin - mista


class Jono(O.Kirjasto):
    async def tunnus(self, eid, jaettu):
        """Kaiuttimen soittava jono. Ryhmän jono on johtajalla."""
        from . import soittovuoro

        s = soittovuoro.hae(self.hass)
        if s.merkinta(eid) is None or (jaettu is not None and not jaettu(eid)):
            raise HakuVirhe("soitin_ei_kelpaa")
        if self.mass is None:
            raise HakuVirhe("musiikki_ei_valmis")
        eid = s.johtaja(eid, jaettu or (lambda _e: True))
        v = await self.hass.services.async_call("music_assistant", "get_queue", {"entity_id": eid}, blocking=True, return_response=True)
        q = ((v or {}).get(eid) or {}).get("queue_id")
        if not isinstance(q, str) or not q:
            raise HakuVirhe("jono_tyhja")
        return q

    async def siirra(self, jono, tiedot):
        tunnus, jalkeen = tiedot.get("tunnus"), tiedot.get("jalkeen")
        if not all(isinstance(x, str) and TUNNUS.match(x) for x in (tunnus, *([] if jalkeen is None else [jalkeen]))):
            raise HakuVirhe("kappale_ei_jonossa")
        q = await self.mass.send_command("player_queues/get", queue_id=jono) or {}
        alku = q["current_index"] if isinstance(q.get("current_index"), int) else 0
        rivit = await self.mass.send_command("player_queues/items", queue_id=jono, limit=JONO_ENINTAAN, offset=alku)
        n = siirto([x.get("queue_item_id") for x in rivit or [] if isinstance(x, dict)], alku, tunnus, jalkeen, lukittu(q))
        if n:                                    # 🔴 0 tarkoittaisi Music Assistantille «ensimmäiseksi»
            await self.mass.send_command("player_queues/move_item", queue_id=jono, queue_item_id=tunnus, pos_shift=n)
        return {"siirretty": n != 0}

    async def tallenna(self, jono, nimi):
        nimi = O.nimeksi(nimi)
        if not (await self.mass.send_command("player_queues/get", queue_id=jono) or {}).get("items"):
            raise HakuVirhe("jono_tyhja")
        await self._avaa()
        await self.uusi_nimi(nimi)
        lista, tila = await self._luo(nimi)
        tulos = {"tulos": "lista_tehty"}
        try:
            tulos = await self._seuraa(await self.mass.send_command("player_queues/add_to_playlist", queue_id=jono, db_playlist_id=O.LISTA.match(lista["uri"]).group(1)))
        except Exception:  # noqa: BLE001 — lista on jo olemassa, ja se kerrotaan
            pass
        return {"maara": None, **tulos, "lista": lista, "spotify": tila}


async def tee(hass, tiedot, jaettu=None):
    t = tiedot or {}
    j = Jono(hass)

    async def tyo():
        if t.get("teko") not in ("siirra", "tallenna"):
            raise HakuVirhe("kappale_ei_jonossa")
        q = await j.tunnus(str(t.get("entity_id") or ""), jaettu)
        return await (j.siirra(q, t) if t["teko"] == "siirra" else j.tallenna(q, t.get("nimi")))
    return await O._aja(tyo(), True)
