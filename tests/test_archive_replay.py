"""One public archive pass, distinct rules for airplane fixes and verified legs."""
from datetime import datetime, timedelta
import gzip
from io import BytesIO
import json
import tarfile

import archive_collect as ac
import archive_regional as regional
import archive_schedule as plan
import cloud_gate
from backend import movement_history as history
from backend.services.cloud_git import save_rows


DAY = "2026-12-28"
AT = datetime.fromisoformat(DAY + "T12:00:00+08:00")
NOW = AT + timedelta(days=2)
AIRPORTS = {"LXA", "KHG", "HTN", "CTU"}
AIRCRAFT = {"780001": ("B-1234", "A319"), "780002": ("B-1235", "A319"), "A05555": ("N125AA", "A320")}


def fix(t, cs, lon=1., lat=0., course=90, nic=8):
    return [t, lat, lon, 19000, 300, course, 0, 0, dict(type="adsb_icao", nic=nic, flight=cs)]


def trace(hx, points):
    tail, model = AIRCRAFT[hx]
    return dict(icao=hx, r=tail, t=model, timestamp=AT.timestamp(), trace=points)


def flight_times(directory, number="TV9882"):
    def arrival(a, b, start):
        times = [(AT + timedelta(minutes=start + n)).isoformat() for n in (-15, 0, 90)]
        return [number, a, b, *times, "", ""]
    directory.mkdir()
    save_rows(directory / (DAY + ".json"), [])
    records = [arrival("CTU", "LXA", -15), arrival("LXA", "KHG", 120)]
    history.store(directory.parent / "movements", [("airline_tv", DAY, number, records)], NOW)


def test_timed_aircraft_requires_actual_leg_window_with_unique_tail(tmp_path):
    directory = tmp_path / "flights"
    flight_times(directory)
    index = ac.VrsBulkRouteIndex()
    index.routes = {}  # No standing route.
    aircraft = trace("780001", [fix(t, "TBA9882") for t in (-5400, 1, 5, 135)])
    sightings = list(ac.timed_sightings(aircraft, AIRCRAFT))
    assert len(sightings) == 1 and len(sightings[0]["radar_times"]) == 2
    assert not ac.merge([], sightings, DAY)

    def replay(records):
        return ac.recover(directory, AT.date(), [], records, index, AIRPORTS, AIRCRAFT, NOW, True)
    result, = replay(sightings)
    assert (result["flight_no"], result["registration"], result["origin"], result["destination"]) == (
        "TV9882", "B-1234", "CTU", "LXA")
    assert result["source"] == "airline_tv" and result["registration_source"] == "adsb_lol"
    assert result["radar_captured_at"].startswith(DAY + "T12:02:")
    assert result.get("capture_method") != ac.TIMED
    second = list(ac.timed_sightings(trace("780002", [fix(7300 + 60, "TBA9882")]), AIRCRAFT))
    assert [r["registration"] for r in replay(sightings + second)] == ["B-1234", "B-1235"]
    conflict = list(ac.timed_sightings(trace("780002", [fix(115, "TBA9882")]), AIRCRAFT))
    assert not replay(sightings + conflict)
    assert not replay(list(ac.timed_sightings(trace("780001", [fix(-890, "TBA9882")]), AIRCRAFT)))
    assert not replay(list(ac.timed_sightings(trace("780001", [fix(2, "TBA9883")]), AIRCRAFT)))
    assert not list(ac.timed_sightings(dict(aircraft, t="A320"), AIRCRAFT))
    assert not list(ac.timed_sightings(trace("780001", [fix(2, "TBA9882", nic=4)]), AIRCRAFT))
    assert not list(ac.timed_sightings(trace("780001", [fix(2, "TBA9882")[:8] + [None]]), AIRCRAFT))


def world():
    index = ac.VrsBulkRouteIndex()
    index.positions = {"AAA": (0., 0., 10.), "BBB": (0., 2., 10.), "CCC": (2., 2., 10.), "LXA": (0., 2., 10.)}
    index.routes = {"AAL43": ("AAA", "BBB"), "AAL44": ("AAA", "LXA"), "AAL45": ("AAA", "BBB", "CCC")}
    return index


def foreign(cs):
    points = [fix(60, cs, .9), fix(165, cs, 1.05)]
    return list(regional.trace_rows(trace("A05555", points), world(), AIRPORTS, AIRCRAFT))


def test_international_overnight_and_conflict_guards():
    other, = foreign("AAL43")
    inbound, = foreign("AAL44")
    assert other["capture_method"] == "archive_global"
    assert inbound["capture_method"] == "archive_international"
    assert not foreign("AAL55")
    old = dict(other, captured_at=(AT - timedelta(hours=15)).isoformat())
    assert not regional.append_verified([], [other], DAY, [old])
    assert not regional.append_verified([], [other, dict(other, registration="N125XX")], DAY)
    assert regional.append_verified([old], [other], DAY) == [old]
    alias = dict(other, flight_no="EC96PU", callsign="EJU96PU")
    replay = dict(alias, flight_no="EJU96PU")
    assert regional.append_verified([alias], [replay], DAY) == [alias]
    assert ac.net_legs([], [other, inbound], AIRPORTS) == dict(total=2, domestic=0, western=0,
                                                               regional=0, overseas=1)


def test_two_overseas_segments_require_separate_evidence_and_one_aircraft():
    first, = foreign("AAL45")
    cs = "AAL45"
    second = [fix(3800, cs, 2., .9, 0), fix(3905, cs, 2., 1.05, 0)]
    both = [fix(60, cs, .9), fix(165, cs, 1.05), *second]
    flights = list(regional.trace_rows(trace("A05555", both), world(), AIRPORTS, AIRCRAFT))
    assert flights[0] == first and len(flights) == 2
    assert regional.append_verified([], flights, DAY) == flights
    assert regional.append_verified([], [first], DAY) == [first]
    assert not regional.append_verified([], [first, dict(flights[1], registration="N123XX")], DAY)
    assert not regional.append_verified([], [dict(first, destination="CCC")], DAY)


def test_archive_head_filter_and_stream():
    index = world()
    index.routes["TBA9882"] = ("CTU", "LXA")
    records = [trace("780001", [fix(7, "TBA9882")]),
               trace("A05555", [fix(60, "AAL43", .9), fix(165, "AAL43", 1.05)])]
    assert not regional.airliner_header(b'{"t":"A321"}', "A05555", AIRCRAFT)
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as t:
        for record in records:
            data = gzip.compress(json.dumps(record).encode())
            m = tarfile.TarInfo("./traces/00/trace_full_" + record["icao"].lower() + ".json")
            m.size = len(data)
            t.addfile(m, BytesIO(data))
    stream.seek(0)
    rows = ac.read_archive(stream, index.lookup, AIRPORTS, AIRCRAFT)
    assert {r["capture_method"] for r in rows} == {ac.TIMED, "archive", "archive_global"}


def test_archive_replay_order_retention_and_daily_priority(tmp_path):
    yesterday = str(NOW.date() - timedelta(days=1))
    previous = dict(day=DAY, leg_version=4, added=22)
    for age in [2, 3, 11]:
        (tmp_path / (str(NOW.date() - timedelta(days=age)) + ".json")).write_text("[]")
    overnight = NOW.replace(hour=0, minute=5)
    assert plan.select_day(overnight, previous, tmp_path) == (AT.date(), True)
    assert plan.select_day(NOW, previous, tmp_path) == (datetime.fromisoformat(yesterday).date(), False)
    report = dict(day=DAY, leg_version=plan.VERSION, added=10, net_legs={"total": 12})
    top = plan.record_report(previous, report, True, NOW.date())
    assert top["day"] == DAY and top["prior_report"] == previous
    older = AT.date() - timedelta(days=1)
    assert plan.select_day(overnight, top, tmp_path) == (older, True)
    historical = plan.record_report(top, dict(report, day=str(older)), True, NOW.date())
    assert historical["day"] == DAY and historical["added"] == 10
    assert len(historical["reviews"]) == 2
    assert plan.select_day(overnight, historical, tmp_path) == (None, False)
    current = plan.record_report(historical, dict(report, day=yesterday), False, NOW.date())
    assert not plan.pending_reviews(NOW.date(), current, tmp_path)
    assert not cloud_gate.archive_due(overnight, DAY, "workflow_dispatch")
    assert cloud_gate.archive_due(overnight, DAY, "workflow_dispatch", True)
    assert not cloud_gate.archive_due(overnight.replace(minute=40), DAY, "workflow_dispatch", True)
    # Keep proof for the extra receipt-only days, without queuing them as
    # regular reviews. Even the youngest report expires on day fifteen.
    missing_registry = dict(report, day="2027-01-10", leg_version=3)
    last_review = NOW.date() + timedelta(days=13)
    retained = plan.record_report(current, missing_registry, False, last_review)
    assert set(retained["reviews"]) == {yesterday}
    assert not plan.record_report(retained, missing_registry, False,
                                  last_review + timedelta(days=1))["reviews"]
