"""🔘 KYTKINTEN PAINALLUKSET (1.168.0, Niko 27.12.2026 klo 21.40): «mikä kytkin ohjaa mitäkin laitetta painalluksista ja miksi kytkin 5 ei toimi».

Puhdas laskenta ilman Home Assistantia: painalluksen tulkinta, loki, oppiminen ja automaation laukaisimet. HA-osa on kytkinyhteydet.py.
🔴 Opittu yhteys on päätelmä, ei varma tieto. Se vaatii toistuvan näytön, eikä muuten yhtä usein vaihtuva valo kelpaa.
🔴 Painallukset kertovat, milloin kotona on oltu: loki on enintään 7 vuorokautta ja määrä on rajattu.
"""
from __future__ import annotations

import bisect
import re

from . import kytkinoppi as O, viisinappi as V

SAILYTYS_S = 7 * 86400
PAINALLUKSIA, VAIHTOJA, VAIHTOJA_LAITE, KATKOJA = 3000, 4000, 400, 600
#: Valo lasketaan painallukselle, jos se vaihtui tässä ajassa. Tilan raportti voi ehtiä hieman ennen painalluksen tapahtumaa.
REAGOI_S, ETUAIKA_S = 10.0, 1.0
#: Kahden eri painikkeen painallus näin lähekkäin: ei tiedetä, kumpi vaikutti.
SEKAVA_S = 2.0
#: Kokeilussa omistaja painaa painikkeita vuorotellen muutaman sekunnin välein: vain näin tuore toinen painallus jättää epäselväksi, kumpi vaihtoi valon.
KOE_SEKAVA_S = 3.0
SARJA_S, TUPLARIVI_S, HIMMENNYS_S = 10.0, 0.25, 1.0
OSUMIA, OSUUS, MUULLOIN = 3, 0.6, 0.2
TAVAT = ("paalle", "pois", "vaihto", "lyhyt", "tupla", "tripla", "pitka", "vapautus", "himmennys", "tilanne", "muu")
#: Tapa, josta valon päälle/pois-vaihto voi seurata.
OPITTAVAT = ("paalle", "pois", "vaihto", "lyhyt", "tupla", "tripla", "pitka", "tilanne")

_KOMENNOT = {
    "on": "paalle", "off": "pois", "toggle": "vaihto", "on_with_timed_off": "paalle", "off_with_effect": "pois", "on_with_recall_global_scene": "paalle",
    "recall": "tilanne", "scene": "tilanne", "press": "lyhyt", "single": "lyhyt", "click": "lyhyt", "remote_button_short_press": "lyhyt", "short_press": "lyhyt",
    "keypressed": "lyhyt", "initial_press": "lyhyt", "double": "tupla", "remote_button_double_press": "tupla", "double_press": "tupla", "keypressed2x": "tupla",
    "hold": "pitka", "long": "pitka", "long_press": "pitka", "remote_button_long_press": "pitka", "keyhelddown": "pitka",
    "triple": "tripla", "triple_press": "tripla", "remote_button_triple_press": "tripla", "keypressed3x": "tripla", "quadruple": "muu", "remote_button_quadruple_press": "muu", "shake": "muu",
    # Vapautus on oma eleensä vain pitkän painalluksen ja himmennyksen jälkeen: tavallisen painalluksen loppu ei ole toinen painallus.
    "long_release": "vapautus", "hold_release": "vapautus", "remote_button_long_release": "vapautus", "brightness_stop": "vapautus", "stop": "vapautus", "stop_with_on_off": "vapautus",
}
#: Eleen loppu tai laitteen oma ilmoitus: ei painallus.
_OHITA = re.compile(r"stop|release|attribute|checkin|check_in|reset|status|notification|query|get_|released|warning|squawk")
_ZIGBEE_KLUSTERIT = (5, 6, 8, 18, 64512, 64704)


def tapa(komento) -> str | None:
    """Kytkimen lähettämä komento → painallustapa. None = ei painallus. Tuntematon komento → None: sitä ei arvata painallukseksi."""
    k = re.sub(r"[\s\-]+", "_", str(komento or "").strip().lower())
    if k in _KOMENNOT:
        return _KOMENNOT[k]
    if not k or _OHITA.search(k):
        return None
    if re.match(r"(move|step|brightness|dim|color|arrow|rotate)", k):
        return "himmennys"
    return None


def zha_painallus(data, viisi=False, oppi=None) -> dict | None:
    """zha_event → {kanava, tapa} tai None. `viisi` = IKEAn viisipainikkeinen: painike komennosta ja argumenteista (viisinappi.py).
    `oppi` = omistajan opettama kartta (kytkinoppi.py): tuntematon painallus jää tavalliseen tulkintaan."""
    if not isinstance(data, dict):
        return None
    v = O.tunnista(oppi, data) if oppi else None
    if v:
        return O.painallus(v)
    if viisi:
        v = V.tunnista(data)
        return {"kanava": V.NUMERO[v[0]], "tapa": v[1]} if v else None
    kl = data.get("cluster_id")
    k = tapa(data.get("command"))
    if k is None or (isinstance(kl, int) and kl not in _ZIGBEE_KLUSTERIT and k in ("paalle", "pois", "vaihto", "vapautus")):
        return None
    ep = data.get("endpoint_id")
    return {"kanava": ep if isinstance(ep, int) and 0 < ep < 241 else None, "tapa": k}


def z2m_painallus(toiminto) -> dict | None:
    """Zigbee2MQTT:n action («on_l2», «2_single», «single», «off») → {kanava, tapa} tai None."""
    s = str(toiminto or "").strip().lower()[:60]
    kanava = None
    m = re.fullmatch(r"(?:button_)?(\d{1,2})_(.+)", s)
    if m:
        kanava, s = int(m[1]), m[2]
    else:
        m = re.fullmatch(r"(.+?)_l?(\d{1,2})", s)
        if m:
            s, kanava = m[1], int(m[2])
    k = tapa(s)
    return None if k is None else {"kanava": kanava, "tapa": k}


#: Tapahtumaentiteetin (Shelly, Matter, Hue …) laji, jonka jälkeen laite lähettää vielä oman tulkintansa.
_ALUT = ("btn_down", "initial_press", "press_down", "press_start")
_TULKINNAT = {"single_push": "lyhyt", "multi_press_1": "lyhyt", "double_push": "tupla", "multi_press_2": "tupla", "long_push": "pitka", "single_long": "pitka",
              "long_single": "pitka", "triple_push": "tripla", "multi_press_3": "tripla", "sss": "tripla", "short_press": "lyhyt", "s": "lyhyt", "l": "pitka", "ss": "tupla",
              # Home Assistant 2026.12:n yhteiset painiketyypit (ButtonEventType).
              "single_press": "lyhyt", "press_end": "lyhyt", "multi_press": "tupla", "long_press_start": "pitka", "long_press_end": "vapautus"}
#: Pelkkä pitkä painallus ei kerro lyhyttä: silloin painalluksen alku on ainoa merkki lyhyestä.
_LYHYET = tuple(k for k, v in _TULKINNAT.items() if v == "lyhyt")
#: 🔴 ZHA kertoo saman painalluksen myös tapahtumana zha_event, josta painike tunnistetaan: entiteettiä ei lasketa toiseksi painallukseksi.
MUUTA_KAUTTA = ("ring", "unifiprotect", "zha")


def tapahtuma_painallus(tyyppi, tyypit=None) -> str | None:
    """event-entiteetin event_type → tapa. Painalluksen alku ohitetaan, jos laite kertoo myös tulkinnan: muuten sama painallus laskettaisiin kahdesti."""
    s = str(tyyppi or "").strip().lower()
    if s in _TULKINNAT:
        return _TULKINNAT[s]
    if s in _ALUT:
        return None if any(str(x).lower() in (_LYHYET if s == "press_start" else _TULKINNAT) for x in tyypit or ()) else "lyhyt"
    return tapa(s)


def reitti(ctx, vanhempi, kayttaja, kutsut, painallukset, automaatiot):
    """Kuka vaihtoi valon: (reitti, automaatio, painallus). Seuraa HA:n kontekstiketjua taaksepäin. Puhdas.

    kutsut {ctx: vanhempi | None}: HA:n palvelukutsut ja automaatiot, painallukset {ctx: (laite, kanava, tapa)}, automaatiot {ctx: entity_id}."""
    ketju, x = [], ctx
    for x0 in (ctx, vanhempi):
        x = x0
        for _ in range(6):
            if not x or x in ketju:
                break
            ketju.append(x)
            x = kutsut.get(x)
    au = next((automaatiot[c] for c in ketju if c in automaatiot), None)
    p = next((painallukset[c] for c in ketju if c in painallukset), None)
    if p is not None:
        return "automaatio", au, p
    if kayttaja or vanhempi or ctx in kutsut:
        return "muu", au, None
    return "suora", None, None


def zwave_painallus(data) -> dict | None:
    """zwave_js_value_notification (Central Scene) → {kanava, tapa} tai None."""
    if not isinstance(data, dict) or data.get("command_class") not in (91, "91"):
        return None
    k = tapa(data.get("value"))
    try:
        kanava = int(str(data.get("property_key") if data.get("property_key") is not None else data.get("property_key_name")).lstrip("0") or 0)
    except ValueError:
        kanava = None
    return None if k is None else {"kanava": kanava if kanava and kanava < 241 else None, "tapa": k}


class Loki:
    """Painallukset [t, laite, kanava, tapa] ja vaihdot [t, entiteetti, päällä, reitti, automaatio, laite, kanava, tapa].
    Vaihdon reitti: 'automaatio' (HA ketjutti sen painalluksesta), 'muu' (sovellus, muu automaatio tai palvelukutsu), 'suora' (kukaan HA:ssa ei pyytänyt)."""

    def __init__(self, tarkka=False):
        # Tarkka: ajat pyöristämättä. Tallentimen rivit rajataan oman seurannan alkuun, ja pyöristetty aika voisi osua rajan väärälle puolelle.
        self._aika = (lambda t: t) if tarkka else (lambda t: round(t, 2))
        self.painallukset, self.vaihdot, self.alkoi, self.katkot = [], [], None, []

    def katko(self, t, entiteetti, alkaa):
        """Valo katosi tai palasi: [alku, entiteetti, loppu tai None]."""
        if alkaa:
            self.katkot.append([round(t, 2), entiteetti, None])
            del self.katkot[:-KATKOJA]
            return
        r = next((x for x in reversed(self.katkot) if x[1] == entiteetti and x[2] is None), None)
        if r is not None:
            r[2] = round(t, 2)

    def sulje_katkot(self, t):
        """Kuuntelussa oli tauko: paluuta ei nähty, joten avoin katko päättyy tähän. Yhä poissa oleva avataan uudelleen nykyisestä tilasta."""
        for r in self.katkot:
            if r[2] is None:
                r[2] = round(t, 2)

    def muu_painettu(self, laite, kanava, alku, loppu):
        """Painettiinko välillä jotain toista painiketta, josta valo olisi voinut vaihtua."""
        for r in reversed(self.painallukset):
            if r[0] < alku - ETUAIKA_S:
                return False
            if alku <= r[0] <= loppu and r[1:3] != [laite, kanava] and r[3] in OPITTAVAT:
                return True
        return False

    def painallus(self, t, laite, kanava, tapa_):
        """True, jos tämä on uusi painallus eikä saman eleen toinen viesti."""
        for r in reversed(self.painallukset[-8:]):
            if r[1:] == [laite, kanava, tapa_] and 0 <= t - r[0] < (HIMMENNYS_S if tapa_ == "himmennys" else TUPLARIVI_S):
                if tapa_ == "himmennys":
                    r[0] = t
                return False
        self.painallukset.append([self._aika(t), laite, kanava, tapa_])
        self.rajaa(t)
        return True

    def vaihto(self, t, entiteetti, paalla, reitti, automaatio=None, painallus=None):
        self.vaihdot.append([round(t, 2), entiteetti, bool(paalla), reitti, automaatio, *(painallus or (None, None, None))])
        if len(self.vaihdot) > VAIHTOJA or sum(1 for r in self.vaihdot[-1200:] if r[1] == entiteetti) > VAIHTOJA_LAITE:
            i = next((i for i, r in enumerate(self.vaihdot) if r[1] == entiteetti), 0)
            del self.vaihdot[i if len(self.vaihdot) <= VAIHTOJA else 0]
        self.rajaa(t)

    def rajaa(self, nyt):
        raja = nyt - SAILYTYS_S
        for lista, katto in ((self.painallukset, PAINALLUKSIA), (self.vaihdot, VAIHTOJA)):
            n = max(0, len(lista) - katto)
            if n and self.alkoi is not None:
                self.alkoi = max(self.alkoi, lista[n - 1][0])    # vanhin osa ei mahtunut: siltä ajalta ei tiedetä kaikkea
            while n < len(lista) and lista[n][0] < raja:
                n += 1
            del lista[:n]
        if self.alkoi is not None:
            self.alkoi = max(self.alkoi, raja)
        self.katkot = [r for r in self.katkot if r[2] is None or r[2] >= raja]

    def tyhjenna(self):
        self.painallukset, self.vaihdot, self.alkoi, self.katkot = [], [], None, []

    def vie(self):
        return {"painallukset": self.painallukset, "vaihdot": self.vaihdot, "alkoi": self.alkoi, "katkot": self.katkot}

    def lataa(self, d, nyt):
        d = d if isinstance(d, dict) else {}

        def kelpaa(r, n):
            return isinstance(r, list) and len(r) == n and isinstance(r[0], (int, float)) and r[0] <= nyt + 60

        self.painallukset = sorted((r for r in d.get("painallukset") or [] if kelpaa(r, 4)), key=lambda r: r[0])
        self.vaihdot = sorted((r for r in d.get("vaihdot") or [] if kelpaa(r, 8)), key=lambda r: r[0])
        self.katkot = [r for r in d.get("katkot") or [] if kelpaa(r, 3)]
        self.sulje_katkot(nyt)
        self.alkoi = d.get("alkoi") if isinstance(d.get("alkoi"), (int, float)) else None
        self.rajaa(nyt)

    def yhdista(self, painallukset, vaihdot, alku, nyt):
        """Tallentimesta luetut rivit ajalta ennen omaa seurantaa. Oma seuranta voittaa: samaa painallusta ei lasketa kahteen kertaan."""
        raja = self.alkoi if self.alkoi is not None else nyt
        # 🔴 Rajataan tarkalla ajalla ja pyöristetään vasta sitten: ylöspäin pyöristynyt painallus putoaisi, alaspäin pyöristynyt laskettaisiin kahdesti.
        ennen = lambda rivit: [[round(r[0], 2), *r[1:]] for r in sorted((r for r in rivit if r[0] < raja), key=lambda r: r[0])]  # noqa: E731
        self.painallukset = ennen(painallukset) + self.painallukset
        self.vaihdot = ennen(vaihdot) + self.vaihdot
        self.alkoi = min(raja, alku)
        self.rajaa(nyt)


def _mediaani(l):
    s = sorted(l)
    return s[(len(s) - 1) // 2] if s else None


def opi(loki, nyt, tunnetut=None, ryhmat=None):
    """Loki → [{laite, kanava, tapa, maara, viimeksi, vasteet: [{entiteetti, osumia, mahdollisia, viive_ms, reitti, automaatio, opittu}]}].

    `tunnetut` {(laite, kanava): {entiteetti}}: näiden vaste kerrotaan, vaikka osumia ei olisi. `ryhmat` {valoryhmä: {jäsen}}.
    Mahdollinen = painallus, jolla valo olisi voinut vaihtua: «päälle» ei vaihda valoa, joka on jo päällä."""
    tunnetut, ryhmat = tunnetut or {}, ryhmat or {}
    P, V = sorted(loki.painallukset, key=lambda r: r[0]), sorted(loki.vaihdot, key=lambda r: r[0])
    alku = loki.alkoi if loki.alkoi is not None else (P[0][0] if P else nyt)
    kesto = max(1.0, nyt - alku)
    nappi = lambda r: (r[1], r[2], r[3])  # noqa: E731
    per_valo = {}
    for v in V:
        per_valo.setdefault(v[1], []).append(v)

    valon_ajat = {e: [v[0] for v in l] for e, l in per_valo.items()}

    def ennen(eid, t):
        l = per_valo.get(eid)
        if not l:
            return None
        i = bisect.bisect_left(valon_ajat[eid], t - ETUAIKA_S)
        return (not l[0][2]) if i == 0 else l[i - 1][2]

    def sekava(k):
        """Painettiinko toista painiketta melkein samaan aikaan: painallus ei todista puolesta eikä vastaan."""
        return any(P[m][1:3] != P[k][1:3] and abs(P[m][0] - P[k][0]) <= SEKAVA_S for m in range(max(0, k - 5), min(len(P), k + 6)) if m != k)

    # Jokainen vaihto kuuluu enintään yhdelle painallukselle: viimeisimmälle ennen sitä.
    osumat, omat_vaihdot, j = {}, {}, 0
    ajat = [p[0] for p in P]
    for i, v in enumerate(V):
        if v[3] == "automaatio" and v[5] is not None:
            k = bisect.bisect_right(ajat, v[0] + ETUAIKA_S) - 1
            while k >= 0 and v[0] - ajat[k] <= 3 * REAGOI_S and P[k][1:] != [v[5], v[6], v[7]]:
                k -= 1
            if k >= 0 and P[k][1:] == [v[5], v[6], v[7]] and v[0] - ajat[k] <= 3 * REAGOI_S:
                osumat.setdefault((nappi(P[k]), v[1]), []).append((k, max(0.0, v[0] - ajat[k]), "automaatio", v[4]))
                omat_vaihdot.setdefault((nappi(P[k])[:2], v[1]), set()).add(i)
            continue
        if v[3] != "suora":
            continue
        k = bisect.bisect_right(ajat, v[0] + ETUAIKA_S) - 1
        while k >= 0 and P[k][3] not in OPITTAVAT and v[0] - ajat[k] <= REAGOI_S:
            k -= 1
        if k < 0 or v[0] - ajat[k] > REAGOI_S:
            continue
        p = P[k]
        if sekava(k):
            continue
        if p[3] == "paalle" and not v[2] or p[3] == "pois" and v[2]:
            continue
        osumat.setdefault((nappi(p), v[1]), []).append((k, max(0.0, v[0] - p[0]), "suora", None))
        omat_vaihdot.setdefault((nappi(p)[:2], v[1]), set()).add(i)

    napit = {}
    for i, p in enumerate(P):
        napit.setdefault(nappi(p), []).append(i)

    lasketut = {}

    def mahdolliset(n, eid):
        if (n, eid) not in lasketut:
            lasketut[(n, eid)] = _mahdolliset(n, eid)
        return lasketut[(n, eid)]

    def _mahdolliset(n, eid):
        ulos, ed = 0, None
        osuneet = {o[0] for o in osumat.get((n, eid), [])}
        for i in napit.get(n, ()):
            t = P[i][0]
            sarjassa = ed is not None and t - ed < SARJA_S
            ed = t
            if i in osuneet:
                ulos += 1
            elif not sarjassa and nyt - t >= REAGOI_S and not sekava(i):
                e = ennen(eid, t)
                if n[2] == "paalle" and e is True or n[2] == "pois" and e is False:
                    continue
                if n[2] in ("tupla", "tripla", "pitka", "vapautus", "tilanne", "himmennys"):
                    continue          # ei välttämättä vaihda valoa päälle tai pois
                ulos += 1
        return ulos

    def hudit(n, eid):
        """Viimeisimmät peräkkäiset painallukset, joilla valo ei vaihtunut, ja niistä ensimmäisen aika."""
        osuneet = {o[0] for o in osumat.get((n, eid), [])}
        m, alkaen, ed = 0, None, None
        for i in reversed(napit.get(n, ())):
            t = P[i][0]
            if i in osuneet:
                break
            if nyt - t < REAGOI_S or sekava(i) or (n[2] in ("paalle", "pois") and ennen(eid, t) is (n[2] == "paalle")):
                continue
            if ed is None or ed - t >= SARJA_S:
                m, alkaen = m + 1, t
            ed = t
        return m, alkaen

    def pari(n):
        """Saman kanavan päälle- ja pois-painallukset ovat yhden yhteyden kaksi suuntaa."""
        return [(n[0], n[1], x) for x in ("paalle", "pois")] if n[2] in ("paalle", "pois") else [n]

    # Vaihdot, joita kukaan HA:ssa ei pyytänyt ja joille ei löytynyt mitään painiketta: liiketunnistin, laitteen ajastin, kuulumaton kytkin.
    selitetyt, selittamatta = set().union(*omat_vaihdot.values()) if omat_vaihdot else set(), {}
    for i, v in enumerate(V):
        if v[3] == "suora" and i not in selitetyt:
            selittamatta[v[1]] = selittamatta.get(v[1], 0) + 1

    # Kanavan osumat yhteensä ja kuinka usein valo vaihtuu muulloin.
    def opittu(n, eid):
        os = [o for m in pari(n) for o in osumat.get((m, eid), []) if o[2] == "suora"]
        mahd = sum(mahdolliset(m, eid) for m in pari(n))
        if len({o[0] for o in os}) < OSUMIA or not mahd or len({o[0] for o in os}) / mahd < OSUUS:
            return False
        painalluksia = sum(len(napit.get(m, ())) for m in pari(n))
        muulloin = len(per_valo.get(eid) or []) - len(omat_vaihdot.get((n[:2], eid), ()))
        # 🔴 Liiketunnistimen valo syttyy, kun kytkimen luo kävellään: osuma ei silloin kerro kytkimestä. Selittämättömiä vaihtoja ei saa olla enempää kuin osumia.
        if selittamatta.get(eid, 0) > len({o[0] for o in os}):
            return False
        vapaa = max(60.0, kesto - painalluksia * REAGOI_S)
        return muulloin * REAGOI_S / vapaa < MUULLOIN * len({o[0] for o in os}) / mahd

    ulos = []
    for n, idt in napit.items():
        kandit = {e for (m, e) in osumat if m == n} | set(tunnetut.get(n[:2]) or ()) | set(tunnetut.get((n[0], None)) or ())
        vasteet = []
        for eid in sorted(kandit):
            os = osumat.get((n, eid), [])
            au = [o for o in os if o[2] == "automaatio"]
            h, h_alku = hudit(n, eid)
            vasteet.append({"entiteetti": eid, "osumia": len({o[0] for o in os}), "mahdollisia": mahdolliset(n, eid),
                            "viive_ms": round(1000 * _mediaani([o[1] for o in os])) if os else None,
                            "reitti": "automaatio" if len(au) * 2 > len(os) else "suora" if os else None,
                            "automaatio": au[-1][3] if au else None, "opittu": opittu(n, eid),
                            "huteja": h, "hudit_alkaen": h_alku})
        opitut = {v["entiteetti"] for v in vasteet if v["opittu"]}
        for v in vasteet:
            if v["opittu"] and opitut & set(ryhmat.get(v["entiteetti"]) or ()):
                v["opittu"] = False   # valoryhmä vaihtuu, koska sen jäsen vaihtuu: jäsenet kerrotaan
        ulos.append({"laite": n[0], "kanava": n[1], "tapa": n[2], "maara": len(idt), "viimeksi": P[idt[-1]][0], "vasteet": vasteet[:40]})
    ulos.sort(key=lambda r: (str(r["laite"]), str(r["kanava"] or ""), TAVAT.index(r["tapa"])))
    return ulos


#: Eleet, joista valon pitäisi vaihtua kerralla. Muista kerrotaan vain määrä.
ARVIOITAVAT = ("paalle", "pois", "vaihto", "lyhyt")


def paivat(loki, vuorokaudet, opitut, nyt):
    """Kokonaisten vuorokausien summat ilman kellonaikoja: [{paiva, laite, kanava, tapa, kohde, painalluksia, arvioituja, onnistui, ...}]. Puhdas.

    `vuorokaudet` [(«2026-12-27», alku, loppu)] kodin aikavyöhykkeellä, `opitut` {(laite, kanava, tapa): {entiteetti}} = tunnetut ja opitut kohteet.
    Rivi, jonka kohde on None, on painikkeen kaikki painallukset. 🔴 Arvioitu = valo olisi voinut vaihtua, sen tila tiedettiin, eikä muu kytkin sotkenut."""
    P, valot = sorted(loki.painallukset, key=lambda r: r[0]), {}
    for v in sorted(loki.vaihdot, key=lambda r: r[0]):
        valot.setdefault(v[1], []).append((v[0], v[2]))
    ajat, ulos = [p[0] for p in P], []
    for paiva, alku, loppu in vuorokaudet:
        if loki.alkoi is None or loki.alkoi > alku or nyt < loppu + 2 * REAGOI_S:
            continue
        napit = {}
        for p in P[bisect.bisect_left(ajat, alku):bisect.bisect_left(ajat, loppu)]:
            napit.setdefault((p[1], p[2], p[3]), []).append(p[0])
        for n, l in napit.items():
            avain = {"paiva": paiva, "laite": n[0], "kanava": n[1], "tapa": n[2]}
            ulos.append({**avain, "kohde": None, "painalluksia": len(l)})
            if n[2] not in ARVIOITAVAT:
                continue
            sarjat = []
            for t in l:
                if sarjat and t - sarjat[-1][-1] < SARJA_S:
                    sarjat[-1].append(t)
                else:
                    sarjat.append([t])
            for eid in sorted(opitut.get(n) or ()):
                v = valot.get(eid) or []
                if len(v) >= VAIHTOJA_LAITE and v[0][0] > alku:
                    continue          # valon vanhimmat vaihdot eivät mahtuneet lokiin
                r = {**avain, "kohde": eid, "painalluksia": len(l), "arvioituja": 0, "onnistui": 0, "uudelleen": 0, "ei_vastannut": 0, "vilkkui": 0, "katkolla": 0, "viive": [0, 0, 0, 0]}
                va = [x[0] for x in v]
                for s in sarjat:
                    t0, asti = s[0], s[-1] + REAGOI_S
                    a, b = bisect.bisect_left(va, t0 - ETUAIKA_S), bisect.bisect_right(va, asti)
                    omat = v[a:b]
                    if any(i + 2 < len(omat) and omat[i + 2][0] - omat[i][0] <= REAGOI_S for i in range(len(omat))):
                        r["vilkkui"] += 1
                    if any(k[1] == eid and k[0] <= asti and (k[2] is None or k[2] >= t0) for k in loki.katkot):
                        r["katkolla"] += 1
                        continue
                    ennen = None if not v else (not v[0][1]) if a == 0 else v[a - 1][1]
                    muu = any(p[1:4] != list(n) and p[3] in OPITTAVAT for p in P[bisect.bisect_left(ajat, t0 - ETUAIKA_S):bisect.bisect_right(ajat, asti)])
                    if ennen is None or muu or n[2] == "paalle" and ennen or n[2] == "pois" and not ennen:
                        continue
                    r["arvioituja"] += 1
                    if not omat:
                        r["ei_vastannut"] += 1
                    else:
                        viive = max(0.0, omat[0][0] - t0)
                        r["viive"][0 if viive < 0.5 else 1 if viive < 1 else 2 if viive <= 2 else 3] += 1
                        if viive <= REAGOI_S and (len(s) == 1 or omat[0][0] < s[1]):
                            r["onnistui"] += 1
                    if any(not any(x[0] < t for x in omat) for t in s[1:]):
                        r["uudelleen"] += 1
                ulos.append(r)
    return ulos


# ── Automaatiot, jotka laukaisee laite eikä entiteetti ─────────────────────

def _lista(x):
    return x if isinstance(x, list) else [] if x is None else [x]


def _malli(x):
    return isinstance(x, str) and ("{{" in x or "{%" in x)


def laukaisimet(asetus, laitetriggerit=None, ieeet=None, z2m=None, viidet=(), opit=None):
    """Automaation kytkinlaukaisimet [{laite, kanava, tapa}], `tapa` None = mikä tahansa tai ei tiedetä. Puhdas.

    laitetriggerit: {laite_id: {(type, subtype): {command, endpoint_id}}} (ZHA), ieeet: {ieee: laite_id}, z2m: {laitteen nimi: laite_id}."""
    laitetriggerit, ieeet, z2m, opit = laitetriggerit or {}, ieeet or {}, z2m or {}, opit or {}      # opit: {laite_id: opetettu kartta}
    ulos = []

    def lisaa(laite, kanava, tapa_):
        r = {"laite": laite, "kanava": kanava if isinstance(kanava, int) else None, "tapa": tapa_}
        if laite and r not in ulos:
            ulos.append(r)

    def kay(lista):
        for x in _lista(lista):
            if not isinstance(x, dict) or x.get("enabled") is False:
                continue
            if "triggers" in x and not (x.get("trigger") or x.get("platform")):
                kay(x["triggers"])
                continue
            laji = x.get("trigger") or x.get("platform")
            if laji == "device":
                d, ty, su = x.get("device_id"), x.get("type"), x.get("subtype")
                o = (laitetriggerit.get(d) or {}).get((ty, su))
                v = V.laukaisimesta(ty, su) if d in viidet else None
                n = O.tunnista(opit[d], o) if o and d in opit else None
                if v:
                    lisaa(d, V.NUMERO[v[0]], v[1])
                elif n:
                    lisaa(d, O.ALKU + n[0], n[1])
                elif o:
                    lisaa(d, o.get("endpoint_id"), tapa(o.get("command")) or tapa(ty))
                elif x.get("domain") == "mqtt":
                    p = z2m_painallus(su) or z2m_painallus(ty) or {}
                    lisaa(d, p.get("kanava"), p.get("tapa"))
                elif x.get("domain") in ("zha", "zwave_js", "matter"):
                    m = re.search(r"(\d{1,2})$", str(su or ""))
                    lisaa(d, int(m[1]) if m else None, tapa(ty))
            elif laji == "event":
                d = x.get("event_data") if isinstance(x.get("event_data"), dict) else {}
                tyypit = _lista(x.get("event_type"))
                if "zha_event" in tyypit:
                    laite = d.get("device_id") or ieeet.get(str(d.get("device_ieee") or "").lower())
                    if not laite and d.get("unique_id"):
                        laite = ieeet.get(":".join(str(d["unique_id"]).lower().split(":")[:8]))
                    if laite in viidet:             # tunnistamaton ehto voi koskea mitä tahansa painiketta: kanava jää auki
                        v = zha_painallus(d, True) or {}
                        lisaa(laite, v.get("kanava"), v.get("tapa"))
                    elif laite in opit:
                        v = O.painallus(O.tunnista(opit[laite], d)) or {}
                        lisaa(laite, v.get("kanava"), v.get("tapa"))
                    else:
                        lisaa(laite, d.get("endpoint_id"), None if _malli(d.get("command")) else tapa(d.get("command")))
                elif "zwave_js_value_notification" in tyypit:
                    p = zwave_painallus({"command_class": 91, **d}) or {}
                    lisaa(d.get("device_id"), p.get("kanava"), p.get("tapa"))
            elif laji == "mqtt":
                m = re.fullmatch(r"[^/]+/(.+?)(/action)?", str(x.get("topic") or ""))
                if m and m[1] in z2m:
                    p = O.painallus(O.tunnista_z2m(opit.get(z2m[m[1]]), x.get("payload"))) or z2m_painallus(x.get("payload")) or {}
                    lisaa(z2m[m[1]], p.get("kanava"), p.get("tapa"))

    kay((asetus or {}).get("triggers", (asetus or {}).get("trigger")) if isinstance(asetus, dict) else None)
    return ulos[:40]


def kohteet(asetus):
    """Automaation toimintojen kohteet {entiteetit, laitteet, alueet, ehdollinen}. Ehtolausekkeiden entiteetit eivät ole kohteita. Puhdas."""
    e, l, a, ehto = [], [], [], [False]
    ohita = {"if", "condition", "conditions", "wait_for_trigger", "while", "until", "wait_template", "trigger", "triggers", "variables"}

    def poimi(lista, arvo):
        for x in _lista(arvo):
            if isinstance(x, str) and not _malli(x):
                lista.extend(y for y in (s.strip() for s in x.split(",")) if y and y not in lista)
            elif _malli(x):
                ehto[0] = True

    def kay(x, syvyys=0):
        if syvyys > 12:
            return
        if isinstance(x, list):
            for y in x:
                kay(y, syvyys + 1)
        elif isinstance(x, dict):
            if x.get("enabled") is False:
                return
            if any(k in x for k in ("choose", "if", "condition", "conditions")):
                ehto[0] = True
            for k, v in x.items():
                if k in ohita:
                    continue
                if k == "entity_id":
                    poimi(e, v)
                elif k == "device_id":
                    poimi(l, v)
                elif k == "area_id":
                    poimi(a, v)
                elif isinstance(v, (dict, list)):
                    kay(v, syvyys + 1)

    if isinstance(asetus, dict):
        kay(asetus.get("actions", asetus.get("action")))
        if _lista(asetus.get("conditions", asetus.get("condition"))):
            ehto[0] = True
    return {"entiteetit": e[:60], "laitteet": l[:30], "alueet": a[:20], "ehdollinen": ehto[0]}


# ── Kytkimen oma yhteystaulukko ────────────────────────────────────────────

SIDOTUT = (6, 8)


def taulukko(rivit, koti=None):
    """Mgmt_Bind_rsp-rivit → [{kanava, kohde (ieee) | ryhma, koti}] ilman kahdennuksia. Vain päälle/pois ja himmennys. Puhdas."""
    ulos = []
    for r in rivit or []:
        try:
            kl, ep, d = int(r.ClusterId), int(r.SrcEndpoint), r.DstAddress
            if kl not in SIDOTUT:
                continue
            if int(d.addrmode) == 1:
                x = {"kanava": ep, "ryhma": int(d.nwk)}
            else:
                i = str(d.ieee).lower()
                x = {"kanava": ep, "koti": True} if koti and i == str(koti).lower() else {"kanava": ep, "kohde": i, "kohde_ep": int(d.endpoint)}
        except (AttributeError, TypeError, ValueError):
            continue
        if x not in ulos:
            ulos.append(x)
    return ulos
