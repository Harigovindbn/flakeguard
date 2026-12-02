# FlakeGuard

**Tells real test failures from flaky ones, so a red build means something again. Free, no sign-up, no dependencies: a GitHub Action and a command-line tool that read the JUnit XML reports your tests already produce.**

[![CI](https://github.com/Harigovindbn/flakeguard/actions/workflows/ci.yml/badge.svg)](https://github.com/Harigovindbn/flakeguard/actions/workflows/ci.yml)
[![Demo](https://github.com/Harigovindbn/flakeguard/actions/workflows/demo.yml/badge.svg)](https://github.com/Harigovindbn/flakeguard/actions/workflows/demo.yml)

**Live dashboard (sample data):** https://harigovindbn.github.io/flakeguard/

![FlakeGuard dashboard on a simulated repository](docs/dashboard.png)

## The problem

A flaky test passes and fails on the same code. Every team has them, and they are expensive in a quiet way:

- In a 2022 developer survey, 56% of respondents met flaky tests monthly, weekly or daily (Parry et al., ICSE-SEIP 2022).
- A 2024 industrial case study measured at least 2.5% of productive developer time going to flaky-test overhead. Investigating one failed build by hand cost about $5.67 of developer time, against $0.02 for an automatic rerun (Leinen et al., 2024).
- Developers rate *loss of trust in the test suite* and *wasted time* as the worst effects. They asked for dashboards showing test outcomes over time (Gruber & Fraser, 2022).

So teams press "re-run" until it goes green, and stop believing red builds. The tools that solve this properly (Trunk Flaky Tests, BuildPulse, Datadog CI Visibility) are paid services. Small teams usually have nothing.

## What FlakeGuard does

1. **Reads the reports you already have.** JUnit XML from pytest, Maven Surefire, Gradle, Jest (jest-junit), Go (go-junit-report), .NET and others. Several files from one run are treated as shards or retries, and Surefire's `flakyFailure`/`rerunFailure` retry elements are understood.
2. **Keeps a small history** of recent CI runs in a JSON file. The Action stores it in the free GitHub Actions cache.
3. **Classifies every test:**
   - **Flaky:** it passed and failed on the same commit (a retry that passed, or two runs that disagreed), or it failed at least twice in short bursts that went away without a fix.
   - **Currently failing:** it fails on every recent run, on every retry, since a specific commit. That is a real breakage, with the commit that started it.
   - **Watch:** failed once, not enough evidence yet.
4. **Gates the build on real failures only.** For each failure in the current run, it says:
   - 🔴 **new failure**: blocks the merge.
   - 🟡 **passed on retry** or **known flaky**: reported, not blocking.
   - ⚪ **already failing**: it was broken on the main branch before this change, so this PR is not blamed.

   A known flaky test still blocks if it fails every retry and its history says it normally recovers on retry. That pattern looks like a real break hiding inside a flaky test.
5. **Writes a job summary** (Markdown table with the reason for each verdict) and an optional **HTML dashboard**: flaky tests ranked by impact, the commit each broken test started failing at, and a strip of the last 60 runs for every test.

## Use it in GitHub Actions

```yaml
- name: Run tests (don't fail the job here; FlakeGuard decides)
  run: pytest --junitxml=reports/run-1.xml || pytest --lf --junitxml=reports/run-2.xml || true

- name: FlakeGuard
  uses: Harigovindbn/flakeguard@main
  with:
    reports: reports/*.xml
    dashboard: flakeguard.html        # optional

- uses: actions/upload-artifact@v4   # optional: keep the dashboard
  if: always()
  with: { name: flakeguard, path: flakeguard.html }
```

| Input | Default | Meaning |
| --- | --- | --- |
| `reports` | required | JUnit XML files or globs (space separated) |
| `history-path` | `.flakeguard/history.json` | where the history lives during the job |
| `use-cache` | `true` | restore and save the history with the Actions cache |
| `record` | `auto` | add this run to the history: `auto` only on the default branch |
| `block-known-flaky` | `false` | also block on known flaky tests |
| `fail-on-new-failures` | `true` | fail the step on real new failures |
| `dashboard` | | write an HTML dashboard to this path |

Outputs: `blocked`, `new_failures`, `flaky_failures`.

Retrying failed tests once (`pytest --lf`, Surefire `rerunFailingTestsCount`, Gradle test-retry, `jest --onlyFailures`) gives FlakeGuard its strongest evidence. It works without retries too, just more slowly.

The [Demo workflow](.github/workflows/demo.yml) runs FlakeGuard on a small suite with two deliberately flaky tests (unseeded randomness and a tight timing budget). Run it from the Actions tab with **break the build** ticked: the flaky failures are explained and only the real failure blocks.

## Use it from the command line

```bash
pip install git+https://github.com/Harigovindbn/flakeguard
flakeguard ingest --history h.json --run-id 1042 --commit 3f2a9c1 reports/*.xml   # add a run
flakeguard check  --history h.json reports/*.xml                                 # exit 1 only on real failures
flakeguard report --history h.json --html report.html --markdown report.md --json report.json
flakeguard simulate --out sample-history.json                                    # labelled demo data
```

## How accurate is it?

Measured on simulated CI histories where every flaky test and every real regression is labelled (`flakeguard/simulate.py`, `flakeguard/evaluate.py`). The gate is replayed run by run, seeing only the runs before each one. It is compared with the usual rule: block on any failure that is still failing after retries.

| Set | Runs | Flaky tests found (precision / recall) | Red builds caused only by flaky tests | Real regressions blocked on the breaking commit |
| --- | ---: | --- | --- | --- |
| Dev: 300 tests, 60% of runs retry | 299 | 25 / 25 (100% / 100%) | 98 → **8** (92% fewer) | 14 / 14 |
| Dev: short history, no retries | 80 | 25 / 25 (100% / 100%) | 16 → 9 (44% fewer) | 14 / 14 |
| Dev: short history, 50% retry | 122 | 25 / 25 (100% / 100%) | 29 → 8 (72% fewer) | 14 / 14 |
| **Held-out, first run** | 311 | **44 / 44 (100% / 100%)** | **167 → 16 (90% fewer)** | **20 / 23 (87%)** |

The held-out set was defined and run **once, after the rules were frozen** (rules file hash `049b5f201f4f`, recorded in `eval/holdout_first_run.json`). It uses a different seed, 500 tests, lower flake rates, fewer retries and short regressions. It also adds two behaviours that did not exist in the development sets: a group of tests that fail together while a shared service is down, and real regressions inside tests that were already flaky.

What the numbers mean, honestly:

- **Simulated data is easier than real life.** Detection is perfect here because the simulated flaky tests are consistent. Expect lower precision and recall on a real repository, especially at the start.
- **The 3 missed regressions** were all real breakages in tests that were *already flaky*, on runs with no retry. With one failure and no retry, that looks exactly like the test's usual flakiness. Retries, or `block-known-flaky: true`, close this gap at the cost of more red builds.
- **The remaining flaky red builds** are mostly first-time failures: a flaky test that has never failed before has no history to recognise it by. That is why the no-retry short history only removes 44%.
- **Assumption:** the history comes from one branch (the Action records only the default branch by default). Mixing feature branches into one history would make a broken branch look flaky.

Reproduce with `python eval/run_eval.py` (development sets and the held-out set; the recorded first run is never overwritten). The 18 unit tests, including accuracy thresholds and the recorded held-out result, run with `pytest`.

## Project layout

```
flakeguard/junit.py      JUnit XML parsing (pytest, Surefire retries, Gradle, Jest, ...)
flakeguard/history.py    JSON run history
flakeguard/analyze.py    flaky / broken / watch classification and the CI gate
flakeguard/report.py     Markdown summary, JSON, self-contained HTML dashboard
flakeguard/cli.py        command line
flakeguard/simulate.py   labelled CI-history simulator
flakeguard/evaluate.py   detection and gating metrics
action.yml               GitHub Action (composite, Python standard library only)
demo/                    a tiny suite with two deliberately flaky tests
eval/                    evaluation script and recorded results
```

## Sources

- Parry, Kapfhammer, Hilton, McMinn. *Surveying the developer experience of flaky tests.* ICSE-SEIP 2022.
- Leinen et al. *Cost of flaky tests in continuous integration: an industrial case study.* ICST 2024.
- Gruber, Fraser. *A survey on how test flakiness affects developers and what support they need to address it.* ICST 2022.

## How this was built

I designed and directed this project and built it with Claude (Anthropic's AI assistant) as a coding partner. The simulator, the held-out evaluation and every number above come from the code and data in this repository and can be reproduced with `python eval/run_eval.py` and `pytest`.

Harigovind B Nair · [LinkedIn](https://www.linkedin.com/in/harigovind-balan-nair-7b99b0373)

MIT licence.
