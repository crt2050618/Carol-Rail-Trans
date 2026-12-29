"""Regional operator, legacy label and verified small-aircraft regressions."""
import json
from datetime import date

import global_feed as g
from backend.aviation_ref import (REGIONAL_TYPES, flight_no_to_callsign, get_aircraft_info,
                                  legacy_lam_number, normalize_aircraft_code, normalize_flight_no)
from backend.database import get_conn, init_db, upsert_flight_record
from backend.flight_dedupe import deduplicate, leg_key
from backend.services.collector import is_china_related
from backend.services.cloud_sync import _export_local_real_flights_to_cloud_files, _sync_snapshots
from backend.services.providers import CLOUD_FLEET_TYPE_BATCHES

DAY = date.today().isoformat()
OLD = dict(flight_date=DAY, origin="MPM", destination="JNB", flight_no="LM301", callsign="LAM301",
           source="adsb_lol", actual_aircraft="E190", registration="C9-ABC", captured_at=DAY+"T12:30:00+08:00")


def test_only_proven_mozambique_labels_change_and_survive_merges():
    for number, sign in [("LM301", "LOG301"), ("TM301", "LAM301"), ("9K13", "KAP13"), ("9X12", "FDY12"),
                         ("WST123", "WST123"), ("BHA71", "BHA71"), ("RVP501", "RVP501")]:
        assert flight_no_to_callsign(number) == sign and normalize_flight_no(sign) == number
    assert legacy_lam_number("LM0301", "LAM301", "adsb_fi") == "TM0301"
    for extra in [dict(callsign="LOG301"), dict(callsign=None), dict(source="manual_import"),
                  dict(callsign="LAM302"), dict(callsign="LAM301A")]:
        r = dict(OLD, **extra)
        assert deduplicate([r]) == [r]
    latest = dict(OLD, flight_no="TM301", captured_at=DAY+"T13:30:00+08:00")
    assert leg_key(OLD) == leg_key(latest)
    for group in [[OLD, latest], [latest, OLD]]:
        result, = deduplicate(group)
        assert result["flight_no"] == "TM301" and result["prior_observations"] == [OLD]
        assert deduplicate([result, OLD]) == [result]


def test_local_passenger_operators_and_distinct_overseas_callsigns():
    for cs, fn in [("NMG5671", "9D5671"), ("JOY1512", "JR1512")]:
        assert is_china_related(cs, "") and normalize_flight_no(cs) == fn
        assert flight_no_to_callsign(fn) == cs
    for cs in ("BHA954", "SZN404", "CFH24", "CGA321"):
        assert not is_china_related(cs, "")
        assert is_china_related(cs, "", dest="PEK")


def test_existing_lam_rows_retain_history_ids_and_do_not_duplicate_on_sync(tmp_path):
    db = tmp_path/"main.db"
    init_db(db)
    with get_conn(db) as conn:
        conn.executescript("DROP VIEW flight_observations; CREATE VIEW flight_observations AS SELECT * FROM flight_records;")
        for number, sign in [("LM301", "LAM301"), ("LM302", "LAM302"), ("TM302", "LAM302"),
                             ("LM305", "LOG305"), ("LM306", None), ("TM306", "LAM306")]:
            conn.execute("""INSERT INTO flight_records(flight_no,callsign,flight_date,origin,destination,
              actual_aircraft,registration,source,created_at,updated_at)
              VALUES(?, ?, ?, 'MPM','JNB','E190','C9-ABC','adsb_lol','0','0')""", (number, sign, DAY))
    init_db(db)
    init_db(db)
    with get_conn(db) as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM flight_records ORDER BY id")] == list(range(1, 7))
        prior, = conn.execute("SELECT record_id,prior_json FROM flight_record_history").fetchall()
        assert prior[0] == 1 and json.loads(prior[1])["flight_no"] == "LM301"
        assert sorted(r[0] for r in conn.execute("SELECT flight_no FROM flight_observations")) == [
            "LM305", "LM306", "TM301", "TM302", "TM306"]
        assert upsert_flight_record(conn, OLD) != "inserted"
    other = tmp_path/"clean.db"
    init_db(other)
    flights = tmp_path/"snapshot"
    flights.mkdir()
    file = flights/(DAY+".json")
    file.write_text(json.dumps([OLD]), encoding="utf-8")
    for n in (1, 0):
        assert _sync_snapshots(other, flights, automatic=True)["inserted"] == n
        assert _export_local_real_flights_to_cloud_files(0, other, flights, automatic=True) == (0, [])
    with get_conn(other) as conn:
        row, = conn.execute("SELECT flight_no,callsign,airline_iata FROM flight_records").fetchall()
        assert tuple(row) == ("TM301", "LAM301", "TM")


def test_regional_designators_and_shared_variants():
    assert len(CLOUD_FLEET_TYPE_BATCHES) == 3 and max(map(len, CLOUD_FLEET_TYPE_BATCHES)) <= 40
    for code, spelling in [
        ("B712", "Boeing 717-200"), ("SU95", "Superjet 100-95"), ("E45X", "Embraer ERJ-145XR"),
        ("E110", "EMB 110"), ("C402", "Cessna 402"), ("C404", "Cessna 404 Titan"),
        ("C408", "Cessna 408 SkyCourier"), ("P212", "Tecnam P2012 Traveller"),
        ("BN2P", "BN-2B"), ("BN2T", "BN-2T"), ("DHC2", "DHC-2 Beaver"),
        ("DHC3", "DHC-3 Otter"), ("DH2T", "DHC-2 Turbo Beaver"), ("DH3T", "DHC-3 Turbo Otter"),
        ("SW4", "SW4"), ("C212", "C-212 Aviocar"), ("JS31", "Jetstream 31"),
        ("A148", "An-148"), ("A158", "An-158"),
    ]:
        assert normalize_aircraft_code(spelling) == code
        assert (code in REGIONAL_TYPES) == (code != "B712")
        assert get_aircraft_info(code)["code"] == code and not get_aircraft_info(code)["is_widebody"]
    assert get_aircraft_info("C402")["short"] == "401 / 402"
    assert normalize_aircraft_code("ERJ145") == "E145"
    assert not g.plausible_model("DH3T", 6500, 404.7, 300)
    assert not g.plausible_model("C402", 35000, 200, 100)
    assert g.plausible_model("P212", 5500, 141, 170)
    for prefix in ["AMF", "CFS", "WIG", "SNC"]:
        assert g.operator(prefix+"8204") is None
