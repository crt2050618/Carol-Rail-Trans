"""Sync 24/7 GitHub Actions cloud snapshots (cloud_data/flights/*.json) into local SQLite."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from backend.aviation_ref import (
    extract_airline_iata,
    get_airline_info,
    normalize_flight_no,
)
from backend.config import BASE_DIR, load_settings
from backend.database import (
    DB_PATH,
    get_conn,
    get_db_stats,
    now_iso,
    prune_old_records,
    upsert_aircraft_fleet,
    upsert_flight_record,
)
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

    latest_status: dict[str, Any] = {}
    if STATUS_PATH.exists():
        try:
            latest_status = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        except Exception:
            latest_status = {}

    daily_files = sorted(FLIGHTS_DIR.glob("*.json")) if FLIGHTS_DIR.exists() else []
    return {
        "has_git_remote": bool(remote_url),
        "remote_url": remote_url,
        "daily_files_count": len(daily_files),
        "date_range": {
            "from": daily_files[0].stem if daily_files else "",
            "to": daily_files[-1].stem if daily_files else "",
        },
        "latest_status": latest_status,
    }


def _save_compact_flight_array(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("[]\n", encoding="utf-8")
        return
    lines = [json.dumps(r, ensure_ascii=False, separators=(",", ":"), sort_keys=True) for r in rows]
    path.write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf-8")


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
                "SELECT id, flight_no, callsign, flight_date, origin, destination, airline_iata, airline_name FROM flight_records WHERE source != 'demo'"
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
                conn.execute("DELETE FROM flight_records WHERE id=?", (r["id"],))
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


def _export_local_real_flights_to_cloud_files(
    retention_days: int,
    db_path: Path = DB_PATH,
    flights_dir: Path = FLIGHTS_DIR,
) -> dict[str, int]:
    """Merge local SQLite real flights back into cloud_data/flights/YYYY-MM-DD.json so PC & Phone stay 100% synced."""
    cutoff_str = (date.today() - timedelta(days=retention_days)).isoformat() if retention_days > 0 else ""
    with get_conn(db_path) as conn:
        sql = """
            SELECT f.flight_no, f.callsign, f.airline_iata, f.airline_name, f.flight_date,
                   f.origin, f.destination, f.actual_aircraft, f.registration, f.source, f.updated_at,
                   COALESCE(fl.icao_hex, '') AS icao_hex
            FROM flight_records f
            LEFT JOIN aircraft_fleet fl ON f.registration != '' AND f.registration = fl.registration
            WHERE f.source != 'demo'
        """
        params: list[Any] = []
        if cutoff_str:
            sql += " AND f.flight_date >= ?"
            params.append(cutoff_str)
        local_rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    by_date: dict[str, list[dict[str, Any]]] = {}
    for r in local_rows:
        d = (r["flight_date"] or "")[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}$", d):
            by_date.setdefault(d, []).append(r)

    flights_dir.mkdir(parents=True, exist_ok=True)
    added_to_cloud = 0
    files_written = 0

    for d_str, rows in sorted(by_date.items()):
        fpath = flights_dir / f"{d_str}.json"
        existing_list: list[dict[str, Any]] = []
        if fpath.exists():
            try:
                existing_list = json.loads(fpath.read_text(encoding="utf-8"))
            except Exception:
                existing_list = []

        by_key: dict[str, dict[str, Any]] = {}
        for item in existing_list:
            fn = normalize_flight_no(item.get("callsign") or item.get("flight_no", ""))
            ori = (item.get("origin") or "").upper()
            if fn:
                item["flight_no"] = fn
                by_key[f"{fn}|{ori}"] = item

        changed = False
        for r in rows:
            fn = normalize_flight_no(r.get("callsign") or r.get("flight_no", ""))
            if not fn:
                continue
            ori = (r.get("origin") or "").upper()
            dst = (r.get("destination") or "").upper()
            key_ori = f"{fn}|{ori}"
            key_empty = f"{fn}|"
            ex = by_key.get(key_ori)
            if not ex and ori and key_empty in by_key:
                ex = by_key.pop(key_empty)
                changed = True
            if not ex and not ori:
                for k, v in by_key.items():
                    if k.startswith(f"{fn}|"):
                        ex = v
                        break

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
                "source": (ex or {}).get("source") or r.get("source") or "adsb_lol",
                "captured_at": (ex or {}).get("captured_at") or r.get("updated_at") or now_iso(),
            }
            new_key = f"{fn}|{merged['origin']}"
            if not ex:
                by_key[new_key] = merged
                added_to_cloud += 1
                changed = True
            elif (
                merged["origin"] != ex.get("origin", "")
                or merged["destination"] != ex.get("destination", "")
                or (merged["registration"] and not ex.get("registration"))
            ):
                by_key[new_key] = merged
                changed = True

        if changed:
            sorted_out = sorted(by_key.values(), key=lambda x: (x["flight_no"], x.get("origin", "")))
            _save_compact_flight_array(fpath, sorted_out)
            files_written += 1

    # Update latest_status.json total count cleanly if today's file exists
    today_str = date.today().isoformat()
    today_file = flights_dir / f"{today_str}.json"
    if files_written > 0 and today_file.exists():
        try:
            today_rows = json.loads(today_file.read_text(encoding="utf-8"))
            st = json.loads(STATUS_PATH.read_text(encoding="utf-8")) if STATUS_PATH.exists() else {}
            routed = sum(1 for x in today_rows if x.get("origin") and x.get("destination"))
            st["last_run_bjt"] = now_iso()
            st["today_date"] = today_str
            st["today_total_flights"] = len(today_rows)
            st["today_with_route"] = routed
            st["today_route_pct"] = round(routed * 100.0 / max(1, len(today_rows)), 1)
            STATUS_PATH.write_text(json.dumps(st, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        except Exception:
            pass

    return {"added_to_cloud": added_to_cloud, "files_written": files_written}


def sync_cloud_data(
    pull_git: bool = True,
    push_git: bool = False,
    db_path: Path = DB_PATH,
    flights_dir: Path = FLIGHTS_DIR,
) -> dict[str, Any]:
    """Two-way sync between GitHub cloud_data/ (mobile site) and local SQLite (PC app)."""
    git_pulled = False
    git_pushed = False
    git_message = ""

    if pull_git:
        ok_remote, remote_out = _run_git(["remote", "get-url", "origin"], timeout=5)
        if not ok_remote or not remote_out.strip():
            git_message = "尚未绑定 GitHub 远程仓库（仅导入本地已有的 cloud_data 快照）。"
        else:
            ok_fetch, fetch_out = _run_git(["fetch", "origin"], timeout=25)
            if not ok_fetch:
                git_message = f"拉取 GitHub 远端失败（请检查网络/登录状态）：{fetch_out[:160]}"
            else:
                ok_pull, pull_out = _run_git(["pull", "--rebase", "--autostash", "origin", "main"], timeout=25)
                if ok_pull:
                    git_pulled = True
                    git_message = "已从 GitHub 拉取最新云端快照。"
                else:
                    ok_co, co_out = _run_git(["checkout", "origin/main", "--", "cloud_data"], timeout=15)
                    if ok_co:
                        git_pulled = True
                        git_message = "已从 GitHub 同步最新 cloud_data 文件夹。"
                    else:
                        git_message = f"同步云端分支遇到冲突：{pull_out[:120]} / {co_out[:120]}"

    retention_days = int(load_settings().get("collector", {}).get("retention_days", 30))
    cutoff_str = (date.today() - timedelta(days=retention_days)).isoformat() if retention_days > 0 else ""

    files_read = 0
    inserted = 0
    updated = 0
    skipped = 0

    if flights_dir.exists():
        daily_paths = sorted(flights_dir.glob("*.json"))
        with get_conn(db_path) as conn:
            for p in daily_paths:
                if cutoff_str and re.match(r"^\d{4}-\d{2}-\d{2}$", p.stem) and p.stem < cutoff_str:
                    continue
                try:
                    rows = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if not isinstance(rows, list):
                    continue
                files_read += 1
                for row in rows:
                    if not isinstance(row, dict):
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
                                "source": "adsb_lol",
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
                            "status": "landed",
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

    # Optional two-way merge: push local PC real flights back to cloud_data/ -> GitHub Pages updates automatically!
    pushed_added = 0
    if push_git:
        exp = _export_local_real_flights_to_cloud_files(retention_days, db_path=db_path, flights_dir=flights_dir)
        pushed_added = exp["added_to_cloud"]
        if exp["files_written"] > 0:
            ok_remote, _ = _run_git(["remote", "get-url", "origin"], timeout=5)
            if ok_remote:
                _run_git(["add", "cloud_data/flights", "cloud_data/latest_status.json"], timeout=15)
                ok_diff, _ = _run_git(["diff", "--cached", "--quiet"], timeout=10)
                if not ok_diff:  # has staged changes
                    _run_git(["commit", "-m", f"chore(sync): two-way PC+Cloud merge (+{pushed_added} flights)"], timeout=15)
                    _run_git(["pull", "--rebase", "--autostash", "origin", "main"], timeout=25)
                    ok_push, push_out = _run_git(["push", "origin", "main"], timeout=35)
                    if ok_push:
                        git_pushed = True
                        git_message += f" 已将本机额外抓到的 {pushed_added} 班真实航班反向同步到手机云端版（约 30 秒自动刷新）。"
                    else:
                        git_message += f" 推送本机数据到云端失败：{push_out[:120]}"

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
        "git_pulled": git_pulled,
        "git_pushed": git_pushed,
        "git_message": git_message,
        "files_read": files_read,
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
