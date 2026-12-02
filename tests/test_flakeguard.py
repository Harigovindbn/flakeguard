import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flakeguard import history as H  # noqa: E402
from flakeguard.analyze import analyze, check  # noqa: E402
from flakeguard.junit import parse_junit, merge_attempts  # noqa: E402
from flakeguard.simulate import simulate, SimConfig  # noqa: E402
from flakeguard.evaluate import evaluate  # noqa: E402

PYTEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="4">
 <testcase classname="tests.test_cart" name="test_total" time="0.01"/>
 <testcase classname="tests.test_cart" name="test_discount" time="0.01"><failure message="assert 9 == 10">tb</failure></testcase>
 <testcase classname="tests.test_cart" name="test_skip" time="0"><skipped message="later"/></testcase>
 <testcase classname="tests.test_cart" name="test_error" time="0"><error message="boom"/></testcase>
</testsuite></testsuites>"""

SUREFIRE_XML = """<testsuite name="com.shop.CartTest">
 <testcase classname="com.shop.CartTest" name="flakyPasses"><flakyFailure message="timeout"/></testcase>
 <testcase classname="com.shop.CartTest" name="alwaysFails"><failure message="x"/><rerunFailure message="x"/></testcase>
</testsuite>"""


def run(commit, results, rid=None):
    return {"run_id": rid or commit + str(len(results)), "commit": commit, "time": "", "results": results}


def hist(*runs):
    return {"version": 1, "runs": [dict(r, run_id=str(i)) for i, r in enumerate(runs)]}


# ---------- JUnit parsing ----------

def test_parse_pytest_report():
    r = parse_junit(PYTEST_XML)
    assert r["tests.test_cart::test_total"] == ["pass"]
    assert r["tests.test_cart::test_discount"] == ["fail"]
    assert r["tests.test_cart::test_skip"] == ["skip"]
    assert r["tests.test_cart::test_error"] == ["fail"]


def test_parse_surefire_retries():
    r = parse_junit(SUREFIRE_XML)
    assert r["com.shop.CartTest::flakyPasses"] == ["fail", "pass"]
    assert r["com.shop.CartTest::alwaysFails"] == ["fail", "fail"]


def test_merge_retry_file_appends_attempts():
    first = {"a": ["fail"], "b": ["pass"]}
    retry = {"a": ["pass"]}
    assert merge_attempts([first, retry]) == {"a": ["fail", "pass"], "b": ["pass"]}


# ---------- classification ----------

def test_retry_pass_marks_flaky():
    h = hist(run("c1", {"t": ["pass"]}), run("c2", {"t": ["fail", "pass"]}), run("c3", {"t": ["pass"]}))
    s = analyze(h)["t"]
    assert s.status == "flaky" and s.retry_passes == 1 and s.mixed_commits == 1


def test_two_runs_same_commit_disagree_marks_flaky():
    h = hist(run("c1", {"t": ["pass"]}), run("c1", {"t": ["fail"]}), run("c2", {"t": ["pass"]}))
    assert analyze(h)["t"].status == "flaky"


def test_intermittent_failures_across_commits_mark_flaky():
    seq = ["pass", "fail", "pass", "pass", "fail", "pass"]
    h = hist(*[run(f"c{i}", {"t": [s]}) for i, s in enumerate(seq)])
    assert analyze(h)["t"].status == "flaky"


def test_single_isolated_failure_is_only_watch():
    seq = ["pass", "pass", "fail", "pass", "pass"]
    h = hist(*[run(f"c{i}", {"t": [s]}) for i, s in enumerate(seq)])
    assert analyze(h)["t"].status == "watch"


def test_real_regression_is_broken_not_flaky():
    seq = ["pass"] * 5 + ["fail"] * 4
    h = hist(*[run(f"c{i}", {"t": [s, s] if s == "fail" else [s]}) for i, s in enumerate(seq)])
    s = analyze(h)["t"]
    assert s.status == "broken" and s.broken_since == "c5" and s.flaky_failures == 0


def test_fixed_regression_is_healthy():
    seq = ["pass"] * 3 + ["fail"] * 5 + ["pass"] * 3
    h = hist(*[run(f"c{i}", {"t": [s]}) for i, s in enumerate(seq)])
    assert analyze(h)["t"].status == "healthy"


# ---------- gate ----------

def flaky_history():
    runs = []
    for i in range(10):
        runs.append(run(f"c{i}", {"flaky": ["fail", "pass"] if i % 3 == 0 else ["pass"], "stable": ["pass"]}))
    return hist(*runs)


def test_new_failure_blocks():
    v, blocked = check(flaky_history(), {"stable": ["fail"], "flaky": ["pass"]})
    assert blocked and v[0].verdict == "new-failure"


def test_passed_on_retry_does_not_block():
    v, blocked = check(flaky_history(), {"stable": ["fail", "pass"]})
    assert not blocked and v[0].verdict == "passed-on-retry"


def test_known_flaky_does_not_block_unless_strict():
    v, blocked = check(flaky_history(), {"flaky": ["fail"]})
    assert not blocked and v[0].verdict == "known-flaky"
    _, strict = check(flaky_history(), {"flaky": ["fail"]}, block_known_flaky=True)
    assert strict


def test_known_flaky_failing_every_retry_blocks_when_it_usually_recovers():
    # 4 earlier retries, all passed: failing again twice in a row is unlikely to be chance
    v, blocked = check(flaky_history(), {"flaky": ["fail", "fail", "fail"]})
    assert blocked and v[0].verdict == "new-failure"


def test_already_broken_on_main_does_not_block():
    seq = ["pass"] * 3 + ["fail"] * 3
    h = hist(*[run(f"c{i}", {"t": [s]}) for i, s in enumerate(seq)])
    v, blocked = check(h, {"t": ["fail"]})
    assert not blocked and v[0].verdict == "already-broken"


# ---------- history ----------

def test_history_add_replace_and_trim(tmp_path):
    h = H.empty()
    for i in range(5):
        H.add_run(h, {"t": ["pass"]}, run_id=str(i), commit=f"c{i}", keep=3)
    H.add_run(h, {"t": ["fail"]}, run_id="4", commit="c4", keep=3)
    assert [r["run_id"] for r in h["runs"]] == ["2", "3", "4"]
    assert h["runs"][-1]["results"]["t"] == ["fail"]
    p = tmp_path / "h.json"
    H.save(h, p)
    assert H.load(p)["runs"][-1]["commit"] == "c4"
    assert H.load(tmp_path / "missing.json") == H.empty()


# ---------- CLI end to end ----------

def cli(*args, cwd):
    return subprocess.run([sys.executable, "-m", "flakeguard", *args], cwd=cwd, capture_output=True,
                          text=True, env={"PYTHONPATH": str(ROOT), "PATH": ""})


def test_cli_check_record_report(tmp_path):
    (tmp_path / "ok.xml").write_text(PYTEST_XML.replace('<failure message="assert 9 == 10">tb</failure>', "")
                                     .replace('<error message="boom"/>', ""))
    for i in range(3):
        r = cli("check", "--history", "h.json", "ok.xml", "--record", "--run-id", str(i), "--commit", f"c{i}",
                "--no-step-summary", cwd=tmp_path)
        assert r.returncode == 0, r.stderr
    (tmp_path / "bad.xml").write_text(PYTEST_XML)
    r = cli("check", "--history", "h.json", "bad.xml", "--json", "v.json", "--no-step-summary", cwd=tmp_path)
    assert r.returncode == 1 and "new failure" in r.stdout
    assert json.loads((tmp_path / "v.json").read_text())["blocked"] is True
    r = cli("report", "--history", "h.json", "--html", "out/index.html", "--markdown", "out/r.md", cwd=tmp_path)
    assert r.returncode == 0 and (tmp_path / "out/index.html").read_text().startswith("<!DOCTYPE html>")


# ---------- accuracy ----------

def test_dev_simulation_accuracy():
    res = evaluate(simulate(SimConfig(seed=5, n_tests=120, n_commits=120)))
    d, g = res["detection"], res["gating"]
    assert d["precision"] >= 0.9 and d["recall_observable"] >= 0.9
    assert g["regression_catch_rate"] >= 0.9
    assert g["flake_red_reduction"] >= 0.5


def test_holdout_first_run_is_recorded_and_honest():
    rec = json.loads((ROOT / "eval" / "holdout_first_run.json").read_text())["sets"]["holdout"]
    assert rec["detection"]["precision"] >= 0.95
    assert rec["gating"]["regressions"] == 23 and rec["gating"]["regressions_blocked_on_breaking_commit"] == 20
