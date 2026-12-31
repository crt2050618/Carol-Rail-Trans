"""Optional context for CZ arrivals. Never turn a layout code into an aircraft.

A row contains number, airports, scheduled departure, actual takeoff and
landing, and the airline's own code. A longer row carries an independent
in-flight observation. Neither row type is imported into flight_records.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
import json
from pathlib import Path
import re

from backend import movement_history as history
from backend.aviation_ref import AIRCRAFT_TYPES
from backend.flight_legs import RADAR

FOLDER = "cz_fleet"
CODES = frozenset({"732", "736", "73P", "73E", "73X", "327", "32Q"})
MIN_LEGS, MIN_TAILS, MIN_DAYS = 25, 8, 4
SOURCES = RADAR | {"adsb_trace", "radar_segment"}


def valid(day, row):
    try:
        if (not isinstance(row, (tuple, list)) or len(row) not in (7, 12)
                or not all(isinstance(v, str) for v in row)
                or not re.fullmatch(r"CZ[0-9]{3,4}", row[0]) or row[6] not in CODES
                or not history.valid(day, [*row[:6], "", ""])):
            return False
        if len(row) == 7:
            return True
        reg, model, hx, stamp, source = row[7:]
        seen = datetime.fromisoformat(stamp)
        margin = timedelta(minutes=2)
        return bool(source in SOURCES and re.fullmatch(r"B-[0-9][0-9A-Z]{3}", reg)
                    and model in AIRCRAFT_TYPES
                    and re.fullmatch(r"[0-9A-F]{6}", hx)
                    and seen.tzinfo is not None
                    and datetime.fromisoformat(row[4]) + margin <= seen
                    <= datetime.fromisoformat(row[5]) - margin)
    except (TypeError, ValueError, OverflowError):
        return False


def decode(content, day):
    obj = json.loads(content)
    if (not isinstance(obj, dict) or set(obj) != {"day", "source", "observations"}
            or obj["day"] != day or str(date.fromisoformat(day)) != day
            or obj["source"] != "airline_cz" or not isinstance(obj["observations"], list)
            or not all(valid(day, item) for item in obj["observations"])):
        raise ValueError("Invalid CZ observations")
    return {tuple(v) for v in obj["observations"]}


def write(directory, day, rows):
    from backend.services.cloud_git import write_snapshot

    if str(date.fromisoformat(day)) != day or not all(valid(day, r) for r in rows):
        raise ValueError("Invalid CZ observations")
    header = json.dumps({"day": day, "source": "airline_cz"})
    lines = [json.dumps(r, separators=(",", ":")) for r in sorted(rows)]
    directory.mkdir(parents=True, exist_ok=True)
    write_snapshot(directory / (day + ".json"), header[:-1] + ', "observations": [\n'
                   + ",\n".join(lines) + "\n]}\n")


def _flight(r):
    return (r.get("flight_no"), r.get("origin"), r.get("destination"),
            r.get("dep_date_actual"), r.get("dep_time_actual"),
            r.get("arr_date_actual"), r.get("arr_time_actual"))


def store(directory, codes, events, now, retention=30):
    """Add immutable observations, including later independent archive matches."""
    first = str(now.date() - timedelta(days=retention)) if retention > 0 else ""
    last = str(now.date())
    additions, signals = defaultdict(set), defaultdict(list)
    for row in codes:
        if (not isinstance(row, (list, tuple)) or len(row) != 7
                or not isinstance(row[3], str)):
            continue
        day = row[3][:10]
        if (first <= day <= last and valid(day, row)
                and datetime.fromisoformat(row[5]) <= now):
            additions[day].add(tuple(row))
    for r in events:
        if (r.get("source") == "airline_cz" and r.get("status") == "landed"
                and r.get("registration_source") in SOURCES
                and r.get("model_source") in {"tar1090", "airframe_reference"}
                and r.get("radar_captured_at") and isinstance(r.get("flight_date"), str)
                and first <= r["flight_date"] <= last):
            signals[r["flight_date"]].append(r)

    for day in sorted(additions.keys() | signals.keys()):
        if str(date.fromisoformat(day)) != day:
            continue
        path = directory / (day + ".json")
        before = decode(path.read_bytes(), day) if path.exists() else set()
        merged = before | additions[day]
        if signals[day] and merged:
            by_flight = defaultdict(set)
            for row in merged:
                fn, a, b, _, off, on = row[:6]
                by_flight[(fn, a, b, off[:10], off[11:16], on[:10], on[11:16])].add(row[:7])
            for r in signals[day]:
                choices = by_flight.get(_flight(r), ())
                if len(choices) != 1:
                    continue
                anchored = (*next(iter(choices)), r.get("registration"), r.get("actual_aircraft"),
                            r.get("icao_hex"), r["radar_captured_at"], r["registration_source"])
                if valid(day, anchored):
                    merged.add(anchored)
        if merged != before:
            write(directory, day, merged)
    if first:
        for file in directory.glob("????-??-??.json"):
            if re.fullmatch(r"\d{4}-\d\d-\d\d", file.stem) and file.stem < first:
                file.unlink()


@lru_cache(maxsize=64)
def _day_cache(path, modified_ns, size):
    """Invalidate on the desktop sync mirror's next checkout."""
    return frozenset(decode(path.read_bytes(), path.stem))


def _samples(roots, start, end):
    grouped = defaultdict(set)
    for root in roots:
        for path in (Path(root) / FOLDER).glob("????-??-??.json"):
            if start <= path.stem <= end:
                stat = path.stat()
                for row in _day_cache(path, stat.st_mtime_ns, stat.st_size):
                    grouped[(path.stem, row[0], row[1])].add(row)
    for (day, _, _), rows in grouped.items():
        # A conflicting receipt, fleet code or identity cannot be a reference.
        if len({v[:7] for v in rows}) != 1:
            continue
        ids = {v[7:10] for v in rows if len(v) == 12}
        if len(ids) <= 1:
            yield day, next(iter(rows))[:7], next(iter(ids), None)


def context(roots, pending, today):
    """Return separately labelled, unanimous nearby samples for waiting legs only."""
    targets = {(fn, *row) for fn, items in pending.items() if fn.startswith("CZ") for row in items}
    if not targets:
        return {}
    start = str(date.fromisoformat(min(v[1] for v in targets)) - timedelta(days=7))
    samples, requested = defaultdict(list), {}
    try:
        for day, row, identity in _samples(roots, start, today):
            if identity:
                samples[row[6]].append((date.fromisoformat(day), row[0], *identity))
            elif (row[0], *history.compact(day, row[:6])) in targets:
                requested[(row[0], day, row[1], row[2])] = row[6]
    except (OSError, TypeError, ValueError, OverflowError):
        # An unreadable optional file must never hide a real arrival.
        return {}
    stats, result = {}, {}
    for key, code in requested.items():
        day = date.fromisoformat(key[1])
        if (day, code) not in stats:
            nearby = [v for v in samples[code] if abs((v[0] - day).days) <= 7]
            types = {v[3] for v in nearby}
            tails = {v[2] for v in nearby}
            # Registration and Mode S address must be one-to-one throughout the sample.
            identities = {(v[2], v[4]) for v in nearby}
            if (len(nearby) >= MIN_LEGS and len(tails) >= MIN_TAILS and len(types) == 1
                    and len({v[0] for v in nearby}) >= MIN_DAYS
                    and len({v[1] for v in nearby}) >= 5
                    and len({v[4] for v in nearby}) == len(tails) == len(identities)):
                stats[day, code] = [code, next(iter(types)), len(nearby), len(tails)]
            else:
                stats[day, code] = None
        if stats[day, code]:
            result["/".join(key)] = stats[day, code]
    return result
