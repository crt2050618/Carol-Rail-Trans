"""A new pair must not consume a previously reserved flight check."""
import asyncio
import json
from datetime import datetime, timedelta

import pytest

import western_feed as feed
import western_watch as watch


NOW = datetime(2027, 1, 2, 11, 10, tzinfo=feed.BJT)
DAY = str(NOW.date())
EXTENDED = {
    "airline_cz": "ACFURC URCACF URCXIY XIYURC",
    "airline_tv": ("BPXXIY DLUYBP LXAXIY NGQTFU TFUNGQ XIYBPX XIYLXA XIYXNN "
                   "XNNXIY XUZYBP YBPDLU YBPKMG YBPXUZ"),
}


def network(source):
    pairs = [v[:6] for v in watch.PAIRS[source].split()]
    assert len(pairs) == len(set(pairs))
    return {port for p in pairs for port in (p[:3], p[3:])}


@pytest.mark.parametrize("source", EXTENDED)
def test_early_deploy_preserves_visits_and_restarts_once(tmp_path, source):
    ports = network(source)
    q = watch.start(source, NOW.date(), tmp_path, ports, {}, 15)
    new = set(EXTENDED[source].split())
    expect = set(map(tuple, q["pending"]))
    before_late = set(q["late"])
    q["pending"] = [[t, p] for t, p in q["pending"] if p not in new]
    q["late"] = sorted(before_late - new)
    q["total"] -= len(new)
    q["follow"] = ["AKUURC"] if source == "airline_cz" else ["NAOLXA"]
    q["gap_review"] = dict(selected=["TEST"], checked=[], returned=0)
    old = json.dumps(q)
    for update in (dict(checked=["ALREADY"]), dict(failed=["RETRY"]), dict(used=130)):
        blocked = dict(json.loads(old), **update)
        prior = json.dumps(blocked)
        watch.extend_before_first_poll(source, blocked, ports, 9)
        assert json.dumps(blocked) == prior
    watch.extend_before_first_poll(source, q, ports, 9)
    assert q["pending"] == sorted(q["pending"]) and set(map(tuple, q["pending"])) == expect
    assert q["total"] == len({p for t, p in expect}) and set(q["late"]) == before_late
    assert q["used"] == 15 and q["gap_review"] == json.loads(old)["gap_review"]
    saved = json.dumps(q)
    watch.extend_before_first_poll(source, q, ports, 10)
    assert json.dumps(q) == saved


def test_expansion_leaves_room_for_midnight_departures_and_radar_stops(tmp_path):
    source = "airline_cz"
    ports = network(source)
    late = [v[:6] for v in watch.PAIRS[source].split() if v.endswith("+")]
    late += [v[:6] for v in watch.PAIRS[source].split() if not v.endswith("+")][:17-len(late)]
    previous = dict(day=str(NOW.date() - timedelta(days=1)), late=late, failed=[], pending=[])
    night = dict(jobs=[[n, 1] for n in ("CZ6870", "CZ6820", "CZ6974", "CZ6920")],
                 cursor=4, requests=4, radar_checks=["CZ6920"])
    assert watch._closing_pairs(source, NOW.replace(hour=1), ports, previous, night,
                                stopovers=True) == set(late)
    q = watch.start(source, NOW.date(), tmp_path, ports, previous, used=8)
    assert q["total"] == 43 and set(q["follow"]) == set(late)
    assert watch._reserved(late) + q["used"] + len(q["pending"]) <= watch.LIMIT
    night["requests"] = 143
    assert not watch._closing_pairs(source, NOW.replace(hour=1), ports, previous, night)


@pytest.mark.parametrize("interval,used,retry,delay,expected", [
    (10, 40, 0, False, 1), (20, 40, 0, False, 2), (20, 40, 1, False, 1),
    (20, 143, 0, False, 1), (20, 142, 0, True, 1),
])
def test_one_missed_sweep_preserves_live_work_and_delay_reserve(
        tmp_path, monkeypatch, interval, used, retry, delay, expected):
    calls = []

    async def lookup(client, source, query, day):
        calls.append((query, day))
        return []

    async def pause(seconds):
        assert seconds == 2

    monkeypatch.setattr(feed, "request_status", lookup)
    monkeypatch.setattr(asyncio, "sleep", pause)
    if delay:
        monkeypatch.setattr(watch, "pending_times", lambda *_: [DAY + " 11:45"])
    plan = dict(source="airline_tv", day=DAY, late=[], checked=[], failed=[], received=0,
                used=used, pending=[[660, "XIYBPX"]], last_sweep_minute=670 - interval,
                gap_review=dict(day="2027-01-01", selected=[], checked=[]))
    state = dict(day=DAY, today_watch=plan, cursor=0, jobs=[["TV9747", 1]], attempts=retry,
                 checked=0, received=0)
    events = []
    asyncio.run(feed.collect(None, "airline_tv", state, NOW, tmp_path, None,
                             network("airline_tv"), {"B-1234": ("A319", "780123")}, events))
    assert calls == [("XIYBPX", DAY), ("TV9747", "2027-01-01")][:expected]
    assert plan["used"] == used + expected and plan["used"] + len(plan["pending"]) <= 144
    assert not events and state["cursor"] == expected - 1
    assert bool(plan["pending"]) == delay
