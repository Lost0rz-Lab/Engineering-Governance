#!/usr/bin/env python3
"""Governance unittest adapter; write observed outcomes as flat JUnit."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET


class JUnitResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcomes = {}

    def record(self, test, outcome):
        key = test.id()
        # Multiple failure/error subtests belong to a single parent test.
        # Preserve the worst outcome; duplicate independent cases fail reconciliation.
        rank = {"pass": 0, "skipped": 1, "failure": 2, "error": 3}
        if key not in self.outcomes or rank[outcome] > rank[self.outcomes[key]]:
            self.outcomes[key] = outcome

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, "pass")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, "failure")

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, "error")

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(getattr(test, "test_case", test), "skipped")

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.record(test, "skipped")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.record(test, "failure")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self.record(test, "failure" if issubclass(err[0], test.failureException) else "error")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pattern", required=True, choices=(
        "test_workflow_contracts.py", "test_plugin_packaging.py", "test_ci_router_unit.py", "test_ci_router_integration.py", "test_*.py"))
    args = parser.parse_args()
    report = os.environ.get("EG_CI_JUNIT_PATH")
    if not report or not Path(report).is_absolute():
        parser.error("EG_CI_JUNIT_PATH must be an absolute fresh report path")
    suite = unittest.defaultTestLoader.discover("tests", pattern=args.pattern)
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2, resultclass=JUnitResult).run(suite)
    counts = {k: sum(v == k for v in result.outcomes.values())
              for k in ("pass", "failure", "error", "skipped")}
    xml = ET.Element("testsuite", {"name": args.pattern, "tests": str(len(result.outcomes)),
                    "failures": str(counts["failure"]), "errors": str(counts["error"]),
                    "skipped": str(counts["skipped"]), "passed": str(counts["pass"])})
    for identity, outcome in sorted(result.outcomes.items()):
        cls, _, name = identity.rpartition(".")
        case = ET.SubElement(xml, "testcase", {"classname": cls, "name": name or identity})
        if outcome != "pass":
            ET.SubElement(case, outcome)
    # Exclusive creation; do not overwrite a stale report.
    with Path(report).open("xb") as stream:
        stream.write(ET.tostring(xml, encoding="utf-8"))
    complete = (len(result.outcomes) == result.testsRun and result.testsRun > 0)
    return 0 if complete and result.wasSuccessful() and not counts["skipped"] else 1


if __name__ == "__main__":
    sys.exit(main())
