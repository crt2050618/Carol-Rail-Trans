"""Sync 24/7 GitHub Actions cloud snapshots (cloud_data/flights/*.json) into local SQLite."""

from __future__ import annotations

import hashlib
import json
from backend.flight_dedupe import client_records, deduplicate, leg_key
import re
import shutil
import subprocess
from datetime import date, timedelta
from itertools import groupby
from pathlib import Path
from typing import Any

from backend.aviation_ref import (
    extract_airline_iata,
    flight_identity,
    get_airline_info,
    normalize_flight_no,
    normalize_registration,
)
from backend.config import BASE_DIR, load_settings
from backend.database import (
    DB_PATH,
    SOURCE_PRIORITY,
    get_conn,
    get_db_stats,
    now_iso,
    prune_old_records,
    upsert_aircraft_fleet,
    upsert_flight_record,
)
from backend.services.cloud_git import (
    STATUS, SnapshotGit, SyncError, merge_rows, read_rows, refresh_status, save_rows,
)
from backend.flight_legs import PENDING, RADAR, aircraft_signal, remember
from backend.services.providers import VrsBulkRouteIndex

CLOUD_DIR = BASE_DIR / "cloud_data"
FLIGHTS_DIR = CLOUD_DIR / "flights"
STATUS_PATH = CLOUD_DIR / "latest_status.json"
WATCHLIST_PATH = CLOUD_DIR / "watchlist.json"


def _find_git_exe() -> str | None:
    found = shutil.which("git")
    if found:
        return found
    for cand in (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files (x86)\Git\cmd\git.exe"):
        if Path(cand).exists():
            return cand
    return None


def _run_git(args: list[str], timeout: int = 25) -> tuple[bool, str]:
    git_exe = _find_git_exe()
    if not git_exe:
        return False, "未找到 Git 可执行文件"
    try:
        proc = subprocess.run(
            [git_exe, *args],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode == 0, out
    except Exception as exc:
        return False, str(exc)


def get_cloud_status() -> dict[str, Any]:
    ok_remote, remote_out = _run_git(["remote", "get-url", "origin"], timeout=5)
    remote_url = remote_out.splitlines()[0].strip() if ok_remote and remote_out else ""
    remote_url = re.sub(r"(://)[^/]+@", r"\1", remote_url).split("?")[0].split("#")[0]

    latest_status: dict[str, Any] = {}
    if STATUS_PATH.exists():
        try:
            latest_status = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        except Exception:
            latest_status = {}

    auto = {}
    try:
        auto = json.loads((BASE_DIR / "data/auto_sync/status.json").read_bytes())
        if auto.get("last_run_bjt", "") > latest_status.get("last_run_bjt", ""):
            latest_status = {**latest_status, "last_run_bjt": auto["last_run_bjt"],
                             "today_total_flights": auto["today_total_flights"],
                             "western_today": auto.get("western_today")}
    except (OSError, ValueError, KeyError):
        pass
    daily_files = sorted(FLIGHTS_DIR.glob("*.json")) if FLIGHTS_DIR.exists() else []
    return {
        "has_git_remote": bool(remote_url),
        "remote_url": remote_url,
        "auto_sync": auto,
        "daily_files_count": auto.get("days_stored", len(daily_files)),
        "date_range": {
            "from": daily_files[0].stem if daily_files else "",
            "to": daily_files[-1].stem if daily_files else "",
        },
        "latest_status": latest_status,
    }


async def backfill_local_routes(db_path: Path = DB_PATH) -> dict[str, int]:
    """Backfill missing origin/destination and normalized flight numbers in local SQLite via 630k VRS routes.csv."""
    vrs = VrsBulkRouteIndex()
    loaded = await vrs.load(max_age_hours=48, timeout=25.0)
    if not loaded:
        return {"loaded": 0, "updated": 0}

    updated = 0
    with get_conn(db_path) as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, flight_no, callsign, flight_date, origin, destination, airline_iata, airline_name FROM flight_records WHERE source != 'demo' AND status != 'route_pending'"
            ).fetchall()
        ]
        for r in rows:
            cs = (r["callsign"] or "").upper()
            new_fn = normalize_flight_no(cs or r["flight_no"])
            ori, dst = r["origin"] or "", r["destination"] or ""
            if (not ori or not dst) and cs:
                hit = vrs.lookup(cs)
                if hit:
                    ori, dst = hit
            aiata = extract_airline_iata(new_fn)
            aname = get_airline_info(aiata)["name_zh"]
            changed = (
                new_fn != r["flight_no"]
                or ori != (r["origin"] or "")
                or dst != (r["destination"] or "")
                or aiata != (r["airline_iata"] or "")
                or aname != (r["airline_name"] or "")
            )
            if not changed:
                continue
            # Avoid UNIQUE(flight_no, flight_date, origin) collision if already exists
            dup = conn.execute(
                "SELECT id FROM flight_records WHERE flight_no=? AND flight_date=? AND origin=? AND id != ?",
                (new_fn, r["flight_date"], ori, r["id"]),
            ).fetchone()
            if dup:
                continue  # A route guess must not discard a second observation.
            else:
                conn.execute(
                    """
                    UPDATE flight_records
                    SET flight_no=?, airline_iata=?, airline_name=?, origin=?, destination=?, updated_at=?
                    WHERE id=?
                    """,
                    (new_fn, aiata, aname, ori, dst, now_iso(), r["id"]),
                )
            updated += 1
    return {"loaded": loaded, "updated": updated}


def _export_days(db_path, cutoff_str, automatic, skip_days=()):
    """Iterate one service day at a time from a consistent SQLite read."""
    with get_conn(db_path) as conn:
        sql = """
            SELECT f.flight_no, f.callsign, f.airline_iata, f.airline_name, f.flight_date,
                   f.origin, f.destination, f.actual_aircraft, f.registration, f.source, f.status, f.updated_at,
                   COALESCE(fl.icao_hex, '') AS icao_hex,
                   (f.status='active' AND f.notes LIKE '四源雷达捕获[' || f.source || ']%'
                    AND substr(f.updated_at,1,10)=f.flight_date) AS local_fix,
                   (f.origin='' AND f.destination='' AND f.notes LIKE '四源雷达捕获[%'
                    AND substr(f.updated_at,1,10)=f.flight_date) AS local_sighting
            FROM flight_records f
            LEFT JOIN aircraft_fleet fl ON f.registration != '' AND f.registration = fl.registration
            WHERE f.source != 'demo'
            AND f.id NOT IN (SELECT record_id FROM flight_alias_duplicates)
        """
        params: list[Any] = []
        if cutoff_str:
            sql += " AND f.flight_date >= ?"
            params.append(cutoff_str)
        if not automatic:
            sql += " AND f.status != 'route_pending'"
        else:
            # Only export first-hand pending radar fixes, never quarantined
            # outer routes, or copies of a cloud record with a new timestamp.
            sql += """ AND (f.status != 'route_pending' OR
                       (local_sighting AND f.callsign!='' AND f.registration!=''))
                       AND f.source IN ('adsb_lol','adsb_fi','opensky','airplanes_live','airport_tpe')
                       AND f.actual_aircraft NOT IN ('','UNKNOWN') AND f.flight_date <= ?"""
            params.append(date.today().isoformat())
            if skip_days:
                # Filter on the date index before joining aircraft_fleet.
                # A missing snapshot is never in skip_days and must be rebuilt.
                pending = [r[0] for r in conn.execute(
                    "SELECT DISTINCT flight_date FROM flight_records WHERE flight_date>=? AND flight_date<=?",
                    (cutoff_str, params[-1])) if r[0] not in skip_days]
                if not pending:
                    return
                if len(pending) <= 900:
                    sql += " AND f.flight_date IN (" + ",".join("?" for _ in pending) + ")"
                    params.extend(pending)
        cursor = conn.execute(sql + " ORDER BY f.flight_date, f.id", params)
        for day, group in groupby(cursor, key=lambda r: (r["flight_date"] or "")[:10]):
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                yield day, [dict(r) for r in group]


def _same_radar_flight(local, blank, cloud, day):
    """Match a first-hand routed fix to its already imported, unassigned sighting."""
    signal = aircraft_signal(local)
    return bool(blank and signal and local["local_fix"] and local["source"] in RADAR
                and local["source"] == blank["source"] == cloud.get("source")
                and blank["status"] != PENDING and cloud.get("status") in (None, "", "active", "observed")
                and not cloud.get("destination")
                and local["origin"] != local["destination"]
                and re.fullmatch("[A-Z]{3}", local["origin"]) and re.fullmatch("[A-Z]{3}", local["destination"])
                and re.fullmatch(r"[0-9A-F]{6}", local["icao_hex"])
                and local["icao_hex"] == (cloud.get("icao_hex") or "").upper()
                and signal == aircraft_signal(blank) == aircraft_signal(cloud, day))


def _export_local_real_flights_to_cloud_files(
    retention_days: int,
    db_path: Path = DB_PATH,
    flights_dir: Path = FLIGHTS_DIR,
    *, automatic=False, skip_days=(),
) -> tuple[int, list[str]]:
    """Merge local SQLite real flights back into cloud_data/flights/YYYY-MM-DD.json."""
    cutoff_str = (date.today() - timedelta(days=retention_days)).isoformat() if retention_days > 0 else ""
    flights_dir.mkdir(parents=True, exist_ok=True)
    added_to_cloud = 0
    paths = []

    for d_str, rows in _export_days(db_path, cutoff_str, automatic, skip_days):
        fpath = flights_dir / f"{d_str}.json"
        existing = read_rows(fpath.read_bytes(), d_str) if fpath.exists() else []
        if automatic:
            existing = deduplicate(existing, d_str)
        by_key = {(r["flight_no"], r.get("origin", "")): r for r in existing}
        if len(by_key) != len(existing):
            by_key = {(r["flight_no"], r.get("origin", "")): r for r in merge_rows(existing)}

        known = {key[0] for key in by_key}
        if automatic:
            from collections import Counter
            known_routes = {leg_key(r, d_str) for r in existing}
            # A pending outer route is not a sector. A second operating
            # aircraft may have been seen on either side of a stop.
            routed = {r["flight_no"] for r in existing if r.get("status") != PENDING}
            # Some older desktop rows use an ICAO number, others the public
            # number. Only match a route-less alias on the exact aircraft.
            blanks = {r["flight_no"]: r for r in rows if not r["origin"] and not r["destination"]}
            blank_signals = {aircraft_signal(r) for r in blanks.values()}
            blank_signals.discard(None)
            if blank_signals:
                blank_signals.intersection_update(aircraft_signal(r, d_str) for r in existing
                                                  if r.get("source") != "demo")
            legs = Counter(row["flight_no"] for row in rows)
            routed_in_cloud = {fn for fn, origin in by_key if origin and fn in blanks}
        changed = False
        for r in rows:
            fn = r["flight_no"]
            ori = (r.get("origin") or "").upper()
            dst = (r.get("destination") or "").upper()
            key = (fn, ori)
            ex = by_key.get(key)
            prior = None
            if (automatic and ex and r["local_sighting"] and r["source"] in RADAR
                    and ex.get("source") in RADAR and SOURCE_PRIORITY[r["source"]] > SOURCE_PRIORITY[ex["source"]]
                    and not ex.get("destination") and r["callsign"] and r["callsign"] == ex.get("callsign")
                    and r["registration"] and r["registration"] != ex.get("registration")
                    and r["status"] in ("active", PENDING)):
                # Align a stronger desktop fix with the same unresolved call.
                # Keep each observation intact. Never mix its tail with another type.
                fix = {k: r[k] for k in ("flight_no", "callsign", "flight_date", "airline_iata", "airline_name",
                                         "actual_aircraft", "registration", "icao_hex", "source", "status")}
                fix.update(origin="", destination="", captured_at=r["updated_at"])
                if ex.get("status") == PENDING:
                    fix["status"] = PENDING
                by_key[key] = remember(fix, ex)
                changed = True
                continue
            if ex and ex.get("status") == PENDING:
                continue
            if automatic:
                if (ex or (not ori and fn in known and (fn in routed or r["status"] != PENDING))
                        or (ori and dst and leg_key(r) in known_routes)
                        or (not ori and not dst and aircraft_signal(r) in blank_signals)):
                    continue
                unknown = by_key.get((fn, ""))
                if (unknown and legs[fn] == 2 and _same_radar_flight(r, blanks.get(fn), unknown, d_str)
                        and fn not in routed_in_cloud):
                    # One cloud copy plus one independently routed desktop fix.
                    # Preserve the original clock and status in full, not as a second leg.
                    prior = by_key.pop((fn, ""))
                elif unknown:
                    if (unknown.get("status") != PENDING and legs[fn] == 1 and dst and unknown.get("destination") in ("", None, dst)
                            and unknown.get("source") == r["source"]
                            and unknown.get("actual_aircraft") == r["actual_aircraft"]
                            and normalize_registration(unknown.get("registration")) == r["registration"]):
                        by_key.pop((fn, ""))
                        by_key[key] = dict(unknown, origin=ori, destination=dst)
                        changed = True
                    continue

            aiata = (r.get("airline_iata") or extract_airline_iata(fn)).upper()
            merged = {
                "flight_no": fn,
                "callsign": (r.get("callsign") or (ex or {}).get("callsign") or "").upper(),
                "airline_iata": aiata,
                "airline_name": r.get("airline_name") or (ex or {}).get("airline_name") or get_airline_info(aiata)["name_zh"],
                "flight_date": d_str,
                "origin": ori or (ex or {}).get("origin", ""),
                "destination": dst or (ex or {}).get("destination", ""),
                "actual_aircraft": r.get("actual_aircraft") or (ex or {}).get("actual_aircraft") or "UNKNOWN",
                "registration": r.get("registration") or (ex or {}).get("registration", ""),
                "icao_hex": (r.get("icao_hex") or (ex or {}).get("icao_hex") or "").upper(),
                "source": r.get("source") or "adsb_lol",
                "captured_at": r.get("updated_at") or now_iso(),
            }
            if not ex:
                if not prior:
                    added_to_cloud += 1
                # Radar observations have no landing evidence. Keep their
                # state across a desktop -> snapshot -> desktop round trip.
                if r["status"] in {"active", "observed", PENDING}:
                    merged["status"] = r["status"]
            combined = merge_rows([ex, merged])[0] if ex else merged
            if prior:
                combined = remember(combined, prior)
            if not ex or any(combined.get(k) and not ex.get(k) for k in ("destination", "registration", "icao_hex")):
                by_key[key] = combined
                changed = True

        if changed:
            save_rows(fpath, [by_key[k] for k in sorted(by_key)])
            paths.append("cloud_data/flights/" + fpath.name)
        # Release this snapshot before the iterator materializes the next day.
        del existing, by_key, known, rows
        if automatic:
            del known_routes, legs, blanks, blank_signals, routed, routed_in_cloud

    if paths:
        refresh_status(flights_dir)
        if automatic:
            from radar_buffer import automatic_counts, mainland_airports
            path = flights_dir.parent / "latest_status.json"
            status = json.loads(path.read_bytes())
            day = status["today_date"]
            airports = mainland_airports(BASE_DIR / "data/vrs_cache/airports.csv")
            status.update(automatic_counts(read_rows((flights_dir / (day + ".json")).read_bytes(), day), airports))
            path.write_text(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        paths.append(STATUS)
    return added_to_cloud, paths


def sync_cloud_data(
    pull_git: bool = True,
    push_git: bool = False,
    db_path: Path = DB_PATH,
    flights_dir: Path = FLIGHTS_DIR,
) -> dict[str, Any]:
    """Two-way sync between GitHub cloud_data/ (mobile site) and local SQLite (PC app)."""
    pulled = False
    try:
        if not (pull_git or push_git):
            return _sync_snapshots(db_path, flights_dir)
        exe = _find_git_exe()
        if not exe:
            raise SyncError("未找到 Git 可执行文件")
        if flights_dir.resolve() != (BASE_DIR / "cloud_data/flights").resolve():
            raise SyncError("Git 同步仅支持仓库内的快照目录")
        git = SnapshotGit(BASE_DIR, exe)
        with git.exclusive():
            if not push_git and "origin" not in git.run("remote").splitlines():
                git.check()
                return _sync_snapshots(db_path, flights_dir)
            git.pull()
            pulled = True
            return _sync_snapshots(db_path, flights_dir, git, push_git)
    except (SyncError, OSError, ValueError, TypeError, AttributeError) as exc:
        reason = str(exc) if isinstance(exc, SyncError) else "快照内容无效或文件读写失败，请检查本地文件"
        return {"ok": False, "git_pulled": pulled, "git_pushed": False,
                "git_message": reason, "summary": f"同步未完成：{reason}"}


def _sync_snapshots(db_path, flights_dir, git=None, push_git=False, *, automatic=False):
    git_pushed = False
    git_message = "已从 GitHub 拉取最新云端快照。" if git else "仅导入本地快照。"
    retention_days = int(load_settings().get("collector", {}).get("retention_days", 30))
    cutoff_str = (date.today() - timedelta(days=retention_days)).isoformat() if retention_days > 0 else ""

    files_read = 0
    inserted = 0
    updated = 0
    skipped = 0
    cached_days = 0
    already_exported = set()
    imported = {}

    if flights_dir.exists():
        daily_paths = sorted(flights_dir.glob("*.json"))
        with get_conn(db_path) as conn:
            for p in daily_paths:
                if cutoff_str and re.match(r"^\d{4}-\d{2}-\d{2}$", p.stem) and p.stem < cutoff_str:
                    continue
                raw = p.read_bytes()
                files_read += 1
                if automatic:
                    # Increment this prefix when normalization or eligibility changes.
                    digest = "10:" + hashlib.sha256(raw).hexdigest()
                    saved = conn.execute("SELECT row_count,exported FROM snapshot_checkpoints "
                                         "WHERE flight_date=? AND digest=?", (p.stem, digest)).fetchone()
                    if saved:
                        cached_days += 1
                        skipped += saved[0]
                        if saved[1]:
                            already_exported.add(p.stem)
                        else:
                            imported[p.stem] = digest
                        continue
                rows = client_records(read_rows(raw, p.stem), p.stem)
                del raw
                if automatic:
                    # No concurrent write between the local comparison and
                    # the checkpoint. Parsing and Git never hold this lock.
                    conn.execute("BEGIN IMMEDIATE")
                    local = {(r[0], r[1]): tuple(r[2:]) for r in conn.execute(
                        "SELECT flight_no,origin,destination,actual_aircraft,registration,source,status,dep_time_actual,arr_time_actual "
                        "FROM flight_records WHERE flight_date=?", (p.stem,))}
                    aliases = None
                for row in rows:
                    if automatic:
                        key = (normalize_flight_no(row["flight_no"]), row.get("origin", ""))
                        prev = local.get(key)
                        # Match upsert_flight_record: prefer the exact local key,
                        # then consider W576/W5076 only on a complete leg.
                        if not prev and key[1] and row.get("destination"):
                            if aliases is None:
                                aliases = {(flight_identity(fn), a, v[0]): v for (fn, a), v in local.items()
                                           if a and v[0]}
                            prev = aliases.get((flight_identity(key[0]), key[1], row["destination"]))
                        if prev and prev == (row.get("destination", ""), row.get("actual_aircraft", ""),
                                             normalize_registration(row.get("registration")), row.get("source"),
                                             row.get("status") or "landed", row.get("dep_time_actual", ""),
                                             row.get("arr_time_actual", "")):
                            skipped += 1
                            continue
                    reg = (row.get("registration") or "").strip()
                    if reg:
                        upsert_aircraft_fleet(
                            conn,
                            {
                                "registration": reg,
                                "icao_hex": row.get("icao_hex", ""),
                                "aircraft_icao": row.get("actual_aircraft", ""),
                                "airline_iata": row.get("airline_iata", ""),
                                "source": row.get("source") or "adsb_lol",
                            },
                        )
                    st = upsert_flight_record(
                        conn,
                        {
                            "flight_no": row.get("flight_no", ""),
                            "callsign": row.get("callsign", ""),
                            "airline_iata": row.get("airline_iata", ""),
                            "airline_name": row.get("airline_name", ""),
                            "flight_date": row.get("flight_date") or p.stem,
                            "origin": row.get("origin", ""),
                            "destination": row.get("destination", ""),
                            "actual_aircraft": row.get("actual_aircraft", ""),
                            "registration": reg,
                            "icao_hex": row.get("icao_hex", ""),
                            "split_registration": row.get("split_registration"),
                            "status": row.get("status") or "landed",
                            "dep_time_sched": row.get("dep_time_sched", ""),
                            "arr_time_sched": row.get("arr_time_sched", ""),
                            "dep_time_actual": row.get("dep_time_actual", ""),
                            "arr_time_actual": row.get("arr_time_actual", ""),
                            "source": row.get("source") or "adsb_lol",
                            "confidence": 0.95,
                            "notes": f"GitHub 云端 24h 抓拍 ({row.get('captured_at', '')})",
                        },
                    )
                    if st == "inserted":
                        inserted += 1
                    elif st == "updated":
                        updated += 1
                    else:
                        skipped += 1
                if automatic:
                    conn.execute("INSERT OR REPLACE INTO snapshot_checkpoints(flight_date,digest,row_count) "
                                 "VALUES(?,?,?)", (p.stem, digest, len(rows)))
                    conn.commit()
                    imported[p.stem] = digest
                    del local, aliases, rows

    # Optional two-way merge: push local PC real flights back to cloud_data/ -> GitHub Pages updates automatically!
    pushed_added = 0
    if push_git:
        git.check()
        pushed_added, paths = _export_local_real_flights_to_cloud_files(
            retention_days, db_path=db_path, flights_dir=flights_dir, automatic=automatic,
            skip_days=already_exported)
        git_pushed = git.publish(paths)
        if automatic and imported:
            # Only existing checkpoints can advance. Triggers invalidate
            # local edits during publication, and rebased files hash anew.
            with get_conn(db_path) as conn:
                conn.executemany("UPDATE snapshot_checkpoints SET exported=1 "
                                 "WHERE flight_date=? AND digest=? AND flight_date<=?",
                                 [(d, digest, date.today().isoformat()) for d, digest in imported.items()])
        git_message += " 快照已推送。" if git_pushed else " 没有待推送的快照。"

    pruned = prune_old_records(retention_days=retention_days, db_path=db_path)

    if files_read > 0 or pushed_added > 0:
        with get_conn(db_path) as conn:
            conn.execute(
                """
                INSERT INTO collection_logs (run_at, trigger_type, targets_checked, hits_found, records_saved, summary)
                VALUES (?, 'cloud_sync', ?, ?, ?, ?)
                """,
                (
                    now_iso(),
                    files_read,
                    inserted + updated + pushed_added,
                    inserted + pushed_added,
                    f"双向同步完成：云端→本机新增 {inserted} / 更新 {updated} 条；本机→云端补录 {pushed_added} 条。",
                ),
            )

    summary = f"双向同步完成：云端→本机新增 {inserted} 条 / 更新 {updated} 条"
    if push_git:
        summary += f"；本机→手机云端合并 {pushed_added} 条。"
    else:
        summary += "。"
    if git_message:
        summary = f"{git_message} {summary}"

    return {
        "ok": True,
        "git_pulled": git is not None,
        "git_pushed": git_pushed,
        "git_message": git_message,
        "files_read": files_read,
        "cached_days": cached_days,
        "inserted": inserted,
        "updated": updated,
        "pushed_added": pushed_added,
        "skipped": skipped,
        "pruned": pruned,
        "summary": summary,
        "cloud_status": get_cloud_status(),
        "stats": get_db_stats(db_path),
    }


def export_local_watchlist_to_cloud(db_path: Path = DB_PATH) -> dict[str, Any]:
    """Export current enabled SQLite watchlist targets into cloud_data/watchlist.json."""
    existing = {}
    if WATCHLIST_PATH.exists():
        try:
            existing = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    with get_conn(db_path) as conn:
        items = [
            {
                "watch_type": r["watch_type"],
                "target_value": r["target_value"],
                "callsign_override": r["callsign_override"] or "",
                "label": r["label"] or "",
            }
            for r in conn.execute("SELECT * FROM watchlist WHERE enabled = 1 ORDER BY id ASC").fetchall()
        ]

    cfg = load_settings().get("collector", {})
    payload = {
        "retention_days": int(cfg.get("retention_days", existing.get("retention_days", 30))),
        "max_route_lookups": int(existing.get("max_route_lookups", 70)),
        "zones": cfg.get("sweep_zones", existing.get("zones", ["cn_north", "cn_east", "cn_south", "cn_west", "cn_taiwan", "asia_hubs"])),
        "watchlist": items,
    }
    WATCHLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    WATCHLIST_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "watchlist_count": len(items), "path": str(WATCHLIST_PATH)}
