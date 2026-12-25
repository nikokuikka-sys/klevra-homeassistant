"""☁️ Pilvivarmuuskopio (klevra-home, Niko 17.12.2026 klo 7.35 «Hyväksyn»): säilytys 7 yötä + 4 viikkoa, salausavain
puhelimeen salattuna, HA:n asetukset (ajastus, agentti, salaus), palautus ja siirto sekä osalataus R2:een simuloituna."""
import asyncio
import base64
import importlib.util
import sys
import types
from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from test_silta import _lataa, hallinta

P = _lataa("pilvivarmuus")
const = _lataa("const")
NYT = datetime(2026, 12, 17, 3, 40, tzinfo=timezone.utc)


def k(bid, paivaa_sitten, tunti=3):
    return {"backup_id": bid, "date": (NYT - timedelta(days=paivaa_sitten)).replace(hour=tunti, minute=31).isoformat()}


# ── Säilytys ──────────────────────────────────────────────────────────────

def test_karsi_pitaa_7_yota_ja_4_viikkoa():
    kopiot = [k(f"d{i}", i) for i in range(0, 60)]
    poistetaan = set(P.karsi(kopiot, 7, 4, NYT))
    pidetaan = {x["backup_id"] for x in kopiot} - poistetaan
    assert {f"d{i}" for i in range(0, 7)} <= pidetaan                         # 7 viimeisintä yötä
    vanhemmat = pidetaan - {f"d{i}" for i in range(0, 7)}
    assert len(vanhemmat) == 4                                                 # + 4 viikkokopiota
    assert all(7 <= int(b[1:]) <= 7 * 5 + 1 for b in vanhemmat)
    assert len(pidetaan) == 11


def test_karsi_saman_yon_kaksi_kopiota_uusin_jaa():
    kopiot = [k("aamu", 0, 3), k("kasin", 0, 1), k("eilen", 1)]
    assert P.karsi(kopiot, 7, 0, NYT) == ["kasin"]


def test_karsi_ei_poista_uusinta_eika_tuntematonta_aikaa():
    assert P.karsi([k("vanha", 400)], 7, 4, NYT) == []
    assert P.karsi([{"backup_id": "x", "date": "sotkua"}, k("a", 0)], 7, 4, NYT) == []
    assert P.karsi([], 7, 4, NYT) == []


def test_asetukset_tarkistetaan():
    assert P.asetukset({}) == {"kaytossa": True, "kello": "03:30", "yot": 3, "viikot": 2}   # Niko 17.12. ~8.45
    assert P.asetukset({"kaytossa": False, "kello": "23:05", "yot": 3, "viikot": 0})["kaytossa"] is False
    for huono, syy in [({"kello": "24:00"}, "kello_ei_kelpaa"), ({"kello": "3:30"}, "kello_ei_kelpaa"),
                       ({"yot": 0}, "sailytys_ei_kelpaa"), ({"viikot": 13}, "sailytys_ei_kelpaa"), ({"yot": "x"}, "sailytys_ei_kelpaa")]:
        with pytest.raises(P.EiKelpaa, match=syy):
            P.asetukset(huono)


def test_tila_myohassa_yli_48_h():
    t = P.tila([{"backup_id": "a", "date": (NYT - timedelta(hours=49)).isoformat(), "size": 412_000_000, "protected": True}], {"kaytossa": True}, NYT)
    assert t["myohassa"] and t["viimeisin"]["koko"] == 412_000_000 and t["viimeisin"]["salattu"]
    assert not P.tila([{"backup_id": "a", "date": (NYT - timedelta(hours=20)).isoformat()}], {"kaytossa": True}, NYT)["myohassa"]
    assert P.tila([], {"kaytossa": True}, NYT)["myohassa"] and not P.tila([], {"kaytossa": False}, NYT)["myohassa"]


# ── Osalataus ─────────────────────────────────────────────────────────────

def test_osia_ja_katto():
    assert P.osia(1) == 1 and P.osia(P.OSAN_KOKO) == 1 and P.osia(P.OSAN_KOKO + 1) == 2
    with pytest.raises(P.EiKelpaa, match="varmuuskopio_liian_suuri"):
        P.osia(P.ENIMMAISKOKO + 1)
    with pytest.raises(P.EiKelpaa):
        P.osia(0)


def test_paloittele_tasakokoiset_osat():
    async def virta():
        for n in (3, 10, 1, 7, 2):
            yield b"x" * n

    async def kaikki():
        return [o async for o in P.paloittele(virta(), 5)]

    osat = asyncio.run(kaikki())
    assert [len(o) for o in osat] == [5, 5, 5, 5, 3] and b"".join(osat) == b"x" * 23


# ── Avain puhelimeen (sama kaava kuin iOS:n CryptoKit) ─────────────────────

def _raaka(julkinen):
    return julkinen.public_bytes(Encoding.Raw, PublicFormat.Raw)


def puhelin_avaa(puhelin, viesti):
    """Puhelimen puoli Pythonilla: X25519 → HKDF-SHA256(suola = lähettäjä + vastaanottaja, info) → AES-GCM combined."""
    lahettaja = base64.b64decode(viesti["julkinen"])
    suola = lahettaja + _raaka(puhelin.public_key())
    avain = HKDF(algorithm=hashes.SHA256(), length=32, salt=suola, info=b"klevra-varmuusavain-v1").derive(
        puhelin.exchange(X25519PublicKey.from_public_bytes(lahettaja)))
    s = base64.b64decode(viesti["sinetti"])
    return AESGCM(avain).decrypt(s[:12], s[12:], None).decode()


def test_salaus_edestakaisin_ja_vaara_avain():
    puhelin = X25519PrivateKey.generate()
    v = P.salaa(base64.b64encode(_raaka(puhelin.public_key())).decode(), "ABCD-EFGH-JKLM-NPQR-STUV-WXYZ-2345")
    assert puhelin_avaa(puhelin, v) == "ABCD-EFGH-JKLM-NPQR-STUV-WXYZ-2345"
    assert "ABCD" not in str(v)                                                # ei selväkielisenä
    with pytest.raises(Exception):
        puhelin_avaa(X25519PrivateKey.generate(), v)
    with pytest.raises(P.EiKelpaa):
        P.salaa("lyhyt", "x")


def test_siirto_uudelle_laitteelle():
    ha_y, ha_julkinen = P.uusi_avainpari()
    v = P.salaa(ha_julkinen, "KEY1-KEY2")                                       # puhelin salaa HA:n julkisella
    assert P.avaa(ha_y, v["julkinen"], v["sinetti"]) == "KEY1-KEY2"
    toinen, _ = P.uusi_avainpari()
    with pytest.raises(P.EiKelpaa, match="avain_ei_kelpaa"):
        P.avaa(toinen, v["julkinen"], v["sinetti"])


# ── Hallinta HA:n backup-managerin kanssa (simuloitu) ─────────────────────

@dataclass
class CB:
    agent_ids: list = field(default_factory=list)
    include_database: bool = True
    password: str | None = None


class Konfig:
    def __init__(self, salasana=None, agentit=None):
        self.data = types.SimpleNamespace(create_backup=CB(agent_ids=agentit or ["backup.local"], password=salasana),
                                          schedule=types.SimpleNamespace(time=None, recurrence="never"), agents={},
                                          automatic_backups_configured=False)
        self.paivitykset = []

    def update(self, **kw):
        self.paivitykset.append(kw)
        if "create_backup" in kw:
            self.data.create_backup = replace(self.data.create_backup, **kw["create_backup"])
        if "schedule" in kw:
            self.data.schedule = types.SimpleNamespace(**kw["schedule"])
        if "agents" in kw:
            self.data.agents.update(kw["agents"])


class Manageri:
    def __init__(self, **kw):
        self.config = Konfig(**kw)
        self.backup_agents = {"backup.local": 1, "klevra.pilvi": 2}
        self.luodut, self.palautetut = [], []

    async def async_initiate_backup(self, **kw):
        self.luodut.append(kw)
        return types.SimpleNamespace(backup_job_id="tyo1")

    async def async_restore_backup(self, bid, **kw):
        self.palautetut.append((bid, kw))


@pytest.fixture()
def ha(monkeypatch):
    data_manager = object()
    rec = types.SimpleNamespace(NEVER="never", DAILY="daily")
    for nimi, mod in {
        "homeassistant": types.ModuleType("homeassistant"),
        "homeassistant.components": types.ModuleType("homeassistant.components"),
        "homeassistant.components.backup": types.ModuleType("homeassistant.components.backup"),
        "homeassistant.components.backup.const": types.SimpleNamespace(DATA_MANAGER=data_manager),
        "homeassistant.components.backup.config": types.SimpleNamespace(ScheduleRecurrence=rec),
    }.items():
        monkeypatch.setitem(sys.modules, nimi, mod)

    def tee(**kw):
        m = Manageri(**kw)
        tehtavat = []
        hass = types.SimpleNamespace(data={data_manager: m}, async_create_task=lambda c: tehtavat.append(asyncio.ensure_future(c)))
        h = hallinta.Hallinta(types.SimpleNamespace(config=types.SimpleNamespace(components=set())))
        h.hass = hass
        return h, m, tehtavat
    return tee


def test_toiminnot_luettelossa():
    assert const.HALLINTA_VERSIO >= 56
    for t in ("pilvivarmuus", "pilvivarmuus_aseta", "pilvivarmuus_nyt", "pilvivarmuus_avain", "pilvivarmuus_siirtoavain", "pilvivarmuus_palauta"):
        assert t in const.HALLINTA_TOIMINNOT and hasattr(hallinta.Hallinta, "_" + t)


def test_aseta_kayttoon_salattu_agentti_ei_ha_sailytysta_ajastus(ha):
    h, m, _ = ha()
    v = asyncio.run(h._pilvivarmuus_aseta({"kello": "03:30", "yot": 7, "viikot": 4}))
    c = m.config.data
    assert c.agents["klevra.pilvi"] == {"protected": True, "retention": {"copies": None, "days": None}}
    assert c.create_backup.agent_ids == ["backup.local", "klevra.pilvi"]          # paikallinen säilyy
    assert c.schedule.recurrence == "daily" and c.schedule.time == time(3, 30)
    assert c.create_backup.password and len(c.create_backup.password) == 34 and v["kaytossa"]


def test_olemassa_olevaa_avainta_ei_vaihdeta(ha):
    h, m, _ = ha(salasana="OMA-AVAIN")
    asyncio.run(h._pilvivarmuus_aseta({}))
    asyncio.run(h._pilvivarmuus_nyt({}))
    assert m.config.data.create_backup.password == "OMA-AVAIN" and m.luodut[0]["password"] == "OMA-AVAIN"
    assert m.luodut[0]["agent_ids"] == ["klevra.pilvi"]


def test_pois_kaytosta_ei_koske_muihin_agentteihin(ha):
    h, m, _ = ha(agentit=["backup.local", "klevra.pilvi"])
    asyncio.run(h._pilvivarmuus_aseta({"kaytossa": False}))
    assert m.config.data.create_backup.agent_ids == ["backup.local"] and m.config.data.schedule.recurrence == "never"
    h2, m2, _ = ha(agentit=["klevra.pilvi"])
    asyncio.run(h2._pilvivarmuus_aseta({"kaytossa": False}))
    assert m2.config.data.create_backup.agent_ids == [] and m2.config.data.schedule.recurrence == "never"


def test_avain_vain_salattuna(ha):
    h, m, _ = ha(salasana="SALAINEN-AVAIN")
    puhelin = X25519PrivateKey.generate()
    v = asyncio.run(h._pilvivarmuus_avain({"julkinen": base64.b64encode(_raaka(puhelin.public_key())).decode()}))
    assert "SALAINEN" not in str(v) and puhelin_avaa(puhelin, v["avain"]) == "SALAINEN-AVAIN"
    with pytest.raises(hallinta.Hylatty, match="avain_ei_kelpaa"):
        asyncio.run(h._pilvivarmuus_avain({}))


def test_avaimen_vaihto_uusi_avain_vain_salattuna(ha):
    """🔑 HALLINTA 61: uusi avain HA:lle ja puhelimelle salattuna; vanha ei palaa eikä uusi näy selväkielisenä."""
    h, m, _ = ha(salasana="VANHA-AVAIN")
    puhelin = X25519PrivateKey.generate()
    v = asyncio.run(h._pilvivarmuus_avain_vaihda({"julkinen": base64.b64encode(_raaka(puhelin.public_key())).decode()}))
    uusi = m.config.data.create_backup.password
    assert v["vaihdettu"] is True and uusi != "VANHA-AVAIN" and len(uusi) == 34
    assert puhelin_avaa(puhelin, v["avain"]) == uusi and uusi not in str(v) and "VANHA" not in str(v)
    asyncio.run(h._pilvivarmuus_nyt({}))
    assert m.luodut[-1]["password"] == uusi                      # uudet kopiot uudella avaimella


def test_avaimen_vaihto_huono_julkinen_ei_vaihda(ha):
    """🔴 Huono pyyntö ei saa vaihtaa avainta, jota kukaan ei saisi."""
    h, m, _ = ha(salasana="VANHA-AVAIN")
    with pytest.raises(hallinta.Hylatty, match="avain_ei_kelpaa"):
        asyncio.run(h._pilvivarmuus_avain_vaihda({"julkinen": "lyhyt"}))
    assert m.config.data.create_backup.password == "VANHA-AVAIN"


def test_avaimen_vaihto_luettelossa_ja_versio():
    assert const.HALLINTA_VERSIO >= 61 and "pilvivarmuus_avain_vaihda" in const.HALLINTA_TOIMINNOT
    assert hasattr(hallinta.Hallinta, "_pilvivarmuus_avain_vaihda")


def test_palautus_samalle_ja_uudelle_laitteelle(ha):
    h, m, _ = ha(salasana="VANHA")

    async def aja(t):
        v = await h._pilvivarmuus_palauta(t)
        await asyncio.sleep(0)
        return v

    assert asyncio.run(aja({"backup_id": "abc123"}))["aloitettu"]
    assert m.palautetut[-1] == ("abc123", {"agent_id": "klevra.pilvi", "password": "VANHA", "restore_addons": None,
                                           "restore_database": True, "restore_folders": None, "restore_homeassistant": True})
    # Uusi laite: puhelin salaa avaimen HA:n kertakäyttöisellä julkisella avaimella.
    h2, m2, _ = ha()
    julkinen = asyncio.run(h2._pilvivarmuus_siirtoavain({}))["julkinen"]
    viesti = P.salaa(julkinen, "PUHELIMEN-AVAIN")

    async def aja2(t):
        v = await h2._pilvivarmuus_palauta(t)
        await asyncio.sleep(0)
        return v

    asyncio.run(aja2({"backup_id": "abc123", "avain": {"julkinen": viesti["julkinen"], "sinetti": viesti["sinetti"]}}))
    assert m2.palautetut[-1][1]["password"] == "PUHELIMEN-AVAIN"
    with pytest.raises(hallinta.Hylatty, match="siirtoavain_vanhentunut"):                # kertakäyttöinen
        asyncio.run(aja2({"backup_id": "abc123", "avain": viesti}))


def test_palautus_hylkaa_ilman_avainta_ja_huonon_tunnuksen(ha):
    h, m, _ = ha()
    with pytest.raises(hallinta.Hylatty, match="avain_puuttuu"):
        asyncio.run(h._pilvivarmuus_palauta({"backup_id": "abc"}))
    with pytest.raises(hallinta.Hylatty, match="varmuuskopiota_ei_loydy"):
        asyncio.run(h._pilvivarmuus_palauta({"backup_id": "../x"}))
    assert m.palautetut == []


# ── Agentti: osalataus suoraan R2:een, palvelimelle vain kuvaus ────────────

class AgentBackup:
    def __init__(self, backup_id, size, date="2026-12-17T03:31:00+00:00"):
        self.backup_id, self.size, self.date = backup_id, size, date

    def as_dict(self):
        return {"backup_id": self.backup_id, "size": self.size, "date": self.date, "protected": True}

    @classmethod
    def from_dict(cls, d):
        return cls(d["backup_id"], d["size"], d["date"])


class AgenttiVirhe(Exception):
    pass


class EiLoydy(Exception):
    pass


@pytest.fixture()
def agentti(monkeypatch):
    class Agent:
        def __init__(self):
            pass

    bk = types.SimpleNamespace(AgentBackup=AgentBackup, BackupAgent=Agent, BackupAgentError=AgenttiVirhe, BackupNotFound=EiLoydy)
    core = types.SimpleNamespace(HomeAssistant=object, callback=lambda f: f)
    puts = []

    class Vastaus:
        def __init__(self, status):
            self.status = status

    class Istunto:
        epaonnistuu = set()

        async def put(self, url, data=None, timeout=None):
            url = str(url)   # oikea yarl antaa URL-olion; valepalvelin vertaa merkkijonoon
            if url in self.epaonnistuu:
                self.epaonnistuu.discard(url)
                return Vastaus(500)
            puts.append((url, len(data)))
            return Vastaus(200)

    istunto = Istunto()
    for nimi, mod in {"homeassistant": types.ModuleType("homeassistant"), "homeassistant.components": types.ModuleType("x"),
                      "homeassistant.components.backup": bk, "homeassistant.core": core,
                      "homeassistant.helpers": types.ModuleType("y"),
                      "homeassistant.helpers.aiohttp_client": types.SimpleNamespace(async_get_clientsession=lambda h: istunto)}.items():
        monkeypatch.setitem(sys.modules, nimi, mod)
    b = _lataa("backup")
    alkuperainen = asyncio.sleep

    async def ei_odota(*_):
        await alkuperainen(0)

    monkeypatch.setattr(asyncio, "sleep", ei_odota)
    return b, puts, istunto


class Palvelin:
    def __init__(self, kopiot=None, kaatuu=None):
        self.kutsut, self.kopiot, self.kaatuu = [], kopiot or [], kaatuu

    async def kutsu(self, toiminto, **r):
        self.kutsut.append((toiminto, r))
        if toiminto == self.kaatuu:
            raise AgenttiVirhe("kaatui")
        if toiminto == "aloita":
            return {"lataus": "L1", "osan_koko": 5}
        if toiminto == "osat":
            return {"osat": [{"numero": n, "put": f"https://r2/osa{n}"} for n in r["numerot"]]}
        if toiminto == "lista":
            return {"varmuuskopiot": self.kopiot, "asetus": {"yot": 7, "viikot": 0}}
        return {"ok": True}


def test_agentti_lataa_osat_suoraan_ja_palvelimelle_vain_kuvaus(agentti, monkeypatch):
    b, puts, istunto = agentti
    monkeypatch.setattr(b.P, "OSIA_KERRALLA", 2)
    a = b.KlevraPilvi(object())
    a.palvelin = Palvelin()

    async def virta():
        yield b"y" * 12

    async def avaa():
        return virta()

    istunto.epaonnistuu = {"https://r2/osa2"}                                     # yksi uusinta
    asyncio.run(a.async_upload_backup(open_stream=avaa, backup=AgentBackup("bk1", 12)))
    assert [p for p in puts] == [("https://r2/osa1", 5), ("https://r2/osa2", 5), ("https://r2/osa3", 2)]
    lajit = [t for t, _ in a.palvelin.kutsut]
    assert lajit[:4] == ["aloita", "osat", "osat", "valmis"] and "peru" not in lajit
    assert all("data" not in r and len(str(r)) < 2000 for _, r in a.palvelin.kutsut)   # ei tiedostoa palvelimelle
    valmis = dict(a.palvelin.kutsut)["valmis"]
    assert valmis["osia"] == 3 and valmis["kuvaus"]["backup_id"] == "bk1"


def test_agentti_peruu_keskeneraisen(agentti):
    b, puts, istunto = agentti
    a = b.KlevraPilvi(object())
    a.palvelin = Palvelin(kaatuu="valmis")

    async def virta():
        yield b"z" * 7

    async def avaa():
        return virta()

    with pytest.raises(AgenttiVirhe):
        asyncio.run(a.async_upload_backup(open_stream=avaa, backup=AgentBackup("bk2", 7)))
    assert [t for t, _ in a.palvelin.kutsut][-1] == "peru"


def test_agentti_karsii_vanhat_latauksen_jalkeen(agentti):
    b, puts, istunto = agentti
    a = b.KlevraPilvi(object())
    nyt = datetime.now(timezone.utc)
    a.palvelin = Palvelin(kopiot=[{"backup_id": f"v{i}", "size": 1, "date": (nyt - timedelta(days=i)).isoformat()} for i in range(10)])

    async def virta():
        yield b"q"

    async def avaa():
        return virta()

    asyncio.run(a.async_upload_backup(open_stream=avaa, backup=AgentBackup("uusi", 1)))
    poistetut = sorted(r["backup_id"] for t, r in a.palvelin.kutsut if t == "poista")
    assert poistetut == ["v7", "v8", "v9"]                                         # 7 yötä, 0 viikkoa (palvelimen asetus)


def test_agentti_hylkaa_huonon_tunnuksen(agentti):
    b, puts, istunto = agentti
    a = b.KlevraPilvi(object())
    a.palvelin = Palvelin()
    with pytest.raises(EiLoydy):
        asyncio.run(a.async_delete_backup("../x"))
    assert a.palvelin.kutsut == []


def test_agentti_pysyvasti_epaonnistuva_osa_kaataa_ja_peruu(agentti, monkeypatch):
    b, puts, istunto = agentti
    a = b.KlevraPilvi(object())
    a.palvelin = Palvelin()

    class AinaVika(type(istunto)):
        async def put(self, url, data=None, timeout=None):
            url = str(url)   # oikea yarl antaa URL-olion; valepalvelin vertaa merkkijonoon
            return type("V", (), {"status": 503})()

    monkeypatch.setattr(b, "async_get_clientsession", lambda h: AinaVika())

    async def virta():
        yield b"w" * 6

    async def avaa():
        return virta()

    with pytest.raises(AgenttiVirhe, match="Osa 1"):
        asyncio.run(a.async_upload_backup(open_stream=avaa, backup=AgentBackup("bk3", 6)))
    lajit = [t for t, _ in a.palvelin.kutsut]
    assert "valmis" not in lajit and lajit[-1] == "peru"
    assert a.palvelin.kutsut[-1][1]["syy"] == "osa_ei_mennyt_perille"   # syy koodina palvelimelle (Niko 20.12.2026)


def test_peru_kertoo_syyn_koodina_ei_viestia(agentti):
    b, puts, istunto = agentti
    a = b.KlevraPilvi(object())
    a.palvelin = Palvelin(kaatuu="valmis")

    async def virta():
        yield b"z" * 7

    async def avaa():
        return virta()

    with pytest.raises(AgenttiVirhe):
        asyncio.run(a.async_upload_backup(open_stream=avaa, backup=AgentBackup("bk9", 7)))
    syy = a.palvelin.kutsut[-1][1]["syy"]
    assert a.palvelin.kutsut[-1][0] == "peru" and P.syy_kelpaa(syy)


def test_syykoodi_luokittelee_ja_pysyy_koodimuodossa():
    assert P.syykoodi(asyncio.CancelledError()) == "keskeytetty"
    assert P.syykoodi(asyncio.TimeoutError()) == "aikakatkaisu"
    assert P.syykoodi(Exception("Klevra-pilvi: varmuuskopio_liian_suuri")) == "varmuuskopio_liian_suuri"
    assert P.syykoodi(Exception("Klevra-pilvi: HTTP 502 / Huono!")) == "http_502_huono"
    assert P.syykoodi(Exception("Osa 3 ei mennyt perille")) == "osa_ei_mennyt_perille"
    assert P.syykoodi(Exception("Klevran palvelin ei vastannut: salainen.osoite")) == "palvelin_ei_vastannut"
    assert P.syykoodi(Exception("Klevra ei ole liitetty")) == "ei_liitetty"
    assert P.syykoodi(ConnectionResetError("x")) == "yhteys_katkesi"
    assert P.syykoodi(ValueError("jotain muuta https://x.example?avain=SALAINEN")) == "tuntematon_virhe"
    assert all(P.syy_kelpaa(P.syykoodi(e)) for e in (Exception(""), Exception("Klevra-pilvi: "), Exception("Klevra-pilvi: " + "ä" * 99)))


# ── 🔁 Palvelinkutsun uusinnat, tuore osoite 403:lla ja syy talteen (Niko 22.12.2026 klo 9.14: automatic_backup_failed_upload_agents) ──

class Vast:
    def __init__(self, status, data=None):
        self.status, self._data = status, data if data is not None else {}

    async def json(self, content_type=None):
        return self._data


class PostIstunto:
    """Skriptattu palvelin: jono vastauksia (Vast tai poikkeus); kun jono loppuu, toistetaan viimeistä."""
    def __init__(self, jono):
        self.jono, self.postit = list(jono), []

    async def post(self, url, json=None, headers=None, timeout=None):
        self.postit.append(json["toiminto"])
        self.aikarajat = getattr(self, "aikarajat", []) + [(json["toiminto"], timeout)]
        v = self.jono.pop(0) if len(self.jono) > 1 else self.jono[0]
        if isinstance(v, BaseException):
            raise v
        return v


def _palvelin(agentti, monkeypatch, jono):
    b, _, _ = agentti
    ist = PostIstunto(jono)
    monkeypatch.setattr(b, "async_get_clientsession", lambda h: ist)
    hass = types.SimpleNamespace(data={const.DOMAIN: {"e": types.SimpleNamespace(palvelin="https://klevra.example", tunnus="SALAINEN-TUNNUS")}})
    odotukset = []

    async def kirjaa_odotus(s):
        odotukset.append(s)

    monkeypatch.setattr(asyncio, "sleep", kirjaa_odotus)
    return b.Palvelin(hass), ist, odotukset


def test_kutsu_toistaa_aikakatkaisun_ja_503_kasvavalla_odotuksella(agentti, monkeypatch):
    p, ist, odotukset = _palvelin(agentti, monkeypatch, [asyncio.TimeoutError(), Vast(503), Vast(502), Vast(504), Vast(200, {"ok": True, "x": 1})])
    assert asyncio.run(p.kutsu("aloita"))["x"] == 1
    assert ist.postit == ["aloita"] * 5
    assert odotukset == sorted(odotukset) and len(set(odotukset)) == len(odotukset)         # kasvava
    b = agentti[0]
    assert 120 <= sum(b.KUTSUN_ODOTUKSET) <= 600                                          # muutama minuutti: lyhyt palvelinkatko menee ohi


def test_kutsu_toistaa_yhteysvirheen(agentti, monkeypatch):
    p, ist, _ = _palvelin(agentti, monkeypatch, [ConnectionResetError("x"), Vast(200, {"ok": True})])
    asyncio.run(p.kutsu("valmis"))
    assert ist.postit == ["valmis", "valmis"]


@pytest.mark.parametrize("status,data", [(400, {"syy": "osat_ei_kelpaa"}), (401, {}), (403, {"syy": "x"}), (409, {"syy": "lataus_ei_kelpaa"}), (413, {"syy": "varmuuskopio_liian_suuri"})])
def test_kutsu_ei_toista_4xx(agentti, monkeypatch, status, data):
    p, ist, odotukset = _palvelin(agentti, monkeypatch, [Vast(status, data), Vast(200, {"ok": True})])
    with pytest.raises(AgenttiVirhe):
        asyncio.run(p.kutsu("aloita"))
    assert ist.postit == ["aloita"] and odotukset == []


def test_kutsu_404_ei_loydy_ei_toista(agentti, monkeypatch):
    p, ist, _ = _palvelin(agentti, monkeypatch, [Vast(404, {"syy": "ei_loydy"})])
    with pytest.raises(EiLoydy):
        asyncio.run(p.kutsu("nouto"))
    assert ist.postit == ["nouto"]


def test_kutsu_luovuttaa_kun_uusinnat_loppuvat_ja_syy_pysyy_koodina(agentti, monkeypatch):
    p, ist, odotukset = _palvelin(agentti, monkeypatch, [Vast(503)])
    with pytest.raises(AgenttiVirhe, match="Klevra-pilvi: 503") as e:
        asyncio.run(p.kutsu("valmis"))
    assert len(ist.postit) == 1 + len(agentti[0].KUTSUN_ODOTUKSET) and odotukset == list(agentti[0].KUTSUN_ODOTUKSET)
    assert P.syykoodi(e.value) == "503"
    p2, ist2, _ = _palvelin(agentti, monkeypatch, [asyncio.TimeoutError()])
    with pytest.raises(AgenttiVirhe) as e2:
        asyncio.run(p2.kutsu("valmis"))
    assert P.syykoodi(e2.value) == "palvelin_ei_vastannut"


def test_kutsu_ilman_uusintaa_yrittaa_kerran(agentti, monkeypatch):
    p, ist, _ = _palvelin(agentti, monkeypatch, [Vast(503)])
    with pytest.raises(AgenttiVirhe):
        asyncio.run(p.kutsu("peru", uusinta=False))
    assert ist.postit == ["peru"]


def test_kutsun_virheviesti_ja_loki_ei_sisalla_osoitetta_tunnusta_eika_nimea(agentti, monkeypatch, caplog):
    p, _, _ = _palvelin(agentti, monkeypatch, [OSError("https://klevra.example/api/silta/varmuus SALAINEN-TUNNUS kopio-nimi")])
    with caplog.at_level("DEBUG"), pytest.raises(AgenttiVirhe) as e:
        asyncio.run(p.kutsu("aloita"))
    kaikki = str(e.value) + caplog.text
    assert "klevra.example" not in kaikki and "SALAINEN" not in kaikki and "kopio-nimi" not in kaikki


class _YritysPalvelin(Palvelin):
    """Palvelin, jonka valmis-kutsu epäonnistuu; lista kertoo onko kopio jo valmis."""
    def __init__(self, valmis_virhe, valmiina):
        super().__init__(kopiot=[{"backup_id": "bk1", "size": 1, "date": datetime.now(timezone.utc).isoformat()}] if valmiina else [])
        self.valmis_virhe = valmis_virhe

    async def kutsu(self, toiminto, **r):
        if toiminto == "valmis":
            self.kutsut.append((toiminto, r))
            raise AgenttiVirhe(self.valmis_virhe)
        return await super().kutsu(toiminto, **r)


async def _avaa1():
    async def virta():
        yield b"y"
    return virta()


def test_valmis_toisto_jo_valmis_on_onnistunut(agentti):
    b, _, _ = agentti
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = _YritysPalvelin("Klevra-pilvi: lataus_ei_kelpaa", valmiina=True)
    asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))        # ei poikkeusta
    assert "peru" not in [t for t, _ in a.palvelin.kutsut]
    assert a.hass.data[b.VIIMEISIN]["tulos"] == "onnistui"


def test_valmis_hylatty_ilman_valmista_kopiota_kaataa_ja_peruu(agentti):
    b, _, _ = agentti
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = _YritysPalvelin("Klevra-pilvi: lataus_ei_kelpaa", valmiina=False)
    with pytest.raises(AgenttiVirhe):
        asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))
    assert a.palvelin.kutsut[-1][0] == "peru"


def test_osa_403_hakee_tuoreen_osoitteen_eika_toista_vanhaa(agentti, monkeypatch):
    b, puts, istunto = agentti
    yritetyt = []

    class Ist403:
        async def put(self, url, data=None, timeout=None):
            url = str(url)   # oikea yarl antaa URL-olion; valepalvelin vertaa merkkijonoon
            yritetyt.append(url)
            if url == "https://r2/osa1":
                return type("V", (), {"status": 403})()
            puts.append(url)
            return type("V", (), {"status": 200})()

    monkeypatch.setattr(b, "async_get_clientsession", lambda h: Ist403())
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))

    class P2(Palvelin):
        async def kutsu(self, toiminto, **r):
            if toiminto == "osat" and len([1 for t, _ in self.kutsut if t == "osat"]) >= 1:
                self.kutsut.append((toiminto, r))
                return {"osat": [{"numero": n, "put": f"https://r2/uusi{n}"} for n in r["numerot"]]}
            return await super().kutsu(toiminto, **r)

    a.palvelin = P2()
    asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))
    assert yritetyt == ["https://r2/osa1", "https://r2/uusi1"] and puts == ["https://r2/uusi1"]
    haut = [r["numerot"] for t, r in a.palvelin.kutsut if t == "osat"]
    assert haut[-1] == [1]


def test_osan_virheloki_ei_sisalla_osoitetta(agentti, monkeypatch, caplog):
    b, puts, istunto = agentti

    class IstVika:
        async def put(self, url, data=None, timeout=None):
            url = str(url)   # oikea yarl antaa URL-olion; valepalvelin vertaa merkkijonoon
            raise OSError(f"yhteys {url} katkesi")

    monkeypatch.setattr(b, "async_get_clientsession", lambda h: IstVika())
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = Palvelin()
    with caplog.at_level("DEBUG"), pytest.raises(AgenttiVirhe):
        asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))
    assert "https://r2" not in caplog.text


def test_viimeisin_yritys_kirjataan_syyn_kera(agentti, monkeypatch):
    b, puts, istunto = agentti

    class AinaVika:
        async def put(self, url, data=None, timeout=None):
            url = str(url)   # oikea yarl antaa URL-olion; valepalvelin vertaa merkkijonoon
            return type("V", (), {"status": 500})()

    monkeypatch.setattr(b, "async_get_clientsession", lambda h: AinaVika())
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = Palvelin()
    with pytest.raises(AgenttiVirhe):
        asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))
    y = a.hass.data[b.VIIMEISIN]
    assert y["tulos"] == "epaonnistui" and y["syy"] == "osa_ei_mennyt_perille" and P.syy_kelpaa(y["syy"]) and y["aika"]
    assert set(y) == {"tulos", "syy", "aika"}                                               # ei nimeä, osoitetta eikä tunnistetta


def test_palvelimen_aloita_epaonnistuu_syy_talteen_vaikka_peruminen_ei_onnistu(agentti):
    b, _, _ = agentti
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = Palvelin(kaatuu="aloita")
    with pytest.raises(AgenttiVirhe):
        asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))
    assert a.hass.data[b.VIIMEISIN]["tulos"] == "epaonnistui"


def test_hallinta_kertoo_viimeisimman_yrityksen(ha):
    h, m, _ = ha()
    assert asyncio.run(h._pilvivarmuus({}))["viimeisin_yritys"] is None
    h.hass.data["klevra_varmuus_viimeisin"] = {"tulos": "epaonnistui", "syy": "palvelin_ei_vastannut", "aika": "2026-12-22T01:31:00+00:00"}
    assert asyncio.run(h._pilvivarmuus({}))["viimeisin_yritys"] == {"tulos": "epaonnistui", "syy": "palvelin_ei_vastannut", "aika": "2026-12-22T01:31:00+00:00"}


def test_peru_ei_odottele_uusintoja_peruutuksessa_mutta_muuten_kylla(agentti):
    b, _, _ = agentti

    async def keskeytyy():
        raise asyncio.CancelledError()

    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = Palvelin()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(a.async_upload_backup(open_stream=keskeytyy, backup=AgentBackup("bk1", 1)))
    assert a.palvelin.kutsut[-1][0] == "peru" and a.palvelin.kutsut[-1][1]["uusinta"] is False
    assert a.hass.data[b.VIIMEISIN]["syy"] == "keskeytetty"
    a2 = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a2.palvelin = Palvelin(kaatuu="valmis")
    with pytest.raises(AgenttiVirhe):
        asyncio.run(a2.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk2", 1)))
    assert a2.palvelin.kutsut[-1][0] == "peru" and a2.palvelin.kutsut[-1][1]["uusinta"] is True


# ── 🔎 Toistuva vika (Niko 22.12.2026: pilvessä 0 Mt, yksikään kopio ei ole onnistunut) ──

class _ClientError(Exception):
    """aiohttp.ClientError-jäljitelmä: ei OSError."""


_ClientError.__name__ = "ClientError"


class _ServerDisconnectedError(_ClientError):
    pass


def test_aiohttp_yhteysvirhe_uusitaan_kutsussa_ja_osassa_eika_jaa_tuntemattomaksi(agentti, monkeypatch):
    b, puts, istunto = agentti
    monkeypatch.setattr(b, "_YhteysVirhe", _ClientError)
    p, ist, _ = _palvelin(agentti, monkeypatch, [_ServerDisconnectedError("x"), Vast(200, {"ok": True})])
    asyncio.run(p.kutsu("osat"))
    assert ist.postit == ["osat", "osat"]

    class Katkeaa:
        n = 0

        async def put(self, url, data=None, timeout=None):
            url = str(url)   # oikea yarl antaa URL-olion; valepalvelin vertaa merkkijonoon
            Katkeaa.n += 1
            if Katkeaa.n < 3:
                raise _ServerDisconnectedError("x")
            return type("V", (), {"status": 200})()

    monkeypatch.setattr(b, "async_get_clientsession", lambda h: Katkeaa())
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = Palvelin()
    asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))
    assert Katkeaa.n == 3
    assert P.syykoodi(_ServerDisconnectedError("x")) == "yhteys_katkesi" and P.syykoodi(_ClientError()) == "yhteys_katkesi"
    assert P.syykoodi(OSError()) == "yhteys_katkesi"


def test_valmis_saa_pidemman_aikarajan_kuin_muut_kutsut(agentti, monkeypatch):
    p, ist, _ = _palvelin(agentti, monkeypatch, [Vast(200, {"ok": True})])
    asyncio.run(p.kutsu("valmis"))
    asyncio.run(p.kutsu("osat"))
    rajat = dict(ist.aikarajat)
    assert rajat["valmis"] >= 120 and rajat["valmis"] > rajat["osat"]            # Aulan oma R2-kutsu katkeaa 60 s:ssa


class _Url:
    def __init__(self, osoite, encoded=False):
        self.osoite, self.encoded = osoite, encoded


def test_allekirjoitettu_osoite_kulkee_muuttumattomana_put_ja_get(agentti, monkeypatch):
    b, puts, istunto = agentti
    monkeypatch.setattr(b, "_URL", _Url)
    allekirjoitettu = "https://r2/obj?X-Amz-Credential=AK%2F20261222%2Fauto%2Fs3%2Faws4_request&uploadId=a%2Fb%2Bc&X-Amz-Signature=ff"
    nahdyt = []

    class Ist:
        async def put(self, url, data=None, timeout=None):
            nahdyt.append(("put", url))
            return type("V", (), {"status": 200})()

        async def get(self, url, timeout=None):
            nahdyt.append(("get", url))

            class C:
                async def iter_chunked(self, n):
                    yield b"x"

            return type("V", (), {"status": 200, "content": C()})()

    monkeypatch.setattr(b, "async_get_clientsession", lambda h: Ist())
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))

    class P3(Palvelin):
        async def kutsu(self, toiminto, **r):
            if toiminto == "osat":
                self.kutsut.append((toiminto, r))
                return {"osat": [{"numero": n, "put": allekirjoitettu} for n in r["numerot"]]}
            if toiminto == "nouto":
                return {"get": allekirjoitettu}
            return await super().kutsu(toiminto, **r)

    a.palvelin = P3()
    asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))

    async def lue():
        return [x async for x in await a.async_download_backup("bk1")]

    asyncio.run(lue())
    assert [t for t, _ in nahdyt] == ["put", "get"]
    assert all(isinstance(u, _Url) and u.encoded is True and u.osoite == allekirjoitettu for _, u in nahdyt)


def test_koko_1_300_ja_1900_mt_ketju_kulkee_osina_ja_raja_2_gt_kirjautuu_syyksi(agentti, monkeypatch):
    b, puts, istunto = agentti
    MT = 1024 * 1024
    for koko in (1 * MT, 300 * MT, 1900 * MT):
        puts.clear()
        a = b.KlevraPilvi(types.SimpleNamespace(data={}))
        a.palvelin = Palvelin()
        osa = 8 * MT

        class Isompi(Palvelin):
            async def kutsu(self, toiminto, **r):
                if toiminto == "aloita":
                    self.kutsut.append((toiminto, r))
                    return {"lataus": "L1", "osan_koko": osa}
                return await super().kutsu(toiminto, **r)

        a.palvelin = Isompi()

        async def virta(k=koko):
            async def g():
                jaljella = k
                while jaljella:
                    n = min(jaljella, 3 * MT)
                    jaljella -= n
                    yield b"\0" * n
            return g()

        asyncio.run(a.async_upload_backup(open_stream=virta, backup=AgentBackup("bk1", koko)))
        odotetut = -(-koko // osa)
        assert len(puts) == odotetut and [u for u, _ in puts] == [f"https://r2/osa{n}" for n in range(1, odotetut + 1)]
        assert sum(n for _, n in puts) == koko
        assert dict(a.palvelin.kutsut)["valmis"]["osia"] == odotetut
        assert a.hass.data[b.VIIMEISIN]["tulos"] == "onnistui"
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = Palvelin()
    with pytest.raises(P.EiKelpaa):
        asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("iso", 2 * 1024 ** 3 + 1)))
    assert a.hass.data[b.VIIMEISIN]["syy"] == "varmuuskopio_liian_suuri" and a.palvelin.kutsut == []


# ── 🔎 Pysyvä syy luetaan 5xx-vastauksesta, lukukutsut eivät odottele, osan uusinnat 2 min (Home 1:n katselmointi 22.12.2026) ──

PYSYVAT = ["pilvivarmuus_ei_kaytossa", "aula_hylkasi", "aula_avain_ei_kelpaa", "aula_pyynto_ei_kelpaa"]


@pytest.mark.parametrize("syy", PYSYVAT)
def test_pysyva_syy_5xx_vastauksesta_ulos_heti_ja_syy_sailyy(agentti, monkeypatch, syy):
    status = 503 if syy == "pilvivarmuus_ei_kaytossa" else 502
    p, ist, odotukset = _palvelin(agentti, monkeypatch, [Vast(status, {"ok": False, "syy": syy})])
    with pytest.raises(AgenttiVirhe, match=f"Klevra-pilvi: {syy}") as e:
        asyncio.run(p.kutsu("aloita"))
    assert ist.postit == ["aloita"] and odotukset == []                       # ei uusintoja
    assert P.syykoodi(e.value) == syy and P.syy_kelpaa(P.syykoodi(e.value))


@pytest.mark.parametrize("syy", ["aula_ei_vastaa", "virhe", "ei_kantaa", None])
def test_ohimeneva_syy_uusitaan_ja_syy_sailyy_loppuvirheessa(agentti, monkeypatch, syy):
    runko = {"ok": False, "syy": syy} if syy else {}
    p, ist, _ = _palvelin(agentti, monkeypatch, [Vast(503, runko)])
    with pytest.raises(AgenttiVirhe, match=f"Klevra-pilvi: {syy or 503}"):
        asyncio.run(p.kutsu("valmis"))
    assert len(ist.postit) == 1 + len(agentti[0].KUTSUN_ODOTUKSET)


def test_aula_virhe_uusitaan_enintaan_kaksi_kertaa_syy_sailyen(agentti, monkeypatch):
    p, ist, _ = _palvelin(agentti, monkeypatch, [Vast(502, {"ok": False, "syy": "aula_virhe"})])
    with pytest.raises(AgenttiVirhe, match="Klevra-pilvi: aula_virhe"):
        asyncio.run(p.kutsu("osat"))
    assert ist.postit == ["osat"] * 3
    p2, ist2, _ = _palvelin(agentti, monkeypatch, [Vast(502, {"syy": "aula_virhe"}), Vast(200, {"ok": True, "x": 2})])
    assert asyncio.run(p2.kutsu("osat"))["x"] == 2


def test_5xx_ei_json_runkoa_uusitaan_kuin_ennen(agentti, monkeypatch):
    class Rikkinainen(Vast):
        async def json(self, content_type=None):
            raise ValueError("html")

    p, ist, _ = _palvelin(agentti, monkeypatch, [Rikkinainen(502), Vast(200, {"ok": True})])
    asyncio.run(p.kutsu("aloita"))
    assert ist.postit == ["aloita", "aloita"]


@pytest.mark.parametrize("toiminto", ["lista", "nouto", "poista"])
def test_lukukutsut_ja_poisto_yrittavat_kerran(agentti, monkeypatch, toiminto):
    p, ist, odotukset = _palvelin(agentti, monkeypatch, [Vast(503)])
    with pytest.raises(AgenttiVirhe):
        asyncio.run(p.kutsu(toiminto))
    assert ist.postit == [toiminto] and odotukset == []


@pytest.mark.parametrize("toiminto", ["aloita", "osat", "valmis", "peru"])
def test_latausketjun_kutsut_uusivat(agentti, monkeypatch, toiminto):
    p, ist, _ = _palvelin(agentti, monkeypatch, [Vast(503), Vast(200, {"ok": True})])
    asyncio.run(p.kutsu(toiminto))
    assert ist.postit == [toiminto, toiminto]


def test_async_list_backups_ei_odottele_mutta_valmiin_tarkistus_uusii(agentti, monkeypatch):
    b, _, _ = agentti
    p, ist, odotukset = _palvelin(agentti, monkeypatch, [Vast(503)])
    a = b.KlevraPilvi(types.SimpleNamespace(data=p.hass.data))
    a.palvelin = p
    with pytest.raises(AgenttiVirhe):
        asyncio.run(a.async_list_backups())
    assert ist.postit == ["lista"] and odotukset == []
    p2, ist2, _ = _palvelin(agentti, monkeypatch, [Vast(503), Vast(200, {"ok": True, "varmuuskopiot": []})])
    a2 = b.KlevraPilvi(types.SimpleNamespace(data=p2.hass.data))
    a2.palvelin = p2
    assert asyncio.run(a2._lista(uusinta=True)) == []
    assert ist2.postit == ["lista", "lista"]


def test_osan_uusinnat_kestavat_vahintaan_kaksi_minuuttia_ja_kasvavat(agentti, monkeypatch):
    b, puts, istunto = agentti
    odotukset = []

    async def kirjaa(s):
        odotukset.append(s)

    monkeypatch.setattr(asyncio, "sleep", kirjaa)

    class AinaVika:
        async def put(self, url, data=None, timeout=None):
            url = str(url)   # oikea yarl antaa URL-olion; valepalvelin vertaa merkkijonoon
            raise asyncio.TimeoutError()

    monkeypatch.setattr(b, "async_get_clientsession", lambda h: AinaVika())
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = Palvelin()
    with pytest.raises(AgenttiVirhe, match="Osa 1"):
        asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))
    assert sum(odotukset) >= 120 and odotukset == sorted(odotukset) and len(odotukset) == b.OSAN_YRITYKSET - 1


def test_hylatty_vastaus_vapautetaan(agentti, monkeypatch):
    b, puts, istunto = agentti
    vapautettu = []

    class V:
        def __init__(self, status):
            self.status = status

        def release(self):
            vapautettu.append(self.status)

    class Ist:
        n = 0

        async def put(self, url, data=None, timeout=None):
            url = str(url)   # oikea yarl antaa URL-olion; valepalvelin vertaa merkkijonoon
            Ist.n += 1
            return V(500 if Ist.n < 3 else 200)

    monkeypatch.setattr(b, "async_get_clientsession", lambda h: Ist())
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = Palvelin()
    asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))
    assert vapautettu.count(500) == 2


def test_hallinta_ja_agentti_jakavat_saman_muistiavaimen(agentti):
    b, _, _ = agentti
    assert b.VIIMEISIN == const.VARMUUS_VIIMEISIN == "klevra_varmuus_viimeisin"


def test_oikea_yarl_sailyttaa_pct2f_ja_pct2b(agentti):
    yarl = pytest.importorskip("yarl")
    b, _, _ = agentti
    u = "https://r2/obj?X-Amz-Credential=AK%2F20261222%2Fauto%2Fs3%2Faws4_request&uploadId=a%2Fb%2Bc%3D&X-Amz-Signature=ff"
    assert str(b._osoite(u)) == u and str(yarl.URL(u)) != u


def test_valmiin_tarkistuslista_pyydetaan_uusivana(agentti):
    b, _, _ = agentti
    a = b.KlevraPilvi(types.SimpleNamespace(data={}))
    a.palvelin = _YritysPalvelin("Klevra-pilvi: lataus_ei_kelpaa", valmiina=True)
    asyncio.run(a.async_upload_backup(open_stream=_avaa1, backup=AgentBackup("bk1", 1)))
    listat = [r for t, r in a.palvelin.kutsut if t == "lista"]
    assert listat and listat[0]["uusinta"] is True


# ── 🔑 Kaksi Klevra-merkintää samassa HA:ssa: vanhentunut tunnus ei estä toimivaa (Niko 22.12.2026 klo 9.37: «Klevra-pilvi: tunnus_ei_kelpaa») ──

class TunnusIstunto:
    """Palvelin hyväksyy vain tunnuksen HYVA; kirjaa käytetyt tunnukset."""
    def __init__(self, hyva="HYVA"):
        self.hyva, self.tunnukset = hyva, []

    async def post(self, url, json=None, headers=None, timeout=None):
        t = headers["X-Klevra-Silta"] if "X-Klevra-Silta" in headers else next(iter(headers.values()))
        self.tunnukset.append(t)
        return Vast(200, {"ok": True, "x": 1}) if t == self.hyva else Vast(401, {"syy": "tunnus_ei_kelpaa"})


def _kaksi_siltaa(agentti, monkeypatch, tunnukset, hyva="HYVA"):
    b, _, _ = agentti
    ist = TunnusIstunto(hyva)
    monkeypatch.setattr(b, "async_get_clientsession", lambda h: ist)
    sillat = {f"e{i}": types.SimpleNamespace(palvelin="https://klevra.example", tunnus=t) for i, t in enumerate(tunnukset)}
    return b.Palvelin(types.SimpleNamespace(data={const.DOMAIN: sillat})), ist


def test_vanhentunut_tunnus_ei_estae_toista_siltaa_ja_toimiva_muistetaan(agentti, monkeypatch):
    p, ist = _kaksi_siltaa(agentti, monkeypatch, ["VANHA", "HYVA"])
    assert asyncio.run(p.kutsu("aloita"))["x"] == 1
    assert ist.tunnukset == ["VANHA", "HYVA"]
    asyncio.run(p.kutsu("osat"))
    assert ist.tunnukset == ["VANHA", "HYVA", "HYVA"]        # toimiva ensin, vanhaa ei kokeilla uudelleen joka kutsulla


def test_ohjaava_silta_ensin_vaikka_vanhempi_tunnus_kelpaisi(agentti, monkeypatch):
    p, ist = _kaksi_siltaa(agentti, monkeypatch, ["LEPAAVA", "HYVA"])
    monkeypatch.setattr(agentti[0], "_lepaa", lambda h, s: s.tunnus == "LEPAAVA")
    p._toimiva_tunnus = "LEPAAVA"
    asyncio.run(p.kutsu("aloita"))
    assert ist.tunnukset == ["HYVA"]        # lepäävän kodin pilveen ei yritetä


def test_kaikki_tunnukset_hylatty_nayttaa_syyn(agentti, monkeypatch):
    p, ist = _kaksi_siltaa(agentti, monkeypatch, ["VANHA", "VANHA2"])
    with pytest.raises(AgenttiVirhe) as e:
        asyncio.run(p.kutsu("aloita"))
    assert "tunnus_ei_kelpaa" in str(e.value) and len(ist.tunnukset) == 2


def test_muu_virhe_ei_vaihda_siltaa(agentti, monkeypatch):
    b, _, _ = agentti

    class Ist409:
        tunnukset = []

        async def post(self, url, json=None, headers=None, timeout=None):
            self.tunnukset.append(1)
            return Vast(409, {"syy": "lataus_ei_kelpaa"})

    ist = Ist409()
    monkeypatch.setattr(b, "async_get_clientsession", lambda h: ist)
    sillat = {f"e{i}": types.SimpleNamespace(palvelin="https://klevra.example", tunnus=f"T{i}") for i in range(2)}
    with pytest.raises(AgenttiVirhe):
        asyncio.run(b.Palvelin(types.SimpleNamespace(data={const.DOMAIN: sillat})).kutsu("valmis"))
    assert len(ist.tunnukset) == 1


def test_kopio_kesken_kerrotaan_syyna(ha):
    h, m, _ = ha(salasana="A")
    m.state = types.SimpleNamespace(value="create_backup")
    with pytest.raises(hallinta.Hylatty, match="varmuuskopio_kesken"):
        asyncio.run(h._pilvivarmuus_nyt({}))
    m.state = types.SimpleNamespace(value="idle")
    asyncio.run(h._pilvivarmuus_nyt({}))
    assert len(m.luodut) == 1
