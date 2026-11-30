#!/usr/bin/env python3
"""Real macOS host pilot using a disposable Git project and installed pytest."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "skills/ci-governance/scripts/ci-host-macos.py"
ADAPTERS = ("ci-python-junit.py", "ci-pytest-strict.py", "ci-unittest-junit.py")
LABELS = ("self-hosted", "macOS", "ARM64", "macmini-shared")


def require(value, message):
    if not value:
        raise RuntimeError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode("ascii")).hexdigest()


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def write(root, path, content):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def fixture(root, recipe):
    git(root, "init", "-q")
    git(root, "config", "user.name", "EG pilot fixture")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "core.hooksPath", "/dev/null")
    command = ["python3", "scripts/ci-python-junit.py", "pytest", "--reject-xpass",
               "tests/test_probe.py"]
    if recipe == "dynamic":
        command = ["python3", "scripts/ci-python-junit.py", "pytest-groups", "--reject-xpass",
                   "--accepted-base", "@accepted-base", "--group", "test_*probe.py",
                   "--group", "test_*bridge.py", "--validate-json-examples"]
    catalog = {"contract": "EG_CI_CAPABILITIES_V2", "mode": "lightweight",
               "adapter": "python-pytest", "tests": [
                   {"id": "unit", "tier": "V1", "scope": "module",
                    "paths": ["src/**", "tests/**", "scripts/**", "examples/**", "pytest.ini"],
                    "runner": list(LABELS), "command": command, "timeout_minutes": 5}]}
    policy = {"contract": "EG_SKIP_POLICY_V1", "lane_id": "unit",
              "rules": [{"classname": "tests.test_probe", "name": "test_optional",
                         "condition": "fixture-runtime-unavailable"}]}
    catalog_path = ".github/ci-capabilities-v2.json" if recipe == "formal" else ".github/ci-capabilities.json"
    write(root, catalog_path, json.dumps(catalog))
    if recipe != "formal":
        write(root, ".github/ci-skip-policy.json", json.dumps(policy))
    write(root, "pytest.ini", "[pytest]\n")
    write(root, "src/worker.py", "VALUE = 1\n")
    test_source = "import pytest\n\ndef test_pass(): pass\n"
    if recipe == "formal":
        test_source += "\ndef test_second(): pass\n"
    else:
        test_source += "\n@pytest.mark.skip(reason='synthetic optional runtime absent')\ndef test_optional(): pass\n"
    write(root, "tests/test_probe.py", test_source)
    write(root, "tests/test_bridge.py", "def test_bridge(): pass\n")
    write(root, "examples/example.json", "{}\n")
    (root / "scripts").mkdir()
    for name in ADAPTERS:
        shutil.copyfile(ROOT / "scripts" / name, root / "scripts" / name)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "accepted fixture")
    base = git(root, "rev-parse", "HEAD")
    git(root, "update-ref", "refs/remotes/origin/main", base)
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    write(root, "src/worker.py", "VALUE = 2\n")
    git(root, "commit", "-qam", "fixture candidate")
    policy_digest = (None if recipe == "formal" else hashlib.sha256(
        (root / ".github/ci-skip-policy.json").read_bytes()).hexdigest())
    return base, git(root, "rev-parse", "HEAD"), policy_digest


def invoke(argv):
    proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=180, check=False)
    if proc.stderr:
        print(proc.stderr, file=sys.stderr, end="")
    try:
        receipt = json.loads(proc.stdout)
    except ValueError as exc:
        raise RuntimeError(f"host receipt unavailable: exit {proc.returncode}") from exc
    require(isinstance(receipt, dict), "host receipt is not an object")
    return proc.returncode, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runner-temp", type=Path, required=True)
    parser.add_argument("--governance-sha", required=True)
    args = parser.parse_args()
    require(git(ROOT, "rev-parse", "HEAD") == args.governance_sha, "Governance pin mismatch")
    require(not git(ROOT, "status", "--porcelain=v1", "--untracked-files=all", "--ignored"),
            "Governance checkout is not clean")
    bundle = digest({name: hashlib.sha256((ROOT / "scripts" / name).read_bytes()).hexdigest()
                     for name in ADAPTERS})
    evidence = []
    # Keep the tested fixture outside both Governance and the runner temp root.
    with tempfile.TemporaryDirectory(prefix="eg-mac-project-", dir=ROOT.parent) as directory:
        for recipe in ("formal", "explicit", "dynamic"):
            project = Path(directory) / recipe
            project.mkdir()
            base, head, policy = fixture(project, recipe)
            common = [sys.executable, "-I", "-B", str(HOST), "--project", str(project),
                      "--runner-temp", str(args.runner_temp.resolve()), "--governance-sha", args.governance_sha,
                      "--base", base, "--head", head, "--default-branch", "main"]
            for label in LABELS:
                common.extend(["--runner-label", label])
            if recipe == "formal":
                common.extend(["--config-path", ".github/ci-capabilities-v2.json"])
            modes = (("strict",) if recipe == "formal" else
                     ("strict", "allowed", "denied") if recipe == "explicit" else ("allowed",))
            for mode in modes:
                flags = [] if mode == "strict" else ["--policy-digest", policy,
                    "--policy-adapter-digest", bundle, "--policy-condition",
                    "fixture-runtime-unavailable=" + ("true" if mode == "allowed" else "false")]
                rc, plan = invoke(common + flags)
                require(rc == 0 and plan.get("pilot_status") == "PLAN_REVIEW_ONLY", "pilot plan failed")
                require(plan["plan"]["selected_lane_ids"] == ["unit"], "unexpected fixture test scope")
                rc, result = invoke(common + flags + ["--execute", "--expect-plan-sha256",
                    plan["plan"]["plan_sha256"], "--expect-pilot-sha256", plan["pilot_sha256"]])
                receipt = result["command_receipt"]
                row = receipt["lane_receipts"][0]
                counts = row["test_report"]["counts"]
                expected_passes = 1 if recipe == "explicit" else 2
                expected_skips = 0 if recipe == "formal" else 1
                require(counts == {"tests": expected_passes + expected_skips, "passed": expected_passes,
                                  "skipped": expected_skips, "failures": 0, "errors": 0}, "unexpected real pytest counts")
                require(result["governance_postcheck"] is True, "Governance postcheck failed")
                require(result["merge_readiness"] == "UNVERIFIED", "unexpected Ready authority")
                if recipe == "formal":
                    require(rc == 0 and result["receipt_consistent"] is True
                            and result["pilot_status"] == "COMMANDS_REPORTED"
                            and plan["plan"]["config_path"] == ".github/ci-capabilities-v2.json"
                            and row["test_report"]["status"] == "NONEMPTY_PASS_REPORTED"
                            and "skip_policy_execution" not in receipt,
                            "formal V2 strict execution rejected")
                elif mode == "allowed":
                    require(rc == 0 and result["receipt_consistent"] is True
                            and result["pilot_status"] == "COMMANDS_REPORTED"
                            and row["policy_gate_status"] == "POLICY_PARTIAL_SKIP_ACCEPTED",
                            "authorized partial skip rejected")
                else:
                    require(rc == 1 and result["pilot_status"] == "FAILED_OR_INCONSISTENT"
                            and receipt["stop_reason"] == "LANE_TEST_REPORT_REVIEW_REQUIRED",
                            "strict or denied partial skip was admitted")
                evidence.append({"recipe": recipe, "mode": mode, "exit_code": rc,
                                 "counts": counts, "status": result["pilot_status"],
                                 "plan_sha256": plan["plan"]["plan_sha256"],
                                 "pilot_sha256": plan["pilot_sha256"],
                                 "runtime": result["host_context"]})
    print(json.dumps({"contract": "EG_CI_MACOS_REAL_PROBE_V1", "governance_sha": args.governance_sha,
                      "cases": evidence, "merge_readiness": "UNVERIFIED",
                      "status": "EG_MACOS_REAL_PROBE_PASS"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
