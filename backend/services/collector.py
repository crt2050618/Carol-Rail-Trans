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
    SOURCE_PRIORITY,
    get_conn,
    now_iso,
    prune_old_records,
    upsert_aircraft_fleet,
    upsert_flight_record,
)
from backend.services.providers import (
    AdsbDbProvider,
    AdsbLolProvider,
    AirplanesLiveProvider,
    CompositeLiveRadarService,
    OpenSkyChinaProvider,
    Tar1090AircraftIndex,
    VrsBulkRouteIndex,
)

# Commercial airline ICAO callsign pattern (e.g. CCA8288, CES544, CQN2003, SIA857, DLH705)
COMMERCIAL_CALLSIGN_RE = re.compile(r"^[A-Z]{3}\d{1,4}[A-Z]{0,2}$")
# Occasional Chinese IATA-style callsigns broadcast on ADS-B (e.g. CA1501, MU5101, 3U3838)
CN_IATA_CALLSIGN_RE = re.compile(
    r"^(?:CA|MU|CZ|HU|3U|MF|ZH|SC|9C|HO|FM|GS|KN|TV|GJ|EU|JD|NS|PN|DR|AQ|QW|UQ|DZ|BK|KY|RY|GX|GT|8L|A6|G5|GY|JR|Y8|CX|HX|UO|NX|CI|BR|JX)\d{1,4}[A-Z]?$"
)

# Chinese mainland + HK/MO/TW ICAO airline prefixes & airport prefixes for priority filtering
CN_CALLSIGN_PREFIXES = {
    "CCA", "CES", "CSN", "CHH", "CSC", "CSZ", "CXA", "DKH", "CSH", "CDG",
    "UEA", "CQH", "GCR", "CBJ", "CHB", "CUA", "CDC", "KNA", "TBA", "CQN",
    "LKE", "HBH", "OKA", "EPA", "RLH", "FZA", "YZR", "HXA", "CUH", "QDA",
    "JYH", "CGH", "CJX", "OTC", "CBG", "CGN", "CSS", "CYZ", "CPA", "CRK",
    "HKE", "AMU", "AHK", "HGB", "EVA", "CAL", "SJX", "CGZ",
    "CKK", "CAO", "GDC", "LHA", "HTK", "NMG", "JOY", "CCD", "CNM", "BJN", "SNG", "TTW",
}

CN_AIRPORTS_PRIORITY = {
    "PEK", "PKX", "SHA", "PVG", "CAN", "SZX", "CTU", "TFU", "CKG", "KMG",
    "XIY", "HGH", "NKG", "XMN", "WUH", "CSX", "TAO", "CGO", "DLC", "SHE",
    "HRB", "URC", "SYX", "HAK", "TSN", "FOC", "NNG", "KWE", "TYN", "TNA",
    "HFE", "KHN", "WNZ", "NGB", "CZX", "WUX", "CGQ", "LHW", "INC", "XNN",
    "LXA", "HKG", "MFM", "TPE", "KHH", "EHU", "BHY", "XFN", "YNT",
    "SJW", "ZUH", "JJN", "YTY", "NTG", "LJG", "JHG", "KWL", "BAV", "YIW",
    "SWA", "HNY", "DYG", "ZHA", "MIG", "YIH", "LYI", "WEH", "MDG", "NDG",
    "KHG", "KRL", "AKU", "HLD",
}


def is_valid_commercial_callsign(cs: str) -> bool:
    c = (cs or "").strip().upper()
    if not c:
        return False
    return bool(COMMERCIAL_CALLSIGN_RE.match(c) or CN_IATA_CALLSIGN_RE.match(c))


# Comprehensive 20-point China Full-Grid (adsb.fi v3 + global adsb.lol fleet sweep) + Asia + Global Widebody Hubs
RADAR_ZONES: dict[str, dict[str, Any]] = {
    "cn_north": {
        "label": "华北 / 京津冀·呼和浩特",
        "dual_merge": True,
        "keep_all": True,
        "points": [(40.0, 116.5, 250), (40.8, 111.8, 250)],
    },
    "cn_shandong": {
        "label": "山东半岛 / 渤海湾 (青岛/济南/烟台/大连)",
        "dual_merge": True,
        "keep_all": True,
        "points": [(36.5, 120.4, 250)],
    },
    "cn_northwest": {
        "label": "西北核心走廊 (西安/兰州/西宁/银川)",
        "dual_merge": True,
        "keep_all": True,
        "points": [(34.4, 108.9, 250), (36.6, 103.8, 250)],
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
    "cn_fujian": {
        "label": "闽赣走廊 (福州/厦门/南昌/温州)",
        "dual_merge": True,
        "keep_all": True,
        "points": [(26.1, 119.3, 250)],
    },
    "cn_south": {
        "label": "华南 / 粤港澳 (广深港)",
        "dual_merge": True,
        "keep_all": True,
        "points": [(22.8, 113.8, 250)],
    },
    "cn_hainan": {
        "label": "海南 / 北部湾 (海口/三亚/南宁)",
        "dual_merge": True,
        "keep_all": True,
        "points": [(20.0, 110.3, 250)],
    },
    "cn_west": {
        "label": "西南 / 重庆·成都·昆明·贵阳",
        "dual_merge": True,
        "keep_all": True,
        "points": [(29.7, 106.6, 250), (30.6, 104.0, 250), (25.1, 102.9, 250), (26.6, 106.7, 250)],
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
        "points": [(41.8, 123.4, 250), (43.8, 125.3, 250), (45.8, 126.5, 250)],
    },
    "cn_farwest": {
        "label": "新疆与西藏走廊 (乌鲁木齐/拉萨)",
        "dual_merge": True,
        "keep_all": True,
        "points": [(43.9, 87.5, 250), (29.3, 91.0, 250)],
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


def is_china_related(
    callsign: str,
    registration: str,
    origin: str = "",
    dest: str = "",
    icao_hex: str = "",
) -> bool:
    cs = (callsign or "").upper()
    reg = (registration or "").upper()
    hx = (icao_hex or "").upper()
    if reg.startswith("B-"):
        return True
    if len(hx) == 6 and hx.startswith(("78", "79", "7A", "7B", "899")):
        return True
    if cs[:3] in CN_CALLSIGN_PREFIXES or CN_IATA_CALLSIGN_RE.match(cs):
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
    max_route_lookups: int = 120,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Sweep 4 complementary free ADS-B streams (adsb.lol 4-batch CN fleet + adsb.fi v3 20-pt CN grid + OpenSky + Airplanes.live)."""
    cfg = load_settings().get("collector", {})
    timeout = float(cfg.get("request_timeout_seconds", 10))
    retention_days = int(cfg.get("retention_days", 30))
    zone_ids = zones if zones is not None else cfg.get("sweep_zones", DEFAULT_ZONES)
    zone_ids = [z for z in zone_ids if z in RADAR_ZONES]
    if not zone_ids:
        zone_ids = DEFAULT_ZONES

    adsb_lol = AdsbLolProvider()
    adsbdb = AdsbDbProvider()
    opensky = OpenSkyChinaProvider()
    airplanes_live = AirplanesLiveProvider()
    vrs_index = VrsBulkRouteIndex()
    tar1090_index = Tar1090AircraftIndex()

    # Load 630k routes.csv AND 650k tar1090-db aircraft.csv.gz concurrently with all 4 radar streams!
    vrs_task = asyncio.create_task(vrs_index.load(max_age_hours=24, timeout=25.0))
    tar_task = asyncio.create_task(tar1090_index.load(max_age_hours=168, timeout=25.0))

    async def _run_fi_and_hub_sweeps() -> list[tuple[str, bool, list[dict[str, Any]]]]:
        results: list[tuple[str, bool, list[dict[str, Any]]]] = []
        for zid in zone_ids:
            zcfg = RADAR_ZONES[zid]
            keep_all = bool(zcfg.get("keep_all", True))
            is_cn_zone = zid.startswith("cn_")
            for lat, lon, dist in zcfg["points"]:
                if is_cn_zone:
                    # China zones use adsb.fi v3 exclusively so adsb.lol quota goes to the global fleet-type sweep
                    batch = await adsb_lol.lookup_by_point_fi_only(lat, lon, dist, timeout=timeout)
                else:
                    batch = await adsb_lol.lookup_by_point_fi_only(lat, lon, dist, timeout=timeout)
                    if not batch:
                        batch = await adsb_lol.lookup_by_point(lat, lon, dist, timeout=timeout, dual_merge=False)
                results.append((zid, keep_all, batch))
        return results

    lol_fleet_task = asyncio.create_task(adsb_lol.lookup_china_fleet_by_types(timeout=max(timeout, 12.0)))
    opensky_task = asyncio.create_task(opensky.fetch_china_states(timeout=min(timeout, 8.0)))
    al_task = asyncio.create_task(airplanes_live.sweep_china_hubs(timeout=min(timeout, 6.0)))
    fi_hub_task = asyncio.create_task(_run_fi_and_hub_sweeps())

    lol_fleet, opensky_list, al_list, fi_hub_results = await asyncio.gather(
        lol_fleet_task, opensky_task, al_task, fi_hub_task, return_exceptions=True
    )
    if isinstance(lol_fleet, Exception):
        lol_fleet = []
    if isinstance(opensky_list, Exception):
        opensky_list = []
    if isinstance(al_list, Exception):
        al_list = []
    if isinstance(fi_hub_results, Exception):
        fi_hub_results = []

    try:
        await vrs_task
    except Exception:
        pass
    tar_loaded = 0
    try:
        tar_loaded = await tar_task
    except Exception:
        pass

    # Merge all 4 streams with tar1090-db enrichment BEFORE filtering out UNKNOWN aircraft types
    unique_planes: dict[str, dict[str, Any]] = {}
    plane_zone_keep_all: dict[str, bool] = {}
    zone_counts: dict[str, int] = {z: 0 for z in zone_ids}
    source_counts: dict[str, int] = {}

    def _ingest_ac(ac: dict[str, Any], zid: str, keep_all: bool, require_cn: bool = False) -> None:
        tar1090_index.enrich_aircraft(ac)
        cs = (ac.get("callsign") or "").strip().upper()
        ac_type = (ac.get("aircraft_icao") or "").strip().upper()
        if not cs or not is_valid_commercial_callsign(cs):
            return
        if require_cn and not is_china_related(cs, ac.get("registration", ""), icao_hex=ac.get("hex", "")):
            return
        if not ac_type or ac_type == "UNKNOWN":
            return
        src = ac.get("source") or "adsb_lol"
        if cs not in unique_planes:
            unique_planes[cs] = ac
            plane_zone_keep_all[cs] = keep_all
            zone_counts[zid] = zone_counts.get(zid, 0) + 1
            source_counts[src] = source_counts.get(src, 0) + 1
        else:
            existing = unique_planes[cs]
            if keep_all:
                plane_zone_keep_all[cs] = True
            if any(existing.get(k) and ac.get(k) and existing[k] != ac[k]
                   for k in ("hex", "registration", "aircraft_icao")):
                # A second aircraft can already be flying the next leg under this callsign.
                return
            if not existing.get("registration") and ac.get("registration"):
                existing["registration"] = ac["registration"]
            if not existing.get("hex") and ac.get("hex"):
                existing["hex"] = ac["hex"]
            if SOURCE_PRIORITY.get(src, 0) > SOURCE_PRIORITY.get(existing.get("source", ""), 0):
                existing["source"] = src

    for ac in lol_fleet:
        _ingest_ac(ac, "cn_global_fleet", keep_all=True, require_cn=True)
    for zid, keep_all, batch in fi_hub_results:
        for ac in batch:
            _ingest_ac(ac, zid, keep_all=keep_all, require_cn=False)
    for ac in al_list:
        _ingest_ac(ac, "cn_airplanes_live", keep_all=True, require_cn=False)
    for ac in opensky_list:
        _ingest_ac(ac, "cn_opensky", keep_all=True, require_cn=False)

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
        if vrs_index.ambiguous(cs):
            continue
        if cs in cached_routes:
            resolved_routes[cs] = cached_routes[cs]
            continue
        # Only query adsbdb for China/Asia flights or widebodies
        if (
            plane_zone_keep_all.get(cs)
            or ac.get("is_widebody")
            or is_china_related(cs, ac.get("registration", ""), icao_hex=ac.get("hex", ""))
        ):
            uncached_for_adsbdb.append(cs)

    uncached_for_adsbdb.sort(
        key=lambda cs: (
            0 if is_china_related(cs, unique_planes[cs].get("registration", ""), icao_hex=unique_planes[cs].get("hex", "")) else 1,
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
    from global_feed import verified_fallback
    kept_planes: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for cs, ac in unique_planes.items():
        rt = resolved_routes.get(cs) or {}
        ori = rt.get("origin", "")
        dst = rt.get("destination", "")
        keep = (
            plane_zone_keep_all.get(cs, False)
            or bool(ac.get("is_widebody"))
            or is_china_related(cs, ac.get("registration", ""), ori, dst, icao_hex=ac.get("hex", ""))
        )
        if keep:
            if rt and not vrs_index.lookup(cs):
                rt = verified_fallback(ac, rt, vrs_index.positions)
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
            src = ac.get("source") or "adsb_lol"

            if reg:
                upsert_aircraft_fleet(
                    conn,
                    {
                        "registration": reg,
                        "icao_hex": ac.get("hex", ""),
                        "aircraft_icao": ac_code,
                        "airline_iata": airline_iata,
                        "source": src,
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
                "status": "route_pending" if vrs_index.ambiguous(cs) else "active",
                "source": src,
                "confidence": 0.95 if src != "opensky" else 0.85,
                "notes": f"四源雷达捕获[{src}] (高度 {ac.get('alt_baro', '-')} ft, 地速 {ac.get('ground_speed', '-')} kt)",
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
            f"全国四源+全网机型扫频完成（{len(zone_ids)} 区 / tar1090={tar_loaded}）：保留真实航班 {len(kept_planes)} 班"
            f"（匹配航线 {with_route_count} 班），来源分布 {source_counts}，入库新增 {inserted} 条 / 更新 {updated} 条。"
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
        "source_counts": source_counts,
        "tar1090_loaded": tar_loaded,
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
