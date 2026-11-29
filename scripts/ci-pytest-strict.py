#!/usr/bin/env python3
"""Opt-in pytest process: reject XPASS even for explicit strict=False markers."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest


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
    guard = StrictOutcomeGuard()
    # Import the installed pytest in isolated mode before restoring the project
    # import path expected by python -m pytest. Options precede the -- delimiter.
    sys.path.insert(0, str(Path.cwd()))
    rc = int(pytest.main(["-o", "xfail_strict=true", *argv], plugins=[guard]))
    if guard.xpass:
        print("EG_STRICT_PYTEST_XPASS_REJECTED", file=sys.stderr)
    if guard.deselected:
        print("EG_STRICT_PYTEST_DESELECTED_REJECTED", file=sys.stderr)
    return (rc or 1) if guard.xpass or guard.deselected else rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
