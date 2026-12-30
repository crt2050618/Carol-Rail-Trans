"""Recover separately observed legs from named public ADS-B archive fixes."""
from collections import defaultdict
from datetime import datetime
from itertools import combinations
import re

from archive_terminal import verified_segments
from backend.aviation_ref import (AIRCRAFT_TYPES, REGIONAL_TYPES, airframe_correction, flight_identity, get_airline_info,
                                  matching_airframe, normalize_aircraft_code, normalize_registration)
from backend.flight_legs import PENDING, RADAR, apply_evidence, distance
from backend.services.collector import is_china_related
from global_feed import fits_leg, freighter, observation_call, operator, plausible_model, unpadded_route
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
    if not 2 <= len(path) <= 4:
        return None
    # The original mainland pass already handles direct domestic flights.
    # A B- registration can also fly beyond the mainland (including a
    # stopover with one domestic and one international leg).
    if set(path) <= airports and (not domestic or len(path) == 2):
        return None
    if not domestic and is_china_related(cs, ""):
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


def trace_rows(data, index, airports, aircraft, terminals=None):
    """Require two direct fixes on one aircraft, not interpolated or borrowed positions."""
    hx = (data.get("icao") or "").upper()
    reg = normalize_registration(data.get("r"))
    model = normalize_aircraft_code(data.get("t"))
    known = aircraft.get(hx)
    if (not known or not re.fullmatch("[A-F0-9]{6}", hx) or hx in ("000000", "FFFFFF")
            or not reg or reg in ("UNKNOWN", "NONE", "NULL", "NIL")
            or not re.fullmatch("[A-Z0-9]{1,4}-?[A-Z0-9]{2,6}", reg)
            or model not in AIRCRAFT_TYPES or not matching_airframe(known, reg, hx, model)):
        return
    extra = {}
    if data.get("timestamp"):
        correction = airframe_correction(reg, hx, model, datetime.fromtimestamp(data["timestamp"], BJT).date().isoformat())
        if correction:
            extra.update(model_source="airframe_reference", reported_aircraft=model, model_url=correction[1])
            model = correction[0]
    domestic = is_china_related("", reg, icao_hex=hx)
    routes, found = {}, {}
    padded = set()

    def record(cs, pair, first, ts, prev_pos, position, path, terminal=False):
        if freighter(cs, model):
            return
        a, b = pair
        if a in airports and b in airports:
            if not domestic:
                return
            method = "archive_segment"
        elif a in airports or b in airports:
            method = "archive_international"
        else:
            method = "archive_regional" if model in REGIONAL_TYPES else "archive_global"
        when = datetime.fromtimestamp(first, BJT)
        airline = operator(cs)
        row = dict(flight_no=flight_identity(cs), callsign=cs, airline_iata=airline,
                   airline_name=get_airline_info(airline)["name_zh"], origin=a, destination=b,
                   actual_aircraft=model, registration=reg, icao_hex=hx, flight_date=when.date().isoformat(),
                   status="observed", source="adsb_trace" if method == METHODS[0] else "adsb_lol",
                   capture_method=method, captured_at=when.isoformat(timespec="seconds"),
                   confirmed_at=datetime.fromtimestamp(ts, BJT).isoformat(timespec="seconds"), **extra)
        if path and len(path) > 2:
            row["archive_path"] = list(path)
        if terminal:
            row["route_evidence"] = "observed_terminals"
            if path and len(path) == 2 and tuple(path) != pair:
                row.update(route_evidence="observed_ground_pair", standing_route=list(path))
        elif cs in padded:
            row["route_evidence"] = "padded_callsign"
        found.setdefault(cs, {}).setdefault(pair, (row, first, ts, prev_pos, position))

    anchor = None
    for p in data.get("trace", []):
        if len(p) < 9 or p[3] == "ground":
            anchor = None
            continue
        if isinstance(p[6], int) and p[6] & 2:
            anchor = None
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
            if not routes[cs]:
                alternate = unpadded_route(cs, index, model)
                if alternate and not set(alternate) <= airports:
                    routes[cs] = alternate
                    padded.add(cs)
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
        record(cs, pair, first, ts, prev_pos, position, path)
    if terminals:
        for cs, a, b, start, end in verified_segments(data.get("trace", []), index, terminals, model):
            if cs in padded:
                # Full terminal evidence wins, including an unlisted diversion.
                found.pop(cs, None)
                padded.remove(cs)
            if (a, b) in found.get(cs, {}):
                continue
            path = index.itinerary(cs)
            if path and len(path) == 2 and tuple(path) != (a, b) and cs in found:
                # Supersede only a tentative in-flight match inside this same
                # continuous trace. Never reassign another leg or a stored row.
                prior = found[cs].get(tuple(path))
                if (not prior or not data["timestamp"] + start <= prior[1] < prior[2] <= data["timestamp"] + end):
                    continue
                found.pop(cs)
            record(cs, (a, b), data["timestamp"] + start, data["timestamp"] + end,
                   index.positions[a], index.positions[b], path, terminal=True)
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


def _same_journey(row, earlier):
    """A later replay may find the other direction of a verified itinerary."""
    path = row.get("archive_path")
    if not path or row.get("route_evidence") != "observed_terminals":
        return False
    for other in earlier:
        if (other.get("capture_method") not in METHODS or other.get("archive_path") != path
                or other.get("status") != "observed"
                or any(other.get(k) != row[k] for k in ("callsign", "registration", "icao_hex", "actual_aircraft"))):
            return False
        try:
            left, right = sorted((row, other), key=lambda r: datetime.fromisoformat(r["captured_at"]))
            interval = datetime.fromisoformat(right["captured_at"]) - datetime.fromisoformat(left["confirmed_at"])
        except (KeyError, ValueError, TypeError):
            return False
        if interval.total_seconds() < 900 or left["destination"] != right["origin"]:
            return False
    return True


def _unassigned_aircraft(row, existing):
    """An unresolved sighting can corroborate, never supply, an archive leg."""
    if not existing or not row.get("confirmed_at"):
        return False
    for old in existing:
        if (old.get("source") not in RADAR or
                (old.get("status") != PENDING and (old.get("origin") or old.get("destination")))):
            return False
        for field in ("flight_date", "callsign", "registration", "icao_hex", "actual_aircraft"):
            if not old.get(field) or old[field] != row.get(field):
                return False
    return True


def append_verified(rows, events, day, adjacent=()):
    """Protect every published segment. Quarantine collisions and overnight repeats."""
    occupied = {(flight_identity(r["flight_no"]), r.get("origin")): r for r in rows}
    existing = defaultdict(list)
    for (number, _), r in occupied.items():
        existing[number].append(r)
    calls = defaultdict(set)
    for r in rows:
        if r.get("callsign"):
            calls[r["callsign"]].add(flight_identity(r["flight_no"]))
    neighbors = defaultdict(list)
    for r in adjacent:
        if r.get("registration") and r.get("captured_at"):
            neighbors[(observation_call(r.get("callsign")), r["registration"])].append(r)
    accepted, ambiguous = {}, set()
    overseas = {}
    for row in events:
        if row["flight_date"] != day:
            continue
        fn = flight_identity(row["flight_no"])
        key = fn, row["origin"]
        old = occupied.get(key)
        if row.get("route_evidence") == "observed_ground_pair" and (
                calls.get(row["callsign"], {fn}) != {fn}
                or fn in existing and not _unassigned_aircraft(row, existing[fn])):
            continue
        international = row["capture_method"] in METHODS[1:]
        if international:
            # Older snapshots can contain the operating call alongside a
            # different commercial label. Never publish a second copy.
            if calls.get(row["callsign"], {fn}) != {fn}:
                continue
            path = row.get("archive_path") or [row["origin"], row["destination"]]
            if (row["origin"], row["destination"]) not in zip(path, path[1:]):
                ambiguous.add(fn)
            identity = tuple(path), row["registration"], row["icao_hex"]
            if overseas.setdefault(fn, identity) != identity:
                ambiguous.add(fn)
            if fn in existing:
                if _unassigned_aircraft(row, existing[fn]):
                    # Use the normal evidence merge. Keep all original IDs and
                    # hide the pending label once a dated route is visible.
                    row = dict(row, source="adsb_trace", resolved_unassigned=True)
                elif old or not _same_journey(row, existing[fn]):
                    continue
        if old and (old.get("status") != PENDING or old.get("registration") not in (None, "", row["registration"])):
            continue
        when = datetime.fromisoformat(row["captured_at"])
        for other in neighbors[(observation_call(row["callsign"]), row["registration"])]:
            try:
                age = abs((when - datetime.fromisoformat(other["captured_at"])).total_seconds())
            except (ValueError, TypeError):
                continue
            window = 20 if (row["capture_method"] in METHODS[2:]
                            or row.get("route_evidence") == "padded_callsign") else 9
            if (age < window * 3600 and row["origin"] == other.get("origin")
                    and row["destination"] == other.get("destination")):
                break
        else:
            previous = accepted.setdefault(key, row)
            if previous and any(previous[k] != row[k] for k in ("destination","icao_hex","registration","actual_aircraft")):
                accepted[key] = None
    clean = [r for (fn, _), r in accepted.items() if r and fn not in ambiguous]
    evidence = [r for r in clean if r["source"] == "adsb_trace"]
    foreign = [r for r in clean if r["source"] != "adsb_trace"]
    merged = apply_evidence(rows, evidence)
    return merged + foreign
