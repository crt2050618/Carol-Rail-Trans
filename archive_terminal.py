"""Independent terminal-to-terminal ADS-B evidence for short and ambiguous routes.

A flight number printed in a route list is not a sighting. Keep the two aircraft
observations and the endpoints, never publish a raw flight track or infer
a second leg from the itinerary.
"""
from collections import defaultdict
from math import cos, floor, isfinite, radians
import re

from backend.aviation_ref import ICAO_OPERATORS, ICAO_TO_IATA_AIRLINE
from backend.flight_legs import distance
from global_feed import SHORT_HAUL, bearing, operator, plausible_model

# A standing route is optional only for a known passenger carrier with a
# service-like numeric callsign. Other operators still need a named route.
CARGO = frozenset("CSS CYZ AHK CKK CAO JDL HTK CTJ HLF CNW HKC LHA".split())


class TerminalIndex:
    """Local spatial lookup covering both sides of the date line."""
    def __init__(self, positions):
        self.positions = positions
        self.cells = defaultdict(list)
        for code, pt in positions.items():
            if (not re.fullmatch("[A-Z]{3}", code) or len(pt) != 3
                    or not all(isfinite(v) for v in pt) or not -85 < pt[0] < 85 or not -180 <= pt[1] <= 180):
                continue
            self.cells[floor(pt[0]), floor(pt[1]) % 360].append((code, pt))

    def near(self, fix):
        """Require one unambiguous field near a low climb or descent."""
        lat, lon, alt = fix[1:4]
        if not -85 < lat < 85:
            return None
        width = 0.12 / cos(radians(lat))
        nearby = []
        for i in range(floor(lat - .12), floor(lat + .12) + 1):
            for j in range(floor(lon - width), floor(lon + width) + 1):
                for code, point in self.cells.get((i, j % 360), ()):
                    km = distance((lat, lon), point)
                    if km <= 11:
                        nearby.append((km, code, alt - point[2]))
        if not nearby:
            return None
        nearby.sort()
        km, code, height = nearby[0]
        if (km > 6 or not -500 <= height <= 2000
                or len(nearby) > 1 and nearby[1][0] < km + 4):
            return None
        return code


def _service(cs, path):
    if not operator(cs) or cs[:3] in CARGO:
        return False
    if path is None:
        return ((cs[:3] in ICAO_TO_IATA_AIRLINE or cs[:3] in ICAO_OPERATORS)
                and bool(re.fullmatch(r"[A-Z]{3}\d{1,4}[A-Z]?", cs)))
    # An explicit empty itinerary means multiple conflicting database entries.
    return 2 <= len(path) <= 7


def _number(v):
    return type(v) in (int, float) and isfinite(v)


def _stretches(trace, index):
    """Split before validating. Do not cross a stop, code change or long outage."""
    recent, previous, valid = [], "", {}
    for p in trace:
        if len(p) < 9 or p[3] == "ground":
            if recent:
                yield previous, recent
                recent = []
            continue
        # readsb bit 1 separates legs even when the ground packets are missing.
        # Bit 0 marks a stale position, which cannot prove a terminal.
        if type(p[6]) is not int:
            recent = []
            continue
        if p[6] & 2 and recent:
            yield previous, recent
            recent = []
        info = p[8]
        if info is None:
            continue  # sparse positions are not named fixes
        if not isinstance(info, dict):
            recent = []
            continue
        cs = (info.get("flight") or "").strip().upper()
        if recent and (cs != previous or not _number(p[0]) or not 0 < p[0] - recent[-1][0] <= 420):
            yield previous, recent
            recent = []
        if cs not in valid:
            valid[cs] = _service(cs, index.itinerary(cs))
        if (not valid[cs] or p[6] & 1 or info.get("type") != "adsb_icao"
                or type(info.get("nic")) is not int or info["nic"] < 6
                or not all(_number(v) for v in p[:5]) or not -90 <= p[1] <= 90
                or not -180 <= p[2] <= 180 or not -1500 <= p[3] <= 49000 or not 55 <= p[4] <= 760):
            continue
        previous = cs
        recent.append(p)
    if recent:
        yield previous, recent


def _terminal(points, grid, direction):
    start = points[0][0]
    for p in points:
        if abs(p[0] - start) > 150:
            break
        if p[4] <= 300 and _number(p[7]) and direction * p[7] >= 220:
            code = grid.near(p)
            if code:
                return code, p
    return None


def _confirmed(points, start, end, model):
    """Verify elapsed time, altitude gain, track and observed progress in between."""
    km = distance(start, end)
    seconds = points[-1][0] - points[0][0]
    slow = model in SHORT_HAUL
    if (not 16 <= km <= 4500 or len(points) < 5 or seconds < 150
            or seconds > 3600 * (km / (130 if slow else 320) + .6)
            or km > 12 + seconds * (755 if slow else 1170) / 3600):
        return False
    if max(p[3] for p in points) < max(start[2], end[2]) + (600 if km < 45 else 1000):
        return False
    middle = False
    previous = points[0]
    for p in points:
        if not plausible_model(model, p[3], p[4], km):
            return False
        position = p[1:3]
        # Two reports of the same identifier cannot teleport across the map.
        if distance(previous[1:3], position) > 2 + (p[0] - previous[0]) * (0.25 if slow else .4):
            return False
        previous = p
        a, b = distance(start, position), distance(position, end)
        if a + b - km > min(230, 30 + km * .14):
            return False
        if (min(a, b) > .22 * km and max(a, b) < .85 * km and _number(p[5]) and 0 <= p[5] <= 360
                and a + b - km <= min(150, 2 + .08 * km)
                and abs((p[5] - bearing(position, end) + 180) % 360 - 180) <= 40):
            middle = True
    return middle


def verified_segments(trace, index, grid, model):
    """Prove each direction independently, including short commuter sectors."""
    for cs, points in _stretches(trace, index):
        if len(points) < 5:
            continue
        departure = _terminal(points, grid, 1)
        if not departure:
            continue
        arrival = _terminal(points[::-1], grid, -1)
        if not arrival:
            continue
        a, first = departure
        b, last = arrival
        if a == b or first[0] >= last[0]:
            continue
        path = index.itinerary(cs)
        if path and (a, b) not in zip(path, path[1:]):
            continue
        segment = [p for p in points if first[0] <= p[0] <= last[0]]
        if _confirmed(segment, grid.positions[a], grid.positions[b], model):
            yield cs, a, b, first[0], last[0]
