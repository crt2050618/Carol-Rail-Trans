"""24/7 Cloud ADS-B collector for GitHub Actions (0-cost, 4-source China full-fleet + 20-pt grid, 630k VRS routes, 650k tar1090-db, 30-day rolling prune).

Dependencies: only `httpx` (fast ~3s install in GitHub Actions).
Outputs compact 1-line-per-flight JSON arrays under `cloud_data/flights/YYYY-MM-DD.json`.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from radar_health import health
import json
from backend.flight_dedupe import deduplicate
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import airport_feed
import global_feed
import live_segments
import movement_feed
import western_equipment
import western_identity
import western_tracks
import western_watch
from backend import cz_context
from backend.flight_legs import PENDING, EVIDENCE, conflicts, global_counts, keep_radar_times, merge_radar_times, remember
import radar_buffer
from backend.services.cloud_git import read_rows
from backend.aviation_ref import (
    extract_airline_iata,
    flight_no_to_callsign,
    get_airline_info,
    legacy_radar_number,
    normalize_flight_no,
    normalize_registration,
)
from backend.database import SOURCE_PRIORITY
from backend.services.collector import (
    DEFAULT_ZONES,
    RADAR_ZONES,
    is_china_related,
    is_valid_commercial_callsign,
)
from backend.services.providers import (
    AdsbDbProvider,
    AdsbLolProvider,
    AirplanesLiveProvider,
    OpenSkyChinaProvider,
    Tar1090AircraftIndex,
    VrsBulkRouteIndex,
)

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


def _save_compact_flight_array(path: Path, rows: list[dict[str, Any]]) -> None:
    """Save valid standard JSON array with 1 compact object per line (small size & clean Git diffs)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("[]\n", encoding="utf-8")
        return
    lines = [json.dumps(r, ensure_ascii=False, separators=(",", ":"), sort_keys=True) for r in rows]
    path.write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf-8")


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


async def _point_sweep(zone_ids, state, seconds=90):
    """Keep completed points if a slow radar grid would starve the airline jobs."""
    out = []
    planned = sum(len(RADAR_ZONES[z]["points"]) for z in zone_ids)

    async def visit():
        async with AdsbLolProvider.cloud_points(state) as radar:
            for zid in zone_ids:
                zone = RADAR_ZONES[zid]
                for lat, lon, dist in zone["points"]:
                    if radar.fi_paused:
                        return
                    batch = await radar.lookup_by_point_fi_only(lat, lon, dist, timeout=10.0)
                    out.append((zid, bool(zone.get("keep_all", True)), batch))

    try:
        await asyncio.wait_for(visit(), timeout=seconds)
    except (TimeoutError, asyncio.TimeoutError):
        pass
    state["adsb_fi_grid_skipped"] = planned - len(out)
    return out


async def _parallel_lookups(calls, lookup, recheck, airport, seconds=70):
    """Run independent sources together, keeping all successes at the deadline.

    The FI grid has its own per-source quota and 60 s recheck deadline. TPE
    can take two 30 s attempts. Slow route hints must not block either one
    or prevent the airline arrivals and registrations from being saved.
    """
    jobs = [asyncio.create_task(recheck), asyncio.create_task(airport)]
    jobs.extend(asyncio.create_task(lookup(cs)) for cs in calls)
    try:
        _, pending = await asyncio.wait(jobs, timeout=seconds)
    finally:
        for job in jobs:
            if not job.done():
                job.cancel()
        points, arrivals, *routes = await asyncio.gather(*jobs, return_exceptions=True)
    if pending:
        print(f"::warning::{len(pending)} optional lookups exceeded the time budget")
    # Cancelled and failed route requests are not negative cache entries.
    return (points if isinstance(points, list) else [],
            arrivals if isinstance(arrivals, list) else [],
            [r for r in routes if isinstance(r, tuple)])


async def run_cloud_collection() -> dict[str, Any]:
    started = asyncio.get_running_loop().time()
    CLOUD_DIR.mkdir(parents=True, exist_ok=True)
    FLIGHTS_DIR.mkdir(parents=True, exist_ok=True)

    now_bjt = datetime.now(BJT)
    today_str = now_bjt.date().isoformat()

    cfg = _load_json(
        WATCHLIST_PATH,
        {
            "retention_days": 30,
            "max_route_lookups": 120,
            "zones": DEFAULT_ZONES,
            "watchlist": [],
        },
    )
    retention_days = int(cfg.get("retention_days", 30))
    max_route_lookups = int(cfg.get("max_route_lookups", 120))
    zone_ids = [z for z in cfg.get("zones", DEFAULT_ZONES) if z in RADAR_ZONES]
    if not zone_ids:
        zone_ids = DEFAULT_ZONES
    watchlist = cfg.get("watchlist", [])

    # Download free 630k+ VRS routes.csv + 650k+ tar1090-db aircraft.csv.gz in parallel with all 4 radar streams
    vrs_index = VrsBulkRouteIndex()
    tar1090_index = Tar1090AircraftIndex()
    vrs_task = asyncio.create_task(vrs_index.load(max_age_hours=12, timeout=30.0))
    tar_task = asyncio.create_task(tar1090_index.load(max_age_hours=168, timeout=30.0))

    # Load existing today's records
    daily_path = FLIGHTS_DIR / f"{today_str}.json"
    daily_rows = read_rows(daily_path.read_bytes(), today_str) if daily_path.exists() else []
    previous = _load_json(STATUS_PATH, {})
    buffer_task = asyncio.create_task(radar_buffer.download(now_bjt, previous))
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

        ambiguous = vrs_index.ambiguous(rec.get("callsign", ""))
        if ambiguous:
            ori = dst = ""
        key_with_ori = f"{fn}|{ori}"
        existing = by_key.get(key_with_ori)
        if (existing and existing.get("source") == "airport_hyn" and not existing.get("registration")
                and rec.get("registration") and dst == existing["destination"]
                and rec.get("callsign") == existing["callsign"] and rec.get("actual_aircraft") == existing["actual_aircraft"]):
            by_key[key_with_ori] = dict(existing, registration=rec["registration"], icao_hex=rec.get("icao_hex", ""),
                                        registration_source=rec.get("source"))
            return "updated"
        # Never let a sighting without a leg update an arbitrary segment.
        if existing and (existing.get("source") in EVIDENCE or existing.get("capture_method") == "global" or
                         (existing.get("status") == PENDING and not ambiguous)):
            return "skipped"

        merged_ori = ori or (existing or {}).get("origin", "")
        merged_dst = dst or (existing or {}).get("destination", "")
        aiata = (rec.get("airline_iata") or (existing or {}).get("airline_iata") or extract_airline_iata(fn)).upper()

        incoming_src = (rec.get("source") or "adsb_lol").strip()
        existing_src = (existing or {}).get("source") or ""
        chosen_src = incoming_src if SOURCE_PRIORITY.get(incoming_src, 0) >= SOURCE_PRIORITY.get(existing_src, 0) else existing_src

        if existing and chosen_src != incoming_src:
            sighting = dict(rec, flight_date=today_str, captured_at=now_bjt.isoformat(timespec="seconds"))
            by_key[f"{fn}|{merged_ori}"] = merge_radar_times(
                dict(existing, origin=merged_ori, destination=existing.get("destination") or dst), sighting)
            return "updated"

        different = existing and conflicts(existing, rec)
        same = existing if existing and not different else {}
        if (same and keep_radar_times(same.get("callsign"), same.get("registration"), ambiguous)
                and same.get("registration") and same.get("icao_hex")
                and not all(rec.get(k) for k in ("registration", "icao_hex", "callsign"))):
            # An anonymous response must not renew the last known tail's time.
            return "skipped"
        merged = {
            "flight_no": fn,
            "callsign": (rec.get("callsign") or (existing or {}).get("callsign") or "").upper(),
            "airline_iata": aiata,
            "airline_name": rec.get("airline_name") or (existing or {}).get("airline_name") or get_airline_info(aiata)["name_zh"],
            "flight_date": today_str,
            "origin": merged_ori,
            "destination": merged_dst,
            "actual_aircraft": rec.get("actual_aircraft") or (existing or {}).get("actual_aircraft") or "UNKNOWN",
            "registration": rec.get("registration") or same.get("registration", ""),
            "icao_hex": (rec.get("icao_hex") or same.get("icao_hex") or "").upper(),
            "source": chosen_src or "adsb_lol",
            "captured_at": now_bjt.isoformat(timespec="seconds"),
        }
        if ambiguous:
            merged["status"] = PENDING
        if different:
            merged = remember(merged, existing)
        elif same.get("prior_observations"):
            merged["prior_observations"] = same["prior_observations"]
        if same and rec.get("registration") and rec.get("icao_hex") and rec.get("callsign"):
            merged = merge_radar_times(merged, same)
        st = "updated" if existing else "inserted"
        by_key[f"{fn}|{merged_ori}"] = merged
        return st

    # Match watch targets against all four feeds in memory. Avoid spending
    # a second set of API requests on aircraft already in the type sweeps.
    watch_calls, watch_regs, targets = set(), set(), set()
    for item in watchlist:
        value = item.get("target_value", "")
        if item.get("watch_type") == "registration":
            watch_regs.add(normalize_registration(value))
        elif value:
            watch_calls.update(((item.get("callsign_override") or flight_no_to_callsign(value)).upper(),
                                normalize_flight_no(value)))
    watch_regs.discard("")

    # 2. 4-source complementary sweep:
    #    - adsb.lol three batches shared between domestic and international coverage
    #    - adsb.fi v3 20-point China full grid + global widebody hubs
    #    - OpenSky Network China bounding box (best-effort)
    #    - Airplanes.live 8 China hubs (best-effort, instant circuit-breaker on 403/429)
    adsb_lol = AdsbLolProvider(cloud=True)
    adsb_lol.retry_at = previous.get("adsb_lol_retry_at", 0)
    adsbdb = AdsbDbProvider()
    opensky = OpenSkyChinaProvider()
    airplanes_live = AirplanesLiveProvider()

    fi_state = {"adsb_fi_retry_at": previous.get("adsb_fi_retry_at", 0)}

    lol_fleet, opensky_list, al_list, fi_hub_results = await asyncio.gather(
        adsb_lol.lookup_china_fleet_by_types(timeout=14.0),
        opensky.fetch_china_states(timeout=8.0),
        airplanes_live.sweep_china_hubs(timeout=6.0),
        _point_sweep(zone_ids, fi_state),
        return_exceptions=True,
    )
    if isinstance(lol_fleet, Exception):
        lol_fleet = []
    if isinstance(opensky_list, Exception):
        opensky_list = []
    if isinstance(al_list, Exception):
        al_list = []
    if isinstance(fi_hub_results, Exception):
        fi_hub_results = []

    vrs_loaded_count = 0
    try:
        vrs_loaded_count = await vrs_task
    except Exception:
        pass
    tar_loaded_count = 0
    try:
        tar_loaded_count = await tar_task
    except Exception:
        pass

    airports = radar_buffer.mainland_airports(vrs_index.cache_dir / "airports.csv")
    movement_task = asyncio.create_task(movement_feed.fetch_batch(
        now_bjt, previous, airports, vrs_index, tar1090_index.aircraft, FLIGHTS_DIR))
    unique_planes: dict[str, dict[str, Any]] = {}
    stopover_samples = []
    plane_keep_all: dict[str, bool] = {}
    zone_counts: dict[str, int] = {z: 0 for z in zone_ids}
    source_counts: dict[str, int] = {}

    western_samples = []

    def _record_fix(ac):
        # Keep the original fields together, before cross-provider deduplication.
        cs = ac.get("callsign") or ""
        if not cs or ac.get("source") not in live_segments.PROVIDERS:
            return False
        if len(vrs_index.itinerary(cs) or ()) >= 3:
            stopover_samples.append(ac.copy())
        sample = live_segments.timed_western_sample(ac, tar1090_index.aircraft, now_bjt)
        if sample:
            western_samples.append(sample)
        return bool(sample)

    def _ingest_ac(ac: dict[str, Any], zid: str, keep_all: bool, require_cn: bool = False) -> None:
        tar1090_index.enrich_aircraft(ac)
        cs = (ac.get("callsign") or "").strip().upper()
        ac_type = (ac.get("aircraft_icao") or "").strip().upper()
        if not cs or not is_valid_commercial_callsign(cs):
            return
        if cs in watch_calls or ac.get("registration") in watch_regs:
            require_cn, keep_all = False, True
            targets.add(cs)
        if require_cn and not is_china_related(cs, ac.get("registration", ""), icao_hex=ac.get("hex", "")):
            # Foreign airlines can also be flying into or out of a mainland airport.
            hit = vrs_index.itinerary(cs)
            if not hit or not airports.intersection(hit):
                return
        if not ac_type or ac_type == "UNKNOWN":
            return
        src = ac.get("source") or "adsb_lol"
        _record_fix(ac)
        if cs not in unique_planes:
            unique_planes[cs] = ac
            plane_keep_all[cs] = keep_all
            zone_counts[zid] = zone_counts.get(zid, 0) + 1
            source_counts[src] = source_counts.get(src, 0) + 1
        else:
            existing = unique_planes[cs]
            if keep_all:
                plane_keep_all[cs] = True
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
    watch_hits = len(targets.intersection(unique_planes))

    # 3. Backfill any existing missing routes in today's file using 630k VRS routes.csv!
    backfilled = 0
    for k in list(by_key.keys()):
        row = by_key[k]
        if row.get("status") == PENDING:
            continue
        if not row.get("origin") or not row.get("destination"):
            hit = vrs_index.lookup(row.get("callsign", ""))
            if hit:
                ori, dst = hit
                target = f"{normalize_flight_no(row.get('callsign') or row['flight_no'])}|{ori}"
                if target != k and target in by_key:
                    continue
                by_key.pop(k, None)
                row["origin"] = ori
                row["destination"] = dst
                # Re-normalize flight_no with newly expanded Chinese airline table
                row["flight_no"] = normalize_flight_no(row.get("callsign") or row["flight_no"])
                aiata = extract_airline_iata(row["flight_no"])
                row["airline_iata"] = aiata
                row["airline_name"] = get_airline_info(aiata)["name_zh"]
                by_key[f"{row['flight_no']}|{ori}"] = row
                backfilled += 1

    # 4. Resolve routes for newly spotted planes: VRS bulk CSV -> route_cache.json -> adsbdb fallback
    route_cache: dict[str, dict[str, Any]] = _load_json(ROUTE_CACHE_PATH, {})
    cache_cutoff = (now_bjt.date() - timedelta(days=21)).isoformat()
    route_cache = {
        k: v for k, v in route_cache.items() if isinstance(v, dict) and v.get("updated_at", "") >= cache_cutoff
    }

    resolved_routes: dict[str, dict[str, Any]] = {}
    uncached: list[str] = []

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
        if cs in route_cache and (route_cache[cs].get("found")
                                  or route_cache[cs].get("updated_at") == today_str):
            resolved_routes[cs] = route_cache[cs]
            continue
        if plane_keep_all.get(cs) or ac.get("is_widebody") or is_china_related(cs, ac.get("registration", ""), icao_hex=ac.get("hex", "")):
            uncached.append(cs)

    uncached.sort(
        key=lambda cs: (
            0 if is_china_related(cs, unique_planes[cs].get("registration", ""), icao_hex=unique_planes[cs].get("hex", "")) else 1,
            0 if unique_planes[cs].get("is_widebody") else 1,
        )
    )
    to_lookup = uncached[:max_route_lookups]

    sem = asyncio.Semaphore(5)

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
            return cs, {"flight_no": normalize_flight_no(cs), "found": False, "updated_at": today_str}

    async def _recheck():
        if not airports or not vrs_loaded_count:
            return []
        async with AdsbLolProvider.cloud_points(fi_state) as points:
            return await radar_buffer.regional_recheck(points, tar1090_index, zone_ids,
                                                        on_fix=_record_fix, stats=fi_state)

    checks, airport_rows, rt_results = await _parallel_lookups(
        to_lookup, _lookup_rt, _recheck(), airport_feed.fetch(now_bjt, airports))
    for cs, val in rt_results:
        route_cache[cs] = val
        resolved_routes[cs] = val

    # 5. Merge kept flights (100% of China + Asia + all China-connected & widebody global flights)
    inserted = 0
    updated = 0
    kept_count = 0
    routes_matched = 0

    for cs, ac in unique_planes.items():
        rt = resolved_routes.get(cs) or {}
        ori = rt.get("origin", "")
        dst = rt.get("destination", "")
        keep = (
            plane_keep_all.get(cs, False)
            or bool(ac.get("is_widebody"))
            or is_china_related(cs, ac.get("registration", ""), ori, dst, icao_hex=ac.get("hex", ""))
        )
        if not keep:
            continue
        kept_count += 1
        if rt and not vrs_index.lookup(cs):
            # Keep the aircraft observation even when the cached route is stale.
            rt = global_feed.verified_fallback(ac, rt, vrs_index.positions)
            ori, dst = rt.get("origin", ""), rt.get("destination", "")
        if ori and dst:
            routes_matched += 1
        flight_no = rt.get("flight_no") or normalize_flight_no(cs)
        corrected = legacy_radar_number(flight_no, cs, ac.get("source") or "adsb_lol", ac.get("registration"))
        if corrected:
            flight_no = corrected
            rt = dict(rt, airline_iata=corrected[:2], airline_name=get_airline_info(corrected[:2])["name_zh"])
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
            "source": ac.get("source") or "adsb_lol",
        })
        if st == "inserted":
            inserted += 1
        elif st == "updated":
            updated += 1

    samples, buffer_stats = await buffer_task
    if not airports or not vrs_loaded_count:
        buffer_stats["buffer_complete_hours"] = []
    else:
        buffer_stats.update(radar_buffer.replay(samples, FLIGHTS_DIR, today_str, by_key,
                                                vrs_index, airports, route_cache))
        # The next day's collector handles observations crossing the BJT date boundary.
        checks = [s for s in checks if datetime.fromtimestamp(s[0], BJT).date() == now_bjt.date()]
        extra = radar_buffer.replay(checks, FLIGHTS_DIR, today_str, by_key, vrs_index, airports, route_cache)
        buffer_stats["regional_recheck_added"] = extra["buffer_added"]
        buffer_stats["regional_recheck_hits"] = len(checks)
    buffer_stats["western_timed_updates"] = live_segments.preserve_western_samples(by_key, western_samples)
    print(f"[Radar buffer] samples={len(samples)}, added={buffer_stats.get('buffer_added')}, "
          f"failed_hours={buffer_stats['buffer_failed_hours']}")
    airport_added = airport_feed.fill(by_key, airport_rows)
    buffer_stats.update(tpe_completed=len(airport_rows), tpe_added=airport_added)
    try:
        batch = await movement_task
    except Exception as exc:
        print(f"::warning::Movement boards unavailable: {type(exc).__name__}")
        batch = ([], [], previous.get("movement_feed", {}))
    review = movement_feed.track_arrivals(now_bjt, previous, FLIGHTS_DIR, batch, airports,
                                          tar1090_index.aircraft, retention_days)
    try:
        await asyncio.wait_for(western_tracks.review(
            now_bjt, review, FLIGHTS_DIR, list(by_key.values()), airports, vrs_index.positions,
            movement_feed.tail_index(tar1090_index.aircraft), batch[0]), timeout=40)
    except Exception as exc:
        # No third-party outage may prevent a radar or airline update.
        review.setdefault("airplanes_history", {})["error"] = type(exc).__name__
    # Optional, isolated context only. An unreadable file must not suppress an arrival.
    review.pop("cz_context_error", None)
    try:
        codes = batch[2].get("airline_cz", {}).pop("cz_codes", ())
        cz_context.store(FLIGHTS_DIR.parent / cz_context.FOLDER, codes, batch[0],
                         now_bjt, retention_days)
    except Exception as exc:
        review["cz_context_error"] = type(exc).__name__
    # Leave time to reconcile and publish under the 255-second CI timeout.
    if asyncio.get_running_loop().time() - started < 202 and not review.get("cz_context_error"):
        try:
            await asyncio.wait_for(western_equipment.review(
                now_bjt, review, FLIGHTS_DIR, list(by_key.values()), airports, batch[0],
                retention_days), timeout=16)
        except Exception as exc:
            review.setdefault("equipment_history", {})["error"] = type(exc).__name__
    if asyncio.get_running_loop().time() - started < 192 and not review.get("cz_context_error"):
        try:
            await asyncio.wait_for(western_identity.review(
                now_bjt, review, FLIGHTS_DIR, list(by_key.values()), airports,
                movement_feed.tail_index(tar1090_index.aircraft), batch[0], retention_days,
                feeds=batch[2]), timeout=20)
        except Exception as exc:
            # A lookup or an invalid checkpoint cannot suppress airline arrivals.
            review["airframe_history"] = {
                **(review.get("airframe_history") if isinstance(review.get("airframe_history"), dict) else {}),
                "error": type(exc).__name__,
                "retry_at": (now_bjt + timedelta(hours=1)).isoformat(timespec="seconds"),
            }
    reconciled, movements = movement_feed.reconcile(
        now_bjt, FLIGHTS_DIR, list(by_key.values()), vrs_index, batch, retention_days)
    print("[Movements]", {k: (s.get("checked"), s.get("written"), s.get("error")) for k, s in movements.items()})
    prior_date = (now_bjt - timedelta(days=1)).date().isoformat()
    yesterday = _load_json(FLIGHTS_DIR / f"{prior_date}.json", []) if now_bjt.hour < 20 else []
    try:
        reconciled, segments = live_segments.supplement(
            stopover_samples, reconciled, yesterday, vrs_index, airports, tar1090_index.aircraft,
            now_bjt, previous.get("live_segments"))
        inserted += segments["added"]
        routes_matched += segments["added"]
        print("[Stopovers]", segments["added"], "new,", len(segments["checkpoints"]), "waiting")
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError, OSError) as exc:
        segments = {"error": type(exc).__name__, "added": 0}
        print(f"::warning::Live stopovers unavailable: {type(exc).__name__}")
    # This optional pass must not block or replace existing mainland results.
    try:
        extra_rows, world = global_feed.supplement(lol_fleet, reconciled, yesterday, vrs_index,
                                                    airports, tar1090_index.aircraft, now_bjt)
        reconciled.extend(extra_rows)
        inserted += len(extra_rows)
        kept_count += len(extra_rows)
        routes_matched += len(extra_rows)
        zone_counts["global"] = len(extra_rows)
        source_counts["adsb_lol"] = source_counts.get("adsb_lol", 0) + len(extra_rows)
        print("[Global]", world)
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError) as exc:
        world = {"error": type(exc).__name__, "added": 0}
        print(f"::warning::Global route matching unavailable: {type(exc).__name__}")
    sorted_rows = sorted(deduplicate(reconciled), key=lambda r: (r["flight_no"], r.get("origin", "")))
    world.update(global_counts(sorted_rows))
    today_with_route = sum(1 for r in sorted_rows if r.get("status") != PENDING
                           and r.get("origin") and r.get("destination"))
    china_flights_today = sum(
        1
        for r in sorted_rows
        if is_china_related(
            r.get("callsign", ""),
            r.get("registration", ""),
            r.get("origin", ""),
            r.get("destination", ""),
            icao_hex=r.get("icao_hex", ""),
        )
    )
    if not (kept_count or watch_hits or buffer_stats.get("regional_recheck_hits") or airport_added
            or buffer_stats.get("buffer_added") or any(v.get("written") for v in movements.values())):
        raise RuntimeError("No live aircraft or recovered flights. Retaining previous snapshot timestamp.")
    _save_compact_flight_array(daily_path, sorted_rows)
    _save_json(ROUTE_CACHE_PATH, route_cache)

    removed_files = _prune_old_daily_files(retention_days, now_bjt)
    all_daily_files = sorted(p.name for p in FLIGHTS_DIR.glob("*.json"))

    status = {
        **buffer_stats,
        **fi_state,
        **radar_buffer.automatic_counts(sorted_rows, airports),
        "movement_feed": movements,
        "movement_review": review,
        "global_feed": world,
        "live_segments": segments,
        "adsb_lol_requests": adsb_lol.lol_requests,
        "adsb_lol_retry_at": adsb_lol.retry_at if adsb_lol.retry_at > now_bjt.timestamp() else 0,
        "pending_route_observations": sum(r.get("status") == PENDING for r in sorted_rows),
        "trigger": os.environ.get("GITHUB_EVENT_NAME", "local"),
        "last_run_bjt": now_bjt.isoformat(timespec="seconds"),
        "today_date": today_str,
        "today_total_flights": len(sorted_rows),
        "china_flights_today": china_flights_today,
        "today_with_route": today_with_route,
        "today_route_pct": round(today_with_route * 100.0 / max(1, len(sorted_rows)), 1),
        "vrs_routes_loaded": vrs_loaded_count,
        "tar1090_loaded": tar_loaded_count,
        "backfilled_routes": backfilled,
        "this_run_spotted": kept_count,
        "this_run_watchlist_hits": watch_hits,
        "this_run_routes_matched": routes_matched,
        "this_run_inserted": inserted,
        "this_run_updated": updated,
        "source_counts": source_counts,
        "zone_counts": zone_counts,
        "days_stored": len(all_daily_files),
        "retention_days": retention_days,
        "removed_old_files": removed_files,
        "route_cache_size": len(route_cache),
    }
    received = Counter(adsb_lol=0, adsb_fi=0, opensky=0, airplanes_live=0)
    for batch in [lol_fleet, opensky_list, al_list, *(b for _, _, b in fi_hub_results)]:
        received.update(ac["source"] for ac in batch if ac.get("source") in received)
    received.update(airport_tpe=len(airport_rows), buffer=len(samples))
    status["radar_health"] = health(now_bjt, previous, received, sorted_rows, buffer_stats,
                                    _load_json(CLOUD_DIR / "coverage.json", {}))
    if fi_state.get("adsb_fi_grid_skipped"):
        status["radar_health"]["alerts"].append(f"adsb_fi: {fi_state['adsb_fi_grid_skipped']} points skipped")
    for source, state in movements.items():
        if state.get("failures", 0) >= 3:
            status["radar_health"]["alerts"].append(f"{source} unavailable: {state.get('error')}")
    if review.get("error"):
        status["radar_health"]["alerts"].append(f"movement review unavailable: {review['error']}")
    history_error = review.get("airplanes_history", {}).get("error")
    if history_error:
        status["radar_health"]["alerts"].append(f"western aircraft history unavailable: {history_error}")
    equipment_error = review.get("equipment_history", {}).get("error")
    if equipment_error:
        status["radar_health"]["alerts"].append(f"optional equipment check unavailable: {equipment_error}")
    identity_error = review.get("airframe_history", {}).get("error")
    if identity_error:
        status["radar_health"]["alerts"].append(f"optional aircraft identity check unavailable: {identity_error}")
    for alert in status["radar_health"]["alerts"]:
        print(f"::warning::{alert}")
    western_watch.update_overview(status, FLIGHTS_DIR, now_bjt.date().isoformat(), sorted_rows)
    _save_json(STATUS_PATH, status)

    print(
        f"[AeroPattern Cloud] {status['last_run_bjt']} | "
        f"vrs={vrs_loaded_count}, tar1090={tar_loaded_count}, sources={source_counts}, "
        f"kept={kept_count}, routes={routes_matched}, china_today={china_flights_today}, "
        f"today_total={len(sorted_rows)} ({status['today_route_pct']}% routed), days={len(all_daily_files)}"
    )
    return status


if __name__ == "__main__":
    asyncio.run(run_cloud_collection())
