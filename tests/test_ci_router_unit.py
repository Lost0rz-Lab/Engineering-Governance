try:
    from tests.ci_router_test_helpers import *
except ImportError:
    from ci_router_test_helpers import *


class ImportOnlyRoutingTests(unittest.TestCase):
    def test_only_module_import_targets_may_change(self):
        old = b"from old.connection import connect\n\ndef use():\n    return connect()\n"
        new = b"from new.shared import connect\n\ndef use():\n    return connect()\n"
        self.assertTrue(ci._import_only_python(old, new))
        self.assertFalse(ci._import_only_python(old, old))
        self.assertFalse(ci._import_only_python(old, new.replace(b"connect()", b"connect(1)")))
        self.assertFalse(ci._import_only_python(old, new.replace(b"import connect", b"import open")))
        self.assertFalse(ci._import_only_python(old, b"from new.shared import *\n\ndef use():\n    return connect()\n"))
        self.assertFalse(ci._import_only_python(
            b"from __future__ import annotations\nx=1\n",
            b"from __future__ import division\nx=1\n"))
        self.assertTrue(ci._import_only_python(
            b"import old.lib as client\nvalue=client.run()\n",
            b"import new.lib as client\nvalue=client.run()\n"))
        self.assertFalse(ci._import_only_python(
            b"import old.lib\nvalue=1\n",
            b"import new.lib\nvalue=1\n"))
        self.assertFalse(ci._import_only_python(b"x=1\n", b"x=2\n"))
        self.assertFalse(ci._import_only_python(b"from old import x\n", b"def bad(:\n"))
        self.assertFalse(ci._import_only_python(
            b"from old.gateway import api\nvalue = api.load()\n",
            b"value = api.load()\nfrom new.gateway import api\n"))
        self.assertFalse(ci._import_only_python(
            b"from old.one import a\nfrom old.two import b\n",
            b"from new.two import b\nfrom new.one import a\n"))
        self.assertFalse(ci._import_only_python(
            b"from .old import api\n", b"from ..new import api\n"))
        self.assertFalse(ci._import_only_python(
            b"from a import x\nfrom b import x\nprint(x)\n",
            b"from b import x\nfrom a import x\nprint(x)\n"))
        self.assertTrue(ci._import_only_python(
            b"from .old import api\n", b"from .new import api\n"))

    def test_import_only_evidence_is_from_git_not_user_assertion(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", d, *args], stderr=subprocess.DEVNULL).decode().strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            directory = root / "backend/shared"
            directory.mkdir(parents=True)
            path = directory / "connection.py"
            before = "from old.adapter import connection\n\ndef connect():\n    return connection()\n"
            after = before.replace("old.adapter", "new.adapter")
            path.write_text(before)
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            path.write_text(after)
            git("add", "-A")
            git("commit", "-qm", "import path")
            head = git("rev-parse", "HEAD")
            matched = ci.python_import_only_paths(root, base, head)
            self.assertEqual(matched, ["backend/shared/connection.py"])
            path.write_text(after.replace("connection()", "connection(1)"))
            self.assertEqual(ci.python_import_only_paths(root, base, head), matched)
            self.assertEqual(ci.python_import_only_paths(root, base, head, True), [])
            git("add", "-A")
            git("commit", "-qm", "behavioral")
            final = git("rev-parse", "HEAD")
            self.assertEqual(ci.python_import_only_paths(root, base, final), [])
            git("mv", "backend/shared/connection.py", "backend/shared/renamed.py")
            git("commit", "-qm", "rename")
            renamed = git("rev-parse", "HEAD")
            self.assertEqual(ci.python_import_only_paths(root, final, renamed), [])


    def test_read_only_import_evidence_cli_is_git_derived(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "ci"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "ci@example.invalid"],
                           cwd=root, check=True)
            code = root / "backend/shared/dependency.py"
            code.parent.mkdir(parents=True)
            code.write_text("from old.gateway import api\nvalue = api.load()\n",
                            encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True)
            base = subprocess.check_output(["git", "rev-parse", "HEAD"],
                                           cwd=root, text=True).strip()
            code.write_text("from new.gateway import api\nvalue = api.load()\n",
                            encoding="utf-8")
            subprocess.run(["git", "commit", "-qam", "import"], cwd=root, check=True)
            head = subprocess.check_output(["git", "rev-parse", "HEAD"],
                                           cwd=root, text=True).strip()
            script = ROOT / "skills/ci-governance/scripts/ci-router.py"
            result = subprocess.run(
                [sys.executable, str(script), "import-only", "--repo-root", str(root),
                 "--base", base, "--head", head],
                capture_output=True, text=True, check=True,
            )
            evidence = json.loads(result.stdout)
            self.assertEqual(evidence["import_only_paths"],
                             ["backend/shared/dependency.py"])
            self.assertEqual(evidence["changed_paths"],
                             ["backend/shared/dependency.py"])
            rejected = subprocess.run(
                [sys.executable, str(script), "import-only", "--repo-root", str(root),
                 "--base", base, "--head", head, "--worktree"],
                capture_output=True, text=True,
            )
            self.assertEqual(rejected.returncode, 2)
            self.assertIn("IMPORT_ONLY_EVIDENCE_READ_ONLY", rejected.stderr)

class SharedRouterPrimitivesTests(unittest.TestCase):
    def test_glob_reuses_compilation_without_caching_path_decisions(self):
        ci._compile_glob.cache_clear()
        try:
            self.assertTrue(ci.match("src/**/a?.py", "src/a1.py"))
            self.assertTrue(ci.match("src/**/a?.py", "src/deep/a2.py"))
            self.assertFalse(ci.match("src/**/a?.py", "other/a3.py"))
            self.assertFalse(ci.match("src/**/a?.py", "src/abc.py"))
            info = ci._compile_glob.cache_info()
            self.assertEqual((info.misses, info.hits, info.currsize), (1, 3, 1))
            self.assertEqual(info.maxsize, 4096)
            for pattern in ("../src/**", "src/[ab].py", [], None):
                with self.assertRaisesRegex(ci.RouteError, "UNSUPPORTED_GLOB"):
                    ci.match(pattern, "src/a1.py")
        finally:
            ci._compile_glob.cache_clear()

    def test_glob_is_anchored_and_not_cross_directory_single_star(self):
        self.assertTrue(ci.match("apps/web/**", "apps/web/src/index.ts"))
        self.assertFalse(ci.match("apps/web/*.ts", "apps/web/src/index.ts"))
        self.assertFalse(ci.match("apps/web/**", "other/apps/web/index.ts"))
        with self.assertRaises(ci.RouteError):
            ci.match("../source/**", "source/index.py")

    def test_real_unicode_paths_and_controls(self):
        self.assertTrue(ci.safe_path("docs/产品设计.md"))
        self.assertTrue(ci.safe_path("src/étude.py"))
        self.assertFalse(ci.safe_path("src/../secret.py"))
        self.assertFalse(ci.safe_path("docs/name\\ncontrol.md"))
        self.assertFalse(ci.safe_path(".git/config"))
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", d, *args], stderr=subprocess.DEVNULL).decode().strip()
            git("init", "-q")
            git("config", "user.name", "tests")
            git("config", "user.email", "tests@example.invalid")
            (repo / "docs").mkdir()
            (repo / "docs/产品设计.md").write_text("one")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            (repo / "docs/产品设计.md").write_text("two")
            git("add", "-A")
            git("commit", "-qm", "head")
            self.assertIn("docs/产品设计.md", ci.changes(repo, base, git("rev-parse", "HEAD")))

    def test_renamed_path_preserves_original_test_scope(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", d, *args], stderr=subprocess.DEVNULL).decode().strip()
            git("init", "-q")
            git("config", "user.name", "tests")
            git("config", "user.email", "tests@example.invalid")
            (repo / "apps/web").mkdir(parents=True)
            (repo / "apps/web/old.ts").write_text("const a=1;\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            before = git("rev-parse", "HEAD")
            (repo / "apps/web/old.ts").rename(repo / "apps/web/new.ts")
            git("add", "-A")
            git("commit", "-qm", "rename")
            changed = ci.changes(repo, before, git("rev-parse", "HEAD"))
            self.assertIn("apps/web/old.ts", changed)
            self.assertIn("apps/web/new.ts", changed)

    def test_local_worktree_staged_unstaged_untracked(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", d, *args], stderr=subprocess.DEVNULL).decode().strip()
            git("init", "-q")
            git("config", "user.name", "tests")
            git("config", "user.email", "tests@example.invalid")
            (repo / "apps/web").mkdir(parents=True)
            (repo / "apps/web/p.ts").write_text("old")
            git("add", "-A")
            git("commit", "-qm", "base")
            head = git("rev-parse", "HEAD")
            (repo / "apps/web/p.ts").write_text("new")
            (repo / "backend").mkdir()
            (repo / "backend/fix.py").write_text("print(1)")
            git("add", "backend/fix.py")
            (repo / "docs").mkdir()
            (repo / "docs/产品设计.md").write_text("untracked")
            self.assertEqual(ci.changes(repo, head, head), [])
            actual = ci.changes(repo, head, head, include_worktree=True)
            self.assertEqual(actual, ["apps/web/p.ts", "backend/fix.py", "docs/产品设计.md"])
            with self.assertRaises(ci.RouteError):
                ci.changes(repo, "a"*40, head, include_worktree=True)

    def test_untracked_symlink_is_nonregular(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", d, *args], stderr=subprocess.DEVNULL).decode().strip()
            git("init", "-q")
            git("config", "user.name", "tests")
            git("config", "user.email", "tests@example.invalid")
            (repo / "README.md").write_text("original")
            git("add", "-A")
            git("commit", "-qm", "base")
            head = git("rev-parse", "HEAD")
            (repo / "docs").mkdir()
            (repo / "docs/guide.md").symlink_to("missing.md")
            self.assertEqual(ci.nonregular_changes(repo, head, head, True),
                             ["docs/guide.md"])

    def test_nonregular_doc_symlink_requires_test_coverage(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", d, *args], stderr=subprocess.DEVNULL).decode().strip()
            git("init", "-q")
            git("config", "user.name", "tests")
            git("config", "user.email", "tests@example.invalid")
            (repo / "docs").mkdir()
            doc = repo / "docs/guide.md"
            doc.write_text("normal text")
            git("add", "-A")
            git("commit", "-qm", "normal")
            before = git("rev-parse", "HEAD")
            doc.unlink()
            doc.symlink_to("other.md")
            git("add", "-A")
            git("commit", "-qm", "symlink")
            after = git("rev-parse", "HEAD")
            changed = ci.changes(repo, before, after)
            special = ci.nonregular_changes(repo, before, after)
            self.assertEqual(changed, ["docs/guide.md"])
            self.assertEqual(special, ["docs/guide.md"])
            cfg = DualModePreviewTests.lightweight_catalog()
            p = ci.classification_preview(cfg, changed, before, after, "digest",
                                          nonregular_paths=special)
            self.assertEqual(p["changes"][0]["kind"], "UNKNOWN")
            self.assertTrue(p["changes"][0]["nonregular"])

    def test_discovery_reads_tracked_files_not_dependency_caches(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", d, *args], stderr=subprocess.DEVNULL).decode().strip()
            git("init", "-q")
            (repo / "Package.swift").write_text("// tracked swift manifest")
            (repo / "node_modules").mkdir()
            (repo / "node_modules/package.json").write_text("{}")
            git("add", "Package.swift")
            self.assertEqual(ci.discover(repo)["detected"], ["Swift"])

    def test_worktree_net_zero_revert_reports_no_false_changes(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", d, *args], stderr=subprocess.DEVNULL
                ).decode().strip()

            git("init", "-q")
            git("config", "user.name", "tests")
            git("config", "user.email", "tests@example.invalid")
            (repo / "backend").mkdir()
            f = repo / "backend/mod.py"
            f.write_text("from old.a import x\n\ndef run():\n    return x()\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")

            f.write_text("from new.a import x\n\ndef run():\n    return x() + 1\n")
            git("add", "-A")
            git("commit", "-qm", "branch commit")
            head = git("rev-parse", "HEAD")

            # Revert file in working tree back to base content.
            f.write_text("from old.a import x\n\ndef run():\n    return x()\n")
            self.assertEqual(ci.changes(repo, base, head, include_worktree=True), [])
            self.assertEqual(ci.python_import_only_paths(repo, base, head, include_worktree=True), [])

    def test_discover_detects_multiple_languages_manifests_and_workflows(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", d, *args], stderr=subprocess.DEVNULL
                ).decode().strip()

            git("init", "-q")
            (repo / "Cargo.toml").write_text("[package]\nname='x'\n")
            (repo / "go.mod").write_text("module example.com/x\n")
            (repo / ".github/workflows").mkdir(parents=True)
            (repo / ".github/workflows/ci.yml").write_text("name: ci\n")
            git("add", "-A")
            info = ci.discover(repo)
            self.assertEqual(info["detected"], ["Go", "Rust"])
            self.assertEqual(info["manifests"], ["Cargo.toml", "go.mod"])
            self.assertEqual(info["workflows"], [".github/workflows/ci.yml"])

    def test_duplicate_id_commands_and_path_escape_are_rejected(self):
        cfg = AcceptedPlanTests.cfg()
        cfg["tests"][1]["id"] = cfg["tests"][0]["id"]
        with self.assertRaises(ci.RouteError):
            ci.validate_preview_catalog(cfg)
        cfg = AcceptedPlanTests.cfg()
        cfg["tests"][0]["command"] = ["bash", "-c", "hello\nhack"]
        with self.assertRaises(ci.RouteError):
            ci.validate_preview_catalog(cfg)
        cfg = AcceptedPlanTests.cfg()
        cfg["tests"][0]["cwd"] = "../elsewhere"
        with self.assertRaises(ci.RouteError):
            ci.validate_preview_catalog(cfg)

    def test_github_hosted_fork_runner_versions_are_recognized(self):
        for label in ("ubuntu-latest", "ubuntu-24.04", "ubuntu-24.04-arm",
                      "macos-15", "macos-15-intel", "windows-2025"):
            with self.subTest(label=label):
                cfg = AcceptedPlanTests.cfg()
                cfg["tests"][1]["runner"] = [label]
                cfg["tests"][1]["fork_safe"] = True
                ci.validate_preview_catalog(cfg)

    def test_symlink_cwd_escape_is_rejected_locally_and_in_ci_script(self):
        import sys
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            repo = base / "project"
            repo.mkdir()
            outside = base / "outside"
            outside.mkdir()
            (repo / "alias").symlink_to(outside, target_is_directory=True)
            cfg = {"contract": "EG_CI_CAPABILITIES_V1", "tests": [{
                "id": "probe", "tier": "V1", "runner": ["ubuntu-latest"],
                "paths": ["sample.py"], "cwd": "alias",
                "command": [sys.executable, "-c", "print('should not run')"]}]}
            import threading
            result = ci._run_single_lane(1, 1, cfg["tests"][0], repo.resolve(), False,
                                         threading.Lock())
            self.assertEqual(result["exit_code"], 2)
            self.assertEqual(result["outcome"], "CWD_OUTSIDE_WORKSPACE")

class DualModePreviewTests(unittest.TestCase):
    @staticmethod
    def domain_catalog():
        return {"contract": ci.PREVIEW_CONTRACT, "mode": "domain",
                "documentation_paths": ["docs/**"],
                "classification": {"GOVERNANCE_CONTRACT": ["docs/CI_CONTRACT.md"],
                                   "SECURITY": ["src/auth.py"]},
                "domains": [{"id": "rfq", "paths": ["src/rfq/**"],
                             "public_contracts": ["api/rfq.json"]},
                            {"id": "publication", "paths": ["src/publication/**"]}],
                "tests": [{"id": "rfq-unit", "tier": "V1", "scope": "module",
                           "domains": ["rfq"], "paths": ["src/rfq/**"],
                           "runner": ["ubuntu-latest"], "command": ["true"]},
                          {"id": "full", "tier": "V3", "scope": "full",
                           "runner": ["ubuntu-latest"], "command": ["true"]}]}

    @staticmethod
    def lightweight_catalog():
        return {"contract": ci.PREVIEW_CONTRACT, "mode": "lightweight",
                "adapter": "swift-xcode", "adapter_options": {"project": "App.xcodeproj",
                                                              "scheme": "App",
                                                              "test_target": "AppTests"},
                "documentation_paths": ["docs/**"]}

    def test_preview_validates_both_modes_and_rejects_legacy(self):
        for cfg in (self.domain_catalog(), self.lightweight_catalog()):
            self.assertEqual(ci.validate_preview_catalog(cfg), cfg)
        with self.assertRaisesRegex(ci.RouteError, "INVALID_CAPABILITIES_CONTRACT"):
            ci.validate_preview_catalog(catalog())

    def test_domain_classification_is_evidence_not_selection(self):
        cfg = self.domain_catalog()
        paths = ["docs/plan.md", "docs/CI_CONTRACT.md", "docs/OTHER_SCHEMA.md",
                 "docs/link.md", "docs/code.py", "api/rfq.json", "src/rfq/service.py",
                 "src/publication/writer.py", "src/auth.py", "AGENTS.md",
                 "skills/foo/SKILL.md", "package-lock.json", ".github/workflows/ci.yml",
                 "tests/test_rfq.py", "unknown.bin"]
        out = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest",
                                        nonregular_paths=["docs/link.md"],
                                        removed_paths=["src/publication/writer.py"])
        by = {x["path"]: x for x in out["changes"]}
        expected = {"docs/plan.md": "DOCUMENTATION", "docs/CI_CONTRACT.md": "GOVERNANCE_CONTRACT",
                    "docs/OTHER_SCHEMA.md": "UNKNOWN", "docs/link.md": "UNKNOWN",
                    "docs/code.py": "IMPLEMENTATION", "api/rfq.json": "PUBLIC_CONTRACT",
                    "src/rfq/service.py": "IMPLEMENTATION", "src/auth.py": "SECURITY",
                    "AGENTS.md": "GOVERNANCE_CONTRACT", "skills/foo/SKILL.md": "GOVERNANCE_CONTRACT",
                    "package-lock.json": "DEPENDENCY", ".github/workflows/ci.yml": "CI_CONFIG",
                    "tests/test_rfq.py": "TEST_ONLY", "unknown.bin": "UNKNOWN"}
        for path, kind in expected.items():
            self.assertEqual(by[path]["kind"], kind, path)
        self.assertEqual(by["api/rfq.json"]["domain_candidates"], ["rfq"])
        self.assertEqual(by["src/rfq/service.py"]["domain_candidates"], ["rfq"])
        self.assertEqual(by["src/rfq/service.py"]["ownership_status"], "SINGLE_CANDIDATE")
        cfg["domains"][1]["paths"].append("src/rfq/**")
        overlap = ci.classify_preview_path(cfg, "src/rfq/service.py")
        self.assertEqual(overlap["domain_candidates"], ["publication", "rfq"])
        self.assertEqual(overlap["ownership_status"], "AMBIGUOUS")
        self.assertTrue(by["src/publication/writer.py"]["removed"])
        self.assertFalse(out["execution_allowed"])
        self.assertTrue(out["review_required"])
        self.assertEqual(out["test_status"], "NOT_RUN")
        self.assertNotIn("matrix", out)
        self.assertNotIn("selected_test_ids", out)
        self.assertNotIn("command", json.dumps(out))

    def test_lightweight_classification(self):
        cfg = self.lightweight_catalog()
        self.assertEqual(ci.classify_preview_path(cfg, "README.md")["kind"], "DOCUMENTATION")
        self.assertEqual(ci.classify_preview_path(cfg, "AppTests/WindowTests.swift")["kind"], "TEST_ONLY")
        self.assertEqual(ci.classify_preview_path(cfg, "App/Window.swift")["kind"], "IMPLEMENTATION")
        self.assertEqual(ci.classify_preview_path(cfg, "App.xcodeproj/project.pbxproj")["kind"], "BUILD_CONFIG")
    def test_v2_malformed_and_conflicting_rules(self):
        for mutate in (
            lambda c: c.update(mode="auto"),
            lambda c: c.update(fallback_tests=["full"]),
            lambda c: c["domains"].append(c["domains"][0]),
            lambda c: c["domains"][0].update(paths=["**"]),
            lambda c: c["tests"][0].update(domains=["missing"]),
            lambda c: c["tests"][0].update(scope="unknown"),
            lambda c: c["tests"][0].update(command="true"),
            lambda c: c["tests"][0].update(tier="V0", requires=["full"]),
            lambda c: c["tests"][0].update(tier="V3", requires=["full"]),
            lambda c: c["tests"][0].update(tier="V3", supersedes=["full"]),
            lambda c: c["tests"][1].update(paths=["src/**"]),
            lambda c: c["tests"][1].update(exclude_paths=["src/**"]),
            lambda c: c["tests"][1].update(include_docs=True),
            lambda c: c["classification"].update(DOCUMENTATION=["docs/**"]),
            lambda c: c["classification"].update(DOCUMENTATION=["src/rfq/service.py"]),
            lambda c: c["tests"][0].update(fork_safe=True, runner=["self-hosted"]),
            lambda c: c.update(documentation_paths=["**"]),
        ):
            cfg = self.domain_catalog()
            mutate(cfg)
            with self.assertRaises(ci.RouteError):
                ci.validate_preview_catalog(cfg)
        for options in ({"root": "../escape"}, {"scheme": "-bad"}, {"command": "true"}):
            cfg = self.lightweight_catalog()
            cfg["adapter_options"] = options
            with self.assertRaises(ci.RouteError):
                ci.validate_preview_catalog(cfg)
        cfg = self.domain_catalog()
        cfg["classification"]["SHARED_RUNTIME"] = ["src/auth.py"]
        result = ci.classify_preview_path(cfg, "src/auth.py")
        self.assertFalse(result["classification_conflict"])
        self.assertEqual(result["kind"], "SHARED_RUNTIME")
        self.assertEqual(result["impact_flags"], ["SECURITY", "SHARED_RUNTIME"])

    def test_preview_real_project_configuration_and_document_types(self):
        cfg = self.domain_catalog()
        cases = {
            "backend/conftest.py": "TEST_INFRASTRUCTURE",
            "backend/ops_api/conftest.py": "TEST_INFRASTRUCTURE",
            "remote-orbit/SelfTests/main.swift": "TEST_ONLY",
            "playwright.config.ts": "TEST_CONFIG",
            "vitest.config.mts": "TEST_CONFIG",
            "apps/web/tsconfig.test.json": "TEST_CONFIG",
            "requirements-asr.txt": "DEPENDENCY",
            "requirements/dev.txt": "DEPENDENCY",
            "apps/web/tsconfig.build.json": "BUILD_CONFIG",
            "docs/STATIC_RELEASE_LOCAL_WORKFLOW.md": "UNKNOWN",
            "docs/PRODUCTION_LAUNCH_READINESS_DECISIONS.md": "UNKNOWN",
            "docs/SCRIPT_FIRST_UNIFIED_BASELINE_20261124.md": "UNKNOWN",
            "docs/diagnostics/ADR-0001-single-diagnostic-authority.md": "UNKNOWN",
            "docs/plan.md": "DOCUMENTATION",
            "docs/superpowers/specs/feature-design.md": "DOCUMENTATION",
            "docs/test_notes.md": "DOCUMENTATION",
            "src/contests/Contest.swift": "IMPLEMENTATION",
            "src/Contests.swift": "IMPLEMENTATION",
            "AppTests/WindowTests.swift": "TEST_ONLY",
            "tests/fixture.txt": "TEST_ONLY",
            "docs/requirements-asr.txt": "DEPENDENCY",
        }
        for path, kind in cases.items():
            with self.subTest(path=path):
                self.assertEqual(ci.classify_preview_path(cfg, path)["kind"], kind)
        cfg["classification"]["DOCUMENTATION"] = ["docs/STATIC_RELEASE_LOCAL_WORKFLOW.md"]
        ci.validate_preview_catalog(cfg)
        path = "docs/STATIC_RELEASE_LOCAL_WORKFLOW.md"
        self.assertEqual(ci.classify_preview_path(cfg, path)["kind"], "DOCUMENTATION")
        for special in ({"executable": True}, {"nonregular": True}):
            result = ci.classify_preview_path(cfg, path, **special)
            self.assertEqual(result["kind"], "UNKNOWN")
        cfg["classification"]["SECURITY"].append(path)
        result = ci.classify_preview_path(cfg, path)
        self.assertEqual(result["kind"], "UNKNOWN")
        self.assertIn("SECURITY", result["impact_flags"])
        self.assertTrue(result["classification_conflict"])

    def test_preview_keeps_security_and_contract_attributes(self):
        cfg = self.domain_catalog()
        path = ".github/workflows/ci.yml"
        cfg["classification"]["SECURITY"].append(path)
        cfg["domains"][0]["public_contracts"].append(path)
        result = ci.classification_preview(cfg, [path], "a"*40, "b"*40, "digest")["changes"][0]
        self.assertEqual(result["kind"], "CI_CONFIG")
        self.assertEqual(result["impact_flags"], ["CI_CONFIG", "PUBLIC_CONTRACT", "SECURITY"])
        self.assertEqual(result["contract_domains"], ["rfq"])
        self.assertEqual(result["owner_candidates"], [])
        self.assertFalse(result["classification_conflict"])
        result = ci.classify_preview_path(cfg, path, nonregular=True)
        self.assertEqual(result["kind"], "UNKNOWN")
        self.assertIn("SECURITY", result["impact_flags"])

    def test_preview_git_executable_evidence_for_rename_and_worktree(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            git("config", "core.filemode", "true")
            (repo / "docs").mkdir()
            old = repo / "docs/old.md"
            old.write_text("# original content\n")
            old.chmod(0o755)
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("mv", "docs/old.md", "docs/new.md")
            new = repo / "docs/new.md"
            new.chmod(0o644)
            git("add", "-A")
            git("commit", "-qm", "rename")
            head = git("rev-parse", "HEAD")
            changed = ci.changes(repo, base, head)
            executable = ci.preview_executable_paths(repo, base, head, changed)
            self.assertIn("docs/old.md", executable)
            self.assertIn("docs/new.md", changed)
            result = ci.classification_preview(self.domain_catalog(), changed, base, head, "digest",
                                                executable_paths=executable,
                                                removed_paths=ci.removed_paths(repo, base, head))
            by = {x["path"]: x for x in result["changes"]}
            self.assertEqual(by["docs/old.md"]["kind"], "UNKNOWN")
            self.assertTrue(by["docs/old.md"]["removed"])
            new.chmod(0o755)
            local = repo / "docs/local.md"
            local.write_text("# local")
            local.chmod(0o755)
            changed = ci.changes(repo, base, head, True)
            self.assertEqual(ci.preview_executable_paths(repo, base, head, changed, True),
                             ["docs/local.md", "docs/new.md", "docs/old.md"])

    def test_cli_preview_never_executes_or_emits_github_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            cfg = self.domain_catalog()
            cfg["tests"][0]["command"] = [sys.executable, "-c", "open('EXECUTED','w').close()"]
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
            (repo / "docs").mkdir()
            (repo / "docs/plan.md").write_text("# old")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            (repo / "docs/plan.md").write_text("# new")
            (repo / "docs/link.md").symlink_to("plan.md")
            git("add", "-A")
            git("commit", "-qm", "head")
            head = git("rev-parse", "HEAD")
            common = ["--repo-root", d, "--base", base, "--head", head]
            def invoke(mode, *extra):
                return subprocess.run([sys.executable, str(SCRIPT), mode, *common, *extra],
                                      capture_output=True, text=True)
            result = invoke("preview")
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["config_ref"], base)
            self.assertEqual(payload["coverage"], "PREVIEW_ONLY")
            self.assertEqual(payload["changes"][0]["kind"], "UNKNOWN")
            self.assertFalse((repo / "EXECUTED").exists())
            git("update-ref", "refs/remotes/origin/main", base)
            git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
            for mode, extra in (("plan", []), ("check-catalog", []),
                                ("run", ["--trusted-ref", "auto"]),
                                ("preview", ["--github-output", str(repo / "output")]),
                                ("preview", ["--output", str(repo / "output")])):
                proc = invoke(mode, *extra)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertFalse((repo / "output").exists())
            for mode in ("base", "head", "file"):
                proc = invoke("preview", "--config-source", mode)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout)["execution_allowed"], False)
            self.assertFalse((repo / "EXECUTED").exists())

class DomainPlanPreviewTests(unittest.TestCase):
    @staticmethod
    def cfg():
        cfg = DualModePreviewTests.domain_catalog()
        cfg["domains"][0]["public_contracts"].append("api/rfq-private-consumers.json")
        cfg["domains"][0]["contract_consumers"] = {"publication": ["api/rfq.json"]}
        cfg["domains"][1]["public_contracts"] = ["api/publication.json"]
        cfg["domains"][1]["contract_consumers"] = {"delivery": ["api/publication.json"]}
        cfg["domains"].append({"id": "delivery", "paths": ["src/delivery/**"]})
        def lane(name, tier, scope, domains, paths, **extra):
            return {"id": name, "tier": tier, "scope": scope, "domains": domains,
                    "paths": paths, "runner": ["ubuntu-latest"], "command": ["true"],
                    "fork_safe": True, **extra}
        cfg["tests"][0]["fork_safe"] = True
        cfg["tests"] += [
            lane("rfq-domain", "V2", "domain", ["rfq"], ["src/rfq/workflow.py", "api/rfq.json", "api/rfq-private-consumers.json"]),
            lane("publication-unit", "V1", "module", ["publication"], ["src/publication/**"]),
            lane("rfq-publication", "V3", "integration", ["rfq", "publication"], ["api/rfq.json"],
                 requires=["rfq-domain"]),
            lane("delivery-contract", "V2", "integration", ["publication", "delivery"],
                 ["api/publication.json"]),
            lane("ci-static", "V0", "affected", [], [".github/**"]),
            lane("doc-check", "V0", "affected", [], ["README.md"], include_docs=True),
            lane("manual-lane", "V1", "focused", ["rfq"], ["src/rfq/**"]),
        ]
        return cfg

    def plan(self, paths, cfg=None, **kw):
        cfg = cfg or self.cfg()
        records = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest")
        return ci.domain_plan_preview(cfg, records, **kw)

    @staticmethod
    def ids(p):
        return [x["id"] for x in p["selected"]]

    def test_local_change_and_document_change_exclude_unrelated_lanes(self):
        p = self.plan(["src/rfq/service.py"])
        self.assertEqual(self.ids(p), ["rfq-unit"])
        self.assertEqual(p["mapping_issues"], [])
        self.assertEqual(p["effective_level"], "V1")
        self.assertEqual(self.ids(self.plan(["src/rfq/workflow.py"])), ["rfq-unit", "rfq-domain"])
        p = self.plan(["docs/plan.md", "README.md"])
        self.assertEqual(self.ids(p), ["doc-check"])
        self.assertEqual(p["mapping_issues"], [])
        self.assertEqual(self.ids(self.plan([".github/workflows/ci.yml"])), ["ci-static"])
        cfg = self.cfg()
        cfg["documentation_paths"].append("src/rfq/docs/**")
        cfg["tests"][0]["include_docs"] = True
        cfg["tests"][1]["include_docs"] = False
        cfg["tests"][2]["paths"].append("src/rfq/docs/**")
        cfg["tests"][2]["include_docs"] = True
        p = self.plan(["src/rfq/docs/plan.md"], cfg)
        self.assertEqual(self.ids(p), [])
        self.assertEqual(p["mapping_issues"], [])

    def test_contract_expansion_one_hop_and_stage_level(self):
        p = self.plan(["api/rfq.json"])
        self.assertEqual(self.ids(p), ["rfq-domain", "rfq-publication"])
        self.assertEqual(p["path_impacts"][0]["consumer_domains"], ["publication"])
        self.assertEqual(p["mapping_issues"], [])
        self.assertEqual(p["effective_level"], "V3")
        self.assertNotIn("delivery-contract", self.ids(p))
        unrelated_contract = self.plan(["api/rfq-private-consumers.json"])
        self.assertEqual(self.ids(unrelated_contract), ["rfq-domain"])
        self.assertEqual(unrelated_contract["path_impacts"][0]["consumer_domains"], [])
        self.assertEqual(unrelated_contract["mapping_issues"], [])
        p = self.plan(["api/rfq.json"], stage="milestone")
        self.assertEqual(self.ids(p), ["rfq-domain"])
        self.assertIn({"code": "PATH_LEVEL_COVERAGE_MISSING", "path": "api/rfq.json",
                       "domain": "publication", "minimum_level": "V2"}, p["mapping_issues"])
        p = self.plan(["api/rfq.json"], stage="release")
        self.assertEqual(self.ids(p), ["rfq-domain", "rfq-publication"])
        self.assertNotIn("full", self.ids(p))

    def test_v2_validation_is_native_and_preserves_safety(self):
        cfg = self.cfg()
        self.assertFalse(hasattr(ci, "validate"))
        self.assertEqual(ci.validate_preview_catalog(cfg), cfg)
        self.assertEqual(self.ids(self.plan(["api/rfq.json"], cfg)),
                         ["rfq-domain", "rfq-publication"])
        invalid = self.cfg()
        lane = next(x for x in invalid["tests"] if x["id"] == "rfq-domain")
        lane["runner"] = ["self-hosted"]
        with self.assertRaisesRegex(ci.RouteError, "FORK_SAFE_REQUIRES_GITHUB_HOSTED_RUNNER"):
            ci.validate_preview_catalog(invalid)
        invalid = self.cfg()
        lane = next(x for x in invalid["tests"] if x["id"] == "ci-static")
        lane["requires"] = ["rfq-unit"]
        with self.assertRaisesRegex(ci.RouteError, "V2_TIER_ORDER"):
            ci.validate_preview_catalog(invalid)

    def test_contract_edges_are_matched_once_per_path_across_integration_lanes(self):
        from unittest.mock import patch
        cfg = self.cfg()
        # Use a distinct consumer glob, not shared by any lane filter.
        pattern = "api/rf*.json"
        cfg["domains"][0]["contract_consumers"]["publication"] = [pattern]
        cfg["domains"][0]["public_contracts"].append(pattern)
        original = next(x for x in cfg["tests"] if x["id"] == "rfq-publication")
        original["integration_trigger"] = "contract_impact"
        cfg["tests"].append({**original, "id": "rfq-publication-second"})
        records = ci.classification_preview(cfg, ["api/rfq.json"], "a"*40, "b"*40, "digest")
        with patch.object(ci, "match", wraps=ci.match) as calls:
            plan = ci.domain_plan_preview(cfg, records)
        self.assertEqual(self.ids(plan), ["rfq-domain", "rfq-publication", "rfq-publication-second"])
        self.assertEqual(plan["path_impacts"][0]["consumer_domains"], ["publication"])
        self.assertEqual(plan["mapping_issues"], [])
        self.assertEqual(sum(call.args == (pattern, "api/rfq.json")
                             for call in calls.call_args_list), 1)

    def test_multi_domain_integration_requires_lane_matched_evidence(self):
        cfg = self.cfg()
        integration = next(x for x in cfg["tests"] if x["id"] == "rfq-publication")
        integration["paths"] += ["src/rfq/workflow.py", "src/publication/writer.py"]
        self.assertEqual(self.ids(self.plan(["src/rfq/workflow.py"], cfg)),
                         ["rfq-unit", "rfq-domain"])
        self.assertNotIn("rfq-publication",
                         self.ids(self.plan(["src/rfq/workflow.py", "src/publication/other.py"], cfg)))
        p = self.plan(["src/rfq/workflow.py", "src/publication/writer.py"], cfg)
        self.assertIn("rfq-publication", self.ids(p))
        lane = next(x for x in p["selected"] if x["id"] == "rfq-publication")
        self.assertEqual(lane["reasons"],
                         [{"reason": "integration_path", "path": "src/publication/writer.py",
                           "domains": ["publication"]},
                          {"reason": "integration_path", "path": "src/rfq/workflow.py",
                           "domains": ["rfq"]}])
        self.assertNotIn("delivery-contract", self.ids(p))
        self.assertEqual(p["mapping_issues"], [])

    def test_unmapped_conflict_and_minimum_level_are_diagnostics(self):
        p = self.plan(["rogue.py", "unknown.bin"])
        self.assertEqual(self.ids(p), [])
        self.assertEqual({i["code"] for i in p["mapping_issues"]}, {"UNRESOLVED_CHANGE"})
        cfg = self.cfg()
        cfg["domains"][1]["paths"].append("src/rfq/**")
        p = self.plan(["src/rfq/service.py"], cfg)
        self.assertEqual(self.ids(p), [])
        self.assertEqual(p["mapping_issues"][0]["code"], "UNRESOLVED_CHANGE")
        cfg = self.cfg()
        cfg["classification"]["SECURITY"].append("src/rfq/service.py")
        p = self.plan(["src/rfq/service.py"], cfg)
        self.assertEqual(self.ids(p), ["rfq-unit"])
        self.assertEqual(p["mapping_issues"][0]["minimum_level"], "V2")
        cfg = self.cfg()
        cfg["tests"][0]["exclude_paths"] = ["src/rfq/service.py"]
        self.assertEqual(self.plan(["src/rfq/service.py"], cfg)["mapping_issues"][0]["code"],
                         "PATH_LEVEL_COVERAGE_MISSING")

    def test_fork_and_stage_block_prerequisite_and_dependent(self):
        cfg = self.cfg()
        rfq_domain = next(x for x in cfg["tests"] if x["id"] == "rfq-domain")
        rfq_domain["fork_safe"] = False
        p = self.plan(["api/rfq.json"], cfg, source_trust="fork")
        self.assertEqual(self.ids(p), [])
        self.assertIn({"code": "FORK_UNSAFE", "lane": "rfq-domain"}, p["mapping_issues"])
        self.assertIn({"code": "PREREQUISITE_BLOCKED", "lane": "rfq-publication"}, p["mapping_issues"])
        rfq_domain["fork_safe"] = True
        rfq_domain["stages"] = ["release"]
        p = self.plan(["api/rfq.json"], cfg)
        self.assertEqual(self.ids(p), [])
        self.assertIn({"code": "LANE_STAGE_INELIGIBLE", "lane": "rfq-domain"}, p["mapping_issues"])

    def test_manual_scope_full_explicit_and_deferred(self):
        self.assertEqual(self.ids(self.plan([], scope="domain", domain="rfq")), ["rfq-unit", "rfq-domain"])
        self.assertEqual(self.ids(self.plan([], scope="focused", focused="manual-lane")), ["manual-lane"])
        with self.assertRaisesRegex(ci.RouteError, "FULL_SCOPE_REQUIRES_EXPLICIT_FULL"):
            self.plan([], scope="focused", focused="full")
        self.assertIn("full", self.ids(self.plan([], scope="full")))
        self.assertEqual(self.ids(self.plan(["src/rfq/service.py"], stage="draft", scope="full")), [])
        self.assertEqual(self.ids(self.plan(["src/rfq/service.py"], stage="none")), [])
        p = self.plan(["src/rfq/service.py"])
        self.assertFalse(p["execution_allowed"])
        self.assertTrue(p["review_required"])
        self.assertEqual(p["test_status"], "NOT_RUN")
        self.assertFalse(p["full_suite_claim"])
        self.assertNotIn("matrix", p)
        self.assertNotIn("script", p)
        self.assertNotIn("command", json.dumps(p))

    def test_invalid_consumer_declarations_and_scope(self):
        for value in ({"missing": ["api/rfq.json"]}, {"rfq": ["api/rfq.json"]},
                      {"publication": ["api/missing.json"]},
                      {"publication": ["api/rfq.json", "api/rfq.json"]},
                      {"publication": []}, ["publication"], "publication"):
            cfg = self.cfg()
            cfg["domains"][0]["contract_consumers"] = value
            with self.assertRaises(ci.RouteError):
                ci.validate_preview_catalog(cfg)
        with self.assertRaises(ci.RouteError):
            self.plan([], scope="domain", domain="unknown")
        with self.assertRaises(ci.RouteError):
            self.plan([], stage="focused")


    def test_json_report_all_scopes_and_stages(self):
        for stage in ("draft", "none", "milestone", "ready", "release"):
            for scope, extra in (("affected", {}), ("domain", {"domain": "rfq"}),
                                 ("focused", {"focused": "rfq-unit"}), ("full", {})):
                for paths in ([], ["README.md"], ["src/rfq/service.py"], ["api/rfq.json"],
                              ["rogue.py"], ["src/rfq/service.py", "src/publication/writer.py"]):
                    with self.subTest(stage=stage, scope=scope, paths=paths):
                        p = self.plan(paths, stage=stage, scope=scope, **extra)
                        self.assertEqual(json.loads(json.dumps(p)), p)
                        for item in p["path_impacts"]:
                            self.assertIs(type(item["unresolved"]), bool)
                            self.assertIs(type(item["documentation_candidate"]), bool)

    def test_explicit_integration_trigger_strategies(self):
        cfg = self.cfg()
        lane = next(x for x in cfg["tests"] if x["id"] == "rfq-publication")
        lane["paths"] += ["src/rfq/workflow.py", "src/publication/writer.py",
                          "api/rfq-private-consumers.json"]
        for trigger, local, boundary, joint, private in (
            ("all_affected", False, True, True, False),
            ("any_affected", True, True, True, True),
            ("contract_impact", False, True, False, False),
        ):
            lane["integration_trigger"] = trigger
            for paths, expect in ((["src/rfq/workflow.py"], local),
                                  (["api/rfq.json"], boundary),
                                  (["src/rfq/workflow.py", "src/publication/writer.py"], joint),
                                  (["api/rfq-private-consumers.json"], private)):
                p = self.plan(paths, cfg)
                self.assertEqual("rfq-publication" in self.ids(p), expect, (trigger, paths))
                self.assertNotIn("delivery-contract", self.ids(p))
                self.assertNotIn("full", self.ids(p))
            self.assertNotIn("rfq-publication", self.ids(self.plan(["src/rfq/service.py"], cfg)))
        lane["integration_trigger"] = "invalid"
        with self.assertRaises(ci.RouteError):
            ci.validate_preview_catalog(cfg)
        lane["integration_trigger"] = "any_affected"
        cfg["tests"][0]["integration_trigger"] = "any_affected"
        with self.assertRaises(ci.RouteError):
            ci.validate_preview_catalog(cfg)

    def test_path_minimum_policy_never_lowers_baseline(self):
        cfg = self.cfg()
        cfg["minimum_levels"] = [
            {"paths": ["src/rfq/**"], "minimum_level": {"ready": "V2", "milestone": "V0"}},
            {"paths": ["src/rfq/service.py"], "minimum_level": {"ready": "V3"}},
            {"paths": ["api/rfq.json"], "minimum_level": {"ready": "V0"}},
        ]
        p = self.plan(["src/rfq/service.py"], cfg)
        self.assertEqual(p["path_impacts"][0]["minimum_level"], "V3")
        self.assertEqual(p["path_impacts"][0]["matched_policy_levels"], ["V2", "V3"])
        self.assertIn({"code": "PATH_LEVEL_COVERAGE_MISSING", "path": "src/rfq/service.py",
                       "domain": "rfq", "minimum_level": "V3"}, p["mapping_issues"])
        self.assertEqual(self.plan(["src/rfq/service.py"], cfg, stage="milestone")["path_impacts"][0]["minimum_level"], "V1")
        self.assertEqual(self.plan(["api/rfq.json"], cfg)["path_impacts"][0]["minimum_level"], "V2")
        cfg["documentation_paths"].append("src/rfq/docs/**")
        cfg["tests"][0]["include_docs"] = True
        p = self.plan(["src/rfq/docs/plan.md"], cfg)
        self.assertTrue(p["path_impacts"][0]["documentation_candidate"])
        self.assertEqual(p["path_impacts"][0]["minimum_level"], "V0")
        self.assertEqual(self.ids(p), [])
        cfg["minimum_levels"].append({"paths": ["README.md"], "minimum_level": {"ready": "V2"}})
        p = self.plan(["README.md"], cfg)
        self.assertFalse(p["path_impacts"][0]["documentation_candidate"])
        self.assertIn({"code": "PATH_LEVEL_COVERAGE_MISSING", "path": "README.md",
                       "domain": None, "minimum_level": "V2"}, p["mapping_issues"])
        for bad in ({"paths": ["src/**"], "minimum_level": {"draft": "V2"}},
                    {"paths": ["src/**"], "minimum_level": {"ready": "V4"}},
                    {"paths": ["src/**"], "minimum_level": {}},
                    {"paths": ["**"], "minimum_level": {"ready": "V2"}}):
            cfg["minimum_levels"] = [bad]
            with self.assertRaises(ci.RouteError):
                ci.validate_preview_catalog(cfg)

    def test_additive_security_contract_impact_and_real_conflict(self):
        cfg = self.cfg()
        cfg["classification"]["SECURITY"].append("api/rfq.json")
        cfg["classification"]["SHARED_RUNTIME"] = ["api/rfq.json"]
        p = self.plan(["api/rfq.json"], cfg)
        self.assertEqual(self.ids(p), ["rfq-domain", "rfq-publication"])
        self.assertEqual(p["mapping_issues"], [])
        self.assertFalse(p["changes"][0]["classification_conflict"])
        self.assertEqual(p["changes"][0]["impact_flags"], ["PUBLIC_CONTRACT", "SECURITY", "SHARED_RUNTIME"])
        cfg["classification"]["DOCUMENTATION"] = ["docs/plan.md"]
        cfg["classification"]["SECURITY"].append("docs/plan.md")
        p = self.plan(["docs/plan.md"], cfg)
        self.assertTrue(p["changes"][0]["classification_conflict"])
        self.assertEqual(self.ids(p), [])
        self.assertEqual(p["mapping_issues"][0]["code"], "UNRESOLVED_CHANGE")
        cfg["classification"]["TEST_ONLY"] = ["src/rfq/service.py"]
        cfg["classification"]["BUILD_CONFIG"] = ["src/rfq/service.py"]
        p = self.plan(["src/rfq/service.py"], cfg)
        self.assertTrue(p["changes"][0]["classification_conflict"])
        self.assertEqual(p["mapping_issues"][0]["code"], "UNRESOLVED_CHANGE")

    def test_domain_plan_cli_does_not_execute_or_emit_matrix(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            cfg = self.cfg()
            cfg["tests"][0]["command"] = [sys.executable, "-c", "open('EXECUTED','w').close()"]
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
            (repo / "src/rfq").mkdir(parents=True)
            (repo / "src/rfq/service.py").write_text("x = 1\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            (repo / "src/rfq/service.py").write_text("x = 2\n")
            git("commit", "-qam", "head")
            common = ["--repo-root", d, "--base", base, "--head", "HEAD"]
            def invoke(mode, *args):
                return subprocess.run([sys.executable, str(SCRIPT), mode, *common, *args],
                                      capture_output=True, text=True)
            proc = invoke("domain-plan")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["contract"], ci.DOMAIN_PLAN_PREVIEW)
            self.assertEqual(self.ids(out), ["rfq-unit"])
            for mode, flags in (("domain-plan", ["--github-output", str(repo / "out")]),
                                ("domain-plan", ["--output", str(repo / "out")]),
                                ("plan", ["--preview-scope", "full"]),
                                ("plan", [])):
                proc = invoke(mode, *flags)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertFalse((repo / "out").exists())
            self.assertFalse((repo / "EXECUTED").exists())

class LightweightFoundationTests(unittest.TestCase):
    @staticmethod
    def cfg(adapter="python-pytest"):
        return {"contract": ci.PREVIEW_CONTRACT, "mode": "lightweight",
                "adapter": adapter, "documentation_paths": ["docs/**"]}

    def plan(self, paths, inventory, cfg=None, **kw):
        cfg = cfg or self.cfg()
        events = kw.pop("change_events", None)
        removed = kw.pop("removed_paths", ())
        records = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest",
                                            change_events=events, removed_paths=removed)
        return ci.lightweight_plan_preview(cfg, records, inventory, **kw)

    def test_shared_groups_and_status_exclusions(self):
        cfg = self.cfg()
        cfg["path_groups"] = {"source": ["src/**", ".github/**"]}
        cfg["tests"] = [{"id": "unit", "tier": "V1", "scope": "module",
                         "path_groups": ["source"], "exclude_paths": ["src/fixtures/**"],
                         "change_statuses": ["modified"], "runner": ["ubuntu-latest"],
                         "command": ["true"], "fork_safe": True}]
        paths = ["src/app.py", "src/new.py", "src/fixtures/a.py", ".github/workflows/ci.yml"]
        events = {path: [{"status": "added" if path == "src/new.py" else "modified",
                         "git_status": "A" if path == "src/new.py" else "M"}] for path in paths}
        p = self.plan(paths, ["tests/test_app.py"], cfg, change_events=events)
        self.assertEqual([x["id"] for x in p["selected"]], ["unit"])
        self.assertEqual(p["selected"][0]["matched_files"], [".github/workflows/ci.yml", "src/app.py"])
        self.assertEqual(p["selected"][0]["matched_count"], 2)
        self.assertTrue(any(x["path"] == "src/new.py" for x in p["mapping_issues"]))
        self.assertNotIn("paths", cfg["tests"][0])
        for pattern in (["missing"], ["source", "source"]):
            cfg["tests"][0]["path_groups"] = pattern
            with self.assertRaises(ci.RouteError):
                ci.validate_preview_catalog(cfg)
        cfg["tests"][0]["path_groups"] = ["source"]
        cfg["tests"][0]["scope"] = "full"
        with self.assertRaises(ci.RouteError):
            ci.validate_preview_catalog(cfg)

    def test_domain_reuses_named_filter(self):
        cfg = DomainPlanPreviewTests.cfg()
        cfg["path_groups"] = {"rfq-source": ["src/rfq/**"]}
        cfg["tests"][0].pop("paths")
        cfg["tests"][0]["path_groups"] = ["rfq-source"]
        p = ci.domain_plan_preview(cfg, ci.classification_preview(
            cfg, ["src/rfq/service.py"], "a"*40, "b"*40, "digest"))
        self.assertEqual([x["id"] for x in p["selected"]], ["rfq-unit"])
        self.assertEqual(p["selected"][0]["matched_files"], ["src/rfq/service.py"])

    def test_python_candidates_not_coverage_or_execution(self):
        p = self.plan(["src/app.py", "docs/plan.md", "tests/test_other.py", "tests/test_removed.py"],
                      ["tests/test_app.py", "tests/test_other.py", "tests/test_removed.py"],
                      removed_paths=["tests/test_removed.py"])
        by = {x["path"]: x for x in p["test_candidates"]}
        self.assertEqual(by["src/app.py"]["candidate_files"], ["tests/test_app.py"])
        self.assertEqual(by["tests/test_other.py"]["status"], "CHANGED_TEST_CANDIDATE")
        self.assertEqual(by["tests/test_removed.py"]["status"], "DELETED_TEST_REVIEW")
        self.assertNotIn("docs/plan.md", by)
        self.assertEqual(p["selected"], [])
        self.assertTrue(p["mapping_issues"])
        self.assertFalse(p["execution_allowed"])
        self.assertTrue(p["review_required"])
        self.assertNotIn("matrix", p)
        self.assertEqual(json.loads(json.dumps(p)), p)
        self.assertFalse(any(x["coverage_proven"] for x in by.values()))

    def test_adapter_candidates_root_and_ambiguity(self):
        for adapter, source, matches in (
            ("python-unittest", "pkg/src/worker.py", ["pkg/tests/test_worker.py", "pkg/other/tests/test_worker.py"]),
            ("node", "pkg/src/worker.ts", ["pkg/tests/worker.test.ts", "pkg/tests/worker.spec.ts"]),
            ("swift-xcode", "pkg/Sources/Window.swift", ["pkg/AppTests/WindowTests.swift", "pkg/Tests/WindowTests.swift"]),
            ("swift-package", "pkg/Sources/Window.swift", ["pkg/Tests/WindowTests.swift", "pkg/OtherTests/WindowTests.swift"]),
            ("shell", "pkg/src/task.sh", ["pkg/tests/test_task.sh", "pkg/tests/task_test.sh"]),
        ):
            cfg = self.cfg(adapter)
            cfg["adapter_options"] = {"root": "pkg"}
            p = self.plan([source], matches + ["other/tests/" + matches[0].rsplit("/", 1)[-1]], cfg)
            self.assertEqual(p["test_candidates"][0]["status"], "AMBIGUOUS_TEST_CANDIDATES", adapter)
            self.assertEqual(p["test_candidates"][0]["candidate_files"], sorted(matches), adapter)
            self.assertEqual(p["selected"], [])

    def test_candidate_helpers_and_duplicate_source_names_are_not_proof(self):
        p = self.plan(["src/app.py"], ["src/app.py", "tests/app.py"])
        self.assertEqual(p["test_candidates"][0]["status"], "TEST_MAPPING_REQUIRED")
        p = self.plan(["src/app.py"], ["src/app.py", "other/app.py", "tests/test_app.py"])
        item = p["test_candidates"][0]
        self.assertEqual(item["status"], "AMBIGUOUS_SOURCE_CANDIDATES")
        self.assertEqual(item["other_source_candidates"], ["other/app.py"])
        self.assertFalse(item["coverage_proven"])

    def test_single_operation_reuses_compiled_catalog_filters(self):
        from unittest.mock import patch
        cfg = self.cfg()
        cfg["tests"] = [{"id": "unit", "tier": "V1", "scope": "affected",
                         "paths": ["src/**"], "runner": ["ubuntu-latest"],
                         "command": ["true"]}]
        classification = ci.classification_preview(cfg, ["src/app.py"], "a"*40, "b"*40, "digest",
            change_events={"src/app.py": [{"status": "modified", "git_status": "M"}]})
        with patch.object(ci, "preview_lane_filters", wraps=ci.preview_lane_filters) as compile_lane:
            actual = ci.lightweight_plan_preview(cfg, classification, ["tests/test_app.py"])
            self.assertEqual(compile_lane.call_count, 1)
        self.assertEqual([row["id"] for row in actual["selected"]], ["unit"])
        with patch.object(ci, "preview_lane_filters", wraps=ci.preview_lane_filters) as compile_lane:
            actual = ci.accepted_v2_plan(cfg, classification, "refs/remotes/origin/main",
                                         ".github/ci-capabilities-v2.json")
            self.assertEqual(compile_lane.call_count, 1)
        self.assertEqual(actual["selected_lane_ids"], ["unit"])
        cfg["tests"][0]["paths"] = []
        with self.assertRaises(ci.RouteError):
            ci.lightweight_plan_preview(cfg, classification, [])

    def test_filter_exclusion_order_and_unknown_status(self):
        record = {"path": ".github/workflows/ci.yml", "statuses": ["modified"]}
        cfg = self.cfg()
        for row, patterns, excludes, statuses, matched, reason in (
            (record, [".github/**"], [], ["modified"], True, "MATCHED"),
            (record, ["**/*.yml", ".github/**"], [".github/**"], [], False, "EXCLUDED"),
            (record, [], [".github/**"], [], False, "EXCLUDED"),
            (record, [".github/**"], [], ["added"], False, "LANE_STATUS_NOT_MATCHED"),
            ({"path": record["path"]}, [".github/**"], [], ["modified"], False, "LANE_STATUS_NOT_MATCHED"),
        ):
            with self.subTest(patterns=patterns, excludes=excludes, statuses=statuses, row=row):
                lane = {"scope": "affected", "paths": patterns, "exclude_paths": excludes,
                        "change_statuses": statuses}
                if patterns:
                    filters = ci.preview_lane_filters(cfg, lane)
                else:
                    with self.assertRaisesRegex(ci.RouteError, "MISSING_V2_POSITIVE_FILTER"):
                        ci.preview_lane_filters(cfg, lane)
                    filters = {"include": [], "exclude": [
                        {"rule": "exclude_paths", "patterns": excludes, "statuses": []}],
                        "statuses": statuses}
                hits = ci.preview_filter_evidence(row, filters)
                self.assertEqual(len(hits), 1)
                self.assertIs(hits[0]["matched"], matched)
                self.assertEqual(hits[0]["reason"], reason)
                self.assertEqual(hits[0]["status"], row.get("statuses", ["unknown"])[0])
        self.assertFalse(hasattr(ci, "preview_filter_match"))

    def test_cli_status_rename_and_lightweight_preview(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(self.cfg()))
            (repo / "src").mkdir()
            (repo / "tests").mkdir()
            (repo / "src/old.py").write_text("x = 1\n")
            (repo / "tests/test_new.py").write_text("def test_x(): pass\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("mv", "src/old.py", "src/new.py")
            git("commit", "-qm", "rename")
            common = ["--repo-root", d, "--base", base, "--head", "HEAD"]
            def invoke(mode, *args):
                return subprocess.run([sys.executable, str(SCRIPT), mode, *common, *args],
                                      capture_output=True, text=True)
            p = invoke("lightweight-plan")
            self.assertEqual(p.returncode, 0, p.stderr)
            out = json.loads(p.stdout)
            self.assertEqual(out["contract"], ci.LIGHTWEIGHT_PLAN_PREVIEW)
            by = {x["path"]: x for x in out["changes"]}
            self.assertEqual(by["src/old.py"]["statuses"], ["deleted"])
            self.assertEqual(by["src/new.py"]["statuses"], ["added"])
            self.assertEqual(by["src/new.py"]["change_events"][0]["peer"], "src/old.py")
            candidates = {x["path"]: x for x in out["test_candidates"]}
            self.assertEqual(candidates["src/new.py"]["candidate_files"], ["tests/test_new.py"])
            (repo / "src/local.py").write_text("x = 2\n")
            (repo / "src/old.py").write_text("x = 3\n")
            p = invoke("lightweight-plan", "--worktree")
            self.assertEqual(p.returncode, 0, p.stderr)
            local = next(x for x in json.loads(p.stdout)["changes"] if x["path"] == "src/local.py")
            self.assertEqual(local["statuses"], ["added"])
            self.assertEqual(local["change_events"][0]["git_status"], "UNTRACKED")
            old = next(x for x in json.loads(p.stdout)["changes"] if x["path"] == "src/old.py")
            self.assertEqual(old["statuses"], ["added", "deleted"])
            self.assertFalse(old["removed"])
            for mode, flags in (("lightweight-plan", ["--output", str(repo / "out")]),
                                ("lightweight-plan", ["--github-output", str(repo / "out")]),
                                ("lightweight-plan", ["--preview-scope", "domain"]),
                                ("plan", [])):
                proc = invoke(mode, *flags)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertFalse((repo / "out").exists())

class FilterFusionTests(unittest.TestCase):
    @staticmethod
    def cfg(mode="lightweight"):
        if mode == "domain":
            cfg = DomainPlanPreviewTests.cfg()
            cfg["tests"] = [cfg["tests"][0]]
            cfg["tests"][0].pop("paths")
        else:
            cfg = LightweightFoundationTests.cfg()
            cfg["tests"] = [{"id": "unit", "tier": "V1", "scope": "module",
                             "runner": ["ubuntu-latest"], "command": ["true"], "fork_safe": True}]
        cfg["path_groups"] = {"source": ["src/rfq/**"]}
        cfg["tests"][0]["include_rules"] = [
            {"path_groups": ["source"], "statuses": ["added", "modified"]},
            {"paths": ["src/rfq/legacy.py"], "statuses": ["deleted"]},
        ]
        cfg["tests"][0]["exclude_rules"] = [
            {"paths": ["src/rfq/legacy.py"], "statuses": ["added"]},
        ]
        return cfg

    @staticmethod
    def plan(cfg, events):
        records = ci.classification_preview(cfg, list(events), "a"*40, "b"*40, "digest",
                                            change_events={p: [{"status": x, "git_status": "TEST"} for x in statuses]
                                                           for p, statuses in events.items()})
        if cfg["mode"] == "domain":
            return ci.domain_plan_preview(cfg, records)
        return ci.lightweight_plan_preview(cfg, records, [])

    def test_per_rule_status_and_group_reuse_in_both_modes(self):
        events = {"src/rfq/new.py": ["added"], "src/rfq/current.py": ["modified"],
                  "src/rfq/legacy.py": ["deleted"], "src/rfq/other.py": ["deleted"]}
        for mode in ("domain", "lightweight"):
            cfg = self.cfg(mode)
            p = self.plan(cfg, events)
            self.assertEqual(len(p["selected"]), 1)
            lane = p["selected"][0]
            self.assertEqual(lane["matched_files"], ["src/rfq/current.py", "src/rfq/legacy.py", "src/rfq/new.py"])
            self.assertEqual(lane["matched_count"], 3)
            by = {item["path"]: item["events"] for item in lane["filter_evidence"]}
            self.assertEqual(by["src/rfq/current.py"][0]["includes"],
                             [{"rule": "include_rules[0]", "patterns": ["src/rfq/**"]}])
            self.assertEqual(by["src/rfq/legacy.py"][0]["includes"],
                             [{"rule": "include_rules[1]", "patterns": ["src/rfq/legacy.py"]}])
            self.assertEqual([i["path"] for i in p["mapping_issues"]], ["src/rfq/other.py"])
            self.assertEqual(json.loads(json.dumps(p)), p)
            self.assertFalse(p["execution_allowed"])

    def test_conditional_exclude_cannot_erase_other_status_evidence(self):
        cfg = self.cfg()
        p = self.plan(cfg, {"src/rfq/legacy.py": ["added", "deleted"]})
        ev = p["selected"][0]["filter_evidence"][0]["events"]
        self.assertEqual([(e["status"], e["matched"], e["reason"]) for e in ev],
                         [("added", False, "EXCLUDED"), ("deleted", True, "MATCHED")])
        self.assertEqual(p["mapping_issues"], [
            {"code": "CHANGE_STATUS_COVERAGE_MISSING", "path": "src/rfq/legacy.py",
             "domain": None, "minimum_level": "V1", "statuses": ["added"]}])
        other = dict(cfg["tests"][0], id="added-check", include_rules=[
            {"paths": ["src/rfq/legacy.py"], "statuses": ["added"]}], exclude_rules=[])
        cfg["tests"].append(other)
        self.assertEqual(self.plan(cfg, {"src/rfq/legacy.py": ["added", "deleted"]})["mapping_issues"], [])
        cfg["tests"][0]["exclude_paths"] = ["src/rfq/legacy.py"]
        cfg["tests"].pop()
        self.assertEqual(self.plan(cfg, {"src/rfq/legacy.py": ["added", "deleted"]})["selected"], [])

    def test_lane_constraint_and_unconditional_exclusion_are_final(self):
        cfg = self.cfg()
        lane = cfg["tests"][0]
        lane["change_statuses"] = ["modified"]
        self.assertEqual(self.plan(cfg, {"src/rfq/legacy.py": ["deleted"]})["selected"], [])
        self.assertEqual(len(self.plan(cfg, {"src/rfq/legacy.py": ["modified"]})["selected"]), 1)
        lane["change_statuses"] = []
        lane["paths"] = ["src/rfq/**"]
        lane["exclude_rules"].append({"paths": ["src/rfq/**"]})
        self.assertEqual(self.plan(cfg, {"src/rfq/legacy.py": ["added", "deleted"]})["selected"], [])
        lane["exclude_rules"].reverse()
        self.assertEqual(self.plan(cfg, {"src/rfq/legacy.py": ["added", "deleted"]})["selected"], [])

    def test_malformed_rules_and_full_scope_rejected(self):
        for field, value in (
            ("include_rules", []),
            ("include_rules", [{"paths": ["src/**"], "statuses": []}]),
            ("include_rules", [{"paths": ["src/**"], "statuses": ["typo"]}]),
            ("include_rules", [{"paths": ["src/**"], "statuses": ["added", "added"]}]),
            ("include_rules", [{"paths": ["!src/**"]}]),
            ("include_rules", [{"path_groups": ["missing"]}]),
            ("include_rules", [{"paths": ["src/**"], "command": ["true"]}]),
            ("exclude_rules", [{"paths": ["**"]}]),
            ("exclude_rules", [{"paths": ["src/**"], "statuses": "added"}]),
            ("scope", "full"),
        ):
            cfg = self.cfg()
            cfg["tests"][0][field] = value
            with self.subTest(field=field, value=value):
                with self.assertRaises(ci.RouteError):
                    ci.validate_preview_catalog(cfg)

    def test_plain_shorthand_and_structured_predicate_equivalence(self):
        for statuses in ([], ["added"], ["modified", "deleted"]):
            simple = {"scope": "module", "paths": ["src/**"],
                      "exclude_paths": ["src/docs/**"], "change_statuses": statuses}
            advanced = {"scope": "module", "include_rules": [{"paths": ["src/**"]}],
                        "exclude_rules": [{"paths": ["src/docs/**"]}], "change_statuses": statuses}
            for path in ("src/app.py", "src/docs/guide.md", ".github/ci.yml"):
                for actual in (["added"], ["modified"], ["added", "deleted"], ["unknown"]):
                    record = {"path": path, "statuses": actual}
                    a = ci.preview_filter_evidence(record, ci.preview_lane_filters({}, simple))
                    b = ci.preview_filter_evidence(record, ci.preview_lane_filters({}, advanced))
                    self.assertEqual([(x["status"], x["matched"], x["reason"]) for x in a],
                                     [(x["status"], x["matched"], x["reason"]) for x in b])

class FilterFusionAuditTests(unittest.TestCase):
    def test_v2_polarity_rejected_in_every_shorthand_and_group(self):
        for field, value in (("paths", ["!src/**"]), ("exclude_paths", ["!src/**"]),
                             ("include_rules", [{"paths": ["!src/**"]}]),
                             ("exclude_rules", [{"paths": ["!src/**"]}])):
            cfg = FilterFusionTests.cfg()
            cfg["tests"][0][field] = value
            with self.subTest(field=field):
                with self.assertRaisesRegex(ci.RouteError, "V2_FILTER_RULE_REQUIRES_EXPLICIT_POLARITY"):
                    ci.validate_preview_catalog(cfg)
        cfg = FilterFusionTests.cfg()
        cfg["path_groups"]["source"] = ["!src/**"]
        with self.assertRaisesRegex(ci.RouteError, "V2_FILTER_RULE_REQUIRES_EXPLICIT_POLARITY"):
            ci.validate_preview_catalog(cfg)

    def test_rejected_lane_records_exact_path_rule_and_status(self):
        cfg = FilterFusionTests.cfg()
        events = {"src/rfq/legacy.py": ["added"], "src/rfq/other.py": ["deleted"],
                  "unrelated.py": ["added"]}
        p = FilterFusionTests.plan(cfg, events)
        self.assertEqual(p["selected"], [])
        lane = p["excluded"][0]
        self.assertEqual(lane["reason"], "FILTER_REJECTED")
        self.assertEqual(lane["filter_rejection_count"], 2)
        self.assertFalse(lane["filter_rejections_truncated"])
        by = {x["path"]: x["events"][0] for x in lane["filter_rejections"]}
        self.assertEqual(by["src/rfq/legacy.py"]["reason"], "EXCLUDED")
        self.assertEqual(by["src/rfq/legacy.py"]["excludes"][0]["rule"], "exclude_rules[0]")
        self.assertEqual(by["src/rfq/other.py"]["reason"], "NO_POSITIVE_MATCH")
        self.assertEqual(by["src/rfq/other.py"]["include_candidates"][0]["statuses"],
                         ["added", "modified"])
        self.assertNotIn("unrelated.py", by)
        cfg["tests"][0]["change_statuses"] = ["modified"]
        p = FilterFusionTests.plan(cfg, {"src/rfq/new.py": ["added"]})
        self.assertEqual(p["excluded"][0]["filter_rejections"][0]["events"][0]["reason"],
                         "LANE_STATUS_NOT_MATCHED")

    def test_rejection_report_is_bounded_and_not_a_false_exclusion_reason(self):
        cfg = FilterFusionTests.cfg()
        paths = {f"src/rfq/item{i:02}.py": ["deleted"] for i in range(40)}
        p = FilterFusionTests.plan(cfg, paths)
        lane = p["excluded"][0]
        self.assertEqual(lane["filter_rejection_count"], 40)
        self.assertEqual(len(lane["filter_rejections"]), 32)
        self.assertTrue(lane["filter_rejections_truncated"])
        cfg["tests"][0]["stages"] = ["release"]
        paths["src/rfq/current.py"] = ["modified"]
        from unittest.mock import patch
        with patch.object(ci, "preview_filter_evidence", wraps=ci.preview_filter_evidence) as predicate:
            p = FilterFusionTests.plan(cfg, paths)
            self.assertEqual(predicate.call_count, 0)
        self.assertEqual(p["excluded"][0]["reason"], "LANE_STAGE_INELIGIBLE")
        self.assertEqual(p["excluded"][0]["filter_rejection_count"], 0)
        self.assertEqual(p["excluded"][0]["filter_rejections"], [])
        self.assertFalse(p["excluded"][0]["filter_rejections_truncated"])
        self.assertEqual(p["selected"], [])
        self.assertTrue(p["mapping_issues"])

    def test_explicit_unknown_git_status_does_not_prove_coverage(self):
        for mode in ("domain", "lightweight"):
            cfg = FilterFusionTests.cfg(mode)
            cfg["tests"][0]["include_rules"] = [{"path_groups": ["source"], "statuses": ["unknown"]}]
            p = FilterFusionTests.plan(cfg, {"src/rfq/a.py": ["unknown"]})
            self.assertEqual(p["selected"], [])
            self.assertEqual({x["code"] for x in p["mapping_issues"]},
                             {"UNRESOLVED_CHANGE", "UNRESOLVED_GIT_STATUS"})
            self.assertTrue(p["path_impacts"][0]["unresolved"])

    def test_candidate_normalization_agrees_with_supported_framework_names(self):
        helper = LightweightFoundationTests()
        for adapter, source, test in (
            ("node", "src/worker.mts", "tests/worker.test.mts"),
            ("node", "src/worker.cts", "tests/worker.spec.cts"),
            ("node", "src/worker.js", "tests/test-worker.js"),
            ("python-unittest", "src/worker.py", "tests/testworker.py"),
            ("python-unittest", "src/Worker.py", "tests/testWorker.py"),
            ("shell", "src/worker.sh", "test_worker.sh"),
            ("swift-xcode", "Sources/WindowTest.swift", "Tests/WindowTestTests.swift"),
            ("node", "src/test-worker.ts", "tests/test-worker.test.ts"),
        ):
            with self.subTest(adapter=adapter, test=test):
                cfg = helper.cfg(adapter)
                p = helper.plan([source], [source, test], cfg)
                self.assertEqual(p["test_candidates"][0]["candidate_files"], [test])
                self.assertFalse(p["test_candidates"][0]["coverage_proven"])

    def test_local_recreated_test_is_not_available_commit_evidence(self):
        helper = LightweightFoundationTests()
        cfg = helper.cfg()
        events = {"tests/test_worker.py": [{"status": "deleted", "git_status": "D"},
                                          {"status": "added", "git_status": "UNTRACKED"}]}
        p = helper.plan(["src/worker.py", "tests/test_worker.py"],
                        ["src/worker.py", "tests/test_worker.py"], cfg, change_events=events)
        by = {x["path"]: x for x in p["test_candidates"]}
        self.assertEqual(by["src/worker.py"]["candidate_files"], [])
        self.assertEqual(by["tests/test_worker.py"]["status"], "WORKTREE_ONLY_TEST_REVIEW")
        self.assertEqual(by["tests/test_worker.py"]["candidate_files"], [])

class LightweightTargetPreviewTests(unittest.TestCase):
    def test_python_static_declarations_and_precise_recipes(self):
        recipe, argv, declarations = ci._python_target_recipe(
            "python-pytest", "tests/test_worker.py", b"def test_worker(): pass\n",
            {"tests/test_worker.py"}, ".")
        self.assertEqual(recipe, "python-pytest-file")
        self.assertEqual(argv, ["python3", "-m", "pytest", "--", "./tests/test_worker.py"])
        self.assertEqual(declarations, ["test_worker"])
        raw = b"import unittest as u\nclass WorkerTests(u.TestCase):\n def test_work(self): pass\n"
        recipe, argv, declarations = ci._python_target_recipe(
            "python-unittest", "tests/test_worker.py", raw, {"pkg/tests/test_worker.py"}, "pkg")
        self.assertEqual(argv, ["python3", "-m", "unittest", "discover", "-s", "./tests",
                                "-p", "test_worker.py", "-v"])
        self.assertEqual(declarations, ["WorkerTests.test_work"])
        for adapter, content, error in (
            ("python-pytest", b"def helper(): pass", "PYTHON_TEST_DECLARATION_UNVERIFIED"),
            ("python-pytest", b"class TestWorker:\n def __init__(self): pass\n def test_work(self): pass", "PYTHON_TEST_DECLARATION_UNVERIFIED"),
            ("python-unittest", b"class Worker:\n def test_work(self): pass", "UNITTEST_TESTCASE_UNVERIFIED"),
            ("python-unittest", raw + b"\ndef load_tests(a,b,c): pass", "UNITTEST_CUSTOM_LOADER_REQUIRES_REVIEW"),
            ("python-pytest", b"def (", "PYTHON_TARGET_PARSE_FAILED"),
        ):
            with self.subTest(adapter=adapter, error=error):
                with self.assertRaisesRegex(ci.RouteError, error):
                    ci._python_target_recipe(adapter, "tests/test_worker.py", content, {"tests/test_worker.py"}, ".")
        with self.assertRaisesRegex(ci.RouteError, "UNITTEST_DISCOVERY_BASENAME_AMBIGUOUS"):
            ci._python_target_recipe("python-unittest", "tests/test_worker.py", raw,
                                     {"tests/test_worker.py", "tests/nested/test_worker.py"}, ".")

    def test_native_node_recipes_reject_arbitrary_scripts_and_hooks(self):
        def manifest(script, **hooks):
            return json.dumps({"scripts": {"test": script, **hooks}}).encode()
        recipe, argv, declarations = ci._node_native_target_recipe(
            "tests/worker.test.js", manifest("node --test --test-timeout=15000 tests/*.test.js"))
        self.assertEqual(recipe, "node-native-test-file")
        self.assertEqual(argv, ["node", "--test", "--test-timeout=15000", "./tests/worker.test.js"])
        self.assertEqual(declarations, ["package.json:scripts.test"])
        for script in ("npm run test", "vitest run", "node --test", "node --test tests/*.spec.js",
                       "node --test tests/*.test.js; echo hi", "node --test --import=x tests/*.test.js",
                       "node --test 'tests/*.test.js'", "node --test tests/**/*.test.js",
                       "node --test --test-timeout=0 tests/*.test.js"):
            with self.subTest(script=script):
                with self.assertRaises(ci.RouteError):
                    ci._node_native_target_recipe("tests/worker.test.js", manifest(script))
        with self.assertRaisesRegex(ci.RouteError, "NODE_TEST_LIFECYCLE_REQUIRES_REVIEW"):
            ci._node_native_target_recipe("tests/worker.test.js",
                                          manifest("node --test tests/*.test.js", pretest="build"))
        with self.assertRaisesRegex(ci.RouteError, "NODE_NATIVE_EXTENSION_UNVERIFIED"):
            ci._node_native_target_recipe("tests/worker.test.ts", manifest("node --test tests/*.test.ts"))

    def test_node_framework_default_recipes_and_negative_boundaries(self):
        def manifest(script, framework, version=None, **extra):
            version = version or ("^30.0.0" if framework == "jest" else "^3.0.0")
            return json.dumps({"scripts": {"test": script}, "devDependencies": {framework: version},
                               **extra}).encode()
        jest = manifest("jest --runInBand", "jest")
        vitest = manifest("vitest run", "vitest")
        for relative, raw, recipe, argv, scope in (
            ("tests/worker.test.js", jest, "jest-test-file",
             ["./node_modules/.bin/jest", "--runInBand", "--runTestsByPath", "--",
              "./tests/worker.test.js"], "test-file"),
            ("tests/worker.test.ts", vitest, "vitest-file-filter",
             ["./node_modules/.bin/vitest", "run", "./tests/worker.test.ts"], "file-filter"),
        ):
            result = ci._node_framework_target_recipe(relative, raw, {relative, "package.json"}, ".")
            self.assertEqual(result[:2], (recipe, argv))
            self.assertEqual(result[3], scope)
        self.assertIsNone(ci._node_framework_target_recipe("tests/a.test.js",
            b'{"scripts":{"test":"node --test tests/*.test.js"}}', set(), "."))
        for raw, relative, paths, root in (
            (manifest("jest --passWithNoTests", "jest"), "tests/a.test.js", set(), "."),
            (manifest("vitest run --config custom.ts", "vitest"), "tests/a.test.ts", set(), "."),
            (manifest("vitest run", "vitest", "workspace:*"), "tests/a.test.ts", set(), "."),
            (manifest("jest", "jest", jest={"testMatch": []}), "tests/a.test.js", set(), "."),
            (manifest("jest", "jest", dependencies={"jest": "1.2.3"}), "tests/a.test.js", set(), "."),
            (b'{"scripts":{"test":"jest","test":"jest"},"devDependencies":{"jest":"1.2.3"}}',
             "tests/a.test.js", set(), "."),
            (b'{"scripts":{"test":"vitest run","pretest":"build"},"devDependencies":{"vitest":"1.2.3"}}',
             "tests/a.test.ts", set(), "."),
            (jest, "tests/a.test.ts", set(), "."),
            (vitest, "tests/test-a.ts", set(), "."),
            (vitest, "tests/a.test.ts", {"vitest.config.ts"}, "."),
            (vitest, "tests/a.test.ts", {"packages/foo/tests/a.test.ts"}, "."),
            (vitest, "tests/a.test.ts", {"vite.config.js"}, "pkg"),
            (jest, "tests/a.test.js", {"package.json"}, "pkg"),
            (jest, "tests/a.test.js", {"tests/A.TEST.JS"}, "."),
            (jest, "tests/a.test.js", {"Tests/Package.JSON"}, "."),
            (jest, "node_modules/a.test.js", set(), "."),
            (vitest, "dist/a.test.ts", set(), "."),
            (manifest("jest", "jest", "28.0.0"), "tests/a.test.js", set(), "."),
            (manifest("vitest run", "vitest", "999.0.0"), "tests/a.test.ts", set(), "."),
        ):
            with self.subTest(relative=relative, paths=paths, raw=raw):
                with self.assertRaises(ci.RouteError):
                    ci._node_framework_target_recipe(relative, raw, paths, root)

    def test_node_framework_preview_evidence_and_deferred_gates(self):
        from unittest.mock import patch
        cfg = LightweightFoundationTests.cfg("node")
        for framework, extension, scope in (("jest", "js", "test-file"), ("vitest", "ts", "file-filter")):
            paths = [f"src/worker.{extension}", f"tests/worker.test.{extension}"]
            inventory = paths + ["package.json"]
            cls = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest")
            raw = json.dumps({"scripts": {"test": "jest" if framework == "jest" else "vitest run"},
                              "devDependencies": {framework: "30.0.0" if framework == "jest" else "3.2.1"}}).encode()
            def read(repo, head, path, inventory):
                return raw if path == "package.json" else b"// test source"
            with patch.object(ci, "_read_target_blob", side_effect=read) as mocked:
                p = ci.lightweight_target_preview(cfg, cls, inventory, Path("."), "b"*40)
            self.assertEqual(mocked.call_count, 2)
            self.assertTrue(all(x["status"] == "STATIC_RECIPE_PROPOSED" for x in p["target_proposals"]))
            proposal = p["target_proposals"][0]["proposal"]
            self.assertEqual(proposal["target_scope"], scope)
            self.assertEqual(proposal["execution_authority"], "NONE")
            self.assertFalse(proposal["runtime_discovery_verified"])
            self.assertFalse(proposal["coverage_proven"])
            self.assertEqual([x["path"] for x in proposal["evidence_blobs"]], [paths[1], "package.json"])
            for special in (False, True):
                config_path = framework + ".config.js"
                with patch.object(ci, "_read_target_blob", side_effect=read):
                    p = ci.lightweight_target_preview(cfg, cls, inventory + ([] if special else [config_path]),
                        Path("."), "b"*40, nonregular_paths=[config_path] if special else [])
                self.assertTrue(all(x["status"] == "NODE_FRAMEWORK_CONFIG_REQUIRES_REVIEW"
                                    and x["proposal"] is None for x in p["target_proposals"]))
            for stage, trust in (("draft", "internal"), ("ready", "fork")):
                with patch.object(ci, "_read_target_blob") as mocked:
                    p = ci.lightweight_target_preview(cfg, cls, inventory, Path("."), "b"*40,
                                                       stage=stage, source_trust=trust)
                mocked.assert_not_called()
                self.assertTrue(all(x["proposal"] is None for x in p["target_proposals"]))

    def test_node_framework_cli_committed_manifest_and_test_evidence(self):
        import hashlib
        for framework, ext, script, version in (
            ("jest", "js", "jest", "29.7.0"), ("vitest", "ts", "vitest run", "3.2.1")
        ):
            with self.subTest(framework=framework), tempfile.TemporaryDirectory() as d:
                repo = Path(d)
                def git(*args):
                    return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
                git("init", "-q")
                git("config", "user.name", "test")
                git("config", "user.email", "test@example.invalid")
                (repo / ".github").mkdir()
                (repo / ".github/ci-capabilities-v2.json").write_text(
                    json.dumps(LightweightFoundationTests.cfg("node")))
                source = repo / f"src/worker.{ext}"
                candidate = repo / f"tests/worker.test.{ext}"
                source.parent.mkdir()
                candidate.parent.mkdir()
                source.write_text("export const x = 1;\n")
                candidate.write_text("// static evidence; no runner invoked\n")
                manifest = repo / "package.json"
                manifest.write_text(json.dumps({"scripts": {"test": script},
                                                "devDependencies": {framework: version}}))
                committed = manifest.read_bytes()
                test_blob = candidate.read_bytes()
                git("add", "-A")
                git("commit", "-qm", "base")
                base = git("rev-parse", "HEAD")
                source.write_text("export const x = 2;\n")
                git("commit", "-qam", "head")
                head = git("rev-parse", "HEAD")
                manifest.write_text("invalid local JSON")
                candidate.write_text("invalid local test")
                proc = subprocess.run([sys.executable, str(SCRIPT), "lightweight-targets",
                                       "--repo-root", d, "--base", base, "--head", head],
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                report = json.loads(proc.stdout)
                row = report["target_proposals"][0]
                self.assertEqual(row["status"], "STATIC_RECIPE_PROPOSED")
                proposal = row["proposal"]
                self.assertEqual(proposal["head"], head)
                self.assertEqual([b["sha256"] for b in proposal["evidence_blobs"]],
                                 [hashlib.sha256(test_blob).hexdigest(), hashlib.sha256(committed).hexdigest()])
                self.assertEqual(report["test_status"], "NOT_RUN")
                self.assertFalse(report["execution_allowed"])
                self.assertFalse((repo / "node_modules").exists())

    def test_target_path_grammar(self):
        self.assertEqual(ci._target_relative("pkg", "pkg/tests/test worker.py"), "tests/test worker.py")
        for path in ("other/test.py", "pkg/../test.py", "pkg/tests/test*.py", "pkg/.hidden/test.py",
                     "pkg/tests/test;bad.py"):
            with self.subTest(path=path):
                with self.assertRaises(ci.RouteError):
                    ci._target_relative("pkg", path)

    def test_target_cli_reads_committed_blobs_never_runs_and_preserves_preview(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            cfg = LightweightFoundationTests.cfg()
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
            (repo / "src").mkdir()
            (repo / "tests").mkdir()
            (repo / "src/worker.py").write_text("x = 1\n")
            test = repo / "tests/test_worker.py"
            test.write_text("open('EXECUTED','w').close()\ndef test_worker(): pass\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            (repo / "src/worker.py").write_text("x = 2\n")
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            test.write_text("not valid python!")
            def invoke(mode, *flags):
                return subprocess.run([sys.executable, str(SCRIPT), mode, "--repo-root", d,
                                       "--base", base, "--head", head, *flags], capture_output=True, text=True)
            proc = invoke("lightweight-targets")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            self.assertEqual(p["contract"], ci.LIGHTWEIGHT_TARGET_PREVIEW)
            self.assertEqual(p["target_proposals"][0]["status"], "STATIC_RECIPE_PROPOSED")
            proposal = p["target_proposals"][0]["proposal"]
            self.assertEqual(proposal["head"], head)
            self.assertEqual(proposal["execution_authority"], "NONE")
            self.assertFalse(proposal["runtime_discovery_verified"])
            self.assertFalse(p["execution_allowed"])
            self.assertTrue(p["review_required"])
            self.assertTrue(p["mapping_issues"])
            self.assertNotIn("matrix", p)
            self.assertFalse((repo / "EXECUTED").exists())
            self.assertNotIn("target_proposals", json.loads(invoke("lightweight-plan").stdout))
            for flags, state in ((["--stage", "draft"], "DEFERRED"), (["--source-trust", "fork"], "FORK_TARGET_REVIEW_REQUIRED")):
                result = json.loads(invoke("lightweight-targets", *flags).stdout)
                self.assertEqual(result["target_proposals"][0]["status"], state)
                self.assertIsNone(result["target_proposals"][0]["proposal"])
            for flags in (["--worktree"], ["--preview-scope", "full"], ["--output", str(repo / "out")],
                          ["--github-output", str(repo / "out")]):
                proc = invoke("lightweight-targets", *flags)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertFalse((repo / "out").exists())
            self.assertFalse((repo / "EXECUTED").exists())


    def test_target_head_binding_and_blob_cache(self):
        from unittest.mock import patch
        cfg = LightweightFoundationTests.cfg()
        paths = ["src/worker.py", "tests/test_worker.py"]
        cls = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest")
        with self.assertRaisesRegex(ci.RouteError, "TARGET_PREVIEW_HEAD_MISMATCH"):
            ci.lightweight_target_preview(cfg, cls, paths, Path("."), "c"*40)
        with patch.object(ci, "_read_target_blob", return_value=b"def test_worker(): pass\n") as read:
            p = ci.lightweight_target_preview(cfg, cls, paths, Path("."), "b"*40)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(len(p["target_proposals"]), 2)
        self.assertTrue(all(x["status"] == "STATIC_RECIPE_PROPOSED" for x in p["target_proposals"]))
        self.assertEqual(p["target_proposals"][0]["proposal"], p["target_proposals"][1]["proposal"])
        self.assertEqual(p["target_proposals"][0]["proposal"]["config_sha256"], "digest")

    def test_node_nested_package_and_manifest_cache(self):
        from unittest.mock import patch
        cfg = LightweightFoundationTests.cfg("node")
        paths = ["src/worker.js", "tests/worker.test.js", "tests/other.test.js"]
        inventory = paths + ["package.json"]
        cls = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest")
        def read(repo, head, path, inventory):
            if path == "package.json":
                return b'{"scripts":{"test":"node --test tests/*.test.js"}}'
            return b"// test file"
        with patch.object(ci, "_read_target_blob", side_effect=read) as mocked:
            p = ci.lightweight_target_preview(cfg, cls, inventory, Path("."), "b"*40)
        self.assertEqual(mocked.call_count, 3)  # two tests and one manifest
        self.assertTrue(all(x["status"] == "STATIC_RECIPE_PROPOSED" for x in p["target_proposals"]))
        for nested_regular in (True, False):
            with patch.object(ci, "_read_target_blob", side_effect=read):
                p = ci.lightweight_target_preview(cfg, cls,
                    inventory + (["tests/package.json"] if nested_regular else []),
                    Path("."), "b"*40,
                    nonregular_paths=[] if nested_regular else ["tests/package.json"])
            self.assertTrue(all(x["status"] == "NODE_NESTED_PACKAGE_REQUIRES_ADAPTER_ROOT"
                                and x["proposal"] is None for x in p["target_proposals"]))

    def test_distinct_target_budget_and_failed_read_cache(self):
        from unittest.mock import patch
        cfg = LightweightFoundationTests.cfg()
        paths = ["tests/test_a.py", "tests/test_b.py", "src/a.py"]
        cls = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest")
        with patch.object(ci, "TARGET_COUNT_LIMIT", 1), patch.object(
                ci, "_read_target_blob", side_effect=ci.RouteError("TARGET_BLOB_TOO_LARGE")) as read:
            p = ci.lightweight_target_preview(cfg, cls, paths, Path("."), "b"*40)
        self.assertEqual(read.call_count, 1)
        self.assertEqual([x["status"] for x in p["target_proposals"]],
                         ["TARGET_BLOB_TOO_LARGE", "TARGET_BLOB_TOO_LARGE", "TARGET_PREVIEW_BUDGET_EXCEEDED"])


    def test_native_node_cli_exact_head_and_nonregular_blob_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(LightweightFoundationTests.cfg("node")))
            (repo / "src").mkdir()
            (repo / "tests").mkdir()
            manifest = repo / "package.json"
            manifest.write_text('{"scripts":{"test":"node --test --test-timeout=15000 tests/*.test.js"}}')
            for name in ("worker", "large", "linked"):
                (repo / f"src/{name}.js").write_text("export const x = 1;\n")
            test = repo / "tests/worker.test.js"
            test.write_text("import test from 'node:test';\ntest('worker', () => {});\n")
            (repo / "tests/large.test.js").write_text("x" * (ci.TARGET_BLOB_LIMIT + 1))
            (repo / "tests/linked.test.js").symlink_to("worker.test.js")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            for name in ("worker", "large", "linked"):
                (repo / f"src/{name}.js").write_text("export const x = 2;\n")
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            original = manifest.read_bytes()
            manifest.write_text('{"scripts":{"test":"npm run arbitrary"}}')
            proc = subprocess.run([sys.executable, str(SCRIPT), "lightweight-targets",
                                   "--repo-root", d, "--base", base, "--head", head],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            by = {x["path"]: x for x in p["target_proposals"]}
            self.assertEqual(by["src/worker.js"]["status"], "STATIC_RECIPE_PROPOSED")
            self.assertEqual(by["src/worker.js"]["proposal"]["argv"],
                             ["node", "--test", "--test-timeout=15000", "./tests/worker.test.js"])
            import hashlib
            self.assertEqual(by["src/worker.js"]["proposal"]["evidence_blobs"][1]["sha256"],
                             hashlib.sha256(original).hexdigest())
            self.assertEqual(by["src/large.js"]["status"], "TARGET_BLOB_TOO_LARGE")
            self.assertEqual(by["src/linked.js"]["status"], "TEST_MAPPING_REQUIRED")
            self.assertFalse(p["execution_allowed"])
            self.assertEqual(p["test_status"], "NOT_RUN")

    def test_swift_package_literal_manifest_and_target_scope(self):
        manifest = b"""// swift-tools-version: 5.9
import PackageDescription
let package = Package(
    name: "Example", // static package
    platforms: [.macOS(.v13)],
    products: [.library(name: "Worker", targets: ["Worker"])],
    dependencies: [],
    targets: [
        .target(name: "Worker"),
        .testTarget(name: "WorkerTests", dependencies: ["Worker"]),
    ]
)
"""
        recipe, argv, declarations = ci._swift_package_target_recipe(
            "Tests/WorkerTests/Nested/WorkerTests.swift", manifest, {"test_target": "WorkerTests"})
        self.assertEqual(recipe, "swift-package-test-target")
        self.assertEqual(argv, ["swift", "test", "--filter", r"^WorkerTests\."])
        self.assertIn("Package.swift:testTarget:WorkerTests", declarations)
        for raw in (
            manifest.replace(b".testTarget", b".target"),
            manifest.replace(b'.testTarget(name: "WorkerTests", dependencies: ["Worker"])',
                             b'.testTarget(name: "WorkerTests", path: "Other")'),
            manifest.replace(b'.testTarget(name: "WorkerTests", dependencies: ["Worker"])',
                             b'// .testTarget(name: "WorkerTests"),'),
            manifest.replace(b'let package', b'var package'),
            manifest + b'\npackage.targets = []',
            manifest.replace(b'.target(name: "Worker")', b'.target(name: "workertests")'),
            manifest.replace(b'"WorkerTests"', b'"Worker-Tests"'),
            manifest.replace(b'.target(name: "Worker")', b'/* .target(name: "Worker") */'),
            manifest.replace(b'    dependencies: [],', b'    dependencies: deps,'),
            manifest.replace(b'// static package\n', b'// static package\x0b'),
            manifest.replace(b'// static package\n', b'// static package\xe2\x80\xa8'),
            manifest.replace(b'// static package\n', b'// static package\r'),
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(ci.RouteError):
                    ci._swift_package_target_recipe("Tests/WorkerTests/WorkerTests.swift", raw, {})
        for path, options in (
            ("Tests/WorkerTests.swift", {}),
            ("Tests/OtherTests/WorkerTests.swift", {}),
            ("Tests/WorkerTests/WorkerTests.swift", {"test_target": "OtherTests"}),
            ("Tests/WorkerTests/WorkerTests.swift", {"scheme": "Example"}),
        ):
            with self.subTest(path=path, options=options):
                with self.assertRaises(ci.RouteError):
                    ci._swift_package_target_recipe(path, manifest, options)

    def test_swift_package_committed_boundary_and_proposal(self):
        from unittest.mock import patch
        cfg = LightweightFoundationTests.cfg("swift-package")
        cfg["adapter_options"] = {"root": "pkg", "test_target": "WorkerTests"}
        paths = ["pkg/Sources/Worker/Worker.swift", "pkg/Tests/WorkerTests/WorkerTests.swift"]
        manifest = "pkg/Package.swift"
        raw = b'// swift-tools-version: 5.9\nimport PackageDescription\nlet package = Package(name: "X", targets: [.testTarget(name: "WorkerTests")])'
        cls = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest")
        def read(repo, head, path, inventory):
            if path not in inventory:
                raise ci.RouteError("TARGET_NOT_REGULAR_HEAD_BLOB")
            return raw if path == manifest else b"import XCTest\n"
        with patch.object(ci, "_read_target_blob", side_effect=read) as mocked:
            p = ci.lightweight_target_preview(cfg, cls, paths + [manifest], Path("."), "b"*40)
        self.assertEqual(mocked.call_count, 2)
        self.assertTrue(all(x["status"] == "STATIC_RECIPE_PROPOSED" for x in p["target_proposals"]))
        proposal = p["target_proposals"][0]["proposal"]
        self.assertEqual(proposal["target_scope"], "test-target")
        self.assertEqual(proposal["argv"], ["swift", "test", "--filter", r"^WorkerTests\."])
        self.assertEqual(proposal["cwd"], "pkg")
        self.assertEqual([b["path"] for b in proposal["evidence_blobs"]], [paths[1], manifest])
        self.assertFalse(proposal["coverage_proven"])
        self.assertFalse(proposal["runtime_discovery_verified"])
        self.assertEqual(proposal["execution_authority"], "NONE")
        for alternate in ("pkg/Package@swift-6.swift", "pkg/Tests/Package.swift",
                          "pkg/Tests/WorkerTests/Package.swift", "pkg/package.swift",
                          "PKG/tests/WorkerTests/PACKAGE.swift"):
            for special in (False, True):
                with patch.object(ci, "_read_target_blob", side_effect=read):
                    p = ci.lightweight_target_preview(
                        cfg, cls, paths + [manifest] + ([] if special else [alternate]),
                        Path("."), "b"*40, nonregular_paths=[alternate] if special else [])
                self.assertTrue(all(x["status"] == "SWIFT_PACKAGE_MANIFEST_BOUNDARY_REQUIRES_REVIEW"
                                    and x["proposal"] is None for x in p["target_proposals"]))
        with patch.object(ci, "_read_target_blob", side_effect=read):
            p = ci.lightweight_target_preview(cfg, cls, paths, Path("."), "b"*40,
                                               nonregular_paths=[manifest])
        self.assertTrue(all(x["status"] == "TARGET_NOT_REGULAR_HEAD_BLOB"
                            and x["proposal"] is None for x in p["target_proposals"]))

    def test_swift_package_cli_committed_tree_and_deferred_gates(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            cfg = LightweightFoundationTests.cfg("swift-package")
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
            source = repo / "Sources/Worker/Worker.swift"
            source.parent.mkdir(parents=True)
            source.write_text("struct Worker {}\n")
            candidate = repo / "Tests/WorkerTests/WorkerTests.swift"
            candidate.parent.mkdir(parents=True)
            candidate.write_text("import XCTest\nfinal class WorkerTests: XCTestCase {}\n")
            manifest = repo / "Package.swift"
            manifest.write_text('// swift-tools-version: 5.9\nimport PackageDescription\n'
                                'let package = Package(name: "X", targets: ['
                                '.target(name: "Worker"), .testTarget(name: "WorkerTests", '
                                'dependencies: ["Worker"])])\n')
            committed = manifest.read_bytes()
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            source.write_text("struct Worker { let x = 1 }\n")
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            manifest.write_text("not a valid manifest")
            candidate.write_text("not a valid test file")
            def invoke(*flags):
                proc = subprocess.run([sys.executable, str(SCRIPT), "lightweight-targets",
                                       "--repo-root", d, "--base", base, "--head", head, *flags],
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                return json.loads(proc.stdout)
            report = invoke()
            row = report["target_proposals"][0]
            self.assertEqual(row["status"], "STATIC_RECIPE_PROPOSED")
            self.assertEqual(row["proposal"]["target_scope"], "test-target")
            import hashlib
            self.assertEqual(row["proposal"]["evidence_blobs"][1]["sha256"],
                             hashlib.sha256(committed).hexdigest())
            self.assertFalse(report["execution_allowed"])
            self.assertEqual(report["test_status"], "NOT_RUN")
            for flags, status in ((["--source-trust", "fork"], "FORK_TARGET_REVIEW_REQUIRED"),
                                  (["--stage", "draft"], "DEFERRED")):
                row = invoke(*flags)["target_proposals"][0]
                self.assertEqual(row["status"], status)
                self.assertIsNone(row["proposal"])

    @staticmethod
    def xcode_fixture():
        project = b'''// !$*UTF8*$!
{
    objects = {
        A00000000000000000000001 = {isa = PBXProject; mainGroup = G00000000000000000000001; targets = (T00000000000000000000001,); projectRoot = ""; projectDirPath = ""; buildConfigurationList = C00000000000000000000001;};
        T00000000000000000000001 = {isa = PBXNativeTarget; name = WorkerTests; productType = "com.apple.product-type.bundle.unit-test"; productReference = F00000000000000000000002; buildPhases = (S00000000000000000000001,); buildConfigurationList = C00000000000000000000001;};
        G00000000000000000000001 = {isa = PBXGroup; sourceTree = "<group>"; children = (G00000000000000000000002,);};
        G00000000000000000000002 = {isa = PBXGroup; sourceTree = "<group>"; path = Tests; children = (F00000000000000000000001,);};
        F00000000000000000000001 = {isa = PBXFileReference; sourceTree = "<group>"; path = WorkerTests.swift; lastKnownFileType = sourcecode.swift;};
        F00000000000000000000002 = {isa = PBXFileReference; sourceTree = BUILT_PRODUCTS_DIR; path = WorkerTests.xctest;};
        S00000000000000000000001 = {isa = PBXSourcesBuildPhase; runOnlyForDeploymentPostprocessing = 0; files = (B00000000000000000000001,);};
        B00000000000000000000001 = {isa = PBXBuildFile; fileRef = F00000000000000000000001;};
        C00000000000000000000001 = {isa = XCConfigurationList; buildConfigurations = (C00000000000000000000002,);};
        C00000000000000000000002 = {isa = XCBuildConfiguration; name = Debug; buildSettings = {OTHER = "opaque \\\\ content";};};
    };
    rootObject = A00000000000000000000001;
}
'''
        scheme = b'''<?xml version="1.0" encoding="UTF-8"?>
<Scheme><TestAction buildConfiguration="Debug"><Testables>
<TestableReference skipped="NO"><BuildableReference BuildableIdentifier="primary"
BlueprintIdentifier="T00000000000000000000001" BlueprintName="WorkerTests"
BuildableName="WorkerTests.xctest" ReferencedContainer="container:Worker.xcodeproj"/>
</TestableReference></Testables></TestAction></Scheme>'''
        return project, scheme

    def test_xcode_classic_target_membership(self):
        project, scheme = self.xcode_fixture()
        identity = ("Worker.xcodeproj", "Worker", "WorkerTests")
        members, target_id, configuration = ci._xcode_static_target(project, scheme, identity)
        self.assertEqual(members, {"tests/workertests.swift": "Tests/WorkerTests.swift"})
        self.assertEqual(target_id, "T00000000000000000000001")
        self.assertEqual(configuration, "Debug")
        for modified in (
            project.replace(b"projectRoot = \"\";", b"projectRoot = Other;"),
            project.replace(b"bundle.unit-test", b"application"),
            project.replace(b"fileRef = F000", b"platformFilter = ios; fileRef = F000"),
            project.replace(b"name = WorkerTests;", b"name = WorkerTests; fileSystemSynchronizedGroups = (G00000000000000000000002,);"),
            project.replace(b"path = Tests;", b"path = ../Tests;"),
            project.replace(b"name = Debug;", b"name = Debug; name = Release;"),
            project.replace(b"buildSettings = {", b"buildSettings = {EXCLUDED_SOURCE_FILE_NAMES = WorkerTests.swift;"),
            project.replace(b"buildSettings = {", b"baseConfigurationReference = F00000000000000000000001; buildSettings = {"),
            project.replace(b"isa = PBXProject;", b'isa = PBXProject; "i\\sa" = PBXProject;'),
            project.replace(b"// !$*UTF8*$!\n", b"// !$*UTF8*$!\xe2\x80\xa8"),
            project.replace(b"children = (F00000000000000000000001,);", b"children = (F00000000000000000000001,F00000000000000000000001,);"),
            project.replace(b"sourceTree = \"<group>\";", b"sourceTree = SOURCE_ROOT;"),
        ):
            with self.subTest(project=modified):
                with self.assertRaises(ci.RouteError):
                    ci._xcode_static_target(modified, scheme, identity)
        for modified in (
            scheme.replace(b'skipped="NO"', b'skipped="YES"'),
            scheme.replace(b'</TestableReference>', b'<SkippedTests/></TestableReference>'),
            scheme.replace(b'</Testables>', b'</Testables><TestPlans/>'),
            scheme.replace(b'container:Worker.xcodeproj', b'container:Other.xcodeproj'),
            scheme.replace(b'buildConfiguration="Debug"', b'buildConfiguration="Release"'),
            b'<!DOCTYPE Scheme [<!ENTITY foo "bar">]>' + scheme,
            scheme.replace(b"<Scheme>", b"<?other instruction?><Scheme>"),
            b'\xff',
        ):
            with self.subTest(scheme=modified):
                with self.assertRaises(ci.RouteError):
                    ci._xcode_static_target(project, modified, identity)
        for options in ({}, {"project": "../Worker.xcodeproj", "scheme": "Worker", "test_target": "WorkerTests"},
                        {"project": "Worker.xcodeproj", "scheme": "Worker", "test_target": "-bad"}):
            with self.assertRaises(ci.RouteError):
                ci._xcode_adapter_identity(options)

    def test_xcode_preview_membership_and_committed_evidence(self):
        from unittest.mock import patch
        cfg = LightweightFoundationTests.cfg("swift-xcode")
        cfg["adapter_options"] = {"root": "app", "project": "Worker.xcodeproj",
                                  "scheme": "Worker", "test_target": "WorkerTests"}
        project, scheme = self.xcode_fixture()
        project_path = "app/Worker.xcodeproj/project.pbxproj"
        scheme_path = "app/Worker.xcodeproj/xcshareddata/xcschemes/Worker.xcscheme"
        paths = ["app/Sources/Worker.swift", "app/Tests/WorkerTests.swift"]
        inventory = paths + [project_path, scheme_path]
        cls = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest")
        def read(repo, head, path, inventory):
            if path not in inventory:
                raise ci.RouteError("TARGET_NOT_REGULAR_HEAD_BLOB")
            return {project_path: project, scheme_path: scheme}.get(path, b"import XCTest\n")
        with patch.object(ci, "_read_target_blob", side_effect=read) as mocked:
            report = ci.lightweight_target_preview(cfg, cls, inventory, Path("."), "b"*40)
        self.assertEqual(mocked.call_count, 3)
        self.assertTrue(all(x["status"] == "STATIC_RECIPE_PROPOSED" for x in report["target_proposals"]))
        proposal = report["target_proposals"][0]["proposal"]
        self.assertEqual(proposal["argv"], ["xcodebuild", "-project", "./Worker.xcodeproj", "-scheme",
                                         "Worker", "-configuration", "Debug", "-only-testing:WorkerTests", "test"])
        self.assertEqual(proposal["target_scope"], "test-target")
        self.assertEqual(proposal["runtime_parameters_required"], ["destination", "runner", "build_settings"])
        self.assertEqual([x["path"] for x in proposal["evidence_blobs"]], [paths[1], project_path, scheme_path])
        self.assertFalse(proposal["runtime_discovery_verified"])
        self.assertFalse(proposal["coverage_proven"])
        self.assertEqual(proposal["execution_authority"], "NONE")
        self.assertFalse(report["execution_allowed"])
        for special in (False, True):
            alias = "app/Worker.xcodeproj/xcuserdata/user.xcuserdatad/xcschemes/Worker.xcscheme"
            with patch.object(ci, "_read_target_blob", side_effect=read):
                report = ci.lightweight_target_preview(cfg, cls, inventory + ([] if special else [alias]),
                    Path("."), "b"*40, nonregular_paths=[alias] if special else [])
            self.assertTrue(all(x["status"] == "XCODE_PROJECT_SCHEME_BOUNDARY_AMBIGUOUS"
                                for x in report["target_proposals"]))
        for stage, trust, status in (("draft", "internal", "DEFERRED"), ("ready", "fork", "FORK_TARGET_REVIEW_REQUIRED")):
            with patch.object(ci, "_read_target_blob") as mocked:
                report = ci.lightweight_target_preview(cfg, cls, inventory, Path("."), "b"*40,
                                                       stage=stage, source_trust=trust)
            mocked.assert_not_called()
            self.assertTrue(all(x["status"] == status and x["proposal"] is None for x in report["target_proposals"]))
        with patch.object(ci, "_read_target_blob", side_effect=read):
            report = ci.lightweight_target_preview(cfg, cls, inventory, Path("."), "b"*40,
                                                   nonregular_paths=[scheme_path])
        self.assertTrue(all(x["status"] == "TARGET_NOT_REGULAR_HEAD_BLOB" for x in report["target_proposals"]))
        other = ["app/Sources/Worker.swift", "app/OtherTests/WorkerTests.swift"]
        cls = ci.classification_preview(cfg, other, "a"*40, "b"*40, "digest")
        with patch.object(ci, "_read_target_blob", side_effect=read):
            report = ci.lightweight_target_preview(cfg, cls, other + [project_path, scheme_path], Path("."), "b"*40)
        self.assertTrue(all(x["status"] == "XCODE_CANDIDATE_NOT_IN_TARGET_SOURCES" for x in report["target_proposals"]))

    def test_xcode_cli_reads_only_committed_project_scheme_and_candidate(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            cfg = LightweightFoundationTests.cfg("swift-xcode")
            cfg["adapter_options"] = {"project": "Worker.xcodeproj", "scheme": "Worker",
                                      "test_target": "WorkerTests"}
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
            source = repo / "Sources/Worker.swift"
            candidate = repo / "Tests/WorkerTests.swift"
            project_path = repo / "Worker.xcodeproj/project.pbxproj"
            scheme_path = repo / "Worker.xcodeproj/xcshareddata/xcschemes/Worker.xcscheme"
            for path in (source, candidate, project_path, scheme_path):
                path.parent.mkdir(parents=True, exist_ok=True)
            project, scheme = self.xcode_fixture()
            project_path.write_bytes(project)
            scheme_path.write_bytes(scheme)
            source.write_text("struct Worker {}\n")
            candidate.write_text("import XCTest\nfinal class WorkerTests: XCTestCase {}\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            source.write_text("struct Worker { let x = 1 }\n")
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            project_path.write_text("invalid local project")
            scheme_path.write_text("invalid local scheme")
            def invoke(*flags):
                proc = subprocess.run([sys.executable, str(SCRIPT), "lightweight-targets",
                                       "--repo-root", d, "--base", base, "--head", head, *flags],
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                return json.loads(proc.stdout)
            report = invoke()
            proposal = report["target_proposals"][0]["proposal"]
            self.assertEqual(report["target_proposals"][0]["status"], "STATIC_RECIPE_PROPOSED")
            self.assertEqual(proposal["head"], head)
            self.assertEqual(proposal["execution_authority"], "NONE")
            import hashlib
            self.assertEqual([item["sha256"] for item in proposal["evidence_blobs"][1:]],
                             [hashlib.sha256(project).hexdigest(), hashlib.sha256(scheme).hexdigest()])
            self.assertFalse(report["execution_allowed"])
            self.assertEqual(report["test_status"], "NOT_RUN")
            for flags, status in ((["--source-trust", "fork"], "FORK_TARGET_REVIEW_REQUIRED"),
                                  (["--stage", "draft"], "DEFERRED")):
                row = invoke(*flags)["target_proposals"][0]
                self.assertEqual(row["status"], status)
                self.assertIsNone(row["proposal"])

    @staticmethod
    def shell_cfg(runner="bash", target="tests/test_worker.sh"):
        cfg = LightweightFoundationTests.cfg("shell")
        cfg["tests"] = [{"id": "shell-unit", "tier": "V1", "scope": "module",
                         "paths": ["src/worker.sh", target], "runner": ["ubuntu-latest"],
                         "command": [runner, "./" + target], "fork_safe": True}]
        return cfg

    def test_shell_literal_selected_lane_and_interpreter(self):
        for runner, target, raw, recipe in (
            ("bash", "tests/test_worker.sh", b"#!/usr/bin/env bash\nset -eu\n", "shell-script-file"),
            ("sh", "tests/worker_test.sh", b"#!/bin/sh\n", "shell-script-file"),
            ("bats", "tests/worker.bats", b"#!/usr/bin/env bats\n", "bats-test-file"),
        ):
            cfg = self.shell_cfg(runner, target)
            selected = [{"id": "shell-unit", "matched_files": ["src/worker.sh", target]}]
            result = ci._shell_target_recipe(target, raw, cfg, selected, {target}, ".")
            self.assertEqual(result, (recipe, [runner, "./" + target],
                                      ["catalog:lane:shell-unit", "interpreter:" + runner], "shell-unit"))
            for invalid in (b"", b"#!/usr/bin/env -S bash -e\n", b"#!/bin/zsh\n",
                            b"#!/bin/bash\r\n", b"\x00#!/bin/bash\n"):
                with self.subTest(runner=runner, invalid=invalid):
                    with self.assertRaises(ci.RouteError):
                        ci._shell_target_recipe(target, invalid, cfg, selected, {target}, ".")
            for overrides in (
                {"command": [runner, "-c", "true"]},
                {"command": [runner, "./" + target, "extra"]},
                {"command": ["env", runner, "./" + target]},
                {"command": [runner, "./tests"]},
                {"scope": "full"},
                {"tier": "V0"},
                {"cwd": "other"},
                {"setup": [["true"]]},
                {"requires": ["setup"]},
            ):
                changed = self.shell_cfg(runner, target)
                changed["tests"][0].update(overrides)
                with self.assertRaises(ci.RouteError):
                    ci._shell_target_recipe(target, raw, changed, selected, {target}, ".")
            with self.assertRaisesRegex(ci.RouteError, "SHELL_EXPLICIT_SINGLE_FILE_LANE_REQUIRED"):
                ci._shell_target_recipe(target, raw, cfg, [], {target}, ".")
            with self.assertRaisesRegex(ci.RouteError, "SHELL_TARGET_PATH_AMBIGUOUS"):
                ci._shell_target_recipe(target, raw, cfg, selected, {target, target.upper()}, ".")
            cfg["tests"].append(dict(cfg["tests"][0], id="shell-other"))
            with self.assertRaisesRegex(ci.RouteError, "SHELL_TARGET_LANE_AMBIGUOUS"):
                ci._shell_target_recipe(target, raw, cfg, selected + [
                    {"id": "shell-other", "matched_files": [target]}], {target}, ".")

    def test_shell_preview_bats_and_shell_lanes(self):
        from unittest.mock import patch
        for runner, target, raw in (("bash", "tests/test_worker.sh", b"#!/bin/bash\n"),
                                    ("bats", "tests/worker.bats", b"#!/usr/bin/env bats\n")):
            cfg = self.shell_cfg(runner, target)
            paths = ["src/worker.sh", target]
            cls = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest")
            with patch.object(ci, "_read_target_blob", return_value=raw) as mocked:
                p = ci.lightweight_target_preview(cfg, cls, paths, Path("."), "b"*40)
            self.assertEqual(mocked.call_count, 1)
            self.assertEqual(len(p["target_proposals"]), 2)
            self.assertTrue(all(x["status"] == "STATIC_RECIPE_PROPOSED" for x in p["target_proposals"]))
            proposal = p["target_proposals"][0]["proposal"]
            self.assertEqual(proposal["declared_lane_id"], "shell-unit")
            self.assertEqual(proposal["target_scope"], "test-file")
            self.assertEqual(proposal["execution_authority"], "NONE")
            self.assertFalse(proposal["runtime_discovery_verified"])
            self.assertFalse(proposal["coverage_proven"])
            self.assertFalse(p["execution_allowed"])
            for stage, trust in (("draft", "internal"), ("ready", "fork")):
                with patch.object(ci, "_read_target_blob") as mocked:
                    p = ci.lightweight_target_preview(cfg, cls, paths, Path("."), "b"*40,
                                                       stage=stage, source_trust=trust)
                mocked.assert_not_called()
                self.assertTrue(all(x["proposal"] is None for x in p["target_proposals"]))
            cfg["tests"][0]["paths"] = [target]
            with patch.object(ci, "_read_target_blob", return_value=raw):
                p = ci.lightweight_target_preview(cfg, cls, paths, Path("."), "b"*40)
            by_path = {row["path"]: row for row in p["target_proposals"]}
            self.assertIsNone(by_path["src/worker.sh"]["proposal"])
            self.assertEqual(by_path[target]["status"], "STATIC_RECIPE_PROPOSED")
            # Another selected lane cannot authorize a shell proposal for a
            # changed path that the declaring shell lane did not match.
            cfg["tests"].append({"id": "other-unit", "tier": "V1", "scope": "module",
                                 "paths": ["src/worker.sh"], "runner": ["ubuntu-latest"],
                                 "command": ["true"], "fork_safe": True})
            with patch.object(ci, "_read_target_blob", return_value=raw):
                p = ci.lightweight_target_preview(cfg, cls, paths, Path("."), "b"*40)
            by_path = {row["path"]: row for row in p["target_proposals"]}
            self.assertEqual(by_path["src/worker.sh"]["status"], "SHELL_LANE_PATH_NOT_SELECTED")
            self.assertIsNone(by_path["src/worker.sh"]["proposal"])
            self.assertEqual(by_path[target]["status"], "STATIC_RECIPE_PROPOSED")
            with patch.object(ci, "_read_target_blob") as mocked:
                p = ci.lightweight_target_preview(cfg, cls, paths, Path("."), "b"*40,
                                                   nonregular_paths=[target])
            mocked.assert_not_called()
            self.assertTrue(all(row["proposal"] is None for row in p["target_proposals"]))

    def test_shell_root_and_explicit_command_semantics(self):
        cfg = self.shell_cfg()
        cfg["adapter_options"] = {"root": "pkg"}
        cfg["tests"][0].update(cwd="pkg", command=["bash", "tests/test_worker.sh"])
        selected = [{"id": "shell-unit", "matched_files": ["pkg/src/worker.sh"]}]
        raw = b"#!/bin/bash\n"
        self.assertEqual(ci._shell_target_recipe("tests/test_worker.sh", raw, cfg, selected,
                         {"pkg/tests/test_worker.sh"}, "pkg")[1], ["bash", "./tests/test_worker.sh"])
        cfg["tests"][0]["command"] = ["bash", "test_worker.sh"]
        with self.assertRaisesRegex(ci.RouteError, "SHELL_EXPLICIT_SINGLE_FILE_LANE_REQUIRED"):
            ci._shell_target_recipe("test_worker.sh", raw, cfg, selected, {"pkg/test_worker.sh"}, "pkg")
        cfg["tests"][0]["command"] = ["bash", "./test_worker.sh"]
        self.assertEqual(ci._shell_target_recipe("test_worker.sh", raw, cfg, selected,
                         {"pkg/test_worker.sh"}, "pkg")[1], ["bash", "./test_worker.sh"])
        cfg["adapter_options"]["scheme"] = "unused"
        with self.assertRaisesRegex(ci.RouteError, "SHELL_ADAPTER_OPTIONS_REQUIRE_REVIEW"):
            ci._shell_target_recipe("test_worker.sh", raw, cfg, selected, {"pkg/test_worker.sh"}, "pkg")

    def test_shell_cli_reads_committed_file_never_runs_script(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(self.shell_cfg()))
            source = repo / "src/worker.sh"
            target = repo / "tests/test_worker.sh"
            source.parent.mkdir()
            target.parent.mkdir()
            source.write_text("#!/bin/bash\nx=1\n")
            target.write_text("#!/bin/bash\ntouch EXECUTED\n")
            committed = target.read_bytes()
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            source.write_text("#!/bin/bash\nx=2\n")
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            target.write_text("invalid local script")
            proc = subprocess.run([sys.executable, str(SCRIPT), "lightweight-targets",
                                   "--repo-root", d, "--base", base, "--head", head],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            row = p["target_proposals"][0]
            self.assertEqual(row["status"], "STATIC_RECIPE_PROPOSED")
            self.assertEqual(row["proposal"]["head"], head)
            self.assertEqual(row["proposal"]["evidence_blobs"][0]["sha256"],
                             hashlib.sha256(committed).hexdigest())
            self.assertFalse(p["execution_allowed"])
            self.assertEqual(p["test_status"], "NOT_RUN")
            self.assertFalse((repo / "EXECUTED").exists())

    def test_unverified_adapters_and_ambiguous_candidates_do_not_propose(self):
        for adapter, path, inventory, status in (
            ("swift-xcode", "Sources/Worker.swift", ["Tests/WorkerTests.swift"], "XCODE_EXPLICIT_PROJECT_SCHEME_TARGET_REQUIRED"),
            ("shell", "src/worker.sh", ["tests/test_worker.sh"], "SHELL_EXPLICIT_SINGLE_FILE_LANE_REQUIRED"),
            ("python-pytest", "src/worker.py", ["tests/test_worker.py", "other/tests/test_worker.py"], "AMBIGUOUS_TEST_CANDIDATES"),
        ):
            cfg = LightweightFoundationTests.cfg(adapter)
            cls = ci.classification_preview(cfg, [path], "a"*40, "b"*40, "digest")
            p = ci.lightweight_target_preview(cfg, cls, inventory, Path("."), "b"*40)
            self.assertEqual(p["target_proposals"][0]["status"], status)
            self.assertIsNone(p["target_proposals"][0]["proposal"])

class CoverageAuditPreviewTests(unittest.TestCase):
    @staticmethod
    def audit(cfg, paths, inventory=(), events=None, **kwargs):
        if events is None:
            events = {p: [{"status": "modified", "git_status": "M"}] for p in paths}
        cls = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "digest",
                                        change_events=events)
        return ci.coverage_audit_preview(cfg, cls, inventory, Path("."), "b"*40, **kwargs)

    def test_domain_contract_consumer_and_minimum_level_obligations(self):
        cfg = DomainPlanPreviewTests.cfg()
        paths = ["api/rfq.json", "docs/plan.md", "rogue.py"]
        p = self.audit(cfg, paths)
        by = {row["path"]: row for row in p["path_audit"]}
        contract = by["api/rfq.json"]
        self.assertEqual(contract["minimum_level"], "V2")
        self.assertEqual(contract["consumer_domains"], ["publication"])
        self.assertEqual({row["domain"]: row["declared_lanes"] for row in contract["obligations"]},
                         {"rfq": ["rfq-domain", "rfq-publication"], "publication": ["rfq-publication"]})
        self.assertEqual(contract["routing_status"], "DECLARED_COVERED")
        self.assertEqual(by["docs/plan.md"]["routing_status"], "DOCUMENTATION_CANDIDATE")
        self.assertEqual(by["rogue.py"]["routing_status"], "UNRESOLVED")
        self.assertEqual(p["routing_counts"], {"declared_covered": 1, "missing": 0,
            "unresolved": 1, "documentation_candidate": 1, "deferred": 0})
        p = self.audit(cfg, ["api/rfq.json"], stage="milestone")
        self.assertEqual(p["path_audit"][0]["routing_status"], "MISSING")
        self.assertEqual([x["domain"] for x in p["path_audit"][0]["obligations"]
                          if x["routing_status"] == "MISSING"], ["publication"])
        self.assertNotIn("full", p["selected_lane_ids"])
        self.assertEqual(p["runtime_coverage"], "UNVERIFIED")
        self.assertEqual(p["test_validity"], "UNVERIFIED")
        self.assertEqual(p["test_status"], "NOT_RUN")
        self.assertFalse(p["execution_allowed"])
        self.assertFalse(p["full_suite_claim"])

    def test_status_specific_coverage_and_duplicate_invocations_never_pruned(self):
        cfg = LightweightFoundationTests.cfg()
        def lane(name, paths, **extra):
            return {"id": name, "tier": "V1", "scope": "module", "paths": paths,
                    "runner": ["ubuntu-latest"], "command": ["python3", "-m", "pytest"],
                    "fork_safe": True, **extra}
        cfg["tests"] = [lane("a", ["src/a.py"], change_statuses=["modified"]),
                        lane("b", ["src/a.py", "src/b.py"], supersedes=["a"]),
                        lane("c", ["src/c.py"], change_statuses=["modified"]),
                        lane("d", ["src/a.py"], supersedes=["b"])]
        paths = ["src/a.py", "src/b.py", "src/c.py"]
        events = {p: [{"status": "modified", "git_status": "M"},
                      {"status": "added", "git_status": "A"}] for p in paths}
        p = self.audit(cfg, paths, events=events)
        by = {row["path"]: row for row in p["path_audit"]}
        c = by["src/c.py"]
        self.assertEqual(c["routing_status"], "MISSING")
        self.assertEqual({o["status"]: o["declared_lanes"] for o in c["obligations"]},
                         {"added": [], "modified": ["c"]})
        self.assertEqual(p["duplicate_invocation_reviews"], [{"lanes": ["a", "b", "c", "d"],
            "status": "IDENTICAL_DECLARED_INVOCATION_REVIEW", "same_affected_obligations": False,
            "same_matched_units": False, "pruning_allowed": False}])
        by_edge = {(r["lane"], r["supersedes"]): r for r in p["supersedes_reviews"]}
        self.assertEqual(by_edge["b", "a"]["status"], "SEMANTIC_EQUIVALENCE_UNVERIFIED")
        self.assertEqual(by_edge["d", "b"]["status"], "AFFECTED_OBLIGATION_GAP")
        self.assertEqual(by_edge["d", "b"]["missing_obligation_count"], 2)
        self.assertEqual(p["selected_lane_ids"], ["a", "b", "c", "d"])
        self.assertEqual(p["pruned_lane_ids"], [])
        self.assertEqual(p["obligation_counts"], {"declared_covered": 5, "missing": 1})
        self.assertEqual(p["audit_status"], "REVIEW_REQUIRED")
        self.assertEqual(by_edge["d", "b"]["missing_matched_unit_count"], 2)
        cfg["tests"].append(lane("e", ["src/b.py"], requires=["a"]))
        p = self.audit(cfg, paths, events=events)
        self.assertEqual(next(r for r in p["supersedes_reviews"] if r["lane"] == "b")["status"],
                         "REQUIRED_PREREQUISITE")
        self.assertFalse(any(r["pruning_allowed"] for r in p["supersedes_reviews"]))

    def test_lightweight_static_candidate_does_not_satisfy_routing_or_runtime(self):
        from unittest.mock import patch
        cfg = LightweightFoundationTests.cfg()
        path = "src/worker.py"
        inventory = [path, "tests/test_worker.py"]
        with patch.object(ci, "_read_target_blob", return_value=b"def test_worker():\n    assert True\n"):
            p = self.audit(cfg, [path], inventory)
        row = p["path_audit"][0]
        self.assertEqual(row["routing_status"], "MISSING")
        self.assertEqual(row["candidate"]["status"], "STATIC_RECIPE_PROPOSED")
        self.assertFalse(row["candidate"]["coverage_proven"])
        self.assertNotIn("argv", row["candidate"])
        self.assertEqual(row["runtime_coverage"], "UNVERIFIED")
        for stage, trust in (("draft", "internal"), ("ready", "fork")):
            with patch.object(ci, "_read_target_blob") as mocked:
                p = self.audit(cfg, [path], inventory, stage=stage, source_trust=trust)
            mocked.assert_not_called()
            self.assertIn(p["path_audit"][0]["candidate"]["status"],
                          ("DEFERRED", "FORK_TARGET_REVIEW_REQUIRED"))
            self.assertFalse(p["execution_allowed"])
        p = self.audit(cfg, [path], events={})
        self.assertEqual(p["path_audit"][0]["routing_status"], "UNRESOLVED")

    def test_below_minimum_and_prerequisite_not_coverage_and_noop(self):
        cfg = LightweightFoundationTests.cfg()
        cfg["classification"] = {"SECURITY": ["src/auth.py"]}
        cfg["tests"] = [
            {"id": "setup", "tier": "V1", "scope": "focused", "paths": ["src/auth.py"],
             "runner": ["ubuntu-latest"], "command": ["true"], "fork_safe": True},
            {"id": "low", "tier": "V1", "scope": "module", "paths": ["src/auth.py"],
             "runner": ["ubuntu-latest"], "command": ["true"], "fork_safe": True,
             "requires": ["setup"]},
            {"id": "other", "tier": "V2", "scope": "module", "paths": ["src/other.py"],
             "runner": ["ubuntu-latest"], "command": ["true"], "fork_safe": True,
             "supersedes": ["low"]},
        ]
        p = self.audit(cfg, ["src/auth.py", "src/other.py"])
        by = {row["path"]: row for row in p["path_audit"]}
        o = by["src/auth.py"]["obligations"][0]
        self.assertEqual(o["declared_lanes"], [])
        self.assertEqual(o["below_minimum_lanes"], ["low"])
        self.assertEqual(o["routing_status"], "MISSING")
        self.assertEqual(p["supersedes_reviews"][0]["status"], "MATCHED_UNIT_GAP")
        self.assertEqual(p["supersedes_reviews"][0]["missing_obligation_count"], 0)
        self.assertEqual(p["supersedes_reviews"][0]["missing_matched_unit_count"], 1)
        self.assertEqual(next(x for x in p["lane_evidence"] if x["id"] == "setup")["matched_files"], [])
        p = self.audit(cfg, [])
        self.assertEqual(p["audit_status"], "NO_CHANGED_PATHS")
        self.assertEqual(p["obligation_counts"], {"declared_covered": 0, "missing": 0})
        self.assertEqual(p["selected_lane_ids"], [])
        self.assertEqual(self.audit(cfg, ["src/auth.py"], stage="draft")["audit_status"], "DEFERRED")
        cls = ci.classification_preview(cfg, [], "a"*40, "b"*40, "digest")
        for changes in ({"worktree_included": True}, {"mode": "domain"},
                        {"config_source": "LOCAL_FILE_PREVIEW"}, {"head": "c"*40}):
            with self.assertRaises(ci.RouteError):
                ci.coverage_audit_preview(cfg, dict(cls, **changes), [], Path("."), "b"*40)

    def test_cli_committed_read_only_and_legacy_isolation(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            cfg = LightweightFoundationTests.cfg()
            cfg["tests"] = [{"id": "unit", "tier": "V1", "scope": "module",
                "paths": ["src/**"], "runner": ["ubuntu-latest"],
                "command": ["python3", "-c", "open('EXECUTED','w').close()"]}]
            (repo / ".github").mkdir()
            config_path = repo / ".github/ci-capabilities-v2.json"
            config_path.write_text(json.dumps(cfg))
            (repo / "src").mkdir()
            (repo / "src/worker.py").write_text("x = 1\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            (repo / "src/worker.py").write_text("x = 2\n")
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            config_path.write_text("invalid local JSON")
            def invoke(mode, *flags):
                return subprocess.run([sys.executable, str(SCRIPT), mode, "--repo-root", d,
                                       "--base", base, "--head", head, *flags],
                                      capture_output=True, text=True)
            proc = invoke("coverage-audit")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            self.assertEqual(p["contract"], ci.COVERAGE_AUDIT_PREVIEW)
            self.assertEqual(p["head"], head)
            self.assertEqual(p["config_ref"], base)
            self.assertEqual(p["catalog_comparison"], "SAME_BYTES")
            self.assertFalse(p["catalog_changed_in_diff"])
            self.assertEqual(p["audit_status"], "DECLARATIONS_ONLY")
            self.assertEqual(p["path_audit"][0]["routing_status"], "DECLARED_COVERED")
            self.assertFalse((repo / "EXECUTED").exists())
            for flags in (["--worktree"], ["--config-source", "file"], ["--output", d+"/out"],
                          ["--github-output", d+"/out"], ["--preview-scope", "full"],
                          ["--require-complete-mapping"], ["--keep-going"], ["--jobs", "2"]):
                self.assertEqual(invoke("coverage-audit", *flags).returncode, 2, flags)
            self.assertFalse((repo / "out").exists())
            self.assertEqual(invoke("plan").returncode, 2)
            self.assertEqual(invoke("run", "--trusted-ref", "auto").returncode, 2)
            # Committed catalog drift remains visible even when source
            # mappings look sufficient; the dirty file is never the source.
            cfg["tests"][0]["paths"].append("src/new.py")
            config_path.write_text(json.dumps(cfg))
            git("add", "-A")
            git("commit", "-qm", "catalog change")
            head = git("rev-parse", "HEAD")
            proc = invoke("coverage-audit")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            self.assertEqual(p["catalog_comparison"], "DIFFERENT_BYTES")
            self.assertTrue(p["catalog_changed_in_diff"])
            self.assertEqual(p["audit_status"], "REVIEW_REQUIRED")
            self.assertNotEqual(p["head_catalog_sha256"], p["config_sha256"])
            proc = invoke("coverage-audit", "--config-source", "head")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            self.assertEqual(p["catalog_comparison"], "SAME_BYTES")
            self.assertEqual(p["audit_status"], "REVIEW_REQUIRED")
            self.assertEqual(p["config_ref"], head)
            config_path.write_text("invalid JSON")
            git("commit", "-qam", "invalid proposed catalog")
            head = git("rev-parse", "HEAD")
            proc = invoke("coverage-audit")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            self.assertEqual(p["catalog_comparison"], "HEAD_CATALOG_UNAVAILABLE_OR_INVALID")
            self.assertIsNone(p["head_catalog_sha256"])
            self.assertEqual(p["audit_status"], "REVIEW_REQUIRED")
            self.assertFalse((repo / "EXECUTED").exists())

class SkipPolicyPreviewTests(unittest.TestCase):
    def test_exact_case_conditions_and_failure_precedence(self):
        accepted = "a" * 40
        lane = "production-tests"
        policy = {"contract": "EG_SKIP_POLICY_V1", "accepted_ref": accepted,
                  "lane_id": lane, "rules": [
                      {"classname": "test_real", "name": "test_smoke", "condition": "runtime-unavailable"}]}
        good = '<testcase classname="test_unit" name="test_pass"/>'
        smoke = '<testcase classname="test_real" name="test_smoke"><skipped type="pytest.skip"/></testcase>'
        def evaluate(cases, *, conditions=None, exit_code=0, selected_policy=policy):
            return ci.skip_policy_preview("<testsuite>" + cases + "</testsuite>", selected_policy,
                                          accepted_ref=accepted, lane_id=lane,
                                          host_conditions={"runtime-unavailable": True} if conditions is None else conditions,
                                          command_exit_code=exit_code)
        r = evaluate(good + smoke)
        self.assertEqual(r["status"], "PARTIAL_SKIP_POLICY_MATCH_REPORTED")
        self.assertEqual(r["counts"]["skipped"], 1)
        self.assertEqual(r["allowed_skip_count"], 1)
        self.assertEqual(r["merge_readiness"], "UNVERIFIED")
        self.assertFalse(r["host_context_verified"])
        self.assertFalse(r["policy_provenance_verified"])
        self.assertEqual(r["command_exit_code"], 0)
        blocked = evaluate(good + smoke, conditions={"runtime-unavailable": False})
        self.assertEqual(blocked["status"], "SKIP_POLICY_REVIEW_REQUIRED")
        self.assertNotEqual(blocked["host_conditions_sha256"], r["host_conditions_sha256"])
        self.assertEqual(blocked["report_sha256"], r["report_sha256"])
        self.assertEqual(blocked["policy_sha256"], r["policy_sha256"])
        self.assertEqual(evaluate(good + smoke, exit_code=1)["command_exit_code"], 1)
        self.assertNotEqual(evaluate(good + smoke, selected_policy=dict(policy, rules=[]))["policy_sha256"],
                            r["policy_sha256"])
        self.assertEqual(evaluate(good + smoke, conditions={})["unknown_condition_count"], 1)
        self.assertEqual(evaluate(good)["missing_policy_case_count"], 1)
        self.assertEqual(evaluate(good + smoke.replace("pytest.skip", "pytest.xfail"))["denied_skip_count"], 1)
        self.assertEqual(evaluate(good + smoke.replace(' type="pytest.skip"', ""))["denied_skip_count"], 1)
        self.assertEqual(evaluate(good + smoke + smoke.replace("test_smoke", "test_other"))["denied_skip_count"], 1)
        self.assertEqual(evaluate(smoke)["status"], "NO_PASSING_TESTS")
        self.assertEqual(evaluate("")["status"], "NO_PASSING_TESTS")
        self.assertEqual(evaluate(good + smoke, exit_code=1)["status"], "COMMAND_OR_TEST_FAILURE")
        self.assertEqual(evaluate(good + smoke.replace('<skipped type="pytest.skip"/>', '<failure/>'))["status"],
                         "COMMAND_OR_TEST_FAILURE")
        passed = '<testcase classname="test_real" name="test_smoke"/>'
        self.assertEqual(evaluate(good + passed, conditions={"runtime-unavailable": False})["status"],
                         "NONEMPTY_PASS_REPORTED")
        self.assertEqual(evaluate(good + smoke, selected_policy=dict(policy, rules=[]))["denied_skip_count"], 1)

    def test_invalid_policy_and_report_are_rejected(self):
        accepted = "a" * 40
        policy = {"contract": "EG_SKIP_POLICY_V1", "accepted_ref": accepted,
                  "lane_id": "lane", "rules": [
                      {"classname": "C", "name": "case", "condition": "optional"}]}
        case = '<testcase classname="C" name="case"/>'
        def run(p=policy, report="<testsuite>" + case + "</testsuite>", conditions=None):
            return ci.skip_policy_preview(report, p, accepted_ref=accepted, lane_id="lane",
                                          host_conditions={"optional": True} if conditions is None else conditions,
                                          command_exit_code=0)
        for bad in (dict(policy, accepted_ref="b" * 40), dict(policy, lane_id="other"),
                    dict(policy, rules=policy["rules"] * 2), dict(policy, rules=[{}]),
                    dict(policy, extra=True)):
            with self.assertRaises(ci.RouteError):
                run(bad)
        with self.assertRaises(ci.RouteError):
            run(conditions={"optional": 1})
        with self.assertRaises(ci.RouteError):
            run(report="<testsuite>" + case * 2 + "</testsuite>")
        with self.assertRaises(ci.RouteError):
            run(report='<testsuite tests="2">' + case + "</testsuite>")

class RuntimeAuditPreviewTests(unittest.TestCase):
    @staticmethod
    def audit(ids=("unit",)):
        # Production runtime-audit recomputes this report from committed Git.
        return {"contract": ci.COVERAGE_AUDIT_PREVIEW, "stage": "ready",
                "source_trust": "internal", "config_source": "BASE_COMMIT_PREVIEW",
                "config_ref": "a"*40, "base": "a"*40, "head": "b"*40,
                "config_sha256": "c"*64, "catalog_comparison": "SAME_BYTES",
                "catalog_changed_in_diff": False, "selected_lane_ids": list(ids),
                "audit_status": "DECLARATIONS_ONLY", "routing_counts": {}}

    @staticmethod
    def evidence(audit, lanes):
        return {"contract": ci.RUNTIME_EVIDENCE_INPUT, "audit_sha256": ci._runtime_binding(audit),
                "tested_head": audit["head"], "run_id": "local-123", "attempt": 1, "lanes": lanes}

    @staticmethod
    def lane(lid, report, code=0):
        return {"id": lid, "exit_code": code, "junit_xml": report}

    def test_junit_recounts_flat_reports_and_never_claims_assertions(self):
        xml = ('<?xml version="1.0" encoding="UTF-8"?>'
               '<testsuites tests="4" failures="1" errors="1" skipped="1">'
               '<testsuite name="one" tests="2" failures="0" errors="0" skipped="1">'
               '<properties><property name="runner" value="sample"/></properties>'
               '<testcase name="pass" classname="a" assertions="0"/>'
               '<testcase name="skip" classname="a"><skipped message="xfail"/></testcase>'
               '</testsuite><testsuite tests="2"><testcase name="fail"><failure>hidden</failure></testcase>'
               '<testcase name="error"><error>hidden</error></testcase></testsuite></testsuites>')
        counts, digest = ci._junit_counts(xml)
        self.assertEqual(counts, {"tests": 4, "passed": 1, "failures": 1, "errors": 1, "skipped": 1})
        self.assertEqual(len(digest), 64)
        audit = self.audit()
        p = ci.runtime_audit_preview(audit, self.evidence(audit, [self.lane("unit", xml, 1)]))
        self.assertEqual(p["lane_reports"][0]["status"], "TEST_FAILURE_REPORTED")
        self.assertNotIn("hidden", json.dumps(p))
        self.assertEqual(p["runtime_coverage"], "UNVERIFIED")
        self.assertEqual(p["test_validity"], "UNVERIFIED")

    def test_zero_skip_failure_missing_and_pass_reports(self):
        cases = [
            (None, 0, "TEST_REPORT_MISSING"),
            (None, 1, "COMMAND_FAILED_REPORTED"),
            ("<testsuite/>", 0, "ZERO_TESTS_REPORTED"),
            ('<testsuite><testcase name="a"><skipped/></testcase></testsuite>', 0, "ALL_TESTS_SKIPPED_REPORTED"),
            ('<testsuite><testcase name="a"/><testcase name="b"><skipped/></testcase></testsuite>', 0, "PARTIAL_SKIP_REPORTED"),
            ('<testsuite><testcase name="a"><failure/></testcase></testsuite>', 0, "EXIT_REPORT_CONFLICT"),
            ('<testsuite><testcase name="a"><error/></testcase></testsuite>', 1, "TEST_FAILURE_REPORTED"),
            ('<testsuite><testcase name="a"/></testsuite>', 2, "COMMAND_FAILED_REPORTED"),
            ('<testsuite><testcase name="a"/></testsuite>', 0, "NONEMPTY_PASS_REPORTED"),
            ("not xml", 0, "INVALID_TEST_REPORT"),
        ]
        audit = self.audit()
        for xml, code, expected in cases:
            with self.subTest(expected=expected):
                p = ci.runtime_audit_preview(audit, self.evidence(audit, [self.lane("unit", xml, code)]))
                self.assertEqual(p["lane_reports"][0]["status"], expected)
                self.assertEqual(p["reported_execution_status"], "ALL_SELECTED_LANES_REPORT_NONEMPTY_PASS"
                                 if expected == "NONEMPTY_PASS_REPORTED" else "REVIEW_REQUIRED")
                self.assertEqual(p["evidence_origin"], "CALLER_SUPPLIED_UNVERIFIED")
                self.assertFalse(p["freshness_verified"])
                self.assertEqual(p["test_status"], "NOT_RUN")
                self.assertEqual(p["execution_authority"], "NONE")
                self.assertFalse(p["execution_allowed"])
                self.assertTrue(p["review_required"])
                self.assertFalse(p["full_suite_claim"])
                self.assertEqual(p["pruned_lane_ids"], [])
        p = ci.runtime_audit_preview(audit, self.evidence(audit, []))
        self.assertEqual(p["lane_reports"][0]["status"], "NO_LANE_REPORT")
        audit = self.audit(())
        self.assertEqual(ci.runtime_audit_preview(audit, self.evidence(audit, []))[
            "reported_execution_status"], "NO_SELECTED_LANES")

    def test_explicit_command_evidence_is_not_a_test_report(self):
        a = self.audit(("build", "unit"))
        a["lane_evidence"] = [{"id": "build", "evidence_kind": "command"}, {"id": "unit"}]
        xml = '<testsuite><testcase name="unit"/></testsuite>'
        for report, code, expected in ((None, 0, "NONTEST_COMMAND"),
                                        (xml, 0, "UNEXPECTED_TEST_REPORT"),
                                        (None, 7, "COMMAND_FAILED_REPORTED")):
            with self.subTest(expected=expected):
                p = ci.runtime_audit_preview(a, self.evidence(a, [
                    self.lane("build", report, code), self.lane("unit", xml)]))
                self.assertEqual(p["lane_reports"][0]["status"], expected)
                self.assertIsNone(p["lane_reports"][0]["counts"])
                self.assertEqual(p["reported_execution_status"],
                    "ALL_SELECTED_COMMAND_AND_TEST_EVIDENCE_REPORTED" if code == 0 and report is None
                    else "REVIEW_REQUIRED")
        a = self.audit(("build",))
        a["lane_evidence"] = [{"id": "build", "evidence_kind": "command"}]
        p = ci.runtime_audit_preview(a, self.evidence(a, [self.lane("build", None)]))
        self.assertEqual(p["reported_execution_status"], "ALL_SELECTED_NONTEST_COMMANDS_REPORTED")

    def test_invalid_junit_structures_and_duplicate_identities(self):
        for xml in (
            '<testsuite tests="2"><testcase name="a"/></testsuite>',
            '<testsuites failures="1"><testsuite><testcase name="a"/></testsuite></testsuites>',
            '<testsuite tests="01"><testcase name="a"/></testsuite>',
            '<testsuite><testcase name="a"/><testcase name="a"/></testsuite>',
            '<testsuite><testcase name="a"><failure/><skipped/></testcase></testsuite>',
            '<testsuite><testcase name="a" status="notrun"/></testsuite>',
            '<testsuite disabled="1"><testcase name="a"/></testsuite>',
            '<testsuite><testcase name="a"><rerunFailure/></testcase></testsuite>',
            '<testsuite><testsuite><testcase name="a"/></testsuite></testsuite>',
            '<testsuite><testcase name="a">not executed</testcase></testsuite>',
            '<testsuite><testcase name=" "/></testsuite>',
            '<testsuite><testcase name="a"><failure><other/></failure></testcase></testsuite>',
            '<!DOCTYPE testsuite [<!ENTITY x "bad">]><testsuite><testcase name="&x;"/></testsuite>',
            '<?xml version="1.0" encoding="UTF-16"?><testsuite/>',
            '\ufeff<testsuite/>', '<testsuite xmlns="urn:test"/>',
            '<testsuite><!-- comment --></testsuite>',
            'x' * (ci.JUNIT_REPORT_LIMIT + 1),
        ):
            with self.subTest(xml=xml[:100]):
                with self.assertRaises(ci.RouteError):
                    ci._junit_counts(xml)

    def test_runtime_identity_reuse_and_lane_validation(self):
        audit = self.audit(("a", "b"))
        xml = '<testsuite><testcase name="a"/></testsuite>'
        good = self.evidence(audit, [self.lane("a", xml), self.lane("b", xml)])
        p = ci.runtime_audit_preview(audit, good)
        self.assertEqual(p["repeated_report_lane_groups"], [["a", "b"]])
        self.assertEqual(p["reported_execution_status"], "REVIEW_REQUIRED")
        for changes in (
            {"tested_head": "c"*40}, {"audit_sha256": "0"*64}, {"contract": "legacy"},
            {"attempt": True}, {"run_id": ""}, {"lanes": [self.lane("other", xml)]},
            {"lanes": [self.lane("a", xml), self.lane("a", xml)]},
            {"lanes": [self.lane("a", xml, True)]},
            {"lanes": [self.lane("a", 2)]},
            {"lanes": [{"id": "a", "exit_code": 0}]}, {"extra": "no"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ci.RouteError):
                    ci.runtime_audit_preview(audit, dict(good, **changes))
        for changes in (
            {"source_trust": "fork"}, {"stage": "draft"}, {"config_source": "HEAD_COMMIT_PREVIEW"},
            {"config_ref": "c"*40}, {"catalog_comparison": "DIFFERENT_BYTES"},
            {"catalog_changed_in_diff": True}, {"audit_sha256": "0"*64},
        ):
            with self.assertRaises(ci.RouteError):
                ci.runtime_audit_preview(dict(audit, **changes), good)
        from io import BytesIO
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'not json', b'\xff',
                    b'x' * (ci.RUNTIME_INPUT_LIMIT + 1)):
            with self.assertRaises(ci.RouteError):
                ci._read_runtime_evidence(BytesIO(raw))

    def test_cli_recomputes_committed_audit_and_never_runs_commands(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            cfg = LightweightFoundationTests.cfg()
            cfg["tests"] = [{"id": "unit", "tier": "V1", "scope": "module",
                "paths": ["src/**"], "runner": ["ubuntu-latest"],
                "command": ["python3", "-c", "open('EXECUTED','w').close()"]}]
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
            (repo / "src").mkdir()
            (repo / "src/worker.py").write_text("x = 1\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            (repo / "src/worker.py").write_text("x = 2\n")
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            def invoke(mode, *flags, payload=""):
                return subprocess.run([sys.executable, str(SCRIPT), mode, "--repo-root", d,
                                       "--base", base, "--head", head, *flags],
                                      input=payload, capture_output=True, text=True)
            proc = invoke("coverage-audit")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = json.loads(proc.stdout)
            self.assertEqual(audit["audit_sha256"], ci._runtime_binding(audit))
            report = self.evidence(audit, [self.lane("unit", '<testsuite tests="1"><testcase name="a"/></testsuite>')])
            (repo / ".github/ci-capabilities-v2.json").write_text("dirty invalid JSON")
            proc = invoke("runtime-audit", payload=json.dumps(report))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            self.assertEqual(p["contract"], ci.RUNTIME_AUDIT_PREVIEW)
            self.assertEqual(p["head"], head)
            self.assertEqual(p["audit_sha256"], audit["audit_sha256"])
            self.assertEqual(p["lane_reports"][0]["counts"]["passed"], 1)
            self.assertFalse((repo / "EXECUTED").exists())
            for flags in (["--worktree"], ["--config-source", "file"],
                          ["--config-source", "head"], ["--source-trust", "fork"],
                          ["--output", d+"/out"], ["--github-output", d+"/out"]):
                self.assertEqual(invoke("runtime-audit", *flags, payload=json.dumps(report)).returncode, 2, flags)
            self.assertFalse((repo / "out").exists())
            (repo / "src/worker.py").write_text("x = 3\n")
            git("add", "src/worker.py")
            git("commit", "-qm", "new head")
            head = git("rev-parse", "HEAD")
            self.assertEqual(invoke("runtime-audit", payload=json.dumps(report)).returncode, 2)
            self.assertFalse((repo / "EXECUTED").exists())

class LineAuditPreviewTests(unittest.TestCase):
    def test_git_changed_lines_literal_path_and_source_reconciliation(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            path = "worker[1].py"
            old, new = b"a=1\nb=1\nc=1\n", b"a=1\nb=2\nc=2\nd=3"
            (repo / path).write_bytes(old)
            (repo / "worker1.py").write_bytes(b"unrelated\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            (repo / path).write_bytes(new)
            (repo / "worker1.py").write_bytes(b"changed\n")
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            self.assertEqual(ci._changed_head_lines(repo, base, head, path, old, new), ([2, 3, 4], 2))
            (repo / path).write_bytes(b"dirty working tree")
            self.assertEqual(ci._changed_head_lines(repo, base, head, path, old, new), ([2, 3, 4], 2))
            with patch.object(ci, "git", return_value=b"@@ -2 +2 @@\n-b=1\n+forged\n"):
                with self.assertRaisesRegex(ci.RouteError, "LINE_DIFF_SOURCE_MISMATCH"):
                    ci._changed_head_lines(repo, base, head, path, old, new)
            for data in (b"a\x00b", b"a\rb", b"\xff", b"x\n" * (ci.LINE_FILE_LIMIT + 1)):
                with self.assertRaises(ci.RouteError):
                    ci._line_source(data)
            self.assertEqual(ci._line_source(b"a\r\nb"), 2)
            self.assertEqual(ci._line_source(b""), 0)

    def test_line_reports_are_joined_only_to_matching_eligible_obligations(self):
        from unittest.mock import patch
        a = RuntimeAuditPreviewTests.audit(("setup", "a", "b", "outside"))
        path = "src/worker.py"
        a["path_audit"] = [{"path": path, "obligations": [
            {"domain": "left", "status": "modified", "declared_lanes": ["a", "b"]},
            {"domain": "right", "status": "modified", "declared_lanes": ["outside"]},
            {"domain": "missing", "status": "modified", "declared_lanes": []}]}]
        a["lane_evidence"] = [{"id": lid, "requires": ["setup"] if lid == "a" else []}
                              for lid in a["selected_lane_ids"]]
        source = {"path": path, "status": "CHANGED_HEAD_LINES", "source_sha256": "d"*64,
                  "source_line_count": 4, "changed_head_lines": [2, 3, 4]}
        lanes = [RuntimeAuditPreviewTests.lane(lid, '<testsuite><testcase name="'+lid+'"/></testsuite>')
                 for lid in a["selected_lane_ids"]]
        def report(lid, lines):
            return {"id": lid, "files": [{"path": path, "source_sha256": "d"*64, "lines": lines}]}
        evidence = {"contract": ci.LINE_EVIDENCE_INPUT,
                    "runtime_evidence": RuntimeAuditPreviewTests.evidence(a, lanes),
                    "lane_coverage": [report("a", [[2, 1], [3, 0]]), report("b", [[2, 3]]),
                                      report("outside", [[3, 1], [4, 1]])]}
        def audit(data):
            with patch.object(ci, "_line_inventory", return_value=("a"*40, [source])):
                return ci.line_audit_preview(a, data, Path("."), [path])
        p = audit(evidence)
        left, right, missing = p["line_obligations"]
        self.assertEqual((left["reported_hit_count"], left["reported_zero_count"], left["missing_line_count"]), (1, 1, 1))
        self.assertEqual(left["overlapping_usable_hit_count"], 1)
        self.assertEqual(left["usable_report_lane_ids"], ["a", "b"])
        self.assertEqual(left["reported_zero_sample"], [3])
        self.assertEqual(left["missing_line_sample"], [4])
        self.assertEqual(right["reported_hit_count"], 2)
        self.assertEqual(right["lane_reports"][0]["unique_usable_hit_count"], 2)
        self.assertEqual(missing["line_status"], "NO_DECLARED_LANES")
        self.assertEqual(p["runtime_coverage"], "UNVERIFIED")
        self.assertEqual(p["test_validity"], "UNVERIFIED")
        self.assertFalse(p["execution_allowed"])
        self.assertFalse(p["freshness_verified"])
        self.assertEqual(p["pruned_lane_ids"], [])
        self.assertEqual(len(p["supplied_line_envelope_sha256"]), 64)
        with patch.object(ci, "LINE_OBLIGATION_WORK_LIMIT", 5):
            limited = audit(evidence)
        self.assertEqual(limited["line_obligations"][0]["line_status"], "LINE_OBLIGATION_BUDGET_EXCEEDED")
        self.assertIsNone(limited["line_obligations"][0]["reported_hit_count"])
        self.assertTrue(limited["review_required"])
        # Remove the setup report; a claimed passing dependent is ineligible.
        evidence["runtime_evidence"]["lanes"] = lanes[1:]
        p = audit(evidence)
        left = p["line_obligations"][0]
        self.assertEqual(p["prerequisite_blocked_lane_ids"], ["a"])
        self.assertEqual(left["usable_report_lane_ids"], ["b"])
        self.assertEqual(left["lane_reports"][0]["status"], "PREREQUISITE_REPORT_NOT_ELIGIBLE")
        self.assertEqual((left["reported_hit_count"], left["reported_zero_count"], left["missing_line_count"]), (1, 0, 2))
        # Duplicate JUnit bytes cannot be used as independent lane evidence.
        evidence["runtime_evidence"]["lanes"] = [dict(lane, junit_xml=lanes[0]["junit_xml"])
                                                  for lane in lanes]
        p = audit(evidence)
        self.assertEqual(p["line_obligations"][0]["line_status"], "NO_ELIGIBLE_LINE_REPORT")

    def test_command_prerequisite_is_eligible_but_never_line_coverage(self):
        from unittest.mock import patch
        a = RuntimeAuditPreviewTests.audit(("setup", "build", "unit"))
        path = "src/worker.py"
        a["path_audit"] = [{"path": path, "obligations": [
            {"domain": "left", "status": "modified", "declared_lanes": ["build", "unit"]}]}]
        a["lane_evidence"] = [{"id": "setup", "evidence_kind": "command", "requires": []},
                              {"id": "build", "evidence_kind": "command", "requires": ["setup"]},
                              {"id": "unit", "requires": ["build"]}]
        source = {"path": path, "status": "CHANGED_HEAD_LINES", "source_sha256": "d"*64,
                  "source_line_count": 1, "changed_head_lines": [1]}
        xml = '<testsuite><testcase name="unit"/></testsuite>'
        for rc in (0, 7):
            lanes = [RuntimeAuditPreviewTests.lane("setup", None, rc),
                     RuntimeAuditPreviewTests.lane("build", None),
                     RuntimeAuditPreviewTests.lane("unit", xml)]
            evidence = {"contract": ci.LINE_EVIDENCE_INPUT,
                        "runtime_evidence": RuntimeAuditPreviewTests.evidence(a, lanes),
                        "lane_coverage": [{"id": lid, "files": [{"path": path,
                            "source_sha256": "d"*64, "lines": [[1, 1]]}]} for lid in ("build", "unit")]}
            with patch.object(ci, "_line_inventory", return_value=("a"*40, [source])):
                p = ci.line_audit_preview(a, evidence, Path("."), [path])
            self.assertEqual(p["line_obligations"][0]["usable_report_lane_ids"], ["unit"] if rc == 0 else [])
            self.assertEqual(p["prerequisite_blocked_lane_ids"], [] if rc == 0 else ["unit"])

    def test_line_report_schema_rejects_stale_or_ambiguous_entries(self):
        from unittest.mock import patch
        a = RuntimeAuditPreviewTests.audit()
        path = "src/worker.py"
        a["lane_evidence"] = [{"id": "unit", "requires": []}]
        a["path_audit"] = [{"path": path, "obligations": []}]
        source = {"path": path, "status": "CHANGED_HEAD_LINES", "source_sha256": "d"*64,
                  "source_line_count": 4, "changed_head_lines": [2, 3]}
        runtime = RuntimeAuditPreviewTests.evidence(a, [
            RuntimeAuditPreviewTests.lane("unit", '<testsuite><testcase name="a"/></testsuite>')])
        file = {"path": path, "source_sha256": "d"*64, "lines": [[2, 1]]}
        lane = {"id": "unit", "files": [file]}
        def audit(reports):
            with patch.object(ci, "_line_inventory", return_value=("a"*40, [source])):
                return ci.line_audit_preview(a, {"contract": ci.LINE_EVIDENCE_INPUT,
                    "runtime_evidence": runtime, "lane_coverage": reports}, Path("."), [path])
        for changed in ({"source_sha256": "e"*64}, {"path": "../outside.py"},
                        {"path": "src/other.py"}, {"lines": [[0, 1]]}, {"lines": [[5, 1]]},
                        {"lines": [[2, -1]]}, {"lines": [[2, True]]}, {"lines": [[2, 1], [2, 2]]},
                        {"lines": [[2, 2147483648]]}, {"lines": [[2, 1, 0]]}):
            with self.subTest(changed=changed):
                with self.assertRaises(ci.RouteError):
                    audit([{"id": "unit", "files": [dict(file, **changed)]}])
        for reports in ([lane, lane], [{"id": "unselected", "files": [file]}],
                        [{"id": "unit", "files": [file, file]}]):
            with self.assertRaises(ci.RouteError):
                audit(reports)

    def test_cli_reports_git_rename_deletion_binary_and_changed_head_lines(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            cfg = LightweightFoundationTests.cfg()
            cfg["tests"] = [{"id": "unit", "tier": "V1", "scope": "module",
                "paths": ["src/**"], "runner": ["ubuntu-latest"],
                "command": ["python3", "-c", "open('EXECUTED','w').close()"]}]
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
            (repo / "src").mkdir()
            (repo / "src/worker.py").write_bytes(b"a=1\nb=1\nc=1\n")
            (repo / "src/old.py").write_bytes(b"rename_me = 123456789\n")
            (repo / "src/only.py").write_bytes(b"keep = 1\nremove = 5678\n")
            (repo / "src/binary.py").write_bytes(b"a\x00b")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            new = b"a=1\nb=2\nc=2\nd=3\n"
            (repo / "src/worker.py").write_bytes(new)
            (repo / "src/only.py").write_bytes(b"keep = 1\n")
            (repo / "src/binary.py").write_bytes(b"c\x00d")
            git("mv", "src/old.py", "src/new.py")
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            def invoke(mode, *flags, payload=""):
                return subprocess.run([sys.executable, str(SCRIPT), mode, "--repo-root", d,
                                       "--base", base, "--head", head, *flags],
                                      input=payload, capture_output=True, text=True)
            proc = invoke("coverage-audit")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = json.loads(proc.stdout)
            report = {"contract": ci.LINE_EVIDENCE_INPUT,
                      "runtime_evidence": RuntimeAuditPreviewTests.evidence(audit, [
                          RuntimeAuditPreviewTests.lane("unit", '<testsuite><testcase name="a"/></testsuite>')]),
                      "lane_coverage": [{"id": "unit", "files": [
                          {"path": "src/worker.py", "source_sha256": hashlib.sha256(new).hexdigest(),
                           "lines": [[2, 1], [3, 0]]}]}]}
            (repo / "src/worker.py").write_text("dirty source")
            proc = invoke("line-audit", payload=json.dumps(report))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            self.assertEqual(p["contract"], ci.LINE_AUDIT_PREVIEW)
            self.assertEqual(p["comparison_base"], base)
            by = {row["path"]: row for row in p["source_inventory"]}
            self.assertEqual(by["src/worker.py"]["changed_head_lines"], [2, 3, 4])
            self.assertEqual(by["src/worker.py"]["removed_line_count"], 2)
            self.assertEqual(by["src/old.py"]["status"], "REMOVED_PATH_REVIEW")
            self.assertEqual(by["src/new.py"]["changed_head_lines"], [1])
            self.assertEqual(by["src/only.py"]["status"], "NO_CHANGED_HEAD_LINES_REVIEW")
            self.assertEqual(by["src/only.py"]["removed_line_count"], 1)
            self.assertEqual(by["src/binary.py"]["status"], "LINE_SOURCE_REVIEW")
            worker = next(row for row in p["line_obligations"] if row["path"] == "src/worker.py")
            self.assertEqual((worker["reported_hit_count"], worker["reported_zero_count"], worker["missing_line_count"]), (1, 1, 1))
            self.assertFalse((repo / "EXECUTED").exists())
            for flags in (["--worktree"], ["--config-source", "file"],
                          ["--output", d+"/out"], ["--source-trust", "fork"]):
                self.assertEqual(invoke("line-audit", *flags, payload=json.dumps(report)).returncode, 2)
            self.assertFalse((repo / "out").exists())

class RedundancyAuditPreviewTests(unittest.TestCase):
    @staticmethod
    def fixture():
        a = RuntimeAuditPreviewTests.audit(("small", "large", "other"))
        path = "src/worker.py"
        a["path_audit"] = [{"path": path, "obligations": [
            {"domain": "left", "status": "modified", "declared_lanes": ["small", "large", "other"]}]}]
        a["lane_evidence"] = [{"id": lid, "requires": [], "matched_files": [path]}
                              for lid in a["selected_lane_ids"]]
        a["supersedes_reviews"] = [{"lane": "large", "supersedes": "small",
            "status": "SEMANTIC_EQUIVALENCE_UNVERIFIED", "same_declared_invocation": False}]
        a["duplicate_invocation_reviews"] = []
        source = {"path": path, "status": "CHANGED_HEAD_LINES", "source_sha256": "d"*64,
                  "source_line_count": 4, "changed_head_lines": [2, 3, 4]}
        runtime = RuntimeAuditPreviewTests.evidence(a, [
            RuntimeAuditPreviewTests.lane(lid, '<testsuite><testcase name="'+lid+'"/></testsuite>')
            for lid in a["selected_lane_ids"]])
        def report(lid, lines):
            return {"id": lid, "files": [{"path": path, "source_sha256": "d"*64, "lines": lines}]}
        e = {"contract": ci.LINE_EVIDENCE_INPUT, "runtime_evidence": runtime,
             "lane_coverage": [report("small", [[2, 1], [3, 0], [4, 2]]),
                               report("large", [[2, 1], [3, 1], [4, 1]]),
                               report("other", [[2, 1], [3, 1], [4, 1]])]}
        return a, e, source

    @staticmethod
    def invoke(a, e, source):
        from unittest.mock import patch
        with patch.object(ci, "_line_inventory", return_value=("a"*40, [source])):
            return ci.redundancy_audit_preview(a, e, Path("."), [source["path"]])

    @staticmethod
    def rebind(a, e):
        e["runtime_evidence"]["audit_sha256"] = ci._runtime_binding(a)

    def test_reported_dominance_is_review_only_and_keeps_all_lanes(self):
        a, e, source = self.fixture()
        p = self.invoke(a, e, source)
        edge = p["supersedes_pair_reviews"][0]
        self.assertEqual(edge["status"], "REPORTED_CHANGED_LINE_DOMINANCE_REVIEW")
        self.assertTrue(edge["reported_dominance"])
        self.assertEqual(edge["path_reviews"][0]["subordinate_hit_count"], 2)
        self.assertEqual(edge["path_reviews"][0]["replacement_hit_count"], 3)
        self.assertEqual(p["review_candidate_count"], 1)
        self.assertEqual(p["retained_lane_ids"], ["small", "large", "other"])
        self.assertEqual(p["pruned_lane_ids"], [])
        self.assertFalse(edge["pruning_allowed"])
        self.assertFalse(p["pruning_allowed"])
        self.assertFalse(p["execution_allowed"])
        self.assertTrue(p["review_required"])
        self.assertEqual(p["semantic_equivalence"], "UNVERIFIED")
        self.assertEqual(p["evidence_origin"], "CALLER_SUPPLIED_UNVERIFIED")
        self.assertFalse(p["freshness_verified"])

    def test_pairwise_loss_and_missing_cannot_be_filled_by_other_lane(self):
        for replacement, blocker in (
            ([[2, 1], [3, 1], [4, 0]], "SUBORDINATE_REPORTED_HITS_NOT_PRESERVED"),
            ([[2, 1], [3, 1]], "PAIR_LINE_ENTRIES_MISSING"),
            ([[2, 1], [3, 0], [4, 1]], "BOTH_LANES_REPORT_ZERO_HITS"),
        ):
            a, e, source = self.fixture()
            e["lane_coverage"][1]["files"][0]["lines"] = replacement
            edge = self.invoke(a, e, source)["supersedes_pair_reviews"][0]
            self.assertIn(blocker, edge["blockers"])
            self.assertFalse(edge["review_candidate"])
        # Empty/partial reports are not evidence of zero executable lines.
        a, e, source = self.fixture()
        e["lane_coverage"][0]["files"][0]["lines"] = []
        edge = self.invoke(a, e, source)["supersedes_pair_reviews"][0]
        self.assertIn("NO_POSITIVE_SUBORDINATE_HITS", edge["blockers"])
        self.assertIn("PAIR_LINE_ENTRIES_MISSING", edge["blockers"])

    def test_static_runtime_dependency_and_budget_gates(self):
        from unittest.mock import patch
        for status in ("NOT_BOTH_SELECTED", "REQUIRED_PREREQUISITE", "AFFECTED_OBLIGATION_GAP",
                       "MATCHED_UNIT_GAP", "NO_AFFECTED_OBLIGATIONS"):
            a, e, source = self.fixture()
            a["supersedes_reviews"][0]["status"] = status
            self.rebind(a, e)
            edge = self.invoke(a, e, source)["supersedes_pair_reviews"][0]
            self.assertIn(status, edge["blockers"])
            self.assertFalse(edge["review_candidate"])
        a, e, source = self.fixture()
        a["lane_evidence"][2]["requires"] = ["small"]
        self.rebind(a, e)
        self.assertIn("REQUIRED_PREREQUISITE", self.invoke(a, e, source)["supersedes_pair_reviews"][0]["blockers"])
        a, e, source = self.fixture()
        e["runtime_evidence"]["lanes"][1]["junit_xml"] = '<testsuite><testcase name="skip"><skipped/></testcase></testsuite>'
        edge = self.invoke(a, e, source)["supersedes_pair_reviews"][0]
        self.assertIn("PAIR_RUNTIME_REPORT_NOT_ELIGIBLE", edge["blockers"])
        a, e, source = self.fixture()
        a["audit_status"] = "REVIEW_REQUIRED"
        self.rebind(a, e)
        self.assertIn("ROUTING_AUDIT_NOT_CLEAR", self.invoke(a, e, source)["supersedes_pair_reviews"][0]["blockers"])
        a, e, source = self.fixture()
        with patch.object(ci, "REDUNDANCY_WORK_LIMIT", 2):
            edge = self.invoke(a, e, source)["supersedes_pair_reviews"][0]
        self.assertIn("REDUNDANCY_BUDGET_EXCEEDED", edge["blockers"])
        self.assertIsNone(edge["path_reviews"][0]["lost_reported_hit_count"])
        with patch.object(ci, "LINE_OBLIGATION_WORK_LIMIT", 1):
            edge = self.invoke(a, e, source)["supersedes_pair_reviews"][0]
        self.assertIn("PAIR_LINE_EVIDENCE_UNAVAILABLE", edge["blockers"])

    def test_source_scope_and_declared_obligations_are_not_inferred(self):
        a, e, source = self.fixture()
        a["lane_evidence"][0]["matched_files"].append("docs/contract.md")
        self.rebind(a, e)
        edge = self.invoke(a, e, source)["supersedes_pair_reviews"][0]
        self.assertIn("SOURCE_SCOPE_REVIEW_REQUIRED", edge["blockers"])
        a, e, source = self.fixture()
        a["path_audit"][0]["obligations"].append(
            {"domain": "right", "status": "modified", "declared_lanes": ["small", "other"]})
        self.rebind(a, e)
        edge = self.invoke(a, e, source)["supersedes_pair_reviews"][0]
        self.assertIn("PAIR_OBLIGATION_GAP", edge["blockers"])
        a, e, source = self.fixture()
        a["lane_evidence"][0]["matched_files"] = []
        self.rebind(a, e)
        edge = self.invoke(a, e, source)["supersedes_pair_reviews"][0]
        self.assertIn("SUBORDINATE_REPORT_OUTSIDE_MATCHED_PATHS", edge["blockers"])
        self.assertIn("NO_MATCHED_SUBORDINATE_PATHS", edge["blockers"])

    def test_cli_recomputes_all_evidence_and_preserves_v1_authority(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            cfg = LightweightFoundationTests.cfg()
            def lane(lid, **extra):
                return {"id": lid, "tier": "V1", "scope": "module", "paths": ["src/**"],
                        "runner": ["ubuntu-latest"], "command": ["python3", "-c", "open('EXECUTED','w').close()"], **extra}
            cfg["tests"] = [lane("small"), lane("large", supersedes=["small"])]
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
            (repo / "src").mkdir()
            (repo / "src/worker.py").write_bytes(b"a=1\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            new = b"a=2\n"
            (repo / "src/worker.py").write_bytes(new)
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            def invoke(mode, *flags, payload=""):
                return subprocess.run([sys.executable, str(SCRIPT), mode, "--repo-root", d,
                                       "--base", base, "--head", head, *flags],
                                      input=payload, capture_output=True, text=True)
            proc = invoke("coverage-audit")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            audit = json.loads(proc.stdout)
            lanes = ["small", "large"]
            e = {"contract": ci.LINE_EVIDENCE_INPUT,
                 "runtime_evidence": RuntimeAuditPreviewTests.evidence(audit, [
                     RuntimeAuditPreviewTests.lane(lid, '<testsuite><testcase name="'+lid+'"/></testsuite>')
                     for lid in lanes]),
                 "lane_coverage": [{"id": lid, "files": [{"path": "src/worker.py",
                     "source_sha256": hashlib.sha256(new).hexdigest(), "lines": [[1, 1]]}]}
                     for lid in lanes]}
            proc = invoke("redundancy-audit", payload=json.dumps(e))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            self.assertEqual(p["contract"], ci.REDUNDANCY_AUDIT_PREVIEW)
            self.assertEqual(p["review_candidate_count"], 1)
            self.assertEqual(set(p["retained_lane_ids"]), set(lanes))
            self.assertEqual(p["pruned_lane_ids"], [])
            self.assertFalse((repo / "EXECUTED").exists())
            for flags in (["--worktree"], ["--config-source", "head"], ["--source-trust", "fork"],
                          ["--output", d+"/out"]):
                self.assertEqual(invoke("redundancy-audit", *flags, payload=json.dumps(e)).returncode, 2)
            self.assertFalse((repo / "out").exists())
            self.assertEqual(invoke("plan").returncode, 2)
            self.assertFalse((repo / "EXECUTED").exists())

class AcceptedPlanTests(unittest.TestCase):
    @staticmethod
    def cfg(mode="lightweight"):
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

    def plan(self, cfg, paths, stage="ready", statuses=None):
        events = {p: [{"status": (statuses or {}).get(p, "modified"), "git_status": "M"}] for p in paths}
        cls = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "c"*64, change_events=events)
        return ci.accepted_v2_plan(cfg, cls, "refs/remotes/origin/main",
                                   ".github/ci-capabilities-v2.json", stage=stage)

    @staticmethod
    def import_fanout_config():
        cfg = AcceptedPlanTests.cfg("domain")
        def lane(name, tier, paths, **extra):
            return {"id":name, "tier":tier, "scope":"domain", "domains":["worker"],
                    "paths":paths, "runner":["ubuntu-latest"], "command":["echo", name], **extra}
        cfg["tests"].extend([
            lane("collection", "V2", ["src/collection.py"], evidence_kind="command"),
            lane("other-test", "V2", ["src/other.py"]),
            lane("fanout", "V3", ["src/worker.py", "src/other.py"],
                 evidence_kind="command", requires=["integration","other-test"],
                 import_only_alternatives=["collection","integration"]),
        ])
        return cfg

    def test_default_effective_stages_include_milestone_for_v0_v1_v2(self):
        for tier in ("V0", "V1", "V2"):
            self.assertEqual(ci.effective_stages({"tier": tier}), ("milestone", "ready", "release"))
        self.assertEqual(ci.effective_stages({"tier": "V3"}), ("ready", "release"))

    def test_build_config_defaults_to_v1_minimum(self):
        cfg = AcceptedPlanTests.cfg()
        cls = ci.classification_preview(cfg, ["Makefile"], "a"*40, "b"*40, "c"*64,
            change_events={"Makefile": [{"status": "modified", "git_status": "M"}]})
        plan = ci._affected_plan_preview(cfg, cls, stage="ready", scope="affected")
        impact = next(row for row in plan["path_impacts"] if row["path"] == "Makefile")
        self.assertEqual(impact["minimum_level"], "V1")

    def test_full_scope_selects_only_full_lane_with_clean_mapping(self):
        cfg = AcceptedPlanTests.cfg()
        cfg["tests"].append({"id": "focused", "tier": "V1", "scope": "focused",
                             "paths": ["src/**"], "runner": ["ubuntu-latest"],
                             "command": ["true"]})
        plan = ci.accepted_v2_plan(cfg,
            ci.classification_preview(cfg, [], "a"*40, "a"*40, "c"*64),
            "refs/remotes/origin/main", ".github/ci-capabilities-v2.json",
            stage="release", accepted_main=True, config_ref="a"*40)
        self.assertEqual(plan["mapping_issues"], [])
        self.assertEqual(plan["selected_lane_ids"], ["full"])
        cls_nonempty = ci.classification_preview(cfg, ["src/main.py"], "a"*40, "b"*40, "c"*64,
            change_events={"src/main.py": [{"status": "modified", "git_status": "M"}]})
        preview = ci._affected_plan_preview(cfg, cls_nonempty, stage="ready", scope="full")
        self.assertEqual(preview["mapping_issues"], [])
        self.assertEqual([row["id"] for row in preview["selected"]], ["full"])

    def test_full_preview_without_full_lane_reports_explicit_issue(self):
        cfg = AcceptedPlanTests.cfg()
        cfg["tests"] = [lane for lane in cfg["tests"] if lane["scope"] != "full"]
        cls = ci.classification_preview(cfg, [], "a"*40, "b"*40, "c"*64)
        plan = ci._affected_plan_preview(cfg, cls, stage="ready", scope="full")
        self.assertIn({"code": "NO_ELIGIBLE_FULL_LANE"}, plan["mapping_issues"])

    def test_release_without_full_lane_excludes_focused(self):
        cfg = AcceptedPlanTests.cfg()
        cfg["tests"] = [lane for lane in cfg["tests"] if lane["scope"] != "full"]
        cfg["tests"].append({"id": "focused", "tier": "V1", "scope": "focused",
                             "paths": ["src/**"], "runner": ["ubuntu-latest"],
                             "command": ["true"]})
        cls = ci.classification_preview(cfg, [], "a"*40, "a"*40, "c"*64)
        plan = ci._affected_plan_preview(cfg, cls, stage="release", scope="full")
        self.assertNotIn("focused", [row["id"] for row in plan["selected"]])

    def test_check_catalog_blocks_v3_only_milestone_mapping_gap(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q", "-b", "main")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (root / ".github").mkdir()
            (root / "src").mkdir()
            cfg = {"contract": ci.PREVIEW_CONTRACT, "mode": "lightweight", "adapter": "python-unittest",
                   "tests": [{"id": "v3", "tier": "V3", "scope": "affected",
                              "paths": ["src/**", ".github/**"], "runner": ["ubuntu-latest"],
                              "command": ["true"]}]}
            (root / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
            (root / "src/work.py").write_text("x=1\n")
            git("add", "-A")
            git("commit", "-qm", "catalog")
            proc = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), "check-v2-catalog",
                                   "--repo-root", d], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            report = json.loads(proc.stdout)
            self.assertTrue(report["milestone_unmapped_tracked_paths"])
            self.assertEqual(report["status"], "REVIEW_REQUIRED")





class V2CatalogCheckTests(unittest.TestCase):
    def test_committed_inventory_gate_in_both_modes(self):
        for mode in ("domain", "lightweight"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                repo = Path(d)
                def git(*args):
                    return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
                git("init", "-q")
                git("config", "user.name", "test")
                git("config", "user.email", "test@example.invalid")
                cfg = AcceptedPlanTests.cfg(mode)
                cfg["tests"][0]["paths"].append(".github/**")
                cfg["tests"][1]["command"] = ["python3", "-c", "open('EXECUTED','w').close()"]
                (repo / ".github").mkdir()
                (repo / "src").mkdir()
                (repo / "docs").mkdir()
                path = repo / ".github/ci-capabilities-v2.json"
                path.write_text(json.dumps(cfg))
                (repo / "src/worker.py").write_text("x=1\n")
                (repo / "docs/guide.md").write_text("guide\n")
                git("add", "-A")
                git("commit", "-qm", "catalog")
                base = git("rev-parse", "HEAD")
                def invoke(*flags):
                    return subprocess.run([sys.executable, str(SCRIPT), "check-v2-catalog",
                                           "--repo-root", d, *flags], capture_output=True, text=True)
                path.write_text("dirty invalid JSON")
                proc = invoke("--config-ref", base)
                self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                report = json.loads(proc.stdout)
                self.assertEqual(report["contract"], "EG_CI_CATALOG_CHECK_V2")
                self.assertEqual(report["status"], "VALID")
                self.assertEqual(report["mode"], mode)
                self.assertEqual(report["config_ref"], base)
                self.assertEqual(report["tracked_file_count"], 3)
                self.assertEqual(report["unmapped_tracked_paths"], [])
                self.assertEqual(report["test_status"], "NOT_RUN")
                self.assertEqual(report["merge_readiness"], "UNVERIFIED")
                self.assertFalse(report["execution_allowed"])
                self.assertFalse((repo / "EXECUTED").exists())
                for flags in (["--worktree"], ["--config-source", "file"],
                              ["--stage", "release"], ["--source-trust", "fork"],
                              ["--output", d + "/out"]):
                    self.assertEqual(invoke(*flags).returncode, 2, flags)
                self.assertFalse((repo / "out").exists())
                path.write_text(json.dumps(cfg))
                (repo / "unknown.bin").write_bytes(b"opaque")
                git("add", "-A")
                git("commit", "-qm", "unmapped")
                proc = invoke()
                self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
                report = json.loads(proc.stdout)
                self.assertEqual(report["status"], "REVIEW_REQUIRED")
                self.assertIn("unknown.bin", report["unmapped_tracked_paths"])
                self.assertFalse(report["execution_allowed"])
                self.assertFalse((repo / "EXECUTED").exists())

    def test_catalog_gate_rejects_legacy_and_nonregular_catalog(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            path = repo / ".github/ci-capabilities-v2.json"
            path.write_text(json.dumps(catalog()))
            git("add", "-A")
            git("commit", "-qm", "legacy")
            cmd = [sys.executable, str(SCRIPT), "check-v2-catalog", "--repo-root", d]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("V2_CATALOG_CHECK_REQUIRES_V2", proc.stderr)
            for value in (None, [], "V2", 17, True):
                with self.subTest(value=value):
                    path.write_text(json.dumps(value))
                    git("add", "--", str(path.relative_to(repo)))
                    git("commit", "-qm", "non-object catalog")
                    proc = subprocess.run(cmd, capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
                    self.assertIn("V2_CATALOG_CHECK_REQUIRES_V2", proc.stderr)
                    self.assertNotIn("Traceback", proc.stderr)
            path.unlink()
            path.symlink_to("../outside.json")
            git("add", "-A")
            git("commit", "-qm", "symlink")
            proc = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("V2_CATALOG_CHECK_REQUIRES_REGULAR_COMMITTED_CATALOG", proc.stderr)

if __name__ == "__main__":
    unittest.main()
