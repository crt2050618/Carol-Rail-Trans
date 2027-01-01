"""Dated domestic movements, anonymous aircraft, regional gaps and alias migration."""
import asyncio
from datetime import datetime, timedelta
import json

import httpx
import pytest

import movement_feed as m
import western_feed as w
from backend.aviation_ref import (REGIONAL_TYPES, flight_identity, flight_no_to_callsign,
                                  matching_airframe, normalize_aircraft_code)
from backend.database import get_conn, init_db, upsert_flight_record
from backend.flight_dedupe import deduplicate
from backend.flight_legs import PENDING, apply_evidence, merge_radar_times
from backend.services.cloud_git import merge_rows, save_rows
from backend.services.providers import CHINA_FLEET_TYPE_BATCHES, Tar1090AircraftIndex, VrsBulkRouteIndex

NOW = datetime(2026, 12, 28, 9, tzinfo=w.BJT)
DATE = "2026-12-27"
APS = {"KMG", "XIY", "AKU", "LXA", "XNN", "YUS", "CTU", "URC", "KHG", "KWE", "HYN"}
TAILS = {"B-123A": ("A20N", "780001"), "B-3288": ("A319", "780002")}
SC = dict(airlineCode="3U", flightNo="3U1234", flightStatus="到达", stopCode=0,
          deptCityCode="KMG", destCityCode="XIY", deptFlightDate=DATE,
          actualDeptDate=DATE, actualDestDate=DATE, std="07:30", atd="07:44", ata="09:35",
          planeType="A320", planeRegNo="123A")
CZ = dict(fltNr="CZ1234", ocFltNr="CZ1234", fltSts="ONN", actDepArp="URC",
          depArp="URC", actArvArp="KHG", arvArp="KHG", schDepDt=DATE+" 23:00",
          actDepDt=DATE+" 23:12", actArvDt="2026-12-28 00:55", smplAcfleet="736")
TV = {"FlightNumber":"TV1234", "DepartureAirport":{"LocationCode":"XNN"},
      "ArrivalAirport":{"LocationCode":"YUS"},
      "DepartureDateTime":{"Scheduled":DATE+" 11:00", "Actual":DATE+" 11:20"},
      "ArrivalDateTime":{"Actual":DATE+" 12:40"}}
HIT = dict(source="adsb_lol", callsign="TBA1234", flight_no="TV1234", origin="CTU",
           destination="YUS", flight_date=DATE, registration="B-3288", icao_hex="780002",
           actual_aircraft="A319", captured_at=DATE+"T12:00:00+08:00", status=PENDING)


def parse(source, rows, query):
    return w.parse(source, rows, query, DATE, APS, NOW)


def test_airframe_correction_requires_three_matching_fields_and_retains_original(tmp_path):
    row = dict(HIT, registration="B-30D8", icao_hex="781866", actual_aircraft="A20N")
    corrected, = deduplicate([row])
    assert corrected["actual_aircraft"] == "A21N" and corrected["prior_observations"] == [row]
    assert corrected["model_source"] == "airframe_reference" and "b-30d8" in corrected["model_url"]
    assert deduplicate([corrected]) == [corrected]
    for other in (dict(row, registration="B-30D9"), dict(row, icao_hex="781860"),
                  dict(row, actual_aircraft="A319"), dict(row, source="manual_import")):
        assert deduplicate([other]) == [other]
    idx = Tar1090AircraftIndex(tmp_path)
    idx.aircraft = {"781866": ("B-30D8","A20N")}
    ac = idx.enrich_aircraft({"hex":"781866", "aircraft_icao":"UNKNOWN"})
    assert ac["aircraft_icao"] == "A21N" and "321" in ac["aircraft_name"]
    assert idx.enrich_aircraft(dict(ac, registration="B-30D9",aircraft_icao="A20N"))["aircraft_icao"] == "A20N"
    sc, = parse("airline_3u", [dict(SC, planeRegNo="30D8", planeType="A321")], "3U1234")
    proof = w.identify(sc, {}, {"B-30D8": ("A20N","781866")}, NOW)
    assert proof["actual_aircraft"] == "A21N" and proof["model_url"] == corrected["model_url"]
    assert not w.identify(sc, {}, {"B-30D8": ("A20N","781860")}, NOW)


@pytest.mark.parametrize("reg,hx,raw,expected", [
    ("B-32E6", "781F4D", "A319", "A19N"),
    ("B-32KK", "7821E5", "A319", "A19N"),
    ("B-32S3", "782443", "A319", "A19N"),
    ("B-328C", "781D14", "A319", "A19N"),
    ("B-32MF", "782280", "A319", "A19N"),
    ("B-323J", "781B77", "A19N", "A319"),
    ("B-320G", "7819DA", "A19N", "A319"),
    ("B-HNE", "78016D", "B77W", "B773"),
])
def test_documented_variant_conflicts_only_adjust_matching_airframes(reg, hx, raw, expected):
    row = dict(HIT, registration=reg, icao_hex=hx, actual_aircraft=raw)
    adjusted, = deduplicate([row])
    assert adjusted["actual_aircraft"] == expected and adjusted["status"] == PENDING
    assert adjusted["model_source"] == "airframe_reference" and adjusted["model_url"].startswith("https://")
    assert adjusted["prior_observations"] == [row]
    assert deduplicate([adjusted]) == [adjusted]
    for a, b in [(raw, expected), (expected, raw)]:
        assert matching_airframe((reg, a), reg, hx, b)
        assert not matching_airframe((reg, a), reg, "777777", b)
        assert not matching_airframe(("B-7000", a), reg, hx, b)
        assert not matching_airframe((reg, "A320"), reg, hx, b)
    for other in [dict(row, source="manual_import"), dict(row, source="airline_cz", model_source="airline_cz"),
                  dict(row, registration="B-HNR", icao_hex="780A9C", actual_aircraft="B77W")]:
        assert deduplicate([other]) == [other]


def test_wrong_registry_variant_cannot_override_known_ceo_or_an_explicit_type():
    leg, = parse("airline_tv", [{"FlightLegInfo": [TV]}], "TV1234")
    tail = {"B-323J": ("A19N", "781B77")}
    row = dict(HIT, registration="B-323J", icao_hex="781B77")
    fixed = w.identify(leg, w.radar_index([row]), tail, NOW)
    assert fixed["actual_aircraft"] == "A319" and fixed["registration"] == "B-323J"
    old = dict(fixed, model_source="tar1090", actual_aircraft="A19N")
    old.pop("model_url")
    assert deduplicate([old]) == [dict(fixed, prior_observations=[old])]
    # Matching codes and times do not resolve a contradiction in the
    # carrier's explicit aircraft variant.
    assert not w.identify(w.Leg(**dict(vars(leg), model="A319neo")), w.radar_index([row]), tail, NOW)


def test_timed_archive_accepts_only_proven_model_discrepancies():
    from archive_collect import timed_sightings
    stamp = datetime.fromisoformat(HIT["captured_at"]).timestamp()
    points = [[0., 35., 99., 22600, 372, 180., 0, 100, dict(type="adsb_icao", nic=8, flight="TBA1234")]]
    data = dict(r="B-32E6", icao="781F4D", t="A319", timestamp=stamp, trace=points)
    catalog = {"781F4D": ("B-32E6", "A19N")}
    hit, = timed_sightings(data, catalog)
    assert hit["actual_aircraft"] == "A319"  # keep the reported type as evidence
    leg, = parse("airline_tv", [{"FlightLegInfo": [TV]}], "TV1234")
    event = w.identify(leg, w.radar_index([hit]), {"B-32E6": ("A19N", "781F4D")}, NOW)
    assert event["actual_aircraft"] == "A19N"
    assert not list(timed_sightings(dict(data, t="A320"), catalog))
    assert not list(timed_sightings(dict(data, r="B-32E7"), catalog))


def test_verified_neo_keeps_pending_status_and_matching_observation_time(tmp_path):
    row = dict(HIT, registration="B-329Y", icao_hex="781DB9", actual_aircraft="A319")
    fixed, = deduplicate([row])
    leg, = parse("airline_tv", [{"FlightLegInfo":[TV]}], "TV1234")
    proof = w.identify(leg, w.radar_index([fixed]), {"B-329Y": ("A19N","781DB9")}, NOW)
    assert proof["actual_aircraft"] == "A19N" and proof["registration"] == "B-329Y"
    db = tmp_path / "types.db"
    init_db(db)
    with get_conn(db) as conn:
        assert upsert_flight_record(conn,row) == "inserted"
        assert upsert_flight_record(conn,dict(fixed,icao_hex="ABCDEF")) == "skipped"
        assert upsert_flight_record(conn,fixed) == "updated"
        assert upsert_flight_record(conn,fixed) == "skipped"
        current = conn.execute("SELECT actual_aircraft,status FROM flight_records").fetchone()
        assert tuple(current) == ("A19N",PENDING)
        prior = conn.execute("SELECT * FROM flight_record_history").fetchall()
        assert len(prior) == 1 and json.loads(prior[0][2])["actual_aircraft"] == "A319"


def test_sichuan_actual_leg_only_normalizes_tail_and_honors_switch():
    next_leg = dict(SC, deptCityCode="XIY", destCityCode="AKU", std="10:30", atd="10:50",
                    ata="14:10", planeType="A319", planeRegNo="B3288")
    summary = dict(SC, destCityCode="AKU", stopCode="1", stopairport="XIY")
    rows = [SC, next_leg, summary, SC, {"flightNo":"3U1234"}, dict(SC, flightNo="3U9999")]
    legs = parse("airline_3u", rows, "3U1234")
    results = [w.identify(x, {}, TAILS, NOW) for x in legs]
    assert [(r["origin"], r["destination"], r["registration"], r["actual_aircraft"]) for r in results] == [
        ("KMG", "XIY", "B-123A", "A20N"), ("XIY", "AKU", "B-3288", "A319")]
    assert not parse("airline_3u", rows[:3], "KMGAKU")
    assert not parse("airline_3u", [SC, dict(SC, planeRegNo="3288")], "KMGXIY")
    assert w.identify(legs[0], {}, {"B-123A": ("A319", "780001")}, NOW) is None


@pytest.mark.parametrize("mod", [
    {"flightStatus":"取消"}, {"flightStatus":"计划"}, {"planeRegNo":""}, {"planeRegNo":"1234?"},
    {"actualDestDate": "2026-12-29"}, {"deptFlightDate": "2026-12-26"},
    {"alternateFlightDetails": [{"alternate": True}]}, {"stopCode":"1"}, {"atd": "25:12"},
    {"ata":"07:45"}, {"airlineCode":"CA"}, {"destCityCode":"HKG"},
])
def test_sichuan_bad_leg_is_not_a_hit(mod):
    assert not parse("airline_3u", [dict(SC, **mod)], "3U1234")


def _pair_history(directory, records):
    checks = []
    for age, number, a, b in records:
        day = str(NOW.date() - timedelta(days=age))
        row = (number, a, b, day+"T11:00:00+08:00", day+"T11:12:00+08:00",
               day+"T12:15:00+08:00", "", "")
        checks.append(("airline_"+number[:2].lower(), day, a+b, [row]))
    w.history.store(directory / "movements", checks, NOW)


def test_western_rotation_promotes_prior_confirmed_service_without_adding_flights(tmp_path):
    folder = tmp_path / "flights"
    folder.mkdir()
    day = NOW.date() - timedelta(days=1)
    (folder / (str(day) + ".json")).write_text("[]", encoding="utf-8")
    _pair_history(tmp_path, [
        (2, "3U8229", "KMG", "XIY"), (4, "3U8229", "KMG", "XIY"),
        (8, "3U8123", "CTU", "YUS"),  # same weekday
        (3, "3U8991", "CTU", "KMG"), (3, "3U8993", "CTU", "KMG"),
        (2, "3U9000", "XNN", "YUS"), (1, "3U9000", "XNN", "YUS"),
        (3, "CZ1111", "URC", "KHG"), (4, "CZ1111", "URC", "KHG"),
        (8, "3U8900", "CTU", "PEK"),
    ])
    pool = ["CTULXA", "CKGXNN", "KMGXIY", "CTUXIC", "TXNZUH"]
    promoted = w._active_pairs("airline_3u", pool, folder, day, APS | {"PEK"})
    assert promoted == ["CTULXA", "KMGXIY", "CKGXNN", "CTUYUS", "CTUXIC", "TXNZUH"]
    assert "XNNYUS" not in promoted  # only one earlier day
    assert "CTUKMG" not in promoted  # two numbers, same date
    jobs = w.plan("airline_3u", NOW.date(), folder, VrsBulkRouteIndex(), APS)
    assert ["CTUYUS", 1] in jobs and ["KMGXIY", 1] in jobs
    assert (folder / (str(day) + ".json")).read_text(encoding="utf-8") == "[]"


def test_cz_rotation_keeps_xinjiang_scope_and_excludes_conflicting_receipts(tmp_path):
    folder = tmp_path / "flights"
    folder.mkdir()
    day = NOW.date() - timedelta(days=1)
    _pair_history(tmp_path, [
        (2, "CZ6001", "KRY", "URC"), (3, "CZ6001", "KRY", "URC"),
        (8, "CZ6222", "CTU", "XIY"),
        (8, "CZ6002", "KRY", "KHG"), (8, "CZ6002", "KRY", "AKU"),
        (8, "CZ6003", "KRY", "YIN"),
    ])
    pool = ["URCKHG", "YLXURC", "URCINC"]
    assert w._active_pairs("airline_cz", pool, folder, day, APS | {"KRY"}) == [
        "URCKHG", "KRYURC", "YLXURC", "URCINC"]
    assert w._active_pairs("airline_tv", pool, folder, day, APS | {"KRY"}) == pool


def test_cz_requires_leg_and_real_times_not_seat_code():
    legs = parse("airline_cz", [CZ, dict(CZ, transArp="AKU"), dict(CZ, actArvDt=None),
                               dict(CZ, ocFltNr="MF0001"), dict(CZ, soflSeqNr="1_2"),
                               dict(CZ, actArvArp="AKU"), dict(CZ, fltSts="CNL")], "URCKHG")
    assert len(legs) == 1
    assert w.identify(legs[0], {}, TAILS, NOW) is None
    leg, = parse("airline_cz", [dict(CZ, acfleet="B737-800")], "CZ1234")
    row = w.identify(leg, {}, TAILS, NOW)
    assert (row["flight_date"], row["arr_date_actual"], row["registration"], row["actual_aircraft"]) == (
        DATE, "2026-12-28", "", "B738")
    assert not parse("airline_cz", [CZ], "KHGURC")
    assert not parse("airline_cz", [dict(CZ, ocFltNr="CZ1235")], "CZ1234")


def test_cz_ambiguous_32n_needs_independent_registration():
    item = dict(CZ, acfleet="A321NEO", smplAcfleet="32N")
    leg, = parse("airline_cz", [item], "URCKHG")
    assert w.identify(leg, {}, TAILS, NOW) is None
    hit = dict(HIT, callsign="CSN1234", flight_no="CZ1234", icao_hex="780001",
               captured_at=DATE+"T23:31:00+08:00", registration="B-123A", actual_aircraft="A20N")
    event = w.identify(leg, w.radar_index([hit]), TAILS, NOW)
    assert event["actual_aircraft"] == "A20N"
    old = dict(event, registration="", icao_hex="", actual_aircraft="A21N", model_source="airline_cz")
    improved, = apply_evidence([old], [event])
    assert improved["actual_aircraft"] == "A20N" and improved["prior_observations"] == [old]


def test_cz_32c_needs_the_actual_aircraft_and_one_exact_layout():
    item = dict(CZ, acfleet="A320", smplAcfleet="32C")
    leg, = parse("airline_cz", [item, item], "URCKHG")
    out = w.identify(leg, {}, TAILS, NOW)
    assert (out["actual_aircraft"], out["registration"], out["icao_hex"]) == ("A320", "", "")
    assert out["model_source"] == "airline_cz" and out["airline_layout"] == "32C"
    assert out["model_url"].startswith("https://www.csair.com/")
    assert not w.identify(leg, {}, TAILS, leg.landed - timedelta(seconds=1))
    assert w.receipt(leg) == w.receipt(w._leg("airline_cz", item))
    assert not w.identify(w._leg("airline_cz", item), {}, TAILS, NOW)
    for row in (dict(item, acfleet=""), dict(item, acfleet="A320NEO"), dict(item, smplAcfleet=None),
                dict(item, smplAcfleet="32N"), dict(item, smplAcfleet="32X")):
        unknown, = parse("airline_cz", [row], "URCKHG")
        assert w.identify(unknown, {}, TAILS, NOW) is None
    for mixed in ([item, dict(item, smplAcfleet="32X")], [dict(item, smplAcfleet=""), item]):
        conflict, = parse("airline_cz", mixed, "URCKHG")
        assert w.identify(conflict, {}, TAILS, NOW) is None
        assert w.receipt(conflict) == w.receipt(leg)
    assert not parse("airline_cz", [dict(item, transArp="KCA")], "URCKHG")
    assert not parse("airline_cz", [dict(item, actArvDt="")], "URCKHG")


def test_cz_32c_retains_direct_radar_priority_and_rejects_conflicts():
    item = dict(CZ, acfleet="A320", smplAcfleet="32C")
    leg, = parse("airline_cz", [item], "URCKHG")
    hit = dict(HIT, callsign="CSN1234", flight_no="CZ1234", icao_hex="780001",
               captured_at=DATE+"T23:31:00+08:00", registration="B-123A", actual_aircraft="A20N")
    verified = w.identify(leg, w.radar_index([hit]), TAILS, NOW)
    assert verified["registration"] == "B-123A" and verified["actual_aircraft"] == "A20N"
    assert "airline_layout" not in verified
    conflict = dict(hit, icao_hex="780002")
    assert w.identify(leg, w.radar_index([conflict]), TAILS, NOW) is None
    earlier = dict(hit, captured_at=DATE+"T20:31:00+08:00")
    assert not w.identify(leg, w.radar_index([earlier]), TAILS, NOW)["registration"]
    old = w.identify(leg, {}, TAILS, NOW)
    improved, = apply_evidence([old], [verified])
    assert improved["actual_aircraft"] == "A20N" and improved["prior_observations"] == [old]


def test_cz_a320neo_label_needs_timed_variant_evidence():
    leg, = parse("airline_cz", [dict(CZ, acfleet="A320NEO")], "URCKHG")
    tails = {**TAILS, "B-8847": ("A320", "7803CC")}
    hit = dict(HIT, callsign="CSN1234", flight_no="CZ1234", icao_hex="7803CC",
               captured_at=DATE+"T23:31:00+08:00", registration="B-8847", actual_aircraft="A320")

    def identify(*fixes):
        return w.identify(leg, w.radar_index(fixes), tails, NOW)

    event = identify(hit)
    assert (event["actual_aircraft"], event["registration"], event["reported_aircraft"]) == (
        "A320", "B-8847", "A320NEO")
    assert event["radar_captured_at"] == hit["captured_at"] and event["model_source"] == "tar1090"
    neo = dict(hit, registration="B-123A", icao_hex="780001", actual_aircraft="A20N")
    assert identify(neo)["actual_aircraft"] == "A20N"
    assert identify(neo, hit) is None and identify() is None
    for change in (dict(icao_hex=""), dict(icao_hex="780000"), dict(actual_aircraft="UNKNOWN"),
                   dict(callsign="CSN1235"), dict(captured_at=DATE+"T23:05:00+08:00"),
                   dict(registration="B-3288", icao_hex="780002", actual_aircraft="A319")):
        assert identify(dict(hit, **change)) is None


def test_tibet_only_correlates_unique_callsign_inside_segment():
    first = dict(TV, DepartureAirport={"LocationCode":"CTU"}, ArrivalAirport={"LocationCode":"XNN"},
                 DepartureDateTime={"Scheduled":DATE+" 08:00","Actual":DATE+" 08:10"},
                 ArrivalDateTime={"Actual":DATE+" 10:00"})
    early, late = parse("airline_tv", [{"FlightLegInfo":[first, TV]}], "TV1234")
    sightings = w.radar_index([HIT])
    assert not w.identify(early, sightings, TAILS, NOW)
    result = w.identify(late, sightings, TAILS, NOW)
    assert result["registration"] == "B-3288" and result["registration_source"] == "adsb_lol"
    for bad in [dict(HIT, callsign="TBA1235"), dict(HIT, icao_hex="780001"),
                dict(HIT, actual_aircraft="A320"), dict(HIT, captured_at=DATE+"T11:20:00+08:00"),
                dict(HIT, source="demo"), dict(HIT, captured_at=DATE+"T12:00:00")]:
        assert not w.identify(late, w.radar_index([bad]), TAILS, NOW)
    second = dict(HIT, icao_hex="780001", registration="B-123A", actual_aircraft="A20N")
    assert not w.identify(late, w.radar_index([HIT, second]), TAILS, NOW)
    assert not parse("airline_tv", [{"FlightLegInfo":[dict(TV, FlightStatus="取消"),
                     dict(TV, ArrivalDateTime={"Scheduled":DATE+" 12:40"})]}], "TV1234")


def test_keep_exact_sightings_across_stops_and_git_rebase():
    early = dict(HIT, source="adsb_fi", captured_at=DATE+"T09:00:00+08:00")
    late = dict(HIT, captured_at=DATE+"T15:30:00+08:00")
    leg, = parse("airline_tv", [{"FlightLegInfo":[TV]}], "TV1234")
    outside = merge_radar_times(late, early)
    assert not w.identify(leg, w.radar_index([outside]), TAILS, NOW)
    for bad in [dict(HIT, registration="B-123A"), dict(HIT, actual_aircraft="B738"),
                dict(HIT, callsign="TBA1235"), dict(HIT, flight_date="2026-12-26"),
                dict(HIT, icao_hex="780001"), dict(HIT, source="demo")]:
        assert merge_radar_times(outside, bad) == outside
    inside = dict(HIT, source="adsb_fi")
    merged, = merge_rows([outside], [inside])
    assert len(merged["radar_times"]) == 2
    assert merge_rows([inside], [merged]) == [merged]
    match = w.identify(leg, w.radar_index([merged]), TAILS, NOW)
    assert match["radar_captured_at"] == HIT["captured_at"]
    assert match["registration_source"] == "adsb_fi"
    invalid = dict(late, radar_times=[[1, "adsb_lol"], ["bad"], [10**30, "adsb_fi"]])
    assert not w.identify(leg, w.radar_index([invalid]), TAILS, NOW)


def test_buffer_observation_can_recover_an_earlier_segment_only_once(tmp_path):
    import radar_buffer
    idx = VrsBulkRouteIndex(tmp_path)
    idx.routes["TBA1234"] = ("CTU", "XNN", "YUS")
    current = {"TV1234|": dict(HIT, origin="", destination="", captured_at=DATE+"T14:00:00+08:00")}
    stamp = int(datetime.fromisoformat(HIT["captured_at"]).timestamp())
    sample = (stamp, [["TBA1234", "A319", "B-3288", "780002"]], "adsb_fi")
    for _ in range(2):
        radar_buffer.replay([sample], tmp_path, DATE, current, idx, APS, {})
    assert current["TV1234|"]["radar_times"] == [[stamp, "adsb_fi"]]
    assert len(current) == 1


def test_late_archive_matches_next_calendar_day_once(tmp_path):
    leg, = parse("airline_cz", [CZ], "CZ1234")
    state = {"untyped":[w._waiting(leg), ["broken"]], "matched":0}
    hit = dict(HIT, callsign="CSN1234", flight_no="CZ1234", flight_date="2026-12-28",
               captured_at="2026-12-28T00:10:00+08:00", capture_method="archive")
    save_rows(tmp_path / "2026-12-28.json", [hit])
    events = []
    pending = w.retry_waiting("airline_cz", state, NOW, tmp_path, APS, TAILS, events)
    assert not pending and state["matched"] == 1
    assert events[0]["flight_date"] == DATE and events[0]["registration"] == hit["registration"]
    assert not w.retry_waiting("airline_cz", state, NOW + timedelta(days=8), tmp_path, APS, TAILS, events)
    assert len(events) == 1


def test_missing_registration_cannot_erase_evidence(tmp_path):
    leg, = parse("airline_cz", [dict(CZ, acfleet="B737-800")], "CZ1234")
    event = w.identify(leg, {}, TAILS, NOW)
    newer = dict(event, registration="B-1001", icao_hex="780051")
    for source in ("adsb_lol", "manual_import", "airline_cz"):
        old = dict(newer, source=source)
        assert apply_evidence([old], [event]) == [old]
    updated, = apply_evidence([event], [newer])
    assert updated["registration"] == "B-1001" and event in updated["prior_observations"]
    db = tmp_path/"a.db"
    init_db(db)
    with get_conn(db) as conn:
        assert upsert_flight_record(conn, dict(newer, source="adsb_lol")) == "inserted"
        assert upsert_flight_record(conn, event) == "skipped"
        assert conn.execute("SELECT registration FROM flight_records").fetchone()[0] == "B-1001"


def test_only_move_unassigned_radar_tail_to_a_confirmed_later_leg(tmp_path):
    from backend.services.cloud_sync import _sync_snapshots

    today = datetime.now(w.BJT).date().isoformat()
    old = dict(HIT, flight_date=today, flight_no="CZ1234", callsign="CSN1234", origin="KHG",
               destination="XIY", registration="B-9999", actual_aircraft="B738")
    first = dict(old, source="airline_cz", status="landed", destination="URC",
                 registration="", icao_hex="", dep_time_actual="08:00", arr_time_actual="09:24")
    last = dict(old, source="airline_cz", status="landed", origin="URC",
                dep_time_actual="11:00", arr_time_actual="14:10")
    assert apply_evidence([old], [first]) == [old]
    for events in ([first, last], [last, first]):
        result = apply_evidence([old], events)
        assert not result[0]["registration"] and result[0]["prior_observations"] == [old]
        assert result[1]["registration"] == old["registration"]
    db = tmp_path/"a.db"
    init_db(db)
    with get_conn(db) as conn:
        upsert_flight_record(conn, old)
    save_rows(tmp_path/"flights"/(today+".json"), result)
    _sync_snapshots(db, tmp_path/"flights", automatic=True)
    with get_conn(db) as conn:
        assert [tuple(x) for x in conn.execute("SELECT origin,registration FROM flight_observations ORDER BY origin")] == [
            ("KHG",""), ("URC","B-9999")]
        assert conn.execute("SELECT COUNT(*) FROM flight_record_history").fetchone()[0] == 1


def test_regional_coverage_budget_and_checkpoints(tmp_path):
    batches = [t for batch in CHINA_FLEET_TYPE_BATCHES for t in batch]
    assert len(CHINA_FLEET_TYPE_BATCHES) == 4 and REGIONAL_TYPES.issubset(batches)
    assert normalize_aircraft_code("AJ27") == "C909"
    row = dict(HIT, flight_no="GS1001", actual_aircraft="E190", origin="", destination="")
    save_rows(tmp_path/(DATE+".json"), [row, dict(row, flight_no="UQ1002", actual_aircraft="C909"),
              dict(row, flight_no="GS1003", source="airline_hna"), dict(row, flight_no="CA1234")])
    regional = m.regional_plan(tmp_path, NOW.date())
    assert regional == [["GS1001", 1], ["UQ1002", 1]]
    pools = [[f"HU{a}{n:03}" for n in range(24)] for a in range(1, 5)]
    jobs = m.queries(NOW, {}, pools, gaps=[["HU1111", 2]], regional=regional)
    assert len(jobs) == 10 and len(set(job for job, _ in jobs)) == 10
    assert jobs[0][0][0] in m.FOCUS and jobs[-1][0][0] == "HU1111"
    assert ("GS1001", DATE) in dict(jobs)
    resumed = m.queries(NOW, jobs[-1][1], pools, regional=regional)
    assert ("GS1001", DATE) not in dict(resumed) and ("UQ1002", DATE) in dict(resumed)


def test_regular_daily_lookups_include_no_radar_and_regional_numbers(tmp_path):
    idx = VrsBulkRouteIndex()
    idx.routes = {"TBA1234": ("CTU","XNN","YUS"), "CSN1991": ("KHG","URC","XIY")}
    save_rows(tmp_path/(DATE+".json"), [dict(HIT, flight_no="CZ1991", callsign="CSN1991"),
              dict(HIT, flight_no="CZ1234", callsign="CSN1234", actual_aircraft="C909")])
    jobs = w.plan("airline_cz", NOW.date(), tmp_path, idx, APS)
    assert ["URCKHG",1] in jobs and jobs.index(["CZ1234",1]) < jobs.index(["CZ1991",1])
    assert ["TV1234",1] in w.plan("airline_tv", NOW.date(), tmp_path, idx, APS)
    assert not w.plan("airline_3u", NOW.date() - timedelta(days=1), tmp_path, idx, APS)


def test_tibet_pair_collects_only_same_route_actuals_in_one_lookup(tmp_path):
    async def handler(request):
        if request.method == "GET":
            return httpx.Response(200, text=''.join(f'<input id="{field}">' for field in
                                  ("flightNo", "flightDate", "DepartureHBDT", "ArrivalHBDT")))
        data = json.loads(request.content)["data"]
        if not data:
            form = {k: {} for k in ("FlightNumber", "Type", "DepartureDate", "DepartureAirport", "ArrivalAirport")}
            form["action"] = "/common/processFlightStatusQuery.do"
            return httpx.Response(200, json={"FlightStatus":{"processFlightStatusQuery":{
                "processFlightStatusQueryForm":form}}})
        assert data["Type"]["value"] == "byCityPair" and not data["FlightNumber"]
        assert data["DepartureAirport"]["value"] == "XNN" and data["ArrivalAirport"]["value"] == "YUS"
        assert data["DepartureDate"]["value"] == DATE
        legs = [TV, dict(TV, FlightNumber="TV6009"), dict(TV, FlightNumber="TV1222", StopQuantity="1"),
                dict(TV, FlightNumber="TV1223", StopAirport={"LocationCode":"CTU"}),
                dict(TV, FlightNumber="TV1224", DepartureAirport={"LocationCode":"LXA"}),
                dict(TV, FlightNumber="TV1225", ArrivalDateTime={"Scheduled":DATE+" 13:30"}),
                dict(TV, FlightNumber="TV1226", OperatingAirline={"Code":"CA"})]
        return httpx.Response(200, json={"FlightStatusResult":{"FlightInfoDetails":[{"FlightLegInfo":legs}]}})

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            state = dict(day=str(NOW.date()), jobs=[["XNNYUS",1]], cursor=0, checked=0, received=0)
            events = []
            save_rows(tmp_path / (DATE+".json"), [HIT])
            await w.collect(client, "airline_tv", state, NOW, tmp_path, VrsBulkRouteIndex(), APS, TAILS, events)
            assert state["received"] == 2 and state["checked"] == 1 and state["cursor"] == 1
            assert state["matched"] == 1 and state["awaiting"] == 1
            assert [v["flight_no"] for v in events] == ["TV1234"]
            assert {v[0] for v in state["checks"][0][3]} == {"TV1234", "TV6009"}
            assert state["checks"][0][2] == "XNNYUS"
            for query in ("XNNXNN", "XN1YUS", "XNN-YUS", "XNNYUS2"):
                with pytest.raises(ValueError):
                    await w.request_status(client, "airline_tv", query, DATE)
    asyncio.run(check())


def test_tibet_pair_rotation_only_searches_adjacent_western_airports(tmp_path):
    index = VrsBulkRouteIndex()
    index.routes = {"TBA9883": ("LXA", "BPX", "KMG"), "TBA9011": ("HYN", "LXA"),
                    "TBA9012": ("YUS", "YUS"), "TBA9789": (), "CSC1234": ("CTU", "YUS")}
    jobs = w.tibet_pairs(NOW.date(), index, APS | {"BPX", "LZY"})
    assert set(jobs) == {"CTULXA", "LXACTU", "CTULZY", "LZYCTU", "YUSXNN", "XNNYUS", "LXABPX", "BPXKMG"}
    assert "LXAKMG" not in jobs and len(jobs) <= 10
    # One receipt for a stopover must not suppress the missing onward leg.
    data = tmp_path / "flights"
    data.mkdir()
    def add(a, b):
        entry = ("TV9883", a, b, DATE+"T08:00:00+08:00", DATE+"T08:01:00+08:00",
                 DATE+"T10:01:00+08:00", "", "")
        w.history.store(tmp_path / "movements", [("airline_tv", DATE, a+b, [entry])], NOW)
    add("LXA", "BPX")
    assert w._unconfirmed(["TV9883"], data, DATE, index) == ["TV9883"]
    add("BPX", "KMG")
    assert w._unconfirmed(["TV9883", "TV9901"], data, DATE, index) == ["TV9901"]


def test_tibet_unlisted_winter_services_use_departure_weekday_and_no_synthetic_records(tmp_path):
    idx = VrsBulkRouteIndex()
    idx.routes = {f"TBA{i}": ("LXA", "XNN") for i in range(6100, 6300)}
    existing = tmp_path / "flights"
    existing.mkdir()
    aps = APS | {"BPX", "LJG", "TCZ"}
    for date, expect in [("2026-12-29", True), ("2026-12-30", False), ("2026-12-31", True),
                         ("2027-03-27", True), ("2027-03-30", False)]:
        flight = existing / (date + ".json")
        flight.write_text("[]", encoding="utf8")
        today = datetime.fromisoformat(date).date() + timedelta(days=1)
        jobs = w.plan("airline_tv", today, existing, idx, aps)
        assert jobs[:8] == [[n, 1] for n in w.PRIORITY["airline_tv"].split()]
        assert (["TV9883", 1] in jobs) == (date <= "2027-03-27")
        for fn in ("TV9709", "TV9710"):
            assert ([fn, 1] in jobs) == expect
        assert len(jobs) == len(set(map(tuple, jobs))) <= 144
        assert flight.read_text(encoding="utf8") == "[]"
    assert not (tmp_path / "movements").exists()


def test_tibet_discovers_verified_western_services_outside_standing_routes(tmp_path):
    service = NOW.date()
    data = tmp_path / "flights"
    data.mkdir()
    store = tmp_path / "movements"
    store.mkdir()
    checks = []
    for age in (1, 3, 7, 14, 21):
        day = str(service - timedelta(days=age))
        for number, ages, origin, destination in (
            ("TV7101", (7,), "LXA", "XNN"), ("TV7102", (1, 3), "KWE", "XIY"),
            ("TV7103", (14, 21), "CTU", "LXA"), ("TV7104", (3,), "KWE", "XIY"),
            ("TV7105", (7,), "PVG", "HYN"), ("TV7106", (7,), "XNN", "LXA"),
            ("TV7107", (7,), "LXA", "XXX"), ("TV7108", (7,), "CTU", "LXA"),
            ("TV7108", (7,), "CTU", "XNN")):
            if age in ages:
                receipt = (number, origin, destination, day+"T08:00:00+08:00",
                           day+"T08:05:00+08:00", day+"T10:25:00+08:00", "", "")
                checks.append(("airline_tv", day, number, [receipt]))
    w.history.store(store, checks, NOW)
    leads = w.tibet_discovery(service, data, APS | {"PVG"}, {"TV7106"})
    assert set(leads) == {"TV7101", "TV7102", "TV7103"}
    assert w.tibet_discovery(service, data, APS | {"PVG"}, set(leads) | {"TV7106"}) == []
    assert not list(data.iterdir())


def test_tv_rotates_remaining_slots_into_unseen_western_routes(tmp_path):
    idx = VrsBulkRouteIndex()
    idx.routes = {"TBA6011": ("XIY", "DLU"), "TBA6012": ("DLU", "XIY"),
                  "TBA6013": ("HYN", "PVG"), "TBA6014": ("XIY", "DLU", "XIY")}
    day = tmp_path / (DATE + ".json")
    day.write_text("[]", encoding="utf8")
    jobs = w.plan("airline_tv", NOW.date(), tmp_path, idx, APS | {"DLU", "PVG"})
    assert ["TV6011", 1] in jobs and ["TV6012", 1] in jobs
    assert not any(q in {"TV6013", "TV6014"} for q, age in jobs)
    assert len(set(map(tuple, jobs))) == len(jobs) <= 144
    assert day.read_text(encoding="utf8") == "[]"


def test_timed_through_flights_are_queries_only_and_recheck_missing_domestic_sector(tmp_path):
    idx = VrsBulkRouteIndex()
    carriers = {"3U", "CZ", "GS"}
    aps = APS | {"HGH", "PVG", "SZX"}
    rows = []
    for fn, path in (("3U2001", ("PVG", "HGH", "SZX")), ("CZ2002", ("XIY", "URC", "ASB")),
                     ("GS2003", ("PVG", "HGH", "HYN")), ("GS2004", ("CTU", "XNN", "LXA")),
                     ("GS2005", ("LXA", "XNN", "LXA")), ("GS2006", ("KHG", "URC", "XIY"))):
        cs = flight_no_to_callsign(fn)
        idx.routes[cs] = path
        rows.append(dict(HIT, flight_no=fn, callsign=cs))
    rows[2]["actual_aircraft"] = "E190"
    rows[-1]["callsign"] = "TBA2006"
    rows.extend([dict(rows[3], registration="", flight_no="GS2006", callsign=flight_no_to_callsign("GS2006")),
                 dict(rows[5], captured_at=DATE+"T22:00:00Z", callsign=flight_no_to_callsign("GS2006"))])
    scores = w.stopover_scores(rows, DATE, idx, aps, carriers)
    assert set(scores) == {"3U2001", "CZ2002", "GS2003", "GS2004"}
    assert scores["GS2004"] < scores["3U2001"]
    receipts = {("CZ2002", "XIY", "URC"), ("GS2004", "CTU", "XNN")}
    assert set(w.stopover_scores(rows, DATE, idx, aps, carriers, receipts)) == {"3U2001", "GS2003", "GS2004"}
    receipts.add(("GS2004", "XNN", "LXA"))
    assert "GS2004" not in w.stopover_scores(rows, DATE, idx, aps, carriers, receipts)
    assert all(r["status"] == PENDING for r in rows)


def test_hna_timed_jobs_preserve_dark_days_focus_and_gaps(tmp_path):
    idx = VrsBulkRouteIndex()
    for age in (1, 2, 3):
        day = str(NOW.date() - timedelta(days=age))
        rows = []
        if age != 2:
            for n in range(1100, 1130):
                rows.append(dict(HIT, flight_date=day, flight_no=f"GS{n}", callsign=flight_no_to_callsign(f"GS{n}"),
                                 status="landed", origin="URC", destination="KHG", actual_aircraft="E190"))
        if age == 1:
            for n in range(2000, 2200):
                cs = flight_no_to_callsign(f"GS{n}")
                idx.routes[cs] = ("CTU", "XNN", "YUS")
                rows.append(dict(HIT, flight_no=f"GS{n}", callsign=cs, destination="XNN",
                                 status="landed", actual_aircraft="E190"))
        rows.append(dict(HIT, flight_date=day, flight_no="CA1234"))
        save_rows(tmp_path / f"{day}.json", rows)
    before = {p: p.read_bytes() for p in tmp_path.glob("*.json")}
    jobs = m.regional_plan(tmp_path, NOW.date(), ["GS2000"], [["GS1100", 2]], index=idx, airports=APS)
    assert len(set(map(tuple, jobs))) == len(jobs) == 144
    assert ["GS2000", 1] not in jobs and ["GS1100", 2] not in jobs
    assert jobs[0] == ["GS2001", 1]
    assert sum(age == 2 for _, age in jobs) >= 24
    assert before == {p: p.read_bytes() for p in tmp_path.glob("*.json")}


def test_historical_gaps_require_timed_western_segments_and_stop_after_recovery(tmp_path):
    idx = VrsBulkRouteIndex()
    idx.routes = {"TBA1234": ("CTU","XNN","YUS"), "TBA9999": ("CTU","HYN","XNN"),
                  "TBA9998": ("CTU","XNN","CTU"), "TBA9997": ("CTU","XNN","YUS")}
    days = {n: (NOW.date() - timedelta(days=n)).isoformat() for n in (3, 4, 7)}
    for age, day in days.items():
        hit = dict(HIT, flight_date=day, captured_at=day+"T12:00:00+08:00")
        rows = [hit, dict(hit, flight_no="TV9999", callsign="TBA9999"),
                dict(hit, flight_no="TV9998", callsign="TBA9998"),
                dict(hit, flight_no="TV9997", callsign="TBA9997", captured_at=DATE+"T12:00:00+08:00")]
        (tmp_path / (day + ".json")).write_text(json.dumps(rows), encoding="utf8")
    assert w.historical_gaps("airline_tv", days, tmp_path, idx, APS) == [["TV1234",7],["TV1234",4]]
    day = days[7]
    path = tmp_path / (day + ".json")
    first = dict(hit, source="airline_tv", status="landed", destination="XNN", prior_observations=[hit])
    path.write_text(json.dumps([first]), encoding="utf8")
    assert ["TV1234",7] in w.plan("airline_tv", NOW.date(), tmp_path, idx, APS)
    second = dict(first, origin="XNN", destination="YUS", prior_observations=[])
    path.write_text(json.dumps([first, second]), encoding="utf8")
    assert ["TV1234",7] not in w.plan("airline_tv", NOW.date(), tmp_path, idx, APS)


@pytest.mark.parametrize("source,carrier,icao,cap", [
    ("airline_3u", "3U", "CSC", 288), ("airline_cz", "CZ", "CSN", 144),
    ("airline_tv", "TV", "TBA", 144)])
def test_history_shares_budget_preserves_core_and_never_fabricates_legs(
        source, carrier, icao, cap, tmp_path):
    idx = VrsBulkRouteIndex()
    idx.routes = {icao + str(n): ("URC","KHG","XIY") for n in range(1000, 1090)}
    yesterday = tmp_path / (DATE+".json")
    yesterday.write_text("[]", encoding="utf8")
    for age in range(2, 9):
        day = (NOW.date() - timedelta(days=age)).isoformat()
        rows = [dict(HIT, flight_date=day, flight_no=carrier+cs[3:], callsign=cs,
                     captured_at=day+"T12:00:00+08:00", origin="URC", destination="XIY")
                for cs in idx.routes]
        (tmp_path / (day+".json")).write_text(json.dumps(rows), encoding="utf8")
    jobs = w.plan(source, NOW.date(), tmp_path, idx, APS)
    assert len(jobs) == len({tuple(j) for j in jobs}) == cap
    assert [w.PRIORITY[source].split()[0],1] in jobs
    assert all(1 <= age <= 7 for _, age in jobs)
    if carrier != "TV":
        assert any(q.startswith(carrier) and age == 7 for q, age in jobs[:16])
        assert any(q.isalpha() and age > 1 for q, age in jobs[:16])
    assert yesterday.read_text(encoding="utf8") == "[]"


def test_pending_number_only_skips_a_complete_unambiguous_day(tmp_path):
    directory = tmp_path / "flights"
    directory.mkdir()
    index = VrsBulkRouteIndex()
    index.routes = {"CSC1234": ("KMG", "XIY", "AKU")}
    rows = [dict(HIT, flight_no="3U1234", callsign="CSC1234")]
    def pending():
        return w._open_numbers("airline_3u", directory, DATE, rows, index)

    def save(item):
        leg, = parse("airline_3u", [item], "3U1234")
        w.history.store(tmp_path / "movements", [("airline_3u", DATE, "3U1234", [w.receipt(leg)])], NOW)

    assert pending() == ["3U1234"]
    save(SC)
    assert pending() == ["3U1234"]
    following = dict(SC, deptCityCode="XIY", destCityCode="AKU", std="10:30", atd="10:32", ata="13:22")
    save(following)
    assert pending() == []
    save(dict(following, ata="14:12"))
    assert pending() == ["3U1234"]
    assert rows[0]["status"] == PENDING


@pytest.mark.parametrize("source,carrier,cap,minimum", [
    ("airline_3u", "3U", 288, 80), ("airline_cz", "CZ", 144, 30)])
def test_large_pair_pool_cannot_starve_expiring_queries(source, carrier, cap, minimum, tmp_path, monkeypatch):
    for age in range(1, 8):
        day = str(NOW.date() - timedelta(days=age))
        (tmp_path / (day + ".json")).write_text("[]", encoding="utf8")
    core = w.PRIORITY[source].split()
    pool = core + ["URC" + a + b + "X" for a in "ABCDEFGHJKLMNOP" for b in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]
    gaps = [[carrier + str(i+1000), 7 - i % 6] for i in range(160)]
    monkeypatch.setattr(w, "historical_gaps", lambda *args: gaps)
    monkeypatch.setattr(w, "pair_pool", lambda *args: pool)
    monkeypatch.setattr(w, "unresolved_numbers", lambda *args: [carrier + str(2000+i) for i in range(56)])
    jobs = w.plan(source, NOW.date(), tmp_path, VrsBulkRouteIndex(), APS)
    assert len(jobs) == len(set(map(tuple, jobs))) == cap
    assert all([pair, 1] in jobs for pair in core)
    assert sum(age > 1 and n.isalpha() for n, age in jobs) >= 18
    timed = [job for job in jobs if job[0].startswith(carrier) and job[1] > 1]
    assert len(timed) >= minimum and timed == gaps[:len(timed)]
    assert gaps[0] in jobs[:16]


def test_failed_lookup_retries_and_does_not_pin_airport(monkeypatch, tmp_path):
    async def broken(*args):
        raise ValueError("outage")
    monkeypatch.setattr(w,"request_status",broken)
    state = dict(day=str(NOW.date()), jobs=[["KMGXIY",1],["CTULXA",1]], cursor=0, checked=0, received=0)
    for expected in (0, 1):
        with pytest.raises(ValueError):
            asyncio.run(w.collect(None, "airline_3u", state, NOW, tmp_path, VrsBulkRouteIndex(), APS, TAILS, []))
        assert state["cursor"] == expected


def test_cz_known_empty_does_not_mask_real_errors():
    async def check():
        for code in ("60402", "UNAVAILABLE"):
            async def handler(req):
                return httpx.Response(200, json={"success":False, "errorCode":code})
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                if code == "60402":
                    assert await w.request_status(client, "airline_cz", "URCKHG", DATE) == []
                else:
                    with pytest.raises(ValueError):
                        await w.request_status(client, "airline_cz", "URCKHG", DATE)
    asyncio.run(check())


def test_tibet_empty_day_does_not_stall_other_flights(monkeypatch, tmp_path):
    empty = {"Code": "-2", "ShortText": "Did not find the corresponding flight information"}
    reply = {"FlightStatus": {"Error": empty}}
    assert w._tibet_results(reply) == []
    for error in (dict(empty, Code="OTHER"), dict(empty, ShortText="Server unavailable"), {}):
        with pytest.raises(ValueError):
            w._tibet_results({"FlightStatus": {"Error": error}})
    assert w._tibet_results(dict(reply, FlightStatusResult={"FlightInfoDetails":[TV]})) == [TV]

    async def lookup(client, source, query, day):
        return w._tibet_results(reply)

    monkeypatch.setattr(w, "request_status", lookup)
    state = dict(day=str(NOW.date()), jobs=[["TV6083",1],["TV9884",1]], cursor=0,
                 checked=0, received=0, attempts=1)
    events = []
    asyncio.run(w.collect(None, "airline_tv", state, NOW, tmp_path,
                          VrsBulkRouteIndex(), APS, TAILS, events))
    assert (state["cursor"], state["attempts"], state["checked"], state["received"]) == (1,0,1,0)
    assert not events


def test_public_forms_isolated_and_fixed():
    counter = []
    async def handler(req):
        assert "authorization" not in req.headers
        counter.append(req.url.host)
        if req.url.host == "global.sichuanair.com":
            assert req.url.path.endswith("/by-flight-no") and json.loads(req.content)["flightNo"] == "3U1234"
            return httpx.Response(200, json={"success":True,"result":[SC]})
        if req.url.host == "www.csair.com":
            assert req.url.params["dep"] == "URC" and req.url.params["arr"] == "KHG"
            return httpx.Response(200, json={"success":True,"data":[CZ]})
        if req.method == "GET":
            return httpx.Response(200, text='<input id="flightNo"><input id="flightDate">')
        payload = json.loads(req.content)
        assert payload["url"] == "http://@@domain@@/ibe/common/processFlightStatusQuery.do"
        if not payload["data"]:
            form = {"action":"/common/processFlightStatusQuery.do","FlightNumber":{},"Type":{},"DepartureDate":{}}
            return httpx.Response(200,json={"FlightStatus":{"processFlightStatusQuery":{"processFlightStatusQueryForm":form}}})
        assert payload["data"]["FlightNumber"]["value"] == "TV1234"
        return httpx.Response(200,json={"FlightStatusResult":{"FlightInfoDetails":[{"FlightLegInfo":[TV]}]}})
    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            for source, q in (("airline_3u","3U1234"), ("airline_cz","URCKHG"), ("airline_tv","TV1234")):
                result = await w.request_status(client, source, q, DATE)
                assert len(parse(source,result,q)) == 1
            with pytest.raises(ValueError):
                await w.request_status(client, "airline_tv", "https://example.org", DATE)
    asyncio.run(check())
    assert len(counter) == 5


def test_archive_and_legacy_unassigned_cgz_use_one_sqlite_key_with_both_observations():
    old = dict(HIT, origin="", destination="", callsign="CGZ7169", flight_no="CGZ7169",
               source="adsb_fi", airline_iata="CGZ")
    latest = dict(old, flight_no="GY7169", airline_iata="GY", source="adsb_lol",
                  captured_at=DATE+"T11:31:00+08:00", capture_method="archive")
    row, = deduplicate([latest, old])
    assert row["flight_no"] == "GY7169" and row["source"] == "adsb_fi"
    assert row["status"] == PENDING and not row["origin"]
    assert old in row["prior_observations"] and latest in row["prior_observations"]
    assert deduplicate([row]) == [row] and deduplicate([old, latest]) == [row]
    assert len(deduplicate([latest, dict(old, registration="B-123A")])) == 2
    assert len(deduplicate([latest, dict(old, status="active")])) == 2
    a = dict(old, origin="KWE", destination="ZUH", status="landed")
    b = dict(a, flight_no="GY7169", airline_iata="GY", airline_name="Gabon Airlines",
             captured_at=DATE+"T12:08:00+08:00")
    fixed, = deduplicate([a, b])
    assert fixed["airline_name"] == "多彩贵州航空"
    assert b in fixed["prior_observations"] and a in fixed["prior_observations"]


def test_cgz_alias_migration_is_idempotent_retains_all_ids(tmp_path):
    assert flight_identity("CGZ7101") == "GY7101" and flight_no_to_callsign("GY7101") == "CGZ7101"
    db = tmp_path/"a.db"
    init_db(db)
    with get_conn(db) as conn:
        conn.executescript("DROP VIEW flight_observations; CREATE VIEW flight_observations AS SELECT * FROM flight_records;")
        for n in ["CGZ7101","CGZ7102","GY7102"]:
            conn.execute("""INSERT INTO flight_records(flight_no,flight_date,origin,destination,
              actual_aircraft,registration,source,created_at,updated_at)
              VALUES (?,?,'KWE','HYN','E190','B-3299','adsb_fi',?,?)""", (n,DATE,DATE,DATE))
    init_db(db)
    init_db(db)
    with get_conn(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM flight_records").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM flight_record_history").fetchone()[0] == 1
        assert sorted(r[0] for r in conn.execute("SELECT flight_no FROM flight_observations")) == ["GY7101","GY7102"]
    original = dict(HIT,flight_no="CGZ7102",callsign="CGZ7102",status="landed")
    row, = deduplicate([original, dict(original, flight_no="GY7102")])
    assert row["flight_no"] == "GY7102" and original in row["prior_observations"]
