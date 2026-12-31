"""Optional searches for recurring western arrivals must leave all regular polls intact."""
import asyncio
from datetime import datetime, timedelta
import json

import pytest

from backend import movement_history as history
import western_feed as feed
import western_watch as watch


NOW = datetime(2027, 1, 1, 16, 15, tzinfo=feed.BJT)
DAY = str(NOW.date())
TV = "airline_tv"


def plan():
    return dict(source=TV, day=DAY, pending=[[1200, "CTULXA"], [1250, "LXACTU"]],
                used=95, checked=["CTULXA", "LXACTU"], failed=[], received=0, late=[])


def receipts(root, *ages, carrier="TV"):
    (root / "movements").mkdir(exist_ok=True)
    for age in ages:
        d = str(NOW.date() - timedelta(days=age))
        def leg(fn, a, b, end):
            return (carrier + fn, a, b, d + "T11:35+08:00", d + "T11:48+08:00",
                    d + "T" + end + "+08:00", "", "")
        history.write_day(root / "movements", d, set(), {
            leg("9823", "CTU", "LXA", "14:00"), leg("9824", "LXA", "CTU", "13:51"),
            leg("9881", "CTU", "SHA", "14:12"), leg("9997", "LXA", "CTU", "16:12")
        })


def test_rank_by_missing_legs_and_only_query_once_after_restart(tmp_path):
    receipts(tmp_path, 1, 2, 7)
    q = plan()
    watch.afternoon(TV, tmp_path / "flights", NOW, q)
    assert q["afternoon"] == dict(selected=["LXACTU", "CTULXA"], checked=[])
    original = q["pending"].copy()
    assert watch.due(q, NOW) == ["LXACTU", "CTULXA"]
    watch.record(q, NOW, "LXACTU", None)
    watch.record(q, NOW, "CTULXA", 0)
    q = json.loads(json.dumps(q))
    watch.afternoon(TV, tmp_path / "flights", NOW, q)
    assert not watch.due(q, NOW)
    assert q["pending"] == original and q["received"] == 0
    assert "LXACTU" in q["failed"]
    assert watch.due(q, NOW.replace(hour=20)) == ["CTULXA"]


@pytest.mark.parametrize("ages", [(1,), (1, 8), (1, 3, 0)])
def test_no_repeat_for_sparse_or_already_confirmed_flights(tmp_path, ages):
    receipts(tmp_path, *ages)
    q = plan()
    watch.afternoon(TV, tmp_path / "flights", NOW, q)
    assert not q["afternoon"]["selected"]
    assert not watch.due(q, NOW)


def test_window_source_and_invalid_receipt_guards(tmp_path):
    receipts(tmp_path, 1, 7)
    q = plan()
    for source, clock in [(TV, NOW.replace(hour=15)), (TV, NOW.replace(hour=21)),
                          (TV, NOW + timedelta(days=1)), ("airline_3u", NOW)]:
        watch.afternoon(source, tmp_path / "flights", clock, q)
        assert "afternoon" not in q
    (tmp_path / "movements" / (DAY + ".json")).write_text("{}", encoding="utf8")
    watch.afternoon(TV, tmp_path / "flights", NOW, q)
    assert "afternoon" not in q
    assert not watch.due(q, NOW)


def test_regular_visits_yesterday_review_and_delay_slots_always_win(tmp_path):
    receipts(tmp_path, 2, 4, carrier="CZ")
    q = plan()
    q.update(source="airline_cz", used=124, gap_review={"selected": ["CZ1234"], "checked": []})
    q["pending"][:0] = [[949, "KHGURC"], [955, "URCKHG"]]
    watch.afternoon(q["source"], tmp_path / "flights", NOW, q)
    assert watch.due(q, NOW) == ["KHGURC", "URCKHG"]
    assert watch._spare_today(q) == 3
    q["used"] += 3
    assert not watch._spare_today(q)
    watch.record(q, NOW, "KHGURC", 1)
    q["used"] += 1
    assert watch.due(q, NOW) == ["URCKHG"]
    q["gap_review"]["checked"] = ["CZ1234"]
    assert watch.due(q, NOW) == ["URCKHG", "LXACTU"]
    assert watch.due(q, NOW.replace(hour=19, minute=25)) == ["URCKHG"]
    q["used"] = 144
    assert watch.due(q, NOW) == []


def test_real_queue_only_saves_current_day_airline_response(tmp_path, monkeypatch):
    receipts(tmp_path, 1, 3, 7)
    state = dict(day=DAY, today_watch=plan(), jobs=[["TV9988", 1]], cursor=0,
                 checked=0, received=0)
    state["today_watch"]["gap_review"] = {"day": "2026-12-31", "selected": [], "checked": []}
    calls = []

    async def query(client, source, pair, day):
        calls.append((pair, day))
        if pair != "CTULXA":
            return []
        return [{"FlightLegInfo": [dict(
            FlightNumber="TV9819", DepartureAirport={"LocationCode": "CTU"},
            ArrivalAirport={"LocationCode": "LXA"},
            DepartureDateTime={"Scheduled": DAY + " 11:15", "Actual": DAY + " 12:02"},
            ArrivalDateTime={"Actual": DAY + " 14:30"},
        )]}]

    async def skip(*_):
        pass

    monkeypatch.setattr(feed, "request_status", query)
    monkeypatch.setattr(asyncio, "sleep", skip)
    events = []
    asyncio.run(feed.collect(None, TV, state, NOW, tmp_path / "flights", None,
                             {"CTU", "LXA"}, {"B-1234": ("A319", "780001")}, events))
    assert calls == [("LXACTU", DAY), ("CTULXA", DAY)]
    assert state["cursor"] == 0 and state["today_watch"]["used"] == 97
    assert not events and state["received"] == state["awaiting"] == 1
    history.store(tmp_path / "movements", state["checks"], NOW)
    assert history.local_pending([tmp_path / "movements"], "TV9819", DAY, DAY, ()) == [
        [DAY, "CTU", "LXA", "12:02", "14:30"]]
    assert not history.local_pending([tmp_path / "movements"], "TV9823", DAY, DAY, ())
