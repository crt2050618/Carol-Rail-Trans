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


@pytest.mark.parametrize("source,count", [("airline_cz", 39), ("airline_tv", 44)])
@pytest.mark.parametrize("interval", [10, 15, 20])
def test_same_day_budget_over_restarts_and_delays(source, count, interval, tmp_path, monkeypatch):
    pairs = {v[:6] for v in watch.PAIRS[source].split()}
    airports = {code for pair in pairs for code in (pair[:3], pair[3:])}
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
    assert watch.unfinished("airline_tv", [{"FlightLegInfo": [ITEM, later]}], "CTULXA", DAY)
    assert not watch.unfinished("airline_tv", [{"FlightLegInfo": [ITEM]}], "CTULXA", DAY)
    raw = dict(depArp="URC", arvArp="KHG", schDepDt=DAY + " 23:18", fltSts="AIR")
    assert watch.unfinished("airline_cz", [raw], "URCKHG", DAY)
    assert not watch.unfinished("airline_cz", [dict(raw, fltSts="CNL")], "URCKHG", DAY)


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
