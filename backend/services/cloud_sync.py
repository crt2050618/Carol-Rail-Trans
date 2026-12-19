"""Sync 24/7 GitHub Actions cloud snapshots (cloud_data/flights/*.json) into local SQLite."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path
from typing import Any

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


def sync_cloud_data(
    pull_git: bool = True,
    db_path: Path = DB_PATH,
    flights_dir: Path = FLIGHTS_DIR,
) -> dict[str, Any]:
    """Pull latest cloud_data from GitHub (if configured) and merge into local SQLite."""
    git_pulled = False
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
                # Try clean fast pull first; if local dirty, safely checkout only cloud_data from origin/main
                ok_pull, pull_out = _run_git(["pull", "--rebase", "--autostash", "origin", "main"], timeout=25)
                if ok_pull:
                    git_pulled = True
                    git_message = "已从 GitHub 成功拉取最新 24 小时云端抓拍快照。"
                else:
                    ok_co, co_out = _run_git(["checkout", "origin/main", "--", "cloud_data"], timeout=15)
                    if ok_co:
                        git_pulled = True
                        git_message = "已从 GitHub 同步最新 cloud_data 文件夹（跳过本地未提交代码改动）。"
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

            if files_read > 0:
                conn.execute(
                    """
                    INSERT INTO collection_logs (run_at, trigger_type, targets_checked, hits_found, records_saved, summary)
                    VALUES (?, 'cloud_sync', ?, ?, ?, ?)
                    """,
                    (
                        now_iso(),
                        files_read,
                        inserted + updated,
                        inserted + updated,
                        f"云端同步完成：读取 {files_read} 天快照，新增 {inserted} 条 / 更新 {updated} 条真实记录。",
                    ),
                )

    pruned = prune_old_records(retention_days=retention_days, db_path=db_path)
    summary = f"云端同步完成：读取 {files_read} 天快照，入库新增 {inserted} 条 / 更新 {updated} 条。"
    if git_message:
        summary = f"{git_message} {summary}"

    return {
        "ok": True,
        "git_pulled": git_pulled,
        "git_message": git_message,
        "files_read": files_read,
        "inserted": inserted,
        "updated": updated,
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
