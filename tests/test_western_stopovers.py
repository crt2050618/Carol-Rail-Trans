"""A timed radar hit outside a known leg may justify another query, never a route."""
import asyncio
from collections import Counter
from datetime import datetime
import json

import pytest

from backend import movement_history as history
import western_feed as feed


NOW = datetime(2027, 1, 1, 9, tzinfo=feed.BJT)
DAY = "2026-12-31"
CZ = "airline_cz"
AIRPORTS = {"KHG", "URC", "KRY", "KHN", "LXA", "CTU"}


def arrival(fn="CZ6683", day=DAY):
    a, b = ("KHG", "URC") if fn.startswith("CZ") else ("LXA", "CTU")
    return (fn, a, b, day+"T08:00+08:00", day+"T08:10+08:00", day+"T09:50+08:00", "", "")


def radar(fn="CZ6683", day=DAY, **changes):
    return dict(flight_date=day, flight_no=fn, callsign=feed.flight_no_to_callsign(fn),
                origin="URC", destination="KRY", registration="B-1782", icao_hex="780DAE",
                source="adsb_lol", actual_aircraft="B738", captured_at=day+"T13:35+08:00") | changes


def setup_queue(tmp_path, numbers=("CZ6683",), day=DAY):
    directory = tmp_path / "flights"
    directory.mkdir(exist_ok=True)
    (tmp_path / "movements").mkdir(exist_ok=True)
    history.write_day(tmp_path / "movements", day, set(), {arrival(n, day) for n in numbers})
    (directory / (day+".json")).write_text(json.dumps([radar(n, day) for n in numbers]), encoding="utf8")
    watch = dict(day=str(NOW.date()), pending=[[900, "KHGURC"]], checked=[], used=28, received=0,
                 gap_review=dict(day=DAY, selected=[], checked=[]), failed=[], late=[])
    jobs = [[f"CZ{3000+i}", 1] for i in range(40)] + [[n, 1] for n in numbers]
    return directory, dict(day=watch["day"], today_watch=watch, jobs=jobs, cursor=24,
                           attempts=0, checked=0, received=0)


@pytest.mark.parametrize("changes", [
    {"captured_at": DAY+"T08:17+08:00"}, {"captured_at": DAY+"T10:14+08:00"},
    {"captured_at": DAY+"T19:32+08:00"}, {"captured_at": DAY+"T13:35"},
    {"captured_at": "2026-12-30T20:34+08:00"}, {"registration": ""}, {"icao_hex": "x"},
    {"callsign": "CSN6684"}, {"source": "demo"}, {"destination": "SIN"},
    {"flight_date": "2026-12-30"},
])
def test_no_lead_from_wrong_or_weak_fix(changes):
    assert not feed._outside_arrival(CZ, DAY, [radar(**changes)], [arrival()], AIRPORTS)


def test_require_one_unambiguous_regional_receipt_and_matching_carrier():
    run = lambda saved: feed._outside_arrival(CZ, DAY, [radar()], saved, AIRPORTS)
    assert run([arrival()]) == {"CZ6683": 0}
    assert not run([])
    assert not run([arrival(), (*arrival()[:5], DAY+"T09:52+08:00", "", "")])
    assert not run([arrival(), ("CZ6683", "URC", "KHN", *arrival()[3:])])
    assert not run([("CZ6683", "LXA", "CTU", *arrival()[3:])])
    before = radar("TV9874", captured_at=DAY+"T06:25+08:00", origin="", destination="")
    assert feed._outside_arrival("airline_tv", DAY, [before], [arrival("TV9874")], AIRPORTS) == {"TV9874": 1}
    assert not feed._outside_arrival(CZ, DAY, [before], [arrival("TV9874")], AIRPORTS)


def test_rotation_preserves_original_queue_live_reservations_retries_and_checkpoint(tmp_path):
    numbers = [f"CZ{6000+i}" for i in range(11)]
    path, state = setup_queue(tmp_path, numbers)
    setup_queue(tmp_path, numbers, "2026-12-30")
    jobs = state["jobs"] + [[n, 2] for n in numbers]
    state.update(attempts=1, jobs=jobs)
    watch = state["today_watch"]
    watch["gap_review"]["selected"] = ["CZ6952"]
    feed.prioritize_stopovers(CZ, state, NOW, path, AIRPORTS)
    assert "stopover_review" not in watch
    watch["gap_review"]["checked"].append("CZ6952")
    feed.prioritize_stopovers(CZ, state, NOW, path, AIRPORTS)
    chosen = watch["stopover_review"]["selected"]
    assert Counter(age for _, age in chosen) == {1: 4, 2: 2}
    assert state["jobs"][25:37:2] == chosen
    assert state["jobs"][:25] == jobs[:25] and state["attempts"] == 1
    assert sorted(state["jobs"]) == sorted(jobs)
    assert watch["pending"] == [[900, "KHGURC"]] and watch["used"] == 28
    restored = json.loads(json.dumps(state))
    feed.prioritize_stopovers(CZ, restored, NOW, path, AIRPORTS)
    assert restored == state


def test_no_diversion_for_active_prefix_missing_quota_or_broken_snapshots(tmp_path):
    path, state = setup_queue(tmp_path)
    watch = state["today_watch"]
    jobs = state["jobs"].copy()
    watch["used"] = 142
    feed.prioritize_stopovers(CZ, state, NOW, path, AIRPORTS)
    assert "stopover_review" not in watch
    watch["used"] = 28
    for hour in (7, 16):
        feed.prioritize_stopovers(CZ, state, NOW.replace(hour=hour), path, AIRPORTS)
        assert "stopover_review" not in watch
    state["jobs"][0] = ["CZ6683", 1]
    feed.prioritize_stopovers(CZ, state, NOW, path, AIRPORTS)
    assert not watch.pop("stopover_review")["selected"]
    state["jobs"] = jobs
    (path / (DAY+".json")).write_text("[", encoding="utf8")
    feed.prioritize_stopovers(CZ, state, NOW, path, AIRPORTS)
    assert not watch["stopover_review"]["selected"] and state["jobs"] == jobs


def test_recheck_uses_real_clocks_and_does_not_transfer_plane_to_previous_leg(tmp_path, monkeypatch):
    directory, state = setup_queue(tmp_path)
    calls = []

    async def request(client, source, query, day):
        calls.append((source, query, day))

        def leg(a, b, dep, arr):
            return dict(fltNr=query, ocFltNr=query, fltSts="ARR", depArp=a, actDepArp=a,
                        arvArp=b, actArvArp=b, schDepDt=day+" "+dep,
                        actDepDt=day+" "+dep, actArvDt=day+" "+arr, smplAcfleet="73E")

        return [leg("KHG", "URC", "08:10", "09:50"), leg("URC", "KHN", "11:10", "15:55"),
                dict(leg("KHG", "KHN", "08:10", "15:55"), transArp="URC")]

    monkeypatch.setattr(feed, "request_status", request)
    events = []
    asyncio.run(feed.collect(None, CZ, state, NOW, directory, None, AIRPORTS,
                             {"B-1782": ("B738", "780DAE")}, events))
    assert calls == [(CZ, "CZ6683", DAY)]
    assert state["today_watch"]["stopover_review"]["checked"] == [["CZ6683", 1]]
    assert state["received"] == 2 and state["awaiting"] == 1 and state["cursor"] == 25
    assert tuple(state["untyped"][0][:4]) == (DAY, "CZ6683", "KHG", "URC")
    assert [(e["origin"], e["destination"], e["registration"]) for e in events] == [
        ("URC", "KHN", "B-1782")]
    assert events[0]["radar_captured_at"] == radar()["captured_at"]
    assert state["today_watch"]["used"] == 29
