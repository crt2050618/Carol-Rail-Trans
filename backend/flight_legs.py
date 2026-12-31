"""Route evidence common to live sweeps, archive replay, SQLite and static Pages."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import asin, cos, radians, sin, sqrt

from backend.aviation_ref import (REGIONAL_TYPES, extract_airline_iata, flight_identity, flight_no_to_callsign,
                                  get_airline_info, normalize_registration)

RADAR = {"adsb_lol", "adsb_fi", "airplanes_live", "opensky"}
WESTERN_AIRLINES = {"airline_3u", "airline_cz", "airline_tv"}
EVIDENCE = WESTERN_AIRLINES | {"airline_hna", "airport_hyn", "airport_ctu", "airport_syx",
                               "airport_hak", "airport_xmn", "airport_hgh", "adsb_trace", "verified_history",
                               "trip_history", "radar_segment"}
PENDING = "route_pending"


def global_counts(rows):
    """Recompute the overseas subset after both collection and snapshot merging."""
    extra = [r for r in rows if r.get("capture_method") == "global"
             and r.get("status") == "observed" and r.get("origin") and r.get("destination")]
    return dict(today=len(extra),
                routes_today=len({(r["origin"], r["destination"]) for r in extra}),
                regional_today=sum(r.get("actual_aircraft") in REGIONAL_TYPES for r in extra))


def observed(fn, day, a, b, model, source, now, reg="", hx="", **extra):
    airline = extract_airline_iata(fn)
    return dict(flight_no=fn, flight_date=day, callsign=flight_no_to_callsign(fn),
                airline_iata=airline, airline_name=get_airline_info(airline)["name_zh"],
                origin=a, destination=b, actual_aircraft=model, registration=reg, icao_hex=hx,
                source=source, captured_at=now.isoformat(timespec="seconds"), **extra)


def distance(a, b):
    """Great-circle distance in km. Points are (latitude, longitude, ...)."""
    x, y = radians(a[0]), radians(b[0])
    h = sin((x-y)/2)**2 + cos(x)*cos(y)*sin(radians(a[1]-b[1])/2)**2
    return 12742 * asin(sqrt(min(1, h)))


def mark_unresolved(rows, index):
    """Quarantine the historical outer pair without erasing the raw sighting."""
    result = []
    for row in rows:
        if row.get("source") in RADAR and row.get("status") != PENDING:
            cs = row.get("callsign") or flight_no_to_callsign(row["flight_no"])
            path = index.itinerary(cs)
            pair = row.get("origin"), row.get("destination")
            if path and len(path) > 2 and (pair == (path[0], path[-1]) or not all(pair)):
                row = dict(row, status=PENDING)
        result.append(row)
    return result


def aircraft_signal(row, day=""):
    """An exact aircraft observation, independent of a stale flight label."""
    date = row.get("flight_date") or day
    cs, reg, model = row.get("callsign"), row.get("registration"), row.get("actual_aircraft")
    if date and cs and reg and model and model != "UNKNOWN":
        return date, cs, reg, model


def visible_rows(rows, day):
    """Mirror flight_observations. Never discard raw observations or real onward legs."""
    unassigned = {}
    for i, row in enumerate(rows):
        pending = row.get("status") == PENDING
        if (pending or not (row.get("origin") or row.get("destination"))) and row.get("source") in RADAR:
            signal = aircraft_signal(row, day)
            if signal:
                # Prefer an ordinary blank sighting over a quarantined route.
                rank = (not pending, not row.get("origin"), i)
                unassigned[signal] = max(unassigned.get(signal, ()), rank)
    known, unmatched = set(), {}
    for i, row in enumerate(rows):
        if row.get("status") == PENDING:
            key = row.get("flight_date", day), flight_identity(row["flight_no"])
            unmatched[key] = max(unmatched.get(key, ()), (not row.get("origin"), i))
        elif (row.get("source") != "demo"
                and row.get("origin") and row.get("destination")):
            known.add((row.get("flight_date", day), flight_identity(row["flight_no"])))
            if unassigned:
                signal = aircraft_signal(row, day)
                if signal in unassigned:
                    unassigned[signal] = (True, True, -1)
    for i, row in enumerate(rows):
        pending = row.get("status") == PENDING
        if unassigned and (pending or not (row.get("origin") or row.get("destination"))) and row.get("source") in RADAR:
            winner = unassigned.get(aircraft_signal(row, day))
            if winner and winner[-1] != i:
                continue
        if pending:
            key = row.get("flight_date", day), flight_identity(row["flight_no"])
            if key in known or unmatched[key][-1] != i:
                continue
            row = dict(row, origin="", destination="")
        yield row


def conflicts(a, b):
    for name in ("destination", "registration", "icao_hex", "actual_aircraft"):
        left, right = a.get(name), b.get(name)
        if left and right and "UNKNOWN" not in (left, right):
            if name == "registration":
                left, right = normalize_registration(left), normalize_registration(right)
            if left != right:
                return True
    return False


def keep_radar_times(callsign, registration, pending):
    """Keep timed airline feeds and mainland aircraft waiting for a leg."""
    if not isinstance(callsign, str) or not callsign:
        return False
    if callsign.startswith(("CSN", "TBA")):
        return True
    return bool(pending and isinstance(registration, str) and len(registration) == 6
                and registration.startswith("B-") and registration.isascii()
                and registration[2].isdigit() and registration[3:].isalnum())


def merge_radar_times(best, other):
    """Keep discrete observations, never interpolate a flight between two fixes."""
    cs = best.get("callsign") or ""
    if (not keep_radar_times(cs, best.get("registration"), best.get("status") == PENDING)
            or best.get("source") not in RADAR
            or other.get("source") not in RADAR or not best.get("registration")
            or not best.get("icao_hex") or not best.get("flight_date")
            or any(best.get(k) != other.get(k) for k in
                   ("flight_date", "callsign", "registration", "icao_hex", "actual_aircraft"))):
        return best
    # A compact list of earlier timestamps avoids copying the entire flight
    # into prior_observations on each ten-minute sweep.
    samples, current = set(), None
    for record in (best, other):
        for item in record.get("radar_times") or []:
            if (isinstance(item, list) and len(item) == 2 and isinstance(item[0], int)
                    and isinstance(item[1], str) and item[1] in RADAR):
                samples.add(tuple(item))
        try:
            at = datetime.fromisoformat(record.get("captured_at", ""))
            if at.tzinfo and at.date().isoformat() == record["flight_date"]:
                key = (int(at.timestamp()), record["source"])
                if record is best:
                    current = key
                else:
                    samples.add(key)
        except (ValueError, TypeError, OSError, OverflowError):
            continue
    samples.discard(current)
    if not samples:
        return best
    return dict(best, radar_times=[list(pair) for pair in sorted(samples)])


def separate_radar_evidence(best, other):
    """Keep a pair of observed times and its identity intact across merges."""
    if other.get("source") in {"radar_segment", "trip_history"}:
        # An overlapping run can independently confirm the same aircraft.
        # Don't attach its times to a different observation or duplicate an
        # identical primary just because one copy carries older history.
        return any(best.get(field) != value for field, value in other.items()
                   if field != "prior_observations")
    return best.get("source") in EVIDENCE and other.get("source") in RADAR


def remember(best, other):
    """Attach the prior record once. Never nest history on repeated sync or rebase."""
    prior = list(best.get("prior_observations", []))
    record = {k: v for k, v in other.items() if k != "prior_observations"}
    for item in [*other.get("prior_observations", []), record]:
        if item not in prior:
            prior.append(item)
    return dict(best, prior_observations=prior)


def _airport_update(old, row):
    """Resolve only compatible hits or a radar sighting from a previous night."""
    if old.get("source") not in RADAR | {"demo", "radar_segment"}:
        return False
    if old.get("source") == "radar_segment":
        return (old.get("destination") == row["destination"] and old["registration"] == row.get("registration")
                and old["icao_hex"] == row.get("icao_hex") and old.get("actual_aircraft") == row.get("actual_aircraft"))
    if old.get("source") == "demo":
        return True
    if old.get("destination") and old["destination"] != row["destination"] and old.get("status") != PENDING:
        return False
    if not old.get("registration"):
        return not old.get("icao_hex") or old["icao_hex"] == row["icao_hex"]
    if normalize_registration(old["registration"]) == row["registration"]:
        return not old.get("icao_hex") or old["icao_hex"] == row["icao_hex"]
    # A midnight fix can be the preceding evening's departing aircraft.
    # Require an exact direction, a large separation and no later radar fixes.
    if old.get("destination") != row["destination"] or row.get("status") != "departed":
        return False
    try:
        zone = timezone(timedelta(hours=8))
        dep = datetime.fromisoformat(row["dep_date_actual"] + "T" + row["dep_time_actual"]).replace(tzinfo=zone)
        times = [datetime.fromisoformat(old["captured_at"])]
        times.extend(datetime.fromtimestamp(t, zone) for t, source in old.get("radar_times", []))
        return all(t.tzinfo is not None and t.astimezone(zone).hour < 6
                   and t.astimezone(zone).date().isoformat() == row["flight_date"]
                   and dep - t > timedelta(hours=12) for t in times)
    except (TypeError, ValueError, KeyError, OSError, OverflowError):
        return False


def apply_evidence(rows, events):
    """Merge one day by normalized flight and origin. No tail is copied across legs."""
    from backend.database import SOURCE_PRIORITY

    result = list(rows)
    by_flight = defaultdict(list)
    if not events:
        return result
    day = events[0]["flight_date"]
    verified_tails = defaultdict(set)
    for event in (*rows, *events):
        if (event.get("source") in WESTERN_AIRLINES and event.get("registration")
                and event.get("status") == "landed"):
            verified_tails[(event["flight_date"], flight_identity(event["flight_no"]),
                            event["registration"])].add(event["origin"])
    for i, row in enumerate(rows):
        by_flight[(row.get("flight_date", day), flight_identity(row["flight_no"]))].append(i)
    for row in events:
        source = row["source"]
        if source not in EVIDENCE or not row.get("origin") or not row.get("destination"):
            continue
        indices = by_flight[(row["flight_date"], flight_identity(row["flight_no"]))]
        if source == "trip_history" and indices:
            continue  # Fill only. Don't rewrite or quarantine any existing observation.
        key = next((i for i in indices if result[i].get("origin") == row["origin"]), None)
        if key is not None:
            old = result[key]
            if old.get("source") not in RADAR | EVIDENCE | {"demo", "airport_tpe"}:
                continue
            if source in {"airport_syx", "airport_hak", "airport_xmn", "airport_hgh"} and not _airport_update(old, row):
                continue
            upgrade = (source in WESTERN_AIRLINES and source == old.get("source")
                       and row.get("registration") and not old.get("registration")
                       and old.get("destination") == row["destination"]
                       and (old.get("actual_aircraft") == row.get("actual_aircraft")
                            or (old.get("model_source") == source and row.get("model_source") == "tar1090")))
            if not upgrade and SOURCE_PRIORITY[source] <= SOURCE_PRIORITY[old["source"]]:
                continue
            if source in WESTERN_AIRLINES and not row.get("registration") and old.get("registration"):
                # Only separate an unassigned tail once another actual leg
                # explicitly accounts for it. Keep the original as evidence.
                legs = verified_tails.get((row["flight_date"], flight_identity(row["flight_no"]),
                                           old["registration"]), set())
                if old.get("status") != PENDING or not legs - {row["origin"]}:
                    continue
                row = dict(row, split_registration=old["registration"])
            if source == "airport_hyn" and old.get("registration") and old.get("status") != PENDING:
                continue  # the board has no registration, protect an existing specific observation
            row = remember(row, old)
            result[key] = row
        else:
            indices.append(len(result))
            result.append(row)
        for i in indices:
            old = result[i]
            if old.get("source") not in RADAR or old.get("status") == PENDING:
                continue
            # An airline confirmation takes precedence over a stale callsign route.
            # Preserve the observation itself, even for changed itineraries.
            if (not old.get("origin") or not old.get("destination")
                    or (source in WESTERN_AIRLINES | {"airline_hna", "airport_syx"} and old.get("registration")
                        and normalize_registration(old["registration"]) == row["registration"]
                        and old.get("destination") == row["destination"])):
                result[i] = remember(dict(old, status=PENDING), old)
    return result
