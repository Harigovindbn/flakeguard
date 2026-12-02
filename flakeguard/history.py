"""A small JSON file holding recent CI runs.

{"version": 1, "runs": [
   {"run_id": "1234", "commit": "abc123", "branch": "main",
    "time": "2026-12-01T10:00:00Z", "runner": "ubuntu-latest",
    "results": {"tests/test_cart.py::test_total": ["fail", "pass"]}}
]}

Keep it in the Actions cache (see action.yml), a branch, or an artifact.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

VERSION = 1


def empty() -> dict:
    return {"version": VERSION, "runs": []}


def load(path) -> dict:
    p = Path(path)
    if not p.exists() or p.stat().st_size == 0:
        return empty()
    data = json.loads(p.read_text(encoding="utf-8"))
    data.setdefault("runs", [])
    data.setdefault("version", VERSION)
    return data


def save(data: dict, path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")


def add_run(data: dict, results: dict[str, list[str]], *, run_id: str, commit: str,
            branch: str = "", time: str | None = None, runner: str = "",
            keep: int = 500) -> dict:
    """Append one run (replacing an earlier entry with the same run_id) and trim."""
    time = time or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    runs = [r for r in data["runs"] if str(r.get("run_id")) != str(run_id)]
    runs.append({"run_id": str(run_id), "commit": commit, "branch": branch,
                 "time": time, "runner": runner, "results": results})
    data["runs"] = runs[-keep:] if keep else runs
    return data
