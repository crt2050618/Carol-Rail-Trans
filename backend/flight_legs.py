"""Route evidence common to live sweeps, archive replay, SQLite and static Pages."""
from __future__ import annotations

from collections import defaultdict
from math import asin, cos, radians, sin, sqrt

from backend.aviation_ref import flight_identity, flight_no_to_callsign, normalize_registration

RADAR = {"adsb_lol", "adsb_fi", "airplanes_live", "opensky"}
EVIDENCE = {"airline_hna", "airport_hyn", "airport_ctu", "adsb_trace"}
PENDING = "route_pending"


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


def visible_rows(rows, day):
    """Retain unmatched aircraft by number, but never count them as a second flight."""
    known = {(r.get("flight_date", day), flight_identity(r["flight_no"])) for r in rows
             if r.get("status") != PENDING and r.get("source") != "demo"
             and r.get("origin") and r.get("destination")}
    for row in rows:
        if row.get("status") == PENDING:
            key = row.get("flight_date", day), flight_identity(row["flight_no"])
            if key in known:
                continue
            known.add(key)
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


def remember(best, other):
    """Attach the prior record once. Never nest history on repeated sync or rebase."""
    prior = list(best.get("prior_observations", []))
    record = {k: v for k, v in other.items() if k != "prior_observations"}
    for item in [*other.get("prior_observations", []), record]:
        if item not in prior:
            prior.append(item)
    return dict(best, prior_observations=prior)


def apply_evidence(rows, events):
    """Merge one day by normalized flight and origin. No tail is copied across legs."""
    from backend.database import SOURCE_PRIORITY

    result = list(rows)
    by_flight = defaultdict(list)
    if not events:
        return result
    day = events[0]["flight_date"]
    for i, row in enumerate(rows):
        by_flight[(row.get("flight_date", day), flight_identity(row["flight_no"]))].append(i)
    for row in events:
        source = row["source"]
        if source not in EVIDENCE or not row.get("origin") or not row.get("destination"):
            continue
        indices = by_flight[(row["flight_date"], flight_identity(row["flight_no"]))]
        key = next((i for i in indices if result[i].get("origin") == row["origin"]), None)
        if key is not None:
            old = result[key]
            if old.get("source") not in RADAR | EVIDENCE | {"demo", "airport_tpe"}:
                continue
            if SOURCE_PRIORITY[source] <= SOURCE_PRIORITY[old["source"]]:
                continue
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
                    or (source == "airline_hna" and old.get("registration")
                        and normalize_registration(old["registration"]) == row["registration"]
                        and old.get("destination") == row["destination"])):
                result[i] = dict(old, status=PENDING)
    return result
