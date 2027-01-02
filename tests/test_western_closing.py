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


def overnight_hint(path, days=2):
    for age in range(2, 2 + days):
        d = NOW.date() - timedelta(days=age)
        r = ["CZ6920", "URC", "AKU", f"{d}T23:30:00+08:00", f"{d}T23:34:00+08:00",
             f"{d + timedelta(days=1)}T00:39:00+08:00", "", ""]
        h.store(path / "movements", [("airline_cz", str(d), "CZ6920", [r])], NOW)
    directory = path / "flights"
    directory.mkdir(exist_ok=True)
    signal = dict(flight_no="CZ6920", callsign="CSN6920", flight_date=DAY, source="adsb_lol",
                  captured_at=DAY + "T19:15:00+08:00", registration="B-1234", icao_hex="780001",
                  actual_aircraft="A319", status=feed.PENDING, origin="", destination="")
    (directory / (DAY + ".json")).write_text(json.dumps([signal]), encoding="utf-8")
    return dict(day=DAY, late=["URCAKU"], failed=[], pending=[], used=144), signal


def test_late_stopover_requires_recent_service_and_spare_budget(tmp_path):
    now = NOW.replace(hour=1)
    previous, _ = overnight_hint(tmp_path, 1)

    def leads(night=None, prev=previous, stamp=now):
        return watch.late_numbers("airline_cz", stamp, tmp_path / "flights", PORTS, prev, night or {})

    assert not leads()
    overnight_hint(tmp_path)
    assert leads() == ["CZ6920"]
    assert not leads(stamp=NOW) and not leads(stamp=now.replace(hour=2))
    assert not leads(prev=dict(previous, late=[]))
    assert not leads(prev=dict(previous, day="2026-12-30"))
    assert not leads(prev=dict(previous, departures={"URCAKU": [["CZ6920", "", ""]]}))
    assert not leads(prev=dict(previous, cancellations={"URCAKU": [["CZ6920", "", ""]]}))
    assert not leads(dict(jobs=[["CZ7777", 8]], cursor=0, attempts=1))
    assert not leads(dict(jobs=[["CZ6920", 1]], cursor=1))
    assert not leads(dict(requests=143))
    checked = ["CZ0001", "CZ0002", "CZ0003"]
    night = dict(jobs=[[q, 1] for q in checked + ["CZ1234"]], cursor=4, radar_checks=checked)
    assert not leads(night)
    assert choose(tmp_path, checkpoint(), night, now) == "CZ6870"
    h.store(tmp_path / "movements", [("airline_cz", DAY, "CZ6920",
            [leg(number="CZ6920", origin="URC", dest="AKU")])], now)
    assert not leads()


def test_pending_radar_only_prompts_a_number_lookup(tmp_path):
    _, signal = overnight_hint(tmp_path)
    path = tmp_path / "flights"
    for change in (dict(source="demo"), dict(flight_date="2026-12-30"), dict(callsign="CSN6921"),
                   dict(captured_at=DAY + "T10:50:00+08:00"), dict(captured_at=DAY + "T18:00:00"),
                   dict(status="landed"), dict(registration="")):
        (path / (DAY + ".json")).write_text(json.dumps([dict(signal, **change)]))
        assert not feed._late_stopover(path, DAY, ["CZ6920"])
    (path / (DAY + ".json")).write_text("incomplete")
    assert not feed._late_stopover(path, DAY, ["CZ6920"])


def test_night_stopover_collects_two_receipts_without_copying_first_tail(tmp_path, monkeypatch):
    previous, _ = overnight_hint(tmp_path)
    calls = []

    async def request(client, source, query, day):
        calls.append((source, query, day))
        def movement(a, b, dep, arr):
            return dict(fltNr=query, ocFltNr=query, fltSts="ARR", depArp=a, actDepArp=a,
                        arvArp=b, actArvArp=b, schDepDt=day + " " + dep,
                        actDepDt=day + " " + dep, actArvDt=arr)
        return [movement("CTU", "URC", "17:40", day + " 21:15"),
                movement("URC", "AKU", "23:34", "2027-01-01 00:39")]

    monkeypatch.setattr(feed, "request_status", request)
    state = dict(day=DAY, cursor=55, today_watch=previous)
    events = []
    collect(tmp_path, state, events, NOW.replace(hour=1))
    assert calls == [("airline_cz", "CZ6920", DAY)]
    assert state["overnight"]["radar_checks"] == ["CZ6920"]
    assert state["overnight"]["requests"] == 1 and state["cursor"] == 55
    assert len(state["checks"][0][3]) == 2
    assert [(e["origin"], e["registration"]) for e in events] == [("CTU", "B-1234")]
    assert [e[:4] for e in state["untyped"]] == [[DAY, "CZ6920", "URC", "AKU"]]
    collect(tmp_path, state, events, NOW.replace(hour=1, minute=45))
    assert len(calls) == 1
    collect(tmp_path, state, events, NOW.replace(hour=2, minute=5))
    watch_state = state["today_watch"]
    assert watch_state["used"] == 1 + state["checked"] and "URCAKU" in watch_state["follow"]


def test_morning_followup_uses_previous_midnight_arrivals_without_an_extra_lookup(tmp_path):
    previous = dict(day=DAY, late=["AKUURC", "URCYIN", "KHGURC"], failed=[], pending=[])
    checks = []
    for d in ("2026-12-29", "2026-12-30", DAY):
        checks.append(("airline_cz", d, "AKUURC", [leg(d)]))
        if d != DAY:
            last = leg(d, "CZ6972", "URC", "YIN")
            tomorrow = (datetime.fromisoformat(d) + timedelta(days=1)).date()
            last[3:6] = [f"{d}T23:10:00+08:00", f"{d}T23:30:00+08:00", f"{tomorrow}T00:38:00+08:00"]
            checks.append(("airline_cz", d, "URCYIN", [last]))
    h.store(tmp_path / "movements", checks, NOW)
    before = h.read_day(tmp_path / "movements", DAY)
    current = watch.start("airline_cz", NOW.date(), tmp_path / "flights",
                          PORTS | {"YIN", "KHG"}, previous, 6)
    assert current["follow"] == ["URCYIN", "KHGURC", "AKUURC"]
    assert current["used"] == 6 and current["checked"] == []
    jobs = [[f"CZ20{i:02}", 2] for i in range(10)] + [["AKUURC", 1], ["URCYIN", 1], ["KHGURC", 1]]
    promoted = watch.promote(jobs, current)
    assert promoted[:10] == jobs[:10] and sorted(promoted) == sorted(jobs)
    assert promoted[10] == ["URCYIN", 1]
    assert h.read_day(tmp_path / "movements", DAY) == before


def tv_morning(tmp_path, **changes):
    reports = {p: checkpoint(n, p, hour)["departures"][p] for p, n, hour in (
        ("XIYLXA", "TV9828", 20), ("LXACTU", "TV9794", 22))}
    previous = dict(day=DAY, late=["BPXCTU", "CTUBPX", "CKGLXA", *reports],
                    pending=[], failed=[], departures=reports)
    previous.update(changes)
    checks = [("airline_tv", d, fn, [leg(d, fn, a, b)])
              for d in ("2026-12-30", DAY)
              for fn, a, b in (("TV9955", "BPX", "CTU"), ("TV9956", "CTU", "BPX"))]
    h.store(tmp_path / "movements", checks, NOW)
    live = watch.start("airline_tv", NOW.date(), tmp_path / "flights",
                       PORTS | {"BPX", "XIY", "CKG"}, previous, 1)
    jobs = watch.promote([[f"TV98{i:02}", 1] for i in range(18)], live)
    return dict(today_watch=live, cursor=10, attempts=0, jobs=jobs)


def test_tv_morning_reuses_only_complete_directions_and_preserves_history(tmp_path):
    state = tv_morning(tmp_path)
    before = list(state["jobs"])
    live = state["today_watch"]
    records = h.read_day(tmp_path / "movements", DAY)
    pending = list(live["pending"])
    watch.prioritize_tv_departures("airline_tv", NOW.replace(hour=3), tmp_path / "flights", state)
    assert live["follow"] == ["LXACTU", "CKGLXA", "XIYLXA", "BPXCTU", "CTUBPX"]
    assert state["jobs"][10:15] == [[p, 1] for p in live["follow"]]
    assert state["jobs"][:10] == before[:10] and state["jobs"][15:] == before[15:]
    assert sorted(state["jobs"]) == sorted(before)
    assert live["used"] == 1 and live["pending"] == pending
    assert h.read_day(tmp_path / "movements", DAY) == records


@pytest.mark.parametrize("case", ["early", "late", "retry", "started", "pinned", "moved",
                                  "done", "missing", "damaged", "untrusted", "other"])
def test_tv_morning_protects_incomplete_checks_and_retries(tmp_path, case):
    options = dict(failed=["CTUBPX"], pending=[[1200, "BPXCTU"]]) if case == "pinned" else {}
    state = tv_morning(tmp_path, **options)
    live = state["today_watch"]
    if case == "retry":
        state["attempts"] = 1
    if case == "started":
        state["cursor"] += 1
    if case == "moved":
        state["jobs"][10] = ["TV9900", 1]
    if case == "done":
        checks = [("airline_tv", DAY, fn, [leg(DAY, fn, pair[:3], pair[3:])])
                  for pair, entries in live["previous_departures"].items() for fn, _, _ in entries]
        h.store(tmp_path / "movements", checks, NOW)
    if case == "missing":
        h.store(tmp_path / "movements", [
            ("airline_tv", "2026-12-30", n, [leg("2026-12-30", n, a, b)])
            for n, a, b in (("TV9845", "BPX", "CTU"), ("TV9846", "CTU", "BPX"))], NOW)
    if case == "damaged":
        (tmp_path / "movements" / (DAY + ".json")).write_text("{")
    if case == "untrusted":
        live["previous_departures"] = {"LXACTU": [None, ["TV9794", "?", "?"]],
                                       "XIYLXA": checkpoint("CZ6820")["departures"]["AKUURC"]}
    before = json.dumps(state, sort_keys=True)
    source = "airline_cz" if case == "other" else "airline_tv"
    at = NOW.replace(hour={"early": 1, "late": 6}.get(case, 3))
    watch.prioritize_tv_departures(source, at, tmp_path / "flights", state)
    assert json.dumps(state, sort_keys=True) == before


def test_prioritizing_late_cz_preserves_retries_and_requires_a_repeated_missing_number():
    follow = ["AKUURC", "URCYIN"]
    flights = {"AKUURC": {"CZ6870": {DAY: 1280, "2026-12-30": 1280}},
               "URCYIN": {"CZ6972": {"2026-12-30": 1485, "2026-12-29": 1380}}}
    def ordered(**changes):
        previous = dict(day=DAY, late=follow, failed=[], pending=[])
        previous.update(changes)
        return watch._late_cz_first(follow, flights, DAY, previous)
    assert ordered() == follow[::-1]
    assert ordered(failed=["AKUURC"]) == follow
    assert ordered(pending=[[1400, "AKUURC"]]) == follow
    assert ordered(departures=checkpoint()["departures"]) == follow
    assert ordered(departures=["broken"]) == follow
    flights["AKUURC"]["CZ9999"] = {"2026-12-29": 900}
    assert ordered() == follow
    del flights["AKUURC"]["CZ9999"]
    flights["URCYIN"]["CZ6972"][DAY] = 1420
    assert ordered() == follow
    flights["URCYIN"] = {"CZ6972": {"2026-12-30": 1485}, "CZ6695": {"2026-12-29": 1380}}
    assert ordered() == follow
    flights["URCYIN"]["CZ6972"]["2026-12-29"] = 1379
    assert ordered() == follow
