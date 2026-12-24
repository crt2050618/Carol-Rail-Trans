import asyncio
from datetime import datetime, timedelta

import httpx

import archive_collect
import cloud_gate
import kv_usage
import radar_buffer as rb
from radar_health import health

NOW = datetime(2026, 12, 24, 16, 5, tzinfo=rb.BJT)


def test_sleep_recovery_and_periodic_scan(monkeypatch):
    hour = int(NOW.timestamp() // 3600)
    calls = []
    slots = set()
    def respond(request):
        h = int(request.url.path[1:])
        calls.append(h)
        return httpx.Response(200, json={"samples": [
            {"at": h * 3600000, "rows": [["CCA101", "A320", "", "780001"]]}
        ] if h in slots else []})
    cls = httpx.AsyncClient
    monkeypatch.setattr(rb.httpx, "AsyncClient", lambda **kw: cls(transport=httpx.MockTransport(respond)))
    _, empty = asyncio.run(rb.download(NOW, {}))
    assert len(calls) == 25
    calls.clear()
    _, probe = asyncio.run(rb.download(NOW + timedelta(minutes=10), empty))
    assert calls == [hour, hour - 1]
    slots.update([hour - 1, hour - 8])
    calls.clear()
    samples, full = asyncio.run(rb.download(NOW + timedelta(minutes=20), probe))
    assert len(calls) == len(set(calls)) == 25 and len(samples) == 2
    assert not full["buffer_probe"] and not full["buffer_empty_scan_at"]
    slots.remove(hour - 1)
    samples, _ = asyncio.run(rb.download(NOW + timedelta(hours=2), probe))
    assert len(samples) == 1


def test_archive_backlog_and_alerts():
    assert cloud_gate.archive_due(NOW, "2026-12-21", "workflow_dispatch")
    assert not cloud_gate.archive_due(NOW, "2026-12-23", "push")
    assert archive_collect.next_day(NOW.date(), "2026-12-21").day == 22
    assert archive_collect.next_day(NOW.date(), "2026-12-23") is None
    status = {}
    for count in (0, 0, 0, 1):
        result = health(NOW, status, {"opensky": count}, [], dict(
            buffer_failed_hours=0, buffer_hours_requested=25), {"day": "2026-12-22"})
        status["radar_health"] = result
        if result["sources"]["opensky"]["empty_runs"] == 3:
            assert len(result["alerts"]) == 3
    assert result["sources"]["opensky"]["empty_runs"] == 0
    assert result["projected_buffer_reads_daily"] == 54000
    assert len(result["alerts"]) == 2
    for action, threshold in (("read", 70000), ("write", 700)):
        for n in (threshold - 1, threshold):
            usage = kv_usage.summarize([dict(dimensions=dict(actionType=action), sum=dict(requests=n))], NOW)
            assert usage["warning"] == (n >= threshold)
