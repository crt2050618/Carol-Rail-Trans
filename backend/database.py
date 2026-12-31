"""SQLite database initialization and CRUD helpers."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.aviation_ref import (
    airframe_correction,
    dated_airframe,
    extract_airline_iata,
    flight_identity,
    flight_no_to_callsign,
    get_aircraft_info,
    get_airline_info,
    LEGACY_ALIASES,
    LEGACY_NUMBERS,
    legacy_radar_number,
    legacy_operator_label,
    REASSIGNED_IATA,
    normalize_aircraft_code,
    normalize_flight_no,
    normalize_registration,
    verified_airframe_variants,
)
from backend.config import DB_PATH

# Higher number wins when upserting the same (flight_no, flight_date, origin)
SOURCE_PRIORITY: dict[str, float] = {
    "demo": 1,
    "trip_history": 1.9,  # completed leg, type only, no tail or Mode S address
    "opensky": 2,
    "airport_tpe": 2,
    "adsb_lol": 3,
    "adsb_fi": 3,
    "airplanes_live": 3,
    "radar_segment": 3.05,
    "airport_hyn": 3.1,
    "airport_ctu": 3.2,
    "airport_hak": 3.2,
    "airport_xmn": 3.2,
    "airport_hgh": 3.2,
    "verified_history": 3.25,
    "adsb_trace": 3.3,
    "airport_syx": 3.35,
    "airline_tv": 3.4,
    "airline_cz": 3.4,
    "airline_3u": 3.5,
    "airline_hna": 3.5,
    "manual_import": 4,
    "ai_vision_import": 4,
    "aerodatabox": 5,
    "fr24": 5,
    "variflight": 6,
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@contextmanager
def get_conn(db_path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        view = conn.execute("SELECT sql FROM sqlite_master WHERE type='view' AND name='flight_observations'").fetchone()
        # Replace the previous view atomically. Keep both raw IDs where an
        # old CGZ callsign and its public GY number describe the same leg.
        migrate = view and "flight_alias_duplicates" not in view[0]
        refresh = view and (migrate or "g.registration=f.registration" not in view[0])
        conn.executescript(
            ("BEGIN; DROP VIEW flight_observations;" if refresh else "") +
            """
            CREATE TABLE IF NOT EXISTS flight_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                flight_no TEXT NOT NULL,
                callsign TEXT DEFAULT '',
                airline_iata TEXT DEFAULT '',
                airline_name TEXT DEFAULT '',
                flight_date TEXT NOT NULL,
                origin TEXT DEFAULT '',
                destination TEXT DEFAULT '',
                scheduled_aircraft TEXT DEFAULT '',
                actual_aircraft TEXT NOT NULL,
                aircraft_subtype TEXT DEFAULT '',
                is_widebody INTEGER DEFAULT 0,
                registration TEXT DEFAULT '',
                status TEXT DEFAULT 'landed',
                dep_time_sched TEXT DEFAULT '',
                dep_time_actual TEXT DEFAULT '',
                arr_time_sched TEXT DEFAULT '',
                arr_time_actual TEXT DEFAULT '',
                source TEXT NOT NULL DEFAULT 'manual_import',
                confidence REAL DEFAULT 1.0,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(flight_no, flight_date, origin)
            );

            CREATE INDEX IF NOT EXISTS idx_fr_flight_date
                ON flight_records(flight_no, flight_date DESC);
            CREATE INDEX IF NOT EXISTS idx_fr_date ON flight_records(flight_date);
            CREATE INDEX IF NOT EXISTS idx_fr_route_date
                ON flight_records(origin, destination, flight_date DESC);
            CREATE INDEX IF NOT EXISTS idx_fr_reg_date
                ON flight_records(registration, flight_date DESC);
            CREATE INDEX IF NOT EXISTS idx_fr_source
                ON flight_records(source);

            -- Keep original radar observations accessible in flight_records.
            -- A pending sighting contributes no invented route or extra count.
            CREATE INDEX IF NOT EXISTS idx_fr_pending ON flight_records(flight_no, flight_date)
                WHERE status='route_pending';
            CREATE TABLE IF NOT EXISTS flight_alias_duplicates (
                record_id INTEGER PRIMARY KEY REFERENCES flight_records(id) ON DELETE CASCADE,
                canonical_id INTEGER NOT NULL REFERENCES flight_records(id) ON DELETE CASCADE,
                CHECK(record_id != canonical_id)
            );
            CREATE INDEX IF NOT EXISTS idx_alias_canonical ON flight_alias_duplicates(canonical_id);
            -- The same aircraft can reappear under a former flight number.
            -- Only hide a radar sighting with no proven sector. A second
            -- complete leg, a different tail or a manual record always survives.
            CREATE VIEW IF NOT EXISTS flight_observations AS
                SELECT * FROM flight_records f WHERE COALESCE(status, '') != 'route_pending'
                AND f.id NOT IN (SELECT record_id FROM flight_alias_duplicates)
                AND NOT (f.origin='' AND f.destination='' AND f.callsign!='' AND f.registration!=''
                    AND f.actual_aircraft NOT IN ('','UNKNOWN')
                    AND f.source IN ('adsb_fi','adsb_lol','opensky','airplanes_live')
                    AND EXISTS (SELECT 1 FROM flight_records g
                                WHERE g.registration=f.registration AND g.flight_date=f.flight_date
                                AND g.callsign=f.callsign AND g.actual_aircraft=f.actual_aircraft
                                AND g.status!='route_pending' AND g.source!='demo'
                                AND g.id NOT IN (SELECT record_id FROM flight_alias_duplicates)
                                AND ((g.origin!='' AND g.destination!='') OR
                                     (g.origin='' AND g.destination='' AND g.id>f.id
                                      AND g.source IN ('adsb_fi','adsb_lol','opensky','airplanes_live')))))
                AND NOT (f.flight_no GLOB 'CGZ[0-9]*' AND f.source IN ('adsb_fi','adsb_lol','opensky','airplanes_live')
                    AND EXISTS (SELECT 1 FROM flight_records g
                                WHERE g.flight_no='GY'||substr(f.flight_no,4) AND g.flight_date=f.flight_date
                                AND g.origin=f.origin AND g.destination=f.destination
                                AND g.status!='route_pending' AND g.source!='demo'))
                UNION ALL
                SELECT p.id,p.flight_no,p.callsign,p.airline_iata,p.airline_name,p.flight_date,
                       '', '',p.scheduled_aircraft,p.actual_aircraft,p.aircraft_subtype,
                       p.is_widebody,p.registration,p.status,p.dep_time_sched,p.dep_time_actual,
                       p.arr_time_sched,p.arr_time_actual,p.source,p.confidence,p.notes,p.created_at,p.updated_at
                FROM flight_records p WHERE p.status='route_pending'
                AND p.id NOT IN (SELECT record_id FROM flight_alias_duplicates)
                AND NOT (p.callsign!='' AND p.registration!='' AND p.actual_aircraft NOT IN ('','UNKNOWN')
                    AND p.source IN ('adsb_fi','adsb_lol','opensky','airplanes_live')
                    AND EXISTS (SELECT 1 FROM flight_records g
                                WHERE g.registration=p.registration AND g.flight_date=p.flight_date
                                AND g.callsign=p.callsign AND g.actual_aircraft=p.actual_aircraft
                                AND g.source!='demo' AND g.id NOT IN (SELECT record_id FROM flight_alias_duplicates)
                                AND ((g.status!='route_pending' AND g.origin!='' AND g.destination!='') OR
                                     (g.source IN ('adsb_fi','adsb_lol','opensky','airplanes_live') AND
                                      ((g.status!='route_pending' AND g.origin='' AND g.destination='')
                                       OR (g.status='route_pending' AND
                                           ((g.origin='' AND p.origin!='') OR
                                            ((g.origin='')=(p.origin='') AND g.id>p.id))))))))
                AND NOT EXISTS (SELECT 1 FROM flight_records x WHERE x.flight_no=p.flight_no
                    AND x.flight_date=p.flight_date AND x.source!='demo' AND
                    ((x.status!='route_pending' AND x.origin!='' AND x.destination!='')
                     OR (x.status='route_pending' AND
                         ((x.origin='' AND p.origin!='') OR
                          ((x.origin='')=(p.origin='') AND x.id>p.id)))));
            CREATE TABLE IF NOT EXISTS flight_record_history (
                record_id INTEGER NOT NULL, saved_at TEXT NOT NULL, prior_json TEXT NOT NULL,
                UNIQUE(record_id, prior_json)
            );

            -- A checkpoint only certifies the exact input and the local day
            -- that consumed it. Cover direct SQL, moves and manual imports.
            CREATE TABLE IF NOT EXISTS snapshot_checkpoints (
                flight_date TEXT PRIMARY KEY, digest TEXT NOT NULL,
                row_count INTEGER NOT NULL, exported INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS migration_history (
                name TEXT PRIMARY KEY, applied_at TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS snapshot_new AFTER INSERT ON flight_records
            BEGIN
                DELETE FROM snapshot_checkpoints WHERE flight_date=NEW.flight_date;
            END;
            CREATE TRIGGER IF NOT EXISTS snapshot_change AFTER UPDATE ON flight_records
            BEGIN
                DELETE FROM snapshot_checkpoints WHERE flight_date IN (OLD.flight_date, NEW.flight_date);
            END;
            CREATE TRIGGER IF NOT EXISTS snapshot_remove AFTER DELETE ON flight_records
            BEGIN
                DELETE FROM snapshot_checkpoints WHERE flight_date=OLD.flight_date;
            END;
            CREATE TRIGGER IF NOT EXISTS snapshot_alias_insert AFTER INSERT ON flight_alias_duplicates
            BEGIN
                DELETE FROM snapshot_checkpoints WHERE flight_date=
                    (SELECT flight_date FROM flight_records WHERE id=NEW.record_id);
            END;
            CREATE TRIGGER IF NOT EXISTS snapshot_alias_delete AFTER DELETE ON flight_alias_duplicates
            BEGIN
                DELETE FROM snapshot_checkpoints WHERE flight_date=
                    (SELECT flight_date FROM flight_records WHERE id=OLD.record_id);
            END;

            CREATE TABLE IF NOT EXISTS aircraft_fleet (
                registration TEXT PRIMARY KEY,
                icao_hex TEXT DEFAULT '',
                aircraft_icao TEXT NOT NULL,
                aircraft_name TEXT DEFAULT '',
                is_widebody INTEGER DEFAULT 0,
                airline_iata TEXT DEFAULT '',
                airline_name TEXT DEFAULT '',
                cabin_layout TEXT DEFAULT '',
                has_wifi INTEGER DEFAULT 0,
                age_years REAL,
                livery_name TEXT DEFAULT '',
                is_special_livery INTEGER DEFAULT 0,
                photo_url TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                source TEXT DEFAULT 'reference',
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_fleet_livery
                ON aircraft_fleet(is_special_livery, aircraft_icao);

            CREATE TABLE IF NOT EXISTS watchlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                watch_type TEXT NOT NULL,
                target_value TEXT NOT NULL,
                callsign_override TEXT DEFAULT '',
                label TEXT DEFAULT '',
                enabled INTEGER DEFAULT 1,
                last_checked_at TEXT DEFAULT '',
                last_hit_at TEXT DEFAULT '',
                last_result TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(watch_type, target_value)
            );

            CREATE TABLE IF NOT EXISTS collection_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_at TEXT NOT NULL,
                trigger_type TEXT NOT NULL,
                targets_checked INTEGER DEFAULT 0,
                hits_found INTEGER DEFAULT 0,
                records_saved INTEGER DEFAULT 0,
                summary TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS ai_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_type TEXT NOT NULL,
                target_key TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS callsign_route_cache (
                callsign TEXT PRIMARY KEY,
                flight_no TEXT DEFAULT '',
                airline_iata TEXT DEFAULT '',
                airline_name TEXT DEFAULT '',
                origin TEXT DEFAULT '',
                destination TEXT DEFAULT '',
                found INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS local_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                username_lower TEXT NOT NULL UNIQUE,
                password_salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                vault_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL,
                last_login_at TEXT NOT NULL
            );
            """
        )
        if migrate:
            _normalize_cgz(conn)
        if migrate or conn.execute("SELECT COUNT(*) FROM migration_history WHERE name IN "
                                   "('operators_20261230c','operators_20261231a')").fetchone()[0] < 2:
            _normalize_operators(conn)
            _repair_operator_labels(conn)
            _hold_unverified_cache_routes(conn)
            conn.executemany("INSERT OR IGNORE INTO migration_history VALUES (?,?)",
                             [(name, now_iso()) for name in ("operators_20261230c", "operators_20261231a")])

        fleet_labels = ("fleet_labels_20261230", "fleet_labels_20261231", "fleet_labels_20261231b")
        if conn.execute("SELECT COUNT(*) FROM migration_history WHERE name IN (?,?,?)",
                        fleet_labels).fetchone()[0] < len(fleet_labels):
            # Old automatic updates changed the code but retained a stale generated label.
            # Only repair recognized generated names on independently verified airframes.
            for reg, hx, reported, variant in verified_airframe_variants():
                info = get_aircraft_info(variant)
                old = get_aircraft_info(reported)["name"]
                conn.execute("""
                    UPDATE aircraft_fleet SET aircraft_name=?, aircraft_icao=?, is_widebody=?, updated_at=?
                    WHERE registration=? AND icao_hex=? AND aircraft_icao IN (?,?)
                      AND aircraft_name IN (?,?,?,?) AND source NOT IN ('manual_import','ai_vision_import','demo')
                      AND (aircraft_icao != ? OR aircraft_name != ?)
                """, (info["name"], variant, int(info["is_widebody"]), now_iso(), reg, hx, reported, variant,
                      old, info["name"], "空客 A319" if variant in ("A319", "A19N") else old,
                      reported if reg == "B-228T" else old, variant, info["name"]))
            conn.executemany("INSERT OR IGNORE INTO migration_history VALUES (?,?)",
                             [(name, now_iso()) for name in fleet_labels])


def _hold_unverified_cache_routes(conn):
    """Keep an unverified raw radar fix without counting its stale route."""
    import json
    # Require an exact, route-less cloud sighting plus a same-second cache
    # lookup or an explicit through-flight flag. Keep corrected/user entries
    # and every sector supported by actual movement times.
    rows = conn.execute("""
        SELECT f.* FROM flight_records f
        JOIN flight_records u ON u.flight_date=f.flight_date AND u.flight_no=f.flight_no
            AND u.origin='' AND u.destination='' AND u.callsign=f.callsign
            AND u.registration=f.registration AND u.actual_aircraft=f.actual_aircraft
            AND u.source=f.source AND u.notes LIKE 'GitHub 云端 24h 抓拍 (%'
        WHERE f.status='active' AND f.origin!='' AND f.destination!=''
            AND f.registration!='' AND f.actual_aircraft NOT IN ('','UNKNOWN')
            AND f.updated_at=f.created_at
            AND (u.status='route_pending' OR EXISTS (
                SELECT 1 FROM callsign_route_cache c WHERE c.found=1 AND c.callsign=f.callsign
                AND f.flight_no=c.flight_no AND f.origin=c.origin AND f.destination=c.destination
                AND f.created_at=c.updated_at))
            AND f.dep_time_actual='' AND f.arr_time_actual=''
            AND f.source IN ('adsb_fi','adsb_lol','opensky','airplanes_live')
            AND f.notes LIKE '四源雷达捕获[%'
    """).fetchall()
    for row in rows:
        conn.execute("INSERT OR IGNORE INTO flight_record_history VALUES (?,?,?)",
                     (row["id"], now_iso(), json.dumps(dict(row), ensure_ascii=False)))
        conn.execute("UPDATE flight_records SET status='route_pending' WHERE id=?", (row["id"],))


def _repair_operator_labels(conn):
    import json
    for prefix in sorted(REASSIGNED_IATA):
        rows = conn.execute("SELECT * FROM flight_records WHERE flight_no GLOB ?", (prefix+"[0-9]*",))
        for row in rows.fetchall():
            label = legacy_operator_label(row["flight_no"], row["callsign"], row["source"], row["airline_name"])
            if label:
                conn.execute("INSERT OR IGNORE INTO flight_record_history VALUES (?,?,?)",
                             (row["id"], now_iso(), json.dumps(dict(row), ensure_ascii=False)))
                conn.execute("UPDATE flight_records SET callsign=?,airline_name=? WHERE id=?",
                             (*label, row["id"]))


def _normalize_operators(conn):
    """Atomically re-label known radar aliases, retaining every original database ID."""
    import json
    from backend.flight_legs import PENDING, RADAR

    def backup(row):
        conn.execute("INSERT OR IGNORE INTO flight_record_history VALUES (?,?,?)",
                     (row["id"], now_iso(), json.dumps(dict(row), ensure_ascii=False)))

    def capture(row):
        # Imported observations store the original timestamp in the cloud note.
        # Never mistake a local synchronization timestamp for the flight time.
        note = row["notes"] or ""
        prefix = "GitHub 云端 24h 抓拍 ("
        return note[len(prefix):-1] if note.startswith(prefix) and note.endswith(")") else ""

    for label in (*LEGACY_NUMBERS.values(), *LEGACY_ALIASES.values()):
        aliases = conn.execute("""SELECT * FROM flight_records WHERE flight_no GLOB ?
                AND id NOT IN (SELECT record_id FROM flight_alias_duplicates)""", (label+"[0-9]*",))
        for row in aliases.fetchall():
            fn = legacy_radar_number(row["flight_no"], row["callsign"], row["source"], row["registration"])
            if not fn:
                continue
            target = conn.execute("""SELECT * FROM flight_records WHERE flight_no=?
                    AND flight_date=? AND origin=?""", (fn, row["flight_date"], row["origin"])).fetchone()
            name = get_airline_info(fn[:2])["name_zh"]
            if not target:
                backup(row)
                conn.execute("UPDATE flight_records SET flight_no=?,airline_iata=?,airline_name=? WHERE id=?",
                             (fn, fn[:2], name, row["id"]))
                continue
            if (not row["origin"] or not row["destination"] or target["destination"] != row["destination"]
                    or target["source"] == "demo" or target["status"] == PENDING):
                continue
            # Both IDs survive. Retain the previously displayed observation
            # even if the next import only changes which radar supplied it.
            if any(row[k] != target[k] for k in ("source", "callsign", "actual_aircraft", "registration")):
                backup(target)
            if (target["source"] in RADAR and row["source"] in RADAR and row["status"] != PENDING
                    and row["registration"] and row["registration"] != target["registration"]
                    and capture(row) and capture(target)
                    and (SOURCE_PRIORITY[row["source"]], capture(row))
                    > (SOURCE_PRIORITY[target["source"]], capture(target))):
                conn.execute("""UPDATE flight_records SET callsign=?, airline_iata=?, airline_name=?,
                        actual_aircraft=?, aircraft_subtype=?, is_widebody=?, registration=?,
                        source=?, confidence=?, status=?, notes=?, updated_at=? WHERE id=?""",
                        (row["callsign"], fn[:2], name, row["actual_aircraft"], row["aircraft_subtype"],
                         row["is_widebody"], row["registration"], row["source"], row["confidence"],
                         row["status"], row["notes"], now_iso(), target["id"]))
            conn.execute("INSERT OR IGNORE INTO flight_alias_duplicates VALUES (?,?)", (row["id"], target["id"]))


def _normalize_cgz(conn):
    """Correct existing radar labels in place, retaining the original and its ID."""
    import json
    for row in conn.execute("""SELECT * FROM flight_records f WHERE f.flight_no GLOB 'CGZ[0-9]*'
            AND f.source IN ('adsb_fi','adsb_lol','opensky','airplanes_live')
            AND NOT EXISTS (SELECT 1 FROM flight_records g WHERE g.flight_no='GY'||substr(f.flight_no,4)
                AND g.flight_date=f.flight_date AND g.origin=f.origin)""").fetchall():
        fn = normalize_flight_no(row["flight_no"])
        if not fn.startswith("GY"):
            continue
        conn.execute("INSERT OR IGNORE INTO flight_record_history VALUES (?,?,?)",
                     (row["id"], now_iso(), json.dumps(dict(row), ensure_ascii=False)))
        conn.execute("UPDATE flight_records SET flight_no=?,airline_iata='GY',airline_name=? WHERE id=?",
                     (fn, get_airline_info("GY")["name_zh"], row["id"]))


def upsert_flight_record(conn: sqlite3.Connection, rec: dict[str, Any]) -> str:
    """Insert or smartly upgrade a flight record. Returns 'inserted', 'updated', or 'skipped'."""
    rec = dated_airframe(rec)
    flight_no = normalize_flight_no(rec.get("flight_no", ""))
    flight_date = (rec.get("flight_date") or "").strip()[:10]
    if not flight_no or not flight_date:
        return "skipped"

    origin = (rec.get("origin") or "").strip().upper()
    destination = (rec.get("destination") or "").strip().upper()
    actual_aircraft = normalize_aircraft_code(rec.get("actual_aircraft") or rec.get("scheduled_aircraft"))
    if not actual_aircraft:
        actual_aircraft = "UNKNOWN"
    scheduled_aircraft = normalize_aircraft_code(rec.get("scheduled_aircraft"))
    ac_info = get_aircraft_info(actual_aircraft)
    airline_iata = (rec.get("airline_iata") or extract_airline_iata(flight_no)).upper()
    airline_info = get_airline_info(airline_iata)
    airline_name = rec.get("airline_name") or airline_info["name_zh"]
    callsign = (rec.get("callsign") or flight_no_to_callsign(flight_no)).upper()
    corrected = legacy_radar_number(rec.get("flight_no"), callsign, rec.get("source"), rec.get("registration"))
    if corrected:
        flight_no, airline_iata = corrected, corrected[:2]
        airline_name = get_airline_info(airline_iata)["name_zh"]
    if flight_no.startswith("GY") and callsign.startswith("CGZ"):
        airline_iata, airline_name = "GY", get_airline_info("GY")["name_zh"]
    registration = normalize_registration(rec.get("registration"))
    source = (rec.get("source") or "manual_import").strip()
    is_widebody = int(rec.get("is_widebody")) if rec.get("is_widebody") is not None else int(ac_info["is_widebody"])
    subtype = rec.get("aircraft_subtype") or ac_info["name"]
    status = rec.get("status") or "landed"
    confidence = float(rec.get("confidence", 1.0))
    now = now_iso()

    # Use the route/date index. Never infer aliases from an incomplete leg.
    if origin and destination:
        identity = flight_identity(flight_no)
        for (candidate,) in conn.execute(
            "SELECT flight_no FROM flight_records WHERE origin=? AND destination=? AND flight_date=? "
            "ORDER BY flight_no=? DESC",
            (origin, destination, flight_date, flight_no),
        ):
            if flight_identity(candidate) == identity:
                flight_no = candidate
                break

    existing = conn.execute(
        """
        SELECT * FROM flight_records
        WHERE flight_no = ? AND flight_date = ? AND origin = ?
        """,
        (flight_no, flight_date, origin),
    ).fetchone()

    if existing:
        old_prio = SOURCE_PRIORITY.get(existing["source"], 1)
        new_prio = SOURCE_PRIORITY.get(source, 2)
        from backend.flight_legs import EVIDENCE, PENDING, RADAR, WESTERN_AIRLINES, conflicts
        split = (source in WESTERN_AIRLINES and existing["status"] == PENDING and
                 rec.get("split_registration") == existing["registration"])
        if (source in EVIDENCE and not registration and existing["registration"]
                and existing["source"] != "demo" and not split):
            return "skipped"
        flag_only = (status == PENDING and source in RADAR and existing["source"] in RADAR
                     and destination == existing["destination"] and origin)
        correction = airframe_correction(registration, rec.get("icao_hex"), existing["actual_aircraft"], flight_date)
        # An independent type correction can coexist with a higher-priority
        # local radar source. Require the same aircraft, call and directed leg.
        same_observation = (source == existing["source"] and status == existing["status"]
                            and source in RADAR | {"airport_ctu", "airport_hak", "airport_xmn", "airport_hgh", "adsb_trace", "radar_segment"})
        radar_pair = (source in RADAR and existing["source"] in RADAR and origin and destination
                      and existing["callsign"] and existing["callsign"] == rec.get("callsign")
                      and (status == PENDING) == (existing["status"] == PENDING))
        # Pending means the route is uncertain. The same radio, operator
        # and registration can still establish the aircraft independently.
        if (not correction and radar_pair and status == PENDING
                and origin == existing["origin"] and destination == existing["destination"]
                and registration == existing["registration"] and actual_aircraft != existing["actual_aircraft"]):
            previous = dict(existing, icao_hex=rec.get("icao_hex"))
            verified = dated_airframe(previous, flight_date)
            if verified is not previous and verified["registration"] == registration:
                correction = verified["actual_aircraft"], verified["model_url"]
        if (correction and correction[0] == actual_aircraft and registration == existing["registration"]
                and destination == existing["destination"] and (same_observation or radar_pair)):
            # A corrected airframe does not change or resolve a pending route.
            import json
            conn.execute("INSERT OR IGNORE INTO flight_record_history VALUES (?,?,?)",
                         (existing["id"], now, json.dumps(dict(existing), ensure_ascii=False)))
            conn.execute("UPDATE flight_records SET actual_aircraft=?,aircraft_subtype=?,"
                         "is_widebody=?,updated_at=? WHERE id=?",
                         (actual_aircraft, ac_info["name"], int(ac_info["is_widebody"]), now, existing["id"]))
            return "updated"
        if new_prio < old_prio and not flag_only:
            return "skipped"
        if flag_only and existing["status"] == PENDING:
            return "skipped"
        if existing["status"] == PENDING and source in RADAR and status != PENDING:
            return "skipped"
        changed_identity = conflicts(dict(existing), dict(rec, actual_aircraft=actual_aircraft))
        changed_radar = (source in RADAR and existing["source"] in RADAR and
                         (changed_identity or existing["source"] != source or
                          existing["callsign"] and callsign != existing["callsign"]))
        if changed_radar or ((changed_identity or existing["status"] != status) and (
                source in EVIDENCE or PENDING in (status, existing["status"]))):
            import json
            conn.execute("INSERT OR IGNORE INTO flight_record_history VALUES (?,?,?)",
                         (existing["id"], now, json.dumps(dict(existing), ensure_ascii=False)))
        if flag_only:
            # A weaker radar may still flag a bad standing route. Do not replace the aircraft.
            conn.execute("UPDATE flight_records SET status=?,updated_at=? WHERE id=?",
                         (PENDING, now, existing["id"]))
            return "updated"
        # Route and aircraft metadata must belong to the same observation.
        compatible = not changed_identity and existing["status"] != PENDING
        def field(name, value):
            return value or (existing[name] if compatible else "")

        merged_origin = origin or existing["origin"]
        merged_dest = destination or existing["destination"]
        merged_sched = field("scheduled_aircraft", scheduled_aircraft)
        merged_reg = field("registration", registration)
        merged_dep_sched = field("dep_time_sched", rec.get("dep_time_sched"))
        merged_dep_actual = field("dep_time_actual", rec.get("dep_time_actual"))
        merged_notes = rec.get("notes") or existing["notes"]

        conn.execute(
            """
            UPDATE flight_records
            SET callsign=?, airline_iata=?, airline_name=?, origin=?, destination=?,
                scheduled_aircraft=?, actual_aircraft=?, aircraft_subtype=?, is_widebody=?,
                registration=?, status=?, dep_time_sched=?, dep_time_actual=?,
                arr_time_sched=?, arr_time_actual=?, source=?, confidence=?, notes=?, updated_at=?
            WHERE id=?
            """,
            (
                callsign,
                airline_iata,
                airline_name,
                merged_origin,
                merged_dest,
                merged_sched,
                actual_aircraft,
                subtype,
                is_widebody,
                merged_reg,
                status,
                merged_dep_sched,
                merged_dep_actual,
                field("arr_time_sched", rec.get("arr_time_sched")),
                field("arr_time_actual", rec.get("arr_time_actual")),
                source,
                confidence,
                merged_notes,
                now,
                existing["id"],
            ),
        )
        return "updated"

    conn.execute(
        """
        INSERT INTO flight_records (
            flight_no, callsign, airline_iata, airline_name, flight_date,
            origin, destination, scheduled_aircraft, actual_aircraft, aircraft_subtype,
            is_widebody, registration, status, dep_time_sched, dep_time_actual,
            arr_time_sched, arr_time_actual, source, confidence, notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            flight_no,
            callsign,
            airline_iata,
            airline_name,
            flight_date,
            origin,
            destination,
            scheduled_aircraft,
            actual_aircraft,
            subtype,
            is_widebody,
            registration,
            status,
            rec.get("dep_time_sched", ""),
            rec.get("dep_time_actual", ""),
            rec.get("arr_time_sched", ""),
            rec.get("arr_time_actual", ""),
            source,
            confidence,
            rec.get("notes", ""),
            now,
            now,
        ),
    )
    return "inserted"


def upsert_aircraft_fleet(conn: sqlite3.Connection, item: dict[str, Any]) -> None:
    reg = normalize_registration(item.get("registration"))
    if not reg:
        return
    ac_icao = normalize_aircraft_code(item.get("aircraft_icao")) or "UNKNOWN"
    name = item.get("aircraft_name")
    if 1 < SOURCE_PRIORITY.get(item.get("source"), 0) < SOURCE_PRIORITY["manual_import"]:
        correction = airframe_correction(reg, (item.get("icao_hex") or "").upper(), ac_icao)
        if correction:
            ac_icao, name = correction[0], None
    ac_info = get_aircraft_info(ac_icao)
    airline_iata = (item.get("airline_iata") or "").upper()
    airline_name = item.get("airline_name") or (get_airline_info(airline_iata)["name_zh"] if airline_iata else "")
    now = now_iso()

    existing = conn.execute("SELECT * FROM aircraft_fleet WHERE registration = ?", (reg,)).fetchone()
    if existing:
        if ac_icao == "UNKNOWN":
            ac_info = get_aircraft_info(existing["aircraft_icao"])
        old_name = existing["aircraft_name"]
        if (ac_icao != "UNKNOWN" and ac_icao != existing["aircraft_icao"]
                and old_name == get_aircraft_info(existing["aircraft_icao"])["name"]):
            old_name = ""
        conn.execute(
            """
            UPDATE aircraft_fleet
            SET icao_hex=?, aircraft_icao=?, aircraft_name=?, is_widebody=?,
                airline_iata=?, airline_name=?, cabin_layout=?, has_wifi=?,
                age_years=?, livery_name=?, is_special_livery=?, photo_url=?,
                notes=?, source=?, updated_at=?
            WHERE registration=?
            """,
            (
                item.get("icao_hex") or existing["icao_hex"],
                ac_icao if ac_icao != "UNKNOWN" else existing["aircraft_icao"],
                name or old_name or ac_info["name"],
                int(item["is_widebody"]) if item.get("is_widebody") is not None else int(ac_info["is_widebody"]),
                airline_iata or existing["airline_iata"],
                airline_name or existing["airline_name"],
                item.get("cabin_layout") or existing["cabin_layout"],
                int(item["has_wifi"]) if item.get("has_wifi") is not None else existing["has_wifi"],
                item["age_years"] if item.get("age_years") is not None else existing["age_years"],
                item.get("livery_name") or existing["livery_name"],
                int(item["is_special_livery"]) if item.get("is_special_livery") is not None else existing["is_special_livery"],
                item.get("photo_url") or existing["photo_url"],
                item.get("notes") or existing["notes"],
                item.get("source") or existing["source"],
                now,
                reg,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO aircraft_fleet (
                registration, icao_hex, aircraft_icao, aircraft_name, is_widebody,
                airline_iata, airline_name, cabin_layout, has_wifi, age_years,
                livery_name, is_special_livery, photo_url, notes, source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                reg,
                (item.get("icao_hex") or "").upper(),
                ac_icao,
                name or ac_info["name"],
                int(item["is_widebody"]) if item.get("is_widebody") is not None else int(ac_info["is_widebody"]),
                airline_iata,
                airline_name,
                item.get("cabin_layout", ""),
                int(item.get("has_wifi", 0)),
                item.get("age_years"),
                item.get("livery_name", ""),
                int(item.get("is_special_livery", 0)),
                item.get("photo_url", ""),
                item.get("notes", ""),
                item.get("source", "reference"),
                now,
            ),
        )


def get_db_stats(db_path: Path = DB_PATH) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) FROM flight_records").fetchone()[0]
        demo = conn.execute("SELECT COUNT(*) FROM flight_records WHERE source = 'demo'").fetchone()[0]
        real = total - demo
        flights = conn.execute("SELECT COUNT(DISTINCT flight_no) FROM flight_records").fetchone()[0]
        fleet = conn.execute("SELECT COUNT(*) FROM aircraft_fleet").fetchone()[0]
        liveries = conn.execute(
            "SELECT COUNT(*) FROM aircraft_fleet WHERE is_special_livery = 1"
        ).fetchone()[0]
        watch_count = conn.execute("SELECT COUNT(*) FROM watchlist WHERE enabled = 1").fetchone()[0]
        by_source = {
            row["source"]: row["cnt"]
            for row in conn.execute(
                "SELECT source, COUNT(*) AS cnt FROM flight_records GROUP BY source"
            ).fetchall()
        }
    file_size_kb = round(db_path.stat().st_size / 1024, 1) if db_path.exists() else 0.0
    return {
        "total_records": total,
        "demo_records": demo,
        "real_records": real,
        "unique_flights": flights,
        "fleet_aircraft": fleet,
        "special_liveries": liveries,
        "active_watchlist": watch_count,
        "by_source": by_source,
        "db_size_kb": file_size_kb,
    }


def clear_demo_records(db_path: Path = DB_PATH) -> int:
    with get_conn(db_path) as conn:
        cur = conn.execute("DELETE FROM flight_records WHERE source = 'demo'")
        return cur.rowcount


def prune_old_records(retention_days: int = 30, db_path: Path = DB_PATH) -> dict[str, Any]:
    """Delete flight_records and collection_logs older than retention_days (<=0 disables pruning)."""
    if retention_days <= 0:
        return {"enabled": False, "retention_days": retention_days, "deleted_flights": 0, "deleted_logs": 0, "cutoff_date": ""}

    cutoff_date = (date.today() - timedelta(days=retention_days)).isoformat()
    with get_conn(db_path) as conn:
        cur_f = conn.execute(
            "DELETE FROM flight_records WHERE flight_date < ?",
            (cutoff_date,),
        )
        cur_l = conn.execute(
            "DELETE FROM collection_logs WHERE substr(run_at, 1, 10) < ?",
            (cutoff_date,),
        )
        deleted_flights = cur_f.rowcount
        deleted_logs = cur_l.rowcount

    if deleted_flights > 0 or deleted_logs > 0:
        with get_conn(db_path) as conn:
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    return {
        "enabled": True,
        "retention_days": retention_days,
        "cutoff_date": cutoff_date,
        "deleted_flights": deleted_flights,
        "deleted_logs": deleted_logs,
    }
