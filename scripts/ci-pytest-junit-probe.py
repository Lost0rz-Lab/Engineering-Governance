#!/usr/bin/env python3
"""Explicit real-pytest compatibility probe; not a substitute for a host CI run."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "scripts/ci-python-junit.py"
ROUTER = ROOT / "skills/ci-governance/scripts/ci-router.py"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    import pytest
    spec = importlib.util.spec_from_file_location("eg_probe_router", ROUTER)
    router = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(router)
    base = "a" * 40
    policy = {"contract": "EG_SKIP_POLICY_V1", "accepted_ref": base, "lane_id": "unit",
              "rules": [{"classname": "tests.test_probe", "name": "test_optional",
                         "condition": "runtime-unavailable"}]}
    common = "import pytest\n\ndef test_pass(): pass\n"
    skip = "@pytest.mark.skip(reason='optional runtime')\ndef test_optional(): pass\n"
    cases = [
        ("partial-skip", common + skip, 0, "PARTIAL_SKIP_POLICY_MATCH_REPORTED"),
        ("xfail", common + "@pytest.mark.xfail\ndef test_optional(): assert False\n",
         0, "SKIP_POLICY_REVIEW_REQUIRED"),
        ("xpass-default", common + "@pytest.mark.xfail\ndef test_optional(): pass\n",
         1, "COMMAND_OR_TEST_FAILURE"),
        ("xpass-explicit-false", common + "@pytest.mark.xfail(strict=False)\ndef test_optional(): pass\n",
         1, "COMMAND_OR_TEST_FAILURE"),
        ("all-skip", "import pytest\n" + skip, 0, "NO_PASSING_TESTS"),
        ("zero", "x = 1\n", 5, "COMMAND_OR_TEST_FAILURE"),
        ("failure", common + "def test_optional(): assert False\n", 1, "COMMAND_OR_TEST_FAILURE"),
        ("pass", common + "def test_optional(): pass\n", 0, "NONEMPTY_PASS_REPORTED"),
    ]
    with tempfile.TemporaryDirectory(prefix="eg-real-pytest-") as tmp:
        parent = Path(tmp)
        project = parent / "project"
        tests = project / "tests"
        tests.mkdir(parents=True)
        source = tests / "test_probe.py"
        env = dict(os.environ)
        env.pop("PYTEST_ADDOPTS", None)
        env.pop("PYTEST_PLUGINS", None)
        env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        for name, code, expected_rc, expected_status in cases:
            source.write_text(code, encoding="utf-8")
            report_dir = parent / name
            report_dir.mkdir()
            report = report_dir / "junit.xml"
            proc = subprocess.run(
                [sys.executable, "-B", str(ADAPTER), "pytest", "--reject-xpass", "tests/test_probe.py"],
                cwd=project, env=dict(env, EG_CI_JUNIT_PATH=str(report)),
                capture_output=True, text=True, timeout=60)
            require(proc.returncode == expected_rc,
                    f"{name}: exit {proc.returncode} != {expected_rc}\n{proc.stderr}")
            require(report.is_file(), f"{name}: missing report")
            xml = report.read_text(encoding="utf-8")
            result = router.skip_policy_preview(
                xml, policy, accepted_ref=base, lane_id="unit",
                host_conditions={"runtime-unavailable": True}, command_exit_code=proc.returncode)
            require(result["status"] == expected_status, f"{name}: unexpected status {result}")
            if name == "xpass-explicit-false":
                require("EG_STRICT_PYTEST_XPASS_REJECTED" in proc.stderr, "explicit XPASS guard not observed")
            if name == "partial-skip":
                denied = router.skip_policy_preview(
                    xml, policy, accepted_ref=base, lane_id="unit",
                    host_conditions={"runtime-unavailable": False}, command_exit_code=proc.returncode)
                require(denied["status"] == "SKIP_POLICY_REVIEW_REQUIRED", "false condition admitted skip")
            print(f"{name}: {proc.returncode} / {result['status']}")
        # pytest 9 native unittest subtests inflate the suite total without
        # emitting corresponding testcase nodes. Exercise both adapters on
        # real outcomes; do not weaken the independent router parser.
        if importlib.util.find_spec("_pytest.subtests") is not None:
            for strict in (False, True):
                for variant, body, expected_rc in (
                    ("pass", "self.assertGreaterEqual(i, 0)", 0),
                    ("failure", "self.assertEqual(i, 0)", 1),
                    ("skip", "self.skipTest('subtest unavailable')", 1),
                ):
                    source.write_text(
                        "import unittest\nclass TestSub(unittest.TestCase):\n"
                        "    def test_parent(self):\n        for i in range(3):\n"
                        "            with self.subTest(i=i):\n                " + body + "\n",
                        encoding="utf-8")
                    report_dir = parent / f"native-subtest-{strict}-{variant}"
                    report_dir.mkdir()
                    report = report_dir / "junit.xml"
                    command = [sys.executable, "-B", str(ADAPTER), "pytest"]
                    if strict:
                        command.append("--reject-xpass")
                    proc = subprocess.run(command + ["tests/test_probe.py"], cwd=project,
                        env=dict(env, EG_CI_JUNIT_PATH=str(report)), capture_output=True,
                        text=True, timeout=60)
                    require(proc.returncode == expected_rc,
                            f"native subtest {strict}/{variant}: {proc.returncode}\n{proc.stderr}")
                    if variant == "pass":
                        counts, _ = router._junit_counts(report.read_text(encoding="utf-8"))
                        require(counts["tests"] == counts["passed"] == 1,
                                f"native subtest parent count mismatch {counts}")
                    else:
                        require("EG_NATIVE_PYTEST_SUBTESTS_RECONCILED" not in proc.stderr,
                                "nonpassing subtest report was reconciled")
                    print(f"native-subtest {strict}/{variant}: {proc.returncode}")
        for name, flag in (("runxfail", "--runxfail"), ("no-skipping", "-p no:skipping")):
            source.write_text(common, encoding="utf-8")
            report_dir = parent / name
            report_dir.mkdir()
            proc = subprocess.run(
                [sys.executable, "-B", str(ADAPTER), "pytest", "--reject-xpass", "tests/test_probe.py"],
                cwd=project, env=dict(env, PYTEST_ADDOPTS=flag, EG_CI_JUNIT_PATH=str(report_dir / "junit.xml")),
                capture_output=True, text=True, timeout=60)
            require(proc.returncode != 0, f"{name}: bypass option admitted")
            print(f"{name}: refused")
        # Filtering out ordinary tests must not admit a policy-matched partial skip.
        source.write_text(common + skip + "\ndef test_excluded(): pass\n", encoding="utf-8")
        report_dir = parent / "deselection"
        report_dir.mkdir()
        proc = subprocess.run(
            [sys.executable, "-B", str(ADAPTER), "pytest", "--reject-xpass", "tests/test_probe.py"],
            cwd=project, env=dict(env, PYTEST_ADDOPTS="-k 'test_optional or test_pass'",
                                   EG_CI_JUNIT_PATH=str(report_dir / "junit.xml")),
            capture_output=True, text=True, timeout=60)
        require(proc.returncode != 0, "deselected test admitted")
        require("EG_STRICT_PYTEST_DESELECTED_REJECTED" in proc.stderr, "deselection guard not observed")
        counts, _ = router._junit_counts((report_dir / "junit.xml").read_text(encoding="utf-8"))
        require(counts["passed"] == 1 and counts["skipped"] == 1, f"unexpected filtered scope {counts}")
        print("deselection: refused despite a passing case and a policy-matched skip")
        # Exercise the separate dynamic entrypoint with real Git and pytest.
        source.write_text(common + "@pytest.mark.xfail(strict=False)\ndef test_optional(): pass\n",
                          encoding="utf-8")
        (tests / "test_bridge.py").write_text("def test_bridge(): pass\n", encoding="utf-8")
        (project / "examples").mkdir()
        (project / "examples" / "sample.json").write_text("{}", encoding="utf-8")
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=project, text=True).strip()
        git("init", "-q")
        git("add", "tests", "examples")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-qm", "accepted inventory")
        accepted = git("rev-parse", "HEAD")
        report_dir = parent / "dynamic-xpass"
        report_dir.mkdir()
        report = report_dir / "junit.xml"
        proc = subprocess.run(
            [sys.executable, "-B", str(ADAPTER), "pytest-groups", "--reject-xpass",
             "--accepted-base", accepted, "--group", "test_*probe.py", "--group", "test_*bridge.py",
             "--validate-json-examples"], cwd=project,
            env=dict(env, EG_CI_JUNIT_PATH=str(report)), capture_output=True, text=True, timeout=60)
        require(proc.returncode == 1, f"dynamic XPASS: unexpected exit {proc.returncode}\n{proc.stderr}")
        require("EG_STRICT_PYTEST_XPASS_REJECTED" in proc.stderr, "dynamic XPASS guard not observed")
        counts, _ = router._junit_counts(report.read_text(encoding="utf-8"))
        require(counts["tests"] == 3 and counts["passed"] == 3, f"dynamic XML scope mismatch {counts}")
        print("dynamic-xpass: 1 / 3 reported cases (exit overrides ordinary XML pass)")
    print(f"EG_REAL_PYTEST_PROBE_PASS pytest={pytest.__version__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
