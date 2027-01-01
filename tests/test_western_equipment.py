"""Fill-only, type-only checks for independently timed CZ / TV arrivals."""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta

import httpx
import pytest

from backend import cz_context as cz, movement_history as history
from backend.flight_legs import apply_evidence, observed, PENDING
from backend.services.cloud_git import merge_rows, save_rows
import western_equipment as eq
import western_feed as west
import western_tracks


NOW = datetime(2027, 1, 1, 2, 10, tzinfo=west.BJT)
START = NOW.replace(hour=0, minute=0)
FN = "CZ6823"
LEG = west.Leg("airline_cz", FN, "URC", "YIN", START - timedelta(minutes=80),
               START - timedelta(minutes=60), START + timedelta(minutes=1))
DAY = LEG.day
AIRPORTS = {"URC", "YIN"}
ITEM = ("URC", "YIN", "7M8", "23:00", "00:01")
SAMPLE = frozenset({"B38M"})
BODY = """<tr><td>Thu, Dec 31</td><td>Urumqi <span>(URC)</span></td><td>Yining (YIN)</td>
<td>7M8</td><td>23:00</td><td>00:01</td><td><b>Arrived</b></td></tr>"""
HTML = f"""<title>China Southern Airlines {FN} Flight Status</title>
<h2>Flight History for {FN}</h2><table>
<tr><th>Date</th><th>Airport</th><th>Aircraft Type</th><th>Departure</th>
<th>Arrival</th><th>Status</th></tr><tr><th>Departure</th><th>Arrival</th></tr>
{BODY}</table><div>VariFlight 2027-01-01</div>"""


def seed(root, n=25, layout="736", model="B38M"):
    directory = root / "flights"
    directory.mkdir(exist_ok=True)
    save_rows(directory / (DAY + ".json"), [])
    history.store(root / "movements", [("airline_cz", DAY, "URCYIN", [west.receipt(LEG)])], NOW)
    rows = [(*west.receipt(LEG)[:6], layout)]
    for i in range(n):
        day = str(NOW.date() - timedelta(days=1 + i % 5))
        rows.append((f"CZ{7000+i}", "URC", "YIN", day+"T08:00:00+08:00",
                     day+"T08:03:00+08:00", day+"T09:06:00+08:00", layout,
                     f"B-{1000+i%9}", model, f"78{i%9:04d}", day+"T08:23:00+08:00", "adsb_lol"))
    for day in {r[3][:10] for r in rows}:
        cz.write(root / cz.FOLDER, day, {r for r in rows if r[3][:10] == day})
    return directory


def test_rollover_and_overnight_use_service_day_and_airline_clocks():
    expected = {DAY: ITEM}
    assert eq.parse(HTML, FN, NOW.date()) == expected
    for text in ("Jan 1, 2027", "12/31/2026", "2027-01-02"):
        assert eq.parse(HTML.replace("2027-01-01", text), FN, NOW.date()) == expected
    for label in ("Fri, Jan 1", "Fri, Jan 01"):
        assert eq.parse(HTML.replace("Thu, Dec 31", label), FN, NOW.date()) == {"2027-01-01": ITEM}
    event = eq.confirm(LEG, (*ITEM[:3], "23:01", "00:00"), SAMPLE, NOW)
    assert event["flight_date"] == DAY == event["dep_date_actual"] == "2026-12-31"
    assert event["arr_date_actual"] == "2027-01-01"
    assert (event["dep_time_actual"], event["arr_time_actual"]) == ("23:00", "00:01")
    assert event["actual_aircraft"] == "B38M"
    assert event["registration"] == event["icao_hex"] == ""
    assert event["source"] == "trip_history" and event["movement_source"] == "airline_cz"
    assert event["equipment_provider"] == "Trip.com / VariFlight"


@pytest.mark.parametrize("old,new", [
    (FN, "CZ6824"), ("China Southern", "Other"), ("VariFlight", "Unknown"),
    ("2027-01-01", "2026-01-01"), ("2027-01-01", "<script>2027-01-01</script>"),
    ("Aircraft Type", "Aircraft Plan"), ("Flight History", "Schedule"),
    ("</table>", ""), ("</table>", "</table><table></table>"),
])
def test_unrecognized_or_stale_page_is_rejected(old, new):
    with pytest.raises(ValueError):
        eq.parse(HTML.replace(old, new), FN, NOW.date())


@pytest.mark.parametrize("old,new", [
    ("Thu", "Fri"), ("23:00", "23:60"), ("23:00", "24:00"),
    ("Arrived", "Cancelled"), ("Arrived", "Scheduled"), ("Arrived", "Delayed"),
    ("Arrived", "In Flight"), ("7M8", "736"), ("7M8", "732"), ("7M8", "73P"),
    ("7M8", "JET"), ("7M8", "31B"), ("(YIN)", "YIN"),
    ("7M8", "327"), ("7M8", "32N"), ("7M8", "321"),
    (BODY, BODY + BODY.replace("7M8", "73H")), (BODY, f"<script>{BODY}</script>"),
])
def test_non_arrival_or_ambiguous_row_cannot_supply_an_aircraft(old, new):
    assert not eq.parse(HTML.replace(old, new), FN, NOW.date())


@pytest.mark.parametrize("layout", ["327", "32Q"])
def test_cz_a321neo_needs_external_32q_and_independent_layout_controls(tmp_path, layout):
    facts = eq.parse(HTML.replace("7M8", "32Q"), FN, NOW.date())
    assert facts[DAY][2] == "32Q"
    for count, model in ((24, "A21N"), (25, "B738"), (25, "A21N")):
        directory = seed(tmp_path, count, layout, model)
        gaps, refs = eq.eligible(directory, [DAY], NOW, AIRPORTS, [], [])
        assert not eq.matches(FN, {}, gaps, refs, NOW)
        items = eq.matches(FN, facts, gaps, refs, NOW)
        if count < 25 or model != "A21N":
            assert not items
            continue
        row, = items
        assert row["actual_aircraft"] == "A21N" and row["equipment_code"] == "32Q"
        assert not row["registration"] and not row["icao_hex"]


def test_airline_clocks_and_control_are_both_required():
    for code in ("738", "73H"):
        item = (*ITEM[:2], code, *ITEM[3:])
        assert eq.confirm(LEG, item, frozenset({"B738"}), NOW)["actual_aircraft"] == "B738"
        assert not eq.confirm(LEG, item, SAMPLE, NOW)
    assert not eq.confirm(LEG, ITEM, None, NOW)
    assert not eq.confirm(LEG, None, SAMPLE, NOW)
    assert not eq.confirm(LEG, ITEM, SAMPLE, LEG.landed)
    assert not eq.confirm(LEG, (*ITEM[:3], "22:58", "00:01"), SAMPLE, NOW)
    assert not eq.confirm(LEG, (*ITEM[:4], "00:03"), SAMPLE, NOW)
    assert not eq.confirm(LEG, ("YIN", "URC", *ITEM[2:]), SAMPLE, NOW)
    assert not eq.confirm(LEG, ("URC", "XIY", *ITEM[2:]), SAMPLE, NOW)
    for change in ({"model": "A320"}, {"registration": "B-1001"}, {"source": "airline_tv"}):
        assert not eq.confirm(replace(LEG, **change), ITEM, SAMPLE, NOW)
    veto = {(DAY, FN): (tuple(west.receipt(LEG)[:6]), "B738")}
    assert not eq.matches(FN, {DAY: ITEM}, {FN: [(LEG, SAMPLE)]}, veto, NOW)


def _earlier_flight(leg, days=1):
    shift = timedelta(days=days)
    return replace(leg, scheduled=leg.scheduled-shift, departed=leg.departed-shift, landed=leg.landed-shift)


@pytest.mark.parametrize("off,on", [("22:58", "00:01"), ("23:00", "23:59"), ("23:00", "00:03")])
def test_second_date_calibrates_one_exact_clock_and_keeps_the_official_times(tmp_path, off, on):
    directory = seed(tmp_path)
    earlier = _earlier_flight(LEG)
    history.store(tmp_path / "movements", [(earlier.source, earlier.day, FN, [west.receipt(earlier)])], NOW)
    reference = observed(FN, earlier.day, "URC", "YIN", "B38M", "verified_history", NOW, "B-1010", "782222",
                         status="landed", movement_source="airline_cz", model_source="tar1090",
                         dep_date_actual=earlier.day, dep_time_actual="23:00",
                         arr_date_actual=DAY, arr_time_actual="00:01")
    save_rows(directory / (earlier.day + ".json"), [reference])
    gaps, refs = eq.eligible(directory, [earlier.day, DAY], NOW, AIRPORTS, [], [])
    item = (*ITEM[:3], off, on)
    assert not eq.matches(FN, {DAY: item}, gaps, refs, NOW)
    event, = eq.matches(FN, {earlier.day: ITEM, DAY: item}, gaps, refs, NOW)
    assert event["actual_aircraft"] == "B38M" and event["source"] == "trip_history"
    assert not event["registration"] and not event["icao_hex"]
    assert (event["dep_time_actual"], event["arr_time_actual"]) == ("23:00", "00:01")
    assert event["arr_date_actual"] == str(NOW.date())
    assert (event["equipment_departure"], event["equipment_arrival"]) == (off, on)
    assert event["date_crosschecks"] == [earlier.day]
    assert apply_evidence([event], [event]) == [event]


@pytest.mark.parametrize("problem", ["wrong_code", "reversed", "no_exact_time", "over_two",
                                     "second_loose", "mismatch", "missing_control", "same_day",
                                     "expired", "different_number", "conflicting_control", "bad_clock"])
def test_second_date_never_supplies_a_model_by_itself(problem):
    earlier = _earlier_flight(LEG, 7 if problem == "expired" else 1)
    row = tuple(west.receipt(earlier)[:6])
    ctrl = {(earlier.day, FN): (row, "B38M")}
    facts = {DAY: (*ITEM[:3], "23:02", "00:01"), earlier.day: ITEM}
    if problem == "wrong_code":
        facts[earlier.day] = ("URC", "YIN", "73H", *ITEM[3:])
        ctrl[earlier.day, FN] = row, "B738"
    elif problem == "reversed":
        facts[earlier.day] = ("YIN", "URC", *ITEM[2:])
    elif problem == "no_exact_time":
        facts[DAY] = (*ITEM[:3], "23:02", "00:00")
    elif problem == "over_two":
        facts[DAY] = (*ITEM[:3], "23:03", "00:01")
    elif problem == "second_loose":
        facts[earlier.day] = facts[DAY]
    elif problem == "mismatch":
        facts[DAY] = ITEM
        ctrl[earlier.day, FN] = row, "B738"
    elif problem == "missing_control":
        ctrl.clear()
    elif problem == "same_day":
        ctrl = {(DAY, FN): (west.receipt(LEG)[:6], "B38M")}
    elif problem == "different_number":
        ctrl[earlier.day, FN] = ("CZ6810", *row[1:]), "B38M"
    elif problem == "conflicting_control":
        ctrl[earlier.day, FN] = None
    elif problem == "bad_clock":
        facts[DAY] = (*ITEM[:3], "--", "00:01")
    assert not eq.matches(FN, facts, {FN: [(LEG, SAMPLE)]}, ctrl, NOW)


def test_evidence_from_other_operators_or_from_trip_cannot_calibrate():
    reference = observed(FN, DAY, "URC", "YIN", "B38M", "verified_history", NOW, "B-1234", "780010",
                         status="landed", movement_source="airline_cz", model_source="tar1090",
                         dep_date_actual=DAY, dep_time_actual="23:00",
                         arr_date_actual=str(LEG.landed.date()), arr_time_actual="00:01")
    assert eq._reference(reference, LEG)
    for change in ({"flight_date": "2026-12-30"}, {"flight_no": "CZ6810"}, {"registration": ""},
                   {"source": "trip_history"}, {"model_source": "trip_history"},
                   {"movement_source": "airline_tv"}, {"icao_hex": ""}, {"dep_time_actual": "23:01"}):
        assert not eq._reference(dict(reference, **change), LEG)


def test_fill_only_and_preserve_later_stronger_identification(tmp_path):
    directory = seed(tmp_path)
    gaps, refs = eq.eligible(directory, [DAY], NOW, AIRPORTS, [], [])
    add = eq.matches(FN, {DAY: ITEM}, gaps, refs, NOW)
    event, = add
    assert apply_evidence([], add) == apply_evidence(add, add) == add
    strong = observed(FN, DAY, "URC", "YIN", "B38M", "airline_cz", NOW, "B-1234", "780001",
                      status="landed")
    for old in (strong, dict(strong, source="adsb_lol", origin="", destination="", status=PENDING),
                dict(strong, flight_no="CSN6823", origin="KHG", destination="URC")):
        assert apply_evidence([old], add) == [old]
        assert not eq.eligible(directory, [DAY], NOW, AIRPORTS, [], [old])[0]
        save_rows(directory / (DAY + ".json"), [old])
        assert not eq.eligible(directory, [DAY], NOW, AIRPORTS, [], [])[0]
    assert western_tracks.unresolved([LEG], [event]) == [LEG]
    for result in (apply_evidence(add, [strong]), merge_rows(add, [strong]), merge_rows([strong], add)):
        assert result[0]["registration"] == "B-1234"
        assert result[0]["prior_observations"] == [event]
        assert not result[0].get("equipment_code")


def test_missing_or_conflicting_receipts_do_not_create_a_target(tmp_path):
    directory = seed(tmp_path, 24)
    assert not eq.eligible(directory, [DAY], NOW, AIRPORTS, [], [])[0]
    directory = seed(tmp_path, 25)
    history.store(tmp_path / "movements", [("airline_cz", DAY, "URCYIN", [
        west.receipt(replace(LEG, landed=LEG.landed + timedelta(minutes=1)))])], NOW)
    assert not eq.eligible(directory, [DAY], NOW, AIRPORTS, [], [])[0]


def test_public_lookup_checks_rules_and_uses_only_approved_host():
    seen = []

    def answer(request):
        assert request.method == "GET" and request.url.host == "www.trip.com"
        seen.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private", headers={"Set-Cookie": "x=1"})
        assert "cookie" not in request.headers
        return httpx.Response(200, html=HTML)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            for value in ("CA9823", "CZ6823/other", "CZ99999", "CZ７８９"):
                with pytest.raises(ValueError):
                    await eq.fetch(client, value, NOW.date())
            return await eq.fetch(client, FN, NOW.date())

    assert asyncio.run(run()) == {DAY: ITEM}
    assert seen == ["/robots.txt", "/flights/status-cz6823/"]


@pytest.mark.parametrize("issue", ["disallow", "missing", "delay", "redirect", "rate", "size", "media"])
def test_access_and_transport_safeguards(issue):
    seen = []

    def answer(request):
        seen.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text={
                "disallow": "User-agent: *\nDisallow: /flights", "missing": "",
                "delay": "User-agent: *\nCrawl-delay: 4\nAllow: /",
            }.get(issue, "User-agent: *\nAllow: /"))
        return {"redirect": httpx.Response(302, headers={"Location": "https://example.com/"}),
                "rate": httpx.Response(429), "size": httpx.Response(200, html="a"*750001),
                "media": httpx.Response(200, text=HTML)}[issue]

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            with pytest.raises(eq.Unavailable):
                await eq.fetch(client, FN, NOW.date())

    asyncio.run(run())
    assert len(seen) == (1 if issue in ("disallow", "missing", "delay") else 2)


def test_last_eligible_day_has_a_turn_without_losing_freshness_or_cooldown():
    def entry(fn, age):
        time = START + timedelta(minutes=5, days=-age)
        return replace(LEG, number=fn, scheduled=time, departed=time + timedelta(minutes=4),
                       landed=time + timedelta(minutes=55)), SAMPLE

    gaps = {"CZ6823": [entry("CZ6823", 0)], "CZ6808": [entry("CZ6808", eq.DAYS)],
            "CZ6950": [entry("CZ6950", 1), entry("CZ6950", 2)]}
    # Jan 1 in Beijing. A Dec 26 arrival is about to expire despite a
    # higher-yield two-day gap. An odd hour still prefers today's service.
    assert eq._choose(gaps, {}, NOW) == "CZ6808"
    assert eq._choose(gaps, {}, NOW.replace(hour=3)) == "CZ6823"
    recent = {"CZ6808": (NOW - timedelta(hours=47)).isoformat()}
    assert eq._choose(gaps, recent, NOW) == "CZ6950"
    gaps["CZ6950"].append(entry("CZ6950", eq.DAYS))
    assert eq._choose(gaps, {}, NOW) == "CZ6950"
    gaps["CZ6950"].append(entry("CZ6950", 0))
    assert eq._choose(gaps, {}, NOW.replace(hour=3)) == "CZ6950"
    assert eq._choose({}, {}, NOW) is None


def test_rotation_and_limits_around_midnight(tmp_path, monkeypatch):
    directory = seed(tmp_path)
    state, queries, events = {}, [], []

    async def fetch(client, number, today):
        queries.append(number)
        return {DAY: ITEM}

    monkeypatch.setattr(eq, "fetch", fetch)
    for minute in (0, 10, 50, 60, 80):
        asyncio.run(eq.review(NOW + timedelta(minutes=minute), state, directory, [], AIRPORTS, events))
    assert len(events) == 1 and queries == [FN]
    assert state["equipment_history"]["recent"] == {FN: NOW.isoformat(timespec="seconds")}
    assert eq._choose({FN: [(LEG, SAMPLE)]}, {FN: NOW.isoformat()}, NOW + timedelta(days=1)) is None
    assert eq._choose({FN: [(LEG, SAMPLE)]}, {FN: NOW.isoformat()}, NOW + timedelta(days=2)) == FN


def test_no_retries_after_refusal_and_no_fallback_to_schedules(tmp_path, monkeypatch):
    directory = seed(tmp_path)
    state, events = {}, [{"source": "airline_cz", "flight_no": "CZ9876", "flight_date": DAY}]

    async def fail(*args):
        raise eq.Unavailable("HTTP 429", "172800")

    monkeypatch.setattr(eq, "fetch", fail)
    asyncio.run(eq.review(NOW, state, directory, [], AIRPORTS, events))
    track = state["equipment_history"]
    assert track["error"] == "HTTP 429"
    assert track["retry_at"] == (NOW + timedelta(days=2)).isoformat()
    assert eq._retry(NOW, "bad date") == NOW + timedelta(days=1)
    assert eq._retry(NOW, "Sun, 03 Jan 2027 00:00:00 GMT") == NOW.replace(day=3, hour=8, minute=0)
    asyncio.run(eq.review(NOW + timedelta(days=1), state, directory, [], AIRPORTS, events))
    assert track["last_try"] == NOW.isoformat() and len(events) == 1


TV = replace(LEG, source="airline_tv", number="TV9820", origin="LXA", destination="CTU")
TV_HTML = HTML.replace("China Southern Airlines", "Tibet Airlines").replace(FN, TV.number).replace(
    "(URC)", "(LXA)").replace("(YIN)", "(CTU)").replace("7M8", "31N")
TV_FACT = ("LXA", "CTU", "31N", "23:00", "00:01")


@pytest.mark.parametrize("code,expected", [("31N", "A19N"), ("31B", "A319"), ("332", "A332")])
def test_tibet_uses_only_the_reported_code_for_that_date(code, expected):
    page = TV_HTML.replace("31N", code)
    facts = eq.parse(page, TV.number, NOW.date())
    assert facts == eq.parse(page.replace("Tibet", "Xizang"), TV.number, NOW.date())
    allowed = frozenset({"A19N", "A319", "A332"})
    event = eq.confirm(TV, facts[DAY], allowed, NOW)
    assert event["actual_aircraft"] == expected and event["equipment_code"] == code
    assert event["movement_source"] == "airline_tv"
    assert not event["registration"] and not event["icao_hex"]
    assert not eq.confirm(TV, facts[DAY], allowed - {expected}, NOW)
    assert not eq.confirm(replace(TV, source="airline_cz"), facts[DAY], allowed, NOW)
    assert not eq.confirm(TV, ("SHA", "CTU", *TV_FACT[2:]), allowed, NOW)
    assert not eq.confirm(TV, ("LXA", "SHA", *TV_FACT[2:]), allowed, NOW)
    assert not eq.confirm(TV, ("LXA", "CTU", "7M8", *TV_FACT[3:]), allowed, NOW)


def test_generic_codes_connecting_flights_and_wrong_operators_are_unsafe():
    for code in ("JET", "319", "320", "19N", "7M8", "73H", "31A"):
        assert not eq.parse(TV_HTML.replace("31N", code), TV.number, NOW.date())
    for name in ("China Southern Airlines", "Other", "Tibet Airlines Express"):
        with pytest.raises(ValueError):
            eq.parse(TV_HTML.replace("Tibet Airlines", name), TV.number, NOW.date())
    ref = {(DAY, TV.number): (tuple(west.receipt(TV)[:6]), "A319")}
    gaps = {TV.number: [(TV, {"A19N", "A319"})]}
    assert not eq.matches(TV.number, {DAY: TV_FACT}, gaps, ref, NOW)
    assert not eq.matches("TV9824", {DAY: TV_FACT}, gaps, {}, NOW)


@pytest.mark.parametrize("alias", [("B-1231", "780001"), ("B-1231", "780009"), ("B-1239", "780001")])
def test_tibet_control_cannot_change_identity_across_types(alias):
    day = NOW.date()
    rows = {"A19N": {(day - timedelta(days=i), f"TV{9810+i}", f"B-123{i}", f"78000{i}")
                     for i in range(3)}}
    assert eq._tv_fleet(rows, day) == {"A19N"}
    rows["A319"] = {(day - timedelta(days=8), "TV9823", *alias)}
    assert eq._tv_fleet(rows, day) == {"A19N"}
    rows["A319"] = {(day - timedelta(days=7), "TV9823", *alias)}
    assert not eq._tv_fleet(rows, day)


def tv_seed(root):
    directory = root / "flights"
    movements = root / "movements"
    directory.mkdir()
    save_rows(directory / (DAY + ".json"), [])
    history.store(movements, [(TV.source, DAY, "LXACTU", [west.receipt(TV)])], NOW)
    for i in range(3):
        shift = timedelta(days=i+1)
        leg = replace(TV, number=f"TV{9800+i}", scheduled=TV.scheduled-shift,
                      departed=TV.departed-shift, landed=TV.landed-shift)
        event = observed(leg.number, leg.day, "LXA", "CTU", "A19N", TV.source, NOW, f"B-123{i}",
                         f"78000{i}", status="landed", dep_date_actual=leg.day, dep_time_actual="23:00",
                         arr_date_actual=str(leg.landed.date()), arr_time_actual="00:01")
        save_rows(directory / (leg.day + ".json"), [event])
        history.store(movements, [(TV.source, leg.day, "LXACTU", [west.receipt(leg)])], NOW)
    return directory


def test_tibet_refresh_is_fill_only_requires_an_independent_fleet_and_preserves_queues(tmp_path, monkeypatch):
    directory = tv_seed(tmp_path)
    events, state = [], {}
    airports = {"CTU", "LXA"}

    async def fetch(client, number, today):
        assert number == TV.number
        return eq.parse(TV_HTML, number, today)

    monkeypatch.setattr(eq, "fetch", fetch)
    asyncio.run(eq.review(NOW, state, directory, [], airports, events))
    assert len(events) == 1 and events[0]["actual_aircraft"] == "A19N"
    assert state["equipment_history"]["matched"] == 1
    assert not eq.eligible(directory, [DAY], NOW, airports, [], [])[0]
    days = [str(NOW.date() - timedelta(days=x)) for x in range(1, 5)]
    assert not eq.eligible(directory, days, NOW, airports, [], events)[0]
    assert not eq.eligible(directory, days, NOW, airports, [], [dict(events[0], flight_no="TBA9820")])[0]
    save_rows(directory / (DAY + ".json"), events)
    assert not eq.eligible(directory, days, NOW, airports, [], [])[0]


@pytest.mark.parametrize("problem", ["ambiguous_route", "wrong_clock", "circulation", "no_tail",
                                     "wrong_status", "short_reference", "unknown_tail"])
def test_weak_tibet_references_are_not_a_basis_for_confirmation(tmp_path, problem):
    import json

    directory = tv_seed(tmp_path)
    days = [str(NOW.date() - timedelta(days=x)) for x in range(1, 5)]
    path = directory / (days[-1] + ".json")
    row, = json.loads(path.read_bytes())
    if problem == "ambiguous_route":
        other = replace(TV, origin="CTU", destination="SHA")
        history.store(tmp_path / "movements", [(TV.source, DAY, "CTUSHA", [west.receipt(other)])], NOW)
    elif problem == "wrong_clock":
        row["dep_time_actual"] = "23:15"
    elif problem == "circulation":
        row["source"] = "trip_history"
    elif problem == "no_tail":
        row["registration"] = ""
    elif problem == "wrong_status":
        row["status"] = "scheduled"
    elif problem == "short_reference":
        row["icao_hex"] = "780001"
    elif problem == "unknown_tail":
        row["registration"] = "B-1230"
    save_rows(path, [row])
    assert not eq.eligible(directory, days, NOW, {"LXA", "CTU", "SHA"}, [], [])[0]
