"""Recover separately observed legs from named public ADS-B archive fixes."""
from collections import defaultdict
from datetime import datetime
from itertools import combinations
import re

from backend.aviation_ref import (AIRCRAFT_TYPES, REGIONAL_TYPES, flight_identity, get_airline_info,
                                  normalize_aircraft_code, normalize_registration)
from backend.flight_legs import PENDING, apply_evidence, distance
from backend.services.collector import is_china_related
from global_feed import fits_leg, operator, plausible_model
from radar_buffer import BJT

METHODS = ("archive_segment", "archive_regional", "archive_global", "archive_international")
TYPE_HEADER = re.compile(rb'"t"\s*:\s*"([A-Z0-9]{2,4})"')


def regional_header(raw):
    hit = TYPE_HEADER.search(raw)
    return bool(hit and hit[1].decode("ascii") in REGIONAL_TYPES)


def airliner_header(raw, hx, aircraft):
    """Avoid decoding non-airliners. The full record is checked again below."""
    known = aircraft.get(hx)
    if not known or known[1] not in AIRCRAFT_TYPES:
        return False
    hit = TYPE_HEADER.search(raw)
    return bool(hit and normalize_aircraft_code(hit[1].decode("ascii")) == known[1])


def itinerary(cs, index, airports, domestic):
    path = index.itinerary(cs)
    if not path or len(path) != len(set(path)) or not operator(cs):
        return None
    if domestic:
        if not 3 <= len(path) <= 4 or not set(path) <= airports:
            return None
    elif not 2 <= len(path) <= 4 or set(path) <= airports or is_china_related(cs, ""):
        return None
    if any(not re.fullmatch("[A-Z]{3}", a) or a not in index.positions for a in path):
        return None
    return path


def segment(point, path, model, positions):
    """A point compatible with a direct overflight cannot prove an intermediate leg."""
    lat, lon, altitude, speed, track = point[1:6]
    fix = dict(lat=lat, lon=lon, alt_baro=altitude, ground_speed=speed, track=track)
    match = None
    for a, b in combinations(path, 2):
        start, end = positions[a], positions[b]
        if not fits_leg(fix, start, end):
            continue
        if match or path.index(b) != path.index(a) + 1:
            return None
        if plausible_model(model, altitude, speed, distance(start, end)):
            match = a, b
    return match


def trace_rows(data, index, airports, aircraft):
    """Require two direct fixes on one aircraft, not interpolated or borrowed positions."""
    hx = (data.get("icao") or "").upper()
    reg = normalize_registration(data.get("r"))
    model = normalize_aircraft_code(data.get("t"))
    known = aircraft.get(hx)
    if (not known or not re.fullmatch("[A-F0-9]{6}", hx) or hx in ("000000", "FFFFFF")
            or not reg or reg in ("UNKNOWN", "NONE", "NULL", "NIL")
            or not re.fullmatch("[A-Z0-9]{1,4}-?[A-Z0-9]{2,6}", reg)
            or model not in AIRCRAFT_TYPES or known != (reg, model)):
        return
    domestic = is_china_related("", reg, icao_hex=hx)
    routes, found = {}, {}
    anchor = None
    for p in data.get("trace", []):
        if len(p) < 9 or p[3] == "ground":
            anchor = None
            continue
        detail = p[8]
        if detail is None:
            continue
        if (not isinstance(detail, dict) or detail.get("type") != "adsb_icao"
                or (detail.get("nic") or 0) < 5 or not isinstance(p[0], (float, int))):
            anchor = None
            continue
        cs = (detail.get("flight") or "").strip().upper()
        if cs not in routes:
            routes[cs] = itinerary(cs, index, airports, domestic)
        path = routes[cs]
        if not path or (len(path) == 2 and cs in found):
            anchor = None
            continue
        ts = data["timestamp"] + p[0]
        if anchor and anchor[0] == cs and 0 <= ts - anchor[2] < 30:
            continue
        pair = segment(p, path, model, index.positions)
        if not pair:
            anchor = None
            continue
        position = p[1:3]
        if (not anchor or anchor[:2] != (cs, pair) or not 0 < ts - anchor[2] <= 180):
            anchor = cs, pair, ts, position, p[4]
            continue
        _, _, first, prev_pos, start_speed = anchor
        seconds = ts - first
        if seconds < 60:
            continue
        anchor = None
        a, b = pair
        km = distance(prev_pos, position)
        expected = (start_speed + p[4]) / 2 * seconds * 1.852 / 3600
        if not max(4, 0.65 * expected) <= km <= 1.35 * expected:
            continue
        end = index.positions[b]
        if distance(prev_pos, end) - distance(position, end) < 0.65 * km:
            continue
        when = datetime.fromtimestamp(first, BJT)
        airline = operator(cs)
        if domestic:
            method = "archive_segment"
        elif a in airports or b in airports:
            if a in airports and b in airports:
                continue
            method = "archive_international"
        else:
            method = "archive_regional" if model in REGIONAL_TYPES else "archive_global"
        row = dict(flight_no=flight_identity(cs), callsign=cs, airline_iata=airline,
                   airline_name=get_airline_info(airline)["name_zh"], origin=a, destination=b,
                   actual_aircraft=model, registration=reg, icao_hex=hx, flight_date=when.date().isoformat(),
                   status="observed", source="adsb_trace" if domestic else "adsb_lol",
                   capture_method=method,
                   captured_at=when.isoformat(timespec="seconds"),
                   confirmed_at=datetime.fromtimestamp(ts, BJT).isoformat(timespec="seconds"))
        if not domestic and len(path) > 2:
            row["archive_path"] = list(path)
        found.setdefault(cs, {}).setdefault(pair, (row, first, ts, prev_pos, position))
    for legs in found.values():
        ordered = sorted(legs.values(), key=lambda item: item[1])
        # A continuous flight passing a waypoint cannot become two flights.
        # Require time for both remaining distances and a stop on the ground.
        for left, right in zip(ordered, ordered[1:]):
            via = left[0]["destination"]
            if via != right[0]["origin"]:
                break
            position = index.positions[via]
            km = distance(left[4], position) + distance(position, right[3])
            if right[1] - left[2] < 15 * 60 + 3600 * km / 1150:
                break
        else:
            for row, *_ in ordered:
                yield row


def append_verified(rows, events, day, adjacent=()):
    """Protect every published segment. Quarantine collisions and overnight repeats."""
    occupied = {(flight_identity(r["flight_no"]), r.get("origin")): r for r in rows}
    existing = {k[0] for k in occupied}
    neighbors = defaultdict(list)
    for r in adjacent:
        if r.get("registration") and r.get("captured_at"):
            neighbors[(r.get("callsign"), r["registration"])].append(r)
    accepted, ambiguous = {}, set()
    overseas = {}
    for row in events:
        if row["flight_date"] != day:
            continue
        fn = flight_identity(row["flight_no"])
        key = fn, row["origin"]
        old = occupied.get(key)
        international = row["capture_method"] in METHODS[1:]
        if international and fn in existing:
            continue
        if international:
            path = row.get("archive_path") or [row["origin"], row["destination"]]
            if (row["origin"], row["destination"]) not in zip(path, path[1:]):
                ambiguous.add(fn)
            identity = tuple(path), row["registration"], row["icao_hex"]
            if overseas.setdefault(fn, identity) != identity:
                ambiguous.add(fn)
        if old and (old.get("status") != PENDING or old.get("registration") not in (None, "", row["registration"])):
            continue
        when = datetime.fromisoformat(row["captured_at"])
        for other in neighbors[(row["callsign"], row["registration"])]:
            try:
                age = abs((when - datetime.fromisoformat(other["captured_at"])).total_seconds())
            except (ValueError, TypeError):
                continue
            window = 20 if row["capture_method"] in METHODS[2:] else 9
            if (age < window * 3600 and row["origin"] == other.get("origin")
                    and row["destination"] == other.get("destination")):
                break
        else:
            previous = accepted.setdefault(key, row)
            if previous and any(previous[k] != row[k] for k in ("destination","icao_hex","registration","actual_aircraft")):
                accepted[key] = None
    clean = [r for (fn, _), r in accepted.items() if r and fn not in ambiguous]
    domestic = [r for r in clean if r["capture_method"] == METHODS[0]]
    foreign = [r for r in clean if r["capture_method"] in METHODS[1:]]
    merged = apply_evidence(rows, domestic)
    return merged + foreign
