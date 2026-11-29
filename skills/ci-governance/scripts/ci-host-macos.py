#!/usr/bin/env python3
"""Explicit macOS ARM64 V2 pilot; no GitHub Ready authority."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile


class HostError(ValueError):
    pass


def disjoint(left, right):
    return not left.is_relative_to(right) and not right.is_relative_to(left)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode("ascii")).hexdigest()


def runtime_preflight(project, governance, runner_temp, labels):
    """Check observed runtime facts; pool labels remain host declarations."""
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise HostError("MAC_HOST_REQUIRES_NATIVE_ARM64_DARWIN")
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise HostError("MAC_HOST_REQUIRES_ISOLATED_PYTHON_NO_BYTECODE")
    if (len(labels) != 4 or len(set(labels)) != 4
            or not {"self-hosted", "macOS", "ARM64"} <= set(labels)
            or any(not re.fullmatch(r"[A-Za-z0-9_.:-]{1,90}", x) for x in labels)):
        raise HostError("MAC_HOST_INVALID_DECLARED_LABELS")
    if (not disjoint(project, governance) or not disjoint(runner_temp, project)
            or not disjoint(runner_temp, governance)
            or not runner_temp.is_dir() or runner_temp.stat().st_uid != os.getuid()):
        raise HostError("MAC_HOST_REQUIRES_SEPARATE_OWNED_TEMP")
    prefix = Path(sys.prefix).resolve()
    if (prefix == Path(sys.base_prefix).resolve() or prefix == runner_temp
            or not prefix.is_relative_to(runner_temp)
            or Path(sys.executable).absolute().parent.resolve() != (prefix / "bin").resolve()):
        raise HostError("MAC_HOST_REQUIRES_EXTERNAL_TEMP_VENV")
    cfg = prefix / "pyvenv.cfg"
    if not cfg.is_file() or cfg.is_symlink() or cfg.stat().st_size > 16384:
        raise HostError("MAC_HOST_INVALID_VENV_CONFIG")
    system_site = [line.split("=", 1)[1].strip().lower()
                   for line in cfg.read_text(encoding="utf-8").splitlines()
                   if "=" in line and line.split("=", 1)[0].strip().lower() == "include-system-site-packages"]
    if system_site != ["false"]:
        raise HostError("MAC_HOST_SYSTEM_SITE_PACKAGES_REFUSED")
    try:
        dist = importlib.metadata.distribution("pytest")
    except importlib.metadata.PackageNotFoundError as exc:
        raise HostError("MAC_HOST_REQUIRES_PYTEST") from exc
    if (not re.fullmatch(r"(?:8|9)\.[0-9]+(?:\.[0-9]+)?", dist.version)
            or not Path(dist.locate_file("")).resolve().is_relative_to(prefix)):
        raise HostError("MAC_HOST_UNSUPPORTED_PYTEST_ENVIRONMENT")
    return {"os": "macOS", "arch": "ARM64", "python": platform.python_version(),
            "pytest": dist.version, "external_venv": True,
            "runner_labels": sorted(labels), "runner_identity_verified": False}


def child_environment(env, project, governance, scratch):
    # Host-owned PATH only; reject relative entries or checkout-local programs.
    paths = env.get("PATH", "").split(os.pathsep)
    if any(not p or not Path(p).is_absolute()
           or not disjoint(Path(p).resolve(), project)
           or not disjoint(Path(p).resolve(), governance) for p in paths):
        raise HostError("MAC_HOST_UNSAFE_PATH")
    result = {k: env[k] for k in ("HOME", "LANG", "LC_ALL", "TZ") if k in env}
    result.update(PATH=os.pathsep.join([str(Path(sys.prefix) / "bin"), *paths]),
                  TMPDIR=str(scratch), TMP=str(scratch), TEMP=str(scratch),
                  CI="true", GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")
    return result


def load_module(path, name):
    if path.is_symlink() or not path.is_file():
        raise HostError("MAC_HOST_CONTROL_FILE_UNAVAILABLE")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def governance_checkout(governance, pin, env):
    def git(*argv):
        return subprocess.check_output(["git", "-C", str(governance), *argv], env=env,
                                       stderr=subprocess.PIPE, text=True).strip()
    if (git("rev-parse", "--show-toplevel") != str(governance)
            or git("rev-parse", "HEAD") != pin
            or git("-c", "core.fileMode=true", "status", "--porcelain=v1",
                   "--untracked-files=all", "--ignored", "--ignore-submodules=none")
            or any(not line.startswith("H ") for line in git("ls-files", "-v").splitlines())):
        raise HostError("MAC_HOST_GOVERNANCE_CHECKOUT_MISMATCH")


ACCEPTED_CATALOG_PATHS = (".github/ci-capabilities.json",
                          ".github/ci-capabilities-v2.preview.json")


def run_pilot(args, project, governance, runtime, env):
    if args.config_path not in ACCEPTED_CATALOG_PATHS:
        raise HostError("MAC_HOST_UNAPPROVED_CATALOG_PATH")
    governance_checkout(governance, args.governance_sha, env)
    control = governance / "skills/ci-governance/scripts"
    router = load_module(control / "ci-router.py", "eg_mac_router")
    host = load_module(control / "ci-host-shadow.py", "eg_mac_receipt")
    common = ["--repo-root", str(project), "--trusted-ref", "auto",
              "--default-branch", args.default_branch, "--base", args.base,
              "--head", args.head, "--stage", args.stage,
              "--config-path", args.config_path]
    entry = [sys.executable, "-I", "-B", str(control / "ci-router.py")]
    rc, plan = host.command_json(entry + ["accepted-plan"] + common, env)
    if (rc or plan.get("contract") != router.ACCEPTED_V2_PLAN
            or plan.get("base") != args.base or plan.get("head") != args.head
            or plan.get("config_ref") != args.base
            or plan.get("accepted_ref") != "refs/remotes/origin/" + args.default_branch
            or plan.get("config_path") != args.config_path
            or plan.get("stage") != args.stage
            or plan.get("plan_status") not in ("READY_FOR_HOST_REVIEW", "NO_SELECTED_LANES")
            or plan.get("pruned_lane_ids") != []
            or plan.get("plan_sha256") != digest({k: v for k, v in plan.items() if k != "plan_sha256"})):
        raise HostError("MAC_HOST_PLAN_BLOCKED")
    if any(sorted(lane["runner"]) != runtime["runner_labels"] for lane in plan["lane_specs"]):
        raise HostError("MAC_HOST_PLAN_LABEL_MISMATCH")
    router._verify_accepted_checkout(project, plan, args.allow_inert_gitlink)
    expected = None
    policy_flags = []
    if args.policy_digest or args.policy_adapter_digest or args.policy_condition:
        if not args.policy_digest or not args.policy_adapter_digest:
            raise HostError("MAC_HOST_POLICY_REQUIRES_BOTH_DIGESTS")
        review = router._load_skip_policy_review(project, plan, args.policy_digest, args.policy_condition)
        router._policy_lane_recipe(project, plan, review, args.policy_adapter_digest)
        expected = {"lane_id": review["policy"]["lane_id"], "accepted_ref": plan["base"],
                    "accepted_policy_blob_sha256": review["blob_sha256"],
                    "policy_sha256": digest(review["policy"]),
                    "host_conditions_sha256": digest(review["conditions"]),
                    "adapter_bundle_sha256": args.policy_adapter_digest}
        policy_flags = ["--allow-policy-skips", "--skip-policy-preview-digest", args.policy_digest,
                        "--skip-policy-adapter-digest", args.policy_adapter_digest]
        for condition in args.policy_condition:
            policy_flags.extend(["--skip-policy-condition", condition])
    result = {"contract": "EG_CI_MACOS_PILOT_V1", "host_context": runtime,
              "governance_sha": args.governance_sha, "plan": plan,
              "policy_expected": expected, "host_context_origin": "LOCAL_RUNTIME_AND_DECLARED_LABELS",
              "policy_conditions_verified": False, "independent_provenance_verified": False,
              "merge_readiness": "UNVERIFIED", "review_required": True}
    # Bind execution to the reviewed host context, not just the lane plan.
    # Exclude the per-invocation scratch path so a later invocation can match.
    binding = {"contract": "EG_CI_MACOS_PILOT_BINDING_V1",
               "plan_sha256": plan["plan_sha256"], "governance_sha": args.governance_sha,
               "project": str(project), "governance": str(governance),
               "runtime": runtime, "venv": str(Path(sys.prefix).resolve()),
               "interpreter": str(Path(sys.executable).absolute()),
               "environment": {k: v for k, v in env.items() if k not in ("TMPDIR", "TMP", "TEMP")},
               "policy_expected": expected, "inert_gitlinks": sorted(args.allow_inert_gitlink)}
    result["pilot_sha256"] = digest(binding)
    result["pilot_binding"] = binding
    if not args.execute:
        return dict(result, pilot_status="PLAN_REVIEW_ONLY"), 0
    if args.expect_plan_sha256 != plan["plan_sha256"]:
        raise HostError("MAC_HOST_REQUIRES_REVIEWED_PLAN_DIGEST")
    if args.expect_pilot_sha256 != result["pilot_sha256"]:
        raise HostError("MAC_HOST_REQUIRES_REVIEWED_PILOT_DIGEST")
    flags = ["--expect-plan-sha256", args.expect_plan_sha256, "--collect-junit"]
    for label in runtime["runner_labels"]:
        flags.extend(["--runner-label", label])
    for path in args.allow_inert_gitlink:
        flags.extend(["--allow-inert-gitlink", path])
    rc, receipt = host.command_json(entry + ["accepted-run"] + common + flags + policy_flags, env)
    same_plan = (receipt.get("contract") == router.ACCEPTED_V2_RUN
                 and all(receipt.get(k) == plan.get(k) for k in
                         ("base", "head", "config_ref", "config_sha256", "plan_sha256",
                          "accepted_ref", "stage", "selected_lane_ids"))
                 and receipt.get("runner_labels") == runtime["runner_labels"]
                 and receipt.get("merge_readiness") == "UNVERIFIED")
    consistent = (same_plan and rc == 0
                  and host.successful_receipt_consistent(plan, receipt, policy_expected=expected))
    try:
        governance_checkout(governance, args.governance_sha, env)
        postcheck = True
    except (HostError, OSError, subprocess.CalledProcessError):
        postcheck = False
    result.update(command_receipt=receipt, command_exit_code=rc, governance_postcheck=postcheck,
                  receipt_consistent=consistent,
                  pilot_status="COMMANDS_REPORTED" if consistent and postcheck and plan["selected_lane_ids"]
                  else "NO_SELECTED_LANES" if consistent and postcheck
                  else "FAILED_OR_INCONSISTENT")
    return result, 0 if consistent and postcheck else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--runner-temp", type=Path, required=True)
    parser.add_argument("--governance-sha", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--default-branch", required=True)
    parser.add_argument("--config-path", choices=ACCEPTED_CATALOG_PATHS,
                        default=ACCEPTED_CATALOG_PATHS[0],
                        help="Explicit host-selected committed V2 catalog (never candidate-controlled)")
    parser.add_argument("--runner-label", action="append", required=True)
    parser.add_argument("--stage", choices=("ready", "milestone"), default="ready")
    parser.add_argument("--allow-inert-gitlink", action="append", default=[])
    parser.add_argument("--policy-digest", default="")
    parser.add_argument("--policy-adapter-digest", default="")
    parser.add_argument("--policy-condition", action="append", default=[])
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--expect-plan-sha256", default="")
    parser.add_argument("--expect-pilot-sha256", default="")
    args = parser.parse_args()
    try:
        if not all(re.fullmatch(r"[0-9a-f]{40}", x) for x in
                   (args.governance_sha, args.base, args.head)):
            raise HostError("MAC_HOST_REQUIRES_EXACT_COMMIT_SHAS")
        if (args.execute and not all(re.fullmatch(r"[0-9a-f]{64}", x) for x in
                                     (args.expect_plan_sha256, args.expect_pilot_sha256))
                or not args.execute and (args.expect_plan_sha256 or args.expect_pilot_sha256)):
            raise HostError("MAC_HOST_REQUIRES_EXPLICIT_REVIEWED_EXECUTION")
        project = args.project.resolve(strict=True)
        governance = Path(__file__).resolve().parents[3]
        temp = args.runner_temp.resolve(strict=True)
        runtime = runtime_preflight(project, governance, temp, args.runner_label)
        with tempfile.TemporaryDirectory(prefix="eg-mac-pilot-", dir=temp) as directory:
            env = child_environment(os.environ, project, governance, Path(directory))
            # Router helper calls use the same narrow host environment as child
            # commands. This is a dedicated CLI process, not a shared runtime.
            os.environ.clear()
            os.environ.update(env)
            tempfile.tempdir = directory
            result, rc = run_pilot(args, project, governance, runtime, env)
        print(json.dumps(result, sort_keys=True))
        return rc
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print("EG_MAC_HOST_FAILED: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
