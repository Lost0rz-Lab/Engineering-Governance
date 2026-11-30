#!/usr/bin/env python3
"""Node 22 native test runner adapter; isolate dependency and test writes."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

FILE = re.compile(r"tests/[A-Za-z0-9_.-]+\.test\.js")
MAX_REPORT = 512000
MAX_NATIVE = 8_000_000


def require(condition, message):
    if not condition:
        raise ValueError(message)


def normalize(payload, filename):
    """Preserve native leaf outcomes, with file/suite-qualified identities."""
    require(len(payload) <= MAX_NATIVE, "native report too large")
    require(b"<!DOCTYPE" not in payload.upper() and b"<!ENTITY" not in payload.upper(),
            "unsupported XML declaration")
    root = ET.fromstring(payload)
    require(root.tag == "testsuites", "expected Node native testsuites")
    rows = {}

    def visit(node, parents=()):
        require(len(parents) < 32, "test nesting too deep")
        if node.tag in ("testsuite", "testsuites"):
            prefix = parents
            if node.tag == "testsuite":
                name = node.get("name")
                require(bool(name), "missing suite identity")
                prefix += (name,)
                require(len(node) > 0, "empty suite")
            for child in node:
                visit(child, prefix)
            return
        if node.tag in ("system-out", "system-err"):
            return
        require(node.tag == "testcase", "unsupported native test node")
        name = node.get("name")
        require(bool(name), "missing case identity")
        identity = ("/".join((filename, *parents)), name)
        require(identity not in rows, "duplicate native test identity")
        outcomes = [c.tag for c in node if c.tag not in ("system-out", "system-err")]
        require(len(outcomes) <= 1 and all(s in ("failure", "error", "skipped") for s in outcomes),
                "unsupported native test outcome")
        require(not node.get("failure") or outcomes == ["failure"], "native failure conflict")
        rows[identity] = outcomes[0] if outcomes else "pass"

    visit(root)
    require(bool(rows), "no native cases")
    return rows


def junit(rows):
    counts = {k: sum(v == k for v in rows.values()) for k in ("pass", "failure", "error", "skipped")}
    require(0 < len(rows) <= 10000, "unsupported test count")
    suite = ET.Element("testsuite", {"name": "node:test", "tests": str(len(rows)),
                                     "passed": str(counts["pass"]), "failures": str(counts["failure"]),
                                     "errors": str(counts["error"]), "skipped": str(counts["skipped"])})
    for (cls, name), result in sorted(rows.items()):
        require(len(cls) <= 2048 and len(name) <= 2048, "case identity too long")
        case = ET.SubElement(suite, "testcase", {"classname": cls, "name": name})
        if result != "pass":
            ET.SubElement(case, result)
    payload = ET.tostring(suite, encoding="utf-8")
    require(len(payload) <= MAX_REPORT, "combined report too large")
    return payload, counts["pass"] == len(rows)


def run_file(root, filename):
    proc = subprocess.run(["node", "--test", "--test-timeout=15000",
                           "--test-reporter=junit", filename], cwd=root,
                          stdout=subprocess.PIPE, stderr=sys.stderr, check=False)
    rows = normalize(proc.stdout, filename)
    print(filename + ": " + str(len(rows)) + " observed cases; exit=" + str(proc.returncode),
          file=sys.stderr)
    return rows, proc.returncode


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--file", action="append")
    scope.add_argument("--full", action="store_true")
    parser.add_argument("--npm-ci", action="store_true")
    args = parser.parse_args()
    root = Path.cwd().resolve()
    try:
        require(Path(git(root, "rev-parse", "--show-toplevel")).resolve() == root,
                "repository root required")
        head = git(root, "rev-parse", "HEAD")
        require(not git(root, "status", "--porcelain=v1", "--untracked-files=all", "--ignored"),
                "clean checkout required")
        require(subprocess.check_output(["node", "--version"], text=True).startswith("v22."),
                "Node 22 required")
        tracked = set(git(root, "ls-files").splitlines())
        files = sorted(p for p in tracked if FILE.fullmatch(p)) if args.full else args.file
        require(0 < len(files) <= 512 and len(set(files)) == len(files)
                and all(FILE.fullmatch(p) and p in tracked and (root / p).is_file()
                        and not (root / p).is_symlink() for p in files),
                "explicit regular tracked tests/*.test.js required")
        report = Path(os.environ.get("EG_CI_JUNIT_PATH", ""))
        require(report.is_absolute() and report.name == "junit.xml"
                and report.parent.is_dir() and not report.parent.is_symlink()
                and not report.parent.resolve().is_relative_to(root)
                and not report.exists() and not report.is_symlink(), "fresh external report required")
        with tempfile.TemporaryDirectory(prefix="node-tests-", dir=report.parent) as directory:
            mirror = Path(directory) / "project"
            subprocess.run(["git", "clone", "--no-hardlinks", "--no-checkout", "--local",
                            str(root), str(mirror)], check=True, stdout=sys.stderr)
            subprocess.run(["git", "-C", str(mirror), "checkout", "--detach", head],
                           check=True, stdout=sys.stderr)
            require(git(mirror, "rev-parse", "HEAD") == head, "mirror commit mismatch")
            if args.npm_ci:
                require((mirror / "package-lock.json").is_file(), "npm lockfile required")
                subprocess.run(["npm", "ci", "--no-audit", "--no-fund"], cwd=mirror,
                               stdout=sys.stderr, check=True)
            rows = {}
            failed = False
            with ThreadPoolExecutor(max_workers=min(4, len(files))) as pool:
                for observed, rc in pool.map(lambda p: run_file(mirror, p), files):
                    require(not (rows.keys() & observed.keys()), "duplicate combined identity")
                    rows.update(observed)
                    failed = failed or rc != 0
            require(not git(mirror, "diff", "--name-only", "HEAD"), "tracked test workspace changed")
            payload, passed = junit(rows)
            with report.open("xb") as stream:
                stream.write(payload)
            return 0 if passed and not failed else 1
    except (ValueError, OSError, ET.ParseError, subprocess.CalledProcessError) as exc:
        print("EG_CI_NODE_REPORT_FAILED: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
