"""Terminal fixes prove individual short sectors, even on an out-and-back."""
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

import archive_regional as ar
import archive_schedule as plan
from archive_collect import check_replay
from archive_terminal import TerminalIndex, verified_segments
from backend.services.providers import VrsBulkRouteIndex
from radar_buffer import BJT

AT = datetime(2026, 12, 28, 10, tzinfo=BJT)
DAY = AT.date().isoformat()
TURN = ("AAA", "BBB", "AAA")
REG = {"A123AB": ("N123AB", "P212")}


def crossing(cs="KAP305", reverse=False, offset=0, lon=0.):
    points = []
    for i, (alt, rate) in enumerate([(1250, 750), (2400, 700), (3700, 550), (4200, 20),
                                     (3900, -280), (2650, -640), (1400, -660)]):
        x = .28 - .04 * i if reverse else .04 * i
        points.append([offset + i * 60, 0., (lon + x + 180) % 360 - 180, alt, 145.,
                       270 if reverse else 90, 0, rate, dict(flight=cs, type="adsb_icao", nic=8)])
    return points


def recover(trace, path=TURN, *, extra=None, reg=REG, lon=0., domestic=False, when=AT):
    idx = VrsBulkRouteIndex()
    idx.positions = {"AAA": (0., lon, 900), "BBB": (0., (lon + .28 + 180) % 360 - 180, 800),
                     "CCC": (.5, .25, 500), **(extra or {})}
    if path is not None:
        idx.routes = {"KAP305": path}
    data = dict(icao="A123AB", r="N123AB", t="P212", timestamp=when.timestamp(), trace=trace)
    if domestic:
        data.update(icao="781234", r="B-0101")
        reg = {"781234": ("B-0101", "P212")}
    airports = set(idx.positions) if domestic else {"LXA"}
    return list(ar.trace_rows(data, idx, airports, reg, TerminalIndex(idx.positions)))


def test_out_and_back_prove_each_sector_without_inventing_the_other():
    outbound, = recover(crossing())
    inbound, = recover(crossing(reverse=True, offset=2400))
    assert (outbound["origin"], outbound["destination"]) == ("AAA", "BBB")
    assert (inbound["origin"], inbound["destination"]) == ("BBB", "AAA")
    assert outbound["route_evidence"] == "observed_terminals" and outbound["status"] == "observed"
    assert "arr_time_actual" not in inbound and "dep_time_actual" not in outbound
    stop = [420, 0., .28, "ground", 0, 0, 0, 0, None]
    assert recover(crossing()+[stop]+crossing(reverse=True, offset=2400)) == [outbound, inbound]
    assert not recover(crossing()+[stop]+crossing(reverse=True, offset=600))
    assert ar.append_verified([], [outbound, inbound], DAY) == [outbound, inbound]
    assert ar.append_verified([outbound], [outbound, inbound], DAY) == [outbound, inbound]
    assert ar.append_verified([outbound], [dict(inbound, registration="N222AB")], DAY) == [outbound]
    assert ar.append_verified([inbound], [inbound], DAY) == [inbound]
    assert not ar.append_verified([], [inbound], DAY, [dict(inbound, captured_at=(AT-timedelta(hours=3)).isoformat())])
    assert not recover(crossing(), reg={"A123AB": ("N123AB", "C402")})


def test_unlisted_or_dateline_route_needs_attested_endpoints():
    row, = recover(crossing("CSC1234"), path=None, domestic=True)
    assert row["flight_no"] == "3U1234" and row["source"] == "adsb_trace"
    assert row["flight_date"] == DAY and row["registration"] == "B-0101"
    dt = AT.replace(hour=23, minute=58)
    leg, = recover(crossing(lon=179.9), path=None, lon=179.9, when=dt)
    assert leg["flight_date"] == DAY and leg["confirmed_at"].startswith("2026-12-29")
    assert not ar.append_verified([], [leg], "2026-12-29")
    assert not recover(crossing("CFS1234"), path=None)
    assert not recover(crossing("N123AB"), path=None)
    assert not recover(crossing(), path=())
    assert not recover(crossing(), path=("AAA", "CCC", "BBB"))
    assert not recover(crossing(), extra={"DDD": (0., .01, 1000)})


@pytest.mark.parametrize("problem", [
    "no_departure", "no_arrival", "nearby", "high", "ground", "change", "hole", "fast",
    "stale", "leg", "wrong_heading", "bad_nic", "mlat", "jump", "bad_time", "incomplete",
])
def test_never_use_one_sided_or_broken_traces(problem):
    points = deepcopy(crossing())
    if problem == "no_departure":
        points = points[2:]
    elif problem == "no_arrival":
        points = points[:-2]
    elif problem == "nearby":
        points[0][2] -= .25
        points[1][2] -= .25
    elif problem == "high":
        for p in points:
            p[3] += 5000
    elif problem == "ground":
        points[3][3] = "ground"
    elif problem == "change":
        points[3][8]["flight"] = "KAP145"
    elif problem == "hole":
        for p in points[3:]:
            p[0] += 500
    elif problem == "fast":
        points[3][4] = 415
    elif problem == "stale":
        for p in points[:2]:
            p[6] = 1
    elif problem == "leg":
        points[3][6] = 2
    elif problem == "wrong_heading":
        for p in points:
            p[5] = 270
    elif problem == "bad_nic":
        for p in points[:2]:
            p[8]["nic"] = 2
    elif problem == "mlat":
        for p in points:
            p[8]["type"] = "mlat"
    elif problem == "jump":
        points[3][1] += .6
    elif problem == "bad_time":
        points[4][0] = points[3][0]
    elif problem == "incomplete":
        points = points[:2]
    assert not recover(points)


def approach(reverse=False):
    points = []
    for i in range(20):
        # 11.1 km per 100 seconds. The last two fixes (8.9 and 20 km
        # from the field) establish descent, but neither reaches 6 km.
        alt = {0: 800, 1: 2050, 18: 3600, 19: 2200}.get(i, 14000)
        rate = 775 if i < 2 else -800 if i >= 18 else 0
        points.append([100*i, 0., .02 + .1*i, alt, 216., 90., 0, rate,
                       dict(flight="KAP305", type="adsb_icao", nic=8)])
    if reverse:
        points.reverse()
        for i, p in enumerate(points):
            p[0], p[5], p[7] = 100*i, 270., -p[7]
    return points


def evaluate(points, path=TURN, extra=None):
    idx = VrsBulkRouteIndex()
    idx.positions = {"AAA": (0., 0., 100), "BBB": (0., 2., 100), **(extra or {})}
    if path is not None:
        idx.routes = {"KAP305": path}
    return list(verified_segments(points, idx, TerminalIndex(idx.positions), "E170"))


def observed_flight():
    points = approach()
    points[-1][2:4] = [1.98, 1300]
    for p in points:
        p[0] += 120

    def taxi(time, lon):
        return [time, 0., lon, "ground", 18, 90., 0, 0, dict(flight="KAP305", type="adsb_icao", nic=8)]

    return [taxi(20, 0), taxi(80, .002), *points, taxi(2060, 2.), taxi(2090, 2.002)]


@pytest.mark.parametrize("cs,number,airline", [
    ("GJS3377", "G73377", "G7"), ("GJS498A", "G7498A", "G7"),
    ("IBE06HA", "IBE06HA", "IB"), ("WZZ5223", "W65223", "W6"),
    ("WZZ14GL", "WZZ14GL", "W6"), ("EXS39TC", "EXS39TC", "LS"),
])
def test_unlisted_operator_requires_airborne_terminals_and_named_ground_pair(cs, number, airline):
    points = observed_flight()
    for p in points:
        p[8]["flight"] = cs
    idx = VrsBulkRouteIndex()
    idx.positions = {"AAA": (0., 0., 100), "BBB": (0., 2., 100)}
    grid = TerminalIndex(idx.positions)
    data = dict(icao="A123AB", r="N123AB", t="E170", timestamp=AT.timestamp(), trace=points)
    row, = ar.trace_rows(data, idx, {"CTU"}, {"A123AB": ("N123AB", "E170")}, grid)
    assert (row["flight_no"], row["callsign"], row["airline_iata"]) == (number, cs, airline)
    assert (row["origin"], row["destination"]) == ("AAA", "BBB")
    assert ar.append_verified([row], [row], DAY) == [row]
    assert evaluate(points[2:], None) and evaluate(points[:-2], None)
    assert not evaluate(points[1:-1], None)
    points[0][8]["flight"] = "CSC1234"
    assert not evaluate(points[:-2], None)
    idx.routes[cs] = ()
    assert not list(verified_segments(points, idx, grid, "E170"))


def test_airport_pair_can_prove_a_reused_direct_number():
    points = observed_flight()
    assert evaluate(points, ("AAA", "CCC")) == [("KAP305", "AAA", "BBB", 120, 2020)]
    rolling = deepcopy(points[1])
    rolling[0], rolling[4] = 100, 125
    points.insert(2, rolling)
    idx = VrsBulkRouteIndex()
    idx.positions = {"AAA": (0., 0., 100), "BBB": (0., 2., 100), "CCC": (1., 2., 100)}
    idx.routes = {"KAP305": ("AAA", "CCC")}
    data = dict(icao="A123AB", r="N123AB", t="E170", timestamp=AT.timestamp(), trace=points)
    row, = ar.trace_rows(data, idx, {"CTU"}, {"A123AB": ("N123AB", "E170")}, TerminalIndex(idx.positions))
    assert row["origin"] == "AAA" and row["destination"] == "BBB"
    assert row["route_evidence"] == "observed_ground_pair" and row["standing_route"] == ["AAA", "CCC"]
    assert "archive_path" not in row and "arr_time_actual" not in row
    assert ar.append_verified([], [row], DAY) == [row]
    for old in (dict(row, destination="CCC"), dict(row, origin="CCC"), dict(row, registration="N124AB")):
        assert ar.append_verified([old], [row], DAY) == [old]


@pytest.mark.parametrize("issue", [
    "one_side", "one_fix", "age", "clock", "alias", "stale", "gap", "far", "bad_nic",
    "fast", "impossible", "mlat", "nearby_airport", "no_arrival", "incomplete", "via", "conflict",
])
def test_direct_route_conflict_must_have_independent_ground_proof(issue):
    points = observed_flight()
    changes = {"age": (0, 0, -500), "clock": (1, 0, 21), "stale": (0, 6, 1),
               "gap": (-2, 6, 2), "far": (-1, 2, 2.12), "fast": (-2, 4, 150),
               "no_arrival": (-3, 3, 5100), "incomplete": (9, 3, "ground"), "impossible": (-1, 4, 330)}
    path, extra = ("AAA", "CCC"), None
    if issue in changes:
        pos, field, value = changes[issue]
        points[pos][field] = value
    elif issue == "one_side":
        points = points[2:]
    elif issue == "one_fix":
        points.pop()
    elif issue == "alias":
        points[1][8]["flight"] = "KAP305A"
    elif issue == "bad_nic":
        points[-1][8]["nic"] = 4
    elif issue == "mlat":
        points[1][8]["type"] = "mlat"
    elif issue == "nearby_airport":
        extra = {"DDD": (0., 2.01, 100)}
    elif issue == "via":
        path = ("AAA", "CCC", "BBB")
    elif issue == "conflict":
        path = ()
    assert not evaluate(points, path, extra)


def test_verified_climb_and_approach_in_both_directions():
    assert evaluate(approach()) == [("KAP305", "AAA", "BBB", 0, 1900)]
    assert evaluate(approach(True)) == [("KAP305", "BBB", "AAA", 0, 1900)]
    # A single close terminal and a schedule alone are never sufficient.
    assert not evaluate(approach(), path=None)
    assert not evaluate(approach(), path=("AAA", "CCC", "BBB"))
    assert not evaluate(approach(), path=("AAA", "BBB", "AAA", "CCC"))
    assert not evaluate(approach(), extra={"CCC": (0., 1.81, 100)})
    assert not evaluate(approach(), extra={"BBB": (0., 2., float("nan"))})


@pytest.mark.parametrize("problem", [
    "both_far", "weak_descent", "climbing", "level", "high", "far", "speed",
    "no_name", "ground", "stale", "unreliable", "discontinuity", "too_few",
])
def test_extended_terminal_requires_independent_named_reports(problem):
    points = approach()
    if problem == "both_far":
        points[0][2] = .08
    elif problem == "weak_descent":
        points[-2][3] = 2300
    elif problem == "climbing":
        points[-1][7] = 600
    elif problem == "level":
        points[-2][7] = -150
    elif problem == "high":
        points[-1][3] = 3500
    elif problem == "far":
        points[-1][2] = 1.81
    elif problem == "speed":
        points[-1][0] = 1820
    elif problem == "no_name":
        points[-2][8] = None
    elif problem == "ground":
        points[-3][3] = "ground"
    elif problem == "stale":
        points[-2][6] = 1
    elif problem == "unreliable":
        points[-2][8]["nic"] = 4
    elif problem == "discontinuity":
        points[-3][6] = 2
    elif problem == "too_few":
        points = [points[i] for i in (0, 4, 8, 12, 16, 18, 19)]
    assert not evaluate(points)


def test_review_oldest_generation_first_and_remember_each_baseline(tmp_path):
    last, older = AT.date(), AT.date() - timedelta(days=1)
    today = AT.date() + timedelta(days=2)
    previous = dict(day=str(last), leg_version=5, added=300, prior_report=dict(leg_version=4),
                    reviews={str(last): dict(version=5, added=300, western=10)})
    for d in (last, older):
        (tmp_path / (str(d)+".json")).write_text("[]")
    assert plan.pending_reviews(today, previous, tmp_path) == [older, last]
    stats = dict(day=str(last), added=5, leg_version=plan.VERSION, net_legs={"western": 2})
    updated = plan.record_report(previous, stats, True, today)
    assert updated["reviews"][str(last)]["history"] == [previous["reviews"][str(last)]]
    assert updated["prior_report"]["leg_version"] == 5 and updated["prior_reports"] == [dict(leg_version=4)]
    assert plan.pending_reviews(today, updated, tmp_path) == [older]


def test_oldest_v6_snapshot_precedes_other_upgrades_but_never_a_daily_release(tmp_path):
    today = AT.date()
    dates = [today - timedelta(days=n) for n in (1, 2, 9, 10, 11)]
    for day in dates:
        (tmp_path / f"{day}.json").write_text("[]")
    reviews = {str(day): dict(version=6, total=20) for day in dates}
    state = dict(day=str(dates[0]), leg_version=6, reviews=reviews)
    assert plan.pending_reviews(today, state, tmp_path) == dates[3::-1]
    assert plan.select_day(AT.replace(hour=15), state, tmp_path) == (dates[3], True)
    assert plan.select_day(AT.replace(hour=15), dict(state, day=str(dates[1])), tmp_path) == (dates[0], False)
    report = dict(day=str(dates[3]), added=1, leg_version=plan.VERSION, net_legs={"total": 2})
    done = plan.record_report(state, report, True, today)
    assert done["reviews"][str(dates[3])]["history"] == [reviews[str(dates[3])]]
    assert plan.pending_reviews(today, done, tmp_path) == dates[2::-1]


def test_finish_outstanding_older_operator_pass_before_repeating_recent_dates(tmp_path):
    today = AT.date()
    dates = [today - timedelta(days=n) for n in (1, 2, 3, 4, 10)]
    for day in dates:
        (tmp_path / f"{day}.json").write_text("[]")
    versions = (plan.VERSION, 9, 8, 10, 10)
    reviews = {str(day): dict(version=v) for day, v in zip(dates, versions)}
    state = dict(day=str(dates[0]), leg_version=plan.VERSION, reviews=reviews)
    assert plan.pending_reviews(today, state, tmp_path) == [dates[2], dates[1], dates[4], dates[3]]


def test_archive_cannot_drop_a_confirmed_leg_or_change_its_registration():
    original, = recover(crossing())
    check_replay([original], [original], DAY)
    check_replay([dict(original, registration="")], [original], DAY)
    for proposal in [[], [dict(original, destination="CCC")], [dict(original, registration="N555ZZ")],
                     [dict(original, status="route_pending")], [dict(original, actual_aircraft="UNKNOWN")],
                     [dict(original, actual_aircraft="A35K" if original["actual_aircraft"] != "A35K" else "B738")]]:
        with pytest.raises(ValueError, match="discard"):
            check_replay([original], proposal, DAY)
