#!/usr/bin/env python3
"""Opt-in pytest process: reject XPASS even for explicit strict=False markers."""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path
import xml.etree.ElementTree as ET

# Non-strict callers formerly used python -m pytest: preserve the project
# import context, rather than putting the Governance script directory first.
# Strict callers retain isolated import of the installed pytest package.
_COMPAT_ONLY = __name__ == "__main__" and sys.argv[1:2] == ["--eg-junit-compat-only"]
if _COMPAT_ONLY:
    sys.path[0] = str(Path.cwd())

import pytest

try:
    from _pytest.subtests import SubtestReport
except ImportError:  # pytest < 9 has no native subtest report type.
    SubtestReport = None


class NativeSubtestEvidence:
    """Observe real native subtest reports, not terminal summary text."""

    def __init__(self):
        self.passed = Counter()
        self.nonpass = False
        self.parent_passed = set()
        self.xmlpath = None

    def pytest_configure(self, config):
        self.xmlpath = config.getoption("xmlpath", default=None)

    @pytest.hookimpl(trylast=True)
    def pytest_runtest_logreport(self, report):
        if SubtestReport is not None and isinstance(report, SubtestReport):
            if report.when == "call" and report.passed and not hasattr(report, "wasxfail"):
                self.passed[report.nodeid] += 1
            else:
                self.nonpass = True
        elif report.when == "call" and report.passed and not hasattr(report, "wasxfail"):
            self.parent_passed.add(report.nodeid)

    def reconcile(self):
        """Correct only pytest's redundant native-passed-subtest total.

        Preserve the actual testcase nodes, skip/fail/error counts, and all
        other bytes; the accepted router still independently validates them.
        Never repair unknown discrepancies or nonpassing subtests.
        """
        if self.nonpass:
            raise ValueError("nonpassing native subtest requires review")
        if not self.passed:
            return
        if not self.xmlpath or not self.passed.keys() <= self.parent_passed:
            raise ValueError("native subtest parent evidence missing")
        path = Path(self.xmlpath)
        if path.is_symlink() or not path.is_file():
            raise ValueError("native subtest JUnit report missing")
        raw = path.read_bytes()
        if len(raw) > 512000:
            raise ValueError("native subtest JUnit report exceeds supported bound")
        # Do not reserialize XML or repair unsafe/unsupported structures.
        body = raw
        if body.startswith(b"<?xml "):
            end = body.find(b"?>")
            if end < 0:
                raise ValueError("invalid JUnit declaration")
            body = body[end + 2:]
        if b"<!" in body or b"<?" in body or b"\x00" in raw:
            raise ValueError("unsupported JUnit markup")
        root = ET.fromstring(body)
        if root.tag != "testsuites" or len(root) != 1 or root[0].tag != "testsuite":
            raise ValueError("unsupported native pytest JUnit shape")
        suite = root[0]
        cases = suite.findall("testcase")
        if not cases or len({(c.get("classname"), c.get("name")) for c in cases}) != len(cases):
            raise ValueError("invalid native pytest case inventory")
        if any(c.find("failure") is not None or c.find("error") is not None for c in cases):
            raise ValueError("native pytest report contains failure or error")
        skipped = sum(c.find("skipped") is not None for c in cases)
        if any(suite.get(k) != str(v) for k, v in
               (("failures", 0), ("errors", 0), ("skipped", skipped))):
            raise ValueError("native pytest outcome summary mismatch")
        count = suite.get("tests")
        if count == str(len(cases)):
            return  # Upstream already reports parent testcase counts.
        subtests = sum(self.passed.values())
        if count != str(len(cases) + subtests):
            raise ValueError("native pytest discrepancy is not explained by observed passing subtests")
        if len(self.parent_passed) != len(cases) - skipped:
            raise ValueError("native pytest parent testcase inventory mismatch")
        # Only rewrite the single direct suite's tests attribute. No testcase
        # outcome or identity is synthesized, removed, or changed.
        pattern = rb'(<testsuite\s[^>]*?\btests=")' + count.encode("ascii") + rb'(")'
        matches = list(re.finditer(pattern, raw))
        if len(matches) != 1:
            raise ValueError("ambiguous native pytest JUnit summary")
        match = matches[0]
        updated = raw[:match.start()] + match.group(1) + str(len(cases)).encode("ascii") + match.group(2) + raw[match.end():]
        path.write_bytes(updated)
        print(f"EG_NATIVE_PYTEST_SUBTESTS_RECONCILED parent_cases={len(cases)} "
              f"observed_passed_subtests={subtests} original_tests={count}", file=sys.stderr)


class StrictOutcomeGuard:
    def __init__(self):
        self.xpass = False
        self.deselected = False

    @pytest.hookimpl(tryfirst=True)
    def pytest_configure(self, config):
        # --runxfail removes the outcome distinction this recipe requires.
        if config.getoption("runxfail", default=False):
            raise pytest.UsageError("EG_STRICT_PYTEST_RUNXFAIL_REFUSED")
        if not config.pluginmanager.hasplugin("skipping"):
            raise pytest.UsageError("EG_STRICT_PYTEST_SKIPPING_PLUGIN_REQUIRED")

    @pytest.hookimpl(tryfirst=True)
    def pytest_deselected(self, items):
        if items:
            self.deselected = True

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_logreport(self, report):
        if report.passed and hasattr(report, "wasxfail"):
            self.xpass = True


def main(argv):
    compat_only = bool(argv and argv[0] == "--eg-junit-compat-only")
    if compat_only:
        argv = argv[1:]
    guard = StrictOutcomeGuard()
    evidence = NativeSubtestEvidence()
    # Import the installed pytest in isolated mode before restoring the project
    # import path expected by python -m pytest. Options precede the -- delimiter.
    sys.path.insert(0, str(Path.cwd()))
    plugins = [evidence] if compat_only else [guard, evidence]
    options = argv if compat_only else ["-o", "xfail_strict=true", *argv]
    rc = int(pytest.main(options, plugins=plugins))
    if rc == 0:
        try:
            evidence.reconcile()
        except (OSError, ValueError, ET.ParseError) as exc:
            print("EG_NATIVE_PYTEST_SUBTESTS_REVIEW_REQUIRED: " + str(exc), file=sys.stderr)
            rc = 1
    if guard.xpass:
        print("EG_STRICT_PYTEST_XPASS_REJECTED", file=sys.stderr)
    if guard.deselected:
        print("EG_STRICT_PYTEST_DESELECTED_REJECTED", file=sys.stderr)
    return (rc or 1) if guard.xpass or guard.deselected else rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
