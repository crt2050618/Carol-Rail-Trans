"""Corroborate a completed western CZ leg with an explicit historical type.

Use one public status lookup per hour at most, for this non-commercial project.
Trip.com / VariFlight supply an independent check, never an airline movement
or an aircraft identity. Keep no page, timetable, cookie or personal data.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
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
MODELS = {"7M8": "B38M", "738": "B738", "73H": "B738"}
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
    if (not (p.title or "").startswith(f"China Southern Airlines {number} Flight Status")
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
        if (duplicate or len(row) != 7 or row[-1] != "Arrived" or row[3] not in MODELS
                or not all(CLOCK.fullmatch(t) for t in row[4:6])):
            continue
        pair = [re.search(r"\(([A-Z]{3})\)$", v) for v in row[1:3]]
        if all(pair):
            found[day] = (pair[0][1], pair[1][1], row[3], row[4], row[5])
    return {day: item for day, item in found.items() if item}


def _within(clock, actual):
    if not isinstance(clock, str) or not CLOCK.fullmatch(clock):
        return False
    delta = int(clock[:2]) * 60 + int(clock[3:]) - actual.hour * 60 - actual.minute
    return min(abs(delta), 1440 - abs(delta)) <= 1


def confirm(leg, item, context, now, *, edition="www", provider="Trip.com / VariFlight"):
    """Use the airline's clocks. The nearby fleet sample can only veto a match."""
    if not item or not context:
        return None
    a, b, code, off, on = item
    model = MODELS.get(code)
    if (not model or leg.source != "airline_cz" or not re.fullmatch(r"CZ[0-9]{3,4}", leg.number)
            or leg.registration or leg.model or (leg.origin, leg.destination) != (a, b)
            or not {a, b} <= west.WEST or not {a, b} & west.XINJIANG
            or not history.valid(leg.day, west.receipt(leg))
            or leg.landed > now - timedelta(minutes=5)
            or not _within(off, leg.departed) or not _within(on, leg.landed)
            or context[1] != model):
        return None
    return observed(
        leg.number, leg.day, a, b, model, "trip_history", now, status="landed",
        movement_source=leg.source, model_source="trip_history", equipment_code=code,
        equipment_provider=provider, equipment_edition=edition, evidence_url=HOME,
        dep_time_sched=leg.scheduled.strftime("%H:%M"),
        dep_time_actual=leg.departed.strftime("%H:%M"), arr_time_actual=leg.landed.strftime("%H:%M"),
        dep_date_actual=str(leg.departed.date()), arr_date_actual=str(leg.landed.date()))


def eligible(directory, days, now, airports, current, events):
    """Return layout-checked gaps and independent controls, without modifying any file."""
    targets, pending, controls = {}, defaultdict(list), {}
    days = sorted(days)
    if not days:
        return targets, controls
    # Require a unique CZ fleet receipt with all three *exact* times before
    # consulting the surrounding fleet sample (whose public times omit seconds).
    root = directory.parent
    layouts = set()
    for day, row, identity in cz_context._samples([root], days[0], days[-1]):
        if identity:
            controls[day, row[0]] = row, identity[1]
        else:
            layouts.add(row[:6])
    queued = {(e["flight_date"], flight_identity(e["flight_no"])) for e in events}
    for day in days:
        path = directory / (day + ".json")
        today = day == str(now.date())
        if not today and not path.is_file():
            continue
        legs = western_tracks.receipts(directory, day, airports, now)
        counts = Counter(l.number for l in legs)
        for leg in legs:
            fn, a, b = leg.number, leg.origin, leg.destination
            receipt = tuple(west.receipt(leg)[:6])
            if (counts[fn] != 1 or (day, fn) in queued or receipt not in layouts or leg.model
                    or not {a, b} <= west.WEST or not {a, b} & west.XINJIANG):
                continue
            targets[day, fn] = leg
            pending[fn].append(history.compact(day, receipt))
    ctx = cz_context.context([root], pending, str(now.date()))
    grouped = defaultdict(list)
    for (day, fn), leg in targets.items():
        sample = ctx.get("/".join((fn, day, leg.origin, leg.destination)))
        if sample and sample[1] in MODELS.values():
            grouped[day].append((leg, sample))
    gaps = defaultdict(list)
    for day, items in grouped.items():
        rows = current if day == str(now.date()) else read_rows((directory / (day + ".json")).read_bytes(), day)
        # This source is fill-only. Preserve even a route-less or pending
        # observation and block all aliases and possible connecting sectors.
        known = {flight_identity(r["flight_no"]) for r in rows}
        for leg, sample in items:
            if leg.number not in known:
                gaps[leg.number].append((leg, sample))
    return dict(gaps), controls


def matches(number, facts, gaps, controls, now):
    """A contradiction with a known in-flight identity vetoes the whole lookup."""
    for day, (a, b, code, off, on) in facts.items():
        ref = controls.get((day, number))
        if ref:
            row, model = ref
            if (row[1:3] == (a, b) and _within(off, datetime.fromisoformat(row[4]))
                    and _within(on, datetime.fromisoformat(row[5])) and MODELS.get(code) != model):
                return []
    return [event for leg, sample in gaps.get(number, ())
            if leg.number == number and (event := confirm(leg, facts.get(leg.day), sample, now))]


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
    if not re.fullmatch(r"CZ[0-9]{3,4}", number):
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
    # Rotate over all numbers. Prefer the current day in alternate hours
    # and flights with more gaps on the remaining passes.
    due = [fn for fn in gaps if recent.get(fn, "") <= (now - timedelta(days=2)).isoformat()]
    def rank(fn):
        current = any(leg.day == str(now.date()) for leg, _ in gaps[fn])
        return (not current if now.hour % 2 else False, recent.get(fn, ""), -len(gaps[fn]), fn)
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
