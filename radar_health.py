"""Public operational counters. No credentials or aircraft payloads."""
from collections import Counter
from datetime import timedelta


def health(now, previous, received, rows, buffer, coverage):
    old = previous.get("radar_health") or {}
    alerts = []
    sources = {}
    stored = Counter(r.get("source") for r in rows)
    for name, count in received.items():
        prior = old.get("sources", {}).get(name, {})
        streak = 0 if count else prior.get("empty_runs", 0) + 1
        last = now.isoformat(timespec="seconds") if count else prior.get("last_seen_bjt")
        sources[name] = dict(received=count, empty_runs=streak, last_seen_bjt=last)
        if name != "buffer":
            sources[name]["stored_today"] = stored[name]
        if streak >= 3:
            alerts.append(f"{name}: no qualifying data for {streak} runs")
    if buffer["buffer_failed_hours"]:
        alerts.append("Incomplete buffer response")
    last_day = coverage.get("day", "")
    if last_day < (now.date() - timedelta(days=1 if now.hour >= 16 else 2)).isoformat():
        alerts.append("Archive behind schedule")
    # Each hourly bulk read requests 15 keys. Estimate only this collector's
    # traffic from its last 12 sweeps, assuming 144 sweeps/day.
    history = old.get("hour_requests", [])[-11:] + [buffer["buffer_hours_requested"]]
    projected = round(sum(history) / len(history) * 15 * 144)
    if projected >= 50000:
        alerts.append("Projected buffer reads >= 50% of daily KV free allowance")
    return dict(sources=sources, archive_day=last_day, archive_added=coverage.get("added"),
                hkg_reference=coverage.get("hkg_total"), hour_requests=history,
                projected_buffer_reads_daily=projected, alerts=alerts)
