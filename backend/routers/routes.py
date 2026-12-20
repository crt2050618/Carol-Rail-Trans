"""Route widebody & stability comparison endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from backend.services.analytics import compare_route, list_popular_routes

router = APIRouter(prefix="/api/routes", tags=["routes"])


@router.get("/popular")
def api_popular_routes(include_demo: bool = Query(True)) -> dict[str, Any]:
    return {"routes": list_popular_routes(include_demo=include_demo)}


@router.get("/compare")
def api_compare_route(
    origin: str = Query(..., min_length=3, max_length=3),
    destination: str = Query(..., min_length=3, max_length=3),
    days: int = Query(60, ge=7, le=365),
    bidirectional: bool = Query(False),
    same_city: bool = Query(True),
    include_demo: bool = Query(True),
) -> dict[str, Any]:
    return compare_route(
        origin=origin,
        destination=destination,
        days=days,
        bidirectional=bidirectional,
        same_city=same_city,
        include_demo=include_demo,
    )
