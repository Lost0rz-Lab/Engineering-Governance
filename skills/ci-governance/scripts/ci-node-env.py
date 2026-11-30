#!/usr/bin/env python3
"""Run an explicit Node workspace recipe using a run-local npm install template."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def check_relocatable(root):
    # Darwin temporary roots may be spelled /var/... or /private/var/....
    # Compare canonical paths on both sides; keep absolute/escaping links rejected.
    root = root.resolve(strict=True)
    # npm workspace links are usually relative. Absolute or escaping links
    # would make a copied lane depend on the mutable template or another tree.
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(directory) / name
            if path.is_symlink():
                target = Path(os.readlink(path))
                require(not target.is_absolute() and (path.parent / target).resolve().is_relative_to(root),
                        "non-relocatable dependency link: " + str(path.relative_to(root)))


def prepare(root, shared, env):
    head = git(root, "rev-parse", "HEAD")
    node = subprocess.check_output(["node", "--version"], text=True, env=env).strip()
    npm = subprocess.check_output(["npm", "--version"], text=True, env=env).strip()
    require(node.startswith("v22."), "Node 22 required")
    require(git(root, "ls-files", "--", "package.json", "package-lock.json").splitlines()
            == ["package-lock.json", "package.json"], "tracked root npm manifest and lockfile required")
    key = hashlib.sha256(("\0".join((head, node, npm))).encode()).hexdigest()
    slot = shared / ("npm-" + key)
    template = slot / "project"
    marker = slot / "ready"
    if slot.exists():
        require(not slot.is_symlink() and marker.is_file() and not marker.is_symlink()
                and marker.read_text() == key and template.is_dir() and not template.is_symlink()
                and git(template, "rev-parse", "HEAD") == head,
                "incomplete npm template")
        print("EG_NODE_ENV_REUSED", file=sys.stderr)
        return template
    slot.mkdir(mode=0o700)
    try:
        subprocess.run(["git", "clone", "--no-hardlinks", "--no-checkout", "--local",
                        str(root), str(template)], check=True, env=env, stdout=sys.stderr)
        subprocess.run(["git", "-C", str(template), "checkout", "--detach", head],
                       check=True, env=env, stdout=sys.stderr)
        require(git(template, "rev-parse", "HEAD") == head, "template commit mismatch")
        subprocess.run(["npm", "ci", "--prefer-offline", "--no-audit", "--no-fund"],
                       cwd=template, env=env, stdout=sys.stderr, check=True)
        require(not git(template, "diff", "--name-only", "HEAD"), "npm modified tracked sources")
        check_relocatable(template)
        marker.write_text(key)
    except BaseException:
        shutil.rmtree(slot)
        raise
    print("EG_NODE_ENV_PREPARED", file=sys.stderr)
    return template


def run_command(root, shared, command, env):
    setup_env = {key: env[key] for key in ("PATH", "HOME", "TMPDIR", "TMP", "TEMP",
                                           "LANG", "LC_ALL", "TZ", "CI") if key in env}
    template = prepare(root, shared, setup_env)
    with tempfile.TemporaryDirectory(prefix="node-lane-", dir=shared) as directory:
        mirror = Path(directory) / "project"
        # Copy bytes rather than hardlink mutable package files. Relative
        # workspace links must point at this lane's own copied project.
        shutil.copytree(template, mirror, symlinks=True)
        require(git(mirror, "rev-parse", "HEAD") == git(root, "rev-parse", "HEAD"),
                "lane commit mismatch")
        result = subprocess.run(command, cwd=mirror, env=env, check=False)
        require(not git(mirror, "diff", "--name-only", "HEAD"), "tracked test workspace changed")
        return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    root = Path.cwd().resolve()
    try:
        require(bool(command) and command[0] in ("node", "npm", "npx", "python3", "env"),
                "explicit workspace recipe required")
        require(git(root, "rev-parse", "--show-toplevel") == str(root)
                and not git(root, "status", "--porcelain=v1", "--untracked-files=all", "--ignored"),
                "clean repository root required")
        shared = Path(os.environ.get("EG_CI_DEPENDENCY_ROOT", ""))
        require(shared.is_absolute() and shared.is_dir() and not shared.is_symlink()
                and not shared.resolve().is_relative_to(root)
                and shared.stat().st_uid == os.getuid() and shared.stat().st_mode & 0o077 == 0,
                "host-owned run dependency directory required")
        if "EG_CI_JUNIT_PATH" in os.environ:
            report = Path(os.environ["EG_CI_JUNIT_PATH"])
            require(report.is_absolute() and report.name == "junit.xml" and report.parent.is_dir()
                    and not report.parent.is_symlink() and not report.parent.resolve().is_relative_to(root)
                    and not report.exists() and not report.is_symlink(), "fresh external report required")
        return run_command(root, shared.resolve(strict=True), command, dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    except (ValueError, OSError, subprocess.CalledProcessError, RuntimeError) as exc:
        print("EG_NODE_ENV_FAILED: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
