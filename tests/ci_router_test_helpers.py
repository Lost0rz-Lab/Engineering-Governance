"""Portable CI router tests: Swift, Node, Python, source identity and runner scope."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/ci-governance/scripts/ci-router.py"
spec = importlib.util.spec_from_file_location("eg_ci_router", SCRIPT)
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)


def catalog():
    return {
        "contract": "EG_CI_CAPABILITIES_V1",
        "documentation_paths": ["docs/**", "README.md"],
        "fallback_tests": ["smoke"],
        "tests": [
            {"id": "swift-unit", "tier": "V1",
             "paths": ["remote-orbit/Sources/**", "remote-orbit/Tests/**"],
             "runner": ["self-hosted", "macOS", "ARM64", "remoteorbit"],
             "cwd": "remote-orbit", "command": ["swift", "test", "--filter", "Keys"],
             "timeout_minutes": 25},
            {"id": "node-unit", "tier": "V2",
             "paths": ["apps/web/**", "packages/shared/**"],
             "runner": ["ubuntu-latest"], "command": ["npm", "run", "test:web"],
             "setup": [["npm", "ci"]]},
            {"id": "python-unit", "tier": "V2",
             "paths": ["backend/**"],
             "runner": ["ubuntu-latest"],
             "command": ["python3", "-m", "pytest", "backend/tests", "-q"]},
            {"id": "smoke", "tier": "V3", "paths": ["scripts/ci/**"],
             "runner": ["ubuntu-latest"], "command": ["python3", "-m", "compileall", "backend"]}
        ]
    }





def accepted_plan_catalog(mode="lightweight"):
    cfg = {"contract": ci.PREVIEW_CONTRACT, "mode": mode,
           "documentation_paths": ["docs/**"]}
    if mode == "lightweight":
        cfg["adapter"] = "python-pytest"
    else:
        cfg["domains"] = [{"id": "worker", "paths": ["src/**"]}]

    def lane(lid, tier, scope, paths, **extra):
        row = {"id": lid, "tier": tier, "scope": scope, "paths": paths,
               "runner": ["ubuntu-latest"], "command": ["echo", lid], **extra}
        if mode == "domain" and scope == "module":
            row["domains"] = ["worker"]
        return row

    cfg["tests"] = [
        lane("lint", "V0", "affected", ["src/**"]),
        lane("unit", "V1", "module", ["src/**"], requires=["lint"]),
        lane("integration", "V2", "module", ["src/**"], requires=["lint"], supersedes=["unit"]),
        lane("full", "V3", "full", []),
    ]
    return cfg
