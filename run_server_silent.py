"""Silent launcher for Windows Task Scheduler (pythonw.exe has sys.stdout/stderr = None)."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
LOG_PATH = BASE_DIR / "data" / "server.log"
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

# Redirect stdout/stderr to a log file so uvicorn never fails on pythonw.exe (where stdio is None)
_log_fh = open(LOG_PATH, "w", encoding="utf-8", buffering=1)
if sys.stdout is None:
    sys.stdout = _log_fh  # type: ignore[assignment]
if sys.stderr is None:
    sys.stderr = _log_fh  # type: ignore[assignment]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(_log_fh)],
)

import uvicorn  # noqa: E402


def main() -> None:
    uvicorn.run(
        "backend.main:app",
        host="0.0.0.0",
        port=8000,
        log_config=None,
    )


if __name__ == "__main__":
    main()
