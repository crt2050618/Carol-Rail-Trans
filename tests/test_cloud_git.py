"""Offline integration tests. All remotes are disposable local bare repositories."""
import json
import os
import subprocess
import sys
from datetime import date, timedelta

import pytest

from backend.database import get_conn, init_db, upsert_flight_record
from backend.services import cloud_sync
from backend.services.cloud_git import STATUS, SnapshotGit, SyncError, merge_rows

DAY = date.today().isoformat()
FILE = f"cloud_data/flights/{DAY}.json"
BASE = {"flight_no": "CA101", "origin": "PEK", "actual_aircraft": "A320", "source": "adsb_lol"}


def test_slow_snapshot_catchup_bounds_stalled_downloads(tmp_path, monkeypatch):
    monkeypatch.delenv("GIT_HTTP_LOW_SPEED_LIMIT", raising=False)
    monkeypatch.delenv("GIT_HTTP_LOW_SPEED_TIME", raising=False)
    def inspect(command, **kwargs):
        if command[1] in ("fetch", "clone", "pull"):
            assert kwargs["timeout"] == (150 if command[1] == "pull" else 360)
            assert kwargs["env"]["GIT_HTTP_LOW_SPEED_LIMIT"] == "256"
            assert kwargs["env"]["GIT_HTTP_LOW_SPEED_TIME"] == os.getenv("GIT_HTTP_LOW_SPEED_TIME", "50")
        else:
            assert kwargs["timeout"] == 60
            assert "GIT_HTTP_LOW_SPEED_LIMIT" not in kwargs["env"]
        assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
        return subprocess.CompletedProcess(command, 0, b"ok")
    monkeypatch.setattr(subprocess, "run", inspect)
    repo = SnapshotGit(tmp_path, "git")
    assert repo.run("fetch", "origin", "main") == "ok"
    assert repo.run("pull", "--rebase", "--no-autostash", "origin", "main") == "ok"
    monkeypatch.setenv("GIT_HTTP_LOW_SPEED_TIME", "110")
    assert repo.run("clone", "origin") == "ok"
    assert repo.run("status") == "ok"


@pytest.mark.parametrize("override", [None, "85"])
def test_stalled_fetch_retries_once_inside_budget_without_changing_user_git_config(tmp_path, monkeypatch, override):
    from backend.services import cloud_git
    if override:
        monkeypatch.setenv("GIT_HTTP_LOW_SPEED_TIME", override)
    else:
        monkeypatch.delenv("GIT_HTTP_LOW_SPEED_TIME", raising=False)
    calls = []
    clock = iter([2, 73])
    monkeypatch.setattr(cloud_git, "time", type("Clock", (), {"monotonic": lambda: next(clock)}))

    def run(cmd, **opts):
        calls.append((cmd, opts["timeout"], opts["env"]["GIT_HTTP_LOW_SPEED_TIME"]))
        if len(calls) == 1:
            return subprocess.CompletedProcess(cmd, 128, b"", b"RPC failed; curl 28 Operation too slow")
        return subprocess.CompletedProcess(cmd, 0, b"ok")

    monkeypatch.setattr(subprocess, "run", run)
    assert SnapshotGit(tmp_path, "git").run("fetch", "origin", "main") == "ok"
    assert calls == [(["git", "fetch", "origin", "main"], 360, override or "50"),
                     (["git", "-c", "http.version=HTTP/1.1", "fetch", "origin", "main"], 289, override or "120")]
    assert os.getenv("GIT_HTTP_LOW_SPEED_TIME") == override


@pytest.mark.parametrize("args,diagnostic,elapsed,expected", [
    (("fetch", "origin", "main"), b"early EOF", 90, 2),
    (("fetch", "origin", "main"), b"schannel: failed to receive handshake", 7, 2),
    (("fetch", "origin", "main"), b"Failed to connect to example.org port 443", 7, 2),
    (("fetch", "origin", "main"), b"could not resolve host: example.org", 7, 2),
    (("fetch", "origin", "main"), b"OpenSSL SSL_connect: SSL_ERROR_SYSCALL", 7, 2),
    (("fetch", "origin", "main"), b"SEC_E_UNTRUSTED_ROOT; failed to receive handshake", 7, 1),
    (("fetch", "origin", "main"), b"remote end hung up unexpectedly; retry-after: 60", 7, 1),
    (("fetch", "origin", "main"), b"rate limit; remote end hung up unexpectedly", 7, 1),
    (("fetch", "origin", "main"), b"connection reset", 315, 1),
    (("fetch", "origin", "main"), b"authentication failed; early EOF", 1, 1),
    (("fetch", "origin", "main"), b"returned error: 429; connection reset", 1, 1),
    (("fetch", "origin", "main"), b"SSL certificate invalid; curl 56 error", 1, 1),
    (("fetch", "origin", "main"), b"unknown local error", 1, 1),
    (("fetch", "alternate", "main"), b"early EOF", 1, 1),
    (("push", "origin", "main"), b"curl 28 timeout", 1, 1),
    (("pull", "--rebase", "origin", "main"), b"curl 92 HTTP/2", 1, 1),
])
def test_transient_git_retry_is_bounded_and_keeps_diagnostics_private(
        tmp_path, monkeypatch, args, diagnostic, elapsed, expected):
    from backend.services import cloud_git
    calls = []
    clock = iter([0, elapsed])
    monkeypatch.setattr(cloud_git, "time", type("Clock", (), {"monotonic": lambda: next(clock)}))

    def run(cmd, **opts):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 128, b"", diagnostic + b" private-detail")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(SyncError) as exc:
        SnapshotGit(tmp_path, "git").run(*args)
    assert len(calls) == expected and "private-detail" not in str(exc.value)


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          encoding="utf-8", errors="replace").stdout.strip()


def commit(root, rows, hour, extra=False):
    (root / FILE).parent.mkdir(parents=True, exist_ok=True)
    (root / FILE).write_text(json.dumps(rows), encoding="utf-8")
    (root / STATUS).write_text(json.dumps({"last_run_bjt": f"{DAY}T{hour}:00:00+08:00",
                                          "source_counts": {"adsb_lol": int(hour)}}), encoding="utf-8")
    if extra:
        (root / "notes").write_text(hour, encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", hour)


@pytest.fixture
def repos(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "NUL" if os.name == "nt" else "/dev/null")
    remote, pc, cloud = (tmp_path / n for n in ("origin", "pc", "cloud"))
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    for repo in (pc, cloud):
        git(tmp_path, "clone", "--no-hardlinks", str(remote), str(repo))
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@example.invalid")
        if repo == pc:
            commit(pc, [BASE], "10")
            git(pc, "push", "-u", "origin", "main")
    monkeypatch.setattr(cloud_sync, "BASE_DIR", pc)
    monkeypatch.setattr(cloud_sync, "STATUS_PATH", pc / STATUS)
    monkeypatch.setattr(cloud_sync, "FLIGHTS_DIR", (pc / FILE).parent)
    monkeypatch.setattr(cloud_sync, "load_settings", lambda: {})
    return pc, cloud


def sync(pc, push=True):
    db = pc.parent / "test.db"
    init_db(db)
    return cloud_sync.sync_cloud_data(True, push, db, (pc / FILE).parent)


def assert_clean(pc):
    assert git(pc, "branch", "--show-current") == "main"
    assert not git(pc, "status", "--porcelain")
    for name in ("rebase-merge", "rebase-apply", "aeropattern-sync.lock"):
        assert not (pc / ".git" / name).exists()


def test_rebase_two_commits_and_retry_pending_push(repos):
    pc, cloud = repos
    local = [dict(BASE, registration="B-1000"), dict(BASE, origin="SHA")]
    commit(pc, local, "11")
    commit(pc, local + [dict(BASE, flight_no="CA102")], "12")
    commit(cloud, [dict(BASE, destination="HKG"), dict(BASE, flight_no="CA103")], "13")
    git(cloud, "push")
    result = sync(pc, False)
    assert result["ok"], result
    assert_clean(pc)
    rows = json.loads((pc / FILE).read_bytes())
    assert [(r["flight_no"], r["origin"]) for r in rows] == [
        ("CA101", "PEK"), ("CA101", "SHA"), ("CA102", "PEK"), ("CA103", "PEK")]
    assert rows[0]["registration"] == "B-1000" and rows[0]["destination"] == "HKG"
    status = json.loads((pc / STATUS).read_bytes())
    assert status["today_total_flights"] == status["china_flights_today"] == 4
    assert status["today_with_route"] == 1 and status["today_route_pct"] == 25
    assert status["source_counts"] == {"adsb_lol": 13}
    assert sync(pc)["git_pushed"]
    assert not sync(pc)["git_pushed"]
    assert_clean(pc)


@pytest.mark.parametrize("directory", ["cloud_data/movements", "cloud_data/connections"])
def test_ci_rebase_unions_dated_airline_checks_and_preserves_ambiguous_times(repos, directory):
    from backend import movement_history as mh
    from cloud_gate import publish
    pc, cloud = repos
    def receipt(number, destination, arrival="09:00"):
        return (number, "LXA", destination, DAY+"T07:30:00+08:00", DAY+"T07:45:00+08:00",
                DAY+"T"+arrival+":00+08:00", "A319", "")
    a = receipt("TV9873", "XNN")
    b = receipt("TV9873", "XNN", "09:08")
    c = receipt("TV9874", "CTU")
    d = receipt("3U8675", "CKG")
    for repo, group, checked in [(pc, {a, c}, {"TV9873", "TV9874"}), (cloud, {b, c, d}, {"3U8675"})]:
        (repo / directory).mkdir(parents=True, exist_ok=True)
        mh.write_day(repo / directory, DAY, checked, group)
        commit(repo, [BASE], "11" if repo == pc else "12")
    git(cloud, "push")
    # Automatic desktop pushes are still limited to flight snapshots.
    with pytest.raises(SyncError):
        SnapshotGit(pc, "git").check_outgoing()
    publish(pc)
    assert_clean(pc)
    checked, saved = mh.read_day(pc / directory, DAY)
    assert checked == {"TV9873", "TV9874", "3U8675"}
    assert saved == {a, b, c, d}
    assert mh.unambiguous(saved) == {c[:6], d[:6]}
    assert json.loads((pc / STATUS).read_bytes())["source_counts"] == {"adsb_lol": 12}
    assert git(pc, "rev-parse", "HEAD") == git(pc, "rev-parse", "origin/main")


def test_ci_rebase_keeps_both_airline_layout_codes_and_does_not_publish_them_as_flights(repos):
    from backend import cz_context
    from cloud_gate import publish

    pc, cloud = repos
    common = ("CZ6823", "URC", "KHG", DAY+"T07:30:00+08:00", DAY+"T07:45:00+08:00",
              DAY+"T09:00:00+08:00")
    for repo, code in [(pc, "736"), (cloud, "732")]:
        cz_context.write(repo / "cloud_data" / cz_context.FOLDER, DAY, {(*common, code)})
        commit(repo, [BASE], "11" if repo == pc else "12")
    git(cloud, "push")
    with pytest.raises(SyncError):
        SnapshotGit(pc, "git").check_outgoing()
    publish(pc)
    assert_clean(pc)
    target = pc / "cloud_data" / cz_context.FOLDER / (DAY + ".json")
    assert cz_context.decode(target.read_bytes(), DAY) == {(*common, "736"), (*common, "732")}
    assert not list(cz_context._samples([pc / "cloud_data"], DAY, DAY))
    assert json.loads((pc / STATUS).read_bytes())["source_counts"] == {"adsb_lol": 12}


def test_invalid_arrival_payload_aborts_ci_rebase_without_overwrite(repos):
    from cloud_gate import publish
    pc, cloud = repos
    filename = f"cloud_data/movements/{DAY}.json"
    for root, extra in [(pc, {}), (cloud, {"unknown": ["do not discard"]})]:
        target = root / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(dict(day=DAY, checked=["TV9873"], arrivals=[], **extra)))
        commit(root, [BASE], "11" if root == pc else "12")
    git(cloud, "push")
    before = git(pc, "rev-parse", "HEAD")
    with pytest.raises(SyncError):
        publish(pc)
    assert_clean(pc)
    assert git(pc, "rev-parse", "HEAD") == before
    assert "unknown" not in json.loads((pc / filename).read_bytes())


def test_competing_radar_airframes_keep_the_original_fix_once():
    old = dict(BASE, flight_date=DAY, captured_at=DAY+"T07:20:00+08:00", registration="B-4321")
    new = dict(old, captured_at=DAY+"T10:15:00+08:00", registration="B-1234", destination="LXA")
    merged, = merge_rows([old], [new])
    assert merged == dict(new, prior_observations=[old])
    assert merge_rows([merged], [old]) == [merged]


def test_malformed_conflict_aborts(repos):
    pc, cloud = repos
    commit(pc, [BASE, dict(BASE, flight_no="CA102")], "11")
    before = git(pc, "rev-parse", "HEAD")
    commit(cloud, [{"bad": True}], "12")
    git(cloud, "push")
    result = sync(pc)
    assert not result["ok"] and "撤销" in result["summary"]
    assert git(pc, "rev-parse", "HEAD") == before
    assert_clean(pc)


@pytest.mark.parametrize("case", ["staged", "detached", "busy", "outgoing", "untracked", "offline"])
def test_refuse_unsafe_repo(repos, case):
    pc, cloud = repos
    if case == "detached":
        git(pc, "switch", "--detach")
    elif case == "busy":
        (pc / ".git" / "rebase-merge").mkdir()
    elif case == "outgoing":
        commit(pc, [BASE], "11", extra=True)
    elif case == "offline":
        git(pc, "remote", "set-url", "origin", str(pc.parent / "missing"))
    elif case == "untracked":
        (pc / "cloud_data/notes").write_text("keep")
    else:
        (pc / "notes").write_text("keep")
        git(pc, "add", "notes")
    before = git(pc, "status", "--porcelain", "-b")
    result = sync(pc)
    assert not result["ok"] and not result["git_pushed"]
    assert git(pc, "status", "--porcelain", "-b") == before
    assert git(cloud, "ls-remote", "origin", "main").startswith(git(cloud, "rev-parse", "HEAD"))
    if case == "busy":
        assert (pc / ".git/rebase-merge").exists()


def test_no_parallel_sync(repos):
    pc, _ = repos
    with SnapshotGit(pc, "git").exclusive():
        assert "已有同步" in sync(pc)["summary"]
    assert_clean(pc)


def test_sync_lock_released_even_when_process_interrupted(repos):
    pc, _ = repos
    child = """import os,sys
from pathlib import Path
from backend.services.cloud_git import SnapshotGit
with SnapshotGit(Path(sys.argv[1]), 'git').exclusive():
    os._exit(23)
"""
    assert subprocess.run([sys.executable, "-c", child, str(pc)], timeout=30).returncode == 23
    with SnapshotGit(pc, "git").exclusive():
        with pytest.raises(SyncError, match="已有同步"):
            with SnapshotGit(pc, "git").exclusive():
                pytest.fail("lock was not exclusive")
    assert_clean(pc)


def test_priority_and_exact_keys():
    real = dict(BASE, source="manual_import", actual_aircraft="A333")
    demo = dict(BASE, source="demo", registration="FAKE")
    assert merge_rows([demo, BASE], [real]) == [real]
    assert len(merge_rows([BASE], [dict(BASE, origin="")])) == 2


def test_export_streams_days_in_order_without_changing_eligibility(tmp_path):
    db = tmp_path / "local.db"
    init_db(db)
    days = [str(date.today() - timedelta(days=n)) for n in (2, 1, 0)]
    with get_conn(db) as conn:
        for day in reversed(days):
            for fn, source, status in (("CA101", "adsb_lol", "landed"), ("CA102", "adsb_fi", "observed"),
                                       ("CA103", "manual_import", "landed"), ("CA104", "demo", "landed"),
                                       ("CA105", "adsb_fi", "route_pending")):
                upsert_flight_record(conn, dict(BASE, flight_no=fn, flight_date=day, destination="HKG",
                                                source=source, status=status))
    stream = cloud_sync._export_days(db, days[1], True)
    assert iter(stream) is stream
    assert [(d, [r["flight_no"] for r in rows]) for d, rows in stream] == [
        (day, ["CA101", "CA102"]) for day in days[1:]]
    assert [(d, len(rows)) for d, rows in cloud_sync._export_days(db, "", False)] == [(d, 3) for d in days]
    folder = tmp_path / "flights"
    count, _ = cloud_sync._export_local_real_flights_to_cloud_files(30, db, folder, automatic=True)
    assert count == 6
    before = {f.name: f.read_bytes() for f in folder.glob("*.json")}
    assert len(before) == len(days)
    assert cloud_sync._export_local_real_flights_to_cloud_files(30, db, folder, automatic=True) == (0, [])
    assert before == {f.name: f.read_bytes() for f in folder.glob("*.json")}


@pytest.mark.parametrize("failure", ["commit", "pull", "push", "race", None])
def test_export_and_stop_on_error(repos, monkeypatch, failure):
    pc, cloud = repos
    db = pc.parent / "test.db"
    init_db(db)
    with get_conn(db) as conn:
        upsert_flight_record(conn, dict(BASE, flight_no="CA222", flight_date=DAY))
    calls = []
    original = SnapshotGit.run

    def intercept(self, *args):
        calls.append(args[0])
        if failure == "race" and args[0] == "pull" and calls.count("pull") == 2:
            commit(cloud, [BASE, dict(BASE, flight_no="CA333")], "14")
            git(cloud, "push")
        if args[0] == failure and (failure != "pull" or calls.count("pull") == 2):
            raise SyncError("模拟失败")
        return original(self, *args)

    monkeypatch.setattr(SnapshotGit, "run", intercept)
    result = sync(pc)
    assert result["ok"] == result["git_pushed"] == (failure in (None, "race")), result
    if failure in ("commit", "pull"):
        assert "push" not in calls
    if failure in ("push", "pull"):
        monkeypatch.setattr(SnapshotGit, "run", original)
        assert sync(pc)["git_pushed"]
    if failure != "commit":
        git(cloud, "pull", "--ff-only")
        count = 3 if failure == "race" else 2
        assert len(json.loads((cloud / FILE).read_bytes())) == count
        assert json.loads((cloud / STATUS).read_bytes())["today_total_flights"] == count
        assert_clean(pc)


def test_scheduled_gate():
    from datetime import datetime, timezone
    from cloud_gate import due
    status = {"last_run_bjt": "2026-12-21T09:00:00+08:00"}
    now = datetime(2026, 12, 21, 1, 3, tzinfo=timezone.utc)
    for trigger in ["schedule", "workflow_dispatch"]:
        assert not due(trigger, status, now)
        assert due(trigger, status, now.replace(minute=10))
        assert due(trigger, {}, now)
    assert due("push", status, now)


def test_cloud_publisher_preserves_racing_data(repos):
    from cloud_gate import publish
    pc, cloud = repos
    commit(pc, [BASE, dict(BASE, flight_no="CA102")], "11")
    commit(cloud, [BASE, dict(BASE, flight_no="CA103")], "12")
    git(cloud, "push")
    publish(pc)
    git(cloud, "pull", "--ff-only")
    assert len(json.loads((cloud / FILE).read_bytes())) == 3
    assert_clean(pc)


def test_background_sync_uses_separate_checkout_and_only_auto_sources(repos):
    from auto_sync import synchronize
    pc, cloud = repos
    home, db = pc.parent / "auto", pc.parent / "auto.db"
    remote = str(pc.parent / "origin")
    init_db(db)
    (pc / "notes").write_text("local changes")
    git(pc, "add", "notes")
    with get_conn(db) as conn:
        for i, source in enumerate(["adsb_fi", "demo", "manual_import", "ai_vision_import", "fr24"]):
            upsert_flight_record(conn, dict(BASE, flight_no=f"CA22{i}", flight_date=DAY, source=source))
    assert synchronize(home, remote, db)["ok"]
    git(cloud, "pull", "--ff-only")
    assert {r["flight_no"] for r in json.loads((cloud / FILE).read_bytes())} == {"CA101", "CA220"}
    head = git(cloud, "rev-parse", "HEAD")
    assert head.startswith(synchronize(home, remote, db)["revision"])
    assert git(pc, "diff", "--cached", "--name-only") == "notes"
    with get_conn(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM flight_records").fetchone()[0] == 6


def test_published_cache_ignores_local_and_unpublished_edits_and_still_fetches(repos, monkeypatch):
    import auto_sync
    pc, cloud = repos
    monkeypatch.setattr(auto_sync, "BASE_DIR", pc)
    monkeypatch.setattr(auto_sync, "REMOTE", git(pc, "remote", "get-url", "origin"))
    mirror = SnapshotGit(cloud, "git")
    before = git(cloud, "rev-parse", "HEAD")
    commit(pc, [BASE, dict(BASE, flight_no="CZ6827")], "11")
    git(pc, "push", "origin", "main")
    published = git(pc, "rev-parse", "HEAD")
    commit(pc, [BASE, dict(BASE, flight_no="TV9917")], "12", extra=True)
    (pc / "notes").write_text("work in progress")
    git(pc, "add", "notes")
    pc_status = git(pc, "status", "--porcelain")
    with mirror.exclusive():
        auto_sync._cache_published(mirror)
        assert git(cloud, "rev-parse", auto_sync.CACHE_REF) == published
        assert git(cloud, "rev-parse", "origin/main") == git(cloud, "rev-parse", "HEAD") == before
        assert not (cloud / "notes").exists()
        assert json.loads((cloud / FILE).read_bytes()) == [BASE]
        auto_sync._cache_published(mirror)
        mirror.pull()
    assert git(pc, "status", "--porcelain") == pc_status
    assert git(cloud, "rev-parse", "HEAD") == git(cloud, "rev-parse", "origin/main") == published
    assert {r["flight_no"] for r in json.loads((cloud / FILE).read_bytes())} == {"CA101", "CZ6827"}
    assert_clean(cloud)


def test_cache_skips_wrong_remote_stale_checkout_and_non_fast_forward(repos, monkeypatch):
    import auto_sync
    pc, cloud = repos
    monkeypatch.setattr(auto_sync, "BASE_DIR", pc)
    mirror = SnapshotGit(cloud, "git")
    commit(pc, [BASE], "11")
    git(pc, "push", "origin", "main")
    auto_sync._cache_published(mirror)
    assert not git(cloud, "for-each-ref", auto_sync.CACHE_REF)
    monkeypatch.setattr(auto_sync, "REMOTE", git(pc, "remote", "get-url", "origin"))
    git(cloud, "pull", "--ff-only")
    commit(cloud, [BASE], "12")
    git(cloud, "push", "origin", "main")
    auto_sync._cache_published(mirror)
    assert not git(cloud, "for-each-ref", auto_sync.CACHE_REF)
    # A newer cache checkpoint cannot be replaced by an older workspace.
    git(pc, "pull", "--ff-only")
    commit(pc, [BASE], "13")
    git(pc, "push", "origin", "main")
    commit(cloud, [BASE], "14")
    newer = git(cloud, "rev-parse", "HEAD")
    git(cloud, "update-ref", auto_sync.CACHE_REF, newer)
    auto_sync._cache_published(mirror)
    assert git(cloud, "rev-parse", auto_sync.CACHE_REF) == newer
    assert git(cloud, "rev-parse", "HEAD") == newer


def test_scheduled_cache_failure_keeps_remote_fetch_mandatory(repos, monkeypatch):
    import auto_sync
    pc, _ = repos
    home, db = pc.parent / "private", pc.parent / "pc.db"
    remote = str(pc.parent / "origin")
    monkeypatch.setattr(auto_sync, "BASE_DIR", pc)
    monkeypatch.setattr(auto_sync, "REMOTE", remote)
    assert auto_sync.synchronize(home, remote, db)["ok"]
    commit(pc, [BASE], "11")
    git(pc, "push", "origin", "main")
    calls = []
    run = SnapshotGit.run

    def fail_local(self, *args, **kwargs):
        if args[0] == "fetch":
            calls.append(args)
            if args[-1].endswith(auto_sync.CACHE_REF):
                raise SyncError("cache unavailable")
        return run(self, *args, **kwargs)

    monkeypatch.setattr(SnapshotGit, "run", fail_local)
    result = auto_sync.synchronize(home, remote, db)
    assert calls[0][-1].endswith(auto_sync.CACHE_REF) and calls[-1] == ("fetch", "origin", "main")
    assert result["ok"] and git(pc, "rev-parse", "HEAD").startswith(result["revision"])


def test_timer_overlap_leaves_status_owned_by_running_sync(repos, tmp_path, monkeypatch):
    import auto_sync
    pc, _ = repos
    monkeypatch.setattr(auto_sync, "HOME", tmp_path)
    status = tmp_path / "status.json"
    status.write_bytes(b'{"ok":true,"revision":"1234567"}')
    before = status.read_bytes()
    current = SnapshotGit(pc, "git")

    def overlap():
        with SnapshotGit(pc, "git").exclusive():
            pytest.fail("overlapping sync entered checkout")

    monkeypatch.setattr(auto_sync, "synchronize", overlap)
    with current.exclusive():
        assert auto_sync.main() == 0
        assert status.read_bytes() == before


def test_local_objects_cannot_substitute_for_failed_upstream_fetch(repos, monkeypatch):
    import auto_sync
    pc, _ = repos
    home, db = pc.parent / "private", pc.parent / "pc.db"
    remote = str(pc.parent / "origin")
    monkeypatch.setattr(auto_sync, "BASE_DIR", pc)
    monkeypatch.setattr(auto_sync, "REMOTE", remote)
    assert auto_sync.synchronize(home, remote, db)["ok"]
    checkout = home / "repo"
    before = git(checkout, "rev-parse", "HEAD")
    commit(pc, [BASE, dict(BASE, flight_no="CZ6827")], "11")
    git(pc, "push", "origin", "main")
    published = git(pc, "rev-parse", "HEAD")
    run = SnapshotGit.run

    def offline(self, *args, **kwargs):
        if args == ("fetch", "origin", "main"):
            raise SyncError("offline")
        return run(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(SnapshotGit, "run", offline)
        with pytest.raises(SyncError, match="offline"):
            auto_sync.synchronize(home, remote, db)
    assert git(checkout, "rev-parse", auto_sync.CACHE_REF) == published
    assert git(checkout, "rev-parse", "origin/main") == git(checkout, "rev-parse", "HEAD") == before
    with get_conn(db) as conn:
        assert not conn.execute("SELECT 1 FROM flight_records WHERE flight_no='CZ6827'").fetchone()
    assert auto_sync.synchronize(home, remote, db)["ok"]
    with get_conn(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM flight_records WHERE flight_no='CZ6827'").fetchone()[0] == 1


def test_failed_sync_keeps_only_last_successful_snapshot_and_does_not_advance_it(tmp_path, monkeypatch):
    import auto_sync
    import kv_usage

    path = tmp_path / "status.json"
    monkeypatch.setattr(auto_sync, "HOME", tmp_path)
    monkeypatch.setattr(kv_usage, "usage", lambda home: None)
    first = "2027-01-01T12:06:03+08:00"
    times = iter([first, "2027-01-01T12:16:03+08:00", "2027-01-01T12:26:03+08:00",
                  "2027-01-01T12:36:03+08:00"])
    monkeypatch.setattr(auto_sync, "now_iso", lambda: next(times))
    snapshot = dict(last_run_bjt=first, today_total_flights=160, days_stored=12,
                    revision="abc1234", western_today={"day": DAY}, radar_health={"sources": {}})
    monkeypatch.setattr(auto_sync, "synchronize", lambda: dict(snapshot, ok=True, summary="old", other="omit"))
    assert auto_sync.main() == 0

    def failed():
        raise RuntimeError("private-detail")

    monkeypatch.setattr(auto_sync, "synchronize", failed)
    for minute in ("16", "26"):
        assert auto_sync.main() == 1
        status = json.loads(path.read_bytes())
        assert not status["ok"] and status["last_success"] == first and status["checked"][14:16] == minute
        assert snapshot.items() <= status.items()
        assert "other" not in status and "private-detail" not in status["summary"]
    monkeypatch.setattr(auto_sync, "synchronize", lambda: dict(snapshot, ok=True, summary="new"))
    assert auto_sync.main() == 0 and "last_success" not in json.loads(path.read_bytes())
    for raw in [b"{", b"[]", b'{"ok":true,"checked":"invalid"}']:
        path.write_bytes(raw)
        assert auto_sync._last_snapshot(path) == {}


def test_scheduled_fetch_plans_only_from_main_and_resumes_at_a_completed_pack(tmp_path, monkeypatch):
    import auto_sync

    ids = [f"{i:040x}" for i in range(14)]
    old = "1700000000 " + ids[1] + " refs/remotes/origin/main"
    lines = old
    calls = []
    history = ids[::-1]

    def run(self, cmd, *args, **kwargs):
        if cmd == "for-each-ref":
            return lines
        calls.append(cmd)
        assert self.root != tmp_path / "repo"
        if cmd == "clone":
            assert all(arg in args for arg in ["--filter=tree:0", "--no-checkout", auto_sync.REMOTE])
            return ""
        assert cmd == "rev-list" and args == ("--first-parent", "main")
        if not history:
            raise SyncError("offline")
        return "\n".join(history)

    mirror = SnapshotGit(tmp_path / "repo", "git")
    monkeypatch.setattr(SnapshotGit, "run", run)
    monkeypatch.setattr(auto_sync.time, "time", lambda: 1700010800)
    assert auto_sync._catch_up(mirror) == [ids[4], ids[7], ids[10]]
    lines = old + "\n1700003600 " + ids[4] + " refs/aeropattern/catch-up"
    assert auto_sync._catch_up(mirror) == [ids[7], ids[10]]
    history = history[:5]  # No common history.
    assert auto_sync._catch_up(mirror) == []
    history = []
    assert auto_sync._catch_up(mirror) == []
    assert not list(tmp_path.iterdir())
    calls.clear()
    lines = old + "\n1700009000 " + ids[10] + " refs/aeropattern/catch-up"
    assert auto_sync._catch_up(mirror) == []
    assert not calls


def test_interrupted_scheduled_fetch_resumes_without_advancing_branch_or_origin(repos, monkeypatch):
    import auto_sync

    pc, cloud = repos
    initial = git(pc, "rev-parse", "HEAD")
    ids = [initial]
    for hour in range(11, 20):
        commit(cloud, [BASE, dict(BASE, flight_no=f"CA{hour}1")], str(hour))
        ids.append(git(cloud, "rev-parse", "HEAD"))
    git(cloud, "push")
    g = SnapshotGit(pc, "git")
    original = g.run
    def cut(cmd, *args, **kwargs):
        if cmd == "fetch" and args[-1].startswith(ids[6]):
            raise SyncError("interrupted")
        return original(cmd, *args, **kwargs)

    with g.exclusive():
        monkeypatch.setattr(g, "run", cut)
        with pytest.raises(SyncError, match="interrupted"):
            g.pull(checkpoints=[ids[3], ids[6]])
        assert git(pc, "rev-parse", auto_sync.CACHE_REF) == ids[3]
        assert git(pc, "rev-parse", "origin/main") == git(pc, "rev-parse", "HEAD") == initial
        assert_clean(pc)
        monkeypatch.setattr(g, "run", original)
        g.pull(checkpoints=[ids[6]])
    assert git(pc, "rev-parse", "HEAD") == ids[-1]
    assert git(pc, "rev-parse", "origin/main") == ids[-1]
    assert not git(cloud, "for-each-ref", auto_sync.CACHE_REF)
    assert_clean(pc)


def test_batched_fetch_uses_one_deadline_and_validates_each_checkpoint(tmp_path, monkeypatch):
    from backend.services import cloud_git
    calls = []
    def do(command, **kwargs):
        calls.append((command, kwargs["timeout"]))
        return subprocess.CompletedProcess(command, 0, b"")

    clock = iter([0, 2, 71, 173])
    monkeypatch.setattr(subprocess, "run", do)
    monkeypatch.setattr(cloud_git, "time", type("Clock", (), {"monotonic": lambda: next(clock)}))
    g = SnapshotGit(tmp_path, "git")
    g._fetch(["b" * 40, "c" * 40])
    assert [c[1] for c in calls] == [328, 259, 157]
    assert calls[-1][0] == ["git", "fetch", "origin", "main"]
    assert all("--no-write-fetch-head" in c[0] and "--no-tags" in c[0] for c in calls[:-1])
    monkeypatch.setattr(cloud_git, "time", type("Clock", (), {"monotonic": lambda: 500}))
    with pytest.raises(SyncError):
        g._fetch(["--tags"])
    with pytest.raises(SyncError):
        g.run("fetch", "origin", "main", deadline=500)
    assert len(calls) == 3
