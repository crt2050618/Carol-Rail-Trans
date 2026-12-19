"""Standalone lightweight CLI collector for Windows Task Scheduler (0 MB idle RAM).

Wakes up, polls enabled watchlist items + regional ADS-B hubs via free adsb.lol/adsbdb,
saves real flights to SQLite, prunes records older than retention_days (default 30), and exits immediately.
"""

from __future__ import annotations

import asyncio
import sys

from backend.config import load_settings
from backend.database import init_db
from backend.seed_data import seed_initial_data
from backend.services.collector import run_regional_radar_sweep, run_watchlist_collection


async def main() -> int:
    trigger = sys.argv[1] if len(sys.argv) > 1 else "scheduled_task"
    init_db()
    seed_initial_data(force_demo_flights=False, seed_demo_if_empty=False)

    watch_res = await run_watchlist_collection(trigger_type=trigger)
    print(f"[AeroPattern Watchlist] {watch_res['run_at']} | {watch_res['summary']}")
    for d in watch_res.get("details", []):
        if d["is_airborne"]:
            print(f"  + [HIT] {d['target_value']}: {d['message']}")

    cfg = load_settings().get("collector", {})
    if cfg.get("enable_regional_sweep", True):
        reg_res = await run_regional_radar_sweep(trigger_type=f"{trigger}_regional")
        print(f"[AeroPattern Regional ] {reg_res['run_at']} | {reg_res['summary']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
