#!/usr/bin/env python3
"""Static checks for the formal Governance V2 catalog; no legacy plan dependency."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check(root):
    def read_json(path):
        return json.loads((root / path).read_text(encoding="utf-8"))

    workflows = sorted(p.name for p in (root / ".github/workflows").glob("*.yml"))
    require(workflows == ["ci-macos-pilot.yml", "ci-v2-private-macos.yml", "ci-v2-reusable.yml",
                          "governance-contract-checks.yml"],
            "V2_SELF_WORKFLOW_INVENTORY")
    require(not (root / ".github/ci-capabilities.json").exists(), "V2_SELF_LEGACY_CATALOG_PRESENT")
    require(read_json("plugin.json").get("name") == "engineering-governance", "V2_SELF_MANIFEST")
    read_json(".agents/plugins/marketplace.json")
    policy = read_json("skills/engineering-workflow/assets/control-policy.json")
    require(policy.get("contract") == "CONTROL_POLICY_V2"
            and policy.get("require_host_authority_for_writes") is True
            and policy.get("unattended_grants") == "NOT_PROVIDED_BY_PLUGIN"
            and policy.get("issue_role") == "OPTIONAL_PLANNING_AND_CROSS_CONTEXT_EVIDENCE",
            "V2_SELF_HOST_POLICY")
    require((root / "rules/AGENTS.md").is_file()
            and (root / ".github/ISSUE_TEMPLATE/task-plan.md").is_file()
            and not (root / ".github/ISSUE_TEMPLATE/execution-spec.yml").exists(),
            "V2_SELF_SOURCE_CONTRACT")
    # Compile tracked Python source in memory; no bytecode or cache changes.
    raw = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z"])
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        name = entry.decode("utf-8", "strict")
        if name.endswith(".py"):
            path = root / name
            require(path.is_file() and not path.is_symlink(), "V2_SELF_NONREGULAR_PYTHON")
            compile(path.read_bytes(), name, "exec")
    subprocess.run([sys.executable, "-I", "-B",
                    str(root / "skills/ci-governance/scripts/ci-router.py"),
                    "check-v2-catalog", "--repo-root", str(root),
                    "--config-path", ".github/ci-capabilities-v2.json"], check=True)
    print("V2_SELF_STATIC_CHECK_PASS")


def main():
    try:
        check(Path(__file__).resolve().parents[1])
        return 0
    except (ValueError, OSError, SyntaxError, subprocess.CalledProcessError) as exc:
        print("V2_SELF_STATIC_CHECK_FAILED: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
