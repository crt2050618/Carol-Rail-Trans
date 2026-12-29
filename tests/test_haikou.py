"""HAK's board states one endpoint time only. A second leg needs its own evidence."""
import asyncio
from datetime import datetime, timedelta

import httpx
import pytest

import haikou_feed as h
import movement_feed as m
from backend.flight_legs import PENDING, apply_evidence, visible_rows
from backend.services.cloud_git import save_rows
from backend.services.providers import VrsBulkRouteIndex

DAY = "2026-12-29"
NOW = datetime(2026, 12, 30, 3, tzinfo=h.BJT)
NAMES = m.airport_names({"HAK", "CTU", "TFU", "XIC", "JGS"})
TAILS = {"B-1885": ("A320", "780CEE"), "B-1818": ("A320", "780CCC")}
INBOUND = dict(flightIdentity="3U8775", slaveFlightIdentity="CZ9999", scheduledLandingTime="12:20",
               actualLandingTime="12:15", flightStatus="Z", flightStatusName="已到达", operationStatus="",
               flightTerminalId="01", iataPreviousAirport="成都双流", iataOriginAirport="西昌")
OUTBOUND = dict(flightIdentity="3U8776", scheduledTakeOffTime="12:40", actualTakeOffTime="12:45",
                flightStatus="Z", flightStatusName="已起飞", operationStatus="", flightTerminalId="02",
                routeIataNextAirport="成都双流", routeIataDestinationAirport="西昌")
FIX = dict(flight_no="3U8775", flight_date=DAY, callsign="CSC8775", actual_aircraft="A320",
           registration="B-1885", icao_hex="780CEE", captured_at=DAY+"T11:37:08+08:00",
           origin="", destination="", source="adsb_fi", status=PENDING)


def index():
    ix = VrsBulkRouteIndex()
    ix.routes = {"CSC8775": ("XIC", "CTU", "HAK"), "CSC8776": ("HAK", "CTU", "XIC")}
    ix.positions = {"CTU": (30.57, 103.95), "HAK": (19.94, 110.45)}
    return ix


def board():
    return dict(currentDate=DAY, success=True, taket1PageNo=1, taket1TotalPage=1, taket1TotalCount=1,
                taket2PageNo=1, taket2TotalPage=0, taket2TotalCount=0, takeallTotalPage=19,
                resMap=dict(langFlightT1List=[INBOUND], langFlightT2List=[], langFlightAllList=[INBOUND]))


def identify(rows, info=INBOUND, d="dd"):
    return h.match(h.movements([info], d, NAMES), DAY, rows, index(), TAILS, NOW)


def test_actual_previous_airport_and_marketing_number():
    items, more = h.terminal_rows(board(), DAY, "dd", 1)
    assert not more and items == [INBOUND]
    event, = identify([FIX])
    assert (event["flight_no"], event["origin"], event["destination"]) == ("3U8775", "CTU", "HAK")
    assert event["registration"] == FIX["registration"] and event["source"] == "airport_hak"
    assert event["arr_time_actual"] == "12:15" and "dep_time_actual" not in event
    new = apply_evidence([FIX], [event])
    assert new[0] == FIX and list(visible_rows(new, DAY)) == [event]
    assert apply_evidence(new, [event]) == new
    departure, = identify([dict(FIX, callsign="CSC8776", flight_no="3U8776",
                                captured_at=DAY+"T13:04:00+08:00")], OUTBOUND, "cf")
    assert departure["destination"] == "CTU" and departure["dep_time_actual"] == "12:45"
    assert "arr_time_actual" not in departure


@pytest.mark.parametrize("patch", [
    {"currentDate": "2026-12-28"}, {"taket1PageNo": 3}, {"taket1TotalCount": 12},
    {"resMap": {"langFlightAllList": [INBOUND]}}, {"success": False},
    {"resMap": {"langFlightT1List": [dict(INBOUND, flightTerminalId="02")]}}
])
def test_reject_unverified_board(patch):
    with pytest.raises(ValueError):
        h.terminal_rows(dict(board(), **patch), DAY, "dd", 1)


@pytest.mark.parametrize("patch", [
    {"operationStatus":"DELET"}, {"flightStatusName": "取消"}, {"flightStatus":"N"},
    {"actualLandingTime": "00:15"}, {"actualLandingTime": None},
    {"scheduledLandingTime": "01:20", "actualLandingTime": "00:50"},
    {"flightIdentity":"CZ9999"}, {"iataPreviousAirport":"成都"}, {"iataPreviousAirport":"西昌"},
    {"iataPreviousAirport":""}, {"flightStatusName":"已起飞"}
])
def test_no_inferred_leg(patch):
    assert not identify([FIX], dict(INBOUND, **patch))


@pytest.mark.parametrize("patch", [
    {"callsign":"CSC0088"}, {"icao_hex":"780EEF"}, {"actual_aircraft":"A321"},
    {"captured_at":DAY+"T13:37:08+08:00"}, {"captured_at":DAY+"T08:37:08+08:00"},
    {"source":"manual_import"}, {"status":"observed","origin":"XIC","destination":"CTU"},
    {"flight_date":"2026-12-28"}
])
def test_reject_unmatched_fix(patch):
    assert not identify([dict(FIX, **patch)])


def test_conflicting_tails_and_time_windows():
    other = dict(FIX, registration="B-1818", icao_hex="780CCC")
    assert not identify([other, FIX])
    assert not identify([dict(FIX, prior_observations=[other])])
    late = dict(other, captured_at=DAY+"T08:00:00+08:00", prior_observations=[FIX])
    event, = identify([late])
    assert event["registration"] == FIX["registration"]
    # A dated fix can also survive as a compressed timestamp on the same airframe.
    prior = int(datetime.fromisoformat(FIX["captured_at"]).timestamp())
    same = dict(FIX, captured_at=DAY+"T07:00:00+08:00", radar_times=[[prior, "adsb_lol"]])
    assert identify([same])[0]["radar_captured_at"] == FIX["captured_at"]


def test_haikou_resume_and_hourly_budget(tmp_path):
    save_rows(tmp_path / (DAY+".json"), [FIX])
    seen = []
    async def responder(request):
        assert request.method == "POST" and b"currentDate=2026-12-29" in request.content
        seen.append(request.url.path)
        if len(seen) == 1:
            return httpx.Response(503)
        if "dd.jspx" in request.url.path:
            return httpx.Response(200, json=board())
        return httpx.Response(200, json=dict(board(), resMap=dict(takeFlightT1List=[
            dict(OUTBOUND, flightTerminalId="01")])))
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            state, events = {}, []
            async def call(now):
                await h.collect(client, state, now, NAMES, index(), TAILS, tmp_path, events)
            await call(NOW.replace(hour=1))
            assert not seen
            with pytest.raises(httpx.HTTPStatusError):
                await call(NOW)
            assert state["cf"] == 1
            await call(NOW + timedelta(minutes=10))
            assert state["matched"] == 1 and events[0]["flight_no"] == "3U8775"
            await call(NOW + timedelta(minutes=20))
            assert state["cf"] == state["dd"] == 0
            await call(NOW + timedelta(minutes=30))
            assert len(seen) == 3
    asyncio.run(run())


def test_extra_board_leads_preserve_western_rotation_and_budget():
    pools = [[f"HU{i}{j:03}" for j in range(10, 33)] for i in range(1, 5)]
    focus, gaps, regional = ("HU7777",), (("GS8222", 3),), (("HU9020", 4),)
    extra = ("HU6142", "GS7028")
    assert m.queries(NOW, {}, pools, focus, gaps, regional, extra)[-1][1]["board"] == 0
    regular = m.queries(NOW, {"turn": 5}, pools, focus, gaps, regional)
    plan = m.queries(NOW, {"turn": 5}, pools, focus, gaps, regional, extra)
    assert len(plan) == len(regular) == 10
    assert plan[-1][1]["visited"][:2] == regular[-1][1]["visited"][:2]
    assert ("HU6142", DAY) in [job for job, _ in plan] and plan[-1][1]["board"] == 1
    after = m.queries(NOW, plan[-1][1], pools, focus, gaps, regional, extra)
    assert ("GS7028", DAY) in [job for job, _ in after] and after[-1][1]["board"] == 2
    exhausted = [[], [], [], []]
    assert len(m.queries(NOW, {}, exhausted, (), (), (), extra)) == 1


def test_airport_lead_alone_does_not_create_an_aircraft(tmp_path):
    save_rows(tmp_path / (DAY+".json"), [FIX])
    async def responder(request):
        return httpx.Response(200, json=dict(board(), resMap=dict(langFlightT1List=[
            dict(INBOUND, flightIdentity="HU6142")])))
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            state, events = dict(day=DAY, direction="dd", cf=0, dd=1), []
            await h.collect(client, state, NOW, NAMES, index(), TAILS, tmp_path, events, m.CARRIERS)
            assert state["leads"] == ["HU6142"] and state["matched"] == 0 and not events
    asyncio.run(run())
