"""One-shot scheduled sync. Only the private Git checkout is modified."""
import json
import os
import sys
from pathlib import Path

from backend.config import BASE_DIR
from backend.database import DB_PATH, init_db, now_iso
from backend.services.cloud_git import SnapshotGit, SyncError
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
        git.pull()
        init_db(db)
        result = _sync_snapshots(db, root / "cloud_data/flights", git, True, automatic=True)
        status = json.loads((root / "cloud_data/latest_status.json").read_bytes())
        return {"ok": True, "summary": result["summary"], "records": result["stats"]["real_records"],
                "radar_health": status.get("radar_health", {}),
                "western_today": status.get("western_today"),
                "revision": git.run("rev-parse", "--short", "HEAD"),
                **{key: status[key] for key in ("last_run_bjt", "today_total_flights", "days_stored") if key in status}}


def main():
    os.environ["GCM_INTERACTIVE"] = "Never"
    HOME.mkdir(parents=True, exist_ok=True)
    try:
        result = synchronize()
    except Exception as exc:
        reason = str(exc) if isinstance(exc, SyncError) else type(exc).__name__
        result = {"ok": False, "summary": f"自动同步未完成，下一轮重试（{reason}）"}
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
