#!/usr/bin/env python3
"""Read-only committed V1/V2 migration crosswalk; never executes a lane."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROUTER = Path(__file__).resolve().parents[1] / "skills/ci-governance/scripts/ci-router.py"
spec = importlib.util.spec_from_file_location("eg_migration_router", ROUTER)
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)

LEGACY = ".github/ci-capabilities.json"


def lane_contract(config, lane, *, candidate=False):
    # Compare literal/effective declarations, not test semantics or inferred
    # equivalence of different commands. Ordered commands and setup are exact.
    return {
        "tier": lane["tier"], "command": lane["command"],
        "setup": lane.get("setup", []), "cwd": lane.get("cwd", "."),
        "runner": sorted(lane["runner"]), "timeout_minutes": lane.get("timeout_minutes", 20),
        "fork_safe": lane.get("fork_safe", False),
        "requires": sorted(lane.get("requires", [])),
        "supersedes": sorted(lane.get("supersedes", [])),
        "stages": sorted(ci._domain_preview_stages(lane) if candidate else ci.effective_stages(lane)),
        "paths": sorted(ci.preview_lane_patterns(config, lane) if candidate else lane["paths"]),
        "exclude_paths": sorted(lane.get("exclude_paths", [])),
        "include_docs": lane.get("include_docs", False),
        "import_only_alternatives": sorted(lane.get("import_only_alternatives", [])),
    }


def compare_declarations(legacy, candidate):
    ci.validate(legacy)
    ci.validate_preview_catalog(candidate)
    if candidate["contract"] != ci.PREVIEW_CONTRACT:
        raise ci.RouteError("MIGRATION_REQUIRES_V2_CANDIDATE")
    old = {lane["id"]: lane for lane in legacy["tests"]}
    new = {lane["id"]: lane for lane in candidate["tests"]}
    changes = []
    for name in sorted(old.keys() & new.keys()):
        left = lane_contract(legacy, old[name])
        right = lane_contract(candidate, new[name], candidate=True)
        fields = sorted(key for key in left if left[key] != right[key])
        if fields:
            changes.append({"id": name, "fields": fields})
    # Additional V2 routing constraints can alter selection even if expanded
    # path strings match. Explicitly surface them for review.
    extensions = []
    for name, lane in sorted(new.items()):
        fields = sorted(k for k in ("domains", "integration_trigger", "change_statuses",
                                    "include_rules", "exclude_rules") if k in lane)
        if lane["scope"] != "affected":
            fields.append("scope")
        if fields:
            extensions.append({"id": name, "fields": sorted(fields)})
    return {
        "missing_lane_ids": sorted(old.keys() - new.keys()),
        "additional_lane_ids": sorted(new.keys() - old.keys()),
        "changed_lane_fields": changes,
        "v2_routing_extensions": extensions,
        "documentation_patterns_changed": sorted(legacy.get("documentation_paths", [])) !=
                                          sorted(candidate.get("documentation_paths", [])),
        "v2_global_routing_extensions": sorted(k for k in ("classification", "minimum_levels", "domains")
                                               if candidate.get(k)),
        "legacy_fallback_requires_review": bool(legacy.get("fallback_satisfies_ready", False)),
    }


def committed_catalog(repo, ref, path):
    tracked, special = ci.tracked_entries(repo, ref)
    if path not in tracked or path in special:
        raise ci.RouteError("MIGRATION_REQUIRES_REGULAR_COMMITTED_CATALOG")
    return ci.read_catalog(repo, ref, path, "base")


def exact_commit(repo, value):
    if not ci.SHA.fullmatch(value) or ci.git(repo, "cat-file", "-t", value).strip() != b"commit":
        raise ci.RouteError("MIGRATION_REQUIRES_EXACT_COMMIT_SHA")
    return value


def crosswalk(repo, base, head, candidate_ref, candidate_path, *, stage="ready"):
    base, head, candidate_ref = (exact_commit(repo, x) for x in (base, head, candidate_ref))
    if base == head or ci.git(repo, "merge-base", "--all", base, head).decode().strip() != base:
        raise ci.RouteError("MIGRATION_REQUIRES_DISTINCT_ANCESTOR_BASE")
    if stage not in ("ready", "milestone"):
        raise ci.RouteError("MIGRATION_REQUIRES_AFFECTED_SCOPE")
    legacy, old_digest = committed_catalog(repo, base, LEGACY)
    candidate, new_digest = committed_catalog(repo, candidate_ref, candidate_path)
    declarations = compare_declarations(legacy, candidate)
    changed = ci.changes(repo, base, head)
    special = ci.nonregular_changes(repo, base, head)
    removed = ci.removed_paths(repo, base, head)
    imports = (ci.python_import_only_paths(repo, base, head)
               if any(x.get("import_only_alternatives") for x in legacy["tests"]) else [])
    v1 = ci.select(legacy, changed, stage, base, head, old_digest,
                   config_path=LEGACY, source_trust="internal",
                   nonregular_paths=special, import_only_paths=imports, removed_paths=removed)
    classification = ci.classification_preview(
        candidate, changed, base, head, new_digest, nonregular_paths=special,
        removed_paths=removed, executable_paths=ci.preview_executable_paths(repo, base, head, changed),
        change_events=ci.preview_change_events(repo, base, head, changed))
    v2 = ci._affected_plan_preview(candidate, classification, stage=stage, scope="affected",
                                    source_trust="internal")
    old_ids = v1["selected_test_ids"]
    new_ids = [row["id"] for row in v2["selected"]]
    missing, extra = sorted(set(old_ids) - set(new_ids)), sorted(set(new_ids) - set(old_ids))
    _, tree_special = ci.tracked_entries(repo, head)
    reasons = []
    if any(declarations.values()):
        reasons.append("CATALOG_DECLARATIONS_REQUIRE_REVIEW")
    if v1["review_required"] or v1["coverage"] not in ("SELECTED_PENDING", "NO_TESTS_REQUIRED"):
        reasons.append("LEGACY_SCOPE_REQUIRES_REVIEW")
    if v2["mapping_issues"]:
        reasons.append("CANDIDATE_MAPPING_REQUIRES_REVIEW")
    if missing or extra:
        reasons.append("SELECTED_LANE_SCOPE_DIFFERS")
    if tree_special:
        reasons.append("CURRENT_ACCEPTED_RUN_REJECTS_NONREGULAR_TREE")
    return {
        "contract": "EG_CI_MIGRATION_CROSSWALK_V1", "base": base, "head": head,
        "candidate_ref": candidate_ref, "candidate_catalog": candidate_path,
        "legacy_catalog_sha256": old_digest, "candidate_catalog_sha256": new_digest,
        "stage": stage, "changed_paths": changed, "declarations": declarations,
        "legacy_selected_lane_ids": old_ids, "candidate_selected_lane_ids": new_ids,
        "missing_selected_lane_ids": missing, "additional_selected_lane_ids": extra,
        "legacy_coverage": v1["coverage"], "legacy_review_required": v1["review_required"],
        "candidate_mapping_issues": v2["mapping_issues"],
        "nonregular_tracked_paths": tree_special, "diagnostics": reasons,
        "comparison_status": "DIFFERENCES_OR_BLOCKERS" if reasons else "DECLARATIONS_AND_SELECTION_MATCH",
        "worktree_included": False, "execution_allowed": False, "test_status": "NOT_RUN",
        "review_required": True, "merge_readiness": "UNVERIFIED",
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo-root", required=True, type=Path)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--candidate-ref", required=True)
    p.add_argument("--candidate-catalog", required=True)
    p.add_argument("--stage", default="ready", choices=("ready", "milestone"))
    args = p.parse_args()
    try:
        report = crosswalk(args.repo_root.resolve(), args.base, args.head, args.candidate_ref,
                           args.candidate_catalog, stage=args.stage)
        print(json.dumps(report, sort_keys=True))
        return 1 if report["diagnostics"] else 0
    except (ci.RouteError, OSError) as exc:
        print("EG_CI_MIGRATION_AUDIT_FAILED: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
