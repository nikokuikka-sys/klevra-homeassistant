"""👤 VAATEHUONEEN LÄSNÄOLO (korjausehdotus klevra-home #417, Niko 16.12.2026: «läsnäolo tunnistus ei ole toiminut
vaatehuoneessa»; kuvat 630-1 ja 631-1).

Kuvan asetukset: sytytettävät Kattovalaisin ja Vaatekaapit, sammuu 3 min, vain pimeällä, yöllä 22–08 himmeämpänä 10 %,
läsnäolo 5 min. Sammutettavat: «Kattovalaisin, Vaatekaapit, Liiketunnistin LED-laukaisimen merkkivalo».

Löydös: läsnäolon sammutettaviin päätyi tunnistimen OMA asetus (LED-laukaisimen merkkivalo, HA:ssa config-kytkin). Sen
sammutus kirjoittaa paristokäyttöiselle (nukkuvalle) tunnistimelle, ja kirjoitus voi epäonnistua. Home Assistant lopettaa
automaation ajon ensimmäiseen virheeseen, joten järjestyksessä LEDin jälkeen olevat laitteet jäävät päälle. Liikkeen
oma odotus (`lv`) ei auta päivällä, koska «vain pimeällä» estää sen; silloin vain läsnäolo sammuttaa käsin sytytetyt.

Korjaus kahdessa osassa:
  1. Lisäosa: Klevran automaatioiden sammutusaskeleet saavat `continue_on_error: true` (yksi kaatuva laite ei jätä muita
     päälle).
  2. Sovellus (LiikeAsetus.swift `sammutettavat`): laitteiden asetukset, config/diagnostic-entiteetit ja tunnistimen omat
     osat eivät ole sammutettavia.
Kumpikin yksin riittää tähän tapaukseen, ja simulaatio ajetaan kummallakin.
"""
from test_liike_simulaatio import Koti, _kesto, automaatiot, liike_rungot

from test_silta import hallinta

ANTURI = "binary_sensor.vaatehuone_liiketunnistin_occupancy"
KATTO = "light.vaatehuone_kattovalaisin"
KAAPIT = "switch.vaatekaapit"
LED = "switch.vaatehuone_liiketunnistin_led_trigger_indicator"

KUVA = dict(valitut=[KATTO, KAAPIT], odotus_min=3, vain_pimealla=True, yotila=True, yo_tapa="himmea", yo_kirkkaus=10,
            yo_alku="22:00", yo_loppu="08:00", lasnaolo=True, lasnaolo_min=5)


class KaatuvaKoti(Koti):
    """Home Assistant, jossa `kaatuvat`-laitteiden palvelukutsu epäonnistuu (nukkuva Zigbee-laite ei kuittaa).

    HA:n semantiikka: virhe lopettaa automaation ajon, ellei askeleella ole `continue_on_error: true`."""

    def __init__(self, rivit, kaatuvat=(), **kw):
        super().__init__(rivit, **kw)
        self.kaatuvat = set(kaatuvat)
        self.virheet = []

    def aja(self, au):
        """Kuten `Koti.aja`, mutta kaatuvan laitteen palvelukutsu lopettaa ajon (ellei `continue_on_error`)."""
        ajo = au["ajo"]
        while ajo is not None and ajo["askeleet"] and ajo["herää"] <= self.t:
            a = ajo["askeleet"].pop(0)
            if "delay" in a:
                ajo["herää"] = self.t + _kesto(a["delay"])
            elif "if" in a:
                if all(self.ehto(c) for c in a["if"]):
                    ajo["askeleet"][0:0] = list(a["then"])
            elif "service" in a:
                e = a["target"]["entity_id"]
                kohteet = e if isinstance(e, list) else [e]
                for x in kohteet:
                    if x not in self.kaatuvat:
                        self.aseta(x, "on" if a["service"].endswith(".turn_on") else "off", au["rivi"]["id"])
                if any(x in self.kaatuvat for x in kohteet):
                    self.virheet.append((self.t, au["rivi"]["id"], tuple(kohteet)))
                    if not a.get("continue_on_error"):
                        au["ajo"] = None
                        return
            else:
                raise AssertionError("simulaatio ei tunne askelta %r" % a)
            ajo = au["ajo"]
        if ajo is not None and not ajo["askeleet"] and ajo["herää"] <= self.t:
            au["ajo"] = None


def koti(rungot, kaatuvat=(LED,)):
    k = KaatuvaKoti(automaatiot(rungot), kaatuvat=kaatuvat, nousu="09:20", lasku="15:13")
    k.tila[LED] = "on"          # merkkivalo on tunnistimen asetus: aina päällä, ei tilamuutosta
    return k


def kasin_paivalla(k):
    """Päivällä (aurinko ylhäällä) valot sytytetään kytkimestä, käydään vaatehuoneessa ja lähdetään klo 12.05."""
    k.kasin(KATTO, "on", "12:00")
    k.kasin(KAAPIT, "on", "12:00")
    for kello in ("12:00:30", "12:02", "12:04"):
        k.liike(ANTURI, kello)
    k.kulje("12:30")


def vanhat_rungot():
    """Ennen korjausta: LED huoneen valoissa (sammutettava ja laukaisin)."""
    return liike_rungot(ANTURI, huoneen_valot=[KATTO, KAAPIT, LED], **KUVA)


def ilman_jatkoa(rivit):
    """Vanha lisäosa: sammutusaskeleissa ei `continue_on_error`ia."""
    return [{**r, "action": [{k: v for k, v in a.items() if k != "continue_on_error"} for a in r["action"]]} for r in rivit]


def test_ennen_korjausta_vaatekaapit_jaa_paalle():
    k = KaatuvaKoti(ilman_jatkoa(automaatiot(vanhat_rungot())), kaatuvat=(LED,), nousu="09:20", lasku="15:13")
    k.tila[LED] = "on"
    kasin_paivalla(k)
    assert k.tila[KATTO] == "off"        # ennen LEDiä järjestyksessä
    assert k.tila[KAAPIT] == "on"        # LEDin jälkeen: ajo pysähtyi virheeseen
    assert any(LED in v[2] for v in k.virheet)


def test_lisaosan_korjaus_sammuttaa_loput_vaikka_led_kaatuu():
    k = koti(vanhat_rungot())
    kasin_paivalla(k)
    assert k.tila[KATTO] == "off" and k.tila[KAAPIT] == "off"
    (t, _), = k.sammutukset(KAAPIT)
    assert t % 86400 == 12 * 3600 + 5 * 60 + 5 * 60    # viimeinen liike päättyi 12.05 → 5 min → 12.10


def test_sovelluksen_korjaus_ei_koske_lediin():
    rungot = liike_rungot(ANTURI, huoneen_valot=[KATTO, KAAPIT], **KUVA)
    kohteet = [t["laite_id"] for r in rungot for t in r["toiminnot"] if isinstance(t, dict) and t.get("laite_id")]
    assert LED not in kohteet
    k = KaatuvaKoti(ilman_jatkoa(automaatiot(rungot)), kaatuvat=(LED,), nousu="09:20", lasku="15:13")
    k.tila[LED] = "on"
    kasin_paivalla(k)
    assert k.tila[KATTO] == "off" and k.tila[KAAPIT] == "off" and k.tila[LED] == "on" and k.virheet == []


def test_illalla_liike_sammuttaa_odotuksen_jalkeen_ja_lasnaolo_kasin_sytytetyt():
    """Kuvan 631 ilta: liike sytyttää (pimeä), sammuu 3 min viimeisen liikkeen jälkeen. Käsin sytytetty ilman liikettä:
    läsnäolo sammuttaa 5 min päästä (valo päällä 5 min ja tunnistin «ei liikettä»)."""
    k = koti(liike_rungot(ANTURI, huoneen_valot=[KATTO, KAAPIT], **KUVA))
    k.liike(ANTURI, "17:49")
    assert k.tila[KATTO] == "on" and k.tila[KAAPIT] == "on"
    k.kulje("17:53:30")
    assert k.tila[KATTO] == "off" and k.tila[KAAPIT] == "off"
    k.kasin(KAAPIT, "on", "18:30")
    k.kulje("18:36")
    assert k.tila[KAAPIT] == "off"


def test_sammutusaskeleella_on_continue_on_error_ja_sytytyksella_ei():
    h = hallinta.Hallinta(None)
    pois = h._askel({"entity_id": KAAPIT, "palvelu": "switch.turn_off", "data": {}})
    paalle = h._askel({"entity_id": KAAPIT, "palvelu": "switch.turn_on", "data": {}})
    assert pois.get("continue_on_error") is True
    assert "continue_on_error" not in paalle


def test_ikkunasuoja_sailyttaa_continue_on_errorin():
    """`suojaa_pida_paalla` kääri sammutuksen if-askeleeseen: lippu kulkee mukana."""
    aamu = liike_rungot("binary_sensor.toinen", aamu=True, aamu_laitteet=[KAAPIT], aamu_pimea=False)
    rivit = automaatiot(vanhat_rungot(), aamu)
    lp = next(r for r in rivit if r["id"].startswith("klevra_lp"))
    kaaritty = [a for a in lp["action"] if "if" in a]
    assert kaaritty and all(x.get("continue_on_error") is True for a in kaaritty for x in a["then"])
