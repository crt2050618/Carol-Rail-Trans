"""Decide whether the normal daily archive or a bounded replay is due (stdlib)."""
from datetime import date, timedelta

VERSION = 12
WINDOW = 10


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


def record_report(previous, stats, review, today):
    """Advance the normal watermark only for a successful daily run."""
    label = stats["day"]
    cutoff = str(today - timedelta(days=WINDOW))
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
