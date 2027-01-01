"""Fail closed on damaged release parts without redownloading successful ones."""
from collections import Counter
from datetime import date, datetime, timedelta
import hashlib
from io import BytesIO
import json

import httpx
import pytest

import archive_collect as ac
import archive_schedule as plan
from backend import movement_history as history


DAY = date(2026, 12, 20)
TAG = "v2026.12.20-planes-readsb-prod-0"
FIRST = b"verified part 1".ljust(512, b" ")
LAST = b"verified part 2".ljust(512, b" ") + bytes(1024)
DEC31 = date(2026, 12, 31)
NEW_TAG = "v2026.12.31-planes-readsb-prod-0"


def manifest(suffix, data):
    digest = hashlib.sha256(data).hexdigest()
    return (f'<li><a href="/download/{TAG}.tar.{suffix}">part</a>\n'
            f'<span>sha256:{digest}</span><b data-copy="sha256:{digest}"></b></li>')


def complete_manifest(tag):
    return (manifest("ab", LAST) + manifest("aa", FIRST)).replace(TAG, tag)


@pytest.mark.parametrize("year", [2026, 2027])
def test_dec31_uses_closing_year_and_same_tag_for_all_parts(tmp_path, monkeypatch, year):
    calls = []
    monkeypatch.setattr(ac, "CACHE", tmp_path)

    def serve(req):
        calls.append(req.url.path)
        if f"/globe_history_{year}/" not in req.url.path:
            return httpx.Response(404)
        if "/expanded_assets/" in req.url.path:
            return httpx.Response(200, text=complete_manifest(NEW_TAG))
        return httpx.Response(200, content=FIRST if req.url.path.endswith(".aa") else LAST)

    def verify(stream, *_):
        assert stream.read() == FIRST + LAST
        return [{"registration": "B-0000"}]

    monkeypatch.setattr(ac, "read_archive", verify)
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        assert ac.daily(client, DEC31, None, set()) == [{"registration": "B-0000"}]
    assert "/globe_history_2027/" in calls[0]
    assert all(NEW_TAG in path for path in calls)
    assert len(calls) == (3 if year == 2027 else 4)
    assert all(f"/globe_history_{year}/" in path for path in calls[-2:])


def test_one_file_release_requires_digest_and_cannot_mix_with_split_files():
    whole = manifest("aa", LAST).replace(".tar.aa", ".tar")
    assert ac.archive_parts(whole, TAG) == [(TAG + ".tar", hashlib.sha256(LAST).hexdigest())]
    for invalid in (whole + manifest("aa", FIRST), whole.replace("sha256:", "unverified:")):
        with pytest.raises(ac.InvalidArchivePart):
            ac.archive_parts(invalid, TAG)


@pytest.mark.parametrize("status", [403, 429])
def test_throttled_manifest_never_switches_repo_or_feed(status):
    urls = []

    def serve(req):
        urls.append(req.url)
        return httpx.Response(status)

    with httpx.Client(transport=httpx.MockTransport(serve)) as client, pytest.raises(httpx.HTTPStatusError):
        ac._release(client, DEC31)
    assert len(urls) == 1


def test_only_exact_official_preferred_files_can_replace_missing_production():
    tag = NEW_TAG.replace("prod", "staging")
    base = f"https://github.com/adsblol/globe_history_2027/releases/download/{tag}/{tag}.tar."
    parts = [base + "aa", base + "ab"]
    line = ",".join(parts)
    calls = []

    def serve(req):
        calls.append(req.url)
        assert req.url.host in ("github.com", "raw.githubusercontent.com")
        if req.url.path.endswith("PREFERRED_RELEASES.txt"):
            return httpx.Response(200, text=line)
        if req.url.path.endswith("/" + tag):
            return httpx.Response(200, text=complete_manifest(tag))
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        root, chosen, files = ac._release(client, DEC31)
        assert chosen == tag
        assert [f"{root}/download/{chosen}/{name}" for name, _ in files] == parts
        for line in (parts[0], parts[0] + ",https://example.invalid/other"):
            with pytest.raises(ac.InvalidArchivePart):
                ac._release(client, DEC31)
        for line in (line.replace("staging", "mlatonly"), parts[0].replace("2027", "2026"), ""):
            with pytest.raises(httpx.HTTPStatusError):
                ac._release(client, DEC31)
    assert not any("/download/" in url.path for url in calls)


def test_preflight_checks_both_days_once_and_defers_without_touching_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "CACHE", tmp_path)
    now = datetime(2027, 1, 2, 18, 5, tzinfo=ac.BJT)
    calls = []
    jan1 = DEC31 + timedelta(days=1)

    def serve(req):
        calls.append(req.url.path)
        assert "/download/" not in req.url.path
        if req.url.path.endswith("v2027.01.01-planes-readsb-prod-0"):
            return httpx.Response(200, text=complete_manifest(req.url.path.split("/")[-1]))
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        day, releases = ac.ready_pair(client, DEC31, now, {}, False)
        assert day is None and releases[DEC31] is None and releases[jan1]
        assert sum(path.endswith(NEW_TAG) for path in calls) == 2  # once per possible year
        assert not list(tmp_path.iterdir())
        ac._cache_path(DEC31).write_bytes(b"[]")
        day, _ = ac.ready_pair(client, jan1, now, {}, False)
        assert day == jan1


def test_hole_does_not_block_later_pair_or_advance_contiguous_day(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "CACHE", tmp_path)
    now = datetime(2027, 1, 3, 14, 5, tzinfo=ac.BJT)
    jan1, jan2 = (DEC31 + timedelta(days=i) for i in (1, 2))
    previous = dict(day="2026-12-30", added=45, leg_version=plan.VERSION)

    def stats(d):
        return dict(day=str(d), leg_version=plan.VERSION, added=d.day, net_legs={"western": d.day})

    def serve(req):
        assert "/download/" not in req.url.path
        tag = req.url.path.split("/")[-1]
        if tag in (NEW_TAG, "PREFERRED_RELEASES.txt"):
            return httpx.Response(404)
        return httpx.Response(200, text=complete_manifest(tag))

    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        day, releases = ac.ready_pair(client, DEC31, now, {}, False)
        assert day == jan2 and releases[jan1] and releases[jan2]
        assert ac.ready_pair(client, DEC31, now, {}, True)[0] is None
        assert ac.ready_pair(client, DEC31, now.replace(hour=6), {}, False)[0] is None
        with pytest.raises(ValueError):
            plan.publish_report(previous, dict(stats(day), leg_version=3), False, now.date(), {})
        ahead = plan.publish_report(previous, stats(day), False, now.date(), {})
        assert previous == {k: ahead[k] for k in previous} and "verified_ahead" not in previous
        assert not plan.verified_ahead(ahead, now.date(), tmp_path)
        (tmp_path / f"{jan2}.json").write_bytes(b"[{}]")
        ready = plan.verified_ahead(ahead, now.date(), tmp_path)
        assert ready == {str(jan2): stats(jan2)}
        assert ac.ready_pair(client, DEC31, now, ready, False)[0] is None
    one = plan.publish_report(ahead, stats(DEC31), False, now.date(), ready)
    assert one["day"] == str(DEC31) and one["verified_ahead"] == ready
    both = plan.publish_report(one, stats(jan1), False, now.date(), ready)
    assert both["day"] == str(jan2) and "verified_ahead" not in both
    assert {d: v["western"] for d, v in both["reviews"].items()} == {
        str(DEC31): 31, str(jan1): 1, str(jan2): 2}


def test_idle_receipt_review_does_not_advance_or_repeat_a_blocked_day(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "ROOT", tmp_path)
    monkeypatch.setattr(ac, "CACHE", tmp_path / "cache")
    (tmp_path / "flights").mkdir()
    now = datetime(2027, 1, 2, 2, tzinfo=ac.BJT)
    prev = {"day": "2026-12-30", "reviews": {}}
    path = tmp_path / "flights" / f"{DAY}.json"
    known = dict(flight_no="TV9976", origin="CTU", destination="RKZ", source="airline_tv",
                 actual_aircraft="A319", flight_date=str(DAY))
    path.write_text(json.dumps([known]))
    hits = []

    def release(client, utc):
        hits.append(utc)
        return "root", str(utc), [("filename", "checksum")]

    monkeypatch.setattr(ac, "_release", release)
    assert ac.older_receipt_pair(None, DEC31, now, prev) == (None, {})
    dates = [f"{DAY}T{t}:00+08:00" for t in ("06:30", "06:40", "09:14")]
    history.store(tmp_path / "movements", [
        ("airline_tv", str(DAY), "CTURKZ", [["TV9976","CTU","RKZ",*dates,"",""]])], now)
    assert ac.older_receipt_pair(None, DEC31, now, prev) == (None, {})
    path.write_text(json.dumps([dict(known, flight_no="TV9988")]))
    assert ac.older_receipt_pair(None, DEC31, now - timedelta(days=1), prev) == (None, {})
    assert ac.older_receipt_pair(None, DEC31, now + timedelta(days=2), prev) == (None, {})
    assert not hits
    day, parts = ac.older_receipt_pair(None, DEC31, now, prev)
    assert day == DAY and set(parts) == set(hits) == {DAY, DAY - timedelta(days=1)}
    result = dict(day=str(DAY), leg_version=plan.VERSION, added=0)
    reviewed = plan.publish_report(prev, result, True, now.date(), {})
    assert reviewed["day"] == prev["day"] and not prev["reviews"]
    assert ac.older_receipt_pair(None, DEC31, now, reviewed) == (None, {})
    other = dict(day=str(DEC31), leg_version=plan.VERSION, added=0)
    later = plan.publish_report(reviewed, other, False, now.date() + timedelta(days=1), {})
    assert str(DAY) in later["reviews"]
    prev["reviews"]["2026-12-21"] = dict(waiting_for=str(DEC31))
    assert ac.older_receipt_pair(None, DEC31, now, prev) == (None, {})
    assert len(hits) == 2


def test_spare_job_requires_two_explicit_recommendations_and_prioritizes_untyped_legs(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "ROOT", tmp_path)
    (tmp_path / "flights").mkdir()
    now = datetime(2027, 1, 1, 22, tzinfo=ac.BJT)
    previous = dict(day="2026-12-30", reviews={})
    checks, links = [], []
    for day, count in (("2026-12-26", 1), ("2026-12-27", 3), ("2026-12-28", 2), ("2026-12-30", 5)):
        previous["reviews"][day] = dict(version=plan.VERSION)
        legs = [[f"TV98{i:02d}", "CTU", "LXA", *[f"{day}T{hour:02d}:00:00+08:00" for hour in (9, 10, 12)],
                 "", ""] for i in range(count)]
        checks.append(("airline_tv", day, "CTULXA", legs))
        rows = [dict(flight_no="TV9800", origin="CTU", destination="LXA", actual_aircraft="A319",
                     source="airline_tv", flight_date=day)]
        (tmp_path / "flights" / f"{day}.json").write_text(json.dumps(rows))
        tag = "v" + day.replace("-", ".") + "-planes-readsb-staging-0"
        links.append(",".join(f"https://github.com/adsblol/globe_history_2026/releases/download/{tag}/{tag}.tar.{p}"
                              for p in ("aa", "ab")))
    history.store(tmp_path / "movements", checks, now)
    hits = Counter()

    def serve(req):
        assert "/download/" not in req.url.path
        tag = req.url.path.split("/")[-1]
        hits[tag] += 1
        if tag == "PREFERRED_RELEASES.txt":
            return httpx.Response(200, text="\n".join(links))
        return httpx.Response(200, text=complete_manifest(tag))

    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        assert ac.supplemental_pair(client, DEC31, now.replace(hour=12), previous) == (None, {})
        day, releases = ac.supplemental_pair(client, DEC31, now, previous)
        assert day == date(2026, 12, 27)
        assert set(releases) == {day, day - timedelta(days=1)}
        assert hits["PREFERRED_RELEASES.txt"] == 1
        links.pop(0)
        assert ac.supplemental_pair(client, DEC31, now, previous) == (None, {})
        previous["reviews"][str(day)]["staging"] = {"waiting_for": str(DEC31)}
        hits.clear()
        assert ac.supplemental_pair(client, DEC31, now, previous) == (None, {})
        assert not hits


def test_secondary_archive_neither_reuses_nor_replaces_production_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "CACHE", tmp_path)
    ac._cache_path(DAY).write_bytes(b'[{"flight_no":"CZ6801"}]')
    staging = TAG.replace("prod", "staging")
    release = ("https://example.invalid", staging, ac.archive_parts(complete_manifest(staging), staging))

    def serve(req):
        assert staging in req.url.path
        return httpx.Response(200, content=FIRST if req.url.path.endswith(".aa") else LAST)

    monkeypatch.setattr(ac, "read_archive", lambda *_: [{"flight_no": "TV9917"}])
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        assert ac.daily(client, DAY, None, set(), {"x": 1}, release=release, supplemental=True) == [
            {"flight_no": "TV9917"}]
        assert ac.daily(client, DAY, None, set(), {"x": 1}) == [{"flight_no": "CZ6801"}]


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
