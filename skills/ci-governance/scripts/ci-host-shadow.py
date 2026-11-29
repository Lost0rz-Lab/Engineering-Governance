#!/usr/bin/env python3
"""Opt-in GitHub-hosted V2 shadow run; never a Ready verification."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SHA = re.compile(r"[0-9a-f]{40}\Z")
REPO = "Lost0rz-Lab/Engineering-Governance"
WORKFLOW = ".github/workflows/ci-v2-shadow.yml"
LIMIT = 2_000_000


class ShadowError(ValueError):
    pass


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE,
                                   text=True).strip()


def host_context(env, project, governance):
    """Check workflow-declared facts, not a signed remote attestation."""
    if (env.get("GITHUB_EVENT_NAME") != "pull_request"
            or env.get("EG_PR_DRAFT") != "false"
            or not env.get("GITHUB_REPOSITORY")
            or env.get("EG_HEAD_REPO") != env["GITHUB_REPOSITORY"]
            or env.get("EG_BASE_REPO") != env["GITHUB_REPOSITORY"]
            or env.get("EG_BASE_REF") != env.get("EG_DEFAULT_BRANCH")):
        raise ShadowError("SHADOW_REQUIRES_INTERNAL_READY_DEFAULT_BRANCH_PR")
    base, head, tested, pin = (env.get(k, "") for k in
                              ("EG_BASE_SHA", "EG_HEAD_SHA", "GITHUB_SHA", "EG_ROUTER_SHA"))
    if not all(SHA.fullmatch(v) for v in (base, head, tested, pin)):
        raise ShadowError("SHADOW_INVALID_COMMIT_IDENTITY")
    if (env.get("EG_WORKFLOW_REPO") != REPO
            or env.get("EG_WORKFLOW_PATH") != WORKFLOW
            or env.get("EG_WORKFLOW_REF") != REPO + "/" + WORKFLOW + "@" + pin):
        raise ShadowError("SHADOW_WORKFLOW_REQUIRES_EXACT_PIN")
    run_id, attempt = env.get("GITHUB_RUN_ID", ""), env.get("GITHUB_RUN_ATTEMPT", "")
    if not all(re.fullmatch(r"[1-9][0-9]{0,19}", v) for v in (run_id, attempt)):
        raise ShadowError("SHADOW_INVALID_RUN_IDENTITY")
    branch = env.get("EG_DEFAULT_BRANCH", "")
    ref = "refs/remotes/origin/" + branch
    if not branch or git(project, "check-ref-format", ref):
        raise ShadowError("SHADOW_INVALID_DEFAULT_REF")
    if (git(project, "rev-parse", "HEAD") != tested
            or git(project, "rev-list", "--parents", "-n", "1", tested).split() != [tested, base, head]
            or git(project, "rev-parse", "--verify", ref + "^{commit}") != base):
        raise ShadowError("SHADOW_MERGE_TREE_OR_ACCEPTED_REF_MISMATCH")
    if (git(governance, "rev-parse", "HEAD") != pin
            or git(governance, "status", "--porcelain=v1", "--untracked-files=all", "--ignored")):
        raise ShadowError("SHADOW_ROUTER_CHECKOUT_MISMATCH")
    catalog_path = env.get("EG_CAPABILITIES_PATH", ".github/ci-capabilities.json")
    if (catalog_path != ".github/ci-capabilities.json"
            and not (env["GITHUB_REPOSITORY"] == REPO
                     and catalog_path == "scripts/self-shadow-capabilities.json")):
        raise ShadowError("SHADOW_UNSUPPORTED_CATALOG_PATH")
    return {"repository": env["GITHUB_REPOSITORY"], "run_id": run_id, "run_attempt": attempt,
            "catalog_path": catalog_path,
            "event": "pull_request", "base": base, "pr_head": head, "tested_merge": tested,
            "governance_sha": pin, "default_branch": branch, "runner_labels": ["ubuntu-latest"]}


def command_json(argv, env):
    proc = subprocess.run(argv, env=env, stdout=subprocess.PIPE, check=False)
    if len(proc.stdout) > LIMIT:
        raise ShadowError("SHADOW_RECEIPT_TOO_LARGE")
    try:
        value = json.loads(proc.stdout)
    except (ValueError, UnicodeError) as exc:
        raise ShadowError("SHADOW_RECEIPT_UNAVAILABLE") from exc
    if not isinstance(value, dict):
        raise ShadowError("SHADOW_RECEIPT_INVALID")
    return proc.returncode, value


def successful_receipt_consistent(plan, receipt):
    """Check internal consistency, not independent evidence or Ready authority."""
    specs = plan.get("lane_specs")
    rows = receipt.get("lane_receipts")
    selected = plan.get("selected_lane_ids")
    if (not isinstance(specs, list) or not isinstance(rows, list)
            or not isinstance(selected, list)
            or any(not isinstance(x, dict) for x in specs + rows)
            or [x.get("id") for x in specs] != selected
            or [x.get("id") for x in rows] != selected
            or receipt.get("retained_lane_ids") != selected
            or receipt.get("pruned_lane_ids") != []
            or receipt.get("checkout_git_boundary_checks_passed") is not True
            or "stop_reason" not in receipt or receipt["stop_reason"] is not None
            or receipt.get("report_collection_requested") is not True
            or receipt.get("command_status") != (
                "ALL_SELECTED_COMMANDS_EXIT_ZERO" if selected else "NO_SELECTED_LANES")):
        return False
    digests = set()
    for spec, row in zip(specs, rows):
        tier = spec.get("tier")
        if (tier not in ("V0", "V1", "V2", "V3") or row.get("tier") != tier
                or row.get("status") != "COMMAND_SEQUENCE_EXIT_ZERO"
                or type(row.get("command_exit_code")) is not int
                or row["command_exit_code"] != 0):
            return False
        report = row.get("test_report")
        if not isinstance(report, dict):
            return False
        if tier == "V0":
            if (report.get("status") != "V0_NONTEST_COMMAND"
                    or "counts" not in report or report["counts"] is not None
                    or "report_sha256" not in report or report["report_sha256"] is not None):
                return False
            continue
        counts = report.get("counts")
        digest = report.get("report_sha256")
        keys = {"tests", "passed", "failures", "errors", "skipped"}
        if (report.get("status") != "NONEMPTY_PASS_REPORTED"
                or not isinstance(counts, dict) or set(counts) != keys
                or any(type(v) is not int or v < 0 for v in counts.values())
                or counts["tests"] <= 0 or counts["passed"] != counts["tests"]
                or any(counts[k] for k in ("failures", "errors", "skipped"))
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or digest in digests):
            return False
        digests.add(digest)
    return (receipt.get("reported_test_status") == (
                "ALL_TEST_LANES_REPORT_NONEMPTY_PASS" if digests else "NO_TEST_LANES_SELECTED")
            and bool(receipt.get("test_report_collected")) == bool(digests))


def run_shadow(env, project, governance):
    identity = host_context(env, project, governance)
    router = governance / "skills/ci-governance/scripts/ci-router.py"
    if not router.is_file() or router.is_symlink():
        raise ShadowError("SHADOW_ROUTER_UNAVAILABLE")
    # Do not forward GitHub command-file paths, tokens or Actions runtime
    # credentials into project commands. This is not an adversarial sandbox.
    child_env = {k: env[k] for k in ("PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG",
                                    "LC_ALL", "TZ", "SYSTEMROOT") if k in env}
    child_env.update(CI="true", GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")
    common = ["--repo-root", str(project), "--trusted-ref", "auto",
              "--default-branch", identity["default_branch"], "--base", identity["base"],
              "--head", identity["tested_merge"], "--stage", "ready",
              "--config-path", identity["catalog_path"]]
    entry = [sys.executable, "-I", "-B", str(router)]
    rc, plan = command_json(entry + ["accepted-plan"] + common, child_env)
    digest = plan.get("plan_sha256", "")
    if (rc or plan.get("contract") != "EG_CI_ACCEPTED_PLAN_V2"
            or plan.get("base") != identity["base"] or plan.get("head") != identity["tested_merge"]
            or plan.get("config_ref") != identity["base"]
            or plan.get("config_path") != identity["catalog_path"]
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or plan.get("plan_status") not in ("READY_FOR_HOST_REVIEW", "NO_SELECTED_LANES")):
        raise ShadowError("SHADOW_PLAN_BLOCKED")
    rc, receipt = command_json(entry + ["accepted-run"] + common +
                               ["--expect-plan-sha256", digest, "--runner-label", "ubuntu-latest",
                                "--collect-junit"], child_env)
    for key in ("base", "head", "config_ref", "config_sha256", "plan_sha256", "selected_lane_ids"):
        if receipt.get(key) != plan.get(key):
            raise ShadowError("SHADOW_RECEIPT_PLAN_MISMATCH")
    if receipt.get("contract") != "EG_CI_ACCEPTED_RUN_V2":
        raise ShadowError("SHADOW_RECEIPT_CONTRACT_MISMATCH")
    selected = plan["selected_lane_ids"]
    rows = receipt.get("lane_receipts", [])
    consistent = ([r.get("id") for r in rows] == selected
                  and receipt.get("pruned_lane_ids") == []
                  and receipt.get("checkout_git_boundary_checks_passed") is True)
    if not rc:
        consistent &= successful_receipt_consistent(plan, receipt)
    if not consistent:
        rc = rc or 1
    return {"contract": "EG_CI_GITHUB_SHADOW_RECEIPT_V1", "host_context": identity,
            "plan_sha256": digest, "command_receipt": receipt,
            "shadow_status": "SHADOW_FAILED_OR_INCONSISTENT" if rc else
            "SHADOW_COMMANDS_REPORTED" if selected else "SHADOW_NO_SELECTED_LANES",
            "host_context_origin": "WORKFLOW_DECLARED_AND_GIT_RECONCILED",
            "independent_provenance_verified": False, "merge_readiness": "UNVERIFIED",
            "runtime_coverage": "UNVERIFIED", "test_validity": "UNVERIFIED",
            "review_required": True, "full_suite_claim": False}, 1 if rc else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--governance", type=Path, required=True)
    args = parser.parse_args()
    try:
        project, governance = args.project.resolve(), args.governance.resolve()
        if project == governance or project.is_relative_to(governance) or governance.is_relative_to(project):
            raise ShadowError("SHADOW_REQUIRES_SEPARATE_CHECKOUTS")
        result, code = run_shadow(os.environ, project, governance)
        print(json.dumps(result, sort_keys=True))
        return code
    except (ShadowError, OSError, subprocess.CalledProcessError) as exc:
        print("EG_CI_SHADOW_FAILED: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
