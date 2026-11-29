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


def successful_receipt_consistent(plan, receipt, *, policy_expected=None):
    """Check internal consistency, not independent evidence or Ready authority."""
    specs = plan.get("lane_specs")
    rows = receipt.get("lane_receipts")
    selected = plan.get("selected_lane_ids")
    if (not isinstance(specs, list) or not isinstance(rows, list)
            or not isinstance(selected, list)
            or any(not isinstance(x, str) or not x for x in selected)
            or len(selected) != len(set(selected))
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
    policy_lane = None
    if policy_expected is not None:
        keys = {"lane_id", "accepted_ref", "accepted_policy_blob_sha256", "policy_sha256",
                "host_conditions_sha256", "adapter_bundle_sha256"}
        if not isinstance(policy_expected, dict) or set(policy_expected) != keys:
            return False
        policy_lane = policy_expected["lane_id"]
        if (not isinstance(policy_lane, str) or selected.count(policy_lane) != 1
                or policy_expected["accepted_ref"] != plan.get("base")
                or any(not isinstance(policy_expected[k], str)
                       or not re.fullmatch(r"[0-9a-f]{64}", policy_expected[k])
                       for k in keys - {"lane_id", "accepted_ref"})):
            return False
        execution = receipt.get("skip_policy_execution")
        request = receipt.get("skip_policy_review_request")
        if (not isinstance(execution, dict) or not isinstance(request, dict)
                or execution.get("lane_id") != policy_lane
                or execution.get("authority") != "EXPLICIT_LOCAL_OPT_IN"
                or execution.get("adapter_bundle_sha256") != policy_expected["adapter_bundle_sha256"]
                or execution.get("host_context_verified") is not False
                or execution.get("merge_readiness") != "UNVERIFIED"
                or any(request.get(k) != policy_expected[k] for k in
                       ("lane_id", "accepted_ref", "accepted_policy_blob_sha256", "host_conditions_sha256"))
                or request.get("host_context_verified") is not False
                or request.get("merge_readiness") != "UNVERIFIED"):
            return False
    elif "skip_policy_execution" in receipt:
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
        if row["id"] != policy_lane and "policy_gate_status" in row:
            return False
        if tier == "V0":
            if (row["id"] == policy_lane or report.get("status") != "V0_NONTEST_COMMAND"
                    or "counts" not in report or report["counts"] is not None
                    or "report_sha256" not in report or report["report_sha256"] is not None):
                return False
            continue
        counts = report.get("counts")
        digest = report.get("report_sha256")
        keys = {"tests", "passed", "failures", "errors", "skipped"}
        if (not isinstance(counts, dict) or set(counts) != keys
                or any(type(v) is not int or v < 0 for v in counts.values())
                or counts["passed"] <= 0 or counts["tests"] != counts["passed"] + counts["skipped"]
                or any(counts[k] for k in ("failures", "errors"))
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or digest in digests):
            return False
        if row["id"] == policy_lane:
            preview = report.get("skip_policy_preview")
            strict_status = "PARTIAL_SKIP_REPORTED" if counts["skipped"] else "NONEMPTY_PASS_REPORTED"
            preview_status = "PARTIAL_SKIP_POLICY_MATCH_REPORTED" if counts["skipped"] else "NONEMPTY_PASS_REPORTED"
            gate_status = "POLICY_PARTIAL_SKIP_ACCEPTED" if counts["skipped"] else "POLICY_NONEMPTY_PASS_ACCEPTED"
            if (not isinstance(preview, dict)
                    or preview.get("contract") != "EG_SKIP_POLICY_PREVIEW_V1"
                    or report.get("status") != strict_status or row.get("policy_gate_status") != gate_status
                    or "policy_adapter_diagnostic" in row
                    or preview.get("status") != preview_status or request.get("status") != preview_status
                    or request.get("strict_report_status") != strict_status
                    or request.get("lane_command_status") != row["status"]
                    or preview.get("report_sha256") != digest
                    or not isinstance(preview.get("counts"), dict)
                    or any(type(v) is not int for v in preview["counts"].values())
                    or preview["counts"] != counts
                    or type(preview.get("command_exit_code")) is not int or preview["command_exit_code"] != 0
                    or type(preview.get("allowed_skip_count")) is not int
                    or preview["allowed_skip_count"] != counts["skipped"]
                    or any(type(preview.get(k)) is not int or preview[k] != 0 for k in
                           ("denied_skip_count", "missing_policy_case_count", "unknown_condition_count"))
                    or any(preview.get(k) != policy_expected[k] for k in
                           ("lane_id", "accepted_ref", "accepted_policy_blob_sha256", "policy_sha256",
                            "host_conditions_sha256"))
                    or preview.get("host_context_verified") is not False
                    or preview.get("policy_provenance_verified") is not False
                    or preview.get("report_provenance") != "SUPPLIED_UNVERIFIED"
                    or preview.get("merge_readiness") != "UNVERIFIED"
                    or preview.get("review_required") is not True):
                return False
        elif report.get("status") != "NONEMPTY_PASS_REPORTED" or counts["skipped"]:
            return False
        digests.add(digest)
    return (receipt.get("reported_test_status") == (
                "ALL_TEST_LANES_REPORT_POLICY_ACCEPTED" if policy_lane is not None else
                "ALL_TEST_LANES_REPORT_NONEMPTY_PASS" if digests else "NO_TEST_LANES_SELECTED")
            and receipt.get("test_report_collected") is bool(digests))


def self_static_checks(project):
    """Mirror the existing self V1 static obligations; no consumer policy change."""
    def read_json(path):
        return json.loads((project / path).read_text(encoding="utf-8"))
    workflows = sorted(p.name for p in (project / ".github/workflows").glob("*.yml"))
    if workflows != ["ci-macos-pilot.yml", "ci-router-reusable.yml", "ci-v2-shadow.yml", "governance-contract-checks.yml"]:
        raise ShadowError("SELF_PREFLIGHT_WORKFLOW_INVENTORY")
    if read_json("plugin.json").get("name") != "engineering-governance":
        raise ShadowError("SELF_PREFLIGHT_MANIFEST")
    read_json(".agents/plugins/marketplace.json")
    policy = read_json("skills/engineering-workflow/assets/control-policy.json")
    if (policy.get("contract") != "CONTROL_POLICY_V2"
            or policy.get("require_host_authority_for_writes") is not True
            or policy.get("unattended_grants") != "NOT_PROVIDED_BY_PLUGIN"
            or policy.get("issue_role") != "OPTIONAL_PLANNING_AND_CROSS_CONTEXT_EVIDENCE"):
        raise ShadowError("SELF_PREFLIGHT_HOST_POLICY")
    if (not (project / "rules/AGENTS.md").is_file()
            or not (project / ".github/ISSUE_TEMPLATE/task-plan.md").is_file()
            or (project / ".github/ISSUE_TEMPLATE/execution-spec.yml").exists()):
        raise ShadowError("SELF_PREFLIGHT_SOURCE_CONTRACT")


def self_scope_obligations(v1, v2, identity):
    """Self-only crosswalk; full V1 includes a separate compile obligation."""
    suites = {"workflow-contracts", "packaging-contracts", "router-contracts"}
    if (v1.get("contract") != "EG_CI_PLAN_V1"
            or v1.get("config_source") != "ACCEPTED_BASE"
            or v1.get("base") != identity["base"]
            or v1.get("config_ref") != identity["base"]
            or v1.get("worktree_included") is not False
            or v1.get("head") != identity["tested_merge"]
            or v1.get("stage") != "ready" or v1.get("source_trust") != "internal"
            or v1.get("review_required") is not False
            or v1.get("capabilities_changed") is not False
            or v1.get("unmapped_paths") != [] or v1.get("fork_blocked_tests") != []
            or v1.get("nonregular_paths") != []
            or v1.get("coverage") not in ("NO_TESTS_REQUIRED", "SELECTED_PENDING")
            or v1.get("changed_paths") != v2.get("changed_paths")):
        raise ShadowError("SELF_PREFLIGHT_LEGACY_PLAN_BLOCKED")
    selected = v1.get("selected_test_ids")
    actual = v2.get("selected_lane_ids")
    if (not isinstance(selected, list) or not isinstance(actual, list)
            or any(not isinstance(x, str) for x in selected + actual)
            or len(set(selected)) != len(selected) or len(set(actual)) != len(actual)
            or not set(selected) <= suites | {"full-governance-suite"}
            or v1.get("run_tests") is not bool(selected)
            or v1.get("coverage") != ("SELECTED_PENDING" if selected else "NO_TESTS_REQUIRED")):
        raise ShadowError("SELF_PREFLIGHT_SCOPE_INVALID")
    full = "full-governance-suite" in selected
    expected = suites if full else set(selected)
    if set(actual) != expected or v2.get("pruned_lane_ids") != []:
        raise ShadowError("SELF_PREFLIGHT_SCOPE_MISMATCH")
    return full


def self_compile_sources(project, env):
    # compileall must not leave ignored __pycache__ files in the tested checkout.
    import tempfile
    with tempfile.TemporaryDirectory(prefix="eg-self-compile-") as directory:
        cache = Path(directory).resolve()
        if cache.is_relative_to(project.resolve()):
            raise ShadowError("SELF_PREFLIGHT_COMPILE_TEMP_INSIDE_PROJECT")
        proc = subprocess.run([sys.executable, "-I", "-X", "pycache_prefix=" + str(cache),
                               "-m", "compileall", "-q", "skills/ci-governance/scripts", "scripts", "tests"],
                              cwd=project, env=env, stdout=sys.stderr, check=False)
        if proc.returncode:
            raise ShadowError("SELF_PREFLIGHT_COMPILE_FAILED")


def self_preflight(identity, plan, project, router, env):
    """Exercise self V1 obligations alongside V2, never grant Ready authority."""
    relative = "skills/ci-governance/scripts/ci-router.py"
    candidate = project / relative
    trusted_bytes = subprocess.check_output(["git", "-C", str(project), "show",
                                            identity["base"] + ":" + relative])
    # A changed router needs the existing V1 candidate check and explicit review.
    # Do not substitute a stale pin or execute a proposed control router here.
    if (not candidate.is_file() or candidate.is_symlink()
            or router.read_bytes() != trusted_bytes or candidate.read_bytes() != trusted_bytes):
        raise ShadowError("SELF_PREFLIGHT_ROUTER_CHANGE_REQUIRES_V1_REVIEW")
    try:
        self_static_checks(project)
    except (ValueError, AttributeError, OSError) as exc:
        raise ShadowError("SELF_PREFLIGHT_STATIC_FAILED") from exc
    entry = [sys.executable, "-I", "-B", str(router)]
    rc, catalog = command_json(entry + ["check-catalog", "--repo-root", str(project),
                                       "--require-complete-mapping"], env)
    if rc or catalog.get("contract") != "EG_CI_CAPABILITIES_V1" or catalog.get("status") != "VALID":
        raise ShadowError("SELF_PREFLIGHT_CATALOG_BLOCKED")
    rc, v1 = command_json(entry + ["plan", "--repo-root", str(project),
                                  "--base", identity["base"], "--head", identity["tested_merge"],
                                  "--config-ref", identity["base"], "--config-source", "base",
                                  "--config-path", ".github/ci-capabilities.json",
                                  "--source-trust", "internal", "--stage", "ready"], env)
    if rc:
        raise ShadowError("SELF_PREFLIGHT_LEGACY_PLAN_BLOCKED")
    full = self_scope_obligations(v1, plan, identity)
    if full:
        self_compile_sources(project, env)
    return {"scope": "GOVERNANCE_SELF_ONLY", "static": "PASSED",
            "catalog": "VALID", "legacy_selected_test_ids": v1["selected_test_ids"],
            "compileall": "PASSED" if full else "NOT_REQUIRED",
            "scope_parity": "MATCHED_DECLARED_SUITES", "ready_authority": False}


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
    preflight = None
    if identity["repository"] == REPO and identity["catalog_path"] == "scripts/self-shadow-capabilities.json":
        preflight = self_preflight(identity, plan, project, router, child_env)
    rc, receipt = command_json(entry + ["accepted-run"] + common +
                               ["--expect-plan-sha256", digest, "--runner-label", "ubuntu-latest",
                                "--collect-junit"], child_env)
    for key in ("base", "head", "config_ref", "config_sha256", "plan_sha256", "selected_lane_ids"):
        if receipt.get(key) != plan.get(key):
            raise ShadowError("SHADOW_RECEIPT_PLAN_MISMATCH")
    if receipt.get("contract") != "EG_CI_ACCEPTED_RUN_V2":
        raise ShadowError("SHADOW_RECEIPT_CONTRACT_MISMATCH")
    selected = plan["selected_lane_ids"]
    if not rc and not successful_receipt_consistent(plan, receipt):
        rc = 1
    return {"contract": "EG_CI_GITHUB_SHADOW_RECEIPT_V1", "host_context": identity,
            "plan_sha256": digest, "command_receipt": receipt,
            **({"self_preflight": preflight} if preflight is not None else {}),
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
