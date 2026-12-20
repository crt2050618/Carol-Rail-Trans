"""Lightweight real-data collector: watchlist targeted probe + dual-source China & Global ADS-B sweep."""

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
from backend.services.providers import (
    AdsbDbProvider,
    AdsbLolProvider,
    CompositeLiveRadarService,
    VrsBulkRouteIndex,
)

# Commercial airline ICAO callsign pattern (e.g. CCA8288, CES544, CQN2003, SIA857, DLH705)
COMMERCIAL_CALLSIGN_RE = re.compile(r"^[A-Z]{3}\d{1,4}[A-Z]{0,2}$")

# Chinese mainland + HK/MO/TW ICAO airline prefixes & airport prefixes for priority filtering
CN_CALLSIGN_PREFIXES = {
    "CCA", "CES", "CSN", "CHH", "CSC", "CSZ", "CXA", "DKH", "CSH", "CDG",
    "UEA", "CQH", "GCR", "CBJ", "CHB", "CUA", "CDC", "KNA", "TBA", "CQN",
    "LKE", "HBH", "OKA", "EPA", "RLH", "FZA", "YZR", "HXA", "CUH", "QDA",
    "JYH", "CGH", "CJX", "OTC", "CBG", "CGN", "CSS", "CYZ", "CPA", "CRK",
    "HKE", "AMU", "AHK", "HGB", "EVA", "CAL", "SJX",
}

CN_AIRPORTS_PRIORITY = {
    "PEK", "PKX", "SHA", "PVG", "CAN", "SZX", "CTU", "TFU", "CKG", "KMG",
    "XIY", "HGH", "NKG", "XMN", "WUH", "CSX", "TAO", "CGO", "DLC", "SHE",
    "HRB", "URC", "SYX", "HAK", "TSN", "FOC", "NNG", "KWE", "TYN", "TNA",
    "HFE", "KHN", "WNZ", "NGB", "CZX", "WUX", "CGQ", "LHW", "INC", "XNN",
    "LXA", "HKG", "MFM", "TPE", "KHH", "EHU", "BHY", "XFN", "YNT",
}

# Comprehensive China Full-Grid (dual_merge=True) + Asia + Global Widebody Hubs
RADAR_ZONES: dict[str, dict[str, Any]] = {
    "cn_north": {
        "label": "华北 / 京津冀",
        "dual_merge": True,
        "keep_all": True,
        "points": [(40.0, 116.5, 250)],
    },
    "cn_northwest": {
        "label": "西北核心走廊 (西安/成渝进京航路)",
        "dual_merge": True,
        "keep_all": True,
        "points": [(34.4, 108.9, 250)],
    },
    "cn_central": {
        "label": "华中枢纽 (武汉/长沙/郑州)",
        "dual_merge": True,
        "keep_all": True,
        "points": [(30.7, 114.2, 250)],
    },
    "cn_east": {
        "label": "华东 / 长三角 (上海/杭州/南京)",
        "dual_merge": True,
        "keep_all": True,
        "points": [(31.2, 121.5, 250)],
    },
    "cn_south": {
        "label": "华南 / 粤港澳 (广深港)",
        "dual_merge": True,
        "keep_all": True,
        "points": [(22.8, 113.8, 250)],
    },
    "cn_west": {
        "label": "西南 / 重庆·成都·昆明",
        "dual_merge": True,
        "keep_all": True,
        "points": [(29.7, 106.6, 250), (30.6, 104.0, 250), (25.1, 102.9, 250)],
    },
    "cn_taiwan": {
        "label": "东南沿海 / 厦门·台北",
        "dual_merge": True,
        "keep_all": True,
        "points": [(25.08, 121.23, 250)],
    },
    "cn_northeast": {
        "label": "东北 / 沈阳·长春·哈尔滨",
        "dual_merge": True,
        "keep_all": True,
        "points": [(43.8, 125.3, 250)],
    },
    "cn_farwest": {
        "label": "西北远端 / 乌鲁木齐中亚走廊",
        "dual_merge": True,
        "keep_all": True,
        "points": [(43.9, 87.5, 250)],
    },
    "asia_hubs": {
        "label": "亚太枢纽 (新加坡 / 首尔 / 东京 / 曼谷)",
        "dual_merge": False,
        "keep_all": True,
        "points": [(1.35, 103.99, 250), (37.46, 126.44, 250), (35.55, 139.78, 250), (13.69, 100.75, 250)],
    },
    "mideast_hubs": {
        "label": "中东欧亚枢纽 (迪拜 / 多哈 / 伊斯坦布尔)",
        "dual_merge": False,
        "keep_all": False,  # Keep all China-related + all widebody mainlines
        "points": [(25.25, 55.36, 250), (25.27, 51.61, 250), (41.26, 28.74, 250)],
    },
    "europe_hubs": {
        "label": "欧洲大枢纽 (法兰克福 / 伦敦 / 巴黎)",
        "dual_merge": False,
        "keep_all": False,
        "points": [(50.03, 8.57, 250), (51.47, -0.45, 250), (49.01, 2.55, 250)],
    },
    "americas_oceania": {
        "label": "北美与澳新枢纽 (洛杉矶 / 纽约 / 悉尼)",
        "dual_merge": False,
        "keep_all": False,
        "points": [(33.94, -118.41, 250), (40.64, -73.78, 250), (-33.95, 151.18, 250)],
    },
}

DEFAULT_ZONES = list(RADAR_ZONES.keys())


def is_china_related(callsign: str, registration: str, origin: str = "", dest: str = "") -> bool:
    cs = (callsign or "").upper()
    reg = (registration or "").upper()
    if reg.startswith("B-"):
        return True
    if cs[:3] in CN_CALLSIGN_PREFIXES:
        return True
    if origin in CN_AIRPORTS_PRIORITY or dest in CN_AIRPORTS_PRIORITY:
        return True
    return False


def get_radar_zones_meta() -> list[dict[str, str]]:
    return [{"id": zid, "label": z["label"]} for zid, z in RADAR_ZONES.items()]


def _get_cached_routes(callsigns: list[str], db_path: Path = DB_PATH) -> dict[str, dict[str, Any]]:
    if not callsigns:
        return {}
    cutoff = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat()
    result: dict[str, dict[str, Any]] = {}
    with get_conn(db_path) as conn:
        for i in range(0, len(callsigns), 400):
            chunk = callsigns[i : i + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT * FROM callsign_route_cache WHERE callsign IN ({placeholders}) AND updated_at >= ?",
                [*chunk, cutoff],
            ).fetchall()
            for r in rows:
                result[r["callsign"]] = dict(r)
    return result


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
    max_route_lookups: int = 60,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Sweep China (dual-source merged) + Global hubs, resolve routes via free 630k VRS bulk CSV + adsbdb."""
    cfg = load_settings().get("collector", {})
    timeout = float(cfg.get("request_timeout_seconds", 10))
    retention_days = int(cfg.get("retention_days", 30))
    zone_ids = zones if zones is not None else cfg.get("sweep_zones", DEFAULT_ZONES)
    zone_ids = [z for z in zone_ids if z in RADAR_ZONES]
    if not zone_ids:
        zone_ids = DEFAULT_ZONES

    adsb_lol = AdsbLolProvider()
    adsbdb = AdsbDbProvider()
    vrs_index = VrsBulkRouteIndex()

    # Load 630k free bulk route CSV in background concurrently with radar sweeps
    vrs_task = asyncio.create_task(vrs_index.load(max_age_hours=24, timeout=25.0))

    # 1. Sweep all configured hubs (China zones use dual_merge=True on both adsb.lol + adsb.fi!)
    unique_planes: dict[str, dict[str, Any]] = {}
    plane_zone_keep_all: dict[str, bool] = {}
    zone_counts: dict[str, int] = {z: 0 for z in zone_ids}

    for zid in zone_ids:
        zcfg = RADAR_ZONES[zid]
        dual = bool(zcfg.get("dual_merge", False))
        keep_all = bool(zcfg.get("keep_all", True))
        for lat, lon, dist in zcfg["points"]:
            batch = await adsb_lol.lookup_by_point(lat, lon, dist, timeout=timeout, dual_merge=dual)
            for ac in batch:
                cs = (ac.get("callsign") or "").strip().upper()
                ac_type = (ac.get("aircraft_icao") or "").strip().upper()
                if not cs or not COMMERCIAL_CALLSIGN_RE.match(cs):
                    continue
                if not ac_type or ac_type == "UNKNOWN":
                    continue
                if cs not in unique_planes:
                    unique_planes[cs] = ac
                    plane_zone_keep_all[cs] = keep_all
                    zone_counts[zid] = zone_counts.get(zid, 0) + 1
                elif keep_all:
                    plane_zone_keep_all[cs] = True

    try:
        await vrs_task
    except Exception:
        pass

    # 2. Match routes instantly via 630k VRS CSV -> SQLite cache -> adsbdb fallback (China priority)
    all_callsigns = list(unique_planes.keys())
    cached_routes = _get_cached_routes(all_callsigns, db_path=db_path)

    resolved_routes: dict[str, dict[str, Any]] = {}
    uncached_for_adsbdb: list[str] = []

    for cs, ac in unique_planes.items():
        vrs_hit = vrs_index.lookup(cs)
        if vrs_hit:
            ori, dst = vrs_hit
            resolved_routes[cs] = {
                "flight_no": normalize_flight_no(cs),
                "origin": ori,
                "destination": dst,
                "airline_iata": extract_airline_iata(cs),
                "airline_name": "",
                "found": True,
            }
            continue
        if cs in cached_routes:
            resolved_routes[cs] = cached_routes[cs]
            continue
        # Only query adsbdb for China/Asia flights or widebodies
        if plane_zone_keep_all.get(cs) or ac.get("is_widebody") or is_china_related(cs, ac.get("registration", "")):
            uncached_for_adsbdb.append(cs)

    uncached_for_adsbdb.sort(
        key=lambda cs: (
            0 if is_china_related(cs, unique_planes[cs].get("registration", "")) else 1,
            0 if unique_planes[cs].get("is_widebody") else 1,
        )
    )
    to_lookup = uncached_for_adsbdb[:max_route_lookups]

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
            resolved_routes[r["callsign"]] = r

    # 3. Filter overseas hubs cleanly: keep 100% of China & Asia + all China-connected & widebody global flights
    kept_planes: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for cs, ac in unique_planes.items():
        rt = resolved_routes.get(cs) or {}
        ori = rt.get("origin", "")
        dst = rt.get("destination", "")
        keep = (
            plane_zone_keep_all.get(cs, False)
            or bool(ac.get("is_widebody"))
            or is_china_related(cs, ac.get("registration", ""), ori, dst)
        )
        if keep:
            kept_planes.append((cs, ac, rt))

    # 4. Persist into SQLite
    today_str = date.today().isoformat()
    inserted = 0
    updated = 0
    with_route_count = 0
    sample_saved: list[dict[str, Any]] = []

    with get_conn(db_path) as conn:
        for cs, ac, rt in kept_planes:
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
                "notes": f"双源区域雷达捕获 (高度 {ac.get('alt_baro', '-')} ft, 地速 {ac.get('ground_speed', '-')} kt)",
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
            f"全国+全球双源雷达扫频完成（{len(zone_ids)} 区）：保留真实航班 {len(kept_planes)} 班"
            f"（匹配航线 {with_route_count} 班），入库新增 {inserted} 条 / 更新 {updated} 条。"
        )
        conn.execute(
            """
            INSERT INTO collection_logs (run_at, trigger_type, targets_checked, hits_found, records_saved, summary)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (now, trigger_type, len(zone_ids), len(kept_planes), inserted + updated, summary),
        )

    pruned = prune_old_records(retention_days=retention_days, db_path=db_path)
    if pruned["deleted_flights"] > 0:
        summary += f" 自动清理超 {retention_days} 天旧记录 {pruned['deleted_flights']} 条。"

    return {
        "run_at": now,
        "trigger_type": trigger_type,
        "zones": zone_ids,
        "zone_counts": zone_counts,
        "flights_found": len(kept_planes),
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

    now = now_iso()
    hits_found = 0
    records_saved = 0
    details: list[dict[str, Any]] = []

    probe_results: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for target in targets:
        try:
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
            probe_results.append((target, res))
        except Exception:
            continue

    with get_conn(db_path) as conn:
        for target, res in probe_results:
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
