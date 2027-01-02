"""Airplanes.live via the public ADSB.exposed read-only dataset.

Only process commercial CZ/TV aircraft during a specific, completed airline
leg. Neither a schedule nor an aircraft on another leg can create an event.
Attribution and non-commercial terms: https://github.com/ClickHouse/adsb.exposed
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re

import httpx

from backend import movement_history as history
from backend.aviation_ref import flight_no_to_callsign
from backend.flight_legs import PENDING, distance
import western_feed as west

# Public query endpoint and anonymous website role documented in
# https://clickhouse.com/blog/faa-outage-clickhouse-format-png
ENDPOINT = "https://kvzqttvc2n.eu-west-1.aws.clickhouse-staging.com/"
ROW_LIMIT = 45000
CALLSIGN_BATCH = 120
BJT = west.BJT


class ArchiveLimit(ValueError):
    """A partial track must never look like a unique aircraft."""


def flight_query(legs):
    """Fixed SELECT. Only canonical, numeric airline callsigns can enter the IN list."""
    calls = sorted({flight_no_to_callsign(leg.number) for leg in legs})
    if (not calls or len(calls) > 600 or len({leg.day for leg in legs}) != 1
            or not all(re.fullmatch(r"(CSN|TBA)[0-9]{3,4}", cs) for cs in calls)):
        raise ValueError("Invalid set of aircraft queries")
    numbers = ",".join(f"'{cs}'" for cs in calls)
    start = min(leg.departed for leg in legs).astimezone(timezone.utc)
    end = max(leg.landed for leg in legs).astimezone(timezone.utc)
    return f"""SELECT data_source AS feed, trim(aircraft_flight) AS cs, upper(icao) AS hx,
    r, t, source AS kind, toUInt32(toUnixTimestamp(time)) AS ts,
    round(lat, 5) AS y, round(lon, 5) AS x, altitude AS h, ground_speed AS speed, aircraft_nic AS nic
    FROM planes_mercator
    PREWHERE time >= '{start:%Y-%m-%d %H:%M:%S}' AND time < '{end:%Y-%m-%d %H:%M:%S}'
    AND date BETWEEN '{start:%Y-%m-%d}' AND '{end:%Y-%m-%d}'
    AND data_source = 'airplanes.live' AND trim(aircraft_flight) IN ({numbers})
    WHERE source = 'adsb_icao' AND lat BETWEEN 18 AND 55 AND lon BETWEEN 68 AND 136
    AND altitude BETWEEN 275 AND 49000 AND ground_speed BETWEEN 70 AND 760
    LIMIT {ROW_LIMIT+1} FORMAT JSONEachRow"""


async def fetch(client, legs):
    """One batch. Discard a truncated response rather than hide an aircraft conflict."""
    data = bytearray()
    async with client.stream("POST", ENDPOINT, params={"user": "website"},
                             content=flight_query(legs), follow_redirects=False) as response:
        response.raise_for_status()
        async for block in response.aiter_bytes(65536):
            data.extend(block)
            if len(data) > 10_000_000:
                raise ArchiveLimit("Oversized ADS-B response")
    if data and not data.endswith(b"\n"):
        raise ValueError("Incomplete ADS-B response")
    points = [json.loads(line) for line in data.splitlines() if line]
    if len(points) > ROW_LIMIT:
        raise ArchiveLimit("Truncated ADS-B response")
    if not all(isinstance(p, dict) and isinstance(p.get("cs"), str)
               and type(p.get("ts")) is int for p in points):
        raise ValueError("Invalid or partial ADS-B result")
    return points


def receipts(directory, day, airports, now, *, include_fresh=False):
    """Treat even small timing disagreements as unresolved, retain every original receipt."""
    latest = now if include_fresh else now - timedelta(minutes=5)
    _, saved = history.read_day(directory.parent / "movements", day)
    grouped = defaultdict(set)
    for row in saved:
        grouped[row[:2]].add(row)
    result = []
    for rows in grouped.values():
        if len(rows) != 1:
            continue
        fn, a, b, sched, dep, arr, model, tail = next(iter(rows))
        # A through flight may leave the west. An actual receipt is still
        # required for each segment, including the one outside the region.
        if fn[:2] not in ("CZ", "TV") or tail or a not in airports or b not in airports:
            continue
        leg = west.Leg("airline_" + fn[:2].lower(), fn, a, b,
                       *map(datetime.fromisoformat, (sched, dep, arr)), model)
        if leg.landed <= latest:
            result.append(leg)
    return sorted(result, key=west.receipt)


def unresolved(legs, rows):
    known = {(r["flight_no"], r.get("origin")) for r in rows if r.get("source") != "demo"
             and r.get("status") != PENDING and r.get("destination") and r.get("registration")}
    return [leg for leg in legs if (leg.number, leg.origin) not in known]


def _on_route(p, leg, origin, destination):
    if not all(type(p.get(k)) in (int, float) for k in ("x", "y", "h", "speed", "nic")):
        return False
    if not (18 <= p["y"] <= 55 and 68 <= p["x"] <= 136 and 275 <= p["h"] <= 49000
            and 70 <= p["speed"] <= 760 and 0 <= p["nic"] <= 11):
        return False
    pos = p["y"], p["x"]
    before, after = distance(origin, pos), distance(destination, pos)
    direct = distance(origin, destination)
    # Allow actual terminal routing, but never require a jet to fly >1200 km/h.
    return (before + after <= direct + max(85, direct * .22)
            and before <= 25 + (p["ts"] - leg.departed.timestamp()) / 3
            and after <= 25 + (leg.landed.timestamp() - p["ts"]) / 3)


def _fix(points, leg, tails, positions):
    origin, dest = positions.get(leg.origin), positions.get(leg.destination)
    if not origin or not dest:
        return None
    start, end = leg.departed.timestamp() + 120, leg.landed.timestamp() - 120
    fixes = [p for p in points if start <= p["ts"] <= end]
    if not fixes:
        return None
    identities = {(p["r"], p["hx"], p["t"]) for p in fixes}
    if len(identities) != 1:
        return None
    tail, hx, model = identities.pop()
    ref = tails.get(tail)
    if (not ref or not re.fullmatch(r"B-[0-9][A-Z0-9]{3}", tail)
            or not re.fullmatch(r"[0-9A-F]{6}", hx) or (model, hx) != tuple(ref)):
        return None
    route = sorted((p for p in fixes if _on_route(p, leg, origin, dest)), key=lambda p: p["ts"])
    best = next((p for p in route if p["nic"] >= 5), None)
    if not best:
        # A missing NIC alone says nothing about position quality. A single
        # echo, or the same position repeated with new times, cannot suffice.
        # Require a moving track advancing from departure toward arrival.
        distinct = {(p["y"], p["x"]) for p in route}
        if len(distinct) < 3:
            return None
        first, last = route[0], route[-1]
        dt = last["ts"] - first["ts"]
        x, y = (first["y"], first["x"]), (last["y"], last["x"])
        if (dt < 25 or not 5 <= distance(x, y) <= dt / 3 + 5
                or distance(origin, y) <= distance(origin, x)
                or distance(dest, y) >= distance(dest, x)):
            return None
        best = last
    return best


def match(legs, points, tails, positions, sightings, now):
    """Reject tail conflicts, including ones already on disk, before identification."""
    tracks = defaultdict(list)
    for point in points:
        if point.get("feed") == "airplanes.live" and point.get("kind") == "adsb_icao":
            tracks[point["cs"]].append(point)
    events = []
    for leg in legs:
        cs = flight_no_to_callsign(leg.number)
        fix = _fix(tracks[cs], leg, tails, positions)
        if not fix:
            continue
        when = datetime.fromtimestamp(fix["ts"], BJT)
        sample = dict(registration=fix["r"], icao_hex=fix["hx"], actual_aircraft=fix["t"],
                      callsign=cs, source="airplanes_live", captured_at=when.isoformat())
        combined = {leg.number: [*sightings.get(leg.number, ()), (when, sample)]}
        event = west.identify(leg, combined, tails, now)
        if (event and event.get("registration") == sample["registration"]
                and event.get("radar_captured_at") == sample["captured_at"]):
            event["registration_archive"] = "adsb.exposed"
            events.append(event)
    return events


def _groups(legs, size):
    """Prefer western pairs and keep every stop of one callsign together."""
    by_flight = defaultdict(list)
    for leg in legs:
        by_flight[leg.number].append(leg)

    def rank(number):
        count = max(int(leg.origin in west.WEST) + int(leg.destination in west.WEST)
                    for leg in by_flight[number])
        return -count, number

    numbers = sorted(by_flight, key=rank)
    for offset in range(0, len(numbers), size):
        yield [leg for number in numbers[offset:offset+size] for leg in by_flight[number]]


def _ages(hour):
    """Use spare night hours and reserve some retries even on very busy days."""
    # With new receipts every hour a strict age-zero-first scan never revisits
    # delayed archives. There is still at most one HTTP request per hour.
    if hour in (5, 17):
        return (*range(14, 2, -1), 1, 2, 0)
    if hour % 4 == 1:
        return (1, 2, 0, *range(3, 15))
    return range(15)


def _signature(age, size, legs):
    raw = json.dumps([min(age, 2), size, [west.receipt(leg) for leg in legs]])
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def _next(directory, now, airports, reviewed, current, limits, paused):
    today = now.date()
    for age in _ages(now.hour):
        day = (today - timedelta(days=age)).isoformat()
        path = directory / (day + ".json")
        if age and not path.is_file():
            continue
        legs = receipts(directory, day, airports, now)
        if not legs:
            continue
        size = limits.get(day, CALLSIGN_BATCH)
        stamp = _signature(age, size, legs)
        if reviewed.get(day) == stamp:
            continue  # Avoid reading the full snapshot of a completed date.
        rows = current if not age else json.loads(path.read_bytes())
        groups = list(_groups(unresolved(legs, rows), size))
        delayed = False
        for i, group in enumerate(groups):
            key = day if not i else f"{day}/{i+1}"
            if key in paused:
                delayed = True
                continue
            # When all pending aircraft fit, a new confirmation alone must
            # not invalidate the checkpoint. New receipts and D+1/D+2 do.
            signature = stamp if len(groups) == 1 else _signature(age, size, group)
            if reviewed.get(key) != signature:
                return key, signature, group
        if not delayed:
            reviewed[day] = stamp
    return None


async def review(now, state, directory, current, airports, positions, tails, events):
    """Non-critical hourly batch within the existing cloud job. No account or paid API."""
    track = dict(state.get("airplanes_history") or {})
    state["airplanes_history"] = track
    hour = now.strftime("%Y-%m-%dT%H")
    if (not positions or not airports or not tails or track.get("hour") == hour
            or track.get("retry_at", "") > now.isoformat()):
        return
    track.update(hour=hour, matched=0, requested=0, points=0)
    cutoff = str(now.date() - timedelta(days=14))
    checked = {d: v for d, v in track.get("reviewed", {}).items() if d >= cutoff}
    track["reviewed"] = checked
    try:
        limits = {day: n for day, n in track.get("limits", {}).items()
                  if day >= cutoff and type(n) is int and 1 <= n < CALLSIGN_BATCH}
        paused = {k: until for k, until in track.get("paused", {}).items()
                  if k >= cutoff and until > now.isoformat()}
        track.update(limits=limits, paused=paused)
        job = _next(directory, now, airports, checked, current, limits, paused)
        if not job:
            return
        key, signature, legs = job
        track.update(day=legs[0].day, requested=len(legs))
        async with httpx.AsyncClient(timeout=25, headers={"User-Agent": "AeroPattern/1.0"}) as client:
            points = await fetch(client, legs)
        sightings = west._sightings(directory, legs, current)
        result = match(legs, points, tails, positions, sightings, now)
        events.extend(result)
        checked[key] = signature
        track.update(last_ok=now.isoformat(timespec="seconds"), matched=len(result),
                     points=len(points), failures=0)
        track.pop("retry_at", None)
        track.pop("error", None)
    except ArchiveLimit:
        # Retry smaller batches on later sweeps without a second HTTP call.
        # Keep the old checkpoints. Changed groups have new signatures.
        if limits.get(legs[0].day) == 1:
            paused[key] = (now + timedelta(hours=12)).isoformat(timespec="seconds")
        else:
            limits[legs[0].day] = max(1, len({leg.number for leg in legs}) // 2)
        track.update(error="ArchiveLimit", failures=track.get("failures", 0) + 1)
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError) as exc:
        response = getattr(exc, "response", None)
        code = getattr(response, "status_code", None)
        failures = track.get("failures", 0) + 1
        hours = min(12, 2 ** min(failures - 1, 4))
        if code in (401, 403, 429):
            hours = max(12, hours)
            retry = response.headers.get("Retry-After", "")
            if retry.isdecimal() and len(retry) < 10:
                hours = max(hours, min(168, (int(retry) + 3599) // 3600))
        track.update(error=f"HTTP {code}" if code else type(exc).__name__, failures=failures,
                     retry_at=(now + timedelta(hours=hours)).isoformat(timespec="seconds"))
