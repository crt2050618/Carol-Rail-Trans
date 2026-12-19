"""24/7 Cloud ADS-B collector for GitHub Actions (0-cost, Beijing-time daily JSON snapshots, 30-day rolling prune).

Dependencies: only `httpx` (fast ~3s install in GitHub Actions).
Outputs clean, diff-friendly daily files under `cloud_data/flights/YYYY-MM-DD.json`.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.aviation_ref import (
    extract_airline_iata,
    get_aircraft_info,
    get_airline_info,
    normalize_flight_no,
)
from backend.services.collector import COMMERCIAL_CALLSIGN_RE, RADAR_ZONES
from backend.services.providers import AdsbDbProvider, AdsbLolProvider, CompositeLiveRadarService

BASE_DIR = Path(__file__).resolve().parent
CLOUD_DIR = BASE_DIR / "cloud_data"
FLIGHTS_DIR = CLOUD_DIR / "flights"
WATCHLIST_PATH = CLOUD_DIR / "watchlist.json"
ROUTE_CACHE_PATH = CLOUD_DIR / "route_cache.json"
STATUS_PATH = CLOUD_DIR / "latest_status.json"

BJT = timezone(timedelta(hours=8))


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _prune_old_daily_files(retention_days: int, today_bjt: datetime) -> list[str]:
    if retention_days <= 0 or not FLIGHTS_DIR.exists():
        return []
    cutoff_str = (today_bjt.date() - timedelta(days=retention_days)).isoformat()
    removed: list[str] = []
    for p in sorted(FLIGHTS_DIR.glob("*.json")):
        if re.match(r"^\d{4}-\d{2}-\d{2}$", p.stem) and p.stem < cutoff_str:
            p.unlink(missing_ok=True)
            removed.append(p.name)
    return removed


async def run_cloud_collection() -> dict[str, Any]:
    CLOUD_DIR.mkdir(parents=True, exist_ok=True)
    FLIGHTS_DIR.mkdir(parents=True, exist_ok=True)

    now_bjt = datetime.now(BJT)
    today_str = now_bjt.date().isoformat()

    cfg = _load_json(
        WATCHLIST_PATH,
        {
            "retention_days": 30,
            "max_route_lookups": 70,
            "zones": ["cn_north", "cn_east", "cn_south", "cn_west", "cn_taiwan", "asia_hubs"],
            "watchlist": [],
        },
    )
    retention_days = int(cfg.get("retention_days", 30))
    max_route_lookups = int(cfg.get("max_route_lookups", 70))
    zone_ids = [z for z in cfg.get("zones", []) if z in RADAR_ZONES]
    watchlist = cfg.get("watchlist", [])

    # Load existing today's records so multiple runs per day merge cleanly (1 canonical row per flight_no + origin)
    daily_path = FLIGHTS_DIR / f"{today_str}.json"
    daily_rows: list[dict[str, Any]] = _load_json(daily_path, [])
    by_key: dict[str, dict[str, Any]] = {}
    for row in daily_rows:
        fn = row.get("flight_no", "")
        ori = row.get("origin", "")
        if fn:
            by_key[f"{fn}|{ori}"] = row

    def _merge_record(rec: dict[str, Any]) -> str:
        fn = normalize_flight_no(rec.get("flight_no", ""))
        if not fn:
            return "skipped"
        ori = (rec.get("origin") or "").upper()
        dst = (rec.get("destination") or "").upper()
        # Upgrade empty-origin entry if we now resolved origin
        key_with_ori = f"{fn}|{ori}"
        key_empty = f"{fn}|"
        existing = by_key.get(key_with_ori)
        if not existing and ori and key_empty in by_key:
            existing = by_key.pop(key_empty)
        if not existing and not ori:
            # Check if we already have this flight with a known origin today
            for k, v in by_key.items():
                if k.startswith(f"{fn}|"):
                    existing = v
                    key_with_ori = k
                    break

        merged = {
            "flight_no": fn,
            "callsign": (rec.get("callsign") or (existing or {}).get("callsign") or "").upper(),
            "airline_iata": (rec.get("airline_iata") or (existing or {}).get("airline_iata") or extract_airline_iata(fn)).upper(),
            "airline_name": rec.get("airline_name") or (existing or {}).get("airline_name") or get_airline_info(extract_airline_iata(fn))["name_zh"],
            "flight_date": today_str,
            "origin": ori or (existing or {}).get("origin", ""),
            "destination": dst or (existing or {}).get("destination", ""),
            "actual_aircraft": rec.get("actual_aircraft") or (existing or {}).get("actual_aircraft") or "UNKNOWN",
            "registration": rec.get("registration") or (existing or {}).get("registration", ""),
            "icao_hex": (rec.get("icao_hex") or (existing or {}).get("icao_hex") or "").upper(),
            "source": "adsb_lol",
            "captured_at": now_bjt.isoformat(timespec="seconds"),
        }
        state = "updated" if existing else "inserted"
        by_key[f"{fn}|{merged['origin']}"] = merged
        return state

    # 1. Watchlist targeted probes (paced automatically inside AdsbLolProvider)
    radar = CompositeLiveRadarService()
    watch_hits = 0
    for item in watchlist:
        try:
            if item.get("watch_type") == "registration":
                res = await radar.probe_registration(item.get("target_value", ""), timeout=10.0)
            else:
                res = await radar.probe_flight(
                    item.get("target_value", ""),
                    callsign_override=item.get("callsign_override", ""),
                    timeout=10.0,
                )
            cand = res.get("record_candidate")
            if res.get("is_airborne") and cand:
                watch_hits += 1
                if res.get("live") and res["live"].get("hex"):
                    cand["icao_hex"] = res["live"]["hex"]
                _merge_record(cand)
        except Exception:
            continue

    # 2. Regional hub sweep (paced safely through AdsbLolProvider lock + adsb.fi fallback)
    adsb_lol = AdsbLolProvider()
    adsbdb = AdsbDbProvider()
    unique_planes: dict[str, dict[str, Any]] = {}
    zone_counts: dict[str, int] = {z: 0 for z in zone_ids}

    for zid in zone_ids:
        for lat, lon, dist in RADAR_ZONES[zid]["points"]:
            batch = await adsb_lol.lookup_by_point(lat, lon, dist, timeout=10.0)
            for ac in batch:
                cs = (ac.get("callsign") or "").strip().upper()
                ac_type = (ac.get("aircraft_icao") or "").strip().upper()
                if not cs or not COMMERCIAL_CALLSIGN_RE.match(cs):
                    continue
                if not ac_type or ac_type == "UNKNOWN":
                    continue
                if cs not in unique_planes:
                    unique_planes[cs] = ac
                    zone_counts[zid] = zone_counts.get(zid, 0) + 1

    # 3. Route cache enrichment (persisted in cloud_data/route_cache.json)
    route_cache: dict[str, dict[str, Any]] = _load_json(ROUTE_CACHE_PATH, {})
    cache_cutoff = (now_bjt.date() - timedelta(days=21)).isoformat()
    route_cache = {
        k: v for k, v in route_cache.items() if isinstance(v, dict) and v.get("updated_at", "") >= cache_cutoff
    }

    uncached = [cs for cs in unique_planes if cs not in route_cache]

    def _prio(cs: str) -> tuple[int, int]:
        ac = unique_planes[cs]
        is_cn = 0 if (
            ac.get("registration", "").startswith("B-")
            or cs[:3] in ("CCA", "CES", "CSN", "CHH", "CSC", "CSZ", "CXA", "DKH", "CSH", "CDG", "CPA", "HKE", "CRK")
        ) else 1
        is_wb = 0 if ac.get("is_widebody") else 1
        return (is_cn, is_wb)

    uncached.sort(key=_prio)
    to_lookup = uncached[:max_route_lookups]

    sem = asyncio.Semaphore(4)

    async def _lookup_rt(cs: str) -> tuple[str, dict[str, Any]]:
        async with sem:
            info = await adsbdb.lookup_callsign_route(cs, timeout=7.0)
            if info:
                return cs, {
                    "flight_no": info.get("flight_no") or normalize_flight_no(cs),
                    "airline_iata": info.get("airline_iata", ""),
                    "airline_name": info.get("airline_name", ""),
                    "origin": info.get("origin", ""),
                    "destination": info.get("destination", ""),
                    "found": True,
                    "updated_at": today_str,
                }
            return cs, {
                "flight_no": normalize_flight_no(cs),
                "found": False,
                "updated_at": today_str,
            }

    if to_lookup:
        rt_results = await asyncio.gather(*[_lookup_rt(cs) for cs in to_lookup], return_exceptions=True)
        for item in rt_results:
            if isinstance(item, tuple):
                cs, val = item
                route_cache[cs] = val

    # 4. Merge regional planes into today's file
    inserted = 0
    updated = 0
    routes_matched = 0
    for cs, ac in unique_planes.items():
        rt = route_cache.get(cs) or {}
        flight_no = rt.get("flight_no") or normalize_flight_no(cs)
        ori = rt.get("origin", "")
        dst = rt.get("destination", "")
        if ori and dst:
            routes_matched += 1
        st = _merge_record({
            "flight_no": flight_no,
            "callsign": cs,
            "airline_iata": rt.get("airline_iata") or extract_airline_iata(flight_no),
            "airline_name": rt.get("airline_name", ""),
            "origin": ori,
            "destination": dst,
            "actual_aircraft": ac["aircraft_icao"],
            "registration": ac.get("registration", ""),
            "icao_hex": ac.get("hex", ""),
        })
        if st == "inserted":
            inserted += 1
        elif st == "updated":
            updated += 1

    # Save sorted daily JSON
    sorted_rows = sorted(by_key.values(), key=lambda r: (r["flight_no"], r.get("origin", "")))
    _save_json(daily_path, sorted_rows)
    _save_json(ROUTE_CACHE_PATH, route_cache)

    removed_files = _prune_old_daily_files(retention_days, now_bjt)
    all_daily_files = sorted(p.name for p in FLIGHTS_DIR.glob("*.json"))

    status = {
        "last_run_bjt": now_bjt.isoformat(timespec="seconds"),
        "today_date": today_str,
        "today_total_flights": len(sorted_rows),
        "this_run_spotted": len(unique_planes),
        "this_run_watchlist_hits": watch_hits,
        "this_run_routes_matched": routes_matched,
        "this_run_inserted": inserted,
        "this_run_updated": updated,
        "zone_counts": zone_counts,
        "days_stored": len(all_daily_files),
        "retention_days": retention_days,
        "removed_old_files": removed_files,
        "route_cache_size": len(route_cache),
    }
    _save_json(STATUS_PATH, status)

    print(
        f"[AeroPattern Cloud] {status['last_run_bjt']} | "
        f"spotted={len(unique_planes)}, watch_hits={watch_hits}, routes={routes_matched}, "
        f"today_total={len(sorted_rows)}, days_stored={len(all_daily_files)}, pruned={len(removed_files)}"
    )
    return status


if __name__ == "__main__":
    asyncio.run(run_cloud_collection())
