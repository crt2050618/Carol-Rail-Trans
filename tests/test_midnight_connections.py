"""An airline can list a second CZ segment by the date of its first departure."""
import asyncio
from datetime import datetime, timedelta
import json

import pytest

from backend import movement_history as history
import movement_feed
import western_feed as west


FIRST = "2026-12-31"
DAY = "2027-01-01"
NOW = datetime(2027, 1, 1, 1, 56, tzinfo=west.BJT)
AIRPORTS = {"NKG", "URC", "YIN", "AKU"}
NUMBER = "CZ6972"
SOURCE = "airline_cz"


def board():
    def entry(seq, a, b, sched, off, on, **fields):
        return dict(soflSeqNr=seq, fltNr=NUMBER, ocFltNr=NUMBER, depArp=a, actDepArp=a,
                    arvArp=b, actArvArp=b, schDepDt=sched, actDepDt=off, actArvDt=on,
                    fltSts="ONN", **fields)

    return [
        entry("11", "NKG", "URC", FIRST+" 17:15", FIRST+" 17:17", FIRST+" 21:54"),
        entry("11_12", "NKG", "YIN", FIRST+" 17:15", FIRST+" 17:17", DAY+" 01:52", transArp="URC"),
        entry("12", "URC", "YIN", DAY+" 00:40", DAY+" 00:51", DAY+" 01:52", acfleet="B737-800"),
    ]


def segments(items):
    direct = west.parse(SOURCE, items, NUMBER, FIRST, AIRPORTS, NOW)
    return direct, west.cz_connection(items, NUMBER, direct, AIRPORTS, NOW)


@pytest.mark.parametrize(("index", "fields"), [
    (0, {"fltSts": "CNL"}), (0, {"soflSeqNr": "12"}), (0, {"actArvDt": DAY+" 00:50"}),
    (1, {"soflSeqNr": "12_11"}), (1, {"soflSeqNr": ""}), (1, {"transArp": "AKU"}),
    (1, {"ocFltNr": "CZ6971"}), (1, {"actArvDt": DAY+" 01:53"}),
    (1, {"actDepArp": "AKU"}), (1, {"actDepDt": FIRST+" 17:20"}),
    (2, {"fltSts": "CNL"}), (2, {"actDepDt": None}), (2, {"actArvArp": "AKU"}),
    (2, {"soflSeqNr": "13"}), (2, {"schDepDt": DAY+" 06:40"}),
])
def test_reject_unlinked_or_unfinished_leg(index, fields):
    rows = board()
    rows[index].update(fields)
    assert segments(rows)[1] is None


def test_only_named_query_with_unique_confirmed_transfer():
    rows = board()
    first, next_leg = segments(list(reversed(rows)))
    assert [leg.destination for leg in first] == ["URC"]
    assert next_leg.day == DAY and next_leg.origin == "URC" and next_leg.destination == "YIN"
    assert not west.cz_connection(rows, "NKGURC", first, AIRPORTS, NOW)
    assert not west.cz_connection(rows, NUMBER, first, AIRPORTS, NOW - timedelta(minutes=5))
    assert not west.cz_connection(rows, NUMBER, first, AIRPORTS - {"YIN"}, NOW)
    assert segments(rows + [dict(rows[-1], acfleet="A321NEO")])[1] is None
    assert segments(rows[::2])[1] is None


def save(tmp_path, rows=None):
    first, nxt = segments(rows or board())
    for folder, leg in [("movements", first[0]), ("connections", nxt)]:
        history.store(tmp_path / folder, [(SOURCE, leg.day, NUMBER, [west.receipt(leg)])], NOW)
    directory = tmp_path / "flights"
    directory.mkdir()
    (directory / (DAY+".json")).write_text("[]")
    return directory


def test_collect_uses_one_request_publishes_clocks_then_identifies_closed_day(tmp_path, monkeypatch):
    async def request(client, source, query, day):
        assert (source, query, day) == (SOURCE, NUMBER, FIRST)
        return board()

    directory = tmp_path / "flights"
    directory.mkdir()
    (directory / (DAY+".json")).write_text("[]")
    root = tmp_path / "movements"
    events = []
    queue = dict(day=DAY, jobs=[[NUMBER, 1]], cursor=0, attempts=0)
    state = dict(overnight=queue, checked=0, received=0)
    monkeypatch.setattr(west, "request_status", request)
    asyncio.run(west.collect(None, SOURCE, state, NOW, directory, None, AIRPORTS,
                             {"B-1234": ("B738", "780123")}, events))
    assert queue["requests"] == queue["cursor"] == state["checked"] == 1
    assert len(state["checks"][0][3]) == 1 and len(state["connections"]) == 1
    stats = {SOURCE: state}
    batch = (events, [], stats)
    fleet = {"780123": ("B-1234", "B738")}
    review = movement_feed.track_arrivals(NOW, {}, directory, batch, AIRPORTS, fleet)
    assert "connections" not in state and not events and not review.get("connection_error")
    assert len(history.read_day(root, FIRST)[1]) == 1
    assert not history.read_day(root, DAY)[1]
    times = [DAY, "URC", "YIN", "00:51", "01:52"]
    assert history.local_times([root, root], NUMBER, DAY, DAY, set()) == ([times], [])
    assert history.route_pending([root], {("URC","YIN")}, DAY, DAY, set()) == {NUMBER: [times]}
    # Wait for the evening service and overnight reviews to finish.
    closed = NOW + timedelta(days=1, hours=5)
    assert not west.review_connections(directory, NOW + timedelta(days=1), AIRPORTS, {}, 30)
    assert not history.read_day(root, DAY)[1]
    movement_feed.track_arrivals(closed, {"movement_review": review}, directory, batch, AIRPORTS, fleet)
    assert len(events) == 1
    row = events[0]
    assert (row["flight_date"], row["actual_aircraft"], row["registration"]) == (DAY, "B738", "")
    assert (row["dep_time_actual"], row["arr_time_actual"]) == ("00:51", "01:52")
    assert history.local_times([root], NUMBER, DAY, DAY, {(DAY,"URC","YIN")}) == ([], [times])
    assert not west.review_connections(directory, closed, AIRPORTS, {}, 30)
    assert len(history.read_day(root, DAY)[1]) == 1


def test_distinct_evening_flight_survives_without_reusing_its_tail_or_clocks(tmp_path):
    directory = save(tmp_path)
    root = tmp_path / "movements"
    late = board()[-1]
    late.update(schDepDt=DAY+" 23:40", actDepDt=DAY+" 23:51", actArvDt="2027-01-02 00:43")
    closed = NOW + timedelta(days=1, hours=5)
    leg, = west.parse(SOURCE, [late], NUMBER, DAY, AIRPORTS, closed)
    history.store(root, [(SOURCE, DAY, NUMBER, [west.receipt(leg)])], closed)
    before = (root / (DAY+".json")).read_bytes()
    assert not west.review_connections(directory, closed, AIRPORTS, {}, 30)
    assert (root / (DAY+".json")).read_bytes() == before
    pending, known = history.local_times([root], NUMBER, DAY, DAY, {(DAY,"URC","YIN")})
    assert known == [[DAY, "URC", "YIN", "23:51", "00:43(+1)"]]
    assert pending == [[DAY, "URC", "YIN", "00:51", "01:52"]]
    assert not history.route_pending([root], {("URC", "AKU")}, DAY, DAY, set())


def test_unrelated_or_conflicting_evidence_cannot_change_existing_flights(tmp_path):
    directory = save(tmp_path)
    root = tmp_path / "movements"
    row = dict(flight_no=NUMBER, origin="URC", source="adsb_trace", destination="YIN")
    (directory / (DAY+".json")).write_text(json.dumps([row]))
    closed = NOW + timedelta(days=1, hours=5)
    assert not west.review_connections(directory, closed, AIRPORTS, {}, 30)
    assert not history.read_day(root, DAY)[1]
    bad = tmp_path / "connections" / (DAY+".json")
    bad.write_text("{")
    assert not list(history.connections([root], DAY, DAY))
    assert len(history.local_times([root], NUMBER, FIRST, DAY, set())[0]) == 1
