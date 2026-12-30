"""🔐 Avaava komento ei toteudu jälkikäteen (simulaatio 30.12.2026). Puhdas: ei Home Assistantia.

Palvelin kertoo komennon iän (`ika_s`, palvelimet 27.12.2026 alkaen). Lukon avaus, venttiilin avaus, hälyttimen purku ja oven, portin tai
autotallin oven avaus toteutetaan vain, jos käsky on enintään VOIMASSA_S sekuntia vanha. Mitattu testikodissa: nettikatkon aikana annettu lukon
avaus toteutui 68 s myöhemmin, kun yhteys palasi. Raja 45 s kattaa lyhyen pätkäisyn (14 s katkon jälkeen kyselyaukko oli enintään 27,7 s).
🔴 Turvaa lisäävät komennot (lukitus, sulku, viritys, sammutus) eivät vanhene täällä: myöhässä lukittu ovi on se, mitä pyydettiin.
🔴 Ikä, jota ei kerrottu, ei ole vanha: vanhemman palvelimen komento ilman ikää toteutetaan kuten ennen."""
from __future__ import annotations

VOIMASSA_S = 45
AVAAVAT = frozenset({"lock.unlock", "lock.open", "valve.open_valve", "alarm_control_panel.alarm_disarm"})
OVIEN_AVAUS = "cover.open_cover"
OVILUOKAT = frozenset({"garage", "gate", "door"})


def avaava(palvelu, laiteluokka=None) -> bool:
    return palvelu in AVAAVAT or (palvelu == OVIEN_AVAUS and laiteluokka in OVILUOKAT)


def vanhentunut(palvelu, ika_s, laiteluokka=None) -> bool:
    """Onko avaava komento liian vanha toteutettavaksi."""
    if isinstance(ika_s, bool) or not isinstance(ika_s, (int, float)) or ika_s != ika_s:
        return False
    return avaava(palvelu, laiteluokka) and ika_s > VOIMASSA_S
