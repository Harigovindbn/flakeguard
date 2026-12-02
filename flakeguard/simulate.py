"""Generate a labelled CI history to measure FlakeGuard.

A simulated repository has healthy tests, flaky tests (each attempt fails with a
small probability), environment-flaky tests (fail mostly on one runner), tests
that were flaky and then got fixed, and real regressions: a commit breaks a test
and it fails on every run until a later commit fixes it (or it is still broken).

Labels record which tests are flaky and when each regression was introduced, so
detection and gating can be scored exactly.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field


@dataclass
class SimConfig:
    seed: int = 1
    n_tests: int = 300
    n_commits: int = 150
    runs_per_commit: tuple = (1, 3)       # inclusive range of CI runs per commit
    retry_prob: float = 0.6               # share of runs that retry failed tests once
    flaky_frac: float = 0.06
    flaky_p: tuple = (0.02, 0.30)         # per-attempt failure probability range
    env_flaky_frac: float = 0.015         # fail with env_p, but only on runner "B"
    env_p: float = 0.5
    runner_b_share: float = 0.3
    fixed_flaky_frac: float = 0.01        # flaky for the first part of history only
    n_regressions: int = 14
    regression_len: tuple = (1, 20)       # commits until the fix
    still_broken: int = 2                 # regressions never fixed by the end
    name_prefix: str = "shop"
    # Harder behaviours (off by default; the held-out set turns them on)
    burst_tests: int = 0                  # tests sharing a fragile service; fail together
    burst_prob: float = 0.0               # chance per run that the shared service is down
    burst_len: tuple = (1, 3)             # consecutive runs an outage lasts
    flaky_regressions: int = 0            # flaky tests that ALSO get really broken


@dataclass
class Simulation:
    history: dict
    flaky: set
    regressions: list = field(default_factory=list)   # (test, start_commit_idx, end_commit_idx or None)
    commits: list = field(default_factory=list)
    kinds: dict = field(default_factory=dict)


_MODULES = ["cart", "checkout", "payments", "search", "auth", "orders", "inventory",
            "shipping", "profile", "reviews", "pricing", "notifications"]
_VERBS = ["adds", "removes", "applies", "rejects", "updates", "lists", "returns",
          "validates", "calculates", "retries", "caches", "sorts", "filters", "renders"]
_OBJECTS = ["item", "discount", "coupon", "address", "token", "refund", "tax", "page",
            "total", "session", "email", "stock", "order", "rating", "currency", "invoice"]


def _names(rng, n, prefix):
    seen, out = set(), []
    while len(out) < n:
        m = rng.choice(_MODULES)
        name = f"tests/test_{m}.py::test_{rng.choice(_VERBS)}_{rng.choice(_OBJECTS)}"
        if name in seen:
            name += f"_{len(out)}"
        seen.add(name)
        out.append(name)
    return out


def simulate(cfg: SimConfig) -> Simulation:
    rng = random.Random(cfg.seed)
    tests = _names(rng, cfg.n_tests, cfg.name_prefix)
    pool = tests[:]
    rng.shuffle(pool)

    def take(k):
        nonlocal pool
        got, pool = pool[:k], pool[k:]
        return got

    kinds: dict[str, tuple] = {t: ("healthy",) for t in tests}
    for t in take(round(cfg.flaky_frac * cfg.n_tests)):
        kinds[t] = ("flaky", rng.uniform(*cfg.flaky_p))
    for t in take(round(cfg.env_flaky_frac * cfg.n_tests)):
        kinds[t] = ("env", cfg.env_p)
    for t in take(round(cfg.fixed_flaky_frac * cfg.n_tests)):
        kinds[t] = ("fixed_flaky", rng.uniform(*cfg.flaky_p), rng.randint(cfg.n_commits // 4, cfg.n_commits // 2))

    for t in take(cfg.burst_tests):
        kinds[t] = ("burst",)

    regressions = []
    for t in take(cfg.flaky_regressions):
        start = rng.randint(cfg.n_commits // 3, cfg.n_commits - 10)
        end = start + rng.randint(*cfg.regression_len)
        end = end if end < cfg.n_commits else None
        kinds[t] = ("flaky_reg", rng.uniform(*cfg.flaky_p), start, end)
        regressions.append((t, start, end))
    reg_tests = take(cfg.n_regressions)
    for k, t in enumerate(reg_tests):
        start = rng.randint(5, cfg.n_commits - 2)
        if k < cfg.still_broken:
            start = rng.randint(cfg.n_commits - 15, cfg.n_commits - 2)
            end = None
        else:
            end = start + rng.randint(*cfg.regression_len)
            if end >= cfg.n_commits:
                end = None
        regressions.append((t, start, end))
        kinds[t] = ("regression", start, end)

    commits = [f"{rng.getrandbits(40):010x}" for _ in range(cfg.n_commits)]
    runs, run_no = [], 1000
    outage_left = 0
    for ci, commit in enumerate(commits):
        for _ in range(rng.randint(*cfg.runs_per_commit)):
            run_no += 1
            if outage_left > 0:
                outage_left -= 1
            elif cfg.burst_prob and rng.random() < cfg.burst_prob:
                outage_left = rng.randint(*cfg.burst_len)
            outage = outage_left > 0
            runner = "B" if rng.random() < cfg.runner_b_share else "A"
            retry = rng.random() < cfg.retry_prob
            results = {}
            for t in tests:
                kind = kinds[t]

                def attempt():
                    k = kind[0]
                    if k == "flaky":
                        return rng.random() < kind[1]
                    if k == "env":
                        return runner == "B" and rng.random() < kind[1]
                    if k == "fixed_flaky":
                        return ci < kind[2] and rng.random() < kind[1]
                    if k == "burst":
                        return outage and rng.random() < 0.9
                    if k == "flaky_reg":
                        s, e = kind[2], kind[3]
                        return (ci >= s and (e is None or ci < e)) or rng.random() < kind[1]
                    if k == "regression":
                        s, e = kind[1], kind[2]
                        return ci >= s and (e is None or ci < e)
                    return False

                sts = ["fail" if attempt() else "pass"]
                if retry and sts[0] == "fail":
                    sts.append("fail" if attempt() else "pass")
                results[t] = sts
            runs.append({"run_id": str(run_no), "commit": commit, "branch": "main",
                         "time": f"2026-11-{1 + ci * 29 // cfg.n_commits:02d}T{(run_no % 24):02d}:00:00Z",
                         "runner": runner, "results": results})

    flaky = {t for t, k in kinds.items() if k[0] in ("flaky", "env", "fixed_flaky", "burst", "flaky_reg")}
    return Simulation(history={"version": 1, "runs": runs}, flaky=flaky,
                      regressions=regressions, commits=commits, kinds=kinds)
