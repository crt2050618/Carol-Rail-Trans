"""Standalone lightweight CLI collector for Windows Task Scheduler (0 MB idle RAM).

Wakes up, polls enabled watchlist items via free ADS-B radar, saves any live hits
to SQLite, prints a summary, and exits immediately.
"""

from __future__ import annotations

import asyncio
import sys

from backend.database import init_db
from backend.seed_data import seed_initial_data
from backend.services.collector import run_watchlist_collection


async def main() -> int:
    trigger = sys.argv[1] if len(sys.argv) > 1 else "scheduled_task"
    init_db()
    seed_initial_data(force_demo_flights=False)
    result = await run_watchlist_collection(trigger_type=trigger)
    print(f"[AeroPattern Collector] {result['run_at']} | {result['summary']}")
    for d in result.get("details", []):
        flag = "HIT" if d["is_airborne"] else "OFF"
        print(f"  - [{flag}] {d['target_value']} ({d.get('label', '')}): {d['message']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
