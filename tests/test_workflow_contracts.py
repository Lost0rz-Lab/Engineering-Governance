"""Workflow, routing, domain budget, link integrity, catalog, and manifest contract tests."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
ROUTER_SCRIPT = ROOT / "skills/ci-governance/scripts/ci-router.py"
spec = importlib.util.spec_from_file_location("eg_ci_router_contract", ROUTER_SCRIPT)
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)

REQUIRED_SKILLS = (
    "engineering-workflow",
    "ci-governance",
    "ui-design",
    "architecture",
    "incident-doctor",
    "evidence-audit",
    "codebase-context",
)

OBSOLETE_SKILL_DIRS = (
    "project-governance",
    "execution-orchestrator",
    "agent-handoff",
    "solution-design",
    "domain-navigation",
    "project-profile",
    "design",
)

ANTHROPIC_UPSTREAM_BLOB = "a5333457c414d20d625f307df945842c0952ecc3"


def parse_frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"\A---\n(.*?)\n---\n", text, flags=re.DOTALL)
    if not match:
        return {}
    lines = match.group(1).splitlines()
    data: dict[str, str] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        if ":" not in line:
            i += 1
            continue
        key, val = line.split(":", 1)
        key = key.strip()
        val = val.strip()
        if val in (">-", ">", "|", "|-"):
            chunks = []
            i += 1
            while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                chunks.append(lines[i].strip())
                i += 1
            data[key] = " ".join(c for c in chunks if c)
        else:
            data[key] = val.strip("\"'")
            i += 1
    return data


def bash_lines_without_heredocs(lines):
    visible = []
    heredoc = None
    delimiter = re.compile(r"<<-?['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?")
    for line in lines:
        if heredoc is not None:
            if line.strip() == heredoc:
                heredoc = None
            continue
        match = delimiter.search(line)
        if match:
            heredoc = match.group(1)
            continue
        visible.append(line)
    return visible


class WorkflowContractTests(unittest.TestCase):
    def test_bash_run_guards_fail_closed_under_errexit(self):
        for workflow_path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            lines = workflow_path.read_text(encoding="utf-8").splitlines()
            index = 0
            while index < len(lines):
                if lines[index].strip() != "run: |":
                    index += 1
                    continue
                block_indent = len(lines[index]) - len(lines[index].lstrip())
                script = []
                index += 1
                while index < len(lines):
                    line = lines[index]
                    if line.strip() and len(line) - len(line.lstrip()) <= block_indent:
                        break
                    script.append(line.strip())
                    index += 1
                script = bash_lines_without_heredocs(script)
                cursor = 0
                while cursor < len(script):
                    line = script[cursor]
                    if "[[" not in line:
                        cursor += 1
                        continue
                    prefix = line.split("[[", 1)[0].strip()
                    if prefix.endswith(("if", "elif", "while")):
                        cursor += 1
                        continue
                    statement = line
                    while "]]" not in statement and cursor + 1 < len(script):
                        cursor += 1
                        statement += " " + script[cursor]
                    self.assertIn("]]", statement, f"unclosed [[ in {workflow_path}")
                    suffix = statement.split("]]", 1)[1].strip()
                    with self.subTest(workflow=workflow_path.name, statement=statement):
                        self.assertRegex(suffix, r"^\|\|\s+exit\s+1(?:\s|$)")
                    cursor += 1

    def test_bash_guard_scanner_skips_heredoc_payload(self):
        script = ["python3 - <<'PY'", "guards = [[True, False]]", "PY",
                  "python3 - <<EOF", "guards = [[False, True]]", "EOF",
                  "[[ $ready == true ]] || exit 1"]
        visible = bash_lines_without_heredocs(script)
        self.assertEqual(visible, ["[[ $ready == true ]] || exit 1"])

    def test_seven_orthogonal_domains_and_lightweight_entry_budget(self):
        actual_dirs = sorted(p.name for p in (ROOT / "skills").iterdir() if p.is_dir())
        self.assertEqual(actual_dirs, sorted(REQUIRED_SKILLS))
        for legacy in OBSOLETE_SKILL_DIRS:
            self.assertFalse((ROOT / "skills" / legacy).exists())

        skill_md_files = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "skills").rglob("SKILL.md"))
        self.assertEqual(
            skill_md_files,
            sorted(f"skills/{name}/SKILL.md" for name in REQUIRED_SKILLS),
        )

        for name in REQUIRED_SKILLS:
            with self.subTest(name=name):
                skill = ROOT / "skills" / name / "SKILL.md"
                text = skill.read_text(encoding="utf-8")
                lines = text.splitlines()
                self.assertLessEqual(len(lines), 50, f"{name}/SKILL.md exceeds lightweight 50-line budget")
                self.assertGreaterEqual(len(lines), 25, f"{name}/SKILL.md unexpectedly empty")
                self.assertIn("## Fast route", text)
                fm = parse_frontmatter(text)
                self.assertEqual(fm.get("name"), name)
                desc = fm.get("description", "")
                self.assertGreater(len(desc), 40)
                self.assertIn("Do not", desc, f"{name} frontmatter missing negative boundary")

    def test_zero_micro_fragmented_reference_files_and_verbatim_anthropic_blob(self):
        for ref_path in sorted((ROOT / "skills").glob("*/references/*.md")):
            rel = ref_path.relative_to(ROOT).as_posix()
            lines = ref_path.read_text(encoding="utf-8").splitlines()
            with self.subTest(ref=rel):
                self.assertGreaterEqual(
                    len(lines),
                    28,
                    f"Micro-fragmented reference {rel} has only {len(lines)} lines",
                )

        if (ROOT / ".git").exists():
            blob = subprocess.check_output(
                ["git", "-C", str(ROOT), "hash-object", "skills/ui-design/references/anthropic/frontend-design.md"],
                text=True,
            ).strip()
            self.assertEqual(blob, ANTHROPIC_UPSTREAM_BLOB)

    def test_issue_is_optional_context_and_old_gate_is_not_shipped(self):
        config = (ROOT / ".github/ISSUE_TEMPLATE/config.yml").read_text(encoding="utf-8")
        self.assertIn("blank_issues_enabled: true", config)
        self.assertTrue((ROOT / ".github/ISSUE_TEMPLATE/task-plan.md").is_file())
        for path in (
            ".github/ISSUE_TEMPLATE/execution-spec.yml",
            "skills/project-governance/scripts/issue-spec-check.py",
            "skills/project-governance/scripts/test_issue_spec_check.py",
            "skills/project-governance/scripts/verification-plan.py",
            "skills/project-governance/scripts/test_verification_plan.py",
            "skills/project-governance/assets/templates/EXECUTION_SPEC.md",
            "skills/project-governance/references/issue-execution-contract.md",
        ):
            with self.subTest(path=path):
                self.assertFalse((ROOT / path).exists())
        scripts = sorted(
            p.name
            for p in (ROOT / "skills/ci-governance/scripts").iterdir()
            if p.name not in ("__pycache__", ".DS_Store") and not p.name.endswith((".pyc", ".pyo"))
        )
        self.assertEqual(scripts, ["ci-host-macos.py", "ci-host-v2.py", "ci-node-env.py", "ci-node-junit.py", "ci-python-env.py", "ci-router.py", "ci-xcode-junit.py"])

    def test_no_self_granted_writer_permission(self):
        p = json.loads(
            (ROOT / "skills/engineering-workflow/assets/control-policy.json").read_text(encoding="utf-8")
        )
        self.assertEqual(p["contract"], "CONTROL_POLICY_V2")
        self.assertTrue(p["require_host_authority_for_writes"])
        self.assertEqual(p["unattended_grants"], "NOT_PROVIDED_BY_PLUGIN")
        self.assertEqual(p["issue_role"], "OPTIONAL_PLANNING_AND_CROSS_CONTEXT_EVIDENCE")
        self.assertEqual(p["project_agents_control_selectors"], "IGNORED")

    def test_formal_v2_self_catalog_routes_disjoint_suites_by_impact(self):
        config = json.loads((ROOT / ".github/ci-capabilities-v2.json").read_text(encoding="utf-8"))
        ci.validate_preview_catalog(config)
        lanes = {lane["id"]: lane for lane in config["tests"]}
        self.assertEqual(set(lanes), {"governance-static", "governance-router-unit",
                                      "governance-router-integration", "governance-workflow",
                                      "governance-packaging"})
        self.assertEqual(lanes["governance-static"]["tier"], "V0")
        self.assertEqual(lanes["governance-router-unit"]["tier"], "V1")
        self.assertEqual(lanes["governance-router-integration"]["tier"], "V2")
        self.assertEqual({lane["command"][-1] for lane in lanes.values() if lane["tier"] != "V0"},
                         {"test_ci_router_unit.py", "test_ci_router_integration.py",
                          "test_workflow_contracts.py", "test_plugin_packaging.py"})
        self.assertEqual({lane["command"][-1] for lane in lanes.values() if lane["tier"] != "V0"},
                         {p.name for p in (ROOT / "tests").glob("test_*.py")})
        self.assertTrue(all(lane["runner"] == ["ubuntu-latest"] and not lane["fork_safe"]
                            for lane in lanes.values()))
        for stage in ("milestone", "ready"):
            for path, expected in (
                ("tests/test_ci_router_unit.py", {"governance-router-unit"}),
                ("tests/test_ci_router_integration.py", {"governance-router-unit", "governance-router-integration"}),
                ("tests/test_workflow_contracts.py", {"governance-workflow"}),
                ("scripts/package-plugin.py", {"governance-packaging"}),
                ("scripts/ci-runner-trust.py", {"governance-workflow"}),
                ("scripts/ci-v2-self-check.py", {"governance-workflow"}),
                ("skills/architecture/SKILL.md", {"governance-workflow"}),
                ("skills/ci-governance/scripts/ci-router.py", {"governance-router-unit", "governance-router-integration", "governance-workflow"}),
                ("scripts/ci-unittest-junit.py", {"governance-router-unit", "governance-router-integration", "governance-workflow", "governance-packaging"}),
                ("scripts/ci-python-junit.py", {"governance-router-unit", "governance-router-integration", "governance-packaging"}),
                ("archive/README.md", {"governance-workflow"}),
            ):
                with self.subTest(stage=stage, path=path):
                    classification = ci.classification_preview(config, [path], "a"*40, "b"*40, "digest",
                        change_events={path: [{"status": "modified", "git_status": "M"}]})
                    plan = ci.accepted_v2_plan(config, classification, "refs/remotes/origin/main",
                                               ".github/ci-capabilities-v2.json", stage=stage)
                    self.assertEqual(plan["mapping_issues"], [])
                    self.assertEqual(set(plan["selected_lane_ids"]), expected | {"governance-static"})

        path = "references/AGENT_INSTALLATION.md"
        classification = ci.classification_preview(config, [path], "a"*40, "b"*40, "digest",
            change_events={path: [{"status": "added", "git_status": "A"}]})
        plan = ci.accepted_v2_plan(config, classification, "refs/remotes/origin/main",
                                   ".github/ci-capabilities-v2.json", stage="ready")
        self.assertEqual(plan["mapping_issues"], [])
        self.assertNotIn("governance-packaging", plan["selected_lane_ids"])

    def test_portable_router_contract_is_discoverable(self):
        skill = (ROOT / "skills/ci-governance/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("ci-routing.md", skill)
        self.assertTrue(ROUTER_SCRIPT.is_file())
        example = ROOT / "skills/ci-governance/assets/examples/ci-capabilities.example.json"
        capabilities = json.loads(example.read_text(encoding="utf-8"))
        self.assertEqual(capabilities["contract"], "EG_CI_CAPABILITIES_V2")
        self.assertEqual(ci.validate_preview_catalog(capabilities), capabilities)
        self.assertGreaterEqual(len(capabilities["tests"]), 2)

    def test_no_live_skill_or_reference_contains_obsolete_control_markers(self):
        obsolete = (
            "FILE_CONTROL",
            "ISSUE_CONTROL",
            "CURRENT_TASK.md",
            "CURRENT_STATUS.md",
            "CONTROL_ONLY_DRIFT",
            "POST_MERGE_DRIFT",
            "SPEC_APPROVAL_V1",
            "SPEC_DELEGATED_APPROVAL_V1",
            "STOP_CURRENT_TASK_NAVIGATION",
            "RETURN_TO_PROJECT_GOVERNANCE_FOR_REAUTHORIZATION",
        )
        live_files = (
            list((ROOT / "skills").rglob("*.md"))
            + list((ROOT / "rules").rglob("*.md"))
            + list((ROOT / "references").rglob("*.md"))
            + [ROOT / "README.md", ROOT / "AGENTS.md"]
        )
        for path in sorted(live_files):
            rel = path.relative_to(ROOT).as_posix()
            with self.subTest(path=rel):
                text = path.read_text(encoding="utf-8")
                for marker in obsolete:
                    self.assertNotIn(marker, text)

    def test_zero_broken_relative_markdown_links_in_active_docs(self):
        link_re = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
        active_md = (
            [ROOT / "README.md", ROOT / "AGENTS.md", ROOT / "archive/README.md"]
            + list((ROOT / "rules").rglob("*.md"))
            + list((ROOT / "skills").rglob("*.md"))
            + list((ROOT / "references").rglob("*.md"))
        )
        for path in sorted(active_md):
            rel = path.relative_to(ROOT).as_posix()
            text = path.read_text(encoding="utf-8")
            base = PurePosixPath(rel).parent
            for match in link_re.finditer(text):
                target = match.group(1).strip()
                if target.startswith(("http://", "https://", "mailto:", "file://")):
                    continue
                resolved = (ROOT / base / target).resolve()
                with self.subTest(source=rel, target=target):
                    self.assertTrue(
                        resolved.exists(),
                        f"Broken relative link in {rel}: {target} -> {resolved}",
                    )

    def test_golden_routing_cases_bind_to_valid_skills_and_submodes(self):
        golden_path = ROOT / "tests/routing_golden_cases.json"
        cases = json.loads(golden_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(cases), 20)
        seen_ids = set()
        skill_texts = {
            name: (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            for name in REQUIRED_SKILLS
        }
        modes_by_skill = {name: set() for name in REQUIRED_SKILLS}
        for name, text in skill_texts.items():
            lines = text.splitlines()
            route_start = lines.index("## Fast route")
            for line in lines[route_start + 1:]:
                if line.startswith("## "):
                    break
                cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
                if len(cells) < 2:
                    continue
                # Collect every declared mode token, while ignoring command aliases
                # enclosed in parentheses (for example accepted-plan / accepted-run).
                mode_cell = cells[1]
                depth = 0
                token_start = None
                for index, char in enumerate(mode_cell):
                    if char == "(":
                        depth += 1
                    elif char == ")":
                        depth = max(0, depth - 1)
                    elif char == "`" and token_start is None:
                        token_start = index + 1
                    elif char == "`" and token_start is not None:
                        if depth == 0:
                            modes_by_skill[name].add(mode_cell[token_start:index])
                        token_start = None
        observed_modes = {name: set() for name in REQUIRED_SKILLS}
        paired_count = 0
        for case in cases:
            self.assertNotIn(case["id"], seen_ids)
            seen_ids.add(case["id"])
            primary = case["expected_primary_skill"]
            self.assertIn(primary, REQUIRED_SKILLS)
            self.assertIn(case["expected_submode"], skill_texts[primary])
            secondary = case.get("expected_secondary_skill")
            if secondary is None:
                self.assertIn(case["max_extra_reads"], (0, 1))
            else:
                paired_count += 1
                self.assertIn(secondary, REQUIRED_SKILLS)
                self.assertNotEqual(secondary, primary)
                self.assertNotIn(secondary, case["forbidden_first_hop"])
                self.assertIn(case["max_extra_reads"], (0, 1, 2))
            self.assertIsInstance(case["forbidden_first_hop"], list)
            self.assertNotIn(primary, case["forbidden_first_hop"])
            for forbidden in case["forbidden_first_hop"]:
                self.assertIn(forbidden, REQUIRED_SKILLS)
            self.assertTrue(case["prompt"].strip())
            mode = case["expected_submode"]
            if mode in modes_by_skill[primary]:
                observed_modes[primary].add(mode)

        self.assertGreaterEqual(paired_count, 2)

        for skill, modes in modes_by_skill.items():
            with self.subTest(skill=skill):
                self.assertEqual(observed_modes[skill], modes, f"Missing golden cases for {modes - observed_modes[skill]}")

    def test_shared_workflow_and_caller_yaml_syntax_when_ruby_available(self):
        ruby = shutil.which("ruby")
        if not ruby:
            self.skipTest("Ruby YAML parser is unavailable on this host")
        paths = (
            ROOT / ".github/workflows/ci-macos-pilot.yml",
            ROOT / ".github/workflows/ci-v2-private-macos.yml",
            ROOT / ".github/workflows/ci-v2-reusable.yml",
            ROOT / ".github/workflows/governance-contract-checks.yml",
            ROOT / "skills/ci-governance/assets/examples/ci-caller.example.yml",
        )
        for path in paths:
            with self.subTest(path=path.name):
                proc = subprocess.run(
                    [ruby, "-r", "yaml", "-e", "YAML.parse_file(ARGV.fetch(0))", str(path)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_macos_pilot_is_manual_main_only_and_not_ready(self):
        workflow = (ROOT / ".github/workflows/ci-macos-pilot.yml").read_text(encoding="utf-8")
        self.assertIn("on:\n  workflow_dispatch:\n", workflow)
        self.assertNotIn("pull_request:", workflow)
        self.assertNotIn("pull_request_target:", workflow)
        self.assertNotIn("workflow_call:", workflow)
        self.assertNotIn("EG Ready verification", workflow)
        self.assertIn("expected_sha:", workflow)
        self.assertIn("runs-on: ubuntu-latest", workflow)
        self.assertIn("needs: authorize", workflow)
        self.assertIn("needs.authorize.result == 'success'", workflow)
        self.assertIn("needs.authorize.outputs.authorized_sha == github.sha", workflow)
        self.assertIn("inputs.expected_sha == github.sha", workflow)
        self.assertIn("github.workflow_sha == github.sha", workflow)
        self.assertIn("github.repository_id == '1407289329'", workflow)
        self.assertIn("github.workflow_ref == 'Lost0rz-Lab/Engineering-Governance/.github/workflows/ci-macos-pilot.yml@refs/heads/main'", workflow)
        self.assertIn("github.actor == 'Lost0rz'", workflow)
        self.assertIn('test "$(git rev-parse HEAD)" = "$GITHUB_WORKFLOW_SHA"', workflow)
        self.assertIn("github.ref == 'refs/heads/main'", workflow)
        self.assertIn("github.run_attempt == 1", workflow)
        self.assertIn("github.actor_id == '123608299'", workflow)
        self.assertIn("github.triggering_actor == 'Lost0rz'", workflow)
        self.assertIn("group: CI-Trusted", workflow)
        self.assertIn("labels: [self-hosted, macOS, ARM64, macmini-shared]", workflow)
        self.assertIn("ref: ${{ needs.authorize.outputs.authorized_sha }}", workflow)
        self.assertEqual(workflow.count("persist-credentials: false"), 2)
        self.assertIn("python3 -I -B scripts/ci-runner-trust.py", workflow)
        self.assertIn("pytest==9.0.2", workflow)
        self.assertIn("ci-macos-host-probe.py", workflow)
        self.assertIn("MERGE_READINESS_UNVERIFIED", workflow)

    def test_macos_runner_trust_requires_owner_and_exact_first_dispatch(self):
        from copy import deepcopy
        spec = importlib.util.spec_from_file_location(
            "eg_runner_trust", ROOT / "scripts/ci-runner-trust.py")
        trust = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(trust)
        sha = "a" * 40
        env = {
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REPOSITORY": trust.REPO,
            "GITHUB_REPOSITORY_ID": trust.REPO_ID,
            "GITHUB_REF": trust.REF,
            "GITHUB_WORKFLOW_REF": trust.WORKFLOW_REF,
            "GITHUB_ACTOR": trust.OWNER,
            "GITHUB_ACTOR_ID": trust.OWNER_ID,
            "GITHUB_TRIGGERING_ACTOR": trust.OWNER,
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_SHA": sha,
            "GITHUB_WORKFLOW_SHA": sha,
        }
        event = {
            "repository": {"full_name": trust.REPO, "id": int(trust.REPO_ID),
                           "default_branch": "main"},
            "sender": {"login": trust.OWNER, "id": int(trust.OWNER_ID)},
            "ref": "main",
            "inputs": {"expected_sha": sha},
        }
        self.assertEqual(trust.authorize(env, event), sha)
        full_ref = deepcopy(event)
        full_ref["ref"] = "refs/heads/main"
        self.assertEqual(trust.authorize(env, full_ref), sha)
        for key in env:
            with self.subTest(missing=key):
                altered = dict(env)
                del altered[key]
                with self.assertRaises(ValueError):
                    trust.authorize(altered, event)
        for key, value in (
            ("GITHUB_EVENT_NAME", "pull_request"),
            ("GITHUB_EVENT_NAME", "pull_request_target"),
            ("GITHUB_EVENT_NAME", "workflow_call"),
            ("GITHUB_EVENT_NAME", "push"),
            ("GITHUB_REPOSITORY", "fork/Engineering-Governance"),
            ("GITHUB_REPOSITORY_ID", "1"),
            ("GITHUB_REF", "refs/heads/candidate"),
            ("GITHUB_WORKFLOW_REF", trust.REPO + "/.github/workflows/other.yml@refs/heads/main"),
            ("GITHUB_ACTOR", "contributor"),
            ("GITHUB_ACTOR_ID", "1"),
            ("GITHUB_TRIGGERING_ACTOR", "contributor"),
            ("GITHUB_RUN_ATTEMPT", "2"),
            ("GITHUB_SHA", "main"),
            ("GITHUB_WORKFLOW_SHA", "b" * 40),
        ):
            with self.subTest(key=key, value=value):
                with self.assertRaises(ValueError):
                    trust.authorize(dict(env, **{key: value}), event)
        for key, value in (
            ("repository", dict(event["repository"], id=1)),
            ("repository", dict(event["repository"], default_branch="candidate")),
            ("sender", dict(event["sender"], id=1)),
            ("sender", dict(event["sender"], login="contributor")),
            ("ref", "refs/heads/candidate"),
            ("inputs", {}),
            ("inputs", {"expected_sha": "b" * 40}),
            ("inputs", {"expected_sha": "main"}),
            ("inputs", None),
        ):
            with self.subTest(event_key=key, value=value):
                with self.assertRaises(ValueError):
                    trust.authorize(env, dict(event, **{key: value}))

    def test_macos_runner_trust_cli_only_emits_authorized_sha(self):
        script = ROOT / "scripts/ci-runner-trust.py"
        sha = "a" * 40
        with tempfile.TemporaryDirectory() as d:
            event_path = Path(d) / "event.json"
            output = Path(d) / "output"
            env = dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch",
                       GITHUB_REPOSITORY="Lost0rz-Lab/Engineering-Governance",
                       GITHUB_REPOSITORY_ID="1407289329", GITHUB_REF="refs/heads/main",
                       GITHUB_WORKFLOW_REF="Lost0rz-Lab/Engineering-Governance/.github/workflows/ci-macos-pilot.yml@refs/heads/main",
                       GITHUB_ACTOR="Lost0rz", GITHUB_ACTOR_ID="123608299",
                       GITHUB_TRIGGERING_ACTOR="Lost0rz", GITHUB_RUN_ATTEMPT="1",
                       GITHUB_SHA=sha, GITHUB_WORKFLOW_SHA=sha,
                       GITHUB_EVENT_PATH=str(event_path), GITHUB_OUTPUT=str(output))
            event = {
                "repository": {"full_name": env["GITHUB_REPOSITORY"],
                               "id": 1407289329, "default_branch": "main"},
                "sender": {"login": "Lost0rz", "id": 123608299},
                "ref": "main", "inputs": {"expected_sha": sha},
            }
            for payload, accepted in (
                ("{", False),
                (json.dumps(dict(event, inputs={"expected_sha": "b" * 40})), False),
                (json.dumps(event), True),
            ):
                with self.subTest(accepted=accepted, payload=payload[:20]):
                    output.write_text("", encoding="utf-8")
                    event_path.write_text(payload, encoding="utf-8")
                    proc = subprocess.run([sys.executable, "-I", "-B", str(script)],
                                          env=env, capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0 if accepted else 1, proc.stderr)
                    self.assertEqual(output.read_text(encoding="utf-8"),
                                     "authorized_sha=" + sha + "\n" if accepted else "")
                    self.assertIn("EG_RUNNER_TRUST_AUTHORIZED" if accepted else "EG_RUNNER_TRUST_DENIED",
                                  proc.stdout if accepted else proc.stderr)

    def test_retired_runner_trust_profile_cannot_emit_mac_authority(self):
        spec = importlib.util.spec_from_file_location(
            "eg_runner_trust_shadow", ROOT / "scripts/ci-runner-trust.py")
        trust = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(trust)
        sha = "c" * 40
        repo = "Lost0rz-Lab/VideoWorkflowLab"
        env = dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch",
                   GITHUB_REPOSITORY=repo, GITHUB_REPOSITORY_ID="1456302039",
                   GITHUB_REF="refs/heads/main",
                   GITHUB_WORKFLOW_REF=repo + "/.github/workflows/vwl-runner-trust-shadow.yml@refs/heads/main",
                   GITHUB_ACTOR="Lost0rz", GITHUB_ACTOR_ID="123608299",
                   GITHUB_TRIGGERING_ACTOR="Lost0rz", GITHUB_RUN_ATTEMPT="1",
                   GITHUB_SHA=sha, GITHUB_WORKFLOW_SHA=sha)
        event = {
            "repository": {"full_name": repo, "id": 1456302039,
                           "default_branch": "main"},
            "sender": {"login": "Lost0rz", "id": 123608299},
            "ref": "main", "inputs": {"expected_sha": sha},
        }
        self.assertFalse(hasattr(trust, "check_shadow"))
        with self.assertRaisesRegex(ValueError, "TRUST_TARGET_NOT_ENABLED"):
            trust.authorize(env, event)
        with tempfile.TemporaryDirectory() as d:
            event_path = Path(d) / "event.json"
            output = Path(d) / "output"
            env.update(GITHUB_EVENT_PATH=str(event_path), GITHUB_OUTPUT=str(output))
            script = ROOT / "scripts/ci-runner-trust.py"
            for args, payload, code in (
                (["--shadow"], event, 1),
                ([], event, 1),
                (["--shadow", "--execute"], event, 1),
                (["--shadow"], dict(event, inputs={}), 1),
            ):
                with self.subTest(args=args, code=code):
                    event_path.write_text(json.dumps(payload), encoding="utf-8")
                    output.write_text("", encoding="utf-8")
                    proc = subprocess.run([sys.executable, "-I", "-B", str(script), *args],
                                          env=env, capture_output=True, text=True)
                    self.assertEqual(proc.returncode, code, proc.stderr)
                    self.assertEqual(output.read_text(encoding="utf-8"), "")
                    self.assertNotIn("EG_RUNNER_TRUST_AUTHORIZED", proc.stdout)

    def test_central_v2_reusable_is_pinned_hosted_only_and_fails_closed(self):
        workflow = (ROOT / ".github/workflows/ci-v2-reusable.yml").read_text(encoding="utf-8")
        self.assertIn("on:\n  workflow_call:", workflow)
        for forbidden in ("workflow_dispatch:", "pull_request_target:", "self-hosted",
                          "secrets:", "ci-host-shadow.py", "ci-router-reusable.yml",
                          "EG Ready verification", "continue-on-error:"):
            self.assertNotIn(forbidden, workflow)
        self.assertEqual(workflow.count("runs-on: ubuntu-latest"), 1)
        self.assertIn("runs-on: ${{ inputs.hosted_runner == 'macos-26' && 'macos-26' || 'ubuntu-latest' }}", workflow)
        self.assertIn("default: ubuntu-latest", workflow)
        self.assertEqual(workflow.count("persist-credentials: false"), 2)
        self.assertEqual(workflow.count("submodules: false"), 2)
        self.assertEqual(workflow.count("lfs: false"), 2)
        self.assertIn("ref: ${{ job.workflow_sha }}", workflow)
        self.assertIn("ci-host-v2.py", workflow)
        self.assertIn("::stop-commands::", workflow)
        self.assertIn("if-no-files-found: error", workflow)
        self.assertIn("needs.execute.result", workflow)
        self.assertIn("MERGE_AUTHORITY_UNVERIFIED", workflow)
        guard = workflow.split("        run: |\n", 1)[1].split("\n      - name:", 1)[0]
        script = "\n".join(line[10:] for line in guard.splitlines())
        pin = "a" * 40
        repo = "example/project"
        workflow_repo = "Lost0rz-Lab/Engineering-Governance"
        path = ".github/workflows/ci-v2-reusable.yml"
        env = dict(os.environ, GITHUB_EVENT_NAME="pull_request", EG_PR_DRAFT="false",
                   RUNNER_ENVIRONMENT="github-hosted", RUNNER_OS="Linux", EG_HOSTED_RUNNER="ubuntu-latest",
                   EG_HEAD_REPO=repo, EG_BASE_REPO=repo, GITHUB_REPOSITORY=repo,
                   EG_DEFAULT_BRANCH="main", EG_BASE_REF="main", EG_WORKFLOW_REPO=workflow_repo,
                   EG_WORKFLOW_PATH=path, EG_ROUTER_SHA=pin,
                   EG_WORKFLOW_REF=workflow_repo + "/" + path + "@" + pin)
        for overrides, success in (
            ({}, True), ({"EG_PR_DRAFT": "true"}, False),
            ({"RUNNER_ENVIRONMENT": "self-hosted"}, False),
            ({"RUNNER_OS": "macOS"}, False),
            ({"EG_HOSTED_RUNNER": "macos-26", "RUNNER_OS": "macOS", "RUNNER_ARCH": "ARM64"}, True),
            ({"EG_HOSTED_RUNNER": "macos-26", "RUNNER_OS": "macOS", "RUNNER_ARCH": "X64"}, False),
            ({"EG_HOSTED_RUNNER": "macos-26"}, False),
            ({"EG_HOSTED_RUNNER": "macmini-shared"}, False),
            ({"EG_HOSTED_RUNNER": ""}, False),
            ({"EG_HEAD_REPO": "fork/project"}, True),
            ({"EG_HEAD_REPO": "malformed"}, False), ({"EG_BASE_REPO": "fork/project"}, False),
            ({"EG_BASE_REF": "other"}, False), ({"EG_WORKFLOW_REPO": "other/repo"}, False),
            ({"EG_WORKFLOW_PATH": ".github/workflows/other.yml"}, False),
            ({"EG_WORKFLOW_REF": "refs/heads/main"}, False),
            ({"EG_ROUTER_SHA": "invalid"}, False),
            ({"GITHUB_EVENT_NAME": "pull_request_target"}, False),
            ({"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main", "EG_PR_DRAFT": "", "EG_HEAD_REPO": "", "EG_BASE_REPO": "", "EG_BASE_REF": ""}, True),
            ({"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main"}, True),
            ({"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/feature"}, False),
            ({"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/tags/main"}, False),
        ):
            with self.subTest(overrides=overrides):
                proc = subprocess.run(["bash", "-c", script],
                                      env=dict(env, **overrides), capture_output=True, text=True)
                self.assertEqual(proc.returncode == 0, success, proc.stderr)
        gate = workflow.rsplit("        run: |\n", 1)[1]
        gate_script = "\n".join(line[10:] for line in gate.splitlines())
        with tempfile.TemporaryDirectory() as d:
            summary = str(Path(d) / "summary")
            for result in ("success", "failure", "cancelled", "skipped", ""):
                with self.subTest(result=result):
                    proc = subprocess.run(["bash", "-c", gate_script],
                                          env=dict(os.environ, EXECUTION_RESULT=result,
                                                   GITHUB_STEP_SUMMARY=summary),
                                          capture_output=True, text=True)
                    self.assertEqual(proc.returncode == 0, result == "success", proc.stderr)

    def test_hosted_accepted_main_reuses_native_scope_and_rejects_invalid_context(self):
        path = ROOT / "skills/ci-governance/scripts/ci-host-v2.py"
        spec = importlib.util.spec_from_file_location("eg_hosted_main_contract", path)
        host = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(host)
        tested, base, pin = "a" * 40, "b" * 40, "c" * 40
        repo = "example/project"
        env = dict(GITHUB_EVENT_NAME="push", GITHUB_REPOSITORY=repo,
                   GITHUB_REF="refs/heads/main", GITHUB_SHA=tested,
                   GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1",
                   EG_DEFAULT_BRANCH="main", EG_ROUTER_SHA=pin,
                   EG_WORKFLOW_REPO=host.REPOSITORY, EG_WORKFLOW_PATH=host.WORKFLOW,
                   EG_WORKFLOW_REF=host.REPOSITORY + "/" + host.WORKFLOW + "@" + pin,
                   EG_HOSTED_RUNNER="macos-26", RUNNER_ENVIRONMENT="github-hosted",
                   RUNNER_OS="macOS", RUNNER_ARCH="ARM64",
                   EG_EVENT_BEFORE=base, EG_STAGE="auto")

        def fake_git(root, *args, env=None):
            if args == ("rev-parse", "HEAD"):
                return tested
            if args == ("rev-parse", "--verify", "refs/remotes/origin/main^{commit}"):
                return tested
            if args[0] == "check-ref-format":
                return ""
            if args == ("merge-base", "--all", base, tested):
                return base
            raise AssertionError(args)

        with mock.patch.object(host, "git", side_effect=fake_git), mock.patch.object(host, "governance_check"):
            for override, stage, expected_base in (
                ({}, "milestone", base),
                ({"GITHUB_EVENT_NAME": "workflow_dispatch", "EG_STAGE": "none"}, "none", tested),
                ({"GITHUB_EVENT_NAME": "workflow_dispatch", "EG_STAGE": "focused", "EG_FOCUSED_TEST": "smoke"}, "focused", tested),
                ({"GITHUB_EVENT_NAME": "workflow_dispatch", "EG_STAGE": "ready", "EG_COMPARISON_BASE": base}, "ready", base),
                ({"GITHUB_EVENT_NAME": "workflow_dispatch", "EG_STAGE": "release"}, "release", tested),
            ):
                with self.subTest(override=override):
                    identity = host.host_identity(dict(env, **override), ROOT, ROOT, {})
                    self.assertEqual(identity["stage"], stage)
                    self.assertEqual(identity["base"], expected_base)
                    self.assertEqual(identity["config_ref"], tested)
                    self.assertEqual(identity["source_trust"], "internal")
                    self.assertTrue(identity["accepted_main"])
                    self.assertEqual(identity["runner_labels"], ["macos-26"])
            for override in (
                {"GITHUB_REF": "refs/heads/feature"},
                {"GITHUB_REF": "refs/tags/main"},
                {"EG_EVENT_BEFORE": "0" * 40},
                {"EG_STAGE": "focused", "EG_FOCUSED_TEST": "smoke"},
                {"GITHUB_EVENT_NAME": "workflow_dispatch", "EG_STAGE": "focused"},
                {"GITHUB_EVENT_NAME": "workflow_dispatch", "EG_STAGE": "ready"},
                {"GITHUB_EVENT_NAME": "workflow_dispatch", "EG_STAGE": "none", "EG_COMPARISON_BASE": base},
            ):
                with self.subTest(override=override), self.assertRaises(host.HostedError):
                    host.host_identity(dict(env, **override), ROOT, ROOT, {})

    def test_private_mac_entry_has_fixed_repository_and_group_before_allocation(self):
        workflow = (ROOT / ".github/workflows/ci-v2-private-macos.yml").read_text(encoding="utf-8")
        guard = workflow.split("    runs-on:", 1)[0]
        self.assertIn("on:\n  workflow_call:", workflow)
        for required in ("github.event_name == 'pull_request'",
                         "github.event.pull_request.draft == false",
                         "github.repository_id == '1187867245'",
                         "github.repository_id == '1252486184'",
                         "github.repository_id == '1456302039'",
                         "github.repository_id == '1308247585'",
                         "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)",
                         "github.event_name == 'push'", "github.event_name == 'workflow_dispatch'",
                         "github.event.repository.private == true",
                         "github.event.pull_request.head.repo.id == github.event.repository.id",
                         "github.actor_id == '123608299'",
                         "github.triggering_actor == 'Lost0rz'"):
            self.assertIn(required, guard)
        self.assertIn("group: CI-Trusted", workflow)
        self.assertIn("github.repository == 'Lost0rz-Lab/VideoWorkflowLab' && github.event_name == 'workflow_dispatch'", guard)
        self.assertIn("github.repository == 'Lost0rz-Lab/gift' && github.event_name == 'workflow_dispatch'", guard)
        self.assertIn("github.repository == 'Lost0rz-Lab/LibreTV' && github.event_name == 'workflow_dispatch'", guard)
        self.assertIn("github.repository == 'Lost0rz-Lab/gift' && github.repository_id == '1308247585'", guard)
        self.assertIn('mkdir -m 700 "$VWL_CI_TMPDIR"', workflow)
        self.assertIn('rm -rf -- "$VWL_CI_TMPDIR"', workflow)
        self.assertNotIn('rm -rf -- "$RUNNER_TEMP/vwl-ci-venv"', workflow)
        self.assertIn('if: always() && github.repository == \'Lost0rz-Lab/VideoWorkflowLab\'', workflow)
        self.assertIn("labels: [self-hosted, macOS, ARM64, macmini-shared]", workflow)
        self.assertEqual(workflow.count("persist-credentials: false"), 2)
        self.assertIn("ci-host-v2.py", workflow)
        self.assertNotIn("actions/setup-python", workflow)
        self.assertIn("prefix=/opt/homebrew/opt/python@3.12", workflow)
        self.assertIn("python_bin=/opt/homebrew/opt/python@3.12/bin/python3.12", workflow)
        self.assertIn('test -x "$python_bin"', workflow)
        self.assertIn('platform.machine() == "arm64"', workflow)
        self.assertIn('sys.version_info[:2] == (3, 12)', workflow)
        self.assertIn('hasattr(sqlite3.Connection, "autocommit")', workflow)
        self.assertIn('"$prefix/bin" "$prefix/libexec/bin" >> "$GITHUB_PATH"', workflow)
        for name in ("EG_STAGE", "EG_FOCUSED_TEST", "EG_COMPARISON_BASE", "EG_EVENT_BEFORE"):
            self.assertIn(name + ":", workflow)
        self.assertIn('[[ "$EXECUTION_RESULT" == success ]]', workflow)
        for forbidden in ("workflow_dispatch:", "pull_request_target:", "secrets:", "continue-on-error:"):
            self.assertNotIn(forbidden, workflow)

    def test_retired_v2_shadow_runtime_is_absent(self):
        for path in (".github/workflows/ci-v2-shadow.yml",
                     "skills/ci-governance/scripts/ci-host-shadow.py",
                     "scripts/self-shadow-capabilities.json"):
            with self.subTest(path=path):
                self.assertFalse((ROOT / path).exists())

    def test_native_v2_is_the_only_ready_entry(self):
        workflow = (ROOT / ".github/workflows/governance-contract-checks.yml").read_text(encoding="utf-8")
        manual = workflow.split("\n  contracts:\n", 1)[1].split("\n  native-v2:\n", 1)[0]
        native, result = workflow.split("\n  native-v2:\n", 1)[1].split("\n  ready-result:\n", 1)
        self.assertIn("push:\n    branches: [main]", workflow)
        self.assertIn("actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065 # v5", workflow)
        self.assertIn("actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02 # v4", workflow)
        self.assertIn("if: github.event_name == 'workflow_dispatch'\n", manual)
        self.assertIn("if: (github.event_name == 'pull_request' && github.event.pull_request.draft == false) || (github.event_name == 'push' && github.ref == 'refs/heads/main')", native)
        self.assertIn("ci-v2-reusable.yml@8d8e05a78a522e3ffe7061f2dbcf4295fdf94c42", native)
        self.assertIn("needs: [native-v2, contracts]", result)
        self.assertIn("name: Governance Ready result", result)
        self.assertIn("if: always() && github.event_name == 'pull_request' && github.event.pull_request.draft == false", result)
        for forbidden in ("select-engine:", "v2-candidate:", "EG_SELF_READY_ENGINE",
                          "ci-v2-shadow.yml@", "ci-router-reusable.yml@", "secrets:",
                          "head.ref", "READY_ENGINE_V1", "fallback_full"):
            self.assertNotIn(forbidden, workflow)

    def test_native_ready_requires_exclusive_success_and_no_fallback(self):
        workflow = (ROOT / ".github/workflows/governance-contract-checks.yml").read_text(encoding="utf-8")
        block = workflow.split("\n  ready-result:\n", 1)[1].split("        run: |\n", 1)[1]
        script = "\n".join(line[10:] for line in block.splitlines())
        for native in ("success", "failure", "cancelled", "skipped", ""):
            for manual in ("success", "failure", "cancelled", "skipped", ""):
                with self.subTest(native=native, manual=manual):
                    ok = native == "success" and manual == "skipped"
                    proc = subprocess.run(["bash", "-c", script],
                        env=dict(os.environ, NATIVE_RESULT=native, MANUAL_RESULT=manual),
                        capture_output=True, text=True)
                    self.assertEqual(proc.returncode == 0, ok, proc.stdout + proc.stderr)
                    self.assertEqual("READY_ENGINE_V2_NATIVE" in proc.stdout, ok)

    def test_release_pin_and_marketplace_commit_match_manifest(self):
        version = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
        doc = (ROOT / "skills/ci-governance/references/ci-routing.md").read_text(encoding="utf-8")
        self.assertIn(f"`v{version}`", doc)
        install_doc = (ROOT / "references/AGENT_INSTALLATION.md").read_text(encoding="utf-8")
        self.assertIn(f"v{version}", install_doc)
        self.assertIn("references/AGENT_INSTALLATION.md", (ROOT / "README.md").read_text(encoding="utf-8"))
        marketplace = json.loads(
            (ROOT / ".agents/plugins/marketplace.json").read_text(encoding="utf-8")
        )
        self.assertEqual(marketplace["plugins"][0]["source"]["url"],
                         "https://github.com/Lost0rz-Lab/Engineering-Governance.git")
        self.assertEqual(json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["repository"],
                         "https://github.com/Lost0rz-Lab/Engineering-Governance")
        pinned_ref = marketplace["plugins"][0]["source"]["ref"]
        self.assertRegex(pinned_ref, r"^[0-9a-f]{40}$")
        if (ROOT / ".git").exists():
            proc = subprocess.run(
                ["git", "-C", str(ROOT), "cat-file", "-e", f"{pinned_ref}^{{commit}}"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"Unreachable marketplace ref: {pinned_ref}")
            anc = subprocess.run(
                ["git", "-C", str(ROOT), "merge-base", "--is-ancestor", pinned_ref, "HEAD"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(anc.returncode, 0, f"Marketplace ref {pinned_ref} is not an ancestor of HEAD")

    def test_manual_checks_keep_explicit_scope_and_native_static_gate(self):
        workflow = (ROOT / ".github/workflows/governance-contract-checks.yml").read_text(encoding="utf-8")
        manual = workflow.split("\n  contracts:\n", 1)[1].split("\n  native-v2:\n", 1)[0]
        self.assertIn("if: inputs.validation_scope != 'none'", manual)
        self.assertIn("python3 -I -B scripts/ci-v2-self-check.py", manual)
        self.assertIn("if: inputs.validation_scope == 'full'", manual)
        self.assertIn("python3 -B -m unittest discover -s tests -p 'test_*.py' -v", manual)
        self.assertIn("test_workflow_contracts.py|test_ci_router_unit.py|test_ci_router_integration.py|test_plugin_packaging.py) ;;", manual)
        self.assertIn("SELECTED_CHECKS_ONLY", manual)
        self.assertNotIn("trusted-ci-router.py", manual)
        self.assertNotIn("check-catalog", manual)
        affected = manual.split("      - name: Manual affected test suites selected by router", 1)[1].split("      - name:", 1)[0]
        self.assertIn("ci-router.py\", \"lightweight-plan\"", affected)
        self.assertIn("\"--config-source\", \"file\", \"--stage\", \"ready\"", affected)
        self.assertIn("mapping_issues", affected)
        self.assertIn('selected = report.get("selected")', affected)
        self.assertIn('catalog.get("tests", [])', affected)
        self.assertIn("AFFECTED_TEST_SUITES_NONE_SELECTED", affected)
        self.assertIn("unittest\", \"discover\"", affected)
        self.assertNotIn("-p 'test_workflow_contracts.py'", affected)
        self.assertNotIn("-p 'test_plugin_packaging.py'", affected)
        guard = manual.split("      - name: Validate explicit manual scope", 1)[1]
        guard = guard.split("        run: |\n", 1)[1].split("      - name:", 1)[0]
        script = "\n".join(line[10:] for line in guard.splitlines())
        for scope in ("focused", "affected", "full", "none", "hosted-xcode", "", "invalid"):
            proc = subprocess.run(["bash", "-c", script],
                                  env=dict(os.environ, MANUAL_SCOPE=scope),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode == 0, scope in ("focused", "affected", "full", "none", "hosted-xcode"))

    def test_hosted_xcode_probe_is_explicit_manual_only(self):
        workflow = (ROOT / ".github/workflows/governance-contract-checks.yml").read_text(encoding="utf-8")
        manual = workflow.split("\n  contracts:\n", 1)[1].split("\n  native-v2:\n", 1)[0]
        self.assertIn("if: github.event_name == 'workflow_dispatch'", manual)
        self.assertIn("inputs.validation_scope == 'hosted-xcode' && 'macos-26' || 'ubuntu-latest'", manual)
        self.assertEqual(manual.count("if: inputs.validation_scope == 'hosted-xcode'"), 2)
        self.assertIn("ref: c3119d20865acd37c0e31bca9855960d86a6dc0a", manual)
        self.assertIn("persist-credentials: false", manual)
        self.assertIn("--only-testing FloatTabsTests/PanelMetricsTests", manual)
        self.assertIn("--only-testing FloatTabsTests/ScreenPositioningTests", manual)
        self.assertIn("counts, digest = router._junit_counts", manual)
        self.assertIn("HOSTED_XCODE_PROBE_PASS / NOT_READY_AUTHORITY", manual)
        self.assertNotIn("self-hosted", manual)

    def test_ci_draft_is_skipped_and_manual_scope_available(self):
        workflow = (ROOT / ".github/workflows/governance-contract-checks.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.pull_request.draft == false", workflow)
        self.assertIn("concurrency:", workflow)
        for flag in ("validation_scope", "focused_suite", "package_preview"):
            self.assertIn(flag, workflow)
        self.assertIn("workflow_dispatch", workflow)
        self.assertIn("pull_request", workflow)
        self.assertIn("contents: read", workflow)

    def test_retired_v1_installation_entrypoints_are_absent(self):
        for path in (".github/ci-capabilities.json", ".github/workflows/ci-router-reusable.yml"):
            self.assertFalse((ROOT / path).exists(), path)

    def test_v2_caller_example_uses_exact_accepted_workflow_pin(self):
        caller = (ROOT / "skills/ci-governance/assets/examples/ci-caller.example.yml").read_text(encoding="utf-8")
        self.assertIn("pull_request:", caller)
        self.assertIn("github.event.pull_request.draft == false", caller)
        self.assertIn("concurrency:", caller)
        self.assertIn("cancel-in-progress: true", caller)
        self.assertRegex(caller, r"Lost0rz-Lab/Engineering-Governance/\.github/workflows/ci-v2-reusable\.yml@[0-9a-f]{40}\b")
        for retired in ("ci-router-reusable.yml", "control_runner:", "workflow_dispatch:", "secrets:"):
            self.assertNotIn(retired, caller)
        pin = re.search(r"ci-v2-reusable\.yml@([0-9a-f]{40})", caller).group(1)
        if (ROOT / ".git").exists():
            proc = subprocess.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor", pin, "HEAD"],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        example = json.loads((ROOT / "skills/ci-governance/assets/examples/ci-capabilities.example.json").read_text())
        ci.validate_preview_catalog(example)
        self.assertEqual(example["mode"], "lightweight")
        self.assertNotIn("fallback_tests", example)

    def test_standard_domain_example_routes_only_actual_consumers(self):
        example = json.loads((ROOT / "skills/ci-governance/references/ci-routing.md").read_text(encoding="utf-8").split("<!-- DOMAIN_CATALOG_START -->", 1)[1].split("```json\n", 1)[1].split("\n```", 1)[0])
        self.assertEqual(ci.validate_preview_catalog(example), example)
        self.assertEqual(example["mode"], "domain")
        for path, expected in (
            ("src/catalog/item.py", {"catalog-unit"}),
            ("src/orders/order.py", {"orders-unit"}),
            ("src/catalog/contracts.py", {"catalog-unit", "orders-unit"}),
            ("scripts/ci-unittest-junit.py", {"repo-contracts", "catalog-unit", "orders-unit"}),
        ):
            for stage in ("ready", "milestone"):
                with self.subTest(path=path, stage=stage):
                    classification = ci.classification_preview(
                        example, [path], "a"*40, "b"*40, "digest",
                        change_events={path: [{"status": "modified", "git_status": "M"}]})
                    plan = ci.accepted_v2_plan(example, classification, "refs/remotes/origin/main",
                                               ".github/ci-capabilities-v2.json", stage=stage)
                    self.assertEqual(plan["mapping_issues"], [])
                    self.assertEqual(set(plan["selected_lane_ids"]), expected)

    def test_proportional_verification_keeps_local_ci_and_audit_roles_distinct(self):
        ci_skill = (ROOT / "skills/ci-governance/SKILL.md").read_text(encoding="utf-8")
        route_ref = (ROOT / "skills/ci-governance/references/ci-routing.md").read_text(encoding="utf-8")
        audit_skill = (ROOT / "skills/evidence-audit/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Ordinary authorized local focused tests may run directly", ci_skill)
        self.assertIn("Only formal `accepted-run` needs an accepted committed plan", ci_skill)
        route_ref_bytes = (ROOT / "skills/ci-governance/references/ci-routing.md").read_bytes()
        self.assertLessEqual(len(route_ref_bytes), 16_384, "ci-routing.md exceeds the lightweight L2 byte budget")
        self.assertIn("not as extra routine Ready jobs", route_ref)
        self.assertIn("Do not automatically prune selected lanes", route_ref)
        self.assertIn("Do not rerun successful tests or independently expand the CI route", audit_skill)

    def test_optional_independent_review_preserves_required_gates(self):
        workflow = (ROOT / "skills/engineering-workflow/SKILL.md").read_text()
        handoff = (ROOT / "skills/engineering-workflow/references/execution-and-handoff.md").read_text()
        audit = (ROOT / "skills/evidence-audit/SKILL.md").read_text()
        contract = (ROOT / "skills/evidence-audit/references/audit-contract.md").read_text()
        rules = (ROOT / "rules/AGENTS.md").read_text()
        self.assertIn("never a plugin-imposed prerequisite", workflow)
        self.assertIn("Review in place by default", handoff)
        self.assertIn("`SELF_CHECK` is valid for formal evidence-based `PASS`", audit)
        self.assertIn("unavailable optional independent review is not a required `UNKNOWN`", audit)
        self.assertIn("Independence is provenance, not a default readiness gate.", contract)
        self.assertIn("do not require an extra model or Agent", rules)
        self.assertIn("required `UNKNOWN`, or failing host gate -> `STOP`", audit)
        self.assertIn("Never count an implementation self-check as independent acceptance", audit)
        self.assertIn("human acceptance and material-risk authorization remain binding", contract)
        self.assertIn("Honor explicit user/project/host review requirements", audit)

    def test_evidence_audit_integrates_collateral_real_path_gate_and_threat_profiles(self):
        audit_skill = (ROOT / "skills/evidence-audit/SKILL.md").read_text(encoding="utf-8")
        for token in ("THREAT_PROFILE", "Collateral", "BLOCKING", "P0", "MINOR", "P2", "BACKLOG_NOTE"):
            self.assertIn(token, audit_skill)

        audit_contract = (ROOT / "skills/evidence-audit/references/audit-contract.md").read_text(encoding="utf-8")
        self.assertIn("SERVICE_OR_UNTRUSTED_INPUT", audit_contract)
        self.assertIn("SANDBOXED_APP", audit_contract)

        agents_template = (ROOT / "skills/engineering-workflow/assets/templates/AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("Audit threat profile:", agents_template)

        # This repository owns portable CI scripts and packagers; keep default untrusted-input threat model.
        root_agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertNotIn("SANDBOXED_APP", root_agents)

    def test_tiered_verification_and_rework_convergence_cap_guardrails(self):
        rules = (ROOT / "rules/AGENTS.md").read_text(encoding="utf-8")
        design_review = (ROOT / "skills/ui-design/references/design-review.md").read_text(encoding="utf-8")
        handoff = (ROOT / "skills/engineering-workflow/references/execution-and-handoff.md").read_text(encoding="utf-8")
        self.assertIn("Tiered verification & rework convergence cap", rules)
        self.assertIn("cap automated rework loops at **2 rounds**", rules)
        self.assertIn("Two-round convergence cap", design_review)
        self.assertIn("PASS_WITH_FOLLOWUPS", design_review)
        self.assertIn("Tiered verification & rework cap for delegated rounds", handoff)
        self.assertIn("reuse passing unchanged worker evidence", handoff)


if __name__ == "__main__":
    unittest.main()
