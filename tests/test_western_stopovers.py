"""A timed radar hit outside a known leg may justify another query, never a route."""
import asyncio
from collections import Counter
from datetime import datetime
import json

import pytest

from backend import movement_history as history
from backend.flight_legs import PENDING, visible_rows
from backend.services.cloud_git import merge_rows, read_rows, save_rows
from backend.services.providers import VrsBulkRouteIndex
import movement_feed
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


def stopover():
    raw = radar(origin="CAN", destination="HPG")
    fix = int(datetime.fromisoformat(DAY+"T13:42+08:00").timestamp())
    raw["radar_times"] = [[fix, "adsb_fi"]]
    second = ("CZ6683", "URC", "KHN", DAY+"T11:00+08:00", DAY+"T11:10+08:00",
              DAY+"T15:55+08:00", "", "")
    leg = feed.Leg(CZ, *second[:3], *map(datetime.fromisoformat, second[3:6]))
    event = feed.identify(leg, feed.radar_index([raw]), {"B-1782": ("B738", "780DAE")}, NOW)
    return raw, event, {arrival(), second}


def prior_route(tmp_path, day, numbers, *, partial=False):
    _, _, legs = stopover()
    records = set()
    for fn in numbers:
        for row in legs:
            if not partial or row[1] == "KHG":
                records.add((fn, *(s.replace(DAY, day) for s in row[1:])))
    history.write_day(tmp_path / "movements", day, set(), records)


def test_disjoint_yesterday_labels_get_at_most_two_existing_slots_and_no_new_evidence(tmp_path):
    numbers = [f"CZ{6100+i}" for i in range(6)]
    path, state = setup_queue(tmp_path, numbers)
    history.write_day(tmp_path / "movements", DAY, set(), set())
    prior_route(tmp_path, "2026-12-29", numbers)
    rows = [radar(fn, origin="CAN", destination="HPG") for fn in numbers]
    target = path / (DAY+".json")
    save_rows(target, rows)
    before = target.read_bytes()
    jobs = list(state["jobs"])
    state.update(attempts=1)
    feed.prioritize_stopovers(CZ, state, NOW, path, AIRPORTS | {"CAN", "HPG"})
    selected = state["today_watch"]["stopover_review"]["selected"]
    assert len(selected) == 2 and all(fn in numbers and age == 1 for fn, age in selected)
    assert state["jobs"][:25] == jobs[:25] and state["jobs"][25:29:2] == selected
    assert state["today_watch"]["pending"] == [[900, "KHGURC"]]
    assert sorted(state["jobs"]) == sorted(jobs) and state["today_watch"]["used"] == 28
    assert target.read_bytes() == before
    assert history.read_day(tmp_path / "movements", DAY) == (set(), set())
    assert movement_feed.isolate_stale_routes(rows, ()) == rows


@pytest.mark.parametrize("changes", [
    {"callsign": "CSN9999"}, {"status": PENDING}, {"source": "manual_import"},
    {"registration": ""}, {"icao_hex": ""}, {"flight_date": "2026-12-30"},
    {"captured_at": "2026-12-30T03:12+08:00"}, {"captured_at": DAY+"T12:37"},
    {"origin": "KHG"}, {"destination": "SIN"}, {"capture_method": "archive_segment"},
    {"prior_observations": [{"source": "adsb_fi"}]},
])
def test_disjoint_lead_rejects_weak_non_domestic_or_adjacent_fixes(tmp_path, changes):
    directory, _ = setup_queue(tmp_path)
    prior_route(tmp_path, "2026-12-29", ["CZ6683"])
    raw = dict(stopover()[0], **changes)
    raw.pop("radar_times", None)
    assert not feed._disjoint_leads(CZ, DAY, [raw], [], directory, AIRPORTS | {"CAN", "HPG"}, {("CZ6683", 1)})


def test_disjoint_lead_requires_an_unanswered_slot_and_the_latest_actual_itinerary(tmp_path):
    folder, _ = setup_queue(tmp_path)
    prior_route(tmp_path, "2026-12-28", ["CZ6683"])
    raw = stopover()[0]

    def find(saved=(), rows=(raw,), age=1, source=CZ):
        return feed._disjoint_leads(source, DAY, rows, saved, folder, AIRPORTS | {"CAN", "HPG"}, {("CZ6683", age)})

    assert find() == {"CZ6683"}
    assert not find(saved=[arrival()]) and not find(rows=[raw, raw])
    assert not find(age=2) and not find(source="airline_tv")
    prior_route(tmp_path, "2026-12-29", ["CZ6683"], partial=True)
    assert not find()
    (folder.parent / "movements" / "2026-12-30.json").write_text("{", encoding="utf-8")
    assert not find()


def test_exact_fix_and_two_airline_legs_can_correct_disjoint_stale_route_losslessly(tmp_path):
    raw, event, receipts = stopover()
    assert event["registration_source"] == "adsb_fi" and event["radar_captured_at"][11:16] == "13:42"
    directory = tmp_path / "flights"
    path = directory / (DAY+".json")
    save_rows(path, [raw])
    history.store(tmp_path / "movements", [(CZ, DAY, "CZ6683", receipts)], NOW)
    movement_feed.reconcile(NOW, directory, [], VrsBulkRouteIndex(), ([event], [], {CZ: {}}))
    rows = read_rows(path.read_bytes(), DAY)
    retained = next(r for r in rows if r["origin"] == "CAN")
    assert retained["status"] == PENDING and retained["route_review"] == "stopover_overlap"
    assert retained["prior_observations"] == [raw]
    assert movement_feed.isolate_stale_routes(rows, receipts) == rows
    for merged in (rows, merge_rows(rows, [raw]), merge_rows([raw], rows)):
        assert len(merged) == 2
        assert list(visible_rows(merged, DAY)) == [event]


def corrected_plateau_flight():
    # TV6050 on Dec 30. The precise donor fix survives only in the earlier report.
    day = "2026-12-30"
    def receipt(a, b, sched, off, on):
        clocks = [day + "T" + clock + "+08:00" for clock in (sched, off, on)]
        return ("TV6050", a, b, *clocks, "", "")

    first = receipt("XUZ", "YBP", "16:50", "16:52", "19:28")
    second = receipt("YBP", "KMG", "20:10", "20:23", "22:25")
    prior = radar("TV6050", day, origin="NKG", destination="XNN", registration="B-320G",
                  icao_hex="7819DA", actual_aircraft="A19N", captured_at=day+"T17:57:53+08:00",
                  radar_times=[[1798624739, "adsb_fi"]])
    raw = dict(prior, actual_aircraft="A319", captured_at=day+"T18:23:01+08:00",
               radar_times=[], prior_observations=[prior])
    leg = feed.Leg("airline_tv", *first[:3], *map(datetime.fromisoformat, first[3:6]))
    event = feed.identify(leg, feed.radar_index([raw]), {"B-320G": ("A19N", "7819DA")}, NOW)
    return raw, event, {first, second}


def test_verified_airframe_correction_preserves_all_fixes_and_stale_label():
    raw, event, receipts = corrected_plateau_flight()
    assert event["model_source"] == "airframe_reference" and event["actual_aircraft"] == "A319"
    assert event["radar_captured_at"][11:19] == "17:58:59"
    rows = movement_feed.isolate_stale_routes([raw, event], receipts)
    retained = rows[0]
    assert retained["status"] == PENDING and retained["route_review"] == "stopover_overlap"
    assert (retained["confirmed_origin"], retained["confirmed_destination"]) == ("XUZ", "YBP")
    assert retained["prior_observations"] == raw["prior_observations"] + [
        {k: v for k, v in raw.items() if k != "prior_observations"}]
    assert movement_feed.isolate_stale_routes(rows, receipts) == rows
    for merged in (rows, merge_rows(rows, [raw]), merge_rows([raw], rows)):
        assert list(visible_rows(merged, raw["flight_date"])) == [event]


def test_corrected_overlap_rejects_uncorroborated_or_mixed_fixes():
    raw, event, receipts = corrected_plateau_flight()
    old = raw["prior_observations"][0]
    for change in ({"source": "manual_import"}, {"origin": "URC"}, {"destination": "KMG"},
                   {"callsign": "TBA6049"}, {"flight_no": "TV6049"}, {"icao_hex": "7819DB"},
                   {"registration": "B-320F"}, {"flight_date": DAY}, {"actual_aircraft": "A319"},
                   {"prior_observations": [old]}, {"status": "landed"}, {"dep_time_actual": "16:52"},
                   {"captured_at": "2026-12-30T21:00:00+08:00"}, {"radar_times": []},
                   {"radar_times": old["radar_times"] + [[1798635600, "adsb_lol"]]}):
        pair = [dict(raw, prior_observations=[dict(old, **change)]), event]
        assert movement_feed.isolate_stale_routes(pair, receipts) == pair
    for change in ({"model_url": "unverified"}, {"model_source": "tar1090"}, {"actual_aircraft": "A19N"}):
        pair = [raw, dict(event, **change)]
        assert movement_feed.isolate_stale_routes(pair, receipts) == pair
    for change in ({"model_url": "unverified"}, {"actual_aircraft": "A321"},
                   {"prior_observations": [old, None]}, {"status": "scheduled"}):
        pair = [dict(raw, **change), event]
        assert movement_feed.isolate_stale_routes(pair, receipts) == pair


def test_stale_label_needs_matching_donor_and_two_unambiguous_consecutive_legs(tmp_path):
    raw, event, receipts = stopover()
    pair = [raw, event]
    second = next(r for r in receipts if r[1] == "URC")
    for clocks in ([], [second], [second, arrival(), (*arrival()[:5], DAY+"T10:00+08:00", "", "")],
                   [second, ("CZ6683", "KHG", "KRY", *arrival()[3:])],
                   [second, (*arrival()[:5], DAY+"T11:06+08:00", "", "")]):
        assert movement_feed.isolate_stale_routes(pair, clocks) == pair
    for change in ({"registration_source": "adsb_lol"}, {"radar_captured_at": DAY+"T13:07+08:00"},
                   {"model_source": "airline_cz"}, {"dep_time_actual": "11:12"},
                   {"source": "airline_tv"}, {"status": "scheduled"}, {"registration": "B-1001"},
                   {"split_registration": "B-1782"}, {"icao_hex": "780DEF"}, {"actual_aircraft": "B38M"}):
        pair = [raw, dict(event, **change)]
        assert movement_feed.isolate_stale_routes(pair, receipts) == pair
    for change in ({"origin": "KHG"}, {"destination": "URC"}, {"prior_observations": [radar()]},
                   {"source": "manual_import"}, {"captured_at": DAY+"T11:11+08:00"},
                   {"radar_times": []}, {"callsign": "CSN0001"}):
        pair = [dict(raw, **change), event]
        assert movement_feed.isolate_stale_routes(pair, receipts) == pair
    path = tmp_path / "flights" / (DAY+".json")
    save_rows(path, [raw])
    (tmp_path / "movements").mkdir()
    (tmp_path / "movements" / path.name).write_text("{}", encoding="utf8")
    movement_feed.reconcile(NOW, path.parent, [], VrsBulkRouteIndex(), ([event], [], {CZ: {}}))
    assert list(visible_rows(read_rows(path.read_bytes(), DAY), DAY)) == [raw, event]
