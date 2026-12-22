"""Audit both stores. Use --apply to back up and repair duplicate legs."""
import argparse
import json
import shutil
import sqlite3
from datetime import datetime

from backend.config import BASE_DIR, DB_PATH
from backend.database import get_conn
from backend.flight_dedupe import deduplicate
from backend.services.cloud_git import read_rows, refresh_status, save_rows
from radar_buffer import automatic_counts, mainland_airports


def repair_db(path, backup=None):
    counts = {}
    with get_conn(path) as conn:
        if backup:
            conn.execute("BEGIN IMMEDIATE")
        days = conn.execute("SELECT DISTINCT flight_date FROM flight_records ORDER BY flight_date").fetchall()
        for (day,) in days:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM flight_records WHERE flight_date=?", (day,))]
            kept = deduplicate(rows)
            if len(rows) == len(kept):
                continue
            if backup and not counts:
                backup.mkdir(parents=True, exist_ok=True)
                with sqlite3.connect(path) as src, sqlite3.connect(backup / "before.db") as dst:
                    src.backup(dst)
            counts[day] = len(rows) - len(kept)
            if backup:
                original = {r["id"]: r for r in rows}
                removed = original.keys() - {r["id"] for r in kept}
                conn.executemany("DELETE FROM flight_records WHERE id=?", [(i,) for i in removed])
                for row in kept:
                    if row != original[row["id"]]:
                        conn.execute("""UPDATE flight_records SET flight_no=:flight_no,
                            registration=:registration, scheduled_aircraft=:scheduled_aircraft,
                            dep_time_sched=:dep_time_sched, arr_time_sched=:arr_time_sched,
                            notes=:notes WHERE id=:id""", row)
    return counts


def repair_cloud(directory, backup=None):
    counts = {}
    files = sorted(directory.glob("????-??-??.json"))
    for path in files:
        rows = read_rows(path.read_bytes(), path.stem)
        kept = deduplicate(rows, path.stem)
        if len(kept) == len(rows):
            continue
        counts[path.stem] = len(rows) - len(kept)
        if backup:
            backup.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup / path.name)
            save_rows(path, sorted(kept, key=lambda r: (r["flight_no"], r.get("origin", ""))))
            if path == files[-1]:
                status = directory.parent / "latest_status.json"
                if status.exists():
                    shutil.copy2(status, backup / status.name)
                airports = mainland_airports(BASE_DIR / "data/vrs_cache/airports.csv")
                current = json.loads(status.read_bytes()) if status.exists() else {}
                current.update(automatic_counts(kept, airports))
                refresh_status(directory, [current])
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    backup = BASE_DIR / "data/dedupe" / datetime.now().strftime("%Y%m%d-%H%M%S-%f") if args.apply else None
    print("Backup:", backup or "dry run")
    if DB_PATH.exists():
        print("SQLite:", repair_db(DB_PATH, backup))
    print("Snapshots:", repair_cloud(BASE_DIR / "cloud_data/flights", backup))
