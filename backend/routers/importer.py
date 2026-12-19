"""Text/CSV and Gemini Screenshot Importer endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel

from backend.services.ai_agent import extract_records_from_screenshot
from backend.services.importer import commit_imported_records, parse_pasted_text

router = APIRouter(prefix="/api/import", tags=["importer"])


class TextParseRequest(BaseModel):
    raw_text: str
    default_flight_no: str = ""
    default_origin: str = ""
    default_destination: str = ""


class CommitImportRequest(BaseModel):
    records: list[dict[str, Any]]
    source: str = "manual_import"


@router.post("/parse-text")
def api_parse_text(body: TextParseRequest) -> dict[str, Any]:
    return parse_pasted_text(
        raw_text=body.raw_text,
        default_flight_no=body.default_flight_no,
        default_origin=body.default_origin,
        default_dest=body.default_destination,
    )


@router.post("/parse-image")
async def api_parse_image(
    file: UploadFile = File(...),
    default_flight_no: str = Form(""),
) -> dict[str, Any]:
    image_bytes = await file.read()
    if not image_bytes:
        return {"ok": False, "error": "图片文件为空", "records": []}
    if len(image_bytes) > 10 * 1024 * 1024:
        return {"ok": False, "error": "图片超过 10MB，请压缩后重试", "records": []}
    return await extract_records_from_screenshot(
        image_bytes=image_bytes,
        mime_type=file.content_type or "image/png",
        default_flight_no=default_flight_no,
    )


@router.post("/commit")
def api_commit_import(body: CommitImportRequest) -> dict[str, Any]:
    res = commit_imported_records(body.records, source=body.source)
    return {"ok": True, **res}
