"""Catch up airborne western flights without replacing existing night work."""
import asyncio
from datetime import datetime, timedelta
import json

import pytest

from backend import movement_history as h
from backend.services.providers import VrsBulkRouteIndex
from backend.services.cloud_git import save_rows
import western_feed as feed
import western_watch as watch


NOW = datetime(2027, 1, 1, 0, 25, tzinfo=h.BJT)
DAY = "2026-12-31"
PORTS = {"AKU", "URC", "LXA", "CTU"}
TAILS = {"B-1234": ("A319", "780001")}


def checkpoint(number="CZ6870", pair="AKUURC", hour=20):
    return dict(day=DAY, late=[pair], failed=[], pending=[], used=144,
                departures={pair: [[number, f"{DAY}T{hour}:10:00+08:00", f"{DAY}T23:20:00+08:00"]]})


def choose(path, previous, night=None, now=NOW, source="airline_cz"):
    return watch.closing_flight(source, now, path / "flights", PORTS, previous, night or {})


def leg(day=DAY, number="CZ6870", origin="AKU", dest="URC"):
    return [number, origin, dest, *[f"{day}T{t}:00+08:00" for t in ("20:00", "20:10", "21:15")], "", ""]


def test_closing_uses_duration_only_to_choose_when_to_ask(tmp_path):
    previous = checkpoint(hour=22)
    assert choose(tmp_path, previous) is None
    older = "2026-12-30"
    h.store(tmp_path / "movements", [("airline_cz", older, "CZ6870", [leg(older)])], NOW)
    assert choose(tmp_path, previous, now=NOW.replace(minute=14)) is None
    assert choose(tmp_path, previous) == "CZ6870"
    assert choose(tmp_path, previous, now=NOW.replace(hour=2)) is None
    assert choose(tmp_path, previous, now=NOW + timedelta(days=1)) is None
    assert choose(tmp_path, previous, source="airline_3u") is None
    assert choose(tmp_path, previous, source="airline_tv") is None
    assert choose(tmp_path, checkpoint("TV9794", "LXACTU"), source="airline_tv") == "TV9794"
    assert not h.read_day(tmp_path / "movements", DAY)[1]


def test_closing_blocks_wrong_leg_bad_departures_and_broken_history(tmp_path):
    previous = checkpoint()
    assert choose(tmp_path, dict(previous, late=[])) is None
    for invalid in (True, ["not a board"], {"AKUURC": None}):
        assert choose(tmp_path, dict(previous, departures=invalid)) is None
    for row in (["CZ6870"], ["CZ6870", "bad", "date"], ["CZ0000", "2026-12-31", "2026-12-31"],
                ["TV6257", *previous["departures"]["AKUURC"][0][1:]]):
        assert choose(tmp_path, dict(previous, departures={"AKUURC": [row]})) is None
    root = tmp_path / "movements"
    h.store(root, [("airline_cz", DAY, "CZ6870", [leg(origin="URC", dest="CTU")])], NOW)
    assert choose(tmp_path, previous) == "CZ6870"
    h.store(root, [("airline_cz", DAY, "CZ6870", [leg()])], NOW)
    assert choose(tmp_path, previous) is None
    (root / (DAY + ".json")).write_text("corrupt", encoding="utf-8")
    assert choose(tmp_path, previous) is None


def test_closing_respects_older_queue_retries_and_limits(tmp_path):
    previous = checkpoint()
    assert choose(tmp_path, previous, dict(jobs=[["CZ1234", 9]], cursor=0)) is None
    assert choose(tmp_path, previous, dict(jobs=[["CZ6870", 1]], cursor=1)) is None
    assert choose(tmp_path, previous, dict(jobs=[[f"CZ100{i}", 1] for i in range(4)], cursor=4)) is None
    assert choose(tmp_path, previous, dict(requests=143)) is None
    assert choose(tmp_path, previous, dict(jobs=[["CZ1234", 9]], cursor=1, requests=2)) == "CZ6870"


def test_departure_notice_keeps_its_old_day_through_watch_rotation(tmp_path):
    previous = checkpoint(hour=22)
    board = {"today_watch": previous}
    status = {"movement_feed": {"airline_cz": board}}
    expected = {"CZ6870": [[DAY, "AKU", "URC", "22:10", "23:20"]]}
    assert h.departures(status, NOW, {("CZ6870", "AKU")}, set()) == expected
    assert not h.departures(status, NOW, set(), {("CZ6870", "AKU")})
    assert not h.departures(status, NOW, set())
    current = watch.start("airline_cz", NOW.date(), tmp_path / "flights", PORTS, previous, 1)
    board["today_watch"] = current
    assert "departures" not in current
    assert h.departures(status, NOW.replace(hour=4, minute=9), set(), set()) == expected
    assert not h.departures(status, NOW.replace(hour=4, minute=10), set(), set())
    assert not h.departures(status, NOW + timedelta(days=1), set(), set())
    # A late departure yesterday cannot cancel out a new notice on today's flight.
    current["cancellations"] = {"AKUURC": [["CZ6870", "2027-01-01T22:10:00+08:00", NOW.isoformat()]]}
    assert h.cancellations(status, NOW, set(), expected) == {
        "CZ6870": [["2027-01-01", "AKU", "URC", "22:10", "00:25"]]}
    current["departures"] = {"AKUURC": [["CZ6870", "2027-01-01T00:10:00+08:00", NOW.isoformat()]]}
    assert h.departures(status, NOW, set(), set())["CZ6870"] == [
        ["2027-01-01", "AKU", "URC", "00:10", "00:25"], *expected["CZ6870"]]
    previous["departures"]["AKUURC"][0][2] = NOW.isoformat()
    assert not h.departures(status, NOW, {("CZ6870", "AKU")}, set())


def test_midnight_pages_and_local_drop_takeoff_when_arrival_is_recorded(tmp_path, monkeypatch):
    import build_pages as pages

    class SnapshotTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    monkeypatch.setattr(pages, "datetime", SnapshotTime)
    path = tmp_path / "latest_status.json"
    monkeypatch.setattr(pages, "STATUS_PATH", path)
    status = {"last_run_bjt": NOW.isoformat(),
              "movement_feed": {"airline_cz": {"today_watch": checkpoint(hour=23)}}}
    path.write_text(json.dumps(status), encoding="utf-8")
    flights, movements = tmp_path / "flights", tmp_path / "movements"
    save_rows(flights / (DAY + ".json"), [dict(
        flight_date=DAY, flight_no="CZ6809", origin="URC", destination="KHG",
        actual_aircraft="B738", source="adsb_lol")])
    save_rows(flights / (str(NOW.date()) + ".json"), [])

    def check():
        pages.build_pages(tmp_path / "site", flights)
        idx = json.loads((tmp_path / "site/data/index.json").read_bytes())
        assert idx["stats"]["total_records"] == 1
        pending, landed = h.local_times([movements], "CZ6870", DAY, str(NOW.date()), set())
        assert not landed and pending == idx["awaiting_aircraft"].get("CZ6870", [])
        local = h.local_departures([movements], "CZ6870", NOW, pending)
        assert local == idx["board_departures"].get("CZ6870", [])
        return local, pending

    assert check() == ([[DAY, "AKU", "URC", "23:10", "23:20"]], [])
    row = ["CZ6870", "AKU", "URC", DAY + "T23:00:00+08:00", DAY + "T23:10:00+08:00",
           "2027-01-01T00:19:00+08:00", "", ""]
    h.store(movements, [("airline_cz", DAY, "CZ6870", [row])], NOW)
    assert check() == ([], [[DAY, "AKU", "URC", "23:10", "00:19(+1)"]])


def collect(path, state, events, now=NOW):
    state.update(checked=0, received=0)
    asyncio.run(feed.collect(None, "airline_cz", state, now, path / "flights",
                             VrsBulkRouteIndex(), PORTS, TAILS, events))


def test_closing_real_arrival_retains_service_day_and_next_pass(tmp_path, monkeypatch):
    calls = []

    async def request(client, source, query, day):
        calls.append((source, query, day))
        return [dict(fltNr=query, ocFltNr=query, fltSts="ARR", depArp="AKU", actDepArp="AKU",
                     arvArp="URC", actArvArp="URC", schDepDt=day + " 20:00", actDepDt=day + " 20:10",
                     actArvDt="2027-01-01 00:03", acfleet="B737-800")]

    monkeypatch.setattr(feed, "request_status", request)
    state = dict(day=DAY, cursor=81, jobs=[["AKUURC", 1]], today_watch=checkpoint())
    events = []
    collect(tmp_path, state, events)
    assert calls == [("airline_cz", "CZ6870", DAY)]
    assert state["checks"][0][3][0][5] == "2027-01-01T00:03:00+08:00"
    assert [(e["flight_date"], e["arr_date_actual"], e["actual_aircraft"]) for e in events] == [
        (DAY, "2027-01-01", "B738")]
    assert state["cursor"] == 81 and state["today_watch"]["used"] == 144
    collect(tmp_path, state, events)
    assert len(calls) == 1
    collect(tmp_path, state, events, NOW.replace(hour=2))
    assert state["today_watch"]["used"] == 1 + state["checked"]
    assert "AKUURC" in state["today_watch"]["follow"]


def test_closing_failed_attempt_keeps_retry_and_daytime_plan(tmp_path, monkeypatch):
    async def fail(*args):
        raise ValueError("timeout")

    monkeypatch.setattr(feed, "request_status", fail)
    old_jobs = [["CZ1111", 8]]
    state = dict(day=DAY, cursor=41, attempts=1, today_watch=checkpoint(),
                 overnight=dict(day=str(NOW.date()), jobs=old_jobs, cursor=1))
    for cursor in (1, 2):
        with pytest.raises(ValueError):
            collect(tmp_path, state, [])
        assert state["overnight"]["cursor"] == cursor
    collect(tmp_path, state, [])
    assert state["overnight"]["requests"] == 3
    assert state["cursor"] == 41 and state["attempts"] == 1 and old_jobs == [["CZ1111", 8]]


def test_closing_empty_airline_response_never_implies_arrival(tmp_path, monkeypatch):
    async def empty(*args):
        return []

    monkeypatch.setattr(feed, "request_status", empty)
    state = dict(day=DAY, cursor=48, today_watch=checkpoint())
    events = []
    collect(tmp_path, state, events)
    assert not events and state["checks"] == [("airline_cz", DAY, "CZ6870", [])]
    assert state["overnight"]["requests"] == 1
    assert state["today_watch"]["late"] == ["AKUURC"]
