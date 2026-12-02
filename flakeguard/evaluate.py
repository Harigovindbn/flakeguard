"""Score FlakeGuard on a labelled simulated history.

Two questions:
  1. Detection: at the end of the history, which tests does FlakeGuard call flaky?
     Precision and recall against the labels. Recall is also reported over the
     flaky tests that failed at least once (a test that never failed cannot be found).
  2. Gating: replay the history run by run. For each run, FlakeGuard only sees the
     runs before it. Compare with the usual rule (block on any failure, after
     retries if the run retried):
       - red builds caused only by flaky tests: how many are still blocked?
       - real regressions: is the first run on the breaking commit blocked?
"""
from __future__ import annotations

from .analyze import analyze, check, TestStats
from .simulate import Simulation


def _incremental_stats(runs):
    """Yield analyze() over runs[:i] for each i, reusing work where easy."""
    for i in range(len(runs)):
        yield i, analyze({"runs": runs[:i]})


def evaluate(sim: Simulation, *, replay_every: int = 1) -> dict:
    runs = sim.history["runs"]
    final = analyze(sim.history)
    predicted = {t for t, s in final.items() if s.status == "flaky" or
                 (s.status == "broken" and (s.mixed_commits or s.intermittent >= 2))}
    observable = {t for t in sim.flaky if any("fail" in r["results"].get(t, []) for r in runs)}
    tp = predicted & sim.flaky
    fp = predicted - sim.flaky
    detection = {
        "flaky_labelled": len(sim.flaky),
        "flaky_observable": len(observable),
        "predicted_flaky": len(predicted),
        "true_positives": len(tp),
        "false_positives": sorted(fp),
        "missed": sorted(observable - predicted),
        "precision": round(len(tp) / len(predicted), 3) if predicted else 1.0,
        "recall_all": round(len(tp) / len(sim.flaky), 3) if sim.flaky else 1.0,
        "recall_observable": round(len(tp & observable) / len(observable), 3) if observable else 1.0,
    }

    commit_idx = {c: i for i, c in enumerate(sim.commits)}
    reg_by_test = {t: (s, e) for t, s, e in sim.regressions}

    def active_regression(t, ci):
        if t not in reg_by_test:
            return False
        s, e = reg_by_test[t]
        return ci >= s and (e is None or ci < e)

    flake_only_red = flake_only_blocked = 0
    first_runs = {}   # regression test -> (blocked?) on the first run of its breaking commit
    false_block_runs = 0
    total_red_baseline = 0
    for i in range(0, len(runs), replay_every):
        run = runs[i]
        ci = commit_idx[run["commit"]]
        red_tests = [t for t, sts in run["results"].items() if sts and sts[-1] == "fail"]
        if not red_tests and not any("fail" in s for s in run["results"].values()):
            continue
        stats = analyze({"runs": runs[:i]})
        verdicts, blocked = check({}, run["results"], stats=stats)
        real = [t for t in red_tests if active_regression(t, ci)]
        if red_tests:
            total_red_baseline += 1
            if not real:
                flake_only_red += 1
                if blocked:
                    flake_only_blocked += 1
        if blocked and not real:
            false_block_runs += 1
        for t, (s, e) in reg_by_test.items():
            if ci == s and t not in first_runs:
                first_runs[t] = any(v.blocking and v.test == t for v in verdicts)
    caught = sum(first_runs.values())
    gating = {
        "red_runs_baseline": total_red_baseline,
        "flake_only_red_runs_baseline": flake_only_red,
        "flake_only_red_runs_flakeguard": flake_only_blocked,
        "flake_red_reduction": round(1 - flake_only_blocked / flake_only_red, 3) if flake_only_red else 0.0,
        "runs_blocked_without_real_regression": false_block_runs,
        "regressions": len(first_runs),
        "regressions_blocked_on_breaking_commit": caught,
        "regression_catch_rate": round(caught / len(first_runs), 3) if first_runs else 1.0,
    }
    return {"detection": detection, "gating": gating}
