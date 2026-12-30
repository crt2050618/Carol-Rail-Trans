"""The aircraft proxy is anonymous, bounded and does not cache network failures."""
import asyncio
import json

import httpx
import pytest

from backend.routers.aircraft import aircraft_photo


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("slow"), httpx.ConnectError("reset"), 503, 504])
def test_reg_photo_recovers_transient_metadata_failure(monkeypatch, failure):
    calls = []

    async def get(client, url, headers):
        assert url == "https://api.planespotters.net/pub/photos/reg/D2-TFE"
        assert list(headers) == ["User-Agent"]
        calls.append(url)
        if len(calls) == 1:
            if isinstance(failure, Exception):
                raise failure
            return httpx.Response(failure)
        return httpx.Response(200, json={"photos": [{"id": 1}]})

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    assert asyncio.run(aircraft_photo("D2-TFE")) == {"photos": [{"id": 1}]}
    assert len(calls) == 2


@pytest.mark.parametrize(("status", "headers", "expected"), [
    (403, {}, 1), (404, {}, 1), (429, {}, 1), (503, {"Retry-After": "120"}, 1), (502, {}, 2),
])
def test_no_burst_or_false_empty_success(monkeypatch, status, headers, expected):
    calls = []

    async def get(client, url, **kwargs):
        calls.append(url)
        return httpx.Response(status, headers=headers)

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    result = asyncio.run(aircraft_photo("N241BA"))
    assert result.status_code == 502 and result.headers["cache-control"] == "no-store"
    assert json.loads(result.body) == {"photos": [], "upstream": status, "cooldown": bool(headers)}
    assert len(calls) == expected
