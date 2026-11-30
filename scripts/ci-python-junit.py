#!/usr/bin/env python3
"""Explicit Python test recipes with fresh JUnit evidence; no readiness authority."""
from __future__ import annotations

import argparse
from fnmatch import fnmatchcase
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
# Reuse the pinned self adapter's observed unittest outcome semantics without
# changing its CLI, its three supported patterns, or existing host policy.
spec = importlib.util.spec_from_file_location(
    "eg_unittest_result", Path(__file__).resolve().with_name("ci-unittest-junit.py"))
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)

PATTERN = re.compile(r"test_[A-Za-z0-9_]*\.py|test_\*\.py")
TEST_FILE = re.compile(r"tests/(?:[A-Za-z0-9_-]+/)*test_[A-Za-z0-9_]+\.py")
MAX_REPORT = 512000
GROUP_PATTERN = re.compile(r"test_[A-Za-z0-9_*]{1,100}\.py")
MAX_GROUPS = 8
MAX_FILES = 512


def test_path(root, value, *, directory=False):
    path = root
    for component in value.split("/"):
        path = path / component
        if path.is_symlink():
            raise ValueError("symlink test path refused")
    if not (path.is_dir() if directory else path.is_file()):
        raise ValueError("required test path missing")
    return path


def report_destination(root):
    raw = os.environ.get("EG_CI_JUNIT_PATH", "")
    path = Path(raw)
    if (not path.is_absolute() or path.name != "junit.xml"
            or not path.parent.is_dir() or path.parent.is_symlink()
            or path.parent.resolve().is_relative_to(root)
            or path.exists() or path.is_symlink()):
        raise ValueError("fresh external EG_CI_JUNIT_PATH required")
    return path


def run_unittest(pattern, report):
    suite = unittest.defaultTestLoader.discover("tests", pattern=pattern)
    # Match python -m unittest's current-directory import context.
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2,
                                     resultclass=adapter.JUnitResult).run(suite)
    counts = {k: sum(v == k for v in result.outcomes.values())
              for k in ("pass", "failure", "error", "skipped")}
    xml = ET.Element("testsuite", {"name": pattern, "tests": str(len(result.outcomes)),
                    "failures": str(counts["failure"]), "errors": str(counts["error"]),
                    "skipped": str(counts["skipped"]), "passed": str(counts["pass"])})
    for identity, outcome in sorted(result.outcomes.items()):
        cls, _, name = identity.rpartition(".")
        case = ET.SubElement(xml, "testcase", {"classname": cls, "name": name or identity})
        if outcome != "pass":
            ET.SubElement(case, outcome)
    with report.open("xb") as stream:
        stream.write(ET.tostring(xml, encoding="utf-8"))
    # Preserve skips as evidence. Never approve a partial/all-skipped suite.
    return 0 if (result.wasSuccessful() and result.testsRun > 0
                 and len(result.outcomes) == result.testsRun and not counts["skipped"]) else 1


def committed_group(root, folder, pattern, revision, *, verify_checkout=False):
    """Enumerate regular matching paths from one exact committed tree."""
    result = subprocess.run(
        ["git", "ls-tree", "-z", revision + ":" + folder], cwd=root,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    matches = set()
    for entry in result.stdout.split(b"\0"):
        if not entry:
            continue
        header, name = entry.split(b"\t", 1)
        name = os.fsdecode(name)
        if not fnmatchcase(name, pattern):
            continue
        mode, kind, _ = header.split()
        if mode not in (b"100644", b"100755") or kind != b"blob":
            raise ValueError("dynamic group includes nonregular committed entry")
        path = folder + "/" + name
        if verify_checkout:
            test_path(root, path)
        matches.add(path)
    if not matches or len(matches) > MAX_FILES:
        raise ValueError("dynamic group empty or excessive")
    if verify_checkout:
        directory = test_path(root, folder, directory=True)
        actual = {folder + "/" + p.name for p in directory.iterdir()
                  if fnmatchcase(p.name, pattern)}
        if actual != matches:
            raise ValueError("dynamic group differs from HEAD")
    return matches


def git_output(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True).stdout.strip()


def dynamic_pytest_files(root, groups, validate_json_examples, accepted_base):
    if (not groups or len(groups) > MAX_GROUPS or len(set(groups)) != len(groups)
            or any(not GROUP_PATTERN.fullmatch(p) for p in groups)):
        raise ValueError("bounded distinct test groups required")
    if not re.fullmatch(r"[0-9a-f]{40}", accepted_base):
        raise ValueError("exact trusted accepted base SHA required")
    if Path(git_output(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("dynamic recipe requires repository root")
    if git_output(root, "rev-parse", accepted_base + "^{commit}") != accepted_base:
        raise ValueError("accepted base must be a commit")
    head = git_output(root, "rev-parse", "HEAD^{commit}")
    git_output(root, "merge-base", "--is-ancestor", accepted_base, head)

    def preserved_group(folder, pattern):
        accepted = committed_group(root, folder, pattern, accepted_base)
        tested = committed_group(root, folder, pattern, head, verify_checkout=True)
        if not accepted.issubset(tested):
            raise ValueError("accepted dynamic inventory removed or renamed; review required")
        return tested

    files = sorted(set().union(*(preserved_group("tests", p) for p in groups)))
    if len(files) > MAX_FILES or any(not TEST_FILE.fullmatch(p) for p in files):
        raise ValueError("unsupported dynamic pytest file inventory")
    if validate_json_examples:
        for path in sorted(preserved_group("examples", "*.json")):
            with (root / path).open(encoding="utf-8") as stream:
                json.load(stream)
    return files


def run_pytest(files, report, root, *, reject_xpass=False):
    for name in files:
        if not TEST_FILE.fullmatch(name):
            raise ValueError("explicit tests/test_*.py paths required")
        test_path(root, name)
    if len(set(files)) != len(files):
        raise ValueError("duplicate pytest file")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    # Preserve existing pytest configuration and plugin discovery; no caller
    # flags, wildcard expansion, or fallback to a full suite. Use an external
    # fresh temporary report, then publish it with exclusive creation.
    with tempfile.TemporaryDirectory(prefix="pytest-", dir=report.parent) as directory:
        temporary = Path(directory) / "report.xml"
        wrapper = str(Path(__file__).resolve().with_name("ci-pytest-strict.py"))
        entry = ([sys.executable, "-I", "-B", wrapper] if reject_xpass else
                 [sys.executable, "-B", wrapper, "--eg-junit-compat-only"])
        proc = subprocess.run(
            entry + ["-q", "-p", "no:cacheprovider",
                     "--junitxml", str(temporary), "--", *files], cwd=root, env=env,
            stdout=sys.stderr, check=False)
        if not temporary.is_file() or temporary.is_symlink():
            return proc.returncode or 1
        with temporary.open("rb") as stream:
            payload = stream.read(MAX_REPORT + 1)
        if len(payload) > MAX_REPORT:
            raise ValueError("pytest report exceeds supported bound")
        with report.open("xb") as stream:
            stream.write(payload)
        # The existing accepted-run collector independently parses the report
        # and rejects zero cases, skips, duplicates, errors and conflicts.
        return proc.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="runner", required=True)
    unit = commands.add_parser("unittest")
    unit.add_argument("--pattern", required=True)
    pytest = commands.add_parser("pytest")
    pytest.add_argument("files", nargs="+")
    pytest.add_argument("--reject-xpass", action="store_true")
    dynamic = commands.add_parser("pytest-groups")
    dynamic.add_argument("--group", action="append", required=True)
    dynamic.add_argument("--accepted-base", required=True,
                         help="Exact accepted commit supplied by trusted host")
    dynamic.add_argument("--validate-json-examples", action="store_true")
    dynamic.add_argument("--reject-xpass", action="store_true")
    args = parser.parse_args()
    root = Path.cwd().resolve()
    try:
        report = report_destination(root)
        test_path(root, "tests", directory=True)
        if args.runner == "unittest":
            if not PATTERN.fullmatch(args.pattern):
                raise ValueError("unsupported unittest pattern")
            sys.path.insert(0, str(root))
            return run_unittest(args.pattern, report)
        if args.runner == "pytest-groups":
            files = dynamic_pytest_files(root, args.group, args.validate_json_examples,
                                         args.accepted_base)
            print("Selected committed test files:", *files, sep="\n", file=sys.stderr)
            return run_pytest(files, report, root, reject_xpass=args.reject_xpass)
        return run_pytest(args.files, report, root, reject_xpass=args.reject_xpass)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("EG_CI_PYTHON_REPORT_FAILED: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
