"""Avoid duplicate sweeps and safely rebase concurrent snapshot writes on Actions."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import sleep


def due(trigger, status, now):
    if trigger not in {"workflow_dispatch", "schedule"}:
        return True
    try:
        age = (now - datetime.fromisoformat(status["last_run_bjt"])).total_seconds()
    except (ValueError, KeyError, TypeError):
        return True
    return not 0 <= age < 8 * 60


def publish(root):
    from backend.services.cloud_git import SnapshotGit, SyncError

    # Disposable main checkout. Never force-push or abort someone else's rebase.
    git = SnapshotGit(root, "git")
    with git.exclusive():
        git.check()
        for attempt in range(3):
            try:
                git.run("pull", "--rebase", "origin", "main")
            except SyncError:
                if not git.rebasing():
                    raise
                try:
                    git.resolve()
                    git.run("rebase", "--continue")
                except Exception:
                    if git.rebasing():
                        git.run("rebase", "--abort")
                    raise
            git.check()
            try:
                git.run("push", "origin", "HEAD:main")
                return
            except SyncError:
                if attempt == 2:
                    raise
                sleep(2)


if __name__ == "__main__":
    if sys.argv[1:] == ["publish"]:
        publish(Path.cwd())
    else:
        path = Path("cloud_data/latest_status.json")
        status = json.loads(path.read_bytes()) if path.exists() else {}
        collect = due(os.environ.get("GITHUB_EVENT_NAME"), status, datetime.now(timezone.utc))
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print("collect=" + ("yes" if collect else "no"), file=out)
