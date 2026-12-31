"""Fill-only, type-only checks for independently timed CZ arrivals."""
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
SAMPLE = ["736", "B38M", 25, 9]
BODY = """<tr><td>Thu, Dec 31</td><td>Urumqi <span>(URC)</span></td><td>Yining (YIN)</td>
<td>7M8</td><td>23:00</td><td>00:01</td><td><b>Arrived</b></td></tr>"""
HTML = f"""<title>China Southern Airlines {FN} Flight Status</title>
<h2>Flight History for {FN}</h2><table>
<tr><th>Date</th><th>Airport</th><th>Aircraft Type</th><th>Departure</th>
<th>Arrival</th><th>Status</th></tr><tr><th>Departure</th><th>Arrival</th></tr>
{BODY}</table><div>VariFlight 2027-01-01</div>"""


def seed(root, n=25):
    directory = root / "flights"
    directory.mkdir(exist_ok=True)
    save_rows(directory / (DAY + ".json"), [])
    history.store(root / "movements", [("airline_cz", DAY, "URCYIN", [west.receipt(LEG)])], NOW)
    rows = [(*west.receipt(LEG)[:6], "736")]
    for i in range(n):
        day = str(NOW.date() - timedelta(days=1 + i % 5))
        rows.append((f"CZ{7000+i}", "URC", "YIN", day+"T08:00:00+08:00",
                     day+"T08:03:00+08:00", day+"T09:06:00+08:00", "736",
                     f"B-{1000+i%9}", "B38M", f"78{i%9:04d}", day+"T08:23:00+08:00", "adsb_lol"))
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
    (BODY, BODY + BODY.replace("7M8", "73H")), (BODY, f"<script>{BODY}</script>"),
])
def test_non_arrival_or_ambiguous_row_cannot_supply_an_aircraft(old, new):
    assert not eq.parse(HTML.replace(old, new), FN, NOW.date())


def test_airline_clocks_and_control_are_both_required():
    for code in ("738", "73H"):
        item = (*ITEM[:2], code, *ITEM[3:])
        assert eq.confirm(LEG, item, ["732", "B738", 50, 17], NOW)["actual_aircraft"] == "B738"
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
            for value in ("TV9823", "CZ6823/other", "CZ99999", "CZ７８９"):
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
