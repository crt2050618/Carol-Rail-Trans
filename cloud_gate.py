"""Avoid duplicate sweeps and safely rebase concurrent snapshot writes on Actions."""
import json
import os
import sys
from datetime import datetime, timezone, timedelta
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


def archive_due(now, last, trigger, reviews=False):
    local = now.astimezone(timezone(timedelta(hours=8)))
    if reviews and local.minute < 12:
        return True
    yesterday = (local.date() - timedelta(days=1)).isoformat()
    if last >= yesterday or (last == (local.date() - timedelta(days=2)).isoformat() and local.hour < 12):
        return False
    return trigger == "push" or (local.hour % 2 == 0 and local.minute < 10)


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
            coverage = Path("cloud_data/coverage.json")
            from archive_schedule import pending_reviews
            previous = json.loads(coverage.read_bytes()) if coverage.exists() else {}
            now = datetime.now(timezone.utc)
            local = now.astimezone(timezone(timedelta(hours=8)))
            reviews = pending_reviews(local.date(), previous, coverage.parent / "flights")
            retry = archive_due(now, previous.get("day", ""), os.environ.get("GITHUB_EVENT_NAME"), reviews)
            print("archive=" + ("yes" if retry else "no"), file=out)
            # Use existing hourly dispatch opportunities. Keep failures out
            # of the live collection path and retry at most every six hours.
            local = datetime.now(timezone(timedelta(hours=8)))
            try:
                catalog = json.loads(Path("cloud_data/liveries.json").read_bytes())
                refresh = (catalog.get("checked") != local.date().isoformat()
                           and local.hour in (2, 8, 14, 20) and local.minute < 10)
            except (OSError, ValueError, AttributeError):
                print("::warning::Livery catalog unavailable")
                refresh = False
            print("liveries=" + ("yes" if refresh else "no"), file=out)
