"""flakeguard command line.

  flakeguard check   --history h.json reports/*.xml   # classify this run's failures; exit 1 only on real ones
  flakeguard ingest  --history h.json --run-id 42 --commit abc reports/*.xml
  flakeguard report  --history h.json --html report.html --markdown report.md
  flakeguard simulate --out sample-history.json        # labelled demo history
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from pathlib import Path

from . import history as H
from .analyze import check
from .junit import parse_junit, merge_attempts
from .report import markdown_check, markdown_report, html_dashboard, to_json


def _expand(patterns):
    files = []
    for p in patterns:
        hits = sorted(glob.glob(p, recursive=True))
        files.extend(hits if hits else ([p] if Path(p).exists() else []))
    seen, out = set(), []
    for f in files:
        if f not in seen:
            seen.add(f); out.append(f)
    return out


def _read_reports(patterns):
    files = _expand(patterns)
    if not files:
        sys.exit(f"flakeguard: no JUnit XML reports matched {patterns}")
    return merge_attempts([parse_junit(f) for f in files]), files


def _write(path, text):
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(text, encoding="utf-8")


def cmd_check(a):
    hist = H.load(a.history)
    current, files = _read_reports(a.reports)
    verdicts, blocked = check(hist, current, block_known_flaky=a.block_known_flaky)
    md = markdown_check(verdicts, blocked, hist)
    print(md)
    _write(a.summary, md)
    step = os.environ.get("GITHUB_STEP_SUMMARY")
    if step and not a.no_step_summary:
        with open(step, "a", encoding="utf-8") as fh:
            fh.write(md)
    if a.json:
        _write(a.json, json.dumps({"blocked": blocked, "verdicts": [v.__dict__ for v in verdicts]}, indent=1))
    if a.record:
        if not (a.run_id and a.commit):
            sys.exit("flakeguard: --record needs --run-id and --commit")
        H.add_run(hist, current, run_id=a.run_id, commit=a.commit, branch=a.branch,
                  runner=a.runner, keep=a.keep)
        H.save(hist, a.history)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"blocked={'true' if blocked else 'false'}\n")
            fh.write(f"new_failures={sum(v.blocking for v in verdicts)}\n")
            fh.write(f"flaky_failures={sum(not v.blocking for v in verdicts)}\n")
    return 1 if blocked else 0


def cmd_ingest(a):
    hist = H.load(a.history)
    current, files = _read_reports(a.reports)
    H.add_run(hist, current, run_id=a.run_id, commit=a.commit, branch=a.branch,
              time=a.time, runner=a.runner, keep=a.keep)
    H.save(hist, a.history)
    print(f"flakeguard: recorded run {a.run_id} ({len(current)} tests from {len(files)} report(s)); "
          f"history now has {len(hist['runs'])} runs")
    return 0


def cmd_report(a):
    hist = H.load(a.history)
    if not hist["runs"]:
        print("flakeguard: history is empty"); return 0
    md = markdown_report(hist)
    if a.markdown:
        _write(a.markdown, md)
    if a.html:
        note = f'<p class="note">{a.note}</p>' if a.note else ""
        _write(a.html, html_dashboard(hist, title=a.title, repo=a.repo, note=note))
    if a.json:
        _write(a.json, to_json(hist))
    if not (a.markdown or a.html or a.json):
        print(md)
    return 0


def cmd_simulate(a):
    from .simulate import simulate, SimConfig
    sim = simulate(SimConfig(seed=a.seed, n_tests=a.tests, n_commits=a.commits))
    H.save(sim.history, a.out)
    print(f"flakeguard: wrote {len(sim.history['runs'])} simulated runs to {a.out} "
          f"({len(sim.flaky)} flaky tests, {len(sim.regressions)} regressions)")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="flakeguard", description="Find flaky tests in CI and stop them blocking merges.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, reports=True):
        sp.add_argument("--history", default="flakeguard-history.json", help="history JSON file (default: %(default)s)")
        if reports:
            sp.add_argument("reports", nargs="+", help="JUnit XML files or globs; several files = shards or retries of one run")

    c = sub.add_parser("check", help="classify the failures in this run")
    common(c)
    c.add_argument("--block-known-flaky", action="store_true", help="also block on known flaky tests")
    c.add_argument("--summary", help="write the Markdown summary to this file")
    c.add_argument("--json", help="write verdicts as JSON")
    c.add_argument("--no-step-summary", action="store_true", help="do not write to $GITHUB_STEP_SUMMARY")
    c.add_argument("--record", action="store_true", help="also add this run to the history")
    for opt in ("--run-id", "--commit", "--branch", "--runner"):
        c.add_argument(opt, default="")
    c.add_argument("--keep", type=int, default=500)
    c.set_defaults(func=cmd_check)

    i = sub.add_parser("ingest", help="add a run to the history")
    common(i)
    i.add_argument("--run-id", required=True); i.add_argument("--commit", required=True)
    i.add_argument("--branch", default=""); i.add_argument("--runner", default="")
    i.add_argument("--time"); i.add_argument("--keep", type=int, default=500)
    i.set_defaults(func=cmd_ingest)

    r = sub.add_parser("report", help="write Markdown / HTML / JSON reports")
    common(r, reports=False)
    r.add_argument("--html"); r.add_argument("--markdown"); r.add_argument("--json")
    r.add_argument("--title", default="FlakeGuard report"); r.add_argument("--repo", default="")
    r.add_argument("--note", default="", help="HTML note shown at the top of the dashboard")
    r.set_defaults(func=cmd_report)

    s = sub.add_parser("simulate", help="write a labelled simulated history")
    s.add_argument("--out", default="sample-history.json"); s.add_argument("--seed", type=int, default=1)
    s.add_argument("--tests", type=int, default=300); s.add_argument("--commits", type=int, default=150)
    s.set_defaults(func=cmd_simulate)

    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
