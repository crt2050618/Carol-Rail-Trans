"""Current western Sichuan flights share a fixed allowance with dated queries."""
import asyncio
from datetime import datetime, timedelta
import json

import pytest

from backend import movement_history as history
import western_feed as feed
import western_watch as watch


SOURCE = "airline_3u"
NOW = datetime(2026, 12, 31, 15, 50, tzinfo=feed.BJT)
DAY = NOW.date().isoformat()
YESTERDAY = str(NOW.date() - timedelta(days=1))
TAILS = {"B-6410": ("A319", "780001")}
FLYING = dict(flightNo="3U8695", airlineCode="3U", flightStatus="起飞", stopCode="0",
              deptCityCode="CTU", destCityCode="LXA", deptFlightDate=DAY,
              destFlightDate=DAY, std="14:30", sta="17:15", atd="14:32", actualDeptDate=DAY,
              estimateDestDate=DAY, eta="16:45", planeType="A319", planeRegNo="6410")


@pytest.mark.parametrize("interval", [5, 10, 15, 20])
def test_day_restarts_share_limit_with_overnight_and_preserve_history(tmp_path, monkeypatch, interval):
    pairs = {v[:6] for v in watch.PAIRS[SOURCE].split()}
    assert len(pairs) == 18 and pairs <= set(feed.PRIORITY[SOURCE].split())
    airports = {a for p in pairs for a in (p[:3], p[3:])}
    past = [[f"3U{i}", 2 + i % 6] for i in range(1000, 1288)]
    calls = []

    async def mock(client, source, query, day):
        calls.append((query, day))
        return []

    async def skip(*args):
        pass

    monkeypatch.setattr(feed, "request_status", mock)
    monkeypatch.setattr(feed, "plan", lambda *_: past.copy())
    monkeypatch.setattr(asyncio, "sleep", skip)
    state = dict(overnight=dict(day=DAY, cursor=20, requests=22),
                 today_watch=dict(day=YESTERDAY, late=["YINTFU"], failed=[], pending=[]))

    async def run():
        nonlocal state
        for minute in range(120, 1440, interval):
            now = NOW.replace(hour=minute//60, minute=minute%60)
            state = json.loads(json.dumps(state))
            state.update(checked=0, received=0)
            await feed.collect(None, SOURCE, state, now, tmp_path, None, airports, TAILS, [])
            state.pop("checks", None)
            assert state["checked"] <= 2
    asyncio.run(run())
    live = state["today_watch"]
    assert set(live["checked"]) == pairs and not live["pending"]
    assert live["used"] == 22 + len(calls) <= 288
    if interval == 5:
        assert live["used"] == 288
    assert sum(c == ("YINTFU", YESTERDAY) for c in calls) == 1
    dated = [(q, day) for q, day in calls if day != DAY]
    assert len(dated) == state["cursor"] > 90
    assert dated == [(q, str(NOW.date() - timedelta(days=a))) for q, a in state["jobs"][:len(dated)]]


def test_sichuan_late_departure_follows_old_stopovers_without_borrowing_their_slots(tmp_path, monkeypatch):
    airports = {"CTU", "LXA"}
    directory = tmp_path / "flights"
    previous = dict(day=YESTERDAY, late=["CTULXA"], failed=[], pending=[], used=264,
                    departures={"CTULXA": [["3U8695", YESTERDAY + "T21:10:00+08:00",
                                             YESTERDAY + "T22:50:00+08:00"]]})
    state = dict(day=YESTERDAY, today_watch=previous, cursor=210,
                 overnight=dict(day=DAY, jobs=[["3U9999", 8]], cursor=0, requests=0))
    events, calls = [], []

    async def request(client, source, query, day):
        calls.append((source, query, day))
        if query != "3U8695":
            return []
        return [dict(FLYING, std="21:05", atd="21:10", deptFlightDate=day, actualDeptDate=day,
                     flightStatus="到达", actualDestDate=DAY, ata="00:11")]

    async def skip(*args):
        pass

    async def poll(hour, minute):
        state.update(checked=0, received=0)
        await feed.collect(None, SOURCE, state, NOW.replace(hour=hour, minute=minute),
                           directory, None, airports, TAILS, events)

    monkeypatch.setattr(feed, "request_status", request)
    monkeypatch.setattr(feed, "plan", lambda *_: [[f"3U{i}", 2] for i in range(1000, 1288)])
    monkeypatch.setattr(asyncio, "sleep", skip)
    asyncio.run(poll(1, 0))
    assert len(calls) == 1 and calls[0][1] == "3U9999" and not events
    asyncio.run(poll(1, 10))
    asyncio.run(poll(1, 20))
    assert len(calls) == 2 and calls[-1] == (SOURCE, "3U8695", YESTERDAY)
    assert state["cursor"] == 210 and state["overnight"]["requests"] == 2
    assert [(ev["flight_date"], ev["arr_date_actual"], ev["registration"], ev["actual_aircraft"])
            for ev in events] == [(YESTERDAY, DAY, "B-6410", "A319")]
    asyncio.run(poll(2, 5))
    live = state["today_watch"]
    assert live["used"] == 2 + state["checked"] and "CTULXA" in live["follow"]
    assert "previous_departures" in live
    asyncio.run(poll(6, 0))
    assert "previous_departures" not in live


def test_airborne_then_landed_one_leg_no_estimates_in_history(tmp_path, monkeypatch):
    airports = {"CTU", "LXA"}
    directory = tmp_path / "flights"
    monkeypatch.setitem(watch.PAIRS, SOURCE, "CTULXA/1510")
    calls, events = [], []
    payload = [FLYING, dict(FLYING, flightNo="3U8697", flightStatus="计划", atd=None,
                             eta=None, estimateDestDate=None, sta="17:55")]

    async def mock(client, source, query, day):
        calls.append((query, day))
        return payload if day == DAY else []

    async def skip(*args):
        pass

    monkeypatch.setattr(asyncio, "sleep", skip)
    monkeypatch.setattr(feed, "request_status", mock)
    state = dict(day=DAY, cursor=150, jobs=[["3U1234", 1]] * 151, checked=0, received=0)
    status = {"movement_feed": {SOURCE: state}}
    asyncio.run(feed.collect(None, SOURCE, state, NOW, directory, None, airports, TAILS, events))
    assert calls == [("CTULXA", DAY), ("3U1234", YESTERDAY)]
    assert state["cursor"] == 151 and not events
    live = state["today_watch"]
    assert live["pending"] == [[18*60+15, "CTULXA"]]
    assert live["late"] == ["CTULXA"]
    assert history.departures(status, NOW, set()) == {"3U8695": [[DAY, "CTU", "LXA", "14:32", "15:50"]]}
    history.store(tmp_path / "movements", state.pop("checks"), NOW)
    assert history.read_day(tmp_path / "movements", DAY) == (set(), set())

    later = NOW.replace(hour=18, minute=20)
    payload[:] = [dict(FLYING, flightStatus="到达", actualDestDate=DAY, ata="16:51")]
    state.update(checked=0, received=0)
    asyncio.run(feed.collect(None, SOURCE, state, later, directory, None, airports, TAILS, events))
    assert not history.departures(status, later, set())
    assert len(events) == 1 and events[0]["registration"] == "B-6410"
    assert events[0]["arr_time_actual"] == "16:51"
    history.store(tmp_path / "movements", state.pop("checks"), later)
    watch.update_overview(status, directory, DAY, events)
    assert status["western_today"]["3U"] == dict(directions=1, checked=1, failed=0, arrivals=1, identified=1)
    assert status["western_today"]["TV"]["arrivals"] == status["western_today"]["CZ"]["arrivals"] == 0


@pytest.mark.parametrize("invalid", [
    dict(airlineCode="CA"), dict(flightStatus="计划"), dict(destCityCode="LZY"),
    dict(atd=None), dict(ata="14:00"), dict(stopCode=1), dict(stopairport="KMG"),
    dict(alternateFlightDetails=[{}]), dict(actualDeptDate=YESTERDAY), dict(atd="16:10")])
def test_no_speculative_sichuan_departures(invalid):
    live = dict(day=DAY)
    feed.note_departures(live, SOURCE, [dict(FLYING, **invalid)], "CTULXA", NOW)
    assert not live["departures"]


def test_overnight_estimate_stays_in_previous_day_follow_up():
    tomorrow = str(NOW.date() + timedelta(days=1))
    live = dict(day=DAY, source=SOURCE, pending=[[720,"CTULXA"]], late=[], used=232,
                failed=[], checked=[], received=0)
    clocks = watch.pending_times(SOURCE, [dict(FLYING, estimateDestDate=tomorrow, eta="00:17")], "CTULXA", DAY)
    watch.record(live, NOW, "CTULXA", 0, bool(clocks))
    watch.follow_delays(live, NOW, "CTULXA", clocks)
    assert live["late"] == ["CTULXA"] and not live["pending"]
