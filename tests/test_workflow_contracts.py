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


class WorkflowContractTests(unittest.TestCase):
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
        self.assertEqual(scripts, ["ci-host-macos.py", "ci-host-shadow.py", "ci-host-v2.py", "ci-router.py"])

    def test_no_self_granted_writer_permission(self):
        p = json.loads(
            (ROOT / "skills/engineering-workflow/assets/control-policy.json").read_text(encoding="utf-8")
        )
        self.assertEqual(p["contract"], "CONTROL_POLICY_V2")
        self.assertTrue(p["require_host_authority_for_writes"])
        self.assertEqual(p["unattended_grants"], "NOT_PROVIDED_BY_PLUGIN")
        self.assertEqual(p["issue_role"], "OPTIONAL_PLANNING_AND_CROSS_CONTEXT_EVIDENCE")
        self.assertEqual(p["project_agents_control_selectors"], "IGNORED")

    def test_formal_v2_self_catalog_static_and_full_contract_lanes(self):
        catalog = ROOT / ".github/ci-capabilities-v2.json"
        config = json.loads(catalog.read_text(encoding="utf-8"))
        ci.validate_preview_catalog(config)
        self.assertEqual(config["contract"], "EG_CI_CAPABILITIES_V2")
        self.assertEqual(config["mode"], "lightweight")
        lanes = {lane["id"]: lane for lane in config["tests"]}
        self.assertEqual(set(lanes), {"governance-static", "governance-contracts"})
        self.assertEqual(lanes["governance-static"]["tier"], "V0")
        self.assertEqual(lanes["governance-contracts"]["tier"], "V3")
        self.assertEqual(lanes["governance-contracts"]["requires"], ["governance-static"])
        self.assertEqual(lanes["governance-contracts"]["command"][-1], "test_*.py")
        self.assertTrue(all(lane["runner"] == ["ubuntu-latest"] and not lane["fork_safe"]
                            for lane in lanes.values()))
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/ci-v2-self-check.py")],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("V2_SELF_STATIC_CHECK_PASS", result.stdout)

    def test_repo_catalog_completeness_tiering_and_supersedes_routing(self):
        cfg, digest = ci.load(ROOT, "", ".github/ci-capabilities.json", "file")
        tracked, nonregular = ci.tracked_entries(ROOT)
        coverage = ci.inspect_catalog_coverage(
            cfg, tracked, ".github/ci-capabilities.json", nonregular_paths=nonregular
        )
        self.assertEqual(coverage["dead_patterns"], [])
        self.assertEqual(coverage["dead_exclude_patterns"], [])
        self.assertEqual(coverage["dead_doc_patterns"], [])
        self.assertEqual(coverage["unmapped_tracked_paths"], [])

        doc_only = ci.select(cfg, ["archive/README.md"], "ready", "a" * 40, "b" * 40, digest)
        self.assertEqual(doc_only["selected_test_ids"], [])
        self.assertEqual(doc_only["coverage"], "NO_TESTS_REQUIRED")
        self.assertFalse(doc_only["review_required"])

        readme = ci.select(cfg, ["README.md"], "ready", "a" * 40, "b" * 40, digest)
        self.assertEqual(readme["selected_test_ids"], ["workflow-contracts"])

        milestone = ci.select(
            cfg,
            ["README.md", "skills/ci-governance/scripts/ci-router.py"],
            "milestone",
            "a" * 40,
            "b" * 40,
            digest,
        )
        self.assertEqual(milestone["selected_test_ids"], ["workflow-contracts", "router-contracts"])
        self.assertEqual(milestone["unmapped_paths"], [])

        ready_superseded = ci.select(
            cfg,
            ["README.md", "skills/ci-governance/scripts/ci-router.py"],
            "ready",
            "a" * 40,
            "b" * 40,
            digest,
        )
        self.assertEqual(ready_superseded["selected_test_ids"], ["full-governance-suite"])
        self.assertEqual(
            ready_superseded["superseded_test_ids"],
            ["workflow-contracts", "router-contracts"],
        )
        self.assertFalse(ready_superseded["review_required"])

    def test_portable_router_contract_is_discoverable(self):
        skill = (ROOT / "skills/ci-governance/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("ci-routing.md", skill)
        self.assertTrue(ROUTER_SCRIPT.is_file())
        example = ROOT / "skills/ci-governance/assets/examples/ci-capabilities.example.json"
        capabilities = json.loads(example.read_text(encoding="utf-8"))
        self.assertEqual(capabilities["contract"], "EG_CI_CAPABILITIES_V1")
        self.assertGreaterEqual(len(capabilities["tests"]), 3)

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
        for case in cases:
            self.assertNotIn(case["id"], seen_ids)
            seen_ids.add(case["id"])
            primary = case["expected_primary_skill"]
            self.assertIn(primary, REQUIRED_SKILLS)
            self.assertIn(case["expected_submode"], skill_texts[primary])
            self.assertIn(case["max_extra_reads"], (0, 1))
            self.assertIsInstance(case["forbidden_first_hop"], list)
            self.assertNotIn(primary, case["forbidden_first_hop"])
            for forbidden in case["forbidden_first_hop"]:
                self.assertIn(forbidden, REQUIRED_SKILLS)
            self.assertTrue(case["prompt"].strip())

    def test_shared_workflow_and_caller_yaml_syntax_when_ruby_available(self):
        ruby = shutil.which("ruby")
        if not ruby:
            self.skipTest("Ruby YAML parser is unavailable on this host")
        paths = (
            ROOT / ".github/workflows/ci-macos-pilot.yml",
            ROOT / ".github/workflows/ci-router-reusable.yml",
            ROOT / ".github/workflows/ci-v2-reusable.yml",
            ROOT / ".github/workflows/ci-v2-shadow.yml",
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

    def test_runner_trust_shadow_cannot_emit_mac_authority(self):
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
        self.assertIsNone(trust.check_shadow(env, event))
        with self.assertRaisesRegex(ValueError, "TRUST_TARGET_NOT_ENABLED"):
            trust.authorize(env, event)
        for key, value in (
            ("GITHUB_REPOSITORY_ID", "1407289329"),
            ("GITHUB_REPOSITORY_ID", "999"),
            ("GITHUB_REPOSITORY", "fork/VideoWorkflowLab"),
            ("GITHUB_WORKFLOW_REF", repo + "/.github/workflows/other.yml@refs/heads/main"),
            ("GITHUB_WORKFLOW_REF", repo + "/.github/workflows/vwl-runner-trust-shadow.yml@refs/heads/candidate"),
            ("GITHUB_EVENT_NAME", "pull_request"),
            ("GITHUB_EVENT_NAME", "pull_request_target"),
            ("GITHUB_EVENT_NAME", "workflow_call"),
            ("GITHUB_RUN_ATTEMPT", "2"),
            ("GITHUB_ACTOR_ID", "1"),
            ("GITHUB_TRIGGERING_ACTOR", "contributor"),
            ("GITHUB_WORKFLOW_SHA", "d" * 40),
        ):
            with self.subTest(key=key, value=value):
                with self.assertRaises(ValueError):
                    trust.check_shadow(dict(env, **{key: value}), event)
        for key, value in (
            ("repository", dict(event["repository"], id=1407289329)),
            ("sender", dict(event["sender"], id=1)),
            ("inputs", {"expected_sha": "d" * 40}),
            ("ref", "refs/heads/candidate"),
        ):
            with self.subTest(event_key=key, value=value):
                with self.assertRaises(ValueError):
                    trust.check_shadow(env, dict(event, **{key: value}))
        with tempfile.TemporaryDirectory() as d:
            event_path = Path(d) / "event.json"
            output = Path(d) / "output"
            env.update(GITHUB_EVENT_PATH=str(event_path), GITHUB_OUTPUT=str(output))
            script = ROOT / "scripts/ci-runner-trust.py"
            for args, payload, code in (
                (["--shadow"], event, 0),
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
                    if code == 0:
                        self.assertIn("EXECUTION_NOT_AUTHORIZED", proc.stdout)

    def test_central_v2_reusable_is_pinned_hosted_only_and_fails_closed(self):
        workflow = (ROOT / ".github/workflows/ci-v2-reusable.yml").read_text(encoding="utf-8")
        self.assertIn("on:\n  workflow_call:", workflow)
        for forbidden in ("workflow_dispatch:", "pull_request_target:", "self-hosted",
                          "secrets:", "ci-host-shadow.py", "ci-router-reusable.yml",
                          "EG Ready verification", "continue-on-error:"):
            self.assertNotIn(forbidden, workflow)
        self.assertEqual(workflow.count("runs-on: ubuntu-latest"), 2)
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
                   RUNNER_ENVIRONMENT="github-hosted", RUNNER_OS="Linux",
                   EG_HEAD_REPO=repo, EG_BASE_REPO=repo, GITHUB_REPOSITORY=repo,
                   EG_DEFAULT_BRANCH="main", EG_BASE_REF="main", EG_WORKFLOW_REPO=workflow_repo,
                   EG_WORKFLOW_PATH=path, EG_ROUTER_SHA=pin,
                   EG_WORKFLOW_REF=workflow_repo + "/" + path + "@" + pin)
        for overrides, success in (
            ({}, True), ({"EG_PR_DRAFT": "true"}, False),
            ({"RUNNER_ENVIRONMENT": "self-hosted"}, False),
            ({"RUNNER_OS": "macOS"}, False), ({"EG_HEAD_REPO": "fork/project"}, True),
            ({"EG_HEAD_REPO": "malformed"}, False), ({"EG_BASE_REPO": "fork/project"}, False),
            ({"EG_BASE_REF": "other"}, False), ({"EG_WORKFLOW_REPO": "other/repo"}, False),
            ({"EG_WORKFLOW_PATH": ".github/workflows/other.yml"}, False),
            ({"EG_WORKFLOW_REF": "refs/heads/main"}, False),
            ({"EG_ROUTER_SHA": "invalid"}, False),
            ({"GITHUB_EVENT_NAME": "pull_request_target"}, False),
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

    def test_v2_shadow_does_not_impersonate_required_ready_check(self):
        workflow = (ROOT / ".github/workflows/ci-v2-shadow.yml").read_text(encoding="utf-8")
        self.assertIn("on:\n  workflow_call:", workflow)
        self.assertNotIn("workflow_dispatch:", workflow)
        self.assertNotIn("pull_request_target:", workflow)
        self.assertNotIn("EG Ready verification", workflow)
        self.assertEqual(workflow.count("runs-on: ubuntu-latest"), 2)
        self.assertEqual(workflow.count("persist-credentials: false"), 2)
        self.assertIn("job.workflow_sha", workflow)
        self.assertIn("job.workflow_repository", workflow)
        self.assertIn("job.workflow_file_path", workflow)
        self.assertIn("::stop-commands::", workflow)
        self.assertIn("if-no-files-found: error", workflow)
        self.assertIn("needs.shadow.result", workflow)
        self.assertIn("NOT_READY_VERIFICATION / MERGE_READINESS_UNVERIFIED", workflow)
        legacy = (ROOT / ".github/workflows/ci-router-reusable.yml").read_text(encoding="utf-8")
        self.assertNotIn("ci-v2-shadow.yml", legacy)
        self.assertIn("EG Ready verification", legacy)

    def test_native_v2_is_the_only_ready_entry(self):
        workflow = (ROOT / ".github/workflows/governance-contract-checks.yml").read_text(encoding="utf-8")
        manual = workflow.split("\n  contracts:\n", 1)[1].split("\n  native-v2:\n", 1)[0]
        native, result = workflow.split("\n  native-v2:\n", 1)[1].split("\n  ready-result:\n", 1)
        self.assertIn("if: github.event_name == 'workflow_dispatch'\n", manual)
        self.assertIn("if: github.event_name == 'pull_request' && github.event.pull_request.draft == false", native)
        self.assertIn("ci-v2-reusable.yml@3423a95baa110bfa1997b458858b4d5410188113", native)
        self.assertIn("needs: [native-v2, contracts]", result)
        self.assertIn("name: Governance Ready result", result)
        self.assertIn("if: always() && github.event_name == 'pull_request'", result)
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

    def test_scoped_ci_prevents_empty_comparison_and_offers_router_test(self):
        workflow = (ROOT / ".github/workflows/ci-router-reusable.yml").read_text(encoding="utf-8")
        self.assertIn('[[ "$BASE_SHA" == "$HEAD_SHA" ]]', workflow)
        self.assertIn("Affected verification requires comparison_base different", workflow)
        self.assertIn("MERGE_P2", workflow)
        own_ci = (ROOT / ".github/workflows/governance-contract-checks.yml").read_text(encoding="utf-8")
        self.assertIn("          - test_ci_router.py", own_ci)
        self.assertIn("          - test_plugin_packaging.py", own_ci)
        self.assertIn("test_workflow_contracts.py|test_ci_router.py|test_plugin_packaging.py) ;;", own_ci)
        self.assertIn("python3 -I -B scripts/ci-v2-self-check.py", own_ci)

    def test_release_pin_and_marketplace_commit_match_manifest(self):
        version = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
        reusable = (ROOT / ".github/workflows/ci-router-reusable.yml").read_text(encoding="utf-8")
        self.assertNotIn("github.workflow_ref", reusable)
        for value in (
            "${{ job.workflow_ref }}",
            "${{ job.workflow_sha }}",
            "${{ job.workflow_repository }}",
            "${{ job.workflow_file_path }}",
            "steps.router_ref.outputs.ref",
            "steps.router_ref.outputs.sha",
            "repository: ${{ steps.router_ref.outputs.repository }}",
            "git -C governance rev-parse HEAD",
        ):
            with self.subTest(value=value):
                self.assertIn(value, reusable)
        caller = (ROOT / "skills/ci-governance/assets/examples/ci-caller.example.yml").read_text(encoding="utf-8")
        self.assertIn(f"@v{version}", caller)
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

    def test_reusable_workflow_ref_resolver_behavior(self):
        workflow_lines = (ROOT / ".github/workflows/ci-router-reusable.yml").read_text(
            encoding="utf-8"
        ).splitlines()
        router_id = next(i for i, line in enumerate(workflow_lines) if line.strip() == "id: router_ref")
        run_line = next(
            i for i in range(router_id + 1, len(workflow_lines))
            if workflow_lines[i].strip() == "run: |"
        )
        script_indent = len(workflow_lines[run_line]) - len(workflow_lines[run_line].lstrip()) + 2
        script_lines = []
        for line in workflow_lines[run_line + 1:]:
            if line.strip() and len(line) - len(line.lstrip()) < script_indent:
                break
            script_lines.append(line[script_indent:] if line.strip() else "")
        script = "\n".join(script_lines).rstrip() + "\n"
        self.assertIn("WORKFLOW_REF", script)
        bash = shutil.which("bash")
        self.assertIsNotNone(bash, "bash is required to verify the reusable workflow resolver")

        workflow_sha = "a" * 40
        workflow_repo = "Lost0rz/Engineering-Governance"
        workflow_path = ".github/workflows/ci-router-reusable.yml"

        def run_case(ref: str, *, expected_ref: str | None = None, sha: str = workflow_sha,
                     repo: str = workflow_repo, path: str = workflow_path) -> subprocess.CompletedProcess[str]:
            with tempfile.TemporaryDirectory() as temp_dir:
                output_path = Path(temp_dir) / "github-output.txt"
                output_path.write_text("", encoding="utf-8")
                env = os.environ.copy()
                env.update({
                    "WORKFLOW_REF": ref,
                    "WORKFLOW_SHA": sha,
                    "WORKFLOW_REPO": repo,
                    "WORKFLOW_PATH": path,
                    "GITHUB_OUTPUT": str(output_path),
                })
                proc = subprocess.run(
                    [bash, "-c", script],
                    capture_output=True,
                    text=True,
                    env=env,
                    check=False,
                )
                if expected_ref is not None:
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    self.assertEqual(
                        output_path.read_text(encoding="utf-8").splitlines(),
                        [f"ref={expected_ref}",
                         f"repository={'Lost0rz-Lab' if repo.lower().startswith('lost0rz-lab/') else 'Lost0rz'}/Engineering-Governance",
                         f"sha={sha}"],
                    )
                else:
                    self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                return proc

        prefix = "Lost0rz/Engineering-Governance/.github/workflows/ci-router-reusable.yml"
        run_case(f"{prefix}@refs/tags/v0.11.1", expected_ref="v0.11.1")
        lower_prefix = "lost0rz/engineering-governance/.github/workflows/ci-router-reusable.yml"
        run_case(
            f"{lower_prefix}@refs/tags/v0.11.1",
            expected_ref="v0.11.1",
            repo="lost0rz/engineering-governance",
        )
        run_case(f"{prefix}@v0.11.1", expected_ref="v0.11.1")
        run_case(f"{prefix}@{workflow_sha}", expected_ref=workflow_sha)
        new_repo = "Lost0rz-Lab/Engineering-Governance"
        new_prefix = f"{new_repo}/{workflow_path}"
        for ref in ("refs/tags/v0.11.2", "v0.11.2", workflow_sha):
            run_case(f"{new_prefix}@{ref}", repo=new_repo,
                     expected_ref=ref.removeprefix("refs/tags/"))
        run_case(f"{new_prefix.lower()}@v0.11.2",
                 repo=new_repo.lower(), expected_ref="v0.11.2")
        # Independently allowed identities must still match each other.
        run_case(f"{prefix}@v0.11.2", repo=new_repo)
        run_case(f"{new_prefix}@v0.11.2", repo=workflow_repo)
        for bad_repo in ("Lost0rz-Lab-evil/Engineering-Governance",
                         "Lost0rz-Lab/Engineering-Governance-copy",
                         "evil/Engineering-Governance"):
            run_case(f"{bad_repo}/{workflow_path}@v0.11.2", repo=bad_repo)
        for ref in ("refs/heads/main", "refs/pull/1/merge", "refs/tags/latest", "v0.11.2-rc1", "b" * 40):
            run_case(f"{new_prefix}@{ref}", repo=new_repo)
        run_case(f"{new_prefix}@v0.11.2", repo=new_repo, path=".github/workflows/other.yml")

        for ref in (
            f"{prefix}@refs/heads/main",
            f"{prefix}@refs/heads/ci/probe-eg-v0110-reusable",
            f"{prefix}@refs/heads/foo@v0.11.1",
            f"{prefix}@refs/pull/123/merge",
            f"{prefix}@refs/tags/v0.11.1-rc1",
            f"{prefix}@refs/tags/latest",
        ):
            with self.subTest(ref=ref):
                run_case(ref)

        run_case(f"{prefix}@{'b' * 40}")
        run_case(
            "Lost0rz/gift/.github/workflows/ci.yml@refs/tags/v0.11.1",
            repo="Lost0rz/gift",
            path=".github/workflows/ci.yml",
        )
        run_case(
            f"evil/Engineering-Governance/.github/workflows/ci-router-reusable.yml@refs/tags/v0.11.1"
        )
        run_case(
            f"{prefix}@refs/tags/v0.11.1",
            path=".github/workflows/other.yml",
        )
        run_case(
            f"{prefix}@refs/tags/v0.11.1",
            path=".GITHUB/workflows/ci-router-reusable.yml",
        )
        run_case(
            "Lost0rz/Engineering-Governance/.github/workflows/other.yml@refs/tags/v0.11.1"
        )
        run_case(
            "Lost0rz/Engineering-Governance/.GITHUB/workflows/ci-router-reusable.yml@refs/tags/v0.11.1"
        )
        run_case(prefix)

        for invalid_sha in ("", "a" * 39, "A" * 40, "g" * 40):
            with self.subTest(workflow_sha=invalid_sha):
                run_case(f"{prefix}@v0.11.1", sha=invalid_sha)

    def test_control_runner_and_concurrency_in_caller_example(self):
        workflow = (ROOT / ".github/workflows/ci-router-reusable.yml").read_text(encoding="utf-8")
        self.assertIn("      control_runner:\n", workflow)
        self.assertIn("default: '[\"ubuntu-latest\"]'", workflow)
        route = workflow.split("  route:\n", 1)[1].split("\n  execute:\n", 1)[0]
        execute = workflow.split("\n  execute:\n", 1)[1].split("\n  result:\n", 1)[0]
        result = workflow.split("\n  result:\n", 1)[1]
        selected = "runs-on: ${{ fromJSON(inputs.control_runner) }}"
        self.assertIn(selected, route)
        self.assertIn(selected, result)
        self.assertNotIn("runs-on: ubuntu-latest", route)
        self.assertNotIn("runs-on: ubuntu-latest", result)
        self.assertIn("runs-on: ${{ matrix.runner }}", execute)
        caller = (
            ROOT / "skills/ci-governance/assets/examples/ci-caller.example.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("control_runner:", caller)
        self.assertIn("head.repo.full_name != github.repository", caller)
        self.assertIn("self-hosted", caller)
        self.assertIn("concurrency:", caller)
        self.assertIn("cancel-in-progress:", caller)

    def test_executor_checkout_has_pr_base_parent_without_credentials(self):
        workflow = (ROOT / ".github/workflows/ci-router-reusable.yml").read_text(encoding="utf-8")
        route = workflow.split("  route:\n", 1)[1].split("\n  execute:\n", 1)[0]
        execute = workflow.split("\n  execute:\n", 1)[1].split("\n  result:\n", 1)[0]
        self.assertIn("fetch-depth: 0", route)
        self.assertIn("filter: blob:none", route)
        self.assertIn("persist-credentials: false", route)
        self.assertIn("fetch-depth: 2", execute)
        self.assertIn("persist-credentials: false", execute)
        self.assertNotIn("fetch-depth: 0", execute)

    def test_manual_checks_keep_explicit_scope_and_native_static_gate(self):
        workflow = (ROOT / ".github/workflows/governance-contract-checks.yml").read_text(encoding="utf-8")
        manual = workflow.split("\n  contracts:\n", 1)[1].split("\n  native-v2:\n", 1)[0]
        self.assertIn("if: inputs.validation_scope != 'none'", manual)
        self.assertIn("python3 -I -B scripts/ci-v2-self-check.py", manual)
        self.assertIn("if: inputs.validation_scope == 'full'", manual)
        self.assertIn("python3 -B -m unittest discover -s tests -p 'test_*.py' -v", manual)
        self.assertIn("test_workflow_contracts.py|test_ci_router.py|test_plugin_packaging.py) ;;", manual)
        self.assertIn("SELECTED_CHECKS_ONLY", manual)
        self.assertNotIn("trusted-ci-router.py", manual)
        self.assertNotIn("check-catalog", manual)
        guard = manual.split("      - name: Validate explicit manual scope", 1)[1]
        guard = guard.split("        run: |\n", 1)[1].split("      - name:", 1)[0]
        script = "\n".join(line[10:] for line in guard.splitlines())
        for scope in ("focused", "affected", "full", "none", "", "invalid"):
            proc = subprocess.run(["bash", "-c", script],
                                  env=dict(os.environ, MANUAL_SCOPE=scope),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode == 0, scope in ("focused", "affected", "full", "none"))

    def test_ci_draft_is_skipped_and_manual_scope_available(self):
        workflow = (ROOT / ".github/workflows/governance-contract-checks.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.pull_request.draft == false", workflow)
        self.assertIn("concurrency:", workflow)
        for flag in ("validation_scope", "focused_suite", "package_preview"):
            self.assertIn(flag, workflow)
        self.assertIn("workflow_dispatch", workflow)
        self.assertIn("pull_request", workflow)
        self.assertIn("contents: read", workflow)

    def test_portable_skill_path_and_hydrated_reusable_workflow_contracts(self):
        ci_skill = (ROOT / "skills/ci-governance/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("<SKILL_DIR>/scripts/ci-router.py", ci_skill)
        example = json.loads(
            (ROOT / "skills/ci-governance/assets/examples/ci-capabilities.example.json").read_text(encoding="utf-8")
        )
        ci.validate(example)
        serialized = json.dumps(example)
        self.assertIn("exclude_paths", serialized)
        self.assertIn("supersedes", serialized)

        reusable = (ROOT / ".github/workflows/ci-router-reusable.yml").read_text(encoding="utf-8")
        self.assertIn("cat-file --batch", reusable)
        self.assertIn("Hydrate base catalog and Python diff blobs", reusable)
        self.assertIn("Changed paths (", reusable)
        self.assertNotIn("persist-credentials: true", reusable)

        review_doc = (ROOT / "skills/ui-design/references/design-review.md").read_text(encoding="utf-8")
        self.assertIn("BLOCKED", review_doc)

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


if __name__ == "__main__":
    unittest.main()
