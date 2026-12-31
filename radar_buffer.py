"""Replay recent airborne observations, independent of Actions schedule delays."""
from __future__ import annotations

import asyncio
import csv
import re
from datetime import datetime, timedelta, timezone

import httpx

from backend.aviation_ref import (extract_airline_iata, get_airline_info,
                                  normalize_aircraft_code, normalize_flight_no)
from backend.services.collector import RADAR_ZONES, is_valid_commercial_callsign
from backend.services.cloud_git import read_rows, save_rows
from backend.flight_legs import EVIDENCE, RADAR, merge_radar_times

URL = "https://aeropattern-radar.cloud-auth-worker.workers.dev"
BJT = timezone(timedelta(hours=8))
AUTO = (EVIDENCE - {"verified_history"}) | RADAR | {"airport_tpe"}


def mainland_airports(path):
    if not path.exists():
        return set()
    with path.open(encoding="utf-8-sig") as stream:
        return {code for r in csv.DictReader(stream) if r["CountryISO2"] == "CN"
                for code in (r["IATA"], r["ICAO"]) if code}


def automatic_counts(rows, airports):
    if not airports:
        return {}
    domestic = international = 0
    for r in rows:
        if (r.get("status") == "route_pending" or r.get("source") not in AUTO or not r.get("origin") or not r.get("destination")
                or r.get("actual_aircraft") in (None, "", "UNKNOWN")):
            continue
        endpoints = int(r["origin"] in airports) + int(r["destination"] in airports)
        domestic += endpoints == 2
        international += endpoints == 1
    return {"mainland_auto_today": domestic + international, "domestic_auto_today": domestic}


async def download(now, previous):
    # Repeat incomplete hours: late KV replication and temporary failures are normal.
    end = int(now.timestamp() // 3600)
    completed = set(previous.get("buffer_complete_hours", [])) & set(range(end - 24, end))
    samples = []
    failures = 0
    empty_since = previous.get("buffer_empty_scan_at", 0)
    probing = (isinstance(empty_since, (int, float))
               and 0 <= now.timestamp() - empty_since < 7200)
    pending = [h for h in range(end, end - 25, -1) if h not in completed]
    sem = asyncio.Semaphore(4)
    async with httpx.AsyncClient(timeout=8) as client:
        async def fetch(hour):
            nonlocal failures
            try:
                async with sem:
                    res = await client.get(f"{URL}/{hour}")
                    res.raise_for_status()
                data = res.json()["samples"]
                slots = set()
                for item in data:
                    at = item["at"] / 1000
                    if not 0 <= now.timestamp() - at <= 86400 or not isinstance(item["rows"], list):
                        continue
                    source = item.get("source", "adsb_lol")
                    if source not in ("adsb_lol", "adsb_fi"):
                        continue
                    samples.append((at, item["rows"], source))
                    slots.add(int(at // 240))
                if len(slots) == 15 and hour < end:
                    completed.add(hour)
            except (httpx.HTTPError, KeyError, ValueError, TypeError):
                failures += 1

        recent = [h for h in pending if h >= end - 1] if probing else pending
        await asyncio.gather(*(fetch(h) for h in recent))
        if probing and (samples or failures):
            await asyncio.gather(*(fetch(h) for h in pending if h not in recent))
            probing = False
    if samples or failures or completed:
        empty_since = 0
    elif not probing:
        empty_since = int(now.timestamp())
    return samples, {"buffer_complete_hours": sorted(completed), "buffer_failed_hours": failures,
                     "buffer_empty_scan_at": empty_since, "buffer_probe": probing,
                     "buffer_hours_requested": len(recent if probing else pending),
                     "buffer_samples_read": len(samples)}


def replay(samples, directory, today, current, vrs, airports, cache):
    """Fill holes only. Never replace a live or manually verified aircraft."""
    days = {today: current}
    known_numbers = {today: {key.partition("|")[0] for key in current}}
    changed = set()
    added = routed = 0
    for ts, rows, source in sorted(samples, key=lambda x: x[0], reverse=True):
        when = datetime.fromtimestamp(ts, BJT)
        day = when.date().isoformat()
        for item in rows:
            if not isinstance(item, list) or len(item) != 4 or not all(isinstance(x, str) for x in item):
                continue
            cs, ac, reg, hx = item
            if (not is_valid_commercial_callsign(cs) or not re.fullmatch("[A-Z0-9]{2,4}", ac)
                    or not re.fullmatch("[0-9a-fA-F]{6}", hx) or not re.fullmatch("[A-Z0-9-]{0,12}", reg)):
                continue
            pending = hasattr(vrs, "ambiguous") and vrs.ambiguous(cs)
            if pending:
                if not airports.intersection(vrs.itinerary(cs) or ()):
                    continue
                origin = dest = ""  # no positions, never use a cached outer route
            else:
                hit = vrs.lookup(cs)
                known = cache.get(cs, {})
                if hit:
                    origin, dest = hit
                    if not origin or not dest or (origin not in airports and dest not in airports):
                        continue
                elif known.get("found") and airports.intersection((known.get("origin"), known.get("destination"))):
                    # This buffer has no coordinates. Retain the aircraft for
                    # matching to a later board, never promote the cache to a leg.
                    origin = dest = ""
                    pending = True
                else:
                    continue
            if day not in days:
                path = directory / f"{day}.json"
                old = read_rows(path.read_bytes(), day) if path.exists() else []
                days[day] = {f"{r['flight_no']}|{r.get('origin', '')}": r for r in old}
                known_numbers[day] = {r["flight_no"] for r in old}
                if len(days[day]) != len(old):
                    raise ValueError("Duplicate snapshot keys")
            records = days[day]
            fn = normalize_flight_no(cs)
            key = f"{fn}|{origin}"
            if key in records and (pending or cs.startswith(("CSN", "TBA"))):
                prior = records[key]
                sample = dict(callsign=cs, flight_date=day, actual_aircraft=normalize_aircraft_code(ac),
                              registration=reg, icao_hex=hx.upper(), source=source,
                              captured_at=when.isoformat(timespec="seconds"))
                combined = merge_radar_times(prior, sample)
                if combined != prior:
                    records[key] = combined
                    changed.add(day)
            if key in records or (pending and fn in known_numbers[day]):
                continue
            unknown = records.get(f"{fn}|")
            if unknown:
                if (unknown.get("status") == "route_pending" or unknown.get("callsign") != cs or unknown.get("source") not in AUTO
                        or unknown.get("destination") not in ("", None, dest)):
                    continue
                records.pop(f"{fn}|")
                records[key] = dict(unknown, origin=origin, destination=dest)
                routed += 1
            else:
                airline = extract_airline_iata(fn)
                records[key] = dict(flight_no=fn, callsign=cs, airline_iata=airline,
                                    airline_name=get_airline_info(airline)["name_zh"],
                                    flight_date=day, origin=origin, destination=dest,
                                    actual_aircraft=normalize_aircraft_code(ac), registration=reg,
                                    icao_hex=hx.upper(), source=source,
                                    captured_at=when.isoformat(timespec="seconds"))
                if pending:
                    records[key]["status"] = "route_pending"
                known_numbers[day].add(fn)
                added += 1
            changed.add(day)
    for day in changed - {today}:
        records = days[day]
        save_rows(directory / f"{day}.json", [records[k] for k in sorted(records)])
    return {"buffer_added": added, "buffer_routes_filled": routed}

# Cover additional gaps between the original 250 NM circles, including the west.
EXTRA_POINTS = [(38.4, 77.5), (41.7, 82.9), (43.9, 93.5), (39.8, 98.3),
                (37.5, 112.6), (47.3, 119.7), (23.3, 108.2), (27.8, 114.9)]


# These four are queried last, so slow feeds cannot displace existing coverage.
# They close gaps along the sampled BPX/YUS, Qinghai, Hexi and Inner Mongolia
# corridors. An empty response is not evidence of a cancellation or a movement.
WESTERN_POINTS = [(30.5, 97.6), (35.0, 98.0), (38.7, 91.6), (42.3, 104.8)]


async def regional_recheck(provider, aircraft, zones, *, on_fix=None, stats=None):
    """Bounded second pass. A failed point must not discard earlier observations."""
    points = [point[:2] for zone in zones if zone.startswith("cn_")
              for point in RADAR_ZONES[zone]["points"]]
    samples = []
    if not points:
        return samples
    deadline = asyncio.get_running_loop().time() + 60
    supplemental = set(WESTERN_POINTS) - set(EXTRA_POINTS + points)
    if stats is not None:
        stats.update(western_points_attempted=0, western_points_with_fixes=0)
    for lat, lon in dict.fromkeys(EXTRA_POINTS + points + WESTERN_POINTS):
        left = deadline - asyncio.get_running_loop().time()
        if left <= 0 or getattr(provider, "fi_paused", False):
            break
        western = (lat, lon) in supplemental
        if western and stats is not None:
            stats["western_points_attempted"] += 1
        try:
            batch = await asyncio.wait_for(provider.lookup_by_point_fi_only(lat, lon, 250, timeout=5), left)
        except (TimeoutError, asyncio.TimeoutError, httpx.HTTPError):
            continue
        rows = []
        has_fix = False
        for ac in batch:
            aircraft.enrich_aircraft(ac)
            altitude, speed, seen = ac.get("alt_baro"), ac.get("ground_speed"), ac.get("seen_sec")
            if not (isinstance(altitude, (int, float)) and altitude > 0
                    and isinstance(speed, (int, float)) and speed > 60
                    and isinstance(seen, (int, float)) and 0 <= seen < 90):
                continue
            if on_fix is not None and on_fix(ac):
                has_fix = True
            if western:
                # Use these extra circles for timed fixes only. A callsign's
                # standing route cannot assign the observed aircraft to a leg.
                continue
            rows.append([ac["callsign"], ac["aircraft_icao"], ac["registration"], ac["hex"]])
        if western and has_fix and stats is not None:
            stats["western_points_with_fixes"] += 1
        if rows:
            samples.append((datetime.now(BJT).timestamp(), rows, "adsb_fi"))
    return samples
