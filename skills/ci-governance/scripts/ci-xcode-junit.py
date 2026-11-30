#!/usr/bin/env python3
"""Explicit macOS XCTest recipes and xcresult-to-JUnit conversion (Xcode 16+)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

MAX_JSON = 16_000_000
MAX_XML = 512000
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
OUTCOMES = {"Passed": "pass", "Failed": "failure", "Skipped": "skipped",
            "Expected Failure": "expected"}
CONTAINERS = {"Test Plan", "Unit test bundle", "Test Suite"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def convert(summary, tree, selections):
    """Reconcile real case results against summary and explicit requested classes."""
    require(isinstance(summary, dict) and isinstance(tree, dict), "invalid xcresult JSON")
    require(len(summary.get("devicesAndConfigurations", [])) == 1
            and len(tree.get("devices", [])) == 1
            and len(tree.get("testPlanConfigurations", [])) == 1,
            "single destination/configuration required")
    counts = {k: 0 for k in OUTCOMES.values()}
    cases = {}
    observed = set()

    def visit(node, bundle=None, depth=0):
        require(isinstance(node, dict) and depth < 32, "invalid test tree")
        kind = node.get("nodeType")
        children = node.get("children", [])
        require(isinstance(children, list), "invalid test children")
        if kind in CONTAINERS:
            if kind == "Unit test bundle":
                bundle = node.get("name")
                require(isinstance(bundle, str) and IDENT.fullmatch(bundle), "invalid bundle identity")
            require(bool(children), "empty test container")
            for child in children:
                visit(child, bundle, depth + 1)
            return
        require(kind == "Test Case" and bundle is not None, "unsupported test node")
        identifier = node.get("nodeIdentifier")
        require(isinstance(identifier, str) and len(identifier) <= 512,
                "invalid case identity")
        cls, sep, method = identifier.partition("/")
        require(sep and IDENT.fullmatch(cls) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\(\))?", method),
                "only simple XCTest class/method identities supported")
        identity = bundle + "/" + cls + "/" + method.removesuffix("()")
        require(identity not in cases, "duplicate test case")
        result = node.get("result")
        require(result in OUTCOMES, "unknown test outcome")
        # Parameterized/repeated cases are deliberately not silently collapsed.
        require(all(isinstance(child, dict) and child.get("nodeType") == "Failure Message"
                    and not child.get("children") for child in children),
                "unsupported nested case outcomes")
        require(not children or result != "Passed", "passing case has failure evidence")
        matched = {s for s in selections if identity.startswith(s + "/")}
        require(not selections or bool(matched), "unexpected test outside requested selection")
        observed.update(matched)
        outcome = OUTCOMES[result]
        cases[identity] = outcome
        counts[outcome] += 1

    nodes = tree.get("testNodes")
    require(isinstance(nodes, list) and bool(nodes), "missing test nodes")
    for node in nodes:
        visit(node)
    require(bool(cases) and observed == set(selections), "empty or incomplete test selection")
    require(len(cases) <= 5000, "too many test cases")
    for field, expected in (("passedTests", counts["pass"]), ("failedTests", counts["failure"]),
                            ("skippedTests", counts["skipped"]), ("expectedFailures", counts["expected"]),
                            ("totalTestCount", len(cases))):
        require(type(summary.get(field)) is int and summary[field] == expected,
                "xcresult count mismatch: " + field)
    passed = counts["pass"] == len(cases)
    require(summary.get("result") in OUTCOMES and (not passed or summary["result"] == "Passed"),
            "xcresult summary outcome mismatch")
    skipped = counts["skipped"] + counts["expected"]
    xml = ET.Element("testsuite", {"name": "XCTest", "tests": str(len(cases)),
                                  "failures": str(counts["failure"]), "errors": "0",
                                  "skipped": str(skipped), "passed": str(counts["pass"])})
    for identity, outcome in sorted(cases.items()):
        cls, _, method = identity.rpartition("/")
        case = ET.SubElement(xml, "testcase", {"classname": cls, "name": method})
        if outcome != "pass":
            ET.SubElement(case, "failure" if outcome == "failure" else "skipped")
    payload = ET.tostring(xml, encoding="utf-8")
    require(len(payload) <= MAX_XML, "JUnit report too large")
    return payload, passed


def read_result(bundle, mode):
    result = subprocess.run(["/usr/bin/xcrun", "xcresulttool", "get", "test-results",
                             mode, "--path", str(bundle)], stdout=subprocess.PIPE, check=True)
    require(len(result.stdout) <= MAX_JSON, "xcresult JSON too large")
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--scheme", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--only-testing", action="append")
    group.add_argument("--full", action="store_true")
    args = parser.parse_args()
    root = Path.cwd().resolve()
    try:
        require(platform.system() == "Darwin" and platform.machine() == "arm64",
                "native ARM64 macOS required")
        require(re.fullmatch(r"[A-Za-z0-9_.-]+\.xcodeproj", args.project)
                and not args.project.startswith("-") and IDENT.fullmatch(args.scheme),
                "explicit direct-child Xcode project and scheme required")
        project = root / args.project
        require(project.is_dir() and not project.is_symlink(), "missing regular Xcode project")
        selections = args.only_testing or []
        require(len(selections) <= 64 and len(set(selections)) == len(selections)
                and all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*/[A-Za-z_][A-Za-z0-9_]*", s)
                        for s in selections), "explicit distinct target/class selections required")
        report = Path(os.environ.get("EG_CI_JUNIT_PATH", ""))
        require(report.is_absolute() and report.name == "junit.xml"
                and report.parent.is_dir() and not report.parent.is_symlink()
                and not report.parent.resolve().is_relative_to(root)
                and not report.exists() and not report.is_symlink(), "fresh external report required")
        with tempfile.TemporaryDirectory(prefix="xctest-", dir=report.parent) as directory:
            scratch = Path(directory)
            bundle = scratch / "run.xcresult"
            cmd = ["/usr/bin/xcodebuild", "-project", args.project, "-scheme", args.scheme,
                   "-configuration", "Debug", "-destination", "platform=macOS,arch=arm64",
                   "-derivedDataPath", str(scratch / "DerivedData"),
                   "-resultBundlePath", str(bundle), "CODE_SIGNING_ALLOWED=NO"]
            cmd.extend("-only-testing:" + s for s in selections)
            proc = subprocess.run(cmd + ["test"], cwd=root, stdout=sys.stderr, check=False)
            require(bundle.is_dir() and not bundle.is_symlink(), "missing native xcresult")
            payload, passed = convert(read_result(bundle, "summary"), read_result(bundle, "tests"), selections)
            with report.open("xb") as stream:
                stream.write(payload)
            return proc.returncode or (0 if passed else 1)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print("EG_CI_XCODE_REPORT_FAILED: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
