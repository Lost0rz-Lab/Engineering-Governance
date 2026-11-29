#!/usr/bin/env python3
"""Fail-closed authorization for the first-party, manual Governance Mac pilot.

Run only on the GitHub-hosted control job of the allowlisted workflow. This
is a pilot-specific contract, not an authorization service for arbitrary PRs.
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


def authorize(env, event):
    """Authorize only an explicit first-attempt owner dispatch of exact main SHA."""
    checks = {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_REPOSITORY_ID": REPO_ID,
        "GITHUB_REF": REF,
        "GITHUB_WORKFLOW_REF": WORKFLOW_REF,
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
    if (not isinstance(repository, dict) or repository.get("full_name") != REPO
            or type(repository.get("id")) is not int
            or str(repository["id"]) != REPO_ID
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


def main():
    try:
        payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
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
