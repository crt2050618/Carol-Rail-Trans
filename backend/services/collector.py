"""Lightweight real-data collector: watchlist targeted probe + regional ADS-B radar sweep."""

from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.aviation_ref import (
    extract_airline_iata,
    get_aircraft_info,
    normalize_flight_no,
)
from backend.config import load_settings
from backend.database import (
    DB_PATH,
    get_conn,
    now_iso,
    prune_old_records,
    upsert_aircraft_fleet,
    upsert_flight_record,
)
from backend.services.providers import AdsbDbProvider, AdsbLolProvider, CompositeLiveRadarService

# Commercial airline ICAO callsign pattern (e.g. CCA8288, CES544, SIA857, ANA814, DLH705)
COMMERCIAL_CALLSIGN_RE = re.compile(r"^[A-Z]{3}\d{1,4}[A-Z]{0,2}$")

# Free regional radar scan hubs (up to 250 nm radius each on api.adsb.lol)
RADAR_ZONES: dict[str, dict[str, Any]] = {
    "cn_north": {
        "label": "华北 / 京津冀",
        "points": [(39.9, 116.4, 250)],
    },
    "cn_east": {
        "label": "华东 / 长三角 (上海/杭州/南京)",
        "points": [(31.2, 121.5, 250)],
    },
    "cn_south": {
        "label": "华南 / 粤港澳 (广深港)",
        "points": [(22.8, 113.8, 250)],
    },
    "cn_west": {
        "label": "西南 / 成渝 (成都/重庆)",
        "points": [(30.6, 104.1, 250)],
    },
    "cn_taiwan": {
        "label": "东南沿海 / 厦门台北",
        "points": [(25.08, 121.23, 250)],
    },
    "asia_hubs": {
        "label": "亚太热门枢纽 (新加坡 / 首尔 / 东京)",
        "points": [(1.35, 103.99, 250), (37.46, 126.44, 250), (35.55, 139.78, 250)],
    },
    "intl_hubs": {
        "label": "国际洲际枢纽 (迪拜 / 法兰克福)",
        "points": [(25.25, 55.36, 250), (50.03, 8.57, 250)],
    },
}


def get_radar_zones_meta() -> list[dict[str, str]]:
    return [{"id": zid, "label": z["label"]} for zid, z in RADAR_ZONES.items()]


def _get_cached_routes(callsigns: list[str], db_path: Path = DB_PATH) -> dict[str, dict[str, Any]]:
    if not callsigns:
        return {}
    cutoff = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat()
    placeholders = ",".join("?" for _ in callsigns)
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM callsign_route_cache WHERE callsign IN ({placeholders}) AND updated_at >= ?",
            [*callsigns, cutoff],
        ).fetchall()
    return {r["callsign"]: dict(r) for r in rows}


def _save_route_cache(items: list[dict[str, Any]], db_path: Path = DB_PATH) -> None:
    if not items:
        return
    now = now_iso()
    with get_conn(db_path) as conn:
        for it in items:
            conn.execute(
                """
                INSERT INTO callsign_route_cache
                    (callsign, flight_no, airline_iata, airline_name, origin, destination, found, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(callsign) DO UPDATE SET
                    flight_no=excluded.flight_no,
                    airline_iata=excluded.airline_iata,
                    airline_name=excluded.airline_name,
                    origin=excluded.origin,
                    destination=excluded.destination,
                    found=excluded.found,
                    updated_at=excluded.updated_at
                """,
                (
                    it["callsign"],
                    it.get("flight_no", ""),
                    it.get("airline_iata", ""),
                    it.get("airline_name", ""),
                    it.get("origin", ""),
                    it.get("destination", ""),
                    int(bool(it.get("found"))),
                    now,
                ),
            )


async def run_regional_radar_sweep(
    zones: list[str] | None = None,
    trigger_type: str = "regional_manual",
    max_route_lookups: int = 50,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Sweep selected radar hubs via free adsb.lol, enrich routes via adsbdb + cache, save real flights."""
    cfg = load_settings().get("collector", {})
    timeout = float(cfg.get("request_timeout_seconds", 10))
    retention_days = int(cfg.get("retention_days", 30))
    zone_ids = zones if zones is not None else cfg.get("sweep_zones", ["cn_north", "cn_east", "cn_south", "cn_west", "cn_taiwan", "asia_hubs"])
    zone_ids = [z for z in zone_ids if z in RADAR_ZONES]
    if not zone_ids:
        zone_ids = ["cn_north", "cn_east", "cn_south", "asia_hubs"]

    adsb_lol = AdsbLolProvider()
    adsbdb = AdsbDbProvider()

    # 1. Fetch all hub circles concurrently
    point_tasks = []
    point_labels = []
    for zid in zone_ids:
        for lat, lon, dist in RADAR_ZONES[zid]["points"]:
            point_tasks.append(adsb_lol.lookup_by_point(lat, lon, dist, timeout=timeout))
            point_labels.append(zid)

    raw_batches = await asyncio.gather(*point_tasks, return_exceptions=True)

    # Deduplicate airborne commercial flights by callsign
    unique_planes: dict[str, dict[str, Any]] = {}
    zone_counts: dict[str, int] = {z: 0 for z in zone_ids}

    for zid, batch in zip(point_labels, raw_batches):
        if isinstance(batch, Exception) or not isinstance(batch, list):
            continue
        for ac in batch:
            cs = (ac.get("callsign") or "").strip().upper()
            reg = (ac.get("registration") or "").strip().upper()
            ac_type = (ac.get("aircraft_icao") or "").strip().upper()
            if not cs or not COMMERCIAL_CALLSIGN_RE.match(cs):
                continue
            if not ac_type or ac_type == "UNKNOWN":
                continue
            if cs not in unique_planes:
                unique_planes[cs] = ac
                zone_counts[zid] = zone_counts.get(zid, 0) + 1

    all_callsigns = list(unique_planes.keys())
    cached_routes = _get_cached_routes(all_callsigns, db_path=db_path)

    # 2. Enrich uncached callsigns with adsbdb politely (prioritize Chinese & widebody flights first!)
    uncached = [cs for cs in all_callsigns if cs not in cached_routes]

    def _priority_key(cs: str) -> tuple[int, int]:
        ac = unique_planes[cs]
        is_cn = 0 if (ac.get("registration", "").startswith("B-") or cs[:3] in ("CCA", "CES", "CSN", "CHH", "CSC", "CSZ", "CXA", "DKH", "CSH", "CDG", "CPA", "HKE", "CRK")) else 1
        is_wb = 0 if ac.get("is_widebody") else 1
        return (is_cn, is_wb)

    uncached.sort(key=_priority_key)
    to_lookup = uncached[:max_route_lookups]

    sem = asyncio.Semaphore(5)

    async def _lookup_route(cs: str) -> dict[str, Any]:
        async with sem:
            info = await adsbdb.lookup_callsign_route(cs, timeout=min(timeout, 6.0))
            if info:
                return {
                    "callsign": cs,
                    "flight_no": info.get("flight_no") or normalize_flight_no(cs),
                    "airline_iata": info.get("airline_iata", ""),
                    "airline_name": info.get("airline_name", ""),
                    "origin": info.get("origin", ""),
                    "destination": info.get("destination", ""),
                    "found": True,
                }
            return {"callsign": cs, "flight_no": normalize_flight_no(cs), "found": False}

    if to_lookup:
        fresh_routes = await asyncio.gather(*[_lookup_route(cs) for cs in to_lookup], return_exceptions=True)
        cache_to_write = [r for r in fresh_routes if isinstance(r, dict)]
        _save_route_cache(cache_to_write, db_path=db_path)
        for r in cache_to_write:
            cached_routes[r["callsign"]] = r

    # 3. Persist real flights & aircraft into SQLite
    today_str = date.today().isoformat()
    inserted = 0
    updated = 0
    with_route_count = 0
    sample_saved: list[dict[str, Any]] = []

    with get_conn(db_path) as conn:
        for cs, ac in unique_planes.items():
            rt = cached_routes.get(cs) or {}
            flight_no = rt.get("flight_no") or normalize_flight_no(cs)
            origin = rt.get("origin", "")
            destination = rt.get("destination", "")
            if origin and destination:
                with_route_count += 1
            airline_iata = rt.get("airline_iata") or extract_airline_iata(flight_no)
            ac_code = ac["aircraft_icao"]
            reg = ac.get("registration", "")

            if reg:
                upsert_aircraft_fleet(
                    conn,
                    {
                        "registration": reg,
                        "icao_hex": ac.get("hex", ""),
                        "aircraft_icao": ac_code,
                        "airline_iata": airline_iata,
                        "source": "adsb_lol",
                    },
                )

            rec = {
                "flight_no": flight_no,
                "callsign": cs,
                "airline_iata": airline_iata,
                "airline_name": rt.get("airline_name", ""),
                "flight_date": today_str,
                "origin": origin,
                "destination": destination,
                "actual_aircraft": ac_code,
                "registration": reg,
                "status": "active",
                "source": "adsb_lol",
                "confidence": 0.95,
                "notes": f"区域雷达实飞捕获 (高度 {ac.get('alt_baro', '-')} ft, 地速 {ac.get('ground_speed', '-')} kt)",
            }
            status = upsert_flight_record(conn, rec)
            if status == "inserted":
                inserted += 1
            elif status == "updated":
                updated += 1
            if len(sample_saved) < 12 and (origin or ac.get("is_widebody")):
                sample_saved.append({
                    "flight_no": flight_no,
                    "origin": origin,
                    "destination": destination,
                    "actual_aircraft": ac_code,
                    "registration": reg,
                    "is_widebody": bool(get_aircraft_info(ac_code)["is_widebody"]),
                })

        now = now_iso()
        summary = (
            f"区域雷达扫频完成（{len(zone_ids)} 个区域）：发现真实在飞商业航班 {len(unique_planes)} 班，"
            f"匹配航线 {with_route_count} 班，入库新增 {inserted} 条 / 更新 {updated} 条。"
        )
        conn.execute(
            """
            INSERT INTO collection_logs (run_at, trigger_type, targets_checked, hits_found, records_saved, summary)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (now, trigger_type, len(zone_ids), len(unique_planes), inserted + updated, summary),
        )

    pruned = prune_old_records(retention_days=retention_days, db_path=db_path)
    if pruned["deleted_flights"] > 0:
        summary += f" 自动清理超 {retention_days} 天旧记录 {pruned['deleted_flights']} 条。"

    return {
        "run_at": now,
        "trigger_type": trigger_type,
        "zones": zone_ids,
        "zone_counts": zone_counts,
        "flights_found": len(unique_planes),
        "routes_matched": with_route_count,
        "inserted": inserted,
        "updated": updated,
        "records_saved": inserted + updated,
        "sample": sample_saved,
        "pruned": pruned,
        "summary": summary,
    }


async def run_watchlist_collection(
    trigger_type: str = "manual",
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Poll all enabled watchlist targets once, persist real hits, and return a concise summary."""
    radar = CompositeLiveRadarService()
    cfg = load_settings().get("collector", {})
    timeout = float(cfg.get("request_timeout_seconds", 10))
    retention_days = int(cfg.get("retention_days", 30))

    with get_conn(db_path) as conn:
        targets = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM watchlist WHERE enabled = 1 ORDER BY id ASC"
            ).fetchall()
        ]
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
            "summary": "关注清单为空，未执行定点抓拍。",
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

        summary = (
            f"定点蹲守扫描 {len(targets)} 个目标，捕获在飞 {hits_found} 架次，新增/更新真实记录 {records_saved} 条。"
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
