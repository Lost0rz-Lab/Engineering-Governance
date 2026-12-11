#!/usr/bin/env python3
"""Reuse a Python dependency environment inside one accepted hosted execution.

The selected Domain and command remain in the accepted catalog. The consumer
script owns test composition and must emit actual native JUnit.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args],
                                   text=True).strip()


def tracked_file(root, relative):
    root = Path(root).resolve(strict=True)
    require(re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", relative)
            and all(part not in (".", "..") for part in relative.split("/")),
            "regular relative path required")
    path = root / relative
    require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root)
            and git(root, "ls-files", "--", relative) == relative,
            "regular tracked file required")
    return path


def prepare_environment(directory, requirements, env):
    # Version ranges are resolved once per execution, never reused across runs.
    raw = requirements.read_bytes()
    require(len(raw) <= 128000, "requirements too large")
    for line in raw.decode("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # First adapter supports ordinary package requirements only, not
        # recursive includes, editable installs or local/direct URL packages.
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:\[[A-Za-z0-9_,.-]+\])?"
                             r"(?:[<>=!~][A-Za-z0-9_.*+<>=!~,-]+)?", line),
                "unsupported requirement: " + line[:120])
    key = hashlib.sha256(sys.version.encode() + b"\0" + sys.executable.encode() + b"\0" + raw).hexdigest()
    slot = directory / key
    python = slot / "venv/bin/python"
    marker = slot / "ready"
    if slot.exists():
        require(not slot.is_symlink() and marker.is_file() and not marker.is_symlink()
                and marker.read_text() == key and python.is_file(), "incomplete dependency environment")
        print("EG_PYTHON_ENV_REUSED", file=sys.stderr)
        return python
    slot.mkdir(mode=0o700)
    try:
        subprocess.run([sys.executable, "-m", "venv", str(slot / "venv")], check=True, env=env)
        subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                        "-r", str(requirements), "pytest"], cwd=requirements.parent,
                       env=env, check=True)
        marker.write_text(key)
    except BaseException:
        shutil.rmtree(slot)
        raise
    print("EG_PYTHON_ENV_PREPARED", file=sys.stderr)
    return python


def run_suite(root, shared, requirements, script, suite, report, base):
    root = Path(root).resolve(strict=True)
    shared = Path(shared).resolve(strict=True)
    head = git(root, "rev-parse", "HEAD")
    require(re.fullmatch(r"[0-9a-f]{40}", base)
            and git(root, "rev-parse", "--verify", base + "^{commit}") == base,
            "accepted base required")
    subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", base, head], check=True)
    tracked_file(root, requirements)
    tracked_file(root, script)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=".",
               EG_CI_ACCEPTED_BASE=base, EG_CI_JUNIT_PATH=str(report))
    # Dependency installation is not a report-producing test command.
    setup_env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "TMP", "TEMP",
                                           "LANG", "LC_ALL", "TZ", "CI") if k in os.environ}
    setup_env["PYTHONDONTWRITEBYTECODE"] = "1"
    with tempfile.TemporaryDirectory(prefix="python-lane-", dir=shared) as directory:
        mirror = Path(directory) / "project"
        subprocess.run(["git", "clone", "--no-hardlinks", "--no-checkout", "--local",
                        str(root), str(mirror)], stdout=sys.stderr, check=True)
        subprocess.run(["git", "-C", str(mirror), "checkout", "--detach", head],
                       stdout=sys.stderr, check=True)
        require(git(mirror, "rev-parse", "HEAD") == head, "lane checkout identity mismatch")
        require(git(mirror, "rev-parse", "--verify", base + "^{commit}") == base,
                "lane accepted base missing")
        python = prepare_environment(shared, tracked_file(mirror, requirements), setup_env)
        result = subprocess.run([str(python), str(tracked_file(mirror, script)), suite, "--junit"],
                                cwd=mirror, env=env, check=False)
        require(not git(mirror, "diff", "--name-only", "HEAD"), "tracked test workspace changed")
        return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requirements", required=True)
    parser.add_argument("--script", required=True)
    parser.add_argument("--suite", required=True)
    args = parser.parse_args()
    root = Path.cwd().resolve()
    try:
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", args.suite), "invalid suite")
        require(git(root, "rev-parse", "--show-toplevel") == str(root)
                and not git(root, "status", "--porcelain=v1", "--untracked-files=all", "--ignored"),
                "clean repository root required")
        report = Path(os.environ.get("EG_CI_JUNIT_PATH", ""))
        require(report.is_absolute() and report.name == "junit.xml"
                and report.parent.is_dir() and not report.parent.is_symlink()
                and not report.parent.resolve().is_relative_to(root)
                and not report.exists() and not report.is_symlink(), "fresh external report required")
        shared = Path(os.environ.get("EG_CI_DEPENDENCY_ROOT", ""))
        require(shared.is_absolute() and shared.is_dir() and not shared.is_symlink()
                and not shared.resolve().is_relative_to(root)
                and shared.stat().st_uid == os.getuid() and shared.stat().st_mode & 0o077 == 0,
                "host-owned run dependency directory required")
        return run_suite(root, shared.resolve(strict=True), args.requirements, args.script, args.suite, report,
                         os.environ.get("EG_CI_ACCEPTED_BASE", ""))
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print("EG_PYTHON_ENV_FAILED: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
