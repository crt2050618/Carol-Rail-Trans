"""Regional operator, legacy label and verified small-aircraft regressions."""
import json
from datetime import date

import global_feed as g
from backend.aviation_ref import (REGIONAL_TYPES, flight_no_to_callsign, get_aircraft_info,
                                  legacy_radar_number, normalize_aircraft_code, normalize_flight_no)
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
    assert legacy_radar_number("LM0301", "LAM301", "adsb_fi") == "TM0301"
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


def test_legacy_operator_needs_evidence_from_matching_radar_number():
    for old, cs, new in [("V7123", "SNG123", "LT123"), ("GDC71", "GDC71", "CN71"),
                         ("TTW201", "TTW201", "IT201"), ("CNM52A", "CNM52A", "CA52A"),
                         ("CCD1122", "CCD1122", "CA1122")]:
        sample = dict(OLD, flight_no=old, callsign=cs)
        fixed, = deduplicate([sample])
        assert fixed["flight_no"] == normalize_flight_no(cs) == new
        assert fixed["airline_iata"] == new[:2] and fixed["callsign"] == cs
        assert fixed["prior_observations"] == [sample]
        assert legacy_radar_number(old, cs + "1", "adsb_lol") == ""
        assert not legacy_radar_number(old, cs, "manual_import")
    volotea = dict(OLD, flight_no="V7123", callsign="VOE123")
    assert deduplicate([volotea]) == [volotea]
    assert normalize_flight_no("VOE123") == "V7123"
    assert flight_no_to_callsign("LT123") == "SNG123"
    for cs in ("KFR812", "YCP812", "LTU812"):
        assert normalize_flight_no(cs) == cs


def test_shared_operator_midnight_and_source_only_changes_survive_replays(tmp_path):
    early = dict(OLD, flight_no="CA1122", callsign="CCD1122", origin="DLC", destination="PEK",
                 registration="B-1111", captured_at=DAY+"T00:05:00+08:00")
    late = dict(early, flight_no="CCD1122", registration="B-2222", captured_at=DAY+"T23:05:00+08:00")
    for previous in (early, dict(early, source="opensky", registration=late["registration"])):
        result, = deduplicate([late, previous])
        assert result["flight_no"] == "CA1122" and result["registration"] == late["registration"]
        assert previous in result["prior_observations"] and late in result["prior_observations"]
        assert deduplicate([result, previous, late]) == [result]
    db = tmp_path/"operators.db"
    init_db(db)
    with get_conn(db) as conn:
        conn.executescript("DROP VIEW flight_observations; CREATE VIEW flight_observations AS SELECT * FROM flight_records;")
        for row in [early, late, dict(early, flight_no="CA1010", callsign="CCD1010", source="opensky"),
                    dict(early, flight_no="CCD1010", callsign="CCD1010")]:
            note = "GitHub 云端 24h 抓拍 ("+row["captured_at"]+")"
            conn.execute("""INSERT INTO flight_records(flight_no,callsign,flight_date,origin,destination,
                actual_aircraft,registration,source,created_at,updated_at,notes)
                VALUES(?, ?, ?, 'DLC','PEK','E190',?,?,'0','0',?)""",
                         (row["flight_no"], row["callsign"], DAY, row["registration"], row["source"], note))
    flights = tmp_path/"cloud"
    flights.mkdir()
    (flights/(DAY+".json")).write_text(json.dumps([late, early, dict(early, flight_no="CCD1010",
                                                                    callsign="CCD1010")]), encoding="utf8")
    for _ in range(2):
        init_db(db)
        assert _sync_snapshots(db, flights, automatic=True)["inserted"] == 0
        with get_conn(db) as conn:
            assert [r[0] for r in conn.execute("SELECT id FROM flight_records ORDER BY id")] == [1, 2, 3, 4]
            assert [tuple(r) for r in conn.execute("SELECT id,registration,source FROM flight_observations ORDER BY id")] == [
                (1, "B-2222", "adsb_lol"), (3, "B-1111", "adsb_lol")]
            history = {i: json.loads(v) for i, v in conn.execute("SELECT record_id,prior_json FROM flight_record_history")}
            assert history[1]["registration"] == "B-1111" and history[3]["source"] == "opensky"
        assert _export_local_real_flights_to_cloud_files(0, db, flights, automatic=True) == (0, [])


def test_reassigned_registration_requires_date_hex_and_reported_type():
    row = dict(OLD, flight_no="AC439", callsign="ACA439", flight_date="2026-12-25", registration="C-FHPE",
               actual_aircraft="DH3T", icao_hex="C01407", capture_method="archive_regional")
    corrected, = deduplicate([row])
    assert corrected["actual_aircraft"] == "BCS3" and corrected["capture_method"] == "archive_global"
    assert corrected["prior_observations"] == [row] and corrected["model_source"] == "airframe_reference"
    for change in [dict(flight_date="2015-10-26"), dict(flight_date=None), dict(actual_aircraft="DHC6"),
                   dict(icao_hex="C01408"), dict(registration="C-FHPD"), dict(source="manual_import")]:
        unproven = dict(row, **change)
        assert deduplicate([unproven]) == [unproven]


def test_operator_metadata_correction_is_specific_and_reversible():
    for old, cs, name in (
        (dict(OLD, source="airport_syx", flight_no="LT1307", callsign="LTU1307",
              airline_name="Air Lituanica"), "SNG1307", "龙江航空"),
        (dict(OLD, flight_no="IT3062", callsign="TTW3062",
              airline_name="Kingfisher Airlines"), "TTW3062", "台湾虎航"),
    ):
        fixed, = deduplicate([old])
        assert fixed["callsign"] == cs and fixed["airline_name"] == name
        assert fixed["prior_observations"] == [old]
        manual = dict(old, source="manual_import")
        assert deduplicate([manual]) == [manual]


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


def test_new_operators_need_unambiguous_labels_and_keep_real_flight_numbers():
    for cs, fn in (("AKJ122", "QP122"), ("LLR100", "9I100"), ("GOA123", "IC123"),
                   ("SDG123", "S5123"), ("IOA101", "I7101"), ("KME987", "KR987"),
                   ("UBG012", "BS012"), ("APZ111", "YP111"), ("ITY876", "AZ876"),
                   ("OCN21", "4Y21"), ("PTA810", "WE810")):
        assert normalize_flight_no(cs) == fn
        assert flight_no_to_callsign(fn) == cs and g.operator(cs) == fn[:2]
    for code in ("STA", "XUM", "AHX"):
        assert g.operator(code+"12") == code and normalize_flight_no(code+"12") == code+"12"
    assert normalize_flight_no("BJN102") == "CA102" and is_china_related("BJN102", "")
    assert normalize_flight_no("TCF401") == "TCF401"
    assert not legacy_radar_number("CD401", "CDR401", "adsb_lol")
    assert not g.freighter("CCA994", "B748") and not g.freighter("UAE12", "B77L")
    assert g.operator("HGB333") == "HB" and not g.operator("CSG333")


def test_direct_operator_names_do_not_license_an_ambiguous_or_cargo_number():
    for cs, fn in (("HND486", "OI486"), ("ORC62", "OC62"), ("WIA839", "WM839"),
                   ("SWU1943", "BQ1943"), ("JMA8662", "JM8662"), ("HFA701", "E2701"),
                   ("DQA2431", "Q22431"), ("WUK848", "W9848"), ("LHX2507", "VL2507"),
                   ("VXP318", "XP318"), ("LWA800", "YL800"), ("LLM77", "YC77"),
                   ("AEZ212A", "XZ212A"), ("JTD517", "JP517"), ("FAD120", "F3120"),
                   ("EVE815", "E9815"), ("SHU345", "HZ345"), ("IRB9735", "B99735"),
                   ("AUR301J", "GR301J"), ("BRG663", "8E663"), ("AVA850", "AV850")):
        assert normalize_flight_no(cs) == fn
        assert flight_no_to_callsign(fn) == cs and g.operator(cs) == fn[:2]
    for cs in ("JES3844", "EFW29CF", "STT206", "SUT530", "SKP12", "PAG08", "WMA1533", "VFC18"):
        assert g.operator(cs) == cs[:3] and normalize_flight_no(cs) == cs
    for old in ("XPT", "JAB", "VIM", "AJM", "BQB", "FSW", "YCC", "ADR"):
        assert normalize_flight_no(old+"318") == old+"318"
        assert g.operator(old+"318") is None
    assert g.operator("FDX123") is None and not g.operator("FTU5083")
    assert normalize_flight_no("LAL1843") != "WJ1843"
    assert normalize_flight_no("EFW29CF") == "EFW29CF"


def test_reused_code_requires_original_callsign_and_preserves_database_ids(tmp_path):
    db = tmp_path / "operators.db"
    init_db(db)
    cases = [("OI62", "ORC62", "adsb_fi", "OC62"), ("OI486", "HND486", "adsb_fi", "OI486"),
             ("YL21", "LLM21", "adsb_lol", "YC21"), ("YL21", "LWA21", "adsb_lol", "YL21"),
             ("OI63", "ORC62", "opensky", "OI63"), ("OI55", "ORC55", "manual_import", "OI55"),
             ("DQA2431", "DQA2431", "adsb_fi", "Q22431")]
    with get_conn(db) as conn:
        conn.execute("DELETE FROM migration_history WHERE name='operators_20261231a'")
        for i, (fn, cs, source, target) in enumerate(cases):
            origin = "CCC" if i == 3 else "AAA"
            conn.execute("""INSERT INTO flight_records(flight_no,callsign,flight_date,origin,destination,
                actual_aircraft,registration,source,created_at,updated_at)
                VALUES(?,?,?,?, 'BBB','DH8D','JA20RC',?,'0','0')""", (fn, cs, DAY, origin, source))
            row = dict(OLD, flight_no=fn, callsign=cs, source=source, origin=origin)
            result, = deduplicate([row], DAY)
            assert result["flight_no"] == target
            if fn != target:
                assert row in result["prior_observations"]
    for _ in range(2):
        init_db(db)
        with get_conn(db) as conn:
            actual = conn.execute("SELECT id,flight_no,callsign FROM flight_records ORDER BY id").fetchall()
            assert [tuple(row) for row in actual] == [
                (i, target, cs) for i, (_, cs, _, target) in enumerate(cases, 1)]
            for idx in (1, 3, 7):
                item = conn.execute("SELECT prior_json FROM flight_record_history WHERE record_id=?", (idx,)).fetchone()
                assert json.loads(item[0])["flight_no"] == cases[idx-1][0]


def test_regional_operator_lookups_keep_callsigns_and_reassigned_codes_separate():
    for cs, fn in (("BNE5005", "MY5005"), ("AKT245", "5T245"), ("VTE3020", "LF3020"),
                   ("CVA179", "3C179"), ("WMT6416", "W46416"), ("LNK492G", "4Z492G"),
                   ("SFR871", "FA871"), ("NSZ5036", "D85036"), ("NOZ329", "DY329"),
                   ("RYL609", "RW609"), ("RPA609", "YX609"), ("BOV777", "OB777"),
                   ("PAS102", "IP102"), ("APG095", "Z2095"), ("EJU6007", "EC6007")):
        assert normalize_flight_no(cs) == fn and flight_no_to_callsign(fn) == cs
        assert g.operator(cs) == fn[:2]
    for cs in ("JTE792", "NAY92V", "HOP52HM", "SHT8A", "VOS4323"):
        assert g.operator(cs) == cs[:3] and normalize_flight_no(cs) == cs
    assert normalize_flight_no("EJU42RB") == "EJU42RB"
    for old in ("WER", "DJB", "ISK", "CEA", "TWN", "MWA"):
        assert normalize_flight_no(old+"123") == old+"123" and not g.operator(old+"123")


def test_legacy_secondary_codes_require_exact_callsign_and_preserve_observations(tmp_path):
    db = tmp_path / "previous.db"
    init_db(db)
    with get_conn(db) as conn:
        conn.execute("DELETE FROM migration_history WHERE name='operators_20261230c'")
        conn.execute("INSERT INTO migration_history VALUES ('operators_20261230b', '0')")
        for fn, cs, source in (("6D307", "PAS307", "adsb_fi"), ("PAS307", "PAS307", "adsb_lol"),
                               ("3D95", "APG095", "adsb_lol"), ("V5609", "RYL609", "opensky"),
                               ("3D96", "APG095", "adsb_lol"), ("6D301", "PAS301", "manual_import"),
                               ("6D302", "SHT302", "adsb_lol"), ("V5608", "RYL608A", "opensky")):
            conn.execute("""INSERT INTO flight_records(flight_no,callsign,flight_date,origin,destination,
                actual_aircraft,registration,source,created_at,updated_at)
                VALUES(?, ?, ?, 'AAA','BBB','A320','PK-PWG',?,'0','0')""", (fn, cs, DAY, source))
    for _ in range(2):
        init_db(db)
        with get_conn(db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM flight_records").fetchone()[0] == 8
            assert sorted(r[0] for r in conn.execute("SELECT flight_no FROM flight_observations")) == [
                "3D96", "6D301", "6D302", "IP307", "RW609", "V5608", "Z295"]
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    first = dict(OLD, flight_no="PAS307", callsign="PAS307")
    alias = dict(first, flight_no="6D307")
    one, = deduplicate([first, alias])
    assert one["flight_no"] == "IP307" and first in one["prior_observations"] and alias in one["prior_observations"]
    assert deduplicate([one, first, alias]) == [one]


def test_existing_operator_db_applies_new_aliases_once_and_retains_ids(tmp_path):
    db = tmp_path / "v6.db"
    init_db(db)
    with get_conn(db) as conn:
        conn.execute("DELETE FROM migration_history")
        for fn, cs, source in (("CD401", "LLR401", "adsb_fi"), ("CD501", "LLR501", "manual_import"),
                               ("CA201", "BJN201", "adsb_lol"), ("BJN201", "BJN201", "adsb_lol")):
            conn.execute("""INSERT INTO flight_records(flight_no,callsign,flight_date,origin,destination,
                actual_aircraft,registration,source,created_at,updated_at)
                VALUES(?, ?, ?, 'AAA','BBB','E190','VT-AAA',?,'0','0')""", (fn, cs, DAY, source))
    for _ in range(2):
        init_db(db)
        with get_conn(db) as conn:
            assert [tuple(r) for r in conn.execute("SELECT id,flight_no FROM flight_records ORDER BY id")] == [
                (1, "9I401"), (2, "CD501"), (3, "CA201"), (4, "BJN201")]
            assert [r[0] for r in conn.execute("SELECT id FROM flight_observations ORDER BY id")] == [1, 2, 3]
            prior, = conn.execute("SELECT prior_json FROM flight_record_history WHERE record_id=1")
            assert json.loads(prior[0])["flight_no"] == "CD401"
            assert conn.execute("SELECT COUNT(*) FROM migration_history "
                                "WHERE name='operators_20261230c'").fetchone()[0] == 1


def test_previous_airline_codes_require_positive_operator_evidence():
    for old, cs, new in (("9S8712", "CQH8712", "9C8712"), ("HR2325", "CUA2325", "KN2325"),
                         ("UQ8989", "CBG8989", "GX8989"), ("2Z8386", "CGN8386", "9H8386"),
                         ("8Y9027", "CYZ9027", "CF9027"), ("ED871D", "ABQ871D", "PA871D")):
        row = dict(OLD, flight_no=old, callsign=cs, registration="AP-EDH" if old.startswith("ED") else "B-1234")
        fixed, = deduplicate([row])
        assert fixed["flight_no"] == new and fixed["prior_observations"] == [row]
        assert leg_key(row) == leg_key(fixed)
        manual = dict(row, source="manual_import")
        assert deduplicate([manual]) == [manual]
    for raw, cs, reg in (("ED2280L", "ABQ2280L", "HS-ABQ"), ("ED200", "ABQ200", ""),
                         ("UQ8989", "CUH8989", "B-1234"), ("9S8712", "CQH8711", "B-1234")):
        assert not legacy_radar_number(raw, cs, "adsb_fi", reg)


def test_unassigned_alias_cannot_reappear_as_second_flight(tmp_path):
    from backend.flight_legs import visible_rows
    from backend.services.cloud_git import save_rows
    db = tmp_path / "alias.db"
    init_db(db)
    blank = dict(OLD, flight_no="SKY022", callsign="SKY022", origin="", destination="",
                 registration="JA73NJ", actual_aircraft="B738", status="active")
    pending = dict(blank, flight_no="BC022", status="route_pending")
    leg = dict(blank, flight_no="BC22", origin="FUK", destination="HND", status="observed", source="adsb_trace")
    onward = dict(leg, origin="HND", destination="KOJ")
    assert list(visible_rows([pending, blank], DAY)) == [blank]
    assert list(visible_rows([blank, pending, leg, onward], DAY)) == [leg, onward]
    for change in (dict(callsign="SKY023"), dict(registration="JA73NJX"), dict(actual_aircraft="B737"),
                   dict(flight_date="2026-01-01"), dict(registration=""), dict(source="manual_import")):
        assert len(list(visible_rows([dict(blank, **change), leg], DAY))) == 2
    saved = tmp_path / "flights" / (DAY + ".json")
    save_rows(saved, [pending, leg, onward])
    raw = saved.read_bytes()
    with get_conn(db) as conn:
        conn.execute("""INSERT INTO flight_records(flight_date,flight_no,origin,destination,registration,
            callsign,actual_aircraft,status,source,created_at,updated_at)
            VALUES(?, 'SKY022','','','JA73NJ','SKY022','B738','active','adsb_lol','0','0')""", (DAY,))
    for _ in range(2):
        assert _sync_snapshots(db, saved.parent, automatic=True)["ok"]
        assert _export_local_real_flights_to_cloud_files(30, db, saved.parent, automatic=True) == (0, [])
        assert saved.read_bytes() == raw
        with get_conn(db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM flight_records").fetchone()[0] == 4
            assert {r[0] for r in conn.execute("SELECT origin FROM flight_observations")} == {"FUK", "HND"}


def test_pending_desktop_fixes_export_once_without_claiming_a_route(tmp_path):
    from backend.flight_legs import PENDING, visible_rows
    from backend.services.cloud_git import save_rows
    db = tmp_path / "pending.db"
    init_db(db)
    blank = dict(OLD, flight_no="MU2152", callsign="CES2152", origin="", destination="",
                 actual_aircraft="C919", registration="B-657T", status=PENDING,
                 notes="四源雷达捕获[adsb_lol] (高度 30100 ft)")
    outer = dict(OLD, flight_no="MU2152", callsign="CES2152", origin="SHA", destination="JIC",
                 registration="B-6466", status=PENDING)
    weak = dict(OLD, flight_no="MU2154", callsign="CES2154", origin="", destination="",
                source="opensky", registration="B-1234", actual_aircraft="A319")
    path = tmp_path / "flights" / f"{DAY}.json"
    save_rows(path, [outer, weak])
    with get_conn(db) as conn:
        upsert_flight_record(conn, blank)
        upsert_flight_record(conn, dict(blank, flight_no="MU2154", callsign="CES2154"))
        upsert_flight_record(conn, dict(blank, flight_no="MU2156", callsign="CES2156",
                                        notes="GitHub 云端 24h 抓拍 (test)"))
    assert _export_local_real_flights_to_cloud_files(0, db, path.parent, automatic=True)[0] == 1
    rows = json.loads(path.read_bytes())
    assert outer in rows and len(rows) == 3
    shown = list(visible_rows(rows, DAY))
    assert shown == list(visible_rows(list(reversed(rows)), DAY))[::-1]
    assert all(r["registration"] == "B-657T" and r["status"] == PENDING
               and not r["origin"] and not r["destination"] for r in shown)
    assert "notes" not in shown[0] and shown[-1]["prior_observations"] == [weak]
    assert _export_local_real_flights_to_cloud_files(0, db, path.parent, automatic=True) == (0, [])


def test_cache_only_route_is_held_without_losing_aircraft_or_verified_entries(tmp_path):
    db = tmp_path / "legacy.db"
    init_db(db)
    with get_conn(db) as conn:
        conn.execute("DELETE FROM migration_history")
        for n in range(1, 5):
            fn, cs = f"BC{n}", f"SKY{n}"
            row = dict(OLD, flight_no=fn, callsign=cs, status="active",
                       notes="四源雷达捕获[adsb_lol] (高度 31000 ft)", registration=f"JA73{n}J")
            if n == 2:
                row["dep_time_actual"] = DAY + "T08:01:00+08:00"
            if n == 3:
                row["notes"] = "经机场核对"
            upsert_flight_record(conn, row)
            upsert_flight_record(conn, dict(row, origin="", destination="", status="landed",
                                 registration="JA731X" if n == 4 else row["registration"],
                                 notes="GitHub 云端 24h 抓拍 (test)"))
            conn.execute("""INSERT INTO callsign_route_cache(callsign,flight_no,origin,destination,found,updated_at)
                SELECT callsign,flight_no,origin,destination,1,created_at FROM flight_records
                WHERE flight_no=? AND origin='MPM'""", (fn,))
    for _ in range(2):
        init_db(db)
        with get_conn(db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM flight_records").fetchone()[0] == 8
            assert [tuple(r) for r in conn.execute("SELECT flight_no,origin FROM flight_records "
                                                    "WHERE status='route_pending'")] == [("BC1", "MPM")]
            assert [tuple(r) for r in conn.execute("SELECT registration, origin FROM flight_observations "
                                                    "WHERE flight_no='BC1'")] == [("JA731J", "")]
            prior, = conn.execute("SELECT prior_json FROM flight_record_history")
            assert json.loads(prior[0])["status"] == "active"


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
