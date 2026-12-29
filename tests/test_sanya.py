"""Airport flight boards provide a single confirmed end of a leg, never a timetable estimate."""
import asyncio
from datetime import datetime, timedelta

import httpx
import pytest

import sanya_feed as s
from backend.flight_legs import apply_evidence, PENDING
from backend.aviation_ref import airframe_correction

DAY = "2026-12-29"
NOW = datetime(2026, 12, 30, 3, tzinfo=s.BJT)
AIRPORTS = {"SYX", "CAN", "CKG", "LXA"}
TAILS = {"B-1832": ("A320", "781128"), "B-30EE": ("A20N", "781919")}
DEPARTURE = dict(flightAttr="22", flightType="0", flightNumber="CZ6747", type="D", planDate=DAY+" 00:00:00",
                 flightStatus="DEP", adtDate=DAY+" 23:20:00", sdtDate=DAY+" 23:15:00",
                 originCode="SYX", destinationCode="CAN", viaCode="", via="", primaryFlt="",
                 relatedFlt="MF1111", registration="1832", aircraftType="A320")
ARRIVAL = dict(DEPARTURE, flightAttr="21", type="A", flightNumber="CZ1122", flightStatus="ARR0",
               originCode="LXA", destinationCode="SYX", viaCode="CKG", via="重庆",
               adtDate=DAY+" 01:10:00", sdtDate=DAY+" 00:58:00", arrsdtDate="2026-12-28 22:25:00",
               registration="B-30EE", aircraftType="A321")


def parse(items, board="22"):
    return s.rows(items, board, DAY, AIRPORTS, TAILS, NOW)


def test_syx_only_actual_adjacent_segment_and_local_service_day():
    row, = parse([ARRIVAL, ARRIVAL], "21")
    assert (row["origin"], row["destination"], row["flight_date"]) == ("CKG", "SYX", "2026-12-28")
    assert row["arr_date_actual"] == DAY and row["arr_time_actual"] == "01:10"
    assert row["actual_aircraft"] == "A21N" and row["model_source"] == "airframe_reference"
    assert "dep_time_actual" not in row
    assert not airframe_correction("B-30EE", "781918", "A20N")
    assert not airframe_correction("B-30EE", "781919", "A320")
    dep, = parse([dict(DEPARTURE, viaCode="CKG", via="重庆", adtDate="2026-12-30 00:02:00")])
    assert (dep["origin"], dep["destination"], dep["flight_date"]) == ("SYX", "CKG", DAY)
    assert dep["dep_date_actual"] == "2026-12-30" and "arr_time_actual" not in dep


@pytest.mark.parametrize("field,value", [
    ("flightType", "1"), ("flightStatus", "COM"), ("flightStatus", "CNL"), ("type", "A"),
    ("flightNumber", "MF1111"), ("primaryFlt", "CZ1133"), ("relatedFlt", None), ("viaCode", "CKG"),
    ("originCode", "CAN"), ("destinationCode", "HKG"), ("planDate", "2026-12-28 00:00:00"),
    ("adtDate", ""), ("adtDate", "2026-12-30 08:12:00"), ("sdtDate", DAY+" 02:30:00"),
    ("aircraftType", "A321-251NX"), ("registration", "B-9999"), ("registration", "1888AB"),
])
def test_syx_reject_unverified_rows(field, value):
    assert not parse([dict(DEPARTURE, **{field: value})])


def test_syx_ambiguity_and_repeated_flights():
    assert not parse([dict(ARRIVAL, flightStatus="COM"), dict(ARRIVAL, viaCode="CAN,CKG"),
                      dict(ARRIVAL, arrsdtDate=None), dict(ARRIVAL, arrsdtDate=DAY+" 12:00:00")], "21")
    assert not parse([DEPARTURE, dict(DEPARTURE, registration="30EE", aircraftType="A321")])
    assert not s.movement(DEPARTURE, "22", DAY, AIRPORTS, {"B-1832": None}, NOW)
    row, = parse([DEPARTURE])
    old = dict(row, source="adsb_fi", registration="B-30EY", icao_hex="781938",
               actual_aircraft="A21N", status="observed", captured_at=DAY+"T00:25:00+08:00")
    corrected, = apply_evidence([old], [row])
    assert corrected["source"] == "airport_syx" and corrected["prior_observations"] == [old]
    assert apply_evidence([corrected], [row]) == [corrected]
    late = datetime.fromisoformat(DAY + "T23:35:00+08:00")
    for keep in (dict(old, source="airline_cz"), dict(old, destination="CKG"), dict(old, source="manual_import"),
                 dict(old, radar_times=[[int(late.timestamp()), "adsb_fi"]]), dict(old, captured_at=late.isoformat()),
                 dict(old, captured_at=""), dict(old, source="adsb_trace", status=PENDING)):
        assert apply_evidence([keep], [row]) == [keep]


def payload(item, page=1, total=1):
    return {"code": "200", "data": {"content": [item] * (1 if page == total else 20),
                                    "first": page == 1, "last": page == total, "size": 20,
                                    "totalPages": total, "totalElements": 20*(total-1)+1}}


def test_syx_no_wrong_day_direction_or_partial_page():
    for bad in (payload(ARRIVAL), payload(dict(DEPARTURE, planDate="")), payload(DEPARTURE, 2, 2),
                dict(payload(DEPARTURE), code="401"),
                dict(payload(DEPARTURE), data=dict(payload(DEPARTURE)["data"], totalElements=8))):
        with pytest.raises(ValueError):
            s.page_data(bad, "22", DAY, 1)


def test_syx_mixed_plan_dates_must_match_arrival_board_and_own_departure():
    overnight = dict(ARRIVAL, planDate="2026-12-28 00:00:00")
    items = payload(ARRIVAL, 1, 2)
    items["data"]["content"][0] = overnight
    page, _ = s.page_data(items, "21", DAY, 1)
    assert parse(page, "21")[0]["flight_date"] == "2026-12-28"
    # An inconsistent service date quarantines this flight alone.
    items["data"]["content"][1] = dict(overnight, arrsdtDate=DAY + " 00:05:00", flightNumber="Y87988")
    page, _ = s.page_data(items, "21", DAY, 1)
    assert [r["flight_no"] for r in parse(page, "21")] == ["CZ1122"]
    for bad in (dict(overnight, planDate="2026-12-27 00:00:00"),
                dict(overnight, arrsdtDate="2026-12-29 00:10:00"),
                dict(overnight, sdtDate="2026-12-28 23:56:00")):
        with pytest.raises(ValueError):
            s.page_data(payload(bad), "21", DAY, 1)


def test_syx_bounded_paging_and_deferred_retry(monkeypatch):
    calls, rows, state = [], [], {}

    async def no_wait(_):
        pass

    def respond(request):
        board, page = request.url.params["flightAttr"], int(request.url.params["page"])
        calls.append((board, page))
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json=payload(ARRIVAL if board == "21" else DEPARTURE))

    async def sweep(at):
        state.update(checked=0, received=0)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            await s.collect(client, state, at, AIRPORTS, TAILS, rows)

    monkeypatch.setattr(s.asyncio, "sleep", no_wait)
    asyncio.run(sweep(NOW.replace(hour=1)))
    assert not calls
    asyncio.run(sweep(NOW))
    assert calls == [("21", 1), ("22", 1)] and len(rows) == 1 and state["deferred"]
    asyncio.run(sweep(NOW + timedelta(minutes=30)))
    assert len(calls) == 2
    asyncio.run(sweep(NOW + timedelta(hours=1)))
    assert len(rows) == 2 and not state["deferred"]
    asyncio.run(sweep(NOW.replace(hour=10)))
    asyncio.run(sweep(NOW.replace(hour=11)))
    assert calls[2:] == [("21", 1), ("21", 1), ("22", 1)]
    assert state["pages"] == {"21": 0, "22": 0}


def test_syx_respects_rate_limit():
    async def sweep():
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(429)))
        async with client:
            await s.collect(client, {"checked": 0, "received": 0}, NOW, AIRPORTS, TAILS, [])

    with pytest.raises(httpx.HTTPStatusError) as exc:
        asyncio.run(sweep())
    assert exc.value.response.status_code == 429
