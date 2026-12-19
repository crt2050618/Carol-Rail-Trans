"""Lightweight watchlist collector that polls free live ADS-B radar and stores real hits into SQLite."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from backend.config import load_settings
from backend.database import (
    DB_PATH,
    get_conn,
    now_iso,
    prune_old_records,
    upsert_aircraft_fleet,
    upsert_flight_record,
)
from backend.services.providers import CompositeLiveRadarService


async def run_watchlist_collection(
    trigger_type: str = "manual",
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Poll all enabled watchlist targets once, persist real hits, and return a concise summary."""
    radar = CompositeLiveRadarService()
    timeout = float(load_settings()["collector"].get("request_timeout_seconds", 10))

    with get_conn(db_path) as conn:
        targets = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM watchlist WHERE enabled = 1 ORDER BY id ASC"
            ).fetchall()
        ]
        # Build quick hex cache from fleet table for registration targets
        hex_map = {
            r["registration"]: r["icao_hex"]
            for r in conn.execute(
                "SELECT registration, icao_hex FROM aircraft_fleet WHERE icao_hex != ''"
            ).fetchall()
        }

    if not targets:
        return {
            "run_at": now_iso(),
            "trigger_type": trigger_type,
            "targets_checked": 0,
            "hits_found": 0,
            "records_saved": 0,
            "details": [],
            "summary": "关注清单为空，未执行抓拍。",
        }

    sem = asyncio.Semaphore(4)

    async def _probe_one(target: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        async with sem:
            if target["watch_type"] == "registration":
                res = await radar.probe_registration(
                    target["target_value"],
                    known_hex=hex_map.get(target["target_value"], ""),
                    timeout=timeout,
                )
            else:
                res = await radar.probe_flight(
                    target["target_value"],
                    callsign_override=target.get("callsign_override", ""),
                    timeout=timeout,
                )
            return target, res

    results = await asyncio.gather(*[_probe_one(t) for t in targets], return_exceptions=True)

    now = now_iso()
    hits_found = 0
    records_saved = 0
    details: list[dict[str, Any]] = []

    with get_conn(db_path) as conn:
        for item in results:
            if isinstance(item, Exception):
                continue
            target, res = item
            is_airborne = bool(res.get("is_airborne"))
            candidate = res.get("record_candidate")
            meta = res.get("aircraft_meta")

            if meta and meta.get("registration"):
                upsert_aircraft_fleet(conn, meta)

            saved_state = "none"
            if is_airborne and candidate:
                hits_found += 1
                saved_state = upsert_flight_record(conn, candidate)
                if saved_state in ("inserted", "updated"):
                    records_saved += 1
                msg = (
                    f"在飞捕获：{candidate['flight_no']} · {candidate['actual_aircraft']} "
                    f"({candidate.get('registration') or '机号未知'})"
                )
                conn.execute(
                    "UPDATE watchlist SET last_checked_at=?, last_hit_at=?, last_result=? WHERE id=?",
                    (now, now, msg, target["id"]),
                )
            else:
                msg = "当前未在空中（停场/未起飞或暂无地面站覆盖）"
                conn.execute(
                    "UPDATE watchlist SET last_checked_at=?, last_result=? WHERE id=?",
                    (now, msg, target["id"]),
                )

            details.append({
                "id": target["id"],
                "watch_type": target["watch_type"],
                "target_value": target["target_value"],
                "label": target["label"],
                "is_airborne": is_airborne,
                "saved_state": saved_state,
                "message": msg,
                "candidate": candidate,
            })

        retention_days = int(load_settings().get("collector", {}).get("retention_days", 30))
        summary = (
            f"本次扫描 {len(targets)} 个关注目标，捕获在飞 {hits_found} 架次，新增/更新真实记录 {records_saved} 条。"
        )
        conn.execute(
            """
            INSERT INTO collection_logs (run_at, trigger_type, targets_checked, hits_found, records_saved, summary)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (now, trigger_type, len(targets), hits_found, records_saved, summary),
        )

    pruned = prune_old_records(retention_days=retention_days, db_path=db_path)
    if pruned["deleted_flights"] > 0:
        summary += f" 已自动清理 {retention_days} 天前旧记录 {pruned['deleted_flights']} 条。"

    return {
        "run_at": now,
        "trigger_type": trigger_type,
        "targets_checked": len(targets),
        "hits_found": hits_found,
        "records_saved": records_saved,
        "pruned": pruned,
        "details": details,
        "summary": summary,
    }
