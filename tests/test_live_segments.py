"""Synthetic geometry for the two-sweep mainland stopover gate."""
from datetime import datetime, timedelta
import json

import pytest

import live_segments as live
from backend.flight_legs import PENDING, apply_evidence, observed, visible_rows
from backend.services.providers import AdsbLolProvider, VrsBulkRouteIndex
from radar_buffer import BJT


START = datetime(2026, 12, 30, 13, 10, tzinfo=BJT)
DAY = START.date().isoformat()
CS, REG, HX = "CSN6966", "B-30AJ", "7817B5"
AIRFRAMES = {HX: (REG, "A20N"), "7817B6": ("B-30AK", "A20N")}


def routes():
    index = VrsBulkRouteIndex()
    index.routes = {CS: ("AAA", "BBB", "CCC")}
    index.positions = {"AAA": (30, 100, 120), "BBB": (37, 100, 250), "CCC": (37, 109, 500)}
    return index


def fix(t, **replace):
    item = dict(source="adsb_lol", callsign=CS, registration=REG, hex=HX, aircraft_icao="A20N",
                lat=31 + t / 450, lon=100, track=0, alt_baro=29100, ground_speed=480,
                snapshot_time=START.timestamp() + t, seen_sec=2, seen_pos=2, nic=8,
                position_type="adsb_icao")
    return {**item, **replace}


def pending():
    return observed("CZ6966", DAY, "", "", "A20N", "adsb_lol", START, REG, HX, status=PENDING)


def run(t, samples, state=None, rows=None, yesterday=(), index=None, now=None, airports=None):
    index = index or routes()
    return live.supplement(samples, rows if rows is not None else [pending()], yesterday, index,
                           set(index.positions) if airports is None else airports,
                           AIRFRAMES, now or START + timedelta(seconds=t), state)


def test_resolve_one_leg_without_guessing_other_or_recording_track():
    first = fix(0)
    rows, state = run(0, [first, fix(0, source="adsb_fi")])
    assert rows == [pending()] and not state["added"]
    assert len(state["checkpoints"]) == 1
    assert 31 not in state["checkpoints"][0] and 100 not in state["checkpoints"][0]
    rows, state = run(60, [fix(60)], json.loads(json.dumps(state)))
    assert state["checkpoints"][0][5] == first["snapshot_time"] - 2
    rows, state = run(600, [fix(600, source="adsb_fi")], state)
    assert state == {"checkpoints": [], "added": 1}
    assert len(rows) == 2 and rows[0] == pending()
    row, = visible_rows(rows, DAY)
    assert (row["origin"], row["destination"], row["status"]) == ("AAA", "BBB", "observed")
    assert row["source"] == live.SOURCE and "arr_time_actual" not in row
    assert row["callsign"] == CS and row["registration"] == REG and row["icao_hex"] == HX
    assert row["confirmed_at"] == "2026-12-30T13:19:58+08:00"
    assert [v[1] for v in row["radar_times"]] == ["adsb_lol", "adsb_fi"]
    # Another sweep cannot duplicate or change a visible leg.
    same, st = run(1200, [fix(1200)], run(600, [fix(600)])[1], rows)
    assert same == rows and st["added"] == 0
    airport = dict(row, source="airport_xmn", status="departed")
    assert apply_evidence(rows, [dict(airport, icao_hex="7817B6")]) == rows
    confirmed = apply_evidence(rows, [airport])
    assert confirmed[1]["source"] == "airport_xmn" and confirmed[1]["prior_observations"] == [row]


@pytest.mark.parametrize("replace", [
    {"seen_sec": 90}, {"seen_pos": 90}, {"nic": 3}, {"position_type": "mlat"},
    {"track": 182}, {"alt_baro": "ground"}, {"lat": float("nan")}, {"source": "opensky"},
    {"hex": "000000"}, {"registration": "B-30AK"}, {"aircraft_icao": "B738"},
    {"snapshot_time": START.timestamp() - 181}, {"lat": 31.1}, {"lat": 33.2},
    {"hex": "7817B6", "registration": "B-30AK"},
])
def test_reject_stale_conflicting_or_implausible_second_fix(replace):
    _, state = run(0, [fix(0)])
    rows, result = run(600, [fix(600, **replace)], state, rows=[])
    assert not rows and result["added"] == 0


def test_no_overlap_motion_shortcut_or_overnight_duplicate():
    _, state = run(0, [fix(0)])
    assert not run(60, [fix(60)], state)[1]["added"]
    assert not run(1350, [fix(1350)], state)[1]["added"]
    assert not run(600, [fix(600), fix(600, hex="7817B6", registration="B-30AK")], state)[1]["added"]
    assert not run(600, [fix(600)], state, [dict(pending(), registration="B-30AK")])[1]["added"]
    assert not run(600, [fix(600)], state, [dict(pending(), flight_no="CZ1234")])[1]["added"]
    now = START.replace(hour=6)
    early = dict(fix(0), snapshot_time=now.timestamp())
    _, state = run(0, [early], now=now)
    last = dict(pending(), origin="AAA", destination="BBB", captured_at="2026-12-29T23:25:00+08:00")
    _, result = run(600, [dict(fix(600), snapshot_time=now.timestamp() + 600)], state,
                    yesterday=[last], now=now + timedelta(seconds=600))
    assert result["added"] == 0


def test_revalidate_saved_data_and_recognize_possible_direct_overflight():
    _, state = run(0, [fix(0)])
    original, = state["checkpoints"]
    for bad in [None, "unknown", [original, original], [original[:2]], [[*original[:6], "AAA", "CCC", 1, 1, 450]],
                [[*original[:5], 10**1000, *original[6:]]], [[*original[:8], 10, 1, 480]]]:
        assert not run(600, [fix(600)], {"checkpoints": bad})[1]["added"]
    index = routes()
    index.positions["CCC"] = (42, 100, 320)
    assert run(600, [fix(600)], state, index=index)[1] == {"checkpoints": [], "added": 0}
    index = routes()
    index.routes[CS] = ("AAA", "BBB", "DDD")
    index.positions["DDD"] = index.positions["CCC"]
    assert not run(600, [fix(600)], state, index=index)[1]["added"]
    assert not run(600, [fix(600)], state, airports={"AAA", "BBB"})[1]["added"]


def test_concurrent_confirmations_keep_both_time_pairs_but_one_result():
    from backend.flight_dedupe import deduplicate
    from backend.services.cloud_git import merge_rows

    def confirm(t):
        _, state = run(t, [fix(t)])
        rows, _ = run(t + 300, [fix(t + 300)], state)
        return rows[-1]

    earlier, later = confirm(0), confirm(600)
    assert earlier["radar_times"] != later["radar_times"]
    for merge in (merge_rows, deduplicate):
        row, = merge([earlier, later])
        assert row == dict(later, prior_observations=[earlier])
        assert merge([later, earlier]) == [row]
        assert merge([row, earlier, later, row]) == [row]
        assert list(visible_rows([pending(), row], DAY)) == [row]
        # If actual clocks arrive independently, the observation window
        # stays with its two radar measurements.
        board = {k: v for k, v in later.items() if k not in ("confirmed_at", "radar_times")}
        board.update(source="airline_cz", status="landed", arr_time_actual="15:34")
        resolved, = merge([row, board])
        assert resolved == dict(board, prior_observations=[earlier, later])


def test_raw_position_quality_is_kept_with_the_normalized_hit():
    item = AdsbLolProvider(cloud=True)._normalize_ac(
        {"type": "adsb_icao", "nic": 8, "seen_pos": 1.2, "t": "A20N", "hex": HX, "r": REG}, "adsb_fi")
    assert (item["position_type"], item["nic"], item["seen_pos"]) == ("adsb_icao", 8, 1.2)
