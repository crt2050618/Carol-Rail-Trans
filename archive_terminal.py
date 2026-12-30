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

    def near(self, fix, *, radius=6, ceiling=2000, separation=4):
        """Match one field and exclude nearby alternatives on both sides of the dateline."""
        lat, lon, alt = fix[1:4]
        if not -85 < lat < 85:
            return None
        span = max(.12, (radius + separation + 1) / 105)
        width = span / cos(radians(lat))
        nearby = []
        for i in range(floor(lat - span), floor(lat + span) + 1):
            for j in range(floor(lon - width), floor(lon + width) + 1):
                for code, point in self.cells.get((i, j % 360), ()):
                    km = distance((lat, lon), point)
                    if km <= radius + separation:
                        nearby.append((km, code, 0 if alt == "ground" else alt - point[2]))
        if not nearby:
            return None
        nearby.sort()
        km, code, height = nearby[0]
        if (km > radius or not -500 <= height <= ceiling
                or len(nearby) > 1 and nearby[1][0] < km + separation):
            return None
        return code


def _service(cs, path):
    if not operator(cs):
        return False
    if path is None:
        # operator() has already checked the callsign format. Only the
        # curated set, never a historic lookup alone, can fly unlisted.
        return cs[:3] in ICAO_TO_IATA_AIRLINE or cs[:3] in ICAO_OPERATORS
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


def _profile(points, grid, direction, path, other):
    """Two named reports must establish a climb away from or approach to a listed airport."""
    if not path or other not in path or len(points) < 8:
        return None
    # Traverse inwards from the end of the observed stretch. At either end
    # height and distance must both rise as we move toward mid-flight.
    candidates = {a if direction > 0 else b for a, b in zip(path, path[1:])
                  if (b if direction > 0 else a) == other}
    if len(candidates) != 1:
        return None
    code = next(iter(candidates))
    field = grid.positions.get(code)
    if (not field or len(field) != 3 or not all(_number(v) for v in field)
            or distance(field, grid.positions[other]) < 125):
        return None
    for i, p in enumerate(points[:5]):
        if abs(p[0] - points[0][0]) > 75:
            break
        height = p[3] - field[2]
        if not -500 <= height <= 3200 or p[4] > 280:
            continue
        first = distance(field, p[1:3])
        if first > 18 or not _number(p[7]) or p[7] * direction < 250:
            continue
        if grid.near(p, radius=18, ceiling=3200, separation=6) != code:
            continue
        for q in points[i+1:]:
            elapsed = abs(q[0] - p[0])
            if elapsed > 150:
                break
            if (elapsed < 15 or not _number(q[7]) or q[7] * direction < 250
                    or q[3] - p[3] < 500 or q[3] - field[2] > 9000 or q[4] > 335):
                continue
            delta = distance(field, q[1:3]) - first
            travel = distance(p[1:3], q[1:3])
            expected = (p[4] + q[4]) / 2 * 1.852 * elapsed / 3600
            if (delta >= max(2, .7 * travel) and .65 * expected <= travel <= 1.35 * expected):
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


def _surface(trace, airborne, direction, cs, code, grid):
    """Require two separate ground fixes next to the same named climb or descent."""
    previous = None
    for p in (reversed(trace) if direction > 0 else trace):
        if len(p) < 9 or not _number(p[0]):
            return False
        elapsed = direction * (airborne[0] - p[0])
        if elapsed <= 0:
            continue
        if elapsed > 300 or type(p[6]) is not int or p[6] & 2:
            return False
        info = p[8]
        if info is None:
            continue
        if not isinstance(info, dict):
            return False
        label = (info.get("flight") or "").strip().upper()
        if label and label != cs:
            return False
        if (p[3] != "ground" or label != cs or p[6] & 1 or info.get("type") != "adsb_icao"
                or type(info.get("nic")) is not int or info["nic"] < 6):
            continue
        if (not all(_number(v) for v in (p[1], p[2], p[4])) or not 0 <= p[4] <= 190
                or not -90 <= p[1] <= 90 or not -180 <= p[2] <= 180
                or grid.near(p, radius=5, separation=6) != code
                or distance(p[1:3], airborne[1:3]) > .4 + .19 * elapsed):
            return False
        # A fast runway roll must be at the right airport but cannot
        # substitute for either of the two slower surface observations.
        if p[4] > 80:
            continue
        if previous is None:
            previous = p
        else:
            delta = direction * (previous[0] - p[0])
            if delta >= 5:
                return distance(p[1:3], previous[1:3]) <= .25 + .05 * delta
    return False


def verified_segments(trace, index, grid, model):
    """Prove each direction independently, including short commuter sectors."""
    for cs, points in _stretches(trace, index):
        if len(points) < 5:
            continue
        departure = _terminal(points, grid, 1)
        path = index.itinerary(cs)
        if not departure and (not path or len(points) < 8):
            continue
        reverse = points[::-1]
        arrival = _terminal(reverse, grid, -1)
        if not departure and not arrival:
            continue
        extended = not (departure and arrival)
        # A standing itinerary alone cannot identify the missing endpoint.
        # The opposite field must already have a close, low, named fix.
        if not departure:
            departure = _profile(points, grid, 1, path, arrival[0])
        elif not arrival:
            arrival = _profile(reverse, grid, -1, path, departure[0])
        if not departure or not arrival:
            continue
        a, first = departure
        b, last = arrival
        if a == b or first[0] >= last[0]:
            continue
        segment = [p for p in points if first[0] <= p[0] <= last[0]]
        if extended and len(segment) < 8:
            continue
        if path is None and (cs[:3] in {"GJS", "EXS", "WZZ"} or cs[-2:].isalpha()):
            # Unlisted double suffixes are operational callsigns. Keep them
            # verbatim and require a same-call taxi pair at a terminal.
            if (extended or len(segment) < 10 or not (
                    _surface(trace, first, 1, cs, a, grid) or _surface(trace, last, -1, cs, b, grid))):
                continue
        if path and (a, b) not in zip(path, path[1:]):
            # A reused number can still have last season's direct route in
            # VRS. Require both terminals on the ground AND in the air.
            # Never shortcut a listed stop or rely on the wider profile.
            if (len(path) != 2 or path[0] == path[1] or extended or len(segment) < 10
                    or not _surface(trace, first, 1, cs, a, grid)
                    or not _surface(trace, last, -1, cs, b, grid)):
                continue
        if _confirmed(segment, grid.positions[a], grid.positions[b], model):
            yield cs, a, b, first[0], last[0]
