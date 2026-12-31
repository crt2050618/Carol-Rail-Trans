"""Dated public airline arrivals kept separate from aircraft observations.

Only completed individual legs accepted by the board parser enter this store.
A successful empty search is useful for planning retries, never a cancellation
or a flight. The Pages builder and desktop read the same compact representation.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import json
import re
from functools import lru_cache

BJT = timezone(timedelta(hours=8))
# 32 original service-day misses, 30 distinct number/direction combinations.
# These are search hints. They confer no evidence of a flight on another date.
WATCH = frozenset(tuple(x.split("/")) for x in """
3U8627/CTU/LZY 3U8275/XIY/AKU 3U8693/CTU/LXA 3U8699/CTU/LXA 3U8633/CKG/LXA
TV9874/XNN/LXA TV9882/CTU/LXA TV9867/CTU/XNN TV9730/CTU/LZY
TV9844/LXA/CKG TV6083/XNN/YUS TV9957/LXA/CTU TV9884/BPX/LXA
CZ6809/URC/KHG CZ6952/URC/HTN CZ6831/URC/TWC CZ6810/KHG/URC
CZ6972/URC/YIN CZ6812/HTN/URC CZ8604/KHG/URC
CA4403/CTU/LXA CA8172/CIF/HET CA4417/CTU/KMG CA4423/CTU/LZY
DR6509/KMG/LUM DR5357/KMG/LUM MU5972/LUM/KMG MU2313/XNN/YUS
GJ8667/INC/URC EU2240/LXA/TFU
""".split())
BOARDS = {"3U", "CZ", "TV"}


def targets(source, query):
    return sorted(fn for fn, a, b in WATCH
                  if fn[:2] == source[-2:].upper() and query in (fn, a+b))


def valid(day, item):
    """Validate local/cache data too. Never promote a schedule to an arrival."""
    try:
        fn, a, b, scheduled, dep, arr, model, tail = item
        if not all(isinstance(field, str) for field in item):
            return False
        times = [datetime.fromisoformat(v) for v in (scheduled, dep, arr)]
        start, takeoff, landed = times
        return bool(fn[:2] in BOARDS and re.fullmatch(r"[0-9A-Z]{2}\d{3,4}", fn)
                    and re.fullmatch("[A-Z]{3}", a) and re.fullmatch("[A-Z]{3}", b) and a != b
                    and all(t.utcoffset() == timedelta(hours=8) for t in times)
                    and str(start.date()) == day
                    and -timedelta(hours=2) <= takeoff - start < timedelta(days=1)
                    and timedelta(minutes=10) <= landed - takeoff <= timedelta(hours=10)
                    and len(model) <= 48 and len(tail) <= 16)
    except (TypeError, ValueError, OverflowError):
        return False


def read_day(directory, day):
    if str(date.fromisoformat(day)) != day:
        raise ValueError("Invalid movement date")
    path = directory / (day + ".json")
    if not path.exists():
        return set(), set()
    return decode_day(path.read_bytes(), day)


def decode_day(content, day, *, merging=False):
    """Validate committed data and unmerged Git stages with the same schema."""
    saved = json.loads(content)
    if merging and (not isinstance(saved, dict) or set(saved) != {"day", "checked", "arrivals"}):
        raise ValueError("Unrecognized movement schema")
    if (not isinstance(saved, dict) or saved.get("day") != day
            or not isinstance(saved.get("checked"), list)
            or not isinstance(saved.get("arrivals"), list)
            or not all(isinstance(fn, str) and re.fullmatch(r"[A-Z0-9]{2}\d{3,4}", fn)
                       for fn in saved["checked"])
            or not all(isinstance(item, list) and valid(day, item) for item in saved["arrivals"])):
        raise ValueError("Invalid movement snapshot")
    return set(saved["checked"]), {tuple(item) for item in saved["arrivals"]}


def write_day(directory, day, checked, saved):
    from backend.services.cloud_git import write_snapshot

    lines = [json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in sorted(saved)]
    header = json.dumps({"day": day, "checked": sorted(checked)})
    write_snapshot(directory / (day + ".json"), header[:-1] + ', "arrivals": [\n'
                   + ",\n".join(lines) + "\n]}\n")


def store(directory, checks, now, retention=30):
    """Union immutable observations. Never replace a malformed existing file."""

    grouped = defaultdict(list)
    cutoff = str(now.date() - timedelta(days=retention)) if retention > 0 else ""
    for source, day, query, arrivals in checks:
        # Today's board is still changing. Persist completed, dated legs,
        # never a future departure or an empty same-day search as a final check.
        if cutoff <= day <= str(now.date()):
            grouped[day].append((source, query, arrivals))
    for day, changes in grouped.items():
        checked, saved = read_day(directory, day)
        size = len(checked), len(saved)
        for source, query, arrivals in changes:
            if day < str(now.date()):
                checked.update(targets(source, query))
            for item in arrivals:
                if (valid(day, item) and source == "airline_" + item[0][:2].lower()
                        and query in (item[0], item[1]+item[2])
                        and datetime.fromisoformat(item[5]) <= now + timedelta(minutes=2)):
                    saved.add(tuple(item))
                    if day == str(now.date()) and tuple(item[:3]) in WATCH:
                        checked.add(item[0])
        if size == (len(checked), len(saved)):
            continue
        directory.mkdir(parents=True, exist_ok=True)
        write_day(directory, day, checked, saved)
    if cutoff:
        for path in directory.glob("????-??-??.json"):
            if path.stem < cutoff and re.fullmatch(r"\d{4}-\d\d-\d\d", path.stem):
                path.unlink()


def unambiguous(arrivals):
    """Keep conflicting receipts on disk, never show two times for one departure."""
    groups = defaultdict(set)
    for entry in sorted(arrivals):
        groups[entry[:2]].add(entry[:6])
    return {next(iter(items)) for items in groups.values() if len(items) == 1}


def compact(day, arrival):
    fn, a, b, _, takeoff, landed = arrival
    def clock(raw):
        stamp = datetime.fromisoformat(raw)
        delta = (stamp.date() - date.fromisoformat(day)).days
        return stamp.strftime("%H:%M") + (f"({delta:+d})" if delta else "")
    return [day, a, b, clock(takeoff), clock(landed)]


def summarize(day, checked, arrivals, typed):
    """Denominator consists only of independently timed airline arrivals."""
    legs = {r[:3] for r in arrivals}
    found = legs & typed
    return dict(day=day, arrivals=len(legs), identified=len(found),
                watch_checked=len({fn for fn, _, _ in WATCH if fn in checked}),
                watch_arrivals=len(legs & WATCH), watch_identified=len(found & WATCH),
                watch_observed=len(typed & WATCH))


def recent(days, today):
    start = str(today - timedelta(days=14))
    items = [s for s in days if start <= s["day"] < str(today)]
    return {"days": sorted(items, key=lambda s: s["day"], reverse=True),
            "watch_total": len(WATCH), "watch_supported": sum(k[0][:2] in BOARDS for k in WATCH),
            "arrivals": sum(i["arrivals"] for i in items),
            "identified": sum(i["identified"] for i in items)}


@lru_cache(maxsize=64)
def _day_cache(path, modified_ns, size):
    # The two metadata fields invalidate a cached file on a sync/checkout.
    return frozenset(read_day(path.parent, path.stem)[1])


def _local_arrivals(roots, cutoff, today, fn=None):
    """Resolve conflicts across mirrors before filtering by destination."""
    dated = defaultdict(set)
    for directory in roots:
        for path in directory.glob("????-??-??.json"):
            if not cutoff <= path.stem <= today:
                continue
            try:
                stat = path.stat()
                arrivals = _day_cache(path, stat.st_mtime_ns, stat.st_size)
            except (OSError, ValueError):
                continue
            dated[path.stem].update(r for r in arrivals if not fn or r[0] == fn)
    for day, rows in dated.items():
        for item in unambiguous(rows):
            yield day, item


def local_pending(roots, fn, cutoff, today, typed):
    """Union the checkout and the desktop sync mirror. Do not write to SQLite."""
    return sorted(compact(day, item) for day, item in _local_arrivals(roots, cutoff, today, fn)
                  if (day, item[1], item[2]) not in typed)


def route_pending(roots, pairs, cutoff, today, typed):
    """Same compact shape as Pages. Suppress only the matching dated, identified leg."""
    pending = defaultdict(list)
    for day, item in _local_arrivals(roots, cutoff, today):
        if item[1:3] in pairs and (day, *item[:3]) not in typed:
            pending[item[0]].append(compact(day, item))
    return {fn: sorted(rows) for fn, rows in sorted(pending.items())}
