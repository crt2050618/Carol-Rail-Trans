"""A dated arrival without an airframe is evidence, never a statistics row."""
import asyncio
from datetime import datetime, timedelta
import json

import pytest

from backend import movement_history as h
from backend.flight_legs import PENDING
from backend.services.cloud_git import save_rows
from build_pages import build_pages
import movement_feed as m
import western_feed as w


NOW = datetime(2026, 12, 28, 9, tzinfo=w.BJT)
DAY = "2026-12-27"
LEG = w.Leg("airline_cz", "CZ6809", "URC", "KHG",
            *(datetime.fromisoformat(DAY + "T" + t + "+08:00") for t in ("20:45", "20:50", "22:32")))
ROW = w.receipt(LEG)
CHECK = (LEG.source, DAY, LEG.number, [ROW])
TYPED = ("CZ6809", "URC", "KHG")
TAILS = {"B-1234": ("B738", "780123")}
APS = {"KHG", "URC"}


def test_union_is_idempotent_and_excludes_bad_dates_schedules_and_duplicate_times(tmp_path):
    bad = [*ROW[:5], "", *ROW[6:]]
    h.store(tmp_path, [CHECK, CHECK, ("airline_3u", DAY, "3U8693", []),
                       ("airline_cz", DAY, "CZ6809", [bad]),
                       ("airline_cz", DAY, "CZ6809", [[*ROW[:4], ROW[5], ROW[4], "", ""]]),
                       ("airline_cz", DAY, "CZ9999", [[*ROW[:5], DAY+"T22:53:00+08:00", "", ""]]),
                       ("airline_tv", DAY, "TV9874", [ROW])], NOW)
    saved = tmp_path / (DAY+".json")
    data = saved.read_bytes()
    h.store(tmp_path, [CHECK], NOW)
    assert saved.read_bytes() == data
    checked, arrivals = h.read_day(tmp_path, DAY)
    assert checked == {"CZ6809", "3U8693", "TV9874"}
    assert h.unambiguous(arrivals) == {tuple(ROW[:6])}
    second = [*ROW[:5], DAY+"T22:53:00+08:00", "", ""]
    h.store(tmp_path, [(*CHECK[:3], [second])], NOW)
    _, arrivals = h.read_day(tmp_path, DAY)
    assert len(arrivals) == 2 and not h.unambiguous(arrivals)
    saved.write_text('{"broken":true}', encoding="utf8")
    with pytest.raises(ValueError):
        h.store(tmp_path, [CHECK], NOW)
    assert saved.read_text(encoding="utf8") == '{"broken":true}'
    with pytest.raises(ValueError):
        h.read_day(tmp_path, "../2026-12-27")


def test_desktop_rollover_scope_and_suppression_by_exact_leg_only(tmp_path):
    late = [*ROW[:5], "2026-12-28T00:10:00+08:00", "", ""]
    h.store(tmp_path, [(*CHECK[:3], [late])], NOW)
    def retrieve(cutoff=DAY, typed=()):
        return h.local_pending([tmp_path, tmp_path/"empty", tmp_path], "CZ6809", cutoff, "2026-12-28", typed)
    assert retrieve(typed={(DAY, "KHG", "URC")}) == [[DAY, "URC", "KHG", "20:50", "00:10(+1)"]]
    assert not retrieve(typed={(DAY, "URC", "KHG")})
    assert not retrieve("2026-12-28")
    assert not h.local_pending([tmp_path], "CZ1234", DAY, DAY, ())


def test_route_only_movements_have_no_weight_and_follow_city_direction_dates(tmp_path, monkeypatch):
    from backend.database import init_db, get_conn, upsert_flight_record
    from backend.services import analytics as a
    monkeypatch.setattr(a, "_today", lambda: NOW.date())
    db = tmp_path / "routes.db"
    init_db(db)
    roots = (tmp_path / "repo", tmp_path / "mirror")
    for path in roots:
        h.store(path, [CHECK, CHECK], NOW)

    def route(origin="URC", dest="KHG", both=False, cities=True):
        return a.compare_route(origin, dest, bidirectional=both, days=7, same_city=cities,
                               db_path=db, movement_roots=roots)

    sample = {"CZ6809": [[DAY, "URC", "KHG", "20:50", "22:32"]]}
    result = route()
    assert not result["flights"] and result["flight_count"] == 0
    assert result["best_widebody"] is None and result["most_stable"] is None
    assert result["awaiting_aircraft"] == sample
    assert not route("KHG", "URC")["awaiting_aircraft"]
    assert route("KHG", "URC", True)["awaiting_aircraft"] == sample

    def check(fn, origin, destination):
        return LEG.source, DAY, fn, [[fn, origin, destination, *ROW[3:]]]
    h.store(roots[1], [check("CZ6900", "TFU", "KHG")], NOW)
    assert route("CTU")["awaiting_aircraft"] == {"CZ6900": [[DAY, "TFU", "KHG", "20:50", "22:32"]]}
    assert not route("CTU", cities=False)["awaiting_aircraft"]
    h.store(roots[0], [check("CZ6900", "TFU", "URC")], NOW)
    assert not route("CTU")["awaiting_aircraft"]

    def record(day):
        with get_conn(db) as conn:
            upsert_flight_record(conn, dict(flight_no="CZ6809", flight_date=day, origin="URC", destination="KHG",
                                            actual_aircraft="B738", source="adsb_lol", registration="B-1234"))

    record("2026-12-28")
    expected = a.compare_route("URC", "KHG", days=7, db_path=db)
    mixed = route()
    assert mixed["awaiting_aircraft"] == sample
    assert mixed["flights"] == expected["flights"] and mixed["flight_count"] == 1
    record(DAY)
    assert not route()["awaiting_aircraft"]
    monkeypatch.setattr(a, "_today", lambda: (NOW + timedelta(days=10)).date())
    assert not route()["awaiting_aircraft"]


def test_original_misses_are_directed_leads_and_no_result_is_not_a_flight(tmp_path):
    assert len(h.WATCH) == 30
    assert h.targets("airline_cz", "KHGURC") == ["CZ6810", "CZ8604"]
    assert h.targets("airline_cz", "URCKHG") == ["CZ6809"]
    state = {"jobs": [["URCKHG", 1], ["CZ6809",1]], "cursor": 0}
    w.save_check(state, "airline_cz", DAY, "URCKHG", [], 1)
    assert state["jobs"].count(["CZ6809",1]) == 1
    batch = ([], [], {"airline_cz": state})
    m.track_arrivals(NOW, {}, tmp_path/"flights", batch, APS, {})
    assert not state.get("checks")
    checked, arrivals = h.read_day(tmp_path/"movements", DAY)
    assert checked == {"CZ6809"} and not arrivals and not batch[0]
    stats = h.summarize(DAY, checked, arrivals, {TYPED})
    assert stats["watch_observed"] == 1 and stats["watch_checked"] == 1
    assert not stats["watch_arrivals"] and not stats["identified"]
    stats = h.summarize(DAY, checked, {tuple(ROW)}, {("CZ6809", "KHG", "URC")})
    assert stats["watch_arrivals"] == 1 and not stats["watch_identified"]
    report = h.recent([stats, dict(stats, day=str(NOW.date())), dict(stats,day="2026-12-13")], NOW.date())
    assert report["arrivals"] == 1 and report["days"] == [stats]


def test_slow_history_review_does_not_guess_from_a_different_leg(tmp_path):
    directory = tmp_path/"flights"
    h.store(tmp_path/"movements", [CHECK], NOW)
    path = directory/(DAY+".json")
    hit = dict(flight_no="CZ6809", callsign="CSN6809", flight_date=DAY, registration="B-1234",
               icao_hex="780123", actual_aircraft="B738", source="adsb_lol", status=PENDING,
               origin="URC", destination="XIY", captured_at=DAY+"T22:31:55+08:00")
    save_rows(path, [hit])
    later = NOW + timedelta(days=9)
    assert not w.review_saved(directory, DAY, APS, TAILS, later)
    save_rows(path, [dict(hit, captured_at=DAY+"T21:15:00+08:00")])
    event, = w.review_saved(directory, DAY, APS, TAILS, later)
    assert (event["flight_no"], event["origin"], event["destination"]) == TYPED
    assert event["registration"] == "B-1234" and event["registration_source"] == "adsb_lol"
    save_rows(path, [event])
    assert not w.review_saved(directory, DAY, APS, TAILS, later)


def test_failed_form_does_not_count_as_checked_and_retry_queue_stays_bounded(monkeypatch, tmp_path):
    async def failed(*args):
        raise ValueError("not a status response")
    monkeypatch.setattr(w, "request_status", failed)
    directory = tmp_path/"flights"
    for age in range(1, 8):
        save_rows(directory / (str(NOW.date() - timedelta(days=age))+".json"), [])
    jobs = [[str(n),1] for n in range(144)]
    planned = w.monitor_plan(jobs, "airline_cz", NOW.date(), directory)
    assert len(planned) == 144 and any(age == 7 for fn, age in planned)
    assert len({tuple(job) for job in planned}) == len(planned)
    state = {"jobs": [["URCKHG", 1]], "day": str(NOW.date()), "cursor": 0, "checked": 0}
    with pytest.raises(ValueError):
        asyncio.run(w.collect(None, "airline_cz", state, NOW, directory, None, APS, TAILS, []))
    assert "checks" not in state


def test_pages_takeoff_is_temporary_even_when_type_is_unknown(tmp_path, monkeypatch):
    import build_pages as pages

    class SnapshotTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)
    monkeypatch.setattr(pages, "datetime", SnapshotTime)
    status_path = tmp_path / "latest_status.json"
    monkeypatch.setattr(pages, "STATUS_PATH", status_path)
    day = str(NOW.date())
    marker = [LEG.number, NOW.replace(hour=8).isoformat(), NOW.isoformat()]
    watch = {"day": day, "departures": {"URCKHG": [marker]},
             "cancellations": {"URCKHG": [marker, ["CZ6803", *marker[1:]]],
                               "URCCTU": [["CZ1111", *marker[1:]]]}}
    state = {"movement_feed": {"airline_cz": {"today_watch": watch}}}
    status_path.write_text(json.dumps(state))
    directory = tmp_path / "flights"
    save_rows(directory / (day + ".json"), [dict(
        flight_date=day, flight_no="CZ1111", origin="URC", destination="CTU",
        actual_aircraft="B738", source="adsb_lol")])

    def view():
        pages.build_pages(tmp_path / "site", directory)
        result = json.loads((tmp_path / "site/data/index.json").read_bytes())
        assert result["stats"]["total_records"] == 1
        assert "today_watch" not in result["cloud_status"]["movement_feed"]["airline_cz"]
        return result
    before = view()
    assert before["board_departures"] == {LEG.number:[[day,"URC","KHG","08:00","09:00"]]}
    assert before["board_cancellations"] == {"CZ6803": [[day,"URC","KHG","08:00","09:00"]]}
    assert not before["awaiting_aircraft"] and not before["landing_times"]
    receipt = [*TYPED, day+"T07:45:00+08:00", day+"T08:00:00+08:00",
               day+"T08:59:00+08:00", "", ""]
    h.store(tmp_path/"movements", [(LEG.source, day, LEG.number, [receipt])], NOW)
    after = view()
    assert not after["board_departures"]
    assert after["board_cancellations"] == before["board_cancellations"]
    assert after["awaiting_aircraft"] == {LEG.number:[[day,"URC","KHG","08:00","08:59"]]}
    assert not after["landing_times"]


def test_pages_evidence_only_never_enters_stats_and_disappears_after_recovery(tmp_path):
    now = datetime.now(h.BJT)
    day = str(now.date() - timedelta(days=1))
    entry = [v.replace(DAY, day) for v in ROW]
    h.store(tmp_path/"movements", [(LEG.source, day, LEG.number, [entry])], now)
    path = tmp_path/"flights"/(day+".json")
    other = dict(flight_date=day, flight_no=LEG.number, origin="KHG", destination="URC",
                 actual_aircraft="B738", source="airline_cz")
    for typed in (False, True):
        rows = [other] + ([dict(other, origin="URC", destination="KHG")] if typed else [])
        save_rows(path, rows)
        build_pages(tmp_path/"site", tmp_path/"flights")
        bundle = json.loads((tmp_path/"site/data/index.json").read_bytes())
        assert bundle["stats"]["total_records"] == len(rows)
        assert bundle["movement_coverage"]["arrivals"] == 1
        assert bundle["movement_coverage"]["identified"] == int(typed)
        assert bundle["awaiting_aircraft"] == ({} if typed else {
            LEG.number: [[day, "URC", "KHG", "20:50", "22:32"]]})
        assert "scheduled" not in bundle["awaiting_aircraft"]
        assert bundle["landing_times"] == ({
            LEG.number: [[day, "URC", "KHG", "20:50", "22:32"]]} if typed else {})
        pending, landed = h.local_times([tmp_path/"movements"], LEG.number, day, day,
                                        {(day,"URC","KHG")} if typed else set())
        assert pending == bundle["awaiting_aircraft"].get(LEG.number, [])
        assert landed == bundle["landing_times"].get(LEG.number, [])
