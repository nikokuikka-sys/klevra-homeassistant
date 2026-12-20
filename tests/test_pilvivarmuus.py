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
