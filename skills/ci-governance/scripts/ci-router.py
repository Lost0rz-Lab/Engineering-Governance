#!/usr/bin/env python3
"""Portable CI router. Plan by default; run only when explicitly requested."""
from __future__ import annotations

import argparse
import ast
import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

CONTRACT = "EG_CI_CAPABILITIES_V1"
PLAN = "EG_CI_PLAN_V1"
PREVIEW_CONTRACT = "EG_CI_CAPABILITIES_V2"
PREVIEW_REPORT = "EG_CI_CLASSIFICATION_V1"
DOMAIN_PLAN_PREVIEW = "EG_CI_DOMAIN_PLAN_PREVIEW_V1"
LIGHTWEIGHT_PLAN_PREVIEW = "EG_CI_LIGHTWEIGHT_PLAN_PREVIEW_V1"
LIGHTWEIGHT_TARGET_PREVIEW = "EG_CI_LIGHTWEIGHT_TARGET_PREVIEW_V1"
COVERAGE_AUDIT_PREVIEW = "EG_CI_COVERAGE_AUDIT_PREVIEW_V1"
RUNTIME_EVIDENCE_INPUT = "EG_CI_RUNTIME_EVIDENCE_INPUT_V1"
RUNTIME_AUDIT_PREVIEW = "EG_CI_RUNTIME_AUDIT_PREVIEW_V1"
LINE_EVIDENCE_INPUT = "EG_CI_LINE_EVIDENCE_INPUT_V1"
LINE_AUDIT_PREVIEW = "EG_CI_LINE_AUDIT_PREVIEW_V1"
REDUNDANCY_AUDIT_PREVIEW = "EG_CI_REDUNDANCY_AUDIT_PREVIEW_V1"
ACCEPTED_V2_PLAN = "EG_CI_ACCEPTED_PLAN_V2"
ACCEPTED_V2_RUN = "EG_CI_ACCEPTED_RUN_V2"
REDUNDANCY_WORK_LIMIT = 2000000
LINE_PATH_LIMIT = 64
LINE_FILE_LIMIT = 10000
LINE_TOTAL_LIMIT = 20000
LINE_OBLIGATION_WORK_LIMIT = 2000000
RUNTIME_INPUT_LIMIT = 2000000
JUNIT_REPORT_LIMIT = 512000
JUNIT_CASE_LIMIT = 10000
TARGET_BLOB_LIMIT = 256000
TARGET_COUNT_LIMIT = 64
CHANGE_STATUSES = ("added", "modified", "deleted", "type_changed", "copied_from", "unknown")
DOMAIN_PREVIEW_SCOPES = ("affected", "domain", "focused", "full")
INTEGRATION_TRIGGERS = ("all_affected", "any_affected", "contract_impact")
IMPACT_ONLY_KINDS = ("PUBLIC_CONTRACT", "SHARED_RUNTIME", "SECURITY")
PREVIEW_ADAPTERS = ("python-pytest", "python-unittest", "node", "swift-package", "swift-xcode", "shell")
PREVIEW_SCOPES = ("focused", "module", "domain", "affected", "integration", "full")
PREVIEW_EXPLICIT_KINDS = ("DOCUMENTATION", "GOVERNANCE_CONTRACT", "PUBLIC_CONTRACT", "SHARED_RUNTIME",
                          "SECURITY", "TEST_ONLY", "TEST_INFRASTRUCTURE", "TEST_CONFIG",
                          "BUILD_CONFIG", "DEPENDENCY")
SHA = re.compile(r"[0-9a-f]{40,64}\Z")
ID = re.compile(r"[a-z][a-z0-9_-]{0,47}\Z")
STAGES = ("draft", "focused", "milestone", "ready", "release", "none")
VALID_LANE_STAGES = ("milestone", "ready", "release")
TIER_ORDER = {"V1": 1, "V2": 2, "V3": 3}


class RouteError(ValueError):
    pass


def safe_path(s):
    """Accept Unicode, reject traversal and control characters."""
    return (isinstance(s, str) and 0 < len(s) <= 2048 and not s.startswith("/")
            and "\\" not in s
            and all(p not in ("", ".", "..") and p.casefold() != ".git" for p in s.split("/"))
            and all(not unicodedata.category(c).startswith("C") for c in s))


DOC_SUFFIXES = (".md", ".markdown", ".rst", ".txt", ".adoc")
ROOT_DOCS = {"readme.md", "changelog.md", "contributing.md", "license",
             "license.md", "authors.md", "code_of_conduct.md"}


def descriptive_doc(path):
    name = path.rsplit("/", 1)[-1].lower()
    return name in ROOT_DOCS or name.endswith(DOC_SUFFIXES)


def validate_doc_pattern(pattern):
    if (pattern in ("**", "*") or pattern.startswith("**/")
            or ("/" not in pattern and ("*" in pattern or "?" in pattern))):
        raise RouteError("OVERBROAD_DOCUMENTATION_PATTERN")
    match(pattern, "docs/example.md")


def git(repo, *args):
    try:
        return subprocess.check_output(["git", "-C", str(repo), *args], stderr=subprocess.PIPE)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RouteError("GIT_SOURCE_UNAVAILABLE") from exc


def _diff_name_status_entries(repo, base, head, include_worktree=False):
    if not SHA.fullmatch(base) or not SHA.fullmatch(head):
        raise RouteError("INVALID_REF")
    for rev in (base, head):
        if git(repo, "cat-file", "-t", rev).strip() != b"commit":
            raise RouteError("INVALID_COMMIT")
    if include_worktree and git(repo, "rev-parse", "HEAD").decode().strip() != head:
        raise RouteError("WORKTREE_HEAD_MISMATCH")

    records = []
    if include_worktree:
        compare_ref = git(repo, "merge-base", base, head).decode().strip() if base != head else base
        records.append(git(repo, "diff", "--name-status", "-z", "-M", compare_ref))
    elif base != head:
        records.append(git(repo, "diff", "--name-status", "-z", "-M", base + "..." + head))

    entries = []
    for data in records:
        if data and not data.endswith(b"\0"):
            raise RouteError("TRUNCATED_DIFF")
        try:
            fields = [v.decode("utf-8") for v in data[:-1].split(b"\0")] if data else []
        except UnicodeError as exc:
            raise RouteError("INVALID_PATH_ENCODING") from exc
        i = 0
        while i < len(fields):
            status = fields[i]
            i += 1
            if not re.fullmatch(r"(?:[AMDTUXB]|[RC][0-9]{1,3})", status):
                raise RouteError("INVALID_DIFF_STATUS")
            count = 2 if status[0] in "RC" else 1
            if i + count > len(fields):
                raise RouteError("TRUNCATED_DIFF")
            names = fields[i:i + count]
            for name in names:
                if not safe_path(name):
                    raise RouteError("UNSAFE_PATH")
            entries.append((status, names))
            i += count
    return entries


def changes(repo, base, head, include_worktree=False, *, entries=None):
    """Include actual local edits only when explicitly requested by the host."""
    paths = [
        name
        for _, names in (entries if entries is not None else
                         _diff_name_status_entries(repo, base, head, include_worktree=include_worktree))
        for name in names
    ]
    if include_worktree:
        data = git(repo, "ls-files", "--others", "--exclude-standard", "-z")
        try:
            unseen = [p.decode("utf-8") for p in data.split(b"\0") if p]
        except UnicodeError as exc:
            raise RouteError("INVALID_PATH_ENCODING") from exc
        if any(not safe_path(p) for p in unseen):
            raise RouteError("UNSAFE_UNTRACKED_PATH")
        paths.extend(unseen)
    return sorted(set(paths))


def removed_paths(repo, base, head, include_worktree=False, *, entries=None, tree_reads=None):
    """Return paths deleted (or moved away via rename) that no longer exist at target."""
    candidates = []
    for status, names in (entries if entries is not None else
                          _diff_name_status_entries(repo, base, head, include_worktree=include_worktree)):
        if status == "D" or status.startswith("R"):
            candidates.append(names[0])
    if not candidates:
        return []
    if include_worktree:
        confirmed = [
            p for p in candidates
            if not (repo / p).exists() and not (repo / p).is_symlink()
        ]
    else:
        head_tracked = set(tracked_entries(repo, head, tree_reads=tree_reads)[0])
        confirmed = [p for p in candidates if p not in head_tracked]
    return sorted(set(confirmed))


def nonregular_changes(repo, base, head, include_worktree=False):
    """Identify special Git modes; a symlink named *.md is not ordinary prose."""
    commands = []
    if include_worktree:
        compare_ref = git(repo, "merge-base", base, head).decode().strip() if base != head else base
        commands.append(("diff", "--raw", "-z", "-M", compare_ref))
    elif base != head:
        commands.append(("diff", "--raw", "-z", "-M", base + "..." + head))
    special = set()
    for command in commands:
        raw = git(repo, *command)
        if raw and not raw.endswith(b"\0"):
            raise RouteError("TRUNCATED_RAW_DIFF")
        fields = raw[:-1].split(b"\0") if raw else []
        i = 0
        while i < len(fields):
            try:
                record = fields[i].decode("ascii")
            except UnicodeError as exc:
                raise RouteError("INVALID_RAW_DIFF") from exc
            i += 1
            parts = record.split(" ")
            if len(parts) != 5 or not parts[0].startswith(":"):
                raise RouteError("INVALID_RAW_DIFF")
            old_mode, new_mode = parts[0][1:], parts[1]
            status = parts[4]
            if not re.fullmatch(r"(?:[AMDTUXB]|[RC][0-9]{1,3})", status):
                raise RouteError("INVALID_RAW_STATUS")
            count = 2 if status[0] in "RC" else 1
            if i + count > len(fields):
                raise RouteError("TRUNCATED_RAW_DIFF")
            try:
                names = [x.decode("utf-8", "strict") for x in fields[i:i + count]]
            except UnicodeError as exc:
                raise RouteError("INVALID_PATH_ENCODING") from exc
            if any(not safe_path(p) for p in names):
                raise RouteError("UNSAFE_PATH")
            i += count
            if old_mode not in ("000000", "100644", "100755") or new_mode not in (
                    "000000", "100644", "100755"):
                special.update(names)
    if include_worktree:
        raw = git(repo, "ls-files", "--others", "--exclude-standard", "-z")
        for item in (p for p in raw.split(b"\0") if p):
            try:
                path = item.decode("utf-8")
                mode = (repo / path).lstat().st_mode
            except (UnicodeError, OSError) as exc:
                raise RouteError("INVALID_UNTRACKED_FILE_MODE") from exc
            if not stat.S_ISREG(mode):
                special.add(path)
    return sorted(special)


def _import_only_python(old: bytes, new: bytes) -> bool:
    """Conservative hint: only top-level import targets changed, never behavior proof."""
    if old == new or max(len(old), len(new)) > 512_000:
        return False
    try:
        before, after = ast.parse(old), ast.parse(new)
    except (SyntaxError, ValueError, UnicodeError):
        return False
    imports_before = [n for n in before.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    imports_after = [n for n in after.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    if not imports_before or len(imports_before) != len(imports_after):
        return False
    # When two imports bind the same name, swapping their targets can change
    # the winning binding even if every statement stays in its original slot.
    # Such ambiguous shadowing is never eligible for the lightweight route.
    bound_names = [alias.asname or alias.name for node in imports_before
                   for alias in node.names]
    if len(bound_names) != len(set(bound_names)):
        return False
    for left, right in zip(imports_before, imports_after):
        if type(left) is not type(right):
            return False
        if isinstance(left, ast.ImportFrom):
            if left.level != right.level:
                return False
            if left.module == "__future__" or right.module == "__future__":
                return False
            if any(a.name == "*" for a in left.names + right.names):
                return False
            if ast.dump(ast.Tuple(elts=left.names, ctx=ast.Load())) != ast.dump(
                    ast.Tuple(elts=right.names, ctx=ast.Load())):
                return False
        else:
            # Preserve each imported binding; only explicitly aliased import
            # targets may change. "import a.b" binds "a" and is not eligible.
            if any(alias.asname is None for alias in left.names + right.names):
                return False
            if [a.asname for a in left.names] != [a.asname for a in right.names]:
                return False

    # Keep every top-level statement in place. Import target paths may change,
    # but binding names, relative import levels and execution order may not.
    # Dropping import nodes would misclassify a moved import as harmless.
    def normalized(tree):
        body = []
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                body.append(ast.ImportFrom(
                    module="__eg_import_target__", names=node.names,
                    level=node.level,
                ))
            elif isinstance(node, ast.Import):
                body.append(ast.Import(names=[
                    ast.alias(name="__eg_import_target__", asname=alias.asname)
                    for alias in node.names
                ]))
            else:
                body.append(node)
        return ast.dump(ast.Module(body=body, type_ignores=tree.type_ignores))

    return (normalized(before) == normalized(after) and
            any(ast.dump(x) != ast.dump(y) for x, y in zip(imports_before, imports_after)))


def python_import_only_paths(repo, base, head, include_worktree=False):
    """Return proven syntax-limited import edits; all uncertainty routes broadly.

    Only ordinary in-place Git modifications with unchanged modes qualify.
    Additions, copies, moves, deletes, untracked files, mode changes and
    non-Python changes never qualify. The accepted catalog must separately
    opt in and nominate actual alternative tests before this affects routing.
    """
    old_ref = git(repo, "merge-base", base, head).decode().strip() if base != head else base
    commands = []
    if include_worktree:
        commands.append(("diff", "--raw", "-z", "-M", old_ref))
    elif base != head:
        commands.append(("diff", "--raw", "-z", "-M", base + "..." + head))
    statuses = {}
    for command in commands:
        raw = git(repo, *command)
        if raw and not raw.endswith(b"\0"):
            raise RouteError("TRUNCATED_RAW_DIFF")
        parts = raw[:-1].split(b"\0") if raw else []
        i = 0
        while i < len(parts):
            try:
                record = parts[i].decode("ascii").split(" ")
                if len(record) != 5 or not record[0].startswith(":"):
                    raise ValueError("bad raw diff")
                old_mode, new_mode, status = record[0][1:], record[1], record[4]
                count = 2 if status.startswith(("R", "C")) else 1
                names = [p.decode("utf-8", "strict") for p in parts[i + 1:i + 1 + count]]
                if len(names) != count:
                    raise ValueError("truncated raw diff")
            except (UnicodeError, ValueError) as exc:
                raise RouteError("INVALID_RAW_DIFF") from exc
            eligible = status == "M" and old_mode == new_mode and old_mode in ("100644", "100755")
            for name in names:
                if not safe_path(name):
                    raise RouteError("UNSAFE_PATH")
                statuses.setdefault(name, []).append(eligible)
            i += count + 1
    if not statuses:
        return []
    eligible_paths = []
    for path, flags in sorted(statuses.items()):
        if not path.endswith(".py") or not all(flags):
            continue
        try:
            old = git(repo, "show", old_ref + ":" + path)
            new = ((repo / path).read_bytes() if include_worktree
                   else git(repo, "show", head + ":" + path))
        except (OSError, RouteError):
            continue
        if _import_only_python(old, new):
            eligible_paths.append(path)
    return eligible_paths


def match(pattern, path):
    if not safe_path(pattern) or "[" in pattern or "]" in pattern:
        raise RouteError("UNSUPPORTED_GLOB")
    if pattern == "**":
        return True
    i, parts = 0, ["^"]
    while i < len(pattern):
        if pattern.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pattern[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pattern[i]))
            i += 1
    return bool(re.match("".join(parts) + "$", path))


def arguments(seq):
    if (not isinstance(seq, list) or not 1 <= len(seq) <= 40
            or any(not isinstance(x, str) or not x or len(x) > 1024
                   or any(ord(c) < 32 or ord(c) == 127 for c in x) for x in seq)):
        raise RouteError("INVALID_COMMAND_ARGUMENTS")
    return seq


def effective_stages(test):
    """Default V1/V2 lanes run in milestone/ready/release; heavy V3 skips milestone unless explicit."""
    if "stages" in test:
        return tuple(test["stages"])
    return ("milestone", "ready", "release") if test["tier"] in ("V1", "V2") else ("ready", "release")


def _validate_lane_declarations(tests, docs, *, legacy=False):
    """Shared lane safety, dependency and command checks, independent of catalog version."""
    if not isinstance(tests, list) or not 1 <= len(tests) <= 48:
        raise RouteError("INVALID_TEST_CATALOG")
    names = set()
    by_id = {}
    for t in tests:
        if not isinstance(t, dict):
            raise RouteError("INVALID_TEST_ENTRY")
        name = t.get("id")
        if not isinstance(name, str) or not ID.fullmatch(name) or name in names:
            raise RouteError("DUPLICATE_OR_INVALID_TEST_ID")
        names.add(name)
        by_id[name] = t
        if t.get("tier") not in (("V1", "V2", "V3") if legacy else ("V0", "V1", "V2", "V3")):
            raise RouteError("INVALID_TEST_TIER")
        if "stages" in t:
            stages_val = t.get("stages")
            if (not isinstance(stages_val, list) or not stages_val
                    or any(s not in VALID_LANE_STAGES for s in stages_val)
                    or len(set(stages_val)) != len(stages_val)):
                raise RouteError("INVALID_TEST_STAGES")
        if type(t.get("fork_safe", False)) is not bool:
            raise RouteError("INVALID_FORK_SAFE")
        if t.get("fork_safe", False):
            # Untrusted PR code must not be sent to persistent self-hosted runners.
            runner = t.get("runner", [])
            if (not isinstance(runner, list) or len(runner) != 1
                    or not isinstance(runner[0], str)
                    or not re.fullmatch(r"(?:ubuntu|windows|macos)-(?:latest|[0-9]{2,4}(?:\.[0-9]{2})?(?:-(?:arm|intel|large))?)", runner[0])):
                raise RouteError("FORK_SAFE_REQUIRES_GITHUB_HOSTED_RUNNER")
        runner = t.get("runner")
        if (not isinstance(runner, list) or not 1 <= len(runner) <= 8
                or any(not isinstance(s, str) or not re.fullmatch(r"[\w.:-]{1,90}", s)
                       for s in runner)):
            raise RouteError("INVALID_RUNNER")
        if t.get("cwd", ".") != "." and not safe_path(t.get("cwd")):
            raise RouteError("INVALID_CWD")
        minutes = t.get("timeout_minutes", 20)
        if type(minutes) is not int or not 1 <= minutes <= 120:
            raise RouteError("INVALID_TIMEOUT")
        arguments(t.get("command"))
        setup = t.get("setup", [])
        if not isinstance(setup, list) or len(setup) > 12:
            raise RouteError("INVALID_SETUP")
        for args in setup:
            arguments(args)
        if legacy:
            alternatives = t.get("import_only_alternatives", [])
            if (not isinstance(alternatives, list) or
                    len(alternatives) > 12 or
                    any(not isinstance(name, str) for name in alternatives) or
                    len(set(alternatives)) != len(alternatives)):
                raise RouteError("INVALID_IMPORT_ONLY_ALTERNATIVES")
        pats = t.get("paths")
        if not isinstance(pats, list) or not pats:
            raise RouteError("MISSING_PATHS")
        for pattern in pats:
            match(pattern, "example.py")
        if type(t.get("include_docs", False)) is not bool:
            raise RouteError("INVALID_INCLUDE_DOCS")
        excludes = t.get("exclude_paths", [])
        if (not isinstance(excludes, list) or len(excludes) > 24
                or any(not isinstance(pat, str) for pat in excludes)
                or len(set(excludes)) != len(excludes)
                or any(pat in ("**", "*") for pat in excludes)):
            raise RouteError("INVALID_EXCLUDE_PATHS")
        for pat in excludes:
            match(pat, "example.py")
    if not isinstance(docs, list):
        raise RouteError("INVALID_DOCUMENTATION_PATHS")
    for pattern in docs:
        validate_doc_pattern(pattern)
    # Legacy-only import substitution; never used by native V2.
    if legacy:
        for t in tests:
            alternatives = t.get("import_only_alternatives", [])
            if any(name not in by_id or name == t["id"] for name in alternatives):
                raise RouteError("UNKNOWN_IMPORT_ONLY_ALTERNATIVE")
            if alternatives and t["tier"] == "V1":
                raise RouteError("IMPORT_ONLY_REQUIRES_BROAD_LANE")
    # A domain/integration test may declare its prerequisite test lanes.
    for t in tests:
        required = t.get("requires", [])
        if (not isinstance(required, list)
                or any(not isinstance(name, str) for name in required)
                or len(set(required)) != len(required)
                or any(name not in by_id or name == t["id"] for name in required)):
            raise RouteError("INVALID_TEST_DEPENDENCIES")
        for name in required:
            if int(by_id[name]["tier"][1]) > int(t["tier"][1]):
                # Preserve the established V2 diagnostic for the V0 boundary.
                raise RouteError("V2_TIER_ORDER" if not legacy and t["tier"] == "V0"
                                 and by_id[name]["tier"] == "V1" else "DEPENDENCY_TIER_ORDER")
    def visit(name, active, done):
        if name in active:
            raise RouteError("CYCLIC_TEST_DEPENDENCIES")
        if name in done:
            return
        active.add(name)
        for dep in by_id[name].get("requires", []):
            visit(dep, active, done)
        active.remove(name)
        done.add(name)
    done = set()
    for name in names:
        visit(name, set(), done)

    # Optional superset declarations (e.g. full suite superseding single-file suites).
    for t in tests:
        sup = t.get("supersedes", [])
        if (not isinstance(sup, list) or len(sup) > 24
                or any(not isinstance(name, str) for name in sup)
                or len(set(sup)) != len(sup)
                or any(name not in by_id or name == t["id"] for name in sup)):
            raise RouteError("INVALID_SUPERSEDES")
        for name in sup:
            if int(t["tier"][1]) < int(by_id[name]["tier"][1]):
                raise RouteError("V2_TIER_ORDER" if not legacy and t["tier"] == "V0"
                                 and by_id[name]["tier"] == "V1" else "INVALID_SUPERSEDES")
    def visit_sup(name, active, sup_done):
        if name in active:
            raise RouteError("INVALID_SUPERSEDES")
        if name in sup_done:
            return
        active.add(name)
        for sub in by_id[name].get("supersedes", []):
            visit_sup(sub, active, sup_done)
        active.remove(name)
        sup_done.add(name)
    sup_done = set()
    for name in names:
        visit_sup(name, set(), sup_done)

    return names


def validate(config):
    """Legacy catalog wrapper; native V2 does not call this entry."""
    if not isinstance(config, dict) or config.get("contract") != CONTRACT:
        raise RouteError("INVALID_CAPABILITIES_CONTRACT")
    names = _validate_lane_declarations(config.get("tests"), config.get("documentation_paths", []),
                                        legacy=True)
    if type(config.get("fallback_satisfies_ready", False)) is not bool:
        raise RouteError("INVALID_FALLBACK_COVERAGE_POLICY")
    fallback = config.get("fallback_tests", [])
    if config.get("fallback_satisfies_ready") and not fallback:
        raise RouteError("FALLBACK_COVERAGE_WITHOUT_TESTS")
    if (not isinstance(fallback, list)
            or any(not isinstance(name, str) for name in fallback)
            or len(set(fallback)) != len(fallback)
            or any(name not in names for name in fallback)):
        raise RouteError("INVALID_FALLBACK")
    return config


def read_catalog(repo, base, path, source):
    if not safe_path(path):
        raise RouteError("INVALID_CONFIG_PATH")
    if source in ("base", "head"):
        try:
            raw = git(repo, "show", base + ":" + path)
        except RouteError as exc:
            raise RouteError(
                f"CONFIG_NOT_FOUND_AT_REF: {base}:{path} "
                "(use --config-source file to preview an unmerged local catalog)"
            ) from exc
    else:
        cfg_file = repo / path
        if not cfg_file.is_file():
            raise RouteError(f"CONFIG_FILE_NOT_FOUND: {path}")
        raw = cfg_file.read_bytes()
    if len(raw) > 256000:
        raise RouteError("CONFIG_TOO_LARGE")
    try:
        return json.loads(raw), hashlib.sha256(raw).hexdigest()
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RouteError("INVALID_CONFIG_JSON") from exc



def load(repo, base, path, source):
    cfg, digest = read_catalog(repo, base, path, source)
    if isinstance(cfg, dict) and cfg.get("contract") == PREVIEW_CONTRACT:
        raise RouteError("V2_PREVIEW_ONLY_USE_PREVIEW")
    return validate(cfg), digest


# EG-CI01: inspection only. No new execution authority or replacement plan.
def _preview_patterns(value, *, docs=False, required=False):
    if (not isinstance(value, list) or len(value) > 256
            or (required and not value)
            or any(not isinstance(p, str) for p in value)
            or len(set(value)) != len(value)):
        raise RouteError("INVALID_V2_PATTERNS")
    for pattern in value:
        if pattern.startswith("!"):
            raise RouteError("V2_FILTER_RULE_REQUIRES_EXPLICIT_POLARITY")
        if docs:
            validate_doc_pattern(pattern)
        else:
            match(pattern, "example.py")
            if pattern in ("**", "*"):
                raise RouteError("V2_UNBOUNDED_PATTERN")
    return value



def preview_rule_patterns(config, rule, *, required=False):
    """Expand flat named inclusion groups without mutating the catalog."""
    patterns = _preview_patterns(rule.get("paths", []))
    groups = config.get("path_groups", {})
    refs = rule.get("path_groups", [])
    if (not isinstance(refs, list) or len(refs) > 48
            or any(not isinstance(name, str) or name not in groups for name in refs)
            or len(set(refs)) != len(refs)):
        raise RouteError("INVALID_V2_PATH_GROUP_REFERENCE")
    result = sorted(set(patterns) | {p for name in refs for p in groups[name]})
    return _preview_patterns(result, required=required)


def preview_statuses(value):
    if (not isinstance(value, list) or any(x not in CHANGE_STATUSES for x in value)
            or len(set(value)) != len(value)):
        raise RouteError("INVALID_V2_CHANGE_STATUSES")
    return value


def preview_structured_rules(config, lane, field):
    rules = lane.get(field, [])
    if not isinstance(rules, list) or len(rules) > 24:
        raise RouteError("INVALID_V2_FILTER_RULES")
    result = []
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict) or set(rule) - {"paths", "path_groups", "statuses"}:
            raise RouteError("INVALID_V2_FILTER_RULE")
        patterns = preview_rule_patterns(config, rule, required=True)
        statuses = preview_statuses(rule.get("statuses", []))
        if "statuses" in rule and not statuses:
            raise RouteError("EMPTY_V2_FILTER_RULE_STATUSES")
        result.append({"rule": f"{field}[{i}]", "patterns": patterns,
                       "statuses": sorted(statuses)})
    return result


def preview_lane_filters(config, lane):
    """Compile old shorthand and explicit rules into a single event predicate."""
    patterns = preview_rule_patterns(config, lane)
    statuses = preview_statuses(lane.get("change_statuses", []))
    excludes = lane.get("exclude_paths", [])
    if (not isinstance(excludes, list) or len(excludes) > 24
            or any(not isinstance(p, str) for p in excludes)):
        raise RouteError("INVALID_EXCLUDE_PATHS")
    _preview_patterns(excludes)
    include = preview_structured_rules(config, lane, "include_rules")
    exclude = preview_structured_rules(config, lane, "exclude_rules")
    if lane["scope"] == "full":
        if patterns or lane.get("path_groups") or include or exclude or excludes or statuses or lane.get("include_docs", False):
            raise RouteError("V2_FULL_SCOPE_MUST_BE_EXPLICIT")
    elif not patterns and not include:
        raise RouteError("MISSING_V2_POSITIVE_FILTER")
    if patterns:
        include.insert(0, {"rule": "paths/path_groups", "patterns": patterns, "statuses": []})
    if excludes:
        exclude.insert(0, {"rule": "exclude_paths", "patterns": sorted(excludes), "statuses": []})
    # Bound the fully expanded rule set as well as each individual declaration.
    if sum(len(rule["patterns"]) for rule in include + exclude) > 512:
        raise RouteError("V2_FILTER_PATTERN_BUDGET")
    return {"include": include, "exclude": exclude, "statuses": sorted(statuses)}


def preview_lane_patterns(config, lane):
    """Return all positive patterns for legacy validation, not routing."""
    filters = preview_lane_filters(config, lane)
    return sorted({p for rule in filters["include"] for p in rule["patterns"]})


def preview_filter_evidence(record, filters):
    """Evaluate each distinct status independently, with final exclusion.

    Path matching is shared across status checks. Preserve path candidates
    even if a status constraint or exclusion prevents acceptance.
    """
    path = record["path"]
    statuses = sorted(set(record.get("statuses") or ["unknown"]))
    if any(status not in CHANGE_STATUSES for status in statuses):
        raise RouteError("INVALID_PREVIEW_CHANGE_STATUS")

    def path_matches(rules):
        result = []
        for rule in rules:
            patterns = [p for p in rule["patterns"] if match(p, path)]
            if patterns:
                result.append({"rule": rule["rule"], "patterns": patterns,
                               "statuses": list(rule["statuses"])})
        return result

    def status_matches(rules, status):
        return [{"rule": rule["rule"], "patterns": rule["patterns"]} for rule in rules
                if not rule["statuses"] or status in rule["statuses"]]

    path_includes = path_matches(filters["include"])
    path_excludes = path_matches(filters["exclude"])
    evidence = []
    for status in statuses:
        if filters["statuses"] and status not in filters["statuses"]:
            hit = {"status": status, "matched": False, "reason": "LANE_STATUS_NOT_MATCHED",
                   "includes": [], "excludes": []}
        else:
            includes = status_matches(path_includes, status)
            excludes = status_matches(path_excludes, status)
            accepted = bool(includes) and not excludes
            hit = {"status": status, "matched": accepted,
                   "reason": "MATCHED" if accepted else "EXCLUDED" if excludes else "NO_POSITIVE_MATCH",
                   "includes": includes, "excludes": excludes}
        if not hit["matched"] and path_includes:
            hit["include_candidates"] = path_includes
        evidence.append(hit)
    return evidence



def preview_filter_match(record, patterns, excludes=(), statuses=()):
    """Compatibility helper for the simple positive/final-exclusion predicate."""
    filters = {"include": [{"rule": "paths/path_groups", "patterns": patterns, "statuses": []}],
               "exclude": [{"rule": "exclude_paths", "patterns": excludes, "statuses": []}],
               "statuses": statuses}
    return any(hit["matched"] for hit in preview_filter_evidence(record, filters))


def preview_change_events(repo, base, head, changed, include_worktree=False, *, entries=None):
    """Keep Git status and rename/copy endpoints, including local-only additions."""
    events = {}
    def add(path, status, raw, peer=None):
        item = {"status": status, "git_status": raw}
        if peer is not None:
            item["peer"] = peer
        if item not in events.setdefault(path, []):
            events[path].append(item)
    for raw, names in (entries if entries is not None else
                       _diff_name_status_entries(repo, base, head, include_worktree)):
        code = raw[0]
        if code in ("R", "C"):
            add(names[0], "deleted" if code == "R" else "copied_from", raw, names[1])
            add(names[1], "added", raw, names[0])
        else:
            add(names[0], {"A": "added", "M": "modified", "D": "deleted", "T": "type_changed"}
                .get(code, "unknown"), raw)
    if include_worktree:
        raw = git(repo, "ls-files", "--others", "--exclude-standard", "-z")
        try:
            untracked = [p.decode("utf-8", "strict") for p in raw.split(b"\0") if p]
        except UnicodeError as exc:
            raise RouteError("INVALID_PATH_ENCODING") from exc
        if any(not safe_path(path) for path in untracked):
            raise RouteError("UNSAFE_UNTRACKED_PATH")
        for path in untracked:
            add(path, "added", "UNTRACKED")
    if set(events) != set(changed):
        raise RouteError("PREVIEW_CHANGESET_MISMATCH")
    return events


def _committed_name_status_snapshot(repo, base, head):
    """One validated immutable-commit diff; no process cache or worktree reuse."""
    entries = _diff_name_status_entries(repo, base, head)
    changed = changes(repo, base, head, entries=entries)
    return changed, entries


def validate_preview_catalog(config):
    """Validate V1 unchanged, or V2 draft declarations strictly as data."""
    if not isinstance(config, dict):
        raise RouteError("INVALID_CAPABILITIES_CONTRACT")
    if config.get("contract") == CONTRACT:
        return validate(config)
    if config.get("contract") != PREVIEW_CONTRACT:
        raise RouteError("INVALID_CAPABILITIES_CONTRACT")
    mode = config.get("mode")
    if mode not in ("domain", "lightweight"):
        raise RouteError("INVALID_V2_MODE")
    common = {"contract", "mode", "documentation_paths", "classification", "tests", "minimum_levels", "path_groups"}
    allowed = common | ({"domains"} if mode == "domain" else {"adapter", "adapter_options"})
    if set(config) - allowed:
        raise RouteError("UNKNOWN_V2_CATALOG_FIELD")
    _preview_patterns(config.get("documentation_paths", []), docs=True)
    groups = config.get("path_groups", {})
    if (not isinstance(groups, dict) or len(groups) > 48
            or any(not isinstance(name, str) or not ID.fullmatch(name) for name in groups)):
        raise RouteError("INVALID_V2_PATH_GROUPS")
    for patterns in groups.values():
        _preview_patterns(patterns, required=True)
    classification = config.get("classification", {})
    if not isinstance(classification, dict) or set(classification) - set(PREVIEW_EXPLICIT_KINDS):
        raise RouteError("INVALID_V2_CLASSIFICATION")
    for kind, patterns in classification.items():
        _preview_patterns(patterns, required=True)
        if kind == "DOCUMENTATION" and any("*" in p or "?" in p or not descriptive_doc(p) for p in patterns):
            raise RouteError("V2_DOCUMENTATION_OVERRIDE_REQUIRES_EXACT_TEXT_PATH")
    minimum_levels = config.get("minimum_levels", [])
    if not isinstance(minimum_levels, list) or len(minimum_levels) > 128:
        raise RouteError("INVALID_V2_MINIMUM_LEVELS")
    for rule in minimum_levels:
        if not isinstance(rule, dict) or set(rule) != {"paths", "minimum_level"}:
            raise RouteError("INVALID_V2_MINIMUM_LEVEL_RULE")
        _preview_patterns(rule["paths"], required=True)
        levels = rule["minimum_level"]
        if (not isinstance(levels, dict) or not levels
                or set(levels) - set(VALID_LANE_STAGES)
                or any(level not in ("V0", "V1", "V2", "V3") for level in levels.values())):
            raise RouteError("INVALID_V2_MINIMUM_LEVEL")
    domain_ids = set()
    if mode == "domain":
        domains = config.get("domains")
        if not isinstance(domains, list) or not 1 <= len(domains) <= 48:
            raise RouteError("INVALID_V2_DOMAINS")
        for domain in domains:
            if not isinstance(domain, dict) or set(domain) - {"id", "paths", "public_contracts", "contract_consumers"}:
                raise RouteError("INVALID_V2_DOMAIN")
            name = domain.get("id")
            if not isinstance(name, str) or not ID.fullmatch(name) or name in domain_ids:
                raise RouteError("INVALID_V2_DOMAIN_ID")
            domain_ids.add(name)
            _preview_patterns(domain.get("paths"), required=True)
            _preview_patterns(domain.get("public_contracts", []))
        for domain in domains:
            consumers = domain.get("contract_consumers", {})
            if (not isinstance(consumers, dict)
                    or set(consumers) - (domain_ids - {domain["id"]})):
                raise RouteError("INVALID_V2_CONTRACT_CONSUMERS")
            for patterns in consumers.values():
                _preview_patterns(patterns, required=True)
                if set(patterns) - set(domain.get("public_contracts", [])):
                    raise RouteError("V2_CONSUMER_CONTRACT_NOT_DECLARED")
    else:
        if config.get("adapter") not in PREVIEW_ADAPTERS:
            raise RouteError("INVALID_V2_ADAPTER")
        options = config.get("adapter_options", {})
        if not isinstance(options, dict) or set(options) - {"root", "project", "scheme", "test_target"}:
            raise RouteError("INVALID_V2_ADAPTER_OPTIONS")
        for key, val in options.items():
            if not isinstance(val, str) or not val or len(val) > 256 or val.startswith("-"):
                raise RouteError("INVALID_V2_ADAPTER_OPTION")
            if key in ("root", "project"):
                if val != "." and not safe_path(val):
                    raise RouteError("INVALID_V2_ADAPTER_OPTION")
            elif not re.fullmatch(r"[A-Za-z0-9_. -]+", val):
                raise RouteError("INVALID_V2_ADAPTER_OPTION")
    tests = config.get("tests", [])
    if not isinstance(tests, list) or len(tests) > 48 or (mode == "domain" and not tests):
        raise RouteError("INVALID_V2_TEST_CATALOG")
    declarations = []
    tiers = {}
    allowed_lane = {"id", "tier", "scope", "domains", "paths", "runner", "command",
                    "setup", "cwd", "timeout_minutes", "fork_safe", "requires", "supersedes",
                    "stages", "exclude_paths", "include_docs", "integration_trigger",
                    "path_groups", "change_statuses", "include_rules", "exclude_rules"}
    for lane in tests:
        if not isinstance(lane, dict) or set(lane) - allowed_lane:
            raise RouteError("INVALID_V2_TEST_ENTRY")
        scope, tier = lane.get("scope"), lane.get("tier")
        if scope not in PREVIEW_SCOPES or tier not in ("V0", "V1", "V2", "V3"):
            raise RouteError("INVALID_V2_SCOPE_OR_TIER")
        members = lane.get("domains", [])
        if (not isinstance(members, list) or any(not isinstance(n, str) for n in members)
                or len(set(members)) != len(members) or set(members) - domain_ids):
            raise RouteError("INVALID_V2_TEST_DOMAINS")
        if mode == "domain" and scope in ("module", "domain", "integration") and not members:
            raise RouteError("V2_TEST_DOMAIN_REQUIRED")
        if mode == "lightweight" and scope == "domain":
            raise RouteError("V2_DOMAIN_SCOPE_REQUIRES_DOMAIN_MODE")
        if "integration_trigger" in lane and (mode != "domain" or scope != "integration"
                or len(members) < 2 or lane["integration_trigger"] not in INTEGRATION_TRIGGERS):
            raise RouteError("INVALID_V2_INTEGRATION_TRIGGER")
        patterns = preview_lane_patterns(config, lane)
        # Normalize only the effective path declaration; native V0 remains V0.
        declaration = {**lane, "paths": patterns}
        if scope == "full" and not declaration.get("paths"):
            declaration["paths"] = ["**"]  # validation only; never selected or executed
        declarations.append(declaration)
        name = lane.get("id")
        if not isinstance(name, str) or not ID.fullmatch(name) or name in tiers:
            raise RouteError("DUPLICATE_OR_INVALID_TEST_ID")
        tiers[name] = int(tier[1])
    if declarations:
        _validate_lane_declarations(declarations, [])
        full_ids = {lane["id"] for lane in tests if lane["scope"] == "full"}
        for lane in tests:
            if lane["scope"] != "full":
                if set(lane.get("requires", [])) & full_ids:
                    raise RouteError("V2_IMPLICIT_FULL_DEPENDENCY")
                if set(lane.get("supersedes", [])) & full_ids:
                    raise RouteError("V2_NON_FULL_SUPERSEDES_FULL")
            for key in ("requires", "supersedes"):
                if any(tiers[dep] > tiers[lane["id"]] for dep in lane.get(key, [])):
                    raise RouteError("V2_TIER_ORDER")
    return config


def preview_executable_paths(repo, base, head, changed, include_worktree=False, *, tree_reads=None):
    """Preserve executable mode evidence from both ends and the local index/worktree."""
    changed = set(changed)
    if not changed:
        return []
    compare_ref = git(repo, "merge-base", base, head).decode().strip() if base != head else base
    executable = set()
    # Use NUL-delimited metadata, not filesystem contents or shell path expansion.
    sources = [(_committed_tree_raw(repo, ref, tree_reads) if tree_reads is not None
                else git(repo, "ls-tree", "-r", "-z", ref))
               for ref in {compare_ref, head}]
    if include_worktree:
        sources.append(git(repo, "ls-files", "--stage", "-z"))
    for raw in sources:
        if raw and not raw.endswith(b"\0"):
            raise RouteError("TRUNCATED_MODE_EVIDENCE")
        for record in (x for x in raw.split(b"\0") if x):
            try:
                meta, path_bytes = record.split(b"\t", 1)
                mode = meta.split(b" ", 1)[0]
                path = path_bytes.decode("utf-8", "strict")
            except (UnicodeError, ValueError) as exc:
                raise RouteError("INVALID_MODE_EVIDENCE") from exc
            if path in changed and mode == b"100755":
                executable.add(path)
    if include_worktree:
        for path in changed:
            try:
                mode = (repo / path).lstat().st_mode
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise RouteError("INVALID_WORKTREE_MODE") from exc
            if stat.S_ISREG(mode) and mode & 0o111:
                executable.add(path)
    return sorted(executable)


def _preview_builtin_kind(path, name, parts):
    """Known control/configuration paths take precedence over descriptive text."""
    if parts[0] == ".github" and (name.endswith((".yml", ".yaml", ".json")) or name == "codeowners"):
        return "CI_CONFIG", "ci_control_path"
    if name in ("agents.md", "skill.md") or (parts[0] in ("skills", "rules") and descriptive_doc(path)):
        return "GOVERNANCE_CONTRACT", "behavior_instruction"
    if (name in ("package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
                 "pyproject.toml", "poetry.lock", "uv.lock", "package.swift", "package.resolved",
                 "cargo.toml", "cargo.lock", "go.mod", "go.sum", "gemfile", "gemfile.lock",
                 "pom.xml", "build.gradle", "build.gradle.kts")
            or re.fullmatch(r"(?:requirements|constraints)(?:[-_.][a-z0-9_.-]+)?\.(?:txt|in)", name)
            or (parts[-2:-1] in (["requirements"], ["constraints"]) and name.endswith((".txt", ".in")))):
        return "DEPENDENCY", "known_manifest_or_lockfile"
    if (name in ("pytest.ini", "tox.ini", "tsconfig.test.json", "tsconfig.spec.json")
            or re.fullmatch(r"(?:playwright|vitest|jest|cypress|karma)\.config\.[a-z0-9]+", name)
            or re.fullmatch(r"tsconfig\.(?:test|tests|spec|e2e)(?:\.[a-z0-9_-]+)?\.json", name)):
        return "TEST_CONFIG", "known_test_configuration"
    if (name in ("conftest.py", "test_helper.py", "test_helpers.py", "test_setup.py")
            or any(part in ("fixtures", "__fixtures__", "testutils", "test_utils", "testsupport")
                   for part in parts[:-1])):
        return "TEST_INFRASTRUCTURE", "known_test_infrastructure"
    if (name in ("makefile", "dockerfile", "cmakelists.txt", "project.pbxproj", "setup.cfg",
                 "setup.py", "tsconfig.json")
            or name.startswith("dockerfile.")
            or re.fullmatch(r"tsconfig\.[a-z0-9_.-]+\.json", name)
            or re.fullmatch(r"(?:vite|webpack|rollup|esbuild|babel|eslint|next|svelte)\.config\.[a-z0-9]+", name)):
        return "BUILD_CONFIG", "known_build_configuration"
    # A prose spec directory is not a test suite; Swift target naming is case-sensitive
    # evidence rather than an arbitrary lowercase suffix (e.g. src/contests/).
    original_parts = path.split("/")
    explicit_test_dir = any(part in ("test", "tests", "__tests__", "selftests", "e2e")
                            for part in parts[:-1])
    swift_test_target = any(part.endswith("Tests") for part in original_parts[:-1])
    source_like = name.endswith((".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
                                 ".mts", ".cts", ".swift", ".go", ".rs", ".sh"))
    if (explicit_test_dir or swift_test_target
            or (source_like and (any(part in ("spec", "specs") for part in parts[:-1])
                                or name.startswith("test_")
                                or re.search(r"(?:_test|[.]test|[.]spec)[.](?:py|js|jsx|mjs|cjs|ts|tsx|mts|cts|swift|go|rs|sh)$", name)
                                or original_parts[-1].endswith("Tests.swift")))):
        return "TEST_ONLY", "test_path_convention"
    return None, None


def classify_preview_path(config, path, *, nonregular=False, executable=False, removed=False):
    """Classify evidence without authorizing a test selection or exemption."""
    if not safe_path(path):
        raise RouteError("UNSAFE_PATH")
    name = path.rsplit("/", 1)[-1].lower()
    parts = path.lower().split("/")
    v2 = config.get("contract") == PREVIEW_CONTRACT
    owners, boundaries = [], []
    if v2 and config["mode"] == "domain":
        for domain in config["domains"]:
            if any(match(p, path) for p in domain["paths"]):
                owners.append(domain["id"])
            if any(match(p, path) for p in domain.get("public_contracts", [])):
                boundaries.append(domain["id"])
    candidates = sorted(set(owners) | set(boundaries))
    explicit = sorted(kind for kind, patterns in config.get("classification", {}).items()
                      if any(match(p, path) for p in patterns)) if v2 else []
    builtin, builtin_reason = _preview_builtin_kind(path, name, parts)
    flags = set(explicit) - {"DOCUMENTATION"}
    if builtin:
        flags.add(builtin)
    if boundaries:
        flags.add("PUBLIC_CONTRACT")
    doc = descriptive_doc(path)
    doc_override = "DOCUMENTATION" in explicit
    # Impact attributes are additive; contradictory structural kinds are not.
    structural = set(explicit) - set(IMPACT_ONLY_KINDS) - {"DOCUMENTATION"}
    if builtin:
        structural.add(builtin)
    conflict = (len(structural) > 1
                or (doc_override and (bool(flags) or not doc or executable or nonregular)))
    primary = next(iter(structural)) if len(structural) == 1 else None
    if nonregular:
        kind, reason = "UNKNOWN", "nonregular_git_mode"
    elif doc and executable:
        kind, reason = "UNKNOWN", "executable_descriptive_file"
    elif builtin and builtin != "TEST_ONLY":
        kind, reason = builtin, builtin_reason
    elif conflict:
        kind, reason = "UNKNOWN", "conflicting_explicit_classification"
    elif primary and primary != "TEST_ONLY":
        kind, reason = primary, "explicit_catalog_classification"
    elif "PUBLIC_CONTRACT" in flags:
        kind, reason = "PUBLIC_CONTRACT", "declared_domain_contract" if boundaries else "explicit_catalog_classification"
    elif "SHARED_RUNTIME" in flags:
        kind, reason = "SHARED_RUNTIME", "explicit_catalog_classification"
    elif "SECURITY" in flags:
        kind, reason = "SECURITY", "explicit_catalog_classification"
    elif primary:
        kind, reason = primary, "explicit_catalog_classification"
    elif builtin:
        kind, reason = builtin, builtin_reason
    elif doc_override:
        kind, reason = "DOCUMENTATION", "explicit_descriptive_document_candidate"
    elif doc and re.search(r"(?:^|[-_.])(?:contract|schema|runbook|policy|spec|workflow|authority|"
                           r"security|migration|architecture|decisions?|boundary|readiness|baseline|adr)"
                           r"(?:[-_.]|$)", name):
        kind, reason = "UNKNOWN", "semantic_document_requires_classification"
    elif doc and (any(match(p, path) for p in config.get("documentation_paths", []))
                  or (v2 and "/" not in path and name in ROOT_DOCS)):
        kind, reason = "DOCUMENTATION", "descriptive_document_candidate"
    elif name.endswith((".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".swift",
                        ".go", ".rs", ".java", ".kt", ".sh", ".c", ".h", ".cpp")):
        kind, reason = "IMPLEMENTATION", "source_extension"
    else:
        kind, reason = "UNKNOWN", "no_reliable_classification"
    return {"path": path, "kind": kind, "reason": reason,
            "impact_flags": sorted(flags), "declared_kinds": explicit,
            "classification_conflict": conflict,
            "domain_candidates": candidates, "owner_candidates": sorted(owners),
            "contract_domains": sorted(boundaries),
            "ownership_status": ("AMBIGUOUS" if len(candidates) > 1 else
                                 "SINGLE_CANDIDATE" if candidates else "UNRESOLVED"),
            "removed": removed, "nonregular": nonregular, "executable": executable}


def classification_preview(config, changed, base, head, digest, *, nonregular_paths=(),
                           removed_paths=(), executable_paths=(), change_events=None):
    validate_preview_catalog(config)
    nonregular, removed, executable = set(nonregular_paths), set(removed_paths), set(executable_paths)
    records = [classify_preview_path(config, path, nonregular=path in nonregular,
                                     removed=path in removed, executable=path in executable)
               for path in sorted(set(changed))]
    for record in records:
        events = (change_events or {}).get(record["path"], [])
        record["change_events"] = events
        record["statuses"] = sorted({event["status"] for event in events}) or [
            "deleted" if record["removed"] else "unknown"]
    return {"contract": PREVIEW_REPORT, "catalog_contract": config["contract"],
            "mode": config.get("mode") if config["contract"] == PREVIEW_CONTRACT else "legacy-v1",
            "base": base, "head": head, "config_sha256": digest,
            "changes": records, "coverage": "PREVIEW_ONLY", "test_status": "NOT_RUN",
            "execution_allowed": False, "review_required": True,
            "full_suite_claim": False}



def _domain_preview_stages(lane):
    if lane["tier"] == "V0":
        return tuple(lane.get("stages", VALID_LANE_STAGES))
    return effective_stages(lane)


def domain_plan_preview(config, classification, *, stage="ready", scope="affected",
                        domain="", focused="", source_trust="internal"):
    if not isinstance(config, dict) or config.get("mode") != "domain":
        raise RouteError("DOMAIN_PLAN_REQUIRES_V2_DOMAIN")
    return _affected_plan_preview(config, classification, stage=stage, scope=scope,
                                  domain=domain, focused=focused, source_trust=source_trust)


def _propagate_blocked_prerequisites(lanes, reasons, blocked):
    """Propagate along reverse edges once, preserving original block reasons."""
    dependents = {}
    for lid in reasons:
        for dep in lanes[lid].get("requires", []):
            dependents.setdefault(dep, []).append(lid)
    pending = list(blocked)
    for dep in pending:
        for lid in dependents.get(dep, []):
            if lid not in blocked:
                blocked[lid] = "PREREQUISITE_BLOCKED"
                pending.append(lid)


def _affected_plan_preview(config, classification, *, stage="ready", scope="affected",
                           domain="", focused="", source_trust="internal"):
    """Shared read-only V2 routing; never returns a command, matrix or readiness PASS.

    Affected paths are matched individually. Consumers are one-hop contract
    declarations, not a recursive expansion of every test in those Domains.
    """
    validate_preview_catalog(config)
    if config.get("contract") != PREVIEW_CONTRACT:
        raise RouteError("PLAN_PREVIEW_REQUIRES_V2")
    is_domain = config["mode"] == "domain"
    if not is_domain and scope == "domain":
        raise RouteError("DOMAIN_SCOPE_REQUIRES_DOMAIN_MODE")
    if (stage not in ("draft", "none", *VALID_LANE_STAGES)
            or scope not in DOMAIN_PREVIEW_SCOPES or source_trust not in ("internal", "fork")):
        raise RouteError("INVALID_DOMAIN_PREVIEW_REQUEST")
    domains = {item["id"]: item for item in config.get("domains", [])}
    lanes = {item["id"]: item for item in config.get("tests", [])}
    lane_filters = {lid: preview_lane_filters(config, lane) for lid, lane in lanes.items()}
    if (scope == "domain" and domain not in domains
            or scope != "domain" and domain
            or scope == "focused" and focused not in lanes
            or scope != "focused" and focused):
        raise RouteError("INVALID_DOMAIN_PREVIEW_TARGET")
    if scope == "focused" and lanes[focused]["scope"] == "full":
        raise RouteError("FULL_SCOPE_REQUIRES_EXPLICIT_FULL")
    reasons = {}
    issues = []
    evidence = []
    matched = {}
    filter_hits = {}
    filter_rejections = {}
    filter_rejection_counts = {}
    integration_matches = {}
    deferred = stage in ("draft", "none")

    def issue(code, **fields):
        issues.append({"code": code, **fields})

    def add(lid, reason, **fields):
        item = {"reason": reason, **fields}
        if item not in reasons.setdefault(lid, []):
            reasons[lid].append(item)

    for record in classification["changes"]:
        path = record["path"]
        owners = set(record["owner_candidates"])
        contracts = set(record["contract_domains"])
        flags = set(record["impact_flags"]) | {record["kind"]}
        direct = owners | contracts
        contract_edges = {(owner, consumer) for owner in contracts
                          for consumer, patterns in domains[owner].get("contract_consumers", {}).items()
                          if any(match(pattern, path) for pattern in patterns)}
        consumers = {consumer for _, consumer in contract_edges}
        impacted = direct | consumers
        # Preview-only defaults. A higher matched lane remains selected;
        # these minimums diagnose insufficient coverage rather than cap depth.
        if flags & {"PUBLIC_CONTRACT", "SHARED_RUNTIME", "SECURITY", "DEPENDENCY",
                    "TEST_INFRASTRUCTURE", "TEST_CONFIG"}:
            minimum = 2
        elif flags & {"GOVERNANCE_CONTRACT", "CI_CONFIG", "BUILD_CONFIG", "DOCUMENTATION"}:
            minimum = 0
        else:
            minimum = 1
        baseline_minimum = minimum
        # Broad source policies must not accidentally promote descriptive
        # documentation to business testing. A deliberate exact-path policy can.
        ordinary_doc = record["kind"] == "DOCUMENTATION" and not flags - {"DOCUMENTATION"}
        policy_levels = [rule["minimum_level"][stage] for rule in config.get("minimum_levels", [])
                         if stage in rule["minimum_level"]
                         and (path in rule["paths"] if ordinary_doc
                              else any(match(pattern, path) for pattern in rule["paths"]))]
        minimum = max([minimum] + [int(level[1]) for level in policy_levels])
        unknown_event = any(event["status"] == "unknown" for event in record.get("change_events", []))
        unresolved = bool(record["kind"] == "UNKNOWN" or record["classification_conflict"]
                          or unknown_event or record["nonregular"] or len(owners) > 1
                          or (len(contracts) > 1 and not owners)
                          or (bool(owners) and bool(contracts) and not contracts <= owners))
        doc_candidate = (record["kind"] == "DOCUMENTATION" and not unresolved
                         and minimum == 0 and not record["executable"]
                         and not flags - {"DOCUMENTATION"})
        if is_domain and not direct and not doc_candidate and flags & {"IMPLEMENTATION", "PUBLIC_CONTRACT",
                                                          "SHARED_RUNTIME", "SECURITY",
                                                          "TEST_ONLY", "TEST_INFRASTRUCTURE"}:
            unresolved = True
        item = {"path": path, "statuses": sorted(set(record.get("statuses") or ["unknown"])),
                "direct_domains": sorted(direct),
                "consumer_domains": sorted(consumers - direct),
                "minimum_level": "V" + str(minimum),
                "baseline_minimum_level": "V" + str(baseline_minimum),
                "matched_policy_levels": sorted(set(policy_levels)),
                "documentation_candidate": doc_candidate,
                "unresolved": unresolved}
        evidence.append(item)
        if scope not in ("affected", "full") or deferred:
            continue
        if unresolved:
            issue("UNRESOLVED_CHANGE", path=path)
            if unknown_event:
                issue("UNRESOLVED_GIT_STATUS", path=path)
            continue
        hits = []
        for lid, lane in lanes.items():
            members = set(lane.get("domains", []))
            if lane["scope"] in ("full", "focused"):
                continue
            if doc_candidate and (not lane.get("include_docs", False) or lane["tier"] != "V0"):
                continue
            hits_for_status = preview_filter_evidence(record, lane_filters[lid])
            if not any(hit["matched"] for hit in hits_for_status):
                if any(hit.get("include_candidates") for hit in hits_for_status):
                    filter_rejection_counts[lid] = filter_rejection_counts.get(lid, 0) + 1
                    rejected = filter_rejections.setdefault(lid, [])
                    if len(rejected) < 32:
                        rejected.append({"path": path, "events": hits_for_status})
                continue
            filter_hits[lid, path] = hits_for_status
            if stage not in _domain_preview_stages(lane):
                continue
            if lane["scope"] == "integration" and len(members) > 1:
                if not doc_candidate and members & impacted:
                    contract_edge = any(owner in members and consumer in members
                                        for owner, consumer in contract_edges)
                    integration_matches.setdefault(lid, []).append(
                        (path, members & impacted, contract_edge))
                continue
            if members and not members <= impacted:
                continue
            hits.append(lid)
            add(lid, "affected_path", path=path, domains=sorted(members))
        matched[path] = hits

    # All strategies use paths matched by THIS lane; default is all_affected.
    for lid, matches in integration_matches.items():
        lane = lanes[lid]
        members = set(lane["domains"])
        trigger = lane.get("integration_trigger", "all_affected")
        if trigger == "contract_impact":
            matches = [entry for entry in matches if entry[2]]
        if not matches:
            continue
        if trigger == "all_affected" and not members <= set().union(*(impacts for _, impacts, _ in matches)):
            continue
        for path, impacts, _ in matches:
            matched[path].append(lid)
            add(lid, "integration_path", path=path, domains=sorted(impacts))

    if not deferred:
        if scope == "domain":
            for lid, lane in lanes.items():
                if (lane["scope"] not in ("full", "focused")
                        and set(lane.get("domains", [])) == {domain}
                        and stage in _domain_preview_stages(lane)):
                    add(lid, "explicit_domain", domain=domain)
            if not reasons:
                issue("NO_DOMAIN_LANES", domain=domain)
        elif scope == "focused":
            if stage in _domain_preview_stages(lanes[focused]):
                add(focused, "explicit_focused")
            else:
                issue("LANE_STAGE_INELIGIBLE", lane=focused)
        elif scope == "full":
            for lid, lane in lanes.items():
                if stage in _domain_preview_stages(lane):
                    add(lid, "explicit_full")
            if not any(lanes[lid]["scope"] == "full" for lid in reasons):
                issue("NO_ELIGIBLE_FULL_LANE")

    # Expand only declared prerequisites. A lane cannot survive an ineligible
    # prerequisite (including fork safety); no hidden stage or Full override.
    blocked = {}
    def expand(lid):
        lane = lanes[lid]
        if stage not in _domain_preview_stages(lane):
            blocked[lid] = "LANE_STAGE_INELIGIBLE"
        elif source_trust == "fork" and not lane.get("fork_safe", False):
            blocked[lid] = "FORK_UNSAFE"
        elif scope != "full" and lane["scope"] == "full":
            blocked[lid] = "FULL_SCOPE_REQUIRES_EXPLICIT_FULL"
        for dep in lane.get("requires", []):
            new = dep not in reasons
            add(dep, "prerequisite", required_by=lid)
            if new:
                expand(dep)
    for lid in list(reasons):
        expand(lid)
    _propagate_blocked_prerequisites(lanes, reasons, blocked)
    for lid, code in sorted(blocked.items()):
        issue(code, lane=lid)
    # Do not run standalone prerequisites of a blocked root merely because
    # they were discovered during dependency expansion.
    roots = {lid for lid, why in reasons.items()
             if any(x["reason"] != "prerequisite" for x in why)}
    selected_ids = set()
    def retain(lid):
        if lid in blocked or lid in selected_ids:
            return
        selected_ids.add(lid)
        for dep in lanes[lid].get("requires", []):
            retain(dep)
    for lid in sorted(roots):
        retain(lid)

    # No supersedes-based pruning until equivalence and path/domain coverage
    # can be verified in the later coverage-audit phase.
    if not deferred and scope in ("affected", "full"):
        for item in evidence:
            path = item["path"]
            if item["unresolved"]:
                continue
            ids = [lid for lid in matched.get(path, []) if lid in selected_ids]
            item["matched_lanes"] = ids
            if item["documentation_candidate"]:
                # Descriptive prose does not require Domain business coverage.
                # Any opted-in V0 check still has to satisfy its own prerequisites.
                continue
            minimum = int(item["minimum_level"][1])
            impacted = set(item["direct_domains"]) | set(item["consumer_domains"])
            # A global lane is not evidence of an owned Domain's business
            # coverage. Test prerequisites do not prove coverage of this path.
            for target in sorted(impacted) if impacted else [""]:
                eligible = [lid for lid in ids
                            if int(lanes[lid]["tier"][1]) >= minimum
                            and (target in lanes[lid].get("domains", []) if target
                                 else not lanes[lid].get("domains", []))]
                if not eligible:
                    issue("PATH_LEVEL_COVERAGE_MISSING", path=path,
                          domain=target or None, minimum_level=item["minimum_level"])
                else:
                    covered_statuses = {hit["status"] for lid in eligible
                                        for hit in filter_hits.get((lid, path), [])
                                        if hit["matched"]}
                    missing_statuses = sorted(set(item["statuses"]) - covered_statuses)
                    if missing_statuses:
                        issue("CHANGE_STATUS_COVERAGE_MISSING", path=path,
                              domain=target or None, minimum_level=item["minimum_level"],
                              statuses=missing_statuses)

    ordered = []
    remaining = set(selected_ids)
    while remaining:
        ready = [lid for lid in remaining if set(lanes[lid].get("requires", [])) <= set(ordered)]
        if not ready:
            raise RouteError("INVALID_DOMAIN_PREVIEW_DEPENDENCIES")
        lid = min(ready, key=lambda key: (int(lanes[key]["tier"][1]), key))
        remaining.remove(lid)
        ordered.append(lid)
    result = dict(classification)
    result.update(contract=DOMAIN_PLAN_PREVIEW if is_domain else LIGHTWEIGHT_PLAN_PREVIEW, scope=scope, stage=stage,
                  source_trust=source_trust, path_impacts=evidence, mapping_issues=issues,
                  selected=[{"id": lid, "tier": lanes[lid]["tier"], "scope": lanes[lid]["scope"],
                             "domains": lanes[lid].get("domains", []),
                             "requires": lanes[lid].get("requires", []),
                             "integration_trigger": (lanes[lid].get("integration_trigger", "all_affected")
                                                     if lanes[lid]["scope"] == "integration" and len(lanes[lid].get("domains", [])) > 1 else None),
                             "matched_files": sorted({why["path"] for why in reasons[lid] if "path" in why}),
                             "matched_count": len({why["path"] for why in reasons[lid] if "path" in why}),
                             "filter_evidence": [{"path": path, "events": filter_hits[lid, path]}
                                                 for path in sorted({why["path"] for why in reasons[lid] if "path" in why})],
                             "reasons": reasons[lid]} for lid in ordered],
                  excluded=[{"id": lid, "reason": blocked.get(lid,
                              "DEPENDENCY_ONLY_OF_BLOCKED_ROOT" if lid in reasons
                              else "DEFERRED" if deferred
                              else "FULL_SCOPE_NOT_REQUESTED" if lanes[lid]["scope"] == "full" and scope != "full"
                              else "FILTER_REJECTED" if lid in filter_rejections
                                   and not any(key[0] == lid for key in filter_hits)
                              else "NOT_SELECTED_FOR_SCOPE_STAGE_OR_IMPACT"),
                             "filter_rejections": filter_rejections.get(lid, []),
                             "filter_rejection_count": filter_rejection_counts.get(lid, 0),
                             "filter_rejections_truncated": filter_rejection_counts.get(lid, 0) > 32}
                            for lid in sorted(lanes) if lid not in selected_ids],
                  effective_level=max((lanes[lid]["tier"] for lid in ordered), default="V0"),
                  coverage="PREVIEW_ONLY", test_status="NOT_RUN",
                  execution_allowed=False, review_required=True, full_suite_claim=False)
    return result



def lightweight_test_candidates(config, classification, inventory):
    """Read-only filename-convention candidates, not executable test targets.

    Inventory is a set of regular paths from the tested commit. No candidate
    code is imported, run, or interpreted as a trusted command.
    """
    adapter = config["adapter"]
    root = config.get("adapter_options", {}).get("root", ".")
    suffixes = {
        "python-pytest": (".py",), "python-unittest": (".py",),
        "node": (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"),
        "swift-package": (".swift",), "swift-xcode": (".swift",),
        "shell": (".sh", ".bats"),
    }[adapter]
    def inside(path):
        return root == "." or path.startswith(root + "/")
    def test_file(path):
        name = path.rsplit("/", 1)[-1]
        kind, _ = _preview_builtin_kind(path, name.lower(), path.lower().split("/"))
        if not (inside(path) and name.lower().endswith(suffixes) and kind == "TEST_ONLY"):
            return False
        stem = Path(path).stem
        if adapter == "python-pytest":
            return stem.startswith("test_") or stem.endswith("_test")
        if adapter == "python-unittest":
            return stem.startswith("test")  # filename convention only, not discovery proof
        if adapter == "node":
            return (stem.endswith((".test", ".spec")) or "__tests__" in path.split("/")[:-1]
                    or stem.startswith("test-"))
        if adapter.startswith("swift-"):
            return stem.endswith(("Tests", "Test"))
        if adapter == "shell" and name.endswith(".bats"):
            return any(part in ("test", "tests", "selftests") for part in path.split("/")[:-1])
        return stem.startswith("test_") or stem.endswith("_test")
    def key(path, *, is_test=False):
        stem = Path(path).stem
        if adapter.startswith("python-"):
            stem = stem.replace("-", "_")
        if not is_test:
            return stem
        if adapter == "python-unittest":
            return stem.removeprefix("test_") if stem.startswith("test_") else stem.removeprefix("test")
        # Strip exactly one test-name marker. Stacked stripping may erase
        # part of the actual source name (WindowTestTests -> WindowTest).
        if adapter == "node":
            if stem.endswith(".test"):
                return stem.removesuffix(".test")
            if stem.endswith(".spec"):
                return stem.removesuffix(".spec")
            return stem.removeprefix("test-")
        if adapter.startswith("swift-"):
            return stem.removesuffix("Tests") if stem.endswith("Tests") else stem.removesuffix("Test")
        return stem.removeprefix("test_") if stem.startswith("test_") else stem.removesuffix("_test")
    available_set = set(inventory)
    available = sorted(available_set)
    if any(not safe_path(path) for path in available):
        raise RouteError("INVALID_CANDIDATE_INVENTORY")
    worktree_only = {record["path"] for record in classification["changes"]
                     if any(event["git_status"] == "UNTRACKED" for event in record.get("change_events", []))}
    removed_or_special = {record["path"] for record in classification["changes"]
                          if record["removed"] or record["nonregular"]
                          or any(event["status"] == "unknown" for event in record.get("change_events", []))}
    removed_or_special |= worktree_only
    by_key, source_by_key = {}, {}
    for path in available:
        if path in removed_or_special or not inside(path) or not path.lower().endswith(suffixes):
            continue
        if test_file(path):
            name_key = key(path, is_test=True)
            if name_key:
                by_key.setdefault(name_key, []).append(path)
        else:
            name = path.rsplit("/", 1)[-1]
            builtin, _ = _preview_builtin_kind(path, name.lower(), path.lower().split("/"))
            if builtin is None:
                source_by_key.setdefault(key(path), []).append(path)
    result = []
    for record in classification["changes"]:
        path = record["path"]
        kind = record["kind"]
        if (kind not in ("IMPLEMENTATION", "TEST_ONLY") or record["nonregular"]
                or record["classification_conflict"] or not inside(path)
                or any(event["status"] == "unknown" for event in record.get("change_events", []))
                or not path.lower().endswith(suffixes)):
            continue
        other_sources = []
        if record["removed"] and kind == "TEST_ONLY":
            candidates, status = [], "DELETED_TEST_REVIEW"
        elif kind == "TEST_ONLY":
            candidates = [path] if path in available_set and path not in removed_or_special and test_file(path) else []
            status = ("CHANGED_TEST_CANDIDATE" if candidates else
                      "WORKTREE_ONLY_TEST_REVIEW" if path in worktree_only else
                      "TEST_CONVENTION_UNVERIFIED" if path in available_set else "TEST_NOT_IN_COMMIT_INVENTORY")
        else:
            name_key = key(path)
            candidates = by_key.get(name_key, [])
            other_sources = sorted(set(source_by_key.get(name_key, [])) - {path})
            status = ("AMBIGUOUS_SOURCE_CANDIDATES" if candidates and other_sources else
                      "CONVENTION_CANDIDATE" if len(candidates) == 1 else
                      "AMBIGUOUS_TEST_CANDIDATES" if candidates else "TEST_MAPPING_REQUIRED")
        result.append({"path": path, "candidate_files": candidates, "status": status,
                       "other_source_candidates": other_sources, "coverage_proven": False})
    return result


def lightweight_plan_preview(config, classification, inventory, *, stage="ready",
                             scope="affected", focused="", source_trust="internal"):
    validate_preview_catalog(config)
    if config.get("contract") != PREVIEW_CONTRACT or config.get("mode") != "lightweight":
        raise RouteError("LIGHTWEIGHT_PLAN_REQUIRES_V2_LIGHTWEIGHT")
    result = _affected_plan_preview(config, classification, stage=stage, scope=scope,
                                    focused=focused, source_trust=source_trust)
    result["adapter"] = config["adapter"]
    result["candidate_inventory"] = "TESTED_HEAD_REGULAR_PATHS"
    result["test_candidates"] = lightweight_test_candidates(config, classification, inventory)
    return result



def _target_relative(root, path):
    if not safe_path(path) or (root != "." and not path.startswith(root + "/")):
        raise RouteError("TARGET_OUTSIDE_ADAPTER_ROOT")
    relative = path if root == "." else path[len(root) + 1:]
    # Deliberately conservative portable target grammar; no glob, flag, or shell
    # interpretation. The generated argv is data and never passed to a shell.
    if not re.fullmatch(r"[A-Za-z0-9_./ -]+", relative) or any(
            part.startswith(".") for part in relative.split("/")):
        raise RouteError("TARGET_PATH_REQUIRES_EXPLICIT_MAPPING")
    return relative


def _read_target_blob(repo, head, path, inventory):
    if not SHA.fullmatch(head) or not safe_path(path) or path not in inventory:
        raise RouteError("TARGET_NOT_REGULAR_HEAD_BLOB")
    spec = head + ":" + path
    if git(repo, "cat-file", "-t", spec).strip() != b"blob":
        raise RouteError("TARGET_NOT_REGULAR_HEAD_BLOB")
    size = git(repo, "cat-file", "-s", spec).strip()
    if not size.isdigit() or int(size) > TARGET_BLOB_LIMIT:
        raise RouteError("TARGET_BLOB_TOO_LARGE")
    raw = git(repo, "cat-file", "blob", spec)
    if len(raw) != int(size):
        raise RouteError("TARGET_BLOB_SIZE_MISMATCH")
    return raw


def _python_target_recipe(adapter, relative, raw, inventory, root):
    """Narrow static declaration evidence, not Python collection or imports."""
    try:
        tree = ast.parse(raw)
    except (SyntaxError, ValueError, UnicodeError, RecursionError) as exc:
        raise RouteError("PYTHON_TARGET_PARSE_FAILED") from exc
    def test_function(node):
        return (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test"))
    if adapter == "python-pytest":
        def pytest_function(node):
            return test_function(node) and node.name.startswith("test_")
        declarations = [node.name for node in tree.body if pytest_function(node)]
        for node in tree.body:
            if (isinstance(node, ast.ClassDef) and node.name.startswith("Test")
                    and not any(isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                                and member.name in ("__init__", "__new__") for member in node.body)):
                declarations += [node.name + "." + member.name for member in node.body if pytest_function(member)]
        if not declarations:
            raise RouteError("PYTHON_TEST_DECLARATION_UNVERIFIED")
        return "python-pytest-file", ["python3", "-m", "pytest", "--", "./" + relative], sorted(set(declarations))
    # Support direct unittest.TestCase / imported TestCase declarations only.
    # Custom loaders, inheritance, and nonstandard discovery need explicit review.
    module_aliases = {alias.asname or alias.name for node in tree.body if isinstance(node, ast.Import)
                      for alias in node.names if alias.name == "unittest"}
    class_aliases = {alias.asname or alias.name for node in tree.body
                     if isinstance(node, ast.ImportFrom) and node.module == "unittest" and node.level == 0
                     for alias in node.names if alias.name == "TestCase"}
    if any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "load_tests"
           for node in tree.body):
        raise RouteError("UNITTEST_CUSTOM_LOADER_REQUIRES_REVIEW")
    def direct_case(base):
        return ((isinstance(base, ast.Name) and base.id in class_aliases)
                or (isinstance(base, ast.Attribute) and base.attr == "TestCase"
                    and isinstance(base.value, ast.Name) and base.value.id in module_aliases))
    declarations = [node.name + "." + method.name for node in tree.body
                    if isinstance(node, ast.ClassDef) and any(direct_case(base) for base in node.bases)
                    for method in node.body if test_function(method)]
    if not declarations:
        raise RouteError("UNITTEST_TESTCASE_UNVERIFIED")
    name = relative.rsplit("/", 1)[-1]
    if not re.fullmatch(r"test[A-Za-z0-9_]*\.py", name):
        raise RouteError("UNITTEST_FILENAME_REQUIRES_REVIEW")
    parent = relative.rsplit("/", 1)[0] if "/" in relative else "."
    prefix = ("" if root == "." else root + "/") + ("" if parent == "." else parent + "/")
    matching = [path for path in inventory if path.startswith(prefix) and path.rsplit("/", 1)[-1] == name]
    if len(matching) != 1:
        raise RouteError("UNITTEST_DISCOVERY_BASENAME_AMBIGUOUS")
    start = "." if parent == "." else "./" + parent
    return "python-unittest-discover-file", ["python3", "-m", "unittest", "discover", "-s", start,
                                             "-p", name, "-v"], sorted(set(declarations))


def _node_native_target_recipe(relative, manifest_raw):
    """Recognize a deliberately small subset of native Node test scripts.

    Never execute or forward npm script text. No Jest/Vitest/custom loader,
    lifecycle hooks, shell syntax, quoted expansion, or arbitrary flags.
    """
    if not relative.endswith((".js", ".mjs", ".cjs")):
        raise RouteError("NODE_NATIVE_EXTENSION_UNVERIFIED")
    try:
        manifest = json.loads(manifest_raw)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise RouteError("NODE_MANIFEST_INVALID") from exc
    scripts = manifest.get("scripts") if isinstance(manifest, dict) else None
    if not isinstance(scripts, dict) or not isinstance(scripts.get("test"), str):
        raise RouteError("NODE_NATIVE_TEST_SCRIPT_UNVERIFIED")
    if "pretest" in scripts or "posttest" in scripts:
        raise RouteError("NODE_TEST_LIFECYCLE_REQUIRES_REVIEW")
    script = scripts["test"]
    if not re.fullmatch(r"[A-Za-z0-9_./*?= -]+", script):
        raise RouteError("NODE_TEST_SCRIPT_REQUIRES_REVIEW")
    tokens = script.split()
    if tokens[:2] != ["node", "--test"]:
        raise RouteError("NODE_NATIVE_TEST_SCRIPT_UNVERIFIED")
    argv = ["node", "--test"]
    patterns = []
    for token in tokens[2:]:
        if re.fullmatch(r"--test-timeout=[1-9][0-9]{0,6}", token) and not patterns and len(argv) == 2:
            argv.append(token)
        else:
            pattern = token[2:] if token.startswith("./") else token
            if (pattern.startswith("-") or not safe_path(pattern) or "**" in pattern
                    or not re.fullmatch(r"[A-Za-z0-9_./*?-]+", pattern)
                    or any(part.startswith(".") for part in pattern.split("/"))):
                raise RouteError("NODE_TEST_SCRIPT_REQUIRES_REVIEW")
            patterns.append(pattern)
    if not patterns or not any(match(pattern, relative) for pattern in patterns):
        raise RouteError("NODE_TARGET_NOT_IN_DECLARED_TEST_PATHS")
    return "node-native-test-file", argv + ["./" + relative], ["package.json:scripts.test"]


def _node_framework_target_recipe(relative, manifest_raw, all_paths, root):
    """Default-discovery Jest/Vitest proposals, not runtime verification."""
    try:
        manifest = json.loads(manifest_raw)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        # Keep native Node's existing error handling and recipe semantics.
        return None
    scripts = manifest.get("scripts") if isinstance(manifest, dict) else None
    script = scripts.get("test") if isinstance(scripts, dict) else None
    tokens = script.split() if isinstance(script, str) else []
    if not tokens or tokens[0] not in ("jest", "vitest"):
        return None
    framework = tokens[0]

    def strict_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise RouteError("NODE_FRAMEWORK_MANIFEST_DUPLICATE_KEY")
            result[key] = value
        return result

    manifest = json.loads(manifest_raw, object_pairs_hook=strict_object)
    if "pretest" in scripts or "posttest" in scripts:
        raise RouteError("NODE_TEST_LIFECYCLE_REQUIRES_REVIEW")
    supported = {"jest": ("jest", "jest --runInBand"), "vitest": ("vitest run",)}
    if script not in supported[framework]:
        raise RouteError("NODE_FRAMEWORK_TEST_SCRIPT_REQUIRES_REVIEW")
    declarations = []
    for field in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        table = manifest.get(field, {})
        if not isinstance(table, dict):
            raise RouteError("NODE_FRAMEWORK_DEPENDENCY_UNVERIFIED")
        if framework in table:
            declarations.append((field, table[framework]))
    if (len(declarations) != 1 or declarations[0][0] not in ("dependencies", "devDependencies")
            or not isinstance(declarations[0][1], str)
            or not re.fullmatch(r"[\^~]?(?:0|[1-9][0-9]{0,2})\.(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})",
                                declarations[0][1])):
        raise RouteError("NODE_FRAMEWORK_DEPENDENCY_UNVERIFIED")
    major = int(declarations[0][1].lstrip("^~").split(".")[0])
    if major not in ({"jest": (29, 30), "vitest": (1, 2, 3, 4)}[framework]):
        raise RouteError("NODE_FRAMEWORK_VERSION_REQUIRES_REVIEW")
    if any(key in manifest for key in ("workspaces", "jest", "vitest")):
        raise RouteError("NODE_FRAMEWORK_CONFIG_REQUIRES_REVIEW")
    if any(part.casefold() in ("node_modules", "dist", "build", "coverage", "vendor", "cypress")
           or part.startswith(".") for part in relative.split("/")[:-1]):
        raise RouteError("NODE_FRAMEWORK_DEFAULT_EXCLUDED_PATH")
    prefix = "" if root == "." else root + "/"
    target_path = prefix + relative
    ancestors = {""}
    if root != ".":
        parts = root.casefold().split("/")
        ancestors.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    relative_parts = relative.casefold().split("/")[:-1]
    candidate_parents = {prefix.casefold().rstrip("/")}
    candidate_parents.update(prefix.casefold() + "/".join(relative_parts[:i])
                             for i in range(1, len(relative_parts) + 1))
    for path in all_paths:
        parent, _, name = path.casefold().rpartition("/")
        if parent not in ancestors and not path.casefold().startswith(prefix.casefold()):
            continue
        if (re.fullmatch(r"(?:jest|vitest|vite)\.config(?:\..+)?", name)
                or re.fullmatch(r"vitest\.(?:workspace|projects)(?:\..+)?", name)
                or name in ("pnpm-workspace.yaml", ".yarnrc.yml", ".pnp.cjs", ".pnp.js")):
            raise RouteError("NODE_FRAMEWORK_CONFIG_REQUIRES_REVIEW")
        if (name == "package.json" and parent in (ancestors | candidate_parents)
                and path != prefix + "package.json"):
            raise RouteError("NODE_FRAMEWORK_PACKAGE_BOUNDARY_REQUIRES_REVIEW")
    filename = relative.rsplit("/", 1)[-1]
    if framework == "jest":
        if (not relative.endswith((".js", ".jsx"))
                or not (re.search(r"\.(?:test|spec)\.jsx?$", filename)
                        or "__tests__" in relative.split("/")[:-1])):
            raise RouteError("JEST_DEFAULT_DISCOVERY_UNVERIFIED")
        argv = ["./node_modules/.bin/jest"]
        if script.endswith(" --runInBand"):
            argv.append("--runInBand")
        argv += ["--runTestsByPath", "--", "./" + relative]
        recipe, scope = "jest-test-file", "test-file"
    else:
        if not re.search(r"\.(?:test|spec)\.(?:[cm]?[jt]s|[jt]sx)$", filename):
            raise RouteError("VITEST_DEFAULT_DISCOVERY_UNVERIFIED")
        # Vitest's positional argument matches substrings of paths.
        if any(path != target_path and relative.casefold() in path.casefold()
               for path in all_paths):
            raise RouteError("VITEST_FILE_FILTER_AMBIGUOUS")
        argv = ["./node_modules/.bin/vitest", "run", "./" + relative]
        recipe, scope = "vitest-file-filter", "file-filter"
    if any(path != target_path and path.casefold() == target_path.casefold()
           for path in all_paths):
        raise RouteError("NODE_FRAMEWORK_TARGET_PATH_AMBIGUOUS")
    return recipe, argv, ["package.json:scripts.test",
                          "package.json:" + declarations[0][0] + "." + framework], scope


def _swift_package_target_recipe(relative, manifest_raw, options):
    """Propose a target-scoped filter for a deliberately literal SwiftPM subset.

    Package.swift is Swift code, not data. Never evaluate it here. Accept only
    a small complete grammar, not a substring search for .testTarget calls.
    The candidate file is not proof of a discoverable test case.
    """
    parts = relative.split("/")
    if (len(parts) < 3 or parts[0] != "Tests"
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", parts[1])
            or not relative.endswith(".swift")):
        raise RouteError("SWIFT_PACKAGE_DEFAULT_TEST_PATH_REQUIRED")
    target = parts[1]
    if (options.get("project") or options.get("scheme")
            or options.get("test_target", target) != target):
        raise RouteError("SWIFT_PACKAGE_TARGET_OPTIONS_MISMATCH")
    try:
        manifest = manifest_raw.decode("ascii").replace("\r\n", "\n")
        # Do not reinterpret non-Swift line separators as a new declaration
        # outside a line comment. Restrict this static grammar to ASCII.
        if any(ord(ch) < 32 and ch not in "\n\t" or ord(ch) == 127 for ch in manifest):
            raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
        lines = manifest.split("\n")
    except UnicodeError as exc:
        raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED") from exc
    if not lines or not re.fullmatch(r"//\s*swift-tools-version:\s*[0-9]+\.[0-9]+(?:\.[0-9]+)?\s*", lines[0]):
        raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
    body = "\n".join(lines[1:])
    lexed = re.findall(r'\s+|//[^\n]*|"[A-Za-z0-9_. -]+"|[A-Za-z_][A-Za-z0-9_]*|[.,:()\[\]=]', body)
    if "".join(lexed) != body:
        raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
    tokens = [t for t in lexed if not t.isspace() and not t.startswith("//")]
    index = 0

    def peek():
        return tokens[index] if index < len(tokens) else None

    def take(expected=None):
        nonlocal index
        token = peek()
        if token is None or (expected is not None and token != expected):
            raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
        index += 1
        return token

    def literal():
        token = take()
        if not token.startswith('"'):
            raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
        return token[1:-1]

    def sequence(item):
        take("[")
        values = []
        while peek() != "]":
            values.append(item())
            if peek() != ",":
                break
            take(",")
        take("]")
        return values

    def product():
        take(".")
        if take() not in ("library", "executable"):
            raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
        take("(")
        take("name")
        take(":")
        literal()
        take(",")
        take("targets")
        take(":")
        sequence(literal)
        if peek() == ",":
            take(",")
        take(")")

    def platform():
        take(".")
        if take() not in ("macOS", "iOS", "tvOS", "watchOS", "visionOS", "macCatalyst"):
            raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
        take("(")
        if peek() == ".":
            take(".")
            if not re.fullmatch(r"v[0-9]+(?:_[0-9]+)*", take()):
                raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
        elif not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", literal()):
            raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
        take(")")

    def target_entry():
        take(".")
        kind = take()
        if kind not in ("target", "executableTarget", "testTarget"):
            raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
        take("(")
        take("name")
        take(":")
        name = literal()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
        if peek() == ",":
            take(",")
            if peek() != ")":
                take("dependencies")
                take(":")
                sequence(literal)
                if peek() == ",":
                    take(",")
        take(")")
        return kind, name

    for token in ("import", "PackageDescription", "let", "package", "=", "Package", "(", "name", ":"):
        take(token)
    literal()
    take(",")
    # SwiftPM declaration order is significant. Only literal optional fields
    # with known default-path semantics are recognized in this first batch.
    for field, parser in (("platforms", platform), ("products", product)):
        if peek() == field:
            take(field)
            take(":")
            sequence(parser)
            take(",")
    if peek() == "dependencies":
        take("dependencies")
        take(":")
        take("[")
        take("]")
        take(",")
    take("targets")
    take(":")
    entries = sequence(target_entry)
    if peek() == ",":
        take(",")
    take(")")
    if peek() is not None:
        raise RouteError("SWIFT_PACKAGE_MANIFEST_UNVERIFIED")
    names = [name.casefold() for _, name in entries]
    if len(names) != len(set(names)):
        raise RouteError("SWIFT_PACKAGE_TARGET_AMBIGUOUS")
    if ("testTarget", target) not in entries:
        raise RouteError("SWIFT_PACKAGE_TEST_TARGET_UNDECLARED")
    return ("swift-package-test-target", ["swift", "test", "--filter", "^" + target + r"\."],
            ["Package.swift:testTarget:" + target, "default-path:Tests/" + target])


def _parse_xcode_openstep(raw):
    """Read a bounded OpenStep property list as data; no Xcode invocation.

    Quoted escapes remain opaque: relevant path/identity fields must use
    literal values. Duplicate keys and unsupported grammar fail closed.
    """
    try:
        source = raw.decode("utf-8").replace("\r\n", "\n")
    except UnicodeError as exc:
        raise RouteError("XCODE_PROJECT_PARSE_FAILED") from exc
    if any((unicodedata.category(ch).startswith("C") or ch.isspace()) and ch not in " \t\n"
           for ch in source):
        raise RouteError("XCODE_PROJECT_PARSE_FAILED")
    pattern = re.compile(r'\s+|//[^\r\n]*|/\*[\s\S]*?\*/|"(?:[^"\\]|\\[\s\S])*"|[{}()=;,]|(?:[^\s{}()=;,"/]|/(?![/*]))+')
    tokens = []
    offset = 0
    while offset < len(source):
        hit = pattern.match(source, offset)
        if not hit:
            raise RouteError("XCODE_PROJECT_PARSE_FAILED")
        offset = hit.end()
        token = hit.group()
        if not token.isspace() and not token.startswith(("//", "/*")):
            tokens.append(token)
    index = 0

    def fail():
        raise RouteError("XCODE_PROJECT_PARSE_FAILED")

    def peek():
        return tokens[index] if index < len(tokens) else None

    def take(expected=None):
        nonlocal index
        token = peek()
        if token is None or (expected is not None and token != expected):
            fail()
        index += 1
        return token

    def scalar():
        token = take()
        if token in "{}()=;,":
            fail()
        return token[1:-1] if token.startswith('"') else token

    def parse(depth=0):
        if depth > 64:
            fail()
        if peek() == "{":
            take("{")
            result = {}
            while peek() != "}":
                key = scalar()
                # Escaped keys could alias an otherwise literal graph field.
                if key in result or "\\" in key:
                    fail()
                take("=")
                result[key] = parse(depth + 1)
                take(";")
            take("}")
            return result
        if peek() == "(":
            take("(")
            result = []
            while peek() != ")":
                result.append(parse(depth + 1))
                if peek() != ",":
                    break
                take(",")
            take(")")
            return result
        return scalar()

    parsed = parse()
    if peek() is not None or not isinstance(parsed, dict):
        fail()
    return parsed


def _xcode_adapter_identity(options):
    project, scheme, target = (options.get(key, "") for key in ("project", "scheme", "test_target"))
    if (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_. -]*\.xcodeproj", project)
            or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_ -]*", scheme)
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", target)):
        raise RouteError("XCODE_EXPLICIT_PROJECT_SCHEME_TARGET_REQUIRED")
    return project, scheme, target


def _xcode_static_target(project_raw, scheme_raw, identity):
    """Bind a shared Scheme's active testable to explicit PBX source membership.

    Supports classic PBXGroup/PBXSourcesBuildPhase unit-test targets only.
    This is a target-scoped proposal, not class discovery or build evidence.
    """
    import xml.etree.ElementTree as ET

    project, scheme, target = identity
    try:
        xml = scheme_raw.decode("utf-8")
        # No DTD, entity declarations, processing instructions beyond the
        # optional XML header, or control characters in this narrow format.
        if ("<!" in xml or "\x00" in xml or "\\" in xml
                or "<?" in re.sub(r"\A<\?xml\s[^?]*\?>", "", xml, count=1)):
            raise RouteError("XCODE_SCHEME_PARSE_FAILED")
        root = ET.fromstring(xml)
    except (UnicodeError, ET.ParseError) as exc:
        raise RouteError("XCODE_SCHEME_PARSE_FAILED") from exc
    actions = root.findall("TestAction")
    if (root.tag != "Scheme" or len(actions) != 1
            or any(node.tag in ("TestPlans", "TestPlanReference") for node in actions[0].iter())):
        raise RouteError("XCODE_SCHEME_TEST_ACTION_UNVERIFIED")
    action = actions[0]
    groups = action.findall("Testables")
    configuration = action.get("buildConfiguration", "")
    if len(groups) != 1 or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_ .-]*", configuration):
        raise RouteError("XCODE_SCHEME_TEST_ACTION_UNVERIFIED")
    matching = []
    for node in groups[0]:
        refs = node.findall("BuildableReference")
        if node.tag != "TestableReference" or len(refs) != 1:
            raise RouteError("XCODE_SCHEME_TESTABLE_UNVERIFIED")
        ref = refs[0]
        if ref.get("BlueprintName", "").casefold() == target.casefold():
            if (node.get("skipped") != "NO" or len(node) != 1 or len(ref)
                    or ref.get("BlueprintName") != target
                    or ref.get("ReferencedContainer") != "container:" + project
                    or ref.get("BuildableIdentifier") != "primary"):
                raise RouteError("XCODE_SCHEME_TESTABLE_UNVERIFIED")
            matching.append(ref)
    if len(matching) != 1:
        raise RouteError("XCODE_SCHEME_TESTABLE_UNVERIFIED")
    ref = matching[0]
    target_id = ref.get("BlueprintIdentifier", "")

    parsed = _parse_xcode_openstep(project_raw)
    objects = parsed.get("objects")
    if not isinstance(objects, dict) or not re.fullmatch(r"[A-Za-z0-9]{24}", target_id):
        raise RouteError("XCODE_PROJECT_GRAPH_UNVERIFIED")

    def obj(identifier, kind=None):
        value = objects.get(identifier) if isinstance(identifier, str) else None
        if not isinstance(value, dict) or (kind is not None and value.get("isa") != kind):
            raise RouteError("XCODE_PROJECT_GRAPH_UNVERIFIED")
        return value

    def ids(value):
        if (not isinstance(value, list) or any(not isinstance(item, str) for item in value)
                or len(set(value)) != len(value)):
            raise RouteError("XCODE_PROJECT_GRAPH_UNVERIFIED")
        return value

    owner = obj(parsed.get("rootObject"), "PBXProject")
    if owner.get("projectDirPath", "") != "" or owner.get("projectRoot", "") != "":
        raise RouteError("XCODE_PROJECT_ROOT_UNVERIFIED")
    target_ids = ids(owner.get("targets"))
    candidates = [identifier for identifier in target_ids
                  if str(obj(identifier).get("name", "")).casefold() == target.casefold()]
    if candidates != [target_id]:
        raise RouteError("XCODE_PROJECT_TARGET_UNVERIFIED")
    test_target = obj(target_id, "PBXNativeTarget")
    if (test_target.get("name") != target
            or test_target.get("productType") != "com.apple.product-type.bundle.unit-test"
            or test_target.get("fileSystemSynchronizedGroups")):
        raise RouteError("XCODE_PROJECT_TARGET_UNVERIFIED")
    product = obj(test_target.get("productReference"), "PBXFileReference")
    if (product.get("sourceTree") != "BUILT_PRODUCTS_DIR"
            or not isinstance(product.get("path"), str)
            or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_. -]*\.xctest", product["path"])
            or ref.get("BuildableName") != product["path"]):
        raise RouteError("XCODE_PROJECT_TARGET_UNVERIFIED")
    for config_owner in (owner, test_target):
        config_list = obj(config_owner.get("buildConfigurationList"), "XCConfigurationList")
        configs = [obj(identifier, "XCBuildConfiguration")
                   for identifier in ids(config_list.get("buildConfigurations"))]
        matching_configs = [value for value in configs if value.get("name") == configuration]
        if len(matching_configs) != 1:
            raise RouteError("XCODE_PROJECT_CONFIGURATION_UNVERIFIED")
        selected_config = matching_configs[0]
        settings = selected_config.get("buildSettings", {})
        if (selected_config.get("baseConfigurationReference") or selected_config.get("baseConfigurationReferenceAnchor")
                or selected_config.get("baseConfigurationReferenceRelativePath")
                or not isinstance(settings, dict)
                or any(key.split("[", 1)[0] in ("EXCLUDED_SOURCE_FILE_NAMES", "INCLUDED_SOURCE_FILE_NAMES")
                       for key in settings)):
            raise RouteError("XCODE_PROJECT_SOURCE_SETTINGS_REQUIRE_REVIEW")
    phases = [obj(identifier) for identifier in ids(test_target.get("buildPhases"))]
    sources = [phase for phase in phases if phase.get("isa") == "PBXSourcesBuildPhase"]
    if len(sources) != 1 or sources[0].get("runOnlyForDeploymentPostprocessing", "0") != "0":
        raise RouteError("XCODE_PROJECT_SOURCE_PHASE_UNVERIFIED")

    main = owner.get("mainGroup")
    obj(main, "PBXGroup")
    parents = {}
    for identifier, value in objects.items():
        if isinstance(value, dict) and value.get("isa") == "PBXGroup":
            for child in ids(value.get("children")):
                parents.setdefault(child, []).append(identifier)

    def literal_path(value):
        if not isinstance(value, str) or (value and not safe_path(value)) or "$" in value:
            raise RouteError("XCODE_PROJECT_SOURCE_PATH_UNVERIFIED")
        return value

    def join(parent, path):
        return "/".join(part for part in (parent, path) if part)

    group_cache = {}

    def group_path(identifier, trail=()):
        if identifier in trail or len(trail) >= 64:
            raise RouteError("XCODE_PROJECT_GROUP_AMBIGUOUS")
        if identifier in group_cache:
            return group_cache[identifier]
        group = obj(identifier, "PBXGroup")
        path = literal_path(group.get("path", ""))
        if group.get("sourceTree") != "<group>":
            raise RouteError("XCODE_PROJECT_SOURCE_PATH_UNVERIFIED")
        if identifier == main:
            if parents.get(identifier):
                raise RouteError("XCODE_PROJECT_GROUP_AMBIGUOUS")
            result = path
        else:
            owners = parents.get(identifier, [])
            if len(owners) != 1:
                raise RouteError("XCODE_PROJECT_GROUP_AMBIGUOUS")
            result = join(group_path(owners[0], trail + (identifier,)), path)
        group_cache[identifier] = result
        return result

    members = {}
    for build_id in ids(sources[0].get("files")):
        build = obj(build_id, "PBXBuildFile")
        file_id = build.get("fileRef")
        file = obj(file_id, "PBXFileReference")
        path = file.get("path")
        if not isinstance(path, str) or not path.endswith(".swift"):
            continue
        # No custom per-file platform filters or compilation conditions.
        if (set(build) - {"isa", "fileRef"} or file.get("sourceTree") != "<group>"
                or file.get("explicitFileType", file.get("lastKnownFileType")) != "sourcecode.swift"):
            raise RouteError("XCODE_PROJECT_SOURCE_MEMBERSHIP_UNVERIFIED")
        owners = parents.get(file_id, [])
        if len(owners) != 1:
            raise RouteError("XCODE_PROJECT_GROUP_AMBIGUOUS")
        resolved = join(group_path(owners[0]), literal_path(path))
        key = resolved.casefold()
        if key in members:
            raise RouteError("XCODE_PROJECT_SOURCE_MEMBERSHIP_AMBIGUOUS")
        members[key] = resolved
    return members, target_id, configuration


def _shell_target_recipe(relative, raw, config, selected, all_paths, root):
    """A literal selected single-file lane is required for shell proposals.

    A shebang is interpreter evidence, not proof of assertions or safe code.
    Never interpret shell source or Bats declarations, or forward arbitrary
    lane commands, wrappers, setup steps, or flags.
    """
    if set(config.get("adapter_options", {})) - {"root"}:
        raise RouteError("SHELL_ADAPTER_OPTIONS_REQUIRE_REVIEW")
    if relative.endswith(".bats"):
        interpreters = {"bats": (b"#!/usr/bin/env bats", b"#!/usr/bin/bats", b"#!/bin/bats")}
    elif relative.endswith(".sh"):
        interpreters = {
            "bash": (b"#!/usr/bin/env bash", b"#!/bin/bash", b"#!/usr/bin/bash"),
            "sh": (b"#!/usr/bin/env sh", b"#!/bin/sh", b"#!/usr/bin/sh"),
        }
    else:
        raise RouteError("SHELL_TEST_EXTENSION_UNVERIFIED")
    path = relative if root == "." else root + "/" + relative
    if any(other != path and other.casefold() == path.casefold() for other in all_paths):
        raise RouteError("SHELL_TARGET_PATH_AMBIGUOUS")
    # Require an explicit matching lane rather than guessing execution
    # authority from a filename or arbitrary source text.
    selected_ids = {item["id"] for item in selected if item["matched_files"]}
    matching = []
    for lane in config.get("tests", []):
        if (lane["id"] not in selected_ids or lane["scope"] not in ("focused", "module", "affected")
                or lane["tier"] == "V0" or lane.get("cwd", ".") != root
                or lane.get("setup") or lane.get("requires")):
            continue
        for runner in interpreters:
            # A bare basename can be resolved via PATH by some interpreters.
            # Accept it only with an explicit directory component.
            allowed = [[runner, "./" + relative]]
            if "/" in relative:
                allowed.append([runner, relative])
            if lane["command"] in allowed:
                matching.append((lane["id"], runner))
    if not matching:
        raise RouteError("SHELL_EXPLICIT_SINGLE_FILE_LANE_REQUIRED")
    if len(matching) != 1:
        raise RouteError("SHELL_TARGET_LANE_AMBIGUOUS")
    lane_id, runner = matching[0]
    if b"\x00" in raw or raw.startswith(b"\xef\xbb\xbf"):
        raise RouteError("SHELL_TEST_SOURCE_UNVERIFIED")
    first = raw.partition(b"\n")[0]
    if first not in interpreters[runner]:
        raise RouteError("SHELL_INTERPRETER_UNVERIFIED")
    return ("bats-test-file" if runner == "bats" else "shell-script-file",
            [runner, "./" + relative], ["catalog:lane:" + lane_id,
                                        "interpreter:" + runner], lane_id)


def lightweight_target_preview(config, classification, inventory, repo, head, *,
                               nonregular_paths=(), stage="ready", source_trust="internal"):
    """Static target/argv proposals only; no test collection, no execution authority."""
    validate_preview_catalog(config)
    if config.get("contract") != PREVIEW_CONTRACT or config.get("mode") != "lightweight":
        raise RouteError("LIGHTWEIGHT_PLAN_REQUIRES_V2_LIGHTWEIGHT")
    if classification.get("worktree_included"):
        raise RouteError("TARGET_PREVIEW_REQUIRES_COMMITTED_TREE")
    if not SHA.fullmatch(head) or classification.get("head") != head:
        raise RouteError("TARGET_PREVIEW_HEAD_MISMATCH")
    special = set(nonregular_paths)
    inventory = set(inventory) - special
    plan = lightweight_plan_preview(config, classification, inventory, stage=stage,
                                    source_trust=source_trust)
    all_paths = inventory | special
    root = config.get("adapter_options", {}).get("root", ".")
    adapter = config["adapter"]
    targets = []
    cache = {}
    blob_cache = {}
    deferred = stage in ("draft", "none")
    swift_manifest_paths = {}
    xcode_context = {}
    if adapter == "swift-package":
        for entry in all_paths:
            parent, _, name = entry.rpartition("/")
            if re.fullmatch(r"package(?:@swift-[^/]+)?\.swift", name, re.I):
                swift_manifest_paths.setdefault(parent.casefold(), []).append(entry)

    def read_blob(path):
        if path not in blob_cache:
            try:
                blob_cache[path] = (None, _read_target_blob(repo, head, path, inventory))
            except RouteError as exc:
                blob_cache[path] = (str(exc), None)
        error, raw = blob_cache[path]
        if error:
            raise RouteError(error)
        return raw

    def xcode_data():
        if not xcode_context:
            try:
                identity = _xcode_adapter_identity(config.get("adapter_options", {}))
                project, scheme, _ = identity
                prefix = "" if root == "." else root + "/"
                project_path = prefix + project + "/project.pbxproj"
                scheme_path = prefix + project + "/xcshareddata/xcschemes/" + scheme + ".xcscheme"
                for entry in all_paths:
                    if (entry.casefold() == project_path.casefold() and entry != project_path
                            or (entry.casefold().startswith((prefix + project + "/").casefold())
                                and entry.rsplit("/", 1)[-1].casefold() == (scheme + ".xcscheme").casefold()
                                and entry != scheme_path)):
                        raise RouteError("XCODE_PROJECT_SCHEME_BOUNDARY_AMBIGUOUS")
                project_raw, scheme_raw = read_blob(project_path), read_blob(scheme_path)
                members, target_id, configuration = _xcode_static_target(project_raw, scheme_raw, identity)
                xcode_context["data"] = (identity, members, target_id, configuration,
                                         [{"path": p, "sha256": hashlib.sha256(raw).hexdigest()}
                                          for p, raw in ((project_path, project_raw), (scheme_path, scheme_raw))])
            except RouteError as exc:
                xcode_context["error"] = str(exc)
        if "error" in xcode_context:
            raise RouteError(xcode_context["error"])
        return xcode_context["data"]

    def build_proposal(path):
        relative = _target_relative(root, path)
        if adapter == "swift-xcode":
            _xcode_adapter_identity(config.get("adapter_options", {}))
        raw = read_blob(path)
        blobs = [{"path": path, "sha256": hashlib.sha256(raw).hexdigest()}]
        framework_scope = None
        shell_lane_id = None
        if adapter == "node":
            # Do not let an outer package's glob claim an inner package's tests.
            parts = relative.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                nested = "/".join(parts[:i]) + "/package.json"
                nested = nested if root == "." else root + "/" + nested
                if nested in all_paths:
                    raise RouteError("NODE_NESTED_PACKAGE_REQUIRES_ADAPTER_ROOT")
            manifest = "package.json" if root == "." else root + "/package.json"
            manifest_raw = read_blob(manifest)
            framework = _node_framework_target_recipe(relative, manifest_raw, all_paths, root)
            if framework is None:
                recipe, argv, declarations = _node_native_target_recipe(relative, manifest_raw)
            else:
                recipe, argv, declarations, framework_scope = framework
            blobs.append({"path": manifest, "sha256": hashlib.sha256(manifest_raw).hexdigest()})
        elif adapter == "swift-package":
            manifest = "Package.swift" if root == "." else root + "/Package.swift"
            # Alternative/version-specific manifests or nested packages may
            # select a different test target. Include nonregular names.
            prefix = "" if root == "." else root + "/"
            parent_dirs = {prefix.rstrip("/")}
            pieces = relative.split("/")[:-1]
            parent_dirs.update((prefix + "/".join(pieces[:i])) for i in range(1, len(pieces) + 1))
            if any(entry != manifest for parent in parent_dirs
                   for entry in swift_manifest_paths.get(parent.casefold(), [])):
                raise RouteError("SWIFT_PACKAGE_MANIFEST_BOUNDARY_REQUIRES_REVIEW")
            manifest_raw = read_blob(manifest)
            recipe, argv, declarations = _swift_package_target_recipe(
                relative, manifest_raw, config.get("adapter_options", {}))
            blobs.append({"path": manifest, "sha256": hashlib.sha256(manifest_raw).hexdigest()})
        elif adapter == "swift-xcode":
            identity, members, target_id, configuration, graph_blobs = xcode_data()
            project, scheme, target = identity
            if members.get(relative.casefold()) != relative:
                raise RouteError("XCODE_CANDIDATE_NOT_IN_TARGET_SOURCES")
            if any(other != path and other.casefold() == path.casefold() for other in all_paths):
                raise RouteError("XCODE_CANDIDATE_PATH_AMBIGUOUS")
            recipe = "xcode-unit-test-target"
            argv = ["xcodebuild", "-project", "./" + project, "-scheme", scheme,
                    "-configuration", configuration, "-only-testing:" + target, "test"]
            declarations = ["shared-scheme:" + scheme, "PBXNativeTarget:" + target_id,
                            "PBXSourcesBuildPhase:" + relative]
            blobs.extend(graph_blobs)
        elif adapter == "shell":
            recipe, argv, declarations, shell_lane_id = _shell_target_recipe(
                relative, raw, config, plan["selected"], all_paths, root)
        else:
            recipe, argv, declarations = _python_target_recipe(adapter, relative, raw, all_paths, root)
        proposal = {"recipe": recipe, "cwd": root, "argv": argv, "head": head,
                    "config_sha256": classification["config_sha256"], "evidence_blobs": blobs,
                    "declarations": declarations, "runtime_discovery_verified": False,
                    "execution_authority": "NONE", "coverage_proven": False}
        if adapter in ("swift-package", "swift-xcode"):
            proposal["target_scope"] = "test-target"
        if adapter == "swift-xcode":
            proposal["runtime_parameters_required"] = ["destination", "runner", "build_settings"]
        if framework_scope:
            proposal["target_scope"] = framework_scope
            proposal["runtime_parameters_required"] = ["installed_framework", "effective_config", "discovery"]
        if shell_lane_id:
            proposal["target_scope"] = "test-file"
            proposal["declared_lane_id"] = shell_lane_id
            proposal["runtime_parameters_required"] = ["interpreter", "runner", "environment"]
        return proposal
    for candidate in plan["test_candidates"]:
        record = {"path": candidate["path"], "candidate_files": candidate["candidate_files"],
                  "status": candidate["status"], "proposal": None}
        targets.append(record)
        if deferred or source_trust != "internal":
            record["status"] = "DEFERRED" if deferred else "FORK_TARGET_REVIEW_REQUIRED"
            continue
        if candidate["status"] not in ("CONVENTION_CANDIDATE", "CHANGED_TEST_CANDIDATE"):
            continue
        path = candidate["candidate_files"][0]
        if adapter not in ("python-pytest", "python-unittest", "node", "swift-package", "swift-xcode", "shell"):
            record["status"] = "FRAMEWORK_TARGET_VALIDATION_REQUIRED"
            continue
        if adapter == "shell" and not any(
                candidate["path"] in selected["matched_files"] for selected in plan["selected"]):
            record["status"] = "SHELL_EXPLICIT_SINGLE_FILE_LANE_REQUIRED"
            continue
        if path not in cache:
            if len(cache) >= TARGET_COUNT_LIMIT:
                record["status"] = "TARGET_PREVIEW_BUDGET_EXCEEDED"
                continue
            try:
                cache[path] = ("STATIC_RECIPE_PROPOSED", build_proposal(path))
            except RouteError as exc:
                cache[path] = (str(exc), None)
        record["status"], record["proposal"] = cache[path]
        if adapter == "shell" and record["proposal"] is not None and not any(
                selected["id"] == record["proposal"]["declared_lane_id"]
                and candidate["path"] in selected["matched_files"] for selected in plan["selected"]):
            record["status"], record["proposal"] = "SHELL_LANE_PATH_NOT_SELECTED", None
    plan.update(contract=LIGHTWEIGHT_TARGET_PREVIEW, target_proposals=targets,
                execution_authority="NONE", execution_allowed=False, test_status="NOT_RUN",
                review_required=True)
    return plan


def coverage_audit_preview(config, classification, inventory, repo, head, *,
                           nonregular_paths=(), stage="ready", source_trust="internal"):
    """Inspect affected routing obligations, never infer executed test coverage.

    Reuse the current planner and its per-path/status evidence. Keep route
    coverage, candidate recipes and runtime evidence distinct. No pruning.
    """
    validate_preview_catalog(config)
    if config.get("contract") != PREVIEW_CONTRACT:
        raise RouteError("COVERAGE_AUDIT_REQUIRES_V2")
    if classification.get("worktree_included") or classification.get("head") != head:
        raise RouteError("COVERAGE_AUDIT_REQUIRES_COMMITTED_HEAD")
    if (classification.get("contract") != PREVIEW_REPORT
            or classification.get("catalog_contract") != PREVIEW_CONTRACT
            or classification.get("mode") != config["mode"]):
        raise RouteError("COVERAGE_AUDIT_CLASSIFICATION_MISMATCH")
    if classification.get("config_source") == "LOCAL_FILE_PREVIEW":
        raise RouteError("COVERAGE_AUDIT_REQUIRES_COMMITTED_CATALOG")
    if not SHA.fullmatch(head) or not SHA.fullmatch(classification.get("base", "")):
        raise RouteError("INVALID_REF")
    if config["mode"] == "domain":
        plan = domain_plan_preview(config, classification, stage=stage, source_trust=source_trust)
    else:
        plan = lightweight_target_preview(config, classification, inventory, repo, head,
                                          nonregular_paths=nonregular_paths,
                                          stage=stage, source_trust=source_trust)
    selected = {lane["id"]: lane for lane in plan["selected"]}
    declared = {lane["id"]: lane for lane in config.get("tests", [])}
    deferred = stage in ("draft", "none")
    targets = {row["path"]: row for row in plan.get("target_proposals", [])}
    by_change = {row["path"]: row for row in classification["changes"]}
    obligations = {lid: set() for lid in selected}
    path_rows = []
    counts = {"declared_covered": 0, "missing": 0, "unresolved": 0,
              "documentation_candidate": 0, "deferred": 0}
    obligation_counts = {"declared_covered": 0, "missing": 0}
    matched_units = {lid: set() for lid in selected}
    # Index the actual selected lane evidence; prerequisites do not acquire
    # path coverage merely because they were retained.
    evidence = {}
    for lid, lane in selected.items():
        reasons = {}
        for reason in lane["reasons"]:
            if reason["reason"] in ("affected_path", "integration_path"):
                reasons.setdefault(reason["path"], set()).update(reason["domains"])
        for entry in lane["filter_evidence"]:
            path = entry["path"]
            if path not in reasons:
                continue
            statuses = {event["status"] for event in entry["events"] if event["matched"]}
            members = reasons[path]
            evidence.setdefault(path, []).append((lid, members, statuses))
            matched_units[lid].update((path, domain, status)
                                      for domain in (members or {""}) for status in statuses)
    for impact in plan["path_impacts"]:
        path = impact["path"]
        row = {"path": path, "kind": by_change[path]["kind"], "minimum_level": impact["minimum_level"],
               "direct_domains": impact["direct_domains"], "consumer_domains": impact["consumer_domains"],
               "statuses": impact["statuses"], "obligations": [],
               "change_events": by_change[path].get("change_events", []),
               "removed": by_change[path]["removed"], "nonregular": by_change[path]["nonregular"],
               "runtime_coverage": "UNVERIFIED", "test_validity": "UNVERIFIED"}
        if deferred:
            row["routing_status"] = "DEFERRED"
            counts["deferred"] += 1
        elif impact["unresolved"] or "unknown" in impact["statuses"]:
            row["routing_status"] = "UNRESOLVED"
            counts["unresolved"] += 1
        elif impact["documentation_candidate"]:
            row["routing_status"] = "DOCUMENTATION_CANDIDATE"
            counts["documentation_candidate"] += 1
        else:
            domains = sorted(set(impact["direct_domains"]) | set(impact["consumer_domains"])) or [None]
            for domain in domains:
                for status in impact["statuses"]:
                    sufficient, below = [], []
                    for lid, members, statuses in evidence.get(path, []):
                        if status not in statuses or (domain not in members if domain else bool(declared[lid].get("domains", []))):
                            continue
                        if int(selected[lid]["tier"][1]) < int(impact["minimum_level"][1]):
                            below.append(lid)
                            continue
                        sufficient.append(lid)
                        obligations[lid].add((path, domain or "", status))
                    row["obligations"].append({"domain": domain, "status": status,
                        "declared_lanes": sorted(sufficient), "below_minimum_lanes": sorted(below),
                        "routing_status": "DECLARED_COVERED" if sufficient else "MISSING"})
                    obligation_counts["declared_covered" if sufficient else "missing"] += 1
            row["routing_status"] = ("DECLARED_COVERED" if all(o["declared_lanes"] for o in row["obligations"])
                                     else "MISSING")
            counts["declared_covered" if row["routing_status"] == "DECLARED_COVERED" else "missing"] += 1
        if config["mode"] == "lightweight":
            target = targets.get(path)
            if target is None:
                row["candidate"] = {"status": "NOT_APPLICABLE_OR_NO_CANDIDATE_RECORD", "files": []}
            else:
                proposal = target["proposal"]
                row["candidate"] = {"status": target["status"], "files": target["candidate_files"],
                                    "static_recipe": proposal["recipe"] if proposal else None,
                                    "evidence_blobs": proposal["evidence_blobs"] if proposal else [],
                                    "coverage_proven": False}
        path_rows.append(row)

    # Equality of declared invocation fields is only a review hint, not
    # semantic equivalence. Do not expose argv, run commands or drop lanes.
    def invocation(lane):
        return json.dumps({"command": lane["command"], "setup": lane.get("setup", []),
                           "cwd": lane.get("cwd", "."), "runner": lane["runner"],
                           "timeout_minutes": lane.get("timeout_minutes", 20),
                           "fork_safe": lane.get("fork_safe", False),
                           "requires": lane.get("requires", [])},
                          sort_keys=True, separators=(",", ":"))

    fingerprints = {lid: invocation(lane) for lid, lane in declared.items()}
    grouped = {}
    for lid in selected:
        grouped.setdefault(fingerprints[lid], []).append(lid)
    duplicates = []
    for ids in grouped.values():
        if len(ids) > 1:
            ids = sorted(ids)
            duplicates.append({"lanes": ids, "status": "IDENTICAL_DECLARED_INVOCATION_REVIEW",
                               "same_affected_obligations": all(obligations[lid] == obligations[ids[0]] for lid in ids),
                               "same_matched_units": all(matched_units[lid] == matched_units[ids[0]] for lid in ids),
                               "pruning_allowed": False})
    supersedes = []
    required = {dep for lane in selected.values() for dep in lane["requires"]}
    for lid, lane in sorted(declared.items()):
        for sub in sorted(lane.get("supersedes", [])):
            both = lid in selected and sub in selected
            missing = sorted(obligations[sub] - obligations[lid]) if both else []
            unmatched = sorted(matched_units[sub] - matched_units[lid]) if both else []
            supersedes.append({"lane": lid, "supersedes": sub,
                "status": ("NOT_BOTH_SELECTED" if not both else
                           "REQUIRED_PREREQUISITE" if sub in required else
                           "AFFECTED_OBLIGATION_GAP" if missing else
                           "MATCHED_UNIT_GAP" if unmatched else
                           "NO_AFFECTED_OBLIGATIONS" if not obligations[sub] else
                           "SEMANTIC_EQUIVALENCE_UNVERIFIED"),
                "same_declared_invocation": fingerprints[lid] == fingerprints[sub],
                "missing_obligation_count": len(missing),
                "missing_matched_unit_count": len(unmatched),
                "missing_obligation_sample": [{"path": p, "domain": d or None, "status": s}
                                              for p, d, s in missing[:32]],
                "pruning_allowed": False})
    return {"contract": COVERAGE_AUDIT_PREVIEW, "catalog_contract": PREVIEW_CONTRACT,
            "mode": config["mode"], "base": classification["base"], "head": head,
            "config_sha256": classification["config_sha256"],
            "config_source": classification.get("config_source", "UNSPECIFIED_PREVIEW"),
            "config_ref": classification.get("config_ref"),
            "scope": "affected", "stage": stage, "source_trust": source_trust,
            "path_audit": path_rows, "routing_counts": counts,
            "obligation_counts": obligation_counts,
            "audit_status": ("DEFERRED" if deferred else
                             "REVIEW_REQUIRED" if counts["missing"] or counts["unresolved"] or plan["mapping_issues"] else
                             "NO_CHANGED_PATHS" if not path_rows else "DECLARATIONS_ONLY"),
            "mapping_issues": plan["mapping_issues"], "selected_lane_ids": list(selected),
            "lane_evidence": [{"id": lid, "tier": lane["tier"], "scope": lane["scope"],
                               "requires": lane["requires"], "matched_files": lane["matched_files"],
                               "matched_unit_count": len(matched_units[lid]),
                               "sufficient_obligation_count": len(obligations[lid])}
                              for lid, lane in selected.items()],
            "excluded_lanes": [{"id": lane["id"], "reason": lane["reason"]}
                               for lane in plan["excluded"]],
            "duplicate_invocation_reviews": sorted(duplicates, key=lambda item: item["lanes"]),
            "supersedes_reviews": supersedes, "pruned_lane_ids": [],
            "coverage": "PREVIEW_ONLY", "runtime_coverage": "UNVERIFIED",
            "test_validity": "UNVERIFIED", "test_status": "NOT_RUN",
            "execution_authority": "NONE", "execution_allowed": False,
            "review_required": True, "full_suite_claim": False}


def _runtime_binding(audit):
    """Canonical plan identity; not a signature or a proof of provenance."""
    payload = {key: value for key, value in audit.items() if key != "audit_sha256"}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode("ascii")).hexdigest()


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RouteError("RUNTIME_DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def _read_runtime_evidence(stream):
    raw = stream.read(RUNTIME_INPUT_LIMIT + 1)
    if len(raw) > RUNTIME_INPUT_LIMIT:
        raise RouteError("RUNTIME_EVIDENCE_TOO_LARGE")
    def reject_constant(_):
        raise RouteError("RUNTIME_EVIDENCE_INVALID_JSON")
    try:
        return json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=_unique_json_object,
                          parse_constant=reject_constant)
    except (ValueError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, RouteError):
            raise
        raise RouteError("RUNTIME_EVIDENCE_INVALID_JSON") from exc


def _junit_counts(report, *, case_outcomes=None):
    """Narrow flat JUnit XML dialect. Recount testcase outcomes, not summaries.

    The report is supplied data, never an attestation or a source of commands.
    Testcase names/output are not emitted. Retried/duplicate identities and
    unsupported structures require review rather than inflating counts.
    """
    import xml.etree.ElementTree as ET
    if not isinstance(report, str):
        raise RouteError("JUNIT_REPORT_INVALID")
    try:
        raw = report.encode("utf-8", "strict")
    except UnicodeError as exc:
        raise RouteError("JUNIT_REPORT_INVALID") from exc
    if len(raw) > JUNIT_REPORT_LIMIT:
        raise RouteError("JUNIT_REPORT_TOO_LARGE")
    # No DTD, entity definitions, processing instructions or exotic encodings.
    body = raw
    if body.startswith(b"\xef\xbb\xbf"):
        raise RouteError("JUNIT_XML_DECLARATION_UNSUPPORTED")
    if body.startswith(b"<?xml "):
        end = body.find(b"?>")
        if end < 0 or not re.fullmatch(
                rb"""<\?xml version=["']1\.0["'](?: encoding=["'](?:UTF-8|utf-8)["'])?(?: standalone=["'](?:yes|no)["'])? ?\?>""",
                body[:end + 2]):
            raise RouteError("JUNIT_XML_DECLARATION_UNSUPPORTED")
        body = body[end + 2:]
    if b"<!" in body or b"<?" in body or b"\x00" in raw:
        raise RouteError("JUNIT_XML_UNSAFE_OR_UNSUPPORTED")
    try:
        root = ET.fromstring(body)
    except (ET.ParseError, ValueError, RecursionError) as exc:
        raise RouteError("JUNIT_XML_INVALID") from exc
    totals = {"tests": 0, "passed": 0, "failures": 0, "errors": 0, "skipped": 0}
    seen = set()
    observed = {} if case_outcomes is not None else None
    summary_attrs = set(totals) | {"name", "time", "timestamp", "hostname", "id", "package",
                                  "file", "assertions"}
    def check_structure(node, allowed):
        if set(node.attrib) - allowed:
            raise RouteError("JUNIT_ATTRIBUTES_UNSUPPORTED")
        if (node.text or "").strip() or any((child.tail or "").strip() for child in node):
            raise RouteError("JUNIT_STRUCTURE_UNSUPPORTED")
    def check_summary(node, counts):
        for name in ("tests", "failures", "errors", "skipped", "passed"):
            if name in node.attrib:
                value = node.attrib[name]
                if not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})", value) or int(value) != counts[name]:
                    raise RouteError("JUNIT_SUMMARY_MISMATCH")
    def metadata(node):
        if node.tag in ("system-out", "system-err"):
            return not len(node)
        if node.tag == "properties":
            return all(child.tag == "property" and not len(child) for child in node)
        return False
    if root.tag == "testsuite":
        suites = [root]
    elif root.tag == "testsuites":
        suites = [node for node in root if node.tag == "testsuite"]
        if any(node.tag != "testsuite" and not metadata(node) for node in root):
            raise RouteError("JUNIT_STRUCTURE_UNSUPPORTED")
    else:
        raise RouteError("JUNIT_STRUCTURE_UNSUPPORTED")
    if root.tag == "testsuites":
        check_structure(root, summary_attrs)
    for suite in suites:
        check_structure(suite, summary_attrs)
        counts = dict.fromkeys(totals, 0)
        for case in suite:
            if metadata(case):
                continue
            if case.tag != "testcase":
                raise RouteError("JUNIT_STRUCTURE_UNSUPPORTED")
            check_structure(case, {"name", "classname", "time", "file", "line", "assertions"})
            name, classname = case.get("name"), case.get("classname", "")
            if not name or not name.strip() or len(name) > 2048 or len(classname) > 2048:
                raise RouteError("JUNIT_CASE_ID_INVALID")
            identity = (classname, name)
            if identity in seen:
                raise RouteError("JUNIT_DUPLICATE_CASE")
            seen.add(identity)
            if len(seen) > JUNIT_CASE_LIMIT:
                raise RouteError("JUNIT_CASE_LIMIT_EXCEEDED")
            outcomes = []
            for child in case:
                if metadata(child):
                    continue
                if child.tag not in ("failure", "error", "skipped") or len(child):
                    raise RouteError("JUNIT_CASE_OUTCOME_UNSUPPORTED")
                outcomes.append(child.tag)
            if len(outcomes) > 1:
                raise RouteError("JUNIT_CASE_OUTCOME_AMBIGUOUS")
            if observed is not None:
                kind = next((child.get("type") for child in case if child.tag == "skipped"), None)
                observed[identity] = (outcomes[0] if outcomes else "pass", kind)
            counts["tests"] += 1
            counts[{"failure": "failures", "error": "errors", "skipped": "skipped"}[outcomes[0]]
                   if outcomes else "passed"] += 1
        check_summary(suite, counts)
        for key in totals:
            totals[key] += counts[key]
    if root.tag == "testsuites":
        check_summary(root, totals)
    if case_outcomes is not None:
        case_outcomes.update(observed)
    return totals, hashlib.sha256(raw).hexdigest()


def skip_policy_preview(report, policy, *, accepted_ref, lane_id, host_conditions, command_exit_code):
    """Review exact case outcomes against caller-supplied policy/context.

    No execution or Ready authority. The caller must independently establish
    policy provenance, host facts, report origin and command exit status.
    """
    if (not isinstance(accepted_ref, str) or not SHA.fullmatch(accepted_ref)
            or not isinstance(lane_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,90}", lane_id)
            or type(command_exit_code) is not int):
        raise RouteError("SKIP_POLICY_CONTEXT_INVALID")
    if (not isinstance(policy, dict)
            or set(policy) != {"contract", "accepted_ref", "lane_id", "rules"}
            or policy["contract"] != "EG_SKIP_POLICY_V1"
            or policy["accepted_ref"] != accepted_ref or policy["lane_id"] != lane_id
            or not isinstance(policy["rules"], list) or len(policy["rules"]) > 128
            or not isinstance(host_conditions, dict) or len(host_conditions) > 128):
        raise RouteError("SKIP_POLICY_INVALID_OR_UNBOUND")
    def identifier(value):
        return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,90}", value)
    if any(not identifier(k) or type(v) is not bool for k, v in host_conditions.items()):
        raise RouteError("SKIP_POLICY_HOST_CONDITIONS_INVALID")
    rules = {}
    for rule in policy["rules"]:
        if (not isinstance(rule, dict) or set(rule) != {"classname", "name", "condition"}
                or any(not isinstance(rule[k], str) or not rule[k].strip()
                       or len(rule[k]) > 2048 for k in ("classname", "name"))
                or not identifier(rule["condition"])):
            raise RouteError("SKIP_POLICY_RULE_INVALID")
        identity = (rule["classname"], rule["name"])
        if identity in rules:
            raise RouteError("SKIP_POLICY_DUPLICATE_CASE")
        rules[identity] = rule["condition"]
    observed = {}
    counts, digest = _junit_counts(report, case_outcomes=observed)
    missing = set(rules) - set(observed)
    unknown = {condition for condition in rules.values() if condition not in host_conditions}
    allowed = denied = 0
    for identity, (outcome, kind) in observed.items():
        if outcome != "skipped":
            continue
        # xfail and untyped reports are deliberately not accepted: the generic
        # unittest adapter currently cannot distinguish expected failures.
        if (identity in rules and host_conditions.get(rules[identity]) is True
                and kind == "pytest.skip"):
            allowed += 1
        else:
            denied += 1
    if command_exit_code or counts["failures"] or counts["errors"]:
        status = "COMMAND_OR_TEST_FAILURE"
    elif not counts["passed"]:
        status = "NO_PASSING_TESTS"
    elif missing or unknown or denied:
        status = "SKIP_POLICY_REVIEW_REQUIRED"
    elif allowed:
        status = "PARTIAL_SKIP_POLICY_MATCH_REPORTED"
    else:
        status = "NONEMPTY_PASS_REPORTED"
    return {"contract": "EG_SKIP_POLICY_PREVIEW_V1", "accepted_ref": accepted_ref,
            "lane_id": lane_id, "status": status, "counts": counts,
            "report_sha256": digest, "policy_sha256": hashlib.sha256(
                json.dumps(policy, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True).encode("utf-8")).hexdigest(),
            "host_conditions_sha256": hashlib.sha256(
                json.dumps(host_conditions, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True).encode("utf-8")).hexdigest(),
            "command_exit_code": command_exit_code,
            "allowed_skip_count": allowed, "denied_skip_count": denied,
            "missing_policy_case_count": len(missing), "unknown_condition_count": len(unknown),
            "host_context_verified": False, "policy_provenance_verified": False,
            "report_provenance": "SUPPLIED_UNVERIFIED", "merge_readiness": "UNVERIFIED",
            "review_required": True}


def runtime_audit_preview(audit, evidence):
    """Validate supplied lane reports against a recomputed committed audit.

    Evidence origin and freshness are not established by matching identifiers.
    No execution, readiness verdict, coverage attribution or pruning is allowed.
    """
    if (audit.get("contract") != COVERAGE_AUDIT_PREVIEW
            or audit.get("stage") not in VALID_LANE_STAGES
            or audit.get("source_trust") != "internal"
            or audit.get("config_source") != "BASE_COMMIT_PREVIEW"
            or audit.get("config_ref") != audit.get("base")
            or audit.get("catalog_comparison") != "SAME_BYTES"
            or audit.get("catalog_changed_in_diff")):
        raise RouteError("RUNTIME_AUDIT_REQUIRES_STABLE_INTERNAL_BASE_PREVIEW")
    binding = _runtime_binding(audit)
    if audit.get("audit_sha256", binding) != binding:
        raise RouteError("RUNTIME_AUDIT_BINDING_INCONSISTENT")
    if not isinstance(evidence, dict) or set(evidence) != {
            "contract", "audit_sha256", "tested_head", "run_id", "attempt", "lanes"}:
        raise RouteError("RUNTIME_EVIDENCE_INVALID")
    if evidence["contract"] != RUNTIME_EVIDENCE_INPUT:
        raise RouteError("RUNTIME_EVIDENCE_CONTRACT_MISMATCH")
    if evidence["audit_sha256"] != binding or evidence["tested_head"] != audit["head"]:
        raise RouteError("RUNTIME_EVIDENCE_BINDING_MISMATCH")
    run_id, attempt = evidence["run_id"], evidence["attempt"]
    if (not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", run_id)
            or type(attempt) is not int or not 1 <= attempt <= 1000000):
        raise RouteError("RUNTIME_EVIDENCE_RUN_ID_INVALID")
    selected = audit["selected_lane_ids"]
    if not isinstance(evidence["lanes"], list) or len(evidence["lanes"]) > 48:
        raise RouteError("RUNTIME_LANE_REPORTS_INVALID")
    supplied = {}
    for lane in evidence["lanes"]:
        if not isinstance(lane, dict) or set(lane) != {"id", "exit_code", "junit_xml"}:
            raise RouteError("RUNTIME_LANE_REPORT_INVALID")
        lid, code = lane["id"], lane["exit_code"]
        if not isinstance(lid, str) or lid not in selected or lid in supplied:
            raise RouteError("RUNTIME_UNSELECTED_OR_DUPLICATE_LANE")
        if type(code) is not int or not 0 <= code <= 255:
            raise RouteError("RUNTIME_LANE_EXIT_CODE_INVALID")
        if lane["junit_xml"] is not None and not isinstance(lane["junit_xml"], str):
            raise RouteError("JUNIT_REPORT_INVALID")
        supplied[lid] = lane
    rows = []
    for lid in selected:
        row = {"id": lid, "status": "NO_LANE_REPORT", "exit_code": None,
               "counts": None, "report_sha256": None, "diagnostic": None}
        lane = supplied.get(lid)
        if lane is not None:
            code, report = lane["exit_code"], lane["junit_xml"]
            row["exit_code"] = code
            if report is None:
                row["status"] = "COMMAND_FAILED_REPORTED" if code else "TEST_REPORT_MISSING"
            else:
                try:
                    counts, digest = _junit_counts(report)
                except RouteError as exc:
                    row["status"] = "INVALID_TEST_REPORT"
                    row["diagnostic"] = str(exc)
                else:
                    row.update(counts=counts, report_sha256=digest)
                    if counts["failures"] or counts["errors"]:
                        row["status"] = "TEST_FAILURE_REPORTED" if code else "EXIT_REPORT_CONFLICT"
                    elif code:
                        row["status"] = "COMMAND_FAILED_REPORTED"
                    elif counts["tests"] == 0:
                        row["status"] = "ZERO_TESTS_REPORTED"
                    elif counts["passed"] == 0:
                        row["status"] = "ALL_TESTS_SKIPPED_REPORTED"
                    elif counts["skipped"]:
                        row["status"] = "PARTIAL_SKIP_REPORTED"
                    else:
                        row["status"] = "NONEMPTY_PASS_REPORTED"
        rows.append(row)
    counts_by_status = {}
    report_groups = {}
    for row in rows:
        status = row["status"]
        counts_by_status[status] = counts_by_status.get(status, 0) + 1
        if row["report_sha256"]:
            report_groups.setdefault(row["report_sha256"], []).append(row["id"])
    repeated_reports = [sorted(ids) for ids in report_groups.values() if len(ids) > 1]
    return {"contract": RUNTIME_AUDIT_PREVIEW, "base": audit["base"], "head": audit["head"],
            "config_sha256": audit["config_sha256"], "config_ref": audit["config_ref"],
            "audit_sha256": binding, "stage": audit["stage"], "source_trust": audit["source_trust"],
            "reported_run_id": run_id, "reported_attempt": attempt,
            "evidence_origin": "CALLER_SUPPLIED_UNVERIFIED", "freshness_verified": False,
            "routing_audit_status": audit["audit_status"], "routing_counts": audit["routing_counts"],
            "lane_reports": rows, "lane_status_counts": counts_by_status,
            "repeated_report_lane_groups": sorted(repeated_reports),
            "reported_execution_status": ("NO_SELECTED_LANES" if not rows else
                "ALL_SELECTED_LANES_REPORT_NONEMPTY_PASS" if not repeated_reports and all(
                    row["status"] == "NONEMPTY_PASS_REPORTED" for row in rows) else "REVIEW_REQUIRED"),
            "coverage": "PREVIEW_ONLY", "runtime_coverage": "UNVERIFIED",
            "test_validity": "UNVERIFIED", "test_status": "NOT_RUN",
            "execution_authority": "NONE", "execution_allowed": False,
            "review_required": True, "full_suite_claim": False, "pruned_lane_ids": []}


def _line_source(raw):
    """Bounded UTF-8 source; LF is the physical Git line boundary."""
    if b"\x00" in raw or b"\r" in raw.replace(b"\r\n", b""):
        raise RouteError("LINE_SOURCE_NOT_SUPPORTED_TEXT")
    try:
        raw.decode("utf-8", "strict")
    except UnicodeError as exc:
        raise RouteError("LINE_SOURCE_NOT_SUPPORTED_TEXT") from exc
    count = raw.count(b"\n") + bool(raw and not raw.endswith(b"\n"))
    if count > LINE_FILE_LIMIT:
        raise RouteError("LINE_SOURCE_LIMIT_EXCEEDED")
    return count


def _changed_head_lines(repo, base, head, path, old_raw, new_raw):
    """Use zero-context Git hunks, not a worktree diff or report-supplied spans."""
    old_count, new_count = _line_source(old_raw), _line_source(new_raw)
    if old_raw == new_raw:
        return [], 0
    patch = git(repo, "--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv",
                "--no-color", "--no-renames", "--text", "--unified=0",
                "--inter-hunk-context=0", "--diff-algorithm=myers", "--no-indent-heuristic",
                "--output-indicator-new=+", "--output-indicator-old=-",
                "--output-indicator-context= ", base, head, "--", path)
    changed, removed = [], 0
    previous_old, previous_new = 0, 0
    old_lines = old_raw.split(b"\n")
    new_lines = new_raw.split(b"\n")
    active = False
    remaining_old = remaining_new = 0
    old_index = new_index = 0
    for line in patch.split(b"\n"):
        if line.startswith(b"@@"):
            if active and (remaining_old or remaining_new):
                raise RouteError("LINE_DIFF_HUNK_MISMATCH")
            match_ = re.fullmatch(rb"@@ -([0-9]+)(?:,([0-9]+))? \+([0-9]+)(?:,([0-9]+))? @@.*", line)
            if not match_:
                raise RouteError("LINE_DIFF_HUNK_INVALID")
            old_start, new_start = int(match_[1]), int(match_[3])
            remaining_old = int(match_[2]) if match_[2] is not None else 1
            remaining_new = int(match_[4]) if match_[4] is not None else 1
            if (old_start < previous_old or new_start < previous_new
                    or old_start > old_count or new_start > new_count
                    or (remaining_old and (old_start < 1 or old_start + remaining_old - 1 > old_count))
                    or (remaining_new and (new_start < 1 or new_start + remaining_new - 1 > new_count))):
                raise RouteError("LINE_DIFF_HUNK_OUT_OF_RANGE")
            previous_old = old_start + max(0, remaining_old - 1)
            previous_new = new_start + max(0, remaining_new - 1)
            changed.extend(range(new_start, new_start + remaining_new))
            removed += remaining_old
            old_index, new_index = old_start - 1, new_start - 1
            active = True
        elif active:
            if line.startswith(b"+") and remaining_new:
                if line[1:] != new_lines[new_index]:
                    raise RouteError("LINE_DIFF_SOURCE_MISMATCH")
                new_index += 1
                remaining_new -= 1
            elif line.startswith(b"-") and remaining_old:
                if line[1:] != old_lines[old_index]:
                    raise RouteError("LINE_DIFF_SOURCE_MISMATCH")
                old_index += 1
                remaining_old -= 1
            elif line.startswith(b"\\ ") or (not line and not remaining_old and not remaining_new):
                continue
            else:
                raise RouteError("LINE_DIFF_HUNK_MISMATCH")
    if not active or remaining_old or remaining_new or len(changed) != len(set(changed)):
        raise RouteError("LINE_DIFF_HUNK_MISMATCH")
    return changed, removed


def _line_inventory(audit, repo, inventory, nonregular_paths):
    """Restrict evidence to current changed regular implementation/contract blobs."""
    base, head = audit["base"], audit["head"]
    comparison = git(repo, "merge-base", "--all", base, head).decode("ascii").strip()
    if not SHA.fullmatch(comparison):
        raise RouteError("LINE_DIFF_BASE_INVALID")
    old_paths, old_special = tracked_entries(repo, comparison)
    old_regular = set(old_paths) - set(old_special)
    regular = set(inventory) - set(nonregular_paths)
    rows, total, attempted = [], 0, 0
    kinds = {"IMPLEMENTATION", "PUBLIC_CONTRACT", "SHARED_RUNTIME", "SECURITY"}
    for path_row in audit["path_audit"]:
        path = path_row["path"]
        row = {"path": path, "status": "NOT_SOURCE_SCOPE", "source_sha256": None,
               "source_line_count": None, "changed_head_lines": [], "removed_line_count": None}
        rows.append(row)
        if path_row["removed"]:
            row["status"] = "REMOVED_PATH_REVIEW"
            continue
        if path_row["nonregular"] or path in nonregular_paths:
            row["status"] = "NONREGULAR_PATH_REVIEW"
            continue
        if path_row["routing_status"] == "UNRESOLVED":
            row["status"] = "UNRESOLVED_PATH_REVIEW"
            continue
        if path_row["kind"] not in kinds:
            continue
        if attempted >= LINE_PATH_LIMIT:
            row["status"] = "LINE_PATH_BUDGET_EXCEEDED"
            continue
        attempted += 1
        try:
            if path not in regular or path in old_special:
                raise RouteError("LINE_SOURCE_NOT_REGULAR")
            new_raw = _read_target_blob(repo, head, path, regular)
            new_count = _line_source(new_raw)
            old_raw = _read_target_blob(repo, comparison, path, old_regular) if path in old_regular else b""
            lines, removed = _changed_head_lines(repo, comparison, head, path, old_raw, new_raw)
        except RouteError as exc:
            row.update(status="LINE_SOURCE_REVIEW", diagnostic=str(exc))
            continue
        if total + len(lines) > LINE_TOTAL_LIMIT:
            row["status"] = "LINE_TOTAL_BUDGET_EXCEEDED"
            continue
        total += len(lines)
        row.update(status="CHANGED_HEAD_LINES" if lines else "NO_CHANGED_HEAD_LINES_REVIEW",
                   source_sha256=hashlib.sha256(new_raw).hexdigest(), source_line_count=new_count,
                   changed_head_lines=lines, removed_line_count=removed)
    return comparison, rows


def line_audit_preview(audit, evidence, repo, inventory, nonregular_paths=()):
    """Join normalized, unverified line reports with per-obligation lane evidence."""
    if not isinstance(evidence, dict) or set(evidence) != {
            "contract", "runtime_evidence", "lane_coverage"} or evidence["contract"] != LINE_EVIDENCE_INPUT:
        raise RouteError("LINE_EVIDENCE_INVALID")
    runtime = runtime_audit_preview(audit, evidence["runtime_evidence"])
    comparison, sources = _line_inventory(audit, repo, inventory, nonregular_paths)
    source_by_path = {row["path"]: row for row in sources if row["status"] == "CHANGED_HEAD_LINES"}
    selected = set(audit["selected_lane_ids"])
    supplied_runtime = {row["id"] for row in runtime["lane_reports"] if row["exit_code"] is not None}
    repeated = {lid for group in runtime["repeated_report_lane_groups"] for lid in group}
    eligible = {row["id"] for row in runtime["lane_reports"]
                if row["status"] == "NONEMPTY_PASS_REPORTED" and row["id"] not in repeated}
    initially_eligible = set(eligible)
    # A reported pass cannot substitute for a missing or failed prerequisite.
    while True:
        blocked = {lane["id"] for lane in audit["lane_evidence"] if lane["id"] in eligible
                   and not set(lane["requires"]) <= eligible}
        if not blocked:
            break
        eligible -= blocked
    prerequisite_blocked = initially_eligible - eligible
    if not isinstance(evidence["lane_coverage"], list) or len(evidence["lane_coverage"]) > 48:
        raise RouteError("LINE_LANE_REPORTS_INVALID")
    coverage, seen_lanes = {}, set()
    entry_count = 0
    for lane in evidence["lane_coverage"]:
        if not isinstance(lane, dict) or set(lane) != {"id", "files"}:
            raise RouteError("LINE_LANE_REPORT_INVALID")
        lid = lane["id"]
        if not isinstance(lid, str) or lid not in selected or lid not in supplied_runtime or lid in seen_lanes:
            raise RouteError("LINE_UNSELECTED_UNREPORTED_OR_DUPLICATE_LANE")
        seen_lanes.add(lid)
        if not isinstance(lane["files"], list) or len(lane["files"]) > LINE_PATH_LIMIT:
            raise RouteError("LINE_FILES_INVALID")
        for file in lane["files"]:
            if not isinstance(file, dict) or set(file) != {"path", "source_sha256", "lines"}:
                raise RouteError("LINE_FILE_INVALID")
            path = file["path"]
            if not isinstance(path, str) or path not in source_by_path or (lid, path) in coverage:
                raise RouteError("LINE_PATH_NOT_IN_SCOPE_OR_DUPLICATE")
            source = source_by_path[path]
            if file["source_sha256"] != source["source_sha256"]:
                raise RouteError("LINE_SOURCE_DIGEST_MISMATCH")
            if not isinstance(file["lines"], list) or len(file["lines"]) > LINE_FILE_LIMIT:
                raise RouteError("LINE_ENTRIES_INVALID")
            hits = {}
            for pair in file["lines"]:
                if (not isinstance(pair, list) or len(pair) != 2
                        or any(type(v) is not int for v in pair)
                        or not 1 <= pair[0] <= source["source_line_count"]
                        or not 0 <= pair[1] <= 2147483647 or pair[0] in hits):
                    raise RouteError("LINE_ENTRY_INVALID_OR_DUPLICATE")
                hits[pair[0]] = pair[1]
                entry_count += 1
                if entry_count > LINE_TOTAL_LIMIT:
                    raise RouteError("LINE_REPORT_ENTRY_BUDGET_EXCEEDED")
            coverage[lid, path] = hits
    path_rows = {row["path"]: row for row in audit["path_audit"]}
    obligations = []
    work_units = 0
    for source in sources:
        if source["status"] != "CHANGED_HEAD_LINES":
            continue
        path = source["path"]
        lines = source["changed_head_lines"]
        for obligation in path_rows[path]["obligations"]:
            declared = obligation["declared_lanes"]
            work = len(lines) * max(1, len(declared))
            if work_units + work > LINE_OBLIGATION_WORK_LIMIT:
                obligations.append({"path": path, "domain": obligation["domain"], "status": obligation["status"],
                    "declared_lane_ids": declared, "usable_report_lane_ids": [], "lane_reports": [],
                    "reported_hit_count": None, "reported_zero_count": None, "missing_line_count": None,
                    "overlapping_usable_hit_count": None, "reported_zero_sample": [], "missing_line_sample": [],
                    "line_status": "LINE_OBLIGATION_BUDGET_EXCEEDED"})
                continue
            work_units += work
            usable = sorted(lid for lid in declared if lid in eligible and (lid, path) in coverage)
            lane_rows = []
            hit_lanes = {}
            for lid in usable:
                for number in lines:
                    if coverage[lid, path].get(number, 0) > 0:
                        hit_lanes.setdefault(number, []).append(lid)
            for lid in declared:
                hits = coverage.get((lid, path))
                lane_rows.append({"id": lid, "status": "PREREQUISITE_REPORT_NOT_ELIGIBLE" if lid in prerequisite_blocked else
                                  "RUNTIME_REPORT_NOT_ELIGIBLE" if lid not in eligible else
                                  "LINE_REPORT_MISSING" if hits is None else "LINE_REPORT_SUPPLIED",
                                  "reported_changed_hit_count": sum(hits.get(n, 0) > 0 for n in lines)
                                  if hits is not None else None,
                                  "unique_usable_hit_count": sum(ids == [lid] for ids in hit_lanes.values())
                                  if lid in usable else None})
            hit, zero, missing = [], [], []
            for number in lines:
                values = [coverage[lid, path][number] for lid in usable if number in coverage[lid, path]]
                (hit if any(v > 0 for v in values) else zero if values else missing).append(number)
            obligations.append({"path": path, "domain": obligation["domain"], "status": obligation["status"],
                "declared_lane_ids": declared, "usable_report_lane_ids": usable, "lane_reports": lane_rows,
                "reported_hit_count": len(hit), "reported_zero_count": len(zero),
                "missing_line_count": len(missing),
                "overlapping_usable_hit_count": sum(len(ids) > 1 for ids in hit_lanes.values()),
                "reported_zero_sample": zero[:32], "missing_line_sample": missing[:32],
                "line_status": ("NO_DECLARED_LANES" if not declared else
                                "NO_ELIGIBLE_LINE_REPORT" if not usable else
                                "ALL_CHANGED_LINES_REPORTED_HIT" if len(hit) == len(lines) else
                                "LINE_GAPS_REPORTED")})
    return {"contract": LINE_AUDIT_PREVIEW, "base": audit["base"], "head": audit["head"],
            "comparison_base": comparison, "config_sha256": audit["config_sha256"],
            "audit_sha256": runtime["audit_sha256"], "runtime_audit": runtime,
            "source_inventory": sources, "line_obligations": obligations,
            "prerequisite_blocked_lane_ids": sorted(prerequisite_blocked),
            "reported_line_entry_count": entry_count, "obligation_work_units": work_units,
            "supplied_line_envelope_sha256": hashlib.sha256(
                json.dumps(evidence, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
            ).hexdigest(),
            "evidence_origin": "CALLER_SUPPLIED_UNVERIFIED", "freshness_verified": False,
            "coverage": "PREVIEW_ONLY", "runtime_coverage": "UNVERIFIED",
            "test_validity": "UNVERIFIED", "test_status": "NOT_RUN",
            "execution_authority": "NONE", "execution_allowed": False,
            "review_required": True, "full_suite_claim": False, "pruned_lane_ids": []}


def redundancy_audit_preview(audit, evidence, repo, inventory, nonregular_paths=()):
    """Evaluate explicit supersedes edges as independent, non-executable reviews.

    Recompute B2 from the same validated envelope. Do not substitute a union
    of other lanes for the declared replacement, or mistake line hits for
    semantic equivalence. Never modify the selected set.
    """
    line = line_audit_preview(audit, evidence, repo, inventory, nonregular_paths)
    runtime = line["runtime_audit"]
    selected = audit["selected_lane_ids"]
    by_lane = {row["id"]: row for row in audit["lane_evidence"]}
    sources = {row["path"]: row for row in line["source_inventory"]}
    paths = {row["path"]: row for row in audit["path_audit"]}
    obligations = {}
    for row in line["line_obligations"]:
        obligations.setdefault(row["path"], []).append(row)
    coverage = {lane["id"]: {file["path"]: dict(file["lines"]) for file in lane["files"]}
                for lane in evidence["lane_coverage"]}
    repeated = {lid for group in runtime["repeated_report_lane_groups"] for lid in group}
    eligible = {row["id"] for row in runtime["lane_reports"]
                if row["status"] == "NONEMPTY_PASS_REPORTED" and row["id"] not in repeated}
    eligible -= set(line["prerequisite_blocked_lane_ids"])
    required = {dep for lane in by_lane.values() for dep in lane["requires"]}
    work_units = 0
    reviews = []
    for edge in audit["supersedes_reviews"]:
        lid, sub = edge["lane"], edge["supersedes"]
        blockers = []
        result = {"lane": lid, "supersedes": sub, "static_status": edge["status"],
                  "same_declared_invocation": edge["same_declared_invocation"],
                  "path_reviews": [], "reported_dominance": False,
                  "review_candidate": False, "pruning_allowed": False}
        reviews.append(result)
        if edge["status"] != "SEMANTIC_EQUIVALENCE_UNVERIFIED":
            blockers.append(edge["status"])
        if sub in required and "REQUIRED_PREREQUISITE" not in blockers:
            blockers.append("REQUIRED_PREREQUISITE")
        if lid not in by_lane or sub not in by_lane:
            if "NOT_BOTH_SELECTED" not in blockers:
                blockers.append("NOT_BOTH_SELECTED")
        if audit["audit_status"] != "DECLARATIONS_ONLY":
            blockers.append("ROUTING_AUDIT_NOT_CLEAR")
        if runtime["reported_execution_status"] != "ALL_SELECTED_LANES_REPORT_NONEMPTY_PASS":
            blockers.append("SELECTED_RUNTIME_REPORTS_NOT_ALL_NONEMPTY_PASS")
        if lid not in eligible or sub not in eligible:
            blockers.append("PAIR_RUNTIME_REPORT_NOT_ELIGIBLE")
        if blockers:
            result.update(status="BLOCKED_REVIEW", blockers=blockers)
            continue

        matched = set(by_lane[sub]["matched_files"])
        # A report from the subordinate on another changed path is evidence
        # outside its own routing declaration; do not silently drop it.
        extra = sorted(set(coverage.get(sub, {})) - matched)
        if extra:
            blockers.append("SUBORDINATE_REPORT_OUTSIDE_MATCHED_PATHS")
            result["extra_report_paths"] = extra[:32]
            result["extra_report_path_count"] = len(extra)
        if not matched:
            blockers.append("NO_MATCHED_SUBORDINATE_PATHS")
        any_hits = False
        for path in sorted(matched):
            source = sources.get(path)
            item = {"path": path, "status": "REVIEW_REQUIRED",
                    "line_count": None, "missing_pair_line_count": None,
                    "lost_reported_hit_count": None, "both_zero_count": None,
                    "subordinate_hit_count": None, "replacement_hit_count": None}
            result["path_reviews"].append(item)
            if (not source or source["status"] != "CHANGED_HEAD_LINES"
                    or path not in paths):
                item["status"] = "SOURCE_SCOPE_REVIEW_REQUIRED"
                blockers.append("SOURCE_SCOPE_REVIEW_REQUIRED")
                continue
            # Every obligation attributed to the subordinate must have been
            # satisfied by the replacement on its own, at the same level.
            sub_obligations = [o for o in paths[path]["obligations"] if sub in o["declared_lanes"]]
            if not sub_obligations or any(lid not in o["declared_lanes"] for o in sub_obligations):
                item["status"] = "PAIR_OBLIGATION_GAP"
                blockers.append("PAIR_OBLIGATION_GAP")
                continue
            indexed = {(o["domain"], o["status"]): o for o in obligations.get(path, [])}
            if any((o["domain"], o["status"]) not in indexed
                   or not {lid, sub} <= set(indexed[o["domain"], o["status"]]["usable_report_lane_ids"])
                   for o in sub_obligations):
                item["status"] = "PAIR_LINE_EVIDENCE_UNAVAILABLE"
                blockers.append("PAIR_LINE_EVIDENCE_UNAVAILABLE")
                continue
            lines = source["changed_head_lines"]
            item["line_count"] = len(lines)
            if work_units + len(lines) > REDUNDANCY_WORK_LIMIT:
                item["status"] = "REDUNDANCY_BUDGET_EXCEEDED"
                blockers.append("REDUNDANCY_BUDGET_EXCEEDED")
                continue
            work_units += len(lines)
            sub_hits = coverage.get(sub, {}).get(path, {})
            replacement_hits = coverage.get(lid, {}).get(path, {})
            absent = [n for n in lines if n not in sub_hits or n not in replacement_hits]
            lost = [n for n in lines if sub_hits.get(n, 0) > 0
                    and n in replacement_hits and replacement_hits[n] == 0]
            both_zero = [n for n in lines if n in sub_hits and n in replacement_hits
                         and sub_hits[n] == replacement_hits[n] == 0]
            sub_count = sum(sub_hits.get(n, 0) > 0 for n in lines)
            replacement_count = sum(replacement_hits.get(n, 0) > 0 for n in lines)
            any_hits |= sub_count > 0
            item.update(missing_pair_line_count=len(absent), lost_reported_hit_count=len(lost),
                        both_zero_count=len(both_zero), subordinate_hit_count=sub_count,
                        replacement_hit_count=replacement_count,
                        missing_pair_line_sample=absent[:32], lost_reported_hit_sample=lost[:32],
                        both_zero_sample=both_zero[:32])
            if absent:
                blockers.append("PAIR_LINE_ENTRIES_MISSING")
            if lost:
                blockers.append("SUBORDINATE_REPORTED_HITS_NOT_PRESERVED")
            if both_zero:
                blockers.append("BOTH_LANES_REPORT_ZERO_HITS")
            item["status"] = ("PAIR_LINE_GAP" if absent or lost or both_zero else
                              "REPLACEMENT_REPORTED_HITS_DOMINATE")
        if not any_hits:
            blockers.append("NO_POSITIVE_SUBORDINATE_HITS")
        result["blockers"] = sorted(set(blockers))
        if not blockers:
            result.update(status="REPORTED_CHANGED_LINE_DOMINANCE_REVIEW",
                          reported_dominance=True, review_candidate=True)
        else:
            result["status"] = "BLOCKED_REVIEW"
    return {"contract": REDUNDANCY_AUDIT_PREVIEW, "base": audit["base"], "head": audit["head"],
            "config_sha256": audit["config_sha256"], "audit_sha256": line["audit_sha256"],
            "supplied_line_envelope_sha256": line["supplied_line_envelope_sha256"],
            "routing_audit_status": audit["audit_status"], "reported_execution_status": runtime["reported_execution_status"],
            "duplicate_invocation_reviews": audit["duplicate_invocation_reviews"],
            "supersedes_pair_reviews": reviews, "review_candidate_count": sum(r["review_candidate"] for r in reviews),
            "selected_lane_ids": selected, "retained_lane_ids": list(selected), "pruned_lane_ids": [],
            "work_units": work_units, "evidence_origin": "CALLER_SUPPLIED_UNVERIFIED",
            "freshness_verified": False, "semantic_equivalence": "UNVERIFIED",
            "additional_required_evidence": ["TRUSTED_HOST_PROVENANCE", "COMPLETE_TEST_IDENTITY_AND_ASSERTION_EQUIVALENCE",
                                             "FULL_RELEVANT_BEHAVIOR_AND_BRANCH_COVERAGE", "ACCEPTED_PRUNING_POLICY"],
            "coverage": "PREVIEW_ONLY", "runtime_coverage": "UNVERIFIED",
            "test_validity": "UNVERIFIED", "test_status": "NOT_RUN",
            "execution_authority": "NONE", "execution_allowed": False,
            "review_required": True, "full_suite_claim": False, "pruning_allowed": False}


def run_classification_preview(args, *, domain_plan=False, lightweight_plan=False, lightweight_targets=False,
                               coverage_audit=False, runtime_audit=False, line_audit=False,
                               redundancy_audit=False):
    # No GitHub outputs, artifact writes, or execution-related knobs in inspection mode.
    if (args.github_output or args.output or args.trusted_ref or args.focused
            or args.keep_going or args.jobs != 1):
        raise RouteError("PREVIEW_READ_ONLY")
    if lightweight_targets and (args.worktree or args.preview_scope not in (None, "affected")
                                or args.preview_lane or args.preview_domain):
        raise RouteError("TARGET_PREVIEW_REQUIRES_COMMITTED_AFFECTED_SCOPE")
    coverage_audit = coverage_audit or runtime_audit or line_audit or redundancy_audit
    if coverage_audit and (args.worktree or args.config_source == "file"
                           or args.preview_scope or args.preview_domain or args.preview_lane
                           or args.require_complete_mapping):
        raise RouteError("COVERAGE_AUDIT_REQUIRES_COMMITTED_AFFECTED_SCOPE")
    if not args.base:
        raise RouteError("PREVIEW_REQUIRES_EXPLICIT_BASE")
    if args.config_ref and args.config_source != "base":
        raise RouteError("PREVIEW_CONFIG_REF_REQUIRES_BASE_SOURCE")
    base = _resolve_commit_arg(args.repo_root, args.base)
    head = _resolve_commit_arg(args.repo_root, args.head or "HEAD")
    config_ref = (head if args.config_source == "head" else
                  _resolve_commit_arg(args.repo_root, args.config_ref) if args.config_ref else base)
    if coverage_audit:
        config_paths, config_special = tracked_entries(args.repo_root, config_ref)
        if args.config_path not in config_paths or args.config_path in config_special:
            raise RouteError("COVERAGE_AUDIT_REQUIRES_REGULAR_COMMITTED_CATALOG")
    config, digest = read_catalog(args.repo_root, config_ref, args.config_path, args.config_source)
    if args.worktree:
        changed, entries = changes(args.repo_root, base, head, True), None
    else:
        changed, entries = _committed_name_status_snapshot(args.repo_root, base, head)
    result = classification_preview(
        config, changed, base, head, digest,
        nonregular_paths=nonregular_changes(args.repo_root, base, head, args.worktree),
        removed_paths=removed_paths(args.repo_root, base, head, args.worktree, entries=entries),
        executable_paths=preview_executable_paths(args.repo_root, base, head, changed, args.worktree),
        change_events=preview_change_events(args.repo_root, base, head, changed, args.worktree, entries=entries))
    result["config_source"] = {"base": "BASE_COMMIT_PREVIEW", "head": "HEAD_COMMIT_PREVIEW",
                               "file": "LOCAL_FILE_PREVIEW"}[args.config_source]
    result["config_ref"] = "LOCAL_FILE" if args.config_source == "file" else config_ref
    result["worktree_included"] = args.worktree
    if coverage_audit:
        tracked, special = tracked_entries(args.repo_root, head)
        audit = coverage_audit_preview(config, result, sorted(set(tracked) - set(special)),
                                       args.repo_root, head, nonregular_paths=special,
                                       stage=args.stage, source_trust=args.source_trust)
        # Record catalog drift independently of comparison-base changes.
        # The proposed catalog is not trusted or executed.
        audit["catalog_changed_in_diff"] = args.config_path in changed
        head_digest = None
        if args.config_path in tracked and args.config_path not in special:
            try:
                _, head_digest = read_catalog(args.repo_root, head, args.config_path, "head")
            except RouteError:
                pass
        audit["head_catalog_sha256"] = head_digest
        audit["catalog_comparison"] = ("HEAD_CATALOG_UNAVAILABLE_OR_INVALID" if head_digest is None else
                                       "SAME_BYTES" if head_digest == digest else "DIFFERENT_BYTES")
        if (audit["catalog_changed_in_diff"] or audit["catalog_comparison"] != "SAME_BYTES"
                or args.config_source == "head") and audit["audit_status"] != "DEFERRED":
            audit["audit_status"] = "REVIEW_REQUIRED"
        audit["audit_sha256"] = _runtime_binding(audit)
        if redundancy_audit:
            return redundancy_audit_preview(audit, _read_runtime_evidence(sys.stdin.buffer), args.repo_root,
                                            sorted(set(tracked) - set(special)), special)
        if line_audit:
            return line_audit_preview(audit, _read_runtime_evidence(sys.stdin.buffer), args.repo_root,
                                      sorted(set(tracked) - set(special)), special)
        if runtime_audit:
            return runtime_audit_preview(audit, _read_runtime_evidence(sys.stdin.buffer))
        return audit
    if lightweight_plan or lightweight_targets:
        if args.preview_domain or args.preview_scope == "domain":
            raise RouteError("DOMAIN_SCOPE_REQUIRES_DOMAIN_MODE")
        tracked, special = tracked_entries(args.repo_root, head)
        inventory = sorted(set(tracked) - set(special))
        if lightweight_targets:
            return lightweight_target_preview(config, result, inventory, args.repo_root, head,
                                              nonregular_paths=special, stage=args.stage,
                                              source_trust=args.source_trust)
        return lightweight_plan_preview(config, result, inventory,
                                        stage=args.stage, scope=args.preview_scope or "affected",
                                        focused=args.preview_lane, source_trust=args.source_trust)
    if domain_plan:
        return domain_plan_preview(config, result, stage=args.stage,
                                   scope=args.preview_scope or "affected",
                                   domain=args.preview_domain, focused=args.preview_lane,
                                   source_trust=args.source_trust)
    return result



def shell(t):
    lines = ["set -euo pipefail", 'workspace_root="$(pwd -P)"']
    if t.get("cwd", ".") != ".":
        lines.append("cd -- " + shlex.quote(t["cwd"]))
        lines.append('case "$(pwd -P)/" in "$workspace_root/"*) ;; '
                     '*) echo "CI_CWD_OUTSIDE_WORKSPACE" >&2; exit 2;; esac')
    for argv in t.get("setup", []) + [t["command"]]:
        lines.append(shlex.join(argv))
    return "\n".join(lines)


def select(config, changed, stage, base, head, digest, focused="",
           config_path=".github/ci-capabilities.json", source_trust="internal",
           nonregular_paths=None, import_only_paths=None, removed_paths=None):
    validate(config)
    if stage not in STAGES:
        raise RouteError("INVALID_STAGE")
    if source_trust not in ("internal", "fork"):
        raise RouteError("INVALID_SOURCE_TRUST")
    by_id = {t["id"]: t for t in config["tests"]}
    if stage == "focused" and focused not in by_id:
        raise RouteError("UNKNOWN_FOCUSED_TEST")
    unknown = []
    retired_docs = []
    substitutions = {}
    import_only = set(import_only_paths or []) & set(changed)
    nonregular = set(nonregular_paths or [])
    removed = set(removed_paths or [])
    doc_patterns = config.get("documentation_paths", [])

    def is_doc_exempt(path):
        return (path != config_path and path not in nonregular
                and descriptive_doc(path)
                and any(match(pat, path) for pat in doc_patterns))

    def is_retired_doc(path):
        return (path != config_path and path in removed
                and path not in nonregular and descriptive_doc(path))

    if stage in ("draft", "none"):
        selected = []
    elif stage == "focused":
        selected = [by_id[focused]]
    elif stage == "release":
        selected = [t for t in config["tests"] if "release" in effective_stages(t)]
    else:
        hits = set()
        any_catalog_covered = set()
        stage_covered = set()
        for test in config["tests"]:
            excludes = test.get("exclude_paths", [])
            include_docs = test.get("include_docs", False)
            matching = [
                path for path in changed
                if (include_docs or not is_doc_exempt(path))
                and any(match(pattern, path) for pattern in test["paths"])
                and not any(match(ex, path) for ex in excludes)
            ]
            if not matching:
                continue
            any_catalog_covered.update(matching)
            if stage not in effective_stages(test):
                continue
            stage_covered.update(matching)
            alternatives = test.get("import_only_alternatives", [])
            # Fork PRs must never downgrade a fork_safe=False lane via import-only substitution.
            if (source_trust == "internal" and alternatives
                    and all(path in import_only for path in matching)):
                substitutions[test["id"]] = {
                    "paths": matching, "alternatives": alternatives,
                }
                hits.update(alternatives)
            else:
                hits.add(test["id"])
        covered_basis = stage_covered if stage == "ready" else any_catalog_covered
        retired_docs = [
            path for path in changed
            if path != config_path and path not in covered_basis
            and not is_doc_exempt(path) and is_retired_doc(path)
        ]
        unknown = [
            path for path in changed
            if path != config_path and path not in covered_basis
            and not is_doc_exempt(path) and not is_retired_doc(path)
        ]
        if unknown:
            hits.update(
                fb for fb in config.get("fallback_tests", [])
                if stage in effective_stages(by_id[fb])
            )
        selected = [t for t in config["tests"] if t["id"] in hits]
    ids = {t["id"] for t in selected}
    by_id = {t["id"]: t for t in config["tests"]}
    def include_dependencies(name):
        for dependency in by_id[name].get("requires", []):
            if dependency not in ids:
                ids.add(dependency)
                include_dependencies(dependency)
    for item in list(ids):
        include_dependencies(item)
    selected = [t for t in config["tests"] if t["id"] in ids]
    # Another selected lane may still require a costly lane. Report only
    # substitutions that actually reduced the final selected test set.
    substitutions = {name: data for name, data in substitutions.items() if name not in ids}
    fork_blocked = []
    if source_trust == "fork":
        candidate_ids = {t["id"] for t in selected}
        safe_ids = set()
        # Resolve safe prerequisites independent of catalog display order.
        for _ in selected:
            for t in selected:
                if t.get("fork_safe", False) and all(
                        dep in safe_ids for dep in t.get("requires", [])):
                    safe_ids.add(t["id"])
        fork_blocked = sorted(candidate_ids - safe_ids)
        selected = [t for t in selected if t["id"] in safe_ids]
    superseded_ids = []
    if stage in ("milestone", "ready", "release") and selected:
        def _collect_superseded(tid, acc):
            for sub in by_id[tid].get("supersedes", []):
                if sub not in acc:
                    acc.add(sub)
                    _collect_superseded(sub, acc)

        raw_superseded = set()
        for t in selected:
            _collect_superseded(t["id"], raw_superseded)
        kept_after_sup = [t for t in selected if t["id"] not in raw_superseded]
        needed = {t["id"] for t in kept_after_sup}
        changed_needed = True
        while changed_needed:
            changed_needed = False
            for tid in list(needed):
                for dep in by_id[tid].get("requires", []):
                    if dep not in needed:
                        needed.add(dep)
                        changed_needed = True
        dropped = {t["id"] for t in selected if t["id"] not in needed}
        superseded_ids = [t["id"] for t in config["tests"] if t["id"] in dropped]
        selected = [t for t in selected if t["id"] in needed]
    matrix = [{"id": t["id"], "runner": t["runner"], "script": shell(t),
               "tier": t["tier"], "timeout_minutes": t.get("timeout_minutes", 20)}
              for t in selected]
    if len(json.dumps({"include": matrix}, separators=(",", ":"))) > 180000:
        raise RouteError("TEST_MATRIX_TOO_LARGE")
    config_changed = config_path in changed
    coverage = ("DEFERRED" if stage in ("draft", "none") else
                "FORK_PARTIAL" if fork_blocked else
                "FOCUSED_ONLY" if stage == "focused" else
                "FALLBACK_COVERED" if unknown and config.get("fallback_satisfies_ready", False) else
                "PARTIAL_UNMAPPED" if unknown else
                "BASELINE_CAPABILITIES_USED" if config_changed and stage == "ready" else
                "NO_TESTS_REQUIRED" if not matrix else "SELECTED_PENDING")
    return {"contract": PLAN, "base": base, "head": head, "stage": stage,
            "config_sha256": digest, "changed_paths": changed,
            "import_only_paths": sorted(import_only), "import_only_substitutions": substitutions,
            "selected_test_ids": [t["id"] for t in selected],
            "superseded_test_ids": superseded_ids,
            "unmapped_paths": unknown, "retired_doc_paths": retired_docs,
            "nonregular_paths": nonregular_paths or [],
            "coverage": coverage,
            # A fallback can prove readiness only if the accepted catalog
            # explicitly declares it sufficient for unknown paths.
            "review_required": ((stage not in ("draft", "none") and bool(fork_blocked)) or
                                (stage == "ready" and bool(unknown) and
                                 not config.get("fallback_satisfies_ready", False))),
            "fork_blocked_tests": fork_blocked,
            "source_trust": source_trust,
            "capabilities_changed": config_changed,
            "effective_tier": max(
                (t["tier"] for t in selected),
                key=lambda tier: TIER_ORDER[tier],
                default="V0",
            ),
            "run_tests": bool(matrix), "test_status": "NOT_RUN",
            "full_suite_claim": False, "matrix": {"include": matrix},
            "config_source": "ACCEPTED_BASE" if base != "LOCAL" else "LOCAL_FILE"}


def _committed_tree_raw(repo, ref, tree_reads=None):
    """Read tree bytes; reuse only within one caller-owned immutable plan."""
    if tree_reads is not None:
        if not SHA.fullmatch(ref):
            raise RouteError("INVALID_REF")
        if ref in tree_reads:
            return tree_reads[ref]
    tree_sha = git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{tree}").decode().strip()
    raw = git(repo, "ls-tree", "-r", "-z", tree_sha)
    if tree_reads is not None:
        if raw and not raw.endswith(b"\0"):
            raise RouteError("TRUNCATED_MODE_EVIDENCE")
        tree_reads[ref] = raw
    return raw


def tracked_entries(repo, ref="", *, tree_reads=None):
    """Return (tracked_paths, nonregular_paths) at ref or index/working tree."""
    if ref:
        raw = _committed_tree_raw(repo, ref, tree_reads)
    else:
        raw = git(repo, "ls-files", "--stage", "-z")
    paths = []
    nonregular = []
    for record in (r for r in raw.split(b"\0") if r):
        try:
            meta_bytes, path_bytes = record.split(b"\t", 1)
            mode = meta_bytes.decode("ascii").split(" ", 1)[0]
            path = path_bytes.decode("utf-8", "strict")
        except (UnicodeError, ValueError) as exc:
            raise RouteError("INVALID_PATH_ENCODING") from exc
        if not safe_path(path):
            raise RouteError("UNSAFE_PATH")
        is_special = mode not in ("100644", "100755")
        if not ref:
            try:
                lstat_mode = (repo / path).lstat().st_mode
                if not stat.S_ISREG(lstat_mode):
                    is_special = True
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise RouteError("INVALID_TRACKED_FILE_MODE") from exc
        paths.append(path)
        if is_special:
            nonregular.append(path)
    return sorted(set(paths)), sorted(set(nonregular))


def tracked_files(repo, ref=""):
    """Return tracked repository paths at ref (or index when ref is omitted)."""
    paths, _ = tracked_entries(repo, ref)
    return paths


def inspect_catalog_coverage(config, tracked, config_path=".github/ci-capabilities.json", nonregular_paths=None):
    """Detect dead globs, symlinks masquerading as docs, and unmapped tracked files."""
    validate(config)
    nonregular = set(nonregular_paths or [])
    doc_patterns = config.get("documentation_paths", [])
    dead_patterns = []
    dead_exclude_patterns = []
    for test in config["tests"]:
        for pat in test["paths"]:
            if not any(match(pat, p) for p in tracked):
                dead_patterns.append({"test_id": test["id"], "pattern": pat})
        for pat in test.get("exclude_paths", []):
            if not any(match(pat, p) for p in tracked):
                dead_exclude_patterns.append({"test_id": test["id"], "pattern": pat})

    dead_doc_patterns = [
        pat for pat in doc_patterns
        if not any(match(pat, p) and descriptive_doc(p) and p not in nonregular for p in tracked)
    ]

    def is_doc_exempt(path):
        return (path != config_path and path not in nonregular
                and descriptive_doc(path)
                and any(match(pat, path) for pat in doc_patterns))

    any_covered = set()
    ready_covered = set()
    for path in tracked:
        doc_exempt = is_doc_exempt(path)
        for test in config["tests"]:
            if ((test.get("include_docs", False) or not doc_exempt)
                    and any(match(pat, path) for pat in test["paths"])
                    and not any(match(ex, path) for ex in test.get("exclude_paths", []))):
                any_covered.add(path)
                if "ready" in effective_stages(test):
                    ready_covered.add(path)
    unmapped = [
        path for path in tracked
        if path != config_path and path not in ready_covered and not is_doc_exempt(path)
    ]
    return {
        "contract": CONTRACT,
        "tracked_file_count": len(tracked),
        "covered_file_count": len(ready_covered),
        "dead_patterns": dead_patterns,
        "dead_exclude_patterns": dead_exclude_patterns,
        "dead_doc_patterns": dead_doc_patterns,
        "nonregular_tracked_paths": sorted(nonregular),
        "release_only_tracked_paths": sorted(any_covered - ready_covered),
        "unmapped_tracked_paths": unmapped,
    }


def discover(repo):
    # Scan tracked paths, not the full filesystem: node_modules and model
    # caches can be enormous on a developer workstation.
    tracked = tracked_files(repo)
    candidates = [
        ("Package.swift", "Swift"),
        ("package.json", "Node"),
        ("pyproject.toml", "Python"),
        ("setup.py", "Python"),
        ("pytest.ini", "Python"),
        ("Cargo.toml", "Rust"),
        ("go.mod", "Go"),
        ("pom.xml", "JVM"),
        ("build.gradle", "JVM"),
        ("build.gradle.kts", "JVM"),
        ("Gemfile", "Ruby"),
    ]
    languages = set()
    manifests = []
    for p in tracked:
        matched = False
        for filename, label in candidates:
            if p == filename or p.endswith("/" + filename):
                languages.add(label)
                matched = True
        if p.endswith((".sln", ".csproj")):
            languages.add("DotNet")
            matched = True
        if matched:
            manifests.append(p)
    workflows = [
        p for p in tracked
        if p.startswith(".github/workflows/") and p.endswith((".yml", ".yaml"))
    ]
    return {
        "detected": sorted(languages),
        "manifests": sorted(manifests)[:32],
        "workflows": sorted(workflows),
        "action": "Review actual test commands and runner labels; commit accepted .github/ci-capabilities.json",
    }


def scaffold(repo):
    """Generate a starter EG_CI_CAPABILITIES_V1 draft from tracked repository manifests."""
    tracked = tracked_files(repo)
    doc_candidates = []
    for candidate in ("README.md", "docs/**", "archive/**", "examples/**"):
        if any(match(candidate, p) and descriptive_doc(p) for p in tracked):
            doc_candidates.append(candidate)

    manifest_specs = (
        ("Package.swift", "swift", "swift", "V2", ["macos-latest"], ["swift", "test"]),
        ("package.json", "node", "node", "V2", ["ubuntu-latest"], ["npm", "test"]),
        ("pytest.ini", "python", "pytest", "V2", ["ubuntu-latest"], ["python3", "-m", "pytest", "-q"]),
        ("pyproject.toml", "python", "python", "V2", ["ubuntu-latest"], ["python3", "-m", "unittest"]),
        ("Cargo.toml", "rust", "rust", "V2", ["ubuntu-latest"], ["cargo", "test"]),
        ("go.mod", "go", "go", "V2", ["ubuntu-latest"], ["go", "test", "./..."]),
        ("build.gradle", "jvm", "gradle", "V2", ["ubuntu-latest"], ["./gradlew", "test"]),
        ("build.gradle.kts", "jvm", "gradle", "V2", ["ubuntu-latest"], ["./gradlew", "test"]),
        ("pom.xml", "jvm", "maven", "V2", ["ubuntu-latest"], ["mvn", "test"]),
        ("Gemfile", "ruby", "ruby", "V2", ["ubuntu-latest"], ["bundle", "exec", "rake", "test"]),
    )
    tests = []
    used_ids = set()
    seen_dir_ecosystems = set()
    for filename, ecosystem, base_id, tier, runner, cmd in manifest_specs:
        matches = sorted(
            (p for p in tracked if p == filename or p.endswith("/" + filename)),
            key=lambda p: (0 if "/" not in p else 1, p),
        )
        for manifest_path in matches:
            parent = manifest_path.rsplit("/", 1)[0] if "/" in manifest_path else "."
            if (parent, ecosystem) in seen_dir_ecosystems:
                continue
            seen_dir_ecosystems.add((parent, ecosystem))
            lane_cmd = list(cmd)
            if filename == "pyproject.toml" and (repo / manifest_path).is_file():
                try:
                    if "[tool.pytest" in (repo / manifest_path).read_text(encoding="utf-8", errors="ignore"):
                        lane_cmd = ["python3", "-m", "pytest", "-q"]
                except OSError:
                    pass
            lane_id = base_id if parent == "." else re.sub(r"[^a-z0-9]+", "-", f"{parent}-{base_id}".lower()).strip("-")[:48]
            if not lane_id or not ID.fullmatch(lane_id) or lane_id in used_ids:
                idx = 2
                candidate_id = f"{base_id}-{idx}"
                while candidate_id in used_ids:
                    idx += 1
                    candidate_id = f"{base_id}-{idx}"
                lane_id = candidate_id
            used_ids.add(lane_id)
            lane = {
                "id": lane_id,
                "tier": tier,
                "paths": ["**"] if parent == "." else [f"{parent}/**"],
                "runner": runner,
                "fork_safe": True,
                "command": lane_cmd,
                "timeout_minutes": 20,
            }
            if parent != ".":
                lane["cwd"] = parent
            tests.append(lane)

    child_globs = sorted({f"{t['cwd']}/**" for t in tests if t.get("cwd", ".") != "."})
    if child_globs:
        for lane in tests:
            if lane.get("cwd", ".") == "." and lane["paths"] == ["**"]:
                lane["exclude_paths"] = child_globs

    if not tests:
        tests.append({
            "id": "repo-smoke",
            "tier": "V1",
            "paths": ["**"],
            "runner": ["ubuntu-latest"],
            "fork_safe": True,
            "command": ["echo", "Replace with project verification command"],
            "timeout_minutes": 10,
        })

    root_ids = [t["id"] for t in tests if t.get("cwd", ".") == "."]
    cfg = {
        "contract": CONTRACT,
        "documentation_paths": doc_candidates,
        "fallback_tests": [root_ids[0] if root_ids else tests[0]["id"]],
        "fallback_satisfies_ready": False,
        "tests": tests,
    }
    validate(cfg)
    return cfg


def topological_order(selected_tests, config):
    """Order selected tests so prerequisites and lighter tiers run before heavy dependents."""
    by_id = {t["id"]: t for t in selected_tests}
    catalog_index = {t["id"]: idx for idx, t in enumerate(config["tests"])}
    deps = {
        t["id"]: {d for d in t.get("requires", []) if d in by_id}
        for t in selected_tests
    }
    dependents = {t["id"]: [] for t in selected_tests}
    for tid, reqs in deps.items():
        for dep in reqs:
            dependents[dep].append(tid)
    ready = {tid for tid, reqs in deps.items() if not reqs}
    ordered = []
    while ready:
        nxt = min(ready, key=lambda tid: (TIER_ORDER[by_id[tid]["tier"]], catalog_index[tid]))
        ready.remove(nxt)
        ordered.append(by_id[nxt])
        for child in dependents[nxt]:
            deps[child].discard(nxt)
            if not deps[child]:
                ready.add(child)
    return ordered


def _run_single_lane(idx, total, test, repo_resolved, capture_output, io_lock, *,
                     command_env=None, setup_env=None):
    workdir = (repo_resolved / test.get("cwd", ".")).resolve()
    if not workdir.is_relative_to(repo_resolved):
        outcome = {
            "id": test["id"],
            "outcome": "CWD_OUTSIDE_WORKSPACE",
            "exit_code": 2,
            "duration_ms": 0,
        }
        with io_lock:
            print(f"[eg-ci {idx}/{total}] CWD_OUTSIDE_WORKSPACE {test['id']} (0ms)", file=sys.stderr, flush=True)
        return outcome

    with io_lock:
        print(f"[eg-ci {idx}/{total}] START {test['id']} ({test['tier']})", file=sys.stderr, flush=True)
    code = 0
    detail = "PASS"
    chunks = []
    started = time.monotonic()
    for step, argv in enumerate(test.get("setup", []) + [test["command"]]):
        env = command_env if step == len(test.get("setup", [])) else setup_env
        try:
            if capture_output:
                p = subprocess.run(
                    argv,
                    cwd=workdir,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env=env,
                    timeout=test.get("timeout_minutes", 20) * 60,
                    check=False,
                )
                if p.stdout:
                    chunks.append(p.stdout)
            else:
                p = subprocess.run(
                    argv,
                    cwd=workdir,
                    stdout=sys.stderr,
                    stderr=sys.stderr,
                    env=env,
                    timeout=test.get("timeout_minutes", 20) * 60,
                    check=False,
                )
            code = p.returncode
        except subprocess.TimeoutExpired as exc:
            if capture_output and exc.stdout:
                chunks.append(exc.stdout)
            code, detail = 124, "TIMEOUT"
        except OSError:
            code, detail = 127, "COMMAND_UNAVAILABLE"
        if code:
            if detail == "PASS":
                detail = "FAILED"
            break
    duration_ms = int((time.monotonic() - started) * 1000)
    with io_lock:
        if capture_output and chunks:
            for blob in chunks:
                text = blob.decode("utf-8", errors="replace") if isinstance(blob, bytes) else str(blob)
                print(text, end="" if text.endswith("\n") else "\n", file=sys.stderr)
        print(f"[eg-ci {idx}/{total}] {detail} {test['id']} ({duration_ms}ms)", file=sys.stderr, flush=True)
    return {
        "id": test["id"],
        "outcome": detail,
        "exit_code": code,
        "duration_ms": duration_ms,
    }


def execute_local(result, config, repo, keep_going=False, jobs=1):
    """Explicit local execution only; plan mode never runs commands."""
    selected = set(result["selected_test_ids"])
    ordered = topological_order(
        [t for t in config["tests"] if t["id"] in selected],
        config,
    )
    repo_resolved = repo.resolve()
    total = len(ordered)
    io_lock = threading.Lock()
    outcomes_by_id = {}
    failed_ids = set()

    if ordered and jobs <= 1:
        for idx, test in enumerate(ordered, start=1):
            if keep_going and any(dep in failed_ids for dep in test.get("requires", [])):
                outcomes_by_id[test["id"]] = {
                    "id": test["id"],
                    "outcome": "DEPENDENCY_FAILED",
                    "exit_code": 2,
                    "duration_ms": 0,
                }
                failed_ids.add(test["id"])
                print(f"[eg-ci {idx}/{total}] DEPENDENCY_FAILED {test['id']} (0ms)", file=sys.stderr, flush=True)
                continue
            outcome = _run_single_lane(idx, total, test, repo_resolved, capture_output=False, io_lock=io_lock)
            outcomes_by_id[test["id"]] = outcome
            if outcome["exit_code"]:
                failed_ids.add(test["id"])
                if not keep_going:
                    break
    elif ordered:
        by_id = {t["id"]: t for t in ordered}
        order_index = {t["id"]: idx for idx, t in enumerate(ordered, start=1)}
        remaining_deps = {
            t["id"]: {d for d in t.get("requires", []) if d in by_id}
            for t in ordered
        }
        started_ids = set()
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            inflight = {}
            while len(outcomes_by_id) < total:
                if keep_going:
                    progressed = True
                    while progressed:
                        progressed = False
                        for test in ordered:
                            tid = test["id"]
                            if tid in started_ids or tid in outcomes_by_id:
                                continue
                            if any(dep in failed_ids for dep in test.get("requires", [])):
                                started_ids.add(tid)
                                outcomes_by_id[tid] = {
                                    "id": tid,
                                    "outcome": "DEPENDENCY_FAILED",
                                    "exit_code": 2,
                                    "duration_ms": 0,
                                }
                                failed_ids.add(tid)
                                print(
                                    f"[eg-ci {order_index[tid]}/{total}] DEPENDENCY_FAILED {tid} (0ms)",
                                    file=sys.stderr,
                                    flush=True,
                                )
                                progressed = True
                if keep_going or not failed_ids:
                    ready = [
                        test for test in ordered
                        if test["id"] not in started_ids
                        and test["id"] not in outcomes_by_id
                        and not remaining_deps[test["id"]]
                    ]
                    for test in ready:
                        if len(inflight) >= jobs:
                            break
                        tid = test["id"]
                        started_ids.add(tid)
                        fut = pool.submit(
                            _run_single_lane,
                            order_index[tid],
                            total,
                            test,
                            repo_resolved,
                            True,
                            io_lock,
                        )
                        inflight[fut] = tid
                if not inflight:
                    break
                done, _ = concurrent.futures.wait(
                    inflight.keys(), return_when=concurrent.futures.FIRST_COMPLETED
                )
                for fut in done:
                    tid = inflight.pop(fut)
                    outcome = fut.result()
                    outcomes_by_id[tid] = outcome
                    if outcome["exit_code"]:
                        failed_ids.add(tid)
                    for pending_deps in remaining_deps.values():
                        pending_deps.discard(tid)

    outcomes = [outcomes_by_id[t["id"]] for t in ordered if t["id"] in outcomes_by_id]
    result["executed_tests"] = outcomes
    if any(item["exit_code"] for item in outcomes):
        result["test_status"] = "FAILED"
        return 1
    if result["review_required"]:
        result["test_status"] = "PARTIAL_REVIEW_REQUIRED"
        return 3
    result["test_status"] = "PASS" if outcomes else "NOT_RUN"
    return 0


def _resolve_commit_arg(repo, ref):
    if not ref or ref.startswith("-"):
        raise RouteError("INVALID_REF")
    if SHA.fullmatch(ref):
        return ref
    try:
        return git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    except RouteError as exc:
        raise RouteError("INVALID_REF") from exc


def _resolve_default_remote_ref(repo, default_branch=""):
    prefix = "refs/remotes/origin/"
    try:
        remote_default = git(repo, "symbolic-ref", "-q", "refs/remotes/origin/HEAD").decode().strip()
    except RouteError:
        remote_default = ""
    if default_branch:
        if not safe_path(default_branch):
            raise RouteError("INVALID_DEFAULT_BRANCH")
        declared_default = prefix + default_branch
        if remote_default and declared_default != remote_default:
            raise RouteError("DEFAULT_BRANCH_IDENTITY_MISMATCH")
        return declared_default
    if remote_default:
        return remote_default
    raise RouteError("DEFAULT_BRANCH_UNKNOWN_USE_DEFAULT_BRANCH")


def accepted_plan_digest(plan):
    """Canonical V2 plan digest, excluding only the digest field itself."""
    return hashlib.sha256(json.dumps(
        {k: v for k, v in plan.items() if k != "plan_sha256"},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False).encode("ascii")).hexdigest()


def accepted_plan_digest_valid(plan):
    """Fail closed on malformed or mismatched digest; never grants authority."""
    if not isinstance(plan, dict):
        return False
    digest = plan.get("plan_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return False
    try:
        return digest == accepted_plan_digest(plan)
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return False


def accepted_v2_plan(config, classification, accepted_ref, config_path, *, stage="ready",
                     source_trust="internal"):
    """Materialize only accepted, explicitly declared lane recipes.

    This is a host-review plan, not an execution token. Recompute selection
    rather than accepting caller-supplied lane IDs or a preview report.
    """
    validate_preview_catalog(config)
    if (config.get("contract") != PREVIEW_CONTRACT
            or classification.get("contract") != PREVIEW_REPORT
            or classification.get("catalog_contract") != PREVIEW_CONTRACT
            or classification.get("mode") != config["mode"]
            or classification.get("worktree_included")
            or not SHA.fullmatch(classification.get("base", ""))
            or not SHA.fullmatch(classification.get("head", ""))
            or stage not in ("ready", "milestone")
            or source_trust not in ("internal", "fork")
            or (source_trust == "fork" and config_path != ".github/ci-capabilities-v2.json")):
        raise RouteError("ACCEPTED_PLAN_PREVIEW_MISMATCH")
    plan = _affected_plan_preview(config, classification, stage=stage, scope="affected",
                                  source_trust=source_trust)
    selected = [row["id"] for row in plan["selected"]]
    by_id = {lane["id"]: lane for lane in config.get("tests", [])}
    seen = set()
    lanes = []
    for lid in selected:
        if lid not in by_id or lid in seen:
            raise RouteError("ACCEPTED_PLAN_INVALID_SELECTED_LANE")
        lane = by_id[lid]
        if (lane["scope"] == "full" or plan["stage"] not in _domain_preview_stages(lane)
                or not set(lane.get("requires", [])) <= seen):
            raise RouteError("ACCEPTED_PLAN_INVALID_LANE_ORDER_OR_SCOPE")
        seen.add(lid)
        lanes.append({"id": lid, "tier": lane["tier"], "scope": lane["scope"],
                      "runner": lane["runner"], "cwd": lane.get("cwd", "."),
                      "setup": lane.get("setup", []), "command": lane["command"],
                      "requires": lane.get("requires", []),
                      "timeout_minutes": lane.get("timeout_minutes", 20),
                      "fork_safe": lane.get("fork_safe", False),
                      "command_source": "ACCEPTED_CATALOG_DECLARATION"})
    issues = list(plan["mapping_issues"])
    if source_trust == "fork":
        for lane in lanes:
            if not lane["fork_safe"] or lane["runner"] != ["ubuntu-latest"]:
                issues.append({"code": "FORK_REQUIRES_SAFE_HOSTED_UBUNTU", "lane": lane["id"]})
    # A non-regular or unresolved path cannot be hidden by a broad match.
    for row in plan["path_impacts"]:
        if row["unresolved"] or "unknown" in row["statuses"]:
            issues.append({"code": "ACCEPTED_PLAN_UNRESOLVED_CHANGE", "path": row["path"]})
        if not row["documentation_candidate"] and not row.get("matched_lanes", []):
            issues.append({"code": "ACCEPTED_PLAN_NO_MATCHED_LANE", "path": row["path"]})
    if not selected and any(not row["documentation_candidate"] for row in plan["path_impacts"]):
        issues.append({"code": "ACCEPTED_PLAN_NO_SELECTED_LANES"})
    result = {"contract": ACCEPTED_V2_PLAN, "catalog_contract": PREVIEW_CONTRACT,
              "mode": config["mode"], "base": classification["base"], "head": classification["head"],
              "config_ref": classification["base"], "config_sha256": classification["config_sha256"],
              "config_path": config_path, "config_source": "HOST_SELECTED_LOCAL_DEFAULT_REF",
              "accepted_ref": accepted_ref, "scope": "affected", "stage": plan["stage"],
              "source_trust": source_trust, "changed_paths": [r["path"] for r in classification["changes"]],
              "selected_lane_ids": selected, "retained_lane_ids": list(selected), "pruned_lane_ids": [],
              "mapping_issues": issues, "path_impacts": plan["path_impacts"],
              "plan_status": ("BLOCKED_REVIEW" if issues else
                              "READY_FOR_HOST_REVIEW" if lanes else "NO_SELECTED_LANES"),
              "lane_specs": [] if issues else lanes,
              "coverage": "PLANNED_ONLY", "test_status": "NOT_RUN",
              "runtime_coverage": "UNVERIFIED", "test_validity": "UNVERIFIED",
              "execution_authority": "NONE", "execution_allowed": False,
              "review_required": True, "full_suite_claim": False,
              "host_ref_provenance_verified": False, "tested_checkout_verified": False,
              "static_candidates_executable": False}
    result["plan_sha256"] = accepted_plan_digest(result)
    return result


def run_accepted_v2_plan(args):
    """Local host-selected default-branch plan; no worktree or proposed commands."""
    if (args.worktree or args.output or args.github_output or args.focused or args.keep_going
            or args.jobs != 1 or args.preview_scope or args.preview_domain or args.preview_lane
            or args.require_complete_mapping or args.config_source != "base"
            or args.source_trust not in ("internal", "fork") or args.stage not in ("ready", "milestone")
            or (args.source_trust == "fork" and args.config_path != ".github/ci-capabilities-v2.json")):
        raise RouteError("ACCEPTED_PLAN_REQUIRES_COMMITTED_INTERNAL_OR_FORMAL_FORK_SCOPE")
    if not args.trusted_ref:
        raise RouteError("ACCEPTED_PLAN_REQUIRES_TRUSTED_REMOTE_REF")
    repo = args.repo_root
    accepted_ref = _resolve_default_remote_ref(repo, args.default_branch)
    prefix = "refs/remotes/origin/"
    if not accepted_ref.startswith(prefix) or not safe_path(accepted_ref[len(prefix):]):
        raise RouteError("ACCEPTED_PLAN_INVALID_DEFAULT_REF")
    if args.trusted_ref not in ("auto", accepted_ref):
        raise RouteError("TRUSTED_REF_NOT_DEFAULT_BRANCH")
    base = git(repo, "rev-parse", "--verify", "--end-of-options", accepted_ref + "^{commit}").decode().strip()
    if not SHA.fullmatch(base):
        raise RouteError("INVALID_REF")
    if args.base and _resolve_commit_arg(repo, args.base) != base:
        raise RouteError("ACCEPTED_PLAN_BASE_NOT_ACCEPTED_REF")
    if args.config_ref and args.config_ref != base:
        raise RouteError("TRUSTED_CONFIG_REF_MISMATCH")
    head = _resolve_commit_arg(repo, args.head or "HEAD")
    if git(repo, "merge-base", "--all", base, head).decode().strip() != base:
        raise RouteError("ACCEPTED_PLAN_HEAD_REQUIRES_ACCEPTED_ANCESTOR")
    if not safe_path(args.config_path):
        raise RouteError("INVALID_CONFIG_PATH")
    tree_reads = {}
    for ref in (base, head):
        tracked, special = tracked_entries(repo, ref, tree_reads=tree_reads)
        if args.config_path not in tracked or args.config_path in special:
            raise RouteError("ACCEPTED_PLAN_REQUIRES_REGULAR_CATALOG")
    config, digest = read_catalog(repo, base, args.config_path, "base")
    validate_preview_catalog(config)
    if config.get("contract") != PREVIEW_CONTRACT:
        raise RouteError("ACCEPTED_PLAN_REQUIRES_V2")
    _, head_digest = read_catalog(repo, head, args.config_path, "head")
    changed, entries = _committed_name_status_snapshot(repo, base, head)
    reviewed = getattr(args, "reviewed_catalog_sha256", "")
    catalog_change = head_digest != digest or args.config_path in changed
    if args.source_trust == "fork" and reviewed:
        raise RouteError("FORK_CATALOG_REVIEW_NOT_AUTHORIZED")
    if catalog_change:
        if not reviewed:
            raise RouteError("ACCEPTED_PLAN_CATALOG_CHANGE_REQUIRES_REVIEW")
        if (args.config_path != ".github/ci-capabilities-v2.json"
                or not re.fullmatch(r"[0-9a-f]{64}", reviewed)
                or reviewed != head_digest or head_digest == digest):
            raise RouteError("V2_CATALOG_REVIEW_DIGEST_OR_PATH_MISMATCH")
        # The proposed catalog is data only. Its commands never enter this plan.
        try:
            proposed = json.loads(git(repo, "show", head + ":" + args.config_path),
                                  object_pairs_hook=_unique_json_object)
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise RouteError("V2_CATALOG_REVIEW_INVALID_JSON") from exc
        if not isinstance(proposed, dict) or proposed.get("contract") != PREVIEW_CONTRACT:
            raise RouteError("V2_CATALOG_REVIEW_REQUIRES_V2")
        inventory, status = _check_v2_catalog_inventory(repo, head, args.config_path)
        if status or inventory["config_sha256"] != reviewed:
            raise RouteError("V2_CATALOG_REVIEW_INVENTORY_BLOCKED")
    elif reviewed:
        raise RouteError("V2_CATALOG_REVIEW_REQUIRES_CHANGED_CATALOG")
    cls = classification_preview(config, changed, base, head, digest,
        nonregular_paths=nonregular_changes(repo, base, head),
        removed_paths=removed_paths(repo, base, head, entries=entries, tree_reads=tree_reads),
        executable_paths=preview_executable_paths(repo, base, head, changed, tree_reads=tree_reads),
        change_events=preview_change_events(repo, base, head, changed, entries=entries))
    # Both modes use the same existing planner. No static adapter recipe is
    # promoted into an executable declaration.
    result = accepted_v2_plan(config, cls, accepted_ref, args.config_path, stage=args.stage,
                              source_trust=args.source_trust)
    if catalog_change:
        result["catalog_change_review"] = {
            "candidate_config_ref": head, "candidate_config_sha256": reviewed,
            "inventory_status": "VALID", "command_source": "ACCEPTED_BASE_ONLY",
            "candidate_catalog_recipes_selected": False, "merge_authority": "NONE"}
        result["plan_sha256"] = accepted_plan_digest(result)
    return result


def _verify_inert_gitlinks(root, plan, allowed):
    """Host opt-in for unchanged, uninitialized gitlinks only; never fetch them."""
    if (len(allowed) > 16 or len(set(allowed)) != len(allowed)
            or any(not safe_path(p) or any(c in p for c in "*?[]:") for p in allowed)):
        raise RouteError("ACCEPTED_RUN_INVALID_INERT_GITLINK_ALLOWLIST")
    expected = set(allowed)
    # Compare exact Git tree and stage-zero index entries. A symlink is never
    # treated as a gitlink; a changed pin or .gitmodules requires review.
    def tree_entries(ref):
        rows = {}
        raw = git(root, "ls-tree", "-r", "-z", ref)
        if raw and not raw.endswith(b"\0"):
            raise RouteError("ACCEPTED_RUN_INVALID_GITLINK_TREE")
        for record in (x for x in raw.split(b"\0") if x):
            metadata, path = record.split(b"\t", 1)
            name = path.decode("utf-8", "strict")
            mode, kind, sha = metadata.decode("ascii").split(" ")
            if mode not in ("100644", "100755") or name == ".gitmodules":
                rows[name] = (mode, kind, sha)
        return rows
    try:
        before, after = tree_entries(plan["base"]), tree_entries(plan["head"])
        for entries in (before, after):
            if set(entries) - {".gitmodules"} != expected:
                raise RouteError("ACCEPTED_RUN_NONREGULAR_TREE")
        modules = before.get(".gitmodules")
        if (not modules or modules[0] != "100644" or modules[1] != "blob"
                or modules != after.get(".gitmodules")):
            raise RouteError("ACCEPTED_RUN_GITMODULES_CHANGED_OR_INVALID")
        index = {}
        raw = git(root, "ls-files", "--stage", "-z")
        if raw and not raw.endswith(b"\0"):
            raise RouteError("ACCEPTED_RUN_INVALID_GITLINK_INDEX")
        for record in (x for x in raw.split(b"\0") if x):
            metadata, path = record.split(b"\t", 1)
            name = path.decode("utf-8", "strict")
            if name in expected or name == ".gitmodules":
                mode, sha, stage = metadata.decode("ascii").split(" ")
                if stage != "0" or name in index:
                    raise RouteError("ACCEPTED_RUN_INVALID_GITLINK_INDEX")
                index[name] = (mode, sha)
        if index.get(".gitmodules") != (modules[0], modules[2]):
            raise RouteError("ACCEPTED_RUN_GITMODULES_CHANGED_OR_INVALID")
        pins = {}
        for path in sorted(expected):
            entry = before[path]
            if (entry[0:2] != ("160000", "commit") or not SHA.fullmatch(entry[2])
                    or entry != after[path] or index.get(path) != (entry[0], entry[2])):
                raise RouteError("ACCEPTED_RUN_GITLINK_PIN_CHANGED_OR_INVALID")
            current = root
            for part in path.split("/"):
                current = current / part
                try:
                    info = current.lstat()
                except FileNotFoundError:
                    break
                if not stat.S_ISDIR(info.st_mode):
                    raise RouteError("ACCEPTED_RUN_GITLINK_PATH_NOT_DIRECTORY")
            else:
                # Git status can ignore files in uninitialized submodule paths.
                # Even an initialized .git file, or an ignored file, is refused.
                if any(current.iterdir()):
                    raise RouteError("ACCEPTED_RUN_GITLINK_NOT_INERT")
            pins[path] = entry[2]
        return pins
    except (UnicodeError, ValueError, OSError) as exc:
        # RouteError may be a ValueError subclass; preserve explicit diagnostics.
        if isinstance(exc, RouteError):
            raise
        raise RouteError("ACCEPTED_RUN_GITLINK_INSPECTION_FAILED") from exc


def _verify_accepted_checkout(repo, plan, allowed_gitlinks=()):
    """Conservative Git boundary for the initial committed local executor.

    This is not a sandbox or cryptographic worktree attestation. The host
    must supply an isolated checkout, trusted Git config, runtime and router.
    """
    root = Path(git(repo, "rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve()
    if root != repo.resolve():
        raise RouteError("ACCEPTED_RUN_REQUIRES_REPO_ROOT")
    if git(repo, "rev-parse", "HEAD").decode().strip() != plan["head"]:
        raise RouteError("ACCEPTED_RUN_CHECKOUT_HEAD_MISMATCH")
    if git(repo, "rev-parse", "--verify", plan["accepted_ref"] + "^{commit}").decode().strip() != plan["base"]:
        raise RouteError("ACCEPTED_RUN_BASE_MOVED")
    # Reject hidden index flags rather than letting status omit those files.
    flags = git(repo, "ls-files", "-v", "-z")
    if any(not entry.startswith(b"H ") for entry in flags.split(b"\0") if entry):
        raise RouteError("ACCEPTED_RUN_UNSUPPORTED_INDEX_FLAGS")
    _, special = tracked_entries(repo, plan["head"])
    if allowed_gitlinks:
        _verify_inert_gitlinks(root, plan, allowed_gitlinks)
    elif special:
        raise RouteError("ACCEPTED_RUN_NONREGULAR_TREE")
    if git(repo, "-c", "core.fileMode=true", "status", "--porcelain=v1", "-z",
           "--untracked-files=all", "--ignored", "--ignore-submodules=none"):
        raise RouteError("ACCEPTED_RUN_WORKTREE_NOT_CLEAN")
    return root


def _load_skip_policy_review(root, plan, expected_digest, condition_flags):
    """Load one optional policy from accepted Git, not the candidate worktree."""
    if not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
        raise RouteError("SKIP_POLICY_REQUIRES_REVIEWED_DIGEST")
    path = ".github/ci-skip-policy.json"
    blobs = []
    for ref in (plan["base"], plan["head"]):
        tracked, special = tracked_entries(root, ref)
        if path not in tracked or path in special:
            raise RouteError("SKIP_POLICY_REQUIRES_REGULAR_COMMITTED_FILE")
        raw = _read_target_blob(root, ref, path, set(tracked))
        blobs.append(raw)
    if blobs[0] != blobs[1]:
        raise RouteError("SKIP_POLICY_CHANGE_REQUIRES_REVIEW")
    if hashlib.sha256(blobs[0]).hexdigest() != expected_digest:
        raise RouteError("SKIP_POLICY_DIGEST_MISMATCH")
    try:
        stored = json.loads(blobs[0].decode("utf-8", "strict"), object_pairs_hook=_unique_json_object)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise RouteError("SKIP_POLICY_JSON_INVALID") from exc
    if not isinstance(stored, dict) or set(stored) != {"contract", "lane_id", "rules"}:
        raise RouteError("SKIP_POLICY_FILE_INVALID")
    lane_id = stored["lane_id"]
    if not any(lane["id"] == lane_id and lane["tier"] != "V0" for lane in plan["lane_specs"]):
        raise RouteError("SKIP_POLICY_LANE_NOT_SELECTED_TEST")
    conditions = {}
    if len(condition_flags) > 128:
        raise RouteError("SKIP_POLICY_TOO_MANY_CONDITIONS")
    for flag in condition_flags:
        key, sep, value = flag.partition("=")
        if (not sep or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,90}", key)
                or value not in ("true", "false") or key in conditions):
            raise RouteError("SKIP_POLICY_CONDITION_FLAG_INVALID")
        conditions[key] = value == "true"
    policy = dict(stored, accepted_ref=plan["base"])
    # Validate schema before any candidate commands. Empty report is not a pass.
    skip_policy_preview("<testsuite/>", policy, accepted_ref=plan["base"],
                        lane_id=lane_id, host_conditions=conditions, command_exit_code=0)
    if set(conditions) != {rule["condition"] for rule in policy["rules"]}:
        raise RouteError("SKIP_POLICY_CONDITIONS_NOT_EXACT")
    return {"policy": policy, "conditions": conditions, "blob_sha256": expected_digest}


def _policy_adapter_bundle(root, expected_digest):
    """Host-owned adapter bundle, separate from the tested checkout."""
    scripts = Path(__file__).resolve().parents[3] / "scripts"
    if (not re.fullmatch(r"[0-9a-f]{64}", expected_digest)
            or not scripts.is_dir() or scripts.is_symlink()
            or scripts.resolve().is_relative_to(root) or root.is_relative_to(scripts.resolve())):
        raise RouteError("SKIP_GATE_REQUIRES_EXTERNAL_REVIEWED_ADAPTER")
    digests = {}
    for name in ("ci-python-junit.py", "ci-pytest-strict.py", "ci-unittest-junit.py"):
        path = scripts / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > TARGET_BLOB_LIMIT:
            raise RouteError("SKIP_GATE_ADAPTER_FILE_INVALID")
        with path.open("rb") as stream:
            raw = stream.read(TARGET_BLOB_LIMIT + 1)
        if len(raw) > TARGET_BLOB_LIMIT:
            raise RouteError("SKIP_GATE_ADAPTER_FILE_INVALID")
        digests[name] = hashlib.sha256(raw).hexdigest()
    digest = hashlib.sha256(json.dumps(digests, sort_keys=True, separators=(",", ":"),
                                        ensure_ascii=True).encode("ascii")).hexdigest()
    if digest != expected_digest:
        raise RouteError("SKIP_GATE_ADAPTER_DIGEST_MISMATCH")
    return scripts / "ci-python-junit.py"


def _policy_lane_recipe(root, plan, review, expected_digest):
    """Accept only the explicit policy-enabled pytest recipe, no shell/setup."""
    lane = next(lane for lane in plan["lane_specs"] if lane["id"] == review["policy"]["lane_id"])
    command = lane["command"]
    if (lane["cwd"] != "." or lane["setup"]
            or command[:2] != ["python3", "scripts/ci-python-junit.py"]
            or len(command) < 5 or command[3] != "--reject-xpass"):
        raise RouteError("SKIP_GATE_REQUIRES_STRICT_PYTEST_RECIPE")
    tail = command[4:]
    if command[2] == "pytest":
        if any(not re.fullmatch(r"tests/(?:[A-Za-z0-9_-]+/)*test_[A-Za-z0-9_]+\.py", p)
               for p in tail) or len(tail) != len(set(tail)) or len(tail) > 512:
            raise RouteError("SKIP_GATE_INVALID_PYTEST_RECIPE")
    elif command[2] == "pytest-groups":
        if tail[:2] != ["--accepted-base", "@accepted-base"]:
            raise RouteError("SKIP_GATE_REQUIRES_ACCEPTED_BASE_TOKEN")
        flags = tail[2:]
        if flags and flags[-1] == "--validate-json-examples":
            flags = flags[:-1]
        if (not flags or len(flags) % 2 or len(flags) > 16
                or any(flags[i] != "--group" or
                       not re.fullmatch(r"test_[A-Za-z0-9_*]{1,100}\.py", flags[i + 1])
                       for i in range(0, len(flags), 2))
                or len(set(flags[1::2])) != len(flags[1::2])):
            raise RouteError("SKIP_GATE_INVALID_DYNAMIC_RECIPE")
        tail = ["--accepted-base", plan["base"], *tail[2:]]
    else:
        raise RouteError("SKIP_GATE_REQUIRES_STRICT_PYTEST_RECIPE")
    adapter = _policy_adapter_bundle(root, expected_digest)
    return dict(lane, command=[sys.executable, "-I", "-B", str(adapter), *command[2:4], *tail])


def _policy_report_gate(report, exit_code):
    """Reconcile the selected lane only; retain raw strict report status."""
    if exit_code != 0:
        return "POLICY_REVIEW_REQUIRED"
    preview = report.get("skip_policy_preview", {})
    if (preview.get("report_sha256") != report.get("report_sha256")
            or preview.get("counts") != report.get("counts")
            or preview.get("command_exit_code") != 0
            or any(preview.get(k) != 0 for k in ("denied_skip_count", "missing_policy_case_count",
                                                "unknown_condition_count"))):
        return "POLICY_REVIEW_REQUIRED"
    counts = report.get("counts") or {}
    if (report.get("status") == "PARTIAL_SKIP_REPORTED"
            and preview.get("status") == "PARTIAL_SKIP_POLICY_MATCH_REPORTED"
            and counts.get("passed", 0) > 0 and counts.get("skipped", 0) > 0
            and not counts.get("failures") and not counts.get("errors")
            and preview.get("allowed_skip_count") == counts["skipped"]):
        return "POLICY_PARTIAL_SKIP_ACCEPTED"
    if (report.get("status") == "NONEMPTY_PASS_REPORTED"
            and preview.get("status") == "NONEMPTY_PASS_REPORTED"
            and preview.get("allowed_skip_count") == 0):
        return "POLICY_NONEMPTY_PASS_ACCEPTED"
    return "POLICY_REVIEW_REQUIRED"


def _read_collected_junit(directory_fd, *, skip_review=None, command_exit_code=None):
    """Read only a bounded regular file in the original host-created directory."""
    try:
        fd = os.open("junit.xml", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
    except FileNotFoundError:
        return {"status": "TEST_REPORT_MISSING", "counts": None, "report_sha256": None}
    except OSError:
        return {"status": "INVALID_TEST_REPORT", "diagnostic": "JUNIT_FILE_UNAVAILABLE",
                "counts": None, "report_sha256": None}
    try:
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > JUNIT_REPORT_LIMIT:
                raise RouteError("JUNIT_FILE_NOT_BOUNDED_REGULAR")
            raw = stream.read(JUNIT_REPORT_LIMIT + 1)
            if len(raw) > JUNIT_REPORT_LIMIT:
                raise RouteError("JUNIT_REPORT_TOO_LARGE")
            report_text = raw.decode("utf-8", "strict")
            counts, digest = _junit_counts(report_text)
    except (OSError, UnicodeError, RouteError) as exc:
        return {"status": "INVALID_TEST_REPORT", "diagnostic": str(exc) if isinstance(exc, RouteError)
                else "JUNIT_FILE_READ_FAILED", "counts": None, "report_sha256": None}
    if counts["failures"] or counts["errors"]:
        status = "TEST_FAILURE_REPORTED"
    elif not counts["tests"]:
        status = "ZERO_TESTS_REPORTED"
    elif not counts["passed"]:
        status = "ALL_TESTS_SKIPPED_REPORTED"
    elif counts["skipped"]:
        status = "PARTIAL_SKIP_REPORTED"
    else:
        status = "NONEMPTY_PASS_REPORTED"
    result = {"status": status, "counts": counts, "report_sha256": digest}
    if skip_review is not None:
        policy = skip_review["policy"]
        result["skip_policy_preview"] = skip_policy_preview(
            report_text, policy, accepted_ref=policy["accepted_ref"], lane_id=policy["lane_id"],
            host_conditions=skip_review["conditions"], command_exit_code=command_exit_code)
        result["skip_policy_preview"]["accepted_policy_blob_sha256"] = skip_review["blob_sha256"]
    return result


def _run_lane_with_junit(idx, total, lane, root, io_lock, report_root, *, skip_review=None):
    """Give only the test command a fresh external report destination."""
    setup_env = dict(os.environ)
    setup_env.pop("EG_CI_JUNIT_PATH", None)
    if lane["tier"] == "V0":
        outcome = _run_single_lane(idx, total, lane, root, capture_output=False, io_lock=io_lock,
                                   setup_env=setup_env, command_env=setup_env)
        return outcome, {"status": "V0_NONTEST_COMMAND", "counts": None, "report_sha256": None}
    with tempfile.TemporaryDirectory(prefix="lane-", dir=report_root) as directory:
        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            command_env = dict(setup_env, EG_CI_JUNIT_PATH=str(Path(directory) / "junit.xml"))
            outcome = _run_single_lane(idx, total, lane, root, capture_output=False, io_lock=io_lock,
                                       setup_env=setup_env, command_env=command_env)
            report = _read_collected_junit(directory_fd, skip_review=skip_review,
                                           command_exit_code=outcome["exit_code"])
        finally:
            os.close(directory_fd)
    if report["status"] == "TEST_FAILURE_REPORTED" and not outcome["exit_code"]:
        report["status"] = "EXIT_REPORT_CONFLICT"
    elif report["status"] == "NONEMPTY_PASS_REPORTED" and outcome["exit_code"]:
        report["status"] = "COMMAND_FAILED_REPORTED"
    return outcome, report


def run_accepted_v2(args):
    """Explicit, sequential local execution using the existing lane runner.

    The reviewed digest is a consistency check, not authorization from a
    remote service. Runner labels are host declarations, not attestations.
    """
    if not SHA.fullmatch(args.head or "") or not re.fullmatch(r"[0-9a-f]{64}", args.expect_plan_sha256 or ""):
        raise RouteError("ACCEPTED_RUN_REQUIRES_HEAD_AND_PLAN_DIGEST")
    labels = args.runner_label
    if (not labels or len(labels) > 8 or len(set(labels)) != len(labels)
            or any(not re.fullmatch(r"[\w.:-]{1,90}", label) for label in labels)):
        raise RouteError("ACCEPTED_RUN_INVALID_RUNNER_LABELS")
    # Fork plans are formal read-only evidence until a dedicated isolated
    # hosted execution boundary is wired. Local and Mac execution stay denied.
    if args.source_trust == "fork":
        raise RouteError("FORK_EXECUTION_REQUIRES_DEDICATED_HOSTED_BOUNDARY")
    plan = run_accepted_v2_plan(args)
    if plan["plan_sha256"] != args.expect_plan_sha256:
        raise RouteError("ACCEPTED_RUN_PLAN_DIGEST_MISMATCH")
    if plan["plan_status"] == "BLOCKED_REVIEW":
        raise RouteError("ACCEPTED_RUN_PLAN_BLOCKED")
    allowed_gitlinks = args.allow_inert_gitlink
    root = _verify_accepted_checkout(args.repo_root, plan, allowed_gitlinks)
    inert_pins = _verify_inert_gitlinks(root, plan, allowed_gitlinks) if allowed_gitlinks else {}
    lanes = plan["lane_specs"]
    for lane in lanes:
        if len(set(lane["runner"])) != len(lane["runner"]) or set(lane["runner"]) != set(labels):
            raise RouteError("ACCEPTED_RUN_RUNNER_LABEL_MISMATCH")
        cwd = (root / lane["cwd"]).resolve()
        if not cwd.is_relative_to(root) or not cwd.is_dir():
            raise RouteError("ACCEPTED_RUN_INVALID_CWD")
    if args.collect_junit:
        if os.name != "posix" or not all(hasattr(os, flag) for flag in ("O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK")):
            raise RouteError("ACCEPTED_RUN_JUNIT_REQUIRES_POSIX")
        report_root = Path(tempfile.gettempdir()).resolve()
        if report_root.is_relative_to(root):
            raise RouteError("ACCEPTED_RUN_REPORT_TEMP_INSIDE_WORKSPACE")
    else:
        report_root = None
    skip_review = None
    if args.skip_policy_preview_digest or args.skip_policy_condition:
        if not args.collect_junit:
            raise RouteError("SKIP_POLICY_PREVIEW_REQUIRES_JUNIT")
        skip_review = _load_skip_policy_review(root, plan, args.skip_policy_preview_digest,
                                               args.skip_policy_condition)
    policy_lane = None
    if args.allow_policy_skips or args.skip_policy_adapter_digest:
        if not args.allow_policy_skips or skip_review is None or not args.skip_policy_adapter_digest:
            raise RouteError("SKIP_GATE_REQUIRES_EXPLICIT_POLICY_AND_ADAPTER_DIGEST")
        policy_lane = _policy_lane_recipe(root, plan, skip_review, args.skip_policy_adapter_digest)
    rows = []
    stopped = None
    workspace_verified = True
    report_digests = set()
    io_lock = threading.Lock()
    for idx, lane in enumerate(lanes, start=1):
        row = {"id": lane["id"], "tier": lane["tier"], "status": "NOT_RUN",
               "command_exit_code": None, "duration_ms": None}
        rows.append(row)
        if stopped:
            row["diagnostic"] = "EARLIER_LANE_OR_CHECKOUT_FAILED"
            continue
        try:
            _verify_accepted_checkout(root, plan, allowed_gitlinks)
        except RouteError as exc:
            stopped = str(exc)
            workspace_verified = False
            row["diagnostic"] = stopped
            continue
        if args.collect_junit:
            try:
                lane_review = skip_review if (skip_review is not None and
                    skip_review["policy"]["lane_id"] == lane["id"]) else None
                execution_lane = lane
                if policy_lane is not None and lane["id"] == policy_lane["id"]:
                    try:
                        execution_lane = _policy_lane_recipe(root, plan, skip_review,
                                                             args.skip_policy_adapter_digest)
                    except RouteError as exc:
                        stopped = str(exc)
                        row["diagnostic"] = stopped
                        continue
                outcome, report = _run_lane_with_junit(idx, len(lanes), execution_lane, root, io_lock, report_root,
                                                       skip_review=lane_review)
            except OSError:
                stopped = "JUNIT_COLLECTION_IO_FAILURE"
                row["status"] = "COMMAND_OUTCOME_UNKNOWN"
                row["diagnostic"] = stopped
                workspace_verified = False
                continue
            digest = report["report_sha256"]
            if digest and digest in report_digests:
                report["status"] = "REPEATED_REPORT_BYTES"
            if digest:
                report_digests.add(digest)
            row["test_report"] = report
            if policy_lane is not None and lane["id"] == policy_lane["id"]:
                row["policy_gate_status"] = _policy_report_gate(report, outcome["exit_code"])
                try:
                    _policy_adapter_bundle(root, args.skip_policy_adapter_digest)
                except (RouteError, OSError):
                    row["policy_gate_status"] = "POLICY_REVIEW_REQUIRED"
                    row["policy_adapter_diagnostic"] = "SKIP_GATE_ADAPTER_POST_EXECUTION_CHECK_FAILED"
                if row["policy_gate_status"] == "POLICY_REVIEW_REQUIRED":
                    stopped = "LANE_TEST_REPORT_REVIEW_REQUIRED"
            elif report["status"] not in ("V0_NONTEST_COMMAND", "NONEMPTY_PASS_REPORTED"):
                stopped = "LANE_TEST_REPORT_REVIEW_REQUIRED"
        else:
            outcome = _run_single_lane(idx, len(lanes), lane, root, capture_output=False, io_lock=io_lock)
        row.update(status="COMMAND_SEQUENCE_EXIT_ZERO" if outcome["exit_code"] == 0 else outcome["outcome"],
                   command_exit_code=outcome["exit_code"], duration_ms=outcome["duration_ms"])
        if outcome["exit_code"]:
            stopped = "LANE_COMMAND_FAILED"
        try:
            _verify_accepted_checkout(root, plan, allowed_gitlinks)
        except RouteError as exc:
            workspace_verified = False
            row["checkout_diagnostic"] = str(exc)
            stopped = str(exc)
    result = {"contract": ACCEPTED_V2_RUN, "catalog_contract": PREVIEW_CONTRACT,
              "mode": plan["mode"], "stage": plan["stage"], "base": plan["base"],
              "head": plan["head"], "config_ref": plan["config_ref"],
              "config_sha256": plan["config_sha256"], "plan_sha256": plan["plan_sha256"],
              "accepted_ref": plan["accepted_ref"], "runner_labels": sorted(labels),
              "runner_identity_verified": False, "host_ref_provenance_verified": False,
              "checkout_git_boundary_checks_passed": workspace_verified,
              "checkout_byte_attestation": False, "sandbox_provided": False,
              "selected_lane_ids": plan["selected_lane_ids"], "retained_lane_ids": plan["retained_lane_ids"],
              "pruned_lane_ids": [], "lane_receipts": rows, "stop_reason": stopped,
              "command_status": ("INCOMPLETE_OR_FAILED" if stopped else
                                 "ALL_SELECTED_COMMANDS_EXIT_ZERO" if rows else "NO_SELECTED_LANES"),
              "evidence_origin": "LOCAL_ROUTER_COMMAND_RECEIPTS",
              "test_report_collected": any(row.get("test_report", {}).get("report_sha256") for row in rows),
              "report_collection_requested": args.collect_junit,
              "report_provenance": "COMMAND_GENERATED_UNVERIFIED" if args.collect_junit else "NOT_COLLECTED",
              "reported_test_status": ("NOT_REQUESTED" if not args.collect_junit else
                  "NO_TEST_LANES_SELECTED" if not any(lane["tier"] != "V0" for lane in lanes) else
                  "ALL_TEST_LANES_REPORT_NONEMPTY_PASS" if not stopped and all(
                      row.get("test_report", {}).get("status") == "NONEMPTY_PASS_REPORTED"
                      for row in rows if row["tier"] != "V0") else "REVIEW_REQUIRED"),
              "runtime_coverage": "UNVERIFIED",
              "test_validity": "UNVERIFIED", "test_status": "UNVERIFIED" if rows else "NOT_RUN",
              "execution_authority": "EXPLICIT_LOCAL_INVOCATION",
              "review_required": True, "full_suite_claim": False, "merge_readiness": "UNVERIFIED"}
    if "catalog_change_review" in plan:
        result["catalog_change_review"] = plan["catalog_change_review"]
    if policy_lane is not None:
        result["skip_policy_execution"] = {
            "lane_id": policy_lane["id"], "adapter_bundle_sha256": args.skip_policy_adapter_digest,
            "authority": "EXPLICIT_LOCAL_OPT_IN", "host_context_verified": False,
            "merge_readiness": "UNVERIFIED",
        }
        if not stopped:
            # The policy-enabled execution contract is distinct even when all
            # tests pass. Never let an old strict consumer mistake it for its run.
            result["reported_test_status"] = "ALL_TEST_LANES_REPORT_POLICY_ACCEPTED"
    if skip_review is not None:
        policy = skip_review["policy"]
        row = next(row for row in rows if row["id"] == policy["lane_id"])
        report = row.get("test_report", {})
        preview = report.get("skip_policy_preview")
        result["skip_policy_review_request"] = {
            "lane_id": policy["lane_id"], "accepted_ref": policy["accepted_ref"],
            "accepted_policy_blob_sha256": skip_review["blob_sha256"],
            "host_conditions_sha256": hashlib.sha256(json.dumps(
                skip_review["conditions"], sort_keys=True, separators=(",", ":"),
                ensure_ascii=True).encode("utf-8")).hexdigest(),
            "status": ("NOT_EVALUATED" if preview is None else
                       "REPEATED_REPORT_REVIEW_REQUIRED" if report.get("status") == "REPEATED_REPORT_BYTES"
                       else preview["status"]),
            "strict_report_status": report.get("status"),
            "lane_command_status": row["status"],
            "host_context_verified": False, "merge_readiness": "UNVERIFIED",
        }
    if allowed_gitlinks:
        result["host_declared_inert_gitlinks"] = inert_pins
        result["submodule_contents_verified"] = False
    return result, 1 if stopped else 0


def successful_receipt_consistent(plan, receipt, *, policy_expected=None):
    """Check internal consistency, not independent evidence or Ready authority."""
    specs = plan.get("lane_specs")
    rows = receipt.get("lane_receipts")
    selected = plan.get("selected_lane_ids")
    if (not isinstance(specs, list) or not isinstance(rows, list)
            or not isinstance(selected, list)
            or any(not isinstance(x, str) or not x for x in selected)
            or len(selected) != len(set(selected))
            or any(not isinstance(x, dict) for x in specs + rows)
            or [x.get("id") for x in specs] != selected
            or [x.get("id") for x in rows] != selected
            or receipt.get("retained_lane_ids") != selected
            or receipt.get("pruned_lane_ids") != []
            or receipt.get("checkout_git_boundary_checks_passed") is not True
            or "stop_reason" not in receipt or receipt["stop_reason"] is not None
            or receipt.get("report_collection_requested") is not True
            or receipt.get("command_status") != (
                "ALL_SELECTED_COMMANDS_EXIT_ZERO" if selected else "NO_SELECTED_LANES")):
        return False
    policy_lane = None
    if policy_expected is not None:
        keys = {"lane_id", "accepted_ref", "accepted_policy_blob_sha256", "policy_sha256",
                "host_conditions_sha256", "adapter_bundle_sha256"}
        if not isinstance(policy_expected, dict) or set(policy_expected) != keys:
            return False
        policy_lane = policy_expected["lane_id"]
        if (not isinstance(policy_lane, str) or selected.count(policy_lane) != 1
                or policy_expected["accepted_ref"] != plan.get("base")
                or any(not isinstance(policy_expected[k], str)
                       or not re.fullmatch(r"[0-9a-f]{64}", policy_expected[k])
                       for k in keys - {"lane_id", "accepted_ref"})):
            return False
        execution = receipt.get("skip_policy_execution")
        request = receipt.get("skip_policy_review_request")
        if (not isinstance(execution, dict) or not isinstance(request, dict)
                or execution.get("lane_id") != policy_lane
                or execution.get("authority") != "EXPLICIT_LOCAL_OPT_IN"
                or execution.get("adapter_bundle_sha256") != policy_expected["adapter_bundle_sha256"]
                or execution.get("host_context_verified") is not False
                or execution.get("merge_readiness") != "UNVERIFIED"
                or any(request.get(k) != policy_expected[k] for k in
                       ("lane_id", "accepted_ref", "accepted_policy_blob_sha256", "host_conditions_sha256"))
                or request.get("host_context_verified") is not False
                or request.get("merge_readiness") != "UNVERIFIED"):
            return False
    elif "skip_policy_execution" in receipt:
        return False
    digests = set()
    for spec, row in zip(specs, rows):
        tier = spec.get("tier")
        if (tier not in ("V0", "V1", "V2", "V3") or row.get("tier") != tier
                or row.get("status") != "COMMAND_SEQUENCE_EXIT_ZERO"
                or type(row.get("command_exit_code")) is not int
                or row["command_exit_code"] != 0):
            return False
        report = row.get("test_report")
        if not isinstance(report, dict):
            return False
        if row["id"] != policy_lane and "policy_gate_status" in row:
            return False
        if tier == "V0":
            if (row["id"] == policy_lane or report.get("status") != "V0_NONTEST_COMMAND"
                    or "counts" not in report or report["counts"] is not None
                    or "report_sha256" not in report or report["report_sha256"] is not None):
                return False
            continue
        counts = report.get("counts")
        digest = report.get("report_sha256")
        keys = {"tests", "passed", "failures", "errors", "skipped"}
        if (not isinstance(counts, dict) or set(counts) != keys
                or any(type(v) is not int or v < 0 for v in counts.values())
                or counts["passed"] <= 0 or counts["tests"] != counts["passed"] + counts["skipped"]
                or any(counts[k] for k in ("failures", "errors"))
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or digest in digests):
            return False
        if row["id"] == policy_lane:
            preview = report.get("skip_policy_preview")
            strict_status = "PARTIAL_SKIP_REPORTED" if counts["skipped"] else "NONEMPTY_PASS_REPORTED"
            preview_status = "PARTIAL_SKIP_POLICY_MATCH_REPORTED" if counts["skipped"] else "NONEMPTY_PASS_REPORTED"
            gate_status = "POLICY_PARTIAL_SKIP_ACCEPTED" if counts["skipped"] else "POLICY_NONEMPTY_PASS_ACCEPTED"
            if (not isinstance(preview, dict)
                    or preview.get("contract") != "EG_SKIP_POLICY_PREVIEW_V1"
                    or report.get("status") != strict_status or row.get("policy_gate_status") != gate_status
                    or "policy_adapter_diagnostic" in row
                    or preview.get("status") != preview_status or request.get("status") != preview_status
                    or request.get("strict_report_status") != strict_status
                    or request.get("lane_command_status") != row["status"]
                    or preview.get("report_sha256") != digest
                    or not isinstance(preview.get("counts"), dict)
                    or any(type(v) is not int for v in preview["counts"].values())
                    or preview["counts"] != counts
                    or type(preview.get("command_exit_code")) is not int or preview["command_exit_code"] != 0
                    or type(preview.get("allowed_skip_count")) is not int
                    or preview["allowed_skip_count"] != counts["skipped"]
                    or any(type(preview.get(k)) is not int or preview[k] != 0 for k in
                           ("denied_skip_count", "missing_policy_case_count", "unknown_condition_count"))
                    or any(preview.get(k) != policy_expected[k] for k in
                           ("lane_id", "accepted_ref", "accepted_policy_blob_sha256", "policy_sha256",
                            "host_conditions_sha256"))
                    or preview.get("host_context_verified") is not False
                    or preview.get("policy_provenance_verified") is not False
                    or preview.get("report_provenance") != "SUPPLIED_UNVERIFIED"
                    or preview.get("merge_readiness") != "UNVERIFIED"
                    or preview.get("review_required") is not True):
                return False
        elif report.get("status") != "NONEMPTY_PASS_REPORTED" or counts["skipped"]:
            return False
        digests.add(digest)
    return (receipt.get("reported_test_status") == (
                "ALL_TEST_LANES_REPORT_POLICY_ACCEPTED" if policy_lane is not None else
                "ALL_TEST_LANES_REPORT_NONEMPTY_PASS" if digests else "NO_TEST_LANES_SELECTED")
            and receipt.get("test_report_collected") is bool(digests))


def validate_accepted_v2_receipt(plan, receipt, runner_labels, *, policy_expected=None,
                                 reviewed_catalog_sha256=None):
    """Verify V2 plan identity and successful local command evidence.

    This check does not attest the host, sandbox, test validity or merge authority.
    The caller must obtain plan and receipt from a trusted execution boundary.
    """
    if not isinstance(plan, dict) or not isinstance(receipt, dict):
        return False
    if (plan.get("contract") != ACCEPTED_V2_PLAN
            or receipt.get("contract") != ACCEPTED_V2_RUN
            or plan.get("catalog_contract") != PREVIEW_CONTRACT
            or plan.get("mode") not in ("domain", "lightweight")
            or plan.get("stage") not in ("ready", "milestone")
            or plan.get("scope") != "affected"
            or plan.get("source_trust") != "internal"
            or plan.get("mapping_issues") != []
            or plan.get("execution_authority") != "NONE"
            or plan.get("execution_allowed") is not False
            or plan.get("test_status") != "NOT_RUN"
            or not accepted_plan_digest_valid(plan)
            or not all(isinstance(plan.get(k), str) and SHA.fullmatch(plan[k])
                       for k in ("base", "head", "config_ref"))
            or plan["config_ref"] != plan["base"]
            or not isinstance(plan.get("config_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", plan["config_sha256"])
            or not isinstance(plan.get("accepted_ref"), str)
            or not plan["accepted_ref"].startswith("refs/remotes/origin/")
            or not safe_path(plan["accepted_ref"][len("refs/remotes/origin/"):])
            or not safe_path(plan.get("config_path"))):
        return False
    if any(receipt.get(k) != plan.get(k) for k in
            ("catalog_contract", "mode", "stage", "base", "head", "config_ref",
             "config_sha256", "plan_sha256", "accepted_ref", "selected_lane_ids")):
        return False
    if "catalog_change_review" in plan:
        if (not isinstance(reviewed_catalog_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", reviewed_catalog_sha256)
                or reviewed_catalog_sha256 == plan["config_sha256"]
                or plan["config_path"] != ".github/ci-capabilities-v2.json"
                or plan["catalog_change_review"] != {
                    "candidate_config_ref": plan["head"],
                    "candidate_config_sha256": reviewed_catalog_sha256,
                    "inventory_status": "VALID", "command_source": "ACCEPTED_BASE_ONLY",
                    "candidate_catalog_recipes_selected": False, "merge_authority": "NONE"}
                or receipt.get("catalog_change_review") != plan["catalog_change_review"]):
            return False
    elif reviewed_catalog_sha256 is not None or "catalog_change_review" in receipt:
        return False
    if (not isinstance(runner_labels, list) or not 1 <= len(runner_labels) <= 8
            or any(not isinstance(x, str) or not re.fullmatch(r"[\w.:-]{1,90}", x)
                   for x in runner_labels)
            or len(set(runner_labels)) != len(runner_labels)
            or receipt.get("runner_labels") != sorted(runner_labels)
            or receipt.get("execution_authority") != "EXPLICIT_LOCAL_INVOCATION"
            or receipt.get("evidence_origin") != "LOCAL_ROUTER_COMMAND_RECEIPTS"
            or receipt.get("report_provenance") != "COMMAND_GENERATED_UNVERIFIED"
            or receipt.get("merge_readiness") != "UNVERIFIED"
            or receipt.get("review_required") is not True
            or receipt.get("full_suite_claim") is not False
            or any(receipt.get(k) is not False for k in
                   ("runner_identity_verified", "host_ref_provenance_verified",
                    "checkout_byte_attestation", "sandbox_provided"))
            or receipt.get("runtime_coverage") != "UNVERIFIED"
            or receipt.get("test_validity") != "UNVERIFIED"):
        return False
    selected = plan.get("selected_lane_ids")
    specs = plan.get("lane_specs")
    if (not isinstance(selected, list) or not isinstance(specs, list)
            or plan.get("retained_lane_ids") != selected or plan.get("pruned_lane_ids") != []
            or plan.get("plan_status") != ("READY_FOR_HOST_REVIEW" if selected else "NO_SELECTED_LANES")
            or receipt.get("test_status") != ("UNVERIFIED" if selected else "NOT_RUN")
            or any(not isinstance(x, dict) for x in specs)):
        return False
    seen = set()
    for lane in specs:
        lid, labels, requires = lane.get("id"), lane.get("runner"), lane.get("requires")
        if (not isinstance(lid, str) or not ID.fullmatch(lid) or lid in seen
                or not isinstance(labels, list) or any(not isinstance(x, str) for x in labels)
                or sorted(labels) != sorted(runner_labels)
                or not isinstance(requires, list) or any(not isinstance(x, str) for x in requires)
                or len(set(requires)) != len(requires) or not set(requires) <= seen
                or lane.get("scope") not in PREVIEW_SCOPES or lane.get("scope") == "full"
                or lane.get("command_source") != "ACCEPTED_CATALOG_DECLARATION"):
            return False
        seen.add(lid)
    if policy_expected is None and "skip_policy_review_request" in receipt:
        return False
    return successful_receipt_consistent(plan, receipt, policy_expected=policy_expected)


def check_v2_catalog(args):
    """Validate a committed V2 catalog against its own tracked inventory.

    The inventory probe uses a synthetic modification of each tracked path.
    It does not establish actual change selection, runtime or merge authority.
    """
    if (args.base or args.head or args.worktree or args.output or args.github_output
            or args.trusted_ref or args.default_branch or args.focused or args.keep_going
            or args.jobs != 1 or args.config_source != "base"
            or args.source_trust != "internal" or args.stage != "ready"):
        raise RouteError("V2_CATALOG_CHECK_REQUIRES_COMMITTED_READY_INVENTORY")
    repo = args.repo_root
    ref = _resolve_commit_arg(repo, args.config_ref or "HEAD")
    return _check_v2_catalog_inventory(repo, ref, args.config_path)


def _check_v2_catalog_inventory(repo, ref, config_path):
    """Read-only inventory verification for the exact committed catalog."""
    tracked, special = tracked_entries(repo, ref)
    if config_path not in tracked or config_path in special:
        raise RouteError("V2_CATALOG_CHECK_REQUIRES_REGULAR_COMMITTED_CATALOG")
    config, digest = read_catalog(repo, ref, config_path, "base")
    if not isinstance(config, dict) or config.get("contract") != PREVIEW_CONTRACT:
        raise RouteError("V2_CATALOG_CHECK_REQUIRES_V2")
    validate_preview_catalog(config)
    executable = preview_executable_paths(repo, ref, ref, tracked)
    classification = classification_preview(
        config, tracked, ref, ref, digest, nonregular_paths=special,
        executable_paths=executable,
        change_events={path: [{"status": "modified", "git_status": "M"}] for path in tracked})
    plan = _affected_plan_preview(config, classification, stage="ready", scope="affected")
    unmapped = sorted(row["path"] for row in plan["path_impacts"]
                      if not row["documentation_candidate"] and not row.get("matched_lanes"))
    issues = list(plan["mapping_issues"])
    filters = {lane["id"]: preview_lane_filters(config, lane) for lane in config.get("tests", [])}
    # Report unused path patterns separately. Future additions/deletions may
    # deliberately reference a currently absent path; do not infer dead code.
    unmatched = []
    for lid, lane_filters in sorted(filters.items()):
        for polarity in ("include", "exclude"):
            for rule in lane_filters[polarity]:
                for pattern in rule["patterns"]:
                    if not any(match(pattern, path) for path in tracked):
                        unmatched.append({"lane": lid, "polarity": polarity,
                                          "rule": rule["rule"], "pattern": pattern})
    blocked = bool(issues or unmapped or special)
    result = {"contract": "EG_CI_CATALOG_CHECK_V2", "catalog_contract": PREVIEW_CONTRACT,
              "mode": config["mode"], "config_ref": ref, "config_path": config_path,
              "config_sha256": digest, "tracked_file_count": len(tracked),
              "lane_count": len(config.get("tests", [])),
              "inventory_probe": "SYNTHETIC_MODIFIED_PATHS",
              "unmapped_tracked_paths": unmapped, "mapping_issues": issues,
              "nonregular_tracked_paths": special,
              "unmatched_patterns": unmatched,
              "status": "REVIEW_REQUIRED" if blocked else "VALID",
              "execution_allowed": False, "test_status": "NOT_RUN",
              "merge_readiness": "UNVERIFIED"}
    return result, 2 if blocked else 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("plan", "discover", "scaffold", "run", "import-only", "check-catalog", "preview", "domain-plan", "lightweight-plan", "lightweight-targets", "coverage-audit", "runtime-audit", "line-audit", "redundancy-audit", "accepted-plan", "accepted-run", "check-v2-catalog"))
    p.add_argument("--repo-root", type=Path, default=Path("."))
    p.add_argument("--base", default="")
    p.add_argument("--head", default="")
    p.add_argument("--config-path", default=".github/ci-capabilities.json")
    p.add_argument("--config-source", choices=("base", "head", "file"), default="base")
    p.add_argument("--config-ref", default="", help="Accepted config commit (independent of comparison base)")
    p.add_argument("--trusted-ref", default="", help="Accepted origin default branch ref (or 'auto') for local run")
    p.add_argument("--default-branch", default="", help="Host-declared default branch when origin/HEAD is unavailable")
    p.add_argument("--stage", choices=STAGES, default="ready")
    p.add_argument("--worktree", action="store_true", help="Include staged, unstaged and untracked changes in local mode")
    p.add_argument("--keep-going", action="store_true", help="Continue running independent lanes after a local test failure")
    p.add_argument("--jobs", type=int, default=1, help="Max parallel local lanes per dependency wave (1-16)")
    p.add_argument("--require-complete-mapping", action="store_true", help="Fail check-catalog if any tracked non-doc file is unmapped")
    p.add_argument("--source-trust", choices=("internal", "fork"), default="internal")
    p.add_argument("--focused", default="")
    p.add_argument("--preview-scope", choices=DOMAIN_PREVIEW_SCOPES)
    p.add_argument("--preview-domain", default="")
    p.add_argument("--preview-lane", default="")
    p.add_argument("--output", type=Path)
    p.add_argument("--github-output", type=Path)
    p.add_argument("--reviewed-catalog-sha256", default="",
                   help="Explicit host-reviewed proposed formal V2 catalog digest; accepted-base commands only")
    p.add_argument("--expect-plan-sha256", default="")
    p.add_argument("--runner-label", action="append", default=[])
    p.add_argument("--collect-junit", action="store_true")
    p.add_argument("--skip-policy-preview-digest", default="",
                   help="Review only: expected SHA256 of accepted committed skip policy")
    p.add_argument("--allow-policy-skips", action="store_true",
                   help="Explicit local execution gate; no GitHub Ready authority")
    p.add_argument("--skip-policy-adapter-digest", default="",
                   help="Reviewed external adapter bundle SHA256")
    p.add_argument("--skip-policy-condition", action="append", default=[],
                   help="Review only: host-declared condition ID=true or ID=false")
    p.add_argument("--allow-inert-gitlink", action="append", default=[],
                   help="Host-only exact unchanged uninitialized Git submodule path (repeatable)")
    args = p.parse_args()
    exit_code = 0
    try:
        if args.reviewed_catalog_sha256 and args.mode not in ("accepted-plan", "accepted-run"):
            raise RouteError("V2_CATALOG_REVIEW_REQUIRES_ACCEPTED_PLAN_OR_RUN")
        if args.mode != "accepted-run" and (args.expect_plan_sha256 or args.runner_label or args.collect_junit or args.allow_inert_gitlink or args.skip_policy_preview_digest or args.skip_policy_condition or args.allow_policy_skips or args.skip_policy_adapter_digest):
            raise RouteError("ACCEPTED_RUN_FLAGS_REQUIRE_ACCEPTED_RUN")
        if not 1 <= args.jobs <= 16:
            raise RouteError("INVALID_JOBS")
        if args.mode not in ("domain-plan", "lightweight-plan", "lightweight-targets") and (args.preview_scope or args.preview_domain or args.preview_lane):
            raise RouteError("DOMAIN_PREVIEW_FLAGS_REQUIRE_DOMAIN_PLAN")
        if args.mode == "discover":
            result = discover(args.repo_root)
        elif args.mode == "scaffold":
            result = scaffold(args.repo_root)
        elif args.mode in ("preview", "domain-plan", "lightweight-plan", "lightweight-targets", "coverage-audit", "runtime-audit", "line-audit", "redundancy-audit"):
            result = run_classification_preview(args, domain_plan=args.mode == "domain-plan",
                                                lightweight_plan=args.mode == "lightweight-plan",
                                                lightweight_targets=args.mode == "lightweight-targets",
                                                coverage_audit=args.mode == "coverage-audit",
                                                runtime_audit=args.mode == "runtime-audit",
                                                line_audit=args.mode == "line-audit",
                                                redundancy_audit=args.mode == "redundancy-audit")
        elif args.mode == "accepted-plan":
            result = run_accepted_v2_plan(args)
        elif args.mode == "accepted-run":
            result, exit_code = run_accepted_v2(args)
        elif args.mode == "check-v2-catalog":
            result, exit_code = check_v2_catalog(args)
        elif args.mode == "check-catalog":
            if args.config_ref:
                resolved_ref = git(
                    args.repo_root, "rev-parse", "--verify", "--end-of-options",
                    args.config_ref + "^{commit}",
                ).decode().strip()
                cfg, digest = load(args.repo_root, resolved_ref, args.config_path, "base")
                tracked, nonregular = tracked_entries(args.repo_root, resolved_ref)
            else:
                cfg, digest = load(args.repo_root, "", args.config_path, "file")
                tracked, nonregular = tracked_entries(args.repo_root)
            summary = inspect_catalog_coverage(
                cfg, tracked, args.config_path, nonregular_paths=nonregular
            )
            summary["config_sha256"] = digest
            if summary["dead_patterns"] or summary["dead_exclude_patterns"]:
                raise RouteError(
                    "DEAD_TEST_PATH_PATTERN: "
                    + json.dumps(summary["dead_patterns"] + summary["dead_exclude_patterns"])
                )
            if summary["dead_doc_patterns"]:
                raise RouteError(
                    "DEAD_DOCUMENTATION_PATTERN: " + json.dumps(summary["dead_doc_patterns"])
                )
            if args.require_complete_mapping and summary["unmapped_tracked_paths"]:
                raise RouteError(
                    "UNMAPPED_TRACKED_PATHS: " + json.dumps(summary["unmapped_tracked_paths"])
                )
            summary["status"] = "VALID"
            result = summary
        elif args.mode == "import-only":
            # Read-only Git evidence for trusted specialist selectors. Do not
            # load project-owned commands or execute candidate repository code.
            if args.worktree or args.github_output or args.output:
                raise RouteError("IMPORT_ONLY_EVIDENCE_READ_ONLY")
            paths = changes(args.repo_root, args.base, args.head)
            result = {
                "base": args.base, "head": args.head,
                "changed_paths": paths,
                "import_only_paths": python_import_only_paths(
                    args.repo_root, args.base, args.head),
            }
        else:
            include_worktree = args.worktree or args.mode == "run"
            if include_worktree and args.github_output:
                raise RouteError("WORKTREE_NOT_ALLOWED_IN_GITHUB")
            if args.github_output and args.config_source != "base":
                raise RouteError("GITHUB_OUTPUT_REQUIRES_ACCEPTED_BASE")
            if args.mode == "run" and args.config_source != "base":
                raise RouteError("LOCAL_EXECUTION_REQUIRES_ACCEPTED_BASE")

            trusted_sha = ""
            if args.mode == "run":
                # Do not treat the task branch/--base as trusted command authority.
                # The host chooses an already accepted remote-tracking branch.
                prefix = "refs/remotes/origin/"
                if not args.trusted_ref:
                    raise RouteError("LOCAL_RUN_REQUIRES_TRUSTED_REMOTE_REF")
                declared_default = _resolve_default_remote_ref(args.repo_root, args.default_branch)
                if args.trusted_ref == "auto":
                    effective_trusted_ref = declared_default
                else:
                    if not args.trusted_ref.startswith(prefix) or not safe_path(
                            args.trusted_ref[len(prefix):]):
                        raise RouteError("LOCAL_RUN_REQUIRES_TRUSTED_REMOTE_REF")
                    if args.trusted_ref != declared_default:
                        raise RouteError("TRUSTED_REF_NOT_DEFAULT_BRANCH")
                    effective_trusted_ref = args.trusted_ref
                trusted_sha = git(args.repo_root, "rev-parse", "--verify",
                                  "--end-of-options", effective_trusted_ref + "^{commit}").decode().strip()
                if args.config_ref and args.config_ref != trusted_sha:
                    raise RouteError("TRUSTED_CONFIG_REF_MISMATCH")

            if args.github_output:
                base_sha = args.base
                head_sha = args.head
            else:
                head_sha = _resolve_commit_arg(
                    args.repo_root, args.head if args.head else "HEAD"
                )
                if args.base:
                    base_sha = _resolve_commit_arg(args.repo_root, args.base)
                else:
                    baseline_commit = trusted_sha
                    if not baseline_commit:
                        for candidate in (
                            ["refs/remotes/origin/HEAD"]
                            + ([prefix_ref for prefix_ref in (f"refs/remotes/origin/{args.default_branch}",) if args.default_branch])
                        ):
                            try:
                                baseline_commit = git(
                                    args.repo_root, "rev-parse", "--verify", "--end-of-options", candidate + "^{commit}"
                                ).decode().strip()
                                break
                            except RouteError:
                                continue
                    if baseline_commit:
                        base_sha = git(args.repo_root, "merge-base", baseline_commit, head_sha).decode().strip()
                    else:
                        base_sha = head_sha

            changed = changes(args.repo_root, base_sha, head_sha,
                              include_worktree=include_worktree)
            special = nonregular_changes(args.repo_root, base_sha, head_sha,
                                         include_worktree=include_worktree)
            removed = removed_paths(args.repo_root, base_sha, head_sha,
                                    include_worktree=include_worktree)
            if args.mode == "run":
                config_ref = trusted_sha
            elif args.config_source == "head":
                config_ref = head_sha
            elif args.config_ref and not args.github_output:
                config_ref = _resolve_commit_arg(args.repo_root, args.config_ref)
            else:
                config_ref = args.config_ref or base_sha
            cfg, digest = load(args.repo_root, config_ref, args.config_path, args.config_source)
            import_only = []
            if (args.stage in ("ready", "milestone") and any(
                    t.get("import_only_alternatives") for t in cfg["tests"])):
                import_only = python_import_only_paths(
                    args.repo_root, base_sha, head_sha, include_worktree)
            result = select(cfg, changed, args.stage,
                            base_sha if args.config_source in ("base", "head") else "LOCAL",
                            head_sha, digest, args.focused, args.config_path,
                            args.source_trust, special, import_only, removed_paths=removed)
            if args.config_source == "head":
                result["config_source"] = "HEAD_COMMIT"
                result["config_ref"] = head_sha
            else:
                result["config_ref"] = config_ref if args.config_source == "base" else "LOCAL_FILE"
            result["worktree_included"] = include_worktree
            if args.mode == "run":
                result["tested_checkout_head"] = head_sha
            if args.config_source == "base" and args.config_path in changed:
                # Validate the candidate as data, never run its new commands.
                # Local worktree changes may not yet be committed.
                proposed, proposed_digest = load(
                    args.repo_root, head_sha if not include_worktree else "",
                    args.config_path, "file" if include_worktree else "base")
                result["proposed_catalog_status"] = "VALIDATED_NOT_EXECUTED"
                result["proposed_config_sha256"] = proposed_digest
            if args.mode == "run":
                exit_code = execute_local(
                    result, cfg, args.repo_root, keep_going=args.keep_going, jobs=args.jobs
                )
        if args.output:
            args.output.write_text(
                json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8"
            )
        if args.github_output and args.mode == "plan":
            with args.github_output.open("a", encoding="utf-8") as out:
                values = {"matrix": json.dumps(result["matrix"], separators=(",", ":")),
                          "run_tests": str(result["run_tests"]).lower(),
                          "review_required": str(result["review_required"]).lower(),
                          "coverage": result["coverage"],
                          "selected": ",".join(result["selected_test_ids"]),
                          "stage": result["stage"],
                          "capabilities_changed": str(result["capabilities_changed"]).lower()}
                for key, value in values.items():
                    out.write(key + "=" + value + "\n")
        print(json.dumps(result, sort_keys=True))
        return exit_code
    except (RouteError, OSError) as exc:
        print("EG_CI_ROUTE_FAILED: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
