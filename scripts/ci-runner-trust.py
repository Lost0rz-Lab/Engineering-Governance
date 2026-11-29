#!/usr/bin/env python3
"""Central first-party manual-dispatch trust contract.

The accepted Governance pilot is the only executable target. A VWL shadow
profile checks identity without issuing any runner authorization. The
GitHub runner-group policy remains the external enforcement boundary.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

REPO = "Lost0rz-Lab/Engineering-Governance"
REPO_ID = "1407289329"
OWNER = "Lost0rz"
OWNER_ID = "123608299"
REF = "refs/heads/main"
WORKFLOW_REF = REPO + "/.github/workflows/ci-macos-pilot.yml@" + REF


# These identities belong to the reviewed Governance source, never to
# workflow inputs, candidate files, repository variables, or caller commands.
# A new executable profile requires a separate reviewed migration.
_TARGETS = {
    REPO_ID: (REPO, WORKFLOW_REF, "pilot"),
    "1456302039": (
        "Lost0rz-Lab/VideoWorkflowLab",
        "Lost0rz-Lab/VideoWorkflowLab/.github/workflows/vwl-runner-trust-shadow.yml@" + REF,
        "shadow",
    ),
}


def _validate_dispatch(env, event, *, mode):
    """Validate direct first-attempt dispatch; no PR or caller-selected target."""
    repo_id = env.get("GITHUB_REPOSITORY_ID")
    target = _TARGETS.get(repo_id)
    if target is None or target[2] != mode:
        raise ValueError("TRUST_TARGET_NOT_ENABLED")
    repo, workflow_ref, _ = target
    checks = {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REPOSITORY": repo,
        "GITHUB_REPOSITORY_ID": repo_id,
        "GITHUB_REF": REF,
        "GITHUB_WORKFLOW_REF": workflow_ref,
        "GITHUB_ACTOR": OWNER,
        "GITHUB_ACTOR_ID": OWNER_ID,
        "GITHUB_TRIGGERING_ACTOR": OWNER,
        "GITHUB_RUN_ATTEMPT": "1",
    }
    for key, value in checks.items():
        if env.get(key) != value:
            raise ValueError("TRUST_CONTEXT_MISMATCH:" + key)
    sha = env.get("GITHUB_SHA", "")
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or env.get("GITHUB_WORKFLOW_SHA") != sha:
        raise ValueError("TRUST_SHA_MISMATCH")
    if not isinstance(event, dict):
        raise ValueError("TRUST_EVENT_INVALID")
    repository = event.get("repository")
    sender = event.get("sender")
    inputs = event.get("inputs")
    if (not isinstance(repository, dict) or repository.get("full_name") != repo
            or type(repository.get("id")) is not int
            or str(repository["id"]) != repo_id
            or repository.get("default_branch") != "main"):
        raise ValueError("TRUST_EVENT_REPOSITORY_MISMATCH")
    if (not isinstance(sender, dict) or sender.get("login") != OWNER
            or type(sender.get("id")) is not int or str(sender["id"]) != OWNER_ID):
        raise ValueError("TRUST_EVENT_SENDER_MISMATCH")
    if event.get("ref") not in ("main", REF):
        raise ValueError("TRUST_EVENT_REF_MISMATCH")
    if not isinstance(inputs, dict) or inputs.get("expected_sha") != sha:
        raise ValueError("TRUST_EXPLICIT_SHA_REQUIRED")
    return sha


def authorize(env, event):
    """Only the existing Governance pilot can emit executable SHA authority."""
    return _validate_dispatch(env, event, mode="pilot")


def check_shadow(env, event):
    """Check identity only; never return a SHA or execution authority."""
    _validate_dispatch(env, event, mode="shadow")


def main():
    try:
        payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        args = sys.argv[1:]
        if args == ["--shadow"]:
            check_shadow(os.environ, payload)
            print("EG_RUNNER_TRUST_SHADOW_PASS / EXECUTION_NOT_AUTHORIZED")
            return 0
        if args:
            raise ValueError("TRUST_MODE_INVALID")
        sha = authorize(os.environ, payload)
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
            stream.write("authorized_sha=" + sha + "\n")
        print("EG_RUNNER_TRUST_AUTHORIZED sha=" + sha)
        return 0
    except (OSError, KeyError, ValueError) as exc:
        print("EG_RUNNER_TRUST_DENIED: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
