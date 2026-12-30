"""Offline public-board fixtures. No network, cookies or live credentials."""
import asyncio
from datetime import datetime, timedelta
import json

import httpx
import pytest

import archive_collect
import movement_feed as m
import radar_buffer
from backend.database import get_conn, init_db, upsert_flight_record
from backend.flight_legs import PENDING, apply_evidence, mark_unresolved, visible_rows
from backend.services.analytics import analyze_flight_pattern, compare_route
from backend.services.cloud_git import merge_rows, read_rows, save_rows
from backend.services.cloud_sync import _sync_snapshots
from backend.services.providers import VrsBulkRouteIndex

NOW = datetime(2026, 12, 28, 10, tzinfo=m.BJT)
DAY = "2026-12-26"
AIRPORTS = {"NGQ", "HTN", "URC", "CTU", "LZY", "HYN", "CKG", "SHS"}
FLEET = {"780001": ("B-5813", "B738"), "780002": ("B-1234", "A320")}
RADAR = dict(flight_no="8L9994", callsign="LKE9994", flight_date=DAY, origin="NGQ",
             destination="URC", source="adsb_fi", actual_aircraft="A320", registration="B-1234",
             icao_hex="780002", captured_at=DAY + "T12:00:00+08:00")


def details(a="NGQ", b="HTN", reg="B5813", dep="10:30", arr="12:10", status="ARRIVED", **extra):
    fields = dict(AirLine="8L", FlightNumber="9994", Departure=a, Arrival=b,
                  FlightStatus=status, DepartureDate=DAY)
    fields["Equipment/AircraftTailNumber"] = reg
    fields["DepartureDateTime/Scheduled"] = DAY + "T" + dep + ":00"
    fields.update(extra)
    body = "".join(f'<input name="FlightDetails/Flight$1$/{k}" value="{v}">' for k, v in fields.items())
    return ('<div class="flight-info-wrap flight-bounds"><div class="trip-status arrived"></div>'
            f'<div>实际离地</div><div class="result-time">{dep}</div>'
            f'<div>实际到港</div><div class="result-time">{arr}</div>'
            f'<form name="flightDetailsForm">{body}</form></div>')


def parse(text):
    return m.hna_rows(text, "8L9994", DAY, AIRPORTS, m.tail_index(FLEET), NOW)


def test_through_flight_swap_and_overnight():
    first, second = details(), details("HTN", "URC", "B1234", "23:50", "01:20")
    summary = details(b="URC").replace("</form>", '<input name="FlightDetails/Flight$2$/Arrival" value="URC"></form>')
    rows = parse(summary + first + second)
    assert [(r["origin"], r["destination"], r["registration"], r["actual_aircraft"]) for r in rows] == [
        ("NGQ", "HTN", "B-5813", "B738"), ("HTN", "URC", "B-1234", "A320")]
    assert rows[1]["arr_time_actual"] == "01:20"
    assert not parse(details() + details(b="URC"))
    assert not m.tail_index(dict(FLEET, **{"780003": ("B-5813", "B738")}))["B-5813"]


@pytest.mark.parametrize("html", [
    details(status="CANCELLED"), details(status="PLANNED"), details(reg="B9999"),
    details(DepartureDate="2026-12-25"), details(FlightNumber="9993"), details(b="PEK"),
    details(b="NGQ"), details(arr="10:32"), details().replace("实际到港", "预计到港"),
    details().replace("trip-status arrived", "trip-status scheduled"),
])
def test_airline_does_not_guess(html):
    assert not parse(html)


def test_revision_needs_the_same_public_label_and_real_tail():
    raw = details(b="URC", FlightNumber="9994N", reg="B32JM")
    label = '<span class="logo-wrap"><img src="8L.png"></span><span>8L9994</span>'
    text = raw.replace("<form", label + "<form")
    tails = m.tail_index({"780003": ("B-32JM", "A19N")})
    def read(s):
        return m.hna_rows(s, "8L9994", DAY, AIRPORTS, tails, NOW)
    assert not read(raw) and not read(text.replace("8L9994</span>", "8L9993</span>"))
    row, = read(details(status="CANCELLED") + text)
    assert row["destination"] == "URC" and row["provider_flight_no"] == "8L9994N"
    assert row["registration"] == "B-32JM"


def test_airport_adjacent_leg_and_completed_status_only():
    def text(status, start="台州", end="重庆", model="B738"):
        fields = zip(["station", "number", "import", "stop", "stop", "stop", "time", "end"],
                     ["G54934", model, start, end, "荆州", "", "2026-12-28 09:30:00", status])
        return '<div class="timetable_item clearfix">' + "".join(
            f'<div class="{key} fl"><span>{value}</span></div>' for key, value in fields)
    names = m.airport_names(AIRPORTS)
    row, = m.hyn_rows(text("已起飞"), "departure", names, NOW)
    assert (row["origin"], row["destination"], row["registration"]) == ("HYN", "SHS", "")
    arrival, = m.hyn_rows(text("到达", "重庆", "台州"), "arrive", names, NOW)
    assert (arrival["origin"], arrival["destination"]) == ("SHS", "HYN")
    for status in ("前方起飞", "登机结束", "已取消", "计划起飞", "--"):
        assert not m.hyn_rows(text(status), "departure", names, NOW)
    assert not m.hyn_rows(text("已起飞", model="A320-X"), "departure", names, NOW)
    assert not m.hyn_rows(text("已起飞"), "departure", names, NOW + timedelta(days=1))


def test_chengdu_requires_operating_callsign_time_and_adjacent_airport():
    def flight(fn, status):
        return "<li>" + "".join(f'<span class="dltxt">{value}</span>' for value in
                               [fn, "成都双流", "林芝", "--", "四川航空", "06:25", "T1", status]) + "</li>"
    text = ('<a href="dynamic3.aspx?t=8&inout=D&date=-1#nav" class="dr3qh active">昨天</a>'
            + flight("3U8621", "已于07:09起飞") + flight("CZ9063", "已于07:09起飞")
            + flight("EU7349", "计划07:09起飞"))
    items = m.ctu_board(text, "D", m.airport_names(AIRPORTS))
    assert len(items) == 2
    index = VrsBulkRouteIndex()
    index.routes = {"CSC8621": ("CTU", "LZY"), "CSN9063": ("CTU", "LZY")}
    index.positions = {"CTU": (30.6, 104, 1600), "LZY": (29, 94, 9700)}
    base = dict(RADAR, flight_no="3U8621", callsign="CSC8621", flight_date="2026-12-27",
                captured_at="2026-12-27T07:51:00+08:00", origin="", destination="")
    row, = m.ctu_rows(items, [base], index, NOW)
    assert row["dep_time_actual"] == "07:09" and row["model_source"] == "adsb_fi"
    assert not m.ctu_rows(items, [base, dict(base, callsign="CSN9063", flight_no="CZ9063")], index, NOW)
    assert not m.ctu_rows(items, [dict(base, captured_at="2026-12-27T07:08:59+08:00")], index, NOW)
    index.routes["CSC8621"] = ("CTU", "LXA", "LZY")
    assert not m.ctu_rows(items, [base], index, NOW)


def test_vrs_keeps_stops_and_buffer_cannot_reuse_outer_route(tmp_path):
    (tmp_path / "airports.csv").write_text(
        "ICAO,IATA,Latitude,Longitude,AltitudeFeet\nZUAL,NGQ,32.1,80,14000\n"
        "ZWTN,HTN,37,79,4300\nZWWW,URC,43.91,87.47,2100\n" + "\n" * 1100)
    (tmp_path / "routes.csv").write_text(
        "Callsign,AirportCodes\nLKE9994,ZUAL-ZWTN-ZWWW\nLKE9995,ZUAL--ZWWW\n"
        "LKE9996,ZUAL-ZWTN\n" + "\n" * 1100)
    index = VrsBulkRouteIndex(tmp_path)
    asyncio.run(index.load())
    assert index.itinerary("lke9994 ") == ("NGQ", "HTN", "URC")
    assert not index.lookup("LKE9994") and index.ambiguous("LKE9995")
    assert index.lookup("LKE9996") == ("NGQ", "HTN")
    marked = mark_unresolved([RADAR, dict(RADAR, source="manual_import")], index)
    assert marked[0]["status"] == PENDING and "status" not in marked[1]
    assert radar_buffer.automatic_counts(marked, AIRPORTS)["domestic_auto_today"] == 0
    sample = [(NOW.timestamp(), [["LKE9994", "A320", "B-1234", "780002"]], "adsb_fi")]
    records = {}
    result = radar_buffer.replay(sample, tmp_path, "2026-12-28", records, index, AIRPORTS,
                                 {"LKE9994": dict(found=True, origin="NGQ", destination="URC")})
    assert result["buffer_added"] == 1
    assert records["8L9994|"]["status"] == PENDING and not records["8L9994|"]["destination"]


def test_archive_requires_two_ordered_low_position_fixes_and_respects_elevation():
    index = VrsBulkRouteIndex()
    index.routes = {"LKE9994": ("NGQ", "HTN", "URC")}
    index.positions = {"NGQ": (32, 80, 14000), "HTN": (37, 79, 4300), "URC": (44, 87, 2100)}
    trace = [[s, lat, lon, alt, 160, 0, 0, rate, {"flight": "LKE9994"}]
             for s, lat, lon, alt, rate in [(0, 32, 80, 16000, 800), (3400, 37, 79, 5000, -750),
                                             (6200, 37, 79, 5700, 720), (12300, 44, 87, 3100, -800)]]
    def rows(points):
        sample = dict(icao="780001", r="B-5813", t="B738", timestamp=NOW.timestamp(), trace=points)
        return list(archive_collect.trace_hits(sample, index.lookup, AIRPORTS))
    legs = rows(trace)
    assert [(r["origin"], r["destination"]) for r in legs] == [("NGQ", "HTN"), ("HTN", "URC")]
    for sample in (trace[0:1] + trace[-1:], [trace[0], trace[1][:3] + [33000] + trace[1][4:]]):
        pending, = rows(sample)
        assert not pending["origin"] and not pending["destination"] and pending["status"] == PENDING
    day = legs[0]["flight_date"]
    pending = dict(RADAR, flight_date=day, status=PENDING)
    merged = archive_collect.merge([pending], legs, day)
    assert next(r for r in merged if r["origin"] == "NGQ")["prior_observations"] == [pending]
    assert archive_collect.merge(merged, legs, day) == merged


def test_real_airline_overlap_isolates_only_disjoint_radar_timed_inside_a_confirmed_leg(tmp_path):
    legs = parse(details(reg="B1234") + details("HTN", "URC", "B1234", "13:20", "15:05"))
    stale = dict(RADAR, origin="CTU", destination="LZY")
    path = tmp_path / (DAY + ".json")
    save_rows(path, [stale])
    m.reconcile(NOW, tmp_path, [], VrsBulkRouteIndex(), (legs, [], {"airline_hna": {}}))
    rows = read_rows(path.read_bytes(), DAY)
    old = next(r for r in rows if r["origin"] == "CTU")
    assert old["status"] == PENDING and old["prior_observations"] == [stale]
    assert old["confirmed_origin"] == "NGQ" and old["confirmed_destination"] == "HTN"
    assert m.isolate_stale_routes(rows) == rows
    for result in (rows, merge_rows(rows, [stale]), merge_rows([stale], rows)):
        assert {(r["origin"], r["destination"]) for r in visible_rows(result, DAY)} == {
            ("NGQ", "HTN"), ("HTN", "URC")}
        assert len(result) == 3


def test_airline_overlap_requires_exclusive_actual_interval_and_aircraft_identity():
    direct = parse(details(reg="B1234"))[0]
    stale = dict(RADAR, origin="CTU", destination="LZY")
    conflict = dict(direct, origin="HYN", destination="CKG")
    assert m.isolate_stale_routes([stale, direct, conflict]) == [stale, direct, conflict]
    for change in [
        {"status": "scheduled"}, {"arr_time_actual": ""}, {"dep_time_actual": "10:60"},
        {"arr_time_actual": "12:01"}, {"dep_time_actual": "12:30"}, {"dep_time_sched": "23:45"},
        {"registration_source": "adsb_fi"}, {"radar_captured_at": stale["captured_at"]},
        {"registration": "B-4567"}, {"icao_hex": "780001"}, {"actual_aircraft": "B738"},
        {"callsign": "LKE9993"}, {"flight_date": "2026-12-25"}, {"source": "airport_ctu"},
        {"origin": "LZY"}, {"destination": "CTU"}, {"dep_date_actual": "2026-12-27"},
    ]:
        both = [stale, dict(direct, **change)]
        assert m.isolate_stale_routes(both) == both, change
    moment = int(datetime.fromisoformat(stale["captured_at"]).timestamp())
    for change in [
        {"source": "manual_import"}, {"capture_method": "archive_segment"}, {"status": "landed"},
        {"captured_at": DAY + "T12:00:00"}, {"captured_at": DAY + "T09:55:00+08:00"},
        {"prior_observations": [RADAR]}, {"radar_times": [[moment - 7200, "adsb_fi"]]},
        {"radar_times": [[moment, "manual_import"]]}, {"radar_times": ["invalid"]},
    ]:
        both = [dict(stale, **change), direct]
        assert m.isolate_stale_routes(both) == both, change


def test_sichuan_dated_landed_event_requires_an_independent_registration():
    primary = dict(RADAR, flight_no="3U6352", callsign="CSC6352", origin="HAK", destination="TSN",
                   source="airline_3u", dep_date_actual=DAY, arr_date_actual=DAY,
                   dep_time_actual="11:53", arr_time_actual="15:25", status="landed")
    stale = dict(RADAR, flight_no="3U6352", callsign="CSC6352", origin="INC", destination="TFU")
    at = int(datetime.fromisoformat(stale["captured_at"]).timestamp())
    stale["radar_times"] = [[at + 60, "adsb_lol"]]
    assert m.isolate_stale_routes([primary, stale])[1]["status"] == PENDING
    for change in ({"arr_date_actual": ""}, {"registration_source": "adsb_lol"},
                   {"dep_date_actual": "2026-12-27"}, {"arr_time_actual": "23:59"}):
        both = [dict(primary, **change), stale]
        assert m.isolate_stale_routes(both) == both


def test_lossless_reconciliation_rebase_and_manual_precedence(tmp_path):
    events = parse(details() + details("HTN", "URC", "B1234"))
    index = VrsBulkRouteIndex()
    index.routes = {"LKE9994": ("NGQ", "HTN", "URC")}
    path = tmp_path / (DAY + ".json")
    save_rows(path, [RADAR])
    batch = (events, [], {"airline_hna": {}})
    _, stats = m.reconcile(NOW, tmp_path, [], index, batch)
    assert stats["airline_hna"]["written"] == 2
    rows = read_rows(path.read_bytes(), DAY)
    first = next(r for r in rows if r["origin"] == "NGQ")
    assert first["prior_observations"][0]["registration"] == "B-1234"
    assert first["destination"] == "HTN" and first["registration"] == "B-5813"
    again = m.reconcile(NOW, tmp_path, [], index, batch)
    assert again[1]["airline_hna"]["written"] == 0 and rows == read_rows(path.read_bytes(), DAY)
    manual = dict(RADAR, source="manual_import")
    assert apply_evidence([manual], events)[0] == manual
    racing = dict(RADAR, captured_at="2027-01-01", notes="not this leg")
    for merged in [merge_rows(rows, [racing]), merge_rows([racing], rows)]:
        result = next(r for r in merged if r["origin"] == "NGQ")
        assert result["registration"] == "B-5813" and not result.get("notes")
        assert racing in result["prior_observations"]
        assert merge_rows(merged, [racing]) == merged


def test_sqlite_sync_pending_then_revived_with_new_tail(tmp_path):
    today = datetime.now(m.BJT).date().isoformat()
    db, directory = tmp_path / "db", tmp_path / "flights"
    init_db(db)
    path = directory / f"{today}.json"
    original = dict(RADAR, flight_date=today)
    with get_conn(db) as conn:
        upsert_flight_record(conn, dict(original, arr_time_actual="15:55"))
    pending = dict(original, status=PENDING)
    save_rows(path, [pending])
    _sync_snapshots(db, directory, automatic=True)
    assert not compare_route("NGQ", "URC", db_path=db)["flights"]
    assert not analyze_flight_pattern("8L9994", db_path=db)["legs"][0]["origin"]
    confirmed = [dict(r, flight_date=today) for r in parse(details() + details("HTN", "URC", "B1234"))]
    save_rows(path, confirmed)
    _sync_snapshots(db, directory, automatic=True)
    _sync_snapshots(db, directory, automatic=True)
    with get_conn(db) as conn:
        upsert_flight_record(conn, dict(pending, origin="", destination="", registration="B-9999"))
        result = conn.execute("SELECT * FROM flight_observations WHERE origin='NGQ'").fetchone()
        assert result["registration"] == "B-5813" and result["arr_time_actual"] == "12:10"
        assert conn.execute("SELECT COUNT(*) FROM flight_observations").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM flight_record_history").fetchone()[0] == 2
    assert len(list(visible_rows([pending, *confirmed], today))) == 2


def test_auto_sync_keeps_leading_zero_identity_only_on_complete_legs(tmp_path):
    today = datetime.now(m.BJT).date().isoformat()
    db, directory = tmp_path / "db", tmp_path / "flights"
    init_db(db)
    base = dict(RADAR, flight_no="W5076", callsign="IRM076", flight_date=today,
                origin="PVG", destination="IKA", registration="EP-MMU", actual_aircraft="A346")
    with get_conn(db) as conn:
        upsert_flight_record(conn, base)
        upsert_flight_record(conn, dict(base, origin="", destination="", status=PENDING))
    save_rows(directory / f"{today}.json", [
        dict(base, flight_no="W576"), dict(base, flight_no="W576", origin="", destination="", status=PENDING),
        dict(base, flight_no="W576", origin="IKA", destination="PVG")])
    first = _sync_snapshots(db, directory, automatic=True)
    assert (first["inserted"], first["updated"]) == (2, 0)
    second = _sync_snapshots(db, directory, automatic=True)
    assert (second["inserted"], second["updated"]) == (0, 0)
    with get_conn(db) as conn:
        assert conn.execute("SELECT flight_no FROM flight_records WHERE origin='PVG'").fetchone()[0] == "W5076"
        # Older databases retain some superseded ICAO spellings and IDs.
        # A second alias must not mask the exact row in the fast path.
        conn.execute("""INSERT INTO flight_records(flight_no,flight_date,origin,destination,
                      actual_aircraft,registration,source,created_at,updated_at)
                      VALUES ('IRM076',?,'PVG','IKA','A340','EP-OLD','adsb_fi',?,?)""", (today, today, today))
    save_rows(directory / f"{today}.json", [base])
    assert _sync_snapshots(db, directory, automatic=True)["updated"] == 0


def test_query_budget_and_resume():
    pools = [[f"HU{i}{j:03}" for j in range(1, 60)] for i in range(1, 5)]
    query = m.queries(NOW, {}, pools)
    assert len(query) <= 10 and query[0][0] == ("8L9993", "2026-12-27")
    after = m.queries(NOW, query[0][1], pools)
    assert after[0][0] == query[1][0]
    assert len(set(job for job, _ in query)) == len(query)


def test_board_failure_isolated_with_retry(monkeypatch):
    client = httpx.AsyncClient
    async def request(req):
        if req.url.host == "new.hnair.com":
            return httpx.Response(429, headers={"Retry-After": "3600"})
        if req.url.host == "www.tzairport.cn":
            return httpx.Response(200, text='<div class="timetable_item clearfix"></div>')
        return httpx.Response(403)
    async def no_sleep(_):
        pass
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(request), **kw))
    idx = VrsBulkRouteIndex()
    idx.routes = {"LKE9994": ("NGQ", "HTN", "URC")}
    events, board, stats = asyncio.run(m.fetch_batch(NOW, {}, AIRPORTS, idx, FLEET))
    assert not events and not board
    assert stats["airline_hna"]["error"] == "HTTP 429" and stats["airport_ctu"]["error"] == "HTTP 403"
    assert stats["airport_hyn"]["checked"] == 2
    assert stats["airline_hna"]["retry_at"] > NOW.isoformat()


def test_lower_priority_radar_can_flag_route_but_cannot_replace_aircraft(tmp_path):
    db = tmp_path / "test.db"
    init_db(db)
    with get_conn(db) as conn:
        upsert_flight_record(conn, RADAR)
        patch = dict(RADAR, source="opensky", registration="B-9999", status=PENDING)
        assert upsert_flight_record(conn, patch) == "updated"
        assert upsert_flight_record(conn, patch) == "skipped"
        active = conn.execute("SELECT * FROM flight_observations").fetchone()
        assert active["registration"] == RADAR["registration"] and active["source"] == "adsb_fi"
        assert active["origin"] == active["destination"] == ""
        original = conn.execute("SELECT prior_json FROM flight_record_history").fetchone()
        assert json.loads(original[0])["origin"] == "NGQ"


def test_pages_keeps_schema_and_unassigned_aircraft_but_no_false_routing(tmp_path):
    from build_pages import build_pages

    today = datetime.now(m.BJT).date()
    for i in range(9):
        day = (today - timedelta(days=i)).isoformat()
        rows = [dict(RADAR, status=PENDING, flight_date=day)]
        if not i:
            rows.append(dict(parse(details("HTN", "URC"))[0], flight_date=day))
        save_rows(tmp_path / "flights" / (day + ".json"), rows)
    build_pages(tmp_path / "site", tmp_path / "flights")
    bundle = json.loads((tmp_path / "site/data/bundle.json").read_bytes())
    assert len(bundle["records"]) == 9 and len(bundle["leg_sources"]) == 1
    i, source = next(iter(bundle["leg_sources"].items()))
    assert source == "airline_hna" and bundle["records"][int(i)][2:4] == ["HTN", "URC"]
    assert all(len(r) == 8 and r[2:4] != ["NGQ", "URC"] for r in bundle["records"])
    assert bundle["stats"]["unique_routes"] == 1 and "8L9994||" not in bundle["ratings"]


def test_ctu_failed_page_defers_without_blocking_arrivals(monkeypatch):
    now = datetime.now(m.BJT).replace(hour=10)
    client = httpx.AsyncClient
    hit = []
    async def respond(req):
        if req.url.host != "www.cdairport.com":
            return httpx.Response(403)
        d, page = req.url.params["inout"], req.url.params["page"]
        hit.append(d + page)
        if len(hit) == 1:
            return httpx.Response(502)
        return httpx.Response(200, text=(
            f'<a href="dynamic3.aspx?t=8&inout={d}&date=-1#nav" class="dr3qh active">昨天</a>'
            f'<a class="plnum active">{page}</a><a href="&page=5#nav" class="plnum">05</a>'))
    async def no_sleep(_):
        pass
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(respond)))
    stats = {}
    for minute in (0, 10, 121):
        _, _, stats = asyncio.run(m.fetch_batch(now+timedelta(minutes=minute), {"movement_feed": stats},
                                               AIRPORTS, VrsBulkRouteIndex(), {}))
    assert hit == ["D1", "A1", "D2", "A2", "D1", "A3"]
    assert stats["airport_ctu"]["D"] == 3 and stats["airport_ctu"]["deferred"] == {}


def test_ctu_empty_page_after_deferred_last_page_requires_exact_evidence():
    title = '<a href="?inout=A&date=-1#nav" class="dr3qh active">昨天</a>'
    prev = '<a href="&page=103#nav" class="plnum">103</a>'
    arrow = '<a href="&page=105#nav" class="plpn iconfont">›</a>'
    empty = title + prev + arrow
    assert m.ctu_page(empty, "A", 104, {}) == ([], False)
    active = '<a class="plnum active">102</a>'
    assert m.ctu_page(title + active + prev, "A", 102, {}) == ([], True)
    assert m.ctu_page(title + active + arrow, "A", 102, {}) == ([], False)
    for broken in (title, prev + arrow, empty + active, empty + '<span class="dltxt">',
                   empty.replace(">103<", ">102<"), empty.replace("103", "101")):
        with pytest.raises(ValueError):
            m.ctu_page(broken, "A", 104, {})


def test_ctu_last_page_still_retried_after_end_of_board(monkeypatch):
    now = datetime.now(m.BJT).replace(hour=10)
    client = httpx.AsyncClient
    pages = []
    async def respond(req):
        if req.url.host != "www.cdairport.com":
            return httpx.Response(403)
        page = req.url.params["page"]
        pages.append(page)
        if len(pages) == 1:
            return httpx.Response(502)
        active = '<a class="plnum active">103</a>' if page == "103" else ""
        return httpx.Response(200, text=(
            '<a href="?inout=A&date=-1#nav" class="dr3qh active">昨天</a>'
            f'<a href="&page={int(page)-1}#nav" class="plnum">{int(page)-1}</a>' + active))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(respond)))
    stats = {"airport_ctu": {"day": str(now.date()), "A": 103, "D": 0}}
    for minute in (0, 11, 121, 141):
        _, _, stats = asyncio.run(m.fetch_batch(now + timedelta(minutes=minute), {"movement_feed": stats},
                                                 AIRPORTS, VrsBulkRouteIndex(), {}))
    assert pages == ["103", "104", "103"]
    assert stats["airport_ctu"]["A"] == 0 and not stats["airport_ctu"]["deferred"]
    assert "error" not in stats["airport_ctu"]


def test_archive_conflicting_airframes_do_not_mint_a_leg():
    proof = dict(RADAR, destination="HTN", source="adsb_trace")
    assert not archive_collect.merge([], [proof, dict(proof, icao_hex="780099")], DAY)
    assert archive_collect.merge([], [proof, proof], DAY) == [proof]


def test_unpublished_utc_archive_does_not_advance_or_change_coverage(tmp_path, monkeypatch):
    monkeypatch.setattr(archive_collect, "CACHE", tmp_path)
    day = datetime.now(m.BJT).date() - timedelta(days=1)
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(404))) as client:
        assert archive_collect.daily(client, day, None, {}) is None
        with pytest.raises(httpx.HTTPStatusError):
            archive_collect.daily(client, day - timedelta(days=1), None, {})
    assert not list(tmp_path.glob("*.json"))


def test_daily_leads_include_recent_flown_western_numbers_only(tmp_path):
    row = dict(parse(details())[0], flight_no="8L9681")
    save_rows(tmp_path / f"{DAY}.json", [row, dict(row, flight_no="JD5639", status="cancelled"),
                                       dict(row, flight_no="PN6294", source="adsb_lol"),
                                       dict(row, flight_no="PN6215", origin="SHA")])
    assert m.recent_western_numbers(tmp_path, NOW.date()) == ["8L9681"]
    assert not m.recent_western_numbers(tmp_path, NOW.date()+timedelta(days=2))
    focus = (*m.FOCUS, "8L9681")
    jobs = m.queries(NOW, {"day": NOW.date().isoformat(), "focus": len(m.FOCUS),
                           "today": 0}, [[], [], [], []], focus)
    assert jobs[0][0] == ("8L9681", "2026-12-27")


def test_lower_priority_pending_flag_survives_racing_radar_and_alias():
    from backend.flight_dedupe import deduplicate
    flagged = dict(RADAR, status=PENDING, source="opensky")
    for result in [merge_rows([flagged], [RADAR]), merge_rows([RADAR], [flagged]),
                   deduplicate([RADAR, dict(flagged, flight_no="LKE9994")])]:
        assert len(result) == 1 and result[0]["status"] == PENDING
        assert result[0]["source"] == "adsb_fi"
        assert not list(visible_rows(result, DAY))[0]["destination"]
    assert merge_rows([RADAR], [dict(RADAR, source="manual_import")])[0]["source"] == "manual_import"


def test_western_plan_includes_later_carriers_and_skips_confirmed_dates(tmp_path):
    yesterday = (NOW.date() - timedelta(days=1)).isoformat()
    row = dict(parse(details())[0], origin="HTN", destination="URC", flight_date=yesterday)
    numbers = [f"8L{n}" for n in range(4000, 4100)] + ["UQ3605", "GS7503", "PN6514"]
    save_rows(tmp_path / f"{yesterday}.json",
              [dict(row, flight_no=fn) for fn in numbers] + [dict(row, flight_no="JD5639", origin="LXA")])
    save_rows(tmp_path / f"{DAY}.json", [dict(row, flight_no="GS7503", flight_date=DAY)])
    leads, gaps = m.western_plan(tmp_path, NOW.date())
    assert leads[0] == "JD5639"
    assert {"UQ3605", "GS7503", "PN6514"} <= set(leads[:6])
    assert len(leads) == len(set(leads)) == len(numbers) + 1
    assert ["UQ3605", 2] in gaps and ["GS7503", 2] not in gaps
    assert all(age == 2 for _, age in gaps)


def test_western_plan_prioritizes_unseen_direction_over_a_complete_radar_day(tmp_path):
    yesterday = str(NOW.date() - timedelta(days=1))
    row = dict(parse(details())[0], origin="HTN", destination="URC", flight_date=yesterday)
    numbers = [f"GS{n}" for n in range(4000, 4170)]
    save_rows(tmp_path / f"{yesterday}.json", [dict(row, flight_no=fn) for fn in numbers])
    seen = [dict(RADAR, flight_no=n, origin="HTN", destination="URC") for n in numbers[:-3]]
    seen += [dict(RADAR, flight_no=numbers[-3], origin="URC", destination="HTN"),
             dict(RADAR, flight_no=numbers[-2], origin="HTN", destination="URC", status=PENDING)]
    save_rows(tmp_path / f"{DAY}.json", seen)
    _, jobs = m.western_plan(tmp_path, NOW.date())
    assert len(jobs) == len(set(map(tuple, jobs))) == 144
    assert {fn for fn, age in jobs[:3] if age == 2} == set(numbers[-3:])
    assert m.western_plan(tmp_path, NOW.date())[1] == jobs


def test_hna_missing_dates_are_queries_only_and_require_same_route(tmp_path):
    for age in [1, 2, 3]:
        day = str(NOW.date() - timedelta(days=age))
        row = dict(RADAR, flight_date=day)
        if age == 2:
            rows = [dict(row, flight_no="UQ1111", status=PENDING),
                    dict(row, flight_no="GS1116", source="airline_hna")]
        else:
            rows = [dict(row, flight_no="UQ1111"), dict(row, flight_no="PN1112"),
                    dict(row, flight_no="GS1113", origin="SHA", destination="TNA", actual_aircraft="E190"),
                    dict(row, flight_no="JD1114", origin="SHA", destination="TNA"),
                    dict(row, flight_no="8L1115", destination="HTN" if age == 1 else "URC"),
                    dict(row, flight_no="GS1116"), dict(row, flight_no="GS1117", source="demo")]
        save_rows(tmp_path / f"{day}.json", rows)
    prior = {f: f.read_bytes() for f in tmp_path.glob("*.json")}
    jobs = m.regional_plan(tmp_path, NOW.date())
    assert [fn for fn, age in jobs if age == 2] == ["UQ1111", "GS1113", "PN1112"]
    assert ["GS1113", 2] not in m.regional_plan(tmp_path, NOW.date(), gaps=[["GS1113", 2]])
    assert prior == {f: f.read_bytes() for f in tmp_path.glob("*.json")}


def test_hna_timeout_retry_shares_budget_and_keeps_progress(monkeypatch):
    requested, events = [], []
    state = dict(checked=0, received=0)

    async def ignore(*args):
        pass

    async def query(client, fn, target, *args):
        requested.append((fn, target))
        if len(requested) == 1:
            raise httpx.ReadTimeout("timeout")
        return [{"flight_no": fn}]

    monkeypatch.setattr(m, "_response", ignore)
    monkeypatch.setattr(m.asyncio, "sleep", ignore)
    monkeypatch.setattr(m, "hna_query", query)
    jobs = [((f"GS{n}", DAY), {"pos": n}) for n in range(1000, 1020)]
    asyncio.run(m._hna_batch(None, state, jobs[:10], {}, {}, NOW, events))
    assert state["cursor"]["pos"] == 1009 and len(events) == 9
    assert list(state["deferred"]) == ["GS1000/" + DAY]
    asyncio.run(m._hna_batch(None, state, jobs[10:], {}, {}, NOW + timedelta(hours=1), events))
    assert requested[10] == requested[0] and len(requested) == 20
    assert state["cursor"]["pos"] == 1018 and not state["deferred"]

    async def refused(*args):
        raise httpx.HTTPStatusError("limited", request=None, response=httpx.Response(429))
    monkeypatch.setattr(m, "hna_query", refused)
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(m._hna_batch(None, state, jobs[-1:], {}, {}, NOW, events))
    assert state["cursor"]["pos"] == 1018 and not state["deferred"]


def test_rotating_plan_covers_all_known_western_numbers_and_resumes_mid_batch():
    focus = (*m.FOCUS, *(f"8L{n}" for n in range(4000, 4216)))
    pools = [[f"HU{a}{b:03d}" for b in range(size)]
             for a, size in enumerate((85, 660, 700, 1200), 1)]
    gaps = [[fn, 2+i%6] for i, fn in enumerate(focus[:144])]
    start = NOW.replace(hour=0)
    state, seen = {}, set()
    for n in range(144):
        now = start + timedelta(minutes=10*n)
        jobs = m.queries(now, state, pools, focus, gaps)
        assert len(jobs) == 10
        for job, checkpoint in jobs:
            # A second same-day check after 21:00 catches later arrivals.
            if job in seen:
                assert now.hour >= 21 and job[1] == now.date().isoformat()
            seen.add(job)
        if n == 0:
            for i in (0, 3, 6):
                resumed = m.queries(now, jobs[i][1], pools, focus, gaps)
                assert jobs[i+1][0] in {job for job, _ in resumed}
                assert not {job for job, _ in resumed}.intersection(job for job, _ in jobs[:i+1])
        state = json.loads(json.dumps(jobs[-1][1]))
    assert state["gap"] == 144
    assert all((fn, "2026-12-27") in seen for fn in (*focus, *pools[0], *pools[1]))
    assert m.queries(start+timedelta(days=1), state, pools, focus)[0][0] == (focus[0], "2026-12-28")
