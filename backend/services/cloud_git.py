"""Guard GitHub snapshot synchronization. Git diagnostics can contain credentials."""
import errno
import json
from backend import cz_context, movement_history
from backend.flight_dedupe import deduplicate
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from backend.database import SOURCE_PRIORITY
from backend.flight_legs import (EVIDENCE, PENDING, RADAR, conflicts, global_counts,
                                  merge_radar_times, remember, separate_radar_evidence)
from backend.services.collector import is_china_related

STATUS = "cloud_data/latest_status.json"
CACHE_REF = "refs/aeropattern/catch-up"
DAILY = re.compile(r"cloud_data/flights/(\d{4}-\d{2}-\d{2})\.json")
MOVEMENTS = re.compile(r"cloud_data/(?:movements|connections)/(\d{4}-\d{2}-\d{2})\.json")
CZ_FLEET = re.compile(r"cloud_data/cz_fleet/(\d{4}-\d{2}-\d{2})\.json")


class SyncError(RuntimeError):
    pass


class SyncBusy(SyncError):
    """Another live process owns the private checkout."""


def read_rows(raw, day):
    date.fromisoformat(day)
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise SyncError("航班快照必须是数组")
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("flight_no"), str)
                or not row["flight_no"].strip() or not isinstance(row.get("origin", ""), str)
                or row.get("flight_date", day) != day):
            raise SyncError("航班快照的航班号、日期或始发地无效")
    return rows


def merge_rows(*groups):
    """Union exact daily keys. Prefer authoritative observations, then newer ones."""
    def rank(r):
        return SOURCE_PRIORITY.get(r.get("source"), 2), r.get("status") == PENDING, r.get("captured_at") or ""

    records = {}
    for rows in groups:
        for row in rows:
            key = (row["flight_no"], row.get("origin", ""))
            records.setdefault(key, []).append(row)
    result = []
    for key in sorted(records):
        candidates = sorted(records[key], key=rank, reverse=True)
        best = candidates[0].copy()
        for other in candidates[1:]:
            if other.get("source") == "demo" and best.get("source") != "demo":
                continue
            if (best.get("source") in RADAR and other.get("source") in RADAR
                    and other.get("status") == PENDING and best.get("destination") == other.get("destination")):
                best["status"] = PENDING
            if (conflicts(best, other) or (best.get("status") == PENDING) != (other.get("status") == PENDING)):
                if (best.get("source") in EVIDENCE or best.get("status") == PENDING
                        or other.get("source") in EVIDENCE or other.get("status") == PENDING
                        or (best.get("source") in RADAR and other.get("source") in RADAR)
                        or "global" in (best.get("capture_method"), other.get("capture_method"))):
                    best = remember(best, other)
                continue
            if separate_radar_evidence(best, other):
                best = remember(best, other)
                continue  # Never transfer a time or tail between observations.
            best = merge_radar_times(best, other)
            if other.get("prior_observations"):
                prior = best.get("prior_observations", []).copy()
                for old in other["prior_observations"]:
                    if old not in prior:
                        prior.append(old)
                best["prior_observations"] = prior
            for field, value in other.items():
                if field == "radar_times":
                    continue
                if field not in best or best[field] in ("", None, "UNKNOWN"):
                    best[field] = value
        result.append(best)
    return result


def write_snapshot(path, content):
    # A failed write must leave the previous snapshot readable.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def save_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = deduplicate(rows)
    lines = [json.dumps(r, ensure_ascii=False, separators=(",", ":"), sort_keys=True) for r in rows]
    write_snapshot(path, "[\n" + ",\n".join(lines) + "\n]\n" if rows else "[]\n")


def refresh_status(directory, versions=None):
    from western_watch import update_overview
    path = directory.parent / "latest_status.json"
    if versions is None:
        versions = [json.loads(path.read_text(encoding="utf-8"))] if path.exists() else []
    if any(not isinstance(v, dict) for v in versions):
        raise SyncError("云端状态文件格式错误")
    # Preserve per-run telemetry (including source_counts) from the latest collector.
    status = {}
    for version in sorted(versions, key=lambda v: v.get("last_run_bjt", "")):
        status.update(version)
    files = sorted(p for p in directory.glob("*.json") if DAILY.fullmatch("cloud_data/flights/" + p.name))
    if not files:
        raise SyncError("缺少每日航班快照，无法重算状态")
    daily = files[-1]
    rows = read_rows(daily.read_bytes(), daily.stem)
    if "global_feed" in status or any(r.get("capture_method") == "global" for r in rows):
        status.setdefault("global_feed", {}).update(global_counts(rows))
    routed = sum(1 for r in rows if r.get("status") != PENDING and r.get("origin") and r.get("destination"))
    china = sum(is_china_related(r.get("callsign"), r.get("registration"), r.get("origin"),
                                 r.get("destination"), icao_hex=r.get("icao_hex")) for r in rows)
    status.update(today_date=daily.stem, today_total_flights=len(rows), today_with_route=routed,
                  today_route_pct=round(100 * routed / max(1, len(rows)), 1),
                  china_flights_today=china, days_stored=len(files))
    update_overview(status, directory, daily.stem, rows)
    write_snapshot(path, json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


class SnapshotGit:
    def __init__(self, root, exe):
        self.root = root
        self.exe = exe

    def run(self, *args, deadline=None):
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true"}
        # After a PC has been offline, the first pack can contain hours of
        # snapshots. Allow progress on a slow link, but stop a stalled HTTP
        # transfer before the Windows task reaches its nine-minute limit.
        timeout = 60
        if args[0] in ("fetch", "clone", "pull"):
            # A pull performs another fetch before the rebase. Give it time
            # to update large daily files even on a busy Windows machine.
            timeout = 150 if args[0] == "pull" else 360
            env.setdefault("GIT_HTTP_LOW_SPEED_LIMIT", "256")
            env.setdefault("GIT_HTTP_LOW_SPEED_TIME", "50")
        def execute(cmd, seconds, environ):
            return subprocess.run([self.exe, *cmd], cwd=self.root, capture_output=True, timeout=seconds,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                  env=environ)

        try:
            started = time.monotonic()
            if deadline is not None:
                timeout = min(timeout, deadline - started)
                if timeout < 10:
                    raise SyncError("本轮下载时间已用完，下一轮将从已缓存的提交继续")
            p = execute(args, timeout, env)
            # A large pack after hours offline can stall on the first HTTP
            # transfer. Retry only the read-only fetch, within its original
            # wall-clock budget. Never retry a pull, rebase, push or auth error.
            if p.returncode and args == ("fetch", "origin", "main"):
                remaining = timeout - (time.monotonic() - started)
                error = (p.stderr or b"").lower()
                transient = (b"operation too slow", b"connection reset", b"early eof",
                             b"curl 18 ", b"curl 28 ", b"curl 56 ", b"curl 92 ",
                             b"could not resolve host", b"failed to connect to ", b"connection timed out",
                             b"failed to receive handshake", b"ssl_connect: ssl_error_syscall",
                             b"remote end hung up unexpectedly")
                refused = (b"authentication", b"permission denied", b"certificate", b"could not read username",
                           b"returned error: 4", b"repository not found", b"access denied", b"retry-after",
                           b"sec_e_untrusted_root", b"sec_e_wrong_principal", b"rate limit")
                if (remaining >= 60 and any(s in error for s in transient)
                        and not any(s in error for s in refused)):
                    retry_env = env.copy()
                    if "GIT_HTTP_LOW_SPEED_TIME" not in os.environ:
                        retry_env["GIT_HTTP_LOW_SPEED_TIME"] = "120"
                    p = execute(("-c", "http.version=HTTP/1.1", *args), remaining, retry_env)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SyncError(f"Git {args[0]} 无法运行或超时") from exc
        if p.returncode:
            raise SyncError(f"Git {args[0]} 失败，请检查仓库、网络和登录状态")
        return p.stdout.decode("utf-8").rstrip("\r\n")

    @contextmanager
    def exclusive(self):
        self.gitdir = Path(self.run("rev-parse", "--absolute-git-dir"))
        # Respect old clients until their directory lock is gone. A kernel
        # lock on a stable file survives neither process death nor a reboot.
        # Never unlink the file, or a waiter could lock a different inode.
        if (self.gitdir / "aeropattern-sync.lock").exists():
            raise SyncError("已有同步任务运行，请稍后重试或检查 .git/aeropattern-sync.lock")
        with (self.gitdir / "aeropattern-sync.guard").open("a+b") as guard:
            guard.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    raise SyncBusy("已有同步任务运行，请稍后重试") from exc
                raise SyncError("无法锁定同步仓库") from exc
            yield

    def rebasing(self):
        return any((self.gitdir / name).exists() for name in ("rebase-merge", "rebase-apply"))

    def check(self):
        if self.rebasing() or any((self.gitdir / n).exists() for n in
                                 ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "sequencer")):
            raise SyncError("仓库有未完成的 Git 操作，请先处理")
        if self.run("branch", "--show-current") != "main":
            raise SyncError("自动同步仅支持 main 分支")
        if self.run("status", "--porcelain", "-uno") or self.run("ls-files", "--others", "--exclude-standard", "--", "cloud_data"):
            raise SyncError("存在未提交的改动，请先提交或暂存到 stash 再同步")

    def check_outgoing(self):
        paths = self.run("log", "--format=", "--name-only", "origin/main..HEAD").splitlines()
        if any(p and p != STATUS and not DAILY.fullmatch(p) for p in paths):
            raise SyncError("本地有未推送的非快照提交，已阻止自动推送")
        return bool(paths)

    def resolve(self):
        conflicts = self.run("diff", "--name-only", "--diff-filter=U", "-z").rstrip("\0").split("\0")
        if any(p != STATUS and not any(pattern.fullmatch(p) for pattern in (DAILY, MOVEMENTS, CZ_FLEET))
               for p in conflicts):
            raise SyncError("存在非快照冲突或没有可自动合并的文件")
        versions = None
        for path in conflicts:
            # Missing stages indicate a deletion. Never resurrect an expired file.
            sides = [self.run("show", f":{stage}:{path}") for stage in (2, 3)]
            if path == STATUS:
                versions = [json.loads(s) for s in sides]
            elif match := CZ_FLEET.fullmatch(path):
                day = match[1]
                try:
                    left, right = (cz_context.decode(s, day) for s in sides)
                except (TypeError, ValueError) as exc:
                    raise SyncError("南航对照记录格式错误，未合并") from exc
                cz_context.write((self.root / path).parent, day, left | right)
            elif match := MOVEMENTS.fullmatch(path):
                day = match[1]
                try:
                    date.fromisoformat(day)
                    left, right = (movement_history.decode_day(s, day, merging=True) for s in sides)
                except (TypeError, ValueError) as exc:
                    raise SyncError("航班实绩凭证格式错误，未合并") from exc
                # Retain disagreements: the read side withholds ambiguous
                # times or registrations until independently confirmed.
                movement_history.write_day((self.root / path).parent, day,
                                           left[0] | right[0], left[1] | right[1])
            else:
                day = DAILY.fullmatch(path)[1]
                save_rows(self.root / path, merge_rows(*(read_rows(s, day) for s in sides)))
        refresh_status(self.root / "cloud_data/flights", versions)
        self.run("add", "--", *sorted(set(conflicts) | {STATUS}))

    def _fetch(self, checkpoints):
        if not checkpoints:
            self.run("fetch", "origin", "main")
            return
        # A completed pack stays reachable during an interruption. Neither the
        # worktree nor origin/main moves before the normal authenticated fetch.
        # Reserve time for the optional graph read in the same six-minute budget.
        deadline = time.monotonic() + 330
        for oid in checkpoints:
            if not isinstance(oid, str) or not re.fullmatch(r"[0-9a-f]{40}", oid):
                raise SyncError("无效的云端提交标识")
            self.run("fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                     "origin", f"{oid}:{CACHE_REF}", deadline=deadline)
        self.run("fetch", "origin", "main", deadline=deadline)

    def pull(self, *, checkpoints=()):
        self.check()
        self._fetch(checkpoints)
        pending = self.check_outgoing()
        before = self.run("rev-parse", "HEAD") if pending else None
        try:
            command = ("pull", "--rebase", "--no-autostash", "origin", "main")
            while True:
                try:
                    self.run(*command)
                    break
                except SyncError:
                    if not self.rebasing():
                        raise
                self.resolve()
                command = ("rebase", "--continue")
            self.check()
            # Git can combine disjoint line edits without noticing stale totals.
            if pending and before != self.run("rev-parse", "HEAD") and self.check_outgoing():
                refresh_status(self.root / "cloud_data/flights")
                if self.run("diff", "--name-only", "--", STATUS):
                    self.run("commit", "--only", "-m", "chore(sync): refresh rebased totals", "--", STATUS)
        except Exception as exc:
            if self.rebasing():
                try:
                    self.run("rebase", "--abort")
                except SyncError:
                    raise SyncError("自动回退失败，请检查 git status 和 git rebase --abort") from exc
                reason = str(exc) if isinstance(exc, SyncError) else "快照内容无效"
                raise SyncError(f"{reason}，已撤销本次变基") from exc
            raise

    def publish(self, paths):
        if paths:
            self.run("add", "--", *paths)
            if self.run("diff", "--cached", "--name-only", "--", *paths):
                self.run("commit", "--only", "-m", "chore(sync): merge PC flight snapshots", "--", *paths)
            self.pull()
        self.check()
        if not self.check_outgoing():
            return False
        head = self.run("rev-parse", "HEAD")
        self.run("push", "origin", f"{head}:refs/heads/main")
        return True
