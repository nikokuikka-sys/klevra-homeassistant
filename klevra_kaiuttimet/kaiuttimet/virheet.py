"""Selkokieliset virheet. BlueZin virhekoodi menee vain lokiin, ei koskaan käyttäjälle."""

VAPAUTA = ("Jos kaiutin on ollut käytössä puhelimen tai tabletin kanssa, avaa sen laitteen Bluetooth-asetukset ja valitse Unohda "
           "tai Katkaise.")
PARITUSTILA = "Laita kaiutin paritustilaan (yleensä Bluetooth-painike pohjassa, kunnes valo vilkkuu) ja yritä uudelleen."

# koodi: (HTTP, viesti, ohje)
VIRHEET = {
    "ei_lupaa": (403, "Pyyntö ei ole sallittu.", None),
    "vaara_pyynto": (400, "Pyyntö ei kelpaa.", None),
    "ei_loydy": (404, "Kaiutinta ei löydy.", "Päivitä näkymä."),
    "ei_sovitinta": (409, "Bluetooth-sovitinta ei löydy.", "Tarkista, että Bluetooth on käytössä Raspberry Pi:ssä tai että USB-sovitin on kiinni."),
    "sovitin_pois": (409, "Bluetooth on pois päältä.", "Käynnistä Home Assistant -laite uudelleen. Jos se ei auta, irrota ja kiinnitä USB-sovitin."),
    "bluetooth_ei_vastaa": (503, "Bluetooth-palvelu ei vastaa.", "Odota hetki. Jos tila jatkuu, käynnistä Home Assistant -laite uudelleen."),
    "kaynnissa": (409, "Haku, liittäminen, siirto tai äänen tarkistus on jo käynnissä.", "Odota, että se valmistuu."),
    "on_jo": (409, "Kaiutin on jo lisätty.", None),
    "vahvista": (409, "Vahvista, että kaiutin unohdetaan.", None),
    "ei_yhteytta": (409, "Kaiutin ei ole yhteydessä.", "Kytke kaiuttimeen virta ja valitse Yhdistä."),
    "ei_vastaa": (504, "Kaiutin ei vastaa. Se on ehkä sammuksissa tai yhteydessä toiseen laitteeseen.",
                  "Kytke kaiuttimeen virta ja tuo se lähemmäs. " + VAPAUTA),
    "varattu_toisella": (409, "Kaiutin on ehkä yhteydessä toiseen laitteeseen.", VAPAUTA + " " + PARITUSTILA),
    "yhteys_katkesi": (409, "Kaiutin hyväksyi liittämisen, mutta katkaisi yhteyden.",
                       "Pidä kaiutin päällä ja lähellä ja yritä uudelleen. " + VAPAUTA),
    "paritus_epaonnistui": (409, "Kaiutin ei hyväksynyt liittämistä.", PARITUSTILA + " " + VAPAUTA),
    "ei_aanilaite": (409, "Laite ei ole kaiutin tai kuulokkeet.", "Valitse listalta toinen laite."),
    "aani_ei_valmis": (409, "Kaiutin yhdistyi, mutta ääni ei ole vielä valmis.",
                       "Katkaise ja yhdistä uudelleen. Jos se ei auta, käynnistä Home Assistant -laite uudelleen."),
    "sovitin_taynna": (409, "Tällä Bluetooth-sovittimella on jo suositeltu määrä kaiuttimia.",
                       "Useampi kaiutin voi pätkiä. Voit lisätä sen silti ja kokeilla, tai hankkia USB-Bluetooth-sovittimen."),
    "aani_patkii": (409, "Ääni pätkii.", "Tuo kaiutin lähemmäs tai vähennä yhtä aikaa soivia kaiuttimia. Jos se ei auta, tarvitaan USB-Bluetooth-sovitin."),
    "musiikki_soi": (409, "Kaiuttimissa soi musiikki.", "Pysäytä musiikki ja tarkista ääni uudelleen."),
    "testi_keskeytyi": (409, "Testi keskeytyi.", "Tarkista ääni uudelleen."),
    "ei_loytynyt": (404, "Kaiutinta ei löytynyt uudella sovittimella. Se palaa entiselle, kun siihen saadaan yhteys.",
                    "Kytke kaiutin laturiin. Sammuta se ja käynnistä uudelleen. Katkaise sen Bluetooth-yhteys puhelimesta ja tabletista. "
                    "Yritä sitten uudelleen ja paina Bluetooth-painiketta vasta, kun Klevra pyytää."),
    "sama_sovitin": (409, "Kaiutin on jo tällä sovittimella.", None),
    "musiikki_ei_soi": (409, "Musiikkia ei voitu soittaa tästä kaiuttimesta.",
                        "Katkaise ja yhdistä kaiutin uudelleen. Jos se ei auta, käynnistä Home Assistant -laite uudelleen."),
    "mykistetty": (409, "Kaiutin on mykistetty.", "Poista mykistys ja kokeile uudelleen."),
    "aani_puuttuu": (409, "Kuulutuksen ääntä ei ole vielä tehty.", None),
    "sointi_ei_toimi": (409, "Sointia ei voi säätää tässä kodin laitteessa.", None),
    "sisainen": (500, "Jokin meni vikaan.", "Yritä uudelleen. Lisäosan loki kertoo lisää."),
}


class Virhe(Exception):
    """Virhe, jonka teksti kelpaa sellaisenaan näytettäväksi."""

    def __init__(self, koodi, viesti=None, http=None):
        self.koodi = koodi
        oletus_http, oletus, self.ohje = VIRHEET[koodi]
        self.viesti = viesti or oletus
        self.http = http or oletus_http
        super().__init__(f"{koodi}: {self.viesti}")

    def json(self):
        return {"koodi": self.koodi, "viesti": self.viesti, "ohje": self.ohje}
