"""Identity checks require airline receipts and one unambiguous in-flight interval."""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from backend import movement_history
from backend.flight_legs import PENDING, apply_evidence, observed
from backend.services.cloud_git import merge_rows, save_rows
import western_feed as west
import western_identity as wi

M = timedelta(minutes=1)
NOW = datetime(2027, 1, 2, 13, 10, tzinfo=west.BJT)
LEG = west.Leg("airline_tv", "TV9312", "CTU", "LXA", NOW - 190*M, NOW - 180*M, NOW - 60*M)
CZ = west.Leg("airline_cz", "CZ6309", "KHG", "URC", NOW - 328*M, NOW - 326*M, NOW - 220*M)
APS = {"LXA", "CTU", "KHG", "URC", "XNN", "PEK"}
TAILS = {"B-1234": ("A319", "780123"), "B-1235": ("A19N", "781234")}
SEEN = wi.Interval(LEG.departed - 12*M, LEG.landed + 7*M, "B-1234", "A319", 101)


def response(leg=LEG, **fields):
    params = wi.query([leg])
    row = dict(callsign=params["q"], reg="B-1234", aircraft_type="A319", flight_id=101,
               first_seen=(leg.departed - 12*M).astimezone(timezone.utc).isoformat(),
               last_seen=(leg.landed + 7*M).astimezone(timezone.utc).isoformat(),
               # Deliberately unrelated. These fields cannot enter an event.
               flight_number="WRONG", origin="WRONG", destination="WRONG", delay="WRONG")
    row.update(fields)
    return {"query": params["q"], "from": params["from"]+"T00:00:00", "to": params["to"]+"T00:00:00",
            "flights": [row]}


def arrivals(tmp_path, *legs):
    directory = tmp_path / "flights"
    directory.mkdir(exist_ok=True)
    checks = [(leg.source, leg.day, leg.origin + leg.destination, [west.receipt(leg)]) for leg in legs]
    movement_history.store(tmp_path / "movements", checks, NOW)
    return directory


def test_utc_query_does_not_lose_early_departures_and_ignores_external_routes():
    assert wi.query([CZ]) == dict(q="CSN6309", **{"from": "2027-01-01", "to": "2027-01-03"}, limit=wi.LIMIT)
    data = response(CZ)
    data["flights"] += [dict(data["flights"][0], callsign="CSN6309A", reg="B-1235")]
    hits = wi.parse(data, wi.query([CZ]))
    assert len(hits) == 1
    event = wi.confirm(CZ, wi.unique(CZ, hits, NOW), TAILS, NOW)
    assert (event["flight_no"], event["origin"], event["destination"]) == ("CZ6309", "KHG", "URC")
    assert event["flight_date"] == CZ.day and event["dep_time_actual"] == "07:44"
    assert event["registration_source"] == "asemanjoo" and event["model_source"] == "tar1090"
    assert event["movement_source"] == "airline_cz" and event["source"] == "verified_history"
    assert event["evidence_url"] == "https://asemanjoo.ir/en/flight/101"
    assert "WRONG" not in str(event)
    assert not {"first_seen", "last_seen", "reg", "flight_id", "aircraft_type"} & event.keys()
    with pytest.raises(ValueError):
        wi.query([LEG, CZ])
    with pytest.raises(ValueError):
        wi.query([replace(LEG, number="3U1234")])


@pytest.mark.parametrize("change", [
    {"flight_id": 0}, {"flight_id": True}, {"flight_id": "10/path"}, {"last_seen": "2027-01-01T00:00:00"},
    {"first_seen": "2027-01-02T23:00:00Z"}, {"first_seen": "yesterday"}, {"callsign": None},
])
def test_malformed_observation_is_not_evidence(change):
    with pytest.raises(ValueError):
        wi.parse(response(**change), wi.query([LEG]))


def test_reject_truncation_wrong_queries_duplicate_ids_and_overlapping_unidentified_aircraft():
    data, params = response(), wi.query([LEG])
    row = data["flights"][0]
    for bad in ([], dict(data, query="CSN6309"), dict(data, to=""), dict(data, flights=[row]*wi.LIMIT),
                dict(data, flights=[row, dict(row, reg="B-1235")])):
        with pytest.raises(ValueError):
            wi.parse(bad, params)
    assert wi.parse(dict(data, flights=[row, row]), params) == [SEEN]
    unknown = dict(row, reg=None, flight_id=102)
    assert wi.unique(LEG, wi.parse(dict(data, flights=[row, unknown]), params), NOW) is None


@pytest.mark.parametrize("bad", [
    replace(SEEN, first=LEG.departed - 41*M), replace(SEEN, last=LEG.landed + 26*M),
    replace(SEEN, first=LEG.departed + 9*M), replace(SEEN, last=LEG.landed - 9*M),
    replace(SEEN, tail="CN-123"), replace(SEEN, tail=""), replace(SEEN, last=SEEN.first),
])
def test_wrong_or_partial_observation_is_withheld(bad):
    assert wi.unique(LEG, [bad], NOW) is None


def test_no_stitching_or_transferring_the_previous_tail(tmp_path):
    inbound = replace(LEG, origin="XNN", destination="CTU", scheduled=LEG.scheduled - 165*M,
                      departed=LEG.departed - 165*M, landed=LEG.landed - 165*M)
    before = wi.Interval(inbound.departed - 12*M, inbound.landed + 7*M, "B-1235", "A19N", 102)
    folder = arrivals(tmp_path, LEG, inbound)
    events = wi.matches([LEG, inbound], [SEEN, before], folder, [], [], TAILS, NOW)
    assert [(r["origin"], r["registration"], r["actual_aircraft"]) for r in events] == [
        ("CTU", "B-1234", "A319"), ("XNN", "B-1235", "A19N")]
    assert wi.unique(LEG, [before], NOW) is None
    long = replace(before, last=LEG.departed + 25*M)
    assert wi.matches([LEG, inbound], [long, SEEN], folder, [], [], TAILS, NOW) == []
    assert wi.unique(LEG, [replace(SEEN, first=LEG.departed + 45*M),
                           replace(SEEN, last=LEG.departed + 35*M)], NOW) is None
    assert wi.unique(LEG, [SEEN], LEG.landed + 20*M) is None
    assert wi.unique(replace(LEG, landed=LEG.departed + 40*M),
                     [replace(SEEN, first=LEG.departed + 7*M, last=LEG.departed + 33*M)], NOW) is None


def test_registry_model_must_agree_and_a_unique_address_is_mandatory():
    for mapping in ({}, {"B-1234": None}, {"B-1234": ("A319", "")}, {"B-1234": ("A19N", "780123")}):
        assert wi.confirm(LEG, SEEN, mapping, NOW) is None
    assert wi.confirm(LEG, replace(SEEN, model=""), TAILS, NOW) is None
    assert wi.confirm(replace(LEG, model="A321NEO"), SEEN, TAILS, NOW) is None
    assert wi.confirm(replace(CZ, model="A320NEO"), SEEN, TAILS, NOW) is None


def test_midnight_uses_scheduled_date_and_checks_the_next_day_for_conflicts(tmp_path):
    leg = replace(CZ, scheduled=NOW - 14*60*M, departed=NOW - 14*60*M, landed=NOW - 12*60*M)
    hit = replace(SEEN, first=leg.departed - 10*M, last=leg.landed + 10*M)
    folder = arrivals(tmp_path, leg)
    assert wi.gaps(folder, [], APS, [], NOW, 30) == {}  # don't create missing snapshots
    save_rows(folder / "2027-01-01.json", [])
    assert wi.gaps(folder, [], APS, [], NOW, 30) == {leg.number: [leg]}
    events = wi.matches([leg], [hit], folder, [], [], TAILS, NOW)
    assert events[0]["flight_date"] == events[0]["dep_date_actual"] == "2027-01-01"
    assert events[0]["arr_date_actual"] == "2027-01-02"
    other = observed("CZ1234", "2027-01-02", "", "", "A319", "adsb_fi",
                     leg.landed - 20*M, "B-1234", "780123")
    assert wi.matches([leg], [hit], folder, [other], [], TAILS, NOW) == []
    assert wi.matches([leg], [hit], folder, [dict(other, flight_no=leg.number, callsign="CSN6309",
                                                   registration="B-1235", icao_hex="781234")], [], TAILS, NOW) == []


def test_occupied_ambiguous_and_nonwestern_legs_are_excluded(tmp_path):
    folder = arrivals(tmp_path, LEG, replace(CZ, destination="PEK"))
    assert wi.gaps(folder, [], APS, [], NOW, 30) == {LEG.number: [LEG]}
    competing = observed(LEG.number, LEG.day, "CTU", "XNN", "A319", "adsb_fi", NOW, "B-1234", "780123")
    assert not wi.gaps(folder, [competing], APS, [], NOW, 30)
    assert not wi.gaps(folder, [dict(competing, flight_no="TBA9312")], APS, [], NOW, 30)
    assert not wi.gaps(folder, [], APS, [competing], NOW, 30)
    assert not wi.gaps(folder, [dict(competing, status=PENDING, source="manual_import")], APS, [], NOW, 30)
    arrivals(tmp_path, replace(LEG, landed=LEG.landed + M))
    assert not wi.gaps(folder, [], APS, [], NOW, 30)


def test_raw_and_prior_observations_are_vetoes_and_merge_is_lossless(tmp_path):
    folder = arrivals(tmp_path, LEG)
    original = observed(LEG.number, LEG.day, "CTU", "PEK", "A319", "adsb_lol",
                        LEG.departed + 30*M, "B-1234", "780123", status=PENDING)
    def attempt(row):
        return wi.matches([LEG], [SEEN], folder, [row], [], TAILS, NOW)
    assert wi.gaps(folder, [original], APS, [], NOW, 30) == {LEG.number: [LEG]}
    for field, different in (("registration", "B-1235"), ("actual_aircraft", "A19N"), ("icao_hex", "780122")):
        bad = dict(original, **{field: different})
        assert not attempt(bad)
        assert not attempt(dict(original, prior_observations=[bad]))
    bad_time = dict(original, captured_at=(LEG.departed - M).isoformat(), registration="B-1235")
    sample = [int((LEG.departed + 56*M).timestamp()), "adsb_lol"]
    assert not attempt(dict(bad_time, radar_times=[sample]))
    actual = wi.confirm(LEG, SEEN, TAILS, NOW)
    assert not attempt(dict(actual, flight_no="TV9300", callsign="TBA9300"))
    result = attempt(original)
    merged = apply_evidence([original], result)
    assert len(merged) == 1 and merged[0]["status"] == "landed" and original in merged[0]["prior_observations"]
    assert apply_evidence(merged, result) == merged
    for combined in (merge_rows(merged, [original]), merge_rows([original], merged)):
        assert combined == merged


def test_local_fleet_can_only_veto_and_never_infer_an_aircraft(tmp_path, monkeypatch):
    folder = arrivals(tmp_path, CZ)
    hit = replace(SEEN, first=CZ.departed, last=CZ.landed)
    key = "/".join((CZ.number, CZ.day, CZ.origin, CZ.destination))
    monkeypatch.setattr(wi.cz_context, "context", lambda *a: {key: ["736", "B738", 48, 17]})
    assert wi.matches([CZ], [hit], folder, [], [], TAILS, NOW) == []
    assert wi.matches([CZ], [], folder, [], [], TAILS, NOW) == []


def test_selection_and_cooldown_prevent_repeated_lookups():
    age = 5*24*60*M
    old = replace(LEG, scheduled=LEG.scheduled - age, departed=LEG.departed - age, landed=LEG.landed - age)
    groups = {LEG.number: [old], CZ.number: [CZ]}
    assert wi.choose(groups, {}, NOW, 0) == LEG.number
    assert wi.choose(groups, {}, NOW, 5) == CZ.number
    previous = int(NOW.timestamp()) - 17*3600
    seen = {LEG.number: [previous, int(old.landed.timestamp())]}
    assert wi.choose(groups, seen, NOW, 0) == CZ.number
    groups[LEG.number].append(LEG)
    assert wi.choose(groups, seen, NOW, 0) == LEG.number
    seen[LEG.number][0] = int(NOW.timestamp()) - 3600
    assert wi.choose(groups, seen, NOW, 0) == CZ.number


def test_pacing_keeps_capacity_through_the_last_evening_arrivals():
    midnight = NOW.replace(hour=0, minute=0)
    limits = [wi.budget(midnight + i*M) for i in range(1440)]
    assert limits == sorted(limits)
    assert (limits[0], limits[9*60+23], limits[9*60+24]) == (36, 36, 37)
    assert (limits[12*60], limits[16*60], limits[20*60]) == (43, 53, 63)
    assert limits[23*60+23] == 71 and limits[23*60+24] == limits[-1] == wi.MAX_DAILY
    assert wi.budget(midnight + timedelta(days=1)) == 36


def test_paced_choices_keep_both_old_and_new_arrivals_eligible():
    age = timedelta(days=10)
    old = replace(LEG, scheduled=LEG.scheduled - age, departed=LEG.departed - age, landed=LEG.landed - age)
    groups = {LEG.number: [old], CZ.number: [CZ]}
    assert [wi.choose(groups, {}, NOW, i) for i in range(36, 42)] == [LEG.number, LEG.number, CZ.number] * 2
    # A recent slot cannot defeat cooldown. An empty fresh queue wastes no slot.
    stamp = int(NOW.timestamp())
    assert wi.choose(groups, {CZ.number: [stamp, stamp]}, NOW, 38) == LEG.number
    assert wi.choose({LEG.number: [old]}, {}, NOW, 38) == LEG.number


def run(tmp_path, state, now=NOW, events=None, rows=()):
    events = [] if events is None else events
    asyncio.run(wi.review(now, state, tmp_path / "flights", rows, APS, TAILS, events, 30))
    return events


def mock(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(wi.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def test_daily_allowance_does_not_consume_a_deferred_request(tmp_path, monkeypatch):
    arrivals(tmp_path, LEG)
    state = {"airframe_history": {"day": LEG.day, "used": 46}}
    requests = []
    def handler(request):
        requests.append(request.url)
        return httpx.Response(200, json=response())
    mock(monkeypatch, handler)
    # The 46th slot opened at 13:00. Do not advance last_check while waiting.
    assert not run(tmp_path, state, NOW.replace(minute=23))
    assert state["airframe_history"] == {"day": LEG.day, "used": 46} and not requests
    assert len(run(tmp_path, state, NOW.replace(minute=24))) == 1
    assert state["airframe_history"]["used"] == 47 and state["airframe_history"]["added"] == 1
    assert len(requests) == 1
    assert not run(tmp_path, state, NOW.replace(minute=53))
    assert len(requests) == 1


def test_one_request_then_idle_without_reprocessing_or_storing_response(tmp_path, monkeypatch):
    requests, state = [], {}
    def handler(request):
        requests.append(request.url)
        assert request.method == "GET" and str(request.url).split("?")[0] == wi.API
        assert set(request.url.params) == {"q", "from", "to", "limit"}
        assert request.url.params["q"] == "TBA9312" and "authorization" not in request.headers
        return httpx.Response(200, json=response())
    mock(monkeypatch, handler)
    assert run(tmp_path, state) == [] and not requests
    arrivals(tmp_path, LEG)
    assert not run(tmp_path, state, NOW + 7*M)
    result = run(tmp_path, state, NOW + 10*M)
    assert len(result) == 1 and state["airframe_history"]["matched"] == 1
    assert not run(tmp_path, state, NOW + 20*M)
    assert not run(tmp_path, state, NOW + 30*M, rows=result)
    assert len(requests) == 1 and state["airframe_history"]["used"] == 1
    assert "WRONG" not in str(state) and "flight_id" not in str(state) and "B-1234" not in str(state)
    state["airframe_history"].update(used=wi.MAX_DAILY, seen={})
    assert not run(tmp_path, state, NOW + 40*M) and len(requests) == 1


@pytest.mark.parametrize("code", [401, 403, 429, 503, 302, 200])
def test_unavailable_or_invalid_response_cant_damage_current_events(tmp_path, monkeypatch, code):
    arrivals(tmp_path, LEG)
    requests, state = [], {}
    other = observed("CZ8888", LEG.day, "KHG", "URC", "B738", "airline_cz", NOW)
    def handler(request):
        requests.append(request.url)
        return httpx.Response(code, text="not JSON", headers={"Retry-After": "172800",
                                                              "Location": "https://example.invalid"})
    mock(monkeypatch, handler)
    events = run(tmp_path, state, events=[other])
    assert events == [other] and state["airframe_history"]["failures"] == 1
    retry = datetime.fromisoformat(state["airframe_history"]["retry_at"])
    assert retry >= NOW + timedelta(hours=1 if code == 200 else 48)
    assert not run(tmp_path, state, NOW + 35*M)
    assert len(requests) == 1 and "example.invalid" not in str(state)


def test_http_date_and_rate_limit_floor():
    later = NOW + timedelta(days=3)
    response = httpx.Response(429, headers={"retry-after": format_datetime(later)})
    assert wi._retry(NOW, response, 1) == later
    assert wi._retry(NOW, httpx.Response(429), 1) >= NOW + timedelta(days=1)
    assert wi._retry(NOW, httpx.Response(403, headers={"retry-after": "bad"}), 1) >= NOW + timedelta(days=1)


def test_a_bad_interval_does_not_starve_the_next_callsign(tmp_path, monkeypatch):
    arrivals(tmp_path, CZ, LEG)
    requested, state = [], {}

    def handler(request):
        requested.append(request.url.params["q"])
        if requested[-1] == "CSN6309":
            return httpx.Response(200, json=response(CZ, last_seen=None))
        return httpx.Response(200, json=response())

    mock(monkeypatch, handler)
    assert not run(tmp_path, state)
    checkpoint = state["airframe_history"]
    assert checkpoint["error"] == "IncompleteResult" and CZ.number in checkpoint["paused"]
    event, = run(tmp_path, state, NOW + 10*M)
    assert event["flight_no"] == LEG.number and "error" not in checkpoint
    assert not run(tmp_path, state, NOW + 20*M, rows=[event])
    assert requested == ["CSN6309", "TBA9312"]


def test_multiple_incomplete_responses_back_off_across_numbers(tmp_path, monkeypatch):
    arrivals(tmp_path, CZ, LEG)
    state = {}
    mock(monkeypatch, lambda r: httpx.Response(200, json={"flights": []}))
    assert not run(tmp_path, state)
    assert not run(tmp_path, state, NOW + 10*M)
    checkpoint = state["airframe_history"]
    assert checkpoint["failures"] == 2 and set(checkpoint["paused"]) == {LEG.number, CZ.number}
    assert datetime.fromisoformat(checkpoint["retry_at"]) >= NOW + timedelta(hours=2)


def _type_row(leg):
    return observed(leg.number, leg.day, leg.origin, leg.destination, "A319", "trip_history",
                    NOW - 15*M, model_source="trip_history", movement_source=leg.source, status="landed",
                    dep_date_actual=str(leg.departed.date()), arr_date_actual=str(leg.landed.date()),
                    dep_time_sched=leg.scheduled.strftime("%H:%M"), dep_time_actual=leg.departed.strftime("%H:%M"),
                    arr_time_actual=leg.landed.strftime("%H:%M"))


def test_same_response_can_fill_a_matching_type_without_an_additional_request(tmp_path, monkeypatch):
    # Two completed legs on the same UTC day. One already has a type, the other needs a check.
    onward = replace(LEG, origin="LXA", destination="XNN", scheduled=LEG.scheduled + 65*M,
                     departed=LEG.departed + 65*M, landed=LEG.landed + 20*M)
    first = replace(LEG, scheduled=LEG.scheduled - 90*M, departed=LEG.departed - 90*M,
                    landed=LEG.landed - 90*M)
    arrivals(tmp_path, first, onward)
    base = _type_row(first)
    requests, state = [], {}

    def handler(request):
        requests.append(request.url.params)
        data = response(onward, reg="B-1235", aircraft_type="A19N")
        data["flights"].extend(response(first, flight_id=102)["flights"])
        return httpx.Response(200, json=data)

    mock(monkeypatch, handler)
    events = run(tmp_path, state, rows=[base])
    assert requests == [httpx.QueryParams(wi.query([onward]))]
    assert {(r["origin"], r["registration"]) for r in events} == {("CTU", "B-1234"), ("LXA", "B-1235")}
    merged = apply_evidence([base], events)
    assert base in merged[0]["prior_observations"] and merged[0]["actual_aircraft"] == "A319"
    assert apply_evidence(merged, events) == merged
    assert merge_rows([base], merged) == merge_rows(merged, [base]) == merged
    assert state["airframe_history"]["added"] == 1 and state["airframe_history"]["tails_added"] == 1


@pytest.mark.parametrize("change", [
    {"dep_time_sched": "00:00"}, {"dep_time_actual": "00:00"}, {"arr_date_actual": "2027-01-01"},
    {"callsign": "TBA9999"}, {"movement_source": "airline_cz"}, {"registration": "B-1235"},
    {"source": "manual_import"}, {"prior_observations": [{"source": "adsb_lol"}]},
    {"destination": "XNN"}, {"icao_hex": "123456"},
])
def test_a_protected_record_is_never_an_opportunistic_match(tmp_path, change):
    folder = arrivals(tmp_path, LEG)
    extra = {}
    row = dict(_type_row(LEG), **change)
    assert not wi.gaps(folder, [row], APS, [], NOW, 30, type_only=extra)
    assert extra == {}


def test_type_only_cannot_initiate_a_query_or_change_an_existing_type(tmp_path, monkeypatch):
    folder = arrivals(tmp_path, LEG)
    row = _type_row(LEG)
    mock(monkeypatch, lambda req: pytest.fail("no request permitted"))
    assert not run(tmp_path, {}, rows=[row])
    other = replace(LEG, origin="XNN", destination="CTU", scheduled=LEG.scheduled - 160*M,
                    departed=LEG.departed - 160*M, landed=LEG.landed - 160*M)
    assert wi.matches([other], [replace(SEEN, tail="B-1235", model="A19N")],
                      folder, [row], [], TAILS, NOW, type_only={LEG: row}) == []
    # Other numbers, dates outside the requested span and empty searches cannot match.
    yesterday = replace(LEG, scheduled=LEG.scheduled - timedelta(days=1),
                        departed=LEG.departed - timedelta(days=1), landed=LEG.landed - timedelta(days=1))
    assert not wi.matches([yesterday], [SEEN], folder, [row], [], TAILS, NOW, type_only={LEG: row})
    assert not wi.matches([CZ], [SEEN], folder, [row], [], TAILS, NOW, type_only={LEG: row})
    assert not wi.matches([], [SEEN], folder, [row], [], TAILS, NOW, type_only={LEG: row})


def _carrier_type(leg):
    row = dict(_type_row(leg), source=leg.source, model_source=leg.source, actual_aircraft="B738")
    del row["movement_source"]
    return row


def test_existing_cz_type_keeps_carrier_credit_and_clocks_when_a_tail_is_confirmed(tmp_path, monkeypatch):
    onward = replace(CZ, origin="URC", destination="XNN", scheduled=CZ.landed + 35*M,
                     departed=CZ.landed + 46*M, landed=NOW - 45*M)
    arrivals(tmp_path, CZ, onward)
    base = _carrier_type(onward)
    monkeypatch.setitem(TAILS, "B-1235", ("B738", "781234"))
    requests, state = [], {}

    def handler(request):
        requests.append(request.url.params)
        data = response(CZ)
        data["flights"].extend(response(onward, reg="B-1235", aircraft_type="B738", flight_id=102)["flights"])
        return httpx.Response(200, json=data)

    mock(monkeypatch, handler)
    events = run(tmp_path, state, rows=[base])
    assert requests == [httpx.QueryParams(wi.query([CZ]))]
    assert state["airframe_history"]["added"] == state["airframe_history"]["tails_added"] == 1
    merged = apply_evidence([base], events)
    assert len(merged) == 2
    second, first = merged
    assert first["registration"] == "B-1234" and second["registration"] == "B-1235"
    assert second["source"] == second["model_source"] == second["movement_source"] == "airline_cz"
    assert second["registration_source"] == "asemanjoo" and second["evidence_url"].endswith("/102")
    assert second["prior_observations"] == [base]
    assert all(second[k] == v for k, v in base.items() if k not in {"registration", "icao_hex", "captured_at"})
    assert apply_evidence(merged, events) == merged
    assert merge_rows([base], merged) == merge_rows(merged, [base]) == [first, second]


@pytest.mark.parametrize("change", [
    {"movement_source": "airline_tv"}, {"evidence_url": "other"}, {"registration_source": "adsb_lol"},
    {"model_source": "tar1090"}, {"split_registration": "B-1234"}, {"registration": "B-1234"},
    {"arr_time_actual": "00:00"}, {"prior_observations": [{"source": "adsb_lol"}]},
])
def test_cz_type_enrichment_excludes_disputed_or_already_credited_rows(tmp_path, change):
    folder = arrivals(tmp_path, CZ)
    extra = {}
    assert not wi.gaps(folder, [dict(_carrier_type(CZ), **change)], APS, [], NOW, 30, type_only=extra)
    assert not extra


def test_no_extra_cz_request_and_no_change_of_airline_type(tmp_path, monkeypatch):
    onward = replace(CZ, origin="URC", destination="XNN", scheduled=CZ.landed + 35*M,
                     departed=CZ.landed + 46*M, landed=NOW - 45*M)
    folder = arrivals(tmp_path, onward)
    row = _carrier_type(onward)
    mock(monkeypatch, lambda req: pytest.fail("no lookup for a confirmed model alone"))
    assert not run(tmp_path, {}, rows=[row])
    interval = replace(SEEN, first=onward.departed, last=onward.landed)
    assert wi.unique(onward, [interval], NOW) == interval
    assert wi.matches([CZ], [interval], folder, [row], [], TAILS, NOW, type_only={onward: row}) == []


def _connection():
    inbound = replace(LEG, origin="XNN", destination="CTU", scheduled=LEG.scheduled - 165*M,
                      departed=LEG.departed - 165*M, landed=LEG.landed - 165*M)
    partial = replace(SEEN, first=inbound.departed - 12*M, last=inbound.landed - 14*M, link_id=102)
    raw = observed(LEG.number, LEG.day, "XNN", "LXA", "A319", "adsb_lol",
                   LEG.departed + 26*M, "B-1234", "780123", status=PENDING)
    onward = west.identify(LEG, west.radar_index([raw]), TAILS, NOW)
    return inbound, partial, raw, onward


def test_short_final_requires_separate_fixes_and_one_already_needed_request(tmp_path, monkeypatch):
    inbound, partial, raw, onward = _connection()
    directory = arrivals(tmp_path, inbound, LEG)
    reply = response(inbound, flight_id=partial.link_id, last_seen=partial.last.isoformat())
    reply["flights"].extend(response()["flights"])
    calls = []
    def handler(request):
        calls.append(dict(request.url.params))
        return httpx.Response(200, json=reply)
    mock(monkeypatch, handler)
    assert not wi.unique(inbound, [partial], NOW)
    assert wi.gaps(directory, [raw, onward], APS, [], NOW, 30) == {LEG.number: [inbound]}
    state = {}
    result, = run(tmp_path, state, rows=[raw, onward])
    assert result["registration_observation"] == "onward_crosscheck"
    assert result["registration"] == partial.tail and result["evidence_url"].endswith("/102")
    assert result["observation_checks"] == ["https://asemanjoo.ir/en/flight/101"]
    assert result["aircraft_crosschecks"] == [f"{LEG.day}/{LEG.number}/CTU/LXA"]
    updated = apply_evidence([raw, onward], [result])
    assert onward in updated and len(updated) == 2
    assert any(raw in r.get("prior_observations", []) for r in updated)
    assert apply_evidence(updated, [result]) == updated
    assert not run(tmp_path, {}, NOW+10*M, rows=updated)
    assert calls == [{k: str(v) for k, v in wi.query([inbound]).items()}]
    assert state["airframe_history"]["matched"] == state["airframe_history"]["used"] == 1


def test_never_copy_a_later_tail_or_accept_broken_partial_evidence(tmp_path):
    inbound, partial, raw, onward = _connection()
    folder = arrivals(tmp_path, inbound, LEG)
    def attempt(intervals, rows=(raw, onward), **kw):
        return wi.matches([inbound], intervals, folder, rows, [], TAILS, NOW, airports=APS, **kw)
    assert attempt([partial, SEEN])
    assert attempt([replace(partial, last=inbound.landed - 15*M), SEEN])
    for intervals in (
        [SEEN], [partial], [partial, replace(SEEN, link_id=partial.link_id)],
        [partial, replace(SEEN, tail="B-1235", model="A19N")],
        [replace(partial, tail="B-1235", model="A19N"), SEEN],
        [replace(partial, last=inbound.landed - 16*M), SEEN],
        [replace(partial, first=inbound.departed + M), SEEN],
        [replace(partial, first=partial.first - 32*M), SEEN],
        [partial, replace(SEEN, first=LEG.departed + 15*M)],
        [partial, replace(SEEN, last=LEG.landed - 12*M)],
        [partial, replace(partial, tail="", link_id=103), SEEN],
        [partial, SEEN, replace(SEEN, link_id=103, tail="B-1235")],
    ):
        assert not attempt(intervals)
    assert not attempt([partial, SEEN], type_only={inbound: _type_row(inbound)})
    for rows in (
        [onward], [raw], [raw, dict(onward, dep_time_actual="00:00")],
        [dict(raw, icao_hex=""), onward], [raw, dict(onward, route_review="conflict")],
        [raw, dict(onward, registration_source="trip_history")],
        [raw, onward, dict(raw, flight_no="TV9901", callsign="TBA9901")],
        [raw, onward, dict(raw, captured_at=(inbound.departed + M*70).isoformat(),
                           registration="B-1235", icao_hex="781234", actual_aircraft="A19N")],
    ):
        assert not attempt([partial, SEEN], rows)


def test_independent_stopover_check_needs_two_unambiguous_airline_receipts(tmp_path):
    inbound, partial, raw, onward = _connection()
    folder = arrivals(tmp_path, inbound)
    def attempt():
        return wi.matches([inbound], [partial, SEEN], folder, [raw, onward], [], TAILS, NOW, airports=APS)
    assert not attempt()
    arrivals(tmp_path, LEG)
    assert attempt()
    arrivals(tmp_path, replace(LEG, landed=LEG.landed + M))
    assert not attempt()


def _previous_day(leg):
    ago = timedelta(days=1)
    return replace(leg, scheduled=leg.scheduled - ago, departed=leg.departed - ago, landed=leg.landed - ago)


@pytest.mark.parametrize("age", [1, 22, 29])
def test_older_lookup_does_not_lock_out_a_just_landed_flight(tmp_path, monkeypatch, age):
    earlier = _previous_day(LEG)
    today = replace(LEG, landed=NOW-age*M)
    folder = arrivals(tmp_path, earlier, today)
    save_rows(folder / (earlier.day + ".json"), [])
    calls, state = [], {}
    def handler(request):
        calls.append(request.url.params)
        result = response(today, flight_id=102, reg="B-1235", aircraft_type="A19N")
        result["from"] = wi.query([earlier])["from"] + "T00:00:00"
        result["flights"].extend(response(earlier)["flights"])
        return httpx.Response(200, json=result)
    mock(monkeypatch, handler)
    assert not run(tmp_path, state)
    checkpoint = state["airframe_history"]
    assert checkpoint["waiting_for_arrival"] == 1 and not checkpoint["seen"]
    assert checkpoint["used"] == 0 and not calls
    result = run(tmp_path, state, NOW + max(8, 30-age)*M)
    assert calls == [httpx.QueryParams(wi.query([earlier, today]))]
    assert {(r["flight_date"], r["registration"]) for r in result} == {
        (earlier.day, "B-1234"), (today.day, "B-1235")}
    assert checkpoint["used"] == 1 and checkpoint["waiting_for_arrival"] == 0
    assert not run(tmp_path, state, NOW + 90*M) and len(calls) == 1


def test_fresh_arrival_yields_one_turn_to_another_number(tmp_path, monkeypatch):
    earlier, today = _previous_day(LEG), replace(LEG, landed=NOW-22*M)
    folder = arrivals(tmp_path, earlier, today, CZ)
    save_rows(folder / (earlier.day + ".json"), [])
    calls, state = [], {}
    def handler(request):
        calls.append(request.url.params["q"])
        return httpx.Response(200, json=response(CZ))
    mock(monkeypatch, handler)
    run(tmp_path, state)
    assert calls == ["CSN6309"]
    assert set(state["airframe_history"]["seen"]) == {CZ.number}
    for current, events in [([_type_row(today)], []), ([], [_type_row(today)])]:
        settling = set()
        assert earlier in wi.gaps(folder, current, APS, events, NOW, 30, settling=settling)[LEG.number]
        assert not settling


def test_saving_a_request_cannot_sacrifice_a_last_hour_gap(tmp_path, monkeypatch):
    late = NOW.replace(hour=23, minute=36)
    earlier, today = _previous_day(LEG), replace(
        LEG, scheduled=LEG.scheduled+10*60*M, departed=LEG.departed+10*60*M, landed=late-20*M)
    folder = arrivals(tmp_path, earlier, today)
    save_rows(folder / (earlier.day + ".json"), [])
    calls = []
    def handler(request):
        calls.append(request.url.params)
        return httpx.Response(200, json=response(earlier))
    mock(monkeypatch, handler)
    result, = run(tmp_path, {}, late)
    assert result["flight_date"] == earlier.day and calls == [httpx.QueryParams(wi.query([earlier]))]


def test_late_first_leg_gets_one_turn_after_cooldown(tmp_path, monkeypatch):
    # First the LXA arrival, then a delayed receipt for the feeder into CTU.
    last = _previous_day(LEG)
    first = replace(last, origin="XNN", destination="CTU", scheduled=last.scheduled-143*M,
                    departed=last.departed-143*M, landed=last.departed-52*M)
    folder = arrivals(tmp_path, last)
    save_rows(folder / (last.day + ".json"), [])
    calls, state = [], {}

    def handler(request):
        calls.append(request.url.params)
        return httpx.Response(200, json=response(last if len(calls) == 1 else first))
    mock(monkeypatch, handler)
    landed, = run(tmp_path, state)
    save_rows(folder / (last.day + ".json"), [landed])
    arrivals(tmp_path, first)
    assert not run(tmp_path, state, NOW+15*60*M)
    assert len(calls) == 1
    found, = run(tmp_path, state, NOW+16*60*M)
    assert (found["origin"], found["destination"]) == ("XNN", "CTU")
    assert calls == [httpx.QueryParams(wi.query([leg])) for leg in (last, first)]
    assert not run(tmp_path, state, NOW+33*60*M)
    assert len(calls) == 2


def test_migrating_and_expiring_previous_queries_does_not_repoll(tmp_path, monkeypatch):
    old = _previous_day(_previous_day(LEG))
    folder = arrivals(tmp_path, old)
    save_rows(folder / (old.day + ".json"), [])
    stamp = int(NOW.timestamp())
    track = dict(seen={old.number: [stamp-17*3600, int(old.landed.timestamp())],
                       "TV9000": [stamp-18*86400, stamp-19*86400]})
    state = {"airframe_history": track}
    monkeypatch.setattr(wi, "fetch", lambda *_: pytest.fail("already checked"))
    assert not run(tmp_path, state)
    assert track["reviewed"] == {old.number: [old.day + "/CTULXA"]}
    assert not run(tmp_path, state, NOW+timedelta(days=17))
    assert track["reviewed"] == track["seen"] == {}


def test_shrinking_gaps_never_open_a_new_turn_and_failed_attempts_do_not_consume_it(tmp_path, monkeypatch):
    a, b = _previous_day(_previous_day(LEG)), _previous_day(LEG)
    folder = arrivals(tmp_path, a, b)
    for item in (a, b):
        save_rows(folder / (item.day + ".json"), [])
    track = dict(seen={b.number: [int(NOW.timestamp())-17*3600, int(b.landed.timestamp())]},
                 reviewed={b.number: wi._sectors([a, b])})
    assert wi.choose({a.number: [a]}, track["seen"], NOW, 0, reviewed=track["reviewed"]) is None
    track["reviewed"][b.number] = wi._sectors([b])
    mock(monkeypatch, lambda request: httpx.Response(503))
    assert not run(tmp_path, {"airframe_history": track})
    assert track["error"] == "HTTP 503"
    assert track["reviewed"][b.number] == wi._sectors([b])
    assert track["used"] == 1


def test_one_joint_turn_without_changing_fresh_urgent_or_cooldown_turns():
    oldest = _previous_day(_previous_day(LEG))
    joint = [_previous_day(CZ), CZ]
    groups = {LEG.number: [oldest], CZ.number: joint}
    for used in (0, 6, 36, 39):
        assert wi.choose(groups, {}, NOW, used) == CZ.number
        assert wi.choose(groups, {}, NOW, used + 1) == LEG.number
    assert wi.choose(groups, {}, NOW, 38) == CZ.number
    stamp = int(NOW.timestamp())
    assert wi.choose(groups, {CZ.number: [stamp, stamp]}, NOW, 36) == LEG.number
    assert wi.choose(groups, {}, NOW, 36, retention=3) == LEG.number
    assert wi.choose(groups, {}, NOW.replace(hour=23), 36) == LEG.number
    # Two completed legs on the same day are not a multi-date catch-up.
    groups[CZ.number] = [CZ, replace(CZ, origin="URC", destination="XNN")]
    assert wi.choose(groups, {}, NOW, 36) == LEG.number


def test_repeated_times_need_same_direction_two_prior_days_and_a_live_board_check():
    first = _previous_day(LEG)
    second = _previous_day(first)
    watch = {"day": LEG.day, "pending": [[850, "CTULXA"]]}
    def hints(*legs):
        return wi._upcoming({"airline_tv": {"today_watch": watch}}, legs, NOW)
    assert hints(first, second) == {LEG.number}
    assert not hints(first, first)
    assert not hints(first, replace(second, destination="XNN"))
    assert not hints(first, replace(second, landed=second.landed - 10*M))
    assert not hints(first, replace(second, landed=second.landed + 361*M))
    assert not hints(first, second, LEG)
    watch["pending"] = [[1200, "CTULXA"]]
    assert not hints(first, second)
    watch["earlier"] = [[830, "CTULXA"]]
    assert hints(first, second) == {LEG.number}
    watch["cancellations"] = {"CTULXA": [[LEG.number, "", ""]]}
    assert not hints(first, second)
    watch.pop("cancellations")
    watch["day"] = first.day
    assert not hints(first, second)


def test_live_departure_hint_expires_and_a_confirmed_leg_or_bad_watch_wins():
    def hints(off, seen, legs=(), source=LEG.source):
        watch = {"day": LEG.day, "departures": {"CTULXA": [[LEG.number, off, seen]]}}
        return wi._upcoming({source: {"today_watch": watch}}, legs, NOW)
    off, at = LEG.departed.isoformat(), NOW.isoformat()
    assert hints(off, at) == {LEG.number}
    assert not hints(off, at, [LEG])
    assert not hints(off, at, source=CZ.source)
    assert not hints((NOW - 360*M).isoformat(), at)
    assert not hints(off, (NOW + M).isoformat())
    assert not hints(off, "bad clock")
    assert not hints(off, NOW.replace(tzinfo=None).isoformat())
    assert not wi._upcoming({LEG.source: {"today_watch": None}}, [], NOW)


def test_soft_board_priority_never_wastes_a_turn_or_postpones_expiring_gaps():
    earlier = _previous_day(_previous_day(LEG))
    other = _previous_day(CZ)
    groups = {LEG.number: [earlier], CZ.number: [other]}
    soon = {LEG.number}
    assert wi.choose(groups, {}, NOW, 1, upcoming=soon) == CZ.number
    assert wi.choose(groups, {}, NOW, 1, upcoming=soon, retention=3) == LEG.number
    assert wi.choose(groups, {}, NOW.replace(hour=23), 1, upcoming=soon) == LEG.number
    assert wi.choose({LEG.number: [earlier]}, {}, NOW, 1, upcoming=soon) == LEG.number
    assert wi.choose(groups, {}, NOW, 1, upcoming=set(groups)) == LEG.number
    groups[LEG.number].append(LEG)
    assert wi.choose(groups, {}, NOW, 1, upcoming=soon) == LEG.number


def test_waiting_for_an_airborne_number_combines_two_dated_checks_in_one_call(tmp_path, monkeypatch):
    previous = _previous_day(_previous_day(LEG))
    other = _previous_day(CZ)
    folder = arrivals(tmp_path, previous, other)
    for item in (previous, other):
        save_rows(folder / (item.day + ".json"), [])
    seen = NOW - 10*M
    flight = replace(LEG, scheduled=NOW-120*M, departed=NOW-110*M, landed=NOW+30*M)
    watch = {"day": LEG.day, "departures": {"CTULXA": [
        [LEG.number, flight.departed.isoformat(), seen.isoformat()]]}}
    calls, state = [], {}
    def handler(request):
        calls.append(request.url.params)
        if len(calls) == 1:
            return httpx.Response(200, json=response(other))
        result = response(flight, flight_id=102, reg="B-1235", aircraft_type="A19N")
        result["from"] = wi.query([previous])["from"] + "T00:00:00"
        result["flights"].extend(response(previous)["flights"])
        return httpx.Response(200, json=result)
    mock(monkeypatch, handler)
    def check(at):
        events = []
        asyncio.run(wi.review(at, state, folder, [], APS, TAILS, events, 30,
                              feeds={LEG.source: {"today_watch": watch}}))
        return events
    first, = check(NOW)
    assert first["flight_no"] == other.number and first["flight_date"] == other.day
    assert set(state["airframe_history"]["seen"]) == {other.number}
    movement_history.store(tmp_path / "movements",
                           [(flight.source, flight.day, "CTULXA", [west.receipt(flight)])],
                           flight.landed)
    assert not check(NOW + 52*M)
    assert state["airframe_history"]["waiting_for_arrival"] == 1 and len(calls) == 1
    result = check(NOW + 60*M)
    assert calls == [httpx.QueryParams(wi.query([other])), httpx.QueryParams(wi.query([previous, flight]))]
    assert {(r["flight_date"], r["registration"]) for r in result} == {
        (previous.day, "B-1234"), (flight.day, "B-1235")}
    assert state["airframe_history"]["used"] == 2
    assert not check(NOW + 70*M) and len(calls) == 2
