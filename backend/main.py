"""FastAPI application entrypoint serving both API and zero-build frontend."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.config import FRONTEND_DIR, load_settings
from backend.database import init_db
from backend.routers import ai, aircraft, auth, flights, importer, routes, settings, watchlist
from backend.seed_data import seed_initial_data
from backend.services.collector import run_regional_radar_sweep, run_watchlist_collection


async def _in_app_collector_loop(stop_event: asyncio.Event) -> None:
    """Optional lightweight timer ONLY when user enables in-app auto-collect."""
    while not stop_event.is_set():
        cfg = load_settings().get("collector", {})
        interval_min = max(5, int(cfg.get("interval_minutes", 30)))
        if cfg.get("in_app_auto_collect", False):
            try:
                await run_watchlist_collection(trigger_type="in_app_timer")
                if cfg.get("enable_regional_sweep", True):
                    await run_regional_radar_sweep(trigger_type="in_app_regional")
            except Exception:
                pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_min * 60)
        except asyncio.TimeoutError:
            continue


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    seed_initial_data(force_demo_flights=False)
    stop_event = asyncio.Event()
    bg_task = asyncio.create_task(_in_app_collector_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        bg_task.cancel()
        try:
            await bg_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="AeroPattern · 航班执飞规律雷达",
    description="航班近期执飞机型查询、宽体率比选、彩绘机追踪与 AI 规律研判工具",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(auth.router)
app.include_router(flights.router)
app.include_router(routes.router)
app.include_router(aircraft.router)
app.include_router(watchlist.router)
app.include_router(importer.router)
app.include_router(ai.router)
app.include_router(settings.router)

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/api/health")
def api_health() -> dict[str, str]:
    return {"status": "ok", "app": "AeroPattern"}


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "index.html"))
