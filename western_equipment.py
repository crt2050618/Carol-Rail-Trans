"""Corroborate a completed western CZ or TV leg with an explicit historical type.

Use one public status lookup per hour at most, for this non-commercial project.
Trip.com / VariFlight supply an independent check, never an airline movement
or an aircraft identity. Keep no page, timetable, cookie or personal data.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import re
from urllib.robotparser import RobotFileParser

import httpx

from backend import cz_context, movement_history as history
from backend.aviation_ref import flight_identity
from backend.flight_legs import observed
from backend.services.cloud_git import read_rows
import western_feed as west
import western_tracks

HOME = "https://www.trip.com/"
AGENT = "AeroPattern"
# Only explicit equipment. In particular 732, 736 and 73P are not evidence.
MODELS = {
    "CZ": {"7M8": "B38M", "738": "B738", "73H": "B738", "32Q": "A21N"},
    "TV": {"31B": "A319", "31N": "A19N", "332": "A332"},
}
CARRIERS = {"CZ": ("China Southern Airlines",), "TV": ("Tibet Airlines", "Xizang Airlines")}
WEEK = "Mon Tue Wed Thu Fri Sat Sun".split()
MONTH = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
DAYS = 6
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


class _History(HTMLParser):
    """Accept only the visible table following one flight-specific heading."""

    def __init__(self, number):
        super().__init__()
        self.heading = "Flight History for " + number
        self.headings = self.tables = self.skip = 0
        self.text, self.rows = [], []
        self.row = self.cell = self.title = None
        self.in_table = self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "svg", "template"}:
            self.skip += 1
        if self.skip:
            return
        if tag == "title":
            self.in_title = True
        if tag == "table" and self.headings:
            self.tables += 1
            self.in_table = True
        if self.in_table:
            if tag == "tr":
                self.row = []
            elif tag in ("td", "th") and self.row is not None:
                self.cell = []

    def handle_data(self, value):
        value = value.strip()
        if self.skip or not value:
            return
        if self.in_title:
            self.title = value
        if self.cell is not None:
            self.cell.append(value)
        elif not self.in_table:
            self.headings += value == self.heading
            self.text.append(value)

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg", "template"}:
            self.skip = max(self.skip - 1, 0)
            return
        if self.skip:
            return
        if tag == "title":
            self.in_title = False
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append(" ".join(self.cell))
            self.cell = None
        if tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        if tag == "table":
            self.in_table = False


def _recent(text, today):
    # The table itself omits the year. Require an adjacent full date in the
    # visible page, including across New Year's Eve.
    for offset in (-1, 0, 1):
        d = today + timedelta(days=offset)
        m = MONTH[d.month - 1]
        if re.search(rf"(?<!\d)({d}|{d.month:02}/{d.day:02}/{d.year}|"
                     rf"{m} 0?{d.day},? {d.year})(?!\d)", text):
            return True
    return False


def parse(page, number, today):
    """Return at most one unambiguous completed leg per service date."""
    p = _History(number)
    p.feed(page)
    p.close()
    text = " ".join(p.text)
    titles = tuple(f"{name} {number} Flight Status" for name in CARRIERS.get(number[:2], ()))
    if (not (p.title or "").startswith(titles)
            or "VariFlight" not in text or not _recent(text, today)
            or p.headings != 1 or p.tables != 1 or p.in_table
            or p.rows[:2] != [["Date", "Airport", "Aircraft Type", "Departure", "Arrival", "Status"],
                              ["Departure", "Arrival"]]):
        raise ValueError("Unrecognized status page")
    labels = {}
    for age in range(DAYS + 1):
        d = today - timedelta(days=age)
        for dd in {str(d.day), f"{d.day:02}"}:
            labels[f"{WEEK[d.weekday()]}, {MONTH[d.month - 1]} {dd}"] = str(d)
    found = {}
    for row in p.rows[2:]:
        if not row or row[0] not in labels:
            continue
        day = labels[row[0]]
        duplicate = day in found
        found[day] = None
        if (duplicate or len(row) != 7 or row[-1] != "Arrived" or row[3] not in MODELS[number[:2]]
                or not all(CLOCK.fullmatch(t) for t in row[4:6])):
            continue
        pair = [re.search(r"\(([A-Z]{3})\)$", v) for v in row[1:3]]
        if all(pair):
            found[day] = (pair[0][1], pair[1][1], row[3], row[4], row[5])
    return {day: item for day, item in found.items() if item}


def _clock_error(clock, actual):
    if not isinstance(clock, str) or not CLOCK.fullmatch(clock):
        return 1440
    delta = int(clock[:2]) * 60 + int(clock[3:]) - actual.hour * 60 - actual.minute
    return min(abs(delta), 1440 - abs(delta))


def _region(leg):
    pair = {leg.origin, leg.destination}
    near = west.XINJIANG if leg.number.startswith("CZ") else west.PLATEAU
    return pair <= west.WEST and bool(pair & near)


def confirm(leg, item, allowed, now, *, reference_days=()):
    """Use only the page's explicit code. Fleet context may veto it."""
    if not item or not allowed:
        return None
    a, b, code, off, on = item
    carrier = leg.number[:2]
    model = MODELS.get(carrier, {}).get(code)
    if (not model or model not in allowed or leg.source != "airline_" + carrier.lower()
            or not re.fullmatch(r"(CZ|TV)[0-9]{3,4}", leg.number)
            or leg.registration or leg.model or (leg.origin, leg.destination) != (a, b)
            or not _region(leg) or not history.valid(leg.day, west.receipt(leg))
            or leg.landed > now - timedelta(minutes=5)):
        return None
    evidence = {}
    offsets = sorted((_clock_error(off, leg.departed), _clock_error(on, leg.landed)))
    if offsets[1] > 1:
        # One exact time plus one two-minute difference needs a second,
        # independently identified date on this very table and sector.
        dates = sorted(d for d in set(reference_days)
                       if 0 < abs((date.fromisoformat(d) - leg.scheduled.date()).days) <= DAYS)
        if offsets != [0, 2] or not dates:
            return None
        evidence = dict(equipment_departure=off, equipment_arrival=on, date_crosschecks=dates)
    return observed(
        leg.number, leg.day, a, b, model, "trip_history", now, status="landed",
        movement_source=leg.source, model_source="trip_history", equipment_code=code,
        equipment_provider="Trip.com / VariFlight", equipment_edition="www", evidence_url=HOME,
        dep_time_sched=leg.scheduled.strftime("%H:%M"),
        dep_time_actual=leg.departed.strftime("%H:%M"), arr_time_actual=leg.landed.strftime("%H:%M"),
        dep_date_actual=str(leg.departed.date()), arr_date_actual=str(leg.landed.date()), **evidence)


def _reference(row, leg):
    """Only a dated, identified aircraft can be a control. Never use our own output."""
    if (row.get("flight_date") != leg.day or flight_identity(row.get("flight_no", "")) != leg.number
            or row.get("source") not in {leg.source, "verified_history"}
            or row.get("movement_source", row.get("source")) != leg.source
            or row.get("model_source") == "trip_history"
            or (row.get("source") == "verified_history"
                and row.get("model_source") not in {"tar1090", "airframe_reference"})
            or row.get("status") != "landed"
            or (leg.model and west.FULL_TYPES.get(leg.model, leg.model) != row.get("actual_aircraft"))
            or not re.fullmatch(r"B-[0-9][0-9A-Z]{3}", row.get("registration") or "")
            or not re.fullmatch(r"[0-9A-F]{6}", row.get("icao_hex") or "")):
        return False
    return (row.get("origin") == leg.origin and row.get("destination") == leg.destination
            and row.get("dep_date_actual") == str(leg.departed.date())
            and row.get("arr_date_actual") == str(leg.landed.date())
            and row.get("dep_time_actual") == leg.departed.strftime("%H:%M")
            and row.get("arr_time_actual") == leg.landed.strftime("%H:%M"))


def _tv_fleet(samples, day):
    """Reject types absent from recent, independently identified TV movements."""
    nearby = defaultdict(list)
    by_tail, by_hex = defaultdict(set), defaultdict(set)
    for model, values in samples.items():
        for d, fn, tail, hx in values:
            if abs((d - day).days) <= 7:
                nearby[model].append((d, fn, tail, hx))
                by_tail[tail].add((hx, model))
                by_hex[hx].add((tail, model))
    allowed = set()
    for model, values in nearby.items():
        if (model in MODELS["TV"].values()
                and len({v[2] for v in values}) >= 3
                and len({v[0] for v in values}) >= 2 and len({v[1] for v in values}) >= 2
                and all(len(by_tail[t]) == len(by_hex[h]) == 1 for _, _, t, h in values)):
            allowed.add(model)
    return frozenset(allowed)


def eligible(directory, days, now, airports, current, events):
    """Return corroborated gaps and independent controls, without modifying any file."""
    targets, pending, controls = {}, defaultdict(list), {}
    days = sorted(days)
    if not days:
        return targets, controls
    # Require a unique CZ fleet receipt with all three *exact* times before
    # consulting the surrounding fleet sample (whose public times omit seconds).
    root = directory.parent
    layouts = set()

    def add_control(day, row, model):
        key = day, row[0]
        value = tuple(row[:6]), model
        # Never let iteration order choose between different legs or models.
        controls[key] = value if controls.get(key, value) == value else None

    for day, row, identity in cz_context._samples([root], days[0], days[-1]):
        if identity:
            add_control(day, row, identity[1])
        else:
            layouts.add(row[:6])
    queued = {(e["flight_date"], flight_identity(e["flight_no"])) for e in events}
    tv_samples, tv_routes = defaultdict(set), defaultdict(set)
    for day in days:
        path = directory / (day + ".json")
        today = day == str(now.date())
        if not today and not path.is_file():
            continue
        legs = western_tracks.receipts(directory, day, airports, now)
        if not legs:
            continue
        counts = Counter(leg.number for leg in legs)
        by_origin = {(leg.number, leg.origin): leg for leg in legs}
        for leg in legs:
            if leg.source == "airline_tv":
                tv_routes[leg.number].add((leg.origin, leg.destination))
        # Even an unassigned aircraft, a pending route or an ICAO alias
        # blocks a type-only addition for this number and day.
        rows = current if today else read_rows(path.read_bytes(), day)
        known = set()
        for r in rows:
            fn = flight_identity(r["flight_no"])
            known.add(fn)
            leg = by_origin.get((fn, r.get("origin")))
            if leg and _reference(r, leg):
                model = r.get("actual_aircraft")
                if leg.source == "airline_tv":
                    tv_samples[model].add((leg.scheduled.date(), fn, r["registration"], r["icao_hex"]))
                if counts[fn] == 1:
                    add_control(day, west.receipt(leg), model)
        for leg in legs:
            fn = leg.number
            if (counts[fn] != 1 or fn in known or (day, fn) in queued or leg.model or not _region(leg)):
                continue
            if leg.source == "airline_cz":
                receipt = tuple(west.receipt(leg)[:6])
                if receipt not in layouts:
                    continue
                pending[fn].append(history.compact(day, receipt))
            targets[day, fn] = leg
    ctx = cz_context.context([root], pending, str(now.date()))
    gaps = defaultdict(list)
    fleet = {day: _tv_fleet(tv_samples, date.fromisoformat(day)) for day in days}
    for (day, fn), leg in targets.items():
        if leg.source == "airline_tv":
            # TV's status page can join several legs into a single row.
            if len(tv_routes[fn]) == 1 and fleet[day]:
                gaps[fn].append((leg, fleet[day]))
        else:
            sample = ctx.get("/".join((fn, day, leg.origin, leg.destination)))
            if sample and sample[1] in MODELS["CZ"].values():
                gaps[fn].append((leg, frozenset({sample[1]})))
    return dict(gaps), controls


def matches(number, facts, gaps, controls, now):
    """A contradiction with a known in-flight identity vetoes the whole lookup."""
    references = defaultdict(set)
    for day, (a, b, code, off, on) in facts.items():
        if (day, number) not in controls:
            continue
        ref = controls[day, number]
        if not ref:
            return []
        row, model = ref
        if (row[0] != number or tuple(row[1:3]) != (a, b) or row[3][:10] != day):
            continue
        offsets = sorted((_clock_error(off, datetime.fromisoformat(row[4])),
                          _clock_error(on, datetime.fromisoformat(row[5]))))
        if offsets[1] <= 1 or offsets == [0, 2]:
            if MODELS[number[:2]].get(code) != model:
                return []
            if offsets[1] <= 1:
                references[a, b, code].add(day)
    result = []
    for leg, sample in gaps.get(number, ()):
        item = facts.get(leg.day)
        if item and leg.number == number:
            event = confirm(leg, item, sample, now, reference_days=references[tuple(item[:3])])
            if event:
                result.append(event)
    return result


class Unavailable(ValueError):
    """No retry until the source allows it, at least a day after a refusal."""

    def __init__(self, reason, retry_after=""):
        super().__init__(reason)
        self.retry_after = retry_after


async def _read(client, url, media, limit):
    data = bytearray()
    async with client.stream("GET", url, follow_redirects=False) as response:
        if response.status_code != 200:
            raise Unavailable(f"HTTP {response.status_code}", response.headers.get("Retry-After", ""))
        if response.headers.get("Content-Type", "").split(";")[0].strip().lower() != media:
            raise Unavailable("Content-Type")
        async for block in response.aiter_bytes(32768):
            data.extend(block)
            if len(data) > limit:
                raise Unavailable("Size")
    return data.decode("utf-8-sig")


async def fetch(client, number, today):
    if not re.fullmatch(r"(CZ|TV)[0-9]{3,4}", number):
        raise ValueError("Invalid carrier")
    url = HOME + "flights/status-" + number.lower() + "/"
    directives = await _read(client, HOME + "robots.txt", "text/plain", 100000)
    rules = RobotFileParser()
    rules.parse(directives.splitlines())
    if ("user-agent:" not in directives.lower() or not rules.can_fetch(AGENT, url)
            or rules.crawl_delay(AGENT) or rules.request_rate(AGENT)):
        raise Unavailable("Robots")
    client.cookies.clear()
    page = await _read(client, url, "text/html", 750000)
    return parse(page, number, today)


def _retry(now, header):
    minimum = now + timedelta(days=1)
    try:
        until = now + timedelta(seconds=int(header)) if header.isdigit() else parsedate_to_datetime(header)
        return max(minimum, until.astimezone(now.tzinfo))
    except (TypeError, ValueError, OverflowError, OSError):
        return minimum


def _choose(gaps, recent, now):
    # Keep alternating same-day priority. Give a number its last chance
    # before its oldest eligible service day falls off the public table.
    today = str(now.date())
    expires = str(now.date() - timedelta(days=DAYS))
    due = [fn for fn in gaps if recent.get(fn, "") <= (now - timedelta(days=2)).isoformat()]

    def rank(fn):
        dates = {leg.day for leg, _ in gaps[fn]}
        return (bool(now.hour % 2 and today not in dates), expires not in dates,
                recent.get(fn, ""), -len(dates), fn)

    return min(due, key=rank, default=None)


async def review(now, state, directory, current, airports, events, retention=30):
    """One optional lookup per hour across collector retries. Never delay the main job."""
    track = state.setdefault("equipment_history", {})
    stamp = now.isoformat(timespec="seconds")
    if (not airports or track.get("hour") == stamp[:13] or track.get("retry_at", "") > stamp
            or track.get("last_try", "") > (now - timedelta(minutes=45)).isoformat()):
        return
    track.update(hour=stamp[:13], requested=0, matched=0)
    recent = {k: v for k, v in track.get("recent", {}).items()
              if v > (now - timedelta(days=7)).isoformat()}
    track["recent"] = recent
    limit = min(retention, DAYS) if retention > 0 else DAYS
    days = [str(now.date() - timedelta(days=i)) for i in range(limit + 1)]
    gaps, controls = eligible(directory, days, now, airports, current, events)
    number = _choose(gaps, recent, now)
    if not number:
        return
    recent[number] = stamp
    track.update(last_try=stamp, requested=1, number=number)
    try:
        agent = f"{AGENT}/1.0 (+https://github.com/crt2050618/Carol-Rail-Trans)"
        async with httpx.AsyncClient(timeout=5, headers={"User-Agent": agent}) as client:
            facts = await fetch(client, number, now.date())
        result = matches(number, facts, gaps, controls, now)
        events.extend(result)
        track.update(last_ok=stamp, matched=len(result))
        track.pop("error", None)
        track.pop("retry_at", None)
    except Unavailable as exc:
        track.update(error=str(exc), retry_at=_retry(now, exc.retry_after).isoformat(timespec="seconds"))
    except (httpx.HTTPError, ValueError) as exc:
        delay = timedelta(days=1) if isinstance(exc, ValueError) else timedelta(hours=3)
        track.update(error=type(exc).__name__, retry_at=(now + delay).isoformat(timespec="seconds"))
