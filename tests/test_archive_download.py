"""Fail closed on damaged release parts without redownloading successful ones."""
from collections import Counter
from datetime import date
import hashlib
from io import BytesIO

import httpx
import pytest

import archive_collect as ac


DAY = date(2026, 12, 20)
TAG = "v2026.12.20-planes-readsb-prod-0"
FIRST = b"verified part 1".ljust(512, b" ")
LAST = b"verified part 2".ljust(512, b" ") + bytes(1024)


def manifest(suffix, data):
    digest = hashlib.sha256(data).hexdigest()
    return (f'<li><a href="/download/{TAG}.tar.{suffix}">part</a>\n'
            f'<span>sha256:{digest}</span><b data-copy="sha256:{digest}"></b></li>')


def test_digests_bound_to_each_filename_and_missing_part_rejected():
    a, b = manifest("aa", FIRST), manifest("ab", LAST)
    assert ac.archive_parts(b + a, TAG) == [(TAG + ".tar.aa", hashlib.sha256(FIRST).hexdigest()),
                                            (TAG + ".tar.ab", hashlib.sha256(LAST).hexdigest())]
    for broken in ("", a + a, b, a + manifest("ac", LAST), a + b.replace("sha256:", "other:"),
                   a.replace("</li>", "<span>sha256:" + "0"*64 + "</span></li>")):
        with pytest.raises(ac.InvalidArchivePart):
            ac.archive_parts(broken, TAG)


def test_retry_only_incomplete_part_and_keep_adjacent_data(tmp_path, monkeypatch):
    calls = Counter()
    waits = []
    monkeypatch.setattr(ac, "CACHE", tmp_path)
    monkeypatch.setattr(ac.time, "sleep", waits.append)

    def serve(req):
        name = req.url.path.split(".")[-1] if "/download/" in req.url.path else "manifest"
        calls[name] += 1
        if name == "manifest":
            if calls[name] == 1:
                return httpx.Response(503, headers={"Retry-After": "11"})
            return httpx.Response(200, text=manifest("ab", LAST) + manifest("aa", FIRST))
        if name == "aa":
            return httpx.Response(200, content=FIRST)
        if calls[name] == 1:
            return httpx.Response(200, content=b"bad bytes" * 550)
        if calls[name] == 2:
            raise httpx.ReadTimeout("interrupted")
        return httpx.Response(200, content=LAST)

    def consume(stream, *_):
        assert stream.read() == FIRST + LAST
        return [{"registration": "B-0000"}]

    monkeypatch.setattr(ac, "read_archive", consume)
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        for _ in range(2):
            assert ac.daily(client, DAY, None, set(), {"test": 1}) == [{"registration": "B-0000"}]
    assert waits == [11, 5, 10]
    assert calls == {"manifest": 2, "aa": 1, "ab": 3}


@pytest.mark.parametrize("status,delay", [(403, ""), (404, ""), (429, ""), (429, "600")])
def test_permanent_or_long_backoff_does_not_loop(status, delay, monkeypatch):
    def serve(req):
        return httpx.Response(status, headers={"Retry-After": delay})
    monkeypatch.setattr(ac.time, "sleep", lambda *_: pytest.fail("unexpected retry"))
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        with pytest.raises(httpx.HTTPStatusError) as raised:
            ac.download_part(client, "https://example.invalid/archive?private=hidden", "", BytesIO())
    message = ac.failure_notice(raised.value)
    assert "download" in message or "receive" in message
    assert f"HTTP {status}" in message and "hidden" not in message and "https" not in message


def test_bad_bytes_never_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "CACHE", tmp_path)
    monkeypatch.setattr(ac.time, "sleep", lambda *_: None)
    monkeypatch.setattr(ac, "read_archive", lambda *_: pytest.fail("unverified tar"))
    for part in (b"short", b"x" * 1024, b"wrong"):
        def serve(req):
            if "/download/" in req.url.path:
                return httpx.Response(200, content=part)
            return httpx.Response(200, text=manifest("aa", part if part != b"wrong" else LAST))
        with httpx.Client(transport=httpx.MockTransport(serve)) as client:
            with pytest.raises(ac.InvalidArchivePart):
                ac.daily(client, DAY, None, {}, {"test": 1})
    assert not list(tmp_path.iterdir())
