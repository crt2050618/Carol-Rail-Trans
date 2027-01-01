"""One-shot scheduled sync. Only the private Git checkout is modified."""
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from backend.config import BASE_DIR
from backend.database import DB_PATH, init_db, now_iso
from backend.services.cloud_git import CACHE_REF, SnapshotGit, SyncBusy, SyncError
from backend.services.cloud_sync import _find_git_exe, _sync_snapshots

REMOTE = "https://github.com/crt2050618/Carol-Rail-Trans.git"
HOME = BASE_DIR / "data/auto_sync"


def _scheduled_git(exe, program_files):
    """Skip the extra Git for Windows launcher only in a complete system install."""
    if not program_files:
        return exe
    base = Path(program_files) / "Git"
    if not base.is_absolute() or Path(exe) != base / "cmd/git.exe":
        return exe
    native = base / "ucrt64/bin/git.exe"
    https = base / "ucrt64/libexec/git-core/git-remote-https.exe"
    try:
        if all(p.is_file() and p.resolve() == p for p in (native, https)):
            return str(native)
    except (OSError, RuntimeError):
        pass
    return exe


def _cache_published(git):
    """Reuse recently published objects when running from a developer checkout.

    Only the private cache ref may move. The normal remote fetch remains
    mandatory even after a successful local transfer.
    """
    upstream = "refs/remotes/origin/main"
    try:
        if not (BASE_DIR / ".git").is_dir():
            return
        end = time.monotonic() + 20
        source = SnapshotGit(BASE_DIR, git.exe)
        if source.run("remote", "get-url", "origin", deadline=end) != REMOTE:
            return
        tip = source.run("rev-parse", "--verify", upstream, deadline=end)
        if not re.fullmatch(r"[0-9a-f]{40}", tip):
            return
        refs = git.run("for-each-ref", "--format=%(refname) %(objectname)",
                       upstream, CACHE_REF, deadline=end)
        known = dict(line.split() for line in refs.splitlines())
        if upstream not in known or tip in known.values():
            return
        # Skip stale or diverged workspaces, large backlogs and any attempt
        # to move a newer checkpoint backwards. Never read the working tree.
        recent = source.run("rev-list", "--first-parent", "--max-count=145",
                            tip, deadline=end).splitlines()
        if known[upstream] not in recent:
            return
        if CACHE_REF in known and known[CACHE_REF] not in recent:
            git.run("merge-base", "--is-ancestor", CACHE_REF, upstream, deadline=end)
        git.run("fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                str(BASE_DIR.resolve()), f"{tip}:{CACHE_REF}", deadline=end)
    except (SyncError, OSError, ValueError):
        return  # Always fall back to the normal GitHub path.


def _catch_up(git):
    """Read only the public commit graph for a stale private checkout."""
    lines = git.run("for-each-ref", "--format=%(committerdate:unix) %(objectname) %(refname)",
                    "refs/remotes/origin/main", CACHE_REF)
    refs = {}
    for line in lines.splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[0].isdigit() and re.fullmatch(r"[0-9a-f]{40}", fields[1]):
            refs[fields[2]] = (int(fields[0]), fields[1])
    origin = refs.get("refs/remotes/origin/main")
    if not origin:
        return []
    stamp, base = max(origin, refs.get(CACHE_REF, origin))
    age = time.time() - stamp
    if age < 3600:
        return []
    # A separate, treeless clone cannot leave the data checkout with missing
    # objects or change its Git config. Do not request file names or diffs.
    depth = min(8192, 32 + int(age // 240))
    try:
        with tempfile.TemporaryDirectory(dir=git.root.parent, prefix="commits-") as tmp:
            end = time.monotonic() + 25
            SnapshotGit(Path(tmp), git.exe).run(
                "clone", "--no-checkout", "--no-tags", "--single-branch", "--branch", "main",
                f"--depth={depth}", "--filter=tree:0", REMOTE, "graph", deadline=end)
            graph = SnapshotGit(Path(tmp) / "graph", git.exe)
            commits = graph.run("rev-list", "--first-parent", "main", deadline=end).splitlines()
            recent = commits[:commits.index(base)]
    except (SyncError, ValueError, OSError):
        return []  # This optional optimization must not block an ordinary pull.
    # Retain a complete pack every three commits. The normal fetch handles
    # the last few updates and is the only authority for origin/main.
    return list(reversed(recent))[2:-2:3] if len(recent) >= 6 else []


def synchronize(home=HOME, remote=REMOTE, db=DB_PATH):
    home.mkdir(parents=True, exist_ok=True)
    root = home / "repo"
    exe = _find_git_exe()
    if not exe:
        raise SyncError("未找到 Git")
    if os.name == "nt" and not os.environ.get("GIT_EXEC_PATH"):
        exe = _scheduled_git(exe, os.environ.get("ProgramFiles"))
    if not (root / ".git").is_dir():
        SnapshotGit(home, exe).run("clone", "--sparse", "--depth", "1", "--single-branch", "--no-tags",
                                    "--branch", "main", remote, "repo")
    git = SnapshotGit(root, exe)
    with git.exclusive():
        if any(git.run("remote", "get-url", *args, "origin") != remote for args in [(), ("--push",)]):
            raise SyncError("自动同步仓库地址不匹配")
        if not (root / "cloud_data").exists() or (root / "tests").exists():
            git.run("sparse-checkout", "set", "cloud_data")
        git.run("config", "--local", "user.name", "AeroPattern PC")
        git.run("config", "--local", "user.email", "aeropattern@users.noreply.github.com")
        if remote == REMOTE:
            _cache_published(git)
        git.pull(checkpoints=_catch_up(git) if remote == REMOTE else ())
        init_db(db)
        result = _sync_snapshots(db, root / "cloud_data/flights", git, True, automatic=True)
        status = json.loads((root / "cloud_data/latest_status.json").read_bytes())
        return {"ok": True, "summary": result["summary"], "records": result["stats"]["real_records"],
                "radar_health": status.get("radar_health", {}),
                "western_today": status.get("western_today"),
                "revision": git.run("rev-parse", "--short", "HEAD"),
                **{key: status[key] for key in ("last_run_bjt", "today_total_flights", "days_stored") if key in status}}


def _last_snapshot(path):
    """Keep the last imported data timestamp distinct from the failed attempt."""
    try:
        saved = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    when = saved.get("checked") if saved.get("ok") is True else saved.get("last_success")
    try:
        stamp = datetime.fromisoformat(when)
    except (TypeError, ValueError):
        return {}
    if not (stamp.tzinfo and isinstance(saved.get("last_run_bjt"), str)
            and isinstance(saved.get("today_total_flights"), int)):
        return {}
    fields = ("last_run_bjt", "today_total_flights", "days_stored", "revision", "records",
              "western_today", "radar_health")
    return {"last_success": stamp.isoformat(), **{key: saved[key] for key in fields if key in saved}}


def main():
    os.environ["GCM_INTERACTIVE"] = "Never"
    HOME.mkdir(parents=True, exist_ok=True)
    try:
        result = synchronize()
    except SyncBusy as exc:
        # The owner will publish its result. Do not race it with stale data
        # or count an overlapping timer as a failed download.
        if sys.stdout:
            print(str(exc))
        return 0
    except Exception as exc:
        reason = str(exc) if isinstance(exc, SyncError) else type(exc).__name__
        previous = _last_snapshot(HOME / "status.json")
        note = ""
        if previous:
            stamp = previous["last_success"][:16].replace("T", " ")
            note = f"。数据源状态沿用 {stamp} 上次同步结果"
        result = {"ok": False, "summary": f"自动同步未完成，下一轮重试（{reason}）{note}", **previous}
    result["checked"] = now_iso()
    try:
        from kv_usage import usage
        result["kv"] = usage(HOME)
    except Exception:
        # Analytics must never fail a sync or expose authentication diagnostics.
        result["kv"] = None
    tmp = HOME / f"status-{os.getpid()}.tmp"
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(HOME / "status.json")
    if sys.stdout:
        print(result["summary"])
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
