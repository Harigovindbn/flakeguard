"""Decide which tests are flaky, which are really broken, and gate a CI run.

Signals, strongest first:
  1. Same-commit disagreement: the test both passed and failed on the same commit
     (a retry that passed, or two runs of the same commit). Code did not change,
     so the failure cannot be caused by the code under test.
  2. Intermittent failures: short failure streaks (<= SHORT_BLOCK runs) that are
     followed by a pass, seen at least MIN_INTERMITTENT times. A real regression
     fails on every run until someone fixes it; a flaky test fails, then passes on
     the next run with no fix.
  3. Currently broken: the most recent runs fail on every attempt and the test has
     not passed on those commits.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict

from .junit import PASS, FAIL, SKIP

SHORT_BLOCK = 2        # a failure streak this long or shorter counts as intermittent
MIN_INTERMITTENT = 2   # intermittent streaks needed without same-commit evidence
STRIP = 60             # recent runs kept for the dashboard strip


@dataclass
class TestStats:
    test: str
    status: str = "healthy"          # flaky | broken | watch | healthy
    runs: int = 0
    first_attempt_fails: int = 0      # runs where attempt 1 failed
    red_runs: int = 0                 # runs where the final attempt failed
    retry_passes: int = 0             # runs that failed then passed on retry
    retried: int = 0                  # runs where attempt 1 failed and a retry ran
    retry_failed_again: int = 0       # ... and the retry failed too
    mixed_commits: int = 0            # commits with both a pass and a fail
    intermittent: int = 0             # short failure streaks followed by a pass
    flaky_failures: int = 0           # failures attributed to flakiness
    flake_rate: float = 0.0           # flaky_failures / runs
    broken_since: str = ""            # commit where the current failure streak began
    broken_runs: int = 0
    last_failure: str = ""            # time of the last failing run
    strip: list = field(default_factory=list)   # recent outcomes: P F R S or "" (not run)

    def to_dict(self):
        return asdict(self)


def _outcome(statuses):
    sts = [s for s in statuses if s != SKIP]
    if not sts:
        return None
    first, final = sts[0], sts[-1]
    any_fail = FAIL in sts
    retry_pass = any_fail and final == PASS
    return first, final, any_fail, retry_pass, sts


def analyze(history: dict) -> dict[str, TestStats]:
    runs = history.get("runs", [])
    per_test: dict[str, list] = {}
    for idx, run in enumerate(runs):
        for tid, sts in run.get("results", {}).items():
            o = _outcome(sts)
            if o is None:
                continue
            per_test.setdefault(tid, []).append((idx, run.get("commit", ""), run.get("time", ""), o))

    n_runs = len(runs)
    strip_start = max(0, n_runs - STRIP)
    out: dict[str, TestStats] = {}
    for tid, obs in per_test.items():
        st = TestStats(test=tid, runs=len(obs))
        commit_seen: dict[str, set] = {}
        for _, commit, _, (_, _, _, _, sts) in obs:
            commit_seen.setdefault(commit, set()).update(sts)
        mixed = {c for c, s in commit_seen.items() if PASS in s and FAIL in s}
        st.mixed_commits = len(mixed)

        # failure streaks over runs where the test ran (any attempt failed)
        blocks, cur = [], []
        for i, (idx, commit, time, (first, final, any_fail, retry_pass, _)) in enumerate(obs):
            if first == FAIL:
                st.first_attempt_fails += 1
            if final == FAIL:
                st.red_runs += 1
            if retry_pass:
                st.retry_passes += 1
            sts_ = obs[i][3][4]
            if first == FAIL and len(sts_) >= 2:
                st.retried += 1
                if sts_[1] == FAIL:
                    st.retry_failed_again += 1
            if any_fail:
                st.last_failure = time
                cur.append(i)
            elif cur:
                blocks.append((cur, False)); cur = []
        if cur:
            blocks.append((cur, True))   # trailing streak: still failing at the latest run

        flaky_fail_idx = set()
        for members, trailing in blocks:
            commits = {obs[i][1] for i in members}
            if not trailing and len(members) <= SHORT_BLOCK:
                st.intermittent += 1
                flaky_fail_idx.update(members)
            if commits & mixed:
                flaky_fail_idx.update(i for i in members if obs[i][1] in mixed)
        for i, (_, _, _, (_, _, _, retry_pass, _)) in enumerate(obs):
            if retry_pass:
                flaky_fail_idx.add(i)

        flaky = st.mixed_commits >= 1 or st.intermittent >= MIN_INTERMITTENT

        # currently broken: trailing streak where the final attempt keeps failing
        if blocks and blocks[-1][1]:
            members = blocks[-1][0]
            tail = []
            for i in reversed(members):
                if obs[i][3][1] == FAIL:
                    tail.append(i)
                else:
                    break
            tail.reverse()
            tail_commits = {obs[i][1] for i in tail}
            consistent = not (tail_commits & mixed)
            if tail and consistent and (not flaky or (len(tail) >= 3 and len(tail_commits) >= 2)):
                st.status = "broken"
                st.broken_since = obs[tail[0]][1]
                st.broken_runs = len(tail)
                flaky_fail_idx -= set(tail)
        if st.status != "broken":
            if flaky:
                st.status = "flaky"
            elif st.intermittent == 1:
                st.status = "watch"

        st.flaky_failures = len(flaky_fail_idx)
        st.flake_rate = round(st.flaky_failures / st.runs, 4) if st.runs else 0.0

        strip = [""] * (n_runs - strip_start)
        for idx, _, _, (first, final, any_fail, retry_pass, _) in obs:
            if idx >= strip_start:
                strip[idx - strip_start] = "R" if retry_pass else ("F" if final == FAIL else "P")
        st.strip = strip
        out[tid] = st
    return out


@dataclass
class Verdict:
    test: str
    verdict: str       # new-failure | known-flaky | passed-on-retry | already-broken
    blocking: bool
    reason: str


def check(history: dict, current: dict[str, list[str]], *, block_known_flaky: bool = False,
          alpha: float = 0.05, stats: dict | None = None) -> tuple[list[Verdict], bool]:
    """Classify the failures of the current run using the history before it.

    Returns (verdicts, blocked). Only real new failures block by default.
    """
    stats = stats if stats is not None else analyze(history)
    verdicts: list[Verdict] = []
    for tid, sts in sorted(current.items()):
        o = _outcome(sts)
        if o is None or not o[2]:
            continue
        first, final, any_fail, retry_pass, attempts = o
        s = stats.get(tid)
        if retry_pass:
            verdicts.append(Verdict(tid, "passed-on-retry", False,
                                    f"failed {attempts.count(FAIL)} time(s), then passed on the same commit"))
            continue
        n = len(attempts)
        if s and s.status == "broken":
            verdicts.append(Verdict(tid, "already-broken", False,
                                    f"already failing on every run since commit {s.broken_since[:7]}"))
        elif s and s.status == "flaky" and not block_known_flaky:
            # How often does this test fail again when retried? Laplace-smoothed,
            # so a test with little retry history is given the benefit of the doubt.
            p_again = (s.retry_failed_again + 1) / (s.retried + 2)
            chance = p_again ** (n - 1)
            if n >= 2 and chance < alpha:
                verdicts.append(Verdict(tid, "new-failure", True,
                                        f"known flaky, but failed all {n} attempts; it usually passes on retry "
                                        f"(fails again {p_again:.0%} of the time), so this looks real"))
            else:
                verdicts.append(Verdict(tid, "known-flaky", False,
                                        f"known flaky: {s.flaky_failures} flaky failure(s) in {s.runs} runs "
                                        f"({s.flake_rate:.0%})"))
        else:
            why = "no failure history" if not s or s.flaky_failures == 0 else \
                  f"failed {s.flaky_failures} time(s) before, not enough to call it flaky"
            if s and s.status == "flaky":
                why = "known flaky, but known-flaky tests are set to block"
            verdicts.append(Verdict(tid, "new-failure", True, why))
    return verdicts, any(v.blocking for v in verdicts)
