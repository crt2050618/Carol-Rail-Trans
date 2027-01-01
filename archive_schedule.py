"""Decide whether the normal daily archive or a bounded replay is due (stdlib)."""
from datetime import date, timedelta

VERSION = 12
WINDOW = 10
# Match the movement collector's 14-day receipt review, without adding
# older dates to the normal ten-day job queue.
RECEIPT_WINDOW = 14


def pending_reviews(today, coverage, directory):
    """Recheck pre-upgrade snapshots once. Never create an absent historical day."""
    last = coverage.get("day")
    if not last:
        return []
    end = min(today - timedelta(days=1), date.fromisoformat(last))
    reviewed = coverage.get("reviews", {})
    result, terminals, operators, recent = [], [], [], []
    for age in range(1, WINDOW + 1):
        day = today - timedelta(days=age)
        if day > end:
            continue
        label = day.isoformat()
        version = coverage.get("leg_version", 0) if label == last else 0
        version = max(version, reviewed.get(label, {}).get("version", 0))
        if version >= VERSION:
            continue
        if (directory / (label + ".json")).is_file():
            # Finish days that still lack the global recovery pass before
            # revisiting dates which only need the new terminal evidence.
            if version >= 10:
                recent.append(day)
            elif version >= 6:
                operators.append(day)
            else:
                (terminals if version >= 5 else result).append(day)
    # Replay the oldest v6 dates first while they are still in the window.
    return result + terminals + operators[::-1] + recent[::-1]


def select_day(now, coverage, directory):
    """The regular backlog takes precedence. UTC releases cannot predate 08:00 BJT."""
    today = now.date()
    last = coverage.get("day")
    regular = next_day(today, last)
    if regular and (regular < today - timedelta(days=1) or now.hour >= 12):
        return regular, False
    reviews = pending_reviews(today, coverage, directory)
    if reviews:
        return reviews[0], True
    return (regular if now.hour >= 8 else None), False


def next_day(today, last):
    yesterday = today - timedelta(days=1)
    if not last:
        return yesterday
    start = max(date.fromisoformat(last) + timedelta(days=1), today - timedelta(days=29))
    return start if start <= yesterday else None


def verified_ahead(coverage, today, directory):
    """Completed daily imports waiting for an earlier UTC release to appear."""
    floor = max(str(today - timedelta(days=29)), coverage.get("day", ""))
    ready = {}
    for label, stats in coverage.get("verified_ahead", {}).items():
        snapshot = directory / (label + ".json")
        if (floor < label < str(today) and str(date.fromisoformat(label)) == label
                and stats.get("day") == label and stats.get("leg_version") == VERSION
                and snapshot.is_file() and snapshot.stat().st_size > 2):
            ready[label] = stats
    return ready


def alternatives(now, first, ready):
    """At most two other days per job, only after a missing release.

    A missing UTC day affects two consecutive Beijing dates. Check the
    most recent service day and an older outstanding one without launching
    more jobs or downloading more than one complete pair.
    """
    latest = now.date() - timedelta(days=1 if now.hour >= 12 else 2)
    days = (first + timedelta(days=i) for i in range(1, (latest - first).days + 1))
    remaining = [d for d in days if str(d) not in ready]
    if remaining:
        yield remaining.pop()
    if remaining:
        yield remaining[(now.hour // 2 + now.date().toordinal()) % len(remaining)]


def publish_report(previous, stats, review, today, ready):
    """Keep the public watermark contiguous, even when recovery is out of order."""
    base = {k: v for k, v in previous.items() if k != "verified_ahead"}
    pending = dict(ready)
    first = next_day(today, base.get("day"))
    if not review and first and stats["day"] > str(first):
        if stats["leg_version"] != VERSION:
            raise ValueError("A complete registry is required for out-of-order recovery")
        pending[stats["day"]] = stats
        result = base
    else:
        result = record_report(base, stats, review, today)
        # Never jump a second hole. Retain reports in the usual review
        # history when the missing date and its successors are contiguous.
        while not review:
            following = str(date.fromisoformat(result["day"]) + timedelta(days=1))
            if following not in pending:
                break
            result = record_report(result, pending.pop(following), False, today)
    if pending:
        result["verified_ahead"] = pending
    return result


def record_report(previous, stats, review, today):
    """Advance the normal watermark only for a successful daily run."""
    label = stats["day"]
    cutoff = str(today - timedelta(days=RECEIPT_WINDOW))
    reviews = {day: info for day, info in previous.get("reviews", {}).items() if day >= cutoff}
    if stats["leg_version"] >= VERSION:
        prior = reviews.get(label, {})
        report = dict(version=stats["leg_version"], added=stats["added"], **stats.get("net_legs", {}))
        history = list(prior.get("history", []))
        if prior and prior.get("version", 0) < report["version"]:
            history.append({k: v for k, v in prior.items() if k != "history"})
        if history:
            report["history"] = history
        reviews[label] = report
    if review and label != previous["day"]:
        return dict(previous, reviews=reviews)
    result = dict(stats, reviews=reviews)
    if review:
        result["prior_report"] = {k: v for k, v in previous.items()
                                  if k not in ("reviews", "prior_report", "prior_reports")}
        earlier = list(previous.get("prior_reports", []))
        if previous.get("prior_report"):
            earlier.append(previous["prior_report"])
        if earlier:
            result["prior_reports"] = earlier
    return result
