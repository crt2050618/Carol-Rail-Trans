"""Watchlist management & live radar collector endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.aviation_ref import flight_no_to_callsign, normalize_flight_no, normalize_registration
from backend.database import DB_PATH, get_conn, now_iso
from backend.services.cloud_sync import (
    export_local_watchlist_to_cloud,
    get_cloud_status,
    sync_cloud_data,
)
from backend.services.collector import (
    get_radar_zones_meta,
    run_regional_radar_sweep,
    run_watchlist_collection,
)

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


class WatchlistCreate(BaseModel):
    watch_type: str  # "flight" | "registration"
    target_value: str
    callsign_override: str = ""
    label: str = ""


class WatchlistUpdate(BaseModel):
    enabled: bool | None = None
    callsign_override: str | None = None
    label: str | None = None


class RegionalSweepRequest(BaseModel):
    zones: list[str] | None = None
    max_route_lookups: int = 50


@router.get("")
def api_get_watchlist() -> dict[str, Any]:
    with get_conn(DB_PATH) as conn:
        items = [
            dict(r)
            for r in conn.execute("SELECT * FROM watchlist ORDER BY enabled DESC, id DESC").fetchall()
        ]
        logs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM collection_logs ORDER BY id DESC LIMIT 15"
            ).fetchall()
        ]
    return {
        "items": items,
        "logs": logs,
        "zones": get_radar_zones_meta(),
        "cloud_status": get_cloud_status(),
    }


@router.post("")
def api_add_watchlist(body: WatchlistCreate) -> dict[str, Any]:
    wtype = body.watch_type.strip().lower()
    if wtype not in ("flight", "registration"):
        raise HTTPException(status_code=400, detail="watch_type 必须为 flight 或 registration")

    if wtype == "flight":
        target = normalize_flight_no(body.target_value)
        cs = (body.callsign_override or flight_no_to_callsign(target)).strip().upper()
    else:
        target = normalize_registration(body.target_value)
        cs = ""

    if not target:
        raise HTTPException(status_code=400, detail="目标值不能为空")

    with get_conn(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO watchlist (watch_type, target_value, callsign_override, label, enabled, created_at)
            VALUES (?, ?, ?, ?, 1, ?)
            ON CONFLICT(watch_type, target_value) DO UPDATE SET
                callsign_override=excluded.callsign_override,
                label=CASE WHEN excluded.label != '' THEN excluded.label ELSE watchlist.label END,
                enabled=1
            """,
            (wtype, target, cs, body.label.strip(), now_iso()),
        )
        item = dict(
            conn.execute(
                "SELECT * FROM watchlist WHERE watch_type=? AND target_value=?",
                (wtype, target),
            ).fetchone()
        )
    return {"ok": True, "item": item}


@router.patch("/{item_id}")
def api_update_watchlist(item_id: int, body: WatchlistUpdate) -> dict[str, Any]:
    with get_conn(DB_PATH) as conn:
        row = conn.execute("SELECT * FROM watchlist WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="未找到该关注项")
        enabled = int(body.enabled) if body.enabled is not None else row["enabled"]
        cs = body.callsign_override.strip().upper() if body.callsign_override is not None else row["callsign_override"]
        label = body.label.strip() if body.label is not None else row["label"]
        conn.execute(
            "UPDATE watchlist SET enabled=?, callsign_override=?, label=? WHERE id=?",
            (enabled, cs, label, item_id),
        )
        updated = dict(conn.execute("SELECT * FROM watchlist WHERE id=?", (item_id,)).fetchone())
    return {"ok": True, "item": updated}


@router.delete("/{item_id}")
def api_delete_watchlist(item_id: int) -> dict[str, Any]:
    with get_conn(DB_PATH) as conn:
        conn.execute("DELETE FROM watchlist WHERE id=?", (item_id,))
    return {"ok": True}


@router.post("/collect-now")
async def api_collect_now() -> dict[str, Any]:
    return await run_watchlist_collection(trigger_type="manual")


@router.post("/sweep-regional")
async def api_sweep_regional(body: RegionalSweepRequest | None = None) -> dict[str, Any]:
    zones = body.zones if body else None
    max_lookups = body.max_route_lookups if body else 50
    return await run_regional_radar_sweep(
        zones=zones,
        trigger_type="regional_manual",
        max_route_lookups=max_lookups,
    )


@router.get("/cloud-status")
def api_cloud_status() -> dict[str, Any]:
    return get_cloud_status()


@router.post("/sync-cloud")
def api_sync_cloud(pull_git: bool = True, push_git: bool = True) -> dict[str, Any]:
    return sync_cloud_data(pull_git=pull_git, push_git=push_git)


@router.post("/export-cloud-watchlist")
def api_export_cloud_watchlist() -> dict[str, Any]:
    return export_local_watchlist_to_cloud()
