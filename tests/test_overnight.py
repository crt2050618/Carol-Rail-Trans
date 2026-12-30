"""Dated catch-up must leave recent checks and per-sweep limits intact."""
import asyncio
from datetime import datetime, timedelta
import json

import pytest

import movement_feed as m
import western_feed as w
from backend import movement_history as h
from backend.services.providers import VrsBulkRouteIndex

NOW = datetime(2026, 12, 30, 0, 15, tzinfo=w.BJT)
AIRPORTS = {"URC", "XNN", "LXA", "YUS", "HGH"}
AIRCRAFT = {"B-1234": ("A319", "780001")}


def test_only_dated_missed_western_connections_are_queued(tmp_path):
    directory = tmp_path / "flights"
    directory.mkdir()
    idx = VrsBulkRouteIndex()
    mapping = {"TV1234": "TBA1234", "3U1234": "CSC1234", "HU1234": "CHH1234"}
    idx.routes = {cs: ("LXA", "XNN", "URC") for cs in mapping.values()}
    for age in (1, 7, 8, 9, 10, 11):
        day = str(NOW.date() - timedelta(days=age))
        hits = [dict(flight_no=n, callsign=cs, origin="", destination="", source="adsb_lol",
                     flight_date=day, captured_at=day + "T09:30:00+08:00", registration="B-1234",
                     actual_aircraft="A319", icao_hex="780001", status="route_pending")
                for n, cs in mapping.items()]
        if age == 8:
            hits[0]["captured_at"] = "2026-12-30T09:30:00+08:00"
            hits[2]["source"] = "demo"
        (directory / (day + ".json")).write_text(json.dumps(hits), encoding="utf8")
    check_day = "2026-12-21"
    receipts = [("3U1234", a, b, check_day + "T09:00:00+08:00", check_day + "T09:10:00+08:00",
                 check_day + "T11:10:00+08:00", "A319", "B-1234")
                for a, b in (("LXA", "XNN"), ("XNN", "URC"))]
    h.store(tmp_path / "movements", [("airline_3u", check_day, "3U1234", receipts)], NOW)
    plan = w.overnight_jobs(NOW.date(), directory, idx, AIRPORTS, m.CARRIERS)
    assert plan["airline_tv"] == [["TV1234", 10], ["TV1234", 9]]
    assert plan["airline_3u"] == [["3U1234", 10], ["3U1234", 8]]
    assert plan["airline_hna"] == [["HU1234", 10], ["HU1234", 9]]


def test_overnight_keeps_daytime_progress_and_host_cap(tmp_path, monkeypatch):
    seen = []
    async def query(client, source, fn, day):
        seen.append((source, fn, day))
        return []

    async def no_wait(*_):
        return None

    monkeypatch.setattr(w, "request_status", query)
    monkeypatch.setattr(w.asyncio, "sleep", no_wait)
    jobs = [["3U1234", 10], ["3U2345", 10], ["3U3456", 9]]
    state = dict(checked=0, received=0, day="2026-12-29", cursor=116, jobs=[["CTULXA", 1]],
                 overnight=dict(day=str(NOW.date()), jobs=jobs, cursor=0))
    idx = VrsBulkRouteIndex()
    asyncio.run(w.collect(None, "airline_3u", state, NOW, tmp_path, idx, AIRPORTS, AIRCRAFT, []))
    assert seen == [("airline_3u", "3U1234", "2026-12-20"), ("airline_3u", "3U2345", "2026-12-20")]
    assert state["overnight"]["cursor"] == 2 and state["cursor"] == 116
    assert state["jobs"] == [["CTULXA", 1]]
    assert state["checked"] == 2 and len(state["checks"]) == 2
    state.update(day=str(NOW.date()), cursor=286, jobs=[["CTULXA", 1]] * 288, checked=0)
    asyncio.run(w.collect(None, "airline_3u", state, NOW.replace(hour=23), tmp_path, idx,
                          AIRPORTS, AIRCRAFT, []))
    assert not state["checked"] and len(seen) == 2


def test_overnight_error_and_missing_snapshot(tmp_path, monkeypatch):
    async def unavailable(*args):
        raise ValueError("unavailable")
    monkeypatch.setattr(w, "request_status", unavailable)
    idx = VrsBulkRouteIndex()
    state = dict(checked=0, received=0, cursor=44, attempts=1)
    asyncio.run(w.collect(None, "airline_tv", state, NOW, tmp_path, idx, AIRPORTS, AIRCRAFT, []))
    assert state["cursor"] == 44
    state.update(overnight=dict(day=str(NOW.date()), jobs=[["TV1234", 9]], cursor=0))
    for expected in (0, 1):
        with pytest.raises(ValueError):
            asyncio.run(w.collect(None, "airline_tv", state, NOW, tmp_path, idx, AIRPORTS, AIRCRAFT, []))
        assert state["overnight"]["cursor"] == expected and state["attempts"] == 1
        assert state["cursor"] == 44


def test_delayed_discovery_only_and_older_hna_retry_cursor():
    old = [["CTULXA", 1]] * 32 + [["KMGCTU", 1], ["3U1234", 7], ["XNNLXA", 3]]
    balanced = w.reserve_night_slots(old, 1)
    assert balanced[:-1] == old[:32] + old[33:]
    assert balanced[-1] == ["KMGCTU", 1]
    older = [["HU1234", 10], ["HU2345", 9]]
    pools = ([], [], [], ["HU"+str(i) for i in range(1000, 1050)])
    queue = m.queries(NOW, {}, pools, focus=["HU9999"], gaps=[["HU5555", 2]], overnight=older)
    assert len(queue) == 10
    assert ("HU9999", "2026-12-29") in [entry for entry, _ in queue]
    assert ("HU5555", "2026-12-28") in [entry for entry, _ in queue]
    assert ("HU1234", "2026-12-20") in [entry for entry, _ in queue]
    assert all(entry[0] != "HU2345" for entry, _ in queue)
    second = m.queries(NOW, queue[-1][1], pools, focus=["HU9999"], overnight=older)
    assert ("HU2345", "2026-12-21") in [entry for entry, _ in second]
    daytime = m.queries(NOW.replace(hour=2), {}, pools, focus=(), overnight=older)
    assert all(day == "2026-12-29" for (_, day), _ in daytime)
