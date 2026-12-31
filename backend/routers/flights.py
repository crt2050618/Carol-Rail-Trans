"""Flight history & live radar probe endpoints."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend.database import DB_PATH, get_conn, upsert_aircraft_fleet, upsert_flight_record
from backend import cz_context, movement_history as history
from backend.aviation_ref import AIRCRAFT_TYPES, get_airline_info
from backend.config import BASE_DIR
from backend.services.analytics import analyze_flight_pattern, list_popular_flights
from backend.services.providers import CompositeLiveRadarService

router = APIRouter(prefix="/api/flights", tags=["flights"])


class ManualFlightRecordIn(BaseModel):
    flight_no: str
    flight_date: str
    origin: str = ""
    destination: str = ""
    scheduled_aircraft: str = ""
    actual_aircraft: str
    registration: str = ""
    notes: str = ""


@router.get("/popular")
def api_popular_flights(include_demo: bool = Query(True)) -> dict[str, Any]:
    return {"flights": list_popular_flights(include_demo=include_demo)}


@router.get("/export/csv")
def api_export_csv(include_demo: bool = Query(True)) -> StreamingResponse:
    with get_conn(DB_PATH) as conn:
        sql = "SELECT flight_date, flight_no, airline_name, origin, destination, scheduled_aircraft, actual_aircraft, registration, is_widebody, source, notes FROM flight_observations"
        if not include_demo:
            sql += " WHERE source != 'demo'"
        sql += " ORDER BY flight_date DESC, flight_no ASC"
        rows = conn.execute(sql).fetchall()

    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for Chinese Excel compatibility
    writer = csv.writer(buf)
    writer.writerow(["日期", "航班号", "航司", "起飞", "到达", "计划机型", "实际机型", "注册号", "是否宽体", "数据来源", "备注"])
    for r in rows:
        writer.writerow([
            r["flight_date"], r["flight_no"], r["airline_name"], r["origin"], r["destination"],
            r["scheduled_aircraft"], r["actual_aircraft"], r["registration"],
            "宽体" if r["is_widebody"] else "窄体", r["source"], r["notes"],
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=aeropattern_flights.csv"},
    )


@router.post("/manual-record")
def api_add_manual_record(body: ManualFlightRecordIn) -> dict[str, Any]:
    rec = body.model_dump()
    rec["source"] = "manual_import"
    with get_conn(DB_PATH) as conn:
        status = upsert_flight_record(conn, rec)
    return {"ok": status != "skipped", "status": status}


@router.get("/{flight_no}")
def api_flight_pattern(
    flight_no: str,
    days: int = Query(60, ge=7, le=365),
    include_demo: bool = Query(True),
    origin: str | None = None,
    destination: str | None = None,
) -> dict[str, Any]:
    result = analyze_flight_pattern(flight_no, days=days, include_demo=include_demo,
                                    origin=origin, destination=destination)
    fn = result["flight_no"]
    if fn[:2] in history.BOARDS:
        now = datetime.now(history.BJT)
        today = now.date()
        cutoff = str(today - timedelta(days=days - 1))
        with get_conn(DB_PATH) as conn:
            rows = conn.execute("""
                SELECT flight_date, origin, destination, actual_aircraft FROM flight_observations
                WHERE flight_no=? AND flight_date>=? AND source!='demo'
            """, (fn, cutoff))
            typed, observed = set(), set()
            for day, a, b, aircraft in rows:
                if aircraft in AIRCRAFT_TYPES:
                    typed.add((day, a, b))
                if day == str(today):
                    observed.add((fn, a))
        roots = [BASE_DIR / "cloud_data/movements", BASE_DIR / "data/auto_sync/repo/cloud_data/movements"]
        pending, landed = history.local_times(roots, fn, cutoff, str(today), typed)
        result["awaiting_aircraft"] = pending
        result["landing_times"] = landed
        departures, cancellations = history.local_notices(roots, fn, now, pending + landed, observed)
        result["board_departures"] = departures
        result["board_cancellations"] = cancellations
        result["cz_context"] = cz_context.context(
            [root.parent for root in roots], {fn: result["awaiting_aircraft"]}, str(today))
        if not result["found"] and (pending or departures or cancellations):
            result["airline"] = get_airline_info(fn[:2])
            if pending:
                result["message"] = "已查到实际起降记录，机型待核实。"
            elif departures:
                result["message"] = "航司已报起飞，到达待确认。"
            else:
                result["message"] = "航司已报取消，以航司最新通知为准。"
    return result


@router.post("/{flight_no}/probe-live")
async def api_probe_flight_live(
    flight_no: str,
    callsign_override: str = Query(""),
    save_if_hit: bool = Query(True),
) -> dict[str, Any]:
    radar = CompositeLiveRadarService()
    res = await radar.probe_flight(flight_no, callsign_override=callsign_override)
    saved_status = "none"
    if save_if_hit and res.get("is_airborne") and res.get("record_candidate"):
        with get_conn(DB_PATH) as conn:
            if res.get("aircraft_meta"):
                upsert_aircraft_fleet(conn, res["aircraft_meta"])
            saved_status = upsert_flight_record(conn, res["record_candidate"])
    res["saved_status"] = saved_status
    return res
