"""Run the FlakeGuard evaluation and write eval/results.json.

Development sets were used while writing the rules. The held-out set was defined
and run once, after the rules in flakeguard/analyze.py were frozen; that first run
is kept in eval/holdout_first_run.json and is not overwritten by this script.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flakeguard.simulate import simulate, SimConfig  # noqa: E402
from flakeguard.evaluate import evaluate  # noqa: E402

SETS = {
    "dev_main": SimConfig(seed=1),
    "dev_short_no_retry": SimConfig(seed=11, n_commits=80, runs_per_commit=(1, 1), retry_prob=0.0),
    "dev_short_retry": SimConfig(seed=12, n_commits=80, runs_per_commit=(1, 2), retry_prob=0.5),
    # Held-out: different seed, bigger suite, lower flake rates, fewer retries, short
    # regressions, plus behaviours absent from the dev sets (tests failing together
    # during shared-service outages, and real regressions in already-flaky tests).
    "holdout": SimConfig(seed=2026, n_tests=500, n_commits=200, runs_per_commit=(1, 2),
                         retry_prob=0.3, flaky_frac=0.05, flaky_p=(0.005, 0.15),
                         env_flaky_frac=0.01, fixed_flaky_frac=0.01, n_regressions=20,
                         regression_len=(1, 6), still_broken=3, burst_tests=6,
                         burst_prob=0.03, flaky_regressions=3),
}


def rules_hash():
    return hashlib.sha256((ROOT / "flakeguard" / "analyze.py").read_bytes()).hexdigest()[:12]


def main(names=None):
    names = names or list(SETS)
    out = {"rules_sha256_12": rules_hash(), "sets": {}}
    for name in names:
        sim = simulate(SETS[name])
        res = evaluate(sim)
        res["config"] = {k: v for k, v in vars(SETS[name]).items()}
        res["runs"] = len(sim.history["runs"])
        out["sets"][name] = res
        d, g = res["detection"], res["gating"]
        print(f"{name:20s} runs={res['runs']:4d} flaky P={d['precision']:.2f} "
              f"R(observable)={d['recall_observable']:.2f} R(all)={d['recall_all']:.2f} | "
              f"flake-only red builds {g['flake_only_red_runs_baseline']}->{g['flake_only_red_runs_flakeguard']} "
              f"({g['flake_red_reduction']:.0%} fewer) | regressions blocked "
              f"{g['regressions_blocked_on_breaking_commit']}/{g['regressions']}")
    return out


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--holdout-first-run"]:
        target = ROOT / "eval" / "holdout_first_run.json"
        if target.exists():
            sys.exit("holdout_first_run.json already exists; the first run is kept as recorded.")
        res = main(["holdout"])
        target.write_text(json.dumps(res, indent=1))
    else:
        res = main()
        (ROOT / "eval" / "results.json").write_text(json.dumps(res, indent=1))
