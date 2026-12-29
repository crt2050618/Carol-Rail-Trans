"""Decide whether the normal daily archive or a bounded replay is due (stdlib)."""
from datetime import date, timedelta

VERSION = 5
WINDOW = 10


def pending_reviews(today, coverage, directory):
    """Recheck pre-upgrade snapshots once. Never create an absent historical day."""
    last = coverage.get("day")
    if not last:
        return []
    end = min(today - timedelta(days=1), date.fromisoformat(last))
    reviewed = coverage.get("reviews", {})
    result = []
    for age in range(1, WINDOW + 1):
        day = today - timedelta(days=age)
        if day > end:
            continue
        label = day.isoformat()
        version = coverage.get("leg_version", 0) if label == last else 0
        if max(version, reviewed.get(label, {}).get("version", 0)) >= VERSION:
            continue
        if (directory / (label + ".json")).is_file():
            result.append(day)
    return result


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


def record_report(previous, stats, review, today):
    """Advance the normal watermark only for a successful daily run."""
    label = stats["day"]
    cutoff = str(today - timedelta(days=WINDOW))
    reviews = {day: info for day, info in previous.get("reviews", {}).items() if day >= cutoff}
    if stats["leg_version"] >= VERSION:
        reviews[label] = dict(version=stats["leg_version"], added=stats["added"],
                              **stats.get("net_legs", {}))
    if review and label != previous["day"]:
        return dict(previous, reviews=reviews)
    result = dict(stats, reviews=reviews)
    if review:
        result["prior_report"] = {k: v for k, v in previous.items() if k != "reviews"}
    return result
