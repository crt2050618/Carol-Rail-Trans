"""Same-day airline board lookups within the existing per-carrier daily limits.

These are query hints, never flight schedules. The initial BJT polling times
come from the 83 CZ/TV directions with untyped arrivals on 20–29 Dec 2026
and a separate set of western Sichuan Airlines routes with actual arrivals.
A second time covers busy routes. '+' reserves a next-day check for late legs.
"""
from collections import defaultdict
from datetime import datetime, timedelta
import re
from statistics import median

from backend import movement_history as history


PAIRS = {
    "airline_3u": """
CTULXA/1110/2020+ LXACTU/1410/2300+ CTULZY/1010/1300 LZYCTU/1200/1450
CKGLXA/1400 LXACKG/2010 XIYAKU/1630 AKUXIY/2120 TFULXA/1120/1910 LXATFU/1440/2200
TFULZY/1010 LZYTFU/1300 TFUXNN/1820 XNNTFU/1750 XIYLXA/2030 LXAXIY/2250+
TFUYIN/1530 YINTFU/2000
""",
    "airline_cz": """
AATURC/1020/1750 AKUURC/0930/1900+ CIFHET/0900 CKGURC/1520/2100 CTUURC/2050 HETURC/1640+
HTNURC/1010/1910+ KCAURC/1820/2240 KHGURC/1000/2100+ KMGURC/1240+ KRLTFU/1310 KRLURC/1530
KWEURC/2300+ LHWURC/1640/2300+ QSZURC/1300+ TCGURC/1140 TFUURC/1730 TWCURC/1500
URCAAT/0850/2300 URCAKU/1020/2140+ URCCKG/1330/1950 URCCTU/1540 URCHET/1920 URCHTN/1320/2110+
URCKCA/1630 URCKHG/1100/2300+ URCKMG/2300 URCKRL/2300 URCKWE/1410 URCLHW/2010
URCQSZ/2230 URCTCG/0950 URCTFU/1250 URCTWC/1250 URCYIN/1030/2110+ URCYTW/1520
XNNKWE/1840 YINURC/0930/2300 YTWURC/1750
ACFURC/1950 URCACF/1730 URCXIY/2220+ XIYURC/2210+
""",
    "airline_tv": """
BPXCTU/1120 BPXKMG/1350 BPXLXA/1120 CKGLXA/1710 CKGRKZ/1000 CTUBPX/0920
CTULXA/1020/2240 CTULZY/0930 CTURKZ/0940 CTUXNN/1420 DLUMIG/1730 DZHLXA/1700
GOQXNN/1820 GYSLXA/1700 KMGBPX/0910 LJGLXA/1820 LJGTCZ/1320 LXABPX/1120
LXACKG/2300 LXACTU/0920/2300 LXADZH/1820 LXAGYS/1750 LXALJG/1140 LXALZO/1320
LXAMIG/0920 LXANAO/1450 LXAXNN/1350 LXAYBP/1750 LZOLXA/2250 LZYCTU/1140
MIGDLU/1520 MIGLXA/1930 NAOLXA/2300+ RKZCKG/1310 RKZCTU/1210 SYMZAT/2000
TCZLJG/1510 XNNCTU/1720/2020 XNNGOQ/1630 XNNLXA/2300+ XNNYUS/0940/1410 YBPLXA/1550
YUSXNN/1130/1600 ZATSYM/1810
BPXXIY/1240 DLUYBP/1320 LXAXIY/1510 NGQTFU/1550 TFUNGQ/1150 XIYBPX/1010
XIYLXA/2300+ XIYXNN/1650 XNNXIY/1930 XUZYBP/2000 YBPDLU/2150 YBPKMG/2250+ YBPXUZ/1645
""",
}
LIMIT = 144
CORE_HISTORY = 10
BASE_HISTORY = CORE_HISTORY + 16 + 8  # core, gap review and rotating discovery
DELAY_RETRIES = 8
EVENING_RETRIES = 2
AIRBORNE_RETRIES = 2
LAST_RECHECK = 23 * 60 + 30
RECHECK_INTERVAL = 40


def capacity(source):
    return 2 * LIMIT if source == "airline_3u" else LIMIT


def _limit(watch):
    return capacity(watch.get("source"))  # older CZ/TV checkpoints have no source


def _windows(source, airports):
    for entry in PAIRS.get(source, "").split():
        pair, *clocks = entry.rstrip("+").split("/")
        if pair[:3] in airports and pair[3:] in airports:
            yield pair, [int(v[:2])*60 + int(v[2:]) for v in clocks], entry.endswith("+")


def _recent(source, today, directory, flights=None):
    """Group completed arrivals by direction and service day. Ignore broken mirrors."""
    times = defaultdict(lambda: defaultdict(list))
    for age in range(1, 8):
        day = str(today - timedelta(days=age))
        try:
            _, rows = history.read_day(directory.parent / "movements", day)
        except (ValueError, OSError):
            continue
        for fn, a, b, _, _, arr in history.unambiguous(rows):
            if fn[:2] == source[-2:].upper():
                at = datetime.fromisoformat(arr)
                minute = at.hour * 60 + at.minute + 1440 * (arr[:10] != day)
                times[a+b][day].append(minute)
                if flights is not None:
                    flights[a+b][fn][day] = minute
    return times


def _late_cz_first(follow, flights, yesterday, previous):
    """Reorder only the existing follow-ups. A recurring time never proves a flight."""
    pinned = set(previous["failed"]) | {p for _, p in previous["pending"]}
    departures = previous.get("departures") or {}
    if not isinstance(departures, dict):
        return follow
    early, later = [], []
    for pair in follow:
        numbers = flights.get(pair)
        if not numbers or pair in pinned:
            continue
        if any(yesterday not in days and sum(at >= 23 * 60 for at in days.values()) >= 2
               for days in numbers.values()):
            early.append(pair)
        elif (all(yesterday in days for days in numbers.values())
              and any(len(days) > 1 for days in numbers.values())
              and not departures.get(pair)):
            later.append(pair)
    # Keep all other positions intact, including retries and incomplete directions.
    movable = set(early + later)
    ordered = iter(early + later)
    return [next(ordered) if pair in movable else pair for pair in follow]


def _checkpoints(recent, pending, budget, *, long_gaps=False):
    """Prefer long gaps between polls with repeated arrivals in the prior week."""
    slots = defaultdict(list)
    for at, pair in pending:
        slots[pair].append(at)

    def best(pair):
        visits = slots[pair]
        points = [(day, minute) for day, values in recent[pair].items()
                  for minute in values if minute <= 1390]
        # Allow five minutes to post an arrival. Cap the benefit per flight
        # at six hours so one unusually late flight cannot drive the plan.
        waits = [(day, m, min([360] + [t - m for t in visits if t >= m + 5]))
                 for day, m in points]
        options = []
        for at in {(m + 24) // 10 * 10 for _, m in points}:
            if at > 1400 or min(abs(at - t) for t in visits) < 90:
                continue
            if long_gaps:
                # Split a busy direction's long wait. Require a later service
                # in the history as well as a later visit still on the plan.
                following = min((t for t in visits if t > at), default=at)
                if (at > 19 * 60 or following - at < 180
                        or not any(m >= at + 90 for _, m in points)):
                    continue
            # Aim to catch arrivals within two hours and save at least
            # 90 minutes on two different days. No predicted flight rows.
            gains = [(day, lag - (at - m)) for day, m, lag in waits
                     if 10 <= at - m <= 120 and lag - (at - m) >= 90]
            if len({day for day, _ in gains}) >= 2:
                options.append((sum(minutes for _, minutes in gains), at))
        return max(options, default=(0, 0))

    choices = {p: best(p) for p in slots}
    added = []
    while choices and len(added) < budget:
        candidates = choices
        if long_gaps and len(added) < 2:
            # Reserve the first two opportunities for directions that
            # would otherwise go without a check until much later.
            initial = [p for p, (gain, at) in choices.items()
                       if gain and at <= 16 * 60 and at < min(slots[p])]
            candidates = initial or choices
        pair = max(candidates, key=lambda p: (choices[p][0], p))
        score, at = choices.pop(pair)
        if not score:
            break
        slots[pair].append(at)
        added.append([at, pair])
        if not long_gaps and sum(p == pair for _, p in added) < 2:
            choices[pair] = best(pair)
    return sorted(added)


def _standby(recent, pending, earlier):
    """One alternative between existing visits, not another reserved check."""
    taken = {p for _, p in earlier}
    visits = defaultdict(list)
    for t, p in pending:
        if p not in taken:
            visits[p].append(t)
    busy = [(t, p) for p, times in visits.items() if len(times) > 1 for t in times]
    for t, p in _checkpoints(recent, busy, len(visits), long_gaps=True):
        # Allow one more sweep for the board to publish a late arrival.
        at = t + 10
        following = min((v for v in visits[p] if v > t), default=0)
        if min(visits[p]) < t and at <= 19 * 60 and following >= at + 180:
            return [at, p]


def _reuse_overlap(watch, now, pair, due_at):
    """Move only a slot that due() would skip and record() would remove."""
    standby = watch.get("standby")
    if (not isinstance(standby, list) or len(standby) != 2 or type(standby[0]) is not int
            or not isinstance(standby[1], str) or watch.get("day") != str(now.date())
            or watch.get("source") not in ("airline_cz", "airline_tv")):
        return
    at, other = standby
    minute = now.hour * 60 + now.minute
    following = next((t for t, p in watch["pending"] if p == other), 0)
    if (other == pair or other not in watch["checked"] or minute >= at
            or following < at + 180):
        return
    # Keep the original expiry as an upper bound. A visit up to 60 minutes
    # before t clears this hint, one during its 40-minute window wins in due().
    for i, (t, p) in enumerate(watch.get("earlier", ())):
        if p == pair and at < t and t - 60 <= due_at <= t + 40:
            watch["earlier"][i] = watch.pop("standby")
            watch["earlier"].sort()
            return


def _reserved(follow):
    # Ten core jobs, late pairs, gap review, discovery and delay retries.
    return BASE_HISTORY + len(follow) + DELAY_RETRIES


def _closing_pairs(source, now, airports, previous, night, *, stopovers=False):
    """Only use spare slots after retries, regular checks and daytime reservations."""
    if source not in PAIRS or not 15 <= now.hour * 60 + now.minute < 120:
        return set()
    yesterday = str(now.date() - timedelta(days=1))
    if previous.get("day") != yesterday:
        return set()
    jobs = night.get("jobs", [])
    if night.get("cursor", 0) != len(jobs):
        return set()
    asked = {q for q, age in jobs if age == 1}
    extra = asked.intersection(night.get("radar_checks", ()))
    remaining = 4 - len(asked - extra)
    if (stopovers and len(extra) >= 3) or (not stopovers and remaining <= 0):
        return set()
    follow = set(previous.get("late", ())) | set(previous.get("failed", ()))
    follow.update(pair for _, pair in previous.get("pending", ()))
    windows = dict((pair, slots) for pair, slots, _ in _windows(source, airports))
    # Protect all fixed polls and retries plus the first two long-gap visits.
    # The four extra long-gap visits are optional. Give confirmed overnight
    # departures and stopovers priority over those, reserving both attempts.
    early = 2 if source in ("airline_cz", "airline_tv") else 6
    optional = 8 + 4 + AIRBORNE_RETRIES + EVENING_RETRIES + early
    needed = sum(map(len, windows.values())) + _reserved(follow) + optional
    if stopovers:
        # Keep both attempts for every outstanding airline takeoff notice.
        needed += 2 * max(remaining, 0)
    if night.get("requests", len(jobs)) + 2 + needed > capacity(source):
        return set()
    return follow & windows.keys()


def _open_departures(source, directory, yesterday, pairs, departures, asked=()):
    """Only use a dated takeoff without a corresponding arrival to order requests."""
    try:
        _, saved = history.read_day(directory.parent / "movements", yesterday)
    except (ValueError, OSError):
        return {}
    completed = {r[:2] for r in saved}
    candidates = {}
    for pair in sorted(pairs):
        reports = departures.get(pair)
        if not isinstance(reports, list):
            continue
        for item in reports:
            try:
                fn, off, seen = item
                if (not re.fullmatch(source[-2:].upper() + r"[0-9]{3,4}", fn)
                        or fn in asked or (fn, pair[:3]) in completed):
                    continue
                off, seen = (datetime.fromisoformat(t) for t in (off, seen))
                if (off.tzinfo != history.BJT or seen.tzinfo != history.BJT
                        or str(off.date()) != yesterday or off.date() != seen.date()
                        or not off <= seen < off + timedelta(hours=6)):
                    continue
                candidates[fn, pair[:3], pair[3:]] = off
            except (TypeError, ValueError, OverflowError):
                continue
    return candidates


def closing_flight(source, now, directory, airports, previous, night):
    """Use a vacant night slot to ask about an observed, still-unresolved departure."""
    pairs = _closing_pairs(source, now, airports, previous, night)
    if not pairs or not isinstance(previous.get("departures"), dict):
        return None
    yesterday = str(now.date() - timedelta(days=1))
    asked = {q for q, age in night.get("jobs", ()) if age == 1}
    candidates = _open_departures(source, directory, yesterday, pairs, previous["departures"], asked)
    if not candidates:
        return None
    # Historical durations only decide when to ask. A new dated airline
    # response must still prove each landing through the regular parser.
    durations = defaultdict(list)
    for age in range(2, 9):
        try:
            _, rows = history.read_day(directory.parent / "movements", str(now.date() - timedelta(days=age)))
        except (ValueError, OSError):
            continue
        for fn, a, b, _, dep, arr in history.unambiguous(rows):
            if (fn, a, b) in candidates:
                elapsed = datetime.fromisoformat(arr) - datetime.fromisoformat(dep)
                durations[fn, a, b].append(elapsed.total_seconds() / 60)
    ready = []
    for key, off in candidates.items():
        minutes = median(durations[key]) if durations[key] else 210
        due_at = off + timedelta(minutes=minutes + 15)
        if due_at <= now:
            ready.append((due_at, key[0]))
    return min(ready)[1] if ready else None


def late_numbers(source, now, directory, airports, previous, night):
    """Suggest numbers to check for an evening signal, never infer a flight."""
    if source != "airline_cz" or now.hour != 1:
        return []
    pairs = _closing_pairs(source, now, airports, previous, night, stopovers=True)
    if not pairs:
        return []
    root = directory.parent / "movements"
    try:
        _, saved = history.read_day(root, previous["day"])
    except (ValueError, OSError):
        return []
    done = {r[:2] for r in saved}
    skip = {q for q, age in night.get("jobs", ()) if age == 1}
    for field in ("departures", "cancellations"):
        reports = previous.get(field, {})
        if not isinstance(reports, dict):
            return []
        for pair, entries in reports.items():
            if pair in pairs and isinstance(entries, list):
                skip.update(row[0] for row in entries
                            if isinstance(row, list) and row and isinstance(row[0], str))
    times = defaultdict(list)
    for age in range(2, 9):
        day = now.date() - timedelta(days=age)
        try:
            _, rows = history.read_day(root, str(day))
        except (ValueError, OSError):
            continue
        for fn, a, b, _, _, arr in history.unambiguous(rows):
            if (re.fullmatch(r"CZ[0-9]{3,4}", fn) and fn not in skip and (fn, a) not in done
                    and a+b in pairs and arr[:10] == str(day + timedelta(days=1))):
                t = datetime.fromisoformat(arr)
                times[fn, a, b].append(t.hour * 60 + t.minute)
    due = [(median(values), fn) for (fn, _, _), values in times.items()
           if len(values) >= 2 and median(values) + 15 <= 60 + now.minute]
    return list(dict.fromkeys(fn for _, fn in sorted(due)))


def start(source, today, directory, airports, previous, used):
    flights = defaultdict(lambda: defaultdict(dict)) if source == "airline_cz" else None
    recent = _recent(source, today, directory, flights)
    pending, late = [], []
    for pair, slots, overnight in _windows(source, airports):
        times = [max(values) for values in recent[pair].values()]
        if len(times) >= 3:
            final = round(median(times)) + 25
            overnight = overnight or final >= 1380
            if final < 1440:
                # Revisit after later-than-usual landings. A partially observed
                # day must not move the final pass ahead of the original slot.
                slots[-1] = min(1380, max(slots[-1], final))
        if overnight:
            late.append(pair)
        pending.extend([minute, pair] for minute in slots)
    result = dict(source=source, day=str(today), pending=sorted(pending), total=len({p for _, p in pending}),
                  checked=[], late=late, failed=[], received=0, used=used)
    yesterday = str(today - timedelta(days=1))
    if previous.get("day") == yesterday:
        retries = set(previous["failed"]) | {p for _, p in previous["pending"]}
        result["follow"] = sorted(set(previous["late"]) | retries)
        if source == "airline_cz":
            result["follow"] = _late_cz_first(result["follow"], flights, yesterday, previous)
        elif source == "airline_tv" and retries:
            result["follow_retries"] = sorted(retries)
        # The new watch starts at 02:00, before some late takeoff notices expire.
        # Never roll them into today's departures or the next day's checks.
        if previous.get("departures") and isinstance(previous["departures"], dict):
            result["previous_departures"] = previous["departures"]
    # Keep the first ten history jobs, overnight work, sixteen gap queries,
    # eight regular searches and all eight delay retries ahead of extra polls.
    reserved = _reserved(result.get("follow", ()))
    budget = capacity(source) - used - len(pending) - reserved
    if budget > 0:
        extra = _checkpoints(recent, pending, min(8, budget))
        # Protect the original eight visits, four afternoon checks and
        # separate airborne/evening retries. Reuse only remaining capacity.
        room = budget - len(extra) - 4 - AIRBORNE_RETRIES - EVENING_RETRIES
        if source in ("airline_cz", "airline_tv") and room > 0:
            earlier = _checkpoints(recent, pending + extra, min(6, room), long_gaps=True)
            if earlier:
                result["earlier"] = earlier
                standby = _standby(recent, pending + extra, earlier)
                if standby:
                    result["standby"] = standby
        if extra:
            result["checkpoints"] = extra
            result["pending"] = sorted(pending + extra)
    return result


def extend_before_first_poll(source, watch, airports, cursor):
    """Adopt newly monitored directions on an existing early-morning plan.

    Do not rebuild the queue or forget overnight attempts on a deploy. Once
    today's airline polls have begun, let the next daily plan take over.
    """
    if not watch.get("total") or watch.get("checked") or watch.get("failed"):
        return
    windows = list(_windows(source, airports))
    if len(windows) <= watch["total"]:
        return
    scheduled = {p for _, p in watch["pending"]}
    new = [(p, times, late) for p, times, late in windows if p not in scheduled]
    # Keep the base history queue, all existing repeat visits and delay retries.
    protect = max(0, BASE_HISTORY + len(watch.get("follow", ())) - cursor)
    protect += DELAY_RETRIES + len(watch.get("earlier", ())) + 4 + AIRBORNE_RETRIES + EVENING_RETRIES
    available = capacity(source) - watch["used"] - len(watch["pending"]) - protect
    if sum(len(times) for _, times, _ in new) > available:
        return
    for pair, times, late in new:
        watch["pending"].extend([minute, pair] for minute in times)
        if late and pair not in watch["late"]:
            watch["late"].append(pair)
    watch["pending"].sort()
    watch["total"] = len(windows)


def promote(jobs, watch):
    """Keep previous-day catch-up work in the original queue, never request it twice."""
    follow = [[q, 1] for q in watch.get("follow", [])]
    others = [job for job in jobs if job not in follow]
    return (others[:CORE_HISTORY] + follow + others[CORE_HISTORY:])[:_limit(watch)]


def prioritize_tv_departures(source, now, directory, state):
    """Use the first available morning follow-ups for unresolved late TV departures."""
    # At the boundary, the first ten checks may already have closed a gap.
    # Never touch a started follow-up, a retry or a nonstandard recovery queue.
    if (source != "airline_tv" or state["cursor"] != CORE_HISTORY
            or state.get("attempts") or not 2 <= now.hour < 6):
        return
    watch = state["today_watch"]
    reports = watch.get("previous_departures")
    follow = watch.get("follow", [])
    jobs = state["jobs"]
    end = CORE_HISTORY + len(follow)
    if (not reports or not isinstance(reports, dict) or watch.get("day") != str(now.date())
            or jobs[CORE_HISTORY:end] != [[p, 1] for p in follow]):
        return
    yesterday = str(now.date() - timedelta(days=1))
    movable = set(follow) - set(watch.get("follow_retries", ()))
    waiting = _open_departures(source, directory, yesterday, movable, reports)
    if not waiting:
        return
    flights = defaultdict(lambda: defaultdict(dict))
    _recent(source, now.date(), directory, flights)
    # Defer a check only when every number observed in the past week already
    # has an arrival for yesterday and there is repeat evidence on the route.
    spare = [i for i, pair in enumerate(follow) if pair in movable and not reports.get(pair)
             and any(len(days) > 1 for days in flights[pair].values())
             and all(yesterday in days for days in flights[pair].values())]
    ordered = list(follow)
    for (_, a, b), _ in sorted(waiting.items(), key=lambda x: x[1], reverse=True):
        if not spare:
            break
        pos = ordered.index(a + b)
        if pos > spare[0]:
            slot = spare.pop(0)
            ordered[slot], ordered[pos] = ordered[pos], ordered[slot]
    if ordered != follow:
        watch["follow"] = ordered
        state["jobs"] = jobs[:CORE_HISTORY] + [[p, 1] for p in ordered] + jobs[end:]


def review_gaps(source, today, directory, airports, state):
    """Prioritize missing arrivals from yesterday within the existing history quota.

    Read the seven days before yesterday. Recent frequency and the same
    weekday are search hints only. Keep the cursor, pending retry and all
    early recovery work, including after a mid-day code update.
    """
    watch = state["today_watch"]
    day = str(today - timedelta(days=1))
    if watch.get("gap_review", {}).get("day") == day:
        return
    pairs = {p for p, _, _ in _windows(source, airports)}
    by_age = {}
    for age in range(1, 9):
        try:
            _, saved = history.read_day(directory.parent / "movements", str(today - timedelta(days=age)))
        except (ValueError, OSError):
            # Never treat a broken target day as a missing flight.
            if age == 1:
                return
            continue
        by_age[age] = {(fn, a+b) for fn, a, b, *_ in history.unambiguous(saved)
                       if fn[:2] == source[-2:].upper() and a+b in pairs}
    recurring = defaultdict(int)
    for age, legs in by_age.items():
        for key in legs - by_age[1]:
            recurring[key] += 1 + (age == 8)

    jobs = state["jobs"]
    # Keep the top ten, mandatory follow-ups and any retry in progress.
    fixed = max(min(len(jobs), CORE_HISTORY + len(watch.get("follow", ()))),
                state["cursor"] + int(bool(state.get("attempts"))))
    done = {q for q, age in jobs[:fixed] if age == 1}
    candidates = defaultdict(set)
    for (fn, pair), score in recurring.items():
        if score >= 2 and fn not in done and pair not in done:
            candidates[fn].add((fn, pair))
            candidates[pair].add((fn, pair))
    # Reserve room for regular discovery. A number may cover two
    # stopover legs, while a busy pair may cover several flight numbers.
    spare = LIMIT - watch["used"] - len(watch["pending"]) - (fixed - state["cursor"])
    budget = max(0, min(16, spare - 8))
    selected = []
    while candidates and len(selected) < budget:
        def priority(q):
            return (-sum(recurring[key] for key in candidates[q]), q.isalpha(), q)
        query = min(candidates, key=priority)
        selected.append(query)
        covered = candidates[query]
        candidates = {q: keys - covered for q, keys in candidates.items() if keys - covered}

    if selected:
        rest = [job for job in jobs[fixed:] if job[1] != 1 or job[0] not in selected]
        state["jobs"] = (jobs[:fixed] + [[q, 1] for q in selected] + rest)[:LIMIT]
    watch["gap_review"] = dict(day=day, selected=selected, checked=[], returned=0)


def record_gap(watch, query, day, legs):
    review = watch.get("gap_review", {})
    if (review.get("day") == day and query in review["selected"]
            and query not in review["checked"]):
        review["checked"].append(query)
        review["returned"] += len(legs)


def _spare_today(watch):
    # Leave room for all pending checks, unused delay retries, unfinished
    # yesterday reviews and at least four ordinary historical lookups.
    review = watch.get("gap_review", {})
    remaining = set(review.get("selected", ())) - set(review.get("checked", ()))
    retries = max(0, DELAY_RETRIES - len(watch.get("revisits", ())))
    return max(0, LIMIT - watch["used"] - len(watch["pending"]) - retries - len(remaining) - 4)


def afternoon(source, directory, now, watch):
    """Plan a few earlier checks for recurring, as yet unconfirmed arrivals."""
    minute = now.hour * 60 + now.minute
    if (source not in ("airline_cz", "airline_tv") or watch.get("day") != str(now.date())
            or not 960 <= minute <= 1250 or "afternoon" in watch):
        return
    budget = min(4, _spare_today(watch))
    if not budget:
        return
    next_visit = {}
    for at, pair in watch["pending"]:
        next_visit.setdefault(pair, at)
    # A missed first check or a soon-due poll already has priority.
    eligible = {p for p in watch["checked"] if next_visit.get(p, 0) >= minute + 160}
    earlier = defaultdict(set)
    carrier = source[-2:].upper()
    landed = set()
    for age in range(8):
        day = str(now.date() - timedelta(days=age))
        try:
            _, saved = history.read_day(directory.parent / "movements", day)
        except (ValueError, OSError):
            if not age:
                return
            continue
        for fn, a, b, _, _, arr in history.unambiguous(saved):
            if fn[:2] != carrier or a + b not in eligible:
                continue
            if not age:
                landed.add((fn, a + b))
            elif arr[:10] == day and (fn, a + b) not in landed:
                t = datetime.fromisoformat(arr)
                if t.hour * 60 + t.minute + 10 <= minute:
                    earlier[fn, a + b].add(age)
    # A matching weekday and a long wait increase priority. Never copy a
    # historical time or type into today's departures or arrivals.
    scores = defaultdict(int)
    for (_, pair), days in earlier.items():
        if len(days) >= 2:
            scores[pair] += (len(days) + 3 * (7 in days)) * min(360, next_visit[pair] - minute)
    selected = sorted(scores, key=lambda p: (-scores[p], p))[:budget]
    watch["afternoon"] = dict(selected=selected, checked=[])


def due(watch, now):
    """One check per pair per sweep, including after a late start or a long outage."""
    minute = now.hour * 60 + now.minute
    ready = []
    for when, pair in watch["pending"]:
        if when > minute:
            break
        if pair not in ready:
            ready.append(pair)
    # Under pressure, visit new directions first. Late repeats can still be
    # carried to tomorrow. Both sequential lookups count against the cap.
    ready.sort(key=lambda p: p in watch["checked"])
    limit = max(0, min(2, _limit(watch) - watch["used"]))
    scheduled = len(ready)
    extra = watch.get("afternoon")
    if extra and scheduled < limit and 960 <= minute <= 1250:
        # Only fill spare capacity. A delayed sweep can shrink the gap
        # enough to make an extra visit unnecessary.
        room = min(limit - len(ready), _spare_today(watch))
        for pair in extra["selected"]:
            if not room:
                break
            at = next((t for t, p in watch["pending"] if p == pair), 0)
            if pair not in extra["checked"] and at >= minute + 90:
                ready.append(pair)
                room -= 1
    # Fill only unused slots after scheduled checks and afternoon catch-up.
    if watch.get("earlier") and len(ready) < limit and watch.get("day") == str(now.date()):
        room = _early_room(watch, now) - (len(ready) - scheduled)
        for at, pair in watch["earlier"]:
            if len(ready) >= limit or room <= 0:
                break
            if not at <= minute <= at + 40 or pair in ready:
                continue
            following = next((t for t, p in watch["pending"] if p == pair), 0)
            if following >= minute + 90:
                ready.append(pair)
                room -= 1
    return ready[:limit]


def update_overview(status, directory, day, rows):
    """Show completed directions separately from real arrivals and identified types."""
    from backend.aviation_ref import AIRCRAFT_TYPES, flight_identity
    from backend.flight_dedupe import client_records
    from backend.flight_legs import visible_rows

    # A status merge can cross midnight. Never carry yesterday's counts forward.
    status.pop("western_today", None)
    feeds = status.get("movement_feed") or {}
    try:
        watches = {name: feeds.get(name, {}).get("today_watch") or {} for name in PAIRS}
        if not any(w.get("day") == day for w in watches.values()):
            return
        _, saved = history.read_day(directory.parent / "movements", day)
        arrivals = history.unambiguous(saved)
        candidates = [r for r in rows if r.get("flight_date", day) == day and
                      (r.get("flight_no") or "").startswith(("CZ", "TV", "CSN", "TBA", "3U", "CSC"))]
        typed = {(flight_identity(r["flight_no"]), r.get("origin"), r.get("destination"))
                 for r in visible_rows(client_records(candidates, day), day)
                 if r.get("source") != "demo" and r.get("actual_aircraft") in AIRCRAFT_TYPES}
        summary = {"day": day}
        for source, w in watches.items():
            carrier = source[-2:].upper()
            pairs = {entry[:6] for entry in PAIRS[source].split()}
            legs = {r[:3] for r in arrivals if r[0][:2] == carrier and r[1]+r[2] in pairs}
            live = w if w.get("day") == day else {}
            summary[carrier] = dict(directions=len(pairs),
                                    checked=len(pairs.intersection(live.get("checked", ()))),
                                    failed=len(pairs.intersection(live.get("failed", ()))),
                                    arrivals=len(legs), identified=len(legs & typed))
        status["western_today"] = summary
    except (AttributeError, OSError, KeyError, ValueError, TypeError, OverflowError):
        # Optional counters must never prevent collection or a conflict-free rebase.
        return


def pending_times(source, payload, pair, day):
    """Expected or scheduled clocks are polling hints only, never proof of flight."""
    clocks = []
    if source == "airline_3u":
        for r in payload:
            if (not isinstance(r, dict) or r.get("airlineCode") != "3U"
                    or r.get("deptCityCode") != pair[:3] or r.get("destCityCode") != pair[3:]
                    or r.get("deptFlightDate") != day or r.get("flightStatus") not in ("起飞", "计划", "延误")
                    or r.get("ata") or str(r.get("stopCode")) != "0" or r.get("stopairport")
                    or r.get("alternateFlightDetails")):
                continue
            # Do not attach an ETA to the scheduled day after a midnight delay.
            date, time = r.get("estimateDestDate"), r.get("eta")
            if not date or not time:
                date, time = r.get("destFlightDate"), r.get("sta")
            clocks.append(f"{date} {time}")
        return clocks
    if source == "airline_cz":
        for r in payload:
            if (isinstance(r, dict) and r.get("depArp") == pair[:3] and r.get("arvArp") == pair[3:]
                    and str(r.get("schDepDt", ""))[:10] == day and r.get("fltSts") != "CNL"
                    and not r.get("actArvDt") and not r.get("transArp")
                    and r.get("fltNr") == r.get("ocFltNr")):
                clocks.append(r.get("latestArvDt") or r.get("schArvDt"))
        return clocks
    for group in payload:
        if not isinstance(group, dict):
            continue
        for row in group.get("FlightLegInfo") or []:
            try:
                arr = row["ArrivalDateTime"]
                if (row["DepartureAirport"]["LocationCode"] == pair[:3]
                        and row["ArrivalAirport"]["LocationCode"] == pair[3:]
                        and row["DepartureDateTime"]["Scheduled"][:10] == day
                        and row.get("FlightStatus") not in ("取消", "CNL", "CANCELLED", "DIVERTED", "备降")
                        and not arr.get("Actual")):
                    clocks.append(arr.get("Estimated") or arr.get("Scheduled"))
            except (TypeError, KeyError, AttributeError):
                continue
    return clocks


def _evening_room(watch, now):
    if (watch.get("source") not in ("airline_cz", "airline_tv")
            or watch.get("day") != str(now.date())
            or now.hour * 60 + now.minute > LAST_RECHECK - RECHECK_INTERVAL):
        return 0
    return max(0, EVENING_RETRIES - len(watch.get("evening_revisits", ())))


def _visits_added(watch, pair):
    return sum(watch.get(name, ()).count(pair)
               for name in ("revisits", "airborne_revisits", "evening_revisits"))


def _early_room(watch, now):
    airborne = max(0, AIRBORNE_RETRIES - len(watch.get("airborne_revisits", ())))
    return _spare_today(watch) - _evening_room(watch, now) - airborne


def history_room(watch, now):
    """Protect final same-day checks from ordinary rotating historical jobs."""
    spare = _limit(watch) - watch["used"] - len(watch["pending"])
    room = _evening_room(watch, now)
    if room and now.hour >= 16:
        last = {pair: at for at, pair in watch["pending"]}
        eligible = sum(at <= LAST_RECHECK - RECHECK_INTERVAL
                       and pair not in watch.get("evening_revisits", ())
                       and _visits_added(watch, pair) < 2
                       for pair, at in last.items())
        spare -= min(room, eligible)
    # Extra push-triggered sweeps can spend the day's budget by midday.
    # Hold only unexpired slots. Release them when the lookup window ends.
    if watch.get("earlier") and watch.get("day") == str(now.date()):
        upcoming = sum(t + 40 >= now.hour * 60 + now.minute for t, _ in watch["earlier"])
        review = watch.get("gap_review", {})
        if upcoming and not set(review.get("selected", ())) - set(review.get("checked", ())):
            spare = min(spare, _early_room(watch, now) - upcoming)
    return max(0, spare)


def follow_delays(watch, now, pair, clocks, *, airborne=()):
    """Collect a late arrival today or fill a gap between two busy-route sweeps."""
    pending = watch["pending"]
    revisits = watch.get("revisits", [])
    added = _visits_added(watch, pair)
    if (not clocks or added >= 2 or pair in watch.get("evening_revisits", ())
            or watch["used"] + len(pending) >= _limit(watch)):
        return
    minute = now.hour * 60 + now.minute
    next_visit = min((t for t, p in pending if p == pair), default=None)
    bucket = "revisits"
    if next_visit is not None:
        if added:
            return
        if len(revisits) >= 6:
            # The last two regular retries still belong to delayed final services.
            # Only spend surplus on a confirmed departure with a long polling gap.
            if (not airborne or watch.get("source") not in ("airline_cz", "airline_tv")
                    or watch.get("day") != str(now.date())
                    or len(watch.get("airborne_revisits", ())) >= AIRBORNE_RETRIES
                    or _spare_today(watch) <= _evening_room(watch, now)):
                return
            bucket, clocks = "airborne_revisits", airborne
    elif len(revisits) >= DELAY_RETRIES:
        if now.hour < 18 or not _evening_room(watch, now):
            return
        bucket, clocks = "evening_revisits", airborne
    choices = []
    for value in clocks:
        try:
            arrival = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            continue
        if arrival.date() != now.date() or arrival.tzinfo is not None:
            continue
        at = max(minute + RECHECK_INTERVAL, arrival.hour*60 + arrival.minute + 20)
        if at <= LAST_RECHECK and (next_visit is None or at + 180 <= next_visit):
            choices.append(at)
    if choices:
        # Aim for the last arrival in the gap. Do not delay an existing visit.
        due_at = max(choices)
        pending.append([due_at, pair])
        pending.sort()
        watch.setdefault(bucket, []).append(pair)
        _reuse_overlap(watch, now, pair, due_at)


def record(watch, now, pair, count, incomplete=False):
    """An empty result only proves that the lookup completed. Never infer a cancellation."""
    minute = now.hour * 60 + now.minute
    if "earlier" in watch:
        watch["earlier"] = [[t, p] for t, p in watch["earlier"] if t + 40 > minute
                            and (p != pair or t > minute + 60)]
    extra = watch.get("afternoon")
    if (extra and pair in extra["selected"] and pair not in extra["checked"]
            and not any(t <= minute and p == pair for t, p in watch["pending"])):
        extra["checked"].append(pair)
    pending = watch["pending"]
    pending[:] = [[t, p] for t, p in pending if p != pair or t > minute]
    if count is None:
        if pair not in watch["failed"]:
            watch["failed"].append(pair)
            if (minute + 30 <= 1439 and watch["used"] + len(pending) < _limit(watch)
                    and not any(p == pair for _, p in pending)):
                pending.append([minute + 30, pair])
                pending.sort()
        return
    if pair in watch["failed"]:
        watch["failed"].remove(pair)
    if pair not in watch["checked"]:
        watch["checked"].append(pair)
    if incomplete and pair not in watch["late"] and not any(p == pair for _, p in pending):
        watch["late"].append(pair)
    watch["received"] += count
