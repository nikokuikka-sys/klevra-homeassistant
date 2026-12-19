"""⏱ flow_jatka-aikaraja (koti 10, 19.12.2026): LK:n lomakkeen lähetys (myLK-kirjautuminen) roikkui ilman aikarajaa, ja sovellus jäi
odottamaan. Nyt vaihe katkeaa FLOW_AIKARAJA_S:n jälkeen: flow perutaan HA:ssa (ei jää auki) ja syy on flow_aikaraja."""
import asyncio
import types

from test_silta import hallinta

FLOW = "f1"


def _hallinta(configure, abort_virhe=None):
    perutut = []

    def abort(flow_id):
        perutut.append(flow_id)
        if abort_virhe:
            raise abort_virhe

    progress = [{"flow_id": FLOW, "handler": "lksystems", "context": {"source": "user"}}]
    flow = types.SimpleNamespace(async_configure=configure, async_abort=abort, async_progress=lambda: progress)
    hass = types.SimpleNamespace(data={}, config_entries=types.SimpleNamespace(flow=flow))
    h = hallinta.Hallinta(hass)
    h.omat_flowt.add(FLOW)
    return h, perutut


async def _roikkuu(flow_id, syote):
    await asyncio.sleep(3600)


def test_roikkuva_vaihe_katkeaa_ja_flow_perutaan(monkeypatch):
    monkeypatch.setattr(hallinta, "FLOW_AIKARAJA_S", 0.05)
    h, perutut = _hallinta(_roikkuu)
    ok, t = asyncio.run(h.suorita("flow_jatka", {"flow_id": FLOW, "syote": {"username": "x"}}))
    assert not ok and t["syy"] == "flow_aikaraja" and t["sekuntia"] == 0.05
    assert perutut == [FLOW] and FLOW not in h.omat_flowt


def test_peruminen_epaonnistuu_syy_silti_aikaraja(monkeypatch):
    monkeypatch.setattr(hallinta, "FLOW_AIKARAJA_S", 0.05)
    h, perutut = _hallinta(_roikkuu, abort_virhe=RuntimeError("UnknownFlow"))
    ok, t = asyncio.run(h.suorita("flow_jatka", {"flow_id": FLOW, "syote": {}}))
    assert not ok and t["syy"] == "flow_aikaraja" and perutut == [FLOW]


def test_nopea_vaihe_kulkee_ennallaan(monkeypatch):
    monkeypatch.setattr(hallinta, "FLOW_AIKARAJA_S", 5)

    async def configure(flow_id, syote):
        return {"type": "create_entry", "handler": "lksystems", "title": "LK", "flow_id": flow_id}

    h, perutut = _hallinta(configure)
    ok, t = asyncio.run(h.suorita("flow_jatka", {"flow_id": FLOW, "syote": {}}))
    assert ok and t["tyyppi"] == "create_entry" and perutut == []


def test_oletusaikaraja_30_s():
    assert hallinta.FLOW_AIKARAJA_S == 30
