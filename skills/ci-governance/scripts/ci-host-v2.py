#!/usr/bin/env python3
"""Central V2 hosted execution entry. No legacy router or comparison dependency."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

REPOSITORY = "Lost0rz-Lab/Engineering-Governance"
WORKFLOW = ".github/workflows/ci-v2-reusable.yml"
PRIVATE_WORKFLOW = ".github/workflows/ci-v2-private-macos.yml"
PRIVATE_REPOS = {"1187867245": "Lost0rz-Lab/LibreTV", "1252486184": "Lost0rz-Lab/Merloom",
                 "1456302039": "Lost0rz-Lab/VideoWorkflowLab",
                 "1308247585": "Lost0rz-Lab/gift"}
VWL_REPO = "Lost0rz-Lab/VideoWorkflowLab"
GIFT_REPO = "Lost0rz-Lab/gift"
LIBRETV_REPO = "Lost0rz-Lab/LibreTV"
VWL_INERT_PINS = {"third_party/voxcpm": "cce58a5b59303c9bd63d12f23afe6a49a4a80c59"}
MAIN_EXECUTION_REPO = "Lost0rz-Lab/Merloom"
PRIVATE_LABELS = ["self-hosted", "macOS", "ARM64", "macmini-shared"]
CATALOG = ".github/ci-capabilities-v2.json"
HOSTED_RUNNERS = {"ubuntu-latest": ("Linux", None), "macos-26": ("macOS", "ARM64")}
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
MAX_RECEIPT_BYTES = 2_000_000


class HostedError(ValueError):
    pass


def git(root, *args, env=None):
    return subprocess.check_output(["git", "-C", str(root), *args], env=env,
                                   stderr=subprocess.PIPE, text=True).strip()


def isolated_environment(env):
    allowed = ("PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "TZ")
    child = {k: env[k] for k in allowed if k in env}
    child.update(CI="true", GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")
    return child


def hosted_runner_labels(env):
    """Only fixed ephemeral GitHub-hosted platforms are executable."""
    label = env.get("EG_HOSTED_RUNNER", "")
    platform = HOSTED_RUNNERS.get(label)
    if (platform is None or env.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or env.get("RUNNER_OS") != platform[0]
            or (platform[1] is not None and env.get("RUNNER_ARCH") != platform[1])):
        raise HostedError("V2_HOST_UNAPPROVED_HOSTED_RUNNER")
    return [label]


def private_runner_labels(env):
    """First-party private consumer profile; runner-group policy is external."""
    if (env.get("RUNNER_ENVIRONMENT") != "self-hosted"
            or env.get("RUNNER_OS") != "macOS" or env.get("RUNNER_ARCH") != "ARM64"
            or PRIVATE_REPOS.get(env.get("GITHUB_REPOSITORY_ID")) != env.get("GITHUB_REPOSITORY")
            or env.get("EG_REPO_PRIVATE") != "true"
            or env.get("EG_HEAD_REPO") != env.get("GITHUB_REPOSITORY")
            or env.get("EG_HEAD_REPO_ID") != env.get("GITHUB_REPOSITORY_ID")
            or env.get("GITHUB_ACTOR_ID") != "123608299"
            or env.get("GITHUB_ACTOR") != "Lost0rz"
            or env.get("GITHUB_TRIGGERING_ACTOR") != "Lost0rz"):
        raise HostedError("V2_PRIVATE_MAC_CONTEXT_DENIED")
    return list(PRIVATE_LABELS)


def host_identity(env, project, governance, child):
    """Bind GitHub-declared facts to exact checked-out commits; not attestation."""
    workflow_path = env.get("EG_WORKFLOW_PATH")
    private_mac = workflow_path == PRIVATE_WORKFLOW
    labels = private_runner_labels(env) if private_mac else hosted_runner_labels(env)
    workflow = PRIVATE_WORKFLOW if private_mac else WORKFLOW
    event = env.get("GITHUB_EVENT_NAME")
    repo = env.get("GITHUB_REPOSITORY", "")
    branch = env.get("EG_DEFAULT_BRANCH", "")
    tested, pin = env.get("GITHUB_SHA", ""), env.get("EG_ROUTER_SHA", "")
    accepted_main = event in ("push", "workflow_dispatch")
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo)
            or not branch or not all(SHA.fullmatch(v) for v in (tested, pin))):
        raise HostedError("V2_HOST_INVALID_COMMIT_IDENTITY")
    if (env.get("EG_WORKFLOW_REPO") != REPOSITORY
            or workflow_path != workflow
            or env.get("EG_WORKFLOW_REF") != REPOSITORY + "/" + workflow + "@" + pin):
        raise HostedError("V2_HOST_REQUIRES_PINNED_WORKFLOW")
    run_id, attempt = env.get("GITHUB_RUN_ID", ""), env.get("GITHUB_RUN_ATTEMPT", "")
    if not all(re.fullmatch(r"[1-9][0-9]{0,19}", v) for v in (run_id, attempt)):
        raise HostedError("V2_HOST_INVALID_RUN_IDENTITY")
    ref = "refs/remotes/origin/" + branch
    git(project, "check-ref-format", ref, env=child)
    if git(project, "rev-parse", "HEAD", env=child) != tested:
        raise HostedError("V2_HOST_TESTED_COMMIT_MISMATCH")
    accepted = git(project, "rev-parse", "--verify", ref + "^{commit}", env=child)
    requested = env.get("EG_STAGE", "auto")
    focused = env.get("EG_FOCUSED_TEST", "")
    comparison = env.get("EG_COMPARISON_BASE", "")
    if accepted_main:
        # Hosted execution is disposable; private Mac admission stays unchanged.
        # A branch, tag, stale main run or fork may not become accepted main.
        if ((private_mac and not (repo == MAIN_EXECUTION_REPO
                                  or (repo in (VWL_REPO, GIFT_REPO, LIBRETV_REPO) and event == "workflow_dispatch")))
                or env.get("GITHUB_REF") != "refs/heads/" + branch or accepted != tested):
            raise HostedError("V2_HOST_ACCEPTED_MAIN_CONTEXT_DENIED")
        head_repo, head = repo, tested
        if event == "push":
            if requested != "auto" or focused or comparison:
                raise HostedError("V2_HOST_PUSH_REJECTS_MANUAL_INPUTS")
            stage, base = "milestone", env.get("EG_EVENT_BEFORE", "")
        else:
            stage, base = requested, comparison
            if stage not in ("none", "focused", "milestone", "ready", "release"):
                raise HostedError("V2_HOST_INVALID_MANUAL_STAGE")
        if (stage == "focused") != bool(focused):
            raise HostedError("V2_HOST_INVALID_FOCUSED_TARGET")
        if stage in ("ready", "milestone"):
            if not SHA.fullmatch(base) or base == "0"*40:
                raise HostedError("V2_HOST_INVALID_COMPARISON_BASE")
            if git(project, "merge-base", "--all", base, tested, env=child) != base:
                raise HostedError("V2_HOST_COMPARISON_NOT_ANCESTOR")
        else:
            if base:
                raise HostedError("V2_HOST_EXPLICIT_SCOPE_REJECTS_COMPARISON")
            base = tested
    else:
        if (event != "pull_request" or env.get("EG_PR_DRAFT") != "false"
                or requested != "auto" or focused or comparison):
            raise HostedError("V2_HOST_REQUIRES_HOSTED_READY_PR")
        head_repo = env.get("EG_HEAD_REPO", "")
        base, head = env.get("EG_BASE_SHA", ""), env.get("EG_HEAD_SHA", "")
        stage = "ready"
        if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", head_repo)
                or env.get("EG_BASE_REPO") != repo or env.get("EG_BASE_REF") != branch
                or not all(SHA.fullmatch(v) for v in (base, head))):
            raise HostedError("V2_HOST_REPOSITORY_OR_BRANCH_MISMATCH")
        if (accepted != base or git(project, "rev-list", "--parents", "-n", "1", tested,
                                   env=child).split() != [tested, base, head]):
            raise HostedError("V2_HOST_TESTED_COMMIT_MISMATCH")
    governance_check(governance, pin, child)
    return {"repository": repo, "head_repository": head_repo,
            "source_trust": "internal" if head_repo == repo else "fork",
            "default_branch": branch, "base": base, "pr_head": head,
            "tested_merge": tested, "governance_sha": pin, "run_id": run_id,
            "run_attempt": attempt, "runner_labels": labels, "catalog_path": CATALOG,
            "execution_profile": "PRIVATE_MAC" if private_mac else "HOSTED",
            "event": event, "accepted_main": accepted_main, "config_ref": accepted,
            "stage": stage, "focused_test": focused}


def governance_check(governance, pin, child):
    if (git(governance, "rev-parse", "--show-toplevel", env=child) != str(governance)
            or git(governance, "rev-parse", "HEAD", env=child) != pin
            or any(not entry.startswith("H ") for entry in
                   git(governance, "ls-files", "-v", "-z", env=child).split("\0") if entry)
            or git(governance, "-c", "core.fileMode=true", "status", "--porcelain=v1", "-z",
                   "--untracked-files=all", "--ignored", "--ignore-submodules=none", env=child)):
        raise HostedError("V2_HOST_GOVERNANCE_CHECKOUT_MISMATCH")


def command_json(argv, child):
    proc = subprocess.run(argv, env=child, stdout=subprocess.PIPE, check=False)
    if len(proc.stdout) > MAX_RECEIPT_BYTES:
        raise HostedError("V2_HOST_RECEIPT_TOO_LARGE")
    try:
        value = json.loads(proc.stdout)
    except (ValueError, UnicodeError) as exc:
        raise HostedError("V2_HOST_RECEIPT_UNAVAILABLE") from exc
    if not isinstance(value, dict):
        raise HostedError("V2_HOST_RECEIPT_INVALID")
    return proc.returncode, value


def reviewed_catalog_digest(env, identity):
    """A repository-admin review is bound to the exact base and PR head.

    The declaration is not a signature or independent reviewer attestation.
    Unrelated or stale declarations never authorize a changed catalog.
    """
    raw = env.get("EG_V2_CATALOG_REVIEW", "")
    if not raw:
        return None
    fields = raw.split(":")
    if (len(fields) not in (3, 8, 9) or (len(fields) == 9 and fields[3] != "retirement")
            or not SHA.fullmatch(fields[0])
            or not SHA.fullmatch(fields[1]) or not DIGEST.fullmatch(fields[2])):
        raise HostedError("V2_HOST_INVALID_CATALOG_REVIEW_DECLARATION")
    if fields[:2] != [identity["base"], identity["pr_head"]]:
        return None
    return fields[2]


def run_hosted(env, project, governance):
    if (project == governance or project.is_relative_to(governance)
            or governance.is_relative_to(project)):
        raise HostedError("V2_HOST_REQUIRES_SEPARATE_CHECKOUTS")
    child = isolated_environment(env)
    identity = host_identity(env, project, governance, child)
    labels = identity["runner_labels"]
    allow_hosted_candidate = (identity["execution_profile"] == "HOSTED"
                              and identity["source_trust"] == "internal"
                              and not identity["accepted_main"])
    reviewed = (reviewed_catalog_digest(env, identity)
                if identity["source_trust"] == "internal" and not identity["accepted_main"] else None)
    review_fields = env.get("EG_V2_CATALOG_REVIEW", "").split(":") if reviewed else []
    onboarding = ":".join(review_fields[3:]) if len(review_fields) == 8 else None
    retirement = ":".join(review_fields[4:]) if len(review_fields) == 9 else None
    path = governance / "skills/ci-governance/scripts/ci-router.py"
    if not path.is_file() or path.is_symlink():
        raise HostedError("V2_HOST_ROUTER_UNAVAILABLE")
    spec = importlib.util.spec_from_file_location("eg_v2_hosted_router", path)
    router = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(router)
    entry = [sys.executable, "-I", "-B", str(path)]
    common = ["--repo-root", str(project), "--trusted-ref", "auto",
              "--default-branch", identity["default_branch"],
              "--head", identity["tested_merge"], "--stage", identity["stage"], "--config-path", CATALOG]
    if allow_hosted_candidate:
        common.append("--allow-hosted-candidate-catalog")
    if identity["accepted_main"]:
        common.append("--accepted-main")
        if identity["stage"] in ("ready", "milestone"):
            common.extend(["--base", identity["base"]])
        if identity["stage"] == "focused":
            common.extend(["--focused-test", identity["focused_test"]])
    else:
        common.extend(["--base", identity["base"]])
    if identity["source_trust"] == "fork":
        common.extend(["--source-trust", "fork"])
    review_inert = {}
    if reviewed is not None:
        common.extend(["--reviewed-catalog-sha256", reviewed])
        if onboarding is not None:
            common.extend(["--reviewed-onboarding-evidence", onboarding])
        if retirement is not None:
            common.extend(["--reviewed-retirement-evidence", retirement])
        if identity["execution_profile"] == "PRIVATE_MAC" and identity["repository"] == VWL_REPO:
            review_inert = router._verify_inert_gitlinks(project, {"base": identity["base"],
                "head": identity["tested_merge"]}, list(VWL_INERT_PINS))
            if review_inert != VWL_INERT_PINS:
                raise HostedError("V2_HOST_VWL_INERT_GITLINK_PIN_MISMATCH")
            for link in review_inert:
                common.extend(["--allow-inert-gitlink", link])
    rc, plan = command_json(entry + ["accepted-plan"] + common, child)
    digest = plan.get("plan_sha256")
    if identity["source_trust"] == "fork":
        # A read-only plan from the pinned router is evidence, never an
        # execution receipt. No candidate lane is launched in this branch.
        if (rc or plan.get("contract") != router.ACCEPTED_V2_PLAN
                or plan.get("source_trust") != "fork"
                or plan.get("base") != identity["base"]
                or plan.get("head") != identity["tested_merge"]
                or plan.get("config_ref") != identity["base"]
                or plan.get("config_path") != CATALOG
                or plan.get("execution_allowed") is not False
                or not router.accepted_plan_digest_valid(plan)):
            raise HostedError("V2_HOST_FORK_PLAN_INVALID")
        governance_check(governance, identity["governance_sha"], child)
        return {"contract": "EG_CI_HOSTED_FORK_PLAN_V2", "host_context": identity,
                "plan": plan, "plan_sha256": digest, "execution_status": "FORK_PLAN_ONLY",
                "execution_allowed": False, "command_receipt": None,
                "governance_postcheck": True, "merge_readiness": "UNVERIFIED",
                "review_required": True, "sandbox_provided": False}, 3
    candidate_exec = allow_hosted_candidate and "candidate_catalog_execution" in plan
    expected_config_ref = identity["tested_merge"] if candidate_exec else identity["config_ref"]
    if (rc or plan.get("contract") != router.ACCEPTED_V2_PLAN
            or plan.get("base") != identity["base"] or plan.get("head") != identity["tested_merge"]
            or plan.get("config_ref") != expected_config_ref or plan.get("config_path") != CATALOG
            or ("candidate_catalog_execution" in plan and not allow_hosted_candidate)
            or plan.get("config_source") != ("HOSTED_INTERNAL_CANDIDATE_CATALOG" if candidate_exec
                                               else "HOST_SELECTED_LOCAL_DEFAULT_REF")
            or plan.get("accepted_ref") != "refs/remotes/origin/" + identity["default_branch"]
            or plan.get("source_trust") != "internal"
            or plan.get("stage") != identity["stage"] or plan.get("mapping_issues") != []
            or bool(plan.get("accepted_main")) != identity["accepted_main"]
            or plan.get("focused_test", "") != identity["focused_test"]
            or not router.accepted_plan_digest_valid(plan)
            or plan.get("plan_status") not in ("READY_FOR_HOST_REVIEW", "NO_SELECTED_LANES")
            or not isinstance(plan.get("lane_specs"), list)
            or any(not isinstance(lane, dict) or sorted(lane.get("runner", [])) != sorted(labels)
                   for lane in plan["lane_specs"])):
        raise HostedError("V2_HOST_ACCEPTED_PLAN_BLOCKED")
    flags = ["--expect-plan-sha256", digest, "--collect-junit"]
    inert_pins = {}
    if identity["execution_profile"] == "PRIVATE_MAC" and identity["repository"] == VWL_REPO:
        inert_pins = router._verify_inert_gitlinks(project, plan, list(VWL_INERT_PINS))
        if inert_pins != VWL_INERT_PINS:
            raise HostedError("V2_HOST_VWL_INERT_GITLINK_PIN_MISMATCH")
        for path in inert_pins:
            if path not in review_inert:
                flags.extend(["--allow-inert-gitlink", path])
    for label in labels:
        flags.extend(["--runner-label", label])
    # One disposable environment root for the selected execution, never a cross-run cache.
    with tempfile.TemporaryDirectory(prefix="eg-dependencies-") as directory:
        dependency_root = Path(directory).resolve()
        if dependency_root.is_relative_to(project) or dependency_root.is_relative_to(governance):
            raise HostedError("V2_HOST_DEPENDENCY_ROOT_INSIDE_CHECKOUT")
        run_env = dict(child, EG_CI_DEPENDENCY_ROOT=str(dependency_root),
                       EG_CI_ACCEPTED_BASE=identity["config_ref"])
        rc, receipt = command_json(entry + ["accepted-run"] + common + flags, run_env)
    consistent = rc == 0 and router.validate_accepted_v2_receipt(
        plan, receipt, labels, reviewed_catalog_sha256=reviewed,
        reviewed_onboarding_evidence=onboarding, reviewed_retirement_evidence=retirement,
        allow_hosted_candidate_catalog=allow_hosted_candidate)
    if inert_pins:
        consistent = consistent and receipt.get("host_declared_inert_gitlinks") == inert_pins
    try:
        governance_check(governance, identity["governance_sha"], child)
        postcheck = True
    except (HostedError, OSError, subprocess.CalledProcessError):
        postcheck = False
    result = {"contract": ("EG_CI_PRIVATE_MAC_EXECUTION_V2" if identity["execution_profile"] == "PRIVATE_MAC"
                           else "EG_CI_HOSTED_EXECUTION_V2"), "host_context": identity,
              "plan_sha256": digest, "command_receipt": receipt,
              "catalog_review_source": ("HOSTED_INTERNAL_CANDIDATE" if candidate_exec else
                                        "REPOSITORY_VARIABLE_DECLARATION" if reviewed is not None else "NONE"),
              "command_exit_code": rc, "receipt_consistent": consistent,
              "governance_postcheck": postcheck,
              "execution_status": ("COMMANDS_REPORTED" if plan["selected_lane_ids"] else "NO_SELECTED_LANES")
                  if consistent and postcheck else "FAILED_OR_INCONSISTENT",
              "host_context_origin": "WORKFLOW_DECLARED_AND_GIT_RECONCILED",
              "independent_provenance_verified": False, "sandbox_provided": False,
              "merge_readiness": "UNVERIFIED", "review_required": True}
    return result, 0 if consistent and postcheck else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--governance", type=Path, required=True)
    args = parser.parse_args()
    try:
        if not sys.flags.isolated or not sys.dont_write_bytecode:
            raise HostedError("V2_HOST_REQUIRES_ISOLATED_PYTHON_NO_BYTECODE")
        project, governance = args.project.resolve(strict=True), args.governance.resolve(strict=True)
        if governance != Path(__file__).resolve().parents[3]:
            raise HostedError("V2_HOST_REQUIRES_OWN_GOVERNANCE_CHECKOUT")
        result, rc = run_hosted(os.environ, project, governance)
        print(json.dumps(result, sort_keys=True))
        return rc
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print("EG_V2_HOSTED_EXECUTION_FAILED: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
