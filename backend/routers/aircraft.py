"""Aircraft registration & special livery endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from backend.database import DB_PATH, get_conn, upsert_aircraft_fleet, upsert_flight_record
from backend.services.analytics import analyze_registration, list_special_liveries
from backend.services.providers import CompositeLiveRadarService

router = APIRouter(prefix="/api/aircraft", tags=["aircraft"])


@router.get("/liveries")
def api_special_liveries() -> dict[str, Any]:
    return {"liveries": list_special_liveries()}


@router.get("/{registration}")
def api_aircraft_history(
    registration: str,
    days: int = Query(90, ge=7, le=365),
    include_demo: bool = Query(True),
) -> dict[str, Any]:
    return analyze_registration(registration, days=days, include_demo=include_demo)


@router.post("/{registration}/probe-live")
async def api_probe_aircraft_live(
    registration: str,
    save_if_hit: bool = Query(True),
) -> dict[str, Any]:
    known_hex = ""
    with get_conn(DB_PATH) as conn:
        row = conn.execute(
            "SELECT icao_hex FROM aircraft_fleet WHERE registration = ?",
            (registration.strip().upper(),),
        ).fetchone()
        if row and row["icao_hex"]:
            known_hex = row["icao_hex"]

    radar = CompositeLiveRadarService()
    res = await radar.probe_registration(registration, known_hex=known_hex)
    saved_status = "none"
    with get_conn(DB_PATH) as conn:
        if res.get("aircraft_meta"):
            upsert_aircraft_fleet(conn, res["aircraft_meta"])
        if save_if_hit and res.get("is_airborne") and res.get("record_candidate"):
            saved_status = upsert_flight_record(conn, res["record_candidate"])
    res["saved_status"] = saved_status
    return res
