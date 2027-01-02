"""A previous itinerary can buy a by-number lookup, never an arrival or a tail."""
import asyncio
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from backend import movement_history as history
import western_feed as feed
import western_watch as watch


NOW = datetime(2027, 1, 2, 2, 10, tzinfo=feed.BJT)
TODAY = NOW.date()
AP = {"LHW", "KMG", "URC", "HTN", "XNN", "LXA", "CAN", "XIY"}
CZ = "airline_cz"
TV = "airline_tv"
SC = "airline_3u"


def day(age):
    return str(TODAY - timedelta(days=age))


def route(n, age, a="KMG", b="LHW", c="URC"):
    def stamp(clock):
        return day(age) + "T" + clock + ":00+08:00"
    return [(n, a, b, stamp("16:20"), stamp("16:30"), stamp("18:30"), "", ""),
            (n, b, c, stamp("19:30"), stamp("19:40"), stamp("22:20"), "", "")]


def write(path, age, rows):
    (path / "flights").mkdir(exist_ok=True)
    (path / "movements").mkdir(exist_ok=True)
    history.write_day(path / "movements", day(age), set(), set(rows))
    (path / "flights" / (day(age) + ".json")).write_text("[]")


def queue(source=CZ):
    prefix = source[-2:].upper()
    jobs = [[f"{prefix}{3000+i}", 1] for i in range(watch.capacity(source))]
    jobs[10] = ["URCLHW", 1]
    jobs[-3:] = [["XIYLHW", 1], [feed.PRIORITY[source].split()[0], 1], ["KMGURC", 3]]
    today = dict(source=source, day=day(0), pending=[[850, "KMGURC"]], checked=[], used=3,
                 received=0, failed=[], late=[], follow=["URCLHW"])
    if source != SC:
        today["gap_review"] = dict(day=day(1), selected=[jobs[11][0]], checked=[jobs[11][0]])
    return dict(day=day(0), jobs=jobs, today_watch=today, cursor=0, attempts=0, checked=0, received=0)


def plan(tmp_path, state, source=CZ):
    feed.review_partial_sectors(source, state, TODAY, tmp_path / "flights", AP)
    return state["today_watch"].get("partial_review", {}).get("selected", [])


@pytest.mark.parametrize("source,number,age,segment", [
    (CZ, "CZ6950", 1, 1), (TV, "TV6047", 3, 0), (SC, "3U6394", 7, 1)])
def test_single_arrival_without_radar_promotes_same_number_and_date(tmp_path, source, number, age, segment):
    write(tmp_path, 9, route(number, 9))
    write(tmp_path, age, [route(number, age)[segment]])
    state = queue(source)
    saved = deepcopy(state)
    at = 11 if source == SC else 12
    assert plan(tmp_path, state, source) == [[number, age]]
    assert state["jobs"][:at] == saved["jobs"][:at]
    assert state["jobs"][at] == [number, age]
    assert len(state["jobs"]) == watch.capacity(source)
    assert Counter(map(tuple, saved["jobs"])) - Counter(map(tuple, state["jobs"])) == {("XIYLHW", 1): 1}
    assert state["today_watch"]["pending"] == saved["today_watch"]["pending"]
    assert state["today_watch"]["used"] == 3
    assert history.read_day(tmp_path / "movements", day(age))[1] == {route(number, age)[segment]}
    same = deepcopy(state)
    plan(tmp_path, state, source)
    assert state == same


@pytest.mark.parametrize("case", [
    "different", "ambiguous", "east", "bad_gap", "conflict", "already_whole", "too_old",
    "missing_file", "broken", "checked", "night", "reserved", "busy", "retry", "full", "no_room"])
def test_unreliable_repeats_and_protected_slots_are_left_alone(tmp_path, case):
    n = "CZ6950"
    age = 8 if case == "too_old" else 1
    prior = route(n, 9, a="CAN" if case == "east" else "KMG")
    if case == "bad_gap":
        prior[0] = (*prior[0][:5], day(9)+"T19:32:00+08:00", "", "")
    write(tmp_path, 9, prior)
    if case == "ambiguous":
        write(tmp_path, 8, route(n, 8, a="HTN"))
    rows = route(n, age, c="HTN" if case == "different" else "URC")
    if case == "conflict":
        rows[0] = (n, "LHW", "XNN", *rows[1][3:])
    write(tmp_path, age, rows if case in {"conflict", "already_whole"} else rows[1:])
    if case == "missing_file":
        (tmp_path / "flights" / (day(age) + ".json")).unlink()
    if case == "broken":
        (tmp_path / "movements" / (day(age) + ".json")).write_text("{")
    state = queue()
    if case == "checked":
        state["number_checks"] = {day(1): [n]}
    if case == "night":
        state["overnight"] = dict(jobs=[[n, 1]], cursor=1, day=day(0))
    if case == "reserved":
        state["jobs"][5] = [n, 1]
    if case == "busy":
        state["cursor"] = 6
    if case == "retry":
        state["attempts"] = 1
    if case == "full":
        state["jobs"][-3] = ["URCYIN", 1]
    if case == "no_room":
        state["today_watch"]["used"] = 120
    saved = deepcopy(state)
    assert not plan(tmp_path, state)
    assert state["jobs"] == saved["jobs"]
    assert state["cursor"] == saved["cursor"] and state["attempts"] == saved["attempts"]


def test_allocation_uses_only_unclaimed_slots_and_preserves_late_jobs(tmp_path):
    n = "TV6047"
    write(tmp_path, 12, route(n, 12))
    for age in range(1, 8):
        write(tmp_path, age, route(n, age)[1:])
    state = queue(TV)
    state["jobs"][80:87] = [[n, age] for age in range(1, 8)]
    before = Counter(map(tuple, state["jobs"]))
    assert plan(tmp_path, state, TV) == [[n, 1], [n, 7]]
    assert Counter(map(tuple, state["jobs"])) == before
    state = queue(TV)
    state["jobs"][80:87] = [[n, age] for age in range(1, 8)]
    state["today_watch"]["gap_review"]["selected"] = [q for q, _ in state["jobs"][11:26]]
    assert plan(tmp_path, state, TV) == [[n, 1]]


def test_a_number_check_and_a_pair_check_are_distinct_even_after_a_no_hit(tmp_path):
    n = "CZ6950"
    write(tmp_path, 4, route(n, 4))
    write(tmp_path, 1, route(n, 1)[1:])
    state = queue()
    feed.save_check(state, CZ, day(1), "LHWURC", [], 1)
    assert plan(tmp_path, state) == [[n, 1]]
    feed.save_check(state, CZ, day(1), n, [], 1)
    feed.save_check(state, CZ, day(1), n, [], 1)
    assert state["number_checks"] == {day(1): [n]}
    assert not plan(tmp_path, dict(queue(), number_checks=state["number_checks"]))


def test_rollover_retires_only_expired_markers_and_keeps_the_live_watch(tmp_path, monkeypatch):
    write(tmp_path, 1, route("3U6394", 1)[:1])
    write(tmp_path, 11, route("3U6394", 11))
    fresh = queue(SC)
    state = dict(day=day(1), cursor=100, checked=0, received=0,
                 number_checks={day(7): ["3U6677"], day(8): ["3U6394"]})
    calls = []

    async def status(client, source, query, date):
        calls.append((query, date))
        return []

    async def instant(_):
        pass

    monkeypatch.setattr(feed, "request_status", status)
    monkeypatch.setattr(feed.asyncio, "sleep", instant)
    monkeypatch.setattr(feed, "plan", lambda *args: fresh["jobs"])
    monkeypatch.setattr(feed, "monitor_plan", lambda jobs, *args: jobs)
    asyncio.run(feed.collect(None, SC, state, NOW, tmp_path / "flights", None,
                             AP, {"B-1234": ("A319", "780123")}, []))
    assert day(8) not in state["number_checks"] and day(7) in state["number_checks"]
    assert calls == [("3U3000", day(1)), ("3U3001", day(1))]
    assert state["today_watch"]["partial_review"]["selected"] == [["3U6394", 1]]
    assert state["today_watch"]["used"] == 2
    assert state["today_watch"]["pending"]


def test_due_live_poll_precedes_number_review_and_only_airline_times_can_add_legs(tmp_path, monkeypatch):
    n = "CZ6950"
    write(tmp_path, 9, route(n, 9))
    write(tmp_path, 1, route(n, 1)[1:])
    state = queue()
    assert plan(tmp_path, state) == [[n, 1]]
    state["cursor"] = 12
    today = state["today_watch"]
    today["pending"] = [[110, "KMGURC"]]
    calls, events = [], []

    async def status(client, source, query, date):
        calls.append((query, date))
        if query != n:
            return []
        return [dict(fltNr=n, ocFltNr=n, fltSts="ARR", depArp="KMG", actDepArp="KMG",
                     arvArp="LHW", actArvArp="LHW", schDepDt=date+" 16:20",
                     actDepDt=date+" 16:41", actArvDt=date+" 18:51")]

    monkeypatch.setattr(feed, "request_status", status)
    for clock in (NOW, NOW+timedelta(minutes=10)):
        state["checked"] = 0
        asyncio.run(feed.collect(None, CZ, state, clock, tmp_path / "flights", None,
                                 AP, {"B-1234": ("A319", "780123")}, events))
    assert calls == [("KMGURC", day(0)), (n, day(1))]
    assert today["used"] == 5 and state["cursor"] == 13
    assert today["partial_review"]["checked"] == [[n, 1]]
    assert not events
    assert len(state["untyped"]) == 1 and state["untyped"][0][5][11:16] == "16:41"
