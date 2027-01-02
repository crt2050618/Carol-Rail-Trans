"""The airline supplies the leg, the named observation supplies the aircraft."""
import asyncio
import dataclasses
from datetime import datetime, timedelta
import json

import httpx
import pytest

from backend import movement_history as history
from backend.flight_legs import apply_evidence, observed, PENDING
from backend.services.cloud_git import save_rows
import western_feed as west
import western_tracks as tracks
import western_watch as watch


BJT = west.BJT
DAY = "2026-12-29"
NOW = datetime(2026, 12, 29, 11, 12, tzinfo=BJT)
LEG = west.Leg("airline_tv", "TV9823", "CTU", "LXA", NOW.replace(hour=7, minute=30),
               NOW.replace(hour=7, minute=42), NOW.replace(hour=10, minute=10))
POSITIONS = {"CTU": (30.58, 103.95, 1625), "LXA": (29.30, 90.91, 11713)}
APS = set(POSITIONS)
TAILS = {"B-1234": ("A319", "780123"), "B-1235": ("A19N", "781234")}
POINT = dict(cs="TBA9823", feed="airplanes.live", hx="780123", t="A319", r="B-1234",
             ts=int(LEG.departed.timestamp()) + 700, kind="adsb_icao", x=103.1, y=30.6,
             speed=324, h=18300, nic=8)
ITEM = dict(OperatingAirline={"Code": "TV"}, FlightNumber=LEG.number,
            DepartureAirport={"LocationCode": "CTU"}, ArrivalAirport={"LocationCode": "LXA"},
            DepartureDateTime={"Scheduled": DAY+" 07:30", "Actual": DAY+" 07:42"},
            ArrivalDateTime={"Actual": DAY+" 10:10"})
CHECK = (LEG.source, DAY, "CTULXA", [west.receipt(LEG)])


def test_today_does_not_confirm_an_empty_search_or_future_leg(tmp_path):
    store = tmp_path / "movements"
    history.store(store, [CHECK, (*CHECK[:3], [])], LEG.departed)
    assert not (store / (DAY + ".json")).exists()
    history.store(store, [CHECK, CHECK], NOW)
    before = (store / (DAY + ".json")).read_bytes()
    history.store(store, [CHECK], NOW)
    assert before == (store / (DAY + ".json")).read_bytes()
    pending = history.local_pending([store], LEG.number, DAY, DAY, ())
    assert pending == [[DAY, "CTU", "LXA", "07:42", "10:10"]]
    assert not history.local_pending([store], LEG.number, DAY, DAY, {(DAY, "CTU", "LXA")})


@pytest.mark.parametrize("source,count", [("airline_cz", 43), ("airline_tv", 57)])
@pytest.mark.parametrize("interval", [10, 15, 20])
def test_same_day_budget_over_restarts_and_delays(source, count, interval, tmp_path, monkeypatch):
    pairs = {v[:6] for v in watch.PAIRS[source].split()}
    airports = {code for pair in pairs for code in (pair[:3], pair[3:])}
    # Exercise a fully populated optional plan across JSON restarts.
    source_days = {str(NOW.date() - timedelta(days=k)): [730] for k in (1, 2)}
    monkeypatch.setattr(watch, "_recent", lambda *_: {p: source_days for p in pairs})
    calls = []
    async def mock(client, carrier, query, service_day):
        calls.append((query, service_day))
        return []
    async def skip(*_):
        pass
    monkeypatch.setattr(west, "request_status", mock)
    monkeypatch.setattr(asyncio, "sleep", skip)
    async def day():
        state = dict(day=DAY, cursor=0, jobs=[["TV9898", 1]] * 144,
                     overnight={"day": DAY, "cursor": 4, "requests": 5})
        for minute in range(123, 1440, interval):
            state = json.loads(json.dumps(state))
            state.update(checked=0, received=0)
            now = NOW.replace(hour=minute//60, minute=minute%60)
            events = []
            await west.collect(None, source, state, now, tmp_path, None, airports, TAILS, events)
            assert not events and state["checked"] <= 2
            state.pop("checks", None)
        return state
    state = asyncio.run(day())
    assert len(pairs) == count
    assert len(state["today_watch"]["checkpoints"]) == 8
    assert {q for q, d in calls if d == DAY} == pairs
    assert len(calls) + 5 == state["today_watch"]["used"] <= 144
    assert state["cursor"] == sum(d != DAY for q, d in calls)
    assert state["cursor"] > 30


def test_delay_after_midnight_and_dropped_poll_are_rechecked(tmp_path):
    old = watch.start("airline_tv", NOW.date(), tmp_path, APS, {}, 0)
    watch.record(old, NOW, "CTULXA", 2)
    late = NOW.replace(hour=23, minute=50)
    watch.record(old, late, "CTULXA", None)
    daily = watch.start("airline_tv", NOW.date() + timedelta(days=1), tmp_path, APS, old, 0)
    plan = watch.promote([["TV9867", 1], ["CTULXA", 1]], daily)
    # The reverse direction had no poll at all. Both get their own retry.
    assert daily["follow"] == ["CTULXA", "LXACTU"]
    assert plan.count(["CTULXA", 1]) == 1
    later = dict(ITEM, ArrivalDateTime={"Actual": ""})
    assert watch.pending_times("airline_tv", [{"FlightLegInfo": [ITEM, later]}], "CTULXA", DAY)
    assert not watch.pending_times("airline_tv", [{"FlightLegInfo": [ITEM]}], "CTULXA", DAY)
    raw = dict(depArp="URC", arvArp="KHG", schDepDt=DAY + " 23:18", fltSts="AIR")
    assert watch.pending_times("airline_cz", [raw], "URCKHG", DAY)
    assert not watch.pending_times("airline_cz", [dict(raw, fltSts="CNL")], "URCKHG", DAY)


def test_last_delayed_arrival_is_revisited_before_midnight(tmp_path):
    state = watch.start("airline_tv", NOW.date(), tmp_path, APS, {}, 0)
    state["pending"] = [entry for entry in state["pending"] if entry[1] == "CTULXA"]
    now = NOW.replace(hour=22, minute=44)
    late = dict(ITEM, ArrivalDateTime={"Scheduled": DAY + " 22:15", "Estimated": DAY + " 23:10"})
    clocks = watch.pending_times("airline_tv", [{"FlightLegInfo": [ITEM, late]}], "CTULXA", DAY)
    assert clocks == [DAY + " 23:10"]
    watch.record(state, now, "CTULXA", 1, bool(clocks))
    watch.follow_delays(state, now, "CTULXA", clocks)
    watch.follow_delays(state, now, "CTULXA", clocks)
    assert state["pending"] == [[23*60+30, "CTULXA"]]
    assert state["late"] == ["CTULXA"]
    assert not watch.due(state, now)
    assert watch.due(state, now.replace(hour=23, minute=30)) == ["CTULXA"]


def test_recheck_uses_no_schedule_as_aircraft_or_additional_budget(tmp_path):
    state = watch.start("airline_cz", NOW.date(), tmp_path, {"URC", "KHG"}, {}, 0)
    state["pending"] = [entry for entry in state["pending"] if entry[1] == "URCKHG"]
    raw = dict(depArp="URC", arvArp="KHG", schDepDt=DAY + " 08:10", fltSts="AIR",
               latestArvDt=DAY + " 13:10", schArvDt=DAY + " 10:25", fltNr="CZ6805", ocFltNr="CZ6805")
    later = dict(raw, latestArvDt="2026-12-30 00:15")
    share = dict(raw, ocFltNr="SC4991")
    payload = [raw, later, share, dict(raw, fltSts="CNL")]
    clocks = watch.pending_times("airline_cz", payload, "URCKHG", DAY)
    assert clocks == [DAY + " 13:10", "2026-12-30 00:15"]
    assert west.parse("airline_cz", payload, "URCKHG", DAY, {"URC", "KHG"}, NOW) == []
    watch.record(state, NOW, "URCKHG", 0, True)
    final = list(state["pending"])
    assert final and final[0][1] == "URCKHG"
    state["used"] = 144 - len(final)
    watch.follow_delays(state, NOW, "URCKHG", clocks)
    assert state["pending"] == final
    state["used"] -= 1
    watch.follow_delays(state, NOW, "URCKHG", [None, 42, "", clocks[-1]])
    assert state["pending"] == final
    watch.follow_delays(state, NOW, "URCKHG", clocks)
    assert state["pending"] == [[13*60 + 30, "URCKHG"], *final]
    assert state["used"] + len(state["pending"]) == 144


def test_busy_arrivals_add_polls_only_from_two_prior_dates(tmp_path, monkeypatch):
    monkeypatch.setitem(watch.PAIRS, LEG.source, "CTULXA/1020/2240")
    directory = tmp_path / "flights"
    store = tmp_path / "movements"
    store.mkdir()
    today = datetime(2027, 1, 1, tzinfo=BJT).date()

    def save(age):
        day = str(today - timedelta(days=age))
        rows = {(fn, "CTU", "LXA", day+"T11:20:00+08:00", day+"T11:31:00+08:00",
                 day+"T13:45:00+08:00", "", "") for fn in ("TV9823", "TV9882")}
        # Flights from a different operator, or landing after midnight,
        # must not turn into an extra daytime check.
        rows.add(("CZ1234", "CTU", "LXA", day+"T15:00:00+08:00", day+"T15:10:00+08:00",
                  day+"T17:09:00+08:00", "", ""))
        rows.add(("TV9878", "CTU", "LXA", day+"T22:04:00+08:00", day+"T22:20:00+08:00",
                  str(today - timedelta(days=age-1))+"T00:12:00+08:00", "", ""))
        history.write_day(store, day, set(), rows)

    def start(used=0):
        return watch.start(LEG.source, today, directory, APS, {}, used)
    save(0)
    save(1)
    save(8)
    initial = [[620, "CTULXA"], [1360, "CTULXA"]]
    assert start()["pending"] == initial
    save(2)
    before = {p: p.read_bytes() for p in store.glob("*.json")}
    live = start()
    assert live["checkpoints"] == [[840, "CTULXA"]]
    assert live["pending"] == sorted(initial + live["checkpoints"])
    assert live["total"] == 1 and not live["checked"] and not live["received"]
    assert start(100)["pending"] == initial  # leave room for priority history and delays
    assert {p: p.read_bytes() for p in store.glob("*.json")} == before


def test_early_visit_fills_a_gap_without_removing_the_evening_visit(tmp_path, monkeypatch):
    # Day 1 has an 11:26 arrival, day 2 a 12:48 arrival. Both have evening service.
    recent = {"URCLHW": {"2026-12-26": [686, 1178], "2026-12-28": [768, 1185]}}
    pending = [[1210, "URCLHW"]]
    assert watch._checkpoints(recent, pending, 1, long_gaps=True) == [[790, "URCLHW"]]
    assert not watch._checkpoints(recent, [[900, "URCLHW"]], 1, long_gaps=True)
    assert not watch._checkpoints({"URCLHW": {"d1": [686], "d2": [768]}}, pending, 1, long_gaps=True)
    assert not watch._checkpoints({"URCLHW": {"d1": [686, 768, 1178]}}, pending, 1, long_gaps=True)
    source = "airline_cz"
    airports = {"URC", "LHW"}
    # Give the eight standard checkpoints higher-scoring, separate directions.
    crowded = {p: {"d1": [650, 680], "d2": [665, 670]} for p in
               "URCKHG KHGURC URCHTN HTNURC URCAKU AKUURC URCYIN YINURC".split()}
    crowded.update(recent)
    monkeypatch.setattr(watch, "_recent", lambda *_: crowded)
    monkeypatch.setattr(watch, "_windows", lambda *_: [(p, [1210], False) for p in crowded])
    plan = watch.start(source, NOW.date(), tmp_path, airports, {}, 0)
    assert len(plan["checkpoints"]) == 8 and plan["earlier"] == [[790, "URCLHW"]]
    assert plan["pending"] == sorted([[1210, p] for p in crowded] + plan["checkpoints"])
    # Prior history and delay retries always have priority.
    assert "earlier" not in watch.start(source, NOW.date(), tmp_path, airports, {}, 77)
    plan = json.loads(json.dumps(plan))
    plan["pending"] = pending.copy()
    assert watch.due(plan, NOW.replace(hour=13, minute=9)) == []
    assert watch.due(plan, NOW.replace(hour=13, minute=10)) == ["URCLHW"]
    plan["used"] += 1
    watch.record(plan, NOW.replace(hour=13, minute=10), "URCLHW", 0)
    assert not plan["earlier"] and plan["received"] == 0 and plan["pending"] == pending
    assert not watch.due(plan, NOW.replace(hour=13, minute=20))
    assert watch.due(plan, NOW.replace(hour=20, minute=10)) == ["URCLHW"]


def test_skip_optional_visit_under_pressure_or_near_another_check():
    now = NOW.replace(hour=13, minute=20)
    q = dict(day=DAY, source="airline_cz", earlier=[[790, "URCLHW"]], used=72,
             pending=[[1210, "URCLHW"]], checked=[], failed=[], received=0)
    assert watch.due(dict(q, used=143), now) == []
    assert watch.due(q, now.replace(hour=14)) == []
    assert watch.due(q, now + timedelta(days=1)) == []
    assert watch.due(dict(q, pending=[[810, "URCLHW"], *q["pending"]]), now) == []
    assert watch.due(dict(q, pending=[[770, "URCKHG"], [790, "CTUURC"], *q["pending"]]), now) == [
        "URCKHG", "CTUURC"]
    assert watch.due(dict(q, pending=[[770, "URCKHG"], *q["pending"]]), now) == ["URCKHG", "URCLHW"]
    watch.record(q, now.replace(hour=12, minute=55), "URCLHW", 1)
    assert not q["earlier"] and not watch.due(q, now)


def test_earlier_budget_never_blocks_yesterday_and_expires():
    # One spare check after reserving pending work, eight delayed-arrival checks,
    # two airborne and two evening retries, plus four regular searches.
    q = dict(day=DAY, source="airline_cz", earlier=[[790, "URCLHW"]], used=126,
             pending=[[1210, "URCLHW"]], checked=[], failed=[])
    assert watch.history_room(q, NOW) == 0
    assert watch.history_room(q, NOW.replace(hour=14)) > 0
    assert watch.history_room(q, NOW + timedelta(days=1)) > 0
    q["gap_review"] = {"selected": ["CZ6801"], "checked": []}
    assert watch.history_room(q, NOW) > 0
    assert watch.due(q, NOW.replace(hour=13, minute=20)) == []
    q["gap_review"]["checked"].append("CZ6801")
    assert watch.due(q, NOW.replace(hour=13, minute=20)) == ["URCLHW"]


def test_standby_requires_recurring_arrivals_between_two_existing_checks():
    slots = [[570, "AKUURC"], [1380, "AKUURC"]]
    recent = {"AKUURC": {"d1": [695, 1104], "d2": [703, 1094]}}
    assert watch._standby(recent, slots, []) == [730, "AKUURC"]
    assert not watch._standby(recent, slots, [[720, "AKUURC"]])
    assert not watch._standby(recent, slots[1:], [])
    assert not watch._standby({"AKUURC": {"d1": [695, 703, 1104]}}, slots, [])


def test_rollover_keeps_standby_outside_the_poll_and_retry_budgets(tmp_path, monkeypatch):
    crowded = {p: {"d1": [650, 680], "d2": [665, 670]} for p in
               "URCKHG KHGURC URCHTN HTNURC URCLHW LHWURC URCYIN YINURC".split()}
    crowded["URCAKU"] = {"d1": [988, 1270], "d2": [992, 1275], "d3": [991, 1270]}
    crowded["AKUURC"] = {"d1": [695, 1104], "d2": [703, 1094]}
    monkeypatch.setattr(watch, "_recent", lambda *_: crowded)
    monkeypatch.setattr(watch, "_windows", lambda *_: [
        (p, [570, 1380] if p == "AKUURC" else [1300], False) for p in crowded])
    q = watch.start("airline_cz", NOW.date(), tmp_path, APS, {}, 74)
    assert len(q["pending"]) == 19 and len(q["checkpoints"]) == 8
    assert q["earlier"] == [[1010, "URCAKU"]] and q["standby"] == [730, "AKUURC"]
    assert q["standby"] not in q["pending"]
    assert "standby" not in watch.start("airline_cz", NOW.date(), tmp_path, APS, {}, 75)


def test_overlapping_optional_check_can_cover_a_long_gap_once():
    # Jan 2. A delayed flight check at 16:30 already covers the 16:50 slot.
    q = dict(day=DAY, source="airline_cz", earlier=[[1010, "URCAKU"], [1130, "URCKHG"]],
             standby=[730, "AKUURC"], used=60, checked=["AKUURC", "URCAKU"],
             failed=[], received=3, pending=[[1125, "AKUURC"], [1300, "URCAKU"], [1380, "URCKHG"]])
    watch.follow_delays(q, NOW, "URCAKU", [DAY+"T16:10:00"])
    assert q["pending"] == [[990, "URCAKU"], [1125, "AKUURC"], [1300, "URCAKU"], [1380, "URCKHG"]]
    assert q["earlier"] == [[730, "AKUURC"], [1130, "URCKHG"]]
    assert "standby" not in q and q["used"] == 60 and q["received"] == 3
    q = json.loads(json.dumps(q))
    now = NOW.replace(hour=12, minute=15)
    assert watch.due(q, now) == ["AKUURC"]
    assert not watch.due(dict(q, used=140), now)
    assert watch.due(dict(q, pending=[[700, "URCLHW"], [702, "LHWURC"], *q["pending"]]), now) == [
        "URCLHW", "LHWURC"]
    watch.record(q, now, "AKUURC", 0)
    assert not watch.due(q, now)
    assert q["received"] == 3 and watch.due(q, now.replace(hour=16, minute=35)) == ["URCAKU"]


@pytest.mark.parametrize("change", [
    {"standby": None}, {"standby": [730]}, {"standby": ["730", "AKUURC"]},
    {"standby": [660, "AKUURC"]}, {"day": "2026-12-28"},
    {"checked": []}, {"pending": [[840, "AKUURC"], [1300, "URCAKU"]]},
    {"earlier": [[1060, "URCAKU"]]}, {"earlier": [[940, "URCAKU"]]},
    {"standby": [1030, "AKUURC"], "pending": [[1240, "AKUURC"], [1300, "URCAKU"]]},
    {"source": "airline_3u"}, {"standby": [730, "URCAKU"]},
])
def test_no_standby_when_it_could_displace_a_real_visit(change):
    q = dict(day=DAY, source="airline_cz", earlier=[[1010, "URCAKU"]],
             standby=[730, "AKUURC"], used=60, checked=["AKUURC", "URCAKU"],
             pending=[[1125, "AKUURC"], [1300, "URCAKU"]])
    q.update(change)
    original = [entry.copy() for entry in q["earlier"]]
    watch.follow_delays(q, NOW, "URCAKU", [DAY+"T16:10:00"])
    assert q["earlier"] == original


def test_last_two_retries_are_available_after_final_poll_and_budget_errors(tmp_path):
    state = watch.start(LEG.source, NOW.date(), tmp_path, APS, {}, 0)
    state.update(pending=[[1360, "CTULXA"]],
                 revisits=["XNNCTU", "MIGLXA", "LZOLXA", "XNNLXA", "LXACTU", "BPXCTU"])
    watch.follow_delays(state, NOW, "CTULXA", [DAY+" 13:00"])
    assert state["pending"] == [[1360, "CTULXA"]]
    state["revisits"][0] = "CTULXA"
    late = NOW.replace(hour=22, minute=45)
    watch.record(state, late, "CTULXA", 1, True)
    watch.follow_delays(state, late, "CTULXA", [DAY+" 23:01"])
    assert state["pending"] == [[1405, "CTULXA"]]  # allow at least 40 minutes
    watch.record(state, late.replace(hour=23, minute=26), "CTULXA", 1, True)
    watch.follow_delays(state, late.replace(hour=23, minute=26), "CTULXA", [DAY+" 23:36"])
    assert not state["pending"]
    state.update(used=143, pending=[[1350, "CTULXA"], [1380, "LXACTU"]])
    watch.record(state, late, "CTULXA", None)
    assert state["pending"] == [[1380, "LXACTU"]] and "CTULXA" in state["failed"]
    tomorrow = watch.start(LEG.source, NOW.date()+timedelta(days=1), tmp_path, APS, state, 0)
    assert set(tomorrow["follow"]) == {"CTULXA", "LXACTU"}


def test_yesterday_review_rotates_gaps_without_displacing_late_checks(tmp_path, monkeypatch):
    import copy

    monkeypatch.setitem(watch.PAIRS, LEG.source,
                        "CTULXA/1020 LXACTU/1140 XNNCTU/1100 YUSXNN/0940 LXAMIG/0910")
    airports = APS | {"YUS", "XNN", "MIG"}
    directory = tmp_path / "flights"
    directory.mkdir()
    (tmp_path / "movements").mkdir()

    def write(age, routes):
        day = str(NOW.date() - timedelta(days=age))
        entries = {(n, a, b, day+"T08:00:00+08:00", day+"T08:05:00+08:00",
                    day+"T09:15:00+08:00", "", "") for n, a, b in routes}
        history.write_day(tmp_path / "movements", day, set(), entries)
    known = ("TV9823", "CTU", "LXA")
    inbound = ("TV9868", "YUS", "XNN")
    outbound = ("TV9868", "XNN", "CTU")
    write(1, [known])
    write(2, [known, inbound, outbound, ("TV9844", "LXA", "CTU"), ("TV9957", "LXA", "CTU")])
    write(3, [known, inbound, outbound, ("TV9844", "LXA", "CTU"), ("TV9957", "LXA", "CTU")])
    # Once-a-week operation, not evidence of yesterday's flight.
    write(8, [("TV9917", "LXA", "MIG")])
    prefix = [[f"TV{9600+i}", 1] for i in range(12)]
    jobs = prefix + [["TV9868", 1], ["TV9868", 2], ["TV9917", 1]]
    w = watch.start(LEG.source, NOW.date(), directory, airports, {}, 0)
    w["follow"] = ["NAOLXA", "XNNLXA"]
    state = dict(today_watch=w, cursor=2, jobs=jobs)
    before = {p:p.read_bytes() for p in (tmp_path / "movements").glob("*.json")}
    watch.review_gaps(LEG.source, NOW.date(), directory, airports, state)
    assert state["cursor"] == 2 and state["jobs"][:12] == prefix
    assert state["jobs"][12:] == [["TV9868", 1], ["LXACTU", 1], ["TV9917", 1], ["TV9868", 2]]
    assert w["gap_review"]["selected"] == ["TV9868", "LXACTU", "TV9917"]
    assert {p:p.read_bytes() for p in (tmp_path / "movements").glob("*.json")} == before
    watch.record_gap(w, "TV9868", DAY, [LEG])
    watch.record_gap(w, "TV9917", "2026-12-28", [])
    watch.record_gap(w, "TV9917", "2026-12-28", [])
    assert w["gap_review"]["checked"] == ["TV9917"] and w["gap_review"]["returned"] == 0
    replay = copy.deepcopy(state)
    watch.review_gaps(LEG.source, NOW.date(), directory, airports, state)
    assert state == replay

    # A hot deploy must not requery a number, interrupt a retry or drop earlier searches.
    w = watch.start(LEG.source, NOW.date(), directory, airports, {}, 14)
    late = dict(today_watch=w, cursor=13, attempts=1, jobs=jobs)
    watch.review_gaps(LEG.source, NOW.date(), directory, airports, late)
    assert late["jobs"][:14] == jobs[:14] and late["attempts"] == 1
    assert "TV9868" not in w["gap_review"]["selected"]
    assert late["jobs"].count(["TV9868", 1]) == 1

    w = watch.start(LEG.source, NOW.date(), directory, airports, {}, 142)
    saturated = dict(today_watch=w, cursor=13, jobs=jobs)
    watch.review_gaps(LEG.source, NOW.date(), directory, airports, saturated)
    assert saturated["jobs"] == jobs and not w["gap_review"]["selected"]


def test_broken_day_does_not_create_recovery_jobs(tmp_path):
    directory = tmp_path / "movements"
    directory.mkdir()
    (directory / "2026-12-28.json").write_text("broken")
    state = dict(today_watch={}, cursor=0, jobs=[["TV9873", 1]])
    watch.review_gaps(LEG.source, NOW.date(), tmp_path / "flights", APS, state)
    assert state == dict(today_watch={}, cursor=0, jobs=[["TV9873", 1]])


def test_live_poll_failure_preserves_cursor_and_retries(tmp_path, monkeypatch):
    monkeypatch.setitem(watch.PAIRS, LEG.source, "CTULXA/1020/2240")
    state = dict(day=DAY, cursor=1, jobs=[["TV9867", 1]], received=0, checked=0)
    events = []
    async def lookup(client, source, query, day):
        assert (query, day) == ("CTULXA", DAY)
        if not state["today_watch"]["checked"] and state["today_watch"]["used"] == 2:
            raise ValueError("temporary")
        return [{"FlightLegInfo": [ITEM, dict(ITEM, FlightNumber="TV1234", ArrivalDateTime={})]}]
    monkeypatch.setattr(west, "request_status", lookup)
    def poll(now):
        asyncio.run(west.collect(None, LEG.source, state, now, tmp_path, None, APS, TAILS, events))
    with pytest.raises(ValueError):
        poll(NOW)
    assert state["cursor"] == 1 and not state.get("checks")
    poll(NOW.replace(hour=23))
    assert not events and state["cursor"] == 1 and state["checked"] == 1
    assert state["checks"] == [CHECK]
    assert state["today_watch"]["checked"] == ["CTULXA"] and state["today_watch"]["late"] == ["CTULXA"]
    assert state["untyped"][0][:4] == [DAY, LEG.number, LEG.origin, LEG.destination]


def test_explicit_cancellation_is_transient_and_never_a_movement(tmp_path):
    row = dict(fltNr="CZ6803", ocFltNr="CZ6803", fltSts="CNL", schDepDt=DAY+" 18:30",
               depArp="URC", arvArp="KHG", actDepArp="URC", actArvArp="KHG")
    live = {"day": DAY}
    f = {"movement_feed": {"airline_cz": {"today_watch": live}}, "last_run_bjt": NOW.isoformat()}
    sample = [DAY, "URC", "KHG", "18:30", "11:12"]
    assert not west.parse("airline_cz", [row], "URCKHG", DAY, {"URC", "KHG"}, NOW)
    assert not west.note_departures(live, "airline_cz", [row, row], "URCKHG", NOW)
    assert not history.departures(f, NOW, set())
    assert history.cancellations(f, NOW, set(), {}) == {"CZ6803": [sample]}
    assert not history.cancellations(f, NOW, {("CZ6803", "URC")}, {})
    assert not history.cancellations(f, NOW, set(), {"CZ6803": [[DAY,"URC","KHG","09:00","10:00"]]})
    for when in (NOW-timedelta(minutes=1), NOW+timedelta(hours=6), NOW+timedelta(days=1)):
        assert not history.cancellations(f, when, set(), {})
    roots = [tmp_path / "movements", tmp_path / "mirror" / "movements"]
    (tmp_path / "latest_status.json").write_text(json.dumps(f))
    assert history.local_notices(roots, "CZ6803", NOW, [], set()) == ([], [sample])
    assert history.local_notices(roots, "CZ6803", NOW, [], {("CZ6803","URC")}) == ([], [])
    assert history.local_notices(roots, "CZ6803", NOW, [[DAY,"URC","KHG","09:00","11:00"]], set()) == ([], [])
    west.note_departures(live, "airline_cz", [], "KHGURC", NOW)
    assert history.cancellations(f, NOW, set(), {})
    west.note_departures(live, "airline_cz", [], "URCKHG", NOW)
    assert not history.cancellations(f, NOW, set(), {})
    (tmp_path / "mirror").mkdir()
    later = NOW+timedelta(minutes=1)
    (tmp_path / "mirror" / "latest_status.json").write_text(json.dumps(dict(f, last_run_bjt=later.isoformat())))
    assert history.local_notices(roots, "CZ6803", later, [], set()) == ([], [])
    assert not (tmp_path / "movements").exists()


def test_no_cancellation_inferred_from_missing_clocks_other_sources_or_conflicts():
    row = dict(fltNr="CZ6803", ocFltNr="CZ6803", fltSts="CNL", schDepDt=DAY+" 08:00",
               depArp="URC", arvArp="KHG", actDepArp="URC", actArvArp="KHG")
    live = {"day": DAY}
    for change in (dict(fltSts="OFF"), dict(fltSts="??"), dict(ocFltNr="3U1234"), dict(transArp="AKU"),
                   dict(actDepDt=DAY+" 08:01"), dict(actArvDt=DAY+" 10:00"), dict(actDepArp="AKU"),
                   dict(soflSeqNr="123_456"), dict(schDepDt=""), dict(actArvArp="YIN"),
                   dict(schDepDt="2026-12-28 08:00")):
        other = dict(row, **change)
        for rows in ([other], [row, other], [other, row]):
            west.note_departures(live, "airline_cz", rows, "URCKHG", NOW)
            assert not live.get("cancellations")
    west.note_departures(live, "airline_cz", [row, dict(row, schDepDt=DAY+" 09:01")], "URCKHG", NOW)
    west.note_departures(live, "airline_cz", [row], "KHGURC", NOW)
    west.note_departures(live, "airline_tv", [{"FlightLegInfo": [row]}], "URCKHG", NOW)
    assert not live.get("cancellations")


def test_only_real_departures_are_transient_and_expire_before_rollover(tmp_path):
    raw = dict(depArp="URC", arvArp="KHG", actDepArp="URC", actArvArp="KHG",
               schDepDt=DAY+" 10:00", actDepDt=DAY+" 10:04", fltSts="AIR",
               fltNr="CZ6805", ocFltNr="CZ6805")
    live = {"day": DAY}
    f = {"movement_feed": {"airline_cz": {"today_watch": live}}, "last_run_bjt": NOW.isoformat()}
    expected = {"CZ6805": [[DAY, "URC", "KHG", "10:04", "11:12"]]}
    poll = lambda rows: west.note_departures(live, "airline_cz", rows, "URCKHG", NOW)
    poll([raw, raw])
    assert history.departures(f, NOW, set()) == expected
    assert not history.departures(f, NOW, {("CZ6805","URC")})
    assert not history.departures(f, NOW.replace(hour=16, minute=4), set())
    assert not history.departures(f, NOW+timedelta(days=1), set())
    assert not history.departures(f, NOW-timedelta(minutes=1), set())
    roots = [tmp_path / "movements", tmp_path / "mirror" / "movements"]
    (tmp_path / "latest_status.json").write_text(json.dumps(f))
    assert history.local_departures(roots, "CZ6805", NOW, []) == expected["CZ6805"]
    assert not history.local_departures(roots, "CZ6805", NOW, [[DAY, "URC", "KHG", "10:04", "11:09"]])
    (tmp_path / "mirror").mkdir()
    (tmp_path / "mirror" / "latest_status.json").write_text(json.dumps({
        "last_run_bjt": (NOW+timedelta(minutes=1)).isoformat(), "movement_feed": {}}))
    assert not history.local_departures(roots, "CZ6805", NOW+timedelta(minutes=3), [])
    for bad in (dict(fltSts="CNL"), dict(actDepDt=""), dict(actArvDt=DAY+" 11:08"),
                dict(transArp="AKU"), dict(ocFltNr="SC6805"), dict(actArvArp="AKU"),
                dict(actDepDt=DAY+" 11:13"), dict(actDepArp="HET"), dict(fltSts="ONN")):
        poll([raw])
        poll([dict(raw, **bad)])
        assert not history.departures(f, NOW, set())
    poll([raw, dict(raw, actDepDt=DAY+" 10:18")])
    assert not history.departures(f, NOW, set())
    assert not (tmp_path / "movements").exists()


def test_tv_poll_reports_actual_takeoff_without_creating_a_landing(tmp_path, monkeypatch):
    monkeypatch.setitem(watch.PAIRS, LEG.source, "CTULXA/1020/2240")
    state = dict(day=DAY, cursor=0, jobs=[["TV9867", 1]], received=0, checked=0)
    moving = dict(ITEM, ArrivalDateTime={"Estimated": DAY+" 12:05", "Actual": ""})
    async def lookup(*args):
        return [{"FlightLegInfo": [moving]}]
    monkeypatch.setattr(west, "request_status", lookup)
    events = []
    asyncio.run(west.collect(None, LEG.source, state, NOW, tmp_path, None, APS, TAILS, events))
    feed = {"movement_feed": {LEG.source: state}}
    assert not events and not state["received"] and not state["untyped"]
    assert all(not check[-1] for check in state.get("checks", []))
    assert history.departures(feed, NOW, set()) == {LEG.number: [[DAY,"CTU","LXA","07:42","11:12"]]}
    for bad in (dict(OperatingAirline={"Code":"CZ"}), dict(FlightStatus="取消"),
                dict(StopAirport="BPX"), dict(DepartureDateTime={"Scheduled": DAY+" 07:30"}),
                dict(ArrivalDateTime={"Actual": DAY+" 11:09"})):
        west.note_departures(state["today_watch"], LEG.source,
                             [{"FlightLegInfo": [dict(moving, **bad)]}], "CTULXA", NOW)
        assert not history.departures(feed, NOW, set())


def test_only_public_flight_ids_and_exact_utc_window():
    query = tracks.flight_query([LEG, LEG])
    assert "IN ('TBA9823')" in query
    assert "2026-12-28 23:42:00" in query and "2026-12-29 02:10:00" in query
    assert "airplanes.live" in query and "B-1234" not in query
    for fn in ("TV1111' OR 1=1", "CA9999", "TV99", ""):
        with pytest.raises(ValueError):
            tracks.flight_query([dataclasses.replace(LEG, number=fn)])


def match(*points, seen=None):
    return tracks.match([LEG], points, TAILS, POSITIONS, seen or {}, NOW)


def test_western_overview_counts_real_legs_once_and_rebuilds_on_merge(tmp_path):
    from backend.services.cloud_git import refresh_status

    directory = tmp_path / "flights"
    directory.mkdir()
    history.store(tmp_path / "movements", [CHECK, CHECK], NOW)
    live = dict(day=DAY, checked=["CTULXA", "CTULXA", "BADBAD"], failed=["CTUBPX"])
    feeds = {"airline_tv": dict(today_watch=live),
             "airline_cz": dict(today_watch=dict(day="2026-12-28", checked=["URCKHG"]))}
    status = {"movement_feed": feeds}
    event, = match(POINT)
    expected = dict(directions=57, checked=1, failed=1, arrivals=1, identified=0)
    for change in (dict(status=PENDING), dict(source="demo"), dict(actual_aircraft="UNKNOWN"),
                   dict(origin="LXA", destination="CTU"), dict(flight_date="2026-12-28")):
        watch.update_overview(status, directory, DAY, [dict(event, **change)])
        assert status["western_today"]["TV"] == expected
        assert status["western_today"]["CZ"] == dict(directions=43, checked=0, failed=0,
                                                     arrivals=0, identified=0)
    save_rows(directory / (DAY+".json"), [event])
    refresh_status(directory, [status])
    merged = json.loads((tmp_path / "latest_status.json").read_bytes())
    assert merged["western_today"]["TV"] == dict(expected, identified=1)
    watch.update_overview(merged, directory, "2026-12-30", [event])
    assert "western_today" not in merged
    merged.update(western_today=expected, movement_feed={"airline_cz": None})
    watch.update_overview(merged, directory, DAY, [event])
    assert "western_today" not in merged


def test_named_direct_fix_and_no_cross_stop_or_destructive_overwrite():
    onward = dataclasses.replace(LEG, origin="LXA", destination="CTU",
                                  departed=NOW, landed=NOW+timedelta(hours=2))
    event, = tracks.match([LEG, onward], [POINT], TAILS, POSITIONS, {}, NOW + timedelta(hours=3))
    assert (event["flight_no"], event["origin"], event["destination"]) == ("TV9823", "CTU", "LXA")
    assert (event["registration"], event["actual_aircraft"]) == ("B-1234", "A319")
    assert event["registration_archive"] == "adsb.exposed"
    assert event["registration_source"] == "airplanes_live"
    original = observed(LEG.number, DAY, "CTU", "KMG", "A19N", "adsb_lol", NOW,
                        "B-1235", "781234", status=PENDING)
    merged = apply_evidence([original], [event])
    assert original in merged[0]["prior_observations"]
    assert apply_evidence(merged, [event]) == merged
    manual = dict(original, status="landed", source="manual_import")
    assert apply_evidence([manual], [event]) == [manual]
    assert not tracks.unresolved([LEG], [manual])
    assert tracks.unresolved([LEG], [original]) == [LEG]


@pytest.mark.parametrize("override", [
    {"feed": "untrusted"}, {"kind": "mlat"}, {"ts": int(LEG.landed.timestamp())-1},
    {"ts": int(LEG.departed.timestamp())+20}, {"cs": "TBA9824"}, {"cs": "TBA9823A"},
    {"x": 116.2}, {"x": None}, {"y": 23.4}, {"speed": 0}, {"h": 130},
    {"t": "A19N"}, {"hx": "781234"}, {"r": "B-1235"}, {"nic": 0}, {"nic": 22},
])
def test_wrong_sample_is_never_proof(override):
    assert not match(dict(POINT, **override))


def test_conflicting_archive_or_local_tail_blocks_match():
    other = dict(POINT, r="B-1235", hx="781234", t="A19N")
    assert not match(POINT, other)
    seen = dict(registration="B-1235", callsign="TBA9823", icao_hex="781234",
                actual_aircraft="A19N", source="adsb_fi", captured_at=LEG.departed.isoformat())
    assert not match(POINT, seen={LEG.number: [(LEG.departed + timedelta(minutes=4), seen)]})


def test_unreported_position_quality_requires_consistent_independent_motion():
    def fixes(xs):
        return [dict(POINT, nic=0, ts=POINT["ts"] + 30*i, x=x) for i, x in enumerate(xs)]
    assert not match(*fixes([103.1]*6))
    assert not match(*fixes([103.1, 103.18, 103.25]))
    assert not match(*fixes([103.1, 102.0, 101.0]))
    assert match(*fixes([103.1, 103.04, 102.98]))[0]["registration"] == "B-1234"


@pytest.mark.parametrize("body", [b"not-json\n", b'{"cs":"TBA9823","ts":0}', b"[]\n", b"{}\n"])
def test_incomplete_response_aborts_whole_batch(body):
    async def fetch():
        transport = httpx.MockTransport(lambda req: httpx.Response(200, content=body))
        async with httpx.AsyncClient(transport=transport) as client:
            return await tracks.fetch(client, [LEG])
    with pytest.raises(ValueError):
        asyncio.run(fetch())


def test_today_receipt_replay_and_rate_limit(tmp_path, monkeypatch):
    history.store(tmp_path/"movements", [CHECK], NOW)
    folder = tmp_path/"flights"
    state, events, requests = {}, [], []
    async def fetch(client, legs):
        requests.append(legs)
        if len(requests) == 1:
            resp = httpx.Response(429, headers={"Retry-After": "48000"}, request=httpx.Request("POST", tracks.ENDPOINT))
            resp.raise_for_status()
        return [POINT]
    monkeypatch.setattr(tracks, "fetch", fetch)
    def poll(hour):
        asyncio.run(tracks.review(NOW+timedelta(hours=hour), state, folder, [], APS, POSITIONS, TAILS, events))
    poll(0)
    poll(1)
    poll(13)
    assert not events and len(requests) == 1 and state["airplanes_history"]["error"] == "HTTP 429"
    save_rows(folder / (DAY+".json"), [])
    poll(14)
    poll(14)
    poll(15)
    assert len(requests) == 2 and len(events) == 1
    assert state["airplanes_history"]["matched"] == 0
    assert not state["airplanes_history"].get("error")


def test_archive_batches_keep_stopovers_together_and_prioritize_west(tmp_path):
    earlier = dataclasses.replace(LEG, origin="CAN", destination="CTU",
                                  scheduled=NOW.replace(hour=4, minute=20),
                                  departed=NOW.replace(hour=4, minute=25),
                                  landed=NOW.replace(hour=6, minute=45))
    outside = dataclasses.replace(LEG, number="CZ3001", origin="CAN", destination="PEK",
                                  source="airline_cz")
    edge = dataclasses.replace(outside, number="CZ6013", destination="URC")
    checks = [(leg.source, DAY, leg.number, [west.receipt(leg)])
              for leg in (outside, edge, earlier, LEG)]
    history.store(tmp_path / "movements", checks, NOW)
    airports = APS | {"URC", "CAN", "PEK"}
    folder = tmp_path / "flights"
    eligible = tracks.receipts(folder, DAY, airports, NOW)
    assert set(eligible) == {LEG, earlier, edge, outside}
    assert tracks.receipts(folder, DAY, APS, NOW) == [LEG]
    first, second, third = tracks._groups(eligible, 1)
    assert set(first) == {LEG, earlier}
    assert second == [edge] and third == [outside]
    point = dict(POINT, hx="781234", r="B-1235", t="A19N",
                 ts=int(earlier.landed.timestamp())-600, x=104.4, y=30.1)
    positions = dict(POSITIONS, CAN=(23.39, 113.31, 50))
    matched = tracks.match(first, [point, POINT], TAILS, positions, {}, NOW)
    assert {(r["origin"], r["registration"]) for r in matched} == {("CAN", "B-1235"), ("CTU", "B-1234")}
    assert len(tracks.match(first, [POINT], TAILS, positions, {}, NOW)) == 1


def test_pending_only_batch_keeps_both_legs_and_does_not_repeat_after_success(tmp_path):
    known = dataclasses.replace(LEG, number="TV9801")
    next_leg = dataclasses.replace(LEG, origin="LXA", destination="XNN",
                                   scheduled=NOW, departed=NOW + timedelta(minutes=9),
                                   landed=NOW + timedelta(hours=2))
    other = dataclasses.replace(LEG, number="TV9830")
    checks = [(l.source, DAY, l.number, [west.receipt(l)]) for l in (known, LEG, next_leg, other)]
    at = NOW + timedelta(hours=4)
    history.store(tmp_path / "movements", checks, at)
    folder = tmp_path / "flights"
    rows = [observed(known.number, DAY, "CTU", "LXA", "A319", "airline_tv", at, "B-1234")]
    limits = {DAY: 2}
    checked = {}

    def choose():
        return tracks._next(folder, at, APS | {"XNN"}, checked, rows, limits, {})

    k, stamp, legs = choose()
    assert k == DAY and set(legs) == {LEG, next_leg, other}
    checked[k] = stamp
    rows.append(dict(rows[0], flight_no=other.number))
    assert not choose()
    added = dataclasses.replace(LEG, number="TV9850")
    history.store(tmp_path / "movements", [(added.source, DAY, added.number, [west.receipt(added)])], at)
    assert set(choose()[2]) == {LEG, next_leg, added}


def test_delayed_history_slots_fall_back_to_today_and_handle_new_year(tmp_path):
    folder = tmp_path / "flights"
    at = datetime(2027, 1, 1, 13, 15, tzinfo=BJT)
    checks = []
    for age in (0, 1, 2, 3, 14, 15):
        shift = at.date() - NOW.date() - timedelta(days=age)
        leg = dataclasses.replace(LEG, scheduled=LEG.scheduled + shift,
                                  departed=LEG.departed + shift, landed=LEG.landed + shift)
        checks.append((leg.source, leg.day, leg.number, [west.receipt(leg)]))
        save_rows(folder / (leg.day + ".json"), [])
    history.store(tmp_path / "movements", checks, at)
    checked = {}

    def choose(hour):
        return tracks._next(folder, at.replace(hour=hour), APS, checked, [], {}, {})

    assert choose(12)[0] == "2027-01-01"
    for day in ("2026-12-31", "2026-12-30"):
        key, sig, group = choose(13)
        assert key == day and group[0].day == day
        checked[key] = sig
    assert choose(13)[0] == "2027-01-01"
    key, sig, _ = choose(17)
    assert key == "2026-12-18"
    checked[key] = sig
    key, sig, _ = choose(17)
    assert key == "2026-12-29"
    checked[key] = sig
    assert choose(17)[0] == "2027-01-01"
    assert all(sorted(tracks._ages(h)) == list(range(15)) for h in range(24))


def test_large_archive_retries_smaller_groups_without_second_request(tmp_path, monkeypatch):
    another = dataclasses.replace(LEG, number="TV9825")
    history.store(tmp_path / "movements", [CHECK, (LEG.source, DAY, another.number,
                                                [west.receipt(another)])], NOW)
    state, requests, events = {}, [], []

    async def request(client, legs):
        requests.append([leg.number for leg in legs])
        if len(requests) <= 2:
            raise tracks.ArchiveLimit("too many")
        return [dict(POINT, cs="TBA" + legs[0].number[2:])]

    monkeypatch.setattr(tracks, "fetch", request)
    for hour in (0, 0, 1, 2, 3):
        asyncio.run(tracks.review(NOW+timedelta(hours=hour), state, tmp_path / "flights",
                                 [], APS, POSITIONS, TAILS, events))
    assert requests == [["TV9823", "TV9825"], ["TV9823"], ["TV9825"]]
    track = state["airplanes_history"]
    assert track["limits"] == {DAY: 1}
    assert DAY in track["paused"] and DAY not in track["reviewed"]
    assert [r["flight_no"] for r in events] == ["TV9825"]


def test_truncated_archive_is_not_a_complete_day(monkeypatch):
    monkeypatch.setattr(tracks, "ROW_LIMIT", 1)
    content = (json.dumps(POINT) + "\n").encode() * 2

    async def request():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=content))) as client:
            return await tracks.fetch(client, [LEG])

    with pytest.raises(tracks.ArchiveLimit):
        asyncio.run(request())
