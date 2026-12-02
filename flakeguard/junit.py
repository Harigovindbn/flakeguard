"""Read JUnit XML test reports.

Almost every test runner can write JUnit XML (pytest --junitxml, Maven Surefire,
Gradle, Jest with jest-junit, Go with go-junit-report, .NET with JunitXml.TestLogger).
We only need, for each test, whether each attempt passed, failed or was skipped.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

PASS, FAIL, SKIP = "pass", "fail", "skip"

# Surefire / Gradle retry elements: a <testcase> that passed after retrying
# carries <flakyFailure>/<flakyError>; one that failed every retry carries
# <rerunFailure>/<rerunError> in addition to <failure>.
_FLAKY_TAGS = {"flakyFailure", "flakyError"}
_RERUN_TAGS = {"rerunFailure", "rerunError"}


def test_id(case: ET.Element) -> str:
    cls = (case.get("classname") or case.get("class") or "").strip()
    name = (case.get("name") or "").strip()
    if not cls:
        cls = (case.get("file") or "").strip()
    return f"{cls}::{name}" if cls else name


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_junit(source) -> dict[str, list[str]]:
    """Return {test_id: [status of attempt 1, attempt 2, ...]} for one report.

    `source` is a path or an XML string. A test listed more than once in the same
    report (some runners list each retry) gets one status per listing, in order.
    """
    if isinstance(source, (str, Path)) and Path(str(source)).exists():
        root = ET.parse(str(source)).getroot()
    else:
        root = ET.fromstring(source)
    out: dict[str, list[str]] = {}
    for case in root.iter():
        if _local(case.tag) != "testcase":
            continue
        tid = test_id(case)
        if not tid:
            continue
        children = [_local(c.tag) for c in case]
        statuses: list[str] = []
        flaky = [c for c in children if c in _FLAKY_TAGS]
        reruns = [c for c in children if c in _RERUN_TAGS]
        if "failure" in children or "error" in children:
            statuses = [FAIL] * (1 + len(reruns))
        elif "skipped" in children:
            statuses = [SKIP]
        elif flaky:
            statuses = [FAIL] * len(flaky) + [PASS]
        else:
            statuses = [PASS]
        out.setdefault(tid, []).extend(statuses)
    return out


def merge_attempts(reports: list[dict[str, list[str]]]) -> dict[str, list[str]]:
    """Combine several reports from one CI run (retries or shards) in order."""
    merged: dict[str, list[str]] = {}
    for rep in reports:
        for tid, sts in rep.items():
            merged.setdefault(tid, []).extend(sts)
    return merged
