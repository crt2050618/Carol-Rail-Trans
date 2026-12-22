"""SQLite database initialization and CRUD helpers."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.aviation_ref import (
    extract_airline_iata,
    flight_identity,
    flight_no_to_callsign,
    get_aircraft_info,
    get_airline_info,
    normalize_aircraft_code,
    normalize_flight_no,
    normalize_registration,
)
from backend.config import DB_PATH

# Higher number wins when upserting the same (flight_no, flight_date, origin)
SOURCE_PRIORITY: dict[str, int] = {
    "demo": 1,
    "opensky": 2,
    "airport_tpe": 2,
    "adsb_lol": 3,
    "adsb_fi": 3,
    "airplanes_live": 3,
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
        conn.executescript(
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
            CREATE INDEX IF NOT EXISTS idx_fr_route_date
                ON flight_records(origin, destination, flight_date DESC);
            CREATE INDEX IF NOT EXISTS idx_fr_reg_date
                ON flight_records(registration, flight_date DESC);
            CREATE INDEX IF NOT EXISTS idx_fr_source
                ON flight_records(source);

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


def upsert_flight_record(conn: sqlite3.Connection, rec: dict[str, Any]) -> str:
    """Insert or smartly upgrade a flight record. Returns 'inserted', 'updated', or 'skipped'."""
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
            "SELECT flight_no FROM flight_records WHERE origin=? AND destination=? AND flight_date=?",
            (origin, destination, flight_date),
        ):
            if flight_identity(candidate) == identity:
                flight_no = candidate
                break

    existing = conn.execute(
        """
        SELECT id, source, origin, destination, scheduled_aircraft, registration, dep_time_sched, dep_time_actual, notes
        FROM flight_records
        WHERE flight_no = ? AND flight_date = ? AND (origin = ? OR origin = '' OR ? = '')
        ORDER BY CASE WHEN origin = ? THEN 0 ELSE 1 END
        LIMIT 1
        """,
        (flight_no, flight_date, origin, origin, origin),
    ).fetchone()

    if existing:
        old_prio = SOURCE_PRIORITY.get(existing["source"], 1)
        new_prio = SOURCE_PRIORITY.get(source, 2)
        if new_prio < old_prio:
            return "skipped"
        # Preserve non-empty metadata when updating
        merged_origin = origin or existing["origin"]
        merged_dest = destination or existing["destination"]
        merged_sched = scheduled_aircraft or existing["scheduled_aircraft"]
        merged_reg = registration or existing["registration"]
        merged_dep_sched = rec.get("dep_time_sched") or existing["dep_time_sched"]
        merged_dep_actual = rec.get("dep_time_actual") or existing["dep_time_actual"]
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
                rec.get("arr_time_sched", ""),
                rec.get("arr_time_actual", ""),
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
    ac_info = get_aircraft_info(ac_icao)
    airline_iata = (item.get("airline_iata") or "").upper()
    airline_name = item.get("airline_name") or (get_airline_info(airline_iata)["name_zh"] if airline_iata else "")
    now = now_iso()

    existing = conn.execute("SELECT * FROM aircraft_fleet WHERE registration = ?", (reg,)).fetchone()
    if existing:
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
                item.get("aircraft_name") or existing["aircraft_name"] or ac_info["name"],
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
                item.get("aircraft_name") or ac_info["name"],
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
