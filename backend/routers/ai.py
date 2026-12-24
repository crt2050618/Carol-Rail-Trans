"""AI Agent endpoints (DeepSeek / Qwen / Gemini analysis, chat, and connectivity test)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from backend.database import DB_PATH, get_conn
from backend.services.ai_agent import (
    analyze_flight_with_ai,
    analyze_route_with_ai,
    chat_with_aviation_agent,
    test_provider_connection,
)

router = APIRouter(prefix="/api/ai", tags=["ai"])


class AnalyzeFlightRequest(BaseModel):
    flight_no: str
    origin: str | None = None
    destination: str | None = None
    days: int = 60
    include_demo: bool = True
    provider: str | None = None


class AnalyzeRouteRequest(BaseModel):
    origin: str
    destination: str
    days: int = 60
    bidirectional: bool = False
    same_city: bool = False
    include_demo: bool = True
    provider: str | None = None


class ChatRequest(BaseModel):
    messages: list[dict[str, str]]
    include_demo: bool = True
    provider: str | None = None


@router.post("/analyze-flight")
async def api_analyze_flight(body: AnalyzeFlightRequest) -> dict[str, Any]:
    return await analyze_flight_with_ai(
        flight_no=body.flight_no, origin=body.origin, destination=body.destination,
        days=body.days,
        include_demo=body.include_demo,
        provider_override=body.provider,
    )


@router.post("/analyze-route")
async def api_analyze_route(body: AnalyzeRouteRequest) -> dict[str, Any]:
    return await analyze_route_with_ai(
        origin=body.origin,
        destination=body.destination,
        days=body.days,
        bidirectional=body.bidirectional,
        same_city=body.same_city,
        include_demo=body.include_demo,
        provider_override=body.provider,
    )


@router.post("/chat")
async def api_ai_chat(body: ChatRequest) -> dict[str, Any]:
    return await chat_with_aviation_agent(
        messages=body.messages,
        include_demo=body.include_demo,
        provider_override=body.provider,
    )


@router.post("/test/{provider_id}")
async def api_test_provider(provider_id: str) -> dict[str, Any]:
    return await test_provider_connection(provider_id)


@router.get("/reports")
def api_recent_reports(target_key: str = Query("")) -> dict[str, Any]:
    with get_conn(DB_PATH) as conn:
        if target_key.strip():
            rows = conn.execute(
                "SELECT * FROM ai_reports WHERE target_key = ? ORDER BY id DESC LIMIT 10",
                (target_key.strip().upper(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM ai_reports ORDER BY id DESC LIMIT 15"
            ).fetchall()
    return {"reports": [dict(r) for r in rows]}
